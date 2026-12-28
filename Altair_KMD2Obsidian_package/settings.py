"""Shared configuration, CLI/env overrides, locking, and pair binding for Altair KMD -> Obsidian."""
import argparse
import fcntl
import json
import os
import sys
from pathlib import Path

DEFAULT_SOURCE = Path.home() / 'Perforce'
DEFAULT_VAULT = Path.home() / 'sweetHomeNAS/Justin_PC/KMD-JUSTIN_NOTE'
DEFAULT_SUBDIR = 'KMD-Altair'
DEFAULT_STATE = Path('/media/justinl/data/KMD-Altair')

source = DEFAULT_SOURCE.expanduser().resolve()
vault = DEFAULT_VAULT.expanduser().resolve()
subdir = DEFAULT_SUBDIR
state = DEFAULT_STATE.expanduser().resolve()
reports = vault / subdir / '_Reports'
reports_explicit = False

_lock_handle = None


def _resolve(value):
    return Path(value).expanduser().resolve()


def _clean_subdir(value):
    cleaned = str(value or DEFAULT_SUBDIR).strip().strip('/')
    if not cleaned or '..' in Path(cleaned).parts:
        sys.exit(f'Invalid vault subdir: {value!r}')
    return cleaned


def parser(description):
    help_text = f"""No exports needed for Justin's default setup.
Override paths via CLI flags or environment variables:
  --source  / KMD_SOURCE   (default: {DEFAULT_SOURCE})
  --vault   / KMD_VAULT    (default: {DEFAULT_VAULT})
  --subdir  / KMD_SUBDIR   (default: {DEFAULT_SUBDIR})
  --state   / KMD_STATE    (default: {DEFAULT_STATE})
  --reports / KMD_REPORTS  (default: <vault>/<subdir>/_Reports; falls back to <state>/reports if offline)
Use --check to verify paths without writing. Use a separate --state / KMD_STATE per source/vault pair."""
    cli = argparse.ArgumentParser(
        description=description,
        epilog=help_text,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cli.add_argument('--source', help='Source root containing KMD-* folders (or a single KMD-* folder)')
    cli.add_argument('--vault', help='Target Obsidian vault root (must contain .obsidian)')
    cli.add_argument('--subdir', help='Target subfolder inside the Obsidian vault (default: KMD-Altair)')
    cli.add_argument('--state', help='Private state directory for state.sqlite, conflicts, and prior-versions')
    cli.add_argument('--reports', help='Optional override directory for dated Markdown reports')
    cli.add_argument('--check', action='store_true', help='Check required paths and exit without writing')
    return cli


def configure(args):
    """Apply CLI flags > environment variables > defaults."""
    global source, vault, subdir, state, reports, reports_explicit
    src_val = args.source or os.environ.get('KMD_SOURCE') or DEFAULT_SOURCE
    vault_val = args.vault or os.environ.get('KMD_VAULT') or DEFAULT_VAULT
    subdir_val = args.subdir or os.environ.get('KMD_SUBDIR') or DEFAULT_SUBDIR
    state_val = args.state or os.environ.get('KMD_STATE') or DEFAULT_STATE
    rep_val = args.reports or os.environ.get('KMD_REPORTS')

    source = _resolve(src_val)
    vault = _resolve(vault_val)
    subdir = _clean_subdir(subdir_val)
    state = _resolve(state_val)
    reports_explicit = bool(rep_val)
    reports = _resolve(rep_val) if rep_val else (vault / subdir / '_Reports')


def identity():
    return {'source': str(source), 'vault': str(vault), 'subdir': subdir}


def reports_subdir():
    return f'{subdir}/_Reports'


def discover_groups(src_root=None):
    """Return list of (group_name, path) tuples for all KMD-* folders under src_root."""
    root = Path(src_root or source)
    if not root.is_dir():
        return []
    kmd_dirs = sorted(p for p in root.glob('KMD-*') if p.is_dir())
    if kmd_dirs:
        return [(p.name, p) for p in kmd_dirs]
    # Allow pointing --source directly at a single KMD folder
    if any(root.rglob('*.md')):
        return [(root.name, root)]
    return []


def check_paths(require_state=False):
    groups = discover_groups(source)
    checks = [
        (source, source.is_dir()),
        (f'{source}/KMD-*', bool(groups)),
        (vault, vault.is_dir()),
        (vault / '.obsidian', (vault / '.obsidian').is_dir()),
        (state, state.is_dir() if require_state else (state.is_dir() or state.parent.is_dir())),
    ]
    if require_state:
        checks.append((state / 'state.sqlite', (state / 'state.sqlite').is_file()))
    for path, ok in checks:
        print('OK' if ok else 'MISSING', path)
    if groups:
        print(f'Discovered groups ({len(groups)}): ' + ', '.join(name for name, _ in groups))
    print(f'Target vault folder: {vault / subdir}')
    print(f'Reports folder: {reports}')
    sys.exit(0 if all(ok for _, ok in checks) else 1)


def start(pilot=False, offline=False):
    global _lock_handle
    os.umask(0o077)
    if not source.is_dir():
        sys.exit(f'Missing source directory: {source}')
    if not discover_groups(source):
        sys.exit(f'No KMD-* folders (or Markdown files) found under {source}')
    if not offline and not pilot and not (vault / '.obsidian').is_dir():
        sys.exit(f'Check vault mount and .obsidian at {vault}')

    state.mkdir(parents=True, exist_ok=True)
    _lock_handle = open(state / '.sync.lock', 'a')
    try:
        fcntl.flock(_lock_handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit('Another Altair_KMD sync is already running.')

    if not pilot:
        pair_file = state / 'pair.json'
        ident = identity()
        if pair_file.exists():
            if json.loads(pair_file.read_text(encoding='utf-8')) != ident:
                sys.exit(
                    f'State directory {state} is bound to a different source/vault/subdir pair. '
                    'Use a separate --state / KMD_STATE directory.'
                )
        else:
            pair_file.write_text(json.dumps(ident, indent=2) + '\n', encoding='utf-8')
