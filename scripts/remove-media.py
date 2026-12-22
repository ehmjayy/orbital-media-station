#!/usr/bin/env python3
"""Cross-platform, dry-run-by-default request & library removal helper (stdlib only).

Coordinates Overseerr, Radarr, Sonarr, qBittorrent, Maintainerr, and Plex for
two distinct procedures documented in `docs/Storage-Management.md`:

  1. `--mode request-only` (default): Cancel/remove an *incomplete or non-started*
     request, stop retries in Radarr/Sonarr/qBittorrent, and immediately refund
     the requester's rolling Overseerr quota slot. Refuses completed downloads
     (Overseerr `AVAILABLE`, Radarr `hasFile`, Sonarr season `episodeFileCount > 0`,
     or already present in Plex). Never deletes library files on disk.

  2. `--mode full`: Comprehensively remove library content (movie, whole TV
     series, or specific TV season(s)) across qBittorrent, Radarr/Sonarr (routing
     deleted files through the 14-day `/media/.trash` Recycle Bin), Overseerr
     (requests + media record), Maintainerr (collection items + exclusions), and
     Plex (library refresh). Refuses automatic deletion of Plex-only/pre-stack
     items so the Recycle Bin is never silently bypassed.

Security invariants:
  * Never prints API keys, tokens, passwords, or cookie values.
  * Performs ZERO mutating HTTP requests unless `--apply` is explicitly passed.
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_OVERSEERR_URL = "http://localhost:5055"
DEFAULT_RADARR_URL = "http://localhost:7878"
DEFAULT_SONARR_URL = "http://localhost:8989"
DEFAULT_QBT_URL = "http://localhost:8080"
DEFAULT_MAINTAINERR_URL = "http://127.0.0.1:6246"
DEFAULT_PLEX_URL = "http://localhost:32400"

OVERSEERR_REQUEST_STATUS = {
    1: "PENDING",
    2: "APPROVED",
    3: "DECLINED",
    4: "FAILED",
    5: "COMPLETED",
}

OVERSEERR_MEDIA_STATUS = {
    1: "UNKNOWN",
    2: "PENDING",
    3: "PROCESSING",
    4: "PARTIALLY_AVAILABLE",
    5: "AVAILABLE",
}

ACTIVE_REQUEST_STATUSES = {1, 2, 4, 5}  # Exclude DECLINED (3)


class RemoveMediaError(RuntimeError):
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


def _read_overseerr_api_key(repo_root: Path, env: dict[str, str]) -> str:
    env_key = env.get("OVERSEERR_API_KEY", "").strip()
    if not _is_placeholder(env_key):
        return env_key
    config_root = _resolve_host_path(env.get("CONFIG_ROOT") or "./config", repo_root)
    settings_path = config_root / "overseerr" / "settings.json"
    if not settings_path.is_file():
        return ""
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return ""
    key = str((data.get("main") or {}).get("apiKey") or "").strip()
    return "" if _is_placeholder(key) else key


def _format_bytes(num_bytes: int | float | None) -> str:
    if not num_bytes or num_bytes <= 0:
        return "0 B"
    val = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.1f} TB"


def _norm(text: str | None) -> str:
    return " ".join((text or "").lower().split())


def _requester_label(req: dict[str, Any]) -> str:
    rb = req.get("requestedBy") or {}
    return str(rb.get("displayName") or rb.get("plexUsername") or rb.get("username") or rb.get("email") or f"user#{rb.get('id', '?')}")


def _requester_matches(req: dict[str, Any], user_filter: str) -> bool:
    needle = _norm(user_filter)
    if not needle:
        return True
    rb = req.get("requestedBy") or {}
    candidates = [
        str(rb.get("id") or ""),
        str(rb.get("displayName") or ""),
        str(rb.get("plexUsername") or ""),
        str(rb.get("username") or ""),
        str(rb.get("email") or ""),
    ]
    return any(needle == _norm(c) or (len(needle) >= 3 and needle in _norm(c)) for c in candidates if c)


def _extract_plex_guids(item: dict[str, Any]) -> dict[str, int]:
    ids: dict[str, int] = {}
    for g in item.get("Guid") or []:
        raw = str(g.get("id") or "")
        for prefix in ("tmdb://", "tvdb://"):
            if raw.startswith(prefix):
                try:
                    ids[prefix[:-3]] = int(raw[len(prefix):])
                except ValueError:
                    pass
    return ids


def _extract_plex_files(item: dict[str, Any]) -> list[str]:
    files: list[str] = []
    for media in item.get("Media") or []:
        for part in media.get("Part") or []:
            f = part.get("file")
            if f:
                files.append(str(f))
    return files


class HttpClient:
    """Tiny stdlib HTTP JSON client that never includes secrets in error messages."""

    def __init__(self, base_url: str, headers: dict[str, str] | None = None, timeout: float = 10.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.default_headers = dict(headers or {})
        self.timeout = timeout
        self._jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self._jar))

    def request_json(
        self,
        method: str,
        path: str,
        payload: Any | None = None,
        extra_headers: dict[str, str] | None = None,
        form_data: dict[str, str] | None = None,
        raw_response: bool = False,
    ) -> Any:
        url = f"{self.base_url}{path}"
        headers = {"Accept": "application/json", **self.default_headers, **(extra_headers or {})}
        data: bytes | None = None
        if form_data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            data = urllib.parse.urlencode(form_data).encode("utf-8")
        elif payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read()
                if raw_response:
                    return raw.decode("utf-8", "replace")
                if not raw:
                    return None
                text = raw.decode("utf-8", "replace").strip()
                if not text:
                    return None
                try:
                    return json.loads(text)
                except json.JSONDecodeError:
                    return text
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                body = exc.read(512).decode("utf-8", "replace").strip()
                if body:
                    detail = f" — {body[:180]}"
            except Exception:
                pass
            raise RemoveMediaError(f"{method.upper()} {self.base_url}{path} failed: HTTP {exc.code}{detail}") from None
        except urllib.error.URLError as exc:
            raise RemoveMediaError(f"{method.upper()} {self.base_url}{path} unreachable: {exc.reason}") from None


class StackClients:
    """Wraps all optional stack service clients discovered from env/config."""

    def __init__(self, repo_root: Path, args: argparse.Namespace, env: dict[str, str]) -> None:
        self.repo_root = repo_root
        self.env = env
        self.warnings: list[str] = []

        ov_key = _read_overseerr_api_key(repo_root, env)
        self.overseerr = (
            HttpClient(args.overseerr_url, {"X-Api-Key": ov_key}) if ov_key else None
        )
        if not self.overseerr:
            self.warnings.append("Overseerr API key unavailable (check config/overseerr/settings.json).")

        radarr_key = env.get("RADARR_API_KEY", "").strip()
        self.radarr = (
            HttpClient(args.radarr_url, {"X-Api-Key": radarr_key})
            if not _is_placeholder(radarr_key)
            else None
        )
        if not self.radarr:
            self.warnings.append("RADARR_API_KEY unavailable.")

        sonarr_key = env.get("SONARR_API_KEY", "").strip()
        self.sonarr = (
            HttpClient(args.sonarr_url, {"X-Api-Key": sonarr_key})
            if not _is_placeholder(sonarr_key)
            else None
        )
        if not self.sonarr:
            self.warnings.append("SONARR_API_KEY unavailable.")

        qbt_user = env.get("QBITTORRENT_USERNAME", "").strip()
        qbt_pass = env.get("QBITTORRENT_PASSWORD", "").strip()
        self._qbt_creds = (qbt_user, qbt_pass) if (not _is_placeholder(qbt_user) and not _is_placeholder(qbt_pass)) else None
        self._qbt_url = args.qbt_url.rstrip("/")
        self._qbt_logged_in = False
        self.qbt = (
            HttpClient(self._qbt_url, {"Referer": self._qbt_url, "Origin": self._qbt_url})
            if self._qbt_creds
            else None
        )
        if not self.qbt:
            self.warnings.append("QBITTORRENT_USERNAME/PASSWORD unavailable.")

        self.maintainerr = HttpClient(args.maintainerr_url) if args.maintainerr_url else None

        plex_token = env.get("PLEX_ADMIN_TOKEN", "").strip() or env.get("PLEX_LOCAL_TOKEN", "").strip()
        self.plex = (
            HttpClient(args.plex_url, {"X-Plex-Token": plex_token})
            if not _is_placeholder(plex_token)
            else None
        )
        if not self.plex:
            self.warnings.append("PLEX_ADMIN_TOKEN/PLEX_LOCAL_TOKEN unavailable.")

    def qbt_ensure_login(self) -> None:
        if not self.qbt or not self._qbt_creds or self._qbt_logged_in:
            return
        user, password = self._qbt_creds
        resp = self.qbt.request_json(
            "POST",
            "/api/v2/auth/login",
            form_data={"username": user, "password": password},
            raw_response=True,
        )
        if str(resp or "").strip().lower() == "fails.":
            raise RemoveMediaError("qBittorrent login rejected credentials.")
        self._qbt_logged_in = True


def _fetch_all_overseerr_requests(client: HttpClient) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    take = 50
    skip = 0
    while True:
        page = client.request_json("GET", f"/api/v1/request?take={take}&skip={skip}&filter=all")
        batch = (page or {}).get("results") or []
        results.extend(batch)
        total = int(((page or {}).get("pageInfo") or {}).get("results") or len(results))
        skip += len(batch)
        if not batch or skip >= total:
            break
    return results


def _fetch_overseerr_detail(client: HttpClient, media_type: str, tmdb_id: int, cache: dict[tuple[str, int], dict[str, Any]]) -> dict[str, Any]:
    key = (media_type, tmdb_id)
    if key in cache:
        return cache[key]
    endpoint = f"/api/v1/movie/{tmdb_id}" if media_type == "movie" else f"/api/v1/tv/{tmdb_id}"
    try:
        detail = client.request_json("GET", endpoint) or {}
    except RemoveMediaError:
        detail = {}
    cache[key] = detail
    return detail


def _fetch_arr_queue(client: HttpClient, is_tv: bool) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    page = 1
    page_size = 100
    extra = "includeSeries=true" if is_tv else "includeMovie=true"
    while True:
        data = client.request_json("GET", f"/api/v3/queue?page={page}&pageSize={page_size}&{extra}") or {}
        batch = data.get("records") or []
        records.extend(batch)
        total = int(data.get("totalRecords") or len(records))
        if not batch or len(records) >= total:
            break
        page += 1
    return records


def _fetch_plex_library(client: HttpClient) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    secs_resp = client.request_json("GET", "/library/sections") or {}
    sections = (secs_resp.get("MediaContainer") or {}).get("Directory") or []
    for sec in sections:
        sec_key = str(sec.get("key") or "")
        sec_type = str(sec.get("type") or "")
        if sec_type not in ("movie", "show") or not sec_key:
            continue
        data = client.request_json("GET", f"/library/sections/{sec_key}/all?includeGuids=1") or {}
        for md in (data.get("MediaContainer") or {}).get("Metadata") or []:
            guids = _extract_plex_guids(md)
            items.append({
                "sectionId": sec_key,
                "sectionTitle": sec.get("title") or "",
                "mediaType": "movie" if sec_type == "movie" else "tv",
                "ratingKey": str(md.get("ratingKey") or ""),
                "title": str(md.get("title") or ""),
                "year": md.get("year"),
                "tmdbId": guids.get("tmdb"),
                "tvdbId": guids.get("tvdb"),
                "files": _extract_plex_files(md),
            })
    return items


def _fetch_maintainerr_state(client: HttpClient) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    collection_hits: list[dict[str, Any]] = []
    cols = client.request_json("GET", "/api/collections") or []
    if isinstance(cols, list):
        for col in cols:
            col_id = col.get("id")
            col_title = col.get("title") or f"collection#{col_id}"
            if col_id is None:
                continue
            page = 1
            while True:
                data = client.request_json("GET", f"/api/collections/media/{col_id}/content/{page}") or {}
                items = data.get("items") or []
                for it in items:
                    collection_hits.append({
                        "collectionId": col_id,
                        "collectionTitle": col_title,
                        "mediaServerId": str(it.get("mediaServerId") or ""),
                        "tmdbId": it.get("tmdbId"),
                        "title": it.get("title") or "",
                    })
                total = int(data.get("totalSize") or len(items))
                if not items or page * max(len(items), 1) >= total or len(items) < 25:
                    break
                page += 1
    exclusions = client.request_json("GET", "/api/rules/exclusion") or []
    return collection_hits, (exclusions if isinstance(exclusions, list) else [])


def _req_season_numbers(req: dict[str, Any]) -> list[int]:
    return sorted({
        int(s["seasonNumber"])
        for s in (req.get("seasons") or [])
        if s.get("seasonNumber") is not None
    })


def _item_year(detail: dict[str, Any], media_type: str) -> int | None:
    raw = detail.get("releaseDate") if media_type == "movie" else detail.get("firstAirDate")
    if raw and len(str(raw)) >= 4 and str(raw)[:4].isdigit():
        return int(str(raw)[:4])
    return None


def _item_title(detail: dict[str, Any], media_type: str) -> str:
    if media_type == "movie":
        return str(detail.get("title") or detail.get("originalTitle") or "")
    return str(detail.get("name") or detail.get("originalName") or "")


def _get_user_quota(client: HttpClient | None, user_id: int | None) -> dict[str, Any] | None:
    if not client or not user_id:
        return None
    try:
        return client.request_json("GET", f"/api/v1/user/{user_id}/quota")
    except RemoveMediaError:
        return None


def _format_quota_line(quota: dict[str, Any] | None, media_type: str) -> str:
    if not quota:
        return "unavailable"
    bucket = quota.get("movie" if media_type == "movie" else "tv") or {}
    used = bucket.get("used")
    limit = bucket.get("limit")
    days = bucket.get("days")
    if limit in (0, None):
        return f"{used} used / unlimited ({days}d)"
    return f"{used}/{limit} used ({days}d window)"


def collect_snapshot(clients: StackClients) -> dict[str, Any]:
    snap: dict[str, Any] = {
        "overseerr_requests": [],
        "overseerr_details": {},
        "radarr_movies": [],
        "radarr_queue": [],
        "sonarr_series": [],
        "sonarr_queue": [],
        "qbt_torrents": [],
        "plex_items": [],
        "maintainerr_collection_items": [],
        "maintainerr_exclusions": [],
        "warnings": list(clients.warnings),
    }

    if clients.overseerr:
        try:
            snap["overseerr_requests"] = _fetch_all_overseerr_requests(clients.overseerr)
        except RemoveMediaError as exc:
            snap["warnings"].append(str(exc))

    if clients.radarr:
        try:
            snap["radarr_movies"] = clients.radarr.request_json("GET", "/api/v3/movie") or []
            snap["radarr_queue"] = _fetch_arr_queue(clients.radarr, is_tv=False)
        except RemoveMediaError as exc:
            snap["warnings"].append(str(exc))

    if clients.sonarr:
        try:
            snap["sonarr_series"] = clients.sonarr.request_json("GET", "/api/v3/series") or []
            snap["sonarr_queue"] = _fetch_arr_queue(clients.sonarr, is_tv=True)
        except RemoveMediaError as exc:
            snap["warnings"].append(str(exc))

    if clients.qbt:
        try:
            clients.qbt_ensure_login()
            snap["qbt_torrents"] = clients.qbt.request_json("GET", "/api/v2/torrents/info") or []
        except RemoveMediaError as exc:
            snap["warnings"].append(str(exc))

    if clients.plex:
        try:
            snap["plex_items"] = _fetch_plex_library(clients.plex)
        except RemoveMediaError as exc:
            snap["warnings"].append(str(exc))

    if clients.maintainerr:
        try:
            col_items, excls = _fetch_maintainerr_state(clients.maintainerr)
            snap["maintainerr_collection_items"] = col_items
            snap["maintainerr_exclusions"] = excls
        except RemoveMediaError as exc:
            snap["warnings"].append(str(exc))

    return snap


def _list_stuck_requests(clients: StackClients, snap: dict[str, Any], as_json: bool) -> int:
    radarr_by_tmdb = {int(m["tmdbId"]): m for m in snap["radarr_movies"] if m.get("tmdbId")}
    sonarr_by_tvdb = {int(s["tvdbId"]): s for s in snap["sonarr_series"] if s.get("tvdbId")}
    sonarr_by_id = {int(s["id"]): s for s in snap["sonarr_series"] if s.get("id")}
    radarr_q_by_movie: dict[int, list[dict[str, Any]]] = {}
    for q in snap["radarr_queue"]:
        if q.get("movieId") is not None:
            radarr_q_by_movie.setdefault(int(q["movieId"]), []).append(q)
    sonarr_q_by_series: dict[int, list[dict[str, Any]]] = {}
    for q in snap["sonarr_queue"]:
        if q.get("seriesId") is not None:
            sonarr_q_by_series.setdefault(int(q["seriesId"]), []).append(q)

    rows: list[dict[str, Any]] = []
    for req in snap["overseerr_requests"]:
        media = req.get("media") or {}
        mtype = str(req.get("type") or media.get("mediaType") or "")
        m_status = int(media.get("status") or 0)
        r_status = int(req.get("status") or 0)
        tmdb_id = media.get("tmdbId")
        tvdb_id = media.get("tvdbId")
        ext_id = media.get("externalServiceId")

        if m_status == 5:
            continue
        if r_status == 3:  # DECLINED
            continue

        detail = (
            _fetch_overseerr_detail(clients.overseerr, mtype, int(tmdb_id), snap["overseerr_details"])
            if (clients.overseerr and tmdb_id)
            else {}
        )
        title = _item_title(detail, mtype) or f"{mtype} tmdb:{tmdb_id}"
        year = _item_year(detail, mtype)

        arr_state = "not in Arr"
        queue_count = 0
        has_files = False
        if mtype == "movie":
            m_obj = radarr_by_tmdb.get(int(tmdb_id)) if tmdb_id else None
            if m_obj:
                has_files = bool(m_obj.get("hasFile"))
                qs = radarr_q_by_movie.get(int(m_obj["id"]), [])
                queue_count = len(qs)
                if has_files:
                    arr_state = "downloaded"
                elif qs:
                    arr_state = f"queue:{','.join(sorted({str(q.get('status') or '?') for q in qs}))}"
                else:
                    arr_state = "monitored, 0 queue" if m_obj.get("monitored") else "unmonitored, 0 files"
        else:
            s_obj = (sonarr_by_id.get(int(ext_id)) if ext_id else None) or (sonarr_by_tvdb.get(int(tvdb_id)) if tvdb_id else None)
            if s_obj:
                req_seasons = set(_req_season_numbers(req))
                qs = [
                    q for q in sonarr_q_by_series.get(int(s_obj["id"]), [])
                    if not req_seasons or q.get("seasonNumber") in req_seasons
                ]
                queue_count = len(qs)
                if req_seasons:
                    ep_files = sum(
                        int((s.get("statistics") or {}).get("episodeFileCount") or 0)
                        for s in (s_obj.get("seasons") or [])
                        if s.get("seasonNumber") in req_seasons
                    )
                else:
                    ep_files = int((s_obj.get("statistics") or {}).get("episodeFileCount") or 0)
                has_files = ep_files > 0
                if qs:
                    arr_state = f"files:{ep_files}, queue:{queue_count} ({','.join(sorted({str(q.get('status') or '?') for q in qs}))})"
                else:
                    arr_state = f"files:{ep_files}, 0 queue"

        rows.append({
            "requestId": req.get("id"),
            "type": mtype,
            "title": title,
            "year": year,
            "tmdbId": tmdb_id,
            "seasons": _req_season_numbers(req) if mtype == "tv" else None,
            "requester": _requester_label(req),
            "createdAt": str(req.get("createdAt") or "")[:10],
            "requestStatus": OVERSEERR_REQUEST_STATUS.get(r_status, str(r_status)),
            "mediaStatus": OVERSEERR_MEDIA_STATUS.get(m_status, str(m_status)),
            "hasFiles": has_files,
            "queueCount": queue_count,
            "arrState": arr_state,
        })

    if as_json:
        print(json.dumps({"requests": rows, "warnings": snap["warnings"]}, indent=2))
        return 0

    for w in snap["warnings"]:
        print(f"[warn] {w}")
    if not rows:
        print("No non-AVAILABLE Overseerr requests found.")
        return 0
    print(f"Non-AVAILABLE Overseerr requests ({len(rows)}):")
    for r in rows:
        yr = f" ({r['year']})" if r["year"] else ""
        sea = f" S{','.join(str(s) for s in r['seasons'])}" if r["seasons"] else ""
        print(
            f"  #{r['requestId']} [{r['type']}] {r['title']}{yr}{sea} | "
            f"by {r['requester']} ({r['createdAt']}) | "
            f"req={r['requestStatus']} media={r['mediaStatus']} | {r['arrState']}"
        )
    return 0


def _resolve_target(clients: StackClients, snap: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    """Resolve a single target movie/TV item across all stack services."""
    ov_reqs = snap["overseerr_requests"]
    radarr_movies = snap["radarr_movies"]
    sonarr_series = snap["sonarr_series"]
    plex_items = snap["plex_items"]

    selected_req: dict[str, Any] | None = None
    media_type: str | None = args.type
    tmdb_id: int | None = args.tmdb
    tvdb_id: int | None = args.tvdb
    title_hint: str | None = args.title
    year_hint: int | None = args.year

    # 1. Exact Overseerr request ID takes priority.
    if args.request_id is not None:
        selected_req = next((r for r in ov_reqs if int(r.get("id") or -1) == args.request_id), None)
        if not selected_req:
            raise RemoveMediaError(f"Overseerr request #{args.request_id} not found.")
        media = selected_req.get("media") or {}
        media_type = str(selected_req.get("type") or media.get("mediaType") or "")
        tmdb_id = int(media["tmdbId"]) if media.get("tmdbId") else tmdb_id
        tvdb_id = int(media["tvdbId"]) if media.get("tvdbId") else tvdb_id
    elif tmdb_id is None and tvdb_id is None and title_hint:
        # Match across Overseerr, Radarr, Sonarr, and Plex to collect candidate keys.
        q = _norm(title_hint)
        candidates: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, int | None, int | None, str]] = set()

        def _add_candidate(mt: str, tid: int | None, tvd: int | None, title: str, yr: int | None, exact: bool, source: str) -> None:
            if args.type and mt != args.type:
                return
            if year_hint is not None and yr is not None and int(yr) != year_hint:
                return
            key = (mt, tid, tvd, _norm(title))
            if key in seen_keys:
                return
            seen_keys.add(key)
            candidates.append({
                "mediaType": mt,
                "tmdbId": tid,
                "tvdbId": tvd,
                "title": title,
                "year": yr,
                "exact": exact,
                "source": source,
            })

        for m in radarr_movies:
            t = str(m.get("title") or "")
            if q in _norm(t):
                _add_candidate("movie", int(m["tmdbId"]) if m.get("tmdbId") else None, None, t, m.get("year"), _norm(t) == q, "radarr")

        for s in sonarr_series:
            t = str(s.get("title") or "")
            if q in _norm(t):
                _add_candidate(
                    "tv",
                    int(s["tmdbId"]) if s.get("tmdbId") else None,
                    int(s["tvdbId"]) if s.get("tvdbId") else None,
                    t,
                    s.get("year"),
                    _norm(t) == q,
                    "sonarr",
                )

        for p in plex_items:
            t = p["title"]
            if q in _norm(t):
                _add_candidate(p["mediaType"], p["tmdbId"], p["tvdbId"], t, p["year"], _norm(t) == q, "plex")

        if clients.overseerr:
            for r in ov_reqs:
                media = r.get("media") or {}
                mt = str(r.get("type") or media.get("mediaType") or "")
                if args.type and mt != args.type:
                    continue
                if args.user and not _requester_matches(r, args.user):
                    continue
                tid = int(media["tmdbId"]) if media.get("tmdbId") else None
                if not tid:
                    continue
                detail = _fetch_overseerr_detail(clients.overseerr, mt, tid, snap["overseerr_details"])
                t = _item_title(detail, mt)
                yr = _item_year(detail, mt)
                if t and q in _norm(t):
                    _add_candidate(
                        mt,
                        tid,
                        int(media["tvdbId"]) if media.get("tvdbId") else None,
                        t,
                        yr,
                        _norm(t) == q,
                        "overseerr",
                    )

        if not candidates:
            raise RemoveMediaError(f"No movie or TV show matching '{title_hint}' found in Overseerr, Radarr, Sonarr, or Plex.")

        # Prefer exact title matches when there are both exact and partial matches.
        exact = [c for c in candidates if c["exact"]]
        if len(exact) == 1:
            candidates = exact
        if len(candidates) > 1:
            # Merge entries that refer to the same tmdbId or tvdbId.
            deduped: list[dict[str, Any]] = []
            for c in candidates:
                merged = False
                for d in deduped:
                    if d["mediaType"] == c["mediaType"] and (
                        (d["tmdbId"] and d["tmdbId"] == c["tmdbId"])
                        or (d["tvdbId"] and d["tvdbId"] == c["tvdbId"])
                    ):
                        d["tmdbId"] = d["tmdbId"] or c["tmdbId"]
                        d["tvdbId"] = d["tvdbId"] or c["tvdbId"]
                        d["year"] = d["year"] or c["year"]
                        merged = True
                        break
                if not merged:
                    deduped.append(dict(c))
            candidates = deduped

        if len(candidates) > 1:
            desc = "; ".join(
                f"{c['mediaType']}: {c['title']} ({c['year'] or '?'}) [tmdb={c['tmdbId'] or '-'} tvdb={c['tvdbId'] or '-'}]"
                for c in candidates
            )
            raise RemoveMediaError(f"Ambiguous title '{title_hint}' — narrow with --type, --year, --tmdb, or --request-id: {desc}")

        chosen = candidates[0]
        media_type = chosen["mediaType"]
        tmdb_id = chosen["tmdbId"]
        tvdb_id = chosen["tvdbId"]
        title_hint = chosen["title"]
        year_hint = chosen["year"]

    if tmdb_id is None and tvdb_id is None:
        raise RemoveMediaError("Specify --title, --tmdb, --tvdb, or --request-id (or use --list-stuck).")

    # Cross-link IDs from Radarr/Sonarr/Overseerr/Plex.
    radarr_movie = None
    if media_type in (None, "movie"):
        for m in radarr_movies:
            if tmdb_id and int(m.get("tmdbId") or 0) == tmdb_id:
                radarr_movie = m
                media_type = "movie"
                title_hint = title_hint or str(m.get("title") or "")
                year_hint = year_hint or m.get("year")
                break

    sonarr_show = None
    if media_type in (None, "tv"):
        for s in sonarr_series:
            if (tvdb_id and int(s.get("tvdbId") or 0) == tvdb_id) or (tmdb_id and int(s.get("tmdbId") or 0) == tmdb_id):
                sonarr_show = s
                media_type = "tv"
                tmdb_id = tmdb_id or (int(s["tmdbId"]) if s.get("tmdbId") else None)
                tvdb_id = tvdb_id or (int(s["tvdbId"]) if s.get("tvdbId") else None)
                title_hint = title_hint or str(s.get("title") or "")
                year_hint = year_hint or s.get("year")
                break

    # Match all Overseerr requests for the same media.
    all_matching_reqs: list[dict[str, Any]] = []
    ov_media: dict[str, Any] | None = None
    for r in ov_reqs:
        media = r.get("media") or {}
        mt = str(r.get("type") or media.get("mediaType") or "")
        if media_type and mt != media_type:
            continue
        match = (
            (tmdb_id and int(media.get("tmdbId") or 0) == tmdb_id)
            or (tvdb_id and int(media.get("tvdbId") or 0) == tvdb_id)
            or (selected_req and r.get("id") == selected_req.get("id"))
        )
        if match:
            all_matching_reqs.append(r)
            ov_media = ov_media or media
            media_type = media_type or mt
            tmdb_id = tmdb_id or (int(media["tmdbId"]) if media.get("tmdbId") else None)
            tvdb_id = tvdb_id or (int(media["tvdbId"]) if media.get("tvdbId") else None)

    if media_type is None:
        media_type = "movie" if radarr_movie else ("tv" if sonarr_show else None)

    # Fetch title/year from Overseerr detail if still missing.
    if clients.overseerr and tmdb_id and media_type:
        detail = _fetch_overseerr_detail(clients.overseerr, media_type, tmdb_id, snap["overseerr_details"])
        if detail:
            title_hint = title_hint or _item_title(detail, media_type)
            year_hint = year_hint or _item_year(detail, media_type)

    # Match Plex item(s).
    plex_matches: list[dict[str, Any]] = []
    rating_key = str((ov_media or {}).get("ratingKey") or "")
    for p in plex_items:
        if media_type and p["mediaType"] != media_type:
            continue
        if (
            (rating_key and p["ratingKey"] == rating_key)
            or (tmdb_id and p["tmdbId"] == tmdb_id)
            or (tvdb_id and p["tvdbId"] == tvdb_id)
            or (title_hint and _norm(p["title"]) == _norm(title_hint) and (not year_hint or not p["year"] or int(p["year"]) == int(year_hint)))
        ):
            plex_matches.append(p)
            media_type = media_type or p["mediaType"]
            tmdb_id = tmdb_id or p["tmdbId"]
            tvdb_id = tvdb_id or p["tvdbId"]
            title_hint = title_hint or p["title"]
            year_hint = year_hint or p["year"]

    # Match Arr queue items.
    queue_matches: list[dict[str, Any]] = []
    if media_type == "movie" and radarr_movie:
        mid = int(radarr_movie["id"])
        queue_matches = [q for q in snap["radarr_queue"] if int(q.get("movieId") or -1) == mid]
    elif media_type == "tv" and sonarr_show:
        sid = int(sonarr_show["id"])
        queue_matches = [q for q in snap["sonarr_queue"] if int(q.get("seriesId") or -1) == sid]

    # Match qBittorrent torrents by lowercase downloadId hash.
    download_hashes = {str(q.get("downloadId") or "").lower() for q in queue_matches if q.get("downloadId")}
    qbt_matches = [
        t for t in snap["qbt_torrents"]
        if str(t.get("hash") or "").lower() in download_hashes
    ]

    # Match Maintainerr collection items and exclusions.
    plex_rks = {p["ratingKey"] for p in plex_matches if p["ratingKey"]}
    if rating_key:
        plex_rks.add(rating_key)
    maint_col_matches = [
        c for c in snap["maintainerr_collection_items"]
        if (c["mediaServerId"] and c["mediaServerId"] in plex_rks)
        or (tmdb_id and c.get("tmdbId") and int(c["tmdbId"]) == tmdb_id)
    ]
    maint_excl_matches = [
        e for e in snap["maintainerr_exclusions"]
        if (str(e.get("mediaServerId") or "") in plex_rks)
        or (tmdb_id and e.get("tmdbId") and int(e["tmdbId"]) == tmdb_id)
    ]

    # Filter which Overseerr requests are targeted by this run.
    target_reqs: list[dict[str, Any]]
    if selected_req is not None:
        target_reqs = [selected_req]
    elif args.user:
        target_reqs = [r for r in all_matching_reqs if _requester_matches(r, args.user)]
        if not target_reqs and all_matching_reqs:
            who = ", ".join(_requester_label(r) for r in all_matching_reqs)
            raise RemoveMediaError(f"No request by '{args.user}' found for {title_hint} (existing requesters: {who}).")
    else:
        target_reqs = list(all_matching_reqs)

    return {
        "mediaType": media_type or "unknown",
        "title": title_hint or f"tmdb:{tmdb_id or '?'}",
        "year": year_hint,
        "tmdbId": tmdb_id,
        "tvdbId": tvdb_id,
        "ov_media": ov_media,
        "all_requests": all_matching_reqs,
        "target_requests": target_reqs,
        "radarr_movie": radarr_movie,
        "sonarr_series": sonarr_show,
        "queue_matches": queue_matches,
        "qbt_matches": qbt_matches,
        "plex_matches": plex_matches,
        "maintainerr_collection_matches": maint_col_matches,
        "maintainerr_exclusion_matches": maint_excl_matches,
    }


def _build_plan(
    clients: StackClients,
    target: dict[str, Any],
    args: argparse.Namespace,
) -> dict[str, Any]:
    """Evaluate safety guards and produce an explicit, ordered action plan."""
    mode: str = args.mode
    mtype: str = target["mediaType"]
    ov_media = target["ov_media"] or {}
    radarr_movie = target["radarr_movie"]
    sonarr_series = target["sonarr_series"]
    plex_matches = target["plex_matches"]
    all_reqs = target["all_requests"]
    target_reqs = target["target_requests"]
    requested_seasons_filter = sorted(set(args.season or []))

    actions: list[dict[str, Any]] = []
    blockers: list[str] = []
    notes: list[str] = []

    if mode == "request-only":
        if not target_reqs:
            blockers.append("No matching Overseerr request found (use --mode full to remove Arr/Plex media directly).")
        if mtype == "tv" and requested_seasons_filter:
            # Narrow target_reqs to requests touching the requested season filter.
            narrowed = [
                r for r in target_reqs
                if (not _req_season_numbers(r)) or bool(set(_req_season_numbers(r)) & set(requested_seasons_filter))
            ]
            if not narrowed:
                blockers.append(f"No matching Overseerr request covers season(s) {requested_seasons_filter}.")
            target_reqs = narrowed
            target["target_requests"] = target_reqs

        target_req_ids = {int(r["id"]) for r in target_reqs if r.get("id") is not None}
        remaining_reqs = [
            r for r in all_reqs
            if int(r.get("id") or -1) not in target_req_ids and int(r.get("status") or 0) in ACTIVE_REQUEST_STATUSES
        ]

        # Safety stop: refuse complete downloads in request-only mode.
        completed_seasons: set[int] = set()
        target_seasons: set[int] = set()
        if mtype == "movie":
            if int(ov_media.get("status") or 0) == 5:
                blockers.append("Movie is AVAILABLE in Overseerr. Refusing --mode request-only (use --mode full only with user confirmation).")
            if radarr_movie and radarr_movie.get("hasFile"):
                blockers.append("Movie already has a file on disk in Radarr. Refusing --mode request-only (use --mode full only with user confirmation).")
            if plex_matches:
                blockers.append("Movie is already present in Plex. Refusing --mode request-only (use --mode full only with user confirmation).")
        elif mtype == "tv":
            for r in target_reqs:
                r_seasons = _req_season_numbers(r)
                if r_seasons:
                    target_seasons.update(r_seasons)
                elif sonarr_series:
                    target_seasons.update(
                        int(s["seasonNumber"])
                        for s in (sonarr_series.get("seasons") or [])
                        if int(s.get("seasonNumber") or 0) > 0
                    )
            if requested_seasons_filter:
                target_seasons &= set(requested_seasons_filter)

            for r in target_reqs:
                for s in (r.get("seasons") or []):
                    sn = s.get("seasonNumber")
                    if sn is not None and int(s.get("status") or 0) == 5 and (not requested_seasons_filter or int(sn) in requested_seasons_filter):
                        completed_seasons.add(int(sn))
            if sonarr_series:
                for s in (sonarr_series.get("seasons") or []):
                    sn = s.get("seasonNumber")
                    ep_files = int((s.get("statistics") or {}).get("episodeFileCount") or 0)
                    if sn is not None and ep_files > 0 and (not target_seasons or int(sn) in target_seasons):
                        completed_seasons.add(int(sn))

            if completed_seasons:
                if args.allow_partial_tv and (target_seasons - completed_seasons):
                    notes.append(
                        f"Completed season(s) {sorted(completed_seasons)} already have files and will NOT be touched; "
                        f"only un-downloaded season(s) {sorted(target_seasons - completed_seasons)} will be unmonitored/cancelled in Sonarr."
                    )
                else:
                    blockers.append(
                        f"TV season(s) {sorted(completed_seasons)} already have files / are AVAILABLE. "
                        "Refusing --mode request-only (pass --allow-partial-tv to leave completed seasons intact, "
                        "or use --mode full only with user confirmation)."
                    )
            elif int(ov_media.get("status") or 0) == 5:
                blockers.append("TV show is marked AVAILABLE in Overseerr. Refusing --mode request-only.")

            # If a single target request covers both completed and un-downloaded seasons, note the quota impact.
            if args.allow_partial_tv and completed_seasons:
                for r in target_reqs:
                    r_sn = set(_req_season_numbers(r))
                    if r_sn & completed_seasons:
                        notes.append(
                            f"Overseerr request #{r.get('id')} spans completed season(s) {sorted(r_sn & completed_seasons)} too; "
                            "deleting it will refund all seasons in that request."
                        )

        # Compute seasons/items still wanted by OTHER users' active requests.
        other_wanted_seasons: set[int] = set()
        other_wants_all_seasons = False
        for r in remaining_reqs:
            rs = _req_season_numbers(r)
            if rs:
                other_wanted_seasons.update(rs)
            else:
                other_wants_all_seasons = True

        incomplete_seasons = sorted(target_seasons - completed_seasons)
        arr_cleanup_allowed = (not remaining_reqs) if mtype == "movie" else (
            not other_wants_all_seasons and bool(set(incomplete_seasons) - other_wanted_seasons)
        )
        seasons_to_stop = sorted(set(incomplete_seasons) - other_wanted_seasons) if mtype == "tv" else []

        if len(target_reqs) > 1:
            who = ", ".join(f"#{r['id']} ({_requester_label(r)})" for r in target_reqs)
            notes.append(f"Targeting {len(target_reqs)} requests ({who}); pass --request-id or --user to cancel only one requester.")
        if remaining_reqs:
            who = ", ".join(f"#{r['id']} ({_requester_label(r)})" for r in remaining_reqs)
            notes.append(f"Other active Overseerr request(s) remain: {who}.")

        # 1. Queue + incomplete qBittorrent torrents (only if no other requester wants it).
        if arr_cleanup_allowed:
            q_matches = [
                q for q in target["queue_matches"]
                if mtype == "movie" or (q.get("seasonNumber") in seasons_to_stop)
            ]
            q_hashes = {str(q.get("downloadId") or "").lower() for q in q_matches if q.get("downloadId")}
            for q in q_matches:
                actions.append({
                    "step": "arr_queue_delete",
                    "service": "sonarr" if mtype == "tv" else "radarr",
                    "id": q.get("id"),
                    "blocklist": bool(args.blocklist),
                    "description": f"Remove {'Sonarr' if mtype == 'tv' else 'Radarr'} queue item #{q.get('id')} ({q.get('title')}) with removeFromClient=true, skipRedownload=true, blocklist={str(bool(args.blocklist)).lower()}",
                })
            for t in target["qbt_matches"]:
                thash = str(t.get("hash") or "").lower()
                if thash not in q_hashes:
                    continue
                progress = float(t.get("progress") or 0.0)
                if progress >= 1.0 and str(t.get("state") or "") not in ("missingFiles", "error"):
                    notes.append(f"Skipping completed qBittorrent torrent '{t.get('name')}' (progress 100%).")
                    continue
                actions.append({
                    "step": "qbt_delete",
                    "hash": thash,
                    "description": f"Ensure incomplete qBittorrent torrent '{t.get('name')}' ({progress*100:.1f}%, state={t.get('state')}) is removed with partial data",
                })
        elif mtype == "movie" and remaining_reqs:
            notes.append("Keeping Radarr movie and queue intact because another user has an active request.")

        # 2. Overseerr request(s) deletion (refunds rolling quota).
        for r in target_reqs:
            actions.append({
                "step": "overseerr_request_delete",
                "id": r.get("id"),
                "userId": (r.get("requestedBy") or {}).get("id"),
                "requester": _requester_label(r),
                "description": f"Delete Overseerr request #{r.get('id')} by {_requester_label(r)} (refunds quota slot)",
            })

        # 3. Orphaned Overseerr media record (only if no other requests and nothing available on disk).
        ov_media_id = ov_media.get("id")
        ov_status = int(ov_media.get("status") or 0)
        has_any_disk_files = (
            bool(radarr_movie and radarr_movie.get("hasFile"))
            if mtype == "movie"
            else bool(sonarr_series and int((sonarr_series.get("statistics") or {}).get("episodeFileCount") or 0) > 0)
        )
        if ov_media_id and not remaining_reqs and ov_status not in (4, 5) and not has_any_disk_files and not plex_matches:
            actions.append({
                "step": "overseerr_media_delete",
                "id": ov_media_id,
                "description": f"Delete orphaned Overseerr media record #{ov_media_id} so title resets to unrequested",
            })

        # 4. Radarr/Sonarr cleanup (never delete files in request-only mode!).
        if mtype == "movie" and radarr_movie and not remaining_reqs and not radarr_movie.get("hasFile"):
            if args.keep_unmonitored:
                if radarr_movie.get("monitored"):
                    actions.append({
                        "step": "radarr_unmonitor",
                        "id": radarr_movie["id"],
                        "description": f"Unmonitor Radarr movie #{radarr_movie['id']} ({radarr_movie.get('title')})",
                    })
            else:
                actions.append({
                    "step": "radarr_delete",
                    "id": radarr_movie["id"],
                    "deleteFiles": False,
                    "description": f"Delete zero-file Radarr movie #{radarr_movie['id']} ({radarr_movie.get('title')}) with deleteFiles=false",
                })
        elif mtype == "tv" and sonarr_series and seasons_to_stop:
            total_ep_files = int((sonarr_series.get("statistics") or {}).get("episodeFileCount") or 0)
            if total_ep_files == 0 and not remaining_reqs and not args.keep_unmonitored:
                actions.append({
                    "step": "sonarr_delete",
                    "id": sonarr_series["id"],
                    "deleteFiles": False,
                    "description": f"Delete zero-file Sonarr series #{sonarr_series['id']} ({sonarr_series.get('title')}) with deleteFiles=false",
                })
            else:
                actions.append({
                    "step": "sonarr_unmonitor_seasons",
                    "id": sonarr_series["id"],
                    "seasons": seasons_to_stop,
                    "description": f"Unmonitor Sonarr season(s) {seasons_to_stop} on series #{sonarr_series['id']} ({sonarr_series.get('title')})",
                })

    else:
        # --mode full: comprehensive library removal (routes files through /media/.trash).
        if mtype == "tv" and requested_seasons_filter:
            # Partial-season full purge.
            if not sonarr_series:
                blockers.append("TV series not found in Sonarr — cannot safely remove single season(s) through /media/.trash.")
            # 1. Queue & qBittorrent matching requested seasons.
            q_matches = [q for q in target["queue_matches"] if q.get("seasonNumber") in requested_seasons_filter]
            q_hashes = {str(q.get("downloadId") or "").lower() for q in q_matches if q.get("downloadId")}
            for q in q_matches:
                actions.append({
                    "step": "arr_queue_delete",
                    "service": "sonarr",
                    "id": q.get("id"),
                    "blocklist": bool(args.blocklist),
                    "description": f"Remove Sonarr queue item #{q.get('id')} ({q.get('title')}) with removeFromClient=true, skipRedownload=true, blocklist={str(bool(args.blocklist)).lower()}",
                })
            for t in target["qbt_matches"]:
                if str(t.get("hash") or "").lower() in q_hashes:
                    actions.append({
                        "step": "qbt_delete",
                        "hash": str(t.get("hash") or "").lower(),
                        "description": f"Ensure qBittorrent torrent '{t.get('name')}' is removed with /downloads payload",
                    })
            # 2. Overseerr requests covering ONLY the target season(s).
            for r in all_reqs:
                r_sn = set(_req_season_numbers(r))
                if r_sn and r_sn.issubset(set(requested_seasons_filter)):
                    actions.append({
                        "step": "overseerr_request_delete",
                        "id": r.get("id"),
                        "userId": (r.get("requestedBy") or {}).get("id"),
                        "requester": _requester_label(r),
                        "description": f"Delete Overseerr request #{r.get('id')} by {_requester_label(r)} (covers season(s) {sorted(r_sn)}; refunds quota)",
                    })
                elif (not r_sn) or (r_sn & set(requested_seasons_filter)):
                    notes.append(
                        f"Overseerr request #{r.get('id')} by {_requester_label(r)} also covers other season(s) ({sorted(r_sn) if r_sn else 'all'}) — leaving request intact."
                    )
            # 3. Unmonitor target season(s) and delete their episode files via Sonarr (/media/.trash).
            if sonarr_series:
                actions.append({
                    "step": "sonarr_unmonitor_seasons",
                    "id": sonarr_series["id"],
                    "seasons": requested_seasons_filter,
                    "description": f"Unmonitor Sonarr season(s) {requested_seasons_filter} on series #{sonarr_series['id']} ({sonarr_series.get('title')})",
                })
                actions.append({
                    "step": "sonarr_delete_season_files",
                    "id": sonarr_series["id"],
                    "seasons": requested_seasons_filter,
                    "description": f"Delete episode files for season(s) {requested_seasons_filter} via Sonarr (moves to /media/.trash for 14 days)",
                })
        else:
            # Whole movie or whole TV series purge.
            is_plex_only = bool(plex_matches) and not radarr_movie and not sonarr_series
            if is_plex_only:
                files = [f for p in plex_matches for f in p["files"]]
                blockers.append(
                    "Plex-only / pre-stack item (not managed by Radarr or Sonarr). "
                    "Refusing automatic deletion so files do not bypass the 14-day /media/.trash Recycle Bin. "
                    f"Plex file path(s): {files or 'unknown'}."
                )

            # 1. Queue + qBittorrent.
            for q in target["queue_matches"]:
                svc = "sonarr" if mtype == "tv" else "radarr"
                actions.append({
                    "step": "arr_queue_delete",
                    "service": svc,
                    "id": q.get("id"),
                    "blocklist": bool(args.blocklist),
                    "description": f"Remove {svc.title()} queue item #{q.get('id')} ({q.get('title')}) with removeFromClient=true, skipRedownload=true, blocklist={str(bool(args.blocklist)).lower()}",
                })
            for t in target["qbt_matches"]:
                actions.append({
                    "step": "qbt_delete",
                    "hash": str(t.get("hash") or "").lower(),
                    "description": f"Ensure qBittorrent torrent '{t.get('name')}' ({float(t.get('progress') or 0)*100:.1f}%) is removed with /downloads payload",
                })

            # 2. Overseerr requests + media record.
            for r in all_reqs:
                actions.append({
                    "step": "overseerr_request_delete",
                    "id": r.get("id"),
                    "userId": (r.get("requestedBy") or {}).get("id"),
                    "requester": _requester_label(r),
                    "description": f"Delete Overseerr request #{r.get('id')} by {_requester_label(r)} (refunds quota if within rolling window)",
                })
            if ov_media.get("id"):
                actions.append({
                    "step": "overseerr_media_delete",
                    "id": ov_media["id"],
                    "description": f"Delete Overseerr media record #{ov_media['id']} so it resets cleanly to unrequested",
                })

            # 3. Radarr / Sonarr deleteFiles=true (moves to /media/.trash).
            if mtype == "movie" and radarr_movie:
                disk = _format_bytes((radarr_movie.get("statistics") or {}).get("sizeOnDisk"))
                actions.append({
                    "step": "radarr_delete",
                    "id": radarr_movie["id"],
                    "deleteFiles": True,
                    "description": f"Delete Radarr movie #{radarr_movie['id']} ({radarr_movie.get('title')}, {disk}) with deleteFiles=true (moves to /media/.trash for 14 days)",
                })
            elif mtype == "tv" and sonarr_series:
                disk = _format_bytes((sonarr_series.get("statistics") or {}).get("sizeOnDisk"))
                actions.append({
                    "step": "sonarr_delete",
                    "id": sonarr_series["id"],
                    "deleteFiles": True,
                    "description": f"Delete Sonarr series #{sonarr_series['id']} ({sonarr_series.get('title')}, {disk}) with deleteFiles=true (moves to /media/.trash for 14 days)",
                })

            # 4. Maintainerr collection entries + exclusions.
            for c in target["maintainerr_collection_matches"]:
                if c.get("mediaServerId"):
                    actions.append({
                        "step": "maintainerr_collection_remove",
                        "collectionId": c["collectionId"],
                        "mediaServerId": c["mediaServerId"],
                        "description": f"Remove from Maintainerr collection '{c['collectionTitle']}' (mediaServerId={c['mediaServerId']})",
                    })
            for e in target["maintainerr_exclusion_matches"]:
                if e.get("id") is not None:
                    actions.append({
                        "step": "maintainerr_exclusion_delete",
                        "id": e["id"],
                        "description": f"Delete Maintainerr exclusion #{e['id']}",
                    })

        # 5. Plex library refresh.
        for sec_id in sorted({p["sectionId"] for p in plex_matches if p.get("sectionId")}):
            actions.append({
                "step": "plex_refresh",
                "sectionId": sec_id,
                "description": f"Trigger Plex library section #{sec_id} scan (autoEmptyTrash clears removed item)",
            })

    return {
        "mode": mode,
        "actions": actions,
        "blockers": blockers,
        "notes": notes,
    }


def _execute_plan(clients: StackClients, plan: dict[str, Any]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for act in plan["actions"]:
        step = act["step"]
        try:
            if step == "arr_queue_delete":
                client = clients.sonarr if act["service"] == "sonarr" else clients.radarr
                if not client:
                    raise RemoveMediaError(f"{act['service']} client unavailable.")
                bl = "true" if act.get("blocklist") else "false"
                client.request_json(
                    "DELETE",
                    f"/api/v3/queue/{act['id']}?removeFromClient=true&blocklist={bl}&skipRedownload=true",
                )
            elif step == "qbt_delete":
                if not clients.qbt:
                    raise RemoveMediaError("qBittorrent client unavailable.")
                clients.qbt_ensure_login()
                # Check if still present after Arr removeFromClient.
                existing = clients.qbt.request_json("GET", f"/api/v2/torrents/info?hashes={urllib.parse.quote(act['hash'])}") or []
                if existing:
                    clients.qbt.request_json(
                        "POST",
                        "/api/v2/torrents/delete",
                        form_data={"hashes": act["hash"], "deleteFiles": "true"},
                    )
                else:
                    results.append({"step": step, "ok": True, "detail": "already removed by Arr"})
                    continue
            elif step == "overseerr_request_delete":
                if not clients.overseerr:
                    raise RemoveMediaError("Overseerr client unavailable.")
                clients.overseerr.request_json("DELETE", f"/api/v1/request/{act['id']}")
            elif step == "overseerr_media_delete":
                if not clients.overseerr:
                    raise RemoveMediaError("Overseerr client unavailable.")
                clients.overseerr.request_json("DELETE", f"/api/v1/media/{act['id']}")
            elif step == "radarr_unmonitor":
                if not clients.radarr:
                    raise RemoveMediaError("Radarr client unavailable.")
                movie = clients.radarr.request_json("GET", f"/api/v3/movie/{act['id']}")
                movie["monitored"] = False
                clients.radarr.request_json("PUT", f"/api/v3/movie/{act['id']}", payload=movie)
            elif step == "radarr_delete":
                if not clients.radarr:
                    raise RemoveMediaError("Radarr client unavailable.")
                df = "true" if act.get("deleteFiles") else "false"
                clients.radarr.request_json("DELETE", f"/api/v3/movie/{act['id']}?deleteFiles={df}&addImportExclusion=false")
            elif step == "sonarr_delete":
                if not clients.sonarr:
                    raise RemoveMediaError("Sonarr client unavailable.")
                df = "true" if act.get("deleteFiles") else "false"
                clients.sonarr.request_json("DELETE", f"/api/v3/series/{act['id']}?deleteFiles={df}&addImportListExclusion=false")
            elif step == "sonarr_unmonitor_seasons":
                if not clients.sonarr:
                    raise RemoveMediaError("Sonarr client unavailable.")
                series = clients.sonarr.request_json("GET", f"/api/v3/series/{act['id']}")
                target_set = set(act["seasons"])
                for s in series.get("seasons") or []:
                    if s.get("seasonNumber") in target_set:
                        s["monitored"] = False
                clients.sonarr.request_json("PUT", f"/api/v3/series/{act['id']}", payload=series)
            elif step == "sonarr_delete_season_files":
                if not clients.sonarr:
                    raise RemoveMediaError("Sonarr client unavailable.")
                target_set = set(act["seasons"])
                ep_files = clients.sonarr.request_json("GET", f"/api/v3/episodefile?seriesId={act['id']}") or []
                deleted = 0
                for ef in ep_files:
                    if ef.get("seasonNumber") in target_set and ef.get("id") is not None:
                        clients.sonarr.request_json("DELETE", f"/api/v3/episodefile/{ef['id']}")
                        deleted += 1
                results.append({"step": step, "ok": True, "detail": f"deleted {deleted} episode file(s) -> /media/.trash"})
                continue
            elif step == "maintainerr_collection_remove":
                if not clients.maintainerr:
                    raise RemoveMediaError("Maintainerr client unavailable.")
                qs = urllib.parse.urlencode({"mediaId": act["mediaServerId"], "collectionId": act["collectionId"]})
                clients.maintainerr.request_json("DELETE", f"/api/collections/media?{qs}")
            elif step == "maintainerr_exclusion_delete":
                if not clients.maintainerr:
                    raise RemoveMediaError("Maintainerr client unavailable.")
                clients.maintainerr.request_json("DELETE", f"/api/rules/exclusion/{act['id']}")
            elif step == "plex_refresh":
                if not clients.plex:
                    raise RemoveMediaError("Plex client unavailable.")
                clients.plex.request_json("GET", f"/library/sections/{act['sectionId']}/refresh", raw_response=True)
            else:
                raise RemoveMediaError(f"Unknown plan step: {step}")
            results.append({"step": step, "ok": True, "detail": act["description"]})
        except RemoveMediaError as exc:
            results.append({"step": step, "ok": False, "detail": str(exc)})
            break
    return results


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Dry-run-by-default removal helper for Overseerr requests and library media.",
    )
    p.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parent.parent)
    p.add_argument("--env-file", type=Path, default=None, help="Override path to .env.secrets")
    p.add_argument("--config-file", type=Path, default=None, help="Override path to .env.config")
    p.add_argument("--mode", choices=("request-only", "full"), default="request-only")
    p.add_argument("--list-stuck", action="store_true", help="List non-AVAILABLE Overseerr requests and exit")
    p.add_argument("--title", default=None, help="Movie or TV show title")
    p.add_argument("--year", type=int, default=None, help="Release/first-air year disambiguator")
    p.add_argument("--type", choices=("movie", "tv"), default=None, help="Media type disambiguator")
    p.add_argument("--tmdb", type=int, default=None, help="TMDB ID")
    p.add_argument("--tvdb", type=int, default=None, help="TVDB ID (TV only)")
    p.add_argument("--request-id", type=int, default=None, help="Exact Overseerr request ID")
    p.add_argument("--user", default=None, help="Filter Overseerr request by requester name/email/id")
    p.add_argument("--season", type=int, action="append", help="TV season number (repeatable)")
    p.add_argument("--blocklist", action="store_true", help="Blocklist removed queue release(s) in Radarr/Sonarr")
    p.add_argument("--keep-unmonitored", action="store_true", help="In request-only mode, unmonitor zero-file Arr items instead of deleting")
    p.add_argument("--allow-partial-tv", action="store_true", help="In request-only mode, cancel un-downloaded season(s) while leaving completed seasons intact")
    p.add_argument("--apply", action="store_true", help="Execute actions (default is read-only dry-run)")
    p.add_argument("--json", action="store_true", help="Emit JSON output")
    p.add_argument("--overseerr-url", default=DEFAULT_OVERSEERR_URL)
    p.add_argument("--radarr-url", default=DEFAULT_RADARR_URL)
    p.add_argument("--sonarr-url", default=DEFAULT_SONARR_URL)
    p.add_argument("--qbt-url", default=DEFAULT_QBT_URL)
    p.add_argument("--maintainerr-url", default=DEFAULT_MAINTAINERR_URL)
    p.add_argument("--plex-url", default=DEFAULT_PLEX_URL)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    repo_root = args.repo_root.resolve()
    env = _resolve_env(repo_root, args.env_file, args.config_file)
    clients = StackClients(repo_root, args, env)

    try:
        snap = collect_snapshot(clients)
        if args.list_stuck:
            return _list_stuck_requests(clients, snap, args.json)

        target = _resolve_target(clients, snap, args)
        plan = _build_plan(clients, target, args)

        affected_user_ids = sorted({
            int(a["userId"])
            for a in plan["actions"]
            if a.get("step") == "overseerr_request_delete" and a.get("userId") is not None
        })
        quota_before = {uid: _get_user_quota(clients.overseerr, uid) for uid in affected_user_ids}

        report: dict[str, Any] = {
            "mode": plan["mode"],
            "applied": False,
            "target": {
                "type": target["mediaType"],
                "title": target["title"],
                "year": target["year"],
                "tmdbId": target["tmdbId"],
                "tvdbId": target["tvdbId"],
                "overseerrMediaStatus": OVERSEERR_MEDIA_STATUS.get(int((target["ov_media"] or {}).get("status") or 0), "none"),
                "overseerrRequests": [
                    {
                        "id": r.get("id"),
                        "requester": _requester_label(r),
                        "status": OVERSEERR_REQUEST_STATUS.get(int(r.get("status") or 0), str(r.get("status"))),
                        "seasons": _req_season_numbers(r) if target["mediaType"] == "tv" else None,
                    }
                    for r in target["all_requests"]
                ],
                "radarrId": target["radarr_movie"]["id"] if target["radarr_movie"] else None,
                "radarrHasFile": bool(target["radarr_movie"].get("hasFile")) if target["radarr_movie"] else None,
                "sonarrId": target["sonarr_series"]["id"] if target["sonarr_series"] else None,
                "sonarrEpisodeFileCount": int((target["sonarr_series"].get("statistics") or {}).get("episodeFileCount") or 0) if target["sonarr_series"] else None,
                "queueCount": len(target["queue_matches"]),
                "qbtTorrentCount": len(target["qbt_matches"]),
                "plexMatches": [{"ratingKey": p["ratingKey"], "sectionId": p["sectionId"], "files": p["files"]} for p in target["plex_matches"]],
                "maintainerrCollectionMatches": len(target["maintainerr_collection_matches"]),
                "maintainerrExclusionMatches": len(target["maintainerr_exclusion_matches"]),
            },
            "quotaBefore": {str(uid): q for uid, q in quota_before.items()},
            "blockers": plan["blockers"],
            "notes": plan["notes"],
            "actions": [a["description"] for a in plan["actions"]],
            "warnings": snap["warnings"],
        }

        if plan["blockers"]:
            if args.json:
                print(json.dumps(report, indent=2))
            else:
                _print_human_report(report, quota_before, None)
            return 2

        exec_results = None
        quota_after: dict[int, dict[str, Any] | None] | None = None
        if args.apply:
            exec_results = _execute_plan(clients, plan)
            quota_after = {uid: _get_user_quota(clients.overseerr, uid) for uid in affected_user_ids}
            report["applied"] = True
            report["results"] = exec_results
            report["quotaAfter"] = {str(uid): q for uid, q in quota_after.items()}

        if args.json:
            print(json.dumps(report, indent=2))
        else:
            _print_human_report(report, quota_before, quota_after)

        if exec_results and any(not r["ok"] for r in exec_results):
            return 1
        return 0
    except RemoveMediaError as exc:
        if args.json:
            print(json.dumps({"error": str(exc)}, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def _print_human_report(
    report: dict[str, Any],
    quota_before: dict[int, dict[str, Any] | None],
    quota_after: dict[int, dict[str, Any] | None] | None,
) -> None:
    t = report["target"]
    yr = f" ({t['year']})" if t.get("year") else ""
    print(f"=== {'APPLY' if report['applied'] else 'DRY RUN'} — mode={report['mode']} ===")
    print(f"Target: [{t['type']}] {t['title']}{yr} (tmdb={t['tmdbId'] or '-'}, tvdb={t['tvdbId'] or '-'})")
    print(f"Overseerr media: {t['overseerrMediaStatus']} | requests: {len(t['overseerrRequests'])}")
    for r in t["overseerrRequests"]:
        sea = f" seasons={r['seasons']}" if r.get("seasons") else ""
        print(f"  - request #{r['id']} by {r['requester']} ({r['status']}){sea}")
    if t["radarrId"] is not None:
        print(f"Radarr: id={t['radarrId']}, hasFile={t['radarrHasFile']}")
    if t["sonarrId"] is not None:
        print(f"Sonarr: id={t['sonarrId']}, episodeFileCount={t['sonarrEpisodeFileCount']}")
    print(f"Queue matches: {t['queueCount']} | qBittorrent matches: {t['qbtTorrentCount']}")
    print(
        f"Plex matches: {len(t['plexMatches'])} | "
        f"Maintainerr collection hits: {t['maintainerrCollectionMatches']} | "
        f"exclusions: {t['maintainerrExclusionMatches']}"
    )
    for uid, q in quota_before.items():
        line = f"Quota user #{uid} before: {_format_quota_line(q, t['type'])}"
        if quota_after is not None:
            line += f"  ->  after: {_format_quota_line(quota_after.get(uid), t['type'])}"
        print(line)
    for w in report.get("warnings") or []:
        print(f"[warn] {w}")
    for n in report.get("notes") or []:
        print(f"[note] {n}")
    if report.get("blockers"):
        print("BLOCKED:")
        for b in report["blockers"]:
            print(f"  ! {b}")
        return
    if not report["actions"]:
        print("Planned actions: (none)")
    else:
        print("Planned actions:")
        for i, desc in enumerate(report["actions"], 1):
            print(f"  {i}. {desc}")
    if report.get("results"):
        print("Execution results:")
        for res in report["results"]:
            mark = "OK" if res["ok"] else "FAIL"
            print(f"  [{mark}] {res['step']}: {res['detail']}")
    elif not report["applied"]:
        print("\nDry-run only — no changes made. Re-run with --apply to execute.")


if __name__ == "__main__":
    raise SystemExit(main())
