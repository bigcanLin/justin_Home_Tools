"""Report the initial import and baseline without changing either."""
import json, sqlite3, sys
from settings import state, vault, database, parser, check_paths, DEFAULT_DB

if parser(__doc__).parse_args().check:
    check_paths(existing=True)

report=state/'migration.jsonl'
if not report.is_file(): sys.exit('No initial migration report in '+str(state))
records={}
with report.open() as f:
    for line in f:
        row=json.loads(line)
        records[row['id']]=row
active=state/'active.json'
if active.exists():
    total=len(json.loads(active.read_text()))
elif database==DEFAULT_DB and state==database.parent:
    total=10929
else:
    sys.exit('Missing active.json')
print(f'Initial import: {len(records)}/{total}, remaining {total-len(records)}')
print('Initial attachments:',sum(r['attachments'] for r in records.values()))
print('Notes with warnings:',sum(bool(r['warnings']) for r in records.values()))
index=state/'incremental.sqlite'
count=0
if index.exists():
    with sqlite3.connect(index.as_uri()+'?mode=ro',uri=True) as con:
        count=len(records.keys() & {g for g, in con.execute('select g from saved')})
print(f'Initial notes indexed: {count}/{total}')
print('Vault reachable:',(vault/'.obsidian').is_dir())
