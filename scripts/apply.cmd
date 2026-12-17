@echo off
rem Full idempotent apply wrapper for Windows without make/Git Bash.
rem Forwards any arguments (e.g. --dry-run, --no-tunnel, --only ..., --skip ...).
setlocal
python "%~dp0bootstrap.py" apply %*
exit /b %errorlevel%
