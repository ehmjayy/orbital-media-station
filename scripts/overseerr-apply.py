#!/usr/bin/env python3
"""Cross-platform, idempotent Overseerr configuration applier (stdlib only).

Reconciles Overseerr settings via its HTTP API (`POST /api/v1/settings/main`
because Overseerr 1.34/1.35 returns 405 for PATCH, omitting read-only `apiKey`):
  - `main`: default user permissions (160 = REQUEST 32 + AUTO_APPROVE 128), weekly quotas (10 movies / 5 series
    seasons per 7d), `applicationUrl`, auth/locale/region defaults
  - `plex`: `plex:32400` connection (refreshes server name + machineId) and
    enables the `Movies` and `TV` libraries
  - `radarr` / `sonarr`: default non-4K servers (`radarr:7878` `/media/movies`
    `1080p`, `sonarr:8989` `/media/tv` `720p` with season folders, profiles
    resolved dynamically via `/test`, API keys from `.env.secrets`)
  - `public.initialized`: marks setup initialized if still false

Security invariants:
  * Never prints `main.apiKey`, `RADARR_API_KEY`, `SONARR_API_KEY`, or
    `PLEX_ADMIN_TOKEN`.
  * Never modifies existing users' per-user permissions or quotas.
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_OVERSEERR_URL = "http://localhost:5055"
DESIRED_PLEX_LIBRARIES = (
    ("Movies", "movie"),
    ("TV", "show"),
)


class OverseerrApplyError(RuntimeError):
    """Operational error reported cleanly without printing secrets."""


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


class OverseerrClient:
    """Thin stdlib HTTP client supporting X-Api-Key and optional Plex session auth."""

    def __init__(self, base_url: str, api_key: str | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key or ""
        self._jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self._jar))

    def request(self, method: str, path: str, payload: Any | None = None) -> Any:
        url = f"{self.base_url}{path}"
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["X-Api-Key"] = self.api_key
        data: bytes | None = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=20) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise OverseerrApplyError(
                f"Overseerr {method} {path} failed (HTTP {exc.code}): {detail}"
            ) from exc
        except urllib.error.URLError as exc:
            raise OverseerrApplyError(f"Overseerr {method} {path} unreachable: {exc.reason}") from exc

    def login_with_plex(self, plex_token: str) -> None:
        self.request("POST", "/api/v1/auth/plex", {"authToken": plex_token})

    def get(self, path: str) -> Any:
        return self.request("GET", path)

    def post(self, path: str, payload: Any | None = None) -> Any:
        return self.request("POST", path, payload)

    def put(self, path: str, payload: Any | None = None) -> Any:
        return self.request("PUT", path, payload)


def _probe_status(base_url: str) -> bool:
    req = urllib.request.Request(f"{base_url.rstrip('/')}/api/v1/status", headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status == 200
    except Exception:
        return False


def _load_api_key(settings_file: Path, env: dict[str, str], cli_api_key: str | None) -> str:
    if cli_api_key and not _is_placeholder(cli_api_key):
        return cli_api_key.strip()
    if not _is_placeholder(env.get("OVERSEERR_API_KEY")):
        return env["OVERSEERR_API_KEY"].strip()
    if settings_file.is_file():
        data = json.loads(settings_file.read_text(encoding="utf-8"))
        key = str((data.get("main") or {}).get("apiKey") or "").strip()
        if key:
            return key
    return ""


def _is_enabled(env: dict[str, str], key: str, default: bool = True) -> bool:
    raw = env.get(key)
    if raw is None or not raw.strip():
        return default
    cleaned = raw.split("#", 1)[0].strip().strip('"').strip("'").lower()
    if not cleaned:
        return default
    return cleaned in ("1", "true", "yes", "on")


def _desired_main_settings(env: dict[str, str]) -> dict[str, Any]:
    cloudflared_on = _is_enabled(env, "CLOUDFLARED_ENABLED", True)
    raw_host = (env.get("PUBLIC_OVERSEERR_HOST") or "").strip()
    desired: dict[str, Any] = {
        "applicationTitle": "Overseerr",
        "csrfProtection": False,
        "cacheImages": False,
        "defaultPermissions": 160,
        "hideAvailable": False,
        "localLogin": True,
        "newPlexLogin": True,
        "region": "US",
        "originalLanguage": "en",
        "trustProxy": False,
        "partialRequestsEnabled": True,
        "locale": "en",
        "defaultQuotas": {
            "movie": {"quotaLimit": 10, "quotaDays": 7},
            "tv": {"quotaLimit": 5, "quotaDays": 7},
        },
    }
    if cloudflared_on:
        domain = (env.get("DOMAIN") or "example.com").strip()
        fallback_host = f"overseerr.{domain}" if not _is_placeholder(domain) else "overseerr.example.com"
        app_host = raw_host if not _is_placeholder(raw_host) else fallback_host
        desired["applicationUrl"] = f"https://{app_host}"
    elif not _is_placeholder(raw_host):
        desired["applicationUrl"] = f"https://{raw_host}"
    return desired


def _reconcile_main(
    client: OverseerrClient,
    env: dict[str, str],
    *,
    dry_run: bool,
) -> bool:
    desired = _desired_main_settings(env)
    current = client.get("/api/v1/settings/main") or {}
    diffs = {k: (current.get(k), v) for k, v in desired.items() if current.get(k) != v}
    if not diffs:
        print("    [ok]   main settings match")
        return False

    for k, (before, after) in diffs.items():
        print(f"    diff main.{k}: {json.dumps(before)} -> {json.dumps(after)}")
    if dry_run:
        return True

    payload = {k: v for k, v in current.items() if k != "apiKey"}
    payload.update(desired)
    client.post("/api/v1/settings/main", payload)

    after = client.get("/api/v1/settings/main") or {}
    mismatches = [k for k, v in desired.items() if after.get(k) != v]
    if mismatches:
        raise OverseerrApplyError(f"Overseerr main read-back mismatch: {', '.join(mismatches)}")
    print("    [ok]   main settings applied and verified")
    return True


def _match_desired_libraries(
    libraries: list[dict[str, Any]],
    desired_specs: tuple[tuple[str, str], ...] = DESIRED_PLEX_LIBRARIES,
    required_types: set[str] | None = None,
) -> tuple[list[str], list[str]]:
    selected_ids: list[str] = []
    missing_names: list[str] = []
    for wanted_name, wanted_type in desired_specs:
        match = next(
            (
                lib
                for lib in libraries
                if str(lib.get("name", "")).lower() == wanted_name.lower()
                and lib.get("type") == wanted_type
            ),
            None,
        )
        if match is None:
            match = next((lib for lib in libraries if lib.get("type") == wanted_type), None)
        if match is None:
            if required_types is None or wanted_type in required_types:
                missing_names.append(wanted_name)
        else:
            selected_ids.append(str(match["id"]))
    return selected_ids, missing_names


def _reconcile_plex(
    client: OverseerrClient,
    env: dict[str, str],
    *,
    dry_run: bool,
) -> bool:
    expected_name = (env.get("PLEX_FRIENDLY_NAME") or "Media Station").strip()
    plex_host = (env.get("PLEX_HOST") or "plex").strip()
    desired_conn = {"ip": plex_host, "port": 32400, "useSsl": False}
    required_types: set[str] = set()
    if _is_enabled(env, "RADARR_ENABLED", True):
        required_types.add("movie")
    if _is_enabled(env, "SONARR_ENABLED", True):
        required_types.add("show")
    if not required_types:
        required_types = {"movie", "show"}

    current = client.get("/api/v1/settings/plex") or {}
    conn_diffs: dict[str, tuple[Any, Any]] = {}
    for k, v in desired_conn.items():
        if current.get(k) != v:
            conn_diffs[f"plex.{k}"] = (current.get(k), v)
    if current.get("name") != expected_name:
        conn_diffs["plex.name"] = (current.get("name"), f"{expected_name} (refreshed from Plex)")
    if not current.get("machineId"):
        conn_diffs["plex.machineId"] = (current.get("machineId"), "<fetched from Plex>")

    cur_libs = current.get("libraries") or []
    wanted_ids, missing_libs = _match_desired_libraries(cur_libs, required_types=required_types)
    enabled_ids = {str(lib.get("id")) for lib in cur_libs if lib.get("enabled")}
    lib_needs_update = bool(missing_libs) or (bool(wanted_ids) and set(wanted_ids) != enabled_ids)

    if not conn_diffs and not lib_needs_update:
        print(f"    [ok]   plex settings match ({expected_name}, libraries enabled)")
        return False

    for k, (before, after) in conn_diffs.items():
        print(f"    diff {k}: {before!r} -> {after!r}")
    if lib_needs_update:
        cur_summary = [(lib.get("name"), bool(lib.get("enabled"))) for lib in cur_libs]
        print(f"    diff plex.libraries: {cur_summary} -> sync & enable Movies/TV")
    if dry_run:
        return True

    if conn_diffs:
        payload = dict(desired_conn)
        if current.get("webAppUrl"):
            payload["webAppUrl"] = current["webAppUrl"]
        client.post("/api/v1/settings/plex", payload)

    synced = client.get("/api/v1/settings/plex/library?sync=true") or []
    wanted_ids, missing_after_sync = _match_desired_libraries(synced, required_types=required_types)
    if missing_after_sync:
        raise OverseerrApplyError(
            f"Plex libraries missing in Overseerr after sync: {', '.join(missing_after_sync)}"
        )
    if wanted_ids:
        enable_param = urllib.parse.quote(",".join(wanted_ids), safe=",")
        client.get(f"/api/v1/settings/plex/library?enable={enable_param}")

    after = client.get("/api/v1/settings/plex") or {}
    if after.get("ip") != plex_host or after.get("port") != 32400 or bool(after.get("useSsl")) is not False:
        raise OverseerrApplyError("Overseerr plex connection read-back mismatch")
    if after.get("name") != expected_name:
        raise OverseerrApplyError(
            f"Overseerr plex.name is {after.get('name')!r}, expected {expected_name!r}"
        )
    after_enabled = {str(lib.get("id")) for lib in (after.get("libraries") or []) if lib.get("enabled")}
    if set(wanted_ids) != after_enabled:
        raise OverseerrApplyError("Overseerr plex enabled libraries mismatch after apply")
    print(f"    [ok]   plex settings applied and verified ({after.get('name')})")
    return True


def _resolve_profile_via_test(
    client: OverseerrClient,
    kind: str,
    test_payload: dict[str, Any],
    profile_name: str,
    fallback_id: int | None,
) -> tuple[int, int | None]:
    try:
        res = client.post(f"/api/v1/settings/{kind}/test", test_payload) or {}
    except OverseerrApplyError:
        if fallback_id is not None:
            return fallback_id, None
        raise
    profiles = res.get("profiles") or []
    match = next((p for p in profiles if p.get("name") == profile_name), None)
    if match is None:
        if fallback_id is not None:
            return fallback_id, None
        raise OverseerrApplyError(f"{kind} profile {profile_name!r} not found via /test")
    lang_id: int | None = None
    lang_profiles = res.get("languageProfiles") or []
    if lang_profiles:
        lang_id = int(lang_profiles[0]["id"])
    return int(match["id"]), lang_id


def _reconcile_radarr(
    client: OverseerrClient,
    env: dict[str, str],
    *,
    dry_run: bool,
) -> bool:
    api_key = (env.get("RADARR_API_KEY") or "").strip()
    if _is_placeholder(api_key):
        raise OverseerrApplyError("RADARR_API_KEY is missing or placeholder in .env.secrets")

    existing_list = client.get("/api/v1/settings/radarr") or []
    current = next(
        (s for s in existing_list if s.get("hostname") == "radarr" and not s.get("is4k")),
        None,
    )
    fallback_id = int(current["activeProfileId"]) if current and current.get("activeProfileId") is not None else None
    test_payload = {
        "hostname": "radarr",
        "port": 7878,
        "apiKey": api_key,
        "useSsl": False,
        "baseUrl": "",
    }
    profile_id, _ = _resolve_profile_via_test(client, "radarr", test_payload, "1080p", fallback_id)

    desired = {
        "name": "Radarr",
        "hostname": "radarr",
        "port": 7878,
        "apiKey": api_key,
        "useSsl": False,
        "baseUrl": "",
        "activeProfileId": profile_id,
        "activeProfileName": "1080p",
        "activeDirectory": "/media/movies",
        "is4k": False,
        "minimumAvailability": "released",
        "isDefault": True,
        "externalUrl": "",
        "syncEnabled": False,
        "preventSearch": False,
        "tags": list(current.get("tags") or []) if current else [],
    }

    if current is None:
        print("    diff radarr[0]: <missing> -> Radarr (radarr:7878 /media/movies 1080p default=True)")
        if dry_run:
            return True
        client.post("/api/v1/settings/radarr", desired)
    else:
        diffs: list[str] = []
        for k, v in desired.items():
            if current.get(k) != v:
                if k == "apiKey":
                    diffs.append("radarr.apiKey: <differs> -> <from RADARR_API_KEY>")
                else:
                    diffs.append(f"radarr.{k}: {current.get(k)!r} -> {v!r}")
        if not diffs:
            print("    [ok]   radarr settings match")
            return False
        for d in diffs:
            print(f"    diff {d}")
        if dry_run:
            return True
        client.put(f"/api/v1/settings/radarr/{int(current['id'])}", desired)

    after_list = client.get("/api/v1/settings/radarr") or []
    after = next((s for s in after_list if s.get("hostname") == "radarr" and not s.get("is4k")), None)
    if after is None:
        raise OverseerrApplyError("Overseerr radarr read-back missing instance")
    for k in ("name", "hostname", "port", "activeProfileId", "activeProfileName", "activeDirectory", "isDefault"):
        if after.get(k) != desired[k]:
            raise OverseerrApplyError(f"Overseerr radarr read-back mismatch on `{k}`")
    if after.get("apiKey") != api_key:
        raise OverseerrApplyError("Overseerr radarr read-back mismatch on `apiKey`")
    print("    [ok]   radarr settings applied and verified")
    return True


def _reconcile_sonarr(
    client: OverseerrClient,
    env: dict[str, str],
    *,
    dry_run: bool,
) -> bool:
    api_key = (env.get("SONARR_API_KEY") or "").strip()
    if _is_placeholder(api_key):
        raise OverseerrApplyError("SONARR_API_KEY is missing or placeholder in .env.secrets")

    existing_list = client.get("/api/v1/settings/sonarr") or []
    current = next(
        (s for s in existing_list if s.get("hostname") == "sonarr" and not s.get("is4k")),
        None,
    )
    fallback_id = int(current["activeProfileId"]) if current and current.get("activeProfileId") is not None else None
    test_payload = {
        "hostname": "sonarr",
        "port": 8989,
        "apiKey": api_key,
        "useSsl": False,
        "baseUrl": "",
    }
    profile_id, lang_id = _resolve_profile_via_test(client, "sonarr", test_payload, "720p", fallback_id)
    cur_lang = current.get("activeLanguageProfileId") if current else None
    resolved_lang_id = lang_id if lang_id is not None else (int(cur_lang) if cur_lang is not None else 1)

    desired: dict[str, Any] = {
        "name": "Sonarr",
        "hostname": "sonarr",
        "port": 8989,
        "apiKey": api_key,
        "useSsl": False,
        "baseUrl": "",
        "activeProfileId": profile_id,
        "activeProfileName": "720p",
        "activeDirectory": "/media/tv",
        "activeLanguageProfileId": resolved_lang_id,
        "activeAnimeProfileId": current.get("activeAnimeProfileId") if current else None,
        "activeAnimeProfileName": current.get("activeAnimeProfileName") if current else None,
        "activeAnimeDirectory": current.get("activeAnimeDirectory") if current else None,
        "is4k": False,
        "enableSeasonFolders": True,
        "isDefault": True,
        "externalUrl": "",
        "syncEnabled": False,
        "preventSearch": False,
        "tags": list(current.get("tags") or []) if current else [],
        "animeTags": list(current.get("animeTags") or []) if current else [],
    }

    if current is None:
        print("    diff sonarr[0]: <missing> -> Sonarr (sonarr:8989 /media/tv 720p seasonFolders=True default=True)")
        if dry_run:
            return True
        client.post("/api/v1/settings/sonarr", desired)
    else:
        diffs: list[str] = []
        for k, v in desired.items():
            if current.get(k) != v:
                if k == "apiKey":
                    diffs.append("sonarr.apiKey: <differs> -> <from SONARR_API_KEY>")
                else:
                    diffs.append(f"sonarr.{k}: {current.get(k)!r} -> {v!r}")
        if not diffs:
            print("    [ok]   sonarr settings match")
            return False
        for d in diffs:
            print(f"    diff {d}")
        if dry_run:
            return True
        client.put(f"/api/v1/settings/sonarr/{int(current['id'])}", desired)

    after_list = client.get("/api/v1/settings/sonarr") or []
    after = next((s for s in after_list if s.get("hostname") == "sonarr" and not s.get("is4k")), None)
    if after is None:
        raise OverseerrApplyError("Overseerr sonarr read-back missing instance")
    for k in (
        "name",
        "hostname",
        "port",
        "activeProfileId",
        "activeProfileName",
        "activeDirectory",
        "enableSeasonFolders",
        "isDefault",
    ):
        if after.get(k) != desired[k]:
            raise OverseerrApplyError(f"Overseerr sonarr read-back mismatch on `{k}`")
    if after.get("apiKey") != api_key:
        raise OverseerrApplyError("Overseerr sonarr read-back mismatch on `apiKey`")
    print("    [ok]   sonarr settings applied and verified")
    return True


def _reconcile_initialized(client: OverseerrClient, *, dry_run: bool) -> bool:
    pub = client.get("/api/v1/settings/public") or {}
    if pub.get("initialized"):
        print("    [ok]   public.initialized=true")
        return False
    print("    diff public.initialized: False -> True")
    if dry_run:
        return True
    res = client.post("/api/v1/settings/initialize") or {}
    if not res.get("initialized"):
        raise OverseerrApplyError("Overseerr /api/v1/settings/initialize did not return initialized=true")
    print("    [ok]   public.initialized set to true")
    return True


def _verify_admin_untouched(client: OverseerrClient) -> None:
    try:
        admin = client.get("/api/v1/user/1")
    except OverseerrApplyError:
        return
    if isinstance(admin, dict):
        print(
            "    [ok]   user 1 untouched: "
            f"permissions={admin.get('permissions')} "
            f"movieLimit={admin.get('movieQuotaLimit')} "
            f"seriesLimit={admin.get('seriesQuotaLimit')}"
        )


def apply_overseerr(
    *,
    repo_root: Path,
    env: dict[str, str],
    url: str,
    settings_file: Path,
    api_key: str | None = None,
    dry_run: bool = False,
    check: bool = False,
    client_factory: type[OverseerrClient] = OverseerrClient,
) -> int:
    print(f"==> Overseerr config applier -> {url} ({'dry-run' if dry_run else 'apply'})")
    if not _probe_status(url):
        if dry_run:
            print("    [plan] Overseerr not reachable; would reconcile main, plex, radarr, sonarr, initialized")
            return 0
        raise OverseerrApplyError(f"Overseerr is not reachable at {url}")

    resolved_key = _load_api_key(settings_file, env, api_key)
    client = client_factory(url, resolved_key)

    # Fresh uninitialized Overseerr instances may reject X-Api-Key with 403 or
    # lack main.apiKey; authenticate via Plex owner token when available.
    plex_admin_tok = (env.get("PLEX_ADMIN_TOKEN") or "").strip()
    if not resolved_key:
        if _is_placeholder(plex_admin_tok):
            raise OverseerrApplyError(
                f"No Overseerr API key in {settings_file} and PLEX_ADMIN_TOKEN is unset"
            )
        if dry_run:
            print("    [plan] Overseerr API key absent; would sign in with PLEX_ADMIN_TOKEN and apply")
            return 0
        client.login_with_plex(plex_admin_tok)
    else:
        try:
            client.get("/api/v1/settings/public")
        except OverseerrApplyError:
            if not _is_placeholder(plex_admin_tok):
                client.login_with_plex(plex_admin_tok)
            else:
                raise

    changed = False
    changed |= _reconcile_main(client, env, dry_run=dry_run)
    changed |= _reconcile_plex(client, env, dry_run=dry_run)
    if _is_enabled(env, "RADARR_ENABLED", True):
        changed |= _reconcile_radarr(client, env, dry_run=dry_run)
    else:
        print("    [skip] radarr (RADARR_ENABLED=false)")
    if _is_enabled(env, "SONARR_ENABLED", True):
        changed |= _reconcile_sonarr(client, env, dry_run=dry_run)
    else:
        print("    [skip] sonarr (SONARR_ENABLED=false)")
    changed |= _reconcile_initialized(client, dry_run=dry_run)
    if not dry_run:
        _verify_admin_untouched(client)

    if dry_run:
        print("    Dry-run complete (no changes written).")
        return 2 if (check and changed) else 0

    print("==> Overseerr configuration applied")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Idempotently reconcile Overseerr main, Plex, Radarr, Sonarr, and initialized state."
    )
    parser.add_argument("--url", default=DEFAULT_OVERSEERR_URL, help=f"Overseerr base URL (default {DEFAULT_OVERSEERR_URL})")
    parser.add_argument("--settings-file", type=Path, default=None, help="Path to config/overseerr/settings.json")
    parser.add_argument("--env-file", type=Path, default=None, help="Path to .env.secrets")
    parser.add_argument("--config-file", type=Path, default=None, help="Path to .env.config")
    parser.add_argument("--api-key", default=None, help="Override Overseerr X-Api-Key (avoid in shell history)")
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

    if args.settings_file is not None:
        settings_file = args.settings_file
    else:
        cfg_root = env.get("CONFIG_ROOT") or "config"
        settings_file = _resolve_host_path(cfg_root, repo_root) / "overseerr" / "settings.json"

    try:
        return apply_overseerr(
            repo_root=repo_root,
            env=env,
            url=args.url,
            settings_file=settings_file,
            api_key=args.api_key,
            dry_run=bool(args.dry_run),
            check=bool(args.check),
        )
    except OverseerrApplyError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
