"""Shared configuration, locking, and pair binding for Bigcan_StudyNote -> Obsidian."""
import argparse
import fcntl
import json
import os
import sys
from pathlib import Path

DEFAULT_SOURCE = Path.home() / 'sweetHomeNAS/Justin_Study/Bigcan_StudyNote'
DEFAULT_VAULT = Path.home() / 'sweetHomeNAS/Justin_PC/KMD-JUSTIN_NOTE'
DEFAULT_STATE = Path('/media/justinl/data/Bigcan_StudyNote')
VAULT_SUBDIR = 'Bigcan_StudyNote'
REPORTS_SUBDIR = f'{VAULT_SUBDIR}/_Reports'

_lock_handle = None


def resolve_dir(key, default):
    return Path(os.environ.get(key, default)).expanduser().resolve()


source = resolve_dir('BSN_SOURCE', DEFAULT_SOURCE)
vault = resolve_dir('BSN_VAULT', DEFAULT_VAULT)
state = resolve_dir('BSN_STATE', DEFAULT_STATE)
reports = resolve_dir('BSN_REPORTS', vault / REPORTS_SUBDIR)
identity = {'source': str(source), 'vault': str(vault)}


def parser(description):
    help_text = f"""No exports needed for Justin's default setup. Optional overrides:
  export BSN_SOURCE="/path/to/Bigcan_StudyNote"
  export BSN_VAULT="/path/to/obsidian-vault"
  export BSN_STATE="/path/to/private-state"
  export BSN_REPORTS="/path/to/reports-folder"
Defaults:
  BSN_SOURCE   {DEFAULT_SOURCE}
  BSN_VAULT    {DEFAULT_VAULT}
  BSN_STATE    {DEFAULT_STATE}
  BSN_REPORTS  <BSN_VAULT>/{REPORTS_SUBDIR} (falls back to <BSN_STATE>/reports if vault offline)
Use --check to verify paths without writing. Use a separate BSN_STATE per pair."""
    cli = argparse.ArgumentParser(
        description=description,
        epilog=help_text,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cli.add_argument(
        '--check',
        action='store_true',
        help='Check required paths and exit without writing',
    )
    return cli


def check_paths(require_state=False):
    data_files = sorted(source.glob('data-*.js')) if source.is_dir() else []
    checks = [
        (source, source.is_dir()),
        (source / 'meta.js', (source / 'meta.js').is_file()),
        (source / 'data-*.js', bool(data_files)),
        (vault, vault.is_dir()),
        (vault / '.obsidian', (vault / '.obsidian').is_dir()),
        (state, state.is_dir() if require_state else (state.is_dir() or state.parent.is_dir())),
    ]
    if require_state:
        checks.append((state / 'state.sqlite', (state / 'state.sqlite').is_file()))
    for path, ok in checks:
        print('OK' if ok else 'MISSING', path)
    if data_files:
        print(f'Source shards: {len(data_files)} ({data_files[0].name} .. {data_files[-1].name})')
    sys.exit(0 if all(ok for _, ok in checks) else 1)


def start(pilot=False, offline=False):
    global _lock_handle
    os.umask(0o077)
    if not (source / 'meta.js').is_file():
        sys.exit(f'Missing Bigcan_StudyNote source (meta.js) at {source}')
    if not list(source.glob('data-*.js')):
        sys.exit(f'Missing data-*.js files in {source}')
    if not offline and not pilot and not (vault / '.obsidian').is_dir():
        sys.exit(f'Check vault mount and .obsidian at {vault}')

    state.mkdir(parents=True, exist_ok=True)
    _lock_handle = open(state / '.sync.lock', 'a')
    try:
        fcntl.flock(_lock_handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit('Another Bigcan_StudyNote sync is already running.')

    if not pilot:
        pair_file = state / 'pair.json'
        if pair_file.exists():
            if json.loads(pair_file.read_text(encoding='utf-8')) != identity:
                sys.exit(
                    f'State directory {state} is bound to a different source/vault pair. '
                    'Use a separate BSN_STATE directory.'
                )
        else:
            pair_file.write_text(json.dumps(identity, indent=2) + '\n', encoding='utf-8')
