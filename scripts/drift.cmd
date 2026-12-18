@echo off
rem Non-destructive drift detection wrapper for Windows without make/Git Bash.
rem Forwards any arguments (e.g. --strict, --json, --only ..., --export ...).
setlocal
python "%~dp0bootstrap.py" drift %*
exit /b %errorlevel%
