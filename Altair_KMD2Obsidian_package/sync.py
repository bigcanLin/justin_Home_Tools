"""Incremental sync of ~/Perforce/KMD-* Markdown & web images into Obsidian."""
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


def digest(data):
    return hashlib.sha256(data).hexdigest()


def open_state(readonly=False):
    db_path = settings.state / 'state.sqlite'
    if readonly:
        if not db_path.exists():
            return None
        return sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    con = sqlite3.connect(db_path)
    con.executescript(
        """
        create table if not exists files (
            rel_key text primary key,
            kind text not null,
            group_name text not null,
            vault_path text not null,
            source_hash text not null,
            written_hash text not null,
            status text not null,
            updated_at text not null
        );
        create table if not exists index_files (
            vault_path text primary key,
            written_hash text not null
        );
        create table if not exists kv (
            key text primary key,
            value text not null
        );
        create table if not exists runs (
            id integer primary key autoincrement,
            started_at text not null,
            mode text not null,
            active_docs integer,
            active_assets integer,
            groups_json text
        );
        """
    )
    return con


def load_saved(con):
    if con is None:
        return {}, {}, {}
    files = {}
    if con.execute("select 1 from sqlite_master where name='files'").fetchone():
        for row in con.execute(
            'select rel_key,kind,group_name,vault_path,source_hash,written_hash,status,updated_at from files'
        ):
            files[row[0]] = {
                'kind': row[1],
                'group': row[2],
                'vault_path': row[3],
                'source_hash': row[4],
                'written_hash': row[5],
                'status': row[6],
                'updated_at': row[7],
            }
    idx_files = {}
    if con.execute("select 1 from sqlite_master where name='index_files'").fetchone():
        for vp, wh in con.execute('select vault_path,written_hash from index_files'):
            idx_files[vp] = wh
    kv = {}
    if con.execute("select 1 from sqlite_master where name='kv'").fetchone():
        for k, v in con.execute('select key,value from kv'):
            kv[k] = v
    return files, idx_files, kv


def scan_source(include_groups, exclude_groups):
    """Scan KMD-* groups for .md files and web-renderable images."""
    discovered = settings.discover_groups(settings.source)
    docs = {}       # rel_key ('KMD-X/a/b.md') -> dict
    assets = {}     # rel_key ('KMD-X/media/img.png') -> dict
    group_stats = {}
    skipped_groups = []
    skipped_media_total = 0

    for group_name, group_dir in discovered:
        if include_groups and group_name not in include_groups:
            continue
        if exclude_groups and group_name in exclude_groups:
            continue

        g_docs = []
        g_assets = []
        g_skipped_media = 0

        for dirpath, dirnames, filenames in os.walk(group_dir, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith('.'))
            for fn in sorted(filenames):
                if fn.startswith('.'):
                    continue
                full = Path(dirpath) / fn
                ext = full.suffix.lower()
                rel_in_group = full.relative_to(group_dir).as_posix()
                rel_key = f'{group_name}/{rel_in_group}'
                if ext == '.md':
                    st = full.stat()
                    g_docs.append({
                        'rel_key': rel_key,
                        'group': group_name,
                        'rel_in_group': rel_in_group,
                        'full': full,
                        'size': st.st_size,
                        'mtime': st.st_mtime,
                    })
                elif ext in cv.WEB_IMAGE_EXTS:
                    st = full.stat()
                    g_assets.append({
                        'rel_key': rel_key,
                        'group': group_name,
                        'rel_in_group': rel_in_group,
                        'full': full,
                        'size': st.st_size,
                        'mtime': st.st_mtime,
                    })
                elif ext in cv.UNSUPPORTED_MEDIA_EXTS:
                    g_skipped_media += 1

        if not g_docs:
            skipped_groups.append(group_name)
            continue

        skipped_media_total += g_skipped_media
        group_stats[group_name] = {
            'docs': len(g_docs),
            'assets': len(g_assets),
            'bytes': sum(d['size'] for d in g_docs),
            'skipped_media': g_skipped_media,
            'doc_list': g_docs,
        }
        for d in g_docs:
            docs[d['rel_key']] = d
        for a in g_assets:
            assets[a['rel_key']] = a

    return docs, assets, group_stats, skipped_groups, skipped_media_total


def write_file_safe(target, data, expected_hash, conflict_slug, existed_in_state, is_binary=False):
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
        safe_slug = conflict_slug.replace('/', '__')
        ext = target.suffix or ('.bin' if is_binary else '.md')
        out = folder / f'{safe_slug}-{digest(data)[:12]}{ext}'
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

    if not is_binary:
        prior_dir = settings.state / 'prior-versions'
        prior_dir.mkdir(parents=True, exist_ok=True)
        safe_slug = conflict_slug.replace('/', '__')
        (prior_dir / f'{safe_slug}-{expected_hash[:12]}.md').write_bytes(current)

    tmp = target.with_name(uuid.uuid4().hex + '.partial')
    tmp.write_bytes(data)
    if target.read_bytes() != current:
        tmp.unlink()
        raise RuntimeError(f'Concurrent edit detected at {target}')
    tmp.replace(target)
    return 'Replaced', ''


def check_alignment(docs, assets, saved, idx_files, group_changes, root, vault_reachable, report):
    for kind, gname in group_changes:
        if kind == 'added':
            msg = f'New KMD group discovered: {gname}'
            report.info.append(msg)
            print(msg)
        elif kind == 'removed':
            msg = f'KMD group removed from source: {gname}'
            report.info.append(msg)
            report.add_misalignment('Group change', gname, f'{settings.subdir}/{gname}', '', msg)
            print(msg)

    if not vault_reachable:
        report.info.append('Vault offline: skipped live vault alignment checks.')
        return

    tracked_md = set(p.casefold() for p in idx_files)
    for rel_key, rec in sorted(saved.items()):
        vpath = rec['vault_path']
        if rec['kind'] == 'doc':
            tracked_md.add(vpath.casefold())
        if rec['status'] != 'active':
            continue
        if rec['kind'] == 'doc' and rel_key not in docs:
            continue
        if rec['kind'] == 'asset' and rel_key not in assets:
            continue
        target = root / vpath
        if not target.exists():
            kind_label = 'Missing in vault' if rec['kind'] == 'doc' else 'Missing asset'
            report.add_misalignment(
                kind_label,
                rec['group'],
                vpath,
                rel_key,
                'Tracked active file is missing from Obsidian vault',
            )
            continue
        actual_hash = digest(target.read_bytes())
        if actual_hash != rec['written_hash']:
            if rec['kind'] == 'doc':
                kind_label = 'Conflict (local edit)' if rel_key in report.docs else 'Local edit'
            else:
                kind_label = 'Modified asset'
            report.add_misalignment(
                kind_label,
                rec['group'],
                vpath,
                rel_key,
                'Vault file differs from last synced checksum',
            )

    sub_root = root / settings.subdir
    reports_prefix = (settings.reports_subdir() + '/').casefold()
    if sub_root.is_dir():
        for md_file in sorted(sub_root.rglob('*.md')):
            rel = md_file.relative_to(root).as_posix()
            if rel.casefold().startswith(reports_prefix):
                continue
            if rel.casefold() not in tracked_md:
                report.add_misalignment(
                    'Untracked vault file',
                    rel.split('/')[1] if len(rel.split('/')) > 2 else settings.subdir,
                    rel,
                    '',
                    'Markdown file exists in vault folder but is not tracked in state.sqlite',
                )


def run(args, report):
    settings.start(pilot=args.pilot, offline=args.dry_run)
    root = (settings.state / 'preview') if args.pilot else settings.vault
    vault_reachable = True if args.pilot else (root / '.obsidian').is_dir()
    report.vault_reachable = vault_reachable

    include_groups = {g.strip() for g in (args.include_groups or '').split(',') if g.strip()}
    exclude_groups = {g.strip() for g in (args.exclude_groups or '').split(',') if g.strip()}
    add_fm = not args.no_frontmatter

    docs, assets, group_stats, skipped_groups, skipped_media = scan_source(include_groups, exclude_groups)
    report.active_docs = len(docs)
    report.active_assets = len(assets)
    report.skipped_media = skipped_media
    report.info.append(
        f"Groups with Markdown ({len(group_stats)}): {', '.join(sorted(group_stats))}"
        + (f" · Skipped (0 .md): {', '.join(sorted(skipped_groups))}" if skipped_groups else '')
    )

    now_iso = datetime.now().astimezone().isoformat(timespec='seconds')

    if args.pilot:
        # Sample up to 2 docs per group into BSN/KMD state preview dir
        sample_keys = []
        for gname in sorted(group_stats):
            for d in group_stats[gname]['doc_list'][:2]:
                sample_keys.append(d['rel_key'])
        for rel_key in sample_keys:
            d = docs[rel_key]
            vpath = f'{settings.subdir}/{rel_key}'
            item = report.add_doc(rel_key, d['group'], ['Added'], vpath)
            raw = d['full'].read_bytes()
            out_bytes = cv.render_markdown(raw, d['group'], d['rel_in_group'], d['mtime'], add_frontmatter=add_fm)
            target = root / vpath
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(out_bytes)
            item['result'] = 'Created'
        # Also write sample root _Index.md
        idx_target = root / settings.subdir / '_Index.md'
        idx_target.parent.mkdir(parents=True, exist_ok=True)
        idx_target.write_bytes(cv.render_root_index(settings.subdir, group_stats, now_iso, skipped_groups))
        report.info.append(f'Pilot wrote {len(sample_keys)} sample notes + _Index.md into {root}')
        return 0

    con = open_state(readonly=args.dry_run)
    try:
        saved, idx_files, kv = load_saved(con)
        prev_groups = set(json.loads(kv['groups'])) if 'groups' in kv else None
        curr_groups = set(group_stats.keys())
        group_changes = []
        if prev_groups is not None:
            for g in sorted(curr_groups - prev_groups):
                group_changes.append(('added', g))
            for g in sorted(prev_groups - curr_groups):
                group_changes.append(('removed', g))

        # Plan Markdown changes
        doc_queue = []
        deleted_docs = []
        source_hashes = {}
        for rel_key in sorted(docs):
            d = docs[rel_key]
            raw = d['full'].read_bytes()
            sh = digest(raw)
            source_hashes[rel_key] = (raw, sh)
            vpath = f'{settings.subdir}/{rel_key}'
            rec = saved.get(rel_key)
            if rec is None:
                doc_queue.append(rel_key)
                report.add_doc(rel_key, d['group'], ['Added'], vpath, updated_at=now_iso)
            else:
                events = []
                if rec['status'] != 'active':
                    events.append('Restored')
                if rec['source_hash'] != sh:
                    events.append('Updated')
                if events:
                    doc_queue.append(rel_key)
                    report.add_doc(rel_key, d['group'], events, rec['vault_path'], updated_at=rec['updated_at'])

        for rel_key, rec in sorted(saved.items()):
            if rec['kind'] != 'doc':
                continue
            if rel_key not in docs and rec['status'] != 'missing':
                deleted_docs.append(rel_key)
                report.add_doc(
                    rel_key,
                    rec['group'],
                    ['Deleted'],
                    rec['vault_path'],
                    result='Preserved',
                    updated_at=rec['updated_at'],
                )

        # Plan asset changes
        asset_queue = []
        deleted_assets = []
        asset_hashes = {}
        for rel_key in sorted(assets):
            a = assets[rel_key]
            raw = a['full'].read_bytes()
            sh = digest(raw)
            asset_hashes[rel_key] = (raw, sh)
            rec = saved.get(rel_key)
            if rec is None or rec['status'] != 'active' or rec['source_hash'] != sh:
                asset_queue.append(rel_key)
        for rel_key, rec in sorted(saved.items()):
            if rec['kind'] == 'asset' and rel_key not in assets and rec['status'] != 'missing':
                deleted_assets.append(rel_key)

        report.info.append(
            f'Markdown unchanged: {len(docs) - len(doc_queue)} · queued: {len(doc_queue)} · '
            f'web images queued: {len(asset_queue)}'
        )

        if args.dry_run:
            for rel_key in doc_queue:
                d = docs[rel_key]
                raw, _ = source_hashes[rel_key]
                try:
                    cv.render_markdown(raw, d['group'], d['rel_in_group'], d['mtime'], add_frontmatter=add_fm)
                    report.docs[rel_key]['result'] = 'Preview'
                except Exception as exc:
                    report.docs[rel_key].update(result='Failed', extra=str(exc))
            if asset_queue:
                report.asset_counts['Preview'] = len(asset_queue)
            if deleted_assets:
                report.asset_counts['Preserved(deleted)'] = len(deleted_assets)
            check_alignment(docs, assets, saved, idx_files, group_changes, root, vault_reachable, report)
            return 1 if any(r['result'] == 'Failed' for r in report.docs.values()) else 0

        if not vault_reachable:
            sys.exit(f'Vault unavailable at {root}')

        conflicts = 0
        failed = 0

        # 1. Sync Markdown documents (per-file commit for resumability)
        for idx, rel_key in enumerate(doc_queue, 1):
            d = docs[rel_key]
            item = report.docs[rel_key]
            item['result'] = 'Failed'
            try:
                raw, sh = source_hashes[rel_key]
                out_bytes = cv.render_markdown(raw, d['group'], d['rel_in_group'], d['mtime'], add_frontmatter=add_fm)
                vpath = saved[rel_key]['vault_path'] if rel_key in saved else f'{settings.subdir}/{rel_key}'
                target = root / vpath
                existed = rel_key in saved
                expected_hash = saved[rel_key]['written_hash'] if existed else None
                outcome, extra = write_file_safe(target, out_bytes, expected_hash, rel_key, existed, is_binary=False)
                item.update(result=outcome, extra=extra)
                if outcome == 'Conflict':
                    conflicts += 1
                    print('Conflict, local Obsidian note preserved:', vpath)
                    continue
                wh = digest(out_bytes)
                with con:
                    con.execute(
                        'insert or replace into files values (?,?,?,?,?,?,?,?)',
                        (rel_key, 'doc', d['group'], vpath, sh, wh, 'active', now_iso),
                    )
                saved[rel_key] = {
                    'kind': 'doc',
                    'group': d['group'],
                    'vault_path': vpath,
                    'source_hash': sh,
                    'written_hash': wh,
                    'status': 'active',
                    'updated_at': now_iso,
                }
                if idx % 100 == 0:
                    print(f'Synced docs {idx}/{len(doc_queue)}')
            except Exception as exc:
                item.update(result='Failed', extra=str(exc))
                failed += 1
                print('Failed doc', rel_key, exc, file=sys.stderr)

        # 2. Sync web image assets
        for idx, rel_key in enumerate(asset_queue, 1):
            a = assets[rel_key]
            try:
                raw, sh = asset_hashes[rel_key]
                vpath = saved[rel_key]['vault_path'] if rel_key in saved else f'{settings.subdir}/{rel_key}'
                target = root / vpath
                existed = rel_key in saved
                expected_hash = saved[rel_key]['written_hash'] if existed else None
                outcome, extra = write_file_safe(target, raw, expected_hash, rel_key, existed, is_binary=True)
                report.asset_counts[outcome] += 1
                if outcome == 'Conflict':
                    conflicts += 1
                    report.add_misalignment('Conflict (asset)', a['group'], vpath, rel_key, extra)
                    continue
                with con:
                    con.execute(
                        'insert or replace into files values (?,?,?,?,?,?,?,?)',
                        (rel_key, 'asset', a['group'], vpath, sh, sh, 'active', now_iso),
                    )
                saved[rel_key] = {
                    'kind': 'asset',
                    'group': a['group'],
                    'vault_path': vpath,
                    'source_hash': sh,
                    'written_hash': sh,
                    'status': 'active',
                    'updated_at': now_iso,
                }
                if idx % 200 == 0:
                    print(f'Synced images {idx}/{len(asset_queue)}')
            except Exception as exc:
                report.asset_counts['Failed'] += 1
                failed += 1
                print('Failed asset', rel_key, exc, file=sys.stderr)

        # 3. Mark deleted source docs/assets as missing (never auto-delete in vault)
        for rel_key in deleted_docs:
            with con:
                con.execute("update files set status='missing' where rel_key=?", (rel_key,))
            saved[rel_key]['status'] = 'missing'
        for rel_key in deleted_assets:
            with con:
                con.execute("update files set status='missing' where rel_key=?", (rel_key,))
            saved[rel_key]['status'] = 'missing'
            report.asset_counts['Preserved(deleted)'] += 1

        # 4. Generate / refresh MOC _Index.md files when changes occurred or index missing
        need_index = bool(doc_queue or deleted_docs or group_changes or not idx_files)
        root_idx_rel = f'{settings.subdir}/_Index.md'
        if not (root / root_idx_rel).exists():
            need_index = True
        if need_index and not args.no_index:
            index_payloads = {
                root_idx_rel: cv.render_root_index(settings.subdir, group_stats, now_iso, skipped_groups)
            }
            for gname, st in sorted(group_stats.items()):
                index_payloads[f'{settings.subdir}/{gname}/_Index.md'] = cv.render_group_index(
                    settings.subdir, gname, st['doc_list'], now_iso
                )
            for idx_rel, payload in index_payloads.items():
                target = root / idx_rel
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists() or target.read_bytes() != payload:
                    tmp = target.with_name(uuid.uuid4().hex + '.partial')
                    tmp.write_bytes(payload)
                    tmp.replace(target)
                wh = digest(payload)
                with con:
                    con.execute('insert or replace into index_files values (?,?)', (idx_rel, wh))
                idx_files[idx_rel] = wh
            report.info.append(f'Updated {len(index_payloads)} MOC _Index.md file(s).')

        # 5. Record group snapshot & run metadata
        with con:
            con.execute(
                'insert or replace into kv(key,value) values (?,?)',
                ('groups', json.dumps(sorted(curr_groups), ensure_ascii=False)),
            )
            con.execute(
                'insert into runs(started_at,mode,active_docs,active_assets,groups_json) values (?,?,?,?,?)',
                (now_iso, 'sync', len(docs), len(assets), json.dumps(sorted(curr_groups), ensure_ascii=False)),
            )

        # 6. Post-sync alignment check
        check_alignment(docs, assets, saved, idx_files, group_changes, root, vault_reachable, report)
        print(
            f'Processed docs={len(doc_queue)} images={len(asset_queue)} · '
            f'Deleted(preserved)={len(deleted_docs)} · Conflicts={conflicts} · Failed={failed}'
        )
        return 1 if (conflicts or failed) else 0
    finally:
        if con is not None:
            con.close()


def main():
    parser = settings.parser(__doc__)
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Write a dated Markdown preview and alignment report without modifying vault or state',
    )
    parser.add_argument(
        '--pilot',
        action='store_true',
        help='Copy up to 2 sample notes per KMD-* group into KMD_STATE/preview without touching the vault',
    )
    parser.add_argument(
        '--no-frontmatter',
        action='store_true',
        help='Copy Markdown bytes verbatim without prepending YAML frontmatter',
    )
    parser.add_argument(
        '--no-index',
        action='store_true',
        help='Skip generating _Index.md MOC navigation pages',
    )
    parser.add_argument(
        '--include-groups',
        help='Comma-separated KMD-* folder names to include (default: all KMD-* folders)',
    )
    parser.add_argument(
        '--exclude-groups',
        help='Comma-separated KMD-* folder names to exclude',
    )
    args = parser.parse_args()
    settings.configure(args)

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
