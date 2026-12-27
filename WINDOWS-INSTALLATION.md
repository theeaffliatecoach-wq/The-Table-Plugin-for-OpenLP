# The Table for OpenLP --- Windows Installation Guide

**Installer version:** 1.0.1\
**Platform:** Windows\
**Runtime-verified OpenLP version:** 3.1.7 (source checkout)

## 1. Overview

The Table is a standalone OpenLP plugin that provides independent
indexing and search functionality for Custom Slides.

The Windows installer deploys the plugin into the OpenLP data directory
and installs The Table's bundled SQLite database. It verifies the
release database checksum and integrity, checks the required staged
plugin files, and uses backup and rollback procedures when replacing
existing installations. These are conditional recovery safeguards,
not an unconditional guarantee: if automatic restoration fails, the
installer reports a critical error and identifies the recovery paths.

The installer does not modify OpenLP's Custom Slides database.

## 2. Prerequisites

Before installing The Table, ensure the following requirements are met.

### Windows

-   A Windows environment capable of running Windows PowerShell and the
    installer.
-   Permission to write to the selected OpenLP data directory.
-   Access to Windows process information through CIM/WMI, which the
    installer uses to detect running OpenLP processes.

### Python

The installer requires:

-   Python 3.8 or newer.
-   The Windows Python Launcher (`py.exe`).
-   A Python SQLite runtime supporting the `Connection.backup()` API.

The installer checks for a usable Python runtime before proceeding. It
uses Python's standard-library SQLite support for database validation
and backup operations.

No third-party Python packages are required by the installer.

### OpenLP

-   OpenLP must be closed before installation.
-   The OpenLP data directory must already exist.
-   The selected data directory must contain:
    -   `contrib\`
    -   `contrib\plugins\`

### Custom Slides plugin

The Table requires OpenLP's **Custom Slides** plugin to be installed and
enabled.

The Table obtains the Custom Slides manager through OpenLP's Registry
and uses the Custom plugin's media-item functionality for preview
integration.

OpenLP orders Custom before The Table through their plugin weights. The
installer does not verify that Custom is installed, enabled, or
compatible with the installed OpenLP version.

## 3. OpenLP compatibility

Runtime verification for this release has been performed against an OpenLP **3.1.7 source checkout**.

The installer does not inspect or enforce the installed OpenLP version.
It validates the structure of the selected data directory, not the
identity or version of the OpenLP installation associated with it.

Consequently, successful installation does not establish compatibility
with other OpenLP versions.

Use OpenLP 3.1.7 for this release. This is the only OpenLP version
against which runtime verification has been performed.

## 4. Locate the OpenLP data directory

The installer does not automatically discover the OpenLP data directory.

You must either:

-   Enter the directory when prompted during guided installation; or
-   Supply it explicitly using `--data-dir`.

The selected directory must contain an existing `contrib\plugins`
directory.

For example:

``` powershell
C:\Users\<username>\AppData\Roaming\openlp\data
```

This is an example path, not an automatically detected location. Confirm
the actual data directory used by your OpenLP installation before
proceeding.

## 5. Installation

### Quick installation (bootstrap)

The Windows bootstrap downloads the official v1.0.1 release package,
verifies its SHA-256 checksum, validates the package structure, and
starts the Windows installation engine.

Open PowerShell and run:

```powershell
irm https://raw.githubusercontent.com/theeaffliatecoach-wq/The-Table-Plugin-for-OpenLP/main/install.ps1 | iex
```

The bootstrap starts the guided installation flow.

For manual installation, advanced command-line options, or offline
installation, download and extract the release package and use the
installation instructions below.

Extract the release package and open PowerShell in the extracted
directory.

### Guided installation

Run:

``` powershell
.\install-windows.ps1
```

The installer starts its guided installation flow and requests the
OpenLP data directory when necessary.

### Specify the data directory

Run:

``` powershell
.\install-windows.ps1 --data-dir "C:\Path\To\OpenLP\data"
```

Replace the example path with the actual OpenLP data directory.

### Unattended installation

For unattended installation, supply both `--yes` and an explicit data
directory:

``` powershell
.\install-windows.ps1 --data-dir "C:\Path\To\OpenLP\data" --yes
```

The installer does not silently select a data directory when running
unattended.

### Available options

  Option                 Description
  ---------------------- -----------------------------------------
  `--help`               Display installer help.
  `--version`            Display the installer version.
  `--data-dir PATH`      Specify the OpenLP data directory.
  `--yes`                Run without routine confirmations.
  `--replace-database`   Replace an existing The Table database.

## 6. What the installer does

The installer performs the following operations:

1.  Parses and validates the supplied arguments.
2.  Resolves and validates the OpenLP data directory.
3.  Checks for running OpenLP processes and refuses installation while
    OpenLP is running.
4.  Checks for a usable Python 3 runtime.
5.  Validates the packaged plugin files.
6.  Verifies the bundled database against the release SHA-256 checksum
    manifest.
7.  Validates the bundled database.
8.  Validates that required plugin files are present and that files not
    permitted to be empty contain data, then stages and deploys the package.
9.  Installs or preserves the database according to the selected
    database policy.
10. Validates the resulting database and reports the installation
    outcome.

Plugin package validation is a file-presence and file-size check. It
does not import the plugin modules, verify OpenLP API compatibility,
or prove that the plugin will initialize successfully at runtime.

The installer does not terminate OpenLP automatically. Close OpenLP
yourself and rerun the installer if it is running.

## 7. Database preservation and replacement

The Table maintains its own database at:

``` text
<OpenLP data directory>\thetable\thetable.sqlite
```

This database is separate from OpenLP's Custom Slides database.

### Default behavior: preserve the existing database

By default, the installer preserves an existing compatible The Table
database.

It validates the existing database and does not replace it with the
bundled release database when preservation is applicable.

This protects the existing indexed data and database state during plugin
upgrades.

### Explicit database replacement

To replace an existing The Table database with the bundled release
database, use:

``` powershell
.\install-windows.ps1 --data-dir "C:\Path\To\OpenLP\data" --replace-database
```

For unattended replacement:

``` powershell
.\install-windows.ps1 --data-dir "C:\Path\To\OpenLP\data" --yes --replace-database
```

Replacement is allowed only when the existing database first passes
The Table's integrity and compatibility validation. An invalid or
incompatible existing database causes installation to abort, even when
`--replace-database` is specified.

Before replacement, the installer refuses to proceed if any of these
SQLite sidecar files exist beside the database:

-   `<database>-wal`
-   `<database>-shm`
-   `<database>-journal`

Close OpenLP normally and ensure these files are absent before retrying.
The installer then creates and validates a backup of the existing
database, installs the staged release database, and validates the
installed result. The verified backup is retained after successful
replacement.

**Important:** Database replacement applies only to The Table's
database. It does not replace or modify OpenLP's Custom Slides database.

Keep the retained database backup until the installation has been
verified and the application is operating correctly.

## 8. Installation locations

The installer deploys the plugin to:

``` text
<OpenLP data directory>\contrib\plugins\thetable
```

The database is installed at:

``` text
<OpenLP data directory>\thetable\thetable.sqlite
```

The installer retains backups of replaced plugin and database
installations rather than treating them as temporary staging artifacts.

## 9. Verification after installation

After the installer reports success:

1.  Start OpenLP.
2.  Confirm that The Table appears in the OpenLP interface.
3.  Confirm that the Custom Slides plugin is enabled.
4.  Open The Table's search interface.
5.  Search for a known Custom Slide document or phrase.
6.  Select a result and verify that the corresponding preview is
    available.
7.  Confirm that the existing Custom Slides library remains intact.

If The Table fails to initialize, inspect the OpenLP log for errors
involving plugin imports, missing Custom Slides Registry entries,
database initialization, or API incompatibilities.

## 10. Manual uninstallation

The installer does not provide an automatic uninstall command. To remove
The Table manually:

1. Close OpenLP completely and ensure no OpenLP process remains running.
2. Locate the OpenLP data directory used during installation.
3. Remove only the deployed plugin directory:

   `` text
   <OpenLP data directory>\contrib\plugins\thetable
   ``

This removes The Table plugin files. It does not remove the database.

### Preserving The Table data

By default, leave the following database in place:

```text
<OpenLP data directory>\thetable\thetable.sqlite
```

Keeping this database allows The Table to use its existing data if the
plugin is installed again. Leave installer-retained database and plugin
backups in place unless you have confirmed they are no longer needed.

### Complete removal of The Table data

If you deliberately want to erase The Table database, first make any
separate copies you want to retain. The directory may also contain
installer-retained database backups. Deleting it removes those backups
as well, so copy any backups you intend to keep before proceeding.
Then remove:

```text
<OpenLP data directory>\thetable
```

Review and remove retained plugin-backup directories separately. They
are stored alongside the deployed plugin directory. Complete data
removal is optional and is not part of normal plugin uninstallation.

### Custom Slides remains untouched

Do not remove or modify the built-in Custom Slides plugin or its database.
Manual uninstallation of The Table does not require either to be removed
or changed.

Custom Slides remains independently available in OpenLP. The Table
requires Custom Slides to be installed and enabled when The Table is used.
Keeping Custom Slides does not create a backup of The Table SQLite database.

## 11. Limitations and guarantees

The following distinctions are important when interpreting a successful
installation.

  -----------------------------------------------------------------------
  Area                                Installer behavior
  ----------------------------------- -----------------------------------
  Windows platform                    Windows installer provided.

  Python runtime                      Checks Python 3.8+ and required
                                      SQLite backup support.

  OpenLP version                      Does not inspect or enforce the
                                      OpenLP version.

  OpenLP data directory               Validates directory structure; does
                                      not establish which OpenLP
                                      installation owns it.

  Custom Slides plugin                Does not check installation or
                                      enabled status.

  Plugin ordering                     Relies on OpenLP's plugin weight
                                      ordering.

  Release database                    Verifies SHA-256 checksum and
                                      database validity.

  Existing compatible database        Preserved by default.

  Explicit replacement                Replaces only The Table database
                                      and retains a backup.

  Custom Slides database              Not modified by the installer.

  Runtime compatibility               Not guaranteed merely by successful
                                      installation.
  -----------------------------------------------------------------------

## 12. Troubleshooting

### Python runtime not found

Install Python 3.8 or newer and ensure the Windows Python Launcher is
available as `py.exe`. Run the installer again.

### OpenLP is running

Close OpenLP completely before running the installer again. The
installer deliberately refuses to deploy while an OpenLP process is
detected.

### Invalid OpenLP data directory

Check that the supplied directory exists and contains:

``` text
contrib\
    plugins\
```

Do not supply the OpenLP program installation directory unless it is
also the actual data directory.

### The Table does not initialize

Check that:

-   The Custom Slides plugin is installed and enabled.
-   The installed OpenLP version is compatible with the plugin.
-   The OpenLP log does not report missing imports, Registry entries, or
    database errors.

### Existing database cannot be validated

Do not delete or overwrite the database manually. Preserve a copy and
investigate the validation error before attempting replacement.

## 13. Release information

**The Table for OpenLP --- Windows Installer 1.0.1**

Runtime verification for this release has been performed against an OpenLP 3.1.7 source checkout. Other
OpenLP versions have not been established as supported by the installer.

For installation failures, retain the installer output and relevant
OpenLP log entries when investigating the problem.
