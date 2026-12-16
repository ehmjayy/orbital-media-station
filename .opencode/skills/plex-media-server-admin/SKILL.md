---
name: plex-media-server-admin
description: Administer the Cooper Station Plex stack on the Endurance host (repo C:\plex-server\ultimate-plex-stack). Use for any task touching Plex, Radarr, Sonarr, Prowlarr, Bazarr, Overseerr, qBittorrent, Gluetun/VPN, Buildarr, the Cloudflare Tunnel/Access edge, the landing/admin site, Docker Compose profiles, the Makefile, or the .env.config / .env.secrets files of this repo. Do NOT use for unrelated Docker projects, other Plex servers, or the inactive legacy folders in C:\plex-server (htpc-download-box, stardarr, New folder).
---

# Plex Media Server administration (Cooper Station) — parent skill

This skill is the **entry point of a skills family and a router, not an
encyclopedia**. **`docs/` is the single source of truth** — open the linked page
in the repo root (`C:\plex-server\ultimate-plex-stack`) before acting. If this
skill and `docs/` disagree, `docs/` wins (and fix the skill).

Entry point: [docs/README.md](../../../docs/README.md) (task index) ·
[docs/Architecture.md](../../../docs/Architecture.md) ·
[docs/Services.md](../../../docs/Services.md) (per-container reference) ·
[docs/Specs.md](../../../docs/Specs.md) (doc index).

## Server at a glance

- **Host** `Endurance` — Windows 11 Pro, Docker Desktop (WSL2), repo
  `C:\plex-server\ultimate-plex-stack`, remote `ehmjayy/ultimate-plex-stack`.
- **Domain** `cooperstation.stream`. Public: apex landing page + `overseerr.`.
  Admin hosts (`admin.`, `radarr.`, `sonarr.`, `prowlarr.`, `bazarr.`,
  `qbittorrent.`, `npm.`) → Cloudflare Tunnel → **Cloudflare Access (Google)**.
  Plex = native remote access only, never proxied. No router ports forwarded.
- **Containers** on the external `proxy` network. Core (no profile): `vpn`
  (Gluetun → NordVPN OpenVPN), `qbittorrent` (`network_mode: "service:vpn"`,
  reach it at `vpn:8080`), `plex`, `radarr`, `sonarr`, `prowlarr`, `bazarr`,
  `overseerr`, `npm`. `advanced` profile: `site`, `cloudflared` (daily use),
  `tdarr` (paused), `buildarr` + `bazarr-config` (one-shot jobs).
  `make up-d` starts core only — never `site`/`cloudflared`.
- **Data** `MEDIA_ROOT`, `DOWNLOAD_ROOT`, `CONFIG_ROOT` = repo subfolders
  (`media/`, `downloads/`, `config/`). Phase 5 (move media to `D:` or NAS
  `Gargantua`) not started.
- Topology & data flow: [docs/Architecture.md](../../../docs/Architecture.md) ·
  naming: [plans/NAMING.md](../../../plans/NAMING.md) ·
  roadmap (history): [plans/setup/00-SETUP.md](../../../plans/setup/00-SETUP.md).

## Administration areas (one subsection per future child skill)

Each area lists its docs and its first-line commands. A child skill (see
[Skills family](#skills-family--future-split)) owns one area and links back
here for the shared conventions rather than repeating them.

### 1. Stack, containers & health — `plex-admin-stack`
- Docs: [docs/Command-Reference.md](../../../docs/Command-Reference.md) ·
  [docs/Configuration.md](../../../docs/Configuration.md) §profiles ·
  [docs/Health-Watch-List.md](../../../docs/Health-Watch-List.md) ·
  [docs/Troubleshooting.md](../../../docs/Troubleshooting.md).
- `make check` (env files complete, values never printed) · `make up-d` /
  `make down` (core only) · `make logs` or `docker logs <container>` ·
  `make buildarr-apply` (fallback: `docker compose --env-file .env.config
  --profile advanced run --rm buildarr`) · `make bazarr-apply` or
  `.\scripts\bazarr-apply.ps1` / `.cmd`.
- Restart **one** service only — Command Reference §Restart / recreate one
  service. Never `docker compose down` the whole stack, never `make clean`.

### 2. Networking, remote access & Cloudflare — `plex-admin-networking`
- Docs: [docs/Networking.md](../../../docs/Networking.md) ·
  [docs/Configuration.md](../../../docs/Configuration.md) §VPN ·
  [docs/Maintenance.md](../../../docs/Maintenance.md) §Secret rotation ·
  [docs/Services.md](../../../docs/Services.md) (cloudflared, vpn, npm).
- `make tunnel-up` (the only way to (re)start `cloudflared`; recreates +
  verifies) · `make tunnel-check` (read-only) ·
  `.\scripts\set-cloudflare-tunnel-token.ps1` (token → `.env.secrets` only).
- Tunnel routes are remotely managed in Zero Trust → Networks → Tunnels →
  `cooper-station`; dashboard is authoritative, `site/tunnel/config.yml` is a
  reference copy. The three `site` routes (apex, `www`, `admin.`) need an
  **HTTP Host Header** — the container answers `444` to unknown Hosts.
  `www` → 301 → apex; public paths other than `/` and `/assets/*` are 404.
- Access-gated admin hosts must answer unauthenticated requests with **302 to
  the Access login**; a `200` without login is a misconfiguration — fix in the
  dashboard immediately.
- VPN: only `qbittorrent` routes through `vpn` (kill switch = qBittorrent
  intentionally loses internet when the tunnel drops — correct).
- Never add a `plex.` route or proxy Plex through Cloudflare; never forward
  router ports; never point NPM at tunnel hostnames; never put LAN IPs, ports,
  keys or admin hostnames on the public landing page.

### 3. Media stack: Arrs, Bazarr, Overseerr, Buildarr — `plex-admin-media-stack`
- Docs: [docs/Services.md](../../../docs/Services.md) ·
  [docs/Configuration.md](../../../docs/Configuration.md) §Source of truth by
  service / §Automation-as-code ·
  [docs/Troubleshooting.md](../../../docs/Troubleshooting.md) §Known API quirks
  + §End-to-end verification · [docs/Health-Watch-List.md](../../../docs/Health-Watch-List.md).
- Change config at its source of truth: `buildarr.yml` → `make buildarr-apply`
  (never the Arr UI); Bazarr → `bazarr-apply`; Overseerr policy →
  `.\scripts\overseerr-user-policy.ps1` (`-WhatIf` first); NPM/Plex/Overseerr
  wizard → UI, verify against docs.
- Quirks not to re-learn: Bazarr form-field API + repeated list fields (and
  `enabled_providers` currently only `[opensubtitlescom]` — Embedded Subtitles
  missing); Overseerr `PATCH` 405 + thin admin flag; Buildarr shims; Cloudflare
  Host header.
- Open: real download → import → Plex scan not yet proven end-to-end; `make
  buildarr-apply` / `make bazarr-apply` untested on this host (use fallback).

### 4. Storage & retention — `plex-admin-storage`
- Docs: [docs/Storage.md](../../../docs/Storage.md) ·
  [docs/Storage-Management.md](../../../docs/Storage-Management.md) (research,
  decision pending) · [docs/Health-Watch-List.md](../../../docs/Health-Watch-List.md)
  §Monthly.
- Watch disk: > 15 % free on C:; `docker system df`; `downloads/`,
  `config/plex/` growth. Never `docker system prune -a --volumes` (kills the
  `transcode` volume and the `proxy` network). Phase 5 / NAS / Tdarr not started;
  do not implement a cleanup engine or the TV auto-purge without the user's
  decision (their scripts are another thread's untracked work).

### 5. Users & access — `plex-admin-users`
- Docs: [docs/User-Management.md](../../../docs/User-Management.md) ·
  [docs/Networking.md](../../../docs/Networking.md) §Cloudflare Access ·
  [docs/Services.md](../../../docs/Services.md) (overseerr, plex).
- Plex is the identity source; Overseerr auto-provisions on first Plex sign-in.
  Defaults: permissions `288` (request + auto-approve), 10 movies / 5 seasons
  per 7 days. Invite: share in Plex → friend signs in at Overseerr. Removal is
  manual: unshare in Plex, then delete the Overseerr user (session window ~30 d).
- Per-user overrides and Access allow-list changes: UI. Secret:
  `.\scripts\set-plex-admin-token.ps1` / `set-plex-local-token.ps1`.

### 6. Landing / admin site — `plex-admin-site`
- Docs: [docs/Networking.md](../../../docs/Networking.md) §Landing page and
  admin page (`site/`) · [docs/Services.md](../../../docs/Services.md) (site).
- `site/index.html` public, `site/admin.html` behind Access, `site/nginx.conf`
  routes by `Host`; files are baked into the image, so edit `site/` →
  `make site-build` → `make site-check`. Public page rule: no LAN IPs, ports,
  keys or admin hostnames; links only to Plex + Overseerr.
- Leave `site/assets/style.css` alone (uncommitted, owned by another thread)
  unless the task is about it.

### 7. Maintenance, backups & secret rotation — `plex-admin-maintenance`
- Docs: [docs/Maintenance.md](../../../docs/Maintenance.md) (backups, updates,
  restart one service, logs, secret rotation, restore) ·
  [docs/Decision-Log.md](../../../docs/Decision-Log.md) ·
  [docs/Future.md](../../../docs/Future.md).
- Updates are manual and explicit; back up before major updates; rotate the
  tunnel token via `set-cloudflare-tunnel-token.ps1` then `make tunnel-up`.
- This section **is** the "things to watch for and check" checklist; the full
  weekly/monthly list and open watch items are in
  [docs/Health-Watch-List.md](../../../docs/Health-Watch-List.md). Top items
  (also the basis for a future scheduled health-maintenance agent):

1. `make check` passes (env files complete, token in `.env.secrets` only).
2. `docker ps`: 9 core + `site` + `cloudflared` Up; `vpn` and `site` healthy.
   A `cloudflared` that is merely `Up` proves nothing.
3. Tunnel: dashboard *Healthy*, `docker logs cloudflared` shows `Registered
   tunnel connection`, `make tunnel-check` clean.
4. **Public baseline** — verify **before and after** any tunnel/network/site
   change: apex `https://cooperstation.stream/` → **200**; `www` → 301 → apex;
   the 7 admin hosts → **302 → Access**; `overseerr.` → **307** `/login`
   (or 200 after sign-in).
5. VPN egress: `docker exec vpn wget -qO- https://ipinfo.io/ip` → VPN exit IP,
   never the home WAN IP. `docker inspect -f '{{.State.Health.Status}}' vpn`.
6. Disk: > 15 % free on C:; `docker system df`; `downloads/`, `config/plex/`
   growth.
7. Open watch items: Bazarr `enabled_providers` only `opensubtitlescom`;
   real download → import → Plex scan not yet proven; `make buildarr-apply` /
   `make bazarr-apply` untested on this host; notifications deferred.

## Shared conventions (golden rules — the one place children inherit)

- **Never commit or print secrets.** Key names only; presence checks only
  (`make check`, names from `.env.secrets`, `KEY=` prefix from
  `docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}'`).
  `.env.config` is tracked and keyless; `.env.secrets` is gitignored; `.env` is
  a stub. `${VAR}` interpolation comes from `--env-file` files **and** the
  calling shell — never from a container's `env_file`; always pass
  `--env-file .env.config` (plus `.env.secrets` for tunnel/tooling).
- **Single maintainer: commit and push directly to `main`**
  (`ehmjayy/ultimate-plex-stack`). No branches, no PRs. Fetch/rebase on
  `origin/main` first.
- **Never proxy Plex**; no router port forwarding; admin hosts stay behind
  Cloudflare Access; tunnel token lives in `.env.secrets` only; `make
  tunnel-up` is the only way to (re)start `cloudflared`.
- **Public baseline before and after** any tunnel/network/site change (item 4
  above).
- **Never `docker compose down` / `make down` the whole stack or `make clean`**
  for a one-service change — recreate only that service.
- **Don't touch other threads' uncommitted/untracked work:** `site/assets/style.css`,
  `gluetun-readme.md`, `scripts/purge-stale-tv.ps1`, `scripts/test-purge-stale-tv.ps1`,
  `scripts/set-plex-local-token.ps1`, `docs/Maintenance.md` if modified by
  another thread. Don't touch `site/` or `cloudflared` unless the task is about
  them.
- **Legacy folders** `C:\plex-server\{htpc-download-box,stardarr,New folder}`
  are inactive — leave untouched unless the user asks.
- **Docs are the source of truth:** a behaviour change updates `docs/` in the
  same change; then re-check this skill's pointers and summary.
- **Ask before anything destructive:** volume/DB deletes, legacy dirs, user
  data, media reorganisation, storage cleanup, `prune`.

## Skills family / future split

This skill is the **parent/umbrella** (`plex-media-server-admin`) for the whole
stack. If the family is split, child skills live beside it under
`.opencode/skills/<name>/SKILL.md`, each scoped to one area above:
`plex-admin-stack`, `plex-admin-networking`, `plex-admin-media-stack`,
`plex-admin-storage`, `plex-admin-users`, `plex-admin-site`,
`plex-admin-maintenance`. Each child reads the parent's *Shared conventions*
(this file, or a future `references/conventions.md` if the shared rules move
there) and the same `docs/` pages — children add only area-specific steps,
never duplicate golden rules or runbooks. Scheduled health-maintenance agents
use this parent + `docs/Health-Watch-List.md` and read-only checks first.

## Layout

`.opencode/skills/plex-media-server-admin/SKILL.md` — this file only (no
`references/` or scripts yet; the docs and `scripts/` are the reference).
