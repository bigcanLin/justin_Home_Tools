"""Compare saved notes with a consistent local backup snapshot."""
from pathlib import Path
import migrate as m

def previous(state):
    if state.execute("select 1 from sqlite_master where name='observed'").fetchone():
        return {g:(status,t,b,f) for g,status,t,b,f in state.execute('select * from observed')}
    return {}

def remember(state,history):
    with state:
        state.execute('create table if not exists observed(g text primary key,status text,title text,book text,folder text)')
        state.executemany('insert or replace into observed values (?,?,?,?,?)',
                          ((g,*record) for g,record in history.items()))

def compare(source,folders,saved,original,paths,history,report):
    queue=[]
    proposed={}
    used={p.casefold() for p in paths.values()}
    report.active=sum(bool(x[3]) for x in source.values())
    if not history:
        report.info.append('First comparison uses the original filenames and folders. Earlier titles and notebook IDs were not recorded. Folder changes may be moves or notebook renames.')
    for g in sorted(saved.keys()|source.keys()):
        prior=history.get(g)
        if not prior and g in saved:
            p=Path(paths[g])
            prior=('active',p.name.removesuffix(' - '+g),None,str(p.parent))
        if g not in source or not source[g][3]:
            if g not in saved: continue
            status='missing' if g not in source else 'trash'
            proposed[g]=(status,*prior[1:])
            if prior[0]!=status:
                report.add(g,['Missing' if status=='missing' else 'Trashed'],prior[1],
                           paths[g],prior[3],result='Preserved')
            continue
        version,title,book,_=source[g]
        folder=folders.get(book,Path('Evernote/Unfiled'))
        proposed[g]=('active',title,book,str(folder))
        events=[]
        details=[]
        if g not in saved:
            events.append('Restored' if g in original else 'Added')
            candidate=str(folder/m.clean(title))
            if candidate.casefold() in used: candidate+=' - '+g
            if candidate.casefold() in used: raise ValueError('Duplicate path '+candidate)
            paths[g]=candidate
            used.add(candidate.casefold())
        else:
            status,oldtitle,oldbook,oldfolder=prior
            if status!='active': events.append('Restored')
            if version!=saved[g][0]: events.append('Updated')
            if (oldtitle!=title if g in history else oldtitle!=m.clean(title)):
                events.append('Renamed')
                details.append(oldtitle+' → '+title)
            if g in history and oldbook!=book:
                events.append('Moved')
            elif oldfolder!=str(folder):
                events.append('Folder changed')
            if oldfolder!=str(folder): details.append(oldfolder+' → '+str(folder))
            elif 'Moved' in events: details.append(str(oldbook)+' → '+str(book))
        if events:
            queue.append(g)
            report.add(g,events,title,paths[g],'; '.join(details) or str(folder))
    report.info.append(f'Active notes without detected changes {report.active-len(queue)}. Conversion candidates {len(queue)}.')
    return queue,proposed
