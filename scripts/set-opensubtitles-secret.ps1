#Requires -Version 5.1
<#
.SYNOPSIS
  Prompts for an OpenSubtitles.com username/password and stores them in .env.secrets.

.DESCRIPTION
  Writes (or replaces) OPENSUBTITLES_USERNAME and OPENSUBTITLES_PASSWORD in the
  .env.secrets one level above this script. Values are read with
  Read-Host -AsSecureString, so they never show on screen or in shell history,
  and this script never prints them. The file is rewritten atomically, keeping
  its line endings and BOM state.

  Easiest: double-click scripts\set-opensubtitles-secret.cmd, which runs this
  script with -ExecutionPolicy Bypass for a single invocation (needed when the
  policy is AllSigned/Restricted); nothing is changed system-wide. Then apply:
    scripts\bazarr-apply.cmd

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\scripts\set-opensubtitles-secret.ps1
#>
[CmdletBinding()]
param(
  [string]$Path
)

$ErrorActionPreference = 'Stop'

# Resolve the target lazily: $PSScriptRoot is not available inside a param()
# default when PowerShell is started with -File by the .cmd wrapper.
if (-not $Path) {
  $repoRoot = if ($PSScriptRoot) { Split-Path -Parent $PSScriptRoot } else { (Get-Location).Path }
  $Path = Join-Path $repoRoot '.env.secrets'
}

function Get-Plain($secure) {
  $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
  try { [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
  finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
}

if (-not (Test-Path -LiteralPath $Path)) {
  Write-Host ".env.secrets not found at $Path - copy .env.secrets.example first." -ForegroundColor Red
  exit 1
}

Write-Host 'Storing OpenSubtitles.com (api.opensubtitles.com) credentials in:' -ForegroundColor Cyan
Write-Host "  $Path" -ForegroundColor Cyan
Write-Host 'Input is hidden. Press Ctrl+C to abort.' -ForegroundColor DarkGray

$userSecure = Read-Host -AsSecureString 'OpenSubtitles.com username'
$passSecure = Read-Host -AsSecureString 'OpenSubtitles.com password'
$user = Get-Plain $userSecure
$pass = Get-Plain $passSecure

if ([string]::IsNullOrWhiteSpace($user) -or [string]::IsNullOrWhiteSpace($pass)) {
  Write-Host 'Username and password must both be non-empty. Nothing written.' -ForegroundColor Red
  exit 1
}

# Presence-only report (lengths, never characters or fragments).
Write-Host ("Checked: username {0} chars, password {1} chars." -f $user.Length, $pass.Length) -ForegroundColor DarkGray

$bytes = [IO.File]::ReadAllBytes($Path)
$hasBom = ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF)
$text = [IO.File]::ReadAllText($Path)
$nl = if ($text.Contains("`r`n")) { "`r`n" } else { "`n" }
$lines = New-Object System.Collections.Generic.List[string]
$lines.AddRange([string[]]$text.Split($nl))

$values = @{ 'OPENSUBTITLES_USERNAME' = $user; 'OPENSUBTITLES_PASSWORD' = $pass }
$written = @{}
foreach ($key in $values.Keys) {
  $written[$key] = $false
  for ($i = 0; $i -lt $lines.Count; $i++) {
    if ($lines[$i] -match "^\s*$key\s*=") {
      $lines[$i] = "$key=$($values[$key])"
      $written[$key] = $true
    }
  }
}

# Keep a stable key order in the file (hashtable enumeration is unordered).
$missing = @('OPENSUBTITLES_USERNAME', 'OPENSUBTITLES_PASSWORD' | Where-Object { -not $written[$_] })
if ($missing.Count -gt 0) {
  while ($lines.Count -gt 0 -and [string]::IsNullOrWhiteSpace($lines[$lines.Count - 1])) {
    $lines.RemoveAt($lines.Count - 1)
  }
  $lines.Add('')
  $lines.Add('# Subtitle provider (optional) - used by scripts/bazarr-apply.ps1')
  foreach ($key in $missing) {
    $lines.Add("$key=$($values[$key])")
  }
  $lines.Add('')
}

$tmp = "$Path.tmp"
[IO.File]::WriteAllText($tmp, ($lines -join $nl), (New-Object System.Text.UTF8Encoding($hasBom)))
Move-Item -LiteralPath $tmp -Destination $Path -Force

# Drop the plaintext copies we held.
$user = $null
$pass = $null
$values = $null
[GC]::Collect()

Write-Host 'Done.' -ForegroundColor Green
Write-Host 'Next: run .\scripts\bazarr-apply.ps1 to enable OpenSubtitles.com in Bazarr.' -ForegroundColor Green
