# Documentation Index

The server documentation now lives in the topic files listed below. This page is kept so links from `plans/` and older notes keep working; **[README.md](README.md) is the entry point**.

## System design

| Document | Covers |
|---|---|
| [README.md](README.md) | Start here: what the server is, how to run it, who to ask for what |
| [Architecture.md](Architecture.md) | Components, data flow (request → stream), host facts, profiles, what is not running |
| [Services.md](Services.md) | Per-container reference: images, ports, volumes, env, source of truth, login/access, where state lives |
| [Networking.md](Networking.md) | `proxy` network, Cloudflare Tunnel routes, Cloudflare Access, public page rule, VPN egress and kill switch, NPM, authentication model |
| [Storage.md](Storage.md) | Host layout and paths inside containers, what grows, backups, moving the data drive |
| [Configuration.md](Configuration.md) | `.env.config` / `.env.secrets` key-by-key, source of truth per service, automation-as-code, VPN config, profiles |

## Operations

| Document | Covers |
|---|---|
| [Maintenance.md](Maintenance.md) | Backups, updates, restarting one service, logs, secret rotation, secret hygiene |
| [Health-Watch-List.md](Health-Watch-List.md) | Prioritized weekly / monthly checks + open watch items |
| [Troubleshooting.md](Troubleshooting.md) | Symptom → cause → fix tables, known API quirks, end-to-end verification |
| [Command-Reference.md](Command-Reference.md) | Make targets, scripts, copy-paste diagnostics |
| [User-Management.md](User-Management.md) | Provisioning model, default policy, overrides, removal |
| [Decision-Log.md](Decision-Log.md) | Phases, decisions that hold, incidents and lessons |
| [Future.md](Future.md) | Planned and deferred work |
| [Storage-Management.md](Storage-Management.md) | Research on storage-management options (decision pending; owned by another thread) |

## Quick facts

| | |
|---|---|
| Host | `Endurance` — Windows 11 Pro, Docker Desktop (WSL2) |
| Repo | `C:\plex-server\orbital-media-station` → `github.com/ehmjayy/orbital-media-station` (`main`) |
| Containers | 10 core (`vpn`, `qbittorrent`, `plex`, `radarr`, `sonarr`, `prowlarr`, `bazarr`, `overseerr`, `maintainerr`, `npm`) + `advanced` (`site`, `cloudflared`, `tdarr` paused, `buildarr`/`bazarr-config` one-shot) |
| Public edge | Cloudflare Tunnel `cooper-station` → `cooperstation.stream`, `www`, `overseerr.cooperstation.stream` public; `admin.` + 6 admin hostnames behind Cloudflare Access (Google) |
| VPN | IVPN WireGuard (Zurich pool), egress via `vpn` (Gluetun) shared by qBittorrent only; kill switch built in; qBittorrent bound to `tun0`; no port forwarding |
| Domain | `cooperstation.stream` (Cloudflare DNS) |
| Setup roadmap | [`plans/setup/00-SETUP.md`](../plans/setup/00-SETUP.md) |
