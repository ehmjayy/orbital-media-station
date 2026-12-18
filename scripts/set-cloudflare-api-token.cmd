@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0set-cloudflare-api-token.ps1" %*
