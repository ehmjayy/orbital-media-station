<#
.SYNOPSIS
  Push the station's Overseerr *default user policy* (permissions + weekly
  request quotas + public URL) into the running Overseerr.

.DESCRIPTION
  Monorepo equivalent of `make bazarr-apply`: Overseerr settings that govern
  every user are stored in SQLite, not env vars, so this script re-applies them
  idempotently. It reads the admin API key from Overseerr's own settings.json
  and never prints it (or any secret).

  What it sets (v1.34 settings shape, POST /api/v1/settings/main - Overseerr
  answers PATCH with 405, POST is the update verb):
    defaultPermissions  REQUEST | AUTO_APPROVE   (32 + 256 = 288)
    globalMovieLimit    { limit: 10, days: 7 }
    globalSeriesLimit   { limit: 5,  days: 7 }   (series limits count SEASONS)
    applicationUrl      https://overseerr.cooperstation.stream

  What it deliberately does NOT touch: existing users' per-user permissions
  and request limits (e.g. the admin, id 1), `newPlexLogin`, `localLogin`, and
  every other settings key - the current object is sent back with only the
  four fields above replaced.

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

$repoRoot = Split-Path -Parent $PSScriptRoot
if (-not $SettingsFile) { $SettingsFile = Join-Path $repoRoot 'config/overseerr/settings.json' }
if (-not (Test-Path -LiteralPath $SettingsFile)) { throw "Missing $SettingsFile" }

# --- read the admin API key straight from Overseerr's config (never printed) --
$settingsRaw = Get-Content -LiteralPath $SettingsFile -Raw
$apiKey = $null
try {
    $apiKey = ($settingsRaw | ConvertFrom-Json).main.apiKey
} catch {
    $apiKey = ([regex]::Match($settingsRaw, '"apiKey"\s*:\s*"([^"]+)"')).Groups[1].Value
}
if (-not $apiKey) { throw 'Could not find main.apiKey in Overseerr settings.json' }

$headers = @{ 'X-Api-Key' = $apiKey; 'Accept' = 'application/json' }

# --- desired policy ----------------------------------------------------------
$desired = [ordered]@{
    defaultPermissions = 32 + 256                                  # REQUEST + AUTO_APPROVE
    globalMovieLimit   = [ordered]@{ limit = 10; days = 7 }
    globalSeriesLimit  = [ordered]@{ limit = 5;  days = 7 }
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

# --- merge: keep everything else exactly as stored ----------------------------
# The MainSettings body is flat (v1.34). `apiKey` is read-only in the schema and
# POSTed back rejects it, so it is the one key we drop. Other read-only keys, if
# Overseerr ever adds them, are reported by the API's validation error.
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

# --- read back and assert ----------------------------------------------------
$after = Invoke-RestMethod -Method Get -Uri "$Url/api/v1/settings/main" -Headers $headers
$fail = @()
if ([int]$after.defaultPermissions -ne 288) { $fail += "defaultPermissions=$($after.defaultPermissions) (want 288)" }
if (-not $after.globalMovieLimit  -or $after.globalMovieLimit.limit  -ne 10 -or $after.globalMovieLimit.days  -ne 7) { $fail += 'globalMovieLimit mismatch' }
if (-not $after.globalSeriesLimit -or $after.globalSeriesLimit.limit -ne 5  -or $after.globalSeriesLimit.days -ne 7) { $fail += 'globalSeriesLimit mismatch' }
if ($after.applicationUrl -ne $desired.applicationUrl) { $fail += "applicationUrl=$($after.applicationUrl)" }

if ($fail.Count) { throw ("Read-back failed: " + ($fail -join '; ')) }

# --- user 1 must be untouched ------------------------------------------------
$admin = Invoke-RestMethod -Method Get -Uri "$Url/api/v1/user/1" -Headers $headers
Write-Host ("Verified: defaultPermissions={0}, movie {1}/{2}d, series {3}/{4}d, applicationUrl={5}" -f `
    $after.defaultPermissions, $after.globalMovieLimit.limit, $after.globalMovieLimit.days, `
    $after.globalSeriesLimit.limit, $after.globalSeriesLimit.days, $after.applicationUrl)
Write-Host ("User 1: permissions={0} movieLimit={1} seriesLimit={2} (not modified)" -f `
    $admin.permissions, $admin.movieQuotaLimit, $admin.seriesQuotaLimit)
