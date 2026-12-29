"""Incremental sync from Bigcan_StudyNote (git repo) into Obsidian vault."""
import hashlib
import json
import os
import sqlite3
import sys
import uuid
from datetime import datetime
from pathlib import Path
import convert as cv
import reporting
import settings
import source as src


def digest(data):
    return hashlib.sha256(data).hexdigest()


def open_state(readonly=False):
    db_path = settings.state / 'state.sqlite'
    if readonly:
        if not db_path.exists():
            return None
        con = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
        return con
    con = sqlite3.connect(db_path)
    con.executescript(
        """
        create table if not exists notes (
            id integer primary key,
            source_hash text not null,
            updated_at text not null,
            path text not null,
            md_checksum text not null,
            attachments_json text not null,
            status text not null,
            title text not null,
            category_id integer,
            category_name text not null,
            folder text not null
        );
        create table if not exists special_files (
            key text primary key,
            source_hash text not null,
            path text not null,
            md_checksum text not null
        );
        create table if not exists kv (
            key text primary key,
            value text not null
        );
        create table if not exists runs (
            id integer primary key autoincrement,
            started_at text not null,
            mode text not null,
            git_commit text,
            exported_date text,
            active_count integer
        );
        """
    )
    return con


def load_saved(con):
    if con is None:
        return {}, {}, {}
    notes = {}
    if con.execute("select 1 from sqlite_master where name='notes'").fetchone():
        for row in con.execute(
            'select id,source_hash,updated_at,path,md_checksum,attachments_json,'
            'status,title,category_id,category_name,folder from notes'
        ):
            notes[row[0]] = {
                'source_hash': row[1],
                'updated_at': row[2],
                'path': row[3],
                'md_checksum': row[4],
                'attachments': json.loads(row[5]),
                'status': row[6],
                'title': row[7],
                'category_id': row[8],
                'category_name': row[9],
                'folder': row[10],
            }
    specials = {}
    if con.execute("select 1 from sqlite_master where name='special_files'").fetchone():
        for key, sh, path, ch in con.execute('select key,source_hash,path,md_checksum from special_files'):
            specials[key] = {'source_hash': sh, 'path': path, 'md_checksum': ch}
    kv = {}
    if con.execute("select 1 from sqlite_master where name='kv'").fetchone():
        for key, val in con.execute('select key,value from kv'):
            kv[key] = val
    return notes, specials, kv


def write_file_safe(target, data, expected_hash, conflict_id, prior_subdir, existed_in_state):
    """Safely write a vault file while preserving local edits and untracked files."""
    current = target.read_bytes() if target.exists() else None
    if current == data:
        return 'Already identical', ''

    conflict_reason = ''
    if current is None and existed_in_state:
        conflict_reason = 'vault file missing since last sync'
    elif current is not None and not existed_in_state:
        conflict_reason = 'untracked file already exists at target path'
    elif current is not None and digest(current) != expected_hash:
        conflict_reason = 'local Obsidian edit differs from last synced baseline'

    if conflict_reason:
        folder = settings.state / 'conflicts'
        folder.mkdir(parents=True, exist_ok=True)
        out = folder / f'{conflict_id}-{digest(data)[:16]}.md'
        out.write_bytes(data)
        return 'Conflict', f'{conflict_reason}; incoming saved to {out}'

    target.parent.mkdir(parents=True, exist_ok=True)
    if current is None:
        tmp = target.with_name(uuid.uuid4().hex + '.partial')
        tmp.write_bytes(data)
        if target.exists():
            tmp.unlink()
            raise FileExistsError(target)
        tmp.replace(target)
        return 'Created', ''

    # Save prior version before atomic replace
    prior_dir = settings.state / 'prior-versions' / str(prior_subdir)
    prior_dir.mkdir(parents=True, exist_ok=True)
    (prior_dir / f'{expected_hash}.md').write_bytes(current)
    tmp = target.with_name(uuid.uuid4().hex + '.partial')
    tmp.write_bytes(data)
    if target.read_bytes() != current:
        tmp.unlink()
        raise RuntimeError(f'Concurrent edit detected at {target}')
    tmp.replace(target)
    return 'Replaced', ''


def write_attachments(root, attachments, md_bytes):
    """Write attachment files cleanly; disambiguate path if existing content differs."""
    written_map = {}
    for rel_path, raw in attachments.items():
        target = root / rel_path
        final_rel = rel_path
        if target.exists() and target.read_bytes() != raw:
            alt = target.with_name(digest(raw)[:16] + '-' + target.name)
            final_rel = str(alt.relative_to(root))
            md_bytes = md_bytes.replace(rel_path.encode('utf-8'), final_rel.encode('utf-8'))
            target = alt
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            tmp = target.with_name(uuid.uuid4().hex + '.partial')
            tmp.write_bytes(raw)
            tmp.replace(target)
        elif target.read_bytes() != raw:
            raise FileExistsError(target)
        written_map[final_rel] = digest(raw)
    return written_map, md_bytes


def plan_changes(entries, saved, report, cat_map=None):
    """Compare source entries with saved state; allocate stable paths for new entries."""
    paths = {eid: rec['path'] for eid, rec in saved.items()}
    used = {p.casefold() for p in paths.values()}
    queue = []
    deleted_ids = []

    report.active = len(entries)

    # First allocate paths for all new entries in deterministic ID order so related links resolve
    for eid in sorted(entries):
        if eid in paths:
            continue
        candidate = cv.expected_path(entries[eid], cat_map)
        if candidate.casefold() in used:
            candidate = f'{candidate} - {eid}'
        if candidate.casefold() in used:
            raise ValueError(f'Duplicate path collision: {candidate}')
        paths[eid] = candidate
        used.add(candidate.casefold())

    for eid in sorted(saved.keys() | entries.keys()):
        if eid not in entries:
            rec = saved[eid]
            if rec['status'] != 'missing':
                deleted_ids.append(eid)
                report.add(
                    eid,
                    ['Deleted'],
                    rec['title'],
                    rec['path'],
                    rec['folder'],
                    result='Preserved',
                    updated_at=rec['updated_at'],
                )
            continue

        entry = entries[eid]
        sh = src.entry_hash(entry)
        cat_name = cv.resolve_category_name(entry, cat_map)
        exp_folder = cv.expected_folder(cat_name)
        title = entry.get('title') or 'Untitled'
        updated_at = entry.get('updatedAt') or ''

        if eid not in saved:
            queue.append(eid)
            report.add(eid, ['Added'], title, paths[eid], exp_folder, updated_at=updated_at)
            continue

        rec = saved[eid]
        events = []
        details = []
        if rec['status'] != 'active':
            events.append('Restored')
        if sh != rec['source_hash']:
            events.append('Updated')
        if title != rec['title']:
            events.append('Renamed')
            details.append(f"{rec['title']} → {title}")
        if entry.get('categoryId') != rec['category_id'] or exp_folder != rec['folder']:
            events.append('Moved')
            details.append(f"{rec['folder']} → {exp_folder}")

        if events:
            queue.append(eid)
            report.add(
                eid,
                events,
                title,
                paths[eid],
                '; '.join(details) or exp_folder,
                updated_at=updated_at,
            )

    unchanged = len(entries) - len(queue)
    report.info.append(f'Active source entries unchanged: {unchanged}. Conversion candidates: {len(queue)}.')
    return paths, queue, deleted_ids


def check_alignment(
    entries, saved, paths, source_issues, schema_changes, cat_changes, root, vault_reachable, report,
    check_conflicts=False, cat_map=None
):
    """Populate report.not_aligned with source, schema, category, state, and vault drift."""
    for issue in source_issues:
        report.add_misalignment('Source integrity', None, '', str(settings.source), issue)
    for change in schema_changes:
        report.add_misalignment('Schema change', None, '', str(settings.source), change)
    for kind, cid, old_name, new_name in cat_changes:
        if kind == 'added':
            msg = f'Category added: {new_name} (id={cid}) -> auto folder {cv.expected_folder(new_name)}'
            report.info.append(msg)
            print(msg)
        elif kind == 'renamed':
            msg = f'Category id={cid} renamed: {old_name} → {new_name}'
            report.info.append(msg)
            report.add_misalignment('Category change', None, cv.expected_folder(old_name), cv.expected_folder(new_name), msg)
            print(msg)
        elif kind == 'removed':
            msg = f'Category removed from meta.js: {old_name} (id={cid})'
            report.info.append(msg)
            report.add_misalignment('Category change', None, cv.expected_folder(old_name), '', msg)
            print(msg)

    # Path drift: active entries whose current source category/title differs from stable vault path
    for eid in sorted(entries):
        if eid not in saved:
            continue
        vault_path = paths[eid]
        exp_path = cv.expected_path(entries[eid], cat_map)
        # Match either exact path or disambiguated " - <id>" variant of the same expected path
        if vault_path != exp_path and vault_path != f'{exp_path} - {eid}':
            report.add_misalignment(
                'Path drift',
                eid,
                vault_path + '.md',
                exp_path + '.md',
                'Source title or category changed; stable vault path kept',
            )

    if not vault_reachable:
        report.info.append('Vault offline: skipped live vault alignment checks.')
        return

    # Check tracked active notes against live Obsidian files
    tracked_md = set()
    for eid, rec in sorted(saved.items()):
        rel_md = rec['path'] + '.md'
        tracked_md.add(rel_md.casefold())
        if rec['status'] != 'active' or eid not in entries:
            continue
        target = root / rel_md
        if not target.exists():
            report.add_misalignment(
                'Missing in vault',
                eid,
                rel_md,
                cv.expected_path(entries[eid], cat_map) + '.md',
                'Tracked active entry is missing from Obsidian vault',
            )
            continue
        actual_hash = digest(target.read_bytes())
        if actual_hash != rec['md_checksum']:
            kind = 'Conflict (local edit)' if (check_conflicts and eid in report.notes) else 'Local edit'
            report.add_misalignment(
                kind,
                eid,
                rel_md,
                '',
                'Obsidian note differs from last synced checksum',
            )
        for att_rel, att_hash in (rec.get('attachments') or {}).items():
            att_path = root / att_rel
            if not att_path.exists():
                report.add_misalignment(
                    'Missing attachment',
                    eid,
                    att_rel,
                    '',
                    'Recorded attachment is missing from Obsidian vault',
                )
            elif digest(att_path.read_bytes()) != att_hash:
                report.add_misalignment(
                    'Modified attachment',
                    eid,
                    att_rel,
                    '',
                    'Attachment bytes differ from recorded checksum',
                )

    # Check untracked / orphan Markdown files under vault/Bigcan_StudyNote/
    sub_root = root / settings.VAULT_SUBDIR
    tracked_md.add(f'{settings.VAULT_SUBDIR}/Reading Queue.md'.casefold())
    tracked_md.add(f'{settings.VAULT_SUBDIR}/_Index.md'.casefold())
    reports_prefix = (settings.REPORTS_SUBDIR + '/').casefold()
    if sub_root.is_dir():
        for md_file in sorted(sub_root.rglob('*.md')):
            rel = str(md_file.relative_to(root))
            if rel.casefold().startswith(reports_prefix):
                continue
            if rel.casefold() not in tracked_md:
                report.add_misalignment(
                    'Untracked vault file',
                    None,
                    rel,
                    '',
                    'Markdown file exists in vault folder but is not tracked in state.sqlite',
                )


def run(args, report):
    if args.pull:
        out = src.git_pull(settings.source)
        report.info.append(f"git pull --ff-only: {out or 'Already up to date.'}")

    settings.start(pilot=args.pilot, offline=args.dry_run)

    root = (settings.state / 'preview') if args.pilot else settings.vault
    vault_reachable = True if args.pilot else (root / '.obsidian').is_dir()
    report.vault_reachable = vault_reachable

    meta, entries, source_issues, schema_changes, ginfo, shard_count = src.load_source(settings.source)
    cat_map = {c['id']: c.get('name') or '' for c in (meta.get('categories') or []) if c.get('id') is not None}
    report.git_info = ginfo
    report.info.append(
        f"Loaded {len(entries)} entries from {shard_count} shard(s); exportedDate={meta.get('exportedDate', '—')}."
    )
    for sc in schema_changes:
        print('Schema change detected:', sc)

    if args.pilot:
        paths = {}
        used = set()
        for eid in sorted(entries):
            c = cv.expected_path(entries[eid], cat_map)
            if c.casefold() in used:
                c = f'{c} - {eid}'
            paths[eid] = c
            used.add(c.casefold())
        # Pick representative sample: entries with images, scores/reviewNotes, related, and recent ones
        sample_ids = []
        for pred in (
            lambda e: bool(e.get('images')),
            lambda e: bool(e.get('scores') or e.get('reviewNotes')),
            lambda e: bool(e.get('originalText') and e.get('related')),
            lambda e: e.get('importStatus') == 'pending',
        ):
            for eid in sorted(entries):
                if pred(entries[eid]) and eid not in sample_ids:
                    sample_ids.append(eid)
                    if len(sample_ids) >= 12:
                        break
        for eid in sorted(entries)[:5]:
            if eid not in sample_ids:
                sample_ids.append(eid)
        report.active = len(entries)
        for eid in sample_ids:
            entry = entries[eid]
            cat_name = cv.resolve_category_name(entry, cat_map)
            item = report.add(eid, ['Added'], entry.get('title') or 'Untitled', paths[eid], cv.expected_folder(cat_name))
            md_bytes, attachments, warnings = cv.render_entry(entry, paths, cat_map)
            written_att, md_bytes = write_attachments(root, attachments, md_bytes)
            target = root / (paths[eid] + '.md')
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(md_bytes)
            item.update(files=len(written_att), warnings=warnings, result='Created')
        rq_target = root / settings.VAULT_SUBDIR / 'Reading Queue.md'
        rq_target.parent.mkdir(parents=True, exist_ok=True)
        rq_target.write_bytes(cv.render_reading_queue(meta))
        idx_target = root / settings.VAULT_SUBDIR / '_Index.md'
        idx_target.write_bytes(cv.render_category_index(meta, entries))
        report.info.append(f'Pilot wrote {len(sample_ids)} sample notes + Reading Queue.md + _Index.md into {root}')
        return 0

    con = open_state(readonly=args.dry_run)
    try:
        saved, specials, kv = load_saved(con)
        prev_cats = json.loads(kv['categories']) if 'categories' in kv else None
        cat_changes, curr_cats = src.diff_categories(prev_cats, meta.get('categories'))
        paths, queue, deleted_ids = plan_changes(entries, saved, report, cat_map)

        if args.dry_run:
            # Verify rendering of all queued entries in memory so errors surface during preview
            for eid in queue:
                item = report.notes[eid]
                try:
                    _, attachments, warnings = cv.render_entry(entries[eid], paths, cat_map)
                    item.update(files=len(attachments), warnings=warnings, result='Preview')
                except Exception as exc:
                    item.update(result='Failed', extra=str(exc))
            check_alignment(
                entries, saved, paths, source_issues, schema_changes, cat_changes,
                root, vault_reachable, report, check_conflicts=True, cat_map=cat_map,
            )
            return 1 if any(r['result'] == 'Failed' for r in report.notes.values()) else 0

        if not vault_reachable:
            sys.exit(f'Vault unavailable at {root}')

        conflicts = 0
        failed = 0
        # 1. Process new/updated/renamed/moved/restored entries with per-note commit for resumability
        for idx, eid in enumerate(queue, 1):
            entry = entries[eid]
            item = report.notes[eid]
            item['result'] = 'Failed'
            try:
                md_bytes, attachments, warnings = cv.render_entry(entry, paths, cat_map)
                written_att, md_bytes = write_attachments(root, attachments, md_bytes)
                target = root / (paths[eid] + '.md')
                existed = eid in saved
                expected_hash = saved[eid]['md_checksum'] if existed else None
                outcome, extra = write_file_safe(
                    target, md_bytes, expected_hash, str(eid), str(eid), existed
                )
                item.update(files=len(written_att), warnings=warnings, result=outcome, extra=extra)
                if outcome == 'Conflict':
                    conflicts += 1
                    print('Conflict, local Obsidian note preserved:', eid, paths[eid])
                    continue
                sh = src.entry_hash(entry)
                cat_name = cv.resolve_category_name(entry, cat_map)
                folder = cv.expected_folder(cat_name)
                with con:
                    con.execute(
                        'insert or replace into notes values (?,?,?,?,?,?,?,?,?,?,?)',
                        (
                            eid,
                            sh,
                            entry.get('updatedAt') or '',
                            paths[eid],
                            digest(md_bytes),
                            json.dumps(written_att, sort_keys=True),
                            'active',
                            entry.get('title') or 'Untitled',
                            entry.get('categoryId'),
                            cat_name,
                            folder,
                        ),
                    )
                # Refresh in-memory saved map so post-apply alignment check sees latest state
                saved[eid] = {
                    'source_hash': sh,
                    'updated_at': entry.get('updatedAt') or '',
                    'path': paths[eid],
                    'md_checksum': digest(md_bytes),
                    'attachments': written_att,
                    'status': 'active',
                    'title': entry.get('title') or 'Untitled',
                    'category_id': entry.get('categoryId'),
                    'category_name': cat_name,
                    'folder': folder,
                }
                if idx % 200 == 0:
                    print(f'Synced {idx}/{len(queue)}')
            except Exception as exc:
                item.update(result='Failed', extra=str(exc))
                failed += 1
                print('Failed entry', eid, exc, file=sys.stderr)

        # 2. Mark deleted entries as missing in state (never auto-delete vault files)
        for eid in deleted_ids:
            with con:
                con.execute("update notes set status='missing' where id=?", (eid,))
            saved[eid]['status'] = 'missing'

        # 3. Sync Reading Queue.md from meta.js
        rq_path = f'{settings.VAULT_SUBDIR}/Reading Queue'
        rq_bytes = cv.render_reading_queue(meta)
        rq_source_hash = src.entry_hash(meta.get('readingQueue') or [])
        rq_prev = specials.get('reading_queue')
        if not rq_prev or rq_prev['source_hash'] != rq_source_hash or not (root / (rq_path + '.md')).exists():
            rq_outcome, rq_extra = write_file_safe(
                root / (rq_path + '.md'),
                rq_bytes,
                rq_prev['md_checksum'] if rq_prev else None,
                'reading_queue',
                'reading_queue',
                bool(rq_prev),
            )
            if rq_outcome == 'Conflict':
                conflicts += 1
                report.add_misalignment('Conflict (local edit)', None, rq_path + '.md', '', rq_extra)
            else:
                with con:
                    con.execute(
                        'insert or replace into special_files values (?,?,?,?)',
                        ('reading_queue', rq_source_hash, rq_path, digest(rq_bytes)),
                    )
                report.info.append(f'Reading Queue.md: {rq_outcome}')

        # 3b. Sync _Index.md category overview from meta.js + entries
        idx_path = f'{settings.VAULT_SUBDIR}/_Index'
        idx_bytes = cv.render_category_index(meta, entries)
        idx_source_hash = digest(idx_bytes)
        idx_prev = specials.get('category_index')
        if not idx_prev or idx_prev['source_hash'] != idx_source_hash or not (root / (idx_path + '.md')).exists():
            idx_target = root / (idx_path + '.md')
            idx_target.parent.mkdir(parents=True, exist_ok=True)
            tmp = idx_target.with_name(uuid.uuid4().hex + '.partial')
            tmp.write_bytes(idx_bytes)
            tmp.replace(idx_target)
            with con:
                con.execute(
                    'insert or replace into special_files values (?,?,?,?)',
                    ('category_index', idx_source_hash, idx_path, digest(idx_bytes)),
                )
            report.info.append('_Index.md: Updated')

        # 4. Record category snapshot and run metadata
        with con:
            con.execute(
                'insert or replace into kv(key,value) values (?,?)',
                ('categories', json.dumps(curr_cats, ensure_ascii=False, sort_keys=True)),
            )
            con.execute(
                'insert into runs(started_at,mode,git_commit,exported_date,active_count) values (?,?,?,?,?)',
                (
                    datetime.now().astimezone().isoformat(timespec='seconds'),
                    'sync',
                    ginfo.get('commit') or '',
                    meta.get('exportedDate') or '',
                    len(entries),
                ),
            )

        # 5. Full post-apply alignment check
        check_alignment(
            entries, saved, paths, source_issues, schema_changes, cat_changes,
            root, vault_reachable, report, check_conflicts=True, cat_map=cat_map,
        )
        print(f'Processed {len(queue)} · Deleted(preserved) {len(deleted_ids)} · Conflicts {conflicts} · Failed {failed}')
        return 1 if (conflicts or failed) else 0
    finally:
        if con is not None:
            con.close()


def main():
    parser = settings.parser(__doc__)
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Write a dated Markdown preview and alignment report without changing vault or state',
    )
    parser.add_argument(
        '--pull',
        action='store_true',
        help='Run git pull --ff-only on BSN_SOURCE before comparing or syncing',
    )
    parser.add_argument(
        '--pilot',
        action='store_true',
        help='Convert a small representative sample into BSN_STATE/preview without touching the vault',
    )
    args = parser.parse_args()
    if args.check:
        settings.check_paths()
    if args.pilot and args.dry_run:
        parser.error('Choose --pilot or --dry-run, not both')

    os.umask(0o077)
    settings.state.mkdir(parents=True, exist_ok=True)
    mode = 'pilot' if args.pilot else ('preview' if args.dry_run else 'sync')
    report = reporting.Report(mode)
    try:
        code = run(args, report)
    except BaseException as exc:
        report.finish(str(exc) or type(exc).__name__)
        raise
    report.finish()
    return code


if __name__ == '__main__':
    sys.exit(main())
