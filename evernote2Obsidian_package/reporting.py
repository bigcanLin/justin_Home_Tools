"""Private, dated Markdown reports for local Evernote imports."""
from collections import Counter
from datetime import datetime
from pathlib import Path
import os, re
import settings

def cell(value):
    text=' '.join(str(value).splitlines()).replace('|','&#124;').replace('`','ˋ')
    return '`'+text+'`' if text else '—'

def deletion_review(notes):
    groups={}
    for guid,row in notes.items():
        if not {'Missing','Trashed'}.intersection(row['events']):
            continue
        relative=Path(row['path']+'.md')
        title=relative.stem.removesuffix(' - '+guid)
        date='—'
        status='Unverified'
        try:
            with (settings.vault/relative).open('rb') as stream:
                header=stream.read(65536).decode('utf-8',errors='replace').split('\n---\n',1)[0]
            if f'evernote_guid: "{guid}"' in header.splitlines():
                status='✅ Preserved'
                match=re.search(r'^updated:\s*["\x27]?(\d{4}-\d{2}-\d{2})',header,re.M)
                if match: date=match[1]
        except FileNotFoundError:
            status='Path unavailable'
        except OSError:
            pass
        if len(title)>45:
            title=(title.split('=',1)[0]+'=' if '=' in title[:40] else title[:40])+'…'
        groups.setdefault(str(relative.parent),[]).append((date,title,status))
    if not groups: return []
    lines=['### Deleted notes for your review','',
           'These notes are in Evernote Trash or missing from the backup. No Obsidian notes were deleted.','']
    for folder,items in sorted(groups.items()):
        lines+=['| # | Note title | Last updated | Obsidian |','|---:|---|---|---|']
        for i,(date,title,status) in enumerate(sorted(items),1):
            lines.append(f'| {i} | {cell(title)} | {date} | {status} |')
        lines+=['',f'Folder {cell(folder+"/")}','']
    return lines

class Report:
    def __init__(self, mode):
        self.mode=mode
        self.start=datetime.now().astimezone()
        if mode=='pilot':
            folder=settings.state/'reports'
        elif os.environ.get('EN_REPORTS'):
            folder=settings.reports
        elif (settings.vault/'.obsidian').is_dir():
            folder=settings.reports
        else:
            folder=settings.state/'reports'
        folder.mkdir(parents=True,mode=0o700,exist_ok=True)
        self.path=folder/(self.start.strftime('%Y%m%d-%H%M%S-%f')+'-'+mode+'.md')
        self.path.touch(mode=0o600,exist_ok=False)
        self.notes={}
        self.active=None
        self.info=[]

    def add(self,g,events,title,path,detail='',result='Pending'):
        self.notes[g]=dict(events=events,title=title,path=path,detail=detail,result=result,
                           files=0,warnings=[],extra='')
        return self.notes[g]

    def finish(self,problem=''):
        rows=self.notes.values()
        events=Counter(e for row in rows for e in row['events'])
        outcomes=Counter(row['result'] for row in rows)
        written=outcomes['Created']+outcomes['Replaced']
        status='Stopped' if problem else ('Review needed' if outcomes['Conflict'] or outcomes['Failed'] else 'Complete')
        lines=['# Evernote to Obsidian — '+self.mode,'',
               f'{self.start.isoformat(timespec="seconds")} · {status}', '',
               *deletion_review(self.notes),
               'Database '+cell(settings.database),'','Vault '+cell(settings.vault),'']
        if problem: lines+=['**Stopped** '+cell(problem),'']
        if self.active is not None:
            lines += [f'Active source notes **{self.active}** · Distinct notes listed **{len(self.notes)}**','']
        lines+=self.info+['', '## Source changes','','| Change | Notes |','|---|---:|']
        for key in ['Added','Updated','Renamed','Moved','Folder changed','Trashed','Missing','Restored']:
            lines.append(f'| {key} | {events[key]} |')
        lines+=['','Counts can overlap. Updated indicates a changed source record. Missing means absent from this backup, not confirmed permanent deletion.',
                '', '## Obsidian results','',f'**{written} Markdown notes written** · 0 moved · 0 deleted',
                '', '| Outcome | Notes |','|---|---:|']
        for k,n in sorted(outcomes.items()): lines.append(f'| {k} | {n} |')
        lines+=['',f'Attachment references processed {sum(x["files"] for x in rows)} · Converter warnings {sum(len(x["warnings"]) for x in rows)}',
                '', '## Maintenance','',
                '- Preview makes no changes to notes or saved versions. Check the destination and finish syncing before applying.',
                '- Keep existing filenames for renamed or moved notes. Compare the source and vault paths below.',
                '- Check Trash and missing records in Evernote before any manual cleanup. Original Obsidian files are retained.',
                '- Compare incoming files in conflicts/ against local edits. Back up edits before merging. Unresolved files stay pending.',
                '- Review failed notes and warnings before retrying. Previous Markdown versions are in prior-versions/.',
                '', '## Note details','',
                '| Source changes | Title | Source history | Vault path | Outcome | GUID | Details |',
                '|---|---|---|---|---|---|---|']
        for g,row in self.notes.items():
            more=[row['extra'],*map(str,row['warnings'])]
            if row['files']: more.append(str(row['files'])+' attachments')
            values=[', '.join(row['events']),row['title'],row['detail'],row['path']+'.md',
                    row['result'],g,' / '.join(filter(None,more))]
            lines.append('| '+' | '.join(map(cell,values))+' |')
        if not rows: lines+=['','No note entries.']
        temp=self.path.with_suffix('.partial')
        with temp.open('x',encoding='utf-8') as f:
            f.write('\n'.join(lines)+'\n')
        os.replace(temp,self.path)
        print(status, self.mode, dict(events), 'Written',written,dict(outcomes))
        print('Markdown report',self.path)

def metadata(db):
    # Covering indexes avoid reading every compressed attachment blob.
    indexes={r[1] for r in db.execute('pragma index_list(notes)')}
    def select(cols,key):
        suffix=' indexed by '+key if key in indexes else ''
        return db.execute('select rowid,'+cols+' from notes'+suffix)
    titles=dict(select('title','idx_notes_title'))
    locations={r:(b,a) for r,b,a in select('notebook_guid,is_active','idx_notes')}
    if any(a is None for b,a in locations.values()) or db.execute(
            'select 1 from notes where raw_note is null limit 1').fetchone():
        raise SystemExit('Incomplete backup. Finish evernote-backup sync first.')
    return {g:(r,titles[r] or '',*locations[r]) for r,g in select('guid','sqlite_autoindex_notes_1')}
