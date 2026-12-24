<#
.SYNOPSIS
    Registers an automatic Windows Task Scheduler job that runs MPLS NOC IMS weekly backups.
    Works both as standard user (current user Interactive logon) and as Administrator (NT AUTHORITY\SYSTEM).

.EXAMPLE
    .\scripts\setup_weekly_scheduler.ps1 -DayOfWeek Sunday -StartTime "23:00"
#>
param(
    [string]$TaskName = "MPLS_NOC_IMS_Weekly_Backup",
    [string]$BackupRoot = "",
    [ValidateSet("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")]
    [string]$DayOfWeek = "Sunday",
    [string]$StartTime = "23:00",
    [int]$KeepCount = 12,
    [switch]$AsSystem
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
if ([string]::IsNullOrWhiteSpace($BackupRoot)) {
    $BackupRoot = Join-Path $ProjectRoot "backups"
}

$IsAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)

$ScriptPath = Join-Path $PSScriptRoot "weekly_backup.ps1"
$Args = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$ScriptPath`" -BackupRoot `"$BackupRoot`" -KeepCount $KeepCount"

$Action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $Args -WorkingDirectory $ProjectRoot
$Trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $DayOfWeek -At $StartTime
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

if ($AsSystem -or $IsAdmin) {
    $Principal = New-ScheduledTaskPrincipal -UserId "NT AUTHORITY\SYSTEM" -LogonType ServiceAccount -RunLevel Highest
    $ModeText = "NT AUTHORITY\SYSTEM (runs even when nobody is logged in)"
}
else {
    $CurrentUser = "$env:USERDOMAIN\$env:USERNAME"
    $Principal = New-ScheduledTaskPrincipal -UserId $CurrentUser -LogonType Interactive -RunLevel Limited
    $ModeText = "$CurrentUser (runs when signed in, and catches up automatically on next sign-in if missed)"
}

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Principal $Principal `
    -Settings $Settings `
    -Description "Automated weekly live backup of MPLS NOC IMS database, media uploads, and .env configuration." `
    -Force | Out-Null

Write-Output "Scheduled task '$TaskName' registered successfully:"
Write-Output "  Schedule : Every $DayOfWeek at $StartTime"
Write-Output "  Account  : $ModeText"
Write-Output "  Target   : $BackupRoot (keeps latest $KeepCount weekly snapshots)"
