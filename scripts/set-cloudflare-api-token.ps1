#Requires -Version 5.1
<#
.SYNOPSIS
  Store CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCESS_ALLOW_EMAIL in .env.secrets
  without leaking values to terminal output or shell history.

.DESCRIPTION
  Prompts with Read-Host -AsSecureString for CLOUDFLARE_API_TOKEN and (optionally)
  CLOUDFLARE_ACCESS_ALLOW_EMAIL, validates basic format, and atomically rewrites
  those keys in .env.secrets (preserving BOM and line endings). Never writes to
  .env.config and never echoes values.

.EXAMPLE
  .\scripts\set-cloudflare-api-token.cmd
#>
[CmdletBinding()]
param(
  [string]$Path,
  [switch]$TokenOnly
)

$ErrorActionPreference = 'Stop'

if (-not $Path) {
  $repoRoot = if ($PSScriptRoot) { Split-Path -Parent $PSScriptRoot } else { (Get-Location).Path }
  $Path = Join-Path $repoRoot '.env.secrets'
}

if ((Split-Path -Leaf $Path) -eq '.env.config') {
  throw 'Refusing to write secrets to .env.config (tracked in git). Target .env.secrets only.'
}
if (-not (Test-Path -LiteralPath $Path)) {
  throw "Missing $Path - copy .env.secrets.example first."
}

function Get-Plain($secure) {
  $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
  try { [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
  finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
}

Write-Host 'Storing Cloudflare Edge IaC secrets in:' -ForegroundColor Cyan
Write-Host "  $Path" -ForegroundColor Cyan
Write-Host 'Input is hidden. Press Ctrl+C to abort.' -ForegroundColor DarkGray

$tokenSecure = Read-Host -AsSecureString 'Cloudflare API token (Tunnel:Edit, Access:Edit, DNS:Edit, Access IdP:Read)'
$token = (Get-Plain $tokenSecure).Trim()
if ($token.Length -lt 20 -or $token -match '\s') {
  throw 'That does not look like a Cloudflare API token (too short or contains whitespace). Nothing written.'
}

$updates = @{ 'CLOUDFLARE_API_TOKEN' = $token }

if (-not $TokenOnly) {
  $emailSecure = Read-Host -AsSecureString 'Cloudflare Access allowed email (leave blank to keep existing)'
  $email = (Get-Plain $emailSecure).Trim()
  if ($email) {
    if ($email -notmatch '^[^@\s]+@[^@\s]+\.[^@\s]+$') {
      throw 'Allowed email does not look like a valid email address. Nothing written.'
    }
    $updates['CLOUDFLARE_ACCESS_ALLOW_EMAIL'] = $email
  }
}

$bytes = [IO.File]::ReadAllBytes($Path)
$hasBom = ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF)
$text = [IO.File]::ReadAllText($Path)
$nl = if ($text.Contains("`r`n")) { "`r`n" } else { "`n" }
$lines = New-Object System.Collections.Generic.List[string]
$lines.AddRange([string[]]$text.Split($nl))

$written = @{}
foreach ($key in $updates.Keys) {
  $written[$key] = $false
  for ($i = 0; $i -lt $lines.Count; $i++) {
    if ($lines[$i] -match "^\s*$key\s*=") {
      $lines[$i] = "$key=$($updates[$key])"
      $written[$key] = $true
    }
  }
}

$order = @('CLOUDFLARE_API_TOKEN', 'CLOUDFLARE_ACCESS_ALLOW_EMAIL')
$missing = @($order | Where-Object { $updates.ContainsKey($_) -and -not $written[$_] })
if ($missing.Count -gt 0) {
  while ($lines.Count -gt 0 -and [string]::IsNullOrWhiteSpace($lines[$lines.Count - 1])) {
    $lines.RemoveAt($lines.Count - 1)
  }
  $lines.Add('')
  $lines.Add('# Cloudflare Edge IaC (scripts/cloudflare-edge.py) - set by scripts/set-cloudflare-api-token.ps1')
  foreach ($key in $missing) {
    $lines.Add("$key=$($updates[$key])")
  }
  $lines.Add('')
}

$tmp = "$Path.tmp"
[IO.File]::WriteAllText($tmp, ($lines -join $nl), (New-Object System.Text.UTF8Encoding($hasBom)))
Move-Item -LiteralPath $tmp -Destination $Path -Force

Write-Host ("Saved CLOUDFLARE_API_TOKEN ({0} chars) to {1}. Value not shown." -f $token.Length, (Split-Path -Leaf $Path)) -ForegroundColor Green
if ($updates.ContainsKey('CLOUDFLARE_ACCESS_ALLOW_EMAIL')) {
  Write-Host ("Saved CLOUDFLARE_ACCESS_ALLOW_EMAIL ({0} chars) to {1}. Value not shown." -f $updates['CLOUDFLARE_ACCESS_ALLOW_EMAIL'].Length, (Split-Path -Leaf $Path)) -ForegroundColor Green
}

$token = $null
$email = $null
$updates = $null
[GC]::Collect()
Write-Host 'Next: make edge-plan' -ForegroundColor Green
