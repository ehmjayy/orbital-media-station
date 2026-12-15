@echo off
rem Pushes .env.secrets into the running Bazarr (see bazarr-apply.ps1).
rem Bypasses the ExecutionPolicy block for this invocation only.
rem   scripts\bazarr-apply.cmd
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0bazarr-apply.ps1" %*
set "rc=%errorlevel%"
echo.
pause
exit /b %rc%
