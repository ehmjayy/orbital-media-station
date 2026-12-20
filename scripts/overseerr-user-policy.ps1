<#
.SYNOPSIS
  Reconcile Overseerr settings (default user policy, Plex link/libraries,
  Radarr/Sonarr links, and initialized state) into the running Overseerr.

.DESCRIPTION
  Thin Windows PowerShell wrapper around `scripts/overseerr-apply.py` (preserving
  `-WhatIf`, `-Url`, and `-SettingsFile`). When Python is unavailable, falls back
  to updating the `main` policy fields (`defaultPermissions`,
  `defaultQuotas`, `applicationUrl`) via
  `POST /api/v1/settings/main`.

.PARAMETER Url
  Base URL of Overseerr (default http://localhost:5055).

.PARAMETER SettingsFile
  Path to config/overseerr/settings.json (default: <repo>/config/overseerr/settings.json).

.PARAMETER WhatIf
  Show the diff and exit; nothing is written.

.EXAMPLE
  .\scripts\overseerr-user-policy.ps1 -WhatIf
  .\scripts\overseerr-user-policy.ps1
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$Url = 'http://localhost:5055',
    [string]$SettingsFile
)

$ErrorActionPreference = 'Stop'

$repoRoot = if ($PSScriptRoot) { Split-Path -Parent $PSScriptRoot } else { (Get-Location).Path }
if (-not $SettingsFile) { $SettingsFile = Join-Path $repoRoot 'config/overseerr/settings.json' }

$pyApplier = Join-Path $repoRoot 'scripts\overseerr-apply.py'
$pyCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pyCmd) { $pyCmd = Get-Command python3 -ErrorAction SilentlyContinue }
if ($pyCmd -and (Test-Path -LiteralPath $pyApplier)) {
    $pyArgs = @($pyApplier, '--url', $Url, '--settings-file', $SettingsFile)
    if ($WhatIfPreference) { $pyArgs += '--dry-run' }
    & $pyCmd.Source @pyArgs
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    return
}

if (-not (Test-Path -LiteralPath $SettingsFile)) { throw "Missing $SettingsFile" }

# --- fallback when Python is unavailable: main policy fields only ------------
$settingsRaw = Get-Content -LiteralPath $SettingsFile -Raw
$apiKey = $null
try {
    $apiKey = ($settingsRaw | ConvertFrom-Json).main.apiKey
} catch {
    $apiKey = ([regex]::Match($settingsRaw, '"apiKey"\s*:\s*"([^"]+)"')).Groups[1].Value
}
if (-not $apiKey) { throw 'Could not find main.apiKey in Overseerr settings.json' }

$headers = @{ 'X-Api-Key' = $apiKey; 'Accept' = 'application/json' }

$desired = [ordered]@{
    defaultPermissions = 32 + 128
    defaultQuotas      = [ordered]@{
        movie = [ordered]@{ quotaLimit = 10; quotaDays = 7 }
        tv    = [ordered]@{ quotaLimit = 5;  quotaDays = 7 }
    }
    applicationUrl     = 'https://overseerr.cooperstation.stream'
}

Write-Host "Reading current settings from $Url ..."
$current = Invoke-RestMethod -Method Get -Uri "$Url/api/v1/settings/main" -Headers $headers

foreach ($k in $desired.Keys) {
    $before = $current.$k | ConvertTo-Json -Compress -Depth 3
    $after  = $desired[$k] | ConvertTo-Json -Compress -Depth 3
    Write-Host ("  {0,-18} {1,24}  ->  {2}" -f $k, $before, $after)
}

if ($WhatIfPreference) {
    Write-Host 'WhatIf: no changes written.'
    return
}

$readOnly = @('apiKey')
$bodyObj = @{}
foreach ($p in $current.PSObject.Properties) {
    if ($p.Name -in $readOnly) { continue }
    $bodyObj[$p.Name] = $p.Value
}
foreach ($k in $desired.Keys) { $bodyObj[$k] = $desired[$k] }
$payload = $bodyObj | ConvertTo-Json -Depth 30 -Compress

try {
    Invoke-RestMethod -Method Post -Uri "$Url/api/v1/settings/main" -Headers $headers `
        -ContentType 'application/json' -Body $payload | Out-Null
} catch {
    $detail = $_.ErrorDetails.Message
    throw "POST /api/v1/settings/main failed: $detail"
}

$after = Invoke-RestMethod -Method Get -Uri "$Url/api/v1/settings/main" -Headers $headers
$fail = @()
if ([int]$after.defaultPermissions -ne 160) { $fail += "defaultPermissions=$($after.defaultPermissions) (want 160)" }
if (-not $after.defaultQuotas -or -not $after.defaultQuotas.movie -or $after.defaultQuotas.movie.quotaLimit -ne 10 -or $after.defaultQuotas.movie.quotaDays -ne 7) { $fail += 'defaultQuotas.movie mismatch' }
if (-not $after.defaultQuotas -or -not $after.defaultQuotas.tv    -or $after.defaultQuotas.tv.quotaLimit    -ne 5  -or $after.defaultQuotas.tv.quotaDays    -ne 7) { $fail += 'defaultQuotas.tv mismatch' }
if ($after.applicationUrl -ne $desired.applicationUrl) { $fail += "applicationUrl=$($after.applicationUrl)" }

if ($fail.Count) { throw ("Read-back failed: " + ($fail -join '; ')) }

$admin = Invoke-RestMethod -Method Get -Uri "$Url/api/v1/user/1" -Headers $headers
Write-Host ("Verified: defaultPermissions={0}, movie {1}/{2}d, tv {3}/{4}d, applicationUrl={5}" -f `
    $after.defaultPermissions, $after.defaultQuotas.movie.quotaLimit, $after.defaultQuotas.movie.quotaDays, `
    $after.defaultQuotas.tv.quotaLimit, $after.defaultQuotas.tv.quotaDays, $after.applicationUrl)
Write-Host ("User 1: permissions={0} movieLimit={1} seriesLimit={2} (not modified)" -f `
    $admin.permissions, $admin.movieQuotaLimit, $admin.seriesQuotaLimit)
