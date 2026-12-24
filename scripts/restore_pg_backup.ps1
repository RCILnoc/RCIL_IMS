<#
.SYNOPSIS
    PostgreSQL & Media Disaster Recovery Script for MPLS NOC IMS.
    Restores encrypted/plain pg_dump archives and media uploads into PostgreSQL.

.EXAMPLE
    .\scripts\restore_pg_backup.ps1 -ListOnly
    .\scripts\restore_pg_backup.ps1 -Source latest -Yes
    .\scripts\restore_pg_backup.ps1 -Source "daily_2026-12-09_220000" -Yes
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
$StartPgScript = Join-Path $PSScriptRoot "start_postgres.ps1"

if (Test-Path $StartPgScript) {
    & $StartPgScript -Quiet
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
        throw "PostgreSQL restore failed with exit code $LASTEXITCODE"
    }
}
finally {
    Pop-Location
}
