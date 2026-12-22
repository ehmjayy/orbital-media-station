# `site/` Architectural Contract & API Reference

Exact contract exposed by [`site/nginx.conf.template`](../../../../site/nginx.conf.template),
[`site/init.sh`](../../../../site/init.sh), and [`site/log_api.py`](../../../../site/log_api.py).
Build custom UI pages directly against these interfaces.

---

## 1. Environment & Filesystem Contract

| Item | Purpose | Notes |
|---|---|---|
| `SITE_ENABLED` (`.env.config`) | `true` \| `false` | Controls whether `make apply` starts `site` and whether `cloudflare-edge.py` reconciles/verifies `site` routes |
| `PUBLIC_SITE_HOST` (`.env.config`) | Public apex hostname | Matched by nginx `server_name`; used by `site.healthcheck` and `make site-check` |
| `PUBLIC_ADMIN_HOST` (`.env.config`) | Admin dashboard hostname | Matched by nginx `server_name`; must sit behind Cloudflare Access |
| `PUBLIC_WWW_HOST` (optional) | `www` redirect hostname | Defaults to `www.${PUBLIC_SITE_HOST}` when apex does not start with `www.`; issues `301` → `https://${PUBLIC_SITE_HOST}$request_uri` |
| `PUBLIC_OVERSEERR_HOST` (`.env.config`) | Public request portal | Only non-Plex service linked from public `index.html` |
| `PLEX_FRIENDLY_NAME` / `SITE_NAME` | Display label | Used by `log_api.py` for the `"site"` entry name in `/api/health` |
| `${CONFIG_ROOT}/site/pages/` | Mounted at `/custom:ro` | Must contain non-empty `index.html` and `admin.html`; optional `assets/`, `favicon.{svg,ico,png}`, `apple-touch-icon.png`, `manifest.{public,admin}.webmanifest` (or `manifest.webmanifest`), `sw.{public,admin}.js` (or `sw.js`), `robots.txt` |
| `${CONFIG_ROOT}/site/station-log.json` | Mounted at `/data` | Runtime announcements JSON array; initialized to `[]` if absent |

---

## 2. Vhost & HTTP Header Contract (`site/nginx.conf.template`)

nginx listens on port `8080` (`proxy` Docker network only; no host ports), with
`etag off`, `if_modified_since off`, `autoindex off`, and `server_tokens off`.
Unknown `Host` headers hit `default_server` and return **`444`** (connection drop).

### Public vhost (`PUBLIC_SITE_HOST`)
| Path | Upstream / Root | Headers & Status |
|---|---|---|
| `=` `/` | `/srv/public/index.html` | `200`, `Cache-Control: public, max-age=300`, `X-Robots-Tag: index, follow`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff` |
| `=` `/assets/station-log.json` | `/data/station-log.json` | `200`, `Cache-Control: public, max-age=60` |
| `=` `/api/status` | `http://127.0.0.1:8081` | `200`, `Cache-Control: no-store, no-cache, must-revalidate, private`, `X-Robots-Tag: noindex, nofollow, noarchive` |
| `=` `/api/push/key` (`GET`) | `http://127.0.0.1:8081` | `200`, `no-store`; returns VAPID public key (or `enabled: false` when unset) |
| `=` `/api/push/subscribe` (`POST`) | `http://127.0.0.1:8081` | `200`/`400`/`503`/`507`, `no-store`, `8k` max body, `10r/m` rate limit |
| `=` `/api/push/unsubscribe` (`POST`) | `http://127.0.0.1:8081` | `200`/`400`, `no-store`, `8k` max body, `10r/m` rate limit |
| `/assets/` | `/srv/public/assets/*` | `200`, `Cache-Control: public, max-age=3600` (404 if missing) |
| `=` `/favicon.svg`, `=` `/favicon.ico`, `=` `/favicon.png`, `=` `/apple-touch-icon.png`, `=` `/robots.txt` | `/srv/public/*` | `200`, `Cache-Control: public, max-age=3600` |
| `=` `/manifest.webmanifest` | `/srv/public/manifest.webmanifest` | `200`, `Content-Type: application/manifest+json`, `Cache-Control: public, max-age=300` |
| `=` `/sw.js` | `/srv/public/sw.js` | `200`, `Cache-Control: no-cache, must-revalidate` |
| Anything else (`/admin`, `/admin.html`, `/api/health`, `/api/station-log`, `/manifest.admin.webmanifest`, `/sw.admin.js`) | — | **`404`** |

### Admin vhost (`PUBLIC_ADMIN_HOST`)
- Root: `/srv/admin` (`admin.html` copied to both `/srv/admin/index.html` and `/srv/admin/admin.html`).
- Every response (HTML, assets, APIs) sends:
  `Cache-Control: no-store, no-cache, must-revalidate, private`, `Pragma: no-cache`,
  `Expires: 0`, `X-Robots-Tag: noindex, nofollow, noarchive, nosnippet`,
  `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`.
- API proxies: `= /api/health` and `= /api/station-log` → `http://127.0.0.1:8081`.

---

## 3. Startup Hook Contract (`site/init.sh`)

On every container start/restart:
1. Requires `/custom/index.html` and `/custom/admin.html` (non-empty); exits `1` otherwise.
2. Renders `site/nginx.conf.template` → `/tmp/site-vhosts.conf`.
3. Copies public files into `/srv/public` (never `admin.html`, `manifest.admin.webmanifest`, or `sw.admin.js`) and admin files into `/srv/admin`, mapping `manifest.{public,admin}.webmanifest` → `manifest.webmanifest` and `sw.{public,admin}.js` → `sw.js` (with fallback to unprefixed `manifest.webmanifest`/`sw.js`). Generates a default `robots.txt` disallowing `/admin` and `/admin.html` if none is provided.
4. Copies `/custom/assets/.` recursively into both `/srv/public/assets/` and `/srv/admin/assets/` if present.
5. If `/srv/public/assets/style.css` exists, computes its 8-char SHA-256 prefix and rewrites `assets/style.css*` references in the served HTML copies to `assets/style.css?v=<hash>`.
6. Ensures `/data/station-log.json` exists (`[]` if missing), launches `python3 /site/log_api.py`, and waits for `127.0.0.1:8081` to accept connections.

---

## 4. API JSON Contracts (`site/log_api.py`)

Results from `/api/status` and `/api/health` share a 10-second in-memory cache;
pass `?fresh=1` on `GET` to force a fresh probe pass.

### `GET /api/status` (Public landing page)
Safe aggregate view — **no LAN details, no internal service names, no viewer usernames**.
```json
{
  "state": "nominal",
  "label": "All systems nominal",
  "summary": "Streaming and media requests are ready.",
  "checkedAt": "2026-12-18T17:00:00Z",
  "nowWatching": ["Movie Title (2024)", "Show Name · S01E02 · Episode Title"],
  "services": [
    {
      "id": "plex",
      "name": "Streaming (Plex)",
      "status": "nominal",
      "statusLabel": "Online",
      "detail": "Library & playback available"
    },
    {
      "id": "overseerr",
      "name": "Requests",
      "status": "nominal",
      "statusLabel": "Online",
      "detail": "Ready for new requests"
    }
  ]
}
```
- `state`: `"nominal"` (all enabled public services up), `"degraded"` (subset up), or `"down"` (all enabled public services down).
- `services`: includes `"plex"` only when `PLEX_ENABLED=true` and `"overseerr"` only when `OVERSEERR_ENABLED=true`.
- `nowWatching`: array of media title strings from Plex `/status/sessions` (empty `[]` if `PLEX_ENABLED=false`, idle, or token missing).

### `GET /api/health` (Admin page only)
```json
{
  "state": "nominal",
  "label": "All systems nominal",
  "upCount": 11,
  "totalCount": 11,
  "checkedAt": "2026-12-18T17:00:00Z",
  "services": [
    {
      "id": "plex",
      "name": "Plex",
      "role": "Media server",
      "status": "nominal",
      "latencyMs": 12,
      "detail": "v1.43.6 · claimed"
    }
  ],
  "stats": {
    "cpuPct": 4.2,
    "memPct": 38.5,
    "uptimeSec": 86400,
    "mediaFreeGb": 2400.5,
    "mediaTotalGb": 3726.0,
    "sysFreeGb": 420.1,
    "sysTotalGb": 950.0
  },
  "streaming": {
    "available": true,
    "streamCount": 1,
    "transcodeCount": 0,
    "sessions": [
      {
        "title": "Movie Title (2024)",
        "user": "friend_user",
        "state": "playing",
        "decision": "Direct",
        "player": "Plex Web"
      }
    ]
  }
}
```
- Probed `services` IDs (filtered to enabled services via `*_ENABLED` env vars passed by Compose, in order): `plex`, `overseerr`, `radarr`, `sonarr`, `prowlarr`, `bazarr`, `qbittorrent`, `vpn`, `maintainerr`, `npm`, `site`. Intentionally disabled services are omitted so `/api/health` stays `nominal`.
- `stats` reads Docker VM `/proc/stat`, `/proc/meminfo`, `/proc/uptime`, `/media` (`MEDIA_ROOT`), and `/data` (`CONFIG_ROOT`).
- `streaming.available` is `false` when `PLEX_ADMIN_TOKEN` and `PLEX_LOCAL_TOKEN` are unset or Plex is unreachable.

### `GET /api/station-log` & `PUT /api/station-log` (Admin) · `GET /assets/station-log.json` (Public)
- Schema: JSON array of objects (newest first recommended):
  ```json
  [
    {
      "date": "2026-12-18",
      "title": "Optional heading",
      "body": "Public-safe announcement text."
    }
  ]
  ```
- Limits enforced by `PUT /api/station-log`: max body `65536` bytes, max `50` entries, `date` ≤ 32 chars, `title` ≤ 120 chars, `body` ≤ 2000 chars; items with empty `title` and `body` are dropped. Writes atomically via temp file + `os.replace`.
- Optional Web Push envelope: `PUT /api/station-log` also accepts `{"entries": [...], "notify": true}`, which saves atomically and dispatches an async push notification for `entries[0]` (returning `{"entries": [...], "notifyQueued": bool, "subscriberCount": int}`). Plain JSON array requests keep returning a plain JSON array.
- `GET /api/health` includes `"push": {"enabled": bool, "subscriberCount": int, "lastSentAt": str|null, "lastResult": {"sent", "pruned", "failed"}|null}` (admin-only).

---

## 5. Public-Safety & Link Rules

- **Public `index.html` links:** Only Plex (`https://app.plex.tv/desktop`, switching to `https://watch.plex.tv/` on iOS/Android/iPadOS — including desktop-UA iPadOS via `/Macintosh/i` + `navigator.maxTouchPoints > 1` — so mobile native Universal/App Links trigger) and Overseerr (`https://${PUBLIC_OVERSEERR_HOST}`).
- **Public `index.html` & `station-log.json` content:** Zero LAN IPs, ports, API keys, viewer names, or admin hostnames.
- **Admin `admin.html` links:** `https://{radarr,sonarr,prowlarr,bazarr,qbittorrent,maintainerr,npm}.${DOMAIN}`, `https://${PUBLIC_OVERSEERR_HOST}`, and `https://app.plex.tv/desktop`. Link to `/` (never sub-paths like `/admin` unless handled cleanly; admin vhost serves `admin.html` at `/`).

---

## 6. Verification Checklist (`make site-check`)

[`scripts/site-check.sh`](../../../../scripts/site-check.sh) starts `site` (when `SITE_ENABLED=true`) and asserts on the `proxy` network:
1. `Host: ${PUBLIC_SITE_HOST}` `/` → `200`, `/api/status` → `200`.
2. `Host: ${PUBLIC_SITE_HOST}` `/admin.html`, `/api/health`, `/api/station-log` → `404`.
3. `Host: ${PUBLIC_WWW_HOST}` `/` → `301`.
4. `Host: ${PUBLIC_ADMIN_HOST}` `/` → `200` with `Cache-Control: no-store` and `X-Robots-Tag: noindex`, plus `/api/health` → `200` and `/api/station-log` → `200`.
5. Unknown `Host` → connection closed (`444`).

---

## 7. Installable PWAs & Separate Icons (optional)

Both the public landing page and the Access-gated admin dashboard can be made
installable PWAs with **separate names, icons, and service workers** using the
existing `site/` engine (no changes to `init.sh` or `nginx.conf.template`
required).

### File mapping & icon separation
- **Manifests & service workers:** `init.sh` maps
  `manifest.{public,admin}.webmanifest` → `/manifest.webmanifest` and
  `sw.{public,admin}.js` → `/sw.js` inside `/srv/public` and `/srv/admin`
  (falling back to unprefixed `manifest.webmanifest` / `sw.js`).
  `manifest.admin.webmanifest` and `sw.admin.js` are never copied to
  `/srv/public` and return `404` on `PUBLIC_SITE_HOST`.
- **Icons:** Root-level `favicon.{svg,ico,png}` and `apple-touch-icon.png` are
  copied **identically** to both `/srv/public` and `/srv/admin`. To give the
  two apps **separate icons**:
  1. Keep the public defaults at the root (`favicon.svg`, `favicon.ico`,
     `apple-touch-icon.png`) and/or under `assets/` (`icon-192.png`,
     `icon-512.png`, `favicon-32.png`).
  2. Put distinct admin icons under `assets/` (e.g. `admin-favicon.svg`,
     `admin-favicon.ico`, `admin-favicon-32.png`,
     `admin-apple-touch-icon.png`, `admin-icon-192.png`, `admin-icon-512.png`).
  3. Reference the admin icon paths from `admin.html` (`<link rel="icon">`,
     `<link rel="apple-touch-icon">`) and from `manifest.admin.webmanifest`.
- **Cloudflare Access nuance for admin icons:** Because `PUBLIC_ADMIN_HOST` sits
  behind Cloudflare Access, OS/browser icon fetchers that do not attach the
  Access session cookie can hit a `302` login redirect and fall back to a
  blank/generic icon. Pointing `manifest.admin.webmanifest` icon `src` URLs at
  `https://${PUBLIC_SITE_HOST}/assets/admin-icon-*.png` avoids that failure.
  **Tradeoff:** `assets/` is copied to both roots, so any icon placed there is
  publicly fetchable on `PUBLIC_SITE_HOST` — only do this for non-sensitive
  branding (never sensitive data or secrets).

### Manifest requirements
Each of `manifest.public.webmanifest` and `manifest.admin.webmanifest` should
set distinct `name` / `short_name` / `description` and include:
- `id`: `"/"`, `start_url`: `"/"`, `scope`: `"/"`
- `display`: `"standalone"`
- `background_color` and `theme_color`
- `icons`: `192x192` (`image/png`, `purpose: "any"`), `512x512` (`image/png`,
  `purpose: "any"`), and `512x512` (`image/png`, `purpose: "maskable"`).

### Service worker & caching rules
- **Public (`sw.public.js`):** Use a **network-first** strategy so UI updates
  appear immediately with an offline fallback. Precache only static shell/icons
  (`/`, `/manifest.webmanifest`, icons), ignore non-`GET` and cross-origin
  requests, and **never cache `/api/*` or `/assets/station-log.json`**. Bump
  `CACHE_NAME` whenever precached files change.
- **Admin (`sw.admin.js`):** **Do not cache** admin HTML or `/api/*` responses
  — that would violate the admin vhost's `Cache-Control: no-store` contract.
  Either omit `sw.admin.js` entirely or use a minimal pass-through /
  icons-only service worker.

### HTML `<head>` wiring
In both `index.html` and `admin.html`, add:
- `<link rel="manifest" href="/manifest.webmanifest">` — add
  `crossorigin="use-credentials"` on `admin.html` so browsers send Cloudflare
  Access cookies when fetching the admin manifest.
- `<meta name="theme-color" content="...">` (matching `theme_color` in the
  manifest and the stylesheet background).
- Standalone mobile meta tags:
  - `<meta name="mobile-web-app-capable" content="yes">`
  - `<meta name="apple-mobile-web-app-capable" content="yes">`
  - `<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">` (or matching theme)
  - `<meta name="apple-mobile-web-app-title" content="...">` (distinct per app)
- `<link rel="icon" ...>` and `<link rel="apple-touch-icon" ...>` pointing to
  that site's own icon set.
- Register the service worker only when present (e.g.
  `navigator.serviceWorker.register('/sw.js')` in `index.html`).

---

## 8. Theme, Branding & Frontend Patterns (recommended)

Patterns validated on live deployments of `site/` (all optional when building
a greenfield UI, but recommended):

- **Dependency-free styling & contrast:** Use a single `assets/style.css` with
  no build step and no external CDNs/fonts (so `init.sh` can auto-hash it via
  `?v=<sha256>`). Target WCAG AA contrast (`4.5:1` for text, `3:1` for UI
  controls and focus rings) measured against the brightest background/gradient
  area beneath translucent panels.
- **CSS portability guardrails:** Prefer plain sRGB hex/`rgba()` values in
  declarations (keep `:root` tokens documented if helpful), avoid relying on
  `@layer`, nested CSS rules, or `subgrid`, and use lightweight pure-CSS
  decorative backgrounds (e.g. `box-shadow` dots or simple gradients).
- **Non-CSS cache busting:** `init.sh` only stamps `?v=<hash>` on
  `assets/style.css`. When updating images, icons, or JS under `/assets/`,
  rename or add a query string (or purge Cloudflare's `/assets/*` cache TTL).
- **Shared `assets/` boundary:** `/custom/assets/` is copied into **both**
  `/srv/public/assets/` and `/srv/admin/assets/`. Never put sensitive files in
  `assets/`.
- **Enabled-only admin links:** Only link services whose `*_ENABLED` toggle is
  `true` in `.env.config` so operators don't hit dead hostnames on partial
  stacks.
- **Cloudflare Access session expiry (admin):** Call `/api/health` with
  `fetch('/api/health', { cache: 'no-store', redirect: 'manual' })`. When
  `res.type === 'opaqueredirect' || res.status === 401 || res.status === 403`,
  surface a clear "Session expired" state and switch the Refresh button to
  `window.location.reload()` so the user can re-authenticate cleanly.
- **Safe DOM rendering & polling:** Build dynamic nodes with `textContent`
  (never `innerHTML`) for `/api/status`, `/api/health`, and `station-log.json`.
  Poll every ~15 s and pass `?fresh=1` on manual Refresh.
- **Station Log UX:** Mirror the `PUT /api/station-log` limits in the admin
  form (`maxlength="120"` on title, `maxlength="2000"` on body), include
  reorder (Up/Down) + delete controls and a public-safety reminder near the
  submit button. On `index.html`, keep the section `hidden` when the JSON array
  is empty and show the top 3 entries with an expand toggle when there are more.
- **Accessibility basics:** Include a `.skip` link to `#main`, `aria-expanded`
  and `aria-controls` on status/guide/log toggles, and `role="status"` /
  `aria-live="polite"` on the admin save status line.
