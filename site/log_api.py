"""Tiny localhost-only API for Station Log entries and live service health probes."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import http.cookiejar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

try:
    import webpush
except ImportError:
    webpush = None

DATA_PATH = os.environ.get("STATION_LOG_PATH", "/data/station-log.json")
PUSH_SUBS_PATH = os.environ.get("PUSH_SUBS_PATH", "/data/push-subscriptions.json")
SITE_DISPLAY_NAME = (
    os.environ.get("SITE_NAME", "").strip()
    or os.environ.get("PLEX_FRIENDLY_NAME", "").strip()
    or "Status Site"
)
USER_AGENT = "StackSiteHealth/1.0"
MAX_BODY_BYTES = 65536
MAX_PUSH_BODY_BYTES = 4096
MAX_PUSH_SUBS = 200
MAX_ENTRIES = 50
PROBE_TIMEOUT_SEC = 1.5
CACHE_TTL_SEC = 10.0

_cache_lock = threading.Lock()
_health_cache = {"ts": 0.0, "data": None}
_push_lock = threading.Lock()
_push_status = {"lastSentAt": None, "lastResult": None}
_vapid_config = webpush.load_vapid_config() if webpush is not None else None
_qbt_lock = threading.Lock()
_qbt_cj = http.cookiejar.CookieJar()
_qbt_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_qbt_cj))
_cpu_prev = {"idle": None, "total": None}
_vm_mem_lock = threading.Lock()
_vm_mem_samples = []


def _record_vm_mem_avg(mem_pct):
    if mem_pct is None:
        return None
    now_ts = time.monotonic()
    cutoff_15 = now_ts - 900.0
    with _vm_mem_lock:
        _vm_mem_samples.append((now_ts, float(mem_pct)))
        while _vm_mem_samples and _vm_mem_samples[0][0] < cutoff_15:
            _vm_mem_samples.pop(0)

        def _avg(window_sec):
            cut = now_ts - window_sec
            vals = [v for t, v in _vm_mem_samples if t >= cut]
            if not vals:
                return round(float(mem_pct), 1)
            return round(sum(vals) / len(vals), 1)

        return [_avg(60.0), _avg(300.0), _avg(900.0)]


def read_entries():
    try:
        with open(DATA_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def normalize_entries(raw):
    if not isinstance(raw, list):
        raise ValueError("Payload must be a JSON array")
    if len(raw) > MAX_ENTRIES:
        raise ValueError(f"At most {MAX_ENTRIES} entries allowed")
    cleaned = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Each entry must be an object")
        date = str(item.get("date", "")).strip()[:32]
        title = str(item.get("title", "")).strip()[:120]
        body = str(item.get("body", "")).strip()[:2000]
        if not title and not body:
            continue
        entry = {}
        if date:
            entry["date"] = date
        if title:
            entry["title"] = title
        if body:
            entry["body"] = body
        cleaned.append(entry)
    return cleaned


def write_entries(entries):
    parent = os.path.dirname(DATA_PATH)
    os.makedirs(parent, exist_ok=True)
    payload = json.dumps(entries, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_path = tempfile.mkstemp(dir=parent, prefix=".station-log-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
        os.replace(tmp_path, DATA_PATH)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


def _read_push_subs():
    try:
        with open(PUSH_SUBS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _write_push_subs(subs):
    parent = os.path.dirname(PUSH_SUBS_PATH)
    os.makedirs(parent, exist_ok=True)
    payload = json.dumps(subs, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_path = tempfile.mkstemp(dir=parent, prefix=".push-subs-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
        os.replace(tmp_path, PUSH_SUBS_PATH)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


def get_push_status():
    with _push_lock:
        sub_count = len(_read_push_subs())
        last_sent_at = _push_status["lastSentAt"]
        last_result = _push_status["lastResult"]
    return {
        "enabled": _vapid_config is not None,
        "subscriberCount": sub_count,
        "lastSentAt": last_sent_at,
        "lastResult": last_result,
    }


def upsert_push_sub(raw_sub):
    if _vapid_config is None or webpush is None:
        raise RuntimeError("Push notifications are not configured")
    clean = webpush.validate_subscription(raw_sub)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with _push_lock:
        subs = _read_push_subs()
        updated = False
        for item in subs:
            if isinstance(item, dict) and item.get("endpoint") == clean["endpoint"]:
                item["keys"] = clean["keys"]
                item["updatedAt"] = now_iso
                updated = True
                break
        if not updated:
            if len(subs) >= MAX_PUSH_SUBS:
                raise OverflowError("Subscription limit reached")
            subs.append({
                "endpoint": clean["endpoint"],
                "keys": clean["keys"],
                "createdAt": now_iso,
            })
        _write_push_subs(subs)
    return True


def remove_push_sub(endpoint):
    if not isinstance(endpoint, str) or not endpoint.strip():
        raise ValueError("Endpoint is required")
    target = endpoint.strip()
    with _push_lock:
        subs = _read_push_subs()
        next_subs = [s for s in subs if isinstance(s, dict) and s.get("endpoint") != target]
        if len(next_subs) != len(subs):
            _write_push_subs(next_subs)
            return True
    return False


def _dispatch_push_batch(subs_snapshot, payload_obj):
    if _vapid_config is None or webpush is None or not subs_snapshot:
        return
    sent = 0
    failed = 0
    gone_endpoints = set()

    def _send_one(sub):
        try:
            outcome, detail = webpush.send_push(sub, payload_obj, _vapid_config)
            return sub.get("endpoint"), outcome, detail
        except Exception as exc:
            return sub.get("endpoint"), "err", str(exc)[:120]

    workers = min(8, len(subs_snapshot))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for endpoint, outcome, detail in pool.map(_send_one, subs_snapshot):
            if outcome == "ok":
                sent += 1
            elif outcome == "gone" and endpoint:
                gone_endpoints.add(endpoint)
            else:
                failed += 1
                sys.stderr.write(f"webpush: delivery failed ({detail})\n")

    if gone_endpoints:
        with _push_lock:
            subs = _read_push_subs()
            kept = [s for s in subs if isinstance(s, dict) and s.get("endpoint") not in gone_endpoints]
            if len(kept) != len(subs):
                _write_push_subs(kept)

    with _push_lock:
        _push_status["lastSentAt"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        _push_status["lastResult"] = {
            "sent": sent,
            "pruned": len(gone_endpoints),
            "failed": failed,
        }


def queue_station_log_push(entry):
    if _vapid_config is None or webpush is None or not isinstance(entry, dict):
        return False, 0
    with _push_lock:
        subs_snapshot = [dict(s) for s in _read_push_subs() if isinstance(s, dict) and s.get("endpoint") and isinstance(s.get("keys"), dict)]
    if not subs_snapshot:
        return False, 0

    title = (str(entry.get("title", "")).strip() or SITE_DISPLAY_NAME)[:120]
    body = str(entry.get("body", "")).strip() or "New Station Log announcement."
    if len(body) > 180:
        body = body[:177].rstrip() + "..."
    tag_src = f"{entry.get('date', '')}|{entry.get('title', '')}|{entry.get('body', '')}"
    tag_hash = hashlib.sha256(tag_src.encode("utf-8")).hexdigest()[:12]
    payload_obj = {
        "title": title,
        "body": body,
        "tag": f"station-log-{tag_hash}",
        "url": "/",
    }
    thread = threading.Thread(target=_dispatch_push_batch, args=(subs_snapshot, payload_obj), daemon=True)
    thread.start()
    return True, len(subs_snapshot)


def _http_get(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=PROBE_TIMEOUT_SEC) as resp:
        return resp.status, resp.read(8192).decode("utf-8", "replace")


def _plex_base_url():
    host = (os.environ.get("PLEX_HOST") or "plex").strip()
    return f"http://{host}:32400"


def _probe_plex():
    status, body = _http_get(f"{_plex_base_url()}/identity")
    if status != 200:
        return False, f"HTTP {status}"
    root = ET.fromstring(body)
    claimed = root.attrib.get("claimed") == "1"
    version = root.attrib.get("version", "").split("-")[0]
    if not claimed:
        return False, "Server unclaimed"
    return True, f"v{version} · claimed" if version else "Claimed"


def _probe_overseerr():
    status, body = _http_get("http://overseerr:5055/api/v1/status")
    if status != 200:
        return False, f"HTTP {status}"
    data = json.loads(body)
    version = data.get("version", "")
    if data.get("restartRequired"):
        return True, f"v{version} · restart pending" if version else "Restart pending"
    return True, f"v{version}" if version else "Ready"


def _probe_arr_ping(url):
    status, body = _http_get(url)
    if status != 200:
        return False, f"HTTP {status}"
    data = json.loads(body)
    if data.get("status") == "OK":
        return True, "Ping OK"
    return False, f"Status: {data.get('status', 'unknown')}"


def _probe_http_ok(url, label):
    status, _ = _http_get(url)
    if 200 <= status < 400:
        return True, label
    return False, f"HTTP {status}"


def _probe_gluetun():
    try:
        status, _ = _http_get("http://vpn:8000/v1/openvpn/status")
        return 200 <= status < 400, f"Control API HTTP {status}"
    except urllib.error.HTTPError as exc:
        # Gluetun's built-in control server returns 401 when auth is enabled,
        # which still proves the VPN gateway container and API daemon are up.
        if exc.code == 401:
            return True, "Gateway control API up"
        return False, f"HTTP {exc.code}"


def _probe_npm():
    status, body = _http_get("http://npm:81/api/")
    if status != 200:
        return False, f"HTTP {status}"
    data = json.loads(body)
    ver = data.get("version") or {}
    if isinstance(ver, dict) and "major" in ver:
        ver_str = f"v{ver.get('major')}.{ver.get('minor')}.{ver.get('revision')}"
    else:
        ver_str = "API OK"
    return (data.get("status") == "OK"), ver_str


def _probe_flaresolverr():
    status, body = _http_get("http://flaresolverr:8191/health")
    if status != 200:
        return False, f"HTTP {status}"
    data = json.loads(body)
    return (str(data.get("status") or "").lower() == "ok"), "Health API OK"


SERVICE_PROBES = [
    ("bazarr", "Bazarr", "Subtitles", lambda: _probe_http_ok("http://bazarr:6767/", "Web UI OK")),
    ("flaresolverr", "FlareSolverr", "Cloudflare proxy", lambda: _probe_flaresolverr()),
    ("maintainerr", "Maintainerr", "Storage", lambda: _probe_http_ok("http://maintainerr:6246/", "Web UI OK")),
    ("npm", "Nginx Proxy Mgr", "Reverse proxy", lambda: _probe_npm()),
    ("overseerr", "Overseerr", "Requests", lambda: _probe_overseerr()),
    ("plex", "Plex", "Streaming", lambda: _probe_plex()),
    ("prowlarr", "Prowlarr", "Indexers", lambda: _probe_arr_ping("http://prowlarr:9696/ping")),
    ("qbittorrent", "qBittorrent", "Downloads", lambda: _probe_http_ok("http://vpn:8080/", "WebUI via vpn:8080")),
    ("radarr", "Radarr", "Movies", lambda: _probe_arr_ping("http://radarr:7878/ping")),
    ("sonarr", "Sonarr", "TV", lambda: _probe_arr_ping("http://sonarr:8989/ping")),
    ("vpn", "VPN Gateway", "Gluetun kill switch", lambda: _probe_gluetun()),
]


SERVICE_ENV_MAP = {
    "plex": "PLEX_ENABLED",
    "overseerr": "OVERSEERR_ENABLED",
    "radarr": "RADARR_ENABLED",
    "sonarr": "SONARR_ENABLED",
    "prowlarr": "PROWLARR_ENABLED",
    "flaresolverr": "FLARESOLVERR_ENABLED",
    "bazarr": "BAZARR_ENABLED",
    "qbittorrent": "QBITTORRENT_ENABLED",
    "vpn": "VPN_ENABLED",
    "maintainerr": "MAINTAINERR_ENABLED",
    "npm": "NPM_ENABLED",
}


def is_service_enabled(service_id):
    env_key = SERVICE_ENV_MAP.get(service_id)
    if not env_key:
        return True
    raw = os.environ.get(env_key)
    if raw is None or not raw.strip():
        return True
    return raw.split("#", 1)[0].strip().strip('"').strip("'").lower() in ("1", "true", "yes", "on")


def _run_probe(spec):
    sid, name, role, fn = spec
    t0 = time.monotonic()
    try:
        ok, detail = fn()
    except urllib.error.HTTPError as exc:
        ok, detail = False, f"HTTP {exc.code}"
    except Exception as exc:
        msg = str(getattr(exc, "reason", exc) or exc)
        if "timed out" in msg.lower():
            detail = f"Timeout ({PROBE_TIMEOUT_SEC:.1f}s)"
        else:
            detail = msg[:64]
        ok = False
    latency_ms = max(1, int((time.monotonic() - t0) * 1000))
    return {
        "id": sid,
        "name": name,
        "role": role,
        "status": "nominal" if ok else "down",
        "latencyMs": latency_ms,
        "detail": detail,
    }


def _read_cpu_pct():
    try:
        with open("/proc/stat", "r", encoding="utf-8") as f:
            parts = f.readline().split()
        if len(parts) < 5 or parts[0] != "cpu":
            return None
        nums = [int(x) for x in parts[1:]]
        idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
        total = sum(nums)
        prev_idle = _cpu_prev["idle"]
        prev_total = _cpu_prev["total"]
        _cpu_prev["idle"] = idle
        _cpu_prev["total"] = total
        if prev_total is None or total <= prev_total:
            time.sleep(0.12)
            with open("/proc/stat", "r", encoding="utf-8") as f:
                parts2 = f.readline().split()
            nums2 = [int(x) for x in parts2[1:]]
            idle2 = nums2[3] + (nums2[4] if len(nums2) > 4 else 0)
            total2 = sum(nums2)
            _cpu_prev["idle"] = idle2
            _cpu_prev["total"] = total2
            d_total = total2 - total
            d_idle = idle2 - idle
        else:
            d_total = total - prev_total
            d_idle = idle - prev_idle
        if d_total <= 0:
            return 0.0
        return round(100.0 * (1.0 - d_idle / d_total), 1)
    except Exception:
        return None


def _read_mem():
    try:
        mem = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                if ":" in line:
                    k, v = line.split(":", 1)
                    mem[k] = int(v.strip().split()[0])
        total = mem.get("MemTotal", 0)
        avail = mem.get("MemAvailable", 0)
        if total <= 0:
            return None, None, None
        mem_pct = round(100.0 * (1.0 - avail / total), 1)
        avail_gb = round(avail / (1024 ** 2), 1)
        total_gb = round(total / (1024 ** 2), 1)
        return mem_pct, avail_gb, total_gb
    except Exception:
        return None, None, None


def _read_uptime_sec():
    try:
        with open("/proc/uptime", "r", encoding="utf-8") as f:
            return int(float(f.read().split()[0]))
    except Exception:
        return None


def _read_loadavg():
    try:
        with open("/proc/loadavg", "r", encoding="utf-8") as f:
            parts = f.read().split()
        if len(parts) < 3:
            return None
        return [round(float(x), 2) for x in parts[:3]]
    except Exception:
        return None


HOST_STATS_PATH = os.environ.get("HOST_STATS_PATH", "/data/host-stats.json")
HOST_STATS_MAX_AGE_SEC = 60.0


def _read_host_stats():
    try:
        with open(HOST_STATS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return None
        updated_at = data.get("updatedAt", "")
        if not isinstance(updated_at, str) or not updated_at:
            return None
        ts = datetime.strptime(updated_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        age_sec = (datetime.now(timezone.utc) - ts).total_seconds()
        if age_sec > HOST_STATS_MAX_AGE_SEC or age_sec < -HOST_STATS_MAX_AGE_SEC:
            return None
        return data
    except Exception:
        return None


def _read_disk(path):
    try:
        if not os.path.exists(path):
            return None, None
        st = os.statvfs(path)
        free_gb = round((st.f_bavail * st.f_frsize) / (1024 ** 3), 1)
        total_gb = round((st.f_blocks * st.f_frsize) / (1024 ** 3), 1)
        return free_gb, total_gb
    except Exception:
        return None, None


def _probe_plex_sessions():
    token = (
        os.environ.get("PLEX_ADMIN_TOKEN", "").strip()
        or os.environ.get("PLEX_LOCAL_TOKEN", "").strip()
    )
    if not token:
        return {"available": False, "streamCount": 0, "transcodeCount": 0, "sessions": []}
    url = f"{_plex_base_url()}/status/sessions?X-Plex-Token={urllib.parse.quote(token)}"
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": USER_AGENT},
    )
    try:
        with urllib.request.urlopen(req, timeout=PROBE_TIMEOUT_SEC) as resp:
            data = json.loads(resp.read(65536).decode("utf-8", "replace"))
        mc = data.get("MediaContainer", {})
        raw_sessions = mc.get("Metadata", []) or []
        sessions = []
        transcodes = 0
        lan_kbps = 0
        wan_kbps = 0
        for item in raw_sessions:
            kind = item.get("type", "")
            if kind == "episode":
                show = item.get("grandparentTitle", "")
                season = item.get("parentIndex")
                ep = item.get("index")
                ep_title = item.get("title", "")
                code = f"S{int(season):02d}E{int(ep):02d}" if season is not None and ep is not None else ""
                title = " · ".join(p for p in (show, code, ep_title) if p)
            else:
                name = item.get("title", "Unknown")
                year = item.get("year")
                title = f"{name} ({year})" if year else name
            user = (item.get("User") or {}).get("title") or "Local"
            player = item.get("Player") or {}
            state = player.get("state") or "playing"
            product = player.get("product") or player.get("platform") or ""
            is_transcode = bool(item.get("TranscodeSession"))
            if is_transcode:
                transcodes += 1
            sess = item.get("Session") or {}
            bw_kbps = int(sess.get("bandwidth", 0) or 0)
            if state == "playing" and bw_kbps > 0:
                if (sess.get("location") or "").lower() == "wan":
                    wan_kbps += bw_kbps
                else:
                    lan_kbps += bw_kbps
            sessions.append({
                "title": title,
                "user": user,
                "state": state,
                "decision": "Transcode" if is_transcode else "Direct",
                "player": product,
            })
        return {
            "available": True,
            "streamCount": len(sessions),
            "transcodeCount": transcodes,
            "sessions": sessions,
            "bandwidth": {
                "available": True,
                "totalKbps": lan_kbps + wan_kbps,
                "lanKbps": lan_kbps,
                "wanKbps": wan_kbps,
            },
        }
    except Exception:
        return {
            "available": False,
            "streamCount": 0,
            "transcodeCount": 0,
            "sessions": [],
            "bandwidth": {"available": False},
        }


def _qbt_login(user, password):
    data = urllib.parse.urlencode({"username": user, "password": password}).encode("utf-8")
    req = urllib.request.Request(
        "http://vpn:8080/api/v2/auth/login",
        data=data,
        headers={"Referer": "http://vpn:8080", "User-Agent": USER_AGENT},
    )
    with _qbt_opener.open(req, timeout=PROBE_TIMEOUT_SEC) as resp:
        body = resp.read(256).decode("utf-8", "replace").strip()
        if resp.status not in (200, 204) or body.lower() == "fails.":
            raise urllib.error.HTTPError(req.full_url, 403, "qBittorrent login failed", resp.headers, None)


def _qbt_fetch_transfer_info(user, password):
    req = urllib.request.Request(
        "http://vpn:8080/api/v2/transfer/info",
        headers={"Referer": "http://vpn:8080", "User-Agent": USER_AGENT},
    )
    try:
        with _qbt_opener.open(req, timeout=PROBE_TIMEOUT_SEC) as resp:
            return json.loads(resp.read(65536).decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            _qbt_login(user, password)
            with _qbt_opener.open(req, timeout=PROBE_TIMEOUT_SEC) as resp:
                return json.loads(resp.read(65536).decode("utf-8", "replace"))
        raise


def _probe_qbittorrent_bandwidth():
    user = os.environ.get("QBITTORRENT_USERNAME", "").strip()
    password = os.environ.get("QBITTORRENT_PASSWORD", "").strip()
    if not user or not password:
        return {"available": False}
    try:
        with _qbt_lock:
            ti = _qbt_fetch_transfer_info(user, password)
        dl_speed = int(ti.get("dl_info_speed", 0) or 0)
        ul_speed = int(ti.get("up_info_speed", 0) or 0)
        return {
            "available": True,
            "dlSpeedBps": dl_speed,
            "ulSpeedBps": ul_speed,
            "totalSpeedBps": dl_speed + ul_speed,
        }
    except Exception:
        return {"available": False}


def collect_health(force=False):
    now = time.monotonic()
    with _cache_lock:
        if not force and _health_cache["data"] is not None and (now - _health_cache["ts"]) < CACHE_TTL_SEC:
            return _health_cache["data"]

    active_probes = [spec for spec in SERVICE_PROBES if is_service_enabled(spec[0])]
    if active_probes:
        with ThreadPoolExecutor(max_workers=len(active_probes)) as pool:
            results = list(pool.map(_run_probe, active_probes))
    else:
        results = []

    results.append({
        "id": "site",
        "name": SITE_DISPLAY_NAME,
        "role": "Landing page",
        "status": "nominal",
        "latencyMs": 1,
        "detail": "Serving",
    })
    results.sort(key=lambda r: r["name"].lower())

    total = len(results)
    up_count = sum(1 for r in results if r["status"] == "nominal")
    backend_up = sum(1 for r in results if r["id"] != "site" and r["status"] == "nominal")

    if up_count == total:
        state = "nominal"
        label = "All systems nominal"
    elif backend_up == 0 and active_probes:
        state = "down"
        label = "Signal lost — systems offline"
    else:
        state = "degraded"
        label = "Partial telemetry — degraded"

    vm_mem_pct, vm_mem_avail_gb, vm_mem_total_gb = _read_mem()
    vm_mem_load_avg = _record_vm_mem_avg(vm_mem_pct)
    mem_pct, mem_avail_gb, mem_total_gb = vm_mem_pct, vm_mem_avail_gb, vm_mem_total_gb
    mem_load_avg = None
    host_stats = _read_host_stats()
    if host_stats:
        if isinstance(host_stats.get("memPct"), (int, float)):
            mem_pct = round(float(host_stats["memPct"]), 1)
        if isinstance(host_stats.get("memAvailGb"), (int, float)):
            mem_avail_gb = round(float(host_stats["memAvailGb"]), 1)
        if isinstance(host_stats.get("memTotalGb"), (int, float)):
            mem_total_gb = round(float(host_stats["memTotalGb"]), 1)
        raw_mem_avg = host_stats.get("memLoadAvg")
        if (
            isinstance(raw_mem_avg, list)
            and len(raw_mem_avg) == 3
            and all(isinstance(v, (int, float)) for v in raw_mem_avg)
        ):
            mem_load_avg = [round(float(v), 1) for v in raw_mem_avg]
    media_free_gb, media_total_gb = _read_disk("/media")
    sys_free_gb, sys_total_gb = _read_disk("/data")
    streaming = (
        _probe_plex_sessions()
        if is_service_enabled("plex")
        else {"available": False, "streamCount": 0, "transcodeCount": 0, "sessions": []}
    )

    payload = {
        "state": state,
        "label": label,
        "upCount": up_count,
        "totalCount": total,
        "checkedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "services": results,
        "stats": {
            "cpuPct": _read_cpu_pct(),
            "cpuCount": os.cpu_count(),
            "loadAvg": _read_loadavg(),
            "memPct": mem_pct,
            "memAvailGb": mem_avail_gb,
            "memTotalGb": mem_total_gb,
            "memLoadAvg": mem_load_avg,
            "vmMemPct": vm_mem_pct,
            "vmMemAvailGb": vm_mem_avail_gb,
            "vmMemTotalGb": vm_mem_total_gb,
            "vmMemLoadAvg": vm_mem_load_avg,
            "uptimeSec": _read_uptime_sec(),
            "mediaFreeGb": media_free_gb,
            "mediaTotalGb": media_total_gb,
            "sysFreeGb": sys_free_gb,
            "sysTotalGb": sys_total_gb,
        },
        "streaming": streaming,
        "bandwidth": {
            "plex": streaming.get("bandwidth") or {"available": False},
            "qbittorrent": _probe_qbittorrent_bandwidth() if is_service_enabled("qbittorrent") else {"available": False},
        },
    }

    payload["push"] = get_push_status()
    with _cache_lock:
        _health_cache["ts"] = time.monotonic()
        _health_cache["data"] = payload

    return payload


def build_public_status(health):
    by_id = {s["id"]: s for s in health.get("services", [])}
    plex_enabled = is_service_enabled("plex")
    ov_enabled = is_service_enabled("overseerr")
    plex_ok = by_id.get("plex", {}).get("status") == "nominal"
    req_ok = by_id.get("overseerr", {}).get("status") == "nominal"

    public_services = []
    checks = []
    if plex_enabled:
        checks.append(plex_ok)
        public_services.append({
            "id": "plex",
            "name": "Watch on Plex",
            "status": "nominal" if plex_ok else "down",
            "statusLabel": "Online" if plex_ok else "Offline",
            "detail": "Library & playback" if plex_ok else "Server unreachable",
        })
    if ov_enabled:
        checks.append(req_ok)
        public_services.append({
            "id": "overseerr",
            "name": "Request on Overseerr",
            "status": "nominal" if req_ok else "down",
            "statusLabel": "Online" if req_ok else "Offline",
            "detail": "Ask for a movie or show" if req_ok else "Request portal unreachable",
        })

    if not checks or all(checks):
        state = "nominal"
        label = "All systems nominal"
        if plex_enabled and ov_enabled:
            summary = "Streaming and media requests are ready."
        elif plex_enabled:
            summary = "Streaming is ready."
        elif ov_enabled:
            summary = "Media requests are ready."
        else:
            summary = "Status portal is online."
    elif any(checks):
        state = "degraded"
        label = "Partial telemetry — degraded"
        summary = (
            "Streaming is online, but requests are currently unavailable."
            if plex_ok
            else "Requests are online, but streaming is currently unreachable."
        )
    else:
        state = "down"
        label = "Signal lost — systems offline"
        summary = "Enabled public services are currently offline."

    streaming = health.get("streaming") or {}
    titles = [s.get("title") for s in (streaming.get("sessions") or []) if s.get("title")]

    return {
        "state": state,
        "label": label,
        "summary": summary,
        "checkedAt": health["checkedAt"],
        "nowWatching": titles,
        "services": public_services,
    }


class StationLogHandler(BaseHTTPRequestHandler):
    def _send_json(self, code, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        force = query.get("fresh", ["0"])[0] == "1"

        if parsed.path == "/api/station-log":
            self._send_json(200, read_entries())
            return
        if parsed.path == "/api/status":
            self._send_json(200, build_public_status(collect_health(force=force)))
            return
        if parsed.path == "/api/health":
            data = dict(collect_health(force=force))
            data["push"] = get_push_status()
            self._send_json(200, data)
            return
        if parsed.path == "/api/push/key":
            self._send_json(200, {
                "enabled": _vapid_config is not None,
                "publicKey": _vapid_config[0] if _vapid_config is not None else None,
            })
            return
        self._send_json(404, {"error": "Not found"})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path not in ("/api/push/subscribe", "/api/push/unsubscribe"):
            self._send_json(404, {"error": "Not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, {"error": "Invalid Content-Length"})
            return
        if length <= 0 or length > MAX_PUSH_BODY_BYTES:
            self._send_json(400, {"error": "Request body empty or too large"})
            return
        try:
            raw = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._send_json(400, {"error": str(exc)})
            return

        if parsed.path == "/api/push/subscribe":
            try:
                upsert_push_sub(raw)
            except RuntimeError as exc:
                self._send_json(503, {"error": str(exc)})
                return
            except OverflowError as exc:
                self._send_json(507, {"error": str(exc)})
                return
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            self._send_json(200, {"ok": True})
            return

        if not isinstance(raw, dict):
            self._send_json(400, {"error": "Payload must be a JSON object"})
            return
        try:
            remove_push_sub(raw.get("endpoint", ""))
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
            return
        self._send_json(200, {"ok": True})

    def do_PUT(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/api/station-log":
            self._send_json(404, {"error": "Not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, {"error": "Invalid Content-Length"})
            return
        if length <= 0 or length > MAX_BODY_BYTES:
            self._send_json(400, {"error": "Request body empty or too large"})
            return
        try:
            raw = json.loads(self.rfile.read(length).decode("utf-8"))
            envelope = isinstance(raw, dict)
            if envelope:
                raw_entries = raw.get("entries")
                notify = bool(raw.get("notify", False))
            else:
                raw_entries = raw
                notify = False
            entries = normalize_entries(raw_entries)
            write_entries(entries)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            self._send_json(400, {"error": str(exc)})
            return
        if notify and entries:
            queued, count = queue_station_log_push(entries[0])
        else:
            queued, count = False, 0
        if envelope:
            self._send_json(200, {
                "entries": entries,
                "notifyQueued": queued,
                "subscriberCount": count,
            })
            return
        self._send_json(200, entries)

    def log_message(self, fmt, *args):
        # Keep stdout clean; errors still print via stderr when raised.
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8081), StationLogHandler).serve_forever()
