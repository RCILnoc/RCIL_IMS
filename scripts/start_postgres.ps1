<#
.SYNOPSIS
    Starts the local PostgreSQL 17 user-space cluster for MPLS NOC IMS if not already running.
#>
param(
    [string]$PgBin = "C:\Users\NOC-IT\PostgreSQL\17\bin",
    [string]$PgData = "C:\Users\NOC-IT\PostgreSQL\data\pg17",
    [string]$LogFile = "C:\Users\NOC-IT\PostgreSQL\logs\pg_ctl_startup.log",
    [string]$TaskName = "MPLS_NOC_IMS_PostgreSQL_17",
    [switch]$Quiet
)

$ErrorActionPreference = "Stop"

$PgCtl = Join-Path $PgBin "pg_ctl.exe"
$PgIsReady = Join-Path $PgBin "pg_isready.exe"
if (-not (Test-Path $PgCtl)) {
    throw "pg_ctl.exe not found at $PgCtl"
}
if (-not (Test-Path $PgData)) {
    throw "PostgreSQL data directory not found at $PgData"
}

if (Test-Path $PgIsReady) {
    & $PgIsReady -h 127.0.0.1 -p 5432 -q
    if ($LASTEXITCODE -eq 0) {
        if (-not $Quiet) { Write-Output "PostgreSQL 17 is already running ($PgData)." }
        exit 0
    }
}

$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($null -ne $task) {
    Start-ScheduledTask -TaskName $TaskName
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Seconds 1
        & $PgCtl -D $PgData status | Out-Null
        if ($LASTEXITCODE -eq 0) {
            if (-not $Quiet) { Write-Output "PostgreSQL 17 started via Scheduled Task '$TaskName' on 127.0.0.1:5432." }
            exit 0
        }
    }
}

$DaemonScript = "C:\Users\NOC-IT\PostgreSQL\start_pg_daemon.pyw"
$PythonW = "C:\Users\NOC-IT\AppData\Local\Programs\Python\Python314\pythonw.exe"
if ((Test-Path $DaemonScript) -and (Test-Path $PythonW)) {
    & $PythonW $DaemonScript
    if ($LASTEXITCODE -eq 0) {
        if (-not $Quiet) { Write-Output "PostgreSQL 17 started detached on 127.0.0.1:5432." }
        exit 0
    }
}

New-Item -ItemType Directory -Path (Split-Path -Parent $LogFile) -Force | Out-Null
& $PgCtl -D $PgData -l $LogFile -w start
if ($LASTEXITCODE -ne 0) {
    throw "Failed to start PostgreSQL 17 (exit code $LASTEXITCODE). Check $LogFile."
}
if (-not $Quiet) { Write-Output "PostgreSQL 17 started successfully on 127.0.0.1:5432." }
