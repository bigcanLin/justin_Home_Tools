"""Lightweight Obsidian Markdown preparation and MOC index generation for Altair KMD."""
import json
import re
from datetime import datetime
from pathlib import Path

WEB_IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp', '.bmp'}
UNSUPPORTED_MEDIA_EXTS = {'.wmf', '.emf'}
CHIP_HINTS = ('1250', '1255', '1350', '1550')


def clean_tag(value):
    s = re.sub(r'[^\w/-]+', '_', (value or '').strip())
    s = re.sub(r'_+', '_', s)
    s = re.sub(r'/+', '/', s).strip('/_')
    if not s:
        return ''
    if s.isdigit():
        s = 'tag_' + s
    return s


def has_frontmatter(text):
    t = text.lstrip('\ufeff')
    return t.startswith('---\n') or t.startswith('---\r\n')


def infer_title(text, path):
    for line in text.splitlines()[:40]:
        m = re.match(r'^#\s+(.+?)\s*$', line)
        if m:
            title = m.group(1).strip()
            if title:
                return title
    return path.stem.strip() or 'Untitled'


def infer_chips(rel_path):
    text = str(rel_path).upper()
    chips = []
    for chip in CHIP_HINTS:
        if re.search(rf'(^|[^0-9])(ALT)?{chip}([^0-9]|$)', text):
            chips.append(f'ALT{chip}')
    return chips


def render_markdown(raw_bytes, group, rel_in_group, mtime, add_frontmatter=True):
    """Return UTF-8 Markdown bytes, optionally prepending minimal Obsidian YAML frontmatter."""
    if not add_frontmatter:
        return raw_bytes

    text = raw_bytes.decode('utf-8', errors='replace')
    if has_frontmatter(text):
        return raw_bytes

    rel_posix = Path(rel_in_group).as_posix()
    group_slug = clean_tag(group.removeprefix('KMD-').lower()) or 'kmd'
    chips = infer_chips(f'{group}/{rel_posix}')
    tags = ['kmd', f'kmd/{group_slug}']
    for chip in chips:
        tags.append(f'kmd/{chip.lower()}')
    if Path(rel_posix).name.upper().startswith('TRD-') or group == 'KMD-KNOWLEDGE':
        tags.append('kmd/internal')

    # Deduplicate preserving order
    seen = set()
    uniq_tags = []
    for t in tags:
        ct = clean_tag(t)
        if ct and ct.casefold() not in seen:
            seen.add(ct.casefold())
            uniq_tags.append(ct)

    meta = {
        'title': infer_title(text, Path(rel_posix)),
        'kmd_group': group,
        'kmd_source_path': f'{group}/{rel_posix}',
        'kmd_chips': chips if chips else None,
        'source_updated': datetime.fromtimestamp(mtime).astimezone().isoformat(timespec='seconds'),
        'tags': uniq_tags,
    }
    lines = ['---']
    for k, v in meta.items():
        if v is None or v == '' or v == []:
            continue
        lines.append(f'{k}: {json.dumps(v, ensure_ascii=False)}')
    lines.append('---')
    header = '\n'.join(lines) + '\n\n'
    body = text.lstrip('\ufeff')
    return (header + body).encode('utf-8')


def _fmt_size(nbytes):
    if nbytes >= 1024 * 1024:
        return f'{nbytes / (1024 * 1024):.2f} MB'
    if nbytes >= 1024:
        return f'{nbytes / 1024:.0f} KB'
    return f'{nbytes} B'


def render_root_index(subdir, group_stats, generated_at, skipped_groups):
    """Render top-level <subdir>/_Index.md MOC."""
    total_docs = sum(g['docs'] for g in group_stats.values())
    total_assets = sum(g['assets'] for g in group_stats.values())
    total_bytes = sum(g['bytes'] for g in group_stats.values())
    lines = [
        '---',
        f'title: {json.dumps(subdir + " — Index", ensure_ascii=False)}',
        'kmd_special: "root_index"',
        f'updated: {json.dumps(generated_at, ensure_ascii=False)}',
        'tags: ["kmd", "kmd/index"]',
        '---',
        '',
        f'# {subdir} — Index',
        '',
        f'> Updated {generated_at} · **{total_docs}** Markdown documents ({_fmt_size(total_bytes)}) · **{total_assets}** web image assets',
        '',
        '## KMD Groups',
        '',
        '| Group | Index | Markdown docs | Web images | Size | Skipped `.wmf/.emf` |',
        '|---|---|---:|---:|---:|---:|',
    ]
    for group in sorted(group_stats):
        st = group_stats[group]
        link = f'[[{subdir}/{group}/_Index\\|{group}]]'
        lines.append(
            f"| `{group}` | {link} | {st['docs']} | {st['assets']} | {_fmt_size(st['bytes'])} | {st['skipped_media']} |"
        )
    if skipped_groups:
        lines += [
            '',
            '## Groups Without Markdown (Skipped)',
            '',
            *[f'- `{g}` (0 `.md` files)' for g in sorted(skipped_groups)],
        ]
    return ('\n'.join(lines) + '\n').encode('utf-8')


def render_group_index(subdir, group, docs, generated_at):
    """Render per-group <subdir>/<group>/_Index.md MOC grouped by subfolder."""
    total_bytes = sum(d['size'] for d in docs)
    lines = [
        '---',
        f'title: {json.dumps(group + " — Index", ensure_ascii=False)}',
        'kmd_special: "group_index"',
        f'kmd_group: {json.dumps(group, ensure_ascii=False)}',
        f'updated: {json.dumps(generated_at, ensure_ascii=False)}',
        f'tags: ["kmd", "kmd/index", {json.dumps("kmd/" + (clean_tag(group.removeprefix("KMD-").lower()) or "kmd"), ensure_ascii=False)}]',
        '---',
        '',
        f'# {group}',
        '',
        f'> Back to [[{subdir}/_Index|{subdir} Index]] · **{len(docs)}** Markdown documents ({_fmt_size(total_bytes)})',
        '',
    ]
    by_folder = {}
    for d in sorted(docs, key=lambda x: x['rel_in_group'].casefold()):
        parent = Path(d['rel_in_group']).parent.as_posix()
        by_folder.setdefault('' if parent == '.' else parent, []).append(d)

    for folder, items in sorted(by_folder.items()):
        if folder:
            lines += [f'## {folder}', '']
        for d in items:
            target = f"{subdir}/{group}/{d['rel_in_group']}"
            target_no_ext = target[:-3] if target.lower().endswith('.md') else target
            label = Path(d['rel_in_group']).stem.replace('|', '｜').replace(']', '）')
            large = ' ⚠️ >1 MB' if d['size'] >= 1024 * 1024 else ''
            lines.append(f"- [[{target_no_ext}|{label}]] ({_fmt_size(d['size'])}{large})")
        lines.append('')
    return ('\n'.join(lines).rstrip() + '\n').encode('utf-8')
