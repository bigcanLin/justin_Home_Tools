"""Private, dated Markdown reports for Bigcan_StudyNote -> Obsidian syncs."""
from collections import Counter
from datetime import datetime
from pathlib import Path
import os
import re
import settings


def cell(value):
    text = ' '.join(str(value or '').splitlines()).replace('|', '&#124;').replace('`', 'ˋ')
    return '`' + text + '`' if text else '—'


def deletion_review(notes, vault_reachable):
    groups = {}
    for eid, row in notes.items():
        if 'Deleted' not in row['events']:
            continue
        relative = Path(row['path'] + '.md')
        title = row['title']
        date = str(row.get('updated_at') or '')[:10] or '—'
        status = 'Unverified (vault offline)'
        if vault_reachable:
            try:
                with (settings.vault / relative).open('rb') as stream:
                    header = stream.read(65536).decode('utf-8', errors='replace').split('\n---\n', 1)[0]
                if f'study_note_id: {eid}' in header.splitlines():
                    status = '✅ Preserved'
                    match = re.search(r'^updated:\s*["\x27]?(\d{4}-\d{2}-\d{2})', header, re.M)
                    if match:
                        date = match[1]
                else:
                    status = 'Modified header'
            except FileNotFoundError:
                status = 'Missing in vault'
            except OSError:
                status = 'Unreadable'
        if len(title) > 50:
            title = title[:45] + '…'
        groups.setdefault(str(relative.parent), []).append((date, title, eid, status))

    if not groups:
        return []
    lines = [
        '### Deleted notes for your review',
        '',
        'These entries were removed from `Bigcan_StudyNote` (`data-*.js`). No Obsidian notes were deleted automatically.',
        '',
    ]
    for folder, items in sorted(groups.items()):
        lines += ['| # | ID | Note title | Last updated | Obsidian |', '|---:|---:|---|---|---|']
        for i, (date, title, eid, status) in enumerate(sorted(items), 1):
            lines.append(f'| {i} | {eid} | {cell(title)} | {date} | {status} |')
        lines += ['', f'Folder {cell(folder + "/")}', '']
    return lines


class Report:
    def __init__(self, mode):
        self.mode = mode
        self.start = datetime.now().astimezone()
        if mode == 'pilot':
            folder = settings.state / 'reports'
        elif os.environ.get('BSN_REPORTS'):
            folder = settings.reports
        elif (settings.vault / '.obsidian').is_dir():
            folder = settings.reports
        else:
            folder = settings.state / 'reports'
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.path = folder / (self.start.strftime('%Y%m%d-%H%M%S-%f') + '-' + mode + '.md')
        self.path.touch(mode=0o600, exist_ok=False)
        self.notes = {}
        self.not_aligned = []  # list of dicts: kind, id, vault_path, expected_path, detail
        self.active = None
        self.vault_reachable = False
        self.git_info = {}
        self.info = []

    def add(self, eid, events, title, path, detail='', result='Pending', updated_at=''):
        self.notes[eid] = {
            'events': events,
            'title': title,
            'path': path,
            'detail': detail,
            'result': result,
            'updated_at': updated_at,
            'files': 0,
            'warnings': [],
            'extra': '',
        }
        return self.notes[eid]

    def add_misalignment(self, kind, eid, vault_path, expected_path='', detail=''):
        self.not_aligned.append({
            'kind': kind,
            'id': eid,
            'vault_path': vault_path,
            'expected_path': expected_path,
            'detail': detail,
        })

    def finish(self, problem=''):
        rows = self.notes.values()
        events = Counter(e for row in rows for e in row['events'])
        outcomes = Counter(row['result'] for row in rows)
        mis_counts = Counter(m['kind'] for m in self.not_aligned)
        written = outcomes['Created'] + outcomes['Replaced']

        if problem:
            status = 'Stopped'
        elif outcomes['Conflict'] or outcomes['Failed'] or self.not_aligned:
            status = 'Review needed'
        else:
            status = 'Complete'

        git_desc = '—'
        if self.git_info.get('is_git'):
            git_desc = f"{self.git_info.get('branch', '?')} @ {self.git_info.get('commit', '?')}"
            if self.git_info.get('dirty'):
                git_desc += ' (dirty)'

        lines = [
            f'# Bigcan_StudyNote to Obsidian — {self.mode}',
            '',
            f'{self.start.isoformat(timespec="seconds")} · {status}',
            '',
            *deletion_review(self.notes, self.vault_reachable),
            f'Source {cell(settings.source)} · Git {cell(git_desc)}',
            '',
            f'Vault {cell(settings.vault / settings.VAULT_SUBDIR)}',
            '',
        ]
        if problem:
            lines += [f'**Stopped** {cell(problem)}', '']
        if self.active is not None:
            lines += [
                f'Active source entries **{self.active}** · Distinct entries in change list **{len(self.notes)}** · Not aligned items **{len(self.not_aligned)}**',
                '',
            ]
        lines += self.info

        lines += ['', '## Source changes (Updated / Added / Deleted)', '', '| Change | Entries |', '|---|---:|']
        for key in ['Added', 'Updated', 'Renamed', 'Moved', 'Deleted', 'Restored']:
            lines.append(f'| {key} | {events[key]} |')

        lines += [
            '',
            '## Obsidian results',
            '',
            f'**{written} Markdown notes written** · 0 auto-moved · 0 auto-deleted',
            '',
            '| Outcome | Entries |',
            '|---|---:|',
        ]
        for k, n in sorted(outcomes.items()):
            lines.append(f'| {k} | {n} |')
        lines += [
            '',
            f"Attachments written/checked {sum(x['files'] for x in rows)} · Converter warnings {sum(len(x['warnings']) for x in rows)}",
        ]

        # Dedicated Not Aligned section
        lines += ['', '## Alignment check (Not aligned)', '']
        if not self.not_aligned:
            lines.append('All checked source entries, tracked state, and Obsidian vault files are aligned.')
        else:
            lines += ['| Misalignment type | Count |', '|---|---:|']
            for k, n in sorted(mis_counts.items()):
                lines.append(f'| {k} | {n} |')
            lines += [
                '',
                '| Type | ID | Vault path | Expected / Source | Details |',
                '|---|---:|---|---|---|',
            ]
            for m in self.not_aligned:
                lines.append(
                    '| '
                    + ' | '.join([
                        cell(m['kind']),
                        str(m['id']) if m['id'] is not None else '—',
                        cell(m['vault_path']),
                        cell(m['expected_path']),
                        cell(m['detail']),
                    ])
                    + ' |'
                )

        lines += [
            '',
            '## Maintenance',
            '',
            '- Preview (`--dry-run`) writes no vault notes and does not modify `state.sqlite`.',
            '- Existing notes keep stable paths when renamed or moved in source so Obsidian wikilinks stay valid; path drift is listed under Alignment check.',
            '- Deleted source entries are never auto-deleted from Obsidian. Review the deletion table and remove manually if desired.',
            '- Conflicts preserve local Obsidian edits and save incoming Markdown under `BSN_STATE/conflicts/`. Previous versions are saved under `BSN_STATE/prior-versions/`.',
            '',
            '## Note change details',
            '',
            '| Source changes | ID | Title | Change detail | Vault path | Outcome | Details |',
            '|---|---:|---|---|---|---|---|',
        ]
        for eid, row in self.notes.items():
            more = [row['extra'], *map(str, row['warnings'])]
            if row['files']:
                more.append(f"{row['files']} attachments")
            values = [
                ', '.join(row['events']),
                str(eid),
                row['title'],
                row['detail'],
                row['path'] + '.md',
                row['result'],
                ' / '.join(filter(None, more)),
            ]
            lines.append('| ' + ' | '.join(map(cell, values)) + ' |')
        if not rows:
            lines += ['', 'No entry changes detected.']

        temp = self.path.with_suffix('.partial')
        with temp.open('x', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        os.replace(temp, self.path)

        print(
            status,
            self.mode,
            dict(events),
            'Written',
            written,
            dict(outcomes),
            'NotAligned',
            len(self.not_aligned),
        )
        print('Markdown report', self.path)
