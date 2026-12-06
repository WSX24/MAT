@echo off
rem ===========================================================================
rem  MAT classroom launcher  (double-click friendly)
rem
rem  Same as running manually:
rem      cd C:\ClaudeWorkPlace\MAT-repo
rem      powershell -ExecutionPolicy Bypass -File .\start-app.ps1
rem
rem  Optional args:
rem      run.cmd --no-browser
rem      run.cmd --port 8010
rem      run.cmd --no-browser --port 8010
rem
rem  NOTE: keep this file ASCII-only with CRLF endings. Non-ASCII text in a
rem  UTF-8 .cmd file is decoded as the OEM codepage and can break parsing.
rem ===========================================================================

setlocal
rem the script's own folder is the repo root, so paths travel with the file
cd /d "%~dp0"

if not exist "%~dp0start-app.ps1" (
    echo [ERROR] start-app.ps1 not found. Run this from the repo root.
    pause
    exit /b 1
)

powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0start-app.ps1" %*

set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" echo [INFO] service exited with code %RC% ^(Ctrl+C is normal^).
pause
exit /b %RC%
