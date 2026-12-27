$ErrorActionPreference = "Stop"

$InstallerRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$VersionFile = Join-Path $InstallerRoot "VERSION"

if (-not (Test-Path -LiteralPath $VersionFile -PathType Leaf)) {
    [Console]::Error.WriteLine("Installer VERSION file is missing.")
    exit 1
}

$InstallerVersion = (Get-Content -LiteralPath $VersionFile -Raw).Trim()

if ($InstallerVersion -notmatch '^\d+\.\d+\.\d+$') {
    [Console]::Error.WriteLine("Installer VERSION file contains an invalid version.")
    exit 1
}

$Options = @{
    Help = $false
    Version = $false
    DataDir = $null
    Yes = $false
    ReplaceDatabase = $false
    Interactive = $true
}

for ($i = 0; $i -lt $args.Count; $i++) {
    $argument = [string]$args[$i]

    switch ($argument) {
        "--help" {
            $Options.Help = $true
            continue
        }
        "--version" {
            $Options.Version = $true
            continue
        }
        "--yes" {
            $Options.Yes = $true
            continue
        }
        "--replace-database" {
            $Options.ReplaceDatabase = $true
            continue
        }
        "--data-dir" {
            if ($Options.DataDir) {
                [Console]::Error.WriteLine("--data-dir may only be specified once.")
                exit 2
            }

            if (($i + 1) -ge $args.Count -or
                [string]::IsNullOrWhiteSpace([string]$args[$i + 1]) -or
                ([string]$args[$i + 1]).StartsWith("--")) {
                [Console]::Error.WriteLine("--data-dir requires a directory path.")
                exit 2
            }

            $i++
            $Options.DataDir = [string]$args[$i]
            continue
        }
        default {
            [Console]::Error.WriteLine("Unknown argument: $argument")
            Write-Host "Use --help to see supported options."
            exit 2
        }
    }
}

if ($Options.Yes) {
    $Options.Interactive = $false
}

if ($Options.Help) {
    @"
The Table for OpenLP - Windows Installer $InstallerVersion

Usage:
  .\install-windows.ps1 [options]

Options:
  --help                Display this help.
  --version             Display installer version.
  --data-dir PATH       Specify the OpenLP data directory.
  --yes                 Run without routine confirmations.
  --replace-database    Replace an existing The Table database.

Running without arguments starts the guided installation.

Safety:
  OpenLP must be closed before installation.
  Existing databases are preserved by default.
  --replace-database applies only to The Table database.
  Safety and compatibility checks cannot be bypassed.
"@
    exit 0
}

if ($Options.Version) {
    Write-Output $InstallerVersion
    exit 0
}

function Test-OpenLPDataDirectory {
    param([Parameter(Mandatory)][string]$Path)

    if (-not (Test-Path -LiteralPath $Path -PathType Container)) {
        return $false
    }

    $contrib = Join-Path $Path "contrib"
    $plugins = Join-Path $contrib "plugins"

    return (
        (Test-Path -LiteralPath $contrib -PathType Container) -and
        (Test-Path -LiteralPath $plugins -PathType Container)
    )
}

function Resolve-OpenLPDataDirectory {
    param(
        [string]$ExplicitPath,
        [bool]$Unattended
    )

    # An explicitly supplied directory always takes precedence.
    if (-not [string]::IsNullOrWhiteSpace($ExplicitPath)) {
        try {
            $resolved = [System.IO.Path]::GetFullPath($ExplicitPath)
        }
        catch {
            throw "The supplied --data-dir path is invalid: $ExplicitPath"
        }

        if (-not (Test-OpenLPDataDirectory -Path $resolved)) {
            throw "The supplied directory is not a valid OpenLP data directory: $resolved"
        }

        return $resolved
    }

    # Try OpenLP's standard Windows data directory.
    $defaultDataDir = Join-Path $env:APPDATA 'openlp\data'

    if (Test-OpenLPDataDirectory -Path $defaultDataDir) {
        $resolved = [System.IO.Path]::GetFullPath($defaultDataDir)
        Write-Host "Detected OpenLP data directory: $resolved" -ForegroundColor Green
        return $resolved
    }

    # Do not guess if automatic detection fails.
    if ($Unattended) {
        throw "OpenLP data directory could not be detected safely. Specify it with --data-dir PATH."
    }

    # Interactive fallback.
    while ($true) {
        $enteredPath = Read-Host "Enter the OpenLP data directory"

        if ([string]::IsNullOrWhiteSpace($enteredPath)) {
            Write-Host "A data directory is required." -ForegroundColor Yellow
            continue
        }

        try {
            $resolved = [System.IO.Path]::GetFullPath($enteredPath)
        }
        catch {
            Write-Host "That path is invalid. Try again." -ForegroundColor Yellow
            continue
        }

        if (Test-OpenLPDataDirectory -Path $resolved) {
            return $resolved
        }

        Write-Host "That directory does not contain the expected OpenLP data structure." -ForegroundColor Yellow
    }
}

try {
    $ResolvedDataDir = Resolve-OpenLPDataDirectory `
        -ExplicitPath $Options.DataDir `
        -Unattended $Options.Yes
}
catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}

function Test-ReleaseDatabaseChecksum {
    param(
        [Parameter(Mandatory = $true)]
        [string]$DatabasePath,

        [Parameter(Mandatory = $true)]
        [string]$ManifestPath,

        [Parameter(Mandatory = $true)]
        [string]$ExpectedFileName
    )

    if (-not (Test-Path -LiteralPath $DatabasePath -PathType Leaf)) {
        [Console]::Error.WriteLine("Release database is missing: $DatabasePath")
        return $false
    }

    if (-not (Test-Path -LiteralPath $ManifestPath -PathType Leaf)) {
        [Console]::Error.WriteLine("Release checksum manifest is missing: $ManifestPath")
        return $false
    }

    $manifestLines = @(Get-Content -LiteralPath $ManifestPath)

    if ($manifestLines.Count -ne 1) {
        [Console]::Error.WriteLine("Checksum manifest must contain exactly one entry.")
        return $false
    }

    $line = ([string]$manifestLines[0]).Trim()

    if ($line -notmatch '^([A-Fa-f0-9]{64})\s{2}(.+)$') {
        [Console]::Error.WriteLine("Checksum manifest entry is malformed.")
        return $false
    }

    $expectedHash = $Matches[1].ToLowerInvariant()
    $manifestFileName = $Matches[2]

    if ($manifestFileName -ne $ExpectedFileName) {
        [Console]::Error.WriteLine(
            "Checksum manifest filename mismatch. Expected '$ExpectedFileName', found '$manifestFileName'."
        )
        return $false
    }

    try {
        $actualHash = (Get-FileHash -LiteralPath $DatabasePath -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
    }
    catch {
        [Console]::Error.WriteLine("Could not calculate release database SHA-256: $($_.Exception.Message)")
        return $false
    }

    if ($actualHash -cne $expectedHash) {
        [Console]::Error.WriteLine("Release database SHA-256 verification failed.")
        [Console]::Error.WriteLine("Expected: $expectedHash")
        [Console]::Error.WriteLine("Actual:   $actualHash")
        return $false
    }

    Write-Host "Release database SHA-256 verification passed."
    return $true
}
function Initialize-TheTablePythonRuntime {
    $launcher = Get-Command "py.exe" -ErrorAction SilentlyContinue

    if (-not $launcher -or [string]::IsNullOrWhiteSpace($launcher.Source)) {
        throw "Python 3 and the Windows Python Launcher are required. Install Python 3 with the Python Launcher, then rerun this installer."
    }

    $probe = @(
        & $launcher.Source -3 -c "import sys, sqlite3; print(sys.executable); sys.exit(0 if sys.version_info >= (3, 8) and hasattr(sqlite3.Connection, 'backup') else 1)" 2>&1
    )

    if ($LASTEXITCODE -ne 0 -or $probe.Count -eq 0) {
        throw "A usable system Python 3 runtime with SQLite backup support was not found. Install Python 3.8 or newer with the Windows Python Launcher."
    }

    $pythonExecutable = ([string]$probe[0]).Trim()

    if (-not (Test-Path -LiteralPath $pythonExecutable -PathType Leaf)) {
        throw "The Python Launcher returned an invalid interpreter path: $pythonExecutable"
    }

    Write-Host "Python runtime: $pythonExecutable"
    return $launcher.Source
}

$PythonLauncher = Initialize-TheTablePythonRuntime
function Test-TheTableDatabase {
    param(
        [Parameter(Mandatory = $true)]
        [string]$DatabasePath
    )

    if (-not (Test-Path -LiteralPath $DatabasePath -PathType Leaf)) {
        [Console]::Error.WriteLine("Database file not found: $DatabasePath")
        return $false
    }

    $pythonCode = @'
import sqlite3
import sys
from pathlib import Path

path = Path(sys.argv[1])
checks = []

try:
    uri = path.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        quick = connection.execute("PRAGMA quick_check").fetchall()
        if quick != [("ok",)]:
            raise RuntimeError("SQLite quick_check failed: " + repr(quick))

        expected = {
            "thetable_document": {
                "id", "source_custom_slide_id", "title", "theme_name",
                "category", "reference", "credits", "normalized_search_text"
            },
            "thetable_slide": {
                "id", "document_id", "source_slide_number", "label",
                "verse_type", "content", "normalized_content"
            },
            "thetable_index_state": {
                "id", "schema_version", "index_version", "fts_version",
                "is_complete", "last_full_sync_at"
            }
        }

        columns = {}
        for table, required in expected.items():
            info = connection.execute(
                'PRAGMA table_info("' + table + '")'
            ).fetchall()
            names = {row[1] for row in info}
            columns[table] = info
            valid = required.issubset(names)
            if table == "thetable_document":
                valid = valid and len(info) == 8
            elif table == "thetable_slide":
                valid = valid and len(info) == 7
            else:
                valid = valid and len(info) in (6, 7)
            checks.append((table + "_columns", valid))

        for table in expected:
            checks.append((
                table + "_primary_key",
                any(row[1] == "id" and row[5] == 1 for row in columns[table])
            ))

        def has_unique_index(table, wanted):
            for index in connection.execute(
                'PRAGMA index_list("' + table + '")'
            ).fetchall():
                if index[2] != 1:
                    continue
                escaped = index[1].replace('"', '""')
                names = [
                    row[2] for row in connection.execute(
                        'PRAGMA index_info("' + escaped + '")'
                    ).fetchall()
                ]
                if names == wanted:
                    return True
            return False

        checks.append((
            "document_unique_source_id",
            has_unique_index("thetable_document", ["source_custom_slide_id"])
        ))
        checks.append((
            "slide_unique_document_position",
            has_unique_index("thetable_slide", ["document_id", "source_slide_number"])
        ))

        foreign_keys = connection.execute(
            'PRAGMA foreign_key_list("thetable_slide")'
        ).fetchall()
        checks.append((
            "slide_foreign_key",
            any(
                row[2] == "thetable_document"
                and row[3] == "document_id"
                and row[4] == "id"
                and row[6].upper() == "CASCADE"
                for row in foreign_keys
            )
        ))

        schema = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='thetable_slide'"
        ).fetchone()
        normalized = "".join((schema[0] or "").upper().split()) if schema else ""
        checks.append((
            "nonnegative_slide_number",
            "CHECK(SOURCE_SLIDE_NUMBER>=0)" in normalized
        ))

        state = connection.execute(
            "SELECT id, schema_version, index_version, fts_version, is_complete "
            "FROM thetable_index_state"
        ).fetchall()
        checks.append((
            "state_row",
            len(state) == 1
            and state[0][0] == 1
            and state[0][1] == 1
            and state[0][2] >= 0
            and state[0][3] >= 0
            and state[0][4] in (0, 1)
        ))

        fk_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
        checks.append(("foreign_key_integrity", len(fk_errors) == 0))

    finally:
        connection.close()

    failures = [name for name, passed in checks if not passed]
    if failures:
        for failure in failures:
            print("Database validation failed: " + failure)
        sys.exit(1)

    print("The Table database validation passed: " + str(path))

except Exception as exc:
    print("Database validation error: " + str(exc))
    sys.exit(1)
'@

    $tempScript = Join-Path ([System.IO.Path]::GetTempPath()) (
        "thetable-validate-" + [guid]::NewGuid().ToString("N") + ".py"
    )

    try {
        Set-Content -LiteralPath $tempScript -Value $pythonCode -Encoding UTF8
        $output = @(& $PythonLauncher -3 $tempScript $DatabasePath 2>&1)
        $exitCode = $LASTEXITCODE

        if ($exitCode -ne 0) {
            foreach ($line in $output) {
                [Console]::Error.WriteLine([string]$line)
            }
            return $false
        }

        foreach ($line in $output) {
            Write-Host ([string]$line)
        }
        return $true
    }
    finally {
        if (Test-Path -LiteralPath $tempScript) {
            Remove-Item -LiteralPath $tempScript -Force -ErrorAction SilentlyContinue
        }
    }
}
function Backup-TheTableDatabase {
    param(
        [Parameter(Mandatory = $true)]
        [string]$DatabasePath
    )

    if (-not (Test-Path -LiteralPath $DatabasePath -PathType Leaf)) {
        throw "Cannot back up a database that does not exist: $DatabasePath"
    }

    $timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $uniqueId = [guid]::NewGuid().ToString("N")
    $backupPath = "$DatabasePath.backup-$timestamp-$uniqueId"
    $tempScript = Join-Path ([System.IO.Path]::GetTempPath()) (
        "thetable-backup-" + $uniqueId + ".py"
    )

    $pythonCode = @'
import os
import sqlite3
import sys

source_path, backup_path = sys.argv[1], sys.argv[2]
source_uri = "file:" + os.path.abspath(source_path).replace("\\", "/") + "?mode=ro"
source = None
destination = None

try:
    source = sqlite3.connect(source_uri, uri=True)
    destination = sqlite3.connect(backup_path)
    source.backup(destination, pages=4096)
    destination.commit()
    print("SQLite backup API completed successfully.")
except Exception as exc:
    print("SQLite backup error: " + str(exc))
    sys.exit(1)
finally:
    if destination is not None:
        destination.close()
    if source is not None:
        source.close()
'@

    try {
        Set-Content -LiteralPath $tempScript -Value $pythonCode -Encoding UTF8
        $output = @(& $PythonLauncher -3 $tempScript $DatabasePath $backupPath 2>&1)
        $exitCode = $LASTEXITCODE

        if ($exitCode -ne 0 -or
            -not (Test-Path -LiteralPath $backupPath -PathType Leaf)) {
            $details = ($output | ForEach-Object { [string]$_ }) -join " "
            throw "SQLite database backup failed. $details"
        }

        if (-not (Test-TheTableDatabase -DatabasePath $backupPath)) {
            throw "Database backup failed post-backup integrity and compatibility validation."
        }

        $backupHash = (Get-FileHash -LiteralPath $backupPath -Algorithm SHA256).Hash
        Write-Host "Verified database backup created: $backupPath"

        return [pscustomobject]@{
            SourcePath = $DatabasePath
            BackupPath = $backupPath
            SHA256     = $backupHash
            Verified   = $true
        }
    }
    catch {
        if (Test-Path -LiteralPath $backupPath) {
            Remove-Item -LiteralPath $backupPath -Force -ErrorAction SilentlyContinue
        }
        throw
    }
    finally {
        if (Test-Path -LiteralPath $tempScript) {
            Remove-Item -LiteralPath $tempScript -Force -ErrorAction SilentlyContinue
        }
    }
}
function Install-TheTableDatabase {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ReleaseDatabase,

        [Parameter(Mandatory = $true)]
        [string]$DestinationDatabase,

        [switch]$ReplaceDatabase
    )

    if (-not (Test-Path -LiteralPath $ReleaseDatabase -PathType Leaf)) {
        throw "Release database is missing: $ReleaseDatabase"
    }

    $destinationParent = Split-Path -Parent $DestinationDatabase

    if (-not (Test-Path -LiteralPath $destinationParent -PathType Container)) {
        New-Item -ItemType Directory -Path $destinationParent -Force -ErrorAction Stop | Out-Null
    }

    $destinationExists = Test-Path -LiteralPath $DestinationDatabase -PathType Leaf

    if (Test-Path -LiteralPath $DestinationDatabase -PathType Container) {
        throw "Database destination exists as a directory; refusing to replace it: $DestinationDatabase"
    }

    if ($destinationExists -and $ReplaceDatabase) {
        $sidecarPaths = @(
            "$DestinationDatabase-wal"
            "$DestinationDatabase-shm"
            "$DestinationDatabase-journal"
        )

        $existingSidecars = @(
            $sidecarPaths | Where-Object {
                Test-Path -LiteralPath $_
            }
        )

        if ($existingSidecars.Count -gt 0) {
            throw (
                "Database replacement refused because SQLite sidecars exist: " +
                ($existingSidecars -join ", ") +
                ". Close OpenLP normally and ensure SQLite sidecars are absent before retrying."
            )
        }
    }

    if ($destinationExists -and -not $ReplaceDatabase) {
        if (-not (Test-TheTableDatabase -DatabasePath $DestinationDatabase)) {
            throw (
                "Existing database is invalid or incompatible. " +
                "Explicit replacement authorisation is required: $DestinationDatabase"
            )
        }

        Write-Host "Existing compatible database preserved: $DestinationDatabase"

        return [pscustomobject]@{
            Installed   = $false
            Preserved   = $true
            CreatedNew  = $false
            BackupPath  = $null
            RollbackPath = $null
            Path        = $DestinationDatabase
        }
    }

    $uniqueId = [guid]::NewGuid().ToString("N")
    $stagedDatabase = Join-Path $destinationParent ".thetable-database-staging-$uniqueId.sqlite"
    $rollbackDatabase = Join-Path $destinationParent ".thetable-database-rollback-$uniqueId.sqlite"
    $backupResult = $null
    $originalMoved = $false
    $newDatabaseInstalled = $false

    try {
        Copy-Item -LiteralPath $ReleaseDatabase -Destination $stagedDatabase -ErrorAction Stop

        if (-not (Test-TheTableDatabase -DatabasePath $stagedDatabase)) {
            throw "Staged release database failed integrity and compatibility validation."
        }

        if ($destinationExists) {
            $backupResult = Backup-TheTableDatabase -DatabasePath $DestinationDatabase

            if (-not $backupResult.Verified) {
                throw "Existing database backup was not verified. Replacement aborted."
            }

            [System.IO.File]::Move($DestinationDatabase, $rollbackDatabase)
            $originalMoved = $true
        }

        [System.IO.File]::Move($stagedDatabase, $DestinationDatabase)
        $newDatabaseInstalled = $true

        if (-not (Test-TheTableDatabase -DatabasePath $DestinationDatabase)) {
            throw "Installed database failed post-installation validation."
        }

        if ($backupResult) {
            Write-Host "Previous database backup retained: $($backupResult.BackupPath)"
        }

        if ($originalMoved) {
            Write-Host "Original database retained temporarily for transaction rollback: $rollbackDatabase"
        }

        Write-Host "Database installation completed and validated: $DestinationDatabase"

        return [pscustomobject]@{
            Installed    = $true
            Preserved    = $false
            CreatedNew   = (-not $destinationExists)
            BackupPath   = if ($backupResult) { $backupResult.BackupPath } else { $null }
            RollbackPath = if ($originalMoved) { $rollbackDatabase } else { $null }
            Path         = $DestinationDatabase
        }
    }
    catch {
        $installationError = $_

        if ($newDatabaseInstalled -and (Test-Path -LiteralPath $DestinationDatabase -PathType Leaf)) {
            Remove-Item -LiteralPath $DestinationDatabase -Force -ErrorAction SilentlyContinue
        }

        if ($originalMoved -and (Test-Path -LiteralPath $rollbackDatabase -PathType Leaf)) {
            try {
                [System.IO.File]::Move($rollbackDatabase, $DestinationDatabase)
                Write-Host "Original database restored."
            }
            catch {
                throw (
                    "CRITICAL: Database installation failed and automatic restoration failed. " +
                    "Original database remains at: $rollbackDatabase. " +
                    "Verified backup: $($backupResult.BackupPath). " +
                    "Installation error: $($installationError.Exception.Message). " +
                    "Restoration error: $($_.Exception.Message)"
                )
            }
        }

        throw "Database installation failed: $($installationError.Exception.Message)"
    }
    finally {
        if (Test-Path -LiteralPath $stagedDatabase -PathType Leaf) {
            Remove-Item -LiteralPath $stagedDatabase -Force -ErrorAction SilentlyContinue
        }
    }
}

function Test-StagedPluginPackage {
    param(
        [string]$PluginRoot
    )

    if ([string]::IsNullOrWhiteSpace($PluginRoot)) {
        $PluginRoot = Join-Path $InstallerRoot "plugin\thetable"
    }

    if (-not (Test-Path -LiteralPath $PluginRoot -PathType Container)) {
        [Console]::Error.WriteLine("Plugin package directory is missing: $PluginRoot")
        return $false
    }

    $requiredFiles = @(
        "__init__.py"
        "thetableplugin.py"
        "display\search_highlight.js"
        "lib\__init__.py"
        "lib\db.py"
        "lib\fts.py"
        "lib\indexer.py"
        "lib\mediaitem.py"
        "lib\normalization.py"
        "lib\search.py"
        "lib\search_mode.py"
        "lib\source.py"
        "lib\virtual_library.py"
    )

    $emptyAllowed = @("__init__.py", "lib\__init__.py")
    $failures = @()

    foreach ($relativePath in $requiredFiles) {
        $file = Join-Path $pluginRoot $relativePath

        if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
            $failures += "Missing required file: $relativePath"
            continue
        }

        $fileInfo = Get-Item -LiteralPath $file

        if ($fileInfo.Length -eq 0 -and $relativePath -notin $emptyAllowed) {
            $failures += "Required file is empty: $relativePath"
        }
    }

    if ($failures.Count -gt 0) {
        foreach ($failure in $failures) {
            [Console]::Error.WriteLine("Package validation: $failure")
        }

        return $false
    }

    Write-Host "Staged plugin package validation passed."
    return $true
}

function Deploy-TheTablePlugin {
    param(
        [Parameter(Mandatory = $true)]
        [string]$SourcePlugin,

        [Parameter(Mandatory = $true)]
        [string]$DestinationPath,

        [switch]$AllowReplace
    )

    if (-not (Test-Path -LiteralPath $SourcePlugin -PathType Container)) {
        throw "Source plugin directory does not exist: $SourcePlugin"
    }

    $destinationParent = Split-Path -Parent $DestinationPath

    if (-not (Test-Path -LiteralPath $destinationParent -PathType Container)) {
        throw "Plugin destination parent does not exist: $destinationParent"
    }

    if (Test-Path -LiteralPath $DestinationPath -PathType Leaf) {
        throw "Plugin destination exists as a file; refusing to replace it."
    }

    $destinationExists = Test-Path -LiteralPath $DestinationPath -PathType Container

    if ($destinationExists -and -not $AllowReplace) {
        throw "Plugin already exists. Replacement permission is required."
    }

    $timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $uniqueId = [guid]::NewGuid().ToString("N")
    $stagingRoot = Join-Path $destinationParent ".thetable-staging-$uniqueId"
    $stagedPlugin = Join-Path $stagingRoot "thetable"
    $backupPath = $null
    $previousMoved = $false
    $newPluginDeployed = $false

    try {
        New-Item -ItemType Directory -Path $stagingRoot -ErrorAction Stop | Out-Null
        Copy-Item -LiteralPath $SourcePlugin -Destination $stagedPlugin -Recurse -ErrorAction Stop
        Get-ChildItem -LiteralPath $stagedPlugin -Recurse -Force -File |
            Where-Object {
                $_.Extension -eq ".pyc" -or $_.Name -like "*.bak"
            } |
            Remove-Item -Force -ErrorAction Stop

        Get-ChildItem -LiteralPath $stagedPlugin -Recurse -Force -Directory |
            Where-Object { $_.Name -eq "__pycache__" } |
            Sort-Object { $_.FullName.Length } -Descending |
            Remove-Item -Recurse -Force -ErrorAction Stop

        if (-not (Test-StagedPluginPackage -PluginRoot $stagedPlugin)) {
            throw "Copied plugin package failed validation."
        }

        if ($destinationExists) {
            $backupPath = "$DestinationPath.backup-$timestamp-$uniqueId"
            [System.IO.Directory]::Move($DestinationPath, $backupPath)
            $previousMoved = $true
        }

        [System.IO.Directory]::Move($stagedPlugin, $DestinationPath)
        $newPluginDeployed = $true

        Write-Host "Plugin deployment completed: $DestinationPath"

        if ($previousMoved) {
            Write-Host "Previous plugin preserved at: $backupPath"
        }

        return [pscustomobject]@{
            DestinationPath = $DestinationPath
            BackupPath      = $backupPath
            Deployed        = $true
        }
    }
    catch {
        $deploymentError = $_

        if ($newPluginDeployed -and (Test-Path -LiteralPath $DestinationPath -PathType Container)) {
            Remove-Item -LiteralPath $DestinationPath -Recurse -Force -ErrorAction SilentlyContinue
        }

        if ($previousMoved -and
            (Test-Path -LiteralPath $backupPath -PathType Container) -and
            -not (Test-Path -LiteralPath $DestinationPath)) {
            try {
                [System.IO.Directory]::Move($backupPath, $DestinationPath)
                Write-Host "Previous plugin restored."
            }
            catch {
                [Console]::Error.WriteLine(
                    "CRITICAL: Automatic restoration failed. Previous plugin backup remains at: $backupPath"
                )
                throw "Deployment failed and automatic restoration failed. Original error: $($deploymentError.Exception.Message). Restoration error: $($_.Exception.Message)"
            }
        }

        throw "Plugin deployment failed: $($deploymentError.Exception.Message)"
    }
    finally {
        if (Test-Path -LiteralPath $stagingRoot -PathType Container) {
            Remove-Item -LiteralPath $stagingRoot -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}
function Get-OpenLPRunningProcesses {
    $processes = Get-CimInstance Win32_Process -ErrorAction Stop

    foreach ($process in $processes) {
        if ($process.Name -ieq "OpenLP.exe") {
            $process
            continue
        }

        if ($process.Name -notmatch '^(python|pythonw)\.exe$') {
            continue
        }

        $commandLine = [string]$process.CommandLine

        if ($commandLine -match '(?i)(^|\s)-m\s+openlp(?:\.__main__)?(?=\s|$)') {
            $process
        }
    }
}

if (-not (Test-StagedPluginPackage)) {
    [Console]::Error.WriteLine("The staged plugin package is incomplete. Installation aborted.")
    exit 1
}

function Restore-TheTablePlugin {
    param(
        [Parameter(Mandatory = $true)]
        [psobject]$Deployment
    )

    if (-not $Deployment.Deployed) {
        return
    }

    $destination = [string]$Deployment.DestinationPath
    $backup = [string]$Deployment.BackupPath

    if ([string]::IsNullOrWhiteSpace($destination)) {
        throw "Plugin rollback cannot proceed: deployment destination is missing."
    }

    if (-not (Test-Path -LiteralPath $destination -PathType Container)) {
        throw "Plugin rollback cannot proceed: deployed plugin is missing at $destination"
    }

    if (-not [string]::IsNullOrWhiteSpace($backup)) {
        if (-not (Test-Path -LiteralPath $backup -PathType Container)) {
            throw "Plugin rollback cannot proceed: previous plugin backup is missing: $backup"
        }

        $failedPath = "$destination.failed-rollback-$([guid]::NewGuid().ToString('N'))"

        [System.IO.Directory]::Move($destination, $failedPath)

        try {
            [System.IO.Directory]::Move($backup, $destination)
            Write-Host "Previous plugin restored from: $backup"
            Write-Host "Failed deployment preserved at: $failedPath"
        }
        catch {
            $restoreError = $_

            if (
                (Test-Path -LiteralPath $failedPath -PathType Container) -and
                -not (Test-Path -LiteralPath $destination)
            ) {
                try {
                    [System.IO.Directory]::Move($failedPath, $destination)
                }
                catch {
                    throw "CRITICAL: Plugin rollback and recovery both failed. Previous plugin backup: $backup. Failed deployment: $failedPath. Recovery error: $($_.Exception.Message)"
                }
            }

            throw "Plugin rollback failed. Previous plugin backup remains at: $backup. Restoration error: $($restoreError.Exception.Message)"
        }
    }
    else {
        Remove-Item -LiteralPath $destination -Recurse -Force -ErrorAction Stop
        Write-Host "New plugin deployment removed during rollback."
    }
}
try {
    $runningOpenLP = @(Get-OpenLPRunningProcesses)
}
catch {
    [Console]::Error.WriteLine(
        "Could not reliably check whether OpenLP is running: $($_.Exception.Message)"
    )
    exit 1
}

if ($runningOpenLP.Count -gt 0) {
    [Console]::Error.WriteLine(
        "OpenLP is running. Close OpenLP normally before installing The Table."
    )

    foreach ($process in $runningOpenLP) {
        [Console]::Error.WriteLine(
            "Detected process: $($process.Name), PID $($process.ProcessId)"
        )
    }

    exit 1
}

$releaseDatabase = Join-Path $InstallerRoot "database\thetable.sqlite"

$releaseManifest = Join-Path $InstallerRoot "checksums\SHA256SUMS"
$releaseAssetName = "thetable-database-$InstallerVersion.sqlite"

if (-not (Test-ReleaseDatabaseChecksum `
        -DatabasePath $releaseDatabase `
        -ManifestPath $releaseManifest `
        -ExpectedFileName $releaseAssetName)) {
    [Console]::Error.WriteLine("Release database checksum verification failed. Installation aborted.")
    exit 1
}

if (-not (Test-TheTableDatabase -DatabasePath $releaseDatabase)) {
    [Console]::Error.WriteLine("The bundled database is invalid. Installation aborted.")
    exit 1
}

$installedDatabase = Join-Path $ResolvedDataDir "thetable\thetable.sqlite"

if (Test-Path -LiteralPath $installedDatabase -PathType Container) {
    throw "The database destination exists as a directory: $installedDatabase"
}

$existingDatabaseExists = Test-Path -LiteralPath $installedDatabase -PathType Leaf
$existingDatabaseCompatible = $false
$allowDatabaseReplace = [bool]$Options.ReplaceDatabase

if ($existingDatabaseExists) {
    try {
        $existingDatabaseCompatible = Test-TheTableDatabase -DatabasePath $installedDatabase
    }
    catch {
        $existingDatabaseCompatible = $false
    }

    if ($Options.ReplaceDatabase) {
        Write-Host "Explicit --replace-database authorization received."
    }
    elseif ($existingDatabaseCompatible) {
        Write-Host "Existing compatible database will be preserved."
    }
    elseif ($Options.Interactive) {
        Write-Host ""
        Write-Warning "The existing The Table database is incompatible or invalid."
        Write-Warning "Replacing it may discard existing The Table indexes and plugin-specific data."
        Write-Warning "The original OpenLP custom.sqlite database will not be changed."
        $answer = Read-Host "Replace the incompatible The Table database with the packaged database? A verified backup will be retained (y/N)"

        if ($answer -notmatch '^(?i)y(es)?$') {
            Write-Host "Installation cancelled. Existing database and plugin were not changed."
            exit 0
        }

        $allowDatabaseReplace = $true
    }
    elseif ($Options.Yes) {
        [Console]::Error.WriteLine(
            "The existing The Table database is incompatible. --yes does not authorize database replacement. Use --replace-database or run interactively to confirm replacement."
        )
        exit 1
    }
    else {
        [Console]::Error.WriteLine(
            "The existing The Table database is incompatible. Run interactively to confirm replacement, or explicitly use --replace-database."
        )
        exit 1
    }
}
else {
    Write-Host "No existing The Table database was found. The packaged database will be installed."
}

$pluginSource = Join-Path $InstallerRoot "plugin\thetable"
$pluginDestination = Join-Path $ResolvedDataDir "contrib\plugins\thetable"

if (Test-Path -LiteralPath $pluginDestination -PathType Leaf) {
    throw "The plugin destination exists as a file; refusing to replace it."
}

$pluginExists = Test-Path -LiteralPath $pluginDestination -PathType Container
$allowPluginReplace = $false

if ($pluginExists) {
    if ($Options.Yes) {
        $allowPluginReplace = $true
    }
    elseif ($Options.Interactive) {
        $answer = Read-Host "The Table plugin is already installed. Replace it? The existing plugin will be backed up (y/N)"

        if ($answer -notmatch '^(?i)y(es)?$') {
            Write-Host "Installation cancelled. Existing database and plugin were not changed."
            exit 0
        }

        $allowPluginReplace = $true
    }
    else {
        [Console]::Error.WriteLine(
            "The Table plugin is already installed. Use --yes to authorize plugin replacement with a backup, or run without arguments for guided confirmation."
        )
        exit 1
    }
}

$deployment = $null
$databaseInstallation = $null

try {
    # Install or preserve the database before deploying the plugin.
    $databaseArguments = @{
        ReleaseDatabase     = $releaseDatabase
        DestinationDatabase = $installedDatabase
    }

    if ($allowDatabaseReplace) {
        $databaseArguments.ReplaceDatabase = $true
    }

    $databaseInstallation = Install-TheTableDatabase @databaseArguments

    if (-not (Test-TheTableDatabase -DatabasePath $installedDatabase)) {
        throw "The installed The Table database failed final validation."
    }

    # Deploy the plugin only after the database is ready.
    $deployment = Deploy-TheTablePlugin `
        -SourcePlugin $pluginSource `
        -DestinationPath $pluginDestination `
        -AllowReplace:$allowPluginReplace

    if (-not (Test-StagedPluginPackage -PluginRoot $pluginDestination)) {
        throw "The deployed plugin package failed final validation."
    }
}
catch {
    $installationError = $_

    # Restore the previous plugin, or remove the new plugin if there was no previous one.
    if ($deployment -and $deployment.Deployed) {
        try {
            Restore-TheTablePlugin -Deployment $deployment
        }
        catch {
            [Console]::Error.WriteLine(
                "CRITICAL: Plugin rollback failed: $($_.Exception.Message)"
            )
        }
    }

    # Roll back the database if this installation created or replaced it.
    if ($databaseInstallation -and $databaseInstallation.Installed) {
        try {
            if ($databaseInstallation.RollbackPath) {
                if (-not (Test-Path -LiteralPath $databaseInstallation.RollbackPath -PathType Leaf)) {
                    throw "The database rollback file is missing: $($databaseInstallation.RollbackPath)"
                }

                if (Test-Path -LiteralPath $installedDatabase) {
                    Remove-Item -LiteralPath $installedDatabase -Force -ErrorAction Stop
                }

                [System.IO.File]::Move(
                    [string]$databaseInstallation.RollbackPath,
                    $installedDatabase
                )

                Write-Host "Previous database restored."
            }
            elseif ($databaseInstallation.CreatedNew) {
                if (Test-Path -LiteralPath $installedDatabase) {
                    Remove-Item -LiteralPath $installedDatabase -Force -ErrorAction Stop
                }

                Write-Host "Newly installed database removed during rollback."
            }
            else {
                throw "Database rollback information is incomplete."
            }
        }
        catch {
            [Console]::Error.WriteLine(
                "CRITICAL: Database rollback failed: $($_.Exception.Message)"
            )

            if ($databaseInstallation.BackupPath) {
                [Console]::Error.WriteLine(
                    "Verified database backup remains at: $($databaseInstallation.BackupPath)"
                )
            }

            if ($databaseInstallation.RollbackPath) {
                [Console]::Error.WriteLine(
                    "Database rollback file: $($databaseInstallation.RollbackPath)"
                )
            }
        }
    }

    [Console]::Error.WriteLine(
        "Installation failed: $($installationError.Exception.Message)"
    )
    exit 1
}

# Both components have passed validation. The temporary rollback file is no longer needed.
if ($databaseInstallation.RollbackPath -and
    (Test-Path -LiteralPath $databaseInstallation.RollbackPath -PathType Leaf)) {
    try {
        Remove-Item -LiteralPath $databaseInstallation.RollbackPath -Force -ErrorAction Stop
        Write-Host "Temporary database rollback file removed."
    }
    catch {
        Write-Warning "Could not remove the temporary database rollback file: $($databaseInstallation.RollbackPath)"
    }
}

if ($databaseInstallation.Installed) {
    Write-Host "Database installed and validated: $($databaseInstallation.Path)"
}
elseif ($databaseInstallation.Preserved) {
    Write-Host "Existing compatible database preserved: $($databaseInstallation.Path)"
}

if ($databaseInstallation.BackupPath) {
    Write-Host "Verified database backup retained: $($databaseInstallation.BackupPath)"
}

if ($deployment.BackupPath) {
    Write-Host "Previous plugin backup retained: $($deployment.BackupPath)"
}

if ($Options.Interactive) {
    Write-Host "Guided installation selected."
}
else {
    Write-Host "Installer arguments parsed successfully."
}

Write-Host "Version: $InstallerVersion"
Write-Host "Data directory: $ResolvedDataDir"
Write-Host "Unattended: $($Options.Yes)"
Write-Host "Replace database authorized: $allowDatabaseReplace"
Write-Host "Interactive: $($Options.Interactive)"
