#!/bin/sh
# Link repo-canonical skills (<repo>/.agents/skills/*) into ~/.agents/skills/.
# On Windows (Git Bash), delegates to scripts/install-skills.ps1 to create
# directory junctions without requiring administrator privileges.
set -eu

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC_ROOT="$REPO_ROOT/.agents/skills"
TARGET_ROOT="${HOME}/.agents/skills"

DRY_RUN=0
COPY=0
FORCE=0
UNINSTALL=0
VERIFY=0

for arg in "$@"; do
    case "$arg" in
        --dry-run|-DryRun) DRY_RUN=1 ;;
        --copy|-Copy) COPY=1 ;;
        --force|-Force) FORCE=1 ;;
        --uninstall|-Uninstall) UNINSTALL=1 ;;
        --verify|-Verify) VERIFY=1 ;;
        -h|--help)
            echo "Usage: $0 [--dry-run] [--copy] [--force] [--uninstall] [--verify]"
            exit 0
            ;;
        *)
            echo "ERROR: unknown option: $arg" >&2
            exit 2
            ;;
    esac
done

case "$(uname -s 2>/dev/null || echo Unknown)" in
    MINGW*|MSYS*|CYGWIN*)
        ps_args=""
        [ "$DRY_RUN" -eq 1 ] && ps_args="$ps_args -DryRun"
        [ "$COPY" -eq 1 ] && ps_args="$ps_args -Copy"
        [ "$FORCE" -eq 1 ] && ps_args="$ps_args -Force"
        [ "$UNINSTALL" -eq 1 ] && ps_args="$ps_args -Uninstall"
        [ "$VERIFY" -eq 1 ] && ps_args="$ps_args -Verify"
        # shellcheck disable=SC2086
        exec powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$REPO_ROOT/scripts/install-skills.ps1" $ps_args
        ;;
esac

[ -d "$SRC_ROOT" ] || { echo "ERROR: repo skills dir missing: $SRC_ROOT" >&2; exit 1; }

echo "== Orbital Media Station skills ($([ "$UNINSTALL" -eq 1 ] && echo uninstall || echo install)) =="
echo "repo:   $SRC_ROOT"
echo "target: $TARGET_ROOT"

if [ "$UNINSTALL" -eq 0 ] && [ ! -d "$TARGET_ROOT" ]; then
    if [ "$DRY_RUN" -eq 1 ]; then
        echo "  [dry-run] mkdir -p $TARGET_ROOT"
    else
        mkdir -p "$TARGET_ROOT"
    fi
fi

skipped=0
for d in "$SRC_ROOT"/*; do
    [ -d "$d" ] || continue
    [ -f "$d/SKILL.md" ] || continue
    name="$(basename "$d")"
    dest="$TARGET_ROOT/$name"

    if [ "$UNINSTALL" -eq 1 ]; then
        if [ -L "$dest" ]; then
            cur="$(readlink "$dest" 2>/dev/null || true)"
            if [ "$cur" = "$d" ]; then
                if [ "$DRY_RUN" -eq 1 ]; then echo "  [dry-run] rm $dest"; else rm "$dest"; echo "  [ok]   unlinked $dest"; fi
            else
                echo "  [skip] $dest points elsewhere ($cur)"
            fi
        elif [ -d "$dest" ]; then
            if [ "$FORCE" -eq 1 ]; then
                if [ "$DRY_RUN" -eq 1 ]; then echo "  [dry-run] rm -rf $dest"; else rm -rf "$dest"; echo "  [ok]   removed $dest"; fi
            else
                echo "  [skip] $dest is a real directory (use --force to remove)"
                skipped=$((skipped + 1))
            fi
        else
            echo "  [ok]   $name not present in $TARGET_ROOT"
        fi
        continue
    fi

    if [ -L "$dest" ]; then
        cur="$(readlink "$dest" 2>/dev/null || true)"
        if [ "$cur" = "$d" ] && [ "$COPY" -eq 0 ]; then
            echo "  [ok]   $name already linked -> $cur"
            continue
        fi
        if [ "$DRY_RUN" -eq 1 ]; then
            echo "  [dry-run] replace link $dest -> $d"
            continue
        fi
        rm "$dest"
    elif [ -e "$dest" ]; then
        if [ "$FORCE" -eq 0 ]; then
            echo "  [skip] $dest is an existing directory (re-run with --force to replace with repo symlink)"
            skipped=$((skipped + 1))
            continue
        fi
        if [ "$DRY_RUN" -eq 1 ]; then
            echo "  [dry-run] replace directory $dest -> $d"
            continue
        fi
        rm -rf "$dest"
    fi

    if [ "$DRY_RUN" -eq 1 ]; then
        echo "  [dry-run] $([ "$COPY" -eq 1 ] && echo cp || echo ln -s) $dest -> $d"
        continue
    fi

    if [ "$COPY" -eq 1 ]; then
        cp -R "$d" "$dest"
        echo "  [ok]   copied $name -> $dest"
    else
        ln -s "$d" "$dest"
        echo "  [ok]   linked $name -> $d (symlink)"
    fi
done

if [ "$UNINSTALL" -eq 0 ] && [ -d "$TARGET_ROOT" ]; then
    for dest in "$TARGET_ROOT"/*; do
        [ -L "$dest" ] || continue
        cur="$(readlink "$dest" 2>/dev/null || true)"
        case "$cur" in
            "$SRC_ROOT"/*)
                if [ ! -e "$cur" ]; then
                    if [ "$DRY_RUN" -eq 1 ]; then
                        echo "  [dry-run] prune stale link $dest -> $cur"
                    else
                        rm "$dest"
                        echo "  [ok]   pruned stale link $(basename "$dest") -> $cur"
                    fi
                fi
                ;;
        esac
    done
fi

if [ "$VERIFY" -eq 1 ]; then
    echo "== Verifying repo skills =="
    for d in "$SRC_ROOT"/*; do
        [ -d "$d" ] || continue
        [ -f "$d/SKILL.md" ] || continue
        name="$(basename "$d")"
        fm_name="$(sed -n '/^---$/,/^---$/s/^name:[[:space:]]*//p' "$d/SKILL.md" | head -n 1 | tr -d "\"' \r")"
        if [ "$fm_name" != "$name" ]; then
            echo "  FAIL  $name: frontmatter name '$fm_name' != '$name'" >&2
            exit 1
        fi
        echo "  ok    $name: name = $fm_name"
    done
fi

if [ "$skipped" -gt 0 ]; then
    echo "$skipped skill(s) skipped (re-run with --force to replace existing real directories)."
fi
