#Requires -Version 5.1
<#
.SYNOPSIS
  Windows PowerShell entrypoint for `make apply` (`scripts/bootstrap.py apply`).

.EXAMPLE
  .\scripts\apply.ps1 --dry-run
  .\scripts\apply.ps1 --no-tunnel
  .\scripts\apply.ps1
#>
$ErrorActionPreference = 'Stop'

$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command py -ErrorAction SilentlyContinue }
if (-not $py) {
  Write-Error "Python 3 is required. Install with: winget install Python.Python.3.12"
  exit 1
}

$scriptPath = Join-Path $PSScriptRoot 'bootstrap.py'
if ($py.Name -eq 'py.exe') {
  & $py.Source -3 $scriptPath apply @args
} else {
  & $py.Source $scriptPath apply @args
}
exit $LASTEXITCODE
