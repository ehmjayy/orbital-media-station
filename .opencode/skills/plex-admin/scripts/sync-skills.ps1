<#
.SYNOPSIS
  Make the canonical skill store (~/.agents/skills) visible to agent frameworks.
.DESCRIPTION
  Two mechanisms, per framework:
    * config entry  - OpenCode (~/.config/opencode/opencode.jsonc "skills": [...])
                      and Antigravity (~/.gemini/config/skills.json entries)
                      read the canonical dir live; this script merges the entry.
    * directory shim - Claude Code / Codex / Cursor / Kiro / Copilot read a
                      skills dir of their own; a directory junction is created
                      from it to the canonical dir (copy fallback if the target
                      cannot be created or -Copy is given).
  Safe to re-run: idempotent, never overwrites unrelated config keys, never
  deletes a real directory that already holds files (reports it instead unless
  -Adopt is given, which moves its skill dirs into the canonical store first).
  PowerShell 5.1 + 7 compatible. Use -DryRun to preview.
.EXAMPLE
  pwsh -NoProfile -File scripts/sync-skills.ps1 -DryRun
  pwsh -NoProfile -File scripts/sync-skills.ps1 -Frameworks OpenCode,Antigravity,ClaudeCode,Codex
#>
[CmdletBinding()]
param(
    [string[]]$Frameworks = @('OpenCode', 'Antigravity', 'ClaudeCode', 'Codex'),
    [string]$Canonical = (Join-Path $HOME '.agents\skills'),
    [switch]$DryRun,
    [switch]$Copy,
    [switch]$Adopt
)

$ErrorActionPreference = 'Stop'
$Q = [string][char]34          # double quote
$ENC = New-Object Text.UTF8Encoding($false)

function Say([string]$msg) { Write-Output $msg }
function Ensure-Dir([string]$path) {
    if (Test-Path -LiteralPath $path) { return }
    if ($DryRun) { Say "  [dry-run] mkdir $path"; return }
    New-Item -ItemType Directory -Path $path -Force | Out-Null
    Say "  created dir $path"
}
function To-Forward([string]$p) { return ($p -replace '\\', '/') }

function Ensure-JsonArrayEntry {
    param([string]$File, [string]$Key, [string]$Value)
    # minimal jsonc-tolerant merge for a top-level string array key, preserving other keys/comments
    if (-not (Test-Path -LiteralPath $File)) {
        if ($DryRun) { Say ("  [dry-run] would create {0} with {1}{2}{1}: [{1}{3}{1}]" -f $File, $Q, $Key, $Value); return }
        Ensure-Dir (Split-Path $File -Parent)
        $obj = [ordered]@{}; $obj[$Key] = @($Value)
        ($obj | ConvertTo-Json -Depth 10) | Set-Content -LiteralPath $File -Encoding UTF8
        Say ("  created {0} with {1}: [{2}]" -f $File, $Key, $Value)
        return
    }
    $raw = Get-Content -LiteralPath $File -Raw
    $json = [regex]::Replace($raw, '(?s)/\*.*?\*/', '')
    $json = [regex]::Replace($json, '(?m)^\s*//.*$', '')
    $json = [regex]::Replace($json, ',(\s*[}\]])', '$1')
    $keyRe = [regex]::Escape($Key)
    if ($json -notmatch ('"' + $keyRe + '"\s*:')) {
        $trim = $raw.TrimEnd()
        if (-not $trim.EndsWith('}')) { Say "  WARN: $File does not end with a closing brace - edit manually"; return }
        $inner = $trim.Substring(0, $trim.Length - 1).TrimEnd()
        $sep = if ($inner.EndsWith('{')) { '' } else { ',' }
        $nl = "`n"
        $insert = $sep + $nl + '  ' + $Q + $Key + $Q + ': [' + $nl + '    ' + $Q + $Value + $Q + $nl + '  ]' + $nl + '}'
        $newText = $inner + $insert
        if ($DryRun) { Say ("  [dry-run] would add {0}: [{1}] to {2}" -f $Key, $Value, $File); return }
        [IO.File]::WriteAllText($File, $newText, $ENC)
        Say ("  added {0}: [{1}] to {2}" -f $Key, $Value, $File)
        return
    }
    if ($json -match ('"' + $keyRe + '"\s*:\s*\[[^\]]*' + [regex]::Escape($Value) + '[^\]]*\]')) {
        Say "  OK already listed in $File"; return
    }
    $mm = [regex]::Match($raw, '("' + $keyRe + '"\s*:\s*\[)(.*?)(\])', [Text.RegularExpressions.RegexOptions]::Singleline)
    if ($mm.Success) {
        $body = $mm.Groups[2].Value.TrimEnd()
        $newEntry = $Q + $Value + $Q
        $newBody = if ($body.Trim() -eq '') { $newEntry } else { $body + ",`n    " + $newEntry }
        $newRaw = $raw.Substring(0, $mm.Groups[2].Index) + $newBody + $raw.Substring($mm.Groups[2].Index + $mm.Groups[2].Length)
        if ($DryRun) { Say ("  [dry-run] would append {0} to the {1} array in {2}" -f $newEntry, $Key, $File); return }
        [IO.File]::WriteAllText($File, $newRaw, $ENC)
        Say ("  appended {0} to the {1} array in {2}" -f $newEntry, $Key, $File)
        return
    }
    Say "  WARN: could not append to $File (edit manually)"
}

function Ensure-Junction {
    param([string]$Link, [string]$Target)
    $targetNorm = $Target.TrimEnd('\', '/')
    if (Test-Path -LiteralPath $Link) {
        $it = Get-Item -LiteralPath $Link -Force
        if ($it.LinkType) {
            $cur = ($it.Target | Select-Object -First 1)
            if ($cur -and ($cur.TrimEnd('\', '/') -eq $targetNorm)) { Say "  OK $Link already -> $cur"; return }
            Say "  $Link is a link to $cur (not the canonical dir) - replacing"
            if ($DryRun) { Say "  [dry-run] remove link $Link"; return }
            [IO.Directory]::Delete($Link)
            if (Test-Path -LiteralPath $Link) { [IO.Directory]::Delete($Link, $true) }
        } else {
            $children = @(Get-ChildItem -LiteralPath $Link -Force)
            if ($children.Count -eq 0) {
                if ($DryRun) { Say "  [dry-run] empty dir $Link - remove and link"; return }
                Remove-Item -LiteralPath $Link -Force
            } elseif ($Adopt) {
                Say "  adopting $($children.Count) item(s) from $Link into $Canonical"
                if ($DryRun) { Say "  [dry-run] move contents $Link -> $Canonical then link"; return }
                foreach ($ch in $children) {
                    $dest = Join-Path $Canonical $ch.Name
                    if (Test-Path -LiteralPath $dest) { Say "   SKIP $($ch.Name) (already in canonical)" }
                    else { Move-Item -LiteralPath $ch.FullName -Destination $dest; Say "   moved $($ch.Name)" }
                }
                Remove-Item -LiteralPath $Link -Force
            } else {
                Say "  SKIP $Link is a real directory with $($children.Count) item(s) - re-run with -Adopt to move them into the canonical store first"
                return
            }
        }
    }
    Ensure-Dir (Split-Path $Link -Parent)
    if ($DryRun) { Say "  [dry-run] create $Link -> $Target"; return }
    if ($Copy) {
        New-Item -ItemType Directory -Path $Link -Force | Out-Null
        Copy-Item -Path (Join-Path $Target '*') -Destination $Link -Recurse -Force
        Say "  copied canonical skills into $Link"
        return
    }
    try {
        New-Item -ItemType Junction -Path $Link -Target $Target | Out-Null
        Say "  linked $Link -> $Target (junction)"
    } catch {
        Say "  junction failed ($($_.Exception.Message)) - copying instead"
        New-Item -ItemType Directory -Path $Link -Force | Out-Null
        Copy-Item -Path (Join-Path $Target '*') -Destination $Link -Recurse -Force
        Say "  copied canonical skills into $Link"
    }
}

if (-not (Test-Path -LiteralPath $Canonical)) {
    Say "Canonical store $Canonical does not exist - creating"
    Ensure-Dir $Canonical
}
$canonFwd = To-Forward $Canonical
Say "canonical: $Canonical"

$norm = @{}
foreach ($f in $Frameworks) { $norm[($f -replace '[\s\-]', '').ToLower()] = $true }
function Want([string]$name) { return $norm.ContainsKey(($name -replace '[\s\-]', '').ToLower()) }

if (Want 'OpenCode') {
    Say '[OpenCode] config entry + compatibility junction'
    $cfg = Join-Path $HOME '.config\opencode\opencode.jsonc'
    $cfgAlt = Join-Path $HOME '.config\opencode\opencode.json'
    $use = if (Test-Path -LiteralPath $cfg) { $cfg } elseif (Test-Path -LiteralPath $cfgAlt) { $cfgAlt } else { $cfg }
    Ensure-JsonArrayEntry -File $use -Key 'skills' -Value '~/.agents/skills'
    # v1 OpenCode and tools that only read the native path need the directory itself
    Ensure-Junction -Link (Join-Path $HOME '.config\opencode\skills') -Target $Canonical
}
if (Want 'Antigravity') {
    Say '[Antigravity] config entry'
    $cfg = Join-Path $HOME '.gemini\config\skills.json'
    $existing = $null
    if (Test-Path -LiteralPath $cfg) { $existing = Get-Content -LiteralPath $cfg -Raw }
    if ($existing -and $existing -match '\.agents[/\\]skills') { Say "  OK $canonFwd already in $cfg" }
    elseif ($DryRun) { Say "  [dry-run] would add entry $canonFwd to $cfg" }
    else {
        Ensure-Dir (Split-Path $cfg -Parent)
        if ($existing) {
            $obj = $existing | ConvertFrom-Json
            $entries = @()
            if ($obj.PSObject.Properties['entries']) { $entries = @($obj.entries) }
            $entries += [pscustomobject]@{ path = $canonFwd }
            $out = [ordered]@{}
            if ($obj.PSObject.Properties['inherits']) { $out['inherits'] = $obj.inherits }
            $out['entries'] = $entries
            ($out | ConvertTo-Json -Depth 10) | Set-Content -LiteralPath $cfg -Encoding UTF8
            Say "  appended entry $canonFwd to existing $cfg (other keys preserved)"
        } else {
            $obj = [ordered]@{ entries = @([pscustomobject]@{ path = $canonFwd }) }
            ($obj | ConvertTo-Json -Depth 10) | Set-Content -LiteralPath $cfg -Encoding UTF8
            Say "  created $cfg -> $canonFwd"
        }
    }
}
if (Want 'ClaudeCode') {
    Say '[Claude Code] directory shim'
    Ensure-Junction -Link (Join-Path $HOME '.claude\skills') -Target $Canonical
}
if (Want 'Codex') {
    Say '[Codex] directory shim'
    Ensure-Junction -Link (Join-Path $HOME '.codex\skills') -Target $Canonical
}
if (Want 'Cursor') {
    Say '[Cursor] directory shim'
    Ensure-Junction -Link (Join-Path $HOME '.cursor\skills') -Target $Canonical
}
if (Want 'Kiro') {
    Say '[Kiro] directory shim'
    Ensure-Junction -Link (Join-Path $HOME '.kiro\skills') -Target $Canonical
}
if (Want 'Copilot') {
    Say '[Copilot CLI] directory shim'
    Ensure-Junction -Link (Join-Path $HOME '.copilot\skills') -Target $Canonical
}
Say 'done. Next: verify with a framework discovery check (list the skill names in a fresh session).'
