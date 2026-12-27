$ErrorActionPreference = "Stop"

$ReleaseVersion = "1.0.1"
$ReleaseUrl = "https://github.com/theeaffliatecoach-wq/The-Table-Plugin-for-OpenLP/releases/download/v1.0.1/The-Table-Plugin-for-OpenLP-1.0.1.zip"
$ExpectedSha256 = "55EE676839624EBDE4895792EA9F08C909662AB3BF18A8F19C88EA2DC37B078F"
$ForwardArgs = @($args)

$Stage = Join-Path $env:TEMP ("TheTableBootstrap-" + [guid]::NewGuid().ToString("N"))
$ExitCode = 1

try {
    Write-Host ""
    Write-Host "The Table for OpenLP - Windows Bootstrap" -ForegroundColor Cyan
    Write-Host "Release: $ReleaseVersion"

    New-Item -ItemType Directory -Path $Stage -Force | Out-Null

    $ZipPath = Join-Path $Stage "The-Table-Plugin.zip"

    Write-Host "Downloading official release..."
    $CurlExe = (Get-Command curl.exe -ErrorAction Stop).Source

    & $CurlExe --fail --location --silent --show-error `
        --retry 5 --retry-all-errors --retry-delay 3 `
        --connect-timeout 30 `
        --output $ZipPath `
        $ReleaseUrl

    if ($LASTEXITCODE -ne 0) {
        throw "Release download failed (curl exit code $LASTEXITCODE)."
    }

    Write-Host "Download completed." -ForegroundColor Green

    Write-Host "Verifying release checksum..."
    $ActualSha256 = (Get-FileHash -LiteralPath $ZipPath -Algorithm SHA256).Hash

    if ($ActualSha256 -ne $ExpectedSha256) {
        throw "Release ZIP checksum verification failed. The installer will not run."
    }

    Write-Host "Checksum verified." -ForegroundColor Green

    Write-Host "Extracting release..."
    Expand-Archive -LiteralPath $ZipPath -DestinationPath $Stage -Force

    $PackageRoot = Join-Path $Stage "The-Table"
    $Installer = Join-Path $PackageRoot "install-windows.ps1"

    $RequiredFiles = @(
        $Installer,
        (Join-Path $PackageRoot "VERSION"),
        (Join-Path $PackageRoot "checksums\SHA256SUMS"),
        (Join-Path $PackageRoot "plugin\thetable\thetableplugin.py"),
        (Join-Path $PackageRoot "database\thetable.sqlite")
    )

    foreach ($File in $RequiredFiles) {
        if (-not (Test-Path -LiteralPath $File -PathType Leaf)) {
            throw "Required release file is missing: $File"
        }
    }

    $PackageVersion = (Get-Content -LiteralPath (Join-Path $PackageRoot "VERSION") -Raw).Trim()

    if ($PackageVersion -ne $ReleaseVersion) {
        throw "Unexpected package version: $PackageVersion"
    }

    Write-Host "Package structure verified." -ForegroundColor Green
    Write-Host "Starting the Windows installation engine..."
    Write-Host ""

    $PowerShellExe = (Get-Command powershell.exe -ErrorAction Stop).Source

    & $PowerShellExe -NoLogo -NoProfile -ExecutionPolicy Bypass `
        -File $Installer @ForwardArgs

    $ExitCode = $LASTEXITCODE
}
catch {
    [Console]::Error.WriteLine("")
    [Console]::Error.WriteLine("BOOTSTRAP ERROR: " + $_.Exception.Message)
    $ExitCode = 1
}
finally {
    if (Test-Path -LiteralPath $Stage) {
        Remove-Item -LiteralPath $Stage -Recurse -Force -ErrorAction SilentlyContinue
    }
}

if ($ExitCode -ne 0) { throw "The Table bootstrap failed (exit code $ExitCode)." }
