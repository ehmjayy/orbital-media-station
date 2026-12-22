# Architecture Overview

Cooper Station is a single Windows host (`Endurance`) running Docker Desktop with one compose file. Ten core containers provide the Plex stack; the `advanced` profile adds the public edge (`site`, `cloudflared`, both in daily use) and optional tooling (`tdarr`, paused; `buildarr`, `bazarr-config`, one-shot jobs).

## How a request becomes a stream

```
 friend's browser ──► https://overseerr.cooperstation.stream (Cloudflare Tunnel → overseerr:5055)
        │  chooses movie / series; auto-approved (default policy)
        ▼
   Radarr / Sonarr  ──search──► Prowlarr (6 indexers: The Pirate Bay, LimeTorrents, YTS, Knaben, EZTV*, 1337x*)
                                          (*via optional FlareSolverr proxy on `proxy` network)
        │  grabs best release
        ▼
   vpn (Gluetun, IVPN WireGuard)  ◄── network namespace of ──  qbittorrent  ──► /media/downloads (pauses at ratio 0)
        │  kill switch: no tunnel ⇒ no internet for qBittorrent
        ▼
   Radarr / Sonarr hardlink import ──► /media/{movies,tv} (auto-removes torrent + download) ──► Plex Connect scan
        │                                         ▲ Bazarr writes subtitles beside the file
        ▼
   Plex (library scan) ──► Plex native remote access (app.plex.tv) or apps on the LAN
        │
        ▼
   Overseerr's "Plex Recently Added Scan" flips the request to Available
```

## Data flow by component

| Component | Reads / writes | Talks to |
|---|---|---|
| `cloudflared` | no volumes; token from env | Cloudflare edge (outbound QUIC) → `site`, `overseerr`, admin services on `proxy` |
| `site` | static files baked into its image | reached only by `cloudflared` on `proxy` (`:8080`) |
| `overseerr` | `config/overseerr` (settings.json, SQLite) | `${PLEX_HOST}:32400` (`host.docker.internal:32400` on Endurance), `radarr:7878`, `sonarr:8989`, internet for metadata |
| `radarr`, `sonarr` | `config/<app>`, `/media` (`/media/downloads`, `/media/movies`, `/media/tv`) | `prowlarr:9696` (indexers), `vpn:8080` (qBittorrent API), indexer sites directly, `${PLEX_HOST}:32400` (notify on import) |
| `prowlarr` | `config/prowlarr` | indexer sites; pushes indexers to Radarr/Sonarr (`fullSync`) |
| `bazarr` | `config/bazarr`, `/media` (`/media/movies`, `/media/tv`) | `radarr:7878` + `sonarr:8989` (REST + SignalR), subtitle providers |
| `qbittorrent` | `config/qbittorrent`, `/media` (`/media/downloads`) | internet **only** via `vpn`'s namespace; WebUI on `vpn:8080` |
| `plex` *(native Windows on Endurance; Docker profile optional)* | `%LOCALAPPDATA%\Plex Media Server`, `HKCU:\Software\Plex, Inc.\Plex Media Server`, `D:\media\movies`, `D:\media\tv` | clients (native remote access TCP `32400`), `plex.tv` (account, cert), Intel Quick Sync GPU |
| `npm` | `config/npm/data`, `config/npm/letsencrypt` | LAN only |
| `vpn` | `config/vpn` (runtime server lists) | IVPN servers (Zurich WireGuard pool) |

## Host-level facts

| Fact | Value |
|---|---|
| OS / engine | Windows 11 Pro, Docker Desktop (WSL2), Docker Desktop 4.103 |
| Repo | `C:\plex-server\orbital-media-station` (`github.com/ehmjayy/orbital-media-station`, branch `main`) |
| Data roots | `MEDIA_ROOT` = `D:/media` (`Gargantua`, 5 TB / 4.66 TB usable, NTFS), `DOWNLOAD_ROOT` = `D:/media/downloads` (reached via `/media/downloads`), `CONFIG_ROOT` = `C:/plex-server/orbital-media-station/config` (`.env.config`) |
| Docker network | `proxy` — external bridge, created once (`docker network create proxy` or automatically by `make bootstrap` / `make apply`); every container is on it |
| Named volume | `orbital-media-station_transcode` → bound to `${CONFIG_ROOT}/../transcode` (`C:/plex-server/orbital-media-station/transcode`); shared by `plex` (`/transcode`) and `tdarr` (`/temp`) |
| Apply entrypoint | `make apply` (`scripts/bootstrap.py`, Windows wrappers `scripts/apply.cmd` / `.ps1`) — single idempotent entrypoint from prerequisites (`proxy`, dirs, fresh-host API key seeding) through core startup, health checks, config appliers, and the Cloudflare edge |
| Profiles | every service has a per-service `profiles: [<svc>]` gated by `*_ENABLED` in `.env.config`; `site`, `cloudflared`, `tdarr`, `buildarr`, `bazarr-config` also keep `advanced` |
| Timezone | `America/Denver` (`TZ`) |
| UID / GID | `1000` / `1000` (`PUID`/`PGID`) |
| Public domain | `cooperstation.stream` — Cloudflare DNS + Tunnel (see [Networking](Networking.md)) |
| Exposed to the internet | only `cooperstation.stream`, `www.cooperstation.stream`, `overseerr.cooperstation.stream` (public) and the Access-gated `admin.`, `radarr.`, `sonarr.`, `prowlarr.`, `bazarr.`, `qbittorrent.`, `npm.`, `maintainerr.` — plus Plex via its own remote access |

## Container inventory (live 2026-12-16)

| Container | Image | Profile | VPN? | Source of truth |
|---|---|---|---|---|
| `vpn` | `qmcgaw/gluetun:latest` | core | – | `.env.config` + `.env.secrets` + compose env (IVPN WireGuard) |
| `qbittorrent` | `lscr.io/linuxserver/qbittorrent:latest` | core | **yes** (`network_mode: "service:vpn"`) | `config/qbittorrent` (UI) |
| `plex` *(native Windows on Endurance)* | Chocolatey `plexmediaserver` (`1.43.5.11079`, `PLEX_EXTERNAL=true`) | host (Windows) | no | Plex UI + `scripts/plex-apply.py` + `HKCU:\Software\Plex, Inc.\Plex Media Server` |
| `radarr` | `lscr.io/linuxserver/radarr:latest` (v6.0.4) | core | no | `buildarr.yml` |
| `sonarr` | `lscr.io/linuxserver/sonarr:latest` (v4.0.16) | core | no | `buildarr.yml` |
| `prowlarr` | `lscr.io/linuxserver/prowlarr:latest` (v2.3.0) | core | no | `buildarr.yml` |
| `bazarr` | `lscr.io/linuxserver/bazarr:latest` (v1.5.3) | core | no | `bazarr-config.sh` / `scripts/bazarr-apply.ps1` |
| `overseerr` | `lscr.io/linuxserver/overseerr:latest` (v1.34.0) | core | no | wizard + `scripts/overseerr-user-policy.ps1` + UI |
| `maintainerr` | `ghcr.io/maintainerr/maintainerr:latest` | core | no | Maintainerr UI (`config/maintainerr`) |
| `npm` | `jc21/nginx-proxy-manager:latest` | core | no | NPM UI (LAN only) |
| `site` | `cooper-station-site:latest` (built from `site/`) | advanced | no | `site/` files → `make site-build` |
| `cloudflared` | `cloudflare/cloudflared:latest` | advanced | no | Cloudflare dashboard (remotely managed) + token in `.env.secrets` |
| `tdarr` | `ghcr.io/haveagitgat/tdarr:latest` | advanced | no | **paused** — not configured (Step 17 planned) |
| `buildarr` | `python:3.11-slim` + pip (one-shot) | advanced | no | `buildarr.yml` + `buildarr-entrypoint.sh` |
| `bazarr-config` | `python:3.11-alpine` + curl (one-shot) | advanced | no | `bazarr-config.sh` |

Per-service detail (ports, mounts, env, login): [Services](Services.md).

## Profiles

- **Per-service profiles** (`plex`, `vpn`, `qbittorrent`, `radarr`, `sonarr`, `prowlarr`, `bazarr`, `overseerr`, `maintainerr`, `npm`, `cloudflared`, `site`, `tdarr`): controlled via `*_ENABLED` flags in `.env.config`. `make up-d` / `make apply` resolve active `--profile` arguments automatically via `scripts/bootstrap.py`.
- **`advanced` alias**: retained on `site`, `cloudflared`, `tdarr`, `buildarr`, and `bazarr-config`. `make up-d` never starts `site` or `cloudflared` (started by `make site-build`, `make tunnel-up`, or `make apply`). `buildarr` and `bazarr-config` are one-shot jobs (`run --rm`), not daemons. `tdarr` starts only when `TDARR_ENABLED=true` or `--profile tdarr` / `advanced` is passed explicitly.
- The "core / vpn / torrent / usenet" profiles shown in pre-2026 docs were never implemented in `docker-compose.yml` — ignore them.

## Network boundaries in one table

| Boundary | Rule |
|---|---|
| Internet → host | **No router port-forwarding.** Only Cloudflare Tunnel (outbound from `cloudflared`) reaches `site`, `overseerr` and the Access-gated admin hosts. Plex is reached via Plex native remote access |
| `cloudflared` → origin | Container names on `proxy` (`site:8080`, `overseerr:5055`, `radarr:7878`, …). All routes are defined in the Cloudflare dashboard (remotely managed); `site/tunnel/config.yml` is a reference copy only |
| LAN / host → services | Host ports published by compose on all interfaces: `plex:32400`, `radarr:7878`, `sonarr:8989`, `prowlarr:9696`, `bazarr:6767`, `overseerr:5055`, `vpn:8080` (qBittorrent WebUI), `vpn:8694` (torrent port, tcp+udp), `vpn:6789` (reserved for a Usenet client — nothing listens), `npm:80`, `npm:443`, `npm:81`. Nothing is forwarded on the router |
| Torrent egress | Only `qbittorrent`, only inside `vpn`'s network namespace (`network_mode: "service:vpn"`); Gluetun's firewall (kill switch) allows outbound only through the VPN tunnel |
| Everything else egress | Direct: Plex metadata, indexer searches, subtitle downloads, Overseerr metadata, Cloudflare Tunnel |
| Image/metadata | Plex pulls metadata and certificates from `plex.tv`; Arr apps fetch metadata/covers directly |

Detail: [Networking](Networking.md).

## What is deliberately NOT here

| Not used | Why |
|---|---|
| Router port-forwarding | Tunnel is outbound-only; nothing is published on the WAN |
| Tailscale / tailnet | Dropped 2026-12-15 — admin access is Cloudflare Tunnel + Access (see [Decision Log](Decision-Log.md#decisions-that-still-hold)) |
| NZBGet / Usenet | No such service in `docker-compose.yml`; port `6789` on `vpn` is only a placeholder map, nothing listens. Nothing uses Usenet today |
| Upstream-template extras (Readarr, Lidarr, Autobrr, Tautulli, Plex Meta Manager, Wizarr, Recyclarr, Dozzle, Unpackerr, …) | Present only in the upstream `advanced-compose.yml`; not in `docker-compose.yml`, not running (`flaresolverr` and `autobrr` have opt-in compose profiles) |
| Cloudflare-proxied Plex (`plex.` hostname) | Streaming through Cloudflare is against their terms; Plex uses its own remote access |
| NPM as a public entry point | NPM is kept for LAN TLS only; no proxy hosts for tunnel hostnames |
| Watchtower / automated container updates | Updates are manual and explicit (see [Maintenance § Updates](Maintenance.md#updates)) |
| Notifications (Discord / SMTP) | Deferred by choice; not configured (see [Future](Future.md)) |
| Hardware transcoding | *(Active since 2026-12-21 via native Windows Plex — Intel Iris Plus `8086:8a52`, D3D11VA decode + Quick Sync `h264_qsv` zero-copy encode; Docker container remains available as fallback without GPU passthrough on Windows)* |
| Media on `D:` | Done 2026-12-16: `MEDIA_ROOT=D:/media` (NTFS `Gargantua`), single `/media` mount shared by `qbittorrent`, `radarr`, `sonarr`, `bazarr` so imports hardlink cleanly — [Storage](Storage.md) |
