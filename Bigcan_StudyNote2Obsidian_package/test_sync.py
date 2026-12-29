"""Isolated end-to-end tests for Bigcan_StudyNote2Obsidian_package."""
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PKG = Path(__file__).resolve().parent
TINY_PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
)
TINY_PNG_2 = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='
)


def write_repo(repo, entries, meta_override=None):
    cats = {}
    for e in entries:
        cid = e['categoryId']
        cname = e.get('categoryName') or cats.get(cid, {}).get('name', 'Unfiled')
        cats[cid] = {'id': cid, 'name': cname, 'entryCount': cats.get(cid, {}).get('entryCount', 0) + 1}
    meta = {
        'exportedDate': '2026-12-26',
        'total': len(entries),
        'withOriginal': sum(1 for e in entries if e.get('originalText')),
        'organized': sum(1 for e in entries if e.get('importStatus') == 'organized'),
        'withImages': sum(1 for e in entries if e.get('images')),
        'categories': list(cats.values()),
        'readingQueue': [
            {
                'id': 1,
                'categoryId': 1,
                'title': 'Sample Paper',
                'author': 'Alice',
                'reason': 'Compare viewpoints',
                'status': 'pending',
                'sortOrder': 0,
                'url': 'https://example.com/paper.pdf',
            }
        ],
    }
    if meta_override:
        meta.update(meta_override)
    (repo / 'meta.js').write_text('window.NB_META=' + json.dumps(meta, ensure_ascii=False) + ';', encoding='utf-8')
    # Split across two shards to test multi-shard loading
    mid = max(1, len(entries) // 2)
    shards = [entries[:mid], entries[mid:]]
    for old in repo.glob('data-*.js'):
        old.unlink()
    for i, chunk in enumerate(shards):
        (repo / f'data-0{i}.js').write_text(
            'window.NB=(window.NB||[]).concat(' + json.dumps(chunk, ensure_ascii=False) + ');\n',
            encoding='utf-8',
        )


def git(repo, *args):
    subprocess.run(['git', '-C', str(repo), *args], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_script(script, env, *args, code=0):
    r = subprocess.run(
        [sys.executable, str(PKG / script), *args],
        env=env,
        text=True,
        capture_output=True,
    )
    if r.returncode != code:
        raise AssertionError(f'{script} {args} exited {r.returncode} (expected {code})\nSTDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}')
    return r.stdout


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        remote = root / 'remote.git'
        work_push = root / 'push_repo'
        repo = root / 'Bigcan_StudyNote'
        vault = root / 'Vault'
        state = root / 'state'

        (vault / '.obsidian').mkdir(parents=True)
        subprocess.run(['git', 'init', '--bare', str(remote)], check=True, stdout=subprocess.DEVNULL)
        subprocess.run(['git', 'clone', str(remote), str(work_push)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        git(work_push, 'config', 'user.email', 'test@example.com')
        git(work_push, 'config', 'user.name', 'Test')

        e1 = {
            'id': 1,
            'title': 'Singularity Note',
            'categoryId': 1,
            'categoryName': 'AI / 奇點',
            'importStatus': 'organized',
            'importSource': 'manual',
            'tags': ['AI Alignment 前史', '2026', '雜訊／待清理'],
            'coreClaim': 'Claim one',
            'cues': ['Cue A'],
            'keyPoints': ['Point 1'],
            'fullContent': 'Body one',
            'concepts': [{'term': 'Seed AI', 'meaning': 'Self-improving AI'}],
            'related': [{'id': 2, 'title': 'Second Note', 'relation': 'Companion'}],
            'images': [
                {
                    'id': 10,
                    'mimeType': 'image/png',
                    'byteSize': len(TINY_PNG),
                    'caption': 'First chart',
                    'sortOrder': 0,
                    'dataBase64': base64.b64encode(TINY_PNG).decode('ascii'),
                }
            ],
            'originalText': 'Original paragraph one.\n\nParagraph two.',
            'originalTextSource': 'instapaper_reader',
            'originalTextCharCount': 38,
            'createdAt': '2026-12-01T00:00:00Z',
            'updatedAt': '2026-12-20T00:00:00Z',
        }
        e2 = {
            'id': 2,
            'title': 'Second Note',
            'categoryId': 2,
            'categoryName': '科技',
            'importStatus': 'pending',
            'importSource': 'instapaper',
            'tags': ['IoT'],
            'createdAt': '2026-12-02T00:00:00Z',
            'updatedAt': '2026-12-20T00:00:00Z',
        }
        e3 = {
            'id': 3,
            'title': 'Second Note',  # duplicate title in same category -> tests disambiguation
            'categoryId': 2,
            'categoryName': '科技',
            'importStatus': 'pending',
            'importSource': 'instapaper',
            'tags': ['IoT'],
            'createdAt': '2026-12-03T00:00:00Z',
            'updatedAt': '2026-12-20T00:00:00Z',
        }

        write_repo(work_push, [e1, e2, e3])
        git(work_push, 'add', '.')
        git(work_push, 'commit', '-m', 'initial')
        git(work_push, 'push', 'origin', 'HEAD')
        subprocess.run(['git', 'clone', str(remote), str(repo)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        env = dict(os.environ, BSN_SOURCE=str(repo), BSN_VAULT=str(vault), BSN_STATE=str(state))

        def latest_report():
            return max((vault / 'Bigcan_StudyNote/_Reports').glob('*.md')).read_text(encoding='utf-8')

        # 1. --check, --pilot, --dry-run
        run_script('sync.py', env, '--check')
        run_script('sync.py', env, '--pilot')
        assert (state / 'preview/Bigcan_StudyNote/Reading Queue.md').is_file()
        assert not (vault / 'Bigcan_StudyNote').exists()

        run_script('sync.py', env, '--dry-run')
        assert not (vault / 'Bigcan_StudyNote/Notes').exists()
        assert '| Added | 3 |' in latest_report()

        # 2. Initial full sync
        run_script('sync.py', env)
        n1 = vault / 'Bigcan_StudyNote/Notes/AI _ 奇點/Singularity Note.md'
        n2 = vault / 'Bigcan_StudyNote/Notes/科技/Second Note.md'
        n3 = vault / 'Bigcan_StudyNote/Notes/科技/Second Note - 3.md'
        att1 = vault / 'Bigcan_StudyNote/Attachments/1-10.png'
        rq = vault / 'Bigcan_StudyNote/Reading Queue.md'
        idx_md = vault / 'Bigcan_StudyNote/_Index.md'
        assert n1.is_file() and n2.is_file() and n3.is_file() and att1.is_file() and rq.is_file() and idx_md.is_file()
        assert 'AI / 奇點' in idx_md.read_text(encoding='utf-8')
        n1_text = n1.read_text(encoding='utf-8')
        assert '[[Bigcan_StudyNote/Notes/科技/Second Note|Second Note]]' in n1_text
        assert '![[Bigcan_StudyNote/Attachments/1-10.png]]' in n1_text
        assert '"tag_2026"' in n1_text
        assert 'All checked source entries, tracked state, and Obsidian vault files are aligned.' in latest_report()

        # 3. Repeat sync should be a clean no-op
        run_script('sync.py', env)
        assert '| Added | 0 |' in latest_report() and '| Updated | 0 |' in latest_report()

        # 4. Simulate interrupted initial/incremental run (resume check): remove id=3 from state and re-run
        import sqlite3
        with sqlite3.connect(state / 'state.sqlite') as con:
            con.execute('delete from notes where id=3')
        run_script('sync.py', env)
        assert '| Added | 1 |' in latest_report()
        assert '| Already identical | 1 |' in latest_report()  # resumes without overwriting unchanged note 3

        # 5. Update remote repo: update+rename+move e1, change e1 image, delete e3, add e4 -> test --pull!
        e1_v2 = dict(e1)
        e1_v2['title'] = 'Singularity Note Revised'
        e1_v2['categoryId'] = 2
        e1_v2['categoryName'] = '科技'
        e1_v2['coreClaim'] = 'Updated claim'
        e1_v2['updatedAt'] = '2026-12-26T00:00:00Z'
        e1_v2['images'] = [
            {
                'id': 10,
                'mimeType': 'image/png',
                'byteSize': len(TINY_PNG_2),
                'caption': 'Updated chart',
                'sortOrder': 0,
                'dataBase64': base64.b64encode(TINY_PNG_2).decode('ascii'),
            }
        ]
        e4 = {
            'id': 4,
            'title': 'Fourth Note',
            'categoryId': 1,
            'categoryName': 'AI / 奇點',
            'importStatus': 'organized',
            'importSource': 'manual',
            'tags': ['New'],
            'createdAt': '2026-12-26T00:00:00Z',
            'updatedAt': '2026-12-26T00:00:00Z',
        }
        write_repo(work_push, [e1_v2, e2, e4])
        git(work_push, 'add', '.')
        git(work_push, 'commit', '-m', 'update batch')
        git(work_push, 'push', 'origin', 'HEAD')

        # Pull + dry-run first
        run_script('sync.py', env, '--pull', '--dry-run')
        rep = latest_report()
        assert '| Added | 1 |' in rep and '| Updated | 1 |' in rep
        assert '| Renamed | 1 |' in rep and '| Moved | 1 |' in rep and '| Deleted | 1 |' in rep
        assert '### Deleted notes for your review' in rep
        assert '✅ Preserved' in rep
        assert 'Path drift' in rep

        # Apply sync: e1 updated at stable path, prior version archived, e3 preserved, e4 created
        run_script('sync.py', env)
        assert n1.is_file() and 'Updated claim' in n1.read_text(encoding='utf-8')
        assert n3.is_file()  # deleted from source, preserved in Obsidian!
        assert (vault / 'Bigcan_StudyNote/Notes/AI _ 奇點/Fourth Note.md').is_file()
        assert list((state / 'prior-versions/1').glob('*.md'))
        assert len(list((vault / 'Bigcan_StudyNote/Attachments').glob('*.png'))) == 2  # old kept, new hashed alt saved

        # 6. Local Obsidian edit -> Conflict protection + Alignment checks (missing in vault + untracked file)
        n2.write_text('My personal Obsidian edit\n', encoding='utf-8')
        orphan = vault / 'Bigcan_StudyNote/Notes/科技/Manual Orphan.md'
        orphan.write_text('# Manual note\n', encoding='utf-8')
        (vault / 'Bigcan_StudyNote/Notes/AI _ 奇點/Fourth Note.md').unlink()

        e2_v2 = dict(e2)
        e2_v2['summary'] = 'New upstream summary'
        e2_v2['updatedAt'] = '2026-12-26T01:00:00Z'
        write_repo(work_push, [e1_v2, e2_v2, e4], meta_override={'total': 999})  # also trigger source integrity mismatch
        git(work_push, 'add', '.')
        git(work_push, 'commit', '-m', 'conflict and mismatch')
        git(work_push, 'push', 'origin', 'HEAD')

        run_script('sync.py', env, '--pull', code=1)  # exit 1 due to conflict
        assert n2.read_text(encoding='utf-8') == 'My personal Obsidian edit\n'
        assert list((state / 'conflicts').glob('2-*.md'))
        rep = latest_report()
        assert '| Conflict | 1 |' in rep
        assert 'Conflict (local edit)' in rep
        assert 'Missing in vault' in rep
        assert 'Untracked vault file' in rep
        assert 'Source integrity' in rep

        # 7. Restore deleted e3 + add new category (id=3) + rename category 2 + introduce unknown schema fields & file
        e1_v3 = dict(e1_v2, categoryName='科技硬體')
        e2_v3 = dict(e2_v2, categoryName='科技硬體', highlights=['New upstream field'])
        e3_v2 = dict(e3, categoryName='科技硬體')
        e5 = {
            'id': 5,
            'title': 'Music Note',
            'categoryId': 3,
            'categoryName': '音樂',
            'importStatus': 'organized',
            'importSource': 'manual',
            'tags': ['Music'],
            'createdAt': '2026-12-26T02:00:00Z',
            'updatedAt': '2026-12-26T02:00:00Z',
        }
        write_repo(work_push, [e1_v3, e2_v3, e3_v2, e4, e5], meta_override={'newMetaKey': 123})
        (work_push / 'extra_assets.js').write_text('// unexpected file\n', encoding='utf-8')
        git(work_push, 'add', '.')
        git(work_push, 'commit', '-m', 'restore e3, category and schema changes')
        git(work_push, 'push', 'origin', 'HEAD')
        run_script('sync.py', env, '--pull', '--dry-run')
        rep = latest_report()
        assert '| Restored | 1 |' in rep
        assert 'Category added: 音樂 (id=3)' in rep
        assert 'Category change' in rep and '科技 → 科技硬體' in rep
        assert 'Schema change' in rep
        assert 'New entry field(s) not yet converted: highlights (1 entries)' in rep
        assert 'New meta.js key(s): newMetaKey' in rep
        assert 'New repo file(s)/folder(s): extra_assets.js' in rep

        # 7b. Apply with new category + unknown field -> auto-creates category folder, renders unknown field, updates _Index.md
        e5_no_catname = dict(e5, id=6, title='Fallback Cat Note', extraNotes=[{'k': 'v', 'n': 1}])
        del e5_no_catname['categoryName']  # test categoryId -> meta.js fallback
        write_repo(work_push, [e1_v3, e2_v3, e3_v2, e4, e5, e5_no_catname])
        (work_push / 'extra_assets.js').unlink()
        git(work_push, 'add', '-A')
        git(work_push, 'commit', '-m', 'test auto-render unknown field and category fallback')
        git(work_push, 'push', 'origin', 'HEAD')
        run_script('sync.py', env, '--pull', code=1)  # exit 1 due to earlier conflict on n2
        n5 = vault / 'Bigcan_StudyNote/Notes/音樂/Music Note.md'
        n6 = vault / 'Bigcan_StudyNote/Notes/音樂/Fallback Cat Note.md'
        assert n5.is_file() and n6.is_file()
        assert '## 其他欄位（自動收錄）' in n6.read_text(encoding='utf-8') and '### extraNotes' in n6.read_text(encoding='utf-8')
        assert '音樂' in idx_md.read_text(encoding='utf-8')

        # 8. status.py smoke test
        out = run_script('status.py', env)
        assert 'Tracked notes:' in out and 'Conflict files in state/conflicts/: 2' in out

    print('PASS')


if __name__ == '__main__':
    main()
