<#
.SYNOPSIS
  Store the Cloudflare Tunnel token without leaking it to the terminal, shell
  history or a committed file.

.DESCRIPTION
  Prompts for the token with hidden input (Read-Host -AsSecureString), then
  rewrites exactly one key (CLOUDFLARE_TUNNEL_TOKEN) in .env.config - or in
  .env.secrets, which is used when .env.config is tracked upstream. Existing
  line endings and BOM are preserved so the rest of the file is untouched.

  Only a character count is printed. Nothing here echoes the value.

.NOTES
  .env.config is gitignored on this repo and is what `make tunnel-up` passes to
  compose (the compose file reads CLOUDFLARE_TUNNEL_TOKEN from the shell); it
  also keeps "infrastructure" values together. Use -Target secret if you would
  rather keep it next to the VPN/API keys. `make check` accepts either file and
  only prints which one holds it. See plans/setup/14-reverse-proxy-routing.md.

.EXAMPLE
  .\scripts\set-cloudflare-tunnel-token.ps1
  # tokens always go to .env.secrets (gitignored); .env.config is tracked
#>
[CmdletBinding()]
param(
    [ValidateSet('config', 'secret')]
    [string]$Target = 'config',
    [string]$EnvFile
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
if (-not $EnvFile) {
    $EnvFile = if ($Target -eq 'secret') { Join-Path $repoRoot '.env.secrets' } else { throw 'Tunnel tokens are secrets: use -Target secret (or just run this with no arguments). Writing them to .env.config, which is committed, would publish the token.' }
}

if (-not (Test-Path -LiteralPath $EnvFile)) {
    throw "Missing $EnvFile - copy the matching .example file first."
}

Write-Host "Paste the Cloudflare Tunnel token (input is hidden), then press Enter:"
$plain = Read-Host -Prompt 'Token' -AsSecureString
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($plain)
try {
    $value = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
} finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
}

$value = "$value".Trim()
if ($value.Length -lt 20 -or $value -match '\s') {
    throw 'That does not look like a tunnel token (too short, or contains whitespace). Nothing was written.'
}

$bytes = [IO.File]::ReadAllBytes($EnvFile)
$hasBom = ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF)
$text = [IO.File]::ReadAllText($EnvFile)
$nl = if ($text.Contains("`r`n")) { "`r`n" } else { "`n" }
$lines = $text -split [regex]::Escape($nl), -1

$key = 'CLOUDFLARE_TUNNEL_TOKEN'
$found = $false
for ($i = 0; $i -lt $lines.Count; $i++) {
    if ($lines[$i] -match "^\s*$key\s*=") {
        $lines[$i] = "$key=$value"
        $found = $true
    }
}

if (-not $found) {
    if ($lines.Count -gt 0 -and $lines[-1] -ne '') { $lines += '' }
    $lines = @($lines | Where-Object { $_ -ne '' }) + @(
        '# Cloudflare Tunnel (advanced profile) - set by scripts/set-cloudflare-tunnel-token.ps1',
        "$key=$value",
        ''
    )
}

$enc = New-Object System.Text.UTF8Encoding($hasBom)
$tmp = "$EnvFile.tmp"
[IO.File]::WriteAllText($tmp, ($lines -join $nl), $enc)
Move-Item -LiteralPath $tmp -Destination $EnvFile -Force

Write-Host ("Saved $key to {0} ({1} characters). Value not shown." -f (Split-Path -Leaf $EnvFile), $value.Length)
Write-Host 'Next: make tunnel-up   (or: docker compose --env-file .env.config --profile advanced up -d cloudflared site)'
