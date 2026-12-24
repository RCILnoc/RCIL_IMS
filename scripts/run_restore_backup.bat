@echo off
setlocal
REM Interactive disaster-recovery restore for MPLS NOC IMS.
REM Usage:
REM   Double-click run_restore_backup.bat (lists backups and lets you pick one)
REM   OR pass a snapshot / "latest" / .zip / .sqlite3 path as 1st argument:
REM   run_restore_backup.bat latest
set "SCRIPT_DIR=%~dp0"
set "SOURCE_ARG="
if not "%~1"=="" set "SOURCE_ARG=-Source "%~1""

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%restore_backup.ps1" %SOURCE_ARG%
set "EXIT_CODE=%ERRORLEVEL%"
echo.
if "%~2"=="--no-pause" exit /b %EXIT_CODE%
pause
exit /b %EXIT_CODE%
