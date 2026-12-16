"""Tiny localhost-only API for Station Log entries and live service health probes."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

DATA_PATH = os.environ.get("STATION_LOG_PATH", "/data/station-log.json")
MAX_BODY_BYTES = 65536
MAX_ENTRIES = 50
PROBE_TIMEOUT_SEC = 1.5
CACHE_TTL_SEC = 10.0

_cache_lock = threading.Lock()
_health_cache = {"ts": 0.0, "data": None}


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


def _http_get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "CooperStationHealth/1.0"})
    with urllib.request.urlopen(req, timeout=PROBE_TIMEOUT_SEC) as resp:
        return resp.status, resp.read(8192).decode("utf-8", "replace")


def _probe_plex():
    status, body = _http_get("http://plex:32400/identity")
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


SERVICE_PROBES = [
    ("plex", "Plex", "Media server", lambda: _probe_plex()),
    ("overseerr", "Overseerr", "Media requests", lambda: _probe_overseerr()),
    ("radarr", "Radarr", "Movies automation", lambda: _probe_arr_ping("http://radarr:7878/ping")),
    ("sonarr", "Sonarr", "TV automation", lambda: _probe_arr_ping("http://sonarr:8989/ping")),
    ("prowlarr", "Prowlarr", "Indexer manager", lambda: _probe_arr_ping("http://prowlarr:9696/ping")),
    ("bazarr", "Bazarr", "Subtitles", lambda: _probe_http_ok("http://bazarr:6767/", "Web UI OK")),
    ("qbittorrent", "qBittorrent", "Downloads (via VPN)", lambda: _probe_http_ok("http://vpn:8080/", "WebUI via vpn:8080")),
    ("vpn", "VPN Gateway", "Gluetun kill switch", lambda: _probe_gluetun()),
    ("npm", "Nginx Proxy Mgr", "LAN reverse proxy", lambda: _probe_npm()),
]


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


def collect_health(force=False):
    now = time.monotonic()
    with _cache_lock:
        if not force and _health_cache["data"] is not None and (now - _health_cache["ts"]) < CACHE_TTL_SEC:
            return _health_cache["data"]

    with ThreadPoolExecutor(max_workers=len(SERVICE_PROBES)) as pool:
        results = list(pool.map(_run_probe, SERVICE_PROBES))

    results.append({
        "id": "site",
        "name": "Cooper Station Site",
        "role": "Landing & admin",
        "status": "nominal",
        "latencyMs": 1,
        "detail": "Serving",
    })

    total = len(results)
    up_count = sum(1 for r in results if r["status"] == "nominal")
    backend_up = sum(1 for r in results if r["id"] != "site" and r["status"] == "nominal")

    if up_count == total:
        state = "nominal"
        label = "All systems nominal"
    elif backend_up == 0:
        state = "down"
        label = "Signal lost — systems offline"
    else:
        state = "degraded"
        label = "Partial telemetry — degraded"

    payload = {
        "state": state,
        "label": label,
        "upCount": up_count,
        "totalCount": total,
        "checkedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "services": results,
    }

    with _cache_lock:
        _health_cache["ts"] = time.monotonic()
        _health_cache["data"] = payload

    return payload


def build_public_status(health):
    by_id = {s["id"]: s for s in health.get("services", [])}
    plex_ok = by_id.get("plex", {}).get("status") == "nominal"
    req_ok = by_id.get("overseerr", {}).get("status") == "nominal"

    if plex_ok and req_ok:
        state = "nominal"
        label = "All systems nominal"
        summary = "Streaming and media requests are ready."
    elif plex_ok or req_ok:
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
        summary = "Streaming and request services are currently offline."

    return {
        "state": state,
        "label": label,
        "summary": summary,
        "checkedAt": health["checkedAt"],
        "services": [
            {
                "id": "plex",
                "name": "Streaming (Plex)",
                "status": "nominal" if plex_ok else "down",
                "statusLabel": "Online" if plex_ok else "Offline",
                "detail": "Library & playback available" if plex_ok else "Server unreachable",
            },
            {
                "id": "overseerr",
                "name": "Requests",
                "status": "nominal" if req_ok else "down",
                "statusLabel": "Online" if req_ok else "Offline",
                "detail": "Ready for new requests" if req_ok else "Request portal unreachable",
            },
        ],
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
            self._send_json(200, collect_health(force=force))
            return
        self._send_json(404, {"error": "Not found"})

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
            entries = normalize_entries(raw)
            write_entries(entries)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            self._send_json(400, {"error": str(exc)})
            return
        self._send_json(200, entries)

    def log_message(self, fmt, *args):
        # Keep stdout clean; errors still print via stderr when raised.
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8081), StationLogHandler).serve_forever()
