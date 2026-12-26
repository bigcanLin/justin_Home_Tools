import sqlite3, re, json, sys, os, pickle, lzma, mimetypes, traceback
from datetime import datetime
from pathlib import Path
from converter.evernote2md import EvernoteHTMLToMarkdownConverter

class Converter(EvernoteHTMLToMarkdownConverter):
    def _process_media(self,node):
        value=node.get('hash') or ''
        if value and not re.fullmatch('[a-fA-F0-9]+',value):
            self.warnings.append('Invalid media reference: '+value)
            return '[Unresolved Evernote media]'
        return super()._process_media(node)

    def _process_table(self,node):
        previous=self.inside_table
        try:
            return super()._process_table(node)
        except (KeyError,IndexError,ValueError):
            self.inside_table=previous
            self.warnings.append('Irregular table converted to rows')
            return '\n\n'+'\n\n'.join(' · '.join(self._process_node_children(c) for c in row.find_all(['td','th'],recursive=False)) for row in node.find_all('tr') if row.find_parent('table') is node)+'\n\n'

def clean(s):
    s = re.sub(r'[\\/:*?"<>|#^\[\]\x00-\x1f]', '_', s or '').strip(' .')
    return s.encode()[:180].decode(errors='ignore').strip(' .') or 'Untitled'

def save(path,data):
    p = root/path
    p.parent.mkdir(parents=True,exist_ok=True)
    if p.exists():
        if p.read_bytes()!=data:
            raise FileExistsError(p)
        return
    tmp=p.with_name(p.name+'.partial')
    tmp.write_bytes(data)
    tmp.rename(p)
    assert p.stat().st_size==len(data)

def convert(g,raw):
    n=pickle.loads(lzma.decompress(raw))
    assert n.guid==g
    media={}
    files=[]
    for i,r in enumerate(n.resources or []):
        filename=clean(getattr(r.attributes,'fileName',None) or 'file')
        if not Path(filename).suffix:
            filename+=mimetypes.guess_extension(r.mime or '') or '.bin'
        if filename.lower().endswith(('.md','.canvas','.base')):
            filename+='.bin'
        path=f'Evernote/Attachments/{g[:2]}/{g}-{i}-{filename}'
        data=r.data.body or b''
        assert len(data)==r.data.size
        save(path,data)
        files.append(path)
        media[int.from_bytes(r.data.bodyHash,'big')]=path
    match=re.search(r'<en-note\b[^>]*>(.*)</en-note>',n.content,re.S)
    html=match[1] if match else n.content
    body,warnings=Converter(use_html=False).convert_html_to_markdown(html,[],{},paths,media)
    for path in files:
        if path not in body:
            body+='\n\n[['+path+']]'
    meta=dict(title=n.title,evernote_guid=g,tags=[re.sub(r'[^\w/-]', '_',t) for t in n.tagNames or []],
              evernote_tags=n.tagNames,source=getattr(n.attributes,'sourceURL',None),author=getattr(n.attributes,'author',None))
    for k in ('created','updated'):
        if ts:=getattr(n,k,None):
            meta[k]=datetime.fromtimestamp(ts/1000).astimezone().isoformat()
    header='---\n'+''.join(f'{k}: {json.dumps(v,ensure_ascii=False)}\n' for k,v in meta.items() if v)+'---\n\n'
    save(paths[g]+'.md',(header+body+'\n').encode())
    return len(files),warnings

if __name__ == '__main__':
    import settings, reporting
    parser=settings.parser('Import a trusted evernote-backup database')
    parser.add_argument('--pilot',action='store_true',help='Sample a fresh import under the state directory')
    args=parser.parse_args()
    if args.check: settings.check_paths()
    pilot=args.pilot
    expected=settings.start(pilot)
    if expected and not Path('pair.json').exists():
        sys.exit('Existing workspace import managed separately. Use incremental.py after baseline.')
    if Path('incremental.sqlite').exists() and not pilot:
        sys.exit('Already indexed. Use incremental.py.')
    root = Path('preview') if pilot else settings.vault
    if not pilot:
        assert (root/'.obsidian').is_dir()
    db = settings.connect()
    db.execute('begin')
    folders = {g:Path('Evernote/Notebooks', *([clean(s)] if s else []), clean(n))
               for g,n,s in db.execute('select guid,name,stack from notebooks')}
    paths, used = {}, set()
    for g,t,b in db.execute('select guid,title,notebook_guid from notes where is_active=1'):
        folder = folders.get(b,Path('Evernote/Unfiled'))
        name = str(folder/clean(t))
        if name.casefold() in used:
            name += ' - '+g
        assert name.casefold() not in used
        used.add(name.casefold())
        paths[g] = name
    print('Active',len(paths), 'Notebooks',len(folders))

    if not pilot:
        snapshot=[settings.database.stat().st_ino,dict(db.execute('select guid,rowid from notes'))]
        original=Path('initial-rows.json')
        if original.exists() and json.loads(original.read_text())!=snapshot:
            sys.exit('Source changed during initial migration.')
        if not original.exists():
            original.write_text(json.dumps(snapshot))
        active=Path('active.json')
        if active.exists() and json.loads(active.read_text())!=paths:
            sys.exit('Initial path mapping changed.')
        active.write_text(json.dumps(paths))
    report=Path('pilot.jsonl' if pilot else 'migration.jsonl')
    done={json.loads(line)['id'] for line in report.read_text().splitlines()} if report.exists() else set()
    summary=reporting.Report('pilot' if pilot else 'initial')
    summary.active=len(paths)
    summary.info.append(f'Previously logged notes {len(done)}. Output directory {root.resolve()}')
    errors=0
    attachments=0
    with report.open('a',buffering=1) as log:
        for g in paths:
            if g in done: continue
            item=summary.add(g,['Added'],Path(paths[g]).name,paths[g])
            try:
                existed=(root/(paths[g]+'.md')).exists()
                raw=db.execute('select raw_note from notes where guid=?',(g,)).fetchone()[0]
                count,warnings=convert(g,raw)
                print(json.dumps(dict(id=g,path=paths[g],attachments=count,warnings=warnings)),file=log)
                item.update(files=count,warnings=warnings,result='Already identical' if existed else 'Created')
                done.add(g)
                attachments+=count
                if len(done)%100==0: print('Converted',len(done),'of',len(paths))
                if pilot and len(done)>=5 and (attachments or len(done)>=50): break
            except Exception as exc:
                item.update(result='Failed',extra=str(exc))
                errors+=1
                print('Failed',g)
                traceback.print_exc()
                if errors>=10: break
    summary.finish()
    print('Saved',len(done),'Attachments this run',attachments,'Errors',errors)
    sys.exit(bool(errors))
