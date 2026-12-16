<#
.SYNOPSIS
  Report (and optionally remove) TV series nobody has watched in N months.

.DESCRIPTION
  Deterministic, engine-neutral TV purger (option B in
  docs/Storage-Management.md). Self-contained: no new container, no new .env
  key, no compose change. If Maintainerr (option A) is chosen later this
  script is simply retired or kept as a one-off dry-run checker.

  Dry-run by default: talks only to the Plex and Sonarr APIs, prints a
  decision table for every show in the Plex TV library and changes nothing
  unless -Apply is passed. No schedule is registered by this script.

  "Unwatched" is decided once per SERIES:
    * no Plex watch record for any user within -Months (default 3), and
    * the series is never started, fully watched long ago, or partially
      watched with its last play before the cut-off.
    The signal is Plex's own per-series `lastViewedAt` (latest play across
    ALL Plex accounts) and `viewedLeafCount`, plus the server watch history
    (`/status/sessions/history/all`) when Plex returns it. Overseerr requests
    are not watch data and are not used. -Months accepts fractions (e.g.
    0.01) for a quick live smoke run.

  A series is always KEPT when:
    * it is on the keep list (default: purge-stale-tv.keep next to this
      script, one title per line, # comments) or has the Sonarr tag
      `tv-purge-keep`
    * something in it is playing right now (Plex /status/sessions)
    * it, or any season, was added within -GraceDays (default 30)
    * Sonarr monitors a season that has no files yet (airing / not yet
      downloaded), or has it in the download queue
    * -MinSeriesKeep N keeps the N most recently watched PURGE candidates
    * Sonarr does not know the series (deleted by hand - not our call)

  With -Apply every PURGE series is removed through Sonarr's own
  DELETE /api/v3/series/{id}?deleteFiles=true - Sonarr cleans its database
  and removes the files; this script never deletes files or paths itself.
  Removing the series from Sonarr means Overseerr can request it again and
  Sonarr re-adds and downloads it. Every applied decision is appended to
  scripts/logs/purge-stale-tv.log.

  No media path is hardcoded: library paths come from the Sonarr/Plex APIs,
  so this keeps working when MEDIA_ROOT moves to D:/media or Gargantua.

  Tokens (read from .env.secrets, never printed):
    PLEX_LOCAL_TOKEN  server-local admin token (scripts/set-plex-local-token.ps1)
    SONARR_API_KEY    already present

  Fixture mode (offline tests, no live services, no tokens):
    -MockDir <dir>  reads plex.sections.json, plex.sessions.json,
                    plex.history.json, plex.shows.<sectionKey>.json,
                    sonarr.series.json, sonarr.tags.json, sonarr.queue.json.
                    With -Apply the delete calls are recorded in
                    sonarr.deleted.log instead of touching anything.

.EXAMPLE
  .\scripts\purge-stale-tv.ps1                       # dry run, prints the report
  .\scripts\purge-stale-tv.ps1 -Json                 # dry run, JSON on the last line (for a scheduler)
  .\scripts\purge-stale-tv.ps1 -Months 3 -GraceDays 30
  .\scripts\purge-stale-tv.ps1 -Apply                # remove every PURGE series via Sonarr
  .\scripts\purge-stale-tv.ps1 -Apply -Only 'Show A','Show B'   # remove only these PURGE series
#>
[CmdletBinding()]
param(
    [double]$Months = 3,
    [int]$GraceDays = 30,
    [int]$MinSeriesKeep = 0,
    [string]$PlexUrl = 'http://127.0.0.1:32400',
    [string]$SonarrUrl = 'http://127.0.0.1:8989',
    [string]$EnvFile,
    [string]$KeepListFile,
    [string]$LogFile,
    [string]$SonarrKeepTag = 'tv-purge-keep',
    [string[]]$Only,
    [string]$MockDir,
    [switch]$Apply,
    [switch]$Json
)

$ErrorActionPreference = 'Stop'
$scriptDir = $PSScriptRoot
if (-not $EnvFile) { $EnvFile = Join-Path (Split-Path -Parent $scriptDir) '.env.secrets' }
if (-not $KeepListFile) { $KeepListFile = Join-Path $scriptDir 'purge-stale-tv.keep' }
if (-not $LogFile) { $LogFile = Join-Path $scriptDir 'logs/purge-stale-tv.log' }
if ($Months -le 0) { throw '-Months must be greater than 0.' }
if ($GraceDays -lt 0) { throw '-GraceDays cannot be negative.' }
if ($MinSeriesKeep -lt 0) { throw '-MinSeriesKeep cannot be negative.' }

# --- helpers ----------------------------------------------------------------
function Read-EnvValue([string]$Path, [string]$Name) {
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    $m = [regex]::Match((Get-Content -LiteralPath $Path -Raw), "(?m)^\s*$Name\s*=\s*(.*?)\s*$")
    if ($m.Success) { return $m.Groups[1].Value }
    return $null
}
function Get-Prop($Object, [string]$Name) {
    if ($null -eq $Object) { return $null }
    $p = $Object.PSObject.Properties[$Name]
    if ($p) { return $p.Value }
    return $null
}
function Get-PropArray($Object, [string]$Name) {
    $v = Get-Prop $Object $Name
    if ($null -eq $v) { return @() }
    return @($v)
}
function Format-Date($Unix) {
    if ($null -eq $Unix -or "$Unix" -eq '' -or [long]$Unix -le 0) { return '-' }
    return [DateTimeOffset]::FromUnixTimeSeconds([long]$Unix).ToLocalTime().ToString('yyyy-MM-dd')
}
function ConvertTo-Unix($Value) {
    if ($null -eq $Value -or "$Value" -eq '') { return [long]0 }
    try { return [DateTimeOffset]::Parse("$Value").ToUnixTimeSeconds() } catch { return [long]0 }
}
function Read-JsonFile([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    $j = Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json
    return $j
}

# --- data source: a test fixture, or the live Plex + Sonarr APIs ------------
$mock = $null
if ($MockDir) {
    if (-not (Test-Path -LiteralPath $MockDir)) { throw "Mock directory not found: $MockDir" }
    $mock = (Resolve-Path -LiteralPath $MockDir).Path
} else {
    $plexToken = $env:PLEX_LOCAL_TOKEN
    if (-not $plexToken) { $plexToken = Read-EnvValue $EnvFile 'PLEX_LOCAL_TOKEN' }
    if (-not $plexToken) { throw 'No PLEX_LOCAL_TOKEN. Run scripts\set-plex-local-token.ps1 once, or export PLEX_LOCAL_TOKEN.' }
    $sonarrKey = $env:SONARR_API_KEY
    if (-not $sonarrKey) { $sonarrKey = Read-EnvValue $EnvFile 'SONARR_API_KEY' }
    if (-not $sonarrKey) { throw 'No SONARR_API_KEY in .env.secrets (needed to look up and remove series).' }
    $plexH = @{ 'X-Plex-Token' = $plexToken; 'Accept' = 'application/json' }
    $sonarrH = @{ 'X-Api-Key' = $sonarrKey; 'Accept' = 'application/json' }
}

function Invoke-Json([string]$Uri, [hashtable]$Headers, [string]$Method = 'GET') {
    try {
        return Invoke-RestMethod -Uri $Uri -Headers $Headers -Method $Method -TimeoutSec 60
    } catch {
        $code = $null
        if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode }
        $safe = $Uri -replace '([?&]X-Plex-Token=)[^&]*', '$1***'
        throw ("{0} {1} failed (HTTP {2}): {3}" -f $Method, $safe, $code, $_.Exception.Message)
    }
}

# --- keep list --------------------------------------------------------------
$keepNames = @()
if (Test-Path -LiteralPath $KeepListFile) {
    $keepNames = @(Get-Content -LiteralPath $KeepListFile -Encoding UTF8 |
        ForEach-Object { ($_ -replace '#.*$', '').Trim() } |
        Where-Object { $_ -ne '' })
}

$now = [DateTimeOffset]::UtcNow
$cutoff = $now.AddDays(-($Months * 30.436875))
$cutoffUnix = [long]$cutoff.ToUnixTimeSeconds()
$graceUnix = [long]$now.AddDays(-$GraceDays).ToUnixTimeSeconds()

# --- Plex: TV libraries, shows, sessions, history ----------------------------
$historyDoc = $null
if ($mock) {
    $sectionDoc = Read-JsonFile (Join-Path $mock 'plex.sections.json')
    $sessionDoc = Read-JsonFile (Join-Path $mock 'plex.sessions.json')
    $historyDoc = Read-JsonFile (Join-Path $mock 'plex.history.json')
} else {
    $sectionDoc = Invoke-Json "$PlexUrl/library/sections" $plexH
    $sessionDoc = Invoke-Json "$PlexUrl/status/sessions" $plexH
    try { $historyDoc = Invoke-Json "$PlexUrl/status/sessions/history/all?sort=viewedAt:desc" $plexH } catch { $historyDoc = $null }
}
$sections = @(Get-PropArray (Get-Prop $sectionDoc 'MediaContainer') 'Directory' | Where-Object { (Get-Prop $_ 'type') -eq 'show' })
if ($sections.Count -eq 0) { throw 'Plex reported no TV libraries; refusing to look at an empty library.' }
$sessions = @(Get-PropArray (Get-Prop $sessionDoc 'MediaContainer') 'Metadata')

$playingKeys = New-Object 'System.Collections.Generic.HashSet[string]'
foreach ($s in $sessions) {
    foreach ($n in 'ratingKey', 'parentRatingKey', 'grandparentRatingKey') {
        $v = Get-Prop $s $n
        if ($v) { [void]$playingKeys.Add("$v") }
    }
}

$historyOk = ($null -ne $historyDoc)
$historyByShow = @{}
if ($historyOk) {
    $histMc = Get-Prop $historyDoc 'MediaContainer'
    $entries = @(Get-PropArray $histMc 'Metadata') + @(Get-PropArray $histMc 'History')
    foreach ($e in $entries) {
        $showKey = Get-Prop $e 'grandparentKey'
        if (-not $showKey) { continue }
        $rk = "$showKey" -replace '^/library/metadata/', ''
        $v = [long](Get-Prop $e 'viewedAt')
        if (-not $historyByShow.ContainsKey($rk) -or $historyByShow[$rk] -lt $v) { $historyByShow[$rk] = $v }
        # history rows for a whole show have no grandparentKey: fall back to ratingKey of type show
        $t = "$(Get-Prop $e 'type')"
        if ($t -eq 'show') {
            $rk2 = "$(Get-Prop $e 'ratingKey')"
            if ($rk2) {
                $v2 = [long](Get-Prop $e 'viewedAt')
                if (-not $historyByShow.ContainsKey($rk2) -or $historyByShow[$rk2] -lt $v2) { $historyByShow[$rk2] = $v2 }
            }
        }
    }
}

# --- Sonarr -----------------------------------------------------------------
if ($mock) {
    $series = @(Read-JsonFile (Join-Path $mock 'sonarr.series.json'))
    $tags = @(Read-JsonFile (Join-Path $mock 'sonarr.tags.json'))
    $queue = Read-JsonFile (Join-Path $mock 'sonarr.queue.json')
} else {
    $series = @(Invoke-Json "$SonarrUrl/api/v3/series" $sonarrH)
    $tags = @(Invoke-Json "$SonarrUrl/api/v3/tag" $sonarrH)
    $queue = Invoke-Json "$SonarrUrl/api/v3/queue?pageSize=1000" $sonarrH
}
$byTvdb = @{}
foreach ($s in $series) {
    $tvdb = [string](Get-Prop $s 'tvdbId')
    if ($tvdb -and $tvdb -ne '0') { $byTvdb[$tvdb] = $s }
}
$keepTagIds = @($tags | Where-Object { $_.label -eq $SonarrKeepTag } | ForEach-Object { [int]$_.id })
$queueIds = @{}
foreach ($q in @(Get-PropArray $queue 'records')) {
    $sid = Get-Prop $q 'seriesId'
    if ($sid) { $queueIds[[int]$sid] = $true }
}

# --- evaluate every show ----------------------------------------------------
$rows = New-Object 'System.Collections.Generic.List[object]'
foreach ($section in $sections) {
    $key = "$(Get-Prop $section 'key')"
    $sectionTitle = "$(Get-Prop $section 'title')"
    if ($mock) { $showDoc = Read-JsonFile (Join-Path $mock "plex.shows.$key.json") }
    else { $showDoc = Invoke-Json "$PlexUrl/library/sections/$key/all" $plexH }
    $shows = @(Get-PropArray (Get-Prop $showDoc 'MediaContainer') 'Metadata')

    foreach ($show in $shows) {
        $ratingKey = "$(Get-Prop $show 'ratingKey')"
        $title = "$(Get-Prop $show 'title')"
        $year = Get-Prop $show 'year'
        $addedAt = [long](Get-Prop $show 'addedAt')
        $lastViewedPlex = Get-Prop $show 'lastViewedAt'
        $viewedLeaves = [int](Get-Prop $show 'viewedLeafCount')
        $leafCount = [int](Get-Prop $show 'leafCount')
        $tvdb = $null
        foreach ($g in @(Get-PropArray $show 'Guid')) {
            if ("$($g.id)" -match '^tvdb://(\d+)$') { $tvdb = $Matches[1] }
        }
        $lastViewed = [long]0
        if ($null -ne $lastViewedPlex -and "$lastViewedPlex" -ne '') { $lastViewed = [long]$lastViewedPlex }
        if ($historyByShow.ContainsKey($ratingKey) -and $historyByShow[$ratingKey] -gt $lastViewed) { $lastViewed = $historyByShow[$ratingKey] }

        $reasons = New-Object 'System.Collections.Generic.List[string]'
        $decision = 'PURGE'
        $newestAdded = $addedAt
        $sonarr = $null
        if ($tvdb -and $byTvdb.ContainsKey($tvdb)) { $sonarr = $byTvdb[$tvdb] }
        $airing = $false
        if ($sonarr) {
            foreach ($sn in @(Get-PropArray $sonarr 'seasons')) {
                $t = ConvertTo-Unix $sn.added
                if ($t -gt $newestAdded) { $newestAdded = $t }
                if ($sn.monitored -and [int]$sn.seasonNumber -ge 0 -and [int](Get-Prop $sn.statistics 'episodeFileCount') -eq 0) { $airing = $true }
            }
            $t = ConvertTo-Unix $sonarr.added
            if ($t -gt $newestAdded) { $newestAdded = $t }
        }

        if (-not $sonarr) { $decision = 'KEEP'; $reasons.Add('not in Sonarr (not managed here)') }
        if ($decision -eq 'PURGE' -and $playingKeys.Contains($ratingKey)) { $decision = 'KEEP'; $reasons.Add('playing now') }
        if ($decision -eq 'PURGE' -and $keepNames -contains $title) { $decision = 'KEEP'; $reasons.Add('keep list') }
        if ($decision -eq 'PURGE' -and $sonarr) {
            $st = @(Get-PropArray $sonarr 'tags')
            if (@($st | Where-Object { $keepTagIds -contains [int]$_ }).Count -gt 0) { $decision = 'KEEP'; $reasons.Add("Sonarr tag $SonarrKeepTag") }
        }
        if ($decision -eq 'PURGE' -and $newestAdded -gt $graceUnix) { $decision = 'KEEP'; $reasons.Add("added $(Format-Date $newestAdded) (within ${GraceDays}d grace)") }
        if ($decision -eq 'PURGE' -and $sonarr -and $queueIds.ContainsKey([int]$sonarr.id)) { $decision = 'KEEP'; $reasons.Add('download in Sonarr queue') }
        if ($decision -eq 'PURGE' -and $airing) { $decision = 'KEEP'; $reasons.Add('Sonarr monitors a season not yet downloaded / airing') }
        if ($decision -eq 'PURGE' -and $lastViewed -gt $cutoffUnix) { $decision = 'KEEP'; $reasons.Add("watched $(Format-Date $lastViewed) (after cutoff)") }
        # without lastViewedAt and without history there is no watch date at all: never delete on a guess
        if ($decision -eq 'PURGE' -and $lastViewed -eq 0 -and -not $historyOk) {
            if ($leafCount -gt 0 -and $viewedLeaves -ge $leafCount) { $decision = 'KEEP'; $reasons.Add('marked watched (no watch timestamps available)') }
            elseif ($viewedLeaves -gt 0) { $decision = 'KEEP'; $reasons.Add('partially watched (no watch timestamps available)') }
        }

        $kind = 'never watched'
        if ($lastViewed -gt 0) {
            if ($leafCount -gt 0 -and $viewedLeaves -ge $leafCount) { $kind = 'fully watched, last ' + (Format-Date $lastViewed) }
            else { $kind = 'partially watched, last ' + (Format-Date $lastViewed) }
        }
        $rows.Add([pscustomobject]@{
            decision   = $decision
            title      = $title
            year       = $year
            library    = $sectionTitle
            ratingKey  = $ratingKey
            tvdbId     = $tvdb
            sonarrId   = if ($sonarr) { [int]$sonarr.id } else { $null }
            sonarrPath = if ($sonarr) { "$($sonarr.path)" } else { $null }
            added      = Format-Date $newestAdded
            lastViewed = Format-Date $lastViewed
            kind       = $kind
            episodes   = "$viewedLeaves/$leafCount"
            reason     = if ($reasons.Count) { $reasons -join '; ' } else { $kind }
        })
    }
}

# --- optional: keep the N most recently watched purge candidates ------------
if ($MinSeriesKeep -gt 0) {
    # Plex's lastViewedAt is seconds; the yyyy-MM-dd string shown in the report would sort by day only.
    $ordered = New-Object 'System.Collections.Generic.List[object]'
    foreach ($r in ($rows | Where-Object { $_.decision -eq 'PURGE' })) {
        # "2026-12-11" for a watched show, "0000-00-00" for never watched, then title
        $rk = [string]$r.lastViewed
        if ($rk -eq '-') { $rk = '0000-00-00' }
        $r | Add-Member -NotePropertyName sortKey -NotePropertyValue ($rk + '|' + [string]$r.title) -Force
        [void]$ordered.Add($r)
    }
    $keptWatched = @($ordered | Sort-Object -Property @{ Expression = { $_.sortKey }; Descending = $true } | Select-Object -First $MinSeriesKeep)
    foreach ($r in $keptWatched) { $r.decision = 'KEEP'; $r.reason = "within the $MinSeriesKeep most recently watched - $($r.kind)" }
    foreach ($r in $ordered) { $r.PSObject.Properties.Remove('sortKey') }
}

# --- apply ------------------------------------------------------------------
$applyErrors = 0
$targets = @($rows | Where-Object { $_.decision -eq 'PURGE' })
if ($Only) { $targets = @($targets | Where-Object { $Only -contains $_.title }) }
if ($Apply) {
    foreach ($t in $targets) {
        $t | Add-Member -NotePropertyName applied -NotePropertyValue $false -Force
        try {
            if ($mock) {
                Add-Content -LiteralPath (Join-Path $mock 'sonarr.deleted.log') -Value ("DELETE /api/v3/series/{0}?deleteFiles=true  [{1}]" -f $t.sonarrId, $t.title) -Encoding UTF8
            } else {
                Invoke-Json "$SonarrUrl/api/v3/series/$($t.sonarrId)?deleteFiles=true" $sonarrH 'DELETE' | Out-Null
            }
            $t.applied = $true
        } catch {
            $applyErrors++
            $t | Add-Member -NotePropertyName error -NotePropertyValue $_.Exception.Message -Force
        }
    }
}

# --- log (-Apply only) ------------------------------------------------------
if ($Apply -and $targets.Count -and -not $mock) {
    try {
        $logDir = Split-Path -Parent $LogFile
        if ($logDir -and -not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
        foreach ($t in $targets) {
            $state = 'FAILED ' + $t.error
            if ($t.applied) { $state = 'removed' }
            $line = "{0}  {1}  {2} ({3})  lastViewed={4}  sonarrId={5}  path={6}  [{7}]" -f $now.ToLocalTime().ToString('yyyy-MM-dd HH:mm:ss'), $state, $t.title, $t.year, $t.lastViewed, $t.sonarrId, $t.sonarrPath, $t.kind
            Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8
        }
    } catch {
        Write-Warning "Could not write $LogFile : $($_.Exception.Message)"
    }
}

# --- report -----------------------------------------------------------------
$purge = @($rows | Where-Object { $_.decision -eq 'PURGE' } | Sort-Object title)
$keep = @($rows | Where-Object { $_.decision -eq 'KEEP' } | Sort-Object title)

if (-not $Json) {
    $mode = 'DRY RUN'
    if ($Apply) { $mode = 'APPLY' }
    Write-Host ("TV auto-purge {0} | cutoff {1} | grace {2}d | {3} show(s) in {4} TV library(ies)" -f $mode, $cutoff.ToLocalTime().ToString('yyyy-MM-dd'), $GraceDays, $rows.Count, $sections.Count)
    if ($rows.Count -eq 0) { Write-Host 'No shows in the Plex TV library - nothing to do.' }
    if ($purge.Count) {
        Write-Host ''
        Write-Host ("PURGE ({0}):" -f $purge.Count)
        $purge | Format-Table title, year, added, lastViewed, kind, sonarrPath -AutoSize | Out-String -Width 200 | Write-Host
    } else { Write-Host 'PURGE: none' }
    if ($keep.Count) {
        Write-Host ''
        Write-Host ("KEEP ({0}):" -f $keep.Count)
        $keep | Format-Table title, year, lastViewed, episodes, reason -AutoSize | Out-String -Width 200 | Write-Host
    }
    if ($Apply) {
        Write-Host ("Removed via Sonarr: {0}; failed: {1}" -f @($targets | Where-Object { $_.applied }).Count, $applyErrors)
    } elseif ($purge.Count) {
        Write-Host 'Dry run - nothing was changed. Re-run with -Apply (optionally with -Only "Title A","Title B") to remove the PURGE list via Sonarr.'
    }
}

if ($Json) {
    $outMode = 'dry-run'
    if ($Apply) { $outMode = 'apply' }
    [pscustomobject]@{
        evaluatedAt = $now.ToLocalTime().ToString('o')
        mode        = $outMode
        cutoff      = $cutoff.ToLocalTime().ToString('yyyy-MM-dd')
        graceDays   = $GraceDays
        months      = $Months
        total       = $rows.Count
        purge       = $purge
        keep        = $keep
        errors      = $applyErrors
    } | ConvertTo-Json -Depth 6 -Compress
}
if ($Apply -and $applyErrors -gt 0) { exit 1 }
