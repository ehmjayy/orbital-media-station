<#
.SYNOPSIS
  Store the Plex server's own (local) admin token as PLEX_LOCAL_TOKEN in
  .env.secrets, without echoing it.

.DESCRIPTION
  This is the token Plex generates for itself on first run and writes to
  `config/plex/Library/Application Support/Plex Media Server/.LocalAdminToken`.
  It answers *server* endpoints (/library/sections, /status/sessions,
  /status/sessions/history/all, /accounts) without a plex.tv account token,
  so the local Plex API works without a secret from the user.

  Used by `buildarr-entrypoint.sh` and `site/log_api.py` (fallback). Note: on a
  claimed Plex server, `/:/prefs` and `/library/sections` return HTTP 401 for
  `.LocalAdminToken`; use `PLEX_ADMIN_TOKEN` (`scripts\set-plex-admin-token.ps1`
  or `Preferences.xml` `PlexOnlineToken`) for `scripts/plex-apply.py`. The same
  key can be exported as PLEX_LOCAL_TOKEN instead of stored. The value is never
  printed; only the character count is shown.

.EXAMPLE
  .\scripts\set-plex-local-token.ps1                 # read .LocalAdminToken and store it
  .\scripts\set-plex-local-token.ps1 -Show           # only say whether the key is present
#>
[CmdletBinding()]
param(
    [string]$EnvFile,
    [string]$TokenFile,
    [switch]$Show
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
if (-not $EnvFile) { $EnvFile = Join-Path $repoRoot '.env.secrets' }
if (-not $TokenFile) {
    $dockerTok = Join-Path $repoRoot 'config/plex/Library/Application Support/Plex Media Server/.LocalAdminToken'
    $winTok = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'Plex Media Server\.LocalAdminToken' } else { '' }
    $TokenFile = if (Test-Path -LiteralPath $dockerTok) { $dockerTok } elseif ($winTok -and (Test-Path -LiteralPath $winTok)) { $winTok } else { $dockerTok }
}
if (-not (Test-Path -LiteralPath $EnvFile)) { throw "Missing $EnvFile" }

$key = 'PLEX_LOCAL_TOKEN'
$rawEnv = Get-Content -LiteralPath $EnvFile -Raw
$hasKey = [bool]([regex]::Match($rawEnv, "(?m)^\s*$key\s*=").Success)
if ($Show) {
    Write-Host ("{0}: {1} in {2}" -f $key, $(if ($hasKey) { 'present' } else { 'absent' }), (Split-Path -Leaf $EnvFile))
    return
}

if (-not (Test-Path -LiteralPath $TokenFile)) {
    throw "Plex has not written $TokenFile yet - open http://localhost:32400 once, then re-run."
}
$value = (Get-Content -LiteralPath $TokenFile -Raw).Trim()
if ($value.Length -lt 20 -or $value -match '\s') {
    throw 'That does not look like a Plex local token (too short, or contains whitespace). Nothing was written.'
}

$bytes = [IO.File]::ReadAllBytes($EnvFile)
$hasBom = ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF)
$text = [IO.File]::ReadAllText($EnvFile)
$nl = if ($text.Contains("`r`n")) { "`r`n" } else { "`n" }
$lines = $text -split [regex]::Escape($nl), -1
$found = $false
for ($i = 0; $i -lt $lines.Count; $i++) {
    if ($lines[$i] -match "^\s*$key\s*=") { $lines[$i] = "$key=$value"; $found = $true }
}
if (-not $found) {
    $lines = @($lines | Where-Object { $_ -ne '' }) + @(
        '# Plex server-local admin token (scripts/purge-stale-tv.ps1)',
        "$key=$value",
        ''
    )
}

$enc = New-Object System.Text.UTF8Encoding($hasBom)
$tmp = "$EnvFile.tmp"
[IO.File]::WriteAllText($tmp, ($lines -join $nl), $enc)
Move-Item -LiteralPath $tmp -Destination $EnvFile -Force

Write-Host ("Saved {0} to {1} ({2} characters). Value not shown." -f $key, (Split-Path -Leaf $EnvFile), $value.Length)
