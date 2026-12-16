<#
.SYNOPSIS
  Inspect this machine for agent frameworks and the skills each can see.
.DESCRIPTION
  Reports each known framework as active / installed / absent, based on evidence
  (CLI on PATH, config dirs, user config files, env vars, parent-app state).
  Then lists the skills in the canonical store (~/.agents/skills) and flags
  framework dirs that do not yet point at it.
  PowerShell 5.1 + PowerShell 7 compatible. Read-only.
.EXAMPLE
  pwsh -NoProfile -File scripts/detect-frameworks.ps1
  pwsh -NoProfile -File scripts/detect-frameworks.ps1 -ListSkills
#>
[CmdletBinding()]
param(
    [string]$Canonical = (Join-Path $HOME '.agents\skills'),
    [switch]$ListSkills
)

$ErrorActionPreference = 'SilentlyContinue'
$checks = @()

function Has-Cmd([string]$name) {
    $c = Get-Command $name -ErrorAction SilentlyContinue
    return [bool]$c
}
function Has-Path([string]$p) {
    return (Test-Path -LiteralPath $p)
}
function Get-SkillDirs([string]$path) {
    if (-not (Test-Path -LiteralPath $path)) { return @() }
    return @(Get-ChildItem -LiteralPath $path -Directory -ErrorAction SilentlyContinue | ForEach-Object { $_.Name })
}
function Get-Frontmatter([string]$skillFile) {
    # small reader for YAML frontmatter name + description (incl. folded >- blocks)
    try { $raw = [IO.File]::ReadAllText($skillFile) } catch { return $null }
    $m = [regex]::Match($raw, '(?s)\A---\r?\n(.*?)\r?\n---')
    if (-not $m.Success) { return $null }
    $fm = $m.Groups[1].Value
    $out = @{ Name = $null; Description = $null; HasFrontmatter = $false; Body = $raw.Substring($m.Length) }
    $out.HasFrontmatter = $true
    foreach ($field in 'name', 'description') {
        $mm = [regex]::Match($fm, "(?m)^$field\s*:\s*(.*)$")
        if ($mm.Success) {
            $val = $mm.Groups[1].Value.Trim()
            if ($val -match '^[>|][-+]?$' -or $val -eq '') {
                # folded/literal block: take following indented lines until a non-indented key
                $lines = $fm -split "`r?`n"
                $idx = -1
                for ($i = 0; $i -lt $lines.Count; $i++) { if ($lines[$i] -match "^$field\s*:") { $idx = $i; break } }
                $buf = @()
                for ($j = $idx + 1; $j -lt $lines.Count; $j++) {
                    if ($lines[$j] -match '^\s+\S') { $buf += $lines[$j].Trim() }
                    elseif ($lines[$j].Trim() -eq '') { continue }
                    else { break }
                }
                $val = ($buf -join ' ')
            } else {
                $val = $val.Trim('"').Trim("'")
            }
            $out[$field.Substring(0,1).ToUpper() + $field.Substring(1)] = $val
        }
    }
    return $out
}

# --- framework catalogue -----------------------------------------------------
# Each: name, evidence paths (any exist => installed), strong evidence (=> active),
# env patterns, config path, native skills dir(s), shim path.
$appData = $env:APPDATA
$localAppData = $env:LOCALAPPDATA
$frameworks = @(
    @{
        Name = 'OpenCode'
        Commands = @('opencode')
        Paths = @("$HOME\.config\opencode", "$HOME\.config\opencode\opencode.jsonc", "$HOME\.config\opencode\opencode.json")
        Strong = @("$HOME\.config\opencode\opencode.jsonc", "$HOME\.config\opencode\opencode.json")
        Env = @('OPENCODE', 'OPENCODE_SESSION_ID', 'AI_AGENT')
        Config = "$HOME\.config\opencode\opencode.jsonc"
        NativeUser = @("$HOME\.config\opencode\skills")
        Compat = @("$HOME\.agents\skills", "$HOME\.claude\skills")
        Shim = $null   # config entry, not a directory shim
        ConfigHint = '"skills": ["~/.agents/skills"]'
    },
    @{
        Name = 'Antigravity'
        Commands = @('agy')
        Paths = @("$HOME\.gemini\config", "$HOME\.gemini\config\skills.json", "$HOME\.gemini\antigravity-cli", "$localAppData\agy\bin\agy.exe")
        Strong = @("$HOME\.gemini\config\skills.json", "$HOME\.gemini\antigravity-cli")
        Env = @()
        Config = "$HOME\.gemini\config\skills.json"
        NativeUser = @("$HOME\.gemini\config\skills")
        Compat = @("$HOME\.agents\skills")
        Shim = $null   # config entry
        ConfigHint = '{"entries":[{"path":"<home>/.agents/skills"}]}'
    },
    @{
        Name = 'Claude Code'
        Commands = @('claude')
        Paths = @("$HOME\.claude", "$HOME\.claude\settings.json", "$HOME\.claude.json")
        Strong = @("$HOME\.claude\settings.json", "$HOME\.claude.json")
        # ~/.claude/ide is created by T3 Code desktop — not strong evidence on its own
        Env = @('CLAUDE_CODE', 'ANTHROPIC_API_KEY')
        Config = "$HOME\.claude\settings.json"
        NativeUser = @("$HOME\.claude\skills")
        Compat = @("$HOME\.agents\skills")
        Shim = "$HOME\.claude\skills"
        ConfigHint = 'junction ~/.claude/skills -> ~/.agents/skills'
    },
    @{
        Name = 'Codex'
        Commands = @('codex')
        Paths = @("$HOME\.codex", "$HOME\.codex\config.toml")
        Strong = @("$HOME\.codex", "$HOME\.codex\config.toml")
        Env = @('CODEX_HOME')
        Config = "$HOME\.codex\config.toml"
        NativeUser = @("$HOME\.codex\skills", "$HOME\.agents\skills")
        Compat = @("$HOME\.agents\skills")
        Shim = "$HOME\.codex\skills"
        ConfigHint = 'junction ~/.codex/skills -> ~/.agents/skills (or rely on ~/.agents/skills)'
    },
    @{
        Name = 'Cursor'
        Commands = @('cursor')
        Paths = @("$HOME\.cursor\skills", "$HOME\.cursor\cli-config.json")
        Strong = @("$HOME\.cursor\skills")
        Env = @('CURSOR_TRACE_ID')
        Config = "$HOME\.cursor"
        NativeUser = @("$HOME\.cursor\skills")
        Compat = @("$HOME\.agents\skills")
        Shim = "$HOME\.cursor\skills"
        ConfigHint = 'junction ~/.cursor/skills -> ~/.agents/skills'
    },
    @{
        Name = 'Kiro'
        Commands = @('kiro')
        Paths = @("$HOME\.kiro")
        Strong = @("$HOME\.kiro")
        Env = @()
        Config = "$HOME\.kiro"
        NativeUser = @("$HOME\.kiro\skills")
        Compat = @("$HOME\.agents\skills")
        Shim = "$HOME\.kiro\skills"
        ConfigHint = 'junction ~/.kiro/skills -> ~/.agents/skills'
    },
    @{
        Name = 'GitHub Copilot CLI'
        Commands = @('copilot')
        Paths = @("$HOME\.copilot", "$HOME\.config\github-copilot")
        Strong = @("$HOME\.copilot")
        Env = @()
        Config = "$HOME\.copilot"
        NativeUser = @("$HOME\.copilot\skills")
        Compat = @("$HOME\.agents\skills")
        Shim = "$HOME\.copilot\skills"
        ConfigHint = 'junction ~/.copilot/skills -> ~/.agents/skills'
    }
)

Write-Output "== Agent framework detection =="
Write-Output ("home: {0}" -f $HOME)
Write-Output ("canonical: {0} (exists: {1})" -f $Canonical, (Test-Path -LiteralPath $Canonical))
Write-Output ""

$rows = @()
foreach ($fw in $frameworks) {
    $evidence = @()
    $active = $false
    foreach ($c in $fw.Commands) { if (Has-Cmd $c) { $evidence += "cli:$c"; $active = $true } }
    foreach ($p in $fw.Paths) { if (Has-Path $p) { $evidence += "path:$p" } }
    foreach ($p in $fw.Strong) { if (Has-Path $p) { $active = $true } }
    foreach ($e in $fw.Env) { if (Test-Path "Env:$e") { $evidence += "env:$e"; $active = $true } }
    # a shim/native dir we created (or that pre-exists) is evidence the framework is in use
    if ($fw.Shim -and (Test-Path -LiteralPath $fw.Shim)) {
        $ev = "shim:$($fw.Shim)"
        if ($evidence -notcontains $ev) { $evidence += $ev }
        # only a link pointing at the canonical store counts as "active" evidence
        $it = Get-Item -LiteralPath $fw.Shim -Force -ErrorAction SilentlyContinue
        if ($it -and $it.LinkType -and (($it.Target -join ' ') -match '\.agents[/\\]skills$')) { $active = $true }
    }
    $state = if ($active) { 'ACTIVE' } elseif ($evidence.Count -gt 0) { 'installed?' } else { 'absent' }
    $rows += [pscustomobject]@{ Framework = $fw.Name; State = $state; Evidence = ($evidence -join '; '); Config = $fw.Config; Native = ($fw.NativeUser -join ', '); Compat = ($fw.Compat -join ', ') ; Shim = $fw.Shim; Hint = $fw.ConfigHint }
}
$rows | Format-Table Framework, State, Evidence -AutoSize | Out-String -Width 200 | Write-Output

Write-Output "== Skills in canonical store =="
if (-not (Test-Path -LiteralPath $Canonical)) {
    Write-Output " (missing) $Canonical"
} else {
    $dirs = @(Get-ChildItem -LiteralPath $Canonical -Directory)
    foreach ($d in $dirs) {
        $skill = Join-Path $d.FullName 'SKILL.md'
        if (Test-Path -LiteralPath $skill) {
            $fm = Get-Frontmatter $skill
            $desc = if ($fm -and $fm.Description) { $fm.Description } else { '(no description)' }
            Write-Output (" - {0}  [{1} chars] {2}" -f $d.Name, ($desc.Length), ($desc.Substring(0, [Math]::Min(110, $desc.Length))))
        } else {
            Write-Output (" - {0}  (missing SKILL.md)" -f $d.Name)
        }
    }
}

Write-Output ""
Write-Output "== Frameworks that can see the canonical store =="
foreach ($r in $rows | Where-Object { $_.State -ne 'absent' }) {
    $cfg = $r.Config
    $visible = $false; $how = ''
    if ($r.Framework -eq 'OpenCode') {
        if (Test-Path -LiteralPath $cfg) {
            $txt = Get-Content -LiteralPath $cfg -Raw -ErrorAction SilentlyContinue
            if ($txt -match '\.agents[/\\]skills') { $visible = $true; $how = "config entry in $cfg" }
        }
        if (-not $visible) { $visible = $true; $how = 'auto-discovery (v2 reads ~/.agents/skills)' }
    } elseif ($r.Framework -eq 'Antigravity') {
        if (Test-Path -LiteralPath $cfg) {
            $txt = Get-Content -LiteralPath $cfg -Raw -ErrorAction SilentlyContinue
            if ($txt -match '\.agents[/\\]skills') { $visible = $true; $how = "entries in $cfg" }
        }
        if (-not $visible) { $how = "NOT configured: add entry -> $(Join-Path $Canonical '' ) to $cfg" }
    } else {
        # directory shim or native path pointing at the canonical dir
        $resolved = $false
        foreach ($cand in @($r.Shim) + ($r.Compat -split ', ')) {
            if (-not $cand -or -not (Test-Path -LiteralPath $cand)) { continue }
            $item = Get-Item -LiteralPath $cand
            if ($item.LinkType -and $item.Target -and ($item.Target -join ' ').TrimEnd('\','/') -match '\.agents[/\\]skills$') { $resolved = $true }
        }
        if ($resolved) { $visible = $true; $how = 'shim/junction or native ~/.agents/skills' }
        else { $how = "NOT wired: $($r.Hint)" }
    }
    Write-Output (" - {0,-18} {1} {2}" -f $r.Framework, ($(if ($visible) { 'YES' } else { 'no ' })), $how)
}

Write-Output ""
Write-Output "== Exact files / links =="
foreach ($r in $rows | Where-Object { $_.State -ne 'absent' }) {
    Write-Output ("{0}: config={1}; native={2}; compat={3}" -f $r.Framework, $r.Config, $r.Native, $r.Compat)
    if ($r.Shim) {
        $sh = $r.Shim
        if (Test-Path -LiteralPath $sh) {
            $it = Get-Item -LiteralPath $sh -Force
            if ($it.LinkType) { Write-Output ("   shim: {0} ({1} -> {2})" -f $sh, $it.LinkType, ($it.Target -join ',')) }
            else { Write-Output ("   shim: {0} is a real directory with {1} item(s)" -f $sh, @(Get-ChildItem -LiteralPath $sh -Force).Count) }
        } else { Write-Output ("   shim: {0} not present" -f $sh) }
    }
}

if ($ListSkills) {
    Write-Output ""
    Write-Output "== Per-framework skill listing (best effort) =="
    foreach ($fw in $frameworks) {
        Write-Output ("{0}:" -f $fw.Name)
        foreach ($p in @($fw.NativeUser) + @($fw.Compat)) {
            $names = @(Get-SkillDirs $p)
            if ($names.Count -gt 0) { Write-Output ("   {0}: {1}" -f $p, ($names -join ', ')) }
        }
    }
}
