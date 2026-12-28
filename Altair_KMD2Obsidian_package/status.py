"""Read-only status summary for Altair KMD -> Obsidian."""
import json
import sqlite3
import sys
import settings

parser = settings.parser(__doc__)
args = parser.parse_args()
settings.configure(args)
if args.check:
    settings.check_paths(require_state=True)

groups = settings.discover_groups(settings.source)
print('Source:', settings.source)
print(f'Discovered groups ({len(groups)}):', ', '.join(n for n, _ in groups) or '(none)')
print('Vault target:', settings.vault / settings.subdir)
print('Vault reachable:', (settings.vault / '.obsidian').is_dir())
print('State:', settings.state)
print('Reports:', settings.reports)

db_path = settings.state / 'state.sqlite'
if not db_path.is_file():
    print('State DB: not initialized yet (run sync.py --dry-run or sync.py)')
    sys.exit(0)

with sqlite3.connect(f'file:{db_path}?mode=ro', uri=True) as con:
    active_docs = con.execute("select count(*) from files where kind='doc' and status='active'").fetchone()[0]
    missing_docs = con.execute("select count(*) from files where kind='doc' and status='missing'").fetchone()[0]
    active_assets = con.execute("select count(*) from files where kind='asset' and status='active'").fetchone()[0]
    last_run = con.execute(
        'select started_at,mode,active_docs,active_assets,groups_json from runs order by id desc limit 1'
    ).fetchone()

print(f'Tracked Markdown: {active_docs} active, {missing_docs} deleted/missing')
print(f'Tracked web images: {active_assets} active')
if last_run:
    glist = json.loads(last_run[4]) if last_run[4] else []
    print(f'Last sync: {last_run[0]} ({last_run[1]}) · docs={last_run[2]} · images={last_run[3]} · groups={len(glist)}')
conflicts = list((settings.state / 'conflicts').glob('*')) if (settings.state / 'conflicts').is_dir() else []
print('Conflict files in state/conflicts/:', len(conflicts))
