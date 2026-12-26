#!/usr/bin/env python3
"""nasTools-sync_box_gdrive.py - Sync selected folders between Box and GoogleDriver on sweetHomeNAS.

Inspired by ~/Perforce/setup_aiconfig_claude.sh (restore / backup / check / diff),
with keep-newer safety by default and bidirectional sync support.

USAGE
  nasTools-sync_box_gdrive.py [restore|backup|sync|check|diff|list] [FOLDER_OR_PATH ...] [options]

MODES
  restore (default)  Box -> GoogleDriver (MIRROR mode by default).
                     Copies missing and newer files from Box to GoogleDriver.
                     DELETES files/empty folders in GoogleDriver not in Box
                     (lists them and asks to type 'yes' to confirm; use --no-mirror to skip deletes).
                     KEEPS newer files in GoogleDriver by default (skips them and warns).
                     Use --force to overwrite newer/conflicting files (asks to confirm).
  backup             GoogleDriver -> Box.
                     Copies missing and newer files from GoogleDriver to Box.
                     KEEPS newer files in Box by default (skips them and warns).
                     Never deletes anything in Box (unless --mirror).
                     Use --force to overwrite newer/conflicting files (asks to confirm).
  sync               Bidirectional Box <-> GoogleDriver (newest wins, never deletes).
                     Copies missing files to the other side, and newer files over older
                     files in either direction. Skips & warns on conflicts where BOTH
                     sides changed since the last sync (or same mtime with different size).
  check              READ ONLY. Compare Box and GoogleDriver across the synced folders.
                     Prints a per-folder summary table and lists differing files, using
                     the last sync state (~/.local/state/sync_box_gdrive/state.json) to
                     detect which side changed or if both changed.
  diff [TARGET ...]  READ ONLY. Detailed per-file differences (timestamps, sizes, status)
                     for the specified folder(s) or relative path(s), or all folders.
                     Shows unified text diff for small UTF-8 text files (<= 256 KB).
  list               READ ONLY. List the folders aligned between Box and GoogleDriver
                     and whether each exists on both sides (add -v to also show
                     unaligned folders). Same as -l / --list.

SYNCED FOLDERS (under <NAS>/Box <-> <NAS>/GoogleDriver)
  2M
  Bigcan_Document
  Bigcan_Home
  Bigcan_Notes
  Justin_eBook
  Justin_InRead
  Justin_Music
  Justin_References
	Justin_StudyNote
  bigcanWorkSpace

OPTIONS
  -l, --list             List the aligned folders between Box and GoogleDriver (same as 'list').
  -n, --dry-run          Show what would happen; change nothing.
  -f, --force            restore/backup: allow overwriting newer or conflicting destination
                         files (lists them and asks to type 'yes' unless -y).
  -m, --mirror           backup: also DELETE destination files not in source (asks 'yes').
                         (Always enabled by default for 'restore'; use --no-mirror to disable.)
  --no-mirror            restore: do NOT delete destination files not in source.
  -y, --yes              Do not ask for interactive confirmation (for --force / --mirror).
  -c, --checksum         Verify content with SHA-256 when file sizes match (slower on NAS).
  -v, --verbose          Show all differing files in check (no truncation) and skipped items.
  --no-text-diff         diff: only show file metadata differences, skip unified text diff.
  --no-excludes          Include OS/NAS/editor temp files normally excluded.
  --root DIR             NAS root directory (alias: --nas; default: $SWEETHOME_NAS or DEFAULT_NAS_ROOT).
  --source DIR           Source/Box directory, absolute or relative to --root (alias: --box; default: Box).
                         Used as source in 'restore' and destination in 'backup'.
  --target DIR           Target/GoogleDriver directory, absolute or relative to --root (alias: --gdrive; default: GoogleDriver).
                         Used as destination in 'restore' and source in 'backup'.
  --mtime-window SEC     Timestamp tolerance in seconds (default: 2.0 for CIFS/cloud sync).
  --state-file PATH      Sync state JSON file (default: ~/.local/state/sync_box_gdrive/state.json).
  --log FILE             Append a copy of operations and summary to a log file.
  -h, --help             Show this help.

EXAMPLES
  ./nasTools-sync_box_gdrive.py list                      # list aligned folders (or -l / --list)
  ./nasTools-sync_box_gdrive.py list -v                   # also show unaligned folders on NAS
  ./nasTools-sync_box_gdrive.py check                     # inspect differences (read-only)
  ./nasTools-sync_box_gdrive.py check Bigcan_Home         # inspect one folder
  ./nasTools-sync_box_gdrive.py diff Bigcan_Home          # detailed diff of one folder
  ./nasTools-sync_box_gdrive.py -n                        # preview default restore (Box -> GoogleDriver, mirror)
  ./nasTools-sync_box_gdrive.py                           # run default restore (mirror; asks 'yes' before deletes)
  ./nasTools-sync_box_gdrive.py restore --no-mirror       # copy Box -> GoogleDriver without deleting extra files
  ./nasTools-sync_box_gdrive.py backup -n                 # preview backup (GoogleDriver -> Box)
  ./nasTools-sync_box_gdrive.py sync -n                   # preview two-way newest-wins sync
  ./nasTools-sync_box_gdrive.py restore --force           # also overwrite newer GoogleDriver files (confirms)
  ./nasTools-sync_box_gdrive.py check --root /mnt/nas     # run against another NAS mount point
  ./nasTools-sync_box_gdrive.py check --source /mnt/a/Box --target /mnt/b/GoogleDrive
"""

from __future__ import annotations

# =============================================================================
# User Configuration (edit here if paths or aligned folders change in the future)
# =============================================================================

DEFAULT_NAS_ROOT = "~/sweetHomeNAS"   # env: SWEETHOME_NAS | CLI: --root / --nas
DEFAULT_SOURCE_DIR = "Box"            # relative to NAS root, or absolute path | CLI: --source / --box
DEFAULT_TARGET_DIR = "GoogleDriver"   # relative to NAS root, or absolute path | CLI: --target / --gdrive

SYNC_DIRS = (
    "2M",
    "Bigcan_Document",
    "Bigcan_Home",
    "Bigcan_Notes",
    "Justin_eBook",
    "Justin_InRead",
    "Justin_Music",
    "Justin_References",
		"Justin_StudyNote",
    "bigcanWorkSpace",
)

import argparse
import dataclasses
import datetime
import difflib
import fnmatch
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

# =============================================================================
# Internal Configuration
# =============================================================================

MODES = ("restore", "backup", "sync", "check", "diff", "list")

# Only exclude OS/NAS metadata, office lock files, editor swap files, and our own temp files.
# Intentionally do NOT exclude *.log or *.bak because bigcanWorkSpace contains log/backup folders.
EXCLUDE_DIRS: Tuple[str, ...] = (
    "@eaDir",
    "#recycle",
    ".Trash-*",
    ".Trashes",
    ".Spotlight-V100",
    ".fseventsd",
    "__pycache__",
)

EXCLUDE_FILES: Tuple[str, ...] = (
    ".DS_Store",
    "Thumbs.db",
    "desktop.ini",
    "Desktop.ini",
    "~$*",
    "*.swp",
    "*.swo",
    ".box2gdrive.tmp.*",
)

COPY_CHUNK_SIZE = 4 * 1024 * 1024  # 4 MiB (matches CIFS rsize/wsize)
TEXT_DIFF_MAX_BYTES = 256 * 1024   # 256 KiB
CHECK_LIST_LIMIT = 50              # max differing files shown per status in check without -v
TEMP_PREFIX = ".box2gdrive.tmp."

# Comparison status constants
ST_SAME = "same"
ST_BOX_ONLY = "box_only"
ST_GDRIVE_ONLY = "gdrive_only"
ST_BOX_NEWER = "box_newer"
ST_GDRIVE_NEWER = "gdrive_newer"
ST_CONFLICT_BOTH = "conflict_both"
ST_CONFLICT_SAME_TIME = "conflict_same_time"


# =============================================================================
# Data types
# =============================================================================

@dataclasses.dataclass(frozen=True)
class FileMeta:
    size: int
    mtime: float


@dataclasses.dataclass
class SyncEntry:
    rel: str                      # POSIX-style relative path, e.g. "Bigcan_Home/foo.docx"
    folder: str                   # Top-level synced folder name
    status: str                   # One of ST_*
    box: Optional[FileMeta]
    gdrive: Optional[FileMeta]
    record: Optional[FileMeta]    # State at last sync (if known)
    note: str = ""


# =============================================================================
# Logging & formatting helpers
# =============================================================================

class Logger:
    def __init__(self, log_path: Optional[Path] = None) -> None:
        self._fp = None
        if log_path is not None:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            self._fp = log_path.open("a", encoding="utf-8")
            self._write_file(f"\n--- {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ---\n")

    def close(self) -> None:
        if self._fp is not None:
            self._fp.close()
            self._fp = None

    def _write_file(self, text: str) -> None:
        if self._fp is not None:
            self._fp.write(text)
            self._fp.flush()

    def info(self, msg: str) -> None:
        line = f"[+] {msg}"
        print(line)
        self._write_file(line + "\n")

    def warn(self, msg: str) -> None:
        line = f"[!] {msg}"
        print(line, file=sys.stderr)
        self._write_file(line + "\n")

    def error(self, msg: str) -> None:
        line = f"[x] {msg}"
        print(line, file=sys.stderr)
        self._write_file(line + "\n")

    def plain(self, msg: str = "") -> None:
        print(msg)
        self._write_file(msg + "\n")


def fmt_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{num_bytes} B"


def fmt_mtime(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def is_excluded(name: str, patterns: Sequence[str]) -> bool:
    for pat in patterns:
        if fnmatch.fnmatch(name, pat):
            return True
    return False


# =============================================================================
# File scanning, hashing, and safe copying
# =============================================================================

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(COPY_CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def scan_folder(root: Path, folder: str, use_excludes: bool) -> Dict[str, FileMeta]:
    """Recursively scan <root>/<folder> using os.scandir and return {rel_posix: FileMeta}."""
    base = root / folder
    result: Dict[str, FileMeta] = {}
    if not base.is_dir():
        return result

    stack: List[Tuple[Path, str]] = [(base, folder)]
    while stack:
        cur_path, cur_rel = stack.pop()
        try:
            with os.scandir(cur_path) as it:
                for entry in it:
                    name = entry.name
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if use_excludes and is_excluded(name, EXCLUDE_DIRS):
                                continue
                            stack.append((Path(entry.path), f"{cur_rel}/{name}"))
                        elif entry.is_file(follow_symlinks=False):
                            if use_excludes and is_excluded(name, EXCLUDE_FILES):
                                continue
                            st = entry.stat(follow_symlinks=False)
                            result[f"{cur_rel}/{name}"] = FileMeta(size=st.st_size, mtime=st.st_mtime)
                    except OSError:
                        continue
        except OSError:
            continue
    return result


def copy_file_safe(src: Path, dst: Path) -> FileMeta:
    """Copy src -> dst atomically via a temp file in dst.parent and preserve mtime."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    src_stat = src.stat()

    tmp_name = f"{TEMP_PREFIX}{os.getpid()}.{dst.name}"
    tmp_path = dst.parent / tmp_name

    try:
        with src.open("rb") as fsrc, tmp_path.open("wb") as fdst:
            while True:
                buf = fsrc.read(COPY_CHUNK_SIZE)
                if not buf:
                    break
                fdst.write(buf)
        try:
            os.utime(tmp_path, (src_stat.st_atime, src_stat.st_mtime))
        except OSError:
            pass

        if dst.exists():
            try:
                os.chmod(dst, dst.stat().st_mode | 0o200)
            except OSError:
                pass

        os.replace(tmp_path, dst)

        # Re-apply mtime after replace (some SMB/CIFS servers update mtime on rename)
        try:
            os.utime(dst, (src_stat.st_atime, src_stat.st_mtime))
        except OSError:
            pass

        dst_stat = dst.stat()
        return FileMeta(size=dst_stat.st_size, mtime=dst_stat.st_mtime)
    except BaseException:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def find_empty_dirs(
    dst_root: Path,
    src_root: Path,
    folder: str,
    stop_at: Path,
    subpath_filters: Sequence[str] = (),
) -> List[str]:
    """Find empty directories in dst_root/<folder> that do not exist in src_root/<folder>."""
    target = dst_root / folder
    empty: List[str] = []
    if not target.is_dir():
        return empty
    will_remove: set[Path] = set()
    for cur_root, _, _ in os.walk(target, topdown=False):
        p = Path(cur_root)
        if p == stop_at or p == target:
            continue
        rel = p.relative_to(dst_root).as_posix()
        if subpath_filters and not any(
            rel == f or rel.startswith(f + "/") for f in subpath_filters
        ):
            continue
        if (src_root / rel).is_dir():
            continue
        try:
            remaining = [c for c in p.iterdir() if c not in will_remove]
            if not remaining:
                will_remove.add(p)
                empty.append(rel)
        except OSError:
            pass
    return empty


def prune_empty_dirs(
    dst_root: Path,
    src_root: Path,
    folder: str,
    stop_at: Path,
    subpath_filters: Sequence[str] = (),
) -> List[str]:
    """Remove empty directories in dst_root/<folder> that do not exist in src_root/<folder>."""
    removed: List[str] = []
    for rel in find_empty_dirs(dst_root, src_root, folder, stop_at, subpath_filters):
        try:
            (dst_root / rel).rmdir()
            removed.append(rel)
        except OSError:
            pass
    return removed


# =============================================================================
# Sync state persistence (stored locally, never inside GoogleDriver/Box)
# =============================================================================

def default_state_path() -> Path:
    xdg = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".local" / "state")
    return base / "sync_box_gdrive" / "state.json"


def load_state(state_path: Path) -> Tuple[Optional[dict], Dict[str, FileMeta]]:
    if not state_path.is_file():
        return None, {}
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        files: Dict[str, FileMeta] = {}
        for rel, meta in data.get("files", {}).items():
            files[rel] = FileMeta(size=int(meta["size"]), mtime=float(meta["mtime"]))
        return data.get("last_sync"), files
    except (OSError, ValueError, KeyError, TypeError):
        return None, {}


def save_state(
    state_path: Path,
    mode: str,
    box_dir: Path,
    gdrive_dir: Path,
    merged_files: Dict[str, FileMeta],
) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "last_sync": {
            "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "mode": mode,
            "box": str(box_dir),
            "gdrive": str(gdrive_dir),
        },
        "files": {
            rel: {"size": m.size, "mtime": round(m.mtime, 3)}
            for rel, m in sorted(merged_files.items())
        },
    }
    tmp = state_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, state_path)


# =============================================================================
# Comparison engine
# =============================================================================

def compare_file(
    rel: str,
    folder: str,
    b: Optional[FileMeta],
    g: Optional[FileMeta],
    rec: Optional[FileMeta],
    box_dir: Path,
    gdrive_dir: Path,
    mtime_window: float,
    use_checksum: bool,
) -> SyncEntry:
    if b is not None and g is None:
        note = "deleted in GoogleDriver since last sync" if rec is not None else ""
        return SyncEntry(rel, folder, ST_BOX_ONLY, b, None, rec, note)

    if g is not None and b is None:
        note = "deleted in Box since last sync" if rec is not None else ""
        return SyncEntry(rel, folder, ST_GDRIVE_ONLY, None, g, rec, note)

    assert b is not None and g is not None
    dt = b.mtime - g.mtime

    # Fast identical check
    if b.size == g.size:
        if use_checksum:
            if sha256_file(box_dir / rel) == sha256_file(gdrive_dir / rel):
                return SyncEntry(rel, folder, ST_SAME, b, g, rec)
        elif abs(dt) <= mtime_window:
            return SyncEntry(rel, folder, ST_SAME, b, g, rec)

    # Files differ (size, mtime beyond window, or checksum).
    # Use sync record if available to detect whether BOTH sides changed since last sync.
    if rec is not None:
        b_changed = (b.size != rec.size) or (abs(b.mtime - rec.mtime) > mtime_window)
        g_changed = (g.size != rec.size) or (abs(g.mtime - rec.mtime) > mtime_window)
        if b_changed and g_changed:
            if dt > mtime_window:
                newer_hint = "Box mtime newer"
            elif dt < -mtime_window:
                newer_hint = "GoogleDriver mtime newer"
            else:
                newer_hint = "same mtime"
            return SyncEntry(
                rel, folder, ST_CONFLICT_BOTH, b, g, rec,
                f"BOTH changed since last sync ({newer_hint})",
            )
        if b_changed and not g_changed:
            return SyncEntry(rel, folder, ST_BOX_NEWER, b, g, rec, "Box changed since last sync")
        if g_changed and not b_changed:
            return SyncEntry(rel, folder, ST_GDRIVE_NEWER, b, g, rec, "GoogleDriver changed since last sync")

    # No record (or neither changed vs record, e.g. checksum caught a silent bit/content diff)
    if dt > mtime_window:
        return SyncEntry(rel, folder, ST_BOX_NEWER, b, g, rec, "Box newer (file time)")
    if dt < -mtime_window:
        return SyncEntry(rel, folder, ST_GDRIVE_NEWER, b, g, rec, "GoogleDriver newer (file time)")
    return SyncEntry(rel, folder, ST_CONFLICT_SAME_TIME, b, g, rec, "same file time, different content/size")


def build_comparison(
    folders: Sequence[str],
    subpath_filters: Sequence[str],
    box_dir: Path,
    gdrive_dir: Path,
    state_files: Dict[str, FileMeta],
    mtime_window: float,
    use_checksum: bool,
    use_excludes: bool,
    log: Logger,
) -> List[SyncEntry]:
    t0 = time.monotonic()
    entries: List[SyncEntry] = []

    for folder in folders:
        b_map = scan_folder(box_dir, folder, use_excludes)
        g_map = scan_folder(gdrive_dir, folder, use_excludes)
        all_rels = sorted(set(b_map.keys()) | set(g_map.keys()))

        for rel in all_rels:
            if subpath_filters and not any(
                rel == f or rel.startswith(f + "/") for f in subpath_filters
            ):
                continue
            entries.append(
                compare_file(
                    rel=rel,
                    folder=folder,
                    b=b_map.get(rel),
                    g=g_map.get(rel),
                    rec=state_files.get(rel),
                    box_dir=box_dir,
                    gdrive_dir=gdrive_dir,
                    mtime_window=mtime_window,
                    use_checksum=use_checksum,
                )
            )

    elapsed = time.monotonic() - t0
    log.info(f"scanned {len(entries)} file(s) across {len(folders)} folder(s) in {elapsed:.2f}s")
    return entries


# =============================================================================
# Mode: check
# =============================================================================

def run_check(
    entries: Sequence[SyncEntry],
    folders: Sequence[str],
    box_dir: Path,
    gdrive_dir: Path,
    last_sync: Optional[dict],
    verbose: bool,
    log: Logger,
) -> int:
    log.plain("=== Box <-> GoogleDriver sync check (READ ONLY) =============================")
    log.info(f"Box          : {box_dir}")
    log.info(f"GoogleDriver : {gdrive_dir}")
    if last_sync:
        log.info(f"last sync    : {last_sync.get('time')} ({last_sync.get('mode')})")
    else:
        log.info("last sync    : no record yet (comparison by size + file time)")

    # Per-folder counts
    log.plain("")
    header = (
        f"  {'Folder':<20} {'Same':>6} {'BoxOnly':>8} {'GDrvOnly':>8} "
        f"{'BoxNew':>7} {'GDrvNew':>7} {'Confl':>6} {'Box->GD':>10}"
    )
    log.plain(header)
    log.plain("  " + "-" * (len(header) - 2))

    totals = {
        ST_SAME: 0,
        ST_BOX_ONLY: 0,
        ST_GDRIVE_ONLY: 0,
        ST_BOX_NEWER: 0,
        ST_GDRIVE_NEWER: 0,
        ST_CONFLICT_BOTH: 0,
        ST_CONFLICT_SAME_TIME: 0,
    }
    total_b2g_bytes = 0
    total_g2b_bytes = 0

    for folder in folders:
        f_entries = [e for e in entries if e.folder == folder]
        c = {k: 0 for k in totals}
        b2g_bytes = 0
        for e in f_entries:
            c[e.status] += 1
            totals[e.status] += 1
            if e.status in (ST_BOX_ONLY, ST_BOX_NEWER) and e.box:
                b2g_bytes += e.box.size
                total_b2g_bytes += e.box.size
            if e.status in (ST_GDRIVE_ONLY, ST_GDRIVE_NEWER) and e.gdrive:
                total_g2b_bytes += e.gdrive.size

        confl = c[ST_CONFLICT_BOTH] + c[ST_CONFLICT_SAME_TIME]
        log.plain(
            f"  {folder:<20} {c[ST_SAME]:>6} {c[ST_BOX_ONLY]:>8} {c[ST_GDRIVE_ONLY]:>8} "
            f"{c[ST_BOX_NEWER]:>7} {c[ST_GDRIVE_NEWER]:>7} {confl:>6} {fmt_size(b2g_bytes):>10}"
        )

    total_confl = totals[ST_CONFLICT_BOTH] + totals[ST_CONFLICT_SAME_TIME]
    log.plain("  " + "-" * (len(header) - 2))
    log.plain(
        f"  {'TOTAL':<20} {totals[ST_SAME]:>6} {totals[ST_BOX_ONLY]:>8} {totals[ST_GDRIVE_ONLY]:>8} "
        f"{totals[ST_BOX_NEWER]:>7} {totals[ST_GDRIVE_NEWER]:>7} {total_confl:>6} {fmt_size(total_b2g_bytes):>10}"
    )

    diffs = [e for e in entries if e.status != ST_SAME]
    if not diffs:
        log.plain("")
        log.info("Box and GoogleDriver are completely in sync.")
        return 0

    groups = [
        ("CONFLICT (manual review needed)", [e for e in diffs if e.status in (ST_CONFLICT_BOTH, ST_CONFLICT_SAME_TIME)]),
        ("GoogleDriver NEWER than Box (restore keeps these; backup/sync pulls to Box)", [e for e in diffs if e.status == ST_GDRIVE_NEWER]),
        ("Box NEWER than GoogleDriver (restore/sync pushes to GoogleDriver)", [e for e in diffs if e.status == ST_BOX_NEWER]),
        ("Only in GoogleDriver (restore mirrors/deletes with confirm; backup/sync pulls to Box)", [e for e in diffs if e.status == ST_GDRIVE_ONLY]),
        ("Only in Box (restore/sync pushes to GoogleDriver)", [e for e in diffs if e.status == ST_BOX_ONLY]),
    ]

    for title, items in groups:
        if not items:
            continue
        log.plain("")
        log.plain(f"  {title} ({len(items)}):")
        shown = items if verbose else items[:CHECK_LIST_LIMIT]
        for e in shown:
            detail = _format_entry_brief(e)
            log.plain(f"    {e.rel}  {detail}")
        if len(items) > len(shown):
            log.plain(f"    ... and {len(items) - len(shown)} more (use -v/--verbose to list all)")

    log.plain("")
    if total_b2g_bytes > 0:
        log.info(f"Box -> GoogleDriver pending : {totals[ST_BOX_ONLY] + totals[ST_BOX_NEWER]} file(s) ({fmt_size(total_b2g_bytes)})")
    if total_g2b_bytes > 0:
        log.info(f"GoogleDriver -> Box pending : {totals[ST_GDRIVE_ONLY] + totals[ST_GDRIVE_NEWER]} file(s) ({fmt_size(total_g2b_bytes)})")
    if total_confl > 0:
        log.warn(f"{total_confl} conflict(s) detected: inspect with 'diff <folder>' before forcing overwrite")
    log.info("check done (nothing was changed).")
    return 0


def _format_entry_brief(e: SyncEntry) -> str:
    if e.status == ST_BOX_ONLY and e.box:
        extra = f" [{e.note}]" if e.note else ""
        return f"({fmt_size(e.box.size)}, {fmt_mtime(e.box.mtime)}){extra}"
    if e.status == ST_GDRIVE_ONLY and e.gdrive:
        extra = f" [{e.note}]" if e.note else ""
        return f"({fmt_size(e.gdrive.size)}, {fmt_mtime(e.gdrive.mtime)}){extra}"
    assert e.box and e.gdrive
    return (
        f"[Box: {fmt_size(e.box.size)} @ {fmt_mtime(e.box.mtime)} | "
        f"GDrv: {fmt_size(e.gdrive.size)} @ {fmt_mtime(e.gdrive.mtime)}]"
        + (f" - {e.note}" if e.note else "")
    )


# =============================================================================
# Mode: list
# =============================================================================

def run_list(
    folders: Sequence[str],
    nas_dir: Path,
    box_dir: Path,
    gdrive_dir: Path,
    verbose: bool,
    log: Logger,
) -> int:
    log.plain("=== Box <-> GoogleDriver aligned folders (READ ONLY) =======================")
    log.info(f"NAS root     : {nas_dir}")
    log.info(f"Box          : {box_dir}" + ("" if box_dir.is_dir() else "  [NOT FOUND]"))
    log.info(f"GoogleDriver : {gdrive_dir}" + ("" if gdrive_dir.is_dir() else "  [NOT FOUND]"))
    log.plain("")

    header = f"  {'#':>2}  {'Folder':<20} {'Box':<10} {'GoogleDriver':<14} {'Mapping'}"
    log.plain(header)
    log.plain("  " + "-" * (len(header) + 18))

    src_label = box_dir.name or str(box_dir)
    dst_label = gdrive_dir.name or str(gdrive_dir)
    both_exist = 0
    for idx, folder in enumerate(folders, start=1):
        b_ok = (box_dir / folder).is_dir()
        g_ok = (gdrive_dir / folder).is_dir()
        if b_ok and g_ok:
            both_exist += 1
        b_str = "exists" if b_ok else "missing"
        g_str = "exists" if g_ok else "missing"
        log.plain(f"  {idx:>2}  {folder:<20} {b_str:<10} {g_str:<14} {src_label}/{folder} <-> {dst_label}/{folder}")

    log.plain("")
    log.info(f"aligned folders: {len(folders)} configured ({both_exist} present on both sides)")

    if verbose:
        aligned_set = set(SYNC_DIRS)
        for label, root in (("Box", box_dir), ("GoogleDriver", gdrive_dir)):
            if not root.is_dir():
                continue
            try:
                extras = sorted(
                    e.name for e in os.scandir(root)
                    if e.is_dir(follow_symlinks=False) and e.name not in aligned_set
                )
            except OSError:
                extras = []
            log.plain("")
            log.plain(f"  Not aligned in {label} ({len(extras)}):")
            for name in extras:
                log.plain(f"    {name}")

    return 0


# =============================================================================
# Mode: diff
# =============================================================================

def _try_read_text(path: Path) -> Optional[List[str]]:
    try:
        if path.stat().st_size > TEXT_DIFF_MAX_BYTES:
            return None
        raw = path.read_bytes()
        if b"\x00" in raw:
            return None
        return raw.decode("utf-8").splitlines(keepends=True)
    except (OSError, UnicodeDecodeError):
        return None


def run_diff(
    entries: Sequence[SyncEntry],
    box_dir: Path,
    gdrive_dir: Path,
    show_text_diff: bool,
    log: Logger,
) -> int:
    diffs = [e for e in entries if e.status != ST_SAME]
    if not diffs:
        log.info("no differences.")
        return 0

    for e in diffs:
        log.plain(f"=== {e.rel}  [{e.status}]")
        if e.box:
            log.plain(f"  Box          : {fmt_size(e.box.size):>10}  {fmt_mtime(e.box.mtime)}  {box_dir / e.rel}")
        else:
            log.plain("  Box          : (missing)")
        if e.gdrive:
            log.plain(f"  GoogleDriver : {fmt_size(e.gdrive.size):>10}  {fmt_mtime(e.gdrive.mtime)}  {gdrive_dir / e.rel}")
        else:
            log.plain("  GoogleDriver : (missing)")
        if e.note:
            log.plain(f"  Note         : {e.note}")

        if show_text_diff and e.box and e.gdrive:
            b_lines = _try_read_text(box_dir / e.rel)
            g_lines = _try_read_text(gdrive_dir / e.rel)
            if b_lines is not None and g_lines is not None:
                udiff = list(
                    difflib.unified_diff(
                        b_lines,
                        g_lines,
                        fromfile=f"Box/{e.rel}",
                        tofile=f"GoogleDriver/{e.rel}",
                        n=3,
                    )
                )
                if udiff:
                    for line in udiff:
                        log.plain("  " + line.rstrip("\n"))
                else:
                    log.plain("  (text contents identical; timestamps differ)")
        log.plain("")
    log.info(f"diff done: {len(diffs)} differing file(s) (nothing was changed).")
    return 0


# =============================================================================
# Mode: restore / backup / sync
# =============================================================================

def confirm_action(prompt: str, yes: bool, log: Logger) -> bool:
    if yes:
        return True
    if not sys.stdin.isatty():
        log.error("confirmation required, but stdin is not a terminal - pass -y/--yes to proceed")
        return False
    try:
        ans = input(f"    {prompt} [type 'yes' to continue]: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return ans == "yes"


def run_transfer(
    mode: str,
    entries: Sequence[SyncEntry],
    folders: Sequence[str],
    subpath_filters: Sequence[str],
    box_dir: Path,
    gdrive_dir: Path,
    state_path: Path,
    existing_state: Dict[str, FileMeta],
    dry_run: bool,
    force: bool,
    mirror: bool,
    yes: bool,
    verbose: bool,
    log: Logger,
) -> int:
    if mode == "sync" and (mirror or force):
        log.error("--mirror and --force are not valid in 'sync' mode (use restore/backup instead)")
        return 1

    flags = []
    if dry_run:
        flags.append("dry-run")
    if force:
        flags.append("force")
    if mirror:
        flags.append("mirror")
    flag_str = f" ({', '.join(flags)})" if flags else ""

    if mode == "restore":
        log.info(f"mode   : restore (Box -> GoogleDriver, keep newer){flag_str}")
        log.info(f"source : {box_dir}")
        log.info(f"dest   : {gdrive_dir}")
    elif mode == "backup":
        log.info(f"mode   : backup (GoogleDriver -> Box, keep newer){flag_str}")
        log.info(f"source : {gdrive_dir}")
        log.info(f"dest   : {box_dir}")
    else:
        log.info(f"mode   : sync (Box <-> GoogleDriver, bidirectional keep newer){flag_str}")
        log.info(f"Box    : {box_dir}")
        log.info(f"GDrive : {gdrive_dir}")

    # Plan operations:
    # copies: list of (direction_label, src_path, dst_path, rel, expected_size, is_forced_overwrite)
    copies: List[Tuple[str, Path, Path, str, int, bool]] = []
    deletes: List[Tuple[Path, str]] = []
    kept_newer: List[SyncEntry] = []
    conflicts: List[SyncEntry] = []

    for e in entries:
        if e.status == ST_SAME:
            continue

        if mode == "restore":
            if e.status in (ST_BOX_ONLY, ST_BOX_NEWER):
                assert e.box is not None
                copies.append(("Box -> GDrv", box_dir / e.rel, gdrive_dir / e.rel, e.rel, e.box.size, False))
            elif e.status == ST_GDRIVE_NEWER:
                if force:
                    assert e.box is not None
                    copies.append(("Box -> GDrv [FORCE]", box_dir / e.rel, gdrive_dir / e.rel, e.rel, e.box.size, True))
                else:
                    kept_newer.append(e)
            elif e.status in (ST_CONFLICT_BOTH, ST_CONFLICT_SAME_TIME):
                if force:
                    assert e.box is not None
                    copies.append(("Box -> GDrv [FORCE]", box_dir / e.rel, gdrive_dir / e.rel, e.rel, e.box.size, True))
                else:
                    conflicts.append(e)
            elif e.status == ST_GDRIVE_ONLY:
                if mirror:
                    deletes.append((gdrive_dir / e.rel, e.rel))

        elif mode == "backup":
            if e.status in (ST_GDRIVE_ONLY, ST_GDRIVE_NEWER):
                assert e.gdrive is not None
                copies.append(("GDrv -> Box", gdrive_dir / e.rel, box_dir / e.rel, e.rel, e.gdrive.size, False))
            elif e.status == ST_BOX_NEWER:
                if force:
                    assert e.gdrive is not None
                    copies.append(("GDrv -> Box [FORCE]", gdrive_dir / e.rel, box_dir / e.rel, e.rel, e.gdrive.size, True))
                else:
                    kept_newer.append(e)
            elif e.status in (ST_CONFLICT_BOTH, ST_CONFLICT_SAME_TIME):
                if force:
                    assert e.gdrive is not None
                    copies.append(("GDrv -> Box [FORCE]", gdrive_dir / e.rel, box_dir / e.rel, e.rel, e.gdrive.size, True))
                else:
                    conflicts.append(e)
            elif e.status == ST_BOX_ONLY:
                if mirror:
                    deletes.append((box_dir / e.rel, e.rel))

        elif mode == "sync":
            if e.status in (ST_BOX_ONLY, ST_BOX_NEWER):
                assert e.box is not None
                copies.append(("Box -> GDrv", box_dir / e.rel, gdrive_dir / e.rel, e.rel, e.box.size, False))
            elif e.status in (ST_GDRIVE_ONLY, ST_GDRIVE_NEWER):
                assert e.gdrive is not None
                copies.append(("GDrv -> Box", gdrive_dir / e.rel, box_dir / e.rel, e.rel, e.gdrive.size, False))
            elif e.status in (ST_CONFLICT_BOTH, ST_CONFLICT_SAME_TIME):
                conflicts.append(e)

    # Report protected newer / conflict files upfront
    if kept_newer:
        dst_name = "GoogleDriver" if mode == "restore" else "Box"
        other_cmd = "backup" if mode == "restore" else "restore"
        log.warn(f"{len(kept_newer)} file(s) in {dst_name} are NEWER than source - KEPT (not overwritten):")
        for e in (kept_newer if verbose else kept_newer[:20]):
            log.plain(f"      [KEEP NEWER] {e.rel}  {_format_entry_brief(e)}")
        if not verbose and len(kept_newer) > 20:
            log.plain(f"      ... and {len(kept_newer) - 20} more (use -v to list all)")
        log.plain(f"      tip: run '{other_cmd}' or 'sync' to keep newer copies on both sides, or '--force' to overwrite")

    if conflicts:
        log.warn(f"{len(conflicts)} conflict(s) SKIPPED (both sides changed or same time with different size):")
        for e in (conflicts if verbose else conflicts[:20]):
            log.plain(f"      [CONFLICT]   {e.rel}  {_format_entry_brief(e)}")
        if not verbose and len(conflicts) > 20:
            log.plain(f"      ... and {len(conflicts) - 20} more (use -v to list all)")
        log.plain("      tip: inspect with 'diff <folder>', then resolve with 'restore --force' or 'backup --force'")

    # Confirm destructive actions (--force overwrites or --mirror deletes)
    forced_items = [c for c in copies if c[5]]
    if forced_items:
        dst_name = "GoogleDriver" if mode == "restore" else "Box"
        log.warn(f"--force will OVERWRITE {len(forced_items)} newer/conflicting file(s) in {dst_name}:")
        for _, _, _, rel, _, _ in forced_items[:30]:
            log.plain(f"      {rel}")
        if len(forced_items) > 30:
            log.plain(f"      ... and {len(forced_items) - 30} more")
        if not dry_run and not confirm_action(f"Overwrite {len(forced_items)} newer/conflicting file(s)?", yes, log):
            log.error("cancelled - nothing changed")
            return 1

    if deletes:
        dst_name = "GoogleDriver" if mode == "restore" else "Box"
        log.warn(f"--mirror will DELETE {len(deletes)} file(s) in {dst_name} not present in source:")
        for _, rel in deletes[:30]:
            log.plain(f"      {rel}")
        if len(deletes) > 30:
            log.plain(f"      ... and {len(deletes) - 30} more")
        if not dry_run and not confirm_action(f"Delete {len(deletes)} file(s) from {dst_name}?", yes, log):
            log.error("cancelled - nothing changed")
            return 1

    if not copies and not deletes:
        if mirror:
            dst_root = gdrive_dir if mode == "restore" else box_dir
            src_root = box_dir if mode == "restore" else gdrive_dir
            dst_name = "GoogleDriver" if mode == "restore" else "Box"
            empty_dirs: List[str] = []
            for folder in folders:
                empty_dirs.extend(find_empty_dirs(dst_root, src_root, folder, dst_root, subpath_filters))
            if empty_dirs:
                log.warn(f"--mirror will DELETE {len(empty_dirs)} empty folder(s) in {dst_name} not present in source:")
                for rel_dir in empty_dirs[:30]:
                    log.plain(f"      {rel_dir}/")
                if len(empty_dirs) > 30:
                    log.plain(f"      ... and {len(empty_dirs) - 30} more")
                if dry_run:
                    for rel_dir in empty_dirs:
                        log.plain(f"  (dry-run) [RMDIR] {rel_dir}/")
                    log.info(f"dry-run complete: would remove {len(empty_dirs)} empty folder(s).")
                    return 0
                if not confirm_action(f"Delete {len(empty_dirs)} empty folder(s) from {dst_name}?", yes, log):
                    log.error("cancelled - nothing changed")
                    return 1
                pruned: List[str] = []
                for folder in folders:
                    pruned.extend(prune_empty_dirs(dst_root, src_root, folder, dst_root, subpath_filters))
                for rel_dir in pruned:
                    log.plain(f"  [RMDIR] {rel_dir}/")
                log.info(f"removed {len(pruned)} empty folder(s) not in source.")
                _update_sync_state(entries, {}, set(), folders, subpath_filters, mode, box_dir, gdrive_dir, state_path, existing_state, log)
                return 0
        log.info("nothing to copy or delete.")
        if not dry_run:
            _update_sync_state(entries, {}, set(), folders, subpath_filters, mode, box_dir, gdrive_dir, state_path, existing_state, log)
        return 0

    total_bytes = sum(c[4] for c in copies)
    log.info(f"plan   : copy {len(copies)} file(s) ({fmt_size(total_bytes)}), delete {len(deletes)} file(s)")

    # Execute copies
    copied_ok: Dict[str, FileMeta] = {}
    errors: List[str] = []
    done_bytes = 0

    for idx, (direction, src, dst, rel, size, _) in enumerate(copies, start=1):
        prefix = "(dry-run) " if dry_run else ""
        pct = f"{(done_bytes / total_bytes * 100):.0f}%" if total_bytes > 0 else "100%"
        log.plain(f"  {prefix}[{idx}/{len(copies)} {pct:>4}] {direction:<19} {rel} ({fmt_size(size)})")
        if not dry_run:
            try:
                new_meta = copy_file_safe(src, dst)
                copied_ok[rel] = new_meta
            except OSError as exc:
                err_msg = f"failed to copy {rel}: {exc}"
                log.error(err_msg)
                errors.append(err_msg)
        done_bytes += size

    # Execute deletes (--mirror only)
    deleted_ok: set[str] = set()
    for idx, (dst, rel) in enumerate(deletes, start=1):
        prefix = "(dry-run) " if dry_run else ""
        log.plain(f"  {prefix}[DEL {idx}/{len(deletes)}] {rel}")
        if not dry_run:
            try:
                dst.unlink()
                deleted_ok.add(rel)
            except OSError as exc:
                err_msg = f"failed to delete {rel}: {exc}"
                log.error(err_msg)
                errors.append(err_msg)

    if mirror and not dry_run:
        dst_root = gdrive_dir if mode == "restore" else box_dir
        src_root = box_dir if mode == "restore" else gdrive_dir
        for folder in folders:
            for rel_dir in prune_empty_dirs(dst_root, src_root, folder, dst_root, subpath_filters):
                log.plain(f"  [RMDIR] {rel_dir}/")

    # Update sync state for all identical files
    if not dry_run:
        _update_sync_state(entries, copied_ok, deleted_ok, folders, subpath_filters, mode, box_dir, gdrive_dir, state_path, existing_state, log)

    # Final summary
    log.plain("")
    if dry_run:
        log.info(
            f"dry-run complete: would copy {len(copies)} file(s) ({fmt_size(total_bytes)}), "
            f"delete {len(deletes)}, keep {len(kept_newer)} newer, skip {len(conflicts)} conflict(s)."
        )
    else:
        log.info(
            f"done: copied {len(copied_ok)}/{len(copies)} file(s) ({fmt_size(done_bytes)}), "
            f"deleted {len(deleted_ok)}, kept {len(kept_newer)} newer, skipped {len(conflicts)} conflict(s), "
            f"errors {len(errors)}."
        )
    return 1 if errors else 0


def _in_scope(rel: str, folders: Sequence[str], subpath_filters: Sequence[str]) -> bool:
    if subpath_filters:
        return any(rel == f or rel.startswith(f + "/") for f in subpath_filters)
    return any(rel.startswith(f + "/") for f in folders)


def _update_sync_state(
    entries: Sequence[SyncEntry],
    copied_ok: Dict[str, FileMeta],
    deleted_ok: set[str],
    folders: Sequence[str],
    subpath_filters: Sequence[str],
    mode: str,
    box_dir: Path,
    gdrive_dir: Path,
    state_path: Path,
    existing_state: Dict[str, FileMeta],
    log: Logger,
) -> None:
    # Keep state for folders/subpaths NOT in this run; refresh entries in scope.
    merged = dict(existing_state)
    scanned_rels = {e.rel for e in entries}

    # Remove stale entries within the scanned scope that no longer exist on either side
    for rel in list(merged.keys()):
        if _in_scope(rel, folders, subpath_filters) and rel not in scanned_rels:
            del merged[rel]

    for e in entries:
        if e.rel in copied_ok:
            merged[e.rel] = copied_ok[e.rel]
        elif e.status == ST_SAME and e.box is not None:
            merged[e.rel] = e.box
        elif e.rel in deleted_ok:
            merged.pop(e.rel, None)

    try:
        save_state(state_path, mode, box_dir, gdrive_dir, merged)
        log.info(f"sync record: {state_path} ({len(merged)} identical files tracked)")
    except OSError as exc:
        log.warn(f"could not save sync record {state_path}: {exc}")


# =============================================================================
# Argument parsing & target resolution
# =============================================================================

def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog=os.path.basename(sys.argv[0]),
        description="Sync selected folders between Box and GoogleDriver on sweetHomeNAS.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        add_help=False,
    )
    parser.add_argument("positionals", nargs="*", help="[mode] [folder_or_path ...]")
    parser.add_argument("-l", "--list", action="store_true")
    parser.add_argument("-n", "--dry-run", action="store_true")
    parser.add_argument("-f", "--force", action="store_true")
    parser.add_argument("-m", "--mirror", action="store_true")
    parser.add_argument("--no-mirror", action="store_true")
    parser.add_argument("-y", "--yes", action="store_true")
    parser.add_argument("-c", "--checksum", action="store_true")
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("--no-text-diff", action="store_true")
    parser.add_argument("--no-excludes", action="store_true")
    parser.add_argument("--root", "--nas", dest="root", type=Path, default=None)
    parser.add_argument("--source", "--box", dest="source", type=Path, default=None)
    parser.add_argument("--target", "--gdrive", dest="target", type=Path, default=None)
    parser.add_argument("--mtime-window", type=float, default=2.0)
    parser.add_argument("--state-file", type=Path, default=None)
    parser.add_argument("--log", type=Path, default=None)
    parser.add_argument("-h", "--help", action="store_true")
    return parser.parse_intermixed_args(argv)


def resolve_mode_and_targets(
    positionals: Sequence[str],
) -> Tuple[str, List[str], List[str]]:
    """Split positionals into (mode, selected_folders, subpath_filters)."""
    pos = list(positionals)
    if pos and pos[0] in MODES:
        mode = pos.pop(0)
    else:
        mode = "restore"

    if not pos:
        return mode, list(SYNC_DIRS), []

    selected_folders: List[str] = []
    subpath_filters: List[str] = []
    sync_dir_set = set(SYNC_DIRS)

    has_subpath = False
    for raw in pos:
        cleaned = raw.strip("/")
        top = cleaned.split("/", 1)[0]
        if top not in sync_dir_set:
            raise ValueError(
                f"unknown mode or folder: '{raw}'\n"
                f"  valid modes  : {', '.join(MODES)}\n"
                f"  valid folders: {', '.join(SYNC_DIRS)}"
            )
        if top not in selected_folders:
            selected_folders.append(top)
        if "/" in cleaned:
            has_subpath = True
        subpath_filters.append(cleaned)

    if not has_subpath:
        subpath_filters = []

    return mode, selected_folders, subpath_filters


def resolve_side_dir(root_dir: Path, cli_override: Optional[Path], default_value: str) -> Path:
    """Resolve a source/target path: absolute paths are used as-is; relative paths join onto root_dir."""
    raw = cli_override if cli_override is not None else Path(default_value)
    expanded = raw.expanduser()
    return expanded if expanded.is_absolute() else (root_dir / expanded)


def validate_roots(nas_dir: Path, box_dir: Path, gdrive_dir: Path, log: Logger) -> bool:
    if not box_dir.is_dir():
        log.error(f"Box directory not found: {box_dir} (is {nas_dir} mounted?)")
        return False
    if not gdrive_dir.is_dir():
        log.error(f"GoogleDriver directory not found: {gdrive_dir} (is {nas_dir} mounted?)")
        return False

    # Guard against an empty/unmounted directory silently acting as source/dest
    existing_box_folders = [d for d in SYNC_DIRS if (box_dir / d).is_dir()]
    if not existing_box_folders:
        log.error(
            f"None of the synced folders exist under {box_dir}. "
            f"Check that {nas_dir} is properly mounted."
        )
        return False
    return True


# =============================================================================
# Main
# =============================================================================

def main(argv: Sequence[str]) -> int:
    args = parse_args(argv)
    if args.help:
        print(__doc__.strip())
        return 0

    log = Logger(args.log)
    try:
        try:
            mode, folders, subpath_filters = resolve_mode_and_targets(args.positionals)
        except ValueError as exc:
            log.error(str(exc))
            return 2

        if args.list:
            mode = "list"

        nas_dir = (args.root or Path(os.environ.get("SWEETHOME_NAS", DEFAULT_NAS_ROOT))).expanduser()
        box_dir = resolve_side_dir(nas_dir, args.source, DEFAULT_SOURCE_DIR)
        gdrive_dir = resolve_side_dir(nas_dir, args.target, DEFAULT_TARGET_DIR)
        state_path = (args.state_file or default_state_path()).expanduser()

        if mode == "list":
            return run_list(folders, nas_dir, box_dir, gdrive_dir, args.verbose, log)

        if not validate_roots(nas_dir, box_dir, gdrive_dir, log):
            return 1

        last_sync, existing_state = load_state(state_path)
        entries = build_comparison(
            folders=folders,
            subpath_filters=subpath_filters,
            box_dir=box_dir,
            gdrive_dir=gdrive_dir,
            state_files=existing_state,
            mtime_window=args.mtime_window,
            use_checksum=args.checksum,
            use_excludes=not args.no_excludes,
            log=log,
        )

        if mode == "check":
            return run_check(entries, folders, box_dir, gdrive_dir, last_sync, args.verbose, log)
        if mode == "diff":
            return run_diff(entries, box_dir, gdrive_dir, not args.no_text_diff, log)
        if mode == "restore":
            effective_mirror = not args.no_mirror
        elif mode == "backup":
            effective_mirror = args.mirror and not args.no_mirror
        else:
            effective_mirror = args.mirror

        return run_transfer(
            mode=mode,
            entries=entries,
            folders=folders,
            subpath_filters=subpath_filters,
            box_dir=box_dir,
            gdrive_dir=gdrive_dir,
            state_path=state_path,
            existing_state=existing_state,
            dry_run=args.dry_run,
            force=args.force,
            mirror=effective_mirror,
            yes=args.yes,
            verbose=args.verbose,
            log=log,
        )
    except KeyboardInterrupt:
        log.warn("interrupted by user.")
        return 130
    finally:
        log.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
