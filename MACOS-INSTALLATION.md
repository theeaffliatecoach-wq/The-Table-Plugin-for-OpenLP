# The Table for OpenLP — macOS Installation Guide

**Version:** 1.0.1

## 1. Overview

The Table is a search plugin for OpenLP. This package contains the plugin, its bundled search database, and an installer for macOS.

The installer deploys the plugin into OpenLP's community plugin directory and installs The Table database into OpenLP's data directory.

The installer is designed to work with OpenLP 3.1.7. Compatibility with other OpenLP versions should not be assumed without testing.

## 2. Requirements

Before installation:

- OpenLP must be installed.
- OpenLP must be completely closed.
- The OpenLP data directory must exist.
- The data directory must contain `contrib/plugins`.
- Python 3.8 or newer must be available as `python3`.
- The `shasum` command must be available.
- The Custom Slides functionality required by The Table must be available and enabled in OpenLP.

The installer uses Python's standard-library SQLite support to validate the database. It does not require a separate SQLite command-line installation.

## 3. Package contents

The release package should contain:

```text
The-Table/
├── VERSION
├── LICENSE
├── install-macos.sh
├── install-windows.ps1
├── WINDOWS-INSTALLATION.md
├── MACOS-INSTALLATION.md
├── plugin/
│   └── thetable/
├── database/
│   └── thetable.sqlite
└── checksums/
    └── SHA256SUMS
```

Keep the directory structure intact. The installer expects the plugin, database, version file, and checksum manifest at these locations.
## 4. Installation

### Quick installation (bootstrap)

The macOS bootstrap downloads the official v1.0.1 release package,
verifies its SHA-256 checksum, validates the package structure, and
starts the macOS installation engine.

Open Terminal and run:

```bash
curl -fsSL https://raw.githubusercontent.com/theeaffliatecoach-wq/The-Table-Plugin-for-OpenLP/main/install.sh | bash
```

To display the available installation options:

```bash
curl -fsSL https://raw.githubusercontent.com/theeaffliatecoach-wq/The-Table-Plugin-for-OpenLP/main/install.sh | bash -s -- --help
```

For manual installation, offline installation, or direct control over
the extracted release package, use the installation instructions below.

### Step 1 — Extract the release package

Extract the release archive. Open Terminal and change into the extracted `The-Table` directory:

```bash
cd "/path/to/The-Table"
```

Replace the example path with the actual extraction location.

### Step 2 — Check the installer

Display the available options:

```bash
bash ./install-macos.sh --help
```

Check the package version:

```bash
bash ./install-macos.sh --version
```

The expected version is `1.0.1`.

### Step 3 — Run the installer

For a guided installation:

```bash
bash ./install-macos.sh
```

Follow the prompts. The installer attempts to locate the OpenLP data directory automatically.

### Specify the OpenLP data directory

If automatic detection does not locate the correct directory, supply it explicitly:

```bash
bash ./install-macos.sh --data-dir "/path/to/OpenLP/Data"
```

The supplied path must be the OpenLP data directory itself, containing `contrib/plugins`. Do not supply the `contrib` or `plugins` directory.

### Unattended installation

To suppress routine confirmations:

```bash
bash ./install-macos.sh --yes
```

**Important:** `--yes` does not authorize replacement of an existing database. If the existing database is incompatible, unattended installation stops unless replacement is explicitly authorized.

To authorize replacement:

```bash
bash ./install-macos.sh --yes --replace-database
```

You can combine either option with `--data-dir` when necessary.

## 5. Database protection and replacement

The installer protects existing The Table data by default.

- A compatible existing The Table database is preserved.
- An incompatible existing database is not silently replaced.
- Interactive installation asks for confirmation before replacing an incompatible database.
- Unattended installation requires `--replace-database` to authorize replacement.
- `--replace-database` applies only to The Table database.
- The Custom Slides database is never modified by this installer.

Before replacing an existing database, the installer creates a consistent SQLite online backup and validates its integrity and The Table schema. It then calculates the backup file's SHA-256 checksum and verifies that the permanent backup matches the validated temporary backup. The checksum is not compared with the original database because an SQLite online backup is not necessarily byte-for-byte identical to its source.

If an SQLite sidecar file (`-wal`, `-shm`, or `-journal`) exists beside the destination database, replacement is refused. The installer checks for these files before creating the backup and checks again immediately before moving the original database. A sidecar that appears during installation also causes replacement to stop. Close OpenLP and investigate the database state before trying again. Do not delete these files merely to bypass the protection.

## 6. Installation locations

The installer deploys the plugin to:

```text
OpenLP Data/contrib/plugins/thetable
```

The database is installed at:

```text
OpenLP Data/thetable/thetable.sqlite
```

When an existing plugin is replaced, the previous plugin directory is retained under a timestamped backup name.

When an existing database is replaced, the validated timestamped SQLite backup is retained in the same database directory.

The installer prints the final installation paths and any backup paths when installation completes successfully.

## 7. Errors, interruptions, and recovery

The installer performs preflight checks and stages the plugin and database before deployment. It uses a transaction journal and attempts rollback when an ordinary command failure occurs. It also handles `INT`, `TERM`, and `HUP` signals by attempting rollback before exiting.

Signal-triggered rollback is best-effort, not a guarantee of recovery. Power loss, `SIGKILL`, forced process termination, or an operating-system crash may prevent automatic rollback from completing.

The installer checks whether OpenLP is running during preflight and rechecks immediately before moving an existing database or plugin directory. If the process check cannot be completed reliably, installation stops. These checks reduce the risk of modifying files while OpenLP is running, but cannot eliminate the possibility that OpenLP starts immediately after a check.

If installation fails:

1. Read the error message printed by the installer.
2. Do not delete backup files or temporary recovery directories.
3. Inspect any recovery workspace identified in the error output.
4. Preserve the transaction journal and its associated files.
5. Resolve the reported problem before attempting another installation.

If the installer detects a stale `.thetable-install.*` workspace, it stops rather than automatically resuming or deleting it. Inspect and recover that workspace manually before running the installer again.

If rollback cannot be completed, the installer may retain its recovery workspace and report critical recovery paths. Preserve those paths and their contents.

## 8. Uninstallation

Close OpenLP before removing the plugin.

To uninstall The Table while preserving its indexed data, remove the plugin directory from the OpenLP Data directory:

```text
OpenLP Data/contrib/plugins/thetable
```

The database is stored separately at:

```text
OpenLP Data/thetable/thetable.sqlite
```

Removing the plugin directory does not remove the database. Keep the database if you may reinstall The Table or need its indexed data later.

To remove The Table's data as well, delete `OpenLP Data/thetable` only after confirming that you no longer need the database. Do not remove or modify `OpenLP Data/custom`; it belongs to OpenLP's Custom Slides functionality.

Do not delete timestamped backup directories or files unless you have independently confirmed that they are no longer needed.

## 9. Compatibility and support notes

- This release targets OpenLP 3.1.7.
- Compatibility with other OpenLP versions is not guaranteed by this guide.
- The installer does not enable or configure OpenLP's Custom Slides feature. Ensure that Custom Slides is enabled in OpenLP.
- The installer validates the release package and performs installation checks, but a successful installation does not replace testing the plugin in the target OpenLP environment.
- If installation or plugin loading fails, retain the installer output and relevant OpenLP logs when reporting the issue.
