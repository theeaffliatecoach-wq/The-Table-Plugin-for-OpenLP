# The Table Installer — Shared Installation Contract

Version: 1.0.0
Runtime-verified OpenLP version: 3.1.7 (source checkout)
Installer implementation in 1.0.0: Windows
macOS installer: Not included or validated

## 1. Command-line interface

Both installers must support:

- `--help`: display usage instructions and exit.
- `--version`: display installer version and exit.
- `--data-dir PATH`: explicitly select the OpenLP data directory.
- `--yes`: enable unattended installation.
- `--replace-database`: explicitly authorize replacement of an existing
  The Table database.

No arguments starts the guided interactive installation.

## 2. OpenLP environment

- Resolve the OpenLP data directory conservatively.
- Never silently select between multiple possible installations.
- Use automatic detection only when the installation and data directory are unambiguous.
- In guided mode, prompt for the data directory when detection is ambiguous or unreliable.
- In unattended mode (`--yes`), exit with an actionable error requesting `--data-dir` when detection is ambiguous or unreliable.
- Validate the selected data directory and The Table installation destination independently.
- Do not require the built-in Custom plugin to exist inside the data directory; it belongs to the OpenLP application package.
- Refuse installation while OpenLP is running.
- Never terminate OpenLP automatically.
- Never modify the Custom Slides database.

## 3. Plugin installation

- Install to `<OpenLP DataDir>/contrib/plugins/thetable`.
- Verify the staged plugin files before installation.
- Back up an existing The Table plugin before replacing it.
- Stage the new plugin in a temporary directory.
- Replace the existing plugin only after staging validation succeeds.
- Preserve backups after successful installation.

## 4. Database locations

Release database:
`thetable-database-1.0.0.sqlite`

Installed database:
`<OpenLP DataDir>/thetable/thetable.sqlite`

The database is distributed separately from the Git repository.

## 5. Database validation

Before installation, validate the release database:

- Verify its SHA-256 checksum against the published checksum.
- Confirm that SQLite can open it.
- Run `PRAGMA quick_check` and require `ok`.
- Require the tables:
  - `thetable_document`
  - `thetable_slide`
  - `thetable_index_state`
- Verify these exact required columns:

  `thetable_document`:
  `id`, `source_custom_slide_id`, `title`, `theme_name`, `category`,
  `reference`, `credits`, `normalized_search_text`.

  `thetable_slide`:
  `id`, `document_id`, `source_slide_number`, `label`, `verse_type`,
  `content`, `normalized_content`.

  `thetable_index_state`:
  `id`, `schema_version`, `index_version`, `fts_version`,
  `is_complete`, `last_full_sync_at`.

- `source_fingerprint` is optional for legacy compatibility.
- Verify primary keys and the unique constraint on
  `thetable_document.source_custom_slide_id`.
- Verify the foreign key from `thetable_slide.document_id` to
  `thetable_document.id`, with cascading deletion.
- Verify the unique constraint on
  `(thetable_slide.document_id, thetable_slide.source_slide_number)`.
- Verify `source_slide_number >= 0`.
- Require exactly one index-state record with `id = 1`.
- Require `schema_version = 1`.
- Require non-negative `index_version` and `fts_version`.
- Require `is_complete` to be either 0 or 1.
- Reject malformed or unsupported database structures without
  attempting repairs or migrations.

A missing `source_fingerprint` column is an accepted legacy condition.
The existing plugin initialization code owns that additive migration.

The installer must not:
- Rebuild the database index.
- Rebuild FTS tables.
- Change database schema.
- Modify `db.py`, `indexer.py`, or `fts.py`.
- Treat a fingerprint mismatch or incomplete index as a reason to
  replace the database.

The plugin remains responsible for index reconciliation and FTS recovery.

## 6. Existing database policy

If no The Table database exists, install the validated release database.

If a database already exists:
- Validate its compatibility before proceeding.
- Preserve it by default.
- Do not overwrite it without `--replace-database`.
- If replacement is authorized, create and verify a consistent backup first.

An existing database with missing required tables, essential columns,
an invalid integrity check, an unsupported schema version, or an invalid
index-state record must cause installation to stop safely.

## 7. Backup requirements

### Windows implementation — release 1.0.0

The Windows installer uses the Python standard-library sqlite3 module
to create consistent database backups.

- Require Python 3.8 or newer.
- Use the Windows Python Launcher (py.exe) to locate and run Python.
- Require SQLite support for Connection.backup().
- Do not require third-party Python packages.
- Do not require, download, or execute a separate SQLite command-line
  utility for database backup operations.

Create the backup using the SQLite connection backup API. The current
Windows implementation uses:

```python
source.backup(destination, pages=4096)
```

For an existing database:

1. Create a consistent backup using the SQLite backup API rather than
   copying an active database file directly.
2. Validate the resulting backup using the required integrity and
   compatibility checks.
3. Calculate and record its SHA-256 checksum.
4. Preserve the verified backup after installation or replacement.

Never replace the original database before its backup has been verified.

The bundled SQLite command-line utility is not the backup mechanism used
by the current Windows installer. Its presence in release artifacts does
not make it a runtime requirement for this backup procedure.

### Other platforms and parity

The Windows Python runtime requirements above describe the Windows
implementation; they must not be assumed to describe a macOS
implementation.

The release source for version 1.0.0 contains the Windows installer.
A macOS installer and its backup implementation have not been established
by that source. Before claiming macOS installer parity, document and
validate its actual backup mechanism separately.

Any platform implementation must create a consistent backup, validate
the backup before replacement, calculate its SHA-256 checksum, and
preserve the verified backup after installation. It must not replace an
existing database before its backup has been verified.

## 8. Installation safety and rollback

- Validate all required inputs before changing installed files.
- Keep temporary staging separate from installed files.
- Preserve existing plugin and database backups.
- Verify installed files and database after installation.
- If installation fails, attempt to restore the previous state.
- Never delete recovery backups as part of rollback.
- Report failures clearly and return a non-zero exit status.

The `--yes` option suppresses routine confirmations only.
It never bypasses validation, compatibility checks, or safety restrictions.
It never permits guessing an ambiguous OpenLP data directory.
When explicit path selection is required, unattended installation exits and requests `--data-dir`.

## 9. Platform parity

Windows and macOS installers must enforce the same validation,
database, backup, replacement, and rollback policies.

Only platform-specific interaction, process detection, path handling,
and filesystem operations may differ.

## 10. Explicit scope boundary

The installer is responsible for deployment and preservation.

The existing The Table plugin is responsible for:
- Database initialization.
- Existing additive migrations.
- Index synchronization.
- FTS initialization and recovery.
- Custom Slides change reconciliation.





