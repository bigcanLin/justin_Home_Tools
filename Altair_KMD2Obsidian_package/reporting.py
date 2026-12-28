"""Dated Markdown reports for Altair KMD -> Obsidian syncs."""
from collections import Counter
from datetime import datetime
from pathlib import Path
import os
import settings


def cell(value):
    text = ' '.join(str(value or '').splitlines()).replace('|', '&#124;').replace('`', 'ˋ')
    return '`' + text + '`' if text else '—'


def deletion_review(docs, vault_reachable):
    groups = {}
    for rel_key, row in docs.items():
        if 'Deleted' not in row['events']:
            continue
        vault_rel = Path(row['vault_path'])
        status = 'Unverified (vault offline)'
        if vault_reachable:
            status = '✅ Preserved' if (settings.vault / vault_rel).is_file() else 'Missing in vault'
        groups.setdefault(row['group'], []).append((row['vault_path'], row.get('updated_at', '—')[:10] or '—', status))

    if not groups:
        return []
    lines = [
        '### Deleted documents for your review',
        '',
        'These Markdown files were removed from the KMD source. No Obsidian files were deleted automatically.',
        '',
    ]
    for group, items in sorted(groups.items()):
        lines += [f'#### `{group}`', '', '| # | Vault path | Last synced | Obsidian |', '|---:|---|---|---|']
        for i, (vpath, updated, status) in enumerate(sorted(items), 1):
            lines.append(f'| {i} | {cell(vpath)} | {updated} | {status} |')
        lines.append('')
    return lines


class Report:
    def __init__(self, mode):
        self.mode = mode
        self.start = datetime.now().astimezone()
        if mode == 'pilot':
            folder = settings.state / 'reports'
        elif settings.reports_explicit:
            folder = settings.reports
        elif (settings.vault / '.obsidian').is_dir():
            folder = settings.reports
        else:
            folder = settings.state / 'reports'
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.path = folder / (self.start.strftime('%Y%m%d-%H%M%S-%f') + '-' + mode + '.md')
        self.path.touch(mode=0o600, exist_ok=False)
        self.docs = {}
        self.asset_counts = Counter()
        self.not_aligned = []
        self.active_docs = 0
        self.active_assets = 0
        self.skipped_media = 0
        self.vault_reachable = False
        self.info = []

    def add_doc(self, key, group, events, vault_path, detail='', result='Pending', updated_at=''):
        self.docs[key] = {
            'group': group,
            'events': events,
            'vault_path': vault_path,
            'detail': detail,
            'result': result,
            'updated_at': updated_at,
            'extra': '',
        }
        return self.docs[key]

    def add_misalignment(self, kind, group, vault_path, source_path='', detail=''):
        self.not_aligned.append({
            'kind': kind,
            'group': group or '—',
            'vault_path': vault_path,
            'source_path': source_path,
            'detail': detail,
        })

    def finish(self, problem=''):
        rows = self.docs.values()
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

        lines = [
            f'# Altair KMD to Obsidian — {self.mode}',
            '',
            f'{self.start.isoformat(timespec="seconds")} · {status}',
            '',
            *deletion_review(self.docs, self.vault_reachable),
            f'Source {cell(settings.source)}',
            '',
            f'Vault {cell(settings.vault / settings.subdir)}',
            '',
        ]
        if problem:
            lines += [f'**Stopped** {cell(problem)}', '']
        lines += [
            f'Active source Markdown **{self.active_docs}** · Active web images **{self.active_assets}** · '
            f'Skipped `.wmf/.emf` **{self.skipped_media}** · Not aligned **{len(self.not_aligned)}**',
            '',
        ]
        lines += self.info

        lines += ['', '## Source changes (Markdown)', '', '| Change | Files |', '|---|---:|']
        for key in ['Added', 'Updated', 'Deleted', 'Restored']:
            lines.append(f'| {key} | {events[key]} |')

        lines += [
            '',
            '## Obsidian results',
            '',
            f'**{written} Markdown files written** · 0 auto-deleted',
            '',
            '| Outcome | Files |',
            '|---|---:|',
        ]
        for k, n in sorted(outcomes.items()):
            lines.append(f'| {k} | {n} |')
        if self.asset_counts:
            asset_summary = ', '.join(f'{k}: {v}' for k, v in sorted(self.asset_counts.items()))
            lines += ['', f'Web image assets: {asset_summary}']

        lines += ['', '## Alignment check (Not aligned)', '']
        if not self.not_aligned:
            lines.append('All checked KMD source files, tracked state, and Obsidian vault files are aligned.')
        else:
            lines += ['| Misalignment type | Count |', '|---|---:|']
            for k, n in sorted(mis_counts.items()):
                lines.append(f'| {k} | {n} |')
            lines += [
                '',
                '| Type | Group | Vault path | Source path | Details |',
                '|---|---|---|---|---|',
            ]
            for m in self.not_aligned:
                lines.append(
                    '| '
                    + ' | '.join([
                        cell(m['kind']),
                        cell(m['group']),
                        cell(m['vault_path']),
                        cell(m['source_path']),
                        cell(m['detail']),
                    ])
                    + ' |'
                )

        lines += [
            '',
            '## Maintenance',
            '',
            '- Preview (`--dry-run`) writes no vault notes and does not modify `state.sqlite`.',
            '- Deleted source files are never auto-deleted from Obsidian. Review the deletion table and remove manually if desired.',
            '- Local Obsidian edits are preserved; incoming updates go to `KMD_STATE/conflicts/` and previous versions to `KMD_STATE/prior-versions/`.',
            '- `.wmf` and `.emf` images are skipped because Obsidian cannot render them.',
            '',
            '## Document change details',
            '',
            '| Source changes | Group | Vault path | Outcome | Details |',
            '|---|---|---|---|---|',
        ]
        for key in sorted(self.docs):
            row = self.docs[key]
            values = [
                ', '.join(row['events']),
                row['group'],
                row['vault_path'],
                row['result'],
                ' / '.join(filter(None, [row['detail'], row['extra']])),
            ]
            lines.append('| ' + ' | '.join(map(cell, values)) + ' |')
        if not rows:
            lines += ['', 'No Markdown document changes detected.']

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
            'Assets',
            dict(self.asset_counts),
            'NotAligned',
            len(self.not_aligned),
        )
        print('Markdown report', self.path)
