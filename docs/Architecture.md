# Architecture Overview

Cooper Station is a single Windows host (`Endurance`) running Docker Desktop with one compose file. Nine core containers provide the Plex stack; an `advanced` profile adds the public edge (`site`, `cloudflared`) and optional tooling (`tdarr`, `buildarr`, `bazarr-config`).

## Components

```
 INTERNET
    │  HTTPS 443 (outbound only – nothing is forwarded on the router)
    ▼
 Cloudflare edge  ── Cloudflare Access (Google, 1 email) ──►  admin.* / radarr.* / sonarr.* / prowlarr.* /
    │                                                             bazarr.* / qbittorrent.* / npm.*
    │ tunnel (QUIC, 4 connectors)
    ▼
 cloudflared ──► site:8080            landing page (cooperstation.stream), admin page (admin.cooperstation.stream),
    │                                   www → apex redirect
    └─────────► overseerr:5055         requests (overseerr.cooperstation.stream)  – public, Plex sign-in
                                      (plex.tv → Plex native remote access → plex:32400, not proxied)

 ── proxy docker network (all traffic that is NOT torrenting) ────────────────────────────────────────────────
   plex:32400      radarr:7878     sonarr:8989     prowlarr:9696    bazarr:6767    overseerr:5055
     │                │               │               │                │             │
     │                └──────┬────────┴───────────────┘                │             │
     │                       │  indexers (Prowlarr sync, fullSync)     │             │
     │                       │  download client: qBittorrent at vpn:8080  │             │
     │                       └───────────────┬──────────────────────────┘             │
     │                                       ▼                                        │
     │                                  vpn (Gluetun) ◄───────────────────────────────┘ (Plex metadata, search)
     │                                 network_mode: service:vpn
     │                                  qbittorrent (no own network stack – only reaches the internet via the VPN tunnel)
     │                                       │
     ▼                                       ▼
   /movies  /tv  (MEDIA_ROOT)        /downloads (DOWNLOAD_ROOT)  →  hardlink/move on import  →  /movies, /tv
     ▲                                       ▲
     │  Bazarr reads/writes subtitles        │  Radarr/Sonarr read completed downloads here
     └───────────────────────────────────────┴── all services mount the same host paths to the same container paths
```

| Data flow | Path |
|---|---|
| User requests a title | `overseerr` (Tunnel) → Radarr/Sonarr API |
| Search & grab | Radarr/Sonarr → Prowlarr indexers (3 public indexers) → release → qBittorrent |
| Download | qBittorrent → `vpn` network namespace → NordVPN tunnel → `/downloads/{movies,tv}` |
| Import | Radarr/Sonarr moves or hardlinks completed download → `/movies` or `/tv` |
| Subtitles | Bazarr watches Sonarr/Radarr via SignalR → Embedded Subtitles + OpenSubtitles.com → writes `.srt` beside media |
| Stream | Plex reads `/movies`, `/tv` → clients via Plex native remote access (or LAN `:32400`) |

## Host-level facts

| Fact | Value |
|---|---|
| OS / engine | Windows 11 Pro, Docker Desktop (WSL2), Docker 4.103 |
| Repo | `C:\plex-server\ultimate-plex-stack` |
| Data roots | `MEDIA_ROOT`, `DOWNLOAD_ROOT`, `CONFIG_ROOT` = `C:/plex-server/ultimate-plex-stack/{media,downloads,config}` (`.env.config`) |
| Docker network | `proxy` (external bridge, created once: `docker network create proxy`) |
| Named volume | `ultimate-plex-stack_transcode` → bound to `${CONFIG_ROOT}/../transcode`; shared by `plex` and `tdarr` |
| Profiles | services without `profiles:` always start; `site`, `cloudflared`, `tdarr`, `buildarr`, `bazarr-config` are `advanced` |
| Timezone | `America/Denver` |
| Public domain | `cooperstation.stream` (Cloudflare DNS + Tunnel; see [Networking](Networking.md)) |

## Container inventory (live 2026-12-16)

| Container | Image (pin style) | Profile | VPN? | Configured by |
|---|---|---|---|---|
| `vpn` | `qmcgaw/gluetun:latest` | core | – | `.env.config` + `.env.secrets` (NordVPN OpenVPN) |
| `qbittorrent` | `lscr.io/linuxserver/qbittorrent:latest` | core | **yes** (`network_mode: service:vpn`) | `config/qbittorrent` (WebUI password hash in `qBittorrent.conf`) |
| `plex` | `lscr.io/linuxserver/plex:latest` | core | no | Plex UI + `config/plex` (claimed; online key publish on) |
| `radarr` | `lscr.io/linuxserver/radarr:latest` (v6.0.4) | core | no | `buildarr.yml` |
| `sonarr` | `lscr.io/linuxserver/sonarr:latest` (v4.0.16) | core | no | `buildarr.yml` |
| `prowlarr` | `lscr.io/linuxserver/prowlarr:latest` (v2.3.0) | core | no | `buildarr.yml` |
| `bazarr` | `lscr.io/linuxserver/bazarr:latest` (v1.5.3) | core | no | `bazarr-config.sh` / `scripts/bazarr-apply.ps1` |
| `overseerr` | `lscr.io/linuxserver/overseerr:latest` (v1.34.0) | core | no | Overseerr UI + `scripts/overseerr-user-policy.ps1` |
| `npm` | `jc21/nginx-proxy-manager:latest` | core | no | NPM UI (LAN only) |
| `site` | `cooper-station-site:latest` (built from `site/`) | advanced | no | `site/` files + `make site-build` |
| `cloudflared` | `cloudflare/cloudflared:latest` | advanced | no | Cloudflare dashboard (remotely managed) + token in `.env.secrets` |
| `tdarr` | `ghcr.io/haveagitgat/tdarr:latest` | advanced | no | not configured (Step 17 planned) |
| `buildarr` | `python:3.11-slim` + pip (one-shot) | advanced | no | `buildarr.yml` + `buildarr-entrypoint.sh` |
| `bazarr-config` | `python:3.11-alpine` + curl (one-shot) | advanced | no | `bazarr-config.sh` |

Per-service detail (ports, mounts, settings): [Services](Services.md).

## Profiles

- **Core** (no profile key): `vpn`, `qbittorrent`, `plex`, `radarr`, `sonarr`, `prowlarr`, `bazarr`, `overseerr`, `npm`. Started by `make up-d` / `docker compose --env-file .env.config up -d`.
- **advanced**: `site`, `cloudflared`, `tdarr`, `buildarr`, `bazarr-config`. `site` and `cloudflared` are in daily use and are started through their own targets (`make site-build`, `make tunnel-up`), not through `up-d`. `tdarr` is defined but paused; `buildarr` and `bazarr-config` are run-to-exit jobs, not long-running services.

> `basic-compose.yaml` and `advanced-compose.yml` are upstream template files from [DonMcD/ultimate-plex-stack](https://github.com/DonMcD/ultimate-plex-stack); they are **not** used on this host. Only `docker-compose.yml` runs here.

## What is deliberately NOT here

| Not used | Why |
|---|---|
| Router port-forwarding | Tunnel is outbound-only; nothing is published on the WAN |
| Tailscale | Dropped 2026-12-15 — admin access is Cloudflare Tunnel + Access (see [Decision Log](Decision-Log.md)) |
| NZBGet / Usenet, Readarr, Lidarr, Autobrr, FlareSolverr, Tautulli, Tdarr workers, … | Not in `docker-compose.yml`; no port `6789` service exists even though the compose file maps the port on `vpn` |
| Cloudflare-proxied Plex | Streaming through Cloudflare is against their terms; Plex uses its own remote access |
| Watchtower / auto-updaters | Updates are manual and explicit (see [Maintenance](Maintenance.md#updates)) |
| Notifications (Discord/SMTP) | Deferred (see [Future](Future.md)) |

## Network boundaries in one table

| Boundary | Rule |
|---|---|
| Internet → host | No inbound ports. Only Cloudflare Tunnel (outbound from `cloudflared`) reaches `site`, `overseerr` and Access-gated admin hosts |
| `cloudflared` → origin | Container names on `proxy` (`site:8080`, `overseerr:5055`, `radarr:7878`, …) |
| LAN → services | Host ports published by compose and bound to all interfaces: `plex:32400`, `radarr:7878`, `sonarr:8989`, `prowlarr:9696`, `bazarr:6767`, `overseerr:5055`, `vpn:8080` (qBittorrent WebUI), `vpn:8694` (torrent port, tcp+udp), `vpn:6789` (reserved for a Usenet client, nothing listens), `npm:80`, `npm:443`, `npm:81` |
| Torrent egress | Only `qbittorrent`, only through `vpn`'s network namespace; kill switch drops everything else if the VPN is down |
| Everything else egress | Direct (Plex metadata, indexer searches, subtitle downloads, Cloudflare, Overseerr metadata) |

Detail: [Networking](Networking.md).
