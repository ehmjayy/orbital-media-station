<#
.SYNOPSIS
  Offline tests for scripts/purge-stale-tv.ps1 (fixture mode: no live
  services, no tokens, no deletions).

.DESCRIPTION
  Writes synthetic Plex + Sonarr fixtures into a temp directory, runs the
  purger against them and checks every selection rule plus the
  -Apply / -Only / -MinSeriesKeep behaviour. Exits non-zero if any check
  fails. Safe to run any time: it never touches Plex or Sonarr.

.EXAMPLE
  .\scripts\test-purge-stale-tv.ps1
#>
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$purger = Join-Path $PSScriptRoot 'purge-stale-tv.ps1'
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("purge-stale-tv-" + [Guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $tmp -Force | Out-Null

$now = [DateTimeOffset]::UtcNow
function Ago([int]$Days) { $now.AddDays(-$Days).ToUnixTimeSeconds() }
function Write-Json([string]$Path, $Value) { ConvertTo-Json -InputObject $Value -Depth 10 | Set-Content -LiteralPath $Path -Encoding UTF8 }

function Write-Fixture([string]$Dir, [hashtable]$Options) {
    New-Item -ItemType Directory -Path $Dir -Force | Out-Null
    Write-Json (Join-Path $Dir 'plex.sections.json') @{ MediaContainer = @{ Directory = @(@{ key = '2'; title = 'TV'; type = 'show' }) } }
    $sessions = @{ MediaContainer = @{} }
    if ($Options.Playing) { $sessions = @{ MediaContainer = @{ Metadata = @(@{ grandparentRatingKey = '300'; title = 'Playing Show' }) } } }
    Write-Json (Join-Path $Dir 'plex.sessions.json') $sessions
    $history = @{ MediaContainer = @{} }
    if ($Options.History) { $history = @{ MediaContainer = @{ Metadata = @(@{ title = 'E1'; type = 'episode'; grandparentKey = '/library/metadata/401'; viewedAt = [int](Ago 10) }) } } }
    Write-Json (Join-Path $Dir 'plex.history.json') $history

    $shows = @(
        @{ ratingKey = '101'; title = 'Old Watched'; year = 2019; addedAt = [int](Ago 400); lastViewedAt = [int](Ago 200); viewedLeafCount = 10; leafCount = 10; Guid = @(@{ id = 'tvdb://1001' }) },
        @{ ratingKey = '102'; title = 'Recent Watched'; year = 2020; addedAt = [int](Ago 400); lastViewedAt = [int](Ago 5); viewedLeafCount = 3; leafCount = 10; Guid = @(@{ id = 'tvdb://1002' }) },
        @{ ratingKey = '103'; title = 'Never Started Old'; year = 2018; addedAt = [int](Ago 365); viewedLeafCount = 0; leafCount = 10; Guid = @(@{ id = 'tvdb://1003' }) },
        @{ ratingKey = '104'; title = 'Never Started New'; year = 2024; addedAt = [int](Ago 5); viewedLeafCount = 0; leafCount = 10; Guid = @(@{ id = 'tvdb://1004' }) },
        @{ ratingKey = '105'; title = 'Keep List Show'; year = 2017; addedAt = [int](Ago 500); viewedLeafCount = 0; leafCount = 8; Guid = @(@{ id = 'tvdb://1005' }) },
        @{ ratingKey = '106'; title = 'Airing Show'; year = 2025; addedAt = [int](Ago 300); lastViewedAt = [int](Ago 250); viewedLeafCount = 2; leafCount = 10; Guid = @(@{ id = 'tvdb://1006' }) },
        @{ ratingKey = '107'; title = 'Tagged Keep'; year = 2016; addedAt = [int](Ago 500); viewedLeafCount = 0; leafCount = 8; Guid = @(@{ id = 'tvdb://1007' }) },
        @{ ratingKey = '108'; title = 'Queued Show'; year = 2016; addedAt = [int](Ago 500); viewedLeafCount = 0; leafCount = 8; Guid = @(@{ id = 'tvdb://1008' }) },
        @{ ratingKey = '109'; title = 'Not In Sonarr'; year = 2015; addedAt = [int](Ago 500); viewedLeafCount = 0; leafCount = 8; Guid = @(@{ id = 'tvdb://1009' }) },
        @{ ratingKey = '300'; title = 'Playing Show'; year = 2014; addedAt = [int](Ago 500); viewedLeafCount = 0; leafCount = 8; Guid = @(@{ id = 'tvdb://1010' }) },
        @{ ratingKey = '111'; title = 'History Says Watched'; year = 2014; addedAt = [int](Ago 500); viewedLeafCount = 0; leafCount = 8; Guid = @(@{ id = 'tvdb://1011' }) },
        @{ ratingKey = '112'; title = 'Season Recently Added'; year = 2015; addedAt = [int](Ago 500); viewedLeafCount = 0; leafCount = 8; Guid = @(@{ id = 'tvdb://1012' }) }
    )
    Write-Json (Join-Path $Dir 'plex.shows.2.json') @{ MediaContainer = @{ Metadata = $shows } }

    $old = $now.AddDays(-400).ToString('o')
    $series = @(
        @{ id = 1;  tvdbId = 1001; path = 'X:/tv/Old Watched'; added = $old; monitored = $true; tags = @(); seasons = @(@{ seasonNumber = 1; monitored = $true; statistics = @{ episodeFileCount = 10 } }) },
        @{ id = 2;  tvdbId = 1002; path = 'X:/tv/Recent Watched'; added = $old; monitored = $true; tags = @(); seasons = @(@{ seasonNumber = 1; monitored = $true; statistics = @{ episodeFileCount = 10 } }) },
        @{ id = 3;  tvdbId = 1003; path = 'X:/tv/Never Started Old'; added = $old; monitored = $true; tags = @(); seasons = @(@{ seasonNumber = 1; monitored = $true; statistics = @{ episodeFileCount = 10 } }) },
        @{ id = 4;  tvdbId = 1004; path = 'X:/tv/Never Started New'; added = $old; monitored = $true; tags = @(); seasons = @(@{ seasonNumber = 1; monitored = $true; statistics = @{ episodeFileCount = 10 } }) },
        @{ id = 5;  tvdbId = 1005; path = 'X:/tv/Keep List Show'; added = $old; monitored = $true; tags = @(); seasons = @(@{ seasonNumber = 1; monitored = $true; statistics = @{ episodeFileCount = 8 } }) },
        @{ id = 6;  tvdbId = 1006; path = 'X:/tv/Airing Show'; added = $old; monitored = $true; tags = @(); seasons = @(@{ seasonNumber = 1; monitored = $true; statistics = @{ episodeFileCount = 10 } }, @{ seasonNumber = 2; monitored = $true; statistics = @{ episodeFileCount = 0 } }) },
        @{ id = 7;  tvdbId = 1007; path = 'X:/tv/Tagged Keep'; added = $old; monitored = $true; tags = @(1); seasons = @(@{ seasonNumber = 1; monitored = $true; statistics = @{ episodeFileCount = 8 } }) },
        @{ id = 8;  tvdbId = 1008; path = 'X:/tv/Queued Show'; added = $old; monitored = $true; tags = @(); seasons = @(@{ seasonNumber = 1; monitored = $true; statistics = @{ episodeFileCount = 8 } }) },
        @{ id = 9;  tvdbId = 1009; path = 'X:/tv/Not In Sonarr'; added = $old; monitored = $true; tags = @(); seasons = @(@{ seasonNumber = 1; monitored = $true; statistics = @{ episodeFileCount = 8 } }) },
        @{ id = 10; tvdbId = 1010; path = 'X:/tv/Playing Show'; added = $old; monitored = $true; tags = @(); seasons = @(@{ seasonNumber = 1; monitored = $true; statistics = @{ episodeFileCount = 8 } }) },
        @{ id = 11; tvdbId = 1011; path = 'X:/tv/History Says Watched'; added = $old; monitored = $true; tags = @(); seasons = @(@{ seasonNumber = 1; monitored = $true; statistics = @{ episodeFileCount = 8 } }) },
        @{ id = 12; tvdbId = 1012; path = 'X:/tv/Season Recently Added'; added = $old; monitored = $true; tags = @(); seasons = @(@{ seasonNumber = 1; monitored = $true; statistics = @{ episodeFileCount = 8 } }, @{ seasonNumber = 2; monitored = $true; added = $now.AddDays(-3).ToString('o'); statistics = @{ episodeFileCount = 8 } }) }
    )
    # "Not In Sonarr" is deliberately left out of Sonarr: only 11 series are managed.
    $managed = @($series | Where-Object { $_.path -ne 'X:/tv/Not In Sonarr' })
    Write-Json (Join-Path $Dir 'sonarr.series.json') $managed
    Write-Json (Join-Path $Dir 'sonarr.tags.json') @(@{ id = 1; label = 'tv-purge-keep' })
    Write-Json (Join-Path $Dir 'sonarr.queue.json') @{ records = @(@{ id = 1; seriesId = 8 }) }
    "Keep List Show`n# comment`n" | Set-Content (Join-Path $Dir 'keep.txt') -Encoding UTF8
}

function Invoke-Purger([string]$Fixture, [string[]]$Extra) {
    $a = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $purger, '-MockDir', $Fixture, '-KeepListFile', (Join-Path $Fixture 'keep.txt')) + $Extra
    $out = & powershell @a 2>&1
    if ($LASTEXITCODE -ne 0) { throw "purger exited $LASTEXITCODE`n$($out -join "`n")" }
    return ($out -join "`n")
}
function Get-Result([string]$Text) {
    $line = @($Text -split "`n" | Where-Object { $_.Trim().StartsWith('{') } | Select-Object -Last 1)
    if ($line.Count -eq 0) { throw "no JSON line in output:`n$Text" }
    return ($line[0] | ConvertFrom-Json)
}
function Keeps($Result) {
    $h = @{}
    foreach ($k in @($Result.keep)) { $h["$($k.title)"] = "$($k.reason)" }
    return $h
}
function Titles($Result) { return @($Result.purge | ForEach-Object { "$($_.title)" }) }

$failures = 0
function Check([string]$Name, [bool]$Condition, [string]$Detail) {
    if ($Condition) { Write-Host ("  ok   {0}" -f $Name) }
    else { Write-Host ("  FAIL {0} {1}" -f $Name, $Detail); $script:failures++ }
}

try {
    # --- 1: full fixture (history available, one show playing) ---------------
    $fixture = Join-Path $tmp 'full'
    Write-Fixture $fixture @{ Playing = $true; History = $true }
    Write-Host 'Fixture 1: full (history available, one show playing)'
    $j = Get-Result (Invoke-Purger $fixture @('-Json'))
    $purge = Titles $j
    $keep = Keeps $j
    Check 'total 12 shows' ($j.total -eq 12) "got $($j.total)"
    Check 'PURGE is exactly the 3 stale shows' (($purge -join '|') -eq 'History Says Watched|Never Started Old|Old Watched') "got $($purge -join ', ')"
    Check 'recent watch kept' ($keep['Recent Watched'] -like 'watched*after cutoff*') "$($keep['Recent Watched'])"
    Check 'never-started new show kept by grace' ($keep['Never Started New'] -like 'added*grace*') "$($keep['Never Started New'])"
    Check 'keep list kept' ($keep['Keep List Show'] -eq 'keep list') "$($keep['Keep List Show'])"
    Check 'airing (monitored empty season) kept' ($keep['Airing Show'] -like '*not yet downloaded*') "$($keep['Airing Show'])"
    Check 'Sonarr keep tag kept' ($keep['Tagged Keep'] -like 'Sonarr tag*') "$($keep['Tagged Keep'])"
    Check 'queued show kept' ($keep['Queued Show'] -eq 'download in Sonarr queue') "$($keep['Queued Show'])"
    Check 'unknown-to-Sonarr kept' ($keep['Not In Sonarr'] -like 'not in Sonarr*') "$($keep['Not In Sonarr'])"
    Check 'playing now kept' ($keep['Playing Show'] -eq 'playing now') "$($keep['Playing Show'])"
    Check 'never-started old is classified never watched' ("$(@($j.purge | Where-Object { $_.title -eq 'Never Started Old' })[0].kind)" -eq 'never watched') ''
    $ow = @($j.purge | Where-Object { $_.title -eq 'Old Watched' })[0]
    Check 'Old Watched classified fully watched' ("$($ow.kind)" -like 'fully watched*') "$($ow.kind)"
    Check 'Old Watched shows last viewed date' ("$($ow.lastViewed)" -ne '-') ''
    Check 'dry run deletes nothing' (-not (Test-Path (Join-Path $fixture 'sonarr.deleted.log'))) ''

    # --- 2: -Apply -Only on one of the targets --------------------------------
    Write-Host 'Fixture 2: -Apply -Only "Old Watched"'
    $null = & powershell -NoProfile -ExecutionPolicy Bypass -File $purger -MockDir $fixture -KeepListFile (Join-Path $fixture 'keep.txt') -Apply -Only 'Old Watched'
    if ($LASTEXITCODE -ne 0) { throw "apply run exited $LASTEXITCODE" }
    $log = @(Get-Content (Join-Path $fixture 'sonarr.deleted.log') -Encoding UTF8)
    Check 'one delete recorded' ($log.Count -eq 1) "got $($log.Count): $($log -join ' / ')"
    Check 'via Sonarr DELETE with deleteFiles=true' ($log[0] -match '^DELETE /api/v3/series/1\?deleteFiles=true') "$($log[0])"
    Check 'only the named title was deleted' (@($log | Where-Object { $_ -match 'Never Started Old|History Says Watched' }).Count -eq 0) ($log -join ' / ')

    # --- 2b: -Apply with no -Only removes all PURGE targets in the fixture ----
    Write-Host 'Fixture 2b: -Apply (all targets)'
    Remove-Item (Join-Path $fixture 'sonarr.deleted.log') -ErrorAction SilentlyContinue
    $null = & powershell -NoProfile -ExecutionPolicy Bypass -File $purger -MockDir $fixture -KeepListFile (Join-Path $fixture 'keep.txt') -Apply
    if ($LASTEXITCODE -ne 0) { throw "apply-all run exited $LASTEXITCODE" }
    $log = @(Get-Content (Join-Path $fixture 'sonarr.deleted.log') -Encoding UTF8)
    Check 'three targets deleted' ($log.Count -eq 3) "got $($log.Count): $($log -join ' / ')"
    Check 'never deletes a KEEP show' (-not (($log -join ' ') -match 'Recent Watched|Keep List|Airing|Playing|Never Started New|Queued|Tagged|Not In Sonarr')) ($log -join ' / ')

    # --- 3: history endpoint unavailable (older Plex build) -------------------
    Write-Host 'Fixture 3: no history endpoint'
    $fixture3 = Join-Path $tmp 'nohist'
    Write-Fixture $fixture3 @{ Playing = $false; History = $false }
    $j = Get-Result (Invoke-Purger $fixture3 @('-Json'))
    $purge = Titles $j
    $keep = Keeps $j
    Check 'history-only show now purged' ($purge -contains 'History Says Watched') "purge: $($purge -join ', ')"
    Check 'still keeps grace / list / airing / tag / queue / playing / unknown (8)' ($keep.Count -eq 8) "keep count $($keep.Count)"
    Check 'total still 12' ($j.total -eq 12) "$($j.total)"

    # --- 4: -MinSeriesKeep 2 on the history fixture keeps the 2 newest watchers -
    Write-Host 'Fixture 4: -MinSeriesKeep 2 (history fixture, nothing playing)'
    Write-Fixture (Join-Path $tmp 'minkeep') @{ Playing = $false; History = $true }
    $fixture4 = Join-Path $tmp 'minkeep'
    $j = Get-Result (Invoke-Purger $fixture4 @('-Json', '-MinSeriesKeep', '2'))
    $keep = Keeps $j
    $purge = Titles $j
    Check 'min keep keeps one watched + one never-watched show' (($keep['Old Watched'] -like '*most recently watched*') -and ($keep['Playing Show'] -like '*most recently watched*') -and -not ($purge -contains 'Old Watched')) "old=$($keep['Old Watched']) playing=$($keep['Playing Show']) purge=$($purge -join ', ')"
    Check 'purge shrinks to the remaining never-watched + history show' (((@($purge | Sort-Object) -join '|') -eq 'History Says Watched|Never Started Old')) "got $($purge -join ', ')"
    Write-Host 'Fixture 5: text report'
    $text = Invoke-Purger $fixture3 @()
    Check 'text report names PURGE and KEEP sections' (($text -match 'PURGE \(') -and ($text -match 'KEEP \(')) ''
    Check 'text report says dry run' ($text -match 'Dry run - nothing was changed') ''
    Check 'no delete log exists for this fixture' (-not (Test-Path (Join-Path $fixture3 'sonarr.deleted.log'))) ''
}
finally {
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
if ($failures -gt 0) { Write-Host ("{0} check(s) FAILED" -f $failures); exit 1 }
Write-Host 'All purge-stale-tv fixture checks passed.'
