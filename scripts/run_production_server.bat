@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
set "HOST=%~1"
set "PORT=%~2"
if "%HOST%"=="" set "HOST=0.0.0.0"
if "%PORT%"=="" set "PORT=8000"

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%run_production_server.ps1" -ListenHost "%HOST%" -Port %PORT%
exit /b %ERRORLEVEL%
