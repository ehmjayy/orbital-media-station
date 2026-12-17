#!/usr/bin/env python3
"""Idempotent, environment-driven Bazarr configuration applier.

Works identically on the host (Windows/Linux/macOS against http://localhost:6767)
and inside the `bazarr-config` container (against http://bazarr:6767).
Uses Python stdlib only so it runs in `python:3.11-alpine` without curl.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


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
        if not stripped or stripped.startswith("#"):
            continue
        if "=" not in stripped:
            continue
        key, raw_val = stripped.split("=", 1)
        key = key.strip()
        val = raw_val.strip()
        if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
            val = val[1:-1]
        out[key] = val
    return out


def _resolve_env(repo_root: Path, env_file: Path | None, config_file: Path | None) -> dict[str, str]:
    merged: dict[str, str] = {}
    cfg_path = config_file or (repo_root / ".env.config")
    sec_path = env_file or (repo_root / ".env.secrets")
    merged.update(_read_env_file(cfg_path))
    merged.update(_read_env_file(sec_path))
    for k, v in os.environ.items():
        if v != "":
            merged[k] = v
    return merged


def _api_get(url: str, api_key: str) -> object:
    req = urllib.request.Request(url, headers={"X-API-KEY": api_key, "Accept": "application/json"}, method="GET")
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else None


def _api_post_form(url: str, api_key: str, fields: list[tuple[str, str]]) -> None:
    body = urllib.parse.urlencode(fields, doseq=True).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "X-API-KEY": api_key,
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            if resp.status not in (200, 204):
                raise RuntimeError(f"Bazarr rejected settings (HTTP {resp.status})")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Bazarr rejected settings (HTTP {exc.code})") from None


def apply_bazarr(
    *,
    env: dict[str, str],
    bazarr_url: str,
    profile: str,
    langs: str,
) -> int:
    bazarr_key = env.get("BAZARR_API_KEY", "").strip()
    radarr_key = env.get("RADARR_API_KEY", "").strip()
    sonarr_key = env.get("SONARR_API_KEY", "").strip()

    for name, val in (("BAZARR_API_KEY", bazarr_key), ("RADARR_API_KEY", radarr_key), ("SONARR_API_KEY", sonarr_key)):
        if _is_placeholder(val):
            print(f"ERROR: {name} is missing or placeholder.", file=sys.stderr)
            return 1

    os_user = env.get("OPENSUBTITLES_USERNAME", "").strip()
    os_pass = env.get("OPENSUBTITLES_PASSWORD", "").strip()
    has_oscom = (not _is_placeholder(os_user)) and (not _is_placeholder(os_pass))

    auth_user = env.get("BAZARR_AUTH_USERNAME", "").strip()
    auth_pass = env.get("BAZARR_AUTH_PASSWORD", "").strip()
    has_auth = (not _is_placeholder(auth_user)) and (not _is_placeholder(auth_pass))

    api = f"{bazarr_url.rstrip('/')}/api"
    print(f"==> Bazarr config applier -> {bazarr_url} (profile: {profile}, languages: {langs})")
    print("    Bazarr API key:    present")
    print("    Radarr API key:    present")
    print("    Sonarr API key:    present")
    print(f"    OpenSubtitles.com: {'present' if has_oscom else 'missing (provider left unchanged)'}")
    print(f"    Bazarr UI auth:    {'present' if has_auth else 'missing (auth left unchanged)'}")

    provider_list = ["embeddedsubtitles"]
    if has_oscom:
        provider_list.append("opensubtitlescom")

    print("==> Applying application links and API keys")
    links: list[tuple[str, str]] = [
        ("settings-general-use_radarr", "true"),
        ("settings-general-use_sonarr", "true"),
        ("settings-radarr-use_radarr", "true"),
        ("settings-radarr-ip", "radarr"),
        ("settings-radarr-port", "7878"),
        ("settings-radarr-base_url", "/"),
        ("settings-radarr-apikey", radarr_key),
        ("settings-sonarr-use_sonarr", "true"),
        ("settings-sonarr-ip", "sonarr"),
        ("settings-sonarr-port", "8989"),
        ("settings-sonarr-base_url", "/"),
        ("settings-sonarr-apikey", sonarr_key),
        ("settings-general-movie_default_enabled", "true"),
        ("settings-general-serie_default_enabled", "true"),
        ("settings-general-movie_default_profile", profile),
        ("settings-general-serie_default_profile", profile),
        ("settings-general-use_embedded_subs", "true"),
        # Repeated keys so Bazarr stores flat YAML lists (not nested [[...]]).
        ("settings-general-enabled_integrations", "radarr"),
        ("settings-general-enabled_integrations", "sonarr"),
    ]
    for provider in provider_list:
        links.append(("settings-general-enabled_providers", provider))
    _api_post_form(f"{api}/system/settings", bazarr_key, links)
    print("    OK")

    if has_oscom:
        print("==> Applying OpenSubtitles.com account")
        oscom_fields: list[tuple[str, str]] = [
            # Providers first, credentials last (Bazarr 1.5.3+ form handling quirk).
            *[("settings-general-enabled_providers", provider) for provider in provider_list],
            ("settings-opensubtitlescom-username", os_user),
            ("settings-opensubtitlescom-password", os_pass),
        ]
        _api_post_form(f"{api}/system/settings", bazarr_key, oscom_fields)
        print("    OK")

    if has_auth:
        print("==> Applying Bazarr UI authentication (forms)")
        _api_post_form(
            f"{api}/system/settings",
            bazarr_key,
            [
                ("settings-auth-type", "form"),
                ("settings-auth-username", auth_user),
                ("settings-auth-password", auth_pass),
            ],
        )
        print("    OK")

    print("==> Applying language profile")
    lang_list = [c.strip() for c in langs.split(",") if c.strip()]
    try:
        existing_profiles = _api_get(f"{api}/system/languages/profiles", bazarr_key) or []
    except Exception:
        existing_profiles = []
    exists = any(isinstance(p, dict) and p.get("name") == profile for p in existing_profiles)
    if exists:
        print(f'    OK (profile "{profile}" already exists)')
    else:
        items = []
        for idx, code2 in enumerate(lang_list, start=1):
            items.append(
                {
                    "id": idx,
                    "language": code2,
                    "audio_exclude": "False",
                    "audio_include": "",
                    "forced": "False",
                    "hi": "False",
                    "audio_only_include": "false",
                }
            )
        profile_json = json.dumps(
            [
                {
                    "profileId": "1",
                    "name": profile,
                    "cutoff": None,
                    "items": items,
                    "mustContain": "",
                    "mustNotContain": "",
                    "originalFormat": None,
                    "tag": None,
                }
            ],
            separators=(",", ":"),
        )
        profile_fields: list[tuple[str, str]] = [("languages-profiles", profile_json)]
        for code2 in lang_list:
            profile_fields.append(("languages-enabled", code2))
        _api_post_form(f"{api}/system/settings", bazarr_key, profile_fields)
        print(f'    OK (created profile "{profile}" with: {langs})')

    print("==> Verifying")
    try:
        badges = _api_get(f"{api}/badges", bazarr_key) or {}
        print(f"    signalr: sonarr={badges.get('sonarr_signalr')} radarr={badges.get('radarr_signalr')}")
    except Exception:
        print("    signalr: unknown")

    try:
        profiles = _api_get(f"{api}/system/languages/profiles", bazarr_key) or []
        names = ", ".join(str(p.get("name", "?")) for p in profiles if isinstance(p, dict))
        print(f"    language profiles: {names or 'none'}")
    except Exception:
        print("    language profiles: unknown")

    settings = _api_get(f"{api}/system/settings", bazarr_key) or {}
    general = settings.get("general", {}) if isinstance(settings, dict) else {}
    flat_ok = True
    for field in ("enabled_providers", "enabled_integrations"):
        val = general.get(field)
        if not isinstance(val, list) or any(not isinstance(item, str) for item in val):
            flat_ok = False
            print(f"    WARNING: {field} is not a flat list ({val!r})", file=sys.stderr)
    actual_providers = general.get("enabled_providers") or []
    print(f"    enabled_providers: {actual_providers}")
    if flat_ok:
        print("    lists: flat (safe to restart)")
    if "embeddedsubtitles" not in actual_providers:
        print("    WARNING: embeddedsubtitles missing from enabled_providers", file=sys.stderr)
        return 1

    print("==> Bazarr configuration applied")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply Bazarr settings from .env.config/.env.secrets.")
    parser.add_argument("--env-file", type=Path, default=None, help="Path to .env.secrets")
    parser.add_argument("--config-file", type=Path, default=None, help="Path to .env.config")
    parser.add_argument("--bazarr-url", default=None, help="Bazarr base URL")
    parser.add_argument("--profile", default=None, help="Default language profile name")
    parser.add_argument("--langs", default=None, help="Comma-separated ISO 639-1 language codes")
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parent.parent
    env = _resolve_env(repo_root, args.env_file, args.config_file)
    bazarr_url = args.bazarr_url or env.get("BAZARR_URL") or "http://localhost:6767"
    profile = args.profile or env.get("BAZARR_SUBTITLE_PROFILE") or "English"
    langs = args.langs or env.get("BAZARR_SUBTITLE_LANGS") or "en"
    return apply_bazarr(env=env, bazarr_url=bazarr_url, profile=profile, langs=langs)


if __name__ == "__main__":
    raise SystemExit(main())
