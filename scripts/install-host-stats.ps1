#Requires -Version 5.1
<#
.SYNOPSIS
  Register (or remove) the headless Windows Scheduled Task for scripts/host-stats.ps1.
.EXAMPLE
  .\scripts\install-host-stats.ps1
  .\scripts\install-host-stats.ps1 -DryRun
  .\scripts\install-host-stats.ps1 -Uninstall
#>
[CmdletBinding()]
param(
    [string]$TaskName,
    [int]$IntervalSeconds = 15,
    [int]$LogonDelaySeconds = 15,
    [switch]$Uninstall,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

if (-not $TaskName) {
    $repoRoot = Split-Path -Parent $PSScriptRoot
    $projectName = (Split-Path -Leaf $repoRoot).ToLowerInvariant()
    $TaskName = "$projectName-host-stats"
}

$scriptPath = Join-Path $PSScriptRoot 'host-stats.ps1'
if (-not $Uninstall -and -not (Test-Path -LiteralPath $scriptPath)) {
    Write-Error "Host stats script not found: $scriptPath"
    exit 1
}

$userId = "$env:USERDOMAIN\$env:USERNAME"

Write-Output "== Orbital Media Station host-stats ($(if ($Uninstall) { 'uninstall' } else { 'install' })) =="
Write-Output "user: $userId"
Write-Output "task: $TaskName"

if ($Uninstall) {
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if (-not $existing) {
        Write-Output "  [ok]   task '$TaskName' not registered"
        exit 0
    }
    if ($DryRun) {
        Write-Output "  [dry-run] Unregister-ScheduledTask -TaskName '$TaskName'"
    } else {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Output "  [ok]   removed task '$TaskName'"
    }
    exit 0
}

$psArgs = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$scriptPath`" -IntervalSeconds $IntervalSeconds"
$action = New-ScheduledTaskAction -Execute 'C:\WINDOWS\System32\conhost.exe' -Argument "--headless powershell.exe $psArgs"

$triggerLogon = New-ScheduledTaskTrigger -AtLogOn -User $userId
$triggerLogon.Delay = "PT${LogonDelaySeconds}S"
# Keep-alive repeat trigger; MultipleInstances=IgnoreNew ensures only one loop runs.
$triggerRepeat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit ([TimeSpan]::Zero)

$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited

if ($DryRun) {
    Write-Output "  [dry-run] Register-ScheduledTask '$TaskName' (every ${IntervalSeconds}s loop, headless)"
} else {
    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $action `
        -Trigger @($triggerLogon, $triggerRepeat) `
        -Settings $settings `
        -Principal $principal `
        -Description "Publishes Windows host RAM metrics to config/site/host-stats.json for the site dashboard." `
        -Force | Out-Null
    Write-Output "  [ok]   registered task '$TaskName' (every ${IntervalSeconds}s loop, headless)"
    Start-ScheduledTask -TaskName $TaskName
    Write-Output "  [ok]   started task '$TaskName'"
}
