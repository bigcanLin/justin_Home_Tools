"""Shared configuration for one backup/vault pair per state directory."""
import argparse, fcntl, json, os, sqlite3, sys
from pathlib import Path

def directory(key, default):
    return Path(os.environ.get(key,default)).expanduser().resolve()

DEFAULT_DB=Path('/media/justinl/data/evernote/en_backup.db')
DEFAULT_VAULT=Path.home()/'sweetHomeNAS/Justin_PC/KMD-JUSTIN_NOTE'
database=directory('EN_DB',DEFAULT_DB)
vault=directory('EN_VAULT',DEFAULT_VAULT)
state=directory('EN_STATE',database.parent)
reports=directory('EN_REPORTS',vault/'Evernote/_Reports')
identity=dict(database=str(database),vault=str(vault))

def parser(description):
    help_text=f"""No exports needed for the existing import. Optional overrides for a different pair:
  export EN_DB="/path/to/en_backup.db"
  export EN_VAULT="/path/to/existing-vault"
  export EN_STATE="/path/to/separate-state"
  export EN_REPORTS="/path/to/reports-folder"
Defaults:
  EN_DB       {DEFAULT_DB}
  EN_VAULT    {DEFAULT_VAULT}
  EN_STATE    directory containing EN_DB
  EN_REPORTS  <EN_VAULT>/Evernote/_Reports (falls back to <EN_STATE>/reports if vault offline)
Use --check to see effective paths. The vault must contain .obsidian.
Use a separate state directory for each pair."""
    cli=argparse.ArgumentParser(description=description,epilog=help_text,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument('--check',action='store_true',help='Check required paths and exit without writing')
    return cli

def check_paths(existing=False):
    checks=[(database,database.is_file()),(vault,vault.is_dir()),
            (vault/'.obsidian',(vault/'.obsidian').is_dir()),(state,state.is_dir())]
    if existing:
        checks.append((vault/'Evernote',(vault/'Evernote').is_dir()))
        checks.extend((state/name,(state/name).is_file()) for name in
                      ('migration.jsonl','initial-rows.json','incremental.sqlite'))
    for path,ok in checks:
        print('OK' if ok else 'MISSING',path)
    sys.exit(0 if all(ok for _,ok in checks) else 1)

def connect():
    return sqlite3.connect(database.as_uri()+'?mode=ro', uri=True)

def start(pilot=False, existing=False, offline=False):
    global lock
    os.umask(0o077)
    if not database.is_file(): sys.exit(f'Missing database {database}')
    if not offline and not pilot and not (vault/'.obsidian').is_dir(): sys.exit(f'Check vault mount and .obsidian at {vault}')
    if existing:
        if not offline and not (vault/'Evernote').is_dir(): sys.exit(f'Missing import folder {vault / "Evernote"}')
        for name in ('initial-rows.json','migration.jsonl'):
            if not (state/name).is_file(): sys.exit(f'Missing import state {state/name}')
    else:
        state.mkdir(parents=True,exist_ok=True)
    os.chdir(state)
    lock=open('.incremental.lock','a')
    try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError: sys.exit('Another migration or baseline is running.')
    config=Path('pair.json')
    if config.exists():
        if json.loads(config.read_text())!=identity: sys.exit('Use a separate EN_STATE directory for this pair.')
    elif Path('initial-rows.json').exists():
        if database!=DEFAULT_DB or state!=database.parent or vault!=DEFAULT_VAULT:
            sys.exit('Unrecognized legacy state. Use a new EN_STATE directory.')
        return 10929
    else:
        config.write_text(json.dumps(identity))
    if Path('active.json').exists(): return len(json.loads(Path('active.json').read_text()))
