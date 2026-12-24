<#
.SYNOPSIS
    Automated Weekly Backup for MPLS NOC IMS (railway_inventory).
    Delegates to Django's unified backup engine (SQLite online backup + PRAGMA integrity_check
    or PostgreSQL pg_dump, plus media uploads, .env snapshot, manifest.json, and retention pruning).

.PARAMETER BackupRoot
    Target folder where weekly_* snapshots are saved. Defaults to <project>\backups.

.PARAMETER KeepCount
    Number of latest weekly backups to keep (older snapshots are pruned only after a verified backup).
#>
param(
    [string]$BackupRoot = "",
    [int]$KeepCount = 12
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$PythonExe = if (Test-Path $VenvPython) { $VenvPython } else { (Get-Command python -ErrorAction Stop).Source }
$ManagePy = Join-Path $ProjectRoot "manage.py"

if (-not (Test-Path $ManagePy)) {
    throw "manage.py not found at $ManagePy"
}

$ArgsList = @($ManagePy, "run_weekly_backup", "--type", "WEEKLY", "--keep", "$KeepCount")
if (-not [string]::IsNullOrWhiteSpace($BackupRoot)) {
    $ArgsList += @("--backup-root", $BackupRoot)
}

Push-Location $ProjectRoot
try {
    & $PythonExe @ArgsList
    if ($LASTEXITCODE -ne 0) {
        throw "Weekly backup failed with exit code $LASTEXITCODE"
    }
}
finally {
    Pop-Location
}
