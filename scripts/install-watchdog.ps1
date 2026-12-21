#Requires -Version 5.1
<#
.SYNOPSIS
  Register (or remove) opt-in Windows Scheduled Tasks for always-on stack operation.
.DESCRIPTION
  Installs a headless per-user Scheduled Task that runs `scripts/stack-watchdog.ps1`
  at logon and on a repeating interval to keep Docker Desktop and persistent project
  containers running. Optionally registers a second `LockOnLogon` task that locks the
  interactive session shortly after auto-logon.

  This script is opt-in and never runs automatically from `make apply`. It makes no
  changes to AutoLogon credentials, Docker Desktop settings, power plans, or BIOS.
  See `docs/Always-On.md` for full Windows, macOS, and Linux guidance.
.EXAMPLE
  .\scripts\install-watchdog.ps1 -DryRun
  .\scripts\install-watchdog.ps1 -LockOnLogon
  .\scripts\install-watchdog.ps1 -TaskName MyStation-Watchdog -ProjectName orbital-media-station -IntervalMinutes 5
  .\scripts\install-watchdog.ps1 -Uninstall -LockOnLogon
#>
[CmdletBinding()]
param(
    [string]$ProjectName,
    [string]$TaskName,
    [string]$LockTaskName = 'LockOnLogon',
    [string]$DockerExe = 'C:\Program Files\Docker\Docker\Docker Desktop.exe',
    [int]$IntervalMinutes = 5,
    [int]$LogonDelaySeconds = 30,
    [int]$LockDelaySeconds = 20,
    [switch]$LockOnLogon,
    [switch]$Uninstall,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

if (-not $ProjectName) {
    $repoRoot = Split-Path -Parent $PSScriptRoot
    $ProjectName = (Split-Path -Leaf $repoRoot).ToLowerInvariant()
}

if (-not $TaskName) {
    $TaskName = "$ProjectName-watchdog"
}

$watchdogScript = Join-Path $PSScriptRoot 'stack-watchdog.ps1'
if (-not $Uninstall -and -not (Test-Path -LiteralPath $watchdogScript)) {
    Write-Error "Watchdog script not found: $watchdogScript"
    exit 1
}

$userId = "$env:USERDOMAIN\$env:USERNAME"

Write-Output "== Orbital Media Station watchdog ($(if ($Uninstall) { 'uninstall' } else { 'install' })) =="
Write-Output "user:    $userId"
Write-Output "project: $ProjectName"
Write-Output "task:    $TaskName"

if ($Uninstall) {
    foreach ($t in @($TaskName) + $(if ($LockOnLogon) { @($LockTaskName) } else { @() })) {
        $existing = Get-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue
        if (-not $existing) {
            Write-Output "  [ok]   task '$t' not registered"
            continue
        }
        if ($DryRun) {
            Write-Output "  [dry-run] Unregister-ScheduledTask -TaskName '$t'"
        } else {
            Unregister-ScheduledTask -TaskName $t -Confirm:$false
            Write-Output "  [ok]   removed task '$t'"
        }
    }
    exit 0
}

if ($IntervalMinutes -lt 1) {
    Write-Error '-IntervalMinutes must be >= 1'
    exit 1
}

$psArgs = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$watchdogScript`" -ProjectName `"$ProjectName`" -DockerExe `"$DockerExe`""
$action = New-ScheduledTaskAction -Execute 'C:\WINDOWS\System32\conhost.exe' -Argument "--headless powershell.exe $psArgs"

$triggerLogon = New-ScheduledTaskTrigger -AtLogOn -User $userId
$triggerLogon.Delay = "PT${LogonDelaySeconds}S"
$triggerRepeat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes($IntervalMinutes) -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes)

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 3)

$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited

if ($DryRun) {
    Write-Output "  [dry-run] Register-ScheduledTask '$TaskName' (at logon +${LogonDelaySeconds}s, every ${IntervalMinutes}m, headless)"
} else {
    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $action `
        -Trigger @($triggerLogon, $triggerRepeat) `
        -Settings $settings `
        -Principal $principal `
        -Description "Ensures Docker Desktop and persistent '$ProjectName' containers stay running." `
        -Force | Out-Null
    Write-Output "  [ok]   registered task '$TaskName' (at logon +${LogonDelaySeconds}s, every ${IntervalMinutes}m)"
}

if ($LockOnLogon) {
    $lockAction = New-ScheduledTaskAction -Execute 'C:\WINDOWS\System32\rundll32.exe' -Argument 'user32.dll,LockWorkStation'
    $lockTrigger = New-ScheduledTaskTrigger -AtLogOn -User $userId
    $lockTrigger.Delay = "PT${LockDelaySeconds}S"
    $lockSettings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 1)

    if ($DryRun) {
        Write-Output "  [dry-run] Register-ScheduledTask '$LockTaskName' (at logon +${LockDelaySeconds}s -> LockWorkStation)"
    } else {
        Register-ScheduledTask `
            -TaskName $LockTaskName `
            -Action $lockAction `
            -Trigger $lockTrigger `
            -Settings $lockSettings `
            -Principal $principal `
            -Description 'Locks the interactive desktop session shortly after auto-logon.' `
            -Force | Out-Null
        Write-Output "  [ok]   registered task '$LockTaskName' (at logon +${LockDelaySeconds}s)"
    }
}

Write-Output ''
Write-Output 'Next manual checks (not modified by this script):'
Write-Output '  - Docker Desktop: enable AutoStart and disable Resource Saver (UseResourceSaver: false).'
Write-Output '  - Windows unattended boot: configure Sysinternals Autologon (encrypted LSA secret).'
Write-Output '  - Power & updates: disable AC sleep/hibernate and set Windows Update Active Hours.'
Write-Output '  - Firmware: enable Restore on AC Power Loss (or laptop Wake on AC) in BIOS/UEFI.'
