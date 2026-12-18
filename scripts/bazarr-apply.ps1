#Requires -Version 5.1
<#
.SYNOPSIS
  Pushes .env.secrets values into the running Bazarr (Windows-native equivalent
  of `make bazarr-apply`, which needs a POSIX shell and a TCP-exposed Docker).

.DESCRIPTION
  Reads BAZARR_API_KEY, RADARR_API_KEY, SONARR_API_KEY and (optionally)
  BAZARR_AUTH_USERNAME / BAZARR_AUTH_PASSWORD and
  OPENSUBTITLES_USERNAME / OPENSUBTITLES_PASSWORD from .env.secrets and POSTs
  them to Bazarr's settings API. Values are never printed: only a
  present/missing marker is shown.

  The language profile is only created when its name is missing. Re-saving it
  after all of its languages are enabled trips a UNIQUE constraint in Bazarr
  1.5.3, so the applier never rewrites existing profiles.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\scripts\bazarr-apply.ps1
#>
[CmdletBinding()]
param(
  [string]$EnvFile,
  [string]$ConfigFile,
  [string]$BazarrUrl = 'http://localhost:6767',
  [string]$Profile = 'English',
  [string]$Langs = 'en'
)

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

# Resolve targets lazily: $PSScriptRoot is not available inside a param()
# default when PowerShell is started with -File by the .cmd wrapper.
$repoRoot = if ($PSScriptRoot) { Split-Path -Parent $PSScriptRoot } else { (Get-Location).Path }
if (-not $EnvFile) { $EnvFile = Join-Path $repoRoot '.env.secrets' }
if (-not $ConfigFile) { $ConfigFile = Join-Path $repoRoot '.env.config' }

$pyApplier = Join-Path $repoRoot 'scripts\bazarr-apply.py'
$pyCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pyCmd) { $pyCmd = Get-Command python3 -ErrorAction SilentlyContinue }
if ($pyCmd -and (Test-Path -LiteralPath $pyApplier)) {
  $pyArgs = @($pyApplier, '--env-file', $EnvFile, '--config-file', $ConfigFile, '--bazarr-url', $BazarrUrl)
  if ($PSBoundParameters.ContainsKey('Profile')) { $pyArgs += @('--profile', $Profile) }
  if ($PSBoundParameters.ContainsKey('Langs')) { $pyArgs += @('--langs', $Langs) }
  & $pyCmd.Source @pyArgs
  exit $LASTEXITCODE
}

if (-not (Test-Path -LiteralPath $EnvFile)) {
  Write-Error ".env.secrets not found at $EnvFile"
  exit 1
}

# Minimal KEY=VALUE reader; ignores comments/blank lines, strips one layer of quotes.
function Read-EnvFile([string]$Path) {
  $map = @{}
  foreach ($line in [IO.File]::ReadAllLines($Path)) {
    if ($line -match '^\s*#') { continue }
    if ($line -match '^\s*([A-Za-z0-9_]+)\s*=(.*)$') {
      $value = $Matches[2].Trim()
      if ($value.Length -ge 2 -and (($value[0] -eq '"' -and $value[-1] -eq '"') -or ($value[0] -eq "'" -and $value[-1] -eq "'"))) {
        $value = $value.Substring(1, $value.Length - 2)
      }
      $map[$Matches[1]] = $value
    }
  }
  return $map
}

$cfgMap = @{}
if (Test-Path -LiteralPath $ConfigFile) {
  $cfgMap = Read-EnvFile $ConfigFile
  if (-not $PSBoundParameters.ContainsKey('Profile') -and -not [string]::IsNullOrWhiteSpace($cfgMap['BAZARR_SUBTITLE_PROFILE'])) {
    $Profile = $cfgMap['BAZARR_SUBTITLE_PROFILE']
  }
  if (-not $PSBoundParameters.ContainsKey('Langs') -and -not [string]::IsNullOrWhiteSpace($cfgMap['BAZARR_SUBTITLE_LANGS'])) {
    $Langs = $cfgMap['BAZARR_SUBTITLE_LANGS']
  }
}

$radarrEnabled = ($cfgMap['RADARR_ENABLED'] -notin @('false', '0', 'no', 'off'))
$sonarrEnabled = ($cfgMap['SONARR_ENABLED'] -notin @('false', '0', 'no', 'off'))
if (-not $radarrEnabled -and -not $sonarrEnabled) {
  Write-Error "Bazarr requires RADARR_ENABLED=true and/or SONARR_ENABLED=true."
  exit 1
}

$envMap = Read-EnvFile $EnvFile

$requiredKeys = @('BAZARR_API_KEY')
if ($radarrEnabled) { $requiredKeys += 'RADARR_API_KEY' }
if ($sonarrEnabled) { $requiredKeys += 'SONARR_API_KEY' }
foreach ($required in $requiredKeys) {
  if ([string]::IsNullOrWhiteSpace($envMap[$required])) {
    Write-Error "$required is missing from $EnvFile"
    exit 1
  }
}

$api = "$BazarrUrl/api"
$headers = @{ 'X-API-KEY' = $envMap['BAZARR_API_KEY'] }
$hasOscom = -not [string]::IsNullOrWhiteSpace($envMap['OPENSUBTITLES_USERNAME']) -and
            -not [string]::IsNullOrWhiteSpace($envMap['OPENSUBTITLES_PASSWORD'])
$hasBazarrAuth = -not [string]::IsNullOrWhiteSpace($envMap['BAZARR_AUTH_USERNAME']) -and
                 -not [string]::IsNullOrWhiteSpace($envMap['BAZARR_AUTH_PASSWORD'])

Write-Host "==> Bazarr config applier -> $BazarrUrl (profile: $Profile, languages: $Langs)"
Write-Host '    Bazarr API key:    present'
Write-Host ('    Radarr API key:    ' + $(if ($radarrEnabled) { 'present' } else { 'skipped (RADARR_ENABLED=false)' }))
Write-Host ('    Sonarr API key:    ' + $(if ($sonarrEnabled) { 'present' } else { 'skipped (SONARR_ENABLED=false)' }))
Write-Host ('    OpenSubtitles.com: ' + $(if ($hasOscom) { 'present' } else { 'missing (provider left unchanged)' }))
Write-Host ('    Bazarr UI auth:    ' + $(if ($hasBazarrAuth) { 'present' } else { 'missing (auth left unchanged)' }))

function Send-Settings([System.Collections.Specialized.OrderedDictionary]$Fields) {
  try {
    $builder = New-Object System.Collections.Generic.List[string]
    foreach ($key in $Fields.Keys) {
      # Multiline form values are sent as repeated keys; an array would be
      # serialised by PowerShell as "System.Object[]" instead.
      if ($Fields[$key] -is [array]) {
        foreach ($item in $Fields[$key]) {
          $builder.Add([uri]::EscapeDataString($key) + '=' + [uri]::EscapeDataString([string]$item))
        }
      }
      else {
        $builder.Add([uri]::EscapeDataString($key) + '=' + [uri]::EscapeDataString([string]$Fields[$key]))
      }
    }
    $body = $builder -join '&'
    Invoke-RestMethod -Method Post -Uri "$api/system/settings" -Headers $headers `
      -ContentType 'application/x-www-form-urlencoded' -Body ([Text.Encoding]::UTF8.GetBytes($body)) `
      -TimeoutSec 30 | Out-Null
    return $true
  }
  catch {
    Write-Host "    ERROR: Bazarr rejected settings: $($_.Exception.Message)" -ForegroundColor Red
    return $false
  }
}

# One list value per element - never a nested list (Bazarr then fails to read
# its own config.yaml on the next start).
$providerList = @('embeddedsubtitles')
if ($hasOscom) { $providerList += 'opensubtitlescom' }

$integrations = @()
if ($radarrEnabled) { $integrations += 'radarr' }
if ($sonarrEnabled) { $integrations += 'sonarr' }

Write-Host '==> Applying application links and API keys'
$links = [ordered]@{
  'settings-general-use_radarr'            = $(if ($radarrEnabled) { 'true' } else { 'false' })
  'settings-general-use_sonarr'            = $(if ($sonarrEnabled) { 'true' } else { 'false' })
  'settings-radarr-use_radarr'             = $(if ($radarrEnabled) { 'true' } else { 'false' })
  'settings-sonarr-use_sonarr'             = $(if ($sonarrEnabled) { 'true' } else { 'false' })
  'settings-general-movie_default_enabled' = $(if ($radarrEnabled) { 'true' } else { 'false' })
  'settings-general-serie_default_enabled' = $(if ($sonarrEnabled) { 'true' } else { 'false' })
  'settings-general-use_embedded_subs'     = 'true'
  'settings-general-enabled_integrations'  = $integrations
  'settings-general-enabled_providers'     = $providerList
}
if ($radarrEnabled) {
  $links['settings-radarr-ip'] = 'radarr'
  $links['settings-radarr-port'] = '7878'
  $links['settings-radarr-base_url'] = '/'
  $links['settings-radarr-apikey'] = $envMap['RADARR_API_KEY']
  $links['settings-general-movie_default_profile'] = $Profile
}
if ($sonarrEnabled) {
  $links['settings-sonarr-ip'] = 'sonarr'
  $links['settings-sonarr-port'] = '8989'
  $links['settings-sonarr-base_url'] = '/'
  $links['settings-sonarr-apikey'] = $envMap['SONARR_API_KEY']
  $links['settings-general-serie_default_profile'] = $Profile
}
if (-not (Send-Settings $links)) { exit 1 }
Write-Host '    OK'

if ($hasOscom) {
  Write-Host '==> Applying OpenSubtitles.com account'
  $oscom = [ordered]@{
    'settings-general-enabled_providers' = $providerList
    'settings-opensubtitlescom-username' = $envMap['OPENSUBTITLES_USERNAME']
    'settings-opensubtitlescom-password' = $envMap['OPENSUBTITLES_PASSWORD']
  }
  if (-not (Send-Settings $oscom)) { exit 1 }
  Write-Host '    OK'
}

if ($hasBazarrAuth) {
  Write-Host '==> Applying Bazarr UI authentication (forms)'
  $auth = [ordered]@{
    'settings-auth-type'     = 'form'
    'settings-auth-username' = $envMap['BAZARR_AUTH_USERNAME']
    'settings-auth-password' = $envMap['BAZARR_AUTH_PASSWORD']
  }
  if (-not (Send-Settings $auth)) { exit 1 }
  Write-Host '    OK'
}

Write-Host '==> Applying language profile'
$langList = @($Langs -split '\s*,\s*' | Where-Object { $_ })
try {
  $profiles = Invoke-RestMethod -Uri "$api/system/languages/profiles" -Headers $headers -TimeoutSec 30
  $exists = @($profiles | Where-Object { $_.name -eq $Profile }).Count -gt 0
}
catch {
  $exists = $false
}

if ($exists) {
  Write-Host "    OK (profile `"$Profile`" already exists)"
}
else {
  $items = @()
  $id = 0
  foreach ($code2 in $langList) {
    $id++
    $items += [ordered]@{
      id              = $id
      language        = $code2
      audio_exclude   = 'False'
      audio_include   = ''
      forced          = 'False'
      hi              = 'False'
      audio_only_include = 'false'
    }
  }
  $profileJson = ConvertTo-Json -Compress -Depth 6 -InputObject @(@{
    profileId     = '1'
    name          = $Profile
    cutoff        = $null
    items         = $items
    mustContain   = ''
    mustNotContain = ''
    originalFormat = $null
    tag           = $null
  })

  # 'languages-enabled' repeats, so it cannot live in an ordered dictionary.
  $body = 'languages-profiles=' + [uri]::EscapeDataString($profileJson)
  foreach ($code2 in $langList) {
    $body += '&languages-enabled=' + [uri]::EscapeDataString($code2)
  }
  try {
    Invoke-RestMethod -Method Post -Uri "$api/system/settings" -Headers $headers `
      -ContentType 'application/x-www-form-urlencoded' -Body ([Text.Encoding]::UTF8.GetBytes($body)) `
      -TimeoutSec 30 | Out-Null
    Write-Host "    OK (created profile `"$Profile`" with: $Langs)"
  }
  catch {
    Write-Host "    ERROR: Bazarr rejected the language profile: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
  }
}

Write-Host '==> Verifying'
$badges = Invoke-RestMethod -Uri "$api/badges" -Headers $headers -TimeoutSec 30
$profiles = Invoke-RestMethod -Uri "$api/system/languages/profiles" -Headers $headers -TimeoutSec 30
Write-Host ("    signalr: sonarr={0} radarr={1}" -f $badges.sonarr_signalr, $badges.radarr_signalr)
Write-Host ("    language profiles: " + ((@($profiles | ForEach-Object { $_.name }) -join ', ')))

# Providers/integrations must come back as one flat list. A nested list
# ([[embeddedsubtitles, opensubtitlescom]]) is written to config.yaml as
# "enabled_providers: [ - - embeddedsubtitles ...]" and stops Bazarr from starting.
$raw = (Invoke-WebRequest -Uri "$api/system/settings" -Headers $headers -TimeoutSec 30 -UseBasicParsing).Content
$flatOk = $true
foreach ($field in 'enabled_providers', 'enabled_integrations') {
  # Take the group just after the colon: "[[...]]" must not read as a flat list.
  $match = [regex]::Match($raw, '"' + $field + '":\s*([\[].{0,200})')
  $ok = $match.Success -and -not $match.Groups[1].Value.StartsWith('[[')
  if (-not $ok) {
    $flatOk = $false
    Write-Host "    WARNING: $field is not a flat list ($($match.Groups[1].Value)) - fix it in the Bazarr UI before restarting the container." -ForegroundColor Yellow
  }
}
if ($flatOk) { Write-Host '    lists: flat (safe to restart)' }
Write-Host '==> Bazarr configuration applied' -ForegroundColor Green
