#!/usr/bin/env python3
"""Cross-platform, idempotent Plex Media Server configuration applier (stdlib only).

Manages what CAN be enforced declaratively via Plex's HTTP API:
  1. Core server preferences (`PUT /:/prefs?...`):
       - FriendlyName                     <- PLEX_FRIENDLY_NAME (.env.config)
       - customConnections                <- PLEX_LAN_URL (.env.config)
       - PublishServerOnPlexOnlineKey     <- 1
       - ManualPortMappingMode            <- 1
       - ManualPortMappingPort            <- 32400
       - DlnaEnabled                      <- 0
       - AcceptedEULA                     <- 1
       - ScheduledLibraryUpdatesEnabled   <- 1
       - ScheduledLibraryUpdateInterval   <- PLEX_SCAN_INTERVAL (.env.config, default 3600)
       - autoEmptyTrash                   <- 1
       - FSEventLibraryUpdatesEnabled     <- 0
       - FSEventLibraryPartialScanEnabled <- 0
  2. Missing library sections (`POST /library/sections?...` when absent):
       - Movies (type=movie, /movies)
       - TV     (type=show,  /tv)

Inherent server state (PlexOnlineToken, MachineIdentifier, CertificateUUID,
plex.tv friend shares, watch history, SQLite DB & metadata) stays in
`config/plex/` backups and is never overwritten.

Token resolution order (never printed):
  1. `PLEX_ADMIN_TOKEN` (env / `.env.secrets`)
  2. `PlexOnlineToken` from `Preferences.xml` under `CONFIG_ROOT`
  3. `PlexOnlineToken` from Windows Registry (`HKCU\\Software\\Plex, Inc.\\Plex Media Server`)
  4. `PLEX_LOCAL_TOKEN` fallback
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

DEFAULT_PLEX_URL = "http://localhost:32400"
ALLOWED_SCAN_INTERVALS = (900, 1800, 3600, 7200, 21600, 43200, 86400)

DESIRED_LIBRARIES: tuple[dict[str, str], ...] = (
    {
        "name": "Movies",
        "type": "movie",
        "location": "/movies",
        "agent": "tv.plex.agents.movie",
        "scanner": "Plex Movie",
        "language": "en-US",
    },
    {
        "name": "TV",
        "type": "show",
        "location": "/tv",
        "agent": "tv.plex.agents.series",
        "scanner": "Plex TV Series",
        "language": "en-US",
    },
)


class PlexApplyError(RuntimeError):
    """Operational error reported cleanly without printing tokens."""


def _is_placeholder(val: str | None) -> bool:
    if val is None:
        return True
    cleaned = val.strip().strip('"').strip("'")
    return not cleaned or cleaned.startswith("your_")


def _read_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, raw_val = stripped.split("=", 1)
        key = key.strip()
        val = raw_val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        out[key] = val
    return out


def _resolve_env(repo_root: Path, env_file: Path | None, config_file: Path | None) -> dict[str, str]:
    merged: dict[str, str] = {}
    merged.update(_read_env_file(config_file or (repo_root / ".env.config")))
    merged.update(_read_env_file(env_file or (repo_root / ".env.secrets")))
    for k, v in os.environ.items():
        if v != "":
            merged[k] = v
    return merged


def _resolve_host_path(raw: str, repo_root: Path) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else (repo_root / p)


def _default_prefs_path(repo_root: Path, env: dict[str, str]) -> Path:
    cfg_root = _resolve_host_path(env.get("CONFIG_ROOT") or "config", repo_root)
    return cfg_root / "plex" / "Library" / "Application Support" / "Plex Media Server" / "Preferences.xml"


def _desired_libraries(env: dict[str, str] | None = None) -> tuple[dict[str, str], ...]:
    src = env or {}
    movies_loc = (src.get("PLEX_MOVIES_PATH") or "/movies").strip()
    tv_loc = (src.get("PLEX_TV_PATH") or "/tv").strip()
    return (
        {
            "name": "Movies",
            "type": "movie",
            "location": movies_loc,
            "agent": "tv.plex.agents.movie",
            "scanner": "Plex Movie",
            "language": "en-US",
        },
        {
            "name": "TV",
            "type": "show",
            "location": tv_loc,
            "agent": "tv.plex.agents.series",
            "scanner": "Plex TV Series",
            "language": "en-US",
        },
    )


def _read_registry_plex_token() -> str:
    if os.name != "nt":
        return ""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Plex, Inc.\Plex Media Server") as key:
            val, _ = winreg.QueryValueEx(key, "PlexOnlineToken")
            return str(val or "").strip()
    except OSError:
        return ""


def _bool_env(env: dict[str, str], key: str, default: bool = False) -> bool:
    raw = env.get(key)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).split("#", 1)[0].strip().strip('"').strip("'").lower() in ("1", "true", "yes", "on")


def _norm_location(path: str) -> str:
    p = str(path or "").strip().rstrip("/\\")
    if len(p) >= 2 and p[1] == ":":
        return p.replace("/", "\\").lower()
    return p


def resolve_plex_token(
    *,
    env: dict[str, str],
    prefs_file: Path,
    cli_token: str | None = None,
) -> tuple[str, str]:
    """Return `(token, source_label)` without ever exposing the token string."""
    if cli_token and not _is_placeholder(cli_token):
        return cli_token.strip(), "cli"
    if not _is_placeholder(env.get("PLEX_ADMIN_TOKEN")):
        return env["PLEX_ADMIN_TOKEN"].strip(), "PLEX_ADMIN_TOKEN"
    if prefs_file.is_file():
        try:
            root = ET.parse(prefs_file).getroot()
            online_tok = (root.attrib.get("PlexOnlineToken") or "").strip()
            if online_tok:
                return online_tok, "Preferences.xml:PlexOnlineToken"
        except ET.ParseError:
            pass
    reg_tok = _read_registry_plex_token()
    if reg_tok:
        return reg_tok, "WindowsRegistry:PlexOnlineToken"
    if not _is_placeholder(env.get("PLEX_LOCAL_TOKEN")):
        return env["PLEX_LOCAL_TOKEN"].strip(), "PLEX_LOCAL_TOKEN"
    return "", ""


class PlexClient:
    """Thin stdlib Plex HTTP client using X-Plex-Token."""

    def __init__(self, base_url: str, token: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token

    def request_json(self, method: str, path: str) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        headers = {"Accept": "application/json"}
        if self.token:
            headers["X-Plex-Token"] = self.token
        req = urllib.request.Request(url, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            if exc.code == 401:
                raise PlexApplyError(
                    f"Plex {method} {path} returned HTTP 401 Unauthorized (check PLEX_ADMIN_TOKEN)"
                ) from exc
            raise PlexApplyError(f"Plex {method} {path} failed (HTTP {exc.code}): {detail}") from exc
        except urllib.error.URLError as exc:
            raise PlexApplyError(f"Plex {method} {path} unreachable: {exc.reason}") from exc

    def get_prefs(self) -> dict[str, dict[str, Any]]:
        data = self.request_json("GET", "/:/prefs")
        settings = (data.get("MediaContainer") or {}).get("Setting") or []
        return {str(item["id"]): item for item in settings if "id" in item}

    def set_prefs(self, updates: dict[str, Any]) -> None:
        query = urllib.parse.urlencode(updates)
        self.request_json("PUT", f"/:/prefs?{query}")

    def get_sections(self) -> list[dict[str, Any]]:
        data = self.request_json("GET", "/library/sections")
        return list((data.get("MediaContainer") or {}).get("Directory") or [])

    def create_section(self, spec: dict[str, str]) -> None:
        params = {
            "name": spec["name"],
            "type": spec["type"],
            "agent": spec["agent"],
            "scanner": spec["scanner"],
            "language": spec["language"],
            "location": spec["location"],
        }
        query = urllib.parse.urlencode(params)
        self.request_json("POST", f"/library/sections?{query}")


def _probe_identity(base_url: str) -> bool:
    req = urllib.request.Request(f"{base_url.rstrip('/')}/identity", headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status == 200
    except Exception:
        return False


def _normalize_pref_value(raw: Any, kind: str) -> Any:
    if kind == "bool":
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in ("1", "true", "yes")
    if kind == "int":
        return int(raw)
    return "" if raw is None else str(raw)


def _resolve_scan_interval(env: dict[str, str]) -> int:
    raw = (env.get("PLEX_SCAN_INTERVAL") or "3600").strip()
    try:
        interval = int(raw)
    except ValueError as exc:
        raise PlexApplyError(f"PLEX_SCAN_INTERVAL={raw!r} is not an integer") from exc
    if interval not in ALLOWED_SCAN_INTERVALS:
        allowed = ", ".join(str(v) for v in ALLOWED_SCAN_INTERVALS)
        raise PlexApplyError(f"PLEX_SCAN_INTERVAL={interval} must be one of: {allowed}")
    return interval


def _desired_prefs(env: dict[str, str]) -> list[tuple[str, str, Any]]:
    friendly_name = (env.get("PLEX_FRIENDLY_NAME") or "Media Station").strip()
    lan_url = (env.get("PLEX_LAN_URL") or "http://192.168.1.124:32400").strip()
    scan_interval = _resolve_scan_interval(env)
    fs_events = _bool_env(env, "PLEX_FS_EVENTS", False)
    return [
        ("FriendlyName", "text", friendly_name),
        ("customConnections", "text", lan_url),
        ("PublishServerOnPlexOnlineKey", "bool", True),
        ("ManualPortMappingMode", "bool", True),
        ("ManualPortMappingPort", "int", 32400),
        ("DlnaEnabled", "bool", False),
        ("AcceptedEULA", "bool", True),
        ("ScheduledLibraryUpdatesEnabled", "bool", True),
        ("ScheduledLibraryUpdateInterval", "int", scan_interval),
        ("autoEmptyTrash", "bool", True),
        ("FSEventLibraryUpdatesEnabled", "bool", fs_events),
        ("FSEventLibraryPartialScanEnabled", "bool", fs_events),
    ]


def _reconcile_prefs(
    client: PlexClient,
    env: dict[str, str],
    *,
    dry_run: bool,
) -> bool:
    current = client.get_prefs()
    desired = _desired_prefs(env)
    updates: dict[str, Any] = {}

    for key, kind, target in desired:
        entry = current.get(key)
        cur_val = _normalize_pref_value(entry.get("value"), kind) if entry else None
        if cur_val != target:
            print(f"    diff prefs.{key}: {cur_val!r} -> {target!r}")
            updates[key] = (1 if target else 0) if kind == "bool" else target

    if not updates:
        print("    [ok]   Plex preferences match")
        return False
    if dry_run:
        return True

    client.set_prefs(updates)

    after = client.get_prefs()
    mismatches: list[str] = []
    for key, kind, target in desired:
        if key not in updates:
            continue
        entry = after.get(key)
        actual = _normalize_pref_value(entry.get("value"), kind) if entry else None
        if actual != target:
            mismatches.append(f"{key}={actual!r} (want {target!r})")
    if mismatches:
        raise PlexApplyError(f"Plex preferences read-back mismatch: {'; '.join(mismatches)}")
    print("    [ok]   Plex preferences applied and verified")
    return True


def _section_matches(section: dict[str, Any], spec: dict[str, str]) -> bool:
    if section.get("type") != spec["type"]:
        return False
    locations = {_norm_location(loc.get("path", "")) for loc in (section.get("Location") or [])}
    return _norm_location(spec["location"]) in locations


def _reconcile_libraries(
    client: PlexClient,
    *,
    env: dict[str, str] | None = None,
    dry_run: bool,
    seed_libraries: bool,
) -> bool:
    desired_libs = _desired_libraries(env)
    sections = client.get_sections()
    missing = [spec for spec in desired_libs if not any(_section_matches(s, spec) for s in sections)]
    if not missing:
        names = ", ".join(str(s.get("title") or "?") for s in sections)
        print(f"    [ok]   Plex libraries present ({names})")
        return False

    if not seed_libraries:
        missing_names = ", ".join(spec["name"] for spec in missing)
        print(f"    [skip] Missing Plex libraries ({missing_names}) skipped via --no-seed-libraries")
        return False

    for spec in missing:
        print(f"    diff library.{spec['name']}: <missing> -> type={spec['type']} location={spec['location']}")
    if dry_run:
        return True

    for spec in missing:
        client.create_section(spec)

    after = client.get_sections()
    still_missing = [spec["name"] for spec in desired_libs if not any(_section_matches(s, spec) for s in after)]
    if still_missing:
        raise PlexApplyError(f"Plex libraries still missing after seeding: {', '.join(still_missing)}")
    print("    [ok]   Missing Plex libraries seeded and verified")
    return True


def apply_plex(
    *,
    repo_root: Path,
    env: dict[str, str],
    url: str,
    prefs_file: Path,
    token: str | None = None,
    dry_run: bool = False,
    check: bool = False,
    seed_libraries: bool = True,
    client_factory: type[PlexClient] = PlexClient,
) -> int:
    print(f"==> Plex config applier -> {url} ({'dry-run' if dry_run else 'apply'})")
    if not _probe_identity(url):
        if dry_run:
            print("    [plan] Plex not reachable; would reconcile preferences and seed missing libraries")
            return 0
        raise PlexApplyError(f"Plex is not reachable at {url}")

    resolved_token, source = resolve_plex_token(env=env, prefs_file=prefs_file, cli_token=token)
    if not resolved_token:
        msg = (
            "No Plex token available (checked PLEX_ADMIN_TOKEN, Preferences.xml PlexOnlineToken, "
            "and PLEX_LOCAL_TOKEN). Claim Plex or run .\\scripts\\set-plex-admin-token.ps1."
        )
        if dry_run:
            print(f"    [plan] {msg}")
            return 0
        raise PlexApplyError(msg)

    print(f"    token source: {source} (present, value hidden)")
    client = client_factory(url, resolved_token)

    changed = False
    changed |= _reconcile_prefs(client, env, dry_run=dry_run)
    changed |= _reconcile_libraries(client, env=env, dry_run=dry_run, seed_libraries=seed_libraries)

    if dry_run:
        print("    Dry-run complete (no changes written).")
        return 2 if (check and changed) else 0

    print("==> Plex configuration applied")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Idempotently reconcile Plex server preferences and seed missing libraries."
    )
    parser.add_argument("--url", default=DEFAULT_PLEX_URL, help=f"Plex base URL (default {DEFAULT_PLEX_URL})")
    parser.add_argument("--env-file", type=Path, default=None, help="Path to .env.secrets")
    parser.add_argument("--config-file", type=Path, default=None, help="Path to .env.config")
    parser.add_argument("--prefs-file", type=Path, default=None, help="Path to Plex Preferences.xml")
    parser.add_argument("--token", default=None, help="Override Plex token (avoid in shell history)")
    parser.add_argument(
        "--no-seed-libraries",
        action="store_true",
        help="Do not create missing Movies/TV libraries",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="Apply changes (default)")
    mode.add_argument("--dry-run", action="store_true", help="Show planned diffs only without writing")
    parser.add_argument("--check", action="store_true", help="With --dry-run, exit 2 if drift is detected")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    repo_root = Path(__file__).resolve().parent.parent
    env = _resolve_env(repo_root, args.env_file, args.config_file)
    prefs_file = args.prefs_file or _default_prefs_path(repo_root, env)

    try:
        return apply_plex(
            repo_root=repo_root,
            env=env,
            url=args.url,
            prefs_file=prefs_file,
            token=args.token,
            dry_run=bool(args.dry_run),
            check=bool(args.check),
            seed_libraries=not args.no_seed_libraries,
        )
    except PlexApplyError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
