# Altair KMD to Obsidian

Incrementally sync all `KMD-*` Markdown folders (and their web-renderable images) from Perforce (`~/Perforce/KMD-*`) into Obsidian (`KMD-JUSTIN_NOTE/KMD-Altair`), with auto-generated MOC `_Index.md` navigation pages, local-edit conflict protection, deletion review, and dated reports. Uses only Python 3 standard library (no pip packages required).

## Directory layout and defaults

| Item / override | CLI flag | Environment var | Default |
| --- | --- | --- | --- |
| Package directory | — | — | `~/jhs/Altair_KMD2Obsidian_package` |
| Source root (or single `KMD-*` dir) | `--source` | `KMD_SOURCE` | `~/Perforce` |
| Obsidian vault root | `--vault` | `KMD_VAULT` | `~/sweetHomeNAS/Justin_PC/KMD-JUSTIN_NOTE` |
| Folder inside vault | `--subdir` | `KMD_SUBDIR` | `KMD-Altair` |
| Private state dir | `--state` | `KMD_STATE` | `/media/justinl/data/KMD-Altair` |
| Dated reports dir | `--reports` | `KMD_REPORTS` | `<vault>/<subdir>/_Reports` (falls back to `<state>/reports` if offline) |

No exports or flags are required for Justin's default setup. CLI flags override environment variables; use a separate `--state` / `KMD_STATE` directory for any different source/vault/subdir pair.

## Quick start and regular workflow

```bash
cd ~/jhs/Altair_KMD2Obsidian_package
python3 sync.py --check
python3 sync.py --dry-run
python3 sync.py
python3 status.py
```

### Using custom source / target paths

Via CLI flags:

```bash
python3 sync.py \
  --source ~/Perforce/KMD-DATASHEET \
  --vault /path/to/another-vault \
  --subdir Altair-Datasheets \
  --state /media/justinl/data/Altair-Datasheets
```

Or via environment variables:

```bash
export KMD_SOURCE="/path/to/KMD_root"
export KMD_VAULT="/path/to/another-vault"
export KMD_SUBDIR="KMD-Altair"
export KMD_STATE="/media/justinl/data/KMD-Altair-other"
python3 sync.py --dry-run
```

### Useful options

- `--dry-run`: Read-only preview + alignment check; writes report without changing vault notes or `state.sqlite`.
- `--pilot`: Copies up to 2 sample notes per `KMD-*` group + `_Index.md` into `<state>/preview/` without touching the live vault.
- `--include-groups KMD-DATASHEET,KMD-CUSTOMER_DOC`: Sync only selected `KMD-*` folders.
- `--exclude-groups KMD-3GPP_Rel14,KMD-RFCs`: Skip heavy reference spec folders.
- `--no-frontmatter`: Copy `.md` files verbatim without prepending YAML frontmatter.
- `--no-index`: Skip generating `_Index.md` navigation pages.

## What gets synced and converted

- **Auto-discovers all `KMD-*` folders** under `KMD_SOURCE`. Folders with 0 `.md` files (such as `KMD-AMARISOFT_CFG`) are skipped and noted in the report.
- **Markdown body is preserved verbatim.** Minimal YAML frontmatter (`title`, `kmd_group`, `kmd_source_path`, `kmd_chips`, `source_updated`, `tags`) is prepended only when a file has no existing frontmatter.
- **Web-renderable images** (`.png`, `.jpg`, `.jpeg`, `.gif`, `.svg`, `.webp`, `.bmp`) are synced in their exact relative subfolders so Obsidian image links work.
- **`.wmf` and `.emf` files are skipped** (Obsidian cannot render them); the skipped count is shown in the report.
- **MOC navigation pages:** Generates `<subdir>/_Index.md` and `<subdir>/<KMD-XXXX>/_Index.md` with clickable `[[...]]` links and `⚠️ >1 MB` size flags for large specs.

## Safety, resume, and reports

- Every file is committed individually to `KMD_STATE/state.sqlite` (SHA-256 of raw source + written vault bytes), so interrupted runs resume seamlessly.
- Deleted source files are **never deleted automatically** from Obsidian; they appear in **Deleted documents for your review**.
- Local Obsidian edits are preserved; incoming updates go to `KMD_STATE/conflicts/` and previous versions to `KMD_STATE/prior-versions/`.
- Dated reports are saved to `<vault>/<subdir>/_Reports/` (excluded from untracked-file checks) and list added/updated/deleted files, newly discovered or removed `KMD-*` groups, and any vault alignment drift.

## Self-test

```bash
python3 ~/jhs/Altair_KMD2Obsidian_package/test_sync.py
```
