"""Read-only status summary for Bigcan_StudyNote -> Obsidian."""
import sqlite3
import sys
import settings
import source as src

args = settings.parser(__doc__).parse_args()
if args.check:
    settings.check_paths(require_state=True)

ginfo = src.git_info(settings.source)
print('Source:', settings.source)
if ginfo['is_git']:
    print(f"Git: {ginfo['branch']} @ {ginfo['commit']}" + (' (dirty)' if ginfo['dirty'] else ''))
print('Vault:', settings.vault / settings.VAULT_SUBDIR)
print('Vault reachable:', (settings.vault / '.obsidian').is_dir())
print('State:', settings.state)

db_path = settings.state / 'state.sqlite'
if not db_path.is_file():
    print('State DB: not initialized yet (run sync.py --dry-run or sync.py)')
    sys.exit(0)

with sqlite3.connect(f'file:{db_path}?mode=ro', uri=True) as con:
    active = con.execute("select count(*) from notes where status='active'").fetchone()[0]
    missing = con.execute("select count(*) from notes where status='missing'").fetchone()[0]
    last_run = con.execute(
        'select started_at,mode,git_commit,exported_date,active_count from runs order by id desc limit 1'
    ).fetchone()

print(f'Tracked notes: {active} active, {missing} deleted/missing')
if last_run:
    print(
        f'Last sync: {last_run[0]} ({last_run[1]}) · git={last_run[2] or "—"} '
        f'· exportedDate={last_run[3] or "—"} · active={last_run[4]}'
    )
conflicts = list((settings.state / 'conflicts').glob('*.md')) if (settings.state / 'conflicts').is_dir() else []
print('Conflict files in state/conflicts/:', len(conflicts))
