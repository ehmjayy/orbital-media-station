#Requires -Version 5.1
<#
.SYNOPSIS
  Ensure Docker Desktop and persistent containers for an Orbital Media Station stack are running.
.DESCRIPTION
  Checks whether the Docker engine responds (`docker info`). If unreachable, starts
  Docker Desktop (when not already running) and waits up to `-DockerWaitSeconds`.
  Then inspects all containers labeled `com.docker.compose.project=<ProjectName>` and
  starts any container whose restart policy is `unless-stopped` or `always` and whose
  state is not `running`. One-shot containers (restart policy `no`) and other Docker
  Compose projects are left untouched.
.EXAMPLE
  .\scripts\stack-watchdog.ps1
  .\scripts\stack-watchdog.ps1 -ProjectName orbital-media-station -DockerWaitSeconds 120
#>
[CmdletBinding()]
param(
    [string]$ProjectName,
    [string]$DockerExe = 'C:\Program Files\Docker\Docker\Docker Desktop.exe',
    [int]$DockerWaitSeconds = 90,
    [string]$LogFile,
    [int]$MaxLogBytes = 524288
)

$ErrorActionPreference = 'Stop'

if (-not $ProjectName) {
    $repoRoot = Split-Path -Parent $PSScriptRoot
    $ProjectName = (Split-Path -Leaf $repoRoot).ToLowerInvariant()
}

if (-not $LogFile) {
    $logDir = Join-Path $env:LOCALAPPDATA 'Logs'
    $LogFile = Join-Path $logDir "$ProjectName-watchdog.log"
} else {
    $logDir = Split-Path -Parent $LogFile
}

if ($logDir -and -not (Test-Path -LiteralPath $logDir)) {
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
}

function Write-Log {
    param([string]$Message)
    try {
        if ((Test-Path -LiteralPath $LogFile) -and ((Get-Item -LiteralPath $LogFile).Length -gt $MaxLogBytes)) {
            $archive = "$LogFile.old"
            if (Test-Path -LiteralPath $archive) { Remove-Item -LiteralPath $archive -Force -ErrorAction SilentlyContinue }
            Move-Item -LiteralPath $LogFile -Destination $archive -Force -ErrorAction SilentlyContinue
        }
        $ts = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
        Add-Content -LiteralPath $LogFile -Value "[$ts] $Message" -Encoding UTF8
    } catch {
        # Never fail the watchdog due to logging errors.
    }
}

function Test-DockerReady {
    try {
        $null = & docker info --format '{{.ServerVersion}}' 2>$null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

# 1. Ensure Docker Desktop engine is running and responsive
if (-not (Test-DockerReady)) {
    $proc = Get-Process -Name 'Docker Desktop' -ErrorAction SilentlyContinue
    if (-not $proc) {
        if (Test-Path -LiteralPath $DockerExe) {
            Write-Log "Docker engine unreachable and Docker Desktop not running; starting '$DockerExe'."
            Start-Process -FilePath $DockerExe | Out-Null
        } else {
            Write-Log "ERROR: Docker Desktop executable not found at '$DockerExe'."
            exit 1
        }
    } else {
        Write-Log 'Docker engine unreachable while Docker Desktop process is running; waiting for readiness.'
    }

    $deadline = (Get-Date).AddSeconds($DockerWaitSeconds)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 5
        if (Test-DockerReady) {
            Write-Log 'Docker engine is now ready.'
            break
        }
    }

    if (-not (Test-DockerReady)) {
        Write-Log "WARN: Docker engine still not ready after ${DockerWaitSeconds}s; will retry on next run."
        exit 0
    }
}

# 2. Ensure all persistent (unless-stopped / always) project containers are running
$ids = @(& docker ps -aq --filter "label=com.docker.compose.project=$ProjectName" 2>$null)
if ($LASTEXITCODE -ne 0) {
    Write-Log 'WARN: Failed to query Docker containers; will retry on next run.'
    exit 0
}

if (-not $ids -or $ids.Count -eq 0) {
    Write-Log "WARN: No containers found for compose project '$ProjectName'."
    exit 0
}

$raw = & docker inspect $ids 2>$null | Out-String
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($raw)) {
    Write-Log 'WARN: Failed to inspect containers; will retry on next run.'
    exit 0
}

$containers = $raw | ConvertFrom-Json
$stopped = @($containers | Where-Object {
    $policy = $_.HostConfig.RestartPolicy.Name
    ($policy -eq 'unless-stopped' -or $policy -eq 'always') -and ($_.State.Status -ne 'running')
})

if ($stopped.Count -gt 0) {
    foreach ($c in $stopped) {
        $name = $c.Name.TrimStart('/')
        $status = $c.State.Status
        Write-Log "Container '$name' is '$status' (policy=$($c.HostConfig.RestartPolicy.Name)); starting."
        & docker start $name 2>&1 | Out-Null
        if ($LASTEXITCODE -eq 0) {
            Write-Log "Started container '$name'."
        } else {
            Write-Log "ERROR: Failed to start container '$name' (exit $LASTEXITCODE)."
        }
    }
}

# 3. Warn if any running persistent container is missing a declared host port binding
#    (e.g., Windows Hyper-V/WinNAT excluded port range blocked Docker from publishing it).
$runningPersistent = @($containers | Where-Object {
    $policy = $_.HostConfig.RestartPolicy.Name
    ($policy -eq 'unless-stopped' -or $policy -eq 'always') -and ($_.State.Status -eq 'running')
})

foreach ($c in $runningPersistent) {
    $declared = $c.HostConfig.PortBindings
    if ($null -eq $declared) { continue }
    $published = $c.NetworkSettings.Ports
    $missing = @()
    foreach ($prop in $declared.PSObject.Properties) {
        $bindings = @($prop.Value | Where-Object { $null -ne $_ -and -not [string]::IsNullOrWhiteSpace($_.HostPort) })
        if ($bindings.Count -eq 0) { continue }
        $pubProp = if ($null -ne $published) { $published.PSObject.Properties[$prop.Name] } else { $null }
        $pubBindings = if ($null -ne $pubProp) { @($pubProp.Value | Where-Object { $null -ne $_ }) } else { @() }
        if ($pubBindings.Count -eq 0) {
            $hostPorts = ($bindings | ForEach-Object { $_.HostPort }) -join ','
            $missing += "$($prop.Name)->$hostPorts"
        }
    }
    if ($missing.Count -gt 0) {
        $name = $c.Name.TrimStart('/')
        Write-Log "WARN: Container '$name' is running but missing published host port binding(s): $($missing -join ', '). Check 'netsh interface ipv4 show excludedportrange protocol=tcp' and dynamic port range."
    }
}
