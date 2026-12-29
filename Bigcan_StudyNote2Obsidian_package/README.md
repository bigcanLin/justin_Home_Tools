# Bigcan_StudyNote to Obsidian

Convert the `Bigcan_StudyNote` git backup (`meta.js` + `data-*.js`) into Obsidian Markdown notes with incremental tracking, resume support, conflict protection, and dated Markdown reports. Uses only Python 3 standard library (no third-party pip packages required).

## Directory layout and defaults

| Item / override | Path / default |
| --- | --- |
| Package directory | `~/jhs/Bigcan_StudyNote2Obsidian_package` |
| `BSN_SOURCE` | `~/sweetHomeNAS/Justin_Study/Bigcan_StudyNote` (git repo) |
| `BSN_VAULT` | `~/sweetHomeNAS/Justin_PC/KMD-JUSTIN_NOTE` (Obsidian vault root) |
| Output folder in vault | `Bigcan_StudyNote/Notes/<Category>/`, `Bigcan_StudyNote/Attachments/`, `Bigcan_StudyNote/_Reports/`, `Bigcan_StudyNote/_Index.md`, `Bigcan_StudyNote/Reading Queue.md` |
| `BSN_STATE` | `/media/justinl/data/Bigcan_StudyNote` (private SQLite state, conflicts, prior versions) |
| `BSN_REPORTS` | `<BSN_VAULT>/Bigcan_StudyNote/_Reports` (falls back to `<BSN_STATE>/reports` if vault is offline; `--pilot` always writes to `<BSN_STATE>/reports`) |

No environment exports are required for Justin's default setup. Use a separate `BSN_STATE` directory if you ever run against a different source/vault pair.

## Quick start and regular workflow

```bash
cd ~/jhs/Bigcan_StudyNote2Obsidian_package
python3 sync.py --check
python3 status.py
```

### Routine update after `git pull`

You can either pull manually first or pass `--pull` (`git pull --ff-only`):

```bash
cd ~/jhs/Bigcan_StudyNote2Obsidian_package
python3 sync.py --pull --dry-run
```

Inspect the printed Markdown report under `Bigcan_StudyNote/_Reports/` in Obsidian, then apply:

```bash
python3 sync.py
```

### Optional pilot sample

Convert a small representative sample (entries with images, scores, review notes, related links, and pending items) into `/media/justinl/data/Bigcan_StudyNote/preview/` without touching the Obsidian vault:

```bash
python3 sync.py --pilot
```

## How incremental tracking and resume work

- Every converted entry is recorded in `BSN_STATE/state.sqlite` with its `id`, canonical source SHA-256 (`source_hash`), stable vault path, last written Markdown checksum (`md_checksum`), attachment checksums, and observed title/category/status.
- Each note is committed to `state.sqlite` immediately after writing. If a run is interrupted (for example, NAS disconnect or `Ctrl-C`), running `python3 sync.py` again resumes from the remaining entries instead of reconverting completed notes.
- Only entries that are added, updated, renamed, moved, or restored are processed on subsequent runs.
- Existing notes keep stable filenames and folders when a title or category changes upstream so Obsidian wikilinks (`[[...]]`) do not break. The drift is reported under **Alignment check (Not aligned)**.

## Dated Markdown reports

Every `--dry-run` and `sync.py` run writes a timestamped report to `Bigcan_StudyNote/_Reports/YYYYMMDD-HHMMSS-ffffff-<mode>.md` inside the Obsidian vault (falling back to `BSN_STATE/reports/` when the vault is offline or during `--pilot`). `_Reports/` is excluded from untracked-file checks. Each report covers:

1. **Deleted notes for your review** — entries removed from `Bigcan_StudyNote` (`data-*.js`). Obsidian copies are **never deleted automatically**; the report verifies whether each note is still preserved so you can decide manually.
2. **Source changes & Obsidian results** — counts and per-note details for `Added`, `Updated`, `Renamed`, `Moved`, `Deleted`, `Restored`, and write outcomes (`Created`, `Replaced`, `Already identical`, `Conflict`, `Preserved`, `Failed`).
3. **Alignment check (Not aligned)** — highlights every drift between source, state, and Obsidian vault:
   - `Conflict (local edit)` / `Local edit`: Obsidian note differs from last synced checksum (local edits are preserved; incoming versions go to `BSN_STATE/conflicts/`).
   - `Missing in vault`: tracked active entry is missing from `KMD-JUSTIN_NOTE/Bigcan_StudyNote/`.
   - `Path drift`: source title or category changed relative to the stable Obsidian vault path.
   - `Untracked vault file`: `.md` file inside `Bigcan_StudyNote/` not tracked in `state.sqlite`.
   - `Missing attachment` / `Modified attachment`: attachment drift in `Bigcan_StudyNote/Attachments/`.
   - `Category change`: upstream category renamed or removed in `meta.js` (new categories are auto-created under `Bigcan_StudyNote/Notes/<Category>/` and logged in the report).
   - `Schema change`: new upstream fields in `data-*.js` / `meta.js` / nested objects, unexpected field types, or new files/folders in `Bigcan_StudyNote/` that are not yet handled by `convert.py`.
   - `Source integrity`: `meta.js` count mismatches, broken `related` IDs, image `byteSize` mismatches, or dirty git working tree.

## Obsidian conventions applied

- YAML frontmatter stores `title`, `study_note_id`, `category`, `category_id`, `import_status`, `tags` (Obsidian-safe, preserving raw tags in `study_note_tags` when sanitized), `source`, `author`, `saved`, `article_date`, `created`, `updated`, and `has_original`.
- Cornell-note sections mirror `index.html` (`核心主張`, `關鍵詞 / 提問（線索）`, `重點整理`, `完整內容整理`, `關鍵概念`, `與今天對照`, `預測命中`, `預測未中`, `評分`, `一句摘要`, `小兔評論`, `我的想法`, `待追蹤問題`, `後續復盤`, `相關條目`, `原文（閱讀模式）`).
- Any new/unknown upstream entry fields are automatically rendered under `## 其他欄位（自動收錄）` (lists, tables, or text) so no data is dropped, while still flagging `Schema change` in `_Reports/` for review.
- `Bigcan_StudyNote/_Index.md` is auto-updated with all categories (including newly added ones), descriptions, and live counts.
- `related` entries become native Obsidian wikilinks (`[[Bigcan_StudyNote/Notes/...|Title]]`).
- Base64 images are extracted once to `Bigcan_StudyNote/Attachments/<id>-<img_id>.<ext>` and embedded via `![[...]]`.

## Self-test

Run the isolated end-to-end test suite (uses temporary directories only):

```bash
python3 ~/jhs/Bigcan_StudyNote2Obsidian_package/test_sync.py
```
