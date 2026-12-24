#Requires -Version 5.1
<#
.SYNOPSIS
  Link repo-canonical skills (<repo>/.agents/skills/*) into ~/.agents/skills/.
.DESCRIPTION
  Creates Windows directory junctions (or copies with -Copy / fallback) from
  ~/.agents/skills/<skill> to <repo>/.agents/skills/<skill> so agent harnesses
  running outside the repo root share the repo's canonical skills with zero
  copy drift. Global skills in ~/.agents/skills/ are left untouched.
.EXAMPLE
  .\scripts\install-skills.ps1 -DryRun
  .\scripts\install-skills.ps1 -Force -Verify
  .\scripts\install-skills.ps1 -Uninstall
#>
[CmdletBinding()]
param(
    [string]$RepoRoot,
    [string]$TargetRoot,
    [switch]$DryRun,
    [switch]$Copy,
    [switch]$Force,
    [switch]$Uninstall,
    [switch]$Verify
)

$ErrorActionPreference = 'Stop'

if (-not $RepoRoot) { $RepoRoot = Split-Path -Parent $PSScriptRoot }
if (-not $TargetRoot) { $TargetRoot = Join-Path $HOME '.agents\skills' }

$RepoRoot = [IO.Path]::GetFullPath($RepoRoot)
$SkillsSrcRoot = Join-Path $RepoRoot '.agents\skills'

if (-not (Test-Path -LiteralPath $SkillsSrcRoot)) {
    Write-Error "Repo skills directory not found: $SkillsSrcRoot"
    exit 1
}

function Normalize-Path([string]$p) {
    return [IO.Path]::GetFullPath($p).TrimEnd('\', '/')
}

function Test-RepoSkills([string[]]$SkillDirs) {
    $failures = 0
    foreach ($dir in $SkillDirs) {
        $id = Split-Path $dir -Leaf
        $skillFile = Join-Path $dir 'SKILL.md'
        if (-not (Test-Path -LiteralPath $skillFile)) {
            Write-Output "  FAIL  ${id}: SKILL.md missing"
            $failures++
            continue
        }
        $raw = [IO.File]::ReadAllText($skillFile)
        $m = [regex]::Match($raw, '(?s)\A---\r?\n(.*?)\r?\n---\r?\n')
        if (-not $m.Success) {
            Write-Output "  FAIL  ${id}: missing YAML frontmatter"
            $failures++
            continue
        }
        $fm = $m.Groups[1].Value
        $body = $raw.Substring($m.Length)
        $nm = [regex]::Match($fm, '(?m)^name\s*:\s*(.+?)\s*$')
        $name = if ($nm.Success) { $nm.Groups[1].Value.Trim().Trim('"').Trim("'") } else { '' }
        if ($name -ne $id) {
            Write-Output "  FAIL  ${id}: frontmatter name '$name' != directory '$id'"
            $failures++
        } elseif ($name -notmatch '^[a-z0-9]+(-[a-z0-9]+)*$') {
            Write-Output "  FAIL  ${id}: name is not lowercase kebab-case"
            $failures++
        } else {
            Write-Output "  ok    ${id}: name = $name"
        }

        $links = [regex]::Matches($body, '\]\(([^)#\s]+)') | ForEach-Object { $_.Groups[1].Value } | Sort-Object -Unique
        foreach ($l in $links) {
            if ($l -match '^(https?:|mailto:|file:)') { continue }
            $resolved = [IO.Path]::GetFullPath((Join-Path $dir ($l -replace '/', '\')))
            if (-not (Test-Path -LiteralPath $resolved)) {
                Write-Output "  FAIL  ${id}: broken link '$l' (resolved: $resolved)"
                $failures++
            }
        }
    }
    return $failures
}

$skillDirs = @(Get-ChildItem -LiteralPath $SkillsSrcRoot -Directory | Where-Object {
    Test-Path -LiteralPath (Join-Path $_.FullName 'SKILL.md')
})

if ($skillDirs.Count -eq 0) {
    Write-Output "No skills found under $SkillsSrcRoot"
    exit 0
}

Write-Output "== Orbital Media Station skills ($(if ($Uninstall) { 'uninstall' } else { 'install' })) =="
Write-Output "repo:   $SkillsSrcRoot"
Write-Output "target: $TargetRoot"

if (-not $Uninstall -and -not (Test-Path -LiteralPath $TargetRoot)) {
    if ($DryRun) {
        Write-Output "  [dry-run] mkdir $TargetRoot"
    } else {
        New-Item -ItemType Directory -Path $TargetRoot -Force | Out-Null
        Write-Output "  created $TargetRoot"
    }
}

$skipped = 0
foreach ($d in $skillDirs) {
    $name = $d.Name
    $src = Normalize-Path $d.FullName
    $dest = Join-Path $TargetRoot $name

    if ($Uninstall) {
        if (-not (Test-Path -LiteralPath $dest)) {
            Write-Output "  [ok]   $name not present in $TargetRoot"
            continue
        }
        $it = Get-Item -LiteralPath $dest -Force
        if ($it.LinkType) {
            $cur = Normalize-Path (($it.Target | Select-Object -First 1))
            if ($cur -ieq $src) {
                if ($DryRun) { Write-Output "  [dry-run] unlink $dest" }
                else { [IO.Directory]::Delete($dest); Write-Output "  [ok]   unlinked $dest" }
            } else {
                Write-Output "  [skip] $dest points elsewhere ($cur)"
            }
        } elseif ($Force) {
            if ($DryRun) { Write-Output "  [dry-run] remove directory $dest" }
            else { Remove-Item -LiteralPath $dest -Recurse -Force; Write-Output "  [ok]   removed $dest" }
        } else {
            Write-Output "  [skip] $dest is a real directory (use -Force to remove)"
            $skipped++
        }
        continue
    }

    if (Test-Path -LiteralPath $dest) {
        $it = Get-Item -LiteralPath $dest -Force
        if ($it.LinkType) {
            $cur = ($it.Target | Select-Object -First 1)
            if ($cur -and ((Normalize-Path $cur) -ieq $src) -and -not $Copy) {
                Write-Output "  [ok]   $name already linked -> $cur"
                continue
            }
            if ($DryRun) {
                Write-Output "  [dry-run] replace link $dest -> $src"
                continue
            }
            [IO.Directory]::Delete($dest)
        } else {
            if (-not $Force) {
                Write-Output "  [skip] $dest is an existing real directory (re-run with -Force to replace with repo link)"
                $skipped++
                continue
            }
            if ($DryRun) {
                Write-Output "  [dry-run] replace directory $dest -> $src"
                continue
            }
            Remove-Item -LiteralPath $dest -Recurse -Force
        }
    }

    if ($DryRun) {
        Write-Output "  [dry-run] $(if ($Copy) { 'copy' } else { 'junction' }) $dest -> $src"
        continue
    }

    if ($Copy) {
        Copy-Item -LiteralPath $src -Destination $dest -Recurse -Force
        Write-Output "  [ok]   copied $name -> $dest"
        continue
    }

    try {
        New-Item -ItemType Junction -Path $dest -Target $src | Out-Null
        Write-Output "  [ok]   linked $name -> $src (junction)"
    } catch {
        Write-Output "  [warn] junction failed ($($_.Exception.Message)); falling back to copy"
        Copy-Item -LiteralPath $src -Destination $dest -Recurse -Force
        Write-Output "  [ok]   copied $name -> $dest"
    }
}

if (-not $Uninstall) {
    $srcPrefix = (Normalize-Path $SkillsSrcRoot) + [IO.Path]::DirectorySeparatorChar
    foreach ($existing in @(Get-ChildItem -LiteralPath $TargetRoot -Force -ErrorAction SilentlyContinue)) {
        if (-not $existing.LinkType) { continue }
        $target = ($existing.Target | Select-Object -First 1)
        if (-not $target) { continue }
        $normTarget = Normalize-Path $target
        if ($normTarget.StartsWith($srcPrefix, [StringComparison]::OrdinalIgnoreCase) -and -not (Test-Path -LiteralPath $normTarget)) {
            if ($DryRun) {
                Write-Output "  [dry-run] prune stale link $($existing.FullName) -> $normTarget"
            } else {
                [IO.Directory]::Delete($existing.FullName)
                Write-Output "  [ok]   pruned stale link $($existing.Name) -> $normTarget"
            }
        }
    }

    $targetGit = Join-Path $TargetRoot '.git'
    if (Test-Path -LiteralPath $targetGit) {
        $excludeFile = Join-Path $targetGit 'info\exclude'
        if ((Get-Item -LiteralPath $targetGit -Force).PSIsContainer -eq $false -and (Get-Command git -ErrorAction SilentlyContinue)) {
            $gitExclude = git -C $TargetRoot rev-parse --git-path info/exclude 2>$null
            if ($LASTEXITCODE -eq 0 -and $gitExclude) {
                $excludeFile = if ([IO.Path]::IsPathRooted($gitExclude)) { $gitExclude } else { Join-Path $TargetRoot $gitExclude }
            }
        }
        $existingLines = @()
        if (Test-Path -LiteralPath $excludeFile) {
            $existingLines = @(Get-Content -LiteralPath $excludeFile | ForEach-Object { $_.Trim() })
        }
        $toAdd = @()
        foreach ($d in $skillDirs) {
            $n = $d.Name
            if (($existingLines -notcontains $n) -and ($existingLines -notcontains "/$n") -and ($existingLines -notcontains "/$n/") -and ($existingLines -notcontains "$n/")) {
                $toAdd += "/$n"
            }
        }
        if ($toAdd.Count -gt 0) {
            if ($DryRun) {
                Write-Output "  [dry-run] add to ${excludeFile}: $($toAdd -join ', ')"
            } else {
                $infoDir = Split-Path -Parent $excludeFile
                if (-not (Test-Path -LiteralPath $infoDir)) { New-Item -ItemType Directory -Path $infoDir -Force | Out-Null }
                $enc = New-Object Text.UTF8Encoding($false)
                $prefix = ''
                if (Test-Path -LiteralPath $excludeFile) {
                    $curText = [IO.File]::ReadAllText($excludeFile)
                    if ($curText.Length -gt 0 -and -not $curText.EndsWith("`n")) { $prefix = "`n" }
                }
                [IO.File]::AppendAllText($excludeFile, $prefix + ($toAdd -join "`n") + "`n", $enc)
                Write-Output "  [ok]   excluded in ${excludeFile}: $($toAdd -join ', ')"
            }
        } else {
            Write-Output "  [ok]   linked skills already excluded in $excludeFile"
        }
    }

    $agCfg = Join-Path $HOME '.gemini\config\skills.json'
    $ocCfg = Join-Path $HOME '.config\opencode\opencode.jsonc'
    if ((Test-Path -LiteralPath $agCfg) -and ((Get-Content -LiteralPath $agCfg -Raw) -notmatch '\.agents[/\\]skills')) {
        Write-Output "  [hint] $agCfg does not list ~/.agents/skills yet"
    }
    if ((Test-Path -LiteralPath $ocCfg) -and ((Get-Content -LiteralPath $ocCfg -Raw) -notmatch '\.agents[/\\]skills')) {
        Write-Output "  [hint] $ocCfg does not list ~/.agents/skills yet (OpenCode v2 auto-discovers it)"
    }
}

if ($Verify) {
    Write-Output "== Verifying repo skills =="
    $failures = Test-RepoSkills ($skillDirs | ForEach-Object { $_.FullName })
    if ($failures -gt 0) {
        Write-Error "$failures skill verification failure(s)"
        exit 1
    }
}

if ($skipped -gt 0) {
    Write-Output "$skipped skill(s) skipped (re-run with -Force to replace existing real directories)."
}
