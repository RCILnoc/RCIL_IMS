@echo off
setlocal
REM Optional 1st argument: destination folder (example: run_weekly_backup.bat D:\IMS_Weekly_Backups)
set "SCRIPT_DIR=%~dp0"
set "BACKUP_ARG="
if not "%~1"=="" set "BACKUP_ARG=-BackupRoot "%~1""

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%weekly_backup.ps1" %BACKUP_ARG%
exit /b %ERRORLEVEL%
