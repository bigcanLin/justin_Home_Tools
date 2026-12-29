"""Read-only loader and git helper for Bigcan_StudyNote (meta.js + data-*.js)."""
import base64
import hashlib
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

META_PREFIX = 'window.NB_META='
META_SUFFIX = ';'
DATA_PREFIX = 'window.NB=(window.NB||[]).concat('
DATA_SUFFIX = ');'

KNOWN_REPO_FILES = {'.git', '.gitignore', 'README.md', 'index.html', 'meta.js'}
SHARD_RE = re.compile(r'^data-\d+\.js$')

KNOWN_META_KEYS = {
    'categories', 'exportedDate', 'organized', 'readingQueue', 'total', 'withImages', 'withOriginal',
}
KNOWN_CATEGORY_KEYS = {'description', 'entryCount', 'id', 'name', 'sortOrder'}
KNOWN_READING_QUEUE_KEYS = {
    'author', 'categoryId', 'createdAt', 'id', 'reason', 'sortOrder', 'status', 'title', 'url',
}
KNOWN_ENTRY_KEYS = {
    'articleDate', 'articleDatePrecision', 'articleRevisedDate', 'author', 'categoryId',
    'categoryName', 'commentary', 'concepts', 'coreClaim', 'createdAt', 'cues', 'dateLabel',
    'diagramType', 'entryNo', 'excerpt', 'externalLinks', 'fullContent', 'hits', 'id', 'images',
    'importFolder', 'importSource', 'importStatus', 'instapaperId', 'instapaperReadUrl',
    'instapaperUrl', 'keyPoints', 'misses', 'myThoughts', 'openQuestions', 'originalText',
    'originalTextCharCount', 'originalTextFetchedAt', 'originalTextSource', 'originalUrl',
    'related', 'reviewNotes', 'savedDate', 'scores', 'sourceLabel', 'sourceName', 'subtitle',
    'summary', 'tags', 'title', 'today', 'updatedAt',
}
KNOWN_SUBKEYS = {
    'concepts': {'meaning', 'term'},
    'today': {'now', 'status', 'then'},
    'reviewNotes': {'body', 'createdAt', 'id', 'title', 'updatedAt'},
    'related': {'entryNo', 'id', 'relation', 'title'},
    'externalLinks': {'id', 'label', 'sortOrder', 'url'},
    'images': {'byteSize', 'caption', 'dataBase64', 'id', 'mimeType', 'sortOrder'},
    'scores': {'argument', 'insight', 'prediction', 'predictionNote'},
}
STR_LIST_FIELDS = ('cues', 'keyPoints', 'hits', 'misses', 'openQuestions', 'tags')


def _strip_js_wrapper(text, prefix, suffix, filename):
    body = text.strip()
    if not body.startswith(prefix) or not body.endswith(suffix):
        raise ValueError(f'Unexpected JS wrapper format in {filename}')
    return json.loads(body[len(prefix):-len(suffix)])


def entry_hash(entry):
    """Canonical SHA-256 of a source entry so any content/metadata edit is detected."""
    canonical = json.dumps(entry, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def git_info(repo):
    """Inspect git HEAD, branch, and working-tree cleanliness (read-only)."""
    info = {'is_git': (repo / '.git').exists(), 'commit': '', 'branch': '', 'dirty': False, 'error': ''}
    if not info['is_git']:
        return info
    try:
        info['commit'] = subprocess.check_output(
            ['git', '-C', str(repo), 'rev-parse', '--short', 'HEAD'],
            text=True,
            stderr=subprocess.PIPE,
        ).strip()
        info['branch'] = subprocess.check_output(
            ['git', '-C', str(repo), 'rev-parse', '--abbrev-ref', 'HEAD'],
            text=True,
            stderr=subprocess.PIPE,
        ).strip()
        porcelain = subprocess.check_output(
            ['git', '-C', str(repo), 'status', '--porcelain'],
            text=True,
            stderr=subprocess.PIPE,
        ).strip()
        info['dirty'] = bool(porcelain)
    except (OSError, subprocess.CalledProcessError) as exc:
        info['error'] = str(exc)
    return info


def git_pull(repo):
    """Run fast-forward-only git pull on the source repository."""
    if not (repo / '.git').exists():
        raise RuntimeError(f'Not a git repository: {repo}')
    result = subprocess.run(
        ['git', '-C', str(repo), 'pull', '--ff-only'],
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        msg = (result.stderr or result.stdout).strip()
        raise RuntimeError(f'git pull --ff-only failed: {msg}')
    return (result.stdout or '').strip()


def diff_categories(prev_map, categories):
    """Compare previous {id_str: name} snapshot with current meta.js categories."""
    curr_map = {str(c['id']): (c.get('name') or '') for c in (categories or []) if c.get('id') is not None}
    if prev_map is None:
        return [], curr_map
    changes = []
    for cid in sorted(set(prev_map) | set(curr_map), key=lambda x: (int(x) if x.isdigit() else 10**9, x)):
        if cid not in prev_map:
            changes.append(('added', cid, '', curr_map[cid]))
        elif cid not in curr_map:
            changes.append(('removed', cid, prev_map[cid], ''))
        elif prev_map[cid] != curr_map[cid]:
            changes.append(('renamed', cid, prev_map[cid], curr_map[cid]))
    return changes, curr_map


def _check_schema(repo, meta, entries):
    """Detect upstream file, meta.js, or data-*.js schema additions/shape changes."""
    schema_changes = []

    unexpected_files = sorted(
        p.name for p in repo.iterdir()
        if p.name not in KNOWN_REPO_FILES and not SHARD_RE.match(p.name)
    )
    if unexpected_files:
        schema_changes.append('New repo file(s)/folder(s): ' + ', '.join(unexpected_files))

    unknown_meta = sorted(set(meta.keys()) - KNOWN_META_KEYS)
    if unknown_meta:
        schema_changes.append('New meta.js key(s): ' + ', '.join(unknown_meta))

    unknown_cat = sorted({k for c in (meta.get('categories') or []) if isinstance(c, dict) for k in c} - KNOWN_CATEGORY_KEYS)
    if unknown_cat:
        schema_changes.append('New meta.js categories key(s): ' + ', '.join(unknown_cat))

    unknown_rq = sorted({k for r in (meta.get('readingQueue') or []) if isinstance(r, dict) for k in r} - KNOWN_READING_QUEUE_KEYS)
    if unknown_rq:
        schema_changes.append('New meta.js readingQueue key(s): ' + ', '.join(unknown_rq))

    unknown_entry = Counter()
    unknown_sub = {field: set() for field in KNOWN_SUBKEYS}
    bad_types = set()

    for entry in entries.values():
        for k in entry:
            if k not in KNOWN_ENTRY_KEYS:
                unknown_entry[k] += 1
        for field in STR_LIST_FIELDS:
            val = entry.get(field)
            if val is not None and (not isinstance(val, list) or any(not isinstance(x, str) for x in val)):
                bad_types.add(f'{field} expected list[str]')
        for field, allowed in KNOWN_SUBKEYS.items():
            val = entry.get(field)
            if val is None:
                continue
            if field == 'scores':
                if not isinstance(val, dict):
                    bad_types.add('scores expected dict')
                else:
                    unknown_sub[field].update(set(val.keys()) - allowed)
            else:
                if not isinstance(val, list) or any(not isinstance(x, dict) for x in val):
                    bad_types.add(f'{field} expected list[dict]')
                else:
                    for item in val:
                        unknown_sub[field].update(set(item.keys()) - allowed)

    if unknown_entry:
        detail = ', '.join(f'{k} ({n} entries)' for k, n in sorted(unknown_entry.items()))
        schema_changes.append('New entry field(s) not yet converted: ' + detail)
    for field, extra in sorted(unknown_sub.items()):
        if extra:
            schema_changes.append(f'New sub-key(s) in {field}: ' + ', '.join(sorted(extra)))
    for msg in sorted(bad_types):
        schema_changes.append('Unexpected field type: ' + msg)

    return schema_changes


def _shard_sort_key(path):
    m = re.match(r'^data-(\d+)\.js$', path.name)
    return (0, int(m.group(1)), path.name) if m else (1, 0, path.name)


def load_source(repo):
    """Load meta.js, all data-*.js shards, and run source integrity checks."""
    repo = Path(repo)
    meta_file = repo / 'meta.js'
    meta = _strip_js_wrapper(meta_file.read_text(encoding='utf-8'), META_PREFIX, META_SUFFIX, meta_file.name)

    shards = sorted(repo.glob('data-*.js'), key=_shard_sort_key)
    if not shards:
        raise FileNotFoundError(f'No data-*.js files found in {repo}')

    entries = {}
    issues = []
    for shard in shards:
        rows = _strip_js_wrapper(shard.read_text(encoding='utf-8'), DATA_PREFIX, DATA_SUFFIX, shard.name)
        if not isinstance(rows, list):
            raise ValueError(f'Expected JSON array in {shard.name}')
        for row in rows:
            eid = row.get('id')
            if eid is None:
                issues.append(f'{shard.name}: entry missing id')
                continue
            if eid in entries:
                issues.append(f'Duplicate entry id {eid} in {shard.name}')
                continue
            entries[eid] = row

    # Integrity checks against meta.js
    if meta.get('total') is not None and meta['total'] != len(entries):
        issues.append(f"meta.js total={meta['total']} != loaded entries={len(entries)}")
    actual_orig = sum(1 for e in entries.values() if e.get('originalText'))
    if meta.get('withOriginal') is not None and meta['withOriginal'] != actual_orig:
        issues.append(f"meta.js withOriginal={meta['withOriginal']} != actual={actual_orig}")
    actual_org = sum(1 for e in entries.values() if e.get('importStatus') == 'organized')
    if meta.get('organized') is not None and meta['organized'] != actual_org:
        issues.append(f"meta.js organized={meta['organized']} != actual={actual_org}")
    actual_img = sum(1 for e in entries.values() if e.get('images'))
    if meta.get('withImages') is not None and meta['withImages'] != actual_img:
        issues.append(f"meta.js withImages={meta['withImages']} != actual={actual_img}")

    cat_counts = Counter(e.get('categoryId') for e in entries.values())
    for cat in meta.get('categories') or []:
        cid = cat.get('id')
        expected = cat.get('entryCount')
        if expected is not None and cat_counts.get(cid, 0) != expected:
            issues.append(
                f"meta.js category '{cat.get('name')}' (id={cid}) entryCount={expected} != actual={cat_counts.get(cid, 0)}"
            )

    for eid, entry in entries.items():
        for rel in entry.get('related') or []:
            rid = rel.get('id')
            if rid not in entries:
                issues.append(f'Entry {eid} has broken related link to missing id={rid}')
        for im in entry.get('images') or []:
            b64 = im.get('dataBase64') or ''
            expected_size = im.get('byteSize')
            try:
                raw = base64.b64decode(b64, validate=True)
            except Exception as exc:
                issues.append(f"Entry {eid} image id={im.get('id')} invalid base64: {exc}")
                continue
            if expected_size is not None and len(raw) != expected_size:
                issues.append(
                    f"Entry {eid} image id={im.get('id')} byteSize={expected_size} != decoded={len(raw)}"
                )

    ginfo = git_info(repo)
    if ginfo['dirty']:
        issues.append(f'Git repo {repo} has uncommitted local changes')
    if ginfo['error']:
        issues.append(f'Git check error: {ginfo["error"]}')

    schema_changes = _check_schema(repo, meta, entries)
    return meta, entries, issues, schema_changes, ginfo, len(shards)
