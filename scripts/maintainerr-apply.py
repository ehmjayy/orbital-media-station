#!/usr/bin/env python3
"""Cross-platform, idempotent Maintainerr configuration & rules applier (stdlib only).

Reconciles Maintainerr settings, service integrations (Plex, Radarr, Sonarr,
Overseerr), telemetry preference, and rule groups/collections from
`maintainerr.yml` via Maintainerr's REST API:
  - `POST /api/settings/plex/token` (before `PATCH /api/settings`, never `DELETE`)
  - `PATCH /api/settings` (general + Plex connection + cron schedules)
  - `POST /api/settings/telemetry` (`telemetryEnabled`)
  - `POST|PUT /api/settings/radarr` and `/api/settings/sonarr` (pre-tested via `/test/*`)
  - `POST /api/settings/seerr` (pre-tested via `/test/seerr`)
  - `POST /api/rules/yaml/decode` + `POST|PUT /api/rules`

Security invariants:
  * Never prints tokens or API keys (`PLEX_ADMIN_TOKEN`, `RADARR_API_KEY`,
    `SONARR_API_KEY`, Overseerr `main.apiKey`, or `plex_auth_token`).
  * Never triggers `/api/rules/execute` or deletes existing unmanaged UI rules.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_MAINTAINERR_URL = "http://127.0.0.1:6246"

SERVARR_ACTIONS: dict[str, int] = {
    "DELETE": 0,
    "UNMONITOR_DELETE_ALL": 1,
    "UNMONITOR_DELETE_EXISTING": 2,
    "UNMONITOR": 3,
    "DO_NOTHING": 4,
    "DELETE_SHOW_IF_EMPTY": 5,
    "UNMONITOR_SHOW_IF_EMPTY": 6,
    "CHANGE_QUALITY_PROFILE": 7,
}


class MaintainerrApplyError(RuntimeError):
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


def _strip_yaml_comment(line: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx].rstrip()
    return line.rstrip()


def _parse_yaml_scalar(raw: str) -> Any:
    val = raw.strip()
    if val == "" or val in ("null", "Null", "NULL", "~"):
        return None
    if val in ("true", "True", "TRUE"):
        return True
    if val in ("false", "False", "FALSE"):
        return False
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        return bytes(val[1:-1], "utf-8").decode("unicode_escape")
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        return val[1:-1].replace("''", "'")
    if val == "[]":
        return []
    if val == "{}":
        return {}
    if val.isdigit() or (val.startswith("-") and val[1:].isdigit()):
        return int(val)
    try:
        if "." in val and not val.startswith(".") and not val.endswith("."):
            return float(val)
    except ValueError:
        pass
    return val


def _split_yaml_kv(text: str) -> tuple[str, str] | None:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(text):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == ":" and not in_single and not in_double:
            if idx + 1 == len(text) or text[idx + 1].isspace():
                key = text[:idx].strip()
                if len(key) >= 2 and key[0] == key[-1] and key[0] in ("'", '"'):
                    key = key[1:-1]
                return key, text[idx + 1 :].strip()
    return None


_ENV_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^{}]*))?\}")


def expand_env_vars(value: Any, env: dict[str, str]) -> Any:
    """Recursively expand `${VAR}` and `${VAR:-default}` placeholders in parsed YAML strings."""
    if isinstance(value, dict):
        return {k: expand_env_vars(v, env) for k, v in value.items()}
    if isinstance(value, list):
        return [expand_env_vars(item, env) for item in value]
    if not isinstance(value, str) or "${" not in value:
        return value

    text = value
    for _ in range(5):
        if "${" not in text:
            break

        def _repl(match: re.Match[str]) -> str:
            var_name = match.group(1)
            default = match.group(2)
            raw = env.get(var_name, "")
            if raw and not _is_placeholder(raw):
                return raw.strip()
            if default is not None:
                return default
            return match.group(0)

        updated = _ENV_VAR_RE.sub(_repl, text)
        if updated == text:
            break
        text = updated
    return text


def parse_yaml(text: str) -> Any:
    """Parse the structured YAML subset used by `maintainerr.yml` (stdlib only)."""
    raw_lines = text.splitlines()
    tokens: list[tuple[int, str, int]] = []
    for pos, raw in enumerate(raw_lines):
        if "\t" in raw[: len(raw) - len(raw.lstrip(" \t"))]:
            raise MaintainerrApplyError(f"YAML line {pos + 1}: tabs are not allowed in indentation")
        indent = len(raw) - len(raw.lstrip(" "))
        cleaned = _strip_yaml_comment(raw[indent:])
        if not cleaned or cleaned in ("---", "..."):
            continue
        tokens.append((indent, cleaned, pos))

    def read_block_scalar(idx: int, parent_indent: int, style: str) -> tuple[str, int]:
        chomp = "clip"
        if style.endswith("-"):
            chomp = "strip"
        elif style.endswith("+"):
            chomp = "keep"

        src_pos = tokens[idx][2]
        block_lines: list[str] = []
        base_indent: int | None = None
        last_src_pos = src_pos
        for pos in range(src_pos + 1, len(raw_lines)):
            rl = raw_lines[pos]
            if rl.strip() == "":
                block_lines.append("")
                last_src_pos = pos
                continue
            cur_indent = len(rl) - len(rl.lstrip(" "))
            if cur_indent <= parent_indent:
                break
            if base_indent is None:
                base_indent = cur_indent
            block_lines.append(rl[base_indent:] if len(rl) >= base_indent else rl.lstrip(" "))
            last_src_pos = pos

        while block_lines and block_lines[-1] == "" and chomp != "keep":
            block_lines.pop()

        next_idx = idx + 1
        while next_idx < len(tokens) and tokens[next_idx][2] <= last_src_pos:
            next_idx += 1

        content = "\n".join(block_lines)
        if block_lines and chomp != "strip":
            content += "\n"
        return content, next_idx

    def parse_node(idx: int, min_indent: int) -> tuple[Any, int]:
        indent, content, _ = tokens[idx]
        if content == "-" or content.startswith("- "):
            return parse_seq(idx, indent)
        if _split_yaml_kv(content) is not None:
            return parse_map(idx, indent)
        return _parse_yaml_scalar(content), idx + 1

    def parse_map(idx: int, map_indent: int) -> tuple[dict[str, Any], int]:
        out: dict[str, Any] = {}
        while idx < len(tokens):
            indent, content, _ = tokens[idx]
            if indent < map_indent:
                break
            if indent > map_indent:
                raise MaintainerrApplyError(f"Unexpected YAML indentation near: {content}")
            if content == "-" or content.startswith("- "):
                break
            kv = _split_yaml_kv(content)
            if kv is None:
                raise MaintainerrApplyError(f"Expected YAML key: value near: {content}")
            key, rest = kv
            if rest in ("|", "|-", "|+"):
                val, idx = read_block_scalar(idx, indent, rest)
                out[key] = val
            elif rest == "":
                if idx + 1 < len(tokens) and tokens[idx + 1][0] > indent:
                    val, idx = parse_node(idx + 1, indent + 1)
                    out[key] = val
                elif (
                    idx + 1 < len(tokens)
                    and tokens[idx + 1][0] == indent
                    and (tokens[idx + 1][1] == "-" or tokens[idx + 1][1].startswith("- "))
                ):
                    val, idx = parse_seq(idx + 1, indent)
                    out[key] = val
                else:
                    out[key] = None
                    idx += 1
            else:
                out[key] = _parse_yaml_scalar(rest)
                idx += 1
        return out, idx

    def parse_seq(idx: int, seq_indent: int) -> tuple[list[Any], int]:
        out: list[Any] = []
        while idx < len(tokens):
            indent, content, _ = tokens[idx]
            if indent < seq_indent:
                break
            if indent > seq_indent or not (content == "-" or content.startswith("- ")):
                break
            item_text = content[1:].strip()
            item_indent = indent + 2
            if not item_text:
                if idx + 1 < len(tokens) and tokens[idx + 1][0] > indent:
                    val, idx = parse_node(idx + 1, indent + 1)
                    out.append(val)
                else:
                    out.append(None)
                    idx += 1
                continue

            kv = _split_yaml_kv(item_text)
            if kv is not None:
                key, rest = kv
                item_map: dict[str, Any] = {}
                if rest in ("|", "|-", "|+"):
                    val, idx = read_block_scalar(idx, indent, rest)
                    item_map[key] = val
                elif rest == "":
                    if idx + 1 < len(tokens) and tokens[idx + 1][0] > item_indent:
                        val, idx = parse_node(idx + 1, item_indent + 1)
                        item_map[key] = val
                    elif (
                        idx + 1 < len(tokens)
                        and tokens[idx + 1][0] == item_indent
                        and (tokens[idx + 1][1] == "-" or tokens[idx + 1][1].startswith("- "))
                    ):
                        val, idx = parse_seq(idx + 1, item_indent)
                        item_map[key] = val
                    else:
                        item_map[key] = None
                        idx += 1
                else:
                    item_map[key] = _parse_yaml_scalar(rest)
                    idx += 1

                if idx < len(tokens) and tokens[idx][0] == item_indent and not (
                    tokens[idx][1] == "-" or tokens[idx][1].startswith("- ")
                ):
                    extra_map, idx = parse_map(idx, item_indent)
                    item_map.update(extra_map)
                out.append(item_map)
            else:
                out.append(_parse_yaml_scalar(item_text))
                idx += 1
        return out, idx

    if not tokens:
        return {}
    result, _ = parse_node(0, tokens[0][0])
    return result


class MaintainerrClient:
    """Thin stdlib HTTP client for Maintainerr's REST API."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    def request(self, method: str, path: str, payload: Any | None = None) -> Any:
        url = f"{self.base_url}{path}"
        headers = {"Accept": "application/json"}
        data: bytes | None = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise MaintainerrApplyError(
                f"Maintainerr {method} {path} failed (HTTP {exc.code}): {detail}"
            ) from exc
        except urllib.error.URLError as exc:
            raise MaintainerrApplyError(
                f"Maintainerr {method} {path} unreachable: {exc.reason}"
            ) from exc

    def get(self, path: str) -> Any:
        return self.request("GET", path)

    def post(self, path: str, payload: Any | None = None) -> Any:
        return self.request("POST", path, payload)

    def put(self, path: str, payload: Any | None = None) -> Any:
        return self.request("PUT", path, payload)

    def patch(self, path: str, payload: Any | None = None) -> Any:
        return self.request("PATCH", path, payload)


def _probe_status(base_url: str) -> dict[str, Any] | None:
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/app/status",
        headers={"Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            if resp.status != 200:
                return None
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def _assert_ok_status(resp: Any, context: str) -> None:
    if isinstance(resp, dict) and resp.get("code") == 0:
        msg = resp.get("message") or resp.get("result") or "unknown error"
        raise MaintainerrApplyError(f"{context} failed: {msg}")


def _load_overseerr_api_key(settings_file: Path, env: dict[str, str]) -> str:
    if not _is_placeholder(env.get("OVERSEERR_API_KEY")):
        return env["OVERSEERR_API_KEY"].strip()
    if settings_file.is_file():
        try:
            data = json.loads(settings_file.read_text(encoding="utf-8"))
            key = ((data.get("main") or {}).get("apiKey") or "").strip()
            if key:
                return key
        except json.JSONDecodeError as exc:
            raise MaintainerrApplyError(f"Invalid JSON in {settings_file}: {exc}") from exc
    return ""


def _resolve_secret_from_env(env: dict[str, str], env_name: str, label: str) -> str:
    val = (env.get(env_name) or "").strip()
    if _is_placeholder(val):
        raise MaintainerrApplyError(f"Missing or placeholder {env_name} in .env.secrets for {label}")
    return val


def _normalize_url(url: str) -> str:
    return url.strip().rstrip("/").lower()


def _resolve_arr_action(raw: Any) -> int:
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        key = raw.strip().upper()
        if key in SERVARR_ACTIONS:
            return SERVARR_ACTIONS[key]
    raise MaintainerrApplyError(f"Unknown arrAction: {raw!r}")


def _is_enabled(env: dict[str, str], key: str, default: bool = True) -> bool:
    raw = env.get(key)
    if raw is None or not raw.strip():
        return default
    cleaned = raw.split("#", 1)[0].strip().strip('"').strip("'").lower()
    if not cleaned:
        return default
    return cleaned in ("1", "true", "yes", "on")


def _mask_secret(value: str | None) -> str | None:
    """Mirror Maintainerr `@maintainerr/contracts` `maskSecret` for read-back comparison."""
    if value is None:
        return None
    if value == "":
        return ""
    if len(value) <= 6:
        return "****"
    return f"{value[:3]}...{value[-3:]}"


def _reconcile_general_and_plex(
    client: MaintainerrClient,
    cfg: dict[str, Any],
    env: dict[str, str],
    *,
    dry_run: bool,
) -> bool:
    current = client.get("/api/settings") or {}
    settings_cfg = cfg.get("settings") or {}
    plex_cfg = cfg.get("plex") or {}

    token_env = str(plex_cfg.get("token_env") or "PLEX_ADMIN_TOKEN")
    plex_token = _resolve_secret_from_env(env, token_env, "Plex")
    print(f"    {token_env}: present (value not shown)")

    cur_token = current.get("plex_auth_token") or ""
    token_differs = cur_token not in (plex_token, _mask_secret(plex_token))
    if token_differs:
        cur_state = "set" if cur_token else "unset"
        print(f"    diff plex_auth_token: {cur_state} -> updated ({token_env})")

    app_url = str(settings_cfg.get("applicationUrl") or "localhost")
    if not _is_enabled(env, "CLOUDFLARED_ENABLED", True) and app_url.startswith("https://"):
        app_url = "localhost"

    desired_settings: dict[str, Any] = {
        "applicationTitle": str(settings_cfg.get("applicationTitle") or "Maintainerr"),
        "applicationUrl": app_url,
        "collection_handler_job_cron": str(
            settings_cfg.get("collection_handler_job_cron") or "0 0-23/12 * * *"
        ),
        "rules_handler_job_cron": str(
            settings_cfg.get("rules_handler_job_cron") or "0 0-23/8 * * *"
        ),
        "media_server_type": "plex",
        "plex_name": str(plex_cfg.get("name") or "Plex"),
        "plex_hostname": str(plex_cfg.get("hostname") or "plex").lower(),
        "plex_port": int(plex_cfg.get("port") or 32400),
        "plex_ssl": 1 if bool(plex_cfg.get("ssl", False)) else 0,
        "plex_manual_mode": 1 if bool(plex_cfg.get("manual_mode", False)) else 0,
    }

    diffs = {
        k: (current.get(k), v)
        for k, v in desired_settings.items()
        if current.get(k) != v
    }
    for k, (before, after) in diffs.items():
        print(f"    diff settings.{k}: {before!r} -> {after!r}")

    desired_telemetry = bool(settings_cfg.get("telemetryEnabled", False))
    current_telemetry = bool(current.get("telemetryEnabled", True))
    telemetry_differs = current_telemetry != desired_telemetry
    if telemetry_differs:
        print(f"    diff telemetryEnabled: {current_telemetry} -> {desired_telemetry}")

    changed = bool(token_differs or diffs or telemetry_differs)
    if not changed:
        print("    [ok]   general, Plex, and telemetry settings already match")
        return False
    if dry_run:
        return True

    # Plex token MUST be stored before PATCH /api/settings can update Plex host/port.
    if token_differs:
        tok_resp = client.post("/api/settings/plex/token", {"plex_auth_token": plex_token})
        _assert_ok_status(tok_resp, "POST /api/settings/plex/token")

    if diffs:
        patch_resp = client.patch("/api/settings", desired_settings)
        _assert_ok_status(patch_resp, "PATCH /api/settings")

    if telemetry_differs:
        tel_resp = client.post("/api/settings/telemetry", {"enabled": desired_telemetry})
        _assert_ok_status(tel_resp, "POST /api/settings/telemetry")

    after = client.get("/api/settings") or {}
    for k, v in desired_settings.items():
        if after.get(k) != v:
            raise MaintainerrApplyError(
                f"Maintainerr settings read-back mismatch on `{k}`: {after.get(k)!r} != {v!r}"
            )
    if bool(after.get("telemetryEnabled")) != desired_telemetry:
        raise MaintainerrApplyError("Maintainerr telemetryEnabled read-back mismatch")
    print("    [ok]   general, Plex, and telemetry settings applied")
    return True


def _reconcile_arr_servers(
    client: MaintainerrClient,
    kind: str,
    entries: list[dict[str, Any]],
    env: dict[str, str],
    *,
    dry_run: bool,
) -> tuple[bool, dict[str, int]]:
    existing_list = client.get(f"/api/settings/{kind}") or []
    by_name = {str(item.get("serverName") or "").lower(): item for item in existing_list}
    by_url = {_normalize_url(str(item.get("url") or "")): item for item in existing_list}

    changed = False
    ids_by_name: dict[str, int] = {}

    for entry in entries:
        server_name = str(entry["serverName"])
        url = _normalize_url(str(entry["url"]))
        api_key_env = str(entry["api_key_env"])
        api_key = _resolve_secret_from_env(env, api_key_env, f"{kind}:{server_name}")
        print(f"    {api_key_env}: present (value not shown)")

        desired = {
            "serverName": server_name,
            "url": url,
            "apiKey": api_key,
            "tagExclusions": bool(entry.get("tagExclusions", False)),
            "exclusionTag": str(entry.get("exclusionTag") or "dnd"),
            "untagOnUnexclude": bool(entry.get("untagOnUnexclude", False)),
        }

        cur = by_name.get(server_name.lower()) or by_url.get(url)
        if cur is None:
            print(f"    diff {kind}[{server_name}]: <missing> -> url={url} exclusionTag={desired['exclusionTag']!r}")
            changed = True
            if dry_run:
                continue
            test_resp = client.post(f"/api/settings/test/{kind}", desired)
            _assert_ok_status(test_resp, f"POST /api/settings/test/{kind} ({server_name})")
            add_resp = client.post(f"/api/settings/{kind}", desired)
            _assert_ok_status(add_resp, f"POST /api/settings/{kind} ({server_name})")
            created_id = ((add_resp or {}).get("data") or {}).get("id")
            if created_id is None:
                refreshed = client.get(f"/api/settings/{kind}") or []
                for item in refreshed:
                    if str(item.get("serverName") or "").lower() == server_name.lower():
                        created_id = item.get("id")
                        break
            if created_id is None:
                raise MaintainerrApplyError(f"Could not determine ID for created {kind} server `{server_name}`")
            ids_by_name[server_name] = int(created_id)
            print(f"    [ok]   {kind}[{server_name}] created (id={created_id})")
        else:
            ids_by_name[server_name] = int(cur["id"])
            row_diffs: list[str] = []
            for k in ("serverName", "url", "tagExclusions", "exclusionTag", "untagOnUnexclude"):
                cur_val = _normalize_url(str(cur.get(k) or "")) if k == "url" else cur.get(k)
                if cur_val != desired[k]:
                    row_diffs.append(f"{k}: {cur_val!r} -> {desired[k]!r}")
            if (cur.get("apiKey") or "") != api_key:
                row_diffs.append(f"apiKey: updated ({api_key_env})")

            if not row_diffs:
                print(f"    [ok]   {kind}[{server_name}] already matches (id={cur['id']})")
                continue
            changed = True
            print(f"    diff {kind}[{server_name}]: " + "; ".join(row_diffs))
            if dry_run:
                continue
            test_resp = client.post(f"/api/settings/test/{kind}", desired)
            _assert_ok_status(test_resp, f"POST /api/settings/test/{kind} ({server_name})")
            put_resp = client.put(f"/api/settings/{kind}/{cur['id']}", desired)
            _assert_ok_status(put_resp, f"PUT /api/settings/{kind}/{cur['id']} ({server_name})")
            print(f"    [ok]   {kind}[{server_name}] updated (id={cur['id']})")

    return changed, ids_by_name


def _reconcile_overseerr(
    client: MaintainerrClient,
    cfg: dict[str, Any],
    settings_file: Path,
    env: dict[str, str],
    *,
    dry_run: bool,
) -> bool:
    ov_cfg = cfg.get("overseerr") or {}
    if not ov_cfg:
        return False

    url = _normalize_url(str(ov_cfg.get("url") or "http://overseerr:5055"))
    api_key = _load_overseerr_api_key(settings_file, env)
    if not api_key:
        raise MaintainerrApplyError(
            f"Missing Overseerr API key (neither OVERSEERR_API_KEY nor main.apiKey in {settings_file})"
        )
    print("    Overseerr apiKey: present (value not shown)")

    cur = client.get("/api/settings/seerr") or {}
    cur_url = _normalize_url(str(cur.get("url") or "")) if cur.get("url") else ""
    cur_key = cur.get("api_key") or ""

    diffs: list[str] = []
    if cur_url != url:
        diffs.append(f"url: {cur_url!r} -> {url!r}")
    if cur_key != api_key:
        diffs.append("api_key: " + ("updated" if cur_key else "unset -> set"))

    if not diffs:
        print("    [ok]   overseerr integration already matches")
        return False

    print("    diff overseerr: " + "; ".join(diffs))
    if dry_run:
        return True

    payload = {"url": url, "api_key": api_key}
    test_resp = client.post("/api/settings/test/seerr", payload)
    _assert_ok_status(test_resp, "POST /api/settings/test/seerr")
    save_resp = client.post("/api/settings/seerr", payload)
    _assert_ok_status(save_resp, "POST /api/settings/seerr")

    after = client.get("/api/settings/seerr") or {}
    if _normalize_url(str(after.get("url") or "")) != url or (after.get("api_key") or "") != api_key:
        raise MaintainerrApplyError("Maintainerr overseerr read-back mismatch")
    print("    [ok]   overseerr integration applied")
    return True


def _resolve_library_id(
    libraries: list[dict[str, Any]],
    *,
    library_type: str,
    library_name: str | None,
) -> str:
    if library_name:
        for lib in libraries:
            if str(lib.get("title") or "").strip().lower() == library_name.strip().lower():
                if not library_type or str(lib.get("type") or "").lower() == library_type.lower():
                    return str(lib["id"])
        for lib in libraries:
            if str(lib.get("title") or "").strip().lower() == library_name.strip().lower():
                return str(lib["id"])
    matches = [lib for lib in libraries if str(lib.get("type") or "").lower() == library_type.lower()]
    if len(matches) == 1:
        return str(matches[0]["id"])
    avail = ", ".join(f"{l.get('title')}({l.get('type')}:{l.get('id')})" for l in libraries)
    raise MaintainerrApplyError(
        f"Could not resolve Plex library name={library_name!r} type={library_type!r}; available: [{avail}]"
    )


def _canonical_rule(rule: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "section": int(rule.get("section", 0)),
        "operator": rule.get("operator"),
        "firstVal": rule["firstVal"],
        "action": int(rule["action"]),
    }
    if rule.get("lastVal") is not None:
        out["lastVal"] = rule["lastVal"]
    if rule.get("customVal") is not None:
        cv = rule["customVal"]
        out["customVal"] = {"ruleTypeId": int(cv["ruleTypeId"]), "value": str(cv["value"])}
    if rule.get("arrDiskPath"):
        out["arrDiskPath"] = str(rule["arrDiskPath"])
    if rule.get("username"):
        out["username"] = str(rule["username"])
    return out


def _decode_rules_yaml(client: MaintainerrClient, rules_yaml: str, data_type: str, name: str) -> list[dict[str, Any]]:
    resp = client.post("/api/rules/yaml/decode", {"yaml": rules_yaml, "mediaType": data_type})
    _assert_ok_status(resp, f"POST /api/rules/yaml/decode ({name})")
    try:
        decoded = json.loads(resp["result"])
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise MaintainerrApplyError(f"Unexpected decode response for `{name}`: {resp!r}") from exc
    if int(resp.get("skipped") or 0) > 0:
        raise MaintainerrApplyError(
            f"YAML decode skipped {resp['skipped']} rule(s) in `{name}`; check property identifiers"
        )
    return [_canonical_rule(r) for r in (decoded.get("rules") or [])]


def _extract_existing_rules(group: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in group.get("rules") or []:
        if "ruleJson" in row and isinstance(row["ruleJson"], str):
            parsed = json.loads(row["ruleJson"])
            parsed.setdefault("section", row.get("section", 0))
            out.append(_canonical_rule(parsed))
        else:
            out.append(_canonical_rule(row))
    return out


def _build_desired_rule_group(
    entry: dict[str, Any],
    *,
    library_id: str,
    decoded_rules: list[dict[str, Any]],
    radarr_ids: dict[str, int],
    sonarr_ids: dict[str, int],
    overseerr_enabled: bool = True,
) -> dict[str, Any]:
    col = entry.get("collection") or {}
    radarr_name = entry.get("radarr_server")
    sonarr_name = entry.get("sonarr_server")

    radarr_id: int | None = None
    if radarr_name:
        if str(radarr_name) not in radarr_ids:
            raise MaintainerrApplyError(f"Rule group `{entry['name']}` references unknown radarr_server `{radarr_name}`")
        radarr_id = radarr_ids[str(radarr_name)]

    sonarr_id: int | None = None
    if sonarr_name:
        if str(sonarr_name) not in sonarr_ids:
            raise MaintainerrApplyError(f"Rule group `{entry['name']}` references unknown sonarr_server `{sonarr_name}`")
        sonarr_id = sonarr_ids[str(sonarr_name)]

    payload: dict[str, Any] = {
        "libraryId": library_id,
        "name": str(entry["name"]),
        "description": str(entry.get("description") or ""),
        "isActive": bool(entry.get("isActive", True)),
        "arrAction": _resolve_arr_action(entry.get("arrAction", "DO_NOTHING")),
        "useRules": bool(entry.get("useRules", True)),
        "dataType": str(entry["dataType"]),
        "listExclusions": bool(entry.get("listExclusions", False)),
        "cleanupLeftoverFolders": bool(entry.get("cleanupLeftoverFolders", False)),
        "forceSeerr": bool(entry.get("forceSeerr", False)) if overseerr_enabled else False,
        "forceOmbi": False,
        "tagInArr": bool(entry.get("tagInArr", False)),
        "keepInMaintainerrOnly": bool(entry.get("keepInMaintainerrOnly", False)),
        "collection": {
            "visibleOnHome": bool(col.get("visibleOnHome", False)),
            "visibleOnRecommended": bool(col.get("visibleOnRecommended", False)),
            "deleteAfterDays": int(col["deleteAfterDays"]) if col.get("deleteAfterDays") is not None else None,
            "manualCollection": bool(col.get("manualCollection", False)),
            "keepLogsForMonths": int(col.get("keepLogsForMonths", 6)),
        },
        "rules": decoded_rules,
    }
    if entry.get("ruleHandlerCronSchedule") is not None:
        payload["ruleHandlerCronSchedule"] = entry["ruleHandlerCronSchedule"]
    if radarr_id is not None:
        payload["radarrSettingsId"] = radarr_id
    if sonarr_id is not None:
        payload["sonarrSettingsId"] = sonarr_id
    return payload


def _diff_rule_group(existing: dict[str, Any], desired: dict[str, Any]) -> list[str]:
    col = existing.get("collection") or {}
    diffs: list[str] = []

    top_actual = {
        "libraryId": str(existing.get("libraryId") or ""),
        "name": existing.get("name"),
        "description": existing.get("description") or "",
        "isActive": bool(existing.get("isActive")),
        "useRules": bool(existing.get("useRules")),
        "dataType": existing.get("dataType"),
        "ruleHandlerCronSchedule": existing.get("ruleHandlerCronSchedule"),
        "arrAction": int(col.get("arrAction", existing.get("arrAction", 0))),
        "listExclusions": bool(col.get("listExclusions", existing.get("listExclusions", False))),
        "cleanupLeftoverFolders": bool(col.get("cleanupLeftoverFolders", existing.get("cleanupLeftoverFolders", False))),
        "forceSeerr": bool(col.get("forceSeerr", existing.get("forceSeerr", False))),
        "tagInArr": bool(col.get("tagInArr", existing.get("tagInArr", False))),
        "keepInMaintainerrOnly": bool(col.get("keepInMaintainerrOnly", existing.get("keepInMaintainerrOnly", False))),
        "radarrSettingsId": col.get("radarrSettingsId", existing.get("radarrSettingsId")),
        "sonarrSettingsId": col.get("sonarrSettingsId", existing.get("sonarrSettingsId")),
    }
    for k, actual in top_actual.items():
        exp = desired.get(k)
        if actual != exp:
            diffs.append(f"{k}: {actual!r} -> {exp!r}")

    for ck, exp in (desired.get("collection") or {}).items():
        actual = col.get(ck)
        if ck in ("visibleOnHome", "visibleOnRecommended", "manualCollection"):
            actual = bool(actual)
        if actual != exp:
            diffs.append(f"collection.{ck}: {actual!r} -> {exp!r}")

    existing_rules = _extract_existing_rules(existing)
    if existing_rules != desired["rules"]:
        diffs.append(f"rules: {len(existing_rules)} rule(s) differ from YAML ({len(desired['rules'])} rule(s))")

    return diffs


def _reconcile_rule_groups(
    client: MaintainerrClient,
    rule_groups_cfg: list[dict[str, Any]],
    *,
    radarr_ids: dict[str, int],
    sonarr_ids: dict[str, int],
    overseerr_enabled: bool = True,
    dry_run: bool,
) -> bool:
    if not rule_groups_cfg:
        return False

    libraries: list[dict[str, Any]] = []
    try:
        raw_libs = client.get("/api/media-server/libraries")
        if isinstance(raw_libs, list):
            libraries = raw_libs
    except MaintainerrApplyError:
        libraries = []

    if not libraries:
        if dry_run:
            for entry in rule_groups_cfg:
                name = entry.get("name")
                data_type = str(entry["dataType"])
                decoded = _decode_rules_yaml(client, str(entry["rules_yaml"]), data_type, str(name))
                print(
                    f"    [plan] Plex libraries not yet loaded; validated YAML for `{name}` "
                    f"({len(decoded)} rules, dataType={data_type})"
                )
            return True
        raise MaintainerrApplyError("Could not read Plex libraries from /api/media-server/libraries")

    existing_groups = client.get("/api/rules") or []
    by_name = {str(g.get("name") or ""): g for g in existing_groups}
    changed = False

    for entry in rule_groups_cfg:
        name = str(entry["name"])
        lib_id = _resolve_library_id(
            libraries,
            library_type=str(entry.get("library_type") or ""),
            library_name=entry.get("library_name"),
        )
        decoded_rules = _decode_rules_yaml(client, str(entry["rules_yaml"]), str(entry["dataType"]), name)

        # In dry-run when radarr/sonarr server is not created yet, synthesize a placeholder ID for diffing.
        eff_radarr = dict(radarr_ids)
        eff_sonarr = dict(sonarr_ids)
        if dry_run:
            if entry.get("radarr_server") and str(entry["radarr_server"]) not in eff_radarr:
                eff_radarr[str(entry["radarr_server"])] = -1
            if entry.get("sonarr_server") and str(entry["sonarr_server"]) not in eff_sonarr:
                eff_sonarr[str(entry["sonarr_server"])] = -1

        desired = _build_desired_rule_group(
            entry,
            library_id=lib_id,
            decoded_rules=decoded_rules,
            radarr_ids=eff_radarr,
            sonarr_ids=eff_sonarr,
            overseerr_enabled=overseerr_enabled,
        )

        existing = by_name.get(name)
        if existing is None:
            changed = True
            print(
                f"    diff rule_group[{name}]: <missing> -> libraryId={lib_id}, "
                f"dataType={desired['dataType']}, arrAction={desired['arrAction']}, "
                f"deleteAfterDays={desired['collection']['deleteAfterDays']}, rules={len(decoded_rules)}"
            )
            if not dry_run:
                resp = client.post("/api/rules", desired)
                _assert_ok_status(resp, f"POST /api/rules ({name})")
                print(f"    [ok]   rule_group[{name}] created")
        else:
            diffs = _diff_rule_group(existing, desired)
            if not diffs:
                print(f"    [ok]   rule_group[{name}] already matches (id={existing['id']})")
                continue
            changed = True
            print(f"    diff rule_group[{name}]: " + "; ".join(diffs))
            if not dry_run:
                update_payload = dict(desired, id=int(existing["id"]))
                resp = client.put("/api/rules", update_payload)
                _assert_ok_status(resp, f"PUT /api/rules ({name})")
                print(f"    [ok]   rule_group[{name}] updated (id={existing['id']})")

    return changed


def _verify_connections(client: MaintainerrClient, *, token_env: str) -> None:
    plex_res = client.get("/api/settings/test/plex") or {}
    if plex_res.get("code") != 1:
        raise MaintainerrApplyError(f"Plex connectivity test failed: {plex_res.get('message')}")
    print(f"    [ok]   Plex connected (version={plex_res.get('message')})")

    if token_env == "PLEX_ADMIN_TOKEN":
        auth_res = client.get("/api/settings/test/plex/auth") or {}
        if auth_res.get("code") != 1:
            if auth_res.get("unreachable"):
                print(f"    [warn] plex.tv auth check unreachable: {auth_res.get('message')}")
            else:
                raise MaintainerrApplyError(f"Plex auth token validation failed: {auth_res.get('message')}")
        else:
            print("    [ok]   plex.tv auth token valid")

    setup_ok = client.get("/api/settings/test/setup")
    if not setup_ok:
        raise MaintainerrApplyError("Maintainerr /api/settings/test/setup returned false")
    rules = client.get("/api/rules") or []
    print(f"    [ok]   Maintainerr setup verified ({len(rules)} rule group(s) configured)")


ACTION_NAMES_BY_CODE: dict[int, str] = {code: name for name, code in SERVARR_ACTIONS.items()}


def _yaml_quote(val: str) -> str:
    escaped = val.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _find_unmanaged_rule_groups(
    client: MaintainerrClient,
    rule_groups_cfg: list[dict[str, Any]],
) -> list[str]:
    managed_names = {str(entry.get("name") or "") for entry in rule_groups_cfg}
    existing_groups = client.get("/api/rules") or []
    unmanaged: list[str] = []
    for g in existing_groups:
        gname = str(g.get("name") or "")
        if gname and gname not in managed_names:
            unmanaged.append(gname)
    return unmanaged


def export_maintainerr(
    *,
    url: str,
    client_factory: type[MaintainerrClient] = MaintainerrClient,
) -> str:
    """Export live Maintainerr settings, integrations, and rules as maintainerr.yml (secrets redacted)."""
    if _probe_status(url) is None:
        raise MaintainerrApplyError(f"Maintainerr is not reachable at {url}")
    client = client_factory(url)

    settings = client.get("/api/settings") or {}
    radarr_list = client.get("/api/settings/radarr") or []
    sonarr_list = client.get("/api/settings/sonarr") or []
    seerr = client.get("/api/settings/seerr") or {}
    libraries = client.get("/api/media-server/libraries") or []
    groups = client.get("/api/rules") or []

    lib_by_id = {str(lib.get("key") or ""): lib for lib in libraries if isinstance(lib, dict)}
    radarr_by_id = {int(r["id"]): str(r.get("serverName") or "") for r in radarr_list if isinstance(r, dict) and r.get("id") is not None}
    sonarr_by_id = {int(s["id"]): str(s.get("serverName") or "") for s in sonarr_list if isinstance(s, dict) and s.get("id") is not None}

    lines: list[str] = [
        "---",
        "# Exported from live Maintainerr (secret values replaced with env key references).",
        "",
        "settings:",
        f"  applicationTitle: {settings.get('applicationTitle') or 'Maintainerr'}",
        f"  applicationUrl: {settings.get('applicationUrl') or 'localhost'}",
        f"  telemetryEnabled: {'true' if bool(settings.get('telemetryEnabled', False)) else 'false'}",
        f"  collection_handler_job_cron: {_yaml_quote(str(settings.get('collection_handler_job_cron') or '0 0-23/12 * * *'))}",
        f"  rules_handler_job_cron: {_yaml_quote(str(settings.get('rules_handler_job_cron') or '0 0-23/8 * * *'))}",
        "",
        "plex:",
        f"  name: {settings.get('plex_name') or 'Cooper Station'}",
        f"  hostname: {settings.get('plex_hostname') or 'plex'}",
        f"  port: {int(settings.get('plex_port') or 32400)}",
        f"  ssl: {'true' if bool(settings.get('plex_ssl')) else 'false'}",
        f"  manual_mode: {'true' if bool(settings.get('plex_manual_mode')) else 'false'}",
        "  token_env: PLEX_ADMIN_TOKEN",
        "",
        "radarr:",
    ]
    for idx, r in enumerate(radarr_list):
        lines.extend([
            f"  - serverName: {r.get('serverName') or f'Radarr{idx + 1}'}",
            f"    url: {r.get('url') or 'http://radarr:7878'}",
            "    api_key_env: RADARR_API_KEY",
            f"    tagExclusions: {'true' if bool(r.get('tagExclusions')) else 'false'}",
            f"    exclusionTag: {r.get('exclusionTag') or 'maintainerr-keep'}",
            f"    untagOnUnexclude: {'true' if bool(r.get('untagOnUnexclude')) else 'false'}",
        ])
    lines.extend(["", "sonarr:"])
    for idx, s in enumerate(sonarr_list):
        lines.extend([
            f"  - serverName: {s.get('serverName') or f'Sonarr{idx + 1}'}",
            f"    url: {s.get('url') or 'http://sonarr:8989'}",
            "    api_key_env: SONARR_API_KEY",
            f"    tagExclusions: {'true' if bool(s.get('tagExclusions')) else 'false'}",
            f"    exclusionTag: {s.get('exclusionTag') or 'maintainerr-keep'}",
            f"    untagOnUnexclude: {'true' if bool(s.get('untagOnUnexclude')) else 'false'}",
        ])
    lines.extend([
        "",
        "overseerr:",
        f"  url: {seerr.get('url') or 'http://overseerr:5055'}",
        "",
        "rule_groups:",
    ])

    for g in groups:
        col = g.get("collection") or {}
        lib = lib_by_id.get(str(g.get("libraryId") or "")) or {}
        lib_type = str(lib.get("type") or ("movie" if str(g.get("dataType")) == "1" else "show"))
        lib_name = str(lib.get("title") or ("Movies" if lib_type == "movie" else "TV"))
        arr_code = int(col.get("arrAction", g.get("arrAction", 4)))
        arr_action = ACTION_NAMES_BY_CODE.get(arr_code, str(arr_code))
        data_type = str(g.get("dataType") or ("movie" if lib_type == "movie" else "season"))

        lines.extend([
            f"  - name: {g.get('name')}",
            f"    description: {g.get('description') or ''}",
            f"    library_type: {lib_type}",
            f"    library_name: {lib_name}",
            f"    dataType: {data_type}",
            f"    isActive: {'true' if bool(g.get('isActive', True)) else 'false'}",
            f"    useRules: {'true' if bool(g.get('useRules', True)) else 'false'}",
            f"    arrAction: {arr_action}",
        ])
        rid = col.get("radarrSettingsId", g.get("radarrSettingsId"))
        sid = col.get("sonarrSettingsId", g.get("sonarrSettingsId"))
        if rid is not None and int(rid) in radarr_by_id:
            lines.append(f"    radarr_server: {radarr_by_id[int(rid)]}")
        if sid is not None and int(sid) in sonarr_by_id:
            lines.append(f"    sonarr_server: {sonarr_by_id[int(sid)]}")
        lines.extend([
            f"    listExclusions: {'true' if bool(col.get('listExclusions', g.get('listExclusions', False))) else 'false'}",
            f"    cleanupLeftoverFolders: {'true' if bool(col.get('cleanupLeftoverFolders', g.get('cleanupLeftoverFolders', False))) else 'false'}",
            f"    forceSeerr: {'true' if bool(col.get('forceSeerr', g.get('forceSeerr', False))) else 'false'}",
            f"    tagInArr: {'true' if bool(col.get('tagInArr', g.get('tagInArr', False))) else 'false'}",
            f"    keepInMaintainerrOnly: {'true' if bool(col.get('keepInMaintainerrOnly', g.get('keepInMaintainerrOnly', False))) else 'false'}",
            "    collection:",
            f"      visibleOnHome: {'true' if bool(col.get('visibleOnHome', False)) else 'false'}",
            f"      visibleOnRecommended: {'true' if bool(col.get('visibleOnRecommended', False)) else 'false'}",
            f"      deleteAfterDays: {col.get('deleteAfterDays') if col.get('deleteAfterDays') is not None else 'null'}",
            f"      manualCollection: {'true' if bool(col.get('manualCollection', False)) else 'false'}",
            f"      keepLogsForMonths: {int(col.get('keepLogsForMonths') or 6)}",
        ])
        extracted = _extract_existing_rules(g)
        enc_resp = client.post(
            "/api/rules/yaml/encode",
            {"rules": json.dumps(extracted), "mediaType": data_type},
        )
        _assert_ok_status(enc_resp, f"POST /api/rules/yaml/encode ({g.get('name')})")
        yaml_body = str((enc_resp or {}).get("result") or "").rstrip("\n")
        lines.append("    rules_yaml: |")
        for yline in yaml_body.splitlines():
            lines.append(f"      {yline}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def apply_maintainerr(
    *,
    repo_root: Path,
    env: dict[str, str],
    url: str,
    config_yml: Path,
    settings_file: Path,
    dry_run: bool = False,
    check: bool = False,
    strict: bool = False,
    client_factory: type[MaintainerrClient] = MaintainerrClient,
) -> int:
    if not config_yml.is_file():
        raise MaintainerrApplyError(f"Missing Maintainerr config file: {config_yml}")

    cfg = expand_env_vars(parse_yaml(config_yml.read_text(encoding="utf-8")), env)
    if not isinstance(cfg, dict):
        raise MaintainerrApplyError(f"{config_yml} must parse to a top-level mapping")

    print(f"==> Maintainerr config applier -> {url} ({'dry-run' if dry_run else 'apply'})")
    status = _probe_status(url)
    if status is None:
        if dry_run and not check:
            print("    [plan] Maintainerr not reachable; would reconcile settings, Plex, Radarr, Sonarr, Overseerr, and rule groups")
            return 0
        raise MaintainerrApplyError(f"Maintainerr is not reachable at {url}")

    radarr_enabled = _is_enabled(env, "RADARR_ENABLED", True)
    sonarr_enabled = _is_enabled(env, "SONARR_ENABLED", True)
    overseerr_enabled = _is_enabled(env, "OVERSEERR_ENABLED", True)

    client = client_factory(url)
    changed = False
    changed |= _reconcile_general_and_plex(client, cfg, env, dry_run=dry_run)

    if radarr_enabled:
        radarr_changed, radarr_ids = _reconcile_arr_servers(
            client, "radarr", list(cfg.get("radarr") or []), env, dry_run=dry_run
        )
        changed |= radarr_changed
    else:
        radarr_ids = {}
        print("    [skip] radarr integration (RADARR_ENABLED=false)")

    if sonarr_enabled:
        sonarr_changed, sonarr_ids = _reconcile_arr_servers(
            client, "sonarr", list(cfg.get("sonarr") or []), env, dry_run=dry_run
        )
        changed |= sonarr_changed
    else:
        sonarr_ids = {}
        print("    [skip] sonarr integration (SONARR_ENABLED=false)")

    if overseerr_enabled:
        changed |= _reconcile_overseerr(client, cfg, settings_file, env, dry_run=dry_run)
    else:
        print("    [skip] overseerr integration (OVERSEERR_ENABLED=false)")

    active_rule_groups: list[dict[str, Any]] = []
    for entry in list(cfg.get("rule_groups") or []):
        if entry.get("radarr_server") and not radarr_enabled:
            print(f"    [skip] rule_group[{entry.get('name')}]: RADARR_ENABLED=false")
            continue
        if entry.get("sonarr_server") and not sonarr_enabled:
            print(f"    [skip] rule_group[{entry.get('name')}]: SONARR_ENABLED=false")
            continue
        active_rule_groups.append(entry)

    changed |= _reconcile_rule_groups(
        client,
        active_rule_groups,
        radarr_ids=radarr_ids,
        sonarr_ids=sonarr_ids,
        overseerr_enabled=overseerr_enabled,
        dry_run=dry_run,
    )

    unmanaged = _find_unmanaged_rule_groups(client, active_rule_groups)
    for gname in unmanaged:
        print(f"    [warn] Unmanaged Maintainerr rule_group (not in maintainerr.yml): `{gname}`")

    if dry_run:
        print("    Dry-run complete (no changes written).")
        if check and (changed or (strict and unmanaged)):
            return 2
        return 0

    token_env = str((cfg.get("plex") or {}).get("token_env") or "PLEX_ADMIN_TOKEN")
    _verify_connections(client, token_env=token_env)
    print("==> Maintainerr configuration applied")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Idempotently reconcile Maintainerr settings, integrations, and rule groups from maintainerr.yml."
    )
    parser.add_argument(
        "--url",
        default=DEFAULT_MAINTAINERR_URL,
        help=f"Maintainerr base URL (default {DEFAULT_MAINTAINERR_URL})",
    )
    parser.add_argument("--config-yml", type=Path, default=None, help="Path to maintainerr.yml")
    parser.add_argument("--env-file", type=Path, default=None, help="Path to .env.secrets")
    parser.add_argument("--config-file", type=Path, default=None, help="Path to .env.config")
    parser.add_argument("--settings-file", type=Path, default=None, help="Path to config/overseerr/settings.json")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="Apply changes (default)")
    mode.add_argument("--dry-run", action="store_true", help="Show planned diffs only without writing")
    mode.add_argument("--export", action="store_true", help="Export live Maintainerr settings and rules as YAML (secrets redacted)")
    parser.add_argument("--check", action="store_true", help="With --dry-run, exit 2 if drift is detected")
    parser.add_argument("--strict", action="store_true", help="With --dry-run --check, treat unmanaged UI rule groups as drift (exit 2)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    repo_root = Path(__file__).resolve().parent.parent
    env = _resolve_env(repo_root, args.env_file, args.config_file)

    config_yml = args.config_yml or (repo_root / "maintainerr.yml")
    if args.settings_file is not None:
        settings_file = args.settings_file
    else:
        cfg_root = env.get("CONFIG_ROOT") or "config"
        settings_file = _resolve_host_path(cfg_root, repo_root) / "overseerr" / "settings.json"

    try:
        if args.export:
            sys.stdout.write(export_maintainerr(url=args.url))
            return 0
        return apply_maintainerr(
            repo_root=repo_root,
            env=env,
            url=args.url,
            config_yml=config_yml,
            settings_file=settings_file,
            dry_run=bool(args.dry_run),
            check=bool(args.check),
            strict=bool(args.strict),
        )
    except MaintainerrApplyError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
