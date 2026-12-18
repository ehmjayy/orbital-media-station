@echo off
rem Link repo-canonical skills (.agents/skills/*) into %USERPROFILE%\.agents\skills\
rem Bypasses ExecutionPolicy for this invocation only.
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-skills.ps1" %*
exit /b %errorlevel%
