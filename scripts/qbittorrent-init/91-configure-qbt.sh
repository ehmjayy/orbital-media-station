#!/usr/bin/with-contenv bash
# LinuxServer.io custom-cont-init hook for qBittorrent declarative defaults + WebUI auth.
#
# Runs before qbittorrent-nox starts so qBittorrent.conf and categories.json are
# updated atomically without racing the daemon. Preserves unmanaged keys/sections
# and verifies any existing WebUI\Password_PBKDF2 before rewriting to avoid salt churn.
#
# Installed by ./scripts/qbittorrent-init -> /custom-cont-init.d:ro (docker-compose.yml).
set -eu

exec /usr/bin/python3 - << 'PY'
import base64
import hashlib
import hmac
import json
import os
import re
from pathlib import Path

CONF_PATH = Path("/config/qBittorrent/qBittorrent.conf")
CATS_PATH = Path("/config/qBittorrent/categories.json")
PBKDF2_RE = re.compile(r'^"?@ByteArray\(([^:]+):([^)]+)\)"?$')


def _is_placeholder(val: str | None) -> bool:
    if val is None:
        return True
    cleaned = val.strip().strip('"').strip("'")
    return not cleaned or cleaned.startswith("your_")


def _pbkdf2_matches(stored: str, password: str) -> bool:
    m = PBKDF2_RE.match(stored.strip())
    if not m:
        return False
    try:
        salt = base64.b64decode(m.group(1))
        expected = base64.b64decode(m.group(2))
    except Exception:
        return False
    derived = hashlib.pbkdf2_hmac("sha512", password.encode("utf-8"), salt, 100000)
    return hmac.compare_digest(derived, expected)


def _pbkdf2_make(password: str) -> str:
    salt = os.urandom(16)
    derived = hashlib.pbkdf2_hmac("sha512", password.encode("utf-8"), salt, 100000)
    return f'"@ByteArray({base64.b64encode(salt).decode("ascii")}:{base64.b64encode(derived).decode("ascii")})"'


def _upsert_ini(text: str, desired: dict[str, dict[str, str]]) -> tuple[str, list[str]]:
    lines = text.splitlines()
    # Map section_name -> list of lines (preserving existing order and unmanaged keys).
    sections: list[tuple[str | None, list[str]]] = []
    cur_name: str | None = None
    cur_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if cur_name is not None or cur_lines:
                sections.append((cur_name, cur_lines))
            cur_name = stripped[1:-1]
            cur_lines = []
        else:
            cur_lines.append(line)
    if cur_name is not None or cur_lines:
        sections.append((cur_name, cur_lines))

    by_name: dict[str | None, list[str]] = {}
    ordered_names: list[str | None] = []
    for name, sec_lines in sections:
        if name in by_name:
            by_name[name].extend(sec_lines)
        else:
            by_name[name] = list(sec_lines)
            ordered_names.append(name)

    changed: list[str] = []
    for sec_name, kv_map in desired.items():
        if sec_name not in by_name:
            by_name[sec_name] = []
            ordered_names.append(sec_name)
        sec_lines = by_name[sec_name]

        for key, target_val in kv_map.items():
            key_prefix = f"{key}="
            found_idx = None
            existing_val = None
            for idx, ln in enumerate(sec_lines):
                if ln.startswith(key_prefix):
                    found_idx = idx
                    existing_val = ln[len(key_prefix):]
                    break

            if key == "Password_PBKDF2" and sec_name == "WebUI":
                # target_val carries plaintext only in memory; hash if missing/mismatched.
                if existing_val is not None and _pbkdf2_matches(existing_val, target_val):
                    continue
                new_val = _pbkdf2_make(target_val)
                if found_idx is not None:
                    sec_lines[found_idx] = f"{key}={new_val}"
                else:
                    sec_lines.append(f"{key}={new_val}")
                changed.append(f"{sec_name}/{key}")
            else:
                if existing_val == target_val:
                    continue
                if found_idx is not None:
                    sec_lines[found_idx] = f"{key}={target_val}"
                else:
                    sec_lines.append(f"{key}={target_val}")
                changed.append(f"{sec_name}/{key}")

    out_chunks: list[str] = []
    for name in ordered_names:
        sec_lines = list(by_name[name])
        while sec_lines and sec_lines[-1] == "":
            sec_lines.pop()
        if name is None:
            if sec_lines:
                out_chunks.append("\n".join(sec_lines))
        else:
            block = [f"[{name}]", *sec_lines]
            out_chunks.append("\n".join(block))

    return ("\n\n".join(out_chunks) + "\n") if out_chunks else "", changed


def _chown_if_root(path: Path) -> None:
    if getattr(os, "geteuid", lambda: -1)() != 0:
        return
    try:
        uid = int(os.environ.get("PUID", "1000"))
        gid = int(os.environ.get("PGID", "1000"))
        os.chown(path, uid, gid)
    except Exception:
        pass


CONF_PATH.parent.mkdir(parents=True, exist_ok=True)
_chown_if_root(CONF_PATH.parent)

desired_conf: dict[str, dict[str, str]] = {
    "BitTorrent": {
        "Session\\DefaultSavePath": "/media/downloads",
        "Session\\TempPath": "/media/downloads/incomplete",
        "Session\\GlobalMaxRatio": "-1",
        "Session\\GlobalMaxSeedingMinutes": "15",
        "Session\\ShareLimitAction": "Stop",
        "Session\\Port": "8694",
        "Session\\LSDEnabled": "false",
        "Session\\AnonymousModeEnabled": "true",
    },
    "Network": {
        "PortForwardingEnabled": "false",
    },
    "LegalNotice": {
        "Accepted": "true",
    },
    "WebUI": {
        "Address": "*",
        "ServerDomains": "*",
    },
}

qbt_user = os.environ.get("QBITTORRENT_USERNAME", "").strip()
qbt_pass = os.environ.get("QBITTORRENT_PASSWORD", "").strip()
if not _is_placeholder(qbt_user):
    desired_conf["WebUI"]["Username"] = qbt_user
if not _is_placeholder(qbt_pass):
    desired_conf["WebUI"]["Password_PBKDF2"] = qbt_pass

existing_conf = CONF_PATH.read_text(encoding="utf-8") if CONF_PATH.is_file() else ""
updated_conf, conf_changes = _upsert_ini(existing_conf, desired_conf)
if conf_changes or not CONF_PATH.is_file():
    tmp_conf = CONF_PATH.with_name("qBittorrent.conf.tmp")
    tmp_conf.write_text(updated_conf, encoding="utf-8")
    _chown_if_root(tmp_conf)
    os.replace(tmp_conf, CONF_PATH)
    print(f"[qbittorrent-init] Updated qBittorrent.conf: {', '.join(conf_changes) or 'created'}")
else:
    print("[qbittorrent-init] qBittorrent.conf already up to date")

existing_cats: dict[str, dict[str, str]] = {}
if CATS_PATH.is_file():
    try:
        loaded = json.loads(CATS_PATH.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            existing_cats = loaded
    except Exception:
        existing_cats = {}

cat_changed = False
for cat_name in ("movies", "tv"):
    if cat_name not in existing_cats or not isinstance(existing_cats[cat_name], dict):
        existing_cats[cat_name] = {"save_path": ""}
        cat_changed = True

if cat_changed or not CATS_PATH.is_file():
    tmp_cats = CATS_PATH.with_name("categories.json.tmp")
    tmp_cats.write_text(json.dumps(existing_cats, indent=4) + "\n", encoding="utf-8")
    _chown_if_root(tmp_cats)
    os.replace(tmp_cats, CATS_PATH)
    print("[qbittorrent-init] Ensured categories.json (movies, tv)")
else:
    print("[qbittorrent-init] categories.json already up to date")
PY
