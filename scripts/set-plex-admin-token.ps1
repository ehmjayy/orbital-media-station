<#
.SYNOPSIS
  Store the Plex *server owner's* account token as PLEX_ADMIN_TOKEN in
  .env.secrets, without echoing it.

.DESCRIPTION
  Used by scripts/overseerr-plex-users.ps1 to list who the Plex server is
  shared with. The token belongs to the admin's own Plex account (not a claim
  token, not a per-server token): Plex -> account avatar -> Account Settings,
  or grab `X-Plex-Token` from the URL of any own Plex web request.
  Input is hidden; only the character count is printed.

  Same key can be exported as an environment variable instead of stored.
#>
[CmdletBinding()]
param([string]$EnvFile)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
if (-not $EnvFile) { $EnvFile = Join-Path $repoRoot '.env.secrets' }
if (-not (Test-Path -LiteralPath $EnvFile)) { throw "Missing $EnvFile" }

Write-Host 'Paste the Plex server owner token (hidden input), then press Enter:'
$plain = Read-Host -Prompt 'Token' -AsSecureString
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($plain)
try { $value = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
$value = "$value".Trim()

if ($value.Length -lt 20 -or $value -match '\s') {
    throw 'That does not look like a Plex token (too short, or contains whitespace). Nothing was written.'
}

$bytes = [IO.File]::ReadAllBytes($EnvFile)
$hasBom = ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF)
$text = [IO.File]::ReadAllText($EnvFile)
$nl = if ($text.Contains("`r`n")) { "`r`n" } else { "`n" }
$lines = $text -split [regex]::Escape($nl), -1

$key = 'PLEX_ADMIN_TOKEN'
$found = $false
for ($i = 0; $i -lt $lines.Count; $i++) {
    if ($lines[$i] -match "^\s*$key\s*=") { $lines[$i] = "$key=$value"; $found = $true }
}
if (-not $found) {
    $lines = @($lines | Where-Object { $_ -ne '' }) + @(
        '# Plex server owner token (user-management checks only; scripts/overseerr-plex-users.ps1)',
        "$key=$value",
        ''
    )
}

$enc = New-Object System.Text.UTF8Encoding($hasBom)
$tmp = "$EnvFile.tmp"
[IO.File]::WriteAllText($tmp, ($lines -join $nl), $enc)
Move-Item -LiteralPath $tmp -Destination $EnvFile -Force

Write-Host ("Saved {0} to {1} ({2} characters). Value not shown." -f $key, (Split-Path -Leaf $EnvFile), $value.Length)
