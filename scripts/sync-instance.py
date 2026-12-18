#!/usr/bin/env python3
"""Sync an external private instance repo into the stack repo's gitignored runtime paths.

Copies:
  - <instance_dir>/.env.config -> <repo_root>/.env.config
  - <instance_dir>/site/       -> <CONFIG_ROOT>/site/pages/ (preserving station-log.json)

Never touches `.env.secrets` or `config/site/station-log.json`.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _read_config_root(env_config_path: Path, repo_root: Path) -> Path:
    raw = "./config"
    if env_config_path.is_file():
        for line in env_config_path.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            k, v = stripped.split("=", 1)
            if k.strip() == "CONFIG_ROOT":
                val = v.split("#", 1)[0].strip().strip('"').strip("'")
                if val:
                    raw = val
                break
    p = Path(raw)
    return p if p.is_absolute() else (repo_root / p).resolve()


def _resolve_instance_dir(repo_root: Path, explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env_val = os.environ.get("INSTANCE_DIR", "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve()

    sibling = repo_root.parent / "cooper-station"
    if sibling.is_dir():
        return sibling.resolve()

    raise SystemExit(
        "ERROR: Could not locate instance repo. Pass --instance-dir <path> or set INSTANCE_DIR."
    )


def _sync_tree(src_dir: Path, dst_dir: Path, *, dry_run: bool) -> tuple[int, int]:
    copied = 0
    removed = 0
    src_files: set[Path] = set()

    for item in sorted(src_dir.rglob("*")):
        rel = item.relative_to(src_dir)
        if item.name == ".git" or ".git" in rel.parts:
            continue
        if item.is_file():
            src_files.add(rel)
            target = dst_dir / rel
            if not target.is_file() or item.read_bytes() != target.read_bytes():
                if not dry_run:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(item, target)
                copied += 1

    if dst_dir.is_dir():
        for item in sorted(dst_dir.rglob("*"), reverse=True):
            rel = item.relative_to(dst_dir)
            if item.is_file() and rel not in src_files:
                if not dry_run:
                    item.unlink()
                removed += 1
            elif item.is_dir() and not any(item.iterdir()):
                if not dry_run:
                    item.rmdir()

    return copied, removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync private instance repo into stack runtime paths.")
    parser.add_argument("--instance-dir", default=None, help="Path to private instance repo (or INSTANCE_DIR env)")
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without modifying files")
    args = parser.parse_args(argv)

    instance_dir = _resolve_instance_dir(REPO_ROOT, args.instance_dir)
    if not instance_dir.is_dir():
        print(f"ERROR: Instance directory does not exist: {instance_dir}", file=sys.stderr)
        return 1

    src_env = instance_dir / ".env.config"
    if not src_env.is_file():
        print(f"ERROR: Missing {src_env}", file=sys.stderr)
        return 1

    dst_env = REPO_ROOT / ".env.config"
    env_changed = not dst_env.is_file() or src_env.read_bytes() != dst_env.read_bytes()
    if env_changed and not args.dry_run:
        shutil.copy2(src_env, dst_env)

    config_root = _read_config_root(src_env, REPO_ROOT)
    src_site = instance_dir / "site"
    dst_site = config_root / "site" / "pages"

    site_copied = 0
    site_removed = 0
    if src_site.is_dir():
        if not args.dry_run:
            dst_site.mkdir(parents=True, exist_ok=True)
        site_copied, site_removed = _sync_tree(src_site, dst_site, dry_run=args.dry_run)

    prefix = "[dry-run] " if args.dry_run else ""
    print(f"==> {prefix}Instance sync from {instance_dir}")
    print(f"    .env.config -> {dst_env} ({'updated' if env_changed else 'up to date'})")
    if src_site.is_dir():
        print(f"    site/ -> {dst_site} ({site_copied} updated, {site_removed} removed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
