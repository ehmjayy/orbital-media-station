#!/bin/sh
set -e

TEMPLATE_PATH="/config/buildarr.yml.tpl"
OUTPUT_PATH="/config/buildarr.yml"

if [ ! -f "$TEMPLATE_PATH" ]; then
  echo "Template file not found at $TEMPLATE_PATH" >&2
  exit 1
fi

if command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN=python3
else
  PYTHON_BIN=python
fi

if ! "$PYTHON_BIN" -c "import buildarr, buildarr_prowlarr, buildarr_radarr, buildarr_sonarr" >/dev/null 2>&1; then
  echo "Installing pinned Buildarr packages..." >&2
  "$PYTHON_BIN" -m pip install --no-cache-dir \
    buildarr==0.7.1 \
    buildarr-prowlarr==0.5.3 \
    buildarr-radarr==0.2.6 \
    buildarr-sonarr==0.6.4 \
    pydantic==1.10.27 \
    aenum==3.1.15
fi

if [ -n "${BUILDARR_EXPORT:-}" ]; then
  echo "# Exporting Buildarr config (${BUILDARR_EXPORT}) with secret placeholders..." >&2
  exec "$PYTHON_BIN" - "${BUILDARR_EXPORT}" << 'EOF'
import os
import re
import subprocess
import sys

def _env_bool(name: str, default: bool = True) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.split("#", 1)[0].strip().strip('"').strip("'").lower() in ("1", "true", "yes", "on")

APP_SPECS = {
    "prowlarr": ("http://prowlarr:9696", "PROWLARR_API_KEY", _env_bool("PROWLARR_ENABLED", True)),
    "radarr": ("http://radarr:7878", "RADARR_API_KEY", _env_bool("RADARR_ENABLED", True)),
    "sonarr": ("http://sonarr:8989", "SONARR_API_KEY", _env_bool("SONARR_ENABLED", True)),
}

SECRET_ENV_VARS = (
    "PROWLARR_API_KEY",
    "PROWLARR_AUTH_PASSWORD",
    "RADARR_API_KEY",
    "RADARR_AUTH_PASSWORD",
    "SONARR_API_KEY",
    "SONARR_AUTH_PASSWORD",
    "QBITTORRENT_PASSWORD",
    "PLEX_LOCAL_TOKEN",
    "PLEX_ADMIN_TOKEN",
)

AUTH_USER_ENV_VARS = {
    "prowlarr": "PROWLARR_AUTH_USERNAME",
    "radarr": "RADARR_AUTH_USERNAME",
    "sonarr": "SONARR_AUTH_USERNAME",
}


def _scrub_yaml(text: str, app_name: str) -> str:
    # Replace high-entropy secret values first (longest first to avoid partial matches).
    pairs = []
    for var in SECRET_ENV_VARS:
        val = os.environ.get(var, "").strip()
        if len(val) >= 4 and not val.startswith("your_"):
            pairs.append((val, f"${{{var}}}"))
    pairs.sort(key=lambda item: len(item[0]), reverse=True)
    for secret_val, placeholder in pairs:
        text = text.replace(secret_val, placeholder)

    # Replace auth usernames only in `username:` lines so common values like `admin`
    # do not clobber unrelated words elsewhere in the YAML.
    auth_var = AUTH_USER_ENV_VARS.get(app_name)
    auth_user = os.environ.get(auth_var, "").strip() if auth_var else ""
    if auth_user and not auth_user.startswith("your_"):
        text = re.sub(
            r"(^\s*username\s*:\s*)(['\"]?)" + re.escape(auth_user) + r"(['\"]?\s*$)",
            lambda m: f"{m.group(1)}\"${{{auth_var}}}\"",
            text,
            flags=re.MULTILINE,
        )
    qbt_user = os.environ.get("QBITTORRENT_USERNAME", "").strip()
    if qbt_user and not qbt_user.startswith("your_"):
        # Only rewrite username inside download_clients blocks when it matches QBITTORRENT_USERNAME.
        lines = text.splitlines()
        in_dl = False
        for i, ln in enumerate(lines):
            if re.match(r"^\s*download_clients\s*:", ln):
                in_dl = True
            elif in_dl and re.match(r"^\s{4}[A-Za-z0-9_]+\s*:", ln):
                in_dl = False
            if in_dl:
                lines[i] = re.sub(
                    r"^(\s*username\s*:\s*)(['\"]?)" + re.escape(qbt_user) + r"(['\"]?\s*$)",
                    lambda m: f"{m.group(1)}\"${{QBITTORRENT_USERNAME}}\"",
                    ln,
                )
        text = "\n".join(lines) + ("\n" if text.endswith("\n") else "")
    return text


target = (sys.argv[1] or "all").strip().lower()
if target == "all":
    apps = [name for name, (_, _, enabled) in APP_SPECS.items() if enabled]
else:
    apps = [target]
for app in apps:
    if app not in APP_SPECS:
        print(f"ERROR: unknown Buildarr app '{app}' (expected all, prowlarr, radarr, sonarr)", file=sys.stderr)
        sys.exit(1)

if not apps:
    print("# [skip] Buildarr export: prowlarr, radarr, and sonarr are all disabled", file=sys.stderr)
    sys.exit(0)

print("---")
for app in apps:
    url, key_var, _ = APP_SPECS[app]
    api_key = os.environ.get(key_var, "").strip()
    if not api_key or api_key.startswith("your_"):
        print(f"ERROR: {key_var} missing in container environment", file=sys.stderr)
        sys.exit(1)
    proc = subprocess.run(
        ["buildarr", app, "dump-config", "-k", api_key, url],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        err = _scrub_yaml(proc.stderr or proc.stdout or "", app).strip()
        print(f"ERROR: buildarr {app} dump-config failed (exit {proc.returncode}): {err}", file=sys.stderr)
        sys.exit(1)
    cleaned = _scrub_yaml(proc.stdout or "", app).lstrip()
    if cleaned.startswith("---"):
        cleaned = cleaned[3:].lstrip("\r\n")
    print(f"# --- {app} ({url}) ---")
    print(cleaned.rstrip())
EOF
fi

echo "Rendering Buildarr config from template..."

SKIP_BUILDARR=0
"$PYTHON_BIN" - << 'EOF' || SKIP_BUILDARR=$?
import os
import re
import sys
from pathlib import Path
import yaml

def _env_bool(name: str, default: bool = True) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.split("#", 1)[0].strip().strip('"').strip("'").lower() in ("1", "true", "yes", "on")

prowlarr_on = _env_bool("PROWLARR_ENABLED", True)
radarr_on = _env_bool("RADARR_ENABLED", True)
sonarr_on = _env_bool("SONARR_ENABLED", True)
qbit_on = _env_bool("QBITTORRENT_ENABLED", True)
vpn_on = _env_bool("VPN_ENABLED", True)
flaresolverr_on = _env_bool("FLARESOLVERR_ENABLED", False)

if not (prowlarr_on or radarr_on or sonarr_on):
    print("==> [skip] Buildarr: prowlarr, radarr, and sonarr are all disabled")
    sys.exit(42)

template_path = Path("/config/buildarr.yml.tpl")
output_path = Path("/config/buildarr.yml")
data = yaml.safe_load(template_path.read_text(encoding="utf-8")) or {}

if not prowlarr_on:
    data.pop("prowlarr", None)
elif isinstance(data.get("prowlarr"), dict):
    indexers_cfg = ((data["prowlarr"].get("settings") or {}).get("indexers") or {})
    if isinstance(indexers_cfg, dict):
        proxies_block = indexers_cfg.get("proxies")
        if isinstance(proxies_block, dict) and isinstance(proxies_block.get("definitions"), dict):
            if not vpn_on:
                proxies_block["definitions"].pop("Gluetun VPN", None)
            if not flaresolverr_on:
                proxies_block["definitions"].pop("FlareSolverr", None)
            if not proxies_block["definitions"]:
                indexers_cfg.pop("proxies", None)
        if not flaresolverr_on:
            idx_block = indexers_cfg.get("indexers")
            if isinstance(idx_block, dict) and isinstance(idx_block.get("definitions"), dict):
                for name in list(idx_block["definitions"].keys()):
                    entry = idx_block["definitions"].get(name) or {}
                    tags = entry.get("tags") or []
                    if isinstance(tags, list) and "flaresolverr" in tags:
                        idx_block["definitions"].pop(name, None)
    if not flaresolverr_on:
        tags_cfg = (data["prowlarr"].get("settings") or {}).get("tags")
        if isinstance(tags_cfg, dict) and isinstance(tags_cfg.get("definitions"), list):
            tags_cfg["definitions"] = [t for t in tags_cfg["definitions"] if t != "flaresolverr"]
            if not tags_cfg["definitions"]:
                data["prowlarr"]["settings"].pop("tags", None)
    apps = ((data["prowlarr"].get("settings") or {}).get("apps") or {})
    app_block = apps.get("applications")
    if isinstance(app_block, dict) and isinstance(app_block.get("definitions"), dict):
        if not radarr_on:
            app_block["definitions"].pop("Radarr", None)
        if not sonarr_on:
            app_block["definitions"].pop("Sonarr", None)
        if not app_block["definitions"]:
            apps.pop("applications", None)

for svc, enabled in (("radarr", radarr_on), ("sonarr", sonarr_on)):
    if not enabled:
        data.pop(svc, None)
    elif not qbit_on and isinstance(data.get(svc), dict):
        settings = data[svc].get("settings")
        if isinstance(settings, dict):
            settings.pop("download_clients", None)

VAR_RE = re.compile(r"\$\{([A-Za-z0-9_]+)\}")

def _expand(node):
    if isinstance(node, str):
        return VAR_RE.sub(lambda m: os.environ.get(m.group(1), ""), node)
    if isinstance(node, list):
        return [_expand(item) for item in node]
    if isinstance(node, dict):
        return {k: _expand(v) for k, v in node.items()}
    return node

rendered_obj = _expand(data)
output_path.write_text(yaml.safe_dump(rendered_obj, sort_keys=False), encoding="utf-8")
EOF

if [ "$SKIP_BUILDARR" -eq 42 ]; then
  exit 0
elif [ "$SKIP_BUILDARR" -ne 0 ]; then
  exit "$SKIP_BUILDARR"
fi

echo "Rendered Buildarr config to $OUTPUT_PATH"
if [ "${BUILDARR_DRY_RUN:-0}" = "1" ]; then
  echo "Running buildarr in DRY-RUN diff mode (no remote mutations)..."
else
  echo "Running buildarr run against rendered config..."
fi

cd /config
DRIFT_EXIT=0
"$PYTHON_BIN" - "$@" << 'EOF' || DRIFT_EXIT=$?
import json
import os
import sys
import urllib.parse
from pydantic import SecretStr

DRY_RUN = os.environ.get("BUILDARR_DRY_RUN", "0") == "1"
DRIFT_LOG = []
SENSITIVE_KEYS = {"apikey", "api_key", "password", "passwordconfirmation", "authtoken", "token", "secret"}


def _redact_obj(val):
    if isinstance(val, SecretStr):
        return "***"
    if isinstance(val, dict):
        out = {}
        for k, v in val.items():
            if str(k).lower() in SENSITIVE_KEYS:
                out[k] = "***" if v else ""
            elif k == "fields" and isinstance(v, list):
                out[k] = _redact_obj(v)
            else:
                out[k] = _redact_obj(v)
        if "name" in out and str(out["name"]).lower() in SENSITIVE_KEYS and "value" in out:
            out["value"] = "***" if out["value"] else ""
        return out
    if isinstance(val, list):
        return [_redact_obj(item) for item in val]
    return val


def _is_masked_secret(val) -> bool:
    return isinstance(val, str) and len(val) >= 4 and set(val) == {"*"}


def _put_diff_fields(live, body, path: str = ""):
    """Compare a PUT payload against live GET state, ignoring masked/hashed secret placeholders."""
    if not isinstance(live, dict) or not isinstance(body, dict):
        return ["payload"]
    is_host_cfg = "/config/host" in path
    diffs = []
    for k, v in body.items():
        lk = str(k).lower()
        if is_host_cfg and lk == "passwordconfirmation":
            continue
        if lk in SENSITIVE_KEYS:
            lv = live.get(k)
            if not lv and v:
                diffs.append(f"{k}: <unset> -> ***")
            elif is_host_cfg and lk == "password" and lv:
                # Servarr GET /config/host returns a salted password hash; live `/login` probe verifies parity.
                continue
            elif lv and not _is_masked_secret(lv) and lv != v:
                diffs.append(f"{k}: <differs>")
            continue
        if k == "fields" and isinstance(v, list) and isinstance(live.get("fields"), list):
            live_fields = {
                f.get("name"): f.get("value")
                for f in live["fields"]
                if isinstance(f, dict) and "name" in f
            }
            for f in v:
                if not isinstance(f, dict) or "name" not in f:
                    continue
                fname = f["name"]
                fval = f.get("value")
                lval = live_fields.get(fname)
                if str(fname).lower() in SENSITIVE_KEYS:
                    if not lval and fval:
                        diffs.append(f"fields.{fname}: <unset> -> ***")
                    elif lval and not _is_masked_secret(lval) and lval != fval:
                        diffs.append(f"fields.{fname}: <differs>")
                elif lval != fval:
                    diffs.append(f"fields.{fname}: {lval!r} -> {fval!r}")
            continue
        if live.get(k) != v:
            diffs.append(f"{k}: {live.get(k)!r} -> {v!r}")
    return diffs


def _summarize_body(body):
    if not isinstance(body, dict):
        return str(type(body).__name__)
    redacted = _redact_obj(body)
    interesting = {
        k: redacted[k]
        for k in ("name", "implementation", "path", "enable", "enabled", "authenticationMethod", "minimumFreeSpace", "recycleBin", "recycleBinCleanupDays")
        if k in redacted
    }
    if not interesting:
        interesting = {k: redacted[k] for k in list(redacted.keys())[:6]}
    return json.dumps(interesting, ensure_ascii=False)


class _FakeRawResp:
    def __init__(self, payload: bytes, status: int = 200):
        self.status = status
        self.reason = "OK"
        self.data = payload

    def getheaders(self):
        return {"Content-Type": "application/json"}

    def getheader(self, name, default=None):
        if name.lower() == "content-type":
            return "application/json"
        return default


# Work around upstream buildarr-radarr 0.2.6 / buildarr-sonarr 0.6.4 compatibility bugs with
# Pydantic SecretStr serialization and Radarr v5 / Sonarr v4 `minUpgradeFormatScore >= 1`.
for mod_name in ("radarr.api_client", "prowlarr.api_client", "sonarr.api_client"):
    try:
        mod = __import__(mod_name, fromlist=["ApiClient"])
        api_cls = getattr(mod, "ApiClient", None)
        if api_cls is not None and hasattr(api_cls, "sanitize_for_serialization"):
            orig_sanitize = api_cls.sanitize_for_serialization

            def _make_patched(orig):
                def _sanitize(self, obj):
                    if isinstance(obj, SecretStr):
                        return obj.get_secret_value()
                    res = orig(self, obj)
                    obj_type = type(obj).__name__
                    if obj_type == "QualityProfileResource" and isinstance(res, dict):
                        if not res.get("minUpgradeFormatScore"):
                            res["minUpgradeFormatScore"] = 1
                    elif obj_type == "HostConfigResource" and isinstance(res, dict):
                        if "password" in res and not res.get("passwordConfirmation"):
                            res["passwordConfirmation"] = res["password"]
                        if not res.get("logSizeLimit"):
                            res["logSizeLimit"] = 1
                        if res.get("allowedHosts") is None:
                            res["allowedHosts"] = ""
                        if "radarr" in type(obj).__module__:
                            for k in (
                                "oidcAuthority",
                                "oidcClientId",
                                "oidcClientSecret",
                                "oidcUserIdentifier",
                                "oidcScopes",
                                "trustedNetworks",
                                "consoleLogLevel",
                            ):
                                res.setdefault(k, "")
                            res.setdefault("trustCgnatIpAddresses", False)
                            for k, v in list(res.items()):
                                if v is None:
                                    res[k] = ""
                    elif obj_type == "ApplicationResource" and isinstance(res, dict):
                        # Prowlarr v2 schema includes a duplicate `{name: "Other", value: 0}` after `{name: "Other", value: 8000}`,
                        # causing buildarr-prowlarr 0.5.3 to encode "Other" as 0 instead of 8000.
                        for f in res.get("fields") or []:
                            if isinstance(f, dict) and f.get("name") in ("syncCategories", "animeSyncCategories") and isinstance(f.get("value"), list):
                                f["value"] = [8000 if c == 0 else c for c in f["value"]]
                    return res
                return _sanitize

            api_cls.sanitize_for_serialization = _make_patched(orig_sanitize)
        if api_cls is not None and hasattr(api_cls, "request"):
            orig_request = api_cls.request
            rest_mod_name = mod_name.split(".")[0] + ".rest"
            try:
                rest_cls = __import__(rest_mod_name, fromlist=["RESTResponse"]).RESTResponse
            except ImportError:
                rest_cls = None

            def _make_req_patched(orig, svc_mod, rest_response_cls):
                def _request(self, method, url, query_params=None, headers=None, post_params=None, body=None, _preload_content=True, _request_timeout=None):
                    m_upper = str(method).upper()
                    live_state = None
                    if m_upper == "PUT" and isinstance(url, str) and isinstance(body, dict):
                        if svc_mod == "radarr.api_client" and "/api/v3/config/host" in url:
                            get_resp = orig(self, "GET", url, headers=headers, _preload_content=True, _request_timeout=_request_timeout)
                            live_state = json.loads(get_resp.data)
                            if isinstance(live_state, dict):
                                merged = dict(live_state)
                                merged.update({k: v for k, v in body.items() if v is not None})
                                body = merged
                        elif DRY_RUN:
                            try:
                                get_resp = orig(self, "GET", url, headers=headers, _preload_content=True, _request_timeout=_request_timeout)
                                live_state = json.loads(get_resp.data)
                            except Exception:
                                live_state = None

                    if DRY_RUN and m_upper in ("POST", "PUT", "PATCH", "DELETE"):
                        path = urllib.parse.urlparse(str(url)).path
                        svc = svc_mod.split(".")[0]
                        if m_upper == "PUT" and isinstance(live_state, dict) and isinstance(body, dict):
                            diffs = _put_diff_fields(live_state, body, path=path)
                            if diffs:
                                entry = f"{svc} PUT {path}: {', '.join(diffs)}"
                                DRIFT_LOG.append(entry)
                                print(f"    [diff] {entry}")
                        else:
                            entry = f"{svc} {m_upper} {path}: {_summarize_body(body)}"
                            DRIFT_LOG.append(entry)
                            print(f"    [diff] {entry}")
                        synth = dict(body) if isinstance(body, dict) else {}
                        if m_upper == "POST" and "id" not in synth:
                            synth["id"] = 999999
                        raw = _FakeRawResp(json.dumps(synth).encode("utf-8"), status=201 if m_upper == "POST" else 200)
                        return rest_response_cls(raw) if rest_response_cls is not None else raw

                    return orig(self, method, url, query_params=query_params, headers=headers, post_params=post_params, body=body, _preload_content=_preload_content, _request_timeout=_request_timeout)
                return _request

            api_cls.request = _make_req_patched(orig_request, mod_name, rest_cls)
    except ImportError:
        pass

try:
    import buildarr_sonarr.api as sonarr_api

    def _unwrap_secrets(val):
        if isinstance(val, SecretStr):
            return val.get_secret_value()
        if isinstance(val, dict):
            return {k: _unwrap_secrets(v) for k, v in val.items()}
        if isinstance(val, list):
            return [_unwrap_secrets(v) for v in val]
        if isinstance(val, tuple):
            return tuple(_unwrap_secrets(v) for v in val)
        return val

    orig_sonarr_get = getattr(sonarr_api, "api_get", None)
    for fn_name in ("api_post", "api_put", "api_delete"):
        orig_fn = getattr(sonarr_api, fn_name, None)
        if orig_fn is not None:
            def _make_sonarr_patched(orig, op_name):
                def _wrapped(secrets, url, data=None, **kwargs):
                    data = _unwrap_secrets(data)
                    if isinstance(url, str) and "/qualityprofile" in url and isinstance(data, dict):
                        data = {
                            "minFormatScore": 0,
                            "cutoffFormatScore": 0,
                            "minUpgradeFormatScore": 1,
                            "formatItems": [],
                            **data,
                        }
                    elif isinstance(url, str) and "/config/host" in url and isinstance(data, dict):
                        if "password" in data and not data.get("passwordConfirmation"):
                            data["passwordConfirmation"] = data["password"]
                    if DRY_RUN:
                        method_label = op_name.replace("api_", "").upper()
                        path = urllib.parse.urlparse(str(url)).path
                        if op_name == "api_put" and orig_sonarr_get is not None and isinstance(data, dict):
                            try:
                                live_state = orig_sonarr_get(secrets, url)
                            except Exception:
                                live_state = None
                            if isinstance(live_state, dict):
                                diffs = _put_diff_fields(live_state, data, path=path)
                                if diffs:
                                    entry = f"sonarr PUT {path}: {', '.join(diffs)}"
                                    DRIFT_LOG.append(entry)
                                    print(f"    [diff] {entry}")
                            else:
                                entry = f"sonarr PUT {path}: {_summarize_body(data)}"
                                DRIFT_LOG.append(entry)
                                print(f"    [diff] {entry}")
                        else:
                            entry = f"sonarr {method_label} {path}: {_summarize_body(data)}"
                            DRIFT_LOG.append(entry)
                            print(f"    [diff] {entry}")
                        if isinstance(data, dict):
                            synth = dict(data)
                            if op_name == "api_post" and "id" not in synth:
                                synth["id"] = 999999
                            return synth
                        return {}
                    return orig(secrets, url, data, **kwargs)
                return _wrapped

            setattr(sonarr_api, fn_name, _make_sonarr_patched(orig_fn, fn_name))
except ImportError:
    pass

# Extend NabCategory AFTER patching buildarr_sonarr.api so submodules bind the patched api_post/api_put.
try:
    from aenum import extend_enum
    from buildarr_sonarr.config.indexers import NabCategory

    if 8000 not in [v for e in NabCategory for v in e.values]:
        extend_enum(NabCategory, "OTHER", 8000, "Other")
except Exception:
    pass

from buildarr.cli.main import main

args = sys.argv[1:] if len(sys.argv) > 1 else ["run"]
sys.argv = ["buildarr", *args]
try:
    rc = main()
except SystemExit as exc:
    rc = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
if rc != 0:
    raise SystemExit(rc)
if DRY_RUN and DRIFT_LOG:
    raise SystemExit(2)
EOF

if [ "$DRIFT_EXIT" -ne 0 ] && [ "$DRIFT_EXIT" -ne 2 ]; then
  exit "$DRIFT_EXIT"
fi

# Post-apply sync for PlexServer notifications (Buildarr lacks Radarr Plex
# notifications and omits Sonarr mapFrom/mapTo path mappings).
PLEX_EXIT=0
"$PYTHON_BIN" - << 'EOF' || PLEX_EXIT=$?
import json
import os
import sys
import urllib.error
import urllib.request

DRY_RUN = os.environ.get("BUILDARR_DRY_RUN", "0") == "1"
DRIFT_COUNT = 0


def _is_placeholder(val: str) -> bool:
    v = val.strip().strip('"').strip("'")
    return not v or v.startswith("your_")


def _req(url: str, api_key: str, method: str = "GET", payload=None):
    headers = {"X-Api-Key": api_key, "Accept": "application/json"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else None


def _norm(val):
    if val is None:
        return ""
    if isinstance(val, bool):
        return val
    return val


def _sync_plex_connect(app_name: str, base_url: str, api_key: str, plex_token: str, map_from: str, map_to: str, triggers: dict) -> None:
    global DRIFT_COUNT
    if _is_placeholder(api_key):
        print(f"    [skip] {app_name}: API key missing", file=sys.stderr)
        return

    items = _req(f"{base_url}/api/v3/notification", api_key)
    existing = next((n for n in items if n.get("implementation") == "PlexServer" and n.get("name") == "Plex"), None)
    if existing is None:
        existing = next((n for n in items if n.get("implementation") == "PlexServer"), None)

    desired_fields = {
        "server": "",
        "host": os.environ.get("PLEX_HOST", "").strip() or "plex",
        "port": 32400,
        "useSsl": False,
        "urlBase": "",
        "signIn": "startOAuth",
        "updateLibrary": True,
        "mapFrom": map_from,
        "mapTo": map_to,
    }

    if existing is not None:
        field_map = {f.get("name"): f.get("value") for f in existing.get("fields") or []}
        non_secret_ok = (
            existing.get("name") == "Plex"
            and all(existing.get(k) == v for k, v in triggers.items())
            and all(_norm(field_map.get(k)) == v for k, v in desired_fields.items())
            and bool(field_map.get("authToken"))
        )
        if non_secret_ok:
            try:
                _req(f"{base_url}/api/v3/notification/test", api_key, method="POST", payload=existing)
                print(f"    [ok]   {app_name}: Plex Connect notification up to date ({map_from} -> {map_to})")
                return
            except urllib.error.HTTPError as exc:
                err_text = exc.read().decode("utf-8", errors="replace").lower()
                if "unauthor" not in err_text and "token" not in err_text and "401" not in err_text:
                    print(f"    [ok]   {app_name}: Plex Connect fields match ({map_from} -> {map_to}); Plex test skipped ({exc.code})")
                    return
            except Exception:
                print(f"    [ok]   {app_name}: Plex Connect fields match ({map_from} -> {map_to}); Plex unreachable for test")
                return

        payload = json.loads(json.dumps(existing))
        action = "updated"
    else:
        schemas = _req(f"{base_url}/api/v3/notification/schema", api_key)
        schema = next((s for s in schemas if s.get("implementation") == "PlexServer"), None)
        if schema is None:
            raise RuntimeError(f"{app_name}: PlexServer notification schema not found")
        payload = json.loads(json.dumps(schema))
        action = "created"

    if DRY_RUN:
        DRIFT_COUNT += 1
        print(f"    [diff] {app_name}: Plex Connect notification would be {action} ({map_from} -> {map_to})")
        return

    payload["name"] = "Plex"
    for k, v in triggers.items():
        payload[k] = v

    all_fields = {**desired_fields, "authToken": plex_token}
    existing_fields = {f.get("name"): f for f in payload.get("fields") or [] if isinstance(f, dict)}
    for k, v in all_fields.items():
        if k in existing_fields:
            existing_fields[k]["value"] = v
        else:
            payload.setdefault("fields", []).append({"name": k, "value": v})

    if existing is not None:
        _req(f"{base_url}/api/v3/notification/{existing['id']}", api_key, method="PUT", payload=payload)
    else:
        _req(f"{base_url}/api/v3/notification", api_key, method="POST", payload=payload)
    print(f"    [sync] {app_name}: {action} Plex Connect notification ({map_from} -> {map_to})")


def _env_bool(name: str, default: bool = True) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.split("#", 1)[0].strip().strip('"').strip("'").lower() in ("1", "true", "yes", "on")


if not _env_bool("PLEX_ENABLED", True):
    print("==> [skip] Plex Connect notification sync (PLEX_ENABLED=false)")
    sys.exit(0)

radarr_on = _env_bool("RADARR_ENABLED", True)
sonarr_on = _env_bool("SONARR_ENABLED", True)
if not (radarr_on or sonarr_on):
    print("==> [skip] Plex Connect notification sync (radarr and sonarr disabled)")
    sys.exit(0)

plex_token = os.environ.get("PLEX_ADMIN_TOKEN", "")
if _is_placeholder(plex_token):
    plex_token = os.environ.get("PLEX_LOCAL_TOKEN", "")

if _is_placeholder(plex_token):
    print("==> [skip] Plex Connect notification sync (PLEX_LOCAL_TOKEN not set)")
    sys.exit(0)

plex_movies_path = os.environ.get("PLEX_MOVIES_PATH", "").strip() or "/movies"
plex_tv_path = os.environ.get("PLEX_TV_PATH", "").strip() or "/tv"
print("==> Syncing Plex Connect notifications")
if radarr_on:
    _sync_plex_connect(
        "radarr",
        "http://radarr:7878",
        os.environ.get("RADARR_API_KEY", ""),
        plex_token,
        "/media/movies",
        plex_movies_path,
        {
            "onGrab": False,
            "onDownload": True,
            "onUpgrade": True,
            "onRename": True,
            "onMovieDelete": True,
            "onMovieFileDelete": True,
            "onMovieFileDeleteForUpgrade": True,
            "onHealthIssue": False,
            "onHealthRestored": False,
            "onApplicationUpdate": False,
            "onManualInteractionRequired": False,
        },
    )
if sonarr_on:
    _sync_plex_connect(
        "sonarr",
        "http://sonarr:8989",
        os.environ.get("SONARR_API_KEY", ""),
        plex_token,
        "/media/tv",
        plex_tv_path,
        {
            "onGrab": False,
            "onDownload": True,
            "onUpgrade": True,
            "onRename": True,
            "onSeriesAdd": False,
            "onSeriesDelete": True,
            "onEpisodeFileDelete": True,
            "onEpisodeFileDeleteForUpgrade": True,
            "onHealthIssue": False,
            "onHealthRestored": False,
            "onApplicationUpdate": False,
            "onManualInteractionRequired": False,
        },
    )
if DRY_RUN and DRIFT_COUNT > 0:
    sys.exit(2)
EOF

if [ "$PLEX_EXIT" -ne 0 ] && [ "$PLEX_EXIT" -ne 2 ]; then
  exit "$PLEX_EXIT"
fi
if [ "$DRIFT_EXIT" -eq 2 ] || [ "$PLEX_EXIT" -eq 2 ]; then
  exit 2
fi
