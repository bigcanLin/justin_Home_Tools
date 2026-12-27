import tempfile,sqlite3,json,os,subprocess,sys,lzma,pickle
from pathlib import Path
from types import SimpleNamespace as NS
with tempfile.TemporaryDirectory() as d:
    p=Path(d)
    for f in ('incremental.py','migrate.py','settings.py','status.py','changes.py','reporting.py'):
        (p/f).write_text(Path(__file__).with_name(f).read_text().replace('=evernote_import','=dummy_test_session_009'))
    (p/'converter').symlink_to(Path(__file__).resolve().with_name('converter'))
    v=p/'sweetHomeNAS/Justin_Study/KMD-JUSTIN_NOTE'
    (v/'.obsidian').mkdir(parents=True)
    (v/'Evernote').mkdir()
    c=sqlite3.connect(p/'en_backup.db')
    c.executescript('create table notebooks(guid,name,stack); create table notes(guid text primary key,title,notebook_guid,is_active,raw_note);')
    def change(g,text):
        data=text.encode()
        resource=NS(attributes=None,mime='image/png',data=NS(body=data,size=len(data),bodyHash=b'1234'))
        n=NS(guid=g,resources=[resource],content='<en-note>'+text+'</en-note>',title='Test',tagNames=[],attributes=None)
        c.execute('replace into notes values (?,?,?,?,?)',(g,'Test','b',1,lzma.compress(pickle.dumps(n))))
        c.commit()
    def run(*args,code=0,script='incremental.py'):
        r=subprocess.run([sys.executable,script,*args],cwd=d,env=dict(os.environ,EN_VAULT=str(v),EN_STATE=d,EN_DB=str(p/'en_backup.db')))
        assert r.returncode==code
    change('first','one')
    run('--pilot',script='migrate.py')
    run(script='migrate.py')
    run(script='migrate.py')
    note=v/'Evernote/Unfiled/Test.md'
    before=note.read_bytes()
    run('--init')
    run(script='status.py')
    change('first','two')
    change('second','new')
    run('--dry-run')
    assert note.read_bytes()==before
    def notes_only():
        return [f for f in v.rglob('*.md') if '_Reports' not in f.parts]
    run()
    assert 'two' in note.read_text() and len(notes_only())==2
    run()
    change('first','three')
    run()
    assert 'three' in note.read_text() and len(list(v.rglob('*.png')))==4
    note.write_text('personal')
    change('first','four')
    run(code=1)
    assert note.read_text()=='personal' and 'four' in next((p/'conflicts').glob('*.md')).read_text()
    def latest():
        return max((v/'Evernote/_Reports').glob('*.md')).read_text()
    assert '| Conflict | 1 |' in latest()
    note.write_bytes(next((p/'conflicts').glob('*.md')).read_bytes())
    run()
    c.execute("insert into notebooks values ('c','Moved folder',null)")
    c.execute("update notes set notebook_guid='c',title='Moved note' where guid='second'")
    c.execute("update notes set is_active=0 where guid='first'")
    c.commit()
    for args in [('--dry-run',),('--dry-run',),()]:
        run(*args)
        assert '| Moved | 1 |' in latest() and '| Trashed | 1 |' in latest()
        assert '| Renamed | 1 |' in latest()
        assert latest().index('### Deleted notes for your review') < latest().index('## Source changes')
        assert '✅ Preserved' in latest() and 'Evernote/Unfiled/' in latest()
    assert note.is_file()
    run()
    assert '### Deleted notes for your review' not in latest()
    assert '| Trashed | 0 |' in latest() and '| Moved | 0 |' in latest()
    c.execute("delete from notes where guid='second'")
    c.execute("update notes set is_active=1 where guid='first'")
    c.commit()
    run()
    assert '| Missing | 1 |' in latest() and '| Restored | 1 |' in latest()
    assert len(notes_only())==2
    run()
    assert '| Missing | 0 |' in latest()
    c.execute("insert into notes(guid) values ('pending')")
    c.commit()
    run('--dry-run',code=1)
    assert 'Incomplete backup' in latest()
    assert list((v/'Evernote/_Reports').glob('*-initial.md'))
    assert list((p/'reports').glob('*-pilot.md'))
    print('PASS')
