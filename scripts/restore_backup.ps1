<#
.SYNOPSIS
    Emergency / Offline Restore Script for MPLS NOC IMS (railway_inventory).
    Works even if db.sqlite3 was completely deleted or corrupted, or if admin login is unavailable.

.EXAMPLE
    .\scripts\restore_backup.ps1
    .\scripts\restore_backup.ps1 -Source latest -Yes
    .\scripts\restore_backup.ps1 -Source "C:\path\to\weekly_2026-12-09_161045.zip"
#>
param(
    [string]$Source = "",
    [string]$BackupRoot = "",
    [switch]$Yes,
    [switch]$ListOnly
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$PythonExe = if (Test-Path $VenvPython) { $VenvPython } else { (Get-Command python -ErrorAction Stop).Source }
$ManagePy = Join-Path $ProjectRoot "manage.py"

if (-not (Test-Path $ManagePy)) {
    throw "manage.py not found at $ManagePy"
}

$RunningServers = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match "manage\.py\s+runserver|waitress" }
if ($RunningServers -and -not $ListOnly) {
    Write-Warning "Detected running MPLS NOC IMS server process(es). If restore reports a file lock, stop the server first and re-run this script."
}

$ArgsList = @($ManagePy, "restore_backup")
if ($ListOnly) {
    $ArgsList += "--list"
}
elseif (-not [string]::IsNullOrWhiteSpace($Source)) {
    $ArgsList += $Source
}
if (-not [string]::IsNullOrWhiteSpace($BackupRoot)) {
    $ArgsList += @("--backup-root", $BackupRoot)
}
if ($Yes) {
    $ArgsList += "--yes"
}

Push-Location $ProjectRoot
try {
    & $PythonExe @ArgsList
    if ($LASTEXITCODE -ne 0) {
        throw "Restore failed with exit code $LASTEXITCODE"
    }
}
finally {
    Pop-Location
}
