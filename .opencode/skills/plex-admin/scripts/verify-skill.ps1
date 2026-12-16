<#
.SYNOPSIS
  Validate one skill directory (or every skill in the canonical store).
.DESCRIPTION
  Checks: SKILL.md exists, frontmatter name+description present, name matches
  the directory and is lowercase kebab-case, description length, body size,
  relative markdown links resolve (when the skill is inside a repo — a link
  that climbs out of ~/.agents/skills is only checked against -RepoRoot),
  referenced scripts/references files exist, no obvious secret values.
  Read-only. Exit code 1 when any check fails.
.EXAMPLE
  pwsh -NoProfile -File scripts/verify-skill.ps1
  pwsh -NoProfile -File scripts/verify-skill.ps1 -Path ~/.agents/skills/plex-media-server-admin -RepoRoot C:\plex-server\ultimate-plex-stack
#>
[CmdletBinding()]
param(
    [string]$Path,
    [string]$Canonical = (Join-Path $HOME '.agents\skills'),
    [string]$RepoRoot
)

$fail = 0
$warn = 0
function Fail([string]$m) { $script:fail++; Write-Output "  FAIL  $m" }
function Warn([string]$m) { $script:warn++; Write-Output "  warn  $m" }
function Pass([string]$m) { Write-Output "  ok    $m" }

function Resolve-Check([string]$dir, [string]$link) {
    # returns: ok | missing | external | skip
    $filePart = ($link -split '#')[0]
    if (-not $filePart) { return 'skip' }
    # absolute local paths (C:/... or /...) are checked as-is
    if ($filePart -match '^[A-Za-z]:[\\/]' -or $filePart -match '^[\\/]') {
        if (Test-Path -LiteralPath $filePart) { return 'absolute-ok' }
        return 'absolute-missing'
    }
    $full = [IO.Path]::GetFullPath((Join-Path $dir ($filePart -replace '/', '\')))
    $canonFull = [IO.Path]::GetFullPath($Canonical).TrimEnd('\')
    $inCanonical = $full.StartsWith($canonFull + '\', [StringComparison]::OrdinalIgnoreCase)
    $escapesCanonical = (-not $inCanonical) -and ($filePart -match '\.\.')
    if ($escapesCanonical) {
        # relative path out of the global skill dir - only meaningful from a repo copy
        if (-not $isCanonical) {
            if (Test-Path -LiteralPath $full) { return 'ok' }
            return 'missing'
        }
        if ($RepoRoot) {
            $alt = [IO.Path]::GetFullPath((Join-Path $RepoRoot ($filePart -replace '/', '\')))
            if (Test-Path -LiteralPath $alt) { return 'external-ok' }
            return 'external-missing'
        }
        return 'external'
    }
    if (Test-Path -LiteralPath $full) { return 'ok' }
    return 'missing'
}

function Test-Skill([string]$dir, [bool]$isCanonical = $true) {
    $id = Split-Path $dir -Leaf
    Write-Output "== $id ($dir)"
    $skill = Join-Path $dir 'SKILL.md'
    if (-not (Test-Path -LiteralPath $skill)) { Fail "SKILL.md missing"; return }
    $raw = [IO.File]::ReadAllText($skill)
    $m = [regex]::Match($raw, '(?s)\A---\r?\n(.*?)\r?\n---\r?\n')
    if (-not $m.Success) { Fail "no YAML frontmatter block at the top of SKILL.md"; return }
    $fm = $m.Groups[1].Value
    $body = $raw.Substring($m.Length)
    # name
    $nm = [regex]::Match($fm, '(?m)^name\s*:\s*(.+?)\s*$')
    if (-not $nm.Success) { Fail "frontmatter: name missing" }
    else {
        $name = $nm.Groups[1].Value.Trim().Trim('"').Trim("'")
        if ($name -ne $id) { Fail "frontmatter name '$name' != directory '$id' (OpenCode uses the directory as ID; Antigravity requires a lowercase hyphenated name)" }
        else { Pass "name = $name" }
        if ($name -notmatch '^[a-z0-9]+(-[a-z0-9]+)*$') { Fail "name is not lowercase kebab-case" }
        if ($name.Length -gt 64) { Fail "name longer than 64 chars" }
    }
    # description (plain or folded)
    $dm = [regex]::Match($fm, '(?m)^description\s*:\s*(.*)$')
    if (-not $dm.Success) { Fail "frontmatter: description missing" }
    else {
        $val = $dm.Groups[1].Value.Trim()
        if ($val -match '^[>|][-+]?$' -or $val -eq '') {
            $lines = $fm -split "`r?`n"; $idx = -1
            for ($i = 0; $i -lt $lines.Count; $i++) { if ($lines[$i] -match '^description\s*:') { $idx = $i; break } }
            $buf = @(); for ($j = $idx + 1; $j -lt $lines.Count; $j++) { if ($lines[$j] -match '^\s+\S') { $buf += $lines[$j].Trim() } elseif ($lines[$j].Trim() -eq '') { continue } else { break } }
            $val = ($buf -join ' ')
        } else { $val = $val.Trim('"').Trim("'") }
        if ($val.Length -lt 40) { Fail ("description too short ({0} chars) - say what + when" -f $val.Length) }
        elseif ($val.Length -gt 1024) { Warn ("description long ({0} chars); the model sees it for every skill" -f $val.Length) }
        else { Pass "description $($val.Length) chars" }
    }
    # size
    $bodyLines = @($body -split "`r?`n").Count
    if ($bodyLines -gt 300) { Warn "body is $bodyLines lines - move runbooks to references/" } else { Pass "body $bodyLines lines" }
    # links: relative markdown links (ignore http, anchors, mailto, file:)
    $links = [regex]::Matches($body, '\]\(([^)\s]+)') | ForEach-Object { $_.Groups[1].Value } | Sort-Object -Unique
    $ok = 0; $ext = 0; $extMissing = 0; $absOk = 0; $absMissing = 0
    foreach ($l in $links) {
        if ($l -match '^(https?:|mailto:|#|file:)') { continue }
        $r = Resolve-Check $dir $l
        switch ($r) {
            'ok' { $ok++ }
            'missing' { Fail "link missing (relative to skill dir): $l" }
            'external' { $ext++ }
            'external-ok' { $ext++ }
            'external-missing' { Fail "link missing (relative to -RepoRoot): $l"; $extMissing++ }
            'absolute-ok' { $absOk++ }
            'absolute-missing' { Fail "absolute link missing: $l"; $absMissing++ }
        }
    }
    Pass "$ok in-skill link(s), $ext link(s) outside the skill dir, $absOk absolute link(s)"
    if ($absMissing -gt 0) { Fail "$absMissing absolute link(s) missing" }
    if ($RepoRoot -and $extMissing -eq 0 -and $ext -gt 0) { Pass "$ext repo-relative link(s) resolve under $RepoRoot" }
    if ($ext -gt 0 -and -not $RepoRoot) { Warn "$ext link(s) point outside the skill dir (repo-relative); pass -RepoRoot <repo> with the repo copy to check them" }
    # scripts/references referenced without a markdown link
    $scriptRefs = [regex]::Matches($body, '(?<![\w/\\)])((?:scripts|references|examples)/[A-Za-z0-9_./\\-]+)') | ForEach-Object { $_.Groups[1].Value } | Sort-Object -Unique
    foreach ($sr in $scriptRefs) {
        $p = Join-Path $dir ($sr -replace '/', '\')
        if (-not (Test-Path -LiteralPath $p)) { Warn "mentioned path not in this skill dir: $sr (may be the host repo's file)" }
    }
    # obvious secret values (key names are fine)
    $secretPatterns = @(
        '(?i)\b(?:api[_-]?key|token|password|passwd|secret|preshared[_-]?key|private[_-]?key)\b\s*[:=]\s*["'']?[A-Za-z0-9_\-+/=]{16,}',
        '\b(?:sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|xox[abp]-[A-Za-z0-9-]{10,})\b',
        '\beyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{20,}'
    )
    foreach ($sp in $secretPatterns) {
        $hit = [regex]::Match($raw, $sp)
        if ($hit.Success) {
            $sample = $hit.Value
            if ($sample.Length -gt 60) { $sample = $sample.Substring(0, 60) + '...' }
            Fail "possible secret value in SKILL.md (pattern $sp): $sample"
        }
    }
    # supporting files present?
    $extra = @(Get-ChildItem -LiteralPath $dir -Recurse -File | Where-Object { $_.Name -ne 'SKILL.md' })
    Pass "$($extra.Count) supporting file(s)"
}

if ($Path) {
    if (-not (Test-Path -LiteralPath $Path)) { Write-Output "path not found: $Path"; exit 1 }
    $resolved = (Resolve-Path -LiteralPath $Path).Path
    $canonFull = [IO.Path]::GetFullPath($Canonical).TrimEnd('\')
    Test-Skill $resolved ($resolved.StartsWith($canonFull + '\', [StringComparison]::OrdinalIgnoreCase))
} else {
    if (-not (Test-Path -LiteralPath $Canonical)) { Write-Output "canonical store not found: $Canonical"; exit 1 }
    foreach ($d in Get-ChildItem -LiteralPath $Canonical -Directory) { Test-Skill $d.FullName }
}
Write-Output ""
Write-Output ("{0} failure(s), {1} warning(s)" -f $fail, $warn)
if ($fail -gt 0) { exit 1 }
