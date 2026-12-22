#Requires -Version 5.1
<#
.SYNOPSIS
  Emit Windows host RAM metrics (including rolling 1m/5m/15m averages) to config/site/host-stats.json.
.DESCRIPTION
  Runs as a lightweight headless loop (default 15 s interval) so the Linux `site`
  container can display full Windows host RAM (which already includes vmmemWSL / Docker)
  instead of only the WSL2 VM slice from /proc/meminfo.

  Writes atomically without a UTF-8 BOM. Use -Once for a single snapshot/test run.
#>
[CmdletBinding()]
param(
    [string]$OutputPath,
    [int]$IntervalSeconds = 15,
    [switch]$Once
)

$ErrorActionPreference = 'Stop'

if (-not $OutputPath) {
    $repoRoot = Split-Path -Parent $PSScriptRoot
    $configRoot = './config'
    $envCfg = Join-Path $repoRoot '.env.config'
    if (Test-Path -LiteralPath $envCfg) {
        foreach ($line in Get-Content -LiteralPath $envCfg) {
            $trimmed = $line.Trim()
            if (-not $trimmed -or $trimmed.StartsWith('#') -or -not $trimmed.Contains('=')) { continue }
            $pair = $trimmed.Split('=', 2)
            if ($pair[0].Trim() -eq 'CONFIG_ROOT') {
                $val = ($pair[1].Split('#', 2)[0]).Trim().Trim('"').Trim("'")
                if ($val) { $configRoot = $val }
                break
            }
        }
    }
    if ([System.IO.Path]::IsPathRooted($configRoot)) {
        $OutputPath = Join-Path (Join-Path $configRoot 'site') 'host-stats.json'
    } else {
        $OutputPath = Join-Path (Join-Path (Join-Path $repoRoot $configRoot) 'site') 'host-stats.json'
    }
}

$outDir = Split-Path -Parent $OutputPath
if (-not (Test-Path -LiteralPath $outDir)) {
    New-Item -ItemType Directory -Path $outDir -Force | Out-Null
}

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$samples = New-Object System.Collections.Generic.List[object]

function Write-HostStatsSnapshot {
    $os = Get-CimInstance -ClassName Win32_OperatingSystem
    $totalKb = [double]$os.TotalVisibleMemorySize
    $freeKb = [double]$os.FreePhysicalMemory
    if ($totalKb -le 0) { return }

    $memPct = [math]::Round((1.0 - ($freeKb / $totalKb)) * 100.0, 1)
    $memAvailGb = [math]::Round($freeKb / 1MB, 1)
    $memTotalGb = [math]::Round($totalKb / 1MB, 1)

    $now = [DateTimeOffset]::UtcNow
    $nowSec = $now.ToUnixTimeSeconds()
    $samples.Add([pscustomobject]@{ ts = $nowSec; pct = $memPct }) | Out-Null

    # Keep 15 minutes (+ small slack) of samples.
    $cutoff15 = $nowSec - 900
    while ($samples.Count -gt 0 -and $samples[0].ts -lt $cutoff15) {
        $samples.RemoveAt(0)
    }

    function Get-WindowAvg([int]$windowSec) {
        $cut = $nowSec - $windowSec
        $sum = 0.0
        $cnt = 0
        foreach ($s in $samples) {
            if ($s.ts -ge $cut) {
                $sum += $s.pct
                $cnt++
            }
        }
        if ($cnt -eq 0) { return $memPct }
        return [math]::Round($sum / $cnt, 1)
    }

    $payload = [ordered]@{
        updatedAt  = $now.ToString('yyyy-MM-ddTHH:mm:ssZ')
        source     = 'windows-host'
        memPct     = $memPct
        memAvailGb = $memAvailGb
        memTotalGb = $memTotalGb
        memLoadAvg = @(
            (Get-WindowAvg 60),
            (Get-WindowAvg 300),
            (Get-WindowAvg 900)
        )
    }

    $json = ($payload | ConvertTo-Json -Compress) + "`n"
    $tmp = "$OutputPath.tmp"
    [System.IO.File]::WriteAllText($tmp, $json, $utf8NoBom)
    Move-Item -LiteralPath $tmp -Destination $OutputPath -Force
}

if ($IntervalSeconds -lt 5) { $IntervalSeconds = 5 }

Write-HostStatsSnapshot
if ($Once) { exit 0 }

while ($true) {
    Start-Sleep -Seconds $IntervalSeconds
    try {
        Write-HostStatsSnapshot
    } catch {
        # Keep the loop alive if a transient CIM query fails.
    }
}
