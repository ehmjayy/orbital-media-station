#!/usr/bin/env python3
"""Cross-platform, idempotent Cloudflare Edge IaC reconciler (stdlib only).

Reconciles Cloudflare Tunnel ingress rules, Zone DNS CNAME records, and
Cloudflare Access (Google IdP + self-hosted applications + Allow policy) from
`cloudflare-edge.yml` using Cloudflare API v4:
  - Tunnel ingress: `GET|PUT /accounts/{account_id}/cfd_tunnel/{tunnel_id}/configurations`
  - DNS records:    `GET|POST|PATCH /zones/{zone_id}/dns_records`
  - Access IdPs:    `GET /accounts/{account_id}/access/identity_providers`
  - Access apps:    `GET|POST|PUT /accounts/{account_id}/access/apps`
  - Access policies:`GET|POST|PUT /accounts/{account_id}/access/policies` (reusable)
                    and `/accounts/{account_id}/access/apps/{app_id}/policies` (app-scoped)

Security invariants:
  * Never prints `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_TUNNEL_TOKEN`, or
    `CLOUDFLARE_ACCESS_ALLOW_EMAIL` values.
  * Never creates a `plex.` route or DNS record.
  * Non-destructive by default: unmanaged DNS records and Access apps are
    reported as warnings, never deleted automatically.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Sequence

CLOUDFLARE_API_BASE = "https://api.cloudflare.com/client/v4"
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_DRIFT = 2


class CloudflareEdgeError(RuntimeError):
    """Operational error reported cleanly without printing secrets."""


def _is_placeholder(val: str | None) -> bool:
    if val is None:
        return True
    cleaned = val.strip().strip('"').strip("'")
    return not cleaned or cleaned.startswith("your_")


def _mask_email(email: str) -> str:
    if "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    if len(local) <= 1:
        masked_local = "*"
    else:
        masked_local = local[0] + "***"
    return f"{masked_local}@{domain}"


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


def _update_env_keys(path: Path, updates: dict[str, str]) -> list[str]:
    if not updates:
        return []
    raw_bytes = path.read_bytes()
    has_bom = raw_bytes.startswith(b"\xef\xbb\xbf")
    text = raw_bytes.decode("utf-8-sig")
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(nl)

    remaining = dict(updates)
    changed: list[str] = []
    for idx, line in enumerate(lines):
        match = re.match(r"^\s*([A-Za-z0-9_]+)\s*=", line)
        if not match:
            continue
        key = match.group(1)
        if key in remaining:
            lines[idx] = f"{key}={remaining.pop(key)}"
            changed.append(key)

    if remaining:
        while lines and lines[-1].strip() == "":
            lines.pop()
        lines.append("")
        lines.append("# Cloudflare Edge IDs (populated by scripts/cloudflare-edge.py --discover-ids --write-config)")
        for key, val in remaining.items():
            lines.append(f"{key}={val}")
            changed.append(key)
        lines.append("")

    tmp = path.with_name(path.name + ".tmp")
    encoding = "utf-8-sig" if has_bom else "utf-8"
    with open(tmp, "w", encoding=encoding, newline="") as fh:
        fh.write(nl.join(lines))
    os.replace(tmp, path)
    return sorted(changed)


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
    """Parse the structured YAML subset used by `cloudflare-edge.yml` and `site/tunnel/config.yml`."""
    raw_lines = text.splitlines()
    tokens: list[tuple[int, str]] = []
    for raw_line in raw_lines:
        cleaned = _strip_yaml_comment(raw_line)
        if not cleaned.strip():
            continue
        stripped = cleaned.lstrip(" ")
        if stripped == "---":
            continue
        indent = len(cleaned) - len(stripped)
        tokens.append((indent, stripped))

    def parse_block(idx: int, min_indent: int) -> tuple[Any, int]:
        if idx >= len(tokens):
            return None, idx
        indent, first = tokens[idx]
        if indent < min_indent:
            return None, idx
        if first == "-" or first.startswith("- "):
            return parse_list(idx, indent)
        return parse_dict(idx, indent)

    def parse_list(idx: int, list_indent: int) -> tuple[list[Any], int]:
        items: list[Any] = []
        while idx < len(tokens):
            indent, content = tokens[idx]
            if indent < list_indent:
                break
            if indent > list_indent or not (content == "-" or content.startswith("- ")):
                break
            rest = content[1:].lstrip(" ") if content != "-" else ""
            if not rest:
                child, idx = parse_block(idx + 1, list_indent + 1)
                items.append(child)
                continue
            kv = _split_yaml_kv(rest)
            if kv is None:
                items.append(_parse_yaml_scalar(rest))
                idx += 1
                continue
            item_indent = indent + 2
            k, v = kv
            entry: dict[str, Any] = {}
            if v == "":
                child, idx = parse_block(idx + 1, item_indent + 1)
                entry[k] = child
            else:
                entry[k] = _parse_yaml_scalar(v)
                idx += 1
            if idx < len(tokens) and tokens[idx][0] >= item_indent and not tokens[idx][1].startswith("- "):
                extra, idx = parse_dict(idx, tokens[idx][0])
                entry.update(extra)
            items.append(entry)
        return items, idx

    def parse_dict(idx: int, dict_indent: int) -> tuple[dict[str, Any], int]:
        mapping: dict[str, Any] = {}
        while idx < len(tokens):
            indent, content = tokens[idx]
            if indent < dict_indent:
                break
            if indent > dict_indent or content.startswith("- "):
                break
            kv = _split_yaml_kv(content)
            if kv is None:
                raise CloudflareEdgeError(f"Invalid YAML line: {content}")
            k, v = kv
            if v == "":
                if idx + 1 < len(tokens) and tokens[idx + 1][0] >= dict_indent:
                    child_indent, child_content = tokens[idx + 1]
                    if child_indent > dict_indent or (child_indent == dict_indent and child_content.startswith("- ")):
                        child, idx = parse_block(idx + 1, child_indent)
                        mapping[k] = child
                        continue
                mapping[k] = None
                idx += 1
            else:
                mapping[k] = _parse_yaml_scalar(v)
                idx += 1
        return mapping, idx

    parsed, _ = parse_block(0, 0)
    return parsed if parsed is not None else {}


def decode_tunnel_token_ids(token: str) -> tuple[str, str] | None:
    """Extract (account_id, tunnel_id) from a CLOUDFLARE_TUNNEL_TOKEN JWT/base64 payload without logging it."""
    if _is_placeholder(token):
        return None
    raw = token.strip()
    padded = raw + "=" * (-len(raw) % 4)
    try:
        decoded = base64.b64decode(padded.encode("ascii"), validate=True).decode("utf-8")
        obj = json.loads(decoded)
    except Exception:
        return None
    if isinstance(obj, dict):
        acct = str(obj.get("a") or "").strip()
        tid = str(obj.get("t") or "").strip()
        if acct and tid:
            return acct, tid
    return None


def normalize_team_domain(raw: str) -> str:
    cleaned = raw.strip().removeprefix("https://").removeprefix("http://").rstrip("/")
    if cleaned and "." not in cleaned:
        cleaned = f"{cleaned}.cloudflareaccess.com"
    return cleaned


def validate_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    """Validate `cloudflare-edge.yml` and reject forbidden routes (such as `plex.`)."""
    if not isinstance(manifest, dict):
        raise CloudflareEdgeError("Manifest must be a YAML mapping.")
    tunnel = manifest.get("tunnel")
    access = manifest.get("access")
    routes = manifest.get("routes")
    if not isinstance(tunnel, dict) or not isinstance(access, dict) or not isinstance(routes, list) or not routes:
        raise CloudflareEdgeError("Manifest must define `tunnel`, `access`, and a non-empty `routes` list.")

    seen_hosts: set[str] = set()
    for idx, route in enumerate(routes):
        if not isinstance(route, dict):
            raise CloudflareEdgeError(f"Route #{idx + 1} must be a mapping.")
        host = str(route.get("hostname") or "").strip().lower()
        service = str(route.get("service") or "").strip()
        if not host or not service:
            raise CloudflareEdgeError(f"Route #{idx + 1} is missing `hostname` or `service`.")
        if host == "plex" or host.startswith("plex."):
            raise CloudflareEdgeError(
                f"Refusing forbidden route `{host}`: Plex must never be proxied through Cloudflare."
            )
        if host in seen_hosts:
            raise CloudflareEdgeError(f"Duplicate hostname `{host}` in manifest.")
        seen_hosts.add(host)
        if "access" not in route or not isinstance(route["access"], bool):
            raise CloudflareEdgeError(f"Route `{host}` must specify boolean `access: true|false`.")
        if route["access"] and not str(route.get("app_name") or "").strip():
            raise CloudflareEdgeError(f"Access-gated route `{host}` must specify `app_name`.")

    return manifest


SERVICE_TOGGLE_DEFAULTS: dict[str, tuple[str, bool]] = {
    "plex": ("PLEX_ENABLED", True),
    "vpn": ("VPN_ENABLED", True),
    "qbittorrent": ("QBITTORRENT_ENABLED", True),
    "radarr": ("RADARR_ENABLED", True),
    "sonarr": ("SONARR_ENABLED", True),
    "prowlarr": ("PROWLARR_ENABLED", True),
    "bazarr": ("BAZARR_ENABLED", True),
    "overseerr": ("OVERSEERR_ENABLED", True),
    "maintainerr": ("MAINTAINERR_ENABLED", True),
    "npm": ("NPM_ENABLED", True),
    "cloudflared": ("CLOUDFLARED_ENABLED", True),
    "site": ("SITE_ENABLED", False),
    "tdarr": ("TDARR_ENABLED", False),
    "sportarr": ("SPORTARR_ENABLED", False),
    "autobrr": ("AUTOBRR_ENABLED", False),
    "flaresolverr": ("FLARESOLVERR_ENABLED", False),
}


def is_service_enabled(env: dict[str, str], service_name: str) -> bool:
    """Return True when the named service is enabled in `.env.config`."""
    svc = service_name.strip().lower()
    var_name, default = SERVICE_TOGGLE_DEFAULTS.get(svc, (f"{svc.upper()}_ENABLED", True))
    raw = env.get(var_name)
    if raw is None or not str(raw).strip():
        return default
    cleaned = str(raw).split("#", 1)[0].strip().strip('"').strip("'").lower()
    if not cleaned:
        return default
    return cleaned in ("1", "true", "yes", "on")


def is_site_enabled(env: dict[str, str]) -> bool:
    """Return True when the optional `site` container is enabled via SITE_ENABLED."""
    return is_service_enabled(env, "site")


def filter_manifest_for_env(manifest: dict[str, Any], env: dict[str, str]) -> dict[str, Any]:
    """Filter manifest routes by `requires: <service>` against enabled services."""
    filtered_routes: list[dict[str, Any]] = []
    for route in manifest["routes"]:
        req = str(route.get("requires") or "").strip().lower()
        if not req and str(route.get("service") or "").strip().lower() == "http://site:8080":
            req = "site"
        if req and not is_service_enabled(env, req):
            continue
        filtered_routes.append(route)
    if not filtered_routes:
        raise CloudflareEdgeError("No routes remain after filtering manifest for enabled services.")
    return {**manifest, "routes": filtered_routes}


def build_desired_ingress(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    tunnel = manifest["tunnel"]
    catch_all = str(tunnel.get("catch_all_service") or "http_status:404").strip()
    rules: list[dict[str, Any]] = []
    for route in manifest["routes"]:
        origin_req: dict[str, Any] = {}
        if route.get("http_host_header"):
            origin_req["httpHostHeader"] = str(route["http_host_header"]).strip()
        if "disable_chunked_encoding" in route and route["disable_chunked_encoding"] is not None:
            origin_req["disableChunkedEncoding"] = bool(route["disable_chunked_encoding"])
        rule: dict[str, Any] = {
            "hostname": str(route["hostname"]).strip().lower(),
            "service": str(route["service"]).strip(),
        }
        if origin_req:
            rule["originRequest"] = origin_req
        rules.append(rule)
    rules.append({"service": catch_all})
    return rules


def normalize_ingress_rule(rule: dict[str, Any]) -> dict[str, Any]:
    """Normalize a Cloudflare tunnel ingress rule so server defaults don't cause noisy diffs."""
    out: dict[str, Any] = {"service": str(rule.get("service") or "").strip()}
    if rule.get("hostname"):
        out["hostname"] = str(rule["hostname"]).strip().lower()
    if rule.get("path"):
        out["path"] = str(rule["path"]).strip()
    raw_or = rule.get("originRequest")
    if isinstance(raw_or, dict):
        norm_or: dict[str, Any] = {}
        for k, v in raw_or.items():
            if v is None or v == "" or v == {} or v == []:
                continue
            # Cloudflare API omits default False unless explicitly set, while our manifest
            # sets disableChunkedEncoding: false on routes; keep false only when meaningful
            # or compare consistently across both sides.
            if k == "disableChunkedEncoding" and v is False:
                continue
            norm_or[k] = v
        if norm_or:
            out["originRequest"] = norm_or
    return out


def check_reference_tunnel_config(
    manifest: dict[str, Any],
    ref_path: Path,
    *,
    env: dict[str, str] | None = None,
) -> list[str]:
    """Check whether `site/tunnel/config.yml` matches `cloudflare-edge.yml` ingress rules."""
    if not ref_path.is_file():
        return [f"missing reference file {ref_path}"]
    ref = parse_yaml(ref_path.read_text(encoding="utf-8"))
    if env is not None:
        ref = expand_env_vars(ref, env)
    ref_ingress = ref.get("ingress") if isinstance(ref, dict) else None
    if not isinstance(ref_ingress, list):
        return [f"{ref_path} has no `ingress` list"]

    desired = [normalize_ingress_rule(r) for r in build_desired_ingress(manifest)]
    actual = [normalize_ingress_rule(r) for r in ref_ingress if isinstance(r, dict)]
    if desired != actual:
        return [
            f"reference drift in {ref_path.name}: expected {len(desired)} ingress rules matching cloudflare-edge.yml, got {len(actual)}"
        ]
    return []


class CloudflareClient:
    """Minimal stdlib-only Cloudflare API v4 HTTP client."""

    def __init__(self, api_token: str, base_url: str = CLOUDFLARE_API_BASE, timeout_s: float = 20.0) -> None:
        self.api_token = api_token
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s

    def request(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        if query:
            qs = urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})
            if qs:
                url = f"{url}?{qs}"
        headers = {
            "Authorization": f"Bearer {self.api_token}",
            "Accept": "application/json",
        }
        data: bytes | None = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                raw = resp.read().decode("utf-8")
                parsed = json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            err_raw = exc.read().decode("utf-8", errors="replace")
            msg = f"Cloudflare API {method} {path} failed (HTTP {exc.code})"
            try:
                err_obj = json.loads(err_raw)
                errs = err_obj.get("errors") or []
                if errs:
                    details = "; ".join(f"{e.get('code')}: {e.get('message')}" for e in errs)
                    msg = f"{msg}: {details}"
            except Exception:
                pass
            raise CloudflareEdgeError(msg) from exc
        except urllib.error.URLError as exc:
            raise CloudflareEdgeError(f"Cloudflare API {method} {path} network error: {exc.reason}") from exc

        if not isinstance(parsed, dict) or not parsed.get("success", False):
            errs = parsed.get("errors") if isinstance(parsed, dict) else []
            details = "; ".join(f"{e.get('code')}: {e.get('message')}" for e in (errs or []))
            raise CloudflareEdgeError(f"Cloudflare API {method} {path} returned success=false: {details}")
        return parsed

    def get(self, path: str, *, query: dict[str, Any] | None = None) -> Any:
        return self.request("GET", path, query=query).get("result")

    def get_paginated(self, path: str, *, query: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        page = 1
        while True:
            q = dict(query or {})
            q.setdefault("per_page", 100)
            q["page"] = page
            resp = self.request("GET", path, query=q)
            batch = resp.get("result") or []
            if isinstance(batch, list):
                results.extend(batch)
            info = resp.get("result_info") or {}
            total_pages = int(info.get("total_pages") or 1)
            if page >= total_pages or not batch:
                break
            page += 1
        return results


def resolve_ids(
    manifest: dict[str, Any],
    env: dict[str, str],
    client: CloudflareClient | None = None,
) -> dict[str, str]:
    """Resolve required non-secret Cloudflare IDs from env, cross-checking token payload."""
    tunnel_cfg = manifest["tunnel"]
    access_cfg = manifest["access"]

    acct_env = tunnel_cfg["account_id_env"]
    tid_env = tunnel_cfg["tunnel_id_env"]
    zid_env = tunnel_cfg["zone_id_env"]
    team_env = access_cfg["team_domain_env"]

    account_id = "" if _is_placeholder(env.get(acct_env)) else env[acct_env].strip()
    tunnel_id = "" if _is_placeholder(env.get(tid_env)) else env[tid_env].strip()
    zone_id = "" if _is_placeholder(env.get(zid_env)) else env[zid_env].strip()
    team_domain = "" if _is_placeholder(env.get(team_env)) else normalize_team_domain(env[team_env])

    token_ids = decode_tunnel_token_ids(env.get("CLOUDFLARE_TUNNEL_TOKEN", ""))
    if token_ids:
        tok_acct, tok_tid = token_ids
        if account_id and account_id != tok_acct:
            raise CloudflareEdgeError(
                f"{acct_env} ({account_id}) does not match CLOUDFLARE_TUNNEL_TOKEN account ID ({tok_acct})."
            )
        if tunnel_id and tunnel_id != tok_tid:
            raise CloudflareEdgeError(
                f"{tid_env} ({tunnel_id}) does not match CLOUDFLARE_TUNNEL_TOKEN tunnel ID ({tok_tid})."
            )
        account_id = account_id or tok_acct
        tunnel_id = tunnel_id or tok_tid

    if client is not None and (not account_id or not zone_id or not tunnel_id or not team_domain):
        if not zone_id:
            apex = str(manifest["routes"][0]["hostname"]).strip().lower()
            domain = env.get("DOMAIN", apex).strip().lower()
            zones = client.get_paginated("/zones", query={"name": domain})
            if not zones:
                raise CloudflareEdgeError(f"Could not find Cloudflare zone for `{domain}`.")
            zone_id = str(zones[0]["id"])
            account_id = account_id or str((zones[0].get("account") or {}).get("id") or "")
        if not account_id:
            accts = client.get_paginated("/accounts")
            if len(accts) != 1:
                raise CloudflareEdgeError(f"Set {acct_env} in .env.config (found {len(accts)} accounts).")
            account_id = str(accts[0]["id"])
        if not tunnel_id:
            t_name = str(tunnel_cfg["name"])
            tunnels = client.get_paginated(
                f"/accounts/{account_id}/cfd_tunnel",
                query={"name": t_name, "is_deleted": "false"},
            )
            if not tunnels:
                raise CloudflareEdgeError(f"Cloudflare tunnel `{t_name}` not found in account {account_id}.")
            tunnel_id = str(tunnels[0]["id"])
        if not team_domain:
            org = client.get(f"/accounts/{account_id}/access/organizations")
            if isinstance(org, dict) and org.get("auth_domain"):
                team_domain = normalize_team_domain(str(org["auth_domain"]))

    missing = [
        name
        for name, val in (
            (acct_env, account_id),
            (zid_env, zone_id),
            (tid_env, tunnel_id),
            (team_env, team_domain),
        )
        if not val
    ]
    if missing:
        raise CloudflareEdgeError(
            f"Missing Cloudflare identifier(s): {', '.join(missing)}. "
            "Populate them in `.env.config` or run `python scripts/cloudflare-edge.py --discover-ids --write-config`."
        )

    return {
        "account_id": account_id,
        "zone_id": zone_id,
        "tunnel_id": tunnel_id,
        "team_domain": team_domain,
    }


def _select_google_idp(idps: list[dict[str, Any]], desired_type: str, desired_name: str) -> dict[str, Any]:
    matches = [p for p in idps if str(p.get("type") or "").lower() == desired_type.lower()]
    if not matches:
        raise CloudflareEdgeError(
            f"No Cloudflare Access Identity Provider of type `{desired_type}` found. "
            "Configure Google IdP in Zero Trust -> Settings -> Authentication."
        )
    for p in matches:
        if str(p.get("name") or "").strip().lower() == desired_name.strip().lower():
            return p
    return matches[0]


def _normalize_email_include(include_list: Any) -> list[str]:
    emails: list[str] = []
    if not isinstance(include_list, list):
        return emails
    for item in include_list:
        if isinstance(item, dict) and isinstance(item.get("email"), dict):
            val = str(item["email"].get("email") or "").strip().lower()
            if val:
                emails.append(val)
    return sorted(emails)


def _policy_matches(policy: dict[str, Any], desired_name: str, allow_email: str) -> bool:
    if str(policy.get("name") or "").strip() != desired_name:
        return False
    if str(policy.get("decision") or "").lower() != "allow":
        return False
    if _normalize_email_include(policy.get("include")) != [allow_email.lower()]:
        return False
    if policy.get("exclude") or policy.get("require"):
        return False
    return True


def _reusable_policy_payload(policy_name: str, allow_email: str) -> dict[str, Any]:
    return {
        "name": policy_name,
        "decision": "allow",
        "include": [{"email": {"email": allow_email}}],
        "exclude": [],
        "require": [],
    }


def _app_payload(
    route: dict[str, Any],
    access_cfg: dict[str, Any],
    idp_id: str,
    reusable_policy_id: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": str(route["app_name"]).strip(),
        "domain": str(route["hostname"]).strip().lower(),
        "type": "self_hosted",
        "session_duration": str(access_cfg.get("session_duration") or "24h"),
        "auto_redirect_to_identity": bool(access_cfg.get("auto_redirect_to_identity", True)),
        "allowed_idps": [idp_id],
    }
    if reusable_policy_id:
        payload["policies"] = [{"id": reusable_policy_id, "precedence": 1}]
    return payload


def _app_needs_update(
    existing: dict[str, Any],
    desired: dict[str, Any],
    *,
    reusable_policy_id: str | None,
) -> list[str]:
    diffs: list[str] = []
    if str(existing.get("name") or "").strip() != desired["name"]:
        diffs.append("name")
    if str(existing.get("domain") or "").strip().lower() != desired["domain"]:
        diffs.append("domain")
    if str(existing.get("type") or "") != desired["type"]:
        diffs.append("type")
    if str(existing.get("session_duration") or "") != desired["session_duration"]:
        diffs.append("session_duration")
    if bool(existing.get("auto_redirect_to_identity", False)) != bool(desired["auto_redirect_to_identity"]):
        diffs.append("auto_redirect_to_identity")
    existing_idps = sorted(str(x) for x in (existing.get("allowed_idps") or []))
    if existing_idps != sorted(desired["allowed_idps"]):
        diffs.append("allowed_idps")
    if reusable_policy_id:
        pols = existing.get("policies") or []
        attached_ids = [str(p.get("id") or "") for p in pols if isinstance(p, dict)]
        if reusable_policy_id not in attached_ids:
            diffs.append("policies")
    return diffs


def reconcile_edge(
    manifest: dict[str, Any],
    ids: dict[str, str],
    allow_email: str,
    client: CloudflareClient,
    *,
    apply: bool = False,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Plan or apply Tunnel ingress, DNS CNAMEs, and Access apps/policies."""
    account_id = ids["account_id"]
    zone_id = ids["zone_id"]
    tunnel_id = ids["tunnel_id"]
    cname_suffix = str(manifest["tunnel"].get("cname_target_suffix") or "cfargotunnel.com").strip()
    expected_cname_target = f"{tunnel_id}.{cname_suffix}".lower()

    changes: list[str] = []
    warnings: list[str] = []

    # 1. Tunnel ingress configuration
    desired_ingress = build_desired_ingress(manifest)
    live_cfg_res = client.get(f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}/configurations") or {}
    live_cfg = live_cfg_res.get("config") if isinstance(live_cfg_res, dict) else {}
    live_ingress = (live_cfg or {}).get("ingress") if isinstance(live_cfg, dict) else []
    norm_desired = [normalize_ingress_rule(r) for r in desired_ingress]
    norm_live = [normalize_ingress_rule(r) for r in (live_ingress or []) if isinstance(r, dict)]

    if norm_desired != norm_live:
        changes.append(f"tunnel.ingress: update {len(norm_live)} -> {len(norm_desired)} rules")
        log(f"    [diff] Tunnel `{manifest['tunnel']['name']}` ingress: {len(norm_live)} -> {len(norm_desired)} rule(s)")
        if apply:
            client.request(
                "PUT",
                f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}/configurations",
                payload={"config": {"ingress": desired_ingress}},
            )
            log(f"    [ok]   Updated tunnel ingress ({len(desired_ingress)} rules)")
    else:
        log(f"    [ok]   Tunnel `{manifest['tunnel']['name']}` ingress matches ({len(norm_desired)} rules)")

    # 2. Zone DNS CNAMEs
    live_records = client.get_paginated(f"/zones/{zone_id}/dns_records")
    by_name_type: dict[tuple[str, str], dict[str, Any]] = {}
    all_by_name: dict[str, list[dict[str, Any]]] = {}
    for rec in live_records:
        r_name = str(rec.get("name") or "").strip().lower()
        r_type = str(rec.get("type") or "").strip().upper()
        by_name_type[(r_name, r_type)] = rec
        all_by_name.setdefault(r_name, []).append(rec)

    managed_hosts = {str(r["hostname"]).strip().lower() for r in manifest["routes"]}
    for route in manifest["routes"]:
        host = str(route["hostname"]).strip().lower()
        existing_cname = by_name_type.get((host, "CNAME"))
        conflicts = [r for r in all_by_name.get(host, []) if str(r.get("type") or "").upper() != "CNAME"]
        if conflicts and not existing_cname:
            types = ", ".join(sorted({str(c.get("type")) for c in conflicts}))
            raise CloudflareEdgeError(
                f"DNS conflict for `{host}`: non-CNAME record(s) exist ({types}); resolve manually before applying."
            )

        if existing_cname is None:
            changes.append(f"dns.create:{host}")
            log(f"    [diff] DNS create CNAME {host} -> {expected_cname_target} (proxied=true)")
            if apply:
                client.request(
                    "POST",
                    f"/zones/{zone_id}/dns_records",
                    payload={
                        "type": "CNAME",
                        "name": host,
                        "content": expected_cname_target,
                        "ttl": 1,
                        "proxied": True,
                    },
                )
                log(f"    [ok]   Created DNS CNAME {host}")
        else:
            cur_content = str(existing_cname.get("content") or "").strip().lower()
            cur_proxied = bool(existing_cname.get("proxied", False))
            if cur_content != expected_cname_target or not cur_proxied:
                changes.append(f"dns.update:{host}")
                log(
                    f"    [diff] DNS update CNAME {host}: content={cur_content} proxied={cur_proxied} "
                    f"-> content={expected_cname_target} proxied=True"
                )
                if apply:
                    client.request(
                        "PATCH",
                        f"/zones/{zone_id}/dns_records/{existing_cname['id']}",
                        payload={
                            "type": "CNAME",
                            "name": host,
                            "content": expected_cname_target,
                            "ttl": 1,
                            "proxied": True,
                        },
                    )
                    log(f"    [ok]   Updated DNS CNAME {host}")
            else:
                log(f"    [ok]   DNS CNAME {host} -> {expected_cname_target} (proxied)")

    for rec in live_records:
        r_name = str(rec.get("name") or "").strip().lower()
        r_type = str(rec.get("type") or "").strip().upper()
        r_content = str(rec.get("content") or "").strip().lower()
        if r_type == "CNAME" and r_content.endswith(f".{cname_suffix}") and r_name not in managed_hosts:
            warnings.append(f"Unmanaged tunnel CNAME in zone: {r_name} -> {r_content}")

    # 3. Cloudflare Access (Google IdP + Applications + Allow policy)
    access_cfg = manifest["access"]
    idps = client.get_paginated(f"/accounts/{account_id}/access/identity_providers")
    google_idp = _select_google_idp(
        idps,
        str(access_cfg.get("idp_type") or "google"),
        str(access_cfg.get("idp_name") or "Google"),
    )
    idp_id = str(google_idp["id"])
    log(f"    [ok]   Access IdP `{google_idp.get('name')}` ({google_idp.get('type')}, id={idp_id})")

    live_apps = client.get_paginated(f"/accounts/{account_id}/access/apps")
    apps_by_domain: dict[str, dict[str, Any]] = {}
    for app in live_apps:
        dom = str(app.get("domain") or "").strip().lower()
        if dom:
            apps_by_domain[dom] = app
        for extra_dom in app.get("self_hosted_domains") or []:
            ed = str(extra_dom).strip().lower()
            if ed:
                apps_by_domain.setdefault(ed, app)

    # Guard against public routes being gated by Access.
    for route in manifest["routes"]:
        if not route["access"]:
            host = str(route["hostname"]).strip().lower()
            if host in apps_by_domain:
                raise CloudflareEdgeError(
                    f"Public route `{host}` has an Access app (`{apps_by_domain[host].get('id')}`); "
                    "remove it in Zero Trust before applying."
                )

    access_routes = [r for r in manifest["routes"] if r["access"]]
    managed_access_hosts = {str(r["hostname"]).strip().lower() for r in access_routes}

    policy_name = str(access_cfg.get("policy_name") or "Media Station Admin Allow").strip()
    reusable_supported = True
    reusable_policies: list[dict[str, Any]] = []
    if access_routes:
        try:
            reusable_policies = client.get_paginated(f"/accounts/{account_id}/access/policies")
        except CloudflareEdgeError:
            reusable_policies = []
            reusable_supported = False

    named_reusables = [p for p in reusable_policies if str(p.get("name") or "").strip() == policy_name]
    if len(named_reusables) > 1:
        # Prefer the reusable policy referenced by the most managed Access apps (e.g. shared canonical policy).
        counts: dict[str, int] = {}
        for dom, app in apps_by_domain.items():
            if dom in managed_hosts:
                for pol in app.get("policies") or []:
                    if isinstance(pol, dict) and pol.get("id"):
                        pid = str(pol["id"])
                        counts[pid] = counts.get(pid, 0) + 1
        named_reusables.sort(key=lambda p: counts.get(str(p.get("id") or ""), 0), reverse=True)
    matching_reusable = named_reusables[0] if named_reusables else None
    # Use reusable policies when supported unless existing managed apps already rely
    # strictly on app-scoped (non-reusable) policies and no reusable policies exist.
    has_inline_only = any(
        any(isinstance(pol, dict) and not pol.get("reusable", False) for pol in (app.get("policies") or []))
        for dom, app in apps_by_domain.items()
        if dom in managed_hosts
    )
    uses_reusable = bool(access_routes) and reusable_supported and (
        matching_reusable is not None or bool(reusable_policies) or not has_inline_only
    )

    reusable_policy_id: str | None = None
    if uses_reusable:
        pol_payload = _reusable_policy_payload(policy_name, allow_email)
        if matching_reusable is None:
            changes.append("access.policy.create")
            log(f"    [diff] Access reusable policy `{policy_name}` missing (allow {_mask_email(allow_email)})")
            if apply:
                created_pol = client.request(
                    "POST",
                    f"/accounts/{account_id}/access/policies",
                    payload=pol_payload,
                ).get("result") or {}
                reusable_policy_id = str(created_pol["id"])
                log(f"    [ok]   Created reusable Access policy `{policy_name}`")
        else:
            reusable_policy_id = str(matching_reusable["id"])
            if not _policy_matches(matching_reusable, policy_name, allow_email):
                changes.append("access.policy.update")
                log(f"    [diff] Access reusable policy `{policy_name}` differs (updating allow {_mask_email(allow_email)})")
                if apply:
                    client.request(
                        "PUT",
                        f"/accounts/{account_id}/access/policies/{reusable_policy_id}",
                        payload=pol_payload,
                    )
                    log(f"    [ok]   Updated reusable Access policy `{policy_name}`")
            else:
                log(f"    [ok]   Access reusable policy `{policy_name}` matches ({_mask_email(allow_email)})")

    for route in access_routes:
        host = str(route["hostname"]).strip().lower()
        existing_app = apps_by_domain.get(host)
        desired_app = _app_payload(route, access_cfg, idp_id, reusable_policy_id=reusable_policy_id)

        if existing_app is None:
            changes.append(f"access.app.create:{host}")
            log(f"    [diff] Access app create `{desired_app['name']}` ({host})")
            if apply:
                created_app = client.request(
                    "POST",
                    f"/accounts/{account_id}/access/apps",
                    payload=desired_app,
                ).get("result") or {}
                app_id = str(created_app["id"])
                if not uses_reusable:
                    client.request(
                        "POST",
                        f"/accounts/{account_id}/access/apps/{app_id}/policies",
                        payload={**_reusable_policy_payload(policy_name, allow_email), "precedence": 1},
                    )
                log(f"    [ok]   Created Access app `{desired_app['name']}` ({host})")
        else:
            app_id = str(existing_app["id"])
            app_diffs = _app_needs_update(existing_app, desired_app, reusable_policy_id=reusable_policy_id)
            if app_diffs:
                changes.append(f"access.app.update:{host}")
                log(f"    [diff] Access app `{host}` differs on: {', '.join(app_diffs)}")
                if apply:
                    client.request(
                        "PUT",
                        f"/accounts/{account_id}/access/apps/{app_id}",
                        payload=desired_app,
                    )
                    log(f"    [ok]   Updated Access app `{host}`")
            else:
                log(f"    [ok]   Access app `{host}` matches")

            if not uses_reusable:
                app_policies = client.get_paginated(f"/accounts/{account_id}/access/apps/{app_id}/policies")
                allow_pol = next(
                    (p for p in app_policies if str(p.get("decision") or "").lower() == "allow"),
                    None,
                )
                pol_body = {**_reusable_policy_payload(policy_name, allow_email), "precedence": 1}
                if allow_pol is None:
                    changes.append(f"access.app_policy.create:{host}")
                    log(f"    [diff] Access app `{host}` missing Allow policy ({_mask_email(allow_email)})")
                    if apply:
                        client.request(
                            "POST",
                            f"/accounts/{account_id}/access/apps/{app_id}/policies",
                            payload=pol_body,
                        )
                        log(f"    [ok]   Created Allow policy on `{host}`")
                elif not _policy_matches(allow_pol, policy_name, allow_email):
                    changes.append(f"access.app_policy.update:{host}")
                    log(f"    [diff] Access app `{host}` Allow policy differs ({_mask_email(allow_email)})")
                    if apply:
                        client.request(
                            "PUT",
                            f"/accounts/{account_id}/access/apps/{app_id}/policies/{allow_pol['id']}",
                            payload=pol_body,
                        )
                        log(f"    [ok]   Updated Allow policy on `{host}`")

    for dom, app in apps_by_domain.items():
        if dom not in managed_access_hosts:
            warnings.append(f"Unmanaged Access app in account: `{app.get('name')}` ({dom})")

    for warn in warnings:
        log(f"    [warn] {warn}")

    return {"changes": changes, "warnings": warnings}


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _http_probe_raw(url: str, timeout_s: float = 15.0) -> tuple[int, dict[str, str]]:
    opener = urllib.request.build_opener(_NoRedirectHandler())
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": "orbital-media-station-edge-verify/1.0"})
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return int(resp.status), hdrs
    except urllib.error.HTTPError as exc:
        hdrs = {k.lower(): v for k, v in exc.headers.items()}
        return int(exc.code), hdrs
    except urllib.error.URLError as exc:
        raise CloudflareEdgeError(f"Probe failed for {url}: {exc.reason}") from exc


def verify_public_baseline(
    manifest: dict[str, Any],
    team_domain: str,
    *,
    probe_fn: Callable[[str], tuple[int, dict[str, str]]] = _http_probe_raw,
    log: Callable[[str], None] = print,
) -> list[str]:
    """Verify live HTTP baseline for every route in `cloudflare-edge.yml`."""
    failures: list[str] = []
    team_prefix = f"https://{normalize_team_domain(team_domain)}/cdn-cgi/access/login/"

    for route in manifest["routes"]:
        host = str(route["hostname"]).strip().lower()
        url = f"https://{host}/"
        try:
            code, hdrs = probe_fn(url)
        except CloudflareEdgeError as exc:
            failures.append(str(exc))
            continue

        loc = hdrs.get("location", "")
        if route["access"]:
            if code != 302 or not loc.startswith(team_prefix):
                failures.append(
                    f"{host}: expected 302 -> {team_prefix}..., got {code} (location={loc or '-'})"
                )
            else:
                log(f"    [ok]   {host} -> 302 Access")
                if host.startswith("admin."):
                    pass
        elif host.startswith("www."):
            apex = host.removeprefix("www.")
            if code != 301 or not loc.startswith(f"https://{apex}/"):
                failures.append(f"{host}: expected 301 -> https://{apex}/, got {code} (location={loc})")
            else:
                log(f"    [ok]   {host} -> 301 {loc}")
        elif host.startswith("overseerr."):
            if code != 307 or "/login" not in loc:
                failures.append(f"{host}: expected 307 -> /login, got {code} (location={loc})")
            else:
                log(f"    [ok]   {host} -> 307 {loc}")
        else:
            if code != 200:
                failures.append(f"{host}: expected 200, got {code}")
            else:
                log(f"    [ok]   {host} -> 200")
            # Ensure admin page is strictly blocked on the apex public vhost.
            try:
                admin_leak_code, _ = probe_fn(f"https://{host}/admin.html")
                if admin_leak_code != 404:
                    failures.append(f"{host}/admin.html: expected 404, got {admin_leak_code}")
                else:
                    log(f"    [ok]   {host}/admin.html -> 404")
            except CloudflareEdgeError as exc:
                failures.append(str(exc))

    return failures


def export_edge(
    manifest: dict[str, Any],
    ids: dict[str, str],
    client: CloudflareClient,
) -> str:
    """Export live Cloudflare Tunnel ingress, DNS, and Access apps as cloudflare-edge.yml (zero secrets)."""
    account_id = ids["account_id"]
    tunnel_id = ids["tunnel_id"]
    tunnel_cfg = manifest["tunnel"]
    access_cfg = manifest["access"]

    cfg_resp = client.get(f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}/configurations")
    live_ingress = list((cfg_resp.get("config") or {}).get("ingress") or [])
    live_apps = client.get_paginated(f"/accounts/{account_id}/access/apps")
    apps_by_domain: dict[str, dict[str, Any]] = {}
    for app in live_apps:
        dom = str(app.get("domain") or "").strip().lower()
        if dom:
            apps_by_domain[dom] = app
        for extra_dom in app.get("self_hosted_domains") or []:
            ed = str(extra_dom).strip().lower()
            if ed:
                apps_by_domain.setdefault(ed, app)

    lines: list[str] = [
        "---",
        "# Exported from live Cloudflare Tunnel & Access API (IDs/emails referenced via env vars).",
        "",
        "tunnel:",
        f"  name: {tunnel_cfg.get('name') or 'media-station'}",
        f"  account_id_env: {tunnel_cfg.get('account_id_env') or 'CLOUDFLARE_ACCOUNT_ID'}",
        f"  tunnel_id_env: {tunnel_cfg.get('tunnel_id_env') or 'CLOUDFLARE_TUNNEL_ID'}",
        f"  zone_id_env: {tunnel_cfg.get('zone_id_env') or 'CLOUDFLARE_ZONE_ID'}",
        f"  cname_target_suffix: {tunnel_cfg.get('cname_target_suffix') or 'cfargotunnel.com'}",
        f"  catch_all_service: {tunnel_cfg.get('catch_all_service') or 'http_status:404'}",
        "",
        "access:",
        f"  team_domain_env: {access_cfg.get('team_domain_env') or 'CLOUDFLARE_ACCESS_TEAM_DOMAIN'}",
        f"  idp_name: {access_cfg.get('idp_name') or 'Google'}",
        f"  idp_type: {access_cfg.get('idp_type') or 'google'}",
        f"  session_duration: {access_cfg.get('session_duration') or '24h'}",
        f"  auto_redirect_to_identity: {'true' if bool(access_cfg.get('auto_redirect_to_identity', True)) else 'false'}",
        f"  allow_email_env: {access_cfg.get('allow_email_env') or 'CLOUDFLARE_ACCESS_ALLOW_EMAIL'}",
        f"  policy_name: {access_cfg.get('policy_name') or 'Media Station admins (Google)'}",
        "",
        "routes:",
    ]

    for rule in live_ingress:
        host = str(rule.get("hostname") or "").strip().lower()
        if not host:
            continue
        service = str(rule.get("service") or "").strip()
        orig_req = rule.get("originRequest") or {}
        http_host = str(orig_req.get("httpHostHeader") or "").strip()
        app = apps_by_domain.get(host)
        is_access = app is not None

        lines.append(f"  - hostname: {host}")
        lines.append(f"    service: {service}")
        if http_host:
            lines.append(f"    http_host_header: {http_host}")
        lines.append(f"    access: {'true' if is_access else 'false'}")
        if app is not None and app.get("name"):
            lines.append(f"    app_name: {app['name']}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cloudflare-edge.py",
        description="Idempotent Cloudflare Tunnel, DNS, and Access reconciler.",
    )
    parser.add_argument("--manifest", default="cloudflare-edge.yml", help="Path to edge manifest YAML.")
    parser.add_argument("--reference", default="site/tunnel/config.yml", help="Reference cloudflared config.yml.")
    parser.add_argument("--env-file", help="Path to .env.secrets override.")
    parser.add_argument("--config-file", help="Path to .env.config override.")

    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plan", "--dry-run", action="store_true", dest="plan", help="Preview changes without mutating (default).")
    mode.add_argument("--apply", action="store_true", help="Apply planned changes to Cloudflare.")
    mode.add_argument("--verify", action="store_true", help="Verify public HTTP edge baseline only.")
    mode.add_argument("--discover-ids", action="store_true", help="Print non-secret Cloudflare IDs resolved from API/token.")
    mode.add_argument("--export", action="store_true", help="Export live Cloudflare Tunnel & Access state as cloudflare-edge.yml (zero secrets).")

    parser.add_argument("--check", action="store_true", help="With --plan, exit 2 if drift is detected.")
    parser.add_argument("--strict", action="store_true", help="With --plan --check, treat unmanaged DNS/Access entries as drift (exit 2).")
    parser.add_argument("--write-config", action="store_true", help="With --discover-ids, write resolved IDs into .env.config.")
    return parser


def main(argv: Sequence[str] | None = None, repo_root: Path | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = repo_root or Path(__file__).resolve().parent.parent
    manifest_path = Path(args.manifest)
    if not manifest_path.is_absolute():
        manifest_path = root / manifest_path
    ref_path = Path(args.reference)
    if not ref_path.is_absolute():
        ref_path = root / ref_path

    env_file = Path(args.env_file) if args.env_file else None
    config_file = Path(args.config_file) if args.config_file else None

    try:
        if not manifest_path.is_file():
            raise CloudflareEdgeError(f"Missing manifest: {manifest_path}")
        env = _resolve_env(root, env_file, config_file)
        raw_manifest = validate_manifest(
            expand_env_vars(parse_yaml(manifest_path.read_text(encoding="utf-8")), env)
        )

        if not args.export and not args.discover_ids and not is_service_enabled(env, "cloudflared"):
            print("==> [skip] cloudflare-edge: CLOUDFLARED_ENABLED=false (LAN-only mode)")
            return EXIT_OK

        if not args.export:
            ref_issues = check_reference_tunnel_config(raw_manifest, ref_path, env=env)
            if ref_issues:
                for issue in ref_issues:
                    print(f"ERROR: {issue}", file=sys.stderr)
                return EXIT_ERROR

        manifest = filter_manifest_for_env(raw_manifest, env)

        if args.verify:
            team_key = manifest["access"]["team_domain_env"]
            team_domain = env.get(team_key, "")
            if _is_placeholder(team_domain):
                raise CloudflareEdgeError(f"Missing {team_key} in .env.config for --verify.")
            print(f"==> Verifying public Cloudflare edge baseline ({len(manifest['routes'])} hostnames)")
            failures = verify_public_baseline(manifest, team_domain)
            if failures:
                for fail in failures:
                    print(f"FAIL: {fail}", file=sys.stderr)
                return EXIT_ERROR
            print("==> Public edge baseline OK")
            return EXIT_OK

        api_token = env.get("CLOUDFLARE_API_TOKEN", "").strip()
        if _is_placeholder(api_token):
            raise CloudflareEdgeError(
                "CLOUDFLARE_API_TOKEN is missing or placeholder in `.env.secrets`. "
                "Set it with `scripts\\set-cloudflare-api-token.cmd`."
            )
        client = CloudflareClient(api_token)
        ids = resolve_ids(manifest, env, client=client)

        if args.export:
            sys.stdout.write(export_edge(manifest, ids, client))
            return EXIT_OK

        if args.discover_ids:
            tunnel_cfg = manifest["tunnel"]
            access_cfg = manifest["access"]
            discovered = {
                tunnel_cfg["account_id_env"]: ids["account_id"],
                tunnel_cfg["zone_id_env"]: ids["zone_id"],
                tunnel_cfg["tunnel_id_env"]: ids["tunnel_id"],
                access_cfg["team_domain_env"]: ids["team_domain"],
            }
            for k, v in discovered.items():
                print(f"{k}={v}")
            if args.write_config:
                cfg_target = config_file or (root / ".env.config")
                changed = _update_env_keys(cfg_target, discovered)
                print(f"Updated {cfg_target.name}: {', '.join(changed) if changed else 'none'}")
            return EXIT_OK

        allow_key = manifest["access"]["allow_email_env"]
        allow_email = env.get(allow_key, "").strip()
        if _is_placeholder(allow_email):
            raise CloudflareEdgeError(
                f"{allow_key} is missing or placeholder in `.env.secrets`. "
                "Set it with `scripts\\set-cloudflare-api-token.cmd`."
            )

        is_apply = bool(args.apply)
        print(f"==> Cloudflare Edge {'apply' if is_apply else 'plan'} ({len(manifest['routes'])} routes)")
        result = reconcile_edge(manifest, ids, allow_email, client, apply=is_apply)
        changes = result["changes"]
        warnings = result["warnings"]

        if is_apply and changes:
            print("==> Re-checking Cloudflare Edge convergence")
            after = reconcile_edge(manifest, ids, allow_email, client, apply=False)
            if after["changes"]:
                raise CloudflareEdgeError(
                    f"Post-apply drift remains: {', '.join(after['changes'])}"
                )
            print("==> Cloudflare Edge applied and verified converged")
        elif is_apply:
            print("==> Cloudflare Edge already converged (no changes)")
        elif changes or (args.strict and warnings):
            if changes:
                print(f"==> Plan found {len(changes)} change(s)")
            if args.strict and warnings:
                print(f"==> Strict mode: {len(warnings)} unmanaged resource warning(s) treated as drift")
            if args.check:
                return EXIT_DRIFT
        else:
            print("==> Cloudflare Edge matches manifest (0 changes)")
        return EXIT_OK
    except CloudflareEdgeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
