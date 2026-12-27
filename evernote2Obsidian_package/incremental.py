"""Run after evernote-backup sync completes. Only use trusted local backups."""
import hashlib, json, os, sqlite3, subprocess, sys, uuid
from pathlib import Path
import migrate as m
import settings, shutil, changes, reporting

def digest(data):
    return hashlib.sha256(data).hexdigest()

def main():
    parser=settings.parser(__doc__)
    parser.add_argument('--dry-run',action='store_true',help='Write a dated Markdown preview under Evernote/_Reports (or EN_STATE/reports if offline) without changing notes or the index')
    parser.add_argument('--init',action='store_true',help='Record original vault checksums only')
    args=parser.parse_args()
    if args.check: settings.check_paths(existing=True)
    if args.init and args.dry_run: parser.error('Choose --init or --dry-run')
    if args.init: return run(args,None)
    os.umask(0o077)
    if not settings.state.is_dir(): sys.exit('Missing state directory')
    report=reporting.Report('preview' if args.dry_run else 'conversion')
    try:
        result=run(args,report)
    except BaseException as exc:
        report.finish(str(exc) or type(exc).__name__)
        raise
    report.finish()
    return result

def run(args,report):
    expected=settings.start(existing=True,offline=args.dry_run)
    if not expected: sys.exit('Run migrate.py first.')
    if shutil.which('tmux') and subprocess.run(['tmux','has-session','-t','=evernote_import'],stderr=subprocess.DEVNULL).returncode==0:
        sys.exit('Initial migration still running. Wait for completion.')
    root=settings.vault
    if not args.dry_run and (not (root/'.obsidian').is_dir() or not (root/'Evernote').is_dir()):
        sys.exit('Vault unavailable')
    inode,original=json.loads(Path('initial-rows.json').read_text())
    if settings.database.stat().st_ino!=inode:
        sys.exit('Database replaced. Row IDs cannot be trusted.')
    old={r['id']:r['path'] for r in map(json.loads,open('migration.jsonl'))}
    if len(old)!=expected or not old.keys()<=original.keys():
        sys.exit('Initial import incomplete or inconsistent')
    db=settings.connect()
    db.execute('begin')
    source=reporting.metadata(db)
    rows={g:x[0] for g,x in source.items()}
    if Path('active.json').exists() and old!=json.loads(Path('active.json').read_text()):
        sys.exit('Incomplete initial path mapping')
    if not args.init and not Path('incremental.sqlite').exists():
        sys.exit('Run incremental.py --init before syncing.')
    state=sqlite3.connect('file:incremental.sqlite?mode=ro' if args.dry_run else 'incremental.sqlite',uri=True)
    if args.init: state.execute('create table if not exists saved(g text primary key, version integer, path text, checksum text)')
    saved={g:(v,p,h) for g,v,p,h in state.execute('select * from saved')}
    folders={g:Path('Evernote/Notebooks',*([m.clean(s)] if s else []),m.clean(n))
             for g,n,s in db.execute('select guid,name,stack from notebooks')}
    if args.init:
        if rows!=original:
            sys.exit('Backup changed before initialization. Restore the initial snapshot before indexing.')
        if args.dry_run: return
        for i,(g,path) in enumerate(old.items(),1):
            if g in saved: continue
            data=(root/(path+'.md')).read_bytes()
            if f'evernote_guid: "{g}"'.encode() not in data.split(b'\n---\n',1)[0]:
                sys.exit('Unexpected note at '+path)
            state.execute('insert into saved values (?,?,?,?)',(g,original[g],path,digest(data)))
            if i%100==0:
                state.commit()
                print('Indexed',i)
        state.commit()
        if not changes.previous(state):
            changes.remember(state,{g:('active',title,b,str(folders.get(b,Path('Evernote/Unfiled'))))
                                    for g,(_,title,b,active) in source.items() if active and g in old})
        print('Baseline ready',len(old))
        return
    if not old.keys()<=saved.keys(): sys.exit('Finish --init first.')
    paths=old.copy()
    paths.update({g:x[1] for g,x in saved.items()})
    m.paths=paths
    history=changes.previous(state)
    queue,proposed=changes.compare(source,folders,saved,original,paths,history,report)
    if args.dry_run:
        for g in queue: report.notes[g]['result']='Preview'
        return
    conflicts=0
    for g in queue:
        item=report.notes[g]
        item['result']='Failed'
        target=root/(paths[g]+'.md')
        expected=saved[g][2] if g in saved else None
        pending={}
        def collect(path,data):
            pending[root/path]=data
        m.save=collect
        raw=db.execute('select raw_note from notes where guid=?',(g,)).fetchone()[0]
        item['files'],item['warnings']=m.convert(g,raw)
        md=pending.pop(target)
        for p,data in list(pending.items()):
            if p.exists() and p.read_bytes()!=data:
                alt=p.with_name(digest(data)[:16]+'-'+p.name)
                md=md.replace(str(p.relative_to(root)).encode(),str(alt.relative_to(root)).encode())
                del pending[p]
                pending[alt]=data
        for p,data in pending.items():
            p.parent.mkdir(parents=True,exist_ok=True)
            if p.exists():
                if p.read_bytes()!=data: raise FileExistsError(p)
            else:
                with p.open('xb') as f: f.write(data)
        current=target.read_bytes() if target.exists() else None
        if current!=md:
            if (current is None and (g in old or g in saved)) or (current is not None and digest(current)!=expected):
                folder=Path('conflicts')
                folder.mkdir(exist_ok=True)
                (folder/(g+'-'+digest(md)[:16]+'.md')).write_bytes(md)
                item['result']='Conflict'
                item['extra']=str(folder/(g+'-'+digest(md)[:16]+'.md'))
                if g in history: proposed[g]=history[g]
                else: proposed.pop(g,None)
                print('Conflict, original preserved',g)
                conflicts+=1
                continue
            target.parent.mkdir(parents=True,exist_ok=True)
            if current is None:
                with target.open('xb') as f: f.write(md)
            else:
                folder=Path('prior-versions')/g
                folder.mkdir(parents=True,exist_ok=True)
                (folder/(expected+'.md')).write_bytes(current)
                tmp=target.with_name(uuid.uuid4().hex+'.partial')
                tmp.write_bytes(md)
                if target.read_bytes()!=current:
                    tmp.unlink()
                    raise RuntimeError('Concurrent edit '+g)
                tmp.replace(target)
        with state:
            state.execute('insert or replace into saved values (?,?,?,?)',(g,rows[g],paths[g],digest(md)))
        item['result']='Already identical' if current==md else ('Created' if current is None else 'Replaced')
    changes.remember(state,proposed)
    print('Processed',len(queue),'Conflicts',conflicts)
    return 1 if conflicts else 0

if __name__=='__main__':
    sys.exit(main())
