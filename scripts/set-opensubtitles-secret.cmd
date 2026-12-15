@echo off
rem Prompts for OpenSubtitles.com credentials and stores them in .env.secrets.
rem Wrapper for set-opensubtitles-secret.ps1 that bypasses the ExecutionPolicy
rem block (AllSigned/Restricted) for this single invocation only - no machine
rem or user policy is changed. Double-click or run from the repo root:
rem   scripts\set-opensubtitles-secret.cmd
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0set-opensubtitles-secret.ps1" %*
set "rc=%errorlevel%"
echo.
pause
exit /b %rc%
