#Requires -Version 5.1
<#
.SYNOPSIS
  Windows PowerShell entrypoint for `make drift` (`scripts/bootstrap.py drift`).

.EXAMPLE
  .\scripts\drift.ps1
  .\scripts\drift.ps1 --strict
  .\scripts\drift.ps1 --json
  .\scripts\drift.ps1 --export maintainerr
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
  & $py.Source -3 $scriptPath drift @args
} else {
  & $py.Source $scriptPath drift @args
}
exit $LASTEXITCODE
