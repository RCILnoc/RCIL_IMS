<#
.SYNOPSIS
    Automated Daily PostgreSQL & Media Backup for MPLS NOC IMS (railway_inventory).
    Runs pg_dump custom-format archive, verifies TOC integrity via pg_restore --list,
    creates a separate compressed media archive, encrypts with AES-256-GCM (when BACKUP_ENCRYPTION_KEY is set),
    and enforces GFS retention (30 daily, 12 weekly on Sundays, 12 monthly on day 1).
#>
param(
    [string]$BackupRoot = "",
    [switch]$DailyOnly
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$PythonExe = if (Test-Path $VenvPython) { $VenvPython } else { (Get-Command python -ErrorAction Stop).Source }
$ManagePy = Join-Path $ProjectRoot "manage.py"
$StartPgScript = Join-Path $PSScriptRoot "start_postgres.ps1"

if (-not (Test-Path $ManagePy)) {
    throw "manage.py not found at $ManagePy"
}

if (Test-Path $StartPgScript) {
    & $StartPgScript -Quiet
}

$ArgsList = @($ManagePy, "run_weekly_backup")
if ($DailyOnly) {
    $ArgsList += @("--type", "DAILY", "--keep", "30")
}
else {
    $ArgsList += "--gfs-auto"
}

if (-not [string]::IsNullOrWhiteSpace($BackupRoot)) {
    $ArgsList += @("--backup-root", $BackupRoot)
}

Push-Location $ProjectRoot
try {
    & $PythonExe @ArgsList
    if ($LASTEXITCODE -ne 0) {
        throw "Daily PostgreSQL backup failed with exit code $LASTEXITCODE"
    }
}
finally {
    Pop-Location
}
