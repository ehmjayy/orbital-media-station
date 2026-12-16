---
name: plex-media-server-admin
description: Administer the Cooper Station Plex stack on the Endurance host (repo C:\plex-server\ultimate-plex-stack). Use for any task touching Plex, Radarr, Sonarr, Prowlarr, Bazarr, Overseerr, qBittorrent, Gluetun/VPN, Buildarr, the Cloudflare Tunnel/Access edge, the landing/admin site, Docker Compose profiles, the Makefile, or the .env.config / .env.secrets files of this repo. Do NOT use for unrelated Docker projects, other Plex servers, or the inactive legacy folders in C:\plex-server (htpc-download-box, stardarr, New folder).
---

# Plex Media Server administration (Cooper Station)

This skill is a router. **`docs/` is the single source of truth** — open the
linked page in the repo root (`C:\plex-server\ultimate-plex-stack`) before acting.
If this skill and `docs/` disagree, `docs/` wins (and fix the skill).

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

## Run, restart, check health

`make` targets — full table incl. direct compose fallbacks:
[docs/Command-Reference.md](../../../docs/Command-Reference.md) and
[docs/Configuration.md](../../../docs/Configuration.md) §Make targets.

| Need | Command |
|---|---|
| Validate env files (prints no values) | `make check` |
| Start / stop core | `make up-d` · `make down` (never `make clean`) |
| Restart **one** service | see Command Reference §Restart / recreate one service |
| Logs | `make logs` or `docker logs <container>` |
| Tunnel | `make tunnel-up` (only way; recreates + verifies) · `make tunnel-check` (read-only) |
| Site after editing `site/` | `make site-build` · `make site-check` |
| Arr/Prowlarr config | `make buildarr-apply` (if it fails: `docker compose --env-file .env.config --profile advanced run --rm buildarr`) |
| Bazarr config | `.\scripts\bazarr-apply.ps1` / `.cmd` (proven on Windows) or `make bazarr-apply` |
| Overseerr user policy | `.\scripts\overseerr-user-policy.ps1 -WhatIf` then without `-WhatIf` |

Troubleshooting + end-to-end verification: [docs/Troubleshooting.md](../../../docs/Troubleshooting.md).

## Configuration and secrets

[docs/Configuration.md](../../../docs/Configuration.md) — env model,
source of truth by service, `buildarr.yml`, `bazarr-config.sh`, profiles.

- **`.env.config`** — tracked, non-secret only. **`.env.secrets`** — gitignored
  values only; key names in `.env.secrets.example`. **`.env`** is a stub.
- `${VAR}` interpolation comes from `--env-file` files **and** the calling
  shell — never from a container's `env_file`. Always pass
  `--env-file .env.config` (plus `.env.secrets` for tunnel/tooling).
- **Presence checks only — never print a secret value.** Use `make check`,
  `Select-String -Path .env.secrets -Pattern '^\s*[A-Z_]+=' | % { ($_.Line -split '=')[0] }`
  (names only), or `docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}'`
  filtered on `KEY=`. Never echo/cat `.env.secrets`, paste values in chat, or
  put them on a command line.
- Secret writers (hidden input, atomic, write `.env.secrets` only):
  `scripts/set-cloudflare-tunnel-token.ps1`, `set-opensubtitles-secret.ps1`,
  `set-plex-admin-token.ps1`, `set-plex-local-token.ps1`.
- Change config at its source of truth: `buildarr.yml` → `make buildarr-apply`
  (never the Arr UI); Bazarr → `bazarr-apply`; Overseerr policy → script;
  NPM/Plex/Overseerr wizard → UI (verify against docs).

## Networking and remote access

[docs/Networking.md](../../../docs/Networking.md)

- Edge = outbound-only Cloudflare Tunnel `cloudflared` (remotely managed:
  routes/dashboard is authoritative; `site/tunnel/config.yml` is a reference
  copy only). Origins are container names on `proxy` (`site:8080`,
  `overseerr:5055`, `radarr:7878`, …); nothing is published on the host.
- The three `site` routes (apex, `www`, `admin.`) need an **HTTP Host Header**
  — the container answers `444` to unknown Hosts. `www` → 301 → apex.
  Public host paths other than `/` and `/assets/*` are 404 by design.
- Access-gated admin hosts must answer unauthenticated requests with **302 to
  the Access login**; a `200` without login is a misconfiguration — fix in the
  dashboard immediately.
- VPN: only `qbittorrent` routes through `vpn` (kill switch = qBittorrent
  intentionally loses internet when the tunnel drops — correct).
- Do **not**: forward router ports; add a `plex.` route or proxy Plex through
  Cloudflare; create tunnel routes/DNS for anything not in Networking.md; put
  LAN IPs, ports, keys, or admin hostnames on the public landing page; put
  `CLOUDFLARE_TUNNEL_TOKEN` in `.env.config`; hand-run `docker compose … up
  cloudflared` without both `--env-file` files; point NPM at tunnel hostnames.

## Maintenance runbooks

- **Backups, updates, restart one service, logs, secret rotation, restore** —
  [docs/Maintenance.md](../../../docs/Maintenance.md) (tunnel token rotation and
  other secrets are under §Secret rotation).
- **Users (invite, overrides, removal)** — [docs/User-Management.md](../../../docs/User-Management.md)
  (Plex is the identity source; Overseerr auto-provisions on first Plex sign-in;
  288 = request + auto-approve, 10 movies / 5 seasons per 7 days; removal is
  manual in Plex then Overseerr).
- **Quirks & API gotchas** — [docs/Troubleshooting.md](../../../docs/Troubleshooting.md)
  §Known API quirks (Bazarr form-field API and repeated list fields, Overseerr
  `PATCH` 405 / thin admin flag, Buildarr shims, Cloudflare Host header).
- **Storage / NAS migration** — [docs/Storage.md](../../../docs/Storage.md);
  [docs/Storage-Management.md](../../../docs/Storage-Management.md) is research
  with a decision pending — do not implement a cleanup engine unasked.
- **Decisions & history** — [docs/Decision-Log.md](../../../docs/Decision-Log.md).
- **Not built yet** — [docs/Future.md](../../../docs/Future.md).

## Things to watch for and check

Full weekly/monthly checklist and open watch items:
[docs/Health-Watch-List.md](../../../docs/Health-Watch-List.md). Top items:

1. `make check` passes (env files complete, token in `.env.secrets` only).
2. `docker ps`: 9 core + `site` + `cloudflared` Up; `vpn` and `site` healthy.
   A `cloudflared` that is merely `Up` proves nothing.
3. Tunnel: dashboard *Healthy*, `docker logs cloudflared` shows `Registered
   tunnel connection`, `make tunnel-check` clean.
4. Public baseline after any tunnel/network/site change:
   apex `https://cooperstation.stream/` → **200**; `www` → 301 → apex;
   the 7 admin hosts → **302 → Access**; `overseerr.` → **307** `/login`
   (or 200 after sign-in). Verify **before and after** the change.
5. VPN egress: `docker exec vpn wget -qO- https://ipinfo.io/ip` → VPN exit IP,
   never the home WAN IP. `docker inspect -f '{{.State.Health.Status}}' vpn`.
6. Disk: > 15 % free on C:; `docker system df`; `downloads/`, `config/plex/`
   growth; never `docker system prune -a --volumes` (kills `transcode` volume
   and `proxy` network).
7. **Open watch items** (see the doc): Bazarr `enabled_providers` only
   `opensubtitlescom` — Embedded Subtitles missing, OpenSubtitles.com needs an
   API key; real download → import → Plex scan not yet proven end-to-end;
   `make buildarr-apply`/`make bazarr-apply` untested on this host (use the
   direct compose / `.ps1` path if they fail); notifications deferred.
8. **Legacy folders** `C:\plex-server\{htpc-download-box,stardarr,New folder}`
   are inactive — leave untouched unless the user asks.

## Golden rules / safety

- **Never commit or print secrets.** Key names only; presence checks only.
- **Single maintainer: commit and push directly to `main`**
  (`ehmjayy/ultimate-plex-stack`). No branches, no PRs. Fetch/rebase on
  `origin/main` first.
- Leave uncommitted/untracked work alone: `site/assets/style.css` (owned by
  another thread), `gluetun-readme.md`, `scripts/purge-stale-tv.ps1` +
  `test-purge-stale-tv.ps1`, `scripts/set-plex-local-token.ps1` unless the task
  is about them.
- Do not touch `site/` or `cloudflared` unless the task is about them; site
  edits ship with `make site-build`; tunnel changes go through `make tunnel-up`.
- **Never `docker compose down` / `make down` the whole stack or `make clean`**
  for a one-service change — recreate only that service.
- Docs are the source of truth: a behaviour change updates `docs/` in the same
  change; then re-check this skill's pointers and summary.
- Ask before anything destructive: volume/DB deletes, legacy dirs, user data,
  media reorganisation, storage cleanup, `prune`.

## Layout

`.opencode/skills/plex-media-server-admin/SKILL.md` — this file only (no
`references/` or scripts; the docs and `scripts/` are the reference).
