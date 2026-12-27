"""Convert Bigcan_StudyNote entries and meta.js reading queue into Obsidian Markdown."""
import base64
import json
import mimetypes
import re
from pathlib import Path
from settings import VAULT_SUBDIR

ORIGINAL_SOURCE_LABELS = {
    'instapaper_reader': 'Instapaper 閱讀模式',
    'original_site': '原網站',
    'manual': '手動貼上',
}


def clean(name):
    """Sanitize a filename or folder name for Obsidian and SMB/Windows."""
    s = re.sub(r'[\\/:*?"<>|#^\[\]\x00-\x1f]', '_', name or '').strip(' .')
    return s.encode('utf-8')[:180].decode('utf-8', errors='ignore').strip(' .') or 'Untitled'


def clean_tag(tag):
    """Convert a source tag into an Obsidian-valid YAML tag."""
    s = re.sub(r'[^\w/-]+', '_', (tag or '').strip())
    s = re.sub(r'_+', '_', s)
    s = re.sub(r'/+', '/', s).strip('/_')
    if not s:
        return ''
    if s.isdigit():
        s = 'tag_' + s
    return s


def expected_folder(category_name):
    cat = clean(category_name) if category_name else 'Unfiled'
    return f'{VAULT_SUBDIR}/Notes/{cat}'


def expected_path(entry):
    """Canonical vault-relative path (without .md) derived from current source category + title."""
    return f"{expected_folder(entry.get('categoryName'))}/{clean(entry.get('title'))}"


def _escape_table(value):
    return ' '.join(str(value or '').splitlines()).replace('|', r'\|').strip()


def _demote_headings(text, min_level=3):
    """Demote Markdown headings inside nested note fields so Obsidian Outline nests cleanly."""
    if not text:
        return ''
    out = []
    for line in str(text).splitlines():
        m = re.match(r'^(#{1,6})(\s+.*)$', line)
        if m:
            level = min(6, max(min_level, len(m.group(1)) + 1))
            out.append('#' * level + m.group(2))
        else:
            out.append(line)
    return '\n'.join(out)


def _format_bullets(items):
    return '\n'.join(f'- {str(item).strip()}' for item in items if str(item).strip())


def _format_frontmatter(meta):
    lines = ['---']
    for k, v in meta.items():
        if v is None or v == '' or v == []:
            continue
        lines.append(f'{k}: {json.dumps(v, ensure_ascii=False)}')
    lines.append('---')
    return '\n'.join(lines)


def _extract_images(entry):
    """Decode base64 images into (relative_path, raw_bytes, caption) tuples."""
    eid = entry['id']
    images = sorted(entry.get('images') or [], key=lambda x: (x.get('sortOrder') or 0, x.get('id') or 0))
    extracted = []
    warnings = []
    for idx, im in enumerate(images, 1):
        b64 = im.get('dataBase64') or ''
        if not b64:
            warnings.append(f"Image #{idx} missing dataBase64")
            continue
        try:
            raw = base64.b64decode(b64, validate=True)
        except Exception as exc:
            warnings.append(f"Image #{idx} decode failed: {exc}")
            continue
        mime = im.get('mimeType') or 'image/png'
        ext = mimetypes.guess_extension(mime) or '.bin'
        if ext == '.jpe':
            ext = '.jpg'
        img_id = im.get('id', idx)
        rel_path = f'{VAULT_SUBDIR}/Attachments/{eid}-{img_id}{ext}'
        extracted.append((rel_path, raw, (im.get('caption') or '').strip()))
    return extracted, warnings


def render_entry(entry, paths):
    """Render one Bigcan_StudyNote entry into (markdown_bytes, attachments_dict, warnings)."""
    eid = entry['id']
    raw_tags = [t for t in (entry.get('tags') or []) if str(t).strip()]
    obsidian_tags = []
    seen_tags = set()
    for t in raw_tags:
        ct = clean_tag(t)
        if ct and ct.casefold() not in seen_tags:
            seen_tags.add(ct.casefold())
            obsidian_tags.append(ct)

    frontmatter = {
        'title': entry.get('title') or 'Untitled',
        'study_note_id': eid,
        'entry_no': entry.get('entryNo'),
        'category': entry.get('categoryName'),
        'category_id': entry.get('categoryId'),
        'import_status': entry.get('importStatus'),
        'import_source': entry.get('importSource'),
        'import_folder': entry.get('importFolder'),
        'tags': obsidian_tags,
        'study_note_tags': raw_tags if raw_tags != obsidian_tags else None,
        'source': entry.get('originalUrl'),
        'author': entry.get('author'),
        'source_name': entry.get('sourceLabel') or entry.get('sourceName'),
        'saved': entry.get('savedDate'),
        'article_date': entry.get('articleDate'),
        'article_revised_date': entry.get('articleRevisedDate'),
        'created': entry.get('createdAt'),
        'updated': entry.get('updatedAt'),
        'has_original': bool(entry.get('originalText')),
    }

    sections = [_format_frontmatter(frontmatter), '']
    sections.append(f"# {entry.get('title') or 'Untitled'}")
    if entry.get('subtitle'):
        sections.append(f"*{entry['subtitle'].strip()}*")

    # Compact metadata & link bar
    meta_bits = []
    if entry.get('categoryName'):
        meta_bits.append(entry['categoryName'])
    if entry.get('importStatus'):
        meta_bits.append('已整理' if entry['importStatus'] == 'organized' else '待整理')
    if entry.get('author'):
        meta_bits.append(entry['author'])
    if entry.get('sourceLabel') or entry.get('sourceName'):
        meta_bits.append(entry.get('sourceLabel') or entry.get('sourceName'))
    if entry.get('savedDate'):
        meta_bits.append('儲存 ' + str(entry['savedDate'])[:10])
    if entry.get('articleDate'):
        meta_bits.append('文章 ' + str(entry['articleDate']))
    if entry.get('dateLabel'):
        meta_bits.append(str(entry['dateLabel']))
    if meta_bits:
        sections.append('')
        sections.append('> ' + ' · '.join(meta_bits))

    links = []
    orig_url = entry.get('originalUrl')
    if orig_url:
        links.append(f'[原文連結]({orig_url})')
    if entry.get('instapaperReadUrl'):
        links.append(f"[Instapaper 閱讀模式]({entry['instapaperReadUrl']})")
    seen_urls = {orig_url, entry.get('instapaperReadUrl')}
    for ext in entry.get('externalLinks') or []:
        url = ext.get('url')
        if url and url not in seen_urls:
            seen_urls.add(url)
            label = ext.get('label') or '連結'
            links.append(f'[{label}]({url})')
    if links:
        sections.append('')
        sections.append(' · '.join(links))

    # Images
    extracted_images, warnings = _extract_images(entry)
    attachments = {}
    if extracted_images:
        sections.append('')
        for rel_path, raw, caption in extracted_images:
            attachments[rel_path] = raw
            sections.append(f'![[{rel_path}]]')
            if caption:
                sections.append(f'*{caption}*')
            sections.append('')

    def add_section(heading, body):
        if body and str(body).strip():
            sections.append('')
            sections.append(f'## {heading}')
            sections.append('')
            sections.append(str(body).strip())

    # Cornell note sections (matching index.html order)
    add_section('核心主張', entry.get('coreClaim'))
    add_section('關鍵詞 / 提問（線索）', _format_bullets(entry.get('cues') or []))
    add_section('重點整理', _format_bullets(entry.get('keyPoints') or []))
    add_section('完整內容整理', _demote_headings(entry.get('fullContent')))

    if entry.get('concepts'):
        rows = ['| 概念 | 說明 |', '| --- | --- |']
        for c in entry['concepts']:
            rows.append(f"| **{_escape_table(c.get('term'))}** | {_escape_table(c.get('meaning'))} |")
        add_section('關鍵概念', '\n'.join(rows))

    if entry.get('today'):
        rows = ['| 當時 | 今天 | 狀態 |', '| --- | --- | --- |']
        for t in entry['today']:
            rows.append(
                f"| {_escape_table(t.get('then'))} | {_escape_table(t.get('now'))} | {_escape_table(t.get('status'))} |"
            )
        add_section('與今天對照', '\n'.join(rows))

    add_section('預測命中', _format_bullets(entry.get('hits') or []))
    add_section('預測未中', _format_bullets(entry.get('misses') or []))

    if entry.get('scores'):
        sc = entry['scores']
        note = f"（{sc['predictionNote']}）" if sc.get('predictionNote') else ''
        score_line = (
            f"洞見 {sc.get('insight', '—')}/10 · "
            f"論證 {sc.get('argument', '—')}/10 · "
            f"年份預測 {sc.get('prediction', '—')}/10{note}"
        )
        add_section('評分', score_line)

    add_section('一句摘要', entry.get('summary'))
    if entry.get('excerpt') and entry['excerpt'].strip() != (entry.get('summary') or '').strip():
        add_section('摘錄', entry['excerpt'])

    add_section('小兔評論', _demote_headings(entry.get('commentary')))
    add_section('我的想法', _demote_headings(entry.get('myThoughts')))
    add_section('待追蹤問題', _format_bullets(entry.get('openQuestions') or []))

    if entry.get('reviewNotes'):
        parts = []
        for rev in entry['reviewNotes']:
            rtitle = (rev.get('title') or '').strip()
            rbody = (rev.get('body') or '').strip()
            if rtitle:
                parts.append(f'### {rtitle}')
            if rbody:
                parts.append(_demote_headings(rbody, min_level=4))
        add_section('後續復盤', '\n\n'.join(parts))

    if entry.get('related'):
        rel_lines = []
        for rel in entry['related']:
            rid = rel.get('id')
            rtitle = (rel.get('title') or f'Entry {rid}').strip()
            reason = (rel.get('relation') or '').strip()
            target_path = paths.get(rid)
            if target_path:
                safe_title = rtitle.replace('|', '｜').replace(']', '）')
                link = f'[[{target_path}|{safe_title}]]'
            else:
                link = rtitle
                warnings.append(f'Unresolved related entry id={rid}')
            rel_lines.append(f'- {link}' + (f' — {reason}' if reason else ''))
        add_section('相關條目', '\n'.join(rel_lines))

    if entry.get('originalText'):
        src_label = ORIGINAL_SOURCE_LABELS.get(
            entry.get('originalTextSource'),
            entry.get('originalTextSource') or '',
        )
        orig_meta = []
        if src_label:
            orig_meta.append(f'來源：{src_label}')
        if entry.get('originalTextFetchedAt'):
            orig_meta.append('存入 ' + str(entry['originalTextFetchedAt'])[:10])
        char_count = entry.get('originalTextCharCount') or len(entry['originalText'])
        orig_meta.append(f'{char_count} 字')
        orig_body = f"> {' · '.join(orig_meta)}\n\n{entry['originalText'].strip()}"
        add_section('原文（閱讀模式）', orig_body)

    md_text = '\n'.join(sections).rstrip() + '\n'
    return md_text.encode('utf-8'), attachments, warnings


def render_reading_queue(meta):
    """Render meta.js readingQueue into Bigcan_StudyNote/Reading Queue.md."""
    cat_map = {c['id']: c['name'] for c in (meta.get('categories') or [])}
    queue = sorted(meta.get('readingQueue') or [], key=lambda x: (x.get('sortOrder') or 0, x.get('id') or 0))
    frontmatter = {
        'title': 'Bigcan StudyNote — Reading Queue',
        'study_note_special': 'reading_queue',
        'exported_date': meta.get('exportedDate'),
        'total_entries': meta.get('total'),
    }
    lines = [
        _format_frontmatter(frontmatter),
        '',
        '# 待讀清單（Reading Queue）',
        '',
        f"> 匯出日期：{meta.get('exportedDate', '—')} · 總條目：{meta.get('total', '—')} · 已整理：{meta.get('organized', '—')} · 有原文：{meta.get('withOriginal', '—')}",
        '',
    ]
    if not queue:
        lines.append('目前沒有待讀清單項目。')
    else:
        for item in queue:
            done = item.get('status') == 'done'
            box = 'x' if done else ' '
            title = item.get('title') or 'Untitled'
            url = item.get('url')
            title_md = f'[{title}]({url})' if url else title
            author = f" — {item['author']}" if item.get('author') else ''
            cat = cat_map.get(item.get('categoryId'), '')
            cat_str = f' `[{cat}]`' if cat else ''
            lines.append(f'- [{box}] {title_md}{author}{cat_str}')
            if item.get('reason'):
                lines.append(f"  - 理由：{item['reason']}")
    return ('\n'.join(lines).rstrip() + '\n').encode('utf-8')
