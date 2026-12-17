#!/bin/sh
set -e

TEMPLATE_PATH="/config/buildarr.yml.tpl"
OUTPUT_PATH="/config/buildarr.yml"

if [ ! -f "$TEMPLATE_PATH" ]; then
  echo "Template file not found at $TEMPLATE_PATH" >&2
  exit 1
fi

echo "Rendering Buildarr config from template..."

if command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN=python3
else
  PYTHON_BIN=python
fi

echo "Ensuring Buildarr is installed..."
"$PYTHON_BIN" -m pip install --no-cache-dir buildarr buildarr-prowlarr buildarr-radarr buildarr-sonarr

"$PYTHON_BIN" - << 'EOF'
import os
from pathlib import Path

template_path = Path("/config/buildarr.yml.tpl")
output_path = Path("/config/buildarr.yml")

template = template_path.read_text()
rendered = os.path.expandvars(template)

output_path.write_text(rendered)
EOF

echo "Rendered Buildarr config to $OUTPUT_PATH"
echo "Running buildarr run against rendered config..."

cd /config
exec "$PYTHON_BIN" - "$@" << 'EOF'
import sys
from pydantic import SecretStr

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
        if mod_name == "radarr.api_client" and api_cls is not None and hasattr(api_cls, "request"):
            orig_request = api_cls.request

            def _make_req_patched(orig):
                def _request(self, method, url, query_params=None, headers=None, post_params=None, body=None, _preload_content=True, _request_timeout=None):
                    if method == "PUT" and isinstance(url, str) and "/api/v3/config/host" in url and isinstance(body, dict):
                        import json
                        get_resp = orig(self, "GET", url, headers=headers, _preload_content=True, _request_timeout=_request_timeout)
                        live = json.loads(get_resp.data)
                        if isinstance(live, dict):
                            live.update({k: v for k, v in body.items() if v is not None})
                            body = live
                    return orig(self, method, url, query_params=query_params, headers=headers, post_params=post_params, body=body, _preload_content=_preload_content, _request_timeout=_request_timeout)
                return _request

            api_cls.request = _make_req_patched(orig_request)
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

    for fn_name in ("api_post", "api_put"):
        orig_fn = getattr(sonarr_api, fn_name, None)
        if orig_fn is not None:
            def _make_sonarr_patched(orig):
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
                    return orig(secrets, url, data, **kwargs)
                return _wrapped

            setattr(sonarr_api, fn_name, _make_sonarr_patched(orig_fn))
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
sys.exit(main())
EOF


