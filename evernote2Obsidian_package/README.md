# Evernote backup to Obsidian

Convert a trusted SQLite database created by [evernote-backup](https://github.com/vzhd1701/evernote-backup) to Markdown on Linux. The scripts read the database in place. They do not require an ENEX export. Legacy EXB and ENEX files are unsupported.

**Use only your own trusted database.** The backup contains Python pickle objects that can execute code when loaded. Keep the backup, reports, index, and vault private. Keep a separate backup of your vault.

## Existing Justin migration

The initial import and baseline finished with 10,929 notes. **No exports are required for this setup.** The package lives in `~/jhs/evernote2Obsidian_package`, and the scripts use these defaults from any working directory.

| Item / override | Path / default |
| --- | --- |
| Package directory | `~/jhs/evernote2Obsidian_package` |
| `EN_DB` | `/media/justinl/data/evernote/en_backup.db` (file) |
| `EN_VAULT` | `~/sweetHomeNAS/Justin_PC/KMD-JUSTIN_NOTE/` (vault root) |
| `EN_STATE` | Directory containing `EN_DB`, normally `/media/justinl/data/evernote/` |
| `EN_REPORTS` | `<EN_VAULT>/Evernote/_Reports` (falls back to `<EN_STATE>/reports` if vault is offline; `--pilot` always writes to `<EN_STATE>/reports`) |

```bash
cd ~/jhs/evernote2Obsidian_package
python3 incremental.py --help
python3 incremental.py --check
python3 status.py
```

If a previous shell configuration overrides these defaults, run `unset EN_DB EN_VAULT EN_STATE`. The read-only path check prints the effective paths and exits with an error if any required item is missing. It checks the database, vault, .obsidian, Evernote folder and existing state files. It does not check sync completion. If the NAS is unavailable, reconnect it before continuing. Skip the fresh import section for this existing vault.

## Files to keep with the existing database

Back up these four files together from `/media/justinl/data/evernote/` while sync and conversion are stopped. Keep a separate backup of the Obsidian vault, including local edits and attachments.

| File | Purpose |
| --- | --- |
| `en_backup.db` | Local Evernote backup used for conversion and future syncs |
| `initial-rows.json` | Original database inode and GUID-to-rowid mapping |
| `migration.jsonl` | Initial GUID-to-Markdown paths, attachment counts and warnings |
| `incremental.sqlite` | Last converted versions, paths and Markdown checksums used to detect local edits |

Leave `.incremental.lock` in place. The scripts recreate it as needed. It needs no backup. If present, keep `pair.json`, `active.json`, `conflicts/` and `prior-versions/` too. Restoring a copy of the database may change its inode and trigger a safety check. Verify the database and vault pairing before resuming. Do not reset the checksums or edit the inode to bypass that check.

### Cleanup on 2026-12-25

The data directory archive `/media/justinl/data/evernote/tmp/first-conversion-20261225/` holds the archived files below (outside `~/jhs/evernote2Obsidian_package`). Nothing was deleted. The live package works independently of these copies.

- Old code and environment — `converter/`, `migrate.py`, `incremental.py`, `test_incremental.py`, `env/`, `__pycache__/`
- Pilot output — `preview/`, `pilot.jsonl`
- Historical records — `migration.log`, `baseline.log`, `ai--resume.txt`, `code-session.log`

The handoff note is at `/media/justinl/data/evernote/tmp/evernote2Obsidian-handoff-20261225.md` (working copy in `~/justinwork/evernote_agy/tmp/`). Keep the archive private because it includes sampled notes. The relocated package passed its isolated tests after cleanup. The original import paths matched all 10,929 indexed records. This check covered the local records only.

## Fresh import into a different vault

Use Linux with Python 3.12 and a mounted destination. Open the destination folder in Obsidian once to create its `.obsidian` directory. Choose an empty Evernote destination and a separate private state directory for each database and vault pair. Check free space for extracted attachments. Allow additional space for the optional preview.

Only for a separate new import, replace these examples with your own paths in a separate shell. PKG is just a shell shortcut for the scripts. Settings exported here persist in that shell.

```bash
PKG="$HOME/jhs/evernote2Obsidian_package"
export EN_DB="$HOME/backups/en_backup.db"
export EN_VAULT="/path/to/another-existing-vault"
export EN_STATE="$HOME/.local/share/evernote-my-vault"

python3 -m venv "$PKG/.venv"
source "$PKG/.venv/bin/activate"
python3 -m pip install -r "$PKG/requirements.txt"
python3 "$PKG/test_incremental.py"
```

The test builds a temporary database and vault. It should finish with PASS. The package includes the HTML converter from [AltoRetrato/evernote2obsidian](https://github.com/AltoRetrato/evernote2obsidian/blob/2433203f7cc075d185ed752e1b54d927c12e6685/evernote2md.py). The backup CLI is separate and only needed to download updates.

1. Optionally run `python3 "$PKG/migrate.py" --pilot`. Inspect `$EN_STATE/preview/Evernote`. This samples 5–50 notes and may include large attachments.
2. Run the initial conversion. Keep the machine awake, the database unchanged, and the vault mounted. For long imports use a persistent terminal such as tmux.
3. Index the original Markdown immediately after a successful conversion, before editing or syncing. The index treats existing file contents as the baseline.

```bash
python3 -u "$PKG/migrate.py" && python3 -u "$PKG/incremental.py" --init
python3 "$PKG/status.py"
```

If conversion stops, review the error and repeat the same conversion command with the same database and state. Completed IDs in `migration.jsonl` are skipped. A differing existing file raises an error. Resolve it manually before retrying. If only indexing stopped, repeat just `incremental.py --init`. The status command counts initial records and indexed IDs. It does not verify every attachment or reflect later note additions.

## Future updates

For the default setup, stop editing and check the paths. If a sync is already running, wait for it. If the database is already current, skip the sync command. The separate evernote-backup CLI requires its own database argument when run from the package directory.

```bash
cd ~/jhs/evernote2Obsidian_package
python3 incremental.py --check
evernote-backup sync -d "${EN_DB:-/media/justinl/data/evernote/en_backup.db}"
python3 incremental.py --dry-run
```

Run each step only after the previous one succeeds. An incomplete backup means downloads are pending. After reviewing a successful preview, run `python3 incremental.py` to apply. For a different pair keep the same overrides and Python environment used for its fresh import.

Dry run writes an offline Markdown comparison. It does not inspect live vault edits. The actual run checks for local edits. Updates keep existing paths even after title or notebook changes. New notes get new paths. Prior Markdown goes to `prior-versions/`. A changed or missing local note causes the incoming version to be written to `conflicts/` in the state folder. Review the matching GUID and merge manually. A conflict stays pending until the vault matches the incoming version or the indexed original. An exact incoming copy is recognized on the next run. Keep a copy of your edits before resolving conflicts.

The incremental shortcut depends on SQLite row replacement in the installed evernote-backup 1.9.3. In-place edits or reused row IDs can be missed. Avoid VACUUM, database replacement, or switching backup tools with this index. For a rebuilt database use a fresh state and separate vault, then compare. Keep `initial-rows.json`, `migration.jsonl`, `incremental.sqlite`, and any `pair.json` and `active.json` together. Losing state can require a fresh import.

## Dated Markdown reports

Each preview, incremental conversion, and initial import writes a private Markdown file in `Evernote/_Reports/` inside the Obsidian vault (falling back to `EN_STATE/reports/` when the vault is offline or during `--pilot`). The timestamp includes the local date and time. The terminal prints the report path. Reports contain private note titles, GUIDs and relative paths. Keep them out of source control.

1. Finish syncing the trusted local backup. Run `python3 incremental.py --dry-run` to review pending changes, even with the NAS disconnected. Repeated previews leave the saved comparison unchanged.
2. Read the source table and note details. Categories can overlap. Updated means a new backup row version, which can be a metadata change. A missing record might have been expunged or become unavailable. Confirm its status in Evernote before taking any manual action.
3. Confirm the NAS with `python3 incremental.py --check`. Apply with `python3 incremental.py` when ready. The result separates created, replaced, already identical, preserved, conflicting and failed notes. Written counts exclude already identical files. Obsidian notes are never automatically moved or deleted. A preview cannot predict local conflicts.
4. Review warnings, conflict paths and failures. Save a copy of your edits before resolving conflicts. Fix incomplete downloads or unavailable mounts and retry. A stopped run may have saved earlier notes. Keep all four state and backup files together.

The first comparison for the original vault infers old titles and notebook folders from sanitized paths. Notebook renames and moves can be indistinguishable. After applying, the observed table in incremental.sqlite stores source status, title, notebook ID and folder. Later comparisons distinguish moves between notebook IDs from folder changes. Missing or trashed records are reported on transitions. Reappearing records count as restored. An unresolved conflict stays pending. Changes between sync snapshots may be invisible.

## Output and limitations

- Find Markdown under `Evernote/Notebooks` or `Evernote/Unfiled` and resources under `Evernote/Attachments`. Open the vault root in Obsidian so internal paths resolve.
- Only active notes are imported. Deleted notes and superseded attachments are retained locally. There is no reverse sync.
- Review warnings in `migration.jsonl`. Malformed media can become placeholders, irregular tables can become text rows, and links to unavailable notes may remain unresolved. Unchanged notes are not revisited when a linked target appears later.
- If the NAS is unavailable, reconnect it before retrying. Never use a missing mount as a new empty vault. Original logs and database files are deliberately excluded from this package.
