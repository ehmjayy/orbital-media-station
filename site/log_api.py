"""Tiny localhost-only API for reading and updating Station Log entries."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import tempfile

DATA_PATH = os.environ.get("STATION_LOG_PATH", "/data/station-log.json")
MAX_BODY_BYTES = 65536
MAX_ENTRIES = 50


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


class StationLogHandler(BaseHTTPRequestHandler):
    def _send_json(self, code, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != "/api/station-log":
            self._send_json(404, {"error": "Not found"})
            return
        self._send_json(200, read_entries())

    def do_PUT(self):
        if self.path != "/api/station-log":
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
    HTTPServer(("127.0.0.1", 8081), StationLogHandler).serve_forever()
