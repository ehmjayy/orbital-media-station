# Service Reference

One section per container in `docker-compose.yml`. Everything here was checked against the live stack on 2026-12-16 unless marked *(not verified live)*.

**Conventions used below**

- Host paths: `CONFIG_ROOT` = `C:/plex-server/orbital-media-station/config`, `MEDIA_ROOT` = `D:/media`, `DOWNLOAD_ROOT` = `D:/media/downloads` (from `.env.config`).
- "Configured by" names the **source of truth**. Changing a service through its UI is fine for experiments; to make it permanent, change the named file/script and re-apply (see [Configuration](Configuration.md)).
- Every long-running service has `restart: unless-stopped`, and every service in `docker-compose.yml` inherits the shared `x-logging` anchor (`json-file`, `max-size: "10m"`, `max-file: "3"`).

## Quick port map (host → container)

| Host | → Container | What |
|---|---|---|
| `localhost:32400` | native Windows Plex (`host.docker.internal:32400` from Docker; `plex:32400` when containerized) | Plex Web UI / API |
| `localhost:7878` | `radarr:7878` | Radarr UI / API |
| `localhost:8989` | `sonarr:8989` | Sonarr UI / API |
| `localhost:9696` | `prowlarr:9696` | Prowlarr UI / API |
| `localhost:6767` | `bazarr:6767` | Bazarr UI / API |
| `localhost:5055` | `overseerr:5055` | Overseerr UI / API |
| `127.0.0.1:6246` | `maintainerr:6246` | Maintainerr UI (localhost only; remote via Cloudflare Access) |
| `localhost:8080` | `vpn:8080` → `qbittorrent:8080` | qBittorrent WebUI |
| `localhost:8694` tcp+udp | `vpn:8694` → `qbittorrent:8694` | Torrent port (listening; not port-forwarded) |
| `localhost:6789` | `vpn:6789` | Reserved for NZBGet — **nothing listens** |
| `localhost:81` | `npm:81` | Nginx Proxy Manager admin |
| `localhost:80`, `:443` | `npm:80`, `:443` | NPM proxy ports (LAN only; no proxy hosts configured for the tunnel) |

`site` (port 8080) is reachable only on the `proxy` network. `cloudflared`, `buildarr`, `bazarr-config` publish no host ports at all; `tdarr` publishes 8265/8266 when it runs (paused — ports not bound today).

---

## Core services

### `vpn` — Gluetun VPN gateway

| | |
|---|---|
| Image | `qmcgaw/gluetun:latest` (adds `NET_ADMIN`, maps `/dev/net/tun`) |
| Network | `proxy`; **provides the network namespace for `qbittorrent`** |
| Ports | `8080`, `8694/tcp+udp`, `6789` (published from the VPN namespace) |
| Volumes | `${CONFIG_ROOT}/vpn:/gluetun` (runtime state; server lists are regenerated every `UPDATER_PERIOD=24h`) |
| Env (from `.env.config` unless noted) | `VPN_SERVICE_PROVIDER=${VPN_PROVIDER}` (`ivpn`), `VPN_TYPE=${VPN_PROTOCOL}` (`wireguard`), `SERVER_CITIES=${VPN_SERVER_CITIES}` (`Zurich`), `WIREGUARD_PERSISTENT_KEEPALIVE_INTERVAL=25s`, `FIREWALL_OUTBOUND_SUBNETS=172.16.0.0/12,192.168.0.0/16`, `TZ`, `PUID`, `PGID`, `LOG_LEVEL=info`, `UPDATER_PERIOD=24h`; credentials `WIREGUARD_PRIVATE_KEY`/`WIREGUARD_ADDRESSES`/`WIREGUARD_PRESHARED_KEY` from `.env.secrets` via `env_file` |
| Health | Docker healthcheck = `/gluetun-entrypoint healthcheck` every 60 s (3 retries, 60 s start period) → `docker inspect -f '{{.State.Health.Status}}' vpn` must be `healthy` |
| Live facts | Connected via WireGuard (`tun0`), IVPN Zurich pool (ch1/ch2/ch3, random healthy pick); exit country `CH` at last check |

The effective VPN behaviour is: provider `ivpn`, type `wireguard`, built-in firewall (kill switch always on in Gluetun), and DNS from Gluetun's DNS-over-TLS resolver.

Changing provider/protocol, credentials, or the kill switch: see [Configuration § VPN](Configuration.md#vpn-gluetun). Verification steps: [Troubleshooting § VPN](Troubleshooting.md#vpn-qbittorrent-downloads).

### `qbittorrent` — torrent client

| | |
|---|---|
| Image | `lscr.io/linuxserver/qbittorrent:latest` (live v5.3.1) |
| Network | `network_mode: "service:vpn"` — **no own network stack**; everything goes through the Gluetun firewall, so it has no internet at all when the VPN is down |
| Depends on | `vpn` healthy |
| Ports | none of its own. Reachable on `localhost:8080` (WebUI) because `vpn` publishes 8080. Other containers reach it as `vpn:8080` on `proxy` |
| Volumes | `${CONFIG_ROOT}/qbittorrent:/config`, `${MEDIA_ROOT}:/media` |
| Env | `PUID`, `PGID`, `TZ`, `WEBUI_PORT=8080`, `TORRENTING_PORT=8694` (`env_file: .env.secrets` for init WebUI sync) |
| Login | WebUI username/password enforced on container start by `scripts/qbittorrent-init/91-configure-qbt.sh` from `QBITTORRENT_USERNAME` / `QBITTORRENT_PASSWORD` in `.env.secrets` (`qBittorrent.conf` stores only `WebUI\Password_PBKDF2`, verified before rewriting so salts do not churn) |
| Save paths | Default save path `/media/downloads`, temp path `/media/downloads/incomplete`; categories `movies` and `tv` with empty `savePath`. Enforced on start by `91-configure-qbt.sh` (extra UI categories preserved) |
| Seeding limits | `GlobalMaxRatio=0`, `ShareLimitAction=Stop` (`max_ratio_enabled=true`, `max_ratio=0`, `max_ratio_act=0` — pause immediately when done so Radarr/Sonarr import and remove the torrent), enforced by `91-configure-qbt.sh` |
| Listening port | 8694 (`Session\Port=8694`, enforced by `91-configure-qbt.sh`), **not port-forwarded anywhere** (no router forwards; IVPN does not offer port forwarding). Outgoing peer connections work; seeding and inbound connections are limited |
| Interface bind | `Session\Interface=tun0` / `Session\InterfaceName=tun0` in `qBittorrent.conf`, (re)written at every container start by the read-only custom-init mount `./scripts/qbittorrent-init:/custom-cont-init.d:ro` (`90-bind-tun0.sh`, see [Configuration § VPN](Configuration.md#vpn-gluetun)). Required under WireGuard: an unbound session sends tracker UDP out `eth0` and the kill switch drops it (`Operation not permitted`) |

Never add `ports:` to this service, and never attach it to `proxy` directly: both would break the VPN-only guarantee. qBittorrent's traffic must only exist in `vpn`'s namespace.

### `plex` — Plex Media Server

*Since 2026-12-21 on **Endurance**, Plex runs **natively on Windows** (`PLEX_EXTERNAL=true`) so it can use Intel Quick Sync hardware transcoding. Docker containers talk to it at `host.docker.internal:32400` (`PLEX_HOST`). The `plex` Docker Compose profile remains available (`PLEX_EXTERNAL=false`, `PLEX_HOST=plex`) for Linux/Docker-only clones and rollback.*

| | |
|---|---|
| Runtime (Endurance) | Native Windows via Chocolatey `plexmediaserver` (`1.43.5.11079-b3b13e506`, `%LOCALAPPDATA%\Plex Media Server`, auto-started via `HKCU:\Software\Microsoft\Windows\CurrentVersion\Run`) |
| Docker fallback image | `lscr.io/linuxserver/plex:latest` (`VERSION=docker`, profile `plex`, skipped when `PLEX_EXTERNAL=true`) |
| Reachability | Host `localhost:32400` / LAN `192.168.1.124:32400`; Docker containers via `PLEX_HOST` (`host.docker.internal:32400`) |
| Data / State | Native Windows: `%LOCALAPPDATA%\Plex Media Server` + `HKCU:\Software\Plex, Inc.\Plex Media Server`; Docker backup/fallback: `${CONFIG_ROOT}/plex` (left untouched after migration) |
| Server name | **`Cooper Station`** (`FriendlyName` managed via `PLEX_FRIENDLY_NAME` in `.env.config` by `scripts/plex-apply.py`) |
| Libraries | **Movies** → `D:\media\movies` (`PLEX_MOVIES_PATH`), **TV** → `D:\media\tv` (`PLEX_TV_PATH`) (missing sections seeded by `scripts/plex-apply.py`) |
| Remote access | **Plex native remote access** via Plex account (`PublishServerOnPlexOnlineKey=1`, `ManualPortMappingMode=1`, `ManualPortMappingPort=32400`, `customConnections` = `PLEX_LAN_URL` in `.env.config`, enforced by `scripts/plex-apply.py`); router forwards TCP `32400` → `192.168.1.124:32400`; Windows Firewall inbound `Plex TCP`/`Plex UDP` allow `32400`; never proxied through Cloudflare or NPM |
| Hardware transcoding | **Enabled (verified 2026-12-21)** — Intel Iris Plus Graphics (`8086:8a52`, driver `31.0.101.2145`), `HardwareAcceleratedCodecs=1`, `HardwareAcceleratedEncoders=1`. Zero-copy full HW pipeline: `Intel (Windows D3D11VA)` decode → `vpp_qsv` → `Intel (QuickSync)` `h264_qsv` encode (~`6.0x` realtime on 1080p Blu-ray REMUX) |
| Settings | `scripts/plex-apply.py` (enforces core prefs — `FriendlyName`, `customConnections`, remote access `32400`, `DlnaEnabled=0`, `AcceptedEULA=1`, `ScheduledLibraryUpdatesEnabled=1`, `ScheduledLibraryUpdateInterval` = `PLEX_SCAN_INTERVAL`, `autoEmptyTrash=1`, `FSEventLibraryUpdatesEnabled`/`PartialScan` = `PLEX_FS_EVENTS` (`true` on Windows NTFS) — + seeds missing libraries via Plex HTTP API; falls back to Windows Registry `PlexOnlineToken` when `PLEX_ADMIN_TOKEN` is unset) |
| Logs | `%LOCALAPPDATA%\Plex Media Server\Logs\Plex Media Server.log` (Docker fallback: `config/plex/Library/Application Support/Plex Media Server/Logs/Plex Media Server.log`) |
| Access | `http://localhost:32400/web` on the LAN; `https://app.plex.tv/desktop` from anywhere |

`/config` holds the Plex state (DB, metadata, preferences); back it up as a whole (see [Maintenance § Backups](Maintenance.md#backups)). Do not edit `Preferences.xml` while Plex is running.

### `radarr` — movies

| | |
|---|---|
| Image | `lscr.io/linuxserver/radarr:latest` (live v7.0.3.10918) |
| Network | `proxy` + host port `7878` |
| Volumes | `${CONFIG_ROOT}/radarr:/config`, `${MEDIA_ROOT}:/media` |
| Configured by | **`buildarr.yml` → `radarr:`** (apply with `make buildarr-apply`) |
| Authentication | Forms login required; `RADARR_AUTH_USERNAME` / `RADARR_AUTH_PASSWORD` from `.env.secrets` |
| Root folder | `/media/movies` (accessible) |
| Quality profiles | `480p`, `720p`, `1080p`, `4K` (upgrades on, cutoffs `Bluray-480p` / `Bluray-720p` / `Bluray-1080p` / `Bluray-2160p`, lower-tier fallbacks, no Remux/CAM/junk tiers). Managed with `delete_unmanaged: false`; factory defaults `Any` and `HD - 720p/1080p` removed |
| Download client | qBittorrent, host `vpn`, port `8080`, no SSL, category `movies`, username/password `QBITTORRENT_*`, `remove_completed_downloads: true`, `remove_failed_downloads: true` |
| Notifications | `Plex` (`PlexServer` at `${PLEX_HOST}:32400`, `updateLibrary=true`, maps `/media/movies` → `${PLEX_MOVIES_PATH}` (`D:\media\movies` on Endurance) on download/upgrade/rename/delete; synced idempotently post-apply by `buildarr-entrypoint.sh` using `PLEX_ADMIN_TOKEN`, falling back to `PLEX_LOCAL_TOKEN`) |
| Indexers | synced from Prowlarr (`fullSync`): 1337x, Knaben, LimeTorrents, The Pirate Bay, YTS — RSS, automatic and interactive search on, priority 25 (EZTV is TV-only) |
| Naming | managed in `buildarr.yml` (`rename_movies: false`, `replace_illegal_characters: true`, `colon_replacement: space_dash_space`, `{Movie Title} ({Release Year}) {Quality Full}`) |
| API | `http://localhost:7878/api/v3/…`, header `X-Api-Key: <RADARR_API_KEY>` |
| Backups | `config/radarr/Backups/scheduled/` (built-in scheduled backup) |

### `sonarr` — TV

| | |
|---|---|
| Image | `lscr.io/linuxserver/sonarr:latest` (live v4.0.20.3014) |
| Network | `proxy` + host port `8989` |
| Volumes | `${CONFIG_ROOT}/sonarr:/config`, `${MEDIA_ROOT}:/media` |
| Configured by | **`buildarr.yml` → `sonarr:`** |
| Authentication | Forms login required; `SONARR_AUTH_USERNAME` / `SONARR_AUTH_PASSWORD` from `.env.secrets` |
| Root folder | `/media/tv` (accessible) |
| Quality profiles | `480p`, `720p`, `1080p`, `4K` (upgrades on, cutoffs `Bluray-480p` / `Bluray-720p` / `Bluray-1080p` / `Bluray-2160p`, lower-tier fallbacks, no Remux tiers). Factory defaults `Any` and `HD - 720p/1080p` removed |
| Download client | qBittorrent, host `vpn`, port `8080`, no SSL, category `tv`, `remove_completed_downloads: true`, `remove_failed_downloads: true` |
| Notifications | `Plex` (`PlexServer` at `plex:32400`, `updateLibrary=true`, maps `/media/tv` → `/tv` on download/upgrade/rename/delete; synced idempotently post-apply by `buildarr-entrypoint.sh` using `PLEX_LOCAL_TOKEN`) |
| Indexers | synced from Prowlarr: 1337x, EZTV, Knaben, LimeTorrents, The Pirate Bay (YTS does not index TV, so Prowlarr does not push it) |
| Naming | managed in `buildarr.yml` (`rename_episodes: false`, `replace_illegal_characters: true`, `multiepisode_style: prefixed_range`, `{Series Title} - S{season:00}E{episode:00} - {Episode Title} {Quality Full}`) |
| API | `http://localhost:8989/api/v3/…`, header `X-Api-Key: <SONARR_API_KEY>` |
| Backups | `config/sonarr/Backups/scheduled/` |

Both Arrs and qBittorrent share the **single** `/media` mount (`${MEDIA_ROOT}:/media` on NTFS `D:`), so imports are instant hardlinks/moves across `/media/downloads` and `/media/{movies,tv}`. Do not introduce a Remote Path Mapping or split `/downloads` and `/movies`/`/tv` into separate mounts.

### `prowlarr` — indexer manager

| | |
|---|---|
| Image | `lscr.io/linuxserver/prowlarr:latest` (live v3.1.0.5799) |
| Network | `proxy` + host port `9696` |
| Volumes | `${CONFIG_ROOT}/prowlarr:/config` |
| Configured by | **`buildarr.yml` → `prowlarr:`** |
| Authentication | Forms login required; `PROWLARR_AUTH_USERNAME` / `PROWLARR_AUTH_PASSWORD` from `.env.secrets` |
| Indexers | The Pirate Bay, LimeTorrents, YTS, Knaben, EZTV (`flaresolverr`), 1337x (`flaresolverr`) (all public, priority 25, sync profile `Standard`: RSS + automatic + interactive search, min 1 seeder). `delete_unmanaged: false` — indexers added in the UI are preserved |
| Proxies | `Gluetun VPN` (HTTP `vpn:8888`, when `VPN_ENABLED=true`), `FlareSolverr` (`http://flaresolverr:8191`, tag `flaresolverr`, timeout 60s, when `FLARESOLVERR_ENABLED=true`) |
| Applications | Radarr `http://radarr:7878`, Sonarr `http://sonarr:8989`, both `full-sync`. Sync categories include `Other` (8000) which LimeTorrents needs for its keyword-less RSS test |
| API | `http://localhost:9696/api/v1/…`, header `X-Api-Key: <PROWLARR_API_KEY>` |
| Backups | `config/prowlarr/Backups/scheduled/` |

Adding an indexer: prefer adding it under `indexers.indexers.definitions` in `buildarr.yml` and re-applying; a UI-only indexer survives (`delete_unmanaged: false`) but is not in Git. Private trackers with a Prowlarr login are a UI job until modelled in YAML.

### `bazarr` — subtitles

| | |
|---|---|
| Image | `lscr.io/linuxserver/bazarr:latest` (live v1.6.3) |
| Network | `proxy` + host port `6767` (API key only) |
| Volumes | `${CONFIG_ROOT}/bazarr:/config`, `${MEDIA_ROOT}:/media` |
| Configured by | **`scripts/bazarr-apply.py`** (used by `make apply`, `make bazarr-apply` via `bazarr-config.sh`, and `scripts/bazarr-apply.ps1` / `.cmd`). Bazarr has no Buildarr plugin; its real settings are in `config/bazarr/config/config.yaml` |
| Authentication | Optional forms login (`settings-auth-type=form`) pushed by `scripts/bazarr-apply.py` when `BAZARR_AUTH_USERNAME` / `BAZARR_AUTH_PASSWORD` are set in `.env.secrets` |
| Links | Radarr `radarr:7878`, Sonarr `sonarr:8989`, API keys from `.env.secrets`; **SignalR** `LIVE` for both (badges: `sonarr_signalr=LIVE`, `radarr_signalr=LIVE`) |
| Language profile | `English` (one language `en`, not forced, not HI), default for movies and series. Created only if a profile with that name is missing (re-saving trips a UNIQUE constraint — see [Troubleshooting](Troubleshooting.md#bazarr)) |
| Providers | **Embedded Subtitles** (`embeddedsubtitles`, plus `use_embedded_subs: true`) and **OpenSubtitles.com** (`opensubtitlescom`, account `OPENSUBTITLES_*`, free tier = 5 downloads/day; Bazarr embeds its own consumer API key in code so `config.yaml` has no `api_key` setting) |
| Path mappings | none — `/media/movies` and `/media/tv` match Radarr and Sonarr |
| API | `http://localhost:6767/api/…`, header `X-API-KEY: <BAZARR_API_KEY>` |
| Backups | built in: weekly, to `config/bazarr/backup` (Bazarr setting) |

### `overseerr` — requests

| | |
|---|---|
| Image | `lscr.io/linuxserver/overseerr:latest` (live v1.35.0) |
| Network | `proxy` + host port `5055`; public via Tunnel at `https://overseerr.cooperstation.stream` |
| Volumes | `${CONFIG_ROOT}/overseerr:/config` (settings + SQLite DB) |
| Configured by | **`scripts/overseerr-apply.py`** (`make apply` / `make plan`, or `.\scripts\overseerr-user-policy.ps1` wrapper) for `main` defaults, Plex link/libraries, Radarr/Sonarr links, and `public.initialized`; Overseerr UI for per-user overrides |
| Plex | server `plex:32400` (`Cooper Station`), libraries `Movies` and `TV` enabled, machineId in `config/overseerr/settings.json` |
| Radarr | `radarr:7878` default server (`isDefault: true`), root `/media/movies`, profile `1080p` |
| Sonarr | `sonarr:8989` default server (`isDefault: true`), root `/media/tv`, profile `720p`, season folders on |
| Default policy | `defaultPermissions` 160 (`REQUEST` 32 + `AUTO_APPROVE` 128), `newPlexLogin` true, `localLogin` true, `partialRequestsEnabled` true, `region` `US`, `originalLanguage` `en`, `locale` `en`, `defaultQuotas` movie 10 / 7 days, tv 5 / 7 days, `applicationUrl` `https://overseerr.cooperstation.stream` |
| Admin | user 1 (`Ehmjayy`) carries the `ADMIN` flag only (value 2); settings API works for it |
| API key | `config/overseerr/settings.json` → `main.apiKey` (local file, never commit). Header `X-Api-Key` |
| Data | `config/overseerr/db/db.sqlite3` (+ `-wal`, `-shm`) |
| Backups | Overseerr built-in backup is not configured; the DB + `settings.json` are copied by the config backup (see [Maintenance](Maintenance.md#backups)) |

Full user lifecycle: [User Management](User-Management.md).

### `maintainerr` — media retention & cleanup

| | |
|---|---|
| Image | `ghcr.io/maintainerr/maintainerr:latest` |
| Network | `proxy` |
| Ports | `127.0.0.1:6246` → `6246` (localhost only; remote access via Cloudflare Access) |
| Volumes | `${CONFIG_ROOT}/maintainerr:/opt/data` |
| Env | `TZ`, `user: "${PUID}:${PGID}"` |
| Configured by | **`maintainerr.yml` + `scripts/maintainerr-apply.py`** (`make maintainerr-apply` / `make apply`) |
| Links | Plex `plex:32400` (`PLEX_ADMIN_TOKEN`), Radarr `http://radarr:7878` (`exclusionTag: maintainerr-keep`), Sonarr `http://sonarr:8989` (`exclusionTag: maintainerr-keep`), Overseerr `http://overseerr:5055` |
| Login | **None built in** — gated by Cloudflare Access (`https://maintainerr.cooperstation.stream`); `telemetryEnabled: false` |
| Role | Rule-based retention over Plex watch data + Radarr/Sonarr/Overseerr (`Leaving Soon` collections + 14-day grace period before `UNMONITOR_DELETE_ALL` / `UNMONITOR_DELETE_EXISTING` via Arr APIs into `/media/.trash`) |

### `npm` — Nginx Proxy Manager

| | |
|---|---|
| Image | `jc21/nginx-proxy-manager:latest` (live v2.17.1) |
| Network | `proxy` + host ports `80`, `443`, `81` (all LAN/loopback only in practice; nothing forwarded on the router) |
| Volumes | `${CONFIG_ROOT}/npm/data:/data`, `${CONFIG_ROOT}/npm/letsencrypt:/etc/letsencrypt` |
| Role today | **LAN-only.** Not the public entry point (the Tunnel is), and no proxy hosts should be created for `cooperstation.stream` / `overseerr.` / `admin.` / `plex.` |
| Login | NPM admin account created on first run (stored in `config/npm/data/database.sqlite`) |
| Address | `http://localhost:81` |

If you want local HTTPS names (`radarr.home.arpa` → `radarr:7878` with a local certificate) NPM is the place; keep it LAN-only.

---

## Advanced-profile services

### `site` — optional landing + admin site engine

| | |
|---|---|
| Image | `orbital-media-station-site:latest`, built from `site/` (`nginxinc/nginx-unprivileged:alpine`, uid 101, port 8080) |
| Network | `proxy` only (no host port) |
| Env / Volumes | `env_file: .env.secrets` (`PLEX_ADMIN_TOKEN` / `PLEX_LOCAL_TOKEN` for Plex `/status/sessions` telemetry), `TZ`, `PLEX_FRIENDLY_NAME`, `PUBLIC_SITE_HOST`, `PUBLIC_ADMIN_HOST`, `PUBLIC_WWW_HOST`; `${CONFIG_ROOT}/site:/data`, `${CONFIG_ROOT}/site/pages:/custom:ro`, `${MEDIA_ROOT}:/media:ro` (for free-space telemetry) |
| Engine files (tracked) | `site/Dockerfile`, `site/init.sh`, `site/nginx.conf`, `site/nginx.conf.template`, `site/log_api.py` (localhost-only `ThreadingHTTPServer` on `127.0.0.1:8081` serving `/api/status`, `/api/health`, and `/api/station-log` with 10 s probe cache) |
| Custom UI & data (gitignored) | `${CONFIG_ROOT}/site/pages/` (`index.html`, `admin.html`, optional `assets/`, `favicon.{svg,ico,png}`, `apple-touch-icon.png`, `manifest.{public,admin}.webmanifest`, `sw.{public,admin}.js`, `robots.txt` — copied into container-local `/srv/{public,admin}` on start); runtime announcements live in `${CONFIG_ROOT}/site/station-log.json` (mounted at `/data`). Guided authoring & migration: `.agents/skills/station-admin-site/SKILL.md` |
| Behaviour | `site/init.sh` renders `site/nginx.conf.template` from `PUBLIC_*_HOST` and splits `/custom` into `/srv/public` and `/srv/admin`: `PUBLIC_SITE_HOST` → `index.html` + `/api/status` (`no-store`, public-safe Plex + Overseerr status only) + `/assets/station-log.json` (`max-age=60`), anything else (including `/api/health` and `/api/station-log`) 404; `PUBLIC_WWW_HOST` → 301 to apex; `PUBLIC_ADMIN_HOST` → admin page + `/api/health` + `/api/station-log` with `Cache-Control: no-store` and `X-Robots-Tag: noindex`; any other Host → 444. ETag/If-Modified-Since are off so edits never yield a stale 304 |
| Health | Docker healthcheck: `wget` of `http://127.0.0.1:8080/` with `Host: $$PUBLIC_SITE_HOST` every 30 s |
| Edit → publish | edit `${CONFIG_ROOT}/site/pages/` → `docker compose --env-file .env.config --profile advanced restart site` → `make site-check` (rebuild via `make site-build` only when `site/` engine files change) |
| Tunnel routes | `cloudflare-edge.yml` (`requires: site`, active when `SITE_ENABLED=true`) → `make edge-apply`; `site/tunnel/config.yml` is the reference ingress copy |

**Public-page rule:** Custom `index.html` must never contain LAN IPs, ports, API keys or admin hostnames. Its only outbound links are Plex (`https://app.plex.tv/desktop` / `https://watch.plex.tv/`) and Overseerr (`https://${PUBLIC_OVERSEERR_HOST}`). Custom `admin.html` links to the Access-gated `https://<service>.${DOMAIN}` hosts, Overseerr, and Plex (never sub-paths on the admin vhost; it serves `/` and assets only).

### `cloudflared` — Cloudflare Tunnel

| | |
|---|---|
| Image | `cloudflare/cloudflared:latest` |
| Command | `tunnel --no-autoupdate run` |
| Network | `proxy`; **no host ports** — outbound QUIC connection to Cloudflare edge |
| Env | `TUNNEL_TOKEN=${CLOUDFLARE_TUNNEL_TOKEN:-}` (interpolated by Compose from `.env.secrets` — see below), `TZ` |
| Depends on | `overseerr` (`site` is optional, gated by `SITE_ENABLED` in `scripts/bootstrap.py` and `cloudflare-edge.yml`) |
| Routes | **Remotely managed via IaC**: [`cloudflare-edge.yml`](../cloudflare-edge.yml) + `scripts/cloudflare-edge.py` (`make edge-apply`). Reference ingress copy: `site/tunnel/config.yml` |
| Live routes | `cooperstation.stream` → `http://site:8080` (Host header `cooperstation.stream`), `overseerr.` → `overseerr:5055`, `admin.` → `site:8080` (Host header `admin.cooperstation.stream`), `www` → `site:8080` (Host header `www.cooperstation.stream` → 301 at origin), `radarr.` → `radarr:7878`, `sonarr.` → `sonarr:8989`, `prowlarr.` → `prowlarr:9696`, `bazarr.` → `bazarr:6767`, `qbittorrent.` → `vpn:8080`, `npm.` → `npm:81`, `maintainerr.` → `maintainerr:6246`; catch-all `http_status:404` |
| Access | `admin.`, `radarr.`, `sonarr.`, `prowlarr.`, `bazarr.`, `qbittorrent.`, `npm.`, `maintainerr.` sit behind **Cloudflare Access** (Google sign-in, shared reusable policy `Cooper Station admins (Google)` for `CLOUDFLARE_ACCESS_ALLOW_EMAIL`, 24 h session). `cooperstation.stream`, `www`, `overseerr.` are public (Overseerr has its own Plex login, `overseerr.` itself is not Access-gated) |

**Start/restart only with `make tunnel-up`** — it passes both `--env-file` files, recreates `cloudflared` and then verifies the container (token length ≥ 100 and a fresh `Registered tunnel connection` since start), exiting non-zero otherwise. Never hand-run `docker compose up cloudflared` from a shell without the env files, and never put the token in `.env.config`.

Why this matters: `TUNNEL_TOKEN` is a Compose **interpolation** variable. It comes from the `--env-file` list and the caller's process environment — not from `CLOUDFLARE_TUNNEL_TOKEN` written inside the container's `env_file`. With no value interpolated, cloudflared starts with an empty token, the container stays `Up`, and the tunnel is silently dead. Details and history: [Decision Log](Decision-Log.md#tunnel-token-lesson-2026-12-15) and [Networking](Networking.md#cloudflare-tunnel-cloudflared).

### `tdarr` — transcoding (defined, paused)

| | |
|---|---|
| Image | `ghcr.io/haveagitgat/tdarr:latest` |
| Network | `proxy` + host ports `8265` (Web UI), `8266` (server) |
| Volumes | `${CONFIG_ROOT}/tdarr/server:/app/server`, `…/configs:/app/configs`, `…/logs:/app/logs`, `${MEDIA_ROOT}:/media`, `transcode:/temp` |
| Env | `PUID`, `PGID`, `TZ`, `UMASK_SET=002`, `nodeName=MainNode`, `serverIP=0.0.0.0`, `serverPort=8266`, `webUIPort=8265`, `internalNode=true`, `inContainer=true`, `ffmpegVersion=6` |
| State | Not configured and not meant to run yet. Profile must be named explicitly, e.g. `docker compose --env-file .env.config --profile advanced up -d tdarr`; `make up-d` does not start it |
| Plan | [Step 17](../plans/setup/17-media-processing.md), policy [17.1](../plans/setup/17.1-tdarr-policy.md) |

### `buildarr` + `bazarr-config` — one-shot configuration jobs

Both are short-lived helper containers (`restart: "no"`, `advanced` profile) that exit after applying configuration. They are meant to be run via `docker compose … run --rm <name>`, which removes the container. The two exited containers that may show up in `docker ps -a` (`buildarr` Exited (2), `bazarr-config` Exited (127)) are leftovers from earlier manual runs and can be deleted (`docker rm buildarr bazarr-config`); they are not running services.

| Container | Script | What it does |
|---|---|---|
| `buildarr` (`cooper-station-buildarr:latest`, built from `buildarr/Dockerfile`) | `buildarr-entrypoint.sh` + `buildarr.yml` (mounted read-only as `/config/buildarr.yml.tpl`) | Uses pre-installed pinned `buildarr==0.7.1`, `buildarr-prowlarr==0.5.3`, `buildarr-radarr==0.2.6`, `buildarr-sonarr==0.6.4` (with pinned pip fallback); renders `${VAR}` from `.env.secrets` into `/config/buildarr.yml`; applies compatibility patches; runs `buildarr run`; then idempotently syncs `PlexServer` Connect notifications on Radarr/Sonarr (`PLEX_LOCAL_TOKEN`). Reaches `prowlarr`, `radarr`, `sonarr`, `vpn` on `proxy` |
| `bazarr-config` (`python:3.11-alpine`) | `bazarr-config.sh` → `scripts/bazarr-apply.py` | Pushes the Bazarr settings from `.env.secrets` and `.env.config` (`BAZARR_SUBTITLE_PROFILE`, `BAZARR_SUBTITLE_LANGS`) to `http://bazarr:6767` using Python stdlib (links, API keys, default language profile, `embeddedsubtitles` + optional `opensubtitlescom` account); verifies `signalr` + flat provider lists |

What the Buildarr patches work around (all in `buildarr-entrypoint.sh`, upstream plugins lag the Arr versions): Pydantic `SecretStr` serialization; Radarr v5/Sonarr v4 `minUpgradeFormatScore >= 1`; `HostConfigResource` password confirmation + `logSizeLimit`; Prowlarr v2 duplicate `Other` category (0 vs 8000 → rewritten to 8000); Sonarr `NabCategory.OTHER = 8000` so LimeTorrents syncs. Without them `make buildarr-apply` fails at validation. Don't upgrade the pinned plugin behaviour without re-testing; see [Configuration § Automation-as-code](Configuration.md#automation-as-code).

---

## Upstream templates (not running)

`basic-compose.yaml` and `advanced-compose.yml` are the upstream DonMcD templates kept for reference. They reference services that are **not** in `docker-compose.yml` (NZBGet, Readarr, Lidarr, Autobrr, Flaresolverr, Tautulli, Tdarr workers, …). Ignore them for this server except as the origin of the idea.

## Where each service's state lives

| State | Location | Backed up by |
|---|---|---|
| Radarr / Sonarr / Prowlarr | `config/{radarr,sonarr,prowlarr}/{config.xml,*.db,Backups/}` | built-in scheduled backups + config copy |
| Bazarr | `config/bazarr/config/config.yaml`, `config/bazarr/db/bazarr.db`, `config/bazarr/backup/` | built-in weekly backup + config copy |
| Overseerr | `config/overseerr/settings.json`, `config/overseerr/db/db.sqlite3*` | config copy |
| Maintainerr | `config/maintainerr/maintainerr.sqlite` | `maintainerr.yml` (`make maintainerr-apply`) + config copy |
| qBittorrent | `config/qbittorrent/qBittorrent/qBittorrent.conf` | config copy |
| Plex | `config/plex/Library/Application Support/Plex Media Server/` (DB, metadata, Preferences.xml, Logs) | config copy (exclude `Cache` if space matters) |
| Gluetun | `config/vpn/` (regenerated; IP/state) | not needed |
| NPM | `config/npm/data/database.sqlite`, `config/npm/letsencrypt/` | config copy |
| Site engine / UI | `site/` (engine, Git) · `${CONFIG_ROOT}/site/pages/` (custom UI, config backup) · `${CONFIG_ROOT}/site/station-log.json` (announcements) | Git + config copy |
