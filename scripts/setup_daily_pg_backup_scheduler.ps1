<#
.SYNOPSIS
    Registers an automatic daily Windows Task Scheduler job (MPLS_NOC_IMS_Daily_PG_Backup)
    for PostgreSQL pg_dump + encrypted media backup and GFS retention (30d / 12w / 12m).
#>
param(
    [string]$TaskName = "MPLS_NOC_IMS_Daily_PG_Backup",
    [string]$BackupRoot = "C:\Users\NOC-IT\PostgreSQL\backups",
    [string]$StartTime = "02:00",
    [switch]$AsSystem
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$IsAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)

$ScriptPath = Join-Path $PSScriptRoot "daily_pg_backup.ps1"
$Args = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$ScriptPath`" -BackupRoot `"$BackupRoot`""

$Action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $Args -WorkingDirectory $ProjectRoot
$Trigger = New-ScheduledTaskTrigger -Daily -At $StartTime
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

if ($AsSystem -or $IsAdmin) {
    $Principal = New-ScheduledTaskPrincipal -UserId "NT AUTHORITY\SYSTEM" -LogonType ServiceAccount -RunLevel Highest
}
else {
    $CurrentUser = "$env:USERDOMAIN\$env:USERNAME"
    $Principal = New-ScheduledTaskPrincipal -UserId $CurrentUser -LogonType Interactive -RunLevel Limited
}

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Principal $Principal `
    -Settings $Settings `
    -Description "Automated daily encrypted PostgreSQL + media backup for MPLS NOC IMS (GFS retention: 30d/12w/12m)." `
    -Force | Out-Null

Write-Output "Scheduled task '$TaskName' registered cleanly: daily at $StartTime -> $BackupRoot"
