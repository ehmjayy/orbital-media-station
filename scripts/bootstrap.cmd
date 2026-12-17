@echo off
rem Cross-platform bootstrap wrapper for Windows without make/Git Bash.
rem Forwards any arguments (e.g. --dry-run, --skip-check).
setlocal
python "%~dp0bootstrap.py" bootstrap %*
exit /b %errorlevel%
