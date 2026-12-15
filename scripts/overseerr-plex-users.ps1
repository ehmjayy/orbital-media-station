<#
.SYNOPSIS
  Report (and optionally disable) Overseerr users who are no longer shared on Plex.

.DESCRIPTION
  Dry-run by default: prints a table of Overseerr users, whether Plex still
  shares the server with them, and what WOULD happen. With -Apply it does
  exactly what Overseerr's own "disable" button does: username -> "-" and the
  email is cleared. Users are never deleted (requests/quotas are kept).

  Never touched, whatever the comparison says:
    * the user summoned with -AdminUser (default 1)
    * any user carrying the ADMIN or MANAGE_USERS permission flag
    * users already disabled

  Safety checks before any write:
    * Plex must report at least one shared user, otherwise the run aborts
      (a broken Plex token must not look like "everyone was removed").

  Plex token
  ----------
  Plex only answers the share list for the *server owner's* account token.
  Put it in .env.secrets with scripts/set-plex-admin-token.ps1 (hidden input),
  or export PLEX_ADMIN_TOKEN. It is used in memory and never printed.

.EXAMPLE
  .\scripts\overseerr-plex-users.ps1 -PlexUrl http://localhost:32400            # report only
  .\scripts\overseerr-plex-users.ps1 -PlexUrl http://localhost:32400 -Apply     # disable removed users

.NOTES
  `/api/servers/<machineIdentifier>/shared_servers` is the endpoint; the share
  list is what *this* server is shared with. Users who never accepted the Plex
  invite are not in it, so they are not compared.
#>
[CmdletBinding()]
param(
    [string]$Url = 'http://localhost:5055',
    [string]$SettingsFile,
    [string]$EnvFile,
    [int]$AdminUser = 1,
    [string]$PlexUrl,
    [switch]$Apply
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
if (-not $SettingsFile) { $SettingsFile = Join-Path $repoRoot 'config/overseerr/settings.json' }
if (-not $EnvFile) { $EnvFile = Join-Path $repoRoot '.env.secrets' }
if (-not (Test-Path -LiteralPath $SettingsFile)) { throw "Missing $SettingsFile" }

$apiKey = ([regex]::Match((Get-Content -LiteralPath $SettingsFile -Raw), '"apiKey"\s*:\s*"([^"]+)"')).Groups[1].Value
if (-not $apiKey) { throw 'Could not find main.apiKey in Overseerr settings.json' }
$h = @{ 'X-Api-Key' = $apiKey; 'Accept' = 'application/json' }

# --- Plex server + owner token ----------------------------------------------
$plex = Invoke-RestMethod -Uri "$Url/api/v1/settings/plex" -Headers $h
# `ip` is a container name ("plex"), only resolvable from inside the `proxy`
# network; on the Windows host pass -PlexUrl http://localhost:32400.
$plexBase = if ($PlexUrl) { $PlexUrl.TrimEnd('/') } else { "http://$($plex.ip):$($plex.port)" }
$machineId = $plex.machineId
Write-Host ("Plex origin: {0} (machineIdentifier {1})" -f $plexBase, $machineId)

$ownerToken = $env:PLEX_ADMIN_TOKEN
if (-not $ownerToken -and (Test-Path -LiteralPath $EnvFile)) {
    $m = [regex]::Match((Get-Content -LiteralPath $EnvFile -Raw), '(?m)^\s*PLEX_ADMIN_TOKEN\s*=\s*(\S+)')
    if ($m.Success) { $ownerToken = $m.Groups[1].Value }
}
if (-not $ownerToken) {
    throw 'No Plex owner token. Run scripts\set-plex-admin-token.ps1 first (see docs/Maintenance.md -> Adding and removing users).'
}

# --- Plex shared users -------------------------------------------------------
# Match on plex.tv account id (stable across the numeric `id` used by
# /api/servers/<id>/users, which is per-server).
$plexHeaders = @{ 'X-Plex-Token' = $ownerToken; 'Accept' = 'application/json' }
$shared = Invoke-RestMethod -Uri "$plexBase/api/servers/$machineId/shared_servers" -Headers $plexHeaders
$sharedIds = @($shared.MediaContainer.SharedServer | ForEach-Object { "$($_.userID)" })
if ($sharedIds.Count -eq 0) { throw 'Plex reported no shared users; refusing to treat that as "everyone was removed".' }
Write-Host ("Plex: {0} shared user(s) on {1}" -f $sharedIds.Count, $machineId)

# --- Overseerr users ---------------------------------------------------------
$users = @()
$skip = 0
while ($true) {
    $page = Invoke-RestMethod -Uri "$Url/api/v1/user?take=100&skip=$skip" -Headers $h
    $users += $page.results
    $skip += 100
    if ($skip -ge $page.pageInfo.results) { break }
}

$ADMIN        = 2   # Overseerr permission flags (v1.34)
$MANAGE_USERS = 8
$rows = foreach ($u in $users) {
    $isAdmin = ($u.id -eq $AdminUser) -or (($u.permissions -band ($ADMIN + $MANAGE_USERS)) -ne 0)
    $inPlex  = $sharedIds -contains "$($u.plexId)"
    $state   = if ($isAdmin) { 'keep (admin)' }
               elseif ($inPlex) { 'keep' }
               elseif ("$($u.username)" -eq '-' -and -not $u.email) { 'already disabled' }
               else { 'REMOVED' }
    [pscustomobject]@{
        id     = $u.id
        plexId = $u.plexId
        user   = $u.displayName
        perms  = $u.permissions
        inPlex = $inPlex
        action = $state
    }
}

$rows | Format-Table -AutoSize | Out-String -Width 200 | Write-Host

$removed = @($rows | Where-Object { $_.action -eq 'REMOVED' })
if (-not $removed) { Write-Host 'Nothing to do.'; return }

if (-not $Apply) {
    Write-Host ("Dry run: {0} user(s) would be disabled. Re-run with -Apply to disable them." -f $removed.Count)
    return
}

foreach ($r in $removed) {
    Invoke-RestMethod -Method Put -Uri "$Url/api/v1/user/$($r.id)" -Headers $h -ContentType 'application/json' `
        -Body (@{ username = '-'; email = '' } | ConvertTo-Json) | Out-Null
    # One line per removal; the run is the log (pipe to a file when scheduling).
    Write-Host ("{0}  disabled Overseerr user id={1} plexId={2} ({3}) - no longer shared on Plex" -f (Get-Date -Format s), $r.id, $r.plexId, $r.user)
}
