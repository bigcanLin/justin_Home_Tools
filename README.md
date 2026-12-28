# justin_Home_Tools

Personal home-system scripts and Obsidian migration/sync tools (`~/jhs`).

## Tools Overview

| Tool | Purpose | Source → Target | State / Reports |
| --- | --- | --- | --- |
| [`evernote2Obsidian_package/`](evernote2Obsidian_package/README.md) | Incremental Evernote backup SQLite → Obsidian Markdown | `/media/justinl/data/evernote/en_backup.db` → `~/sweetHomeNAS/Justin_PC/KMD-JUSTIN_NOTE/Evernote/` | State: `/media/justinl/data/evernote/` · Reports: `Evernote/_Reports/` |
| [`Bigcan_StudyNote2Obsidian_package/`](Bigcan_StudyNote2Obsidian_package/README.md) | Incremental `Bigcan_StudyNote` git backup (`meta.js` + `data-*.js`) → Obsidian Markdown | `~/sweetHomeNAS/Justin_Study/Bigcan_StudyNote/` → `~/sweetHomeNAS/Justin_PC/KMD-JUSTIN_NOTE/Bigcan_StudyNote/` | State: `/media/justinl/data/Bigcan_StudyNote/` · Reports: `Bigcan_StudyNote/_Reports/` |
| [`Altair_KMD2Obsidian_package/`](Altair_KMD2Obsidian_package/README.md) | Incremental `~/Perforce/KMD-*` Markdown & web images → Obsidian Markdown + `_Index.md` MOCs | `~/Perforce/KMD-*` → `~/sweetHomeNAS/Justin_PC/KMD-JUSTIN_NOTE/KMD-Altair/` | State: `/media/justinl/data/KMD-Altair/` · Reports: `KMD-Altair/_Reports/` |
| [`nasTools-sync_box_gdrive.py`](nasTools-sync_box_gdrive.py) | Sync 10 aligned folders between Box and GoogleDriver on `sweetHomeNAS` | `~/sweetHomeNAS/Box` ↔ `~/sweetHomeNAS/GoogleDriver` | State: `~/.local/state/sync_box_gdrive/state.json` |

---

## 1. Evernote → Obsidian (`evernote2Obsidian_package`)

Converts a local `evernote-backup` SQLite database into Obsidian notes with incremental tracking, local-edit conflict protection, and deletion review reports (never auto-deletes Obsidian notes).

**Dependencies:** `evernote3==1.25.14`, `beautifulsoup4` (installed in `~/jvenv` and `/usr/bin/python3`; `evernote-backup` CLI in `~/.local/bin/`).

```bash
cd ~/jhs/evernote2Obsidian_package
python3 incremental.py --check                                        # verify paths & NAS mount
evernote-backup sync -d /media/justinl/data/evernote/en_backup.db     # pull latest Evernote changes (skip if already synced)
python3 incremental.py --dry-run                                      # preview changes -> Evernote/_Reports/
python3 incremental.py                                                # apply incremental updates
python3 status.py                                                     # summary of baseline & vault status
python3 test_incremental.py                                           # run isolated self-test
```

See [`evernote2Obsidian_package/README.md`](evernote2Obsidian_package/README.md) for full backup, conflict, and fresh-import instructions.

---

## 2. Bigcan_StudyNote → Obsidian (`Bigcan_StudyNote2Obsidian_package`)

Converts the `Bigcan_StudyNote` git repository (`meta.js` + `data-*.js` + base64 images) into Obsidian Cornell-note Markdown with native `[[...]]` wikilinks, per-note resumable incremental sync, category/schema drift detection, and alignment reports (never auto-deletes Obsidian notes).

**Dependencies:** Python 3 standard library only (no pip packages required).

```bash
cd ~/jhs/Bigcan_StudyNote2Obsidian_package
python3 sync.py --check                                               # verify paths & NAS mount
python3 sync.py --pull --dry-run                                      # git pull --ff-only + preview -> Bigcan_StudyNote/_Reports/
python3 sync.py                                                       # apply only added/updated/renamed/moved entries
python3 status.py                                                     # summary of tracked notes & last git commit
python3 test_sync.py                                                  # run isolated self-test
```

*(If you already ran `git pull` manually in `~/sweetHomeNAS/Justin_Study/Bigcan_StudyNote`, omit `--pull` and run `python3 sync.py --dry-run` then `python3 sync.py`.)*

See [`Bigcan_StudyNote2Obsidian_package/README.md`](Bigcan_StudyNote2Obsidian_package/README.md) for full details on reports, conflict handling, and schema checks.

---

## 3. Altair KMD → Obsidian (`Altair_KMD2Obsidian_package`)

Incrementally syncs all `KMD-*` Markdown folders and web-renderable images (`.png`, `.jpg`, `.jpeg`, `.gif`, `.svg`, `.webp`, `.bmp`) from Perforce into Obsidian (`KMD-Altair/`), prepends minimal YAML frontmatter when missing, generates `_Index.md` MOC navigation pages, skips `.wmf`/`.emf`, protects local Obsidian edits, and never auto-deletes. Supports custom source/target paths via CLI flags (`--source`, `--vault`, `--subdir`, `--state`, `--reports`) or `KMD_*` environment variables.

**Dependencies:** Python 3 standard library only (no pip packages required).

```bash
cd ~/jhs/Altair_KMD2Obsidian_package
python3 sync.py --check                                               # verify paths, KMD-* groups & NAS mount
python3 sync.py --dry-run                                             # preview changes -> KMD-Altair/_Reports/
python3 sync.py                                                       # apply incremental updates + refresh _Index.md
python3 status.py                                                     # summary of tracked docs, images & groups
python3 test_sync.py                                                  # run isolated self-test
```

See [`Altair_KMD2Obsidian_package/README.md`](Altair_KMD2Obsidian_package/README.md) for custom source/target path examples and `--include-groups` / `--exclude-groups` options.

---

## 4. NAS Box ↔ GoogleDriver Sync (`nasTools-sync_box_gdrive.py`)

Syncs 10 aligned folders (`2M`, `Bigcan_Document`, `Bigcan_Home`, `Bigcan_Notes`, `Justin_eBook`, `Justin_InRead`, `Justin_Music`, `Justin_References`, `Justin_StudyNote`, `bigcanWorkSpace`) between `~/sweetHomeNAS/Box` and `~/sweetHomeNAS/GoogleDriver`. Keeps newer destination files by default, tracks sync state in `~/.local/state/sync_box_gdrive/state.json` to flag conflicts, and asks for `yes` confirmation before deletes or forced overwrites.

**Dependencies:** Python 3 standard library only.

### Modes
- `list` (`-l`) — Read-only: show aligned folders (add `-v` to include unaligned folders).
- `check` — Read-only: per-folder summary table and differing files.
- `diff` — Read-only: detailed timestamp/size diffs plus unified text diff for small UTF-8 files (≤ 256 KB).
- `restore` *(default)* — `Box → GoogleDriver` (mirror by default; asks `yes` before deleting extra files; use `--no-mirror` to skip deletes).
- `backup` — `GoogleDriver → Box` (never deletes in Box unless `--mirror` is passed).
- `sync` — Bidirectional `Box ↔ GoogleDriver` (newest wins, never deletes, skips & warns on conflicts).

### Common Commands

```bash
cd ~/jhs
./nasTools-sync_box_gdrive.py list                                    # list aligned folders
./nasTools-sync_box_gdrive.py list -v                                 # also show unaligned folders
./nasTools-sync_box_gdrive.py check                                   # read-only summary across all 10 folders
./nasTools-sync_box_gdrive.py check Bigcan_Home                       # check one folder
./nasTools-sync_box_gdrive.py diff Bigcan_Home                        # detailed diff for one folder
./nasTools-sync_box_gdrive.py -n                                      # preview default restore (Box -> GoogleDriver, mirror)
./nasTools-sync_box_gdrive.py                                         # run default restore (asks 'yes' before deletes)
./nasTools-sync_box_gdrive.py restore --no-mirror                     # copy Box -> GoogleDriver without deletes
./nasTools-sync_box_gdrive.py backup -n                               # preview backup (GoogleDriver -> Box)
./nasTools-sync_box_gdrive.py sync -n                                 # preview two-way newest-wins sync
./nasTools-sync_box_gdrive.py check -c                                # verify same-size files with SHA-256 (slower on NAS)
```
