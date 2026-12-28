"""Isolated end-to-end self-test for Altair_KMD2Obsidian_package."""
import base64
import os
import sqlite3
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


def run_script(script, *args, env=None, code=0):
    r = subprocess.run(
        [sys.executable, str(PKG / script), *args],
        env=env or os.environ.copy(),
        text=True,
        capture_output=True,
    )
    if r.returncode != code:
        raise AssertionError(
            f'{script} {args} exited {r.returncode} (expected {code})\nSTDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}'
        )
    return r.stdout


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        src = root / 'Perforce'
        vault = root / 'Vault'
        state = root / 'state'
        (vault / '.obsidian').mkdir(parents=True)

        # Build mock KMD-* folders
        ds = src / 'KMD-DATASHEET'
        (ds / 'media').mkdir(parents=True)
        (ds / 'Altair_DS_ALT1350.md').write_text('# ALT1350 Datasheet\n\n![fig](media/diagram.png)\n', encoding='utf-8')
        (ds / 'media/diagram.png').write_bytes(TINY_PNG)
        (ds / 'media/legacy.wmf').write_bytes(b'WMFDATA')

        kn = src / 'KMD-KNOWLEDGE'
        kn.mkdir(parents=True)
        (kn / 'Note_With_FM.md').write_text('---\ntitle: "Existing FM"\n---\n\nBody text.\n', encoding='utf-8')
        (kn / 'Case_ALT1250.md').write_text('# ALT1250 Case\n\nDetails.\n', encoding='utf-8')

        cfg = src / 'KMD-AMARISOFT_CFG'
        cfg.mkdir(parents=True)
        (cfg / 'enb.cfg').write_text('cell_id: 1\n', encoding='utf-8')

        cli_flags = ['--source', str(src), '--vault', str(vault), '--subdir', 'KMD-Altair', '--state', str(state)]

        def latest_report():
            return max((vault / 'KMD-Altair/_Reports').glob('*.md')).read_text(encoding='utf-8')

        # 1. --check, --pilot, --dry-run (via CLI flags)
        run_script('sync.py', *cli_flags, '--check')
        run_script('sync.py', *cli_flags, '--pilot')
        assert (state / 'preview/KMD-Altair/_Index.md').is_file()
        assert not (vault / 'KMD-Altair').exists()

        run_script('sync.py', *cli_flags, '--dry-run')
        assert not (vault / 'KMD-Altair/KMD-DATASHEET').exists()
        rep = latest_report()
        assert '| Added | 3 |' in rep
        assert 'Skipped `.wmf/.emf` **1**' in rep

        # 2. Initial sync (also test env var override path!)
        env = dict(os.environ, KMD_SOURCE=str(src), KMD_VAULT=str(vault), KMD_SUBDIR='KMD-Altair', KMD_STATE=str(state))
        run_script('sync.py', env=env)

        ds_md = vault / 'KMD-Altair/KMD-DATASHEET/Altair_DS_ALT1350.md'
        ds_png = vault / 'KMD-Altair/KMD-DATASHEET/media/diagram.png'
        ds_wmf = vault / 'KMD-Altair/KMD-DATASHEET/media/legacy.wmf'
        fm_md = vault / 'KMD-Altair/KMD-KNOWLEDGE/Note_With_FM.md'
        case_md = vault / 'KMD-Altair/KMD-KNOWLEDGE/Case_ALT1250.md'
        root_idx = vault / 'KMD-Altair/_Index.md'
        ds_idx = vault / 'KMD-Altair/KMD-DATASHEET/_Index.md'

        assert ds_md.is_file() and ds_png.is_file() and not ds_wmf.exists()
        assert fm_md.is_file() and case_md.is_file() and root_idx.is_file() and ds_idx.is_file()
        assert not (vault / 'KMD-Altair/KMD-AMARISOFT_CFG').exists()

        # Verify frontmatter added where missing, preserved where existing
        ds_text = ds_md.read_text(encoding='utf-8')
        assert ds_text.startswith('---\n') and 'kmd_group: "KMD-DATASHEET"' in ds_text and '"kmd/alt1350"' in ds_text
        assert fm_md.read_text(encoding='utf-8') == '---\ntitle: "Existing FM"\n---\n\nBody text.\n'
        assert '[[KMD-Altair/KMD-DATASHEET/Altair_DS_ALT1350|Altair_DS_ALT1350]]' in ds_idx.read_text(encoding='utf-8')
        assert 'All checked KMD source files, tracked state, and Obsidian vault files are aligned.' in latest_report()

        # 3. Repeat sync should be no-op
        run_script('sync.py', env=env)
        assert '| Added | 0 |' in latest_report() and '| Updated | 0 |' in latest_report()

        # 4. Simulate mid-run resume
        with sqlite3.connect(state / 'state.sqlite') as con:
            con.execute("delete from files where rel_key='KMD-KNOWLEDGE/Case_ALT1250.md'")
        run_script('sync.py', env=env)
        assert '| Added | 1 |' in latest_report() and '| Already identical | 1 |' in latest_report()

        # 5. Source changes: update doc & image, delete doc, add new KMD-RFCs group
        (ds / 'Altair_DS_ALT1350.md').write_text('# ALT1350 Datasheet v2\n\nUpdated body.\n', encoding='utf-8')
        (ds / 'media/diagram.png').write_bytes(TINY_PNG_2)
        (kn / 'Case_ALT1250.md').unlink()
        rfcs = src / 'KMD-RFCs'
        rfcs.mkdir()
        (rfcs / 'rfc9293.md').write_text('# RFC 9293\n\nTCP spec.\n', encoding='utf-8')

        run_script('sync.py', env=env)
        assert 'Updated body.' in ds_md.read_text(encoding='utf-8')
        assert ds_png.read_bytes() == TINY_PNG_2
        assert case_md.is_file()  # deleted in source, preserved in Obsidian!
        assert (vault / 'KMD-Altair/KMD-RFCs/rfc9293.md').is_file()
        rep = latest_report()
        assert '### Deleted documents for your review' in rep
        assert '✅ Preserved' in rep
        assert 'New KMD group discovered: KMD-RFCs' in rep
        assert list((state / 'prior-versions').glob('*.md'))

        # 6. Local Obsidian edit -> Conflict + untracked file + missing in vault
        ds_md.write_text('# My personal annotation\n', encoding='utf-8')
        (ds / 'Altair_DS_ALT1350.md').write_text('# ALT1350 Datasheet v3\n', encoding='utf-8')
        (vault / 'KMD-Altair/KMD-RFCs/Manual_Note.md').write_text('# Local note\n', encoding='utf-8')
        (vault / 'KMD-Altair/KMD-RFCs/rfc9293.md').unlink()

        run_script('sync.py', env=env, code=1)
        assert ds_md.read_text(encoding='utf-8') == '# My personal annotation\n'
        rep = latest_report()
        assert '| Conflict | 1 |' in rep
        assert 'Conflict (local edit)' in rep
        assert 'Missing in vault' in rep
        assert 'Untracked vault file' in rep

        # 7. Restore deleted Case_ALT1250.md
        (kn / 'Case_ALT1250.md').write_text('# ALT1250 Case\n\nDetails.\n', encoding='utf-8')
        run_script('sync.py', '--dry-run', env=env)
        assert '| Restored | 1 |' in latest_report()

        # 8. status.py smoke test
        out = run_script('status.py', env=env)
        assert 'Tracked Markdown:' in out and 'Conflict files in state/conflicts/: 1' in out

        # 9. Test custom --subdir + single-folder --source with separate state
        single_state = root / 'single_state'
        run_script(
            'sync.py',
            '--source', str(rfcs),
            '--vault', str(vault),
            '--subdir', 'Custom-RFCs',
            '--state', str(single_state),
        )
        assert (vault / 'Custom-RFCs/KMD-RFCs/rfc9293.md').is_file()
        assert (vault / 'Custom-RFCs/_Index.md').is_file()

    print('PASS')


if __name__ == '__main__':
    main()
