#!/usr/bin/env python3
"""Cross-platform bootstrap, secret-init, doctor, and apply entrypoint.

Provides one idempotent CLI (`python scripts/bootstrap.py ...`) backing:
  - `make doctor`       : verify host CLIs, Docker daemon, and env files
  - `make init-secrets` : populate missing/placeholder internal keys & passwords
  - `make bootstrap`    : prereqs (network, dirs, seed keys) + `up -d` + wait healthy
  - `make apply`        : full orchestrated convergence across all appliers
  - `make plan`         : dry-run (`apply --dry-run`) showing planned actions
  - `make drift`        : non-destructive drift detection (0=in sync, 2=drift, 1=error)
  - `make export`       : export live config snippets with secrets redacted/templated

Security invariants:
  * Never prints secret values from `.env.secrets` or service config files.
  * Never prints raw contents of `.env.secrets`, `config.xml`, `config.yaml`,
    or `settings.json`.
  * Stdlib-only Python >= 3.10 (no third-party packages required on the host).
"""
from __future__ import annotations

import argparse
import contextlib
import http.cookiejar
import io
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent

ALL_SERVICES: tuple[str, ...] = (
    "plex",
    "vpn",
    "qbittorrent",
    "radarr",
    "sonarr",
    "prowlarr",
    "bazarr",
    "overseerr",
    "maintainerr",
    "npm",
    "cloudflared",
    "site",
    "tdarr",
    "sportarr",
    "autobrr",
    "flaresolverr",
)

CORE_RUNTIME_SERVICES: tuple[str, ...] = (
    "vpn",
    "qbittorrent",
    "plex",
    "radarr",
    "sonarr",
    "prowlarr",
    "bazarr",
    "overseerr",
    "maintainerr",
    "npm",
    "tdarr",
    "sportarr",
    "autobrr",
    "flaresolverr",
)

SERVICE_TOGGLE_VARS: tuple[tuple[str, str, bool], ...] = (
    ("plex", "PLEX_ENABLED", True),
    ("vpn", "VPN_ENABLED", True),
    ("qbittorrent", "QBITTORRENT_ENABLED", True),
    ("radarr", "RADARR_ENABLED", True),
    ("sonarr", "SONARR_ENABLED", True),
    ("prowlarr", "PROWLARR_ENABLED", True),
    ("bazarr", "BAZARR_ENABLED", True),
    ("overseerr", "OVERSEERR_ENABLED", True),
    ("maintainerr", "MAINTAINERR_ENABLED", True),
    ("npm", "NPM_ENABLED", True),
    ("cloudflared", "CLOUDFLARED_ENABLED", True),
    ("site", "SITE_ENABLED", False),
    ("tdarr", "TDARR_ENABLED", False),
    ("sportarr", "SPORTARR_ENABLED", False),
    ("autobrr", "AUTOBRR_ENABLED", False),
    ("flaresolverr", "FLARESOLVERR_ENABLED", False),
)

SERVICE_TOGGLE_BY_NAME: dict[str, tuple[str, bool]] = {
    svc: (var, default) for svc, var, default in SERVICE_TOGGLE_VARS
}

# Retained as default list for backwards-compatible direct callers of wait_for_services.
CORE_SERVICES = (
    "vpn",
    "qbittorrent",
    "plex",
    "radarr",
    "sonarr",
    "prowlarr",
    "bazarr",
    "overseerr",
    "maintainerr",
    "npm",
)

INTERNAL_API_KEY_BY_SERVICE: dict[str, str] = {
    "prowlarr": "PROWLARR_API_KEY",
    "radarr": "RADARR_API_KEY",
    "sonarr": "SONARR_API_KEY",
    "bazarr": "BAZARR_API_KEY",
}

INTERNAL_API_KEY_VARS = (
    "PROWLARR_API_KEY",
    "RADARR_API_KEY",
    "SONARR_API_KEY",
    "BAZARR_API_KEY",
)

INTERNAL_AUTH_PAIRS_BY_SERVICE: dict[str, tuple[str, str]] = {
    "prowlarr": ("PROWLARR_AUTH_USERNAME", "PROWLARR_AUTH_PASSWORD"),
    "radarr": ("RADARR_AUTH_USERNAME", "RADARR_AUTH_PASSWORD"),
    "sonarr": ("SONARR_AUTH_USERNAME", "SONARR_AUTH_PASSWORD"),
    "bazarr": ("BAZARR_AUTH_USERNAME", "BAZARR_AUTH_PASSWORD"),
    "qbittorrent": ("QBITTORRENT_USERNAME", "QBITTORRENT_PASSWORD"),
}

INTERNAL_AUTH_PAIRS = tuple(INTERNAL_AUTH_PAIRS_BY_SERVICE.values())

CONFIG_SUBDIRS_BY_SERVICE: dict[str, tuple[str, ...]] = {
    "vpn": ("vpn",),
    "qbittorrent": ("qbittorrent",),
    "plex": ("plex",),
    "radarr": ("radarr",),
    "sonarr": ("sonarr",),
    "prowlarr": ("prowlarr",),
    "bazarr": ("bazarr", "bazarr/config"),
    "overseerr": ("overseerr",),
    "maintainerr": ("maintainerr",),
    "npm": ("npm/data", "npm/letsencrypt"),
    "site": ("site", "site/pages"),
    "tdarr": ("tdarr/server", "tdarr/configs", "tdarr/logs"),
    "sportarr": ("sportarr",),
    "autobrr": ("autobrr",),
}

CONFIG_SUBDIRS = tuple(
    sub for subs in CONFIG_SUBDIRS_BY_SERVICE.values() for sub in subs
)

MEDIA_SUBDIRS = (
    "movies",
    "tv",
    "downloads",
    "downloads/incomplete",
    ".trash",
)

SERVARR_SERVICES = {
    "prowlarr": "PROWLARR_API_KEY",
    "radarr": "RADARR_API_KEY",
    "sonarr": "SONARR_API_KEY",
}

READINESS_ENDPOINTS: tuple[tuple[str, str, tuple[int, ...]], ...] = (
    ("radarr", "http://localhost:7878/ping", (200,)),
    ("sonarr", "http://localhost:8989/ping", (200,)),
    ("prowlarr", "http://localhost:9696/ping", (200,)),
    ("flaresolverr", "http://127.0.0.1:8191/health", (200,)),
    ("bazarr", "http://localhost:6767/api/system/ping", (200,)),
    ("overseerr", "http://localhost:5055/api/v1/status", (200,)),
    ("maintainerr", "http://127.0.0.1:6246/api/app/status", (200,)),
    ("qbittorrent", "http://localhost:8080/", (200, 401, 403)),
    ("plex", "http://localhost:32400/identity", (200,)),
    ("npm", "http://localhost:81/api/", (200,)),
)

COMPOSE_ENV_ARGS = (
    "docker",
    "compose",
    "--env-file",
    ".env.config",
    "--env-file",
    ".env.secrets",
)

APPLY_STEPS = (
    "env-check",
    "prereqs",
    "up",
    "wait-healthy",
    "buildarr-apply",
    "bazarr-apply",
    "qbit-apply",
    "overseerr-apply",
    "plex-apply",
    "maintainerr-apply",
    "edge-apply",
    "tunnel-up",
)

DRIFT_STEPS = (
    "env-check",
    "tunnel-check",
    "secrets-parity",
    "buildarr",
    "bazarr",
    "qbittorrent",
    "overseerr",
    "plex",
    "maintainerr",
    "edge",
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_DRIFT = 2

PLACEHOLDER_RE = re.compile(r"^your_[A-Za-z0-9_./-]+$")


class BootstrapError(RuntimeError):
    """Expected operational error reported cleanly without a traceback."""


def is_placeholder(value: str | None) -> bool:
    """Return True if a value is missing, blank, or an example placeholder."""
    if value is None:
        return True
    cleaned = value.strip()
    if not cleaned:
        return True
    # Example files carry inline `# ...` comments on unquoted placeholders.
    uncommented = re.split(r"\s+#", cleaned, maxsplit=1)[0].strip()
    if (
        len(uncommented) >= 2
        and uncommented[0] == uncommented[-1]
        and uncommented[0] in ("'", '"')
    ):
        uncommented = uncommented[1:-1].strip()
    return not uncommented or bool(PLACEHOLDER_RE.match(uncommented))


def parse_bool_flag(raw: str | None, *, var_name: str, default: bool | None = None) -> bool:
    """Parse a boolean env toggle (`true|false|1|0|yes|no|on|off`), stripping inline comments."""
    if raw is None:
        if default is not None:
            return default
        raise BootstrapError(f"Missing required toggle `{var_name}` in .env.config")
    cleaned = re.split(r"\s+#", raw.strip(), maxsplit=1)[0].strip().strip('"').strip("'").lower()
    if not cleaned:
        if default is not None:
            return default
        raise BootstrapError(f"Empty toggle `{var_name}` in .env.config (expected true or false)")
    if cleaned in ("true", "1", "yes", "on"):
        return True
    if cleaned in ("false", "0", "no", "off"):
        return False
    raise BootstrapError(f"Invalid {var_name}={raw!r} in .env.config (expected true or false)")


def resolve_enabled_services(cfg: dict[str, str], *, require_all_flags: bool = False) -> set[str]:
    """Return the set of enabled service names from `.env.config` toggles."""
    enabled: set[str] = set()
    missing: list[str] = []
    for svc, var_name, default in SERVICE_TOGGLE_VARS:
        if require_all_flags and var_name not in cfg:
            missing.append(var_name)
            continue
        val = parse_bool_flag(
            cfg.get(var_name),
            var_name=var_name,
            default=None if require_all_flags else default,
        )
        if val:
            enabled.add(svc)
    if missing:
        raise BootstrapError(f"Missing service toggle(s) in .env.config: {', '.join(missing)}")
    return enabled


def validate_service_dependencies(enabled: set[str]) -> list[str]:
    """Enforce hard cross-service dependencies and return non-fatal topology warnings."""
    errors: list[str] = []
    if "qbittorrent" in enabled and "vpn" not in enabled:
        errors.append("QBITTORRENT_ENABLED=true requires VPN_ENABLED=true (qbittorrent uses network_mode: service:vpn)")
    if "bazarr" in enabled and not ({"radarr", "sonarr"} & enabled):
        errors.append("BAZARR_ENABLED=true requires RADARR_ENABLED=true and/or SONARR_ENABLED=true")
    if "overseerr" in enabled and "plex" not in enabled:
        errors.append("OVERSEERR_ENABLED=true requires PLEX_ENABLED=true")
    if "maintainerr" in enabled and ("plex" not in enabled or not ({"radarr", "sonarr"} & enabled)):
        errors.append("MAINTAINERR_ENABLED=true requires PLEX_ENABLED=true and (RADARR_ENABLED=true or SONARR_ENABLED=true)")
    if "site" in enabled and not ({"cloudflared", "npm"} & enabled):
        errors.append("SITE_ENABLED=true requires CLOUDFLARED_ENABLED=true or NPM_ENABLED=true (site publishes no host ports)")
    if errors:
        raise BootstrapError("; ".join(errors))

    warnings: list[str] = []
    if "site" in enabled and "npm" in enabled and "cloudflared" not in enabled:
        warnings.append("SITE_ENABLED=true with CLOUDFLARED_ENABLED=false — PUBLIC_ADMIN_HOST has no Cloudflare Access auth unless gated in NPM")
    if ({"radarr", "sonarr"} & enabled) and "qbittorrent" not in enabled:
        warnings.append("radarr/sonarr enabled without qbittorrent (assuming external download client)")
    if ({"radarr", "sonarr"} & enabled) and "prowlarr" not in enabled:
        warnings.append("radarr/sonarr enabled without prowlarr (assuming manual indexers)")
    return warnings


def compose_profile_args(services: Iterable[str]) -> list[str]:
    """Build `--profile <svc>` args for Docker Compose."""
    args: list[str] = []
    for svc in services:
        args.extend(["--profile", svc])
    return args


def is_plex_external(cfg: dict[str, str]) -> bool:
    """Return True when Plex runs natively on the host instead of as a Docker container."""
    return parse_bool_flag(cfg.get("PLEX_EXTERNAL"), var_name="PLEX_EXTERNAL", default=False)


def _load_plex_external_if_config(repo_root: Path) -> bool:
    cfg_path = repo_root / ".env.config"
    if not cfg_path.is_file():
        return False
    return is_plex_external(parse_env_file(cfg_path))


def _enabled_core_runtime_services(enabled: set[str], *, plex_external: bool = False) -> list[str]:
    return [
        svc
        for svc in CORE_RUNTIME_SERVICES
        if svc in enabled and not (plex_external and svc == "plex")
    ]


def _load_enabled_services_if_config(repo_root: Path) -> set[str]:
    cfg_path = repo_root / ".env.config"
    if not cfg_path.is_file():
        return {svc for svc, _, default in SERVICE_TOGGLE_VARS if default}
    return resolve_enabled_services(parse_env_file(cfg_path))


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE lines from an env file without printing values."""
    if not path.is_file():
        raise BootstrapError(f"Missing env file: {path}")
    raw = path.read_text(encoding="utf-8-sig")
    result: dict[str, str] = {}
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = re.match(r"^\s*([A-Za-z0-9_]+)\s*=(.*)$", line)
        if not match:
            continue
        key, val = match.group(1), match.group(2).strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        result[key] = val
    return result


def update_env_keys(path: Path, updates: dict[str, str]) -> list[str]:
    """Atomically update or append KEY=VALUE entries, preserving BOM and EOL."""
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
        lines.append("# Generated by scripts/bootstrap.py init-secrets")
        for key, val in remaining.items():
            lines.append(f"{key}={val}")
            changed.append(key)
        lines.append("")

    tmp = path.with_name(path.name + ".tmp")
    encoding = "utf-8-sig" if has_bom else "utf-8"
    with open(tmp, "w", encoding=encoding, newline="") as fh:
        fh.write(nl.join(lines))
    os.replace(tmp, path)
    if os.name == "posix":
        os.chmod(path, 0o600)
    return sorted(changed)


def resolve_host_path(raw: str, repo_root: Path = REPO_ROOT) -> Path:
    """Resolve a host path from `.env.config` cleanly on Windows or POSIX."""
    expanded = os.path.expandvars(raw.strip())
    path = Path(expanded)
    if not path.is_absolute():
        path = repo_root / path
    return Path(os.path.normpath(str(path)))


def run_cmd(
    cmd: Sequence[str],
    *,
    cwd: Path = REPO_ROOT,
    capture: bool = False,
    check: bool = True,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a command with explicit error reporting."""
    proc = subprocess.run(
        list(cmd),
        cwd=str(cwd),
        capture_output=capture,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    if check and proc.returncode != 0:
        detail = ""
        if capture:
            snippet = (proc.stderr or proc.stdout or "").strip()
            if snippet:
                detail = f": {snippet}"
        raise BootstrapError(f"Command failed (exit {proc.returncode}): {' '.join(cmd)}{detail}")
    return proc


def find_bash_with_docker() -> str | None:
    """Return a bash executable that has `docker` on PATH (avoids WSL stub on Windows)."""
    candidates: list[str] = []
    which_bash = shutil.which("bash")
    if which_bash:
        candidates.append(which_bash)
    if sys.platform == "win32":
        for p in (
            r"C:\Program Files\Git\bin\bash.exe",
            r"C:\Program Files\Git\usr\bin\bash.exe",
        ):
            if os.path.isfile(p) and p not in candidates:
                candidates.append(p)
    for bash_exe in candidates:
        if sys.platform == "win32" and bash_exe.lower().endswith(r"\system32\bash.exe"):
            continue
        try:
            res = subprocess.run(
                [bash_exe, "-c", "command -v docker >/dev/null 2>&1"],
                capture_output=True,
                timeout=5,
            )
            if res.returncode == 0:
                return bash_exe
        except OSError:
            continue
    return None


def _install_hints() -> list[str]:
    system = platform.system()
    if system == "Windows":
        return [
            "Windows install hints:",
            "  Docker Desktop : winget install Docker.DockerDesktop  (or choco install docker-desktop)",
            "  Git + Git Bash : winget install Git.Git               (or choco install git)",
            "  Python 3       : winget install Python.Python.3.12    (or choco install python)",
            "  Make (optional): winget install GnuWin32.Make         (or use scripts\\apply.cmd)",
        ]
    if system == "Darwin":
        return [
            "macOS install hints:",
            "  Docker Desktop : brew install --cask docker",
            "  Python 3 / Make: brew install python make bash",
        ]
    return [
        "Linux install hints:",
        "  Docker Engine  : https://docs.docker.com/engine/install/ (or distro docker.io + docker-compose-v2)",
        "  Python 3 / Make: sudo apt-get install -y python3 make curl  (or dnf/pacman equivalent)",
    ]


def cmd_doctor(repo_root: Path = REPO_ROOT, *, quiet_ok: bool = False) -> int:
    """Check required host CLIs, Docker daemon, env files, and `proxy` network."""
    if not quiet_ok:
        print(f"==> Doctor ({platform.system()} {platform.release()}, repo={repo_root})")

    hard_fail = False

    def check_line(label: str, ok: bool, detail: str, *, required: bool = True) -> None:
        nonlocal hard_fail
        status = "OK" if ok else ("MISSING" if required else "WARN")
        if not ok and required:
            hard_fail = True
        if not quiet_ok or not ok:
            print(f"    [{status:7}] {label}: {detail}")

    py_ok = sys.version_info >= (3, 10)
    check_line("python", py_ok, platform.python_version())

    docker_bin = shutil.which("docker")
    check_line("docker", bool(docker_bin), docker_bin or "not on PATH")

    compose_ok = False
    daemon_ok = False
    if docker_bin:
        c_res = run_cmd(["docker", "compose", "version"], capture=True, check=False)
        compose_ok = c_res.returncode == 0
        compose_detail = (c_res.stdout or c_res.stderr).strip().splitlines()[0] if compose_ok else "plugin missing"
        check_line("docker compose", compose_ok, compose_detail)

        d_res = run_cmd(["docker", "info"], capture=True, check=False)
        daemon_ok = d_res.returncode == 0
        check_line("docker daemon", daemon_ok, "reachable" if daemon_ok else "not running / unreachable")
    else:
        check_line("docker compose", False, "skipped (docker missing)")
        check_line("docker daemon", False, "skipped (docker missing)")

    bash_exe = find_bash_with_docker()
    check_line(
        "bash (with docker)",
        bool(bash_exe),
        bash_exe or "missing (needed for `make check`/`tunnel-up`; Python fallback works in `apply`)",
        required=False,
    )

    make_bin = shutil.which("make")
    check_line(
        "make",
        bool(make_bin),
        make_bin or "not on PATH (use scripts\\apply.cmd or python scripts/bootstrap.py)",
        required=False,
    )

    if sys.platform == "win32":
        ps_bin = shutil.which("powershell") or shutil.which("pwsh")
        check_line("powershell", bool(ps_bin), ps_bin or "not on PATH", required=False)

    if not quiet_ok:
        cfg_exists = (repo_root / ".env.config").is_file()
        sec_exists = (repo_root / ".env.secrets").is_file()
        check_line(".env.config", cfg_exists, "present" if cfg_exists else "copy from .env.config.example", required=False)
        check_line(".env.secrets", sec_exists, "present" if sec_exists else "copy from .env.secrets.example", required=False)
        if daemon_ok:
            net_res = run_cmd(["docker", "network", "inspect", "proxy"], capture=True, check=False)
            check_line(
                "network `proxy`",
                net_res.returncode == 0,
                "present" if net_res.returncode == 0 else "missing (created by `bootstrap` / `apply`)",
                required=False,
            )

    if hard_fail:
        print("")
        for line in _install_hints():
            print(line)
        raise BootstrapError("Doctor failed: required tools or Docker daemon are unavailable.")
    if not quiet_ok:
        print("==> Doctor passed")
    return 0


def cmd_init_secrets(
    *,
    repo_root: Path = REPO_ROOT,
    dry_run: bool = False,
    from_example: bool = False,
) -> int:
    """Generate secure random internal API keys and UI passwords for placeholders."""
    secrets_path = repo_root / ".env.secrets"
    example_path = repo_root / ".env.secrets.example"

    if not secrets_path.is_file():
        if from_example and example_path.is_file():
            if dry_run:
                print(f"[plan] Would copy {example_path.name} -> {secrets_path.name}")
                current: dict[str, str] = parse_env_file(example_path)
            else:
                shutil.copyfile(example_path, secrets_path)
                if os.name == "posix":
                    os.chmod(secrets_path, 0o600)
                print(f"Created {secrets_path.name} from {example_path.name}")
                current = parse_env_file(secrets_path)
        else:
            raise BootstrapError(
                f"Missing {secrets_path}. Copy .env.secrets.example to .env.secrets first (or pass --from-example)."
            )
    else:
        current = parse_env_file(secrets_path)

    cfg_path = repo_root / ".env.config"
    if cfg_path.is_file():
        enabled = resolve_enabled_services(parse_env_file(cfg_path))
    else:
        enabled = set(ALL_SERVICES)

    target_api_vars = [
        var for svc, var in INTERNAL_API_KEY_BY_SERVICE.items() if svc in enabled
    ]
    target_auth_pairs = [
        pair for svc, pair in INTERNAL_AUTH_PAIRS_BY_SERVICE.items() if svc in enabled
    ]

    planned: dict[str, str] = {}
    for var in target_api_vars:
        if is_placeholder(current.get(var)):
            planned[var] = secrets.token_hex(16)

    for user_var, pass_var in target_auth_pairs:
        if is_placeholder(current.get(user_var)):
            planned[user_var] = "admin"
        if is_placeholder(current.get(pass_var)):
            planned[pass_var] = secrets.token_urlsafe(24)

    print("==> init-secrets (values are never printed)")
    all_target_vars = list(target_api_vars) + [k for pair in target_auth_pairs for k in pair]
    if not all_target_vars:
        print("    No internal API keys/logins needed for the enabled service set")
        return 0
    for var in all_target_vars:
        action = "GENERATE" if var in planned else "keep"
        print(f"    [{action:8}] {var}")

    if not planned:
        print("==> All internal API keys and service logins are already populated")
        return 0

    if dry_run:
        print(f"[plan] Would write {len(planned)} generated key(s) into {secrets_path.name}")
        return 0

    updated = update_env_keys(secrets_path, planned)
    print(f"==> Wrote {len(updated)} key(s) to {secrets_path.name} (values hidden)")
    return 0


def validate_env_python(repo_root: Path = REPO_ROOT) -> set[str]:
    """Validate `.env.config` and `.env.secrets` for enabled services without echoing secrets."""
    cfg_path = repo_root / ".env.config"
    sec_path = repo_root / ".env.secrets"
    cfg = parse_env_file(cfg_path)
    sec = parse_env_file(sec_path)

    enabled = resolve_enabled_services(cfg, require_all_flags=True)
    for warn in validate_service_dependencies(enabled):
        print(f"    [warn] {warn}")

    required_cfg: list[str] = ["PUID", "PGID", "TZ", "CONFIG_ROOT"]
    if {"plex", "qbittorrent", "radarr", "sonarr", "bazarr", "tdarr", "sportarr", "site"} & enabled:
        required_cfg.append("MEDIA_ROOT")
    if {"qbittorrent", "radarr", "sonarr", "sportarr"} & enabled:
        required_cfg.append("DOWNLOAD_ROOT")
    if "vpn" in enabled:
        required_cfg.extend(["VPN_PROVIDER", "VPN_PROTOCOL", "VPN_SERVER_CITIES"])
    if "plex" in enabled:
        required_cfg.extend(["PLEX_FRIENDLY_NAME", "PLEX_LAN_URL", "PLEX_SCAN_INTERVAL"])
    if "bazarr" in enabled:
        required_cfg.extend(["BAZARR_SUBTITLE_PROFILE", "BAZARR_SUBTITLE_LANGS"])
    if "npm" in enabled:
        required_cfg.append("ACME_EMAIL")
    if "site" in enabled:
        required_cfg.extend(["PUBLIC_SITE_HOST", "PUBLIC_ADMIN_HOST"])
    if "cloudflared" in enabled:
        required_cfg.extend([
            "DOMAIN",
            "CLOUDFLARE_ACCOUNT_ID",
            "CLOUDFLARE_ZONE_ID",
            "CLOUDFLARE_TUNNEL_ID",
            "CLOUDFLARE_ACCESS_TEAM_DOMAIN",
        ])
        if "overseerr" in enabled:
            required_cfg.append("PUBLIC_OVERSEERR_HOST")

    missing_cfg = [k for k in dict.fromkeys(required_cfg) if is_placeholder(cfg.get(k))]
    if missing_cfg:
        raise BootstrapError(f"Missing or placeholder keys in .env.config: {', '.join(missing_cfg)}")

    required_sec: list[str] = []
    if "vpn" in enabled:
        protocol = cfg["VPN_PROTOCOL"].strip().lower()
        if protocol == "wireguard":
            required_sec.extend(["WIREGUARD_PRIVATE_KEY", "WIREGUARD_ADDRESSES", "WIREGUARD_PRESHARED_KEY"])
        elif protocol == "openvpn":
            required_sec.extend(["OPENVPN_USER", "OPENVPN_PASSWORD"])
        else:
            raise BootstrapError(f"Unsupported VPN_PROTOCOL='{protocol}' in .env.config (expected wireguard or openvpn)")
    plex_external = is_plex_external(cfg)
    if "plex" in enabled and not plex_external:
        required_sec.append("PLEX_CLAIM")
    if "prowlarr" in enabled:
        required_sec.extend(["PROWLARR_API_KEY", "PROWLARR_AUTH_USERNAME", "PROWLARR_AUTH_PASSWORD"])
    if "radarr" in enabled:
        required_sec.extend(["RADARR_API_KEY", "RADARR_AUTH_USERNAME", "RADARR_AUTH_PASSWORD"])
    if "sonarr" in enabled:
        required_sec.extend(["SONARR_API_KEY", "SONARR_AUTH_USERNAME", "SONARR_AUTH_PASSWORD"])
    if "bazarr" in enabled:
        required_sec.append("BAZARR_API_KEY")
    if "qbittorrent" in enabled:
        required_sec.extend(["QBITTORRENT_USERNAME", "QBITTORRENT_PASSWORD"])

    missing_sec: list[str] = []
    placeholder_sec: list[str] = []
    for k in required_sec:
        val = sec.get(k)
        if val is None or not val.strip():
            missing_sec.append(k)
        elif is_placeholder(val):
            placeholder_sec.append(k)

    if missing_sec or placeholder_sec:
        parts: list[str] = []
        if missing_sec:
            parts.append(f"missing: {', '.join(missing_sec)}")
        if placeholder_sec:
            parts.append(
                f"placeholder: {', '.join(placeholder_sec)} (run 'make init-secrets' for internal keys/passwords)"
            )
        raise BootstrapError("Environment check FAILED for .env.secrets — " + "; ".join(parts))

    if not is_placeholder(cfg.get("CLOUDFLARE_TUNNEL_TOKEN")):
        raise BootstrapError("CLOUDFLARE_TUNNEL_TOKEN has a value in .env.config — move it to .env.secrets")
    for edge_secret in ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCESS_ALLOW_EMAIL"):
        if not is_placeholder(cfg.get(edge_secret)):
            raise BootstrapError(f"{edge_secret} has a value in .env.config — move it to .env.secrets")

    if "cloudflared" in enabled:
        token = sec.get("CLOUDFLARE_TUNNEL_TOKEN", "")
        if not token.strip() or is_placeholder(token):
            raise BootstrapError(
                "CLOUDFLARE_TUNNEL_TOKEN is missing/placeholder in .env.secrets (set real token or set CLOUDFLARED_ENABLED=false)"
            )

    active_profiles = [
        svc
        for svc in ALL_SERVICES
        if svc in enabled and not (plex_external and svc == "plex")
    ]
    if active_profiles:
        proc = run_cmd(
            [*COMPOSE_ENV_ARGS, *compose_profile_args(active_profiles), "config", "-q"],
            cwd=repo_root,
            capture=True,
            check=False,
        )
        if proc.returncode != 0 or "variable is not set" in (proc.stderr or ""):
            raise BootstrapError(f"docker compose config interpolation failed: {(proc.stderr or proc.stdout).strip()}")
    return enabled


def step_env_check(repo_root: Path = REPO_ROOT, *, dry_run: bool = False, capture: bool = False) -> None:
    """Run env validation (read-only even in dry-run)."""
    prefix = "[plan/check]" if dry_run else "==>"
    print(f"{prefix} Validating environment files and compose interpolation")
    bash_exe = find_bash_with_docker()
    if bash_exe and (repo_root / "scripts" / "env-check.sh").is_file():
        run_cmd([bash_exe, "scripts/env-check.sh"], cwd=repo_root, capture=capture)
    else:
        validate_env_python(repo_root)
        print("    Environment checks completed successfully")


def _extract_yaml_auth_apikey(yaml_text: str) -> str | None:
    """Extract `auth.apikey` from Bazarr `config.yaml` without PyYAML."""
    in_auth = False
    for line in yaml_text.splitlines():
        if re.match(r"^[A-Za-z0-9_]+\s*:", line):
            in_auth = line.lstrip().startswith("auth:")
            continue
        if in_auth:
            match = re.match(r"^\s{2}apikey\s*:\s*(.*)$", line)
            if match:
                val = match.group(1).strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                    val = val[1:-1]
                return val
    return None


def _inject_yaml_auth_apikey(yaml_text: str, apikey: str) -> str:
    """Insert or replace `auth.apikey` in Bazarr `config.yaml`."""
    lines = yaml_text.splitlines()
    out: list[str] = []
    in_auth = False
    saw_auth = False
    wrote_key = False
    for line in lines:
        if re.match(r"^[A-Za-z0-9_]+\s*:", line):
            if in_auth and not wrote_key:
                out.append(f"  apikey: {apikey}")
                wrote_key = True
            in_auth = line.lstrip().startswith("auth:")
            if in_auth:
                saw_auth = True
            out.append(line)
            continue
        if in_auth and re.match(r"^\s{2}apikey\s*:", line):
            out.append(f"  apikey: {apikey}")
            wrote_key = True
            continue
        out.append(line)

    if in_auth and not wrote_key:
        out.append(f"  apikey: {apikey}")
        wrote_key = True
    if not saw_auth:
        if out and out[-1].strip():
            out.append("")
        out.extend(["auth:", f"  apikey: {apikey}"])
    return "\n".join(out) + "\n"


def ensure_api_keys_seeded(
    config_root: Path,
    secrets_env: dict[str, str],
    *,
    dry_run: bool = False,
    enabled_services: set[str] | None = None,
) -> None:
    """Seed missing API keys into enabled Servarr `config.xml` and Bazarr `config.yaml`, or fail on drift."""
    active = enabled_services if enabled_services is not None else set(ALL_SERVICES)
    for svc, secret_var in SERVARR_SERVICES.items():
        if svc not in active:
            continue
        desired = secrets_env.get(secret_var, "").strip()
        if is_placeholder(desired):
            raise BootstrapError(f"{secret_var} is missing or placeholder in .env.secrets")
        xml_path = config_root / svc / "config.xml"
        if not xml_path.is_file():
            if dry_run:
                print(f"    [plan] Would seed {xml_path} with {secret_var}")
                continue
            xml_path.parent.mkdir(parents=True, exist_ok=True)
            root = ET.Element("Config")
            api_el = ET.SubElement(root, "ApiKey")
            api_el.text = desired
            ET.indent(root, space="  ")
            xml_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=False) + b"\n"
            tmp = xml_path.with_name("config.xml.tmp")
            tmp.write_bytes(xml_bytes)
            os.replace(tmp, xml_path)
            print(f"    [seed] {svc}/config.xml initialized with {secret_var}")
            continue

        try:
            tree = ET.parse(xml_path)
        except ET.ParseError as exc:
            raise BootstrapError(f"Failed to parse {xml_path}: {exc}") from exc
        root = tree.getroot()
        api_el = root.find("ApiKey")
        existing = (api_el.text or "").strip() if api_el is not None else ""
        if not existing:
            if dry_run:
                print(f"    [plan] Would populate missing <ApiKey> in {xml_path} from {secret_var}")
                continue
            if api_el is None:
                api_el = ET.SubElement(root, "ApiKey")
            api_el.text = desired
            ET.indent(root, space="  ")
            tmp = xml_path.with_name("config.xml.tmp")
            tmp.write_bytes(ET.tostring(root, encoding="utf-8") + b"\n")
            os.replace(tmp, xml_path)
            print(f"    [seed] Added missing <ApiKey> to {svc}/config.xml")
        elif existing != desired:
            raise BootstrapError(
                f"API key mismatch for {svc}: {xml_path} <ApiKey> does not match {secret_var} in .env.secrets (values hidden)."
            )
        else:
            print(f"    [ok]   {svc}/config.xml ApiKey matches {secret_var}")

    if "bazarr" in active:
        bazarr_desired = secrets_env.get("BAZARR_API_KEY", "").strip()
        if is_placeholder(bazarr_desired):
            raise BootstrapError("BAZARR_API_KEY is missing or placeholder in .env.secrets")
        bazarr_yaml = config_root / "bazarr" / "config" / "config.yaml"
        if not bazarr_yaml.is_file():
            if dry_run:
                print(f"    [plan] Would seed {bazarr_yaml} with BAZARR_API_KEY")
            else:
                bazarr_yaml.parent.mkdir(parents=True, exist_ok=True)
                tmp = bazarr_yaml.with_name("config.yaml.tmp")
                tmp.write_text(f"auth:\n  apikey: {bazarr_desired}\n", encoding="utf-8")
                os.replace(tmp, bazarr_yaml)
                print("    [seed] bazarr/config/config.yaml initialized with BAZARR_API_KEY")
        else:
            yaml_text = bazarr_yaml.read_text(encoding="utf-8-sig")
            existing = (_extract_yaml_auth_apikey(yaml_text) or "").strip()
            if not existing:
                if dry_run:
                    print(f"    [plan] Would populate missing auth.apikey in {bazarr_yaml}")
                else:
                    tmp = bazarr_yaml.with_name("config.yaml.tmp")
                    tmp.write_text(_inject_yaml_auth_apikey(yaml_text, bazarr_desired), encoding="utf-8")
                    os.replace(tmp, bazarr_yaml)
                    print("    [seed] Added missing auth.apikey to bazarr/config/config.yaml")
            elif existing != bazarr_desired:
                raise BootstrapError(
                    f"API key mismatch for bazarr: {bazarr_yaml} auth.apikey does not match BAZARR_API_KEY in .env.secrets (values hidden)."
                )
            else:
                print("    [ok]   bazarr/config/config.yaml auth.apikey matches BAZARR_API_KEY")


def step_prereqs(repo_root: Path = REPO_ROOT, *, dry_run: bool = False) -> None:
    """Ensure Docker network `proxy`, host directories for enabled services, and seeded API keys."""
    print("==> Checking prerequisites (network, directories, API key seeds)")
    cfg = parse_env_file(repo_root / ".env.config")
    sec = parse_env_file(repo_root / ".env.secrets")
    enabled = resolve_enabled_services(cfg)
    validate_service_dependencies(enabled)

    config_root = resolve_host_path(cfg["CONFIG_ROOT"], repo_root)

    # 1. External Docker network `proxy`
    net_res = run_cmd(["docker", "network", "inspect", "proxy"], capture=True, check=False)
    if net_res.returncode == 0:
        print("    [ok]   Docker network `proxy` exists")
    elif dry_run:
        print("    [plan] Would create Docker network `proxy`")
    else:
        run_cmd(["docker", "network", "create", "proxy"])
        print("    [new]  Created Docker network `proxy`")

    # 2. Host directories (scoped to enabled services)
    dirs_to_ensure: list[Path] = [config_root]
    for svc, subdirs in CONFIG_SUBDIRS_BY_SERVICE.items():
        if svc in enabled:
            dirs_to_ensure.extend(config_root / sub for sub in subdirs)
    if {"plex", "tdarr"} & enabled:
        dirs_to_ensure.append(Path(os.path.normpath(str(config_root / ".." / "transcode"))))

    if {"plex", "qbittorrent", "radarr", "sonarr", "bazarr", "tdarr", "sportarr", "site"} & enabled:
        media_root = resolve_host_path(cfg["MEDIA_ROOT"], repo_root)
        dirs_to_ensure.append(media_root)
        if {"plex", "radarr"} & enabled:
            dirs_to_ensure.append(media_root / "movies")
        if {"plex", "sonarr"} & enabled:
            dirs_to_ensure.append(media_root / "tv")
        if "sportarr" in enabled:
            dirs_to_ensure.append(media_root / "sports")
        if {"qbittorrent", "radarr", "sonarr", "sportarr"} & enabled:
            dirs_to_ensure.extend([media_root / "downloads", media_root / "downloads/incomplete"])
        if {"radarr", "sonarr", "maintainerr", "sportarr"} & enabled:
            dirs_to_ensure.append(media_root / ".trash")

    missing_dirs = [d for d in dirs_to_ensure if not d.exists()]
    if not missing_dirs:
        print(f"    [ok]   All {len(dirs_to_ensure)} config/transcode/media directories exist")
    elif dry_run:
        for d in missing_dirs:
            print(f"    [plan] Would create directory {d}")
    else:
        for d in missing_dirs:
            d.mkdir(parents=True, exist_ok=True)
        print(f"    [new]  Created {len(missing_dirs)} directory(ies)")

    if os.name == "posix" and not dry_run and "maintainerr" in enabled:
        try:
            puid = int(cfg["PUID"])
            pgid = int(cfg["PGID"])
            maintainerr_dir = config_root / "maintainerr"
            if maintainerr_dir.exists() and os.geteuid() == 0:
                os.chown(maintainerr_dir, puid, pgid)
        except (ValueError, PermissionError, AttributeError):
            pass

    # 3. API keys
    ensure_api_keys_seeded(config_root, sec, dry_run=dry_run, enabled_services=enabled)


def step_up(repo_root: Path = REPO_ROOT, *, dry_run: bool = False) -> None:
    """Start enabled core runtime services with both `.env.config` and `.env.secrets`."""
    enabled = _load_enabled_services_if_config(repo_root)
    plex_external = _load_plex_external_if_config(repo_root)
    services = _enabled_core_runtime_services(enabled, plex_external=plex_external)
    if not services:
        print("==> [skip] Starting core stack (no core runtime services enabled)")
        return
    cmd = [*COMPOSE_ENV_ARGS, *compose_profile_args(services), "up", "-d"]
    print(f"==> Starting enabled core stack ({', '.join(services)})")
    if dry_run:
        print(f"    [plan] Would run: {' '.join(cmd)}")
        return
    run_cmd(cmd, cwd=repo_root)


def _container_state(name: str) -> tuple[str, str]:
    proc = run_cmd(
        [
            "docker",
            "inspect",
            "-f",
            "{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}",
            name,
        ],
        capture=True,
        check=False,
    )
    if proc.returncode != 0:
        return ("missing", "")
    parts = proc.stdout.strip().split("|", 1)
    return (parts[0], parts[1] if len(parts) > 1 else "")


def _probe_http(url: str, ok_codes: tuple[int, ...], timeout_s: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
            return resp.status in ok_codes
    except urllib.error.HTTPError as exc:
        return exc.code in ok_codes
    except Exception:
        return False


def wait_for_services(
    *,
    services: Iterable[str] = CORE_SERVICES,
    endpoints: Sequence[tuple[str, str, tuple[int, ...]]] = READINESS_ENDPOINTS,
    timeout_s: int = 180,
    poll_s: float = 3.0,
) -> None:
    """Wait until target containers are running/healthy and HTTP endpoints respond."""
    deadline = time.monotonic() + timeout_s
    svc_list = tuple(services)
    ep_map = {name: (url, codes) for name, url, codes in endpoints}
    last_pending: list[str] = []

    while time.monotonic() < deadline:
        pending: list[str] = []
        for svc in svc_list:
            status, health = _container_state(svc)
            if status != "running":
                pending.append(f"{svc}(status={status})")
                continue
            if health and health != "healthy":
                pending.append(f"{svc}(health={health})")
                continue
            if svc in ep_map:
                url, codes = ep_map[svc]
                if not _probe_http(url, codes):
                    pending.append(f"{svc}(http-wait)")
        if not pending:
            print(f"    [ok]   All {len(svc_list)} core service(s) running and ready")
            return
        last_pending = pending
        time.sleep(poll_s)

    raise BootstrapError(
        f"Timed out after {timeout_s}s waiting for services: {', '.join(last_pending)}. "
        "Inspect logs with `docker logs <container> --tail 50`."
    )


def step_wait_healthy(repo_root: Path = REPO_ROOT, *, dry_run: bool = False, timeout_s: int = 180) -> None:
    """Wait for enabled core services to become healthy and accept HTTP requests."""
    enabled = _load_enabled_services_if_config(repo_root)
    plex_external = _load_plex_external_if_config(repo_root)
    services = _enabled_core_runtime_services(enabled, plex_external=plex_external)
    if not services and not ("plex" in enabled and plex_external):
        print("==> [skip] Waiting for core services (none enabled)")
        return
    print(f"==> Waiting for {len(services)} enabled container(s) to report healthy/ready")
    if dry_run:
        if services:
            print(f"    [plan] Would wait up to {timeout_s}s for: {', '.join(services)}")
        if "plex" in enabled and plex_external:
            print("    [plan] Would verify external Plex at http://localhost:32400/identity")
        return
    endpoints = tuple(ep for ep in READINESS_ENDPOINTS if ep[0] in enabled)
    if services:
        wait_for_services(services=services, endpoints=endpoints, timeout_s=timeout_s)
    if "plex" in enabled and plex_external:
        if not _probe_http("http://localhost:32400/identity", (200,), timeout_s=5.0):
            raise BootstrapError("External Plex is unreachable at http://localhost:32400/identity")
        print("    [ok]   External Plex responding at http://localhost:32400/identity")


def step_buildarr_apply(repo_root: Path = REPO_ROOT, *, dry_run: bool = False) -> None:
    """Run Buildarr one-shot config applier for enabled Arr/Prowlarr services."""
    enabled = _load_enabled_services_if_config(repo_root)
    active_arrs = [svc for svc in ("prowlarr", "radarr", "sonarr") if svc in enabled]
    if not active_arrs:
        print("==> [skip] Buildarr config (prowlarr, radarr, and sonarr all disabled)")
        return
    print(f"==> Applying Buildarr config ({', '.join(active_arrs)})")
    cmd = [*COMPOSE_ENV_ARGS, "--profile", "buildarr", "run", "--rm", "buildarr"]
    if dry_run:
        print(f"    [plan] Would run: {' '.join(cmd)}")
        return
    run_cmd(cmd, cwd=repo_root)


def step_bazarr_apply(
    repo_root: Path = REPO_ROOT,
    *,
    dry_run: bool = False,
    restart: bool = True,
) -> None:
    """Apply Bazarr settings and optionally restart Bazarr once."""
    enabled = _load_enabled_services_if_config(repo_root)
    if "bazarr" not in enabled:
        print("==> [skip] Bazarr config (BAZARR_ENABLED=false)")
        return
    print("==> Applying Bazarr config")
    py_applier = repo_root / "scripts" / "bazarr-apply.py"
    ps_applier = repo_root / "scripts" / "bazarr-apply.ps1"
    ps_exe = shutil.which("powershell") or shutil.which("pwsh")

    if py_applier.is_file():
        cmd = [sys.executable, str(py_applier)]
    elif sys.platform == "win32" and ps_applier.is_file() and ps_exe:
        cmd = [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_applier)]
    else:
        cmd = [*COMPOSE_ENV_ARGS, "--profile", "bazarr-config", "run", "--rm", "bazarr-config"]

    if dry_run:
        print(f"    [plan] Would run: {' '.join(cmd)}")
        if restart:
            print("    [plan] Would restart `bazarr` and wait for ping")
        return

    run_cmd(cmd, cwd=repo_root)
    if restart:
        print("    Restarting `bazarr` so updated settings reload...")
        run_cmd([*COMPOSE_ENV_ARGS, "--profile", "bazarr", "restart", "bazarr"], cwd=repo_root)
        wait_for_services(
            services=("bazarr",),
            endpoints=(("bazarr", "http://localhost:6767/api/system/ping", (200,)),),
            timeout_s=60,
            poll_s=2.0,
        )


def _overseerr_http(url: str, api_key: str, *, method: str = "GET", payload: dict | None = None) -> dict:
    headers = {"X-Api-Key": api_key, "Accept": "application/json"}
    data: bytes | None = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise BootstrapError(f"Overseerr {method} {url} failed (HTTP {exc.code}): {err_body}") from exc


def step_overseerr_apply(repo_root: Path = REPO_ROOT, *, dry_run: bool = False) -> None:
    """Apply Overseerr settings (main policy, Plex, enabled Arrs, initialized)."""
    enabled = _load_enabled_services_if_config(repo_root)
    if "overseerr" not in enabled:
        print("==> [skip] Overseerr config (OVERSEERR_ENABLED=false)")
        return
    print("==> Applying Overseerr config")
    py_applier = repo_root / "scripts" / "overseerr-apply.py"
    if py_applier.is_file():
        cmd = [sys.executable, str(py_applier)] + (["--dry-run"] if dry_run else [])
        run_cmd(cmd, cwd=repo_root)
        return

    cfg = parse_env_file(repo_root / ".env.config")
    config_root = resolve_host_path(cfg["CONFIG_ROOT"], repo_root)
    settings_file = config_root / "overseerr" / "settings.json"
    if not settings_file.is_file():
        print("    [skip] overseerr-apply: config/overseerr/settings.json not found yet")
        return

    settings = json.loads(settings_file.read_text(encoding="utf-8"))
    if not (settings.get("public") or {}).get("initialized"):
        print("    [skip] overseerr-apply: Overseerr setup wizard not yet completed (`initialized: false`)")
        return

    api_key = (settings.get("main") or {}).get("apiKey", "")
    if not api_key:
        raise BootstrapError("Overseerr settings.json is initialized but missing main.apiKey")

    fallback_host = f"overseerr.{cfg.get('DOMAIN', 'example.com').strip()}"
    app_host = cfg.get("PUBLIC_OVERSEERR_HOST", fallback_host).strip()
    desired = {
        "defaultPermissions": 160,
        "defaultQuotas": {
            "movie": {"quotaLimit": 10, "quotaDays": 7},
            "tv": {"quotaLimit": 5, "quotaDays": 7},
        },
        "applicationUrl": f"https://{app_host}",
    }

    base_url = "http://localhost:5055"
    if dry_run and not _probe_http(f"{base_url}/api/v1/status", (200,)):
        print("    [plan] Would verify/apply Overseerr default policy via POST /api/v1/settings/main")
        return

    current = _overseerr_http(f"{base_url}/api/v1/settings/main", api_key)
    diffs = {k: (current.get(k), v) for k, v in desired.items() if current.get(k) != v}
    if not diffs:
        print("    [ok]   Overseerr default policy already matches")
        return

    for k, (before, after) in diffs.items():
        print(f"    diff {k}: {before} -> {after}")
    if dry_run:
        print("    [plan] Would POST updated main settings to Overseerr")
        return

    body = {k: v for k, v in current.items() if k != "apiKey"}
    body.update(desired)
    _overseerr_http(f"{base_url}/api/v1/settings/main", api_key, method="POST", payload=body)

    after = _overseerr_http(f"{base_url}/api/v1/settings/main", api_key)
    for k, v in desired.items():
        if after.get(k) != v:
            raise BootstrapError(f"Overseerr read-back mismatch on `{k}`")
    print("    [ok]   Overseerr default policy applied and verified")


def step_plex_apply(repo_root: Path = REPO_ROOT, *, dry_run: bool = False) -> None:
    """Apply Plex preferences and seed missing libraries (cross-platform)."""
    enabled = _load_enabled_services_if_config(repo_root)
    if "plex" not in enabled:
        print("==> [skip] Plex config (PLEX_ENABLED=false)")
        return
    print("==> Applying Plex config")
    py_applier = repo_root / "scripts" / "plex-apply.py"
    if py_applier.is_file():
        cmd = [sys.executable, str(py_applier)] + (["--dry-run"] if dry_run else [])
        run_cmd(cmd, cwd=repo_root)
        return
    print("    [skip] plex-apply: scripts/plex-apply.py not found")


def step_maintainerr_apply(repo_root: Path = REPO_ROOT, *, dry_run: bool = False) -> None:
    """Apply Maintainerr settings, service links, and rule groups from maintainerr.yml."""
    enabled = _load_enabled_services_if_config(repo_root)
    if "maintainerr" not in enabled:
        print("==> [skip] Maintainerr config (MAINTAINERR_ENABLED=false)")
        return
    print("==> Applying Maintainerr config")
    py_applier = repo_root / "scripts" / "maintainerr-apply.py"
    if py_applier.is_file():
        cmd = [sys.executable, str(py_applier)] + (["--dry-run"] if dry_run else [])
        run_cmd(cmd, cwd=repo_root)
        return
    print("    [skip] maintainerr-apply: scripts/maintainerr-apply.py not found")


def step_edge_apply(
    repo_root: Path = REPO_ROOT,
    *,
    dry_run: bool = False,
    no_tunnel: bool = False,
) -> None:
    """Reconcile Cloudflare Tunnel, DNS, and Access when enabled and credentials are configured."""
    print("==> Reconciling Cloudflare Edge (`cloudflare-edge.yml`)")
    if no_tunnel:
        print("    [skip] edge-apply (--no-tunnel)")
        return
    enabled = _load_enabled_services_if_config(repo_root)
    if "cloudflared" not in enabled:
        print("    [skip] edge-apply (CLOUDFLARED_ENABLED=false)")
        return
    py_applier = repo_root / "scripts" / "cloudflare-edge.py"
    if not py_applier.is_file():
        print("    [skip] edge-apply: scripts/cloudflare-edge.py not found")
        return

    sec = parse_env_file(repo_root / ".env.secrets")
    api_token = os.environ.get("CLOUDFLARE_API_TOKEN") or sec.get("CLOUDFLARE_API_TOKEN", "")
    allow_email = os.environ.get("CLOUDFLARE_ACCESS_ALLOW_EMAIL") or sec.get("CLOUDFLARE_ACCESS_ALLOW_EMAIL", "")
    if is_placeholder(api_token) or is_placeholder(allow_email):
        print("    [skip] edge-apply (CLOUDFLARE_API_TOKEN or CLOUDFLARE_ACCESS_ALLOW_EMAIL not set)")
        return

    cmd = [sys.executable, str(py_applier), "--plan" if dry_run else "--apply"]
    run_cmd(cmd, cwd=repo_root)


def step_optional_applier(
    name: str,
    repo_root: Path = REPO_ROOT,
    *,
    dry_run: bool = False,
    skip_note: str,
) -> None:
    """Invoke `<name>.py` or `<name>.ps1` if present, else skip gracefully."""
    print(f"==> Running {name}")
    py_script = repo_root / "scripts" / f"{name}.py"
    ps_script = repo_root / "scripts" / f"{name}.ps1"
    ps_exe = shutil.which("powershell") or shutil.which("pwsh")

    if py_script.is_file():
        cmd = [sys.executable, str(py_script)] + (["--dry-run"] if dry_run else [])
        if dry_run:
            print(f"    [plan] Would run: {' '.join(cmd)}")
        else:
            run_cmd(cmd, cwd=repo_root)
        return

    if sys.platform == "win32" and ps_script.is_file() and ps_exe:
        cmd = [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_script)]
        if dry_run:
            print(f"    [plan] Would run: {' '.join(cmd)}")
        else:
            run_cmd(cmd, cwd=repo_root)
        return

    print(f"    [skip] {name}: not implemented yet ({skip_note})")


def step_tunnel_up(
    repo_root: Path = REPO_ROOT,
    *,
    dry_run: bool = False,
    no_tunnel: bool = False,
) -> None:
    """Start optional `site` (when SITE_ENABLED=true) and verify/start `cloudflared` (when enabled)."""
    print("==> Converging public edge (`site` / `cloudflared`)")
    cfg = parse_env_file(repo_root / ".env.config")
    sec = parse_env_file(repo_root / ".env.secrets")
    enabled = resolve_enabled_services(cfg)

    if "site" in enabled:
        config_root = resolve_host_path(cfg["CONFIG_ROOT"], repo_root)
        pages_dir = config_root / "site" / "pages"
        missing_pages = [name for name in ("index.html", "admin.html") if not (pages_dir / name).is_file()]
        if missing_pages:
            raise BootstrapError(
                f"SITE_ENABLED=true but missing {', '.join(missing_pages)} in {pages_dir}. "
                "Author/migrate your custom pages (see `station-admin-site` skill) or set SITE_ENABLED=false."
            )

        img_res = run_cmd(["docker", "image", "inspect", "orbital-media-station-site:latest"], capture=True, check=False)
        needs_build = img_res.returncode != 0
        if dry_run:
            if needs_build:
                print("    [plan] Would build `site` image (`orbital-media-station-site:latest` missing)")
            print("    [plan] Would ensure `site` is running")
        else:
            if needs_build:
                run_cmd([*COMPOSE_ENV_ARGS, "--profile", "site", "build", "site"], cwd=repo_root)
            run_cmd([*COMPOSE_ENV_ARGS, "--profile", "site", "up", "-d", "--no-deps", "site"], cwd=repo_root)
    else:
        print("    [skip] site (SITE_ENABLED=false; no custom UI configured)")

    if no_tunnel:
        print("    [skip] cloudflared (--no-tunnel)")
        return
    if "cloudflared" not in enabled:
        print("    [skip] cloudflared (CLOUDFLARED_ENABLED=false)")
        return

    token = sec.get("CLOUDFLARE_TUNNEL_TOKEN", "")
    if is_placeholder(token):
        print("    [skip] cloudflared (CLOUDFLARE_TUNNEL_TOKEN missing or placeholder)")
        return

    if dry_run:
        print("    [plan] Would execute `scripts/tunnel-up.sh`")
        return

    bash_exe = find_bash_with_docker()
    if bash_exe and (repo_root / "scripts" / "tunnel-up.sh").is_file():
        run_cmd([bash_exe, "scripts/tunnel-up.sh"], cwd=repo_root)
        return

    run_cmd([*COMPOSE_ENV_ARGS, "--profile", "cloudflared", "up", "-d", "--no-deps", "cloudflared"], cwd=repo_root)
    _verify_tunnel_python()


def _verify_tunnel_python(container: str = "cloudflared", wait_s: int = 20) -> None:
    """Cross-platform equivalent of `scripts/verify-tunnel-env.sh`."""
    status, _ = _container_state(container)
    if status != "running":
        raise BootstrapError(f"{container} container is '{status}', not running")

    env_res = run_cmd(
        ["docker", "inspect", "-f", "{{range .Config.Env}}{{println .}}{{end}}", container],
        capture=True,
    )
    token_len = 0
    for line in env_res.stdout.splitlines():
        if line.startswith("TUNNEL_TOKEN="):
            token_len = len(line.split("=", 1)[1].strip())
            break
    if token_len < 100:
        raise BootstrapError(
            f"TUNNEL_TOKEN in {container} is empty/too short (length {token_len}, expected >= 100)"
        )

    started = run_cmd(
        ["docker", "inspect", "-f", "{{.State.StartedAt}}", container],
        capture=True,
    ).stdout.strip()
    deadline = time.monotonic() + wait_s
    while True:
        logs = run_cmd(["docker", "logs", "--since", started, container], capture=True, check=False)
        combined = (logs.stdout or "") + (logs.stderr or "")
        conns = combined.count("Registered tunnel connection")
        if conns > 0:
            print(f"    [ok]   tunnel OK: {container} running, TUNNEL_TOKEN length {token_len}, {conns} connection(s) registered")
            return
        if time.monotonic() >= deadline:
            raise BootstrapError(
                f"No 'Registered tunnel connection' in {container} logs since {started} (token length {token_len})."
            )
        time.sleep(2)


def _selected_steps(
    only: Sequence[str],
    skip: Sequence[str],
    valid_steps: Sequence[str] = APPLY_STEPS,
) -> list[str]:
    valid = set(valid_steps)
    only_list = [s.strip() for item in only for s in item.split(",") if s.strip()]
    skip_set = {s.strip() for item in skip for s in item.split(",") if s.strip()}
    unknown = (set(only_list) | skip_set) - valid
    if unknown:
        raise BootstrapError(f"Unknown step(s): {', '.join(sorted(unknown))}. Valid: {', '.join(valid_steps)}")
    base = [s for s in valid_steps if s in only_list] if only_list else list(valid_steps)
    return [s for s in base if s not in skip_set]


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _http_json_get(url: str, *, headers: dict[str, str] | None = None, timeout_s: float = 10.0) -> tuple[int, Any]:
    req = urllib.request.Request(url, headers={"Accept": "application/json", **(headers or {})}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return int(resp.status), (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        return int(exc.code), None


def _probe_servarr_login(base_url: str, username: str, password: str, timeout_s: float = 10.0) -> tuple[bool, str]:
    opener = urllib.request.build_opener(_NoRedirectHandler())
    body = urllib.parse.urlencode({"username": username, "password": password}).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/login",
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            code = int(resp.status)
            loc = resp.headers.get("Location", "")
    except urllib.error.HTTPError as exc:
        code = int(exc.code)
        loc = exc.headers.get("Location", "") if exc.headers else ""
    if code in (301, 302, 303, 307) and "loginfailed" not in loc.lower():
        return True, "login ok"
    return False, f"forms login rejected (HTTP {code}, location={loc or '-'})"


def _qbit_opener(username: str, password: str, base_url: str = "http://localhost:8080", timeout_s: float = 10.0) -> tuple[bool, urllib.request.OpenerDirector | None, str]:
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    body = urllib.parse.urlencode({"username": username, "password": password}).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/v2/auth/login",
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Referer": base_url.rstrip("/"),
            "Origin": base_url.rstrip("/"),
        },
        method="POST",
    )
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            text = resp.read().decode("utf-8", errors="replace").strip()
            if resp.status in (200, 204) and text in ("", "Ok."):
                return True, opener, "login ok"
            return False, None, f"unexpected login response (HTTP {resp.status})"
    except urllib.error.HTTPError as exc:
        return False, None, f"login rejected (HTTP {exc.code})"


def _parse_buildarr_managed_names(yaml_text: str) -> dict[str, dict[str, set[str]]]:
    """Extract managed resource names from `buildarr.yml` without third-party PyYAML."""
    managed: dict[str, dict[str, set[str]]] = {
        "prowlarr": {"indexers": set(), "sync_profiles": set(), "applications": set()},
        "radarr": {"root_folders": set(), "quality_profiles": set(), "download_clients": set()},
        "sonarr": {"root_folders": set(), "quality_profiles": set(), "download_clients": set()},
    }
    stack: list[tuple[int, str]] = []
    for raw_line in yaml_text.splitlines():
        no_comment = re.sub(r"\s+#.*$", "", raw_line)
        if not no_comment.strip() or no_comment.strip() == "---":
            continue
        indent = len(no_comment) - len(no_comment.lstrip(" "))
        stripped = no_comment.strip()
        while stack and stack[-1][0] >= indent:
            stack.pop()

        path = [name for _, name in stack]
        if stripped.startswith("- "):
            val = stripped[2:].strip().strip('"').strip("'")
            if path == ["radarr", "settings", "media_management", "root_folders", "definitions"]:
                managed["radarr"]["root_folders"].add(val.rstrip("/") or "/")
            elif path == ["sonarr", "settings", "media_management", "root_folders"]:
                managed["sonarr"]["root_folders"].add(val.rstrip("/") or "/")
            continue

        if ":" not in stripped:
            continue
        key = stripped.split(":", 1)[0].strip().strip('"').strip("'")
        if path == ["prowlarr", "settings", "indexers", "indexers", "definitions"]:
            managed["prowlarr"]["indexers"].add(key)
        elif path == ["prowlarr", "settings", "apps", "sync_profiles", "definitions"]:
            managed["prowlarr"]["sync_profiles"].add(key)
        elif path == ["prowlarr", "settings", "apps", "applications", "definitions"]:
            managed["prowlarr"]["applications"].add(key)
        elif path == ["radarr", "settings", "profiles", "quality_profiles", "definitions"]:
            managed["radarr"]["quality_profiles"].add(key)
        elif path == ["radarr", "settings", "download_clients", "definitions"]:
            managed["radarr"]["download_clients"].add(key)
        elif path == ["sonarr", "settings", "profiles", "quality_profiles", "definitions"]:
            managed["sonarr"]["quality_profiles"].add(key)
        elif path == ["sonarr", "settings", "download_clients", "definitions"]:
            managed["sonarr"]["download_clients"].add(key)
        stack.append((indent, key))
    return managed


def check_secrets_parity(repo_root: Path = REPO_ROOT) -> tuple[int, list[str]]:
    """Verify on-disk config files and live auth for enabled services match `.env.secrets` (never prints secrets)."""
    cfg = parse_env_file(repo_root / ".env.config")
    sec = parse_env_file(repo_root / ".env.secrets")
    enabled = resolve_enabled_services(cfg)
    config_root = resolve_host_path(cfg["CONFIG_ROOT"], repo_root)
    drifts: list[str] = []

    # 1. On-disk Servarr config.xml & Bazarr config.yaml API keys
    for svc, secret_var in SERVARR_SERVICES.items():
        if svc not in enabled:
            continue
        desired = sec.get(secret_var, "").strip()
        if is_placeholder(desired):
            drifts.append(f"{svc}: {secret_var} missing/placeholder in .env.secrets")
            continue
        xml_path = config_root / svc / "config.xml"
        if not xml_path.is_file():
            drifts.append(f"{svc}: missing {xml_path}")
            continue
        try:
            root = ET.parse(xml_path).getroot()
        except ET.ParseError as exc:
            raise BootstrapError(f"Failed to parse {xml_path}: {exc}") from exc
        existing = (root.findtext("ApiKey") or "").strip()
        if existing != desired:
            drifts.append(f"{svc}: {xml_path.name} <ApiKey> differs from {secret_var}")
        else:
            print(f"    [ok]   {svc}/config.xml ApiKey matches {secret_var}")

    bazarr_desired = sec.get("BAZARR_API_KEY", "").strip()
    if "bazarr" in enabled:
        bazarr_yaml = config_root / "bazarr" / "config" / "config.yaml"
        if is_placeholder(bazarr_desired):
            drifts.append("bazarr: BAZARR_API_KEY missing/placeholder in .env.secrets")
        elif not bazarr_yaml.is_file():
            drifts.append(f"bazarr: missing {bazarr_yaml}")
        else:
            existing_bz = (_extract_yaml_auth_apikey(bazarr_yaml.read_text(encoding="utf-8-sig")) or "").strip()
            if existing_bz != bazarr_desired:
                drifts.append("bazarr: config.yaml auth.apikey differs from BAZARR_API_KEY")
            else:
                print("    [ok]   bazarr/config/config.yaml auth.apikey matches BAZARR_API_KEY")

    # 2. Live API key acceptance + forms login parity
    arr_specs = (
        ("prowlarr", "http://localhost:9696", "/api/v1/system/status", "PROWLARR_API_KEY", "PROWLARR_AUTH_USERNAME", "PROWLARR_AUTH_PASSWORD"),
        ("radarr", "http://localhost:7878", "/api/v3/system/status", "RADARR_API_KEY", "RADARR_AUTH_USERNAME", "RADARR_AUTH_PASSWORD"),
        ("sonarr", "http://localhost:8989", "/api/v3/system/status", "SONARR_API_KEY", "SONARR_AUTH_USERNAME", "SONARR_AUTH_PASSWORD"),
    )
    for svc, base_url, status_path, key_var, user_var, pass_var in arr_specs:
        if svc not in enabled:
            continue
        api_key = sec.get(key_var, "").strip()
        if not is_placeholder(api_key):
            try:
                code, _ = _http_json_get(f"{base_url}{status_path}", headers={"X-Api-Key": api_key})
                if code == 200:
                    print(f"    [ok]   {svc} live API accepted {key_var}")
                else:
                    drifts.append(f"{svc}: live API rejected {key_var} (HTTP {code})")
            except urllib.error.URLError as exc:
                raise BootstrapError(f"{svc} unreachable at {base_url}: {exc.reason}") from exc

        auth_user = sec.get(user_var, "").strip()
        auth_pass = sec.get(pass_var, "").strip()
        if not is_placeholder(auth_user) and not is_placeholder(auth_pass):
            try:
                ok_login, detail = _probe_servarr_login(base_url, auth_user, auth_pass)
                if ok_login:
                    print(f"    [ok]   {svc} forms login matches {user_var}/{pass_var}")
                else:
                    drifts.append(f"{svc}: {detail} for {user_var}/{pass_var}")
            except urllib.error.URLError as exc:
                raise BootstrapError(f"{svc} login probe unreachable at {base_url}: {exc.reason}") from exc

    if "bazarr" in enabled and not is_placeholder(bazarr_desired):
        try:
            code, _ = _http_json_get("http://localhost:6767/api/system/ping", headers={"X-API-KEY": bazarr_desired})
            if code == 200:
                print("    [ok]   bazarr live API accepted BAZARR_API_KEY")
            else:
                drifts.append(f"bazarr: live API rejected BAZARR_API_KEY (HTTP {code})")
        except urllib.error.URLError as exc:
            raise BootstrapError(f"bazarr unreachable at http://localhost:6767: {exc.reason}") from exc

    # 3. qBittorrent live login parity
    if "qbittorrent" in enabled:
        qbt_user = sec.get("QBITTORRENT_USERNAME", "").strip()
        qbt_pass = sec.get("QBITTORRENT_PASSWORD", "").strip()
        if is_placeholder(qbt_user) or is_placeholder(qbt_pass):
            drifts.append("qbittorrent: QBITTORRENT_USERNAME or QBITTORRENT_PASSWORD missing/placeholder")
        else:
            try:
                ok_qbt, _, qbt_detail = _qbit_opener(qbt_user, qbt_pass)
                if ok_qbt:
                    print("    [ok]   qbittorrent live login matches QBITTORRENT_USERNAME/QBITTORRENT_PASSWORD")
                else:
                    drifts.append(f"qbittorrent: {qbt_detail}")
            except urllib.error.URLError as exc:
                raise BootstrapError(f"qbittorrent unreachable at http://localhost:8080: {exc.reason}") from exc

    # 4. Overseerr settings.json API key live check (when enabled & initialized)
    if "overseerr" in enabled:
        ov_settings = config_root / "overseerr" / "settings.json"
        if ov_settings.is_file():
            try:
                ov_data = json.loads(ov_settings.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise BootstrapError(f"Invalid JSON in {ov_settings}: {exc}") from exc
            if (ov_data.get("public") or {}).get("initialized"):
                ov_key = ((ov_data.get("main") or {}).get("apiKey") or "").strip()
                if not ov_key:
                    drifts.append("overseerr: initialized but missing main.apiKey in settings.json")
                else:
                    try:
                        code, _ = _http_json_get("http://localhost:5055/api/v1/settings/main", headers={"X-Api-Key": ov_key})
                        if code == 200:
                            print("    [ok]   overseerr live API accepted settings.json main.apiKey")
                        else:
                            drifts.append(f"overseerr: live API rejected main.apiKey (HTTP {code})")
                    except urllib.error.URLError as exc:
                        raise BootstrapError(f"overseerr unreachable at http://localhost:5055: {exc.reason}") from exc

    # 5. Optional Plex tokens (when enabled & set in .env.secrets)
    if "plex" in enabled:
        admin_tok = sec.get("PLEX_ADMIN_TOKEN", "").strip()
        admin_ok = False
        if not is_placeholder(admin_tok):
            try:
                code, _ = _http_json_get("http://localhost:32400/library/sections", headers={"X-Plex-Token": admin_tok})
                if code == 200:
                    admin_ok = True
                    print("    [ok]   plex live API accepted PLEX_ADMIN_TOKEN")
                else:
                    drifts.append(f"plex: live API rejected PLEX_ADMIN_TOKEN (HTTP {code})")
            except urllib.error.URLError as exc:
                raise BootstrapError(f"plex unreachable at http://localhost:32400: {exc.reason}") from exc

        local_tok = sec.get("PLEX_LOCAL_TOKEN", "").strip()
        if not is_placeholder(local_tok):
            try:
                code, _ = _http_json_get("http://localhost:32400/library/sections", headers={"X-Plex-Token": local_tok})
                if code == 200:
                    print("    [ok]   plex live API accepted PLEX_LOCAL_TOKEN")
                elif admin_ok:
                    print(f"    [info] plex: PLEX_LOCAL_TOKEN returned HTTP {code} (expected on claimed server; PLEX_ADMIN_TOKEN active)")
                else:
                    drifts.append(f"plex: live API rejected PLEX_LOCAL_TOKEN (HTTP {code})")
            except urllib.error.URLError as exc:
                raise BootstrapError(f"plex unreachable at http://localhost:32400: {exc.reason}") from exc

    for d in drifts:
        print(f"    [diff] {d}")
    return (EXIT_DRIFT if drifts else EXIT_OK), drifts


def check_qbit_drift(repo_root: Path = REPO_ROOT) -> tuple[int, list[str], list[str]]:
    """Read-only check of qBittorrent preferences, tun0 bind, and categories."""
    sec = parse_env_file(repo_root / ".env.secrets")
    qbt_user = sec.get("QBITTORRENT_USERNAME", "").strip()
    qbt_pass = sec.get("QBITTORRENT_PASSWORD", "").strip()
    if is_placeholder(qbt_user) or is_placeholder(qbt_pass):
        raise BootstrapError("QBITTORRENT_USERNAME / QBITTORRENT_PASSWORD missing in .env.secrets")

    try:
        ok_qbt, opener, detail = _qbit_opener(qbt_user, qbt_pass)
    except urllib.error.URLError as exc:
        raise BootstrapError(f"qbittorrent unreachable at http://localhost:8080: {exc.reason}") from exc
    if not ok_qbt or opener is None:
        print(f"    [diff] qbittorrent auth failed: {detail}")
        return EXIT_DRIFT, [f"auth: {detail}"], []

    with opener.open("http://localhost:8080/api/v2/app/preferences", timeout=10) as resp:
        prefs = json.loads(resp.read().decode("utf-8"))
    with opener.open("http://localhost:8080/api/v2/torrents/categories", timeout=10) as resp:
        cats = json.loads(resp.read().decode("utf-8"))

    desired_prefs = {
        "current_network_interface": "tun0",
        "save_path": "/media/downloads",
        "temp_path": "/media/downloads/incomplete",
        "max_ratio": 0,
        "max_ratio_enabled": True,
        "max_ratio_act": 0,
        "listen_port": 8694,
        "web_ui_username": qbt_user,
        "queueing_enabled": True,
        "max_active_downloads": 6,
        "max_active_uploads": 3,
        "max_active_torrents": 9,
        "max_active_checking_torrents": 1,
        "dont_count_slow_torrents": True,
        "max_connec": 400,
        "max_connec_per_torrent": 75,
    }
    diffs: list[str] = []
    for k, exp in desired_prefs.items():
        actual = prefs.get(k)
        if actual != exp:
            diffs.append(f"prefs.{k}: {actual!r} -> {exp!r}")

    cat_names = set(cats.keys()) if isinstance(cats, dict) else set()
    for req_cat in ("movies", "tv"):
        if req_cat not in cat_names:
            diffs.append(f"categories.{req_cat}: <missing> -> create")

    unmanaged = [f"qbittorrent.categories: `{c}`" for c in sorted(cat_names - {"movies", "tv"})]
    for d in diffs:
        print(f"    [diff] qbittorrent {d}")
    for u in unmanaged:
        print(f"    [warn] Unmanaged {u}")
    if not diffs:
        print("    [ok]   qbittorrent preferences (tun0, paths, ratio, port) and categories match")
    return (EXIT_DRIFT if diffs else EXIT_OK), diffs, unmanaged


BUILTIN_QUALITY_PROFILES: dict[str, set[str]] = {
    "radarr": set(),
    "sonarr": set(),
}


def audit_buildarr_unmanaged(repo_root: Path = REPO_ROOT) -> list[str]:
    """Detect extra UI-added Arr/Prowlarr items under `delete_unmanaged: false` sections."""
    yml_path = repo_root / "buildarr.yml"
    if not yml_path.is_file():
        return []
    sec = parse_env_file(repo_root / ".env.secrets")
    enabled = _load_enabled_services_if_config(repo_root)
    managed = _parse_buildarr_managed_names(yml_path.read_text(encoding="utf-8"))
    if "radarr" not in enabled:
        managed["prowlarr"]["applications"].discard("Radarr")
    if "sonarr" not in enabled:
        managed["prowlarr"]["applications"].discard("Sonarr")
    if "qbittorrent" not in enabled:
        managed["radarr"]["download_clients"].discard("qBittorrent")
        managed["sonarr"]["download_clients"].discard("qBittorrent")
    unmanaged: list[str] = []

    endpoints = (
        ("prowlarr", "indexers", "http://localhost:9696/api/v1/indexer", "PROWLARR_API_KEY", "name"),
        ("prowlarr", "sync_profiles", "http://localhost:9696/api/v1/syncprofile", "PROWLARR_API_KEY", "name"),
        ("prowlarr", "applications", "http://localhost:9696/api/v1/applications", "PROWLARR_API_KEY", "name"),
        ("radarr", "root_folders", "http://localhost:7878/api/v3/rootfolder", "RADARR_API_KEY", "path"),
        ("radarr", "quality_profiles", "http://localhost:7878/api/v3/qualityprofile", "RADARR_API_KEY", "name"),
        ("radarr", "download_clients", "http://localhost:7878/api/v3/downloadclient", "RADARR_API_KEY", "name"),
        ("sonarr", "root_folders", "http://localhost:8989/api/v3/rootfolder", "SONARR_API_KEY", "path"),
        ("sonarr", "quality_profiles", "http://localhost:8989/api/v3/qualityprofile", "SONARR_API_KEY", "name"),
        ("sonarr", "download_clients", "http://localhost:8989/api/v3/downloadclient", "SONARR_API_KEY", "name"),
    )
    for svc, resource, url, key_var, field in endpoints:
        if svc not in enabled:
            continue
        api_key = sec.get(key_var, "").strip()
        if is_placeholder(api_key):
            continue
        try:
            code, items = _http_json_get(url, headers={"X-Api-Key": api_key})
        except urllib.error.URLError:
            continue
        if code != 200 or not isinstance(items, list):
            continue
        expected = set(managed[svc][resource])
        if resource == "quality_profiles":
            expected |= BUILTIN_QUALITY_PROFILES.get(svc, set())
        for item in items:
            if not isinstance(item, dict):
                continue
            val = str(item.get(field) or "")
            if resource == "root_folders":
                val = val.rstrip("/") or "/"
            if val and val not in expected:
                msg = f"{svc}.{resource}: `{val}`"
                unmanaged.append(msg)
                print(f"    [warn] Unmanaged {msg}")
    return unmanaged


def audit_plex_unmanaged(repo_root: Path = REPO_ROOT) -> list[str]:
    """Detect extra Plex libraries beyond the declarative Movies/TV baseline."""
    cfg = parse_env_file(repo_root / ".env.config")
    sec = parse_env_file(repo_root / ".env.secrets")
    token = sec.get("PLEX_ADMIN_TOKEN", "").strip()
    if is_placeholder(token):
        prefs_path = resolve_host_path(cfg["CONFIG_ROOT"], repo_root) / "plex" / "Library" / "Application Support" / "Plex Media Server" / "Preferences.xml"
        if prefs_path.is_file():
            try:
                token = (ET.parse(prefs_path).getroot().attrib.get("PlexOnlineToken") or "").strip()
            except ET.ParseError:
                token = ""
    if is_placeholder(token) and os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Plex, Inc.\Plex Media Server") as key:
                val, _ = winreg.QueryValueEx(key, "PlexOnlineToken")
                token = str(val or "").strip()
        except OSError:
            token = ""
    if is_placeholder(token):
        token = sec.get("PLEX_LOCAL_TOKEN", "").strip()
    if is_placeholder(token):
        return []
    try:
        code, data = _http_json_get("http://localhost:32400/library/sections", headers={"X-Plex-Token": token})
    except urllib.error.URLError:
        return []
    if code != 200 or not isinstance(data, dict):
        return []
    dirs = (data.get("MediaContainer") or {}).get("Directory") or []
    unmanaged: list[str] = []
    for d in dirs:
        title = str((d or {}).get("title") or "")
        if title and title not in ("Movies", "TV"):
            msg = f"plex.libraries: `{title}`"
            unmanaged.append(msg)
            print(f"    [warn] Unmanaged {msg}")
    return unmanaged


def _run_subprocess_check(cmd: Sequence[str], *, cwd: Path = REPO_ROOT, extra_env: dict[str, str] | None = None, quiet: bool = False) -> tuple[int, list[str]]:
    env = None
    if extra_env:
        env = dict(os.environ)
        env.update(extra_env)
    proc = subprocess.run(
        list(cmd),
        cwd=str(cwd),
        capture_output=quiet,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    warns: list[str] = []
    if quiet:
        for ln in ((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines():
            if "[warn]" in ln.lower():
                warns.append(ln.strip())
    return int(proc.returncode), warns


def cmd_drift(
    *,
    repo_root: Path = REPO_ROOT,
    strict: bool = False,
    json_output: bool = False,
    no_tunnel: bool = False,
    only: Sequence[str] = (),
    skip: Sequence[str] = (),
) -> int:
    """Run non-destructive drift detection across env, secrets, appliers, and edge."""
    steps = _selected_steps(only, skip, valid_steps=DRIFT_STEPS)
    results: list[dict[str, Any]] = []
    all_unmanaged: list[str] = []
    has_error = False
    has_drift = False

    def _emit_step(step_id: str, rc: int, *, unmanaged: Sequence[str] = (), note: str = "") -> None:
        nonlocal has_error, has_drift
        if rc == EXIT_ERROR:
            has_error = True
            status = "error"
        elif rc == EXIT_DRIFT:
            has_drift = True
            status = "drift"
        else:
            status = "in_sync"
        all_unmanaged.extend(unmanaged)
        entry: dict[str, Any] = {"step": step_id, "status": status, "exitCode": rc}
        if note:
            entry["note"] = note
        if unmanaged:
            entry["unmanaged"] = list(unmanaged)
        results.append(entry)

    sink = io.StringIO() if json_output else sys.stdout
    with contextlib.redirect_stdout(sink):
        cmd_doctor(repo_root, quiet_ok=True)
        enabled = _load_enabled_services_if_config(repo_root)
        print("==> Media Station drift check" + (" (strict)" if strict else ""))
        print(f"    Steps: {', '.join(steps)}")

        for step in steps:
            print(f"==> [{step}]")
            try:
                if step == "env-check":
                    step_env_check(repo_root, dry_run=True, capture=json_output)
                    _emit_step(step, EXIT_OK)
                elif step == "tunnel-check":
                    if no_tunnel:
                        print("    [skip] tunnel-check (--no-tunnel)")
                        _emit_step(step, EXIT_OK, note="skipped (--no-tunnel)")
                        continue
                    if "cloudflared" not in enabled:
                        print("    [skip] tunnel-check (CLOUDFLARED_ENABLED=false)")
                        _emit_step(step, EXIT_OK, note="skipped (cloudflared disabled)")
                        continue
                    sec = parse_env_file(repo_root / ".env.secrets")
                    if is_placeholder(sec.get("CLOUDFLARE_TUNNEL_TOKEN")):
                        print("    [skip] tunnel-check (CLOUDFLARE_TUNNEL_TOKEN not set)")
                        _emit_step(step, EXIT_OK, note="skipped (token unset)")
                        continue
                    # Run `docker compose config` with all stack/secret env vars stripped from caller env
                    # to prove `.env.config` + `.env.secrets` alone supply every interpolated variable.
                    keep_keys = {
                        "PATH", "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
                        "SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "TEMP", "TMP",
                        "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA",
                        "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH",
                    }
                    clean_env = {k: v for k, v in os.environ.items() if k.upper() in keep_keys}
                    cfg_proc = run_cmd(
                        [*COMPOSE_ENV_ARGS, "--profile", "cloudflared", "config"],
                        cwd=repo_root,
                        capture=True,
                        check=False,
                        env=clean_env,
                    )
                    if cfg_proc.returncode != 0:
                        raise BootstrapError(
                            f"Clean-env compose config failed (exit {cfg_proc.returncode}): {(cfg_proc.stderr or '').strip()}"
                        )
                    if "variable is not set" in (cfg_proc.stderr or ""):
                        raise BootstrapError("Clean-env compose config reported unset variable warning(s)")
                    tok_match = re.search(r"^\s*TUNNEL_TOKEN:\s*(.+)$", cfg_proc.stdout or "", flags=re.MULTILINE)
                    tok_len = len(tok_match.group(1).strip().strip('"').strip("'")) if tok_match else 0
                    if tok_len < 100:
                        raise BootstrapError(f"Clean-env TUNNEL_TOKEN length {tok_len}, expected >= 100")
                    print(f"    [ok]   clean-env compose interpolation OK (TUNNEL_TOKEN length {tok_len}, 0 warnings)")
                    _verify_tunnel_python(wait_s=2)
                    _emit_step(step, EXIT_OK)
                elif step == "secrets-parity":
                    rc, _ = check_secrets_parity(repo_root)
                    _emit_step(step, rc)
                elif step == "buildarr":
                    if not ({"prowlarr", "radarr", "sonarr"} & enabled):
                        print("    [skip] buildarr (prowlarr, radarr, and sonarr all disabled)")
                        _emit_step(step, EXIT_OK, note="skipped (disabled)")
                        continue
                    rc, _ = _run_subprocess_check(
                        [*COMPOSE_ENV_ARGS, "--profile", "buildarr", "run", "--rm", "--no-deps", "-e", "BUILDARR_DRY_RUN=1", "buildarr"],
                        cwd=repo_root,
                        quiet=json_output,
                    )
                    unmanaged = audit_buildarr_unmanaged(repo_root)
                    if rc not in (EXIT_OK, EXIT_DRIFT):
                        rc = EXIT_ERROR
                    elif strict and unmanaged and rc == EXIT_OK:
                        rc = EXIT_DRIFT
                    _emit_step(step, rc, unmanaged=unmanaged)
                elif step == "bazarr":
                    if "bazarr" not in enabled:
                        print("    [skip] bazarr (BAZARR_ENABLED=false)")
                        _emit_step(step, EXIT_OK, note="skipped (disabled)")
                        continue
                    rc, _ = _run_subprocess_check(
                        [sys.executable, str(repo_root / "scripts" / "bazarr-apply.py"), "--dry-run", "--check"],
                        cwd=repo_root,
                        quiet=json_output,
                    )
                    _emit_step(step, rc if rc in (EXIT_OK, EXIT_DRIFT) else EXIT_ERROR)
                elif step == "qbittorrent":
                    if "qbittorrent" not in enabled:
                        print("    [skip] qbittorrent (QBITTORRENT_ENABLED=false)")
                        _emit_step(step, EXIT_OK, note="skipped (disabled)")
                        continue
                    rc, _, unmanaged = check_qbit_drift(repo_root)
                    if strict and unmanaged and rc == EXIT_OK:
                        rc = EXIT_DRIFT
                    _emit_step(step, rc, unmanaged=unmanaged)
                elif step == "overseerr":
                    if "overseerr" not in enabled:
                        print("    [skip] overseerr (OVERSEERR_ENABLED=false)")
                        _emit_step(step, EXIT_OK, note="skipped (disabled)")
                        continue
                    rc, _ = _run_subprocess_check(
                        [sys.executable, str(repo_root / "scripts" / "overseerr-apply.py"), "--dry-run", "--check"],
                        cwd=repo_root,
                        quiet=json_output,
                    )
                    _emit_step(step, rc if rc in (EXIT_OK, EXIT_DRIFT) else EXIT_ERROR)
                elif step == "plex":
                    if "plex" not in enabled:
                        print("    [skip] plex (PLEX_ENABLED=false)")
                        _emit_step(step, EXIT_OK, note="skipped (disabled)")
                        continue
                    rc, _ = _run_subprocess_check(
                        [sys.executable, str(repo_root / "scripts" / "plex-apply.py"), "--dry-run", "--check"],
                        cwd=repo_root,
                        quiet=json_output,
                    )
                    unmanaged = audit_plex_unmanaged(repo_root)
                    if rc not in (EXIT_OK, EXIT_DRIFT):
                        rc = EXIT_ERROR
                    elif strict and unmanaged and rc == EXIT_OK:
                        rc = EXIT_DRIFT
                    _emit_step(step, rc, unmanaged=unmanaged)
                elif step == "maintainerr":
                    if "maintainerr" not in enabled:
                        print("    [skip] maintainerr (MAINTAINERR_ENABLED=false)")
                        _emit_step(step, EXIT_OK, note="skipped (disabled)")
                        continue
                    cmd = [sys.executable, str(repo_root / "scripts" / "maintainerr-apply.py"), "--dry-run", "--check"]
                    if strict:
                        cmd.append("--strict")
                    rc, warns = _run_subprocess_check(cmd, cwd=repo_root, quiet=json_output)
                    _emit_step(step, rc if rc in (EXIT_OK, EXIT_DRIFT) else EXIT_ERROR, unmanaged=warns)
                elif step == "edge":
                    if no_tunnel:
                        print("    [skip] edge (--no-tunnel)")
                        _emit_step(step, EXIT_OK, note="skipped (--no-tunnel)")
                        continue
                    if "cloudflared" not in enabled:
                        print("    [skip] edge (CLOUDFLARED_ENABLED=false)")
                        _emit_step(step, EXIT_OK, note="skipped (cloudflared disabled)")
                        continue
                    sec = parse_env_file(repo_root / ".env.secrets")
                    api_tok = os.environ.get("CLOUDFLARE_API_TOKEN") or sec.get("CLOUDFLARE_API_TOKEN", "")
                    allow_em = os.environ.get("CLOUDFLARE_ACCESS_ALLOW_EMAIL") or sec.get("CLOUDFLARE_ACCESS_ALLOW_EMAIL", "")
                    if is_placeholder(api_tok) or is_placeholder(allow_em):
                        print("    [skip] edge (CLOUDFLARE_API_TOKEN or CLOUDFLARE_ACCESS_ALLOW_EMAIL not set)")
                        _emit_step(step, EXIT_OK, note="skipped (edge creds unset)")
                        continue
                    cmd = [sys.executable, str(repo_root / "scripts" / "cloudflare-edge.py"), "--plan", "--check"]
                    if strict:
                        cmd.append("--strict")
                    rc, warns = _run_subprocess_check(cmd, cwd=repo_root, quiet=json_output)
                    _emit_step(step, rc if rc in (EXIT_OK, EXIT_DRIFT) else EXIT_ERROR, unmanaged=warns)
            except BootstrapError as exc:
                print(f"    ERROR: {exc}", file=sys.stderr)
                _emit_step(step, EXIT_ERROR, note=str(exc))

        final_rc = EXIT_ERROR if has_error else (EXIT_DRIFT if has_drift else EXIT_OK)
        if not has_error and strict and all_unmanaged and final_rc == EXIT_OK:
            final_rc = EXIT_DRIFT
        summary_label = {EXIT_OK: "IN SYNC", EXIT_DRIFT: "DRIFT DETECTED", EXIT_ERROR: "ERROR"}[final_rc]
        print(f"==> Drift summary: {summary_label} (exit {final_rc}, unmanaged warnings={len(all_unmanaged)})")

    if json_output:
        payload = {
            "status": {EXIT_OK: "in_sync", EXIT_DRIFT: "drift", EXIT_ERROR: "error"}[final_rc],
            "exitCode": final_rc,
            "strict": strict,
            "checkedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "checks": results,
            "unmanaged": all_unmanaged,
        }
        print(json.dumps(payload, indent=2))
    return final_rc


EXPORT_TARGETS = ("all", "buildarr", "prowlarr", "radarr", "sonarr", "maintainerr", "edge", "cloudflare")


def cmd_export(*, target: str = "all", repo_root: Path = REPO_ROOT) -> int:
    """Export live Buildarr, Maintainerr, or Cloudflare Edge config (secrets redacted/templated)."""
    norm = (target or "all").strip().lower()
    if norm not in EXPORT_TARGETS:
        raise BootstrapError(f"Unknown export target '{target}'. Valid: {', '.join(EXPORT_TARGETS)}")

    enabled = _load_enabled_services_if_config(repo_root)

    if norm in ("buildarr", "prowlarr", "radarr", "sonarr"):
        b_target = "all" if norm == "buildarr" else norm
        run_cmd(
            [*COMPOSE_ENV_ARGS, "--profile", "buildarr", "run", "--rm", "--no-deps", "-e", f"BUILDARR_EXPORT={b_target}", "buildarr"],
            cwd=repo_root,
        )
        return EXIT_OK

    if norm == "maintainerr":
        run_cmd([sys.executable, str(repo_root / "scripts" / "maintainerr-apply.py"), "--export"], cwd=repo_root)
        return EXIT_OK

    if norm in ("edge", "cloudflare"):
        run_cmd([sys.executable, str(repo_root / "scripts" / "cloudflare-edge.py"), "--export"], cwd=repo_root)
        return EXIT_OK

    # norm == "all"
    if {"prowlarr", "radarr", "sonarr"} & enabled:
        print("# ===========================================================================")
        print("# 1/3 Buildarr (prowlarr, radarr, sonarr)")
        print("# ===========================================================================")
        run_cmd(
            [*COMPOSE_ENV_ARGS, "--profile", "buildarr", "run", "--rm", "--no-deps", "-e", "BUILDARR_EXPORT=all", "buildarr"],
            cwd=repo_root,
        )
    else:
        print("# [skip] Buildarr export: prowlarr, radarr, and sonarr all disabled", file=sys.stderr)

    if "maintainerr" in enabled:
        print("")
        print("# ===========================================================================")
        print("# 2/3 Maintainerr (maintainerr.yml)")
        print("# ===========================================================================")
        run_cmd([sys.executable, str(repo_root / "scripts" / "maintainerr-apply.py"), "--export"], cwd=repo_root)
    else:
        print("\n# [skip] Maintainerr export: MAINTAINERR_ENABLED=false", file=sys.stderr)

    sec = parse_env_file(repo_root / ".env.secrets")
    api_tok = os.environ.get("CLOUDFLARE_API_TOKEN") or sec.get("CLOUDFLARE_API_TOKEN", "")
    if "cloudflared" in enabled and not is_placeholder(api_tok):
        print("")
        print("# ===========================================================================")
        print("# 3/3 Cloudflare Edge (cloudflare-edge.yml)")
        print("# ===========================================================================")
        run_cmd([sys.executable, str(repo_root / "scripts" / "cloudflare-edge.py"), "--export"], cwd=repo_root)
    elif "cloudflared" not in enabled:
        print("\n# [skip] Cloudflare Edge export: CLOUDFLARED_ENABLED=false", file=sys.stderr)
    else:
        print("\n# [skip] Cloudflare Edge export: CLOUDFLARE_API_TOKEN not set", file=sys.stderr)
    return EXIT_OK


def cmd_compose(
    *,
    compose_args: Sequence[str],
    repo_root: Path = REPO_ROOT,
) -> int:
    """Run `docker compose` scoped to active core service profiles from `.env.config`."""
    if not compose_args:
        raise BootstrapError("No docker compose subcommand provided.")
    subcmd = compose_args[0].lower()
    env_args: list[str] = ["docker", "compose", "--env-file", ".env.config"]
    if (repo_root / ".env.secrets").is_file():
        env_args.extend(["--env-file", ".env.secrets"])

    if subcmd == "down":
        profiles = list(ALL_SERVICES)
    else:
        enabled = _load_enabled_services_if_config(repo_root)
        profiles = _enabled_core_runtime_services(
            enabled,
            plex_external=_load_plex_external_if_config(repo_root),
        )
        if not profiles:
            print(f"==> [skip] docker compose {' '.join(compose_args)} (no core runtime services enabled)")
            return EXIT_OK

    cmd = [*env_args, *compose_profile_args(profiles), *compose_args]
    run_cmd(cmd, cwd=repo_root)
    return EXIT_OK


def cmd_bootstrap(*, repo_root: Path = REPO_ROOT, dry_run: bool = False, skip_check: bool = False, timeout_s: int = 180) -> int:
    """Run fresh-host prerequisites, seed API keys, bring up core stack, and wait healthy."""
    cmd_doctor(repo_root, quiet_ok=True)
    if not skip_check:
        step_env_check(repo_root, dry_run=dry_run)
    step_prereqs(repo_root, dry_run=dry_run)
    step_up(repo_root, dry_run=dry_run)
    step_wait_healthy(dry_run=dry_run, timeout_s=timeout_s)
    print("==> Bootstrap complete" + (" (dry-run)" if dry_run else ""))
    return 0


def cmd_apply(
    *,
    repo_root: Path = REPO_ROOT,
    dry_run: bool = False,
    skip_check: bool = False,
    no_tunnel: bool = False,
    no_restart: bool = False,
    only: Sequence[str] = (),
    skip: Sequence[str] = (),
    timeout_s: int = 180,
) -> int:
    """Run the full idempotent stack convergence pipeline."""
    cmd_doctor(repo_root, quiet_ok=True)
    enabled = _load_enabled_services_if_config(repo_root)
    steps = _selected_steps(only, skip)
    if skip_check and "env-check" in steps:
        steps.remove("env-check")

    print("==> Media Station apply" + (" (DRY RUN)" if dry_run else ""))
    print(f"    Steps: {', '.join(steps)}")

    for step in steps:
        if step == "env-check":
            step_env_check(repo_root, dry_run=dry_run)
        elif step == "prereqs":
            step_prereqs(repo_root, dry_run=dry_run)
        elif step == "up":
            step_up(repo_root, dry_run=dry_run)
        elif step == "wait-healthy":
            step_wait_healthy(repo_root, dry_run=dry_run, timeout_s=timeout_s)
        elif step == "buildarr-apply":
            step_buildarr_apply(repo_root, dry_run=dry_run)
        elif step == "bazarr-apply":
            step_bazarr_apply(repo_root, dry_run=dry_run, restart=not no_restart)
        elif step == "qbit-apply":
            if "qbittorrent" not in enabled:
                print("==> [skip] qbit-apply (QBITTORRENT_ENABLED=false)")
            else:
                step_optional_applier(
                    "qbit-apply",
                    repo_root,
                    dry_run=dry_run,
                    skip_note="90-bind-tun0.sh runs on container start",
                )
        elif step == "overseerr-apply":
            step_overseerr_apply(repo_root, dry_run=dry_run)
        elif step == "maintainerr-apply":
            step_maintainerr_apply(repo_root, dry_run=dry_run)
        elif step == "edge-apply":
            step_edge_apply(repo_root, dry_run=dry_run, no_tunnel=no_tunnel)
        elif step == "plex-apply":
            step_plex_apply(repo_root, dry_run=dry_run)
        elif step == "tunnel-up":
            step_tunnel_up(repo_root, dry_run=dry_run, no_tunnel=no_tunnel)

    print("==> Apply complete" + (" (dry-run)" if dry_run else ""))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bootstrap.py",
        description="Cross-platform bootstrap, secret initialization, doctor, and apply entrypoint.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="Check required host CLIs, Docker daemon, and env files.")

    p_init = sub.add_parser("init-secrets", help="Generate missing/placeholder internal API keys and UI logins.")
    p_init.add_argument("--dry-run", "--plan", action="store_true", dest="dry_run", help="Show planned changes without writing.")
    p_init.add_argument("--from-example", action="store_true", help="Copy .env.secrets.example to .env.secrets if missing.")

    p_boot = sub.add_parser("bootstrap", help="Create network/dirs, seed API keys, start core stack, wait healthy.")
    p_boot.add_argument("--dry-run", "--plan", action="store_true", dest="dry_run", help="Preview actions without mutating state.")
    p_boot.add_argument("--skip-check", action="store_true", help="Skip env-check preflight.")
    p_boot.add_argument("--timeout", type=int, default=180, help="Health wait timeout in seconds (default: 180).")

    p_apply = sub.add_parser("apply", help="Full orchestrated stack convergence (prereqs -> up -> appliers -> tunnel).")
    p_apply.add_argument("--dry-run", "--plan", action="store_true", dest="dry_run", help="Preview actions without mutating state.")
    p_apply.add_argument("--skip-check", action="store_true", help="Skip env-check preflight.")
    p_apply.add_argument("--no-tunnel", action="store_true", help="Skip `site` + `cloudflared` tunnel convergence.")
    p_apply.add_argument("--no-restart", action="store_true", help="Do not restart Bazarr after bazarr-apply.")
    p_apply.add_argument("--only", action="append", default=[], help=f"Run only comma-separated step(s) from: {', '.join(APPLY_STEPS)}")
    p_apply.add_argument("--skip", action="append", default=[], help="Skip comma-separated step(s).")
    p_apply.add_argument("--timeout", type=int, default=180, help="Health wait timeout in seconds (default: 180).")

    p_drift = sub.add_parser("drift", help="Non-destructive drift detection (0=in sync, 2=drift, 1=error).")
    p_drift.add_argument("--strict", action="store_true", help="Treat unmanaged UI-added resources as drift (exit 2).")
    p_drift.add_argument("--json", action="store_true", dest="json_output", help="Print machine-readable JSON summary (no secrets).")
    p_drift.add_argument("--no-tunnel", action="store_true", help="Skip tunnel-check and Cloudflare edge checks.")
    p_drift.add_argument("--only", action="append", default=[], help=f"Run only comma-separated step(s) from: {', '.join(DRIFT_STEPS)}")
    p_drift.add_argument("--skip", action="append", default=[], help="Skip comma-separated step(s).")
    p_drift.add_argument(
        "--export",
        nargs="?",
        const="all",
        default=None,
        choices=EXPORT_TARGETS,
        help="Instead of drift check, export live config for buildarr|prowlarr|radarr|sonarr|maintainerr|edge|all (secrets redacted).",
    )

    p_export = sub.add_parser("export", help="Export live Buildarr, Maintainerr, or Cloudflare Edge config (secrets redacted).")
    p_export.add_argument("target", nargs="?", default="all", choices=EXPORT_TARGETS, help="Service/target to export (default: all).")

    p_compose = sub.add_parser("compose", help="Run docker compose with enabled core service profiles from .env.config.")
    p_compose.add_argument("compose_args", nargs=argparse.REMAINDER, help="Arguments passed to docker compose.")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "doctor":
            return cmd_doctor(REPO_ROOT)
        if args.command == "init-secrets":
            return cmd_init_secrets(repo_root=REPO_ROOT, dry_run=args.dry_run, from_example=args.from_example)
        if args.command == "bootstrap":
            return cmd_bootstrap(
                repo_root=REPO_ROOT,
                dry_run=args.dry_run,
                skip_check=args.skip_check,
                timeout_s=args.timeout,
            )
        if args.command == "apply":
            return cmd_apply(
                repo_root=REPO_ROOT,
                dry_run=args.dry_run,
                skip_check=args.skip_check,
                no_tunnel=args.no_tunnel,
                no_restart=args.no_restart,
                only=args.only,
                skip=args.skip,
                timeout_s=args.timeout,
            )
        if args.command == "drift":
            if args.export is not None:
                return cmd_export(target=args.export, repo_root=REPO_ROOT)
            return cmd_drift(
                repo_root=REPO_ROOT,
                strict=args.strict,
                json_output=args.json_output,
                no_tunnel=args.no_tunnel,
                only=args.only,
                skip=args.skip,
            )
        if args.command == "export":
            return cmd_export(target=args.target, repo_root=REPO_ROOT)
        if args.command == "compose":
            return cmd_compose(compose_args=args.compose_args, repo_root=REPO_ROOT)
        return 2
    except BootstrapError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
