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


def _as_bool(val: object) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.strip().lower() in ("1", "true", "yes", "on")
    return bool(val)


def _is_enabled(env: dict[str, str], key: str, default: bool = True) -> bool:
    raw = env.get(key)
    if raw is None or not raw.strip():
        return default
    cleaned = raw.split("#", 1)[0].strip().strip('"').strip("'").lower()
    if not cleaned:
        return default
    return cleaned in ("1", "true", "yes", "on")


def _is_flat_str_list(val: object) -> bool:
    return isinstance(val, list) and all(isinstance(item, str) for item in val)


def diff_bazarr(
    settings: dict,
    profiles: list,
    *,
    env: dict[str, str],
    profile: str,
    radarr_key: str,
    sonarr_key: str,
    has_oscom: bool,
    os_user: str,
    os_pass: str,
    has_auth: bool,
    auth_user: str,
    radarr_enabled: bool = True,
    sonarr_enabled: bool = True,
) -> list[str]:
    """Compare live Bazarr settings/profiles against desired state without printing secrets."""
    diffs: list[str] = []
    general = settings.get("general") or {}
    radarr = settings.get("radarr") or {}
    sonarr = settings.get("sonarr") or {}
    oscom = settings.get("opensubtitlescom") or {}
    auth = settings.get("auth") or {}

    provider_list = ["embeddedsubtitles"]
    if has_oscom:
        provider_list.append("opensubtitlescom")

    desired_general: dict[str, object] = {
        "use_radarr": radarr_enabled,
        "use_sonarr": sonarr_enabled,
        "movie_default_enabled": radarr_enabled,
        "serie_default_enabled": sonarr_enabled,
        "use_embedded_subs": True,
    }
    if radarr_enabled:
        desired_general["movie_default_profile"] = profile
    if sonarr_enabled:
        desired_general["serie_default_profile"] = profile
    for k, exp in desired_general.items():
        cur = general.get(k)
        cur_cmp = _as_bool(cur) if isinstance(exp, bool) else cur
        if cur_cmp != exp:
            diffs.append(f"general.{k}: {cur!r} -> {exp!r}")

    expected_integrations = [
        name
        for name, on in (("radarr", radarr_enabled), ("sonarr", sonarr_enabled))
        if on
    ]
    for field, exp_list in (
        ("enabled_integrations", expected_integrations),
        ("enabled_providers", provider_list),
    ):
        cur_list = general.get(field)
        if not _is_flat_str_list(cur_list):
            diffs.append(f"general.{field}: nested/invalid {cur_list!r} -> {exp_list!r}")
        elif cur_list != exp_list:
            diffs.append(f"general.{field}: {cur_list!r} -> {exp_list!r}")

    arr_targets: list[tuple[str, dict, dict[str, object], str]] = []
    if radarr_enabled:
        arr_targets.append(("radarr", radarr, {"use_radarr": True, "ip": "radarr", "port": 7878, "base_url": "/"}, radarr_key))
    if sonarr_enabled:
        arr_targets.append(("sonarr", sonarr, {"use_sonarr": True, "ip": "sonarr", "port": 8989, "base_url": "/"}, sonarr_key))

    for svc_name, cur_sec, desired_sec, exp_key in arr_targets:
        for k, exp in desired_sec.items():
            cur = cur_sec.get(k)
            if isinstance(exp, bool):
                cur_cmp: object = _as_bool(cur)
            elif isinstance(exp, int):
                try:
                    cur_cmp = int(cur) if cur is not None else None
                except (TypeError, ValueError):
                    cur_cmp = cur
            elif k == "base_url":
                cur_cmp = str(cur or "").strip("/")
                exp = str(exp).strip("/")
            else:
                cur_cmp = cur
            if cur_cmp != exp:
                diffs.append(f"{svc_name}.{k}: {cur!r} -> {exp!r}")
        if (cur_sec.get("apikey") or "") != exp_key:
            diffs.append(f"{svc_name}.apikey: <differs from .env.secrets>")

    if has_oscom:
        if (oscom.get("username") or "") != os_user:
            diffs.append(f"opensubtitlescom.username: {oscom.get('username')!r} -> {os_user!r}")
        if (oscom.get("password") or "") != os_pass:
            diffs.append("opensubtitlescom.password: <differs from .env.secrets>")

    if has_auth:
        if (auth.get("type") or "") != "form":
            diffs.append(f"auth.type: {auth.get('type')!r} -> 'form'")
        if (auth.get("username") or "") != auth_user:
            diffs.append(f"auth.username: {auth.get('username')!r} -> {auth_user!r}")
        if not auth.get("password"):
            diffs.append("auth.password: <unset> -> <set>")

    exists = any(isinstance(p, dict) and p.get("name") == profile for p in (profiles or []))
    if not exists:
        diffs.append(f"languages.profile[{profile}]: <missing> -> create")

    return diffs


def apply_bazarr(
    *,
    env: dict[str, str],
    bazarr_url: str,
    profile: str,
    langs: str,
    dry_run: bool = False,
    check: bool = False,
) -> int:
    radarr_enabled = _is_enabled(env, "RADARR_ENABLED", True)
    sonarr_enabled = _is_enabled(env, "SONARR_ENABLED", True)
    if not radarr_enabled and not sonarr_enabled:
        print("ERROR: Bazarr requires RADARR_ENABLED=true and/or SONARR_ENABLED=true.", file=sys.stderr)
        return 1

    bazarr_key = env.get("BAZARR_API_KEY", "").strip()
    radarr_key = env.get("RADARR_API_KEY", "").strip()
    sonarr_key = env.get("SONARR_API_KEY", "").strip()

    required_keys: list[tuple[str, str]] = [("BAZARR_API_KEY", bazarr_key)]
    if radarr_enabled:
        required_keys.append(("RADARR_API_KEY", radarr_key))
    if sonarr_enabled:
        required_keys.append(("SONARR_API_KEY", sonarr_key))

    for name, val in required_keys:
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
    print(f"    Radarr API key:    {'present' if radarr_enabled else 'skipped (RADARR_ENABLED=false)'}")
    print(f"    Sonarr API key:    {'present' if sonarr_enabled else 'skipped (SONARR_ENABLED=false)'}")
    print(f"    OpenSubtitles.com: {'present' if has_oscom else 'missing (provider left unchanged)'}")
    print(f"    Bazarr UI auth:    {'present' if has_auth else 'missing (auth left unchanged)'}")

    if dry_run:
        try:
            settings = _api_get(f"{api}/system/settings", bazarr_key)
            profiles = _api_get(f"{api}/system/languages/profiles", bazarr_key) or []
        except (urllib.error.URLError, urllib.error.HTTPError, RuntimeError, OSError) as exc:
            if check:
                print(f"ERROR: Bazarr unreachable or rejected API key: {exc}", file=sys.stderr)
                return 1
            print(f"    [plan] Bazarr not reachable ({exc}); would push links, auth, providers, and profile `{profile}`")
            return 0

        if not isinstance(settings, dict):
            print("ERROR: Unexpected Bazarr /api/system/settings response", file=sys.stderr)
            return 1

        diffs = diff_bazarr(
            settings,
            profiles if isinstance(profiles, list) else [],
            env=env,
            profile=profile,
            radarr_key=radarr_key,
            sonarr_key=sonarr_key,
            has_oscom=has_oscom,
            os_user=os_user,
            os_pass=os_pass,
            has_auth=has_auth,
            auth_user=auth_user,
            radarr_enabled=radarr_enabled,
            sonarr_enabled=sonarr_enabled,
        )
        if not diffs:
            print("    [ok]   Bazarr settings and profile already match")
            return 0
        for d in diffs:
            print(f"    diff {d}")
        print(f"    Dry-run complete ({len(diffs)} drift item(s), no changes written).")
        return 2 if check else 0

    provider_list = ["embeddedsubtitles"]
    if has_oscom:
        provider_list.append("opensubtitlescom")

    print("==> Applying application links and API keys")
    links: list[tuple[str, str]] = [
        ("settings-general-use_radarr", "true" if radarr_enabled else "false"),
        ("settings-general-use_sonarr", "true" if sonarr_enabled else "false"),
        ("settings-radarr-use_radarr", "true" if radarr_enabled else "false"),
        ("settings-sonarr-use_sonarr", "true" if sonarr_enabled else "false"),
        ("settings-general-movie_default_enabled", "true" if radarr_enabled else "false"),
        ("settings-general-serie_default_enabled", "true" if sonarr_enabled else "false"),
        ("settings-general-use_embedded_subs", "true"),
    ]
    if radarr_enabled:
        links.extend([
            ("settings-radarr-ip", "radarr"),
            ("settings-radarr-port", "7878"),
            ("settings-radarr-base_url", "/"),
            ("settings-radarr-apikey", radarr_key),
            ("settings-general-movie_default_profile", profile),
            ("settings-general-enabled_integrations", "radarr"),
        ])
    if sonarr_enabled:
        links.extend([
            ("settings-sonarr-ip", "sonarr"),
            ("settings-sonarr-port", "8989"),
            ("settings-sonarr-base_url", "/"),
            ("settings-sonarr-apikey", sonarr_key),
            ("settings-general-serie_default_profile", profile),
            ("settings-general-enabled_integrations", "sonarr"),
        ])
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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="Apply changes (default)")
    mode.add_argument("--dry-run", "--plan", action="store_true", dest="dry_run", help="Show planned diffs only without writing")
    parser.add_argument("--check", action="store_true", help="With --dry-run, exit 2 if drift is detected")
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parent.parent
    env = _resolve_env(repo_root, args.env_file, args.config_file)
    bazarr_url = args.bazarr_url or env.get("BAZARR_URL") or "http://localhost:6767"
    profile = args.profile or env.get("BAZARR_SUBTITLE_PROFILE") or "English"
    langs = args.langs or env.get("BAZARR_SUBTITLE_LANGS") or "en"
    return apply_bazarr(
        env=env,
        bazarr_url=bazarr_url,
        profile=profile,
        langs=langs,
        dry_run=bool(args.dry_run),
        check=bool(args.check),
    )


if __name__ == "__main__":
    raise SystemExit(main())
