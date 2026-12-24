<#
.SYNOPSIS
    Gracefully stops the local PostgreSQL 17 user-space cluster for MPLS NOC IMS.
#>
param(
    [string]$PgBin = "C:\Users\NOC-IT\PostgreSQL\17\bin",
    [string]$PgData = "C:\Users\NOC-IT\PostgreSQL\data\pg17"
)

$ErrorActionPreference = "Stop"

$PgCtl = Join-Path $PgBin "pg_ctl.exe"
if (-not (Test-Path $PgCtl)) {
    throw "pg_ctl.exe not found at $PgCtl"
}

& $PgCtl -D $PgData status | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Output "PostgreSQL 17 is not running."
    exit 0
}

& $PgCtl -D $PgData -m fast -w stop
if ($LASTEXITCODE -ne 0) {
    throw "Failed to stop PostgreSQL 17 cleanly (exit code $LASTEXITCODE)."
}
Write-Output "PostgreSQL 17 stopped cleanly."
