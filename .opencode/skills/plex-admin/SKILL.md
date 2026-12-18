---
name: plex-admin
description: Administer the Cooper Station Plex stack on the Endurance host (repo C:\plex-server\ultimate-plex-stack). Use for any task touching Plex, Radarr, Sonarr, Prowlarr, Bazarr, Overseerr, qBittorrent, Gluetun/VPN (IVPN WireGuard), Buildarr, the Cloudflare Tunnel/Access edge, the landing/admin site, Docker Compose profiles, the Makefile, the docs/ source of truth, or the .env.config / .env.secrets files of this repo. Do NOT use for unrelated Docker projects, other Plex servers, or the inactive legacy folders in C:\plex-server (htpc-download-box, stardarr, New folder).
---

# Plex Media Server administration (Cooper Station) — parent skill

This skill is the **entry point of a skills family and a router, not an
encyclopedia**. **`docs/` is the single source of truth** — open the linked page
in the repo root (`C:\plex-server\ultimate-plex-stack`) before acting, and keep
it current after any behaviour change (see *Documentation loop* below). If this
skill and `docs/` disagree, `docs/` wins (and fix the skill).

Entry point: [docs/README.md](C:/plex-server/ultimate-plex-stack/docs/README.md) (task-oriented index) ·
[docs/Architecture.md](C:/plex-server/ultimate-plex-stack/docs/Architecture.md) ·
[docs/Services.md](C:/plex-server/ultimate-plex-stack/docs/Services.md) (per-container reference) ·
[docs/Command-Reference.md](C:/plex-server/ultimate-plex-stack/docs/Command-Reference.md) (make targets,
scripts, copy-paste PowerShell) · [docs/Specs.md](C:/plex-server/ultimate-plex-stack/docs/Specs.md)
(legacy index kept for links from `plans/`).

## Server at a glance

- **Host** `Endurance` — Windows 11 Pro, Docker Desktop (WSL2), repo
  `C:\plex-server\ultimate-plex-stack`, remote `ehmjayy/ultimate-plex-stack`.
- **Domain** `cooperstation.stream`. Public: apex landing page + `www` (301 at
  origin) + `overseerr.`. Admin hosts (`admin.`, `radarr.`, `sonarr.`,
  `prowlarr.`, `bazarr.`, `qbittorrent.`, `npm.`) → Cloudflare Tunnel →
  **Cloudflare Access (Google, single email, 24 h)**. Plex = native remote
  access only, never proxied. No router ports forwarded.
- **Containers** on the external `proxy` network. Core (no profile, 10): `vpn`
  (Gluetun → **IVPN WireGuard, Zurich pool**), `qbittorrent`
  (`network_mode: "service:vpn"`, reach it at `vpn:8080`, **bound to `tun0`**
  by `scripts/qbittorrent-init/90-bind-tun0.sh`), `plex`, `radarr`, `sonarr`,
  `prowlarr`, `bazarr`, `overseerr`, `maintainerr`, `npm`. `advanced` profile: `site`,
  `cloudflared` (daily use), `tdarr` (paused), `buildarr` + `bazarr-config`
  (one-shot jobs). `make up-d` starts core only — never `site`/`cloudflared`.
- **Data** `MEDIA_ROOT` = `D:/media`, `DOWNLOAD_ROOT` = `D:/media/downloads`, `CONFIG_ROOT` =
  `C:/plex-server/ultimate-plex-stack/config`. Library + downloads moved off `C:` to `D:` (Gargantua)
  2026-12-16, both on one disk so imports hardlink. Both pre-stack libraries are imported
  (150 Radarr/Plex movies in `D:\media\movies`; 13 Sonarr/Plex shows / 124 episodes in `D:\media\tv`).
- Topology & data flow: [docs/Architecture.md](C:/plex-server/ultimate-plex-stack/docs/Architecture.md) ·
  naming: [plans/NAMING.md](C:/plex-server/ultimate-plex-stack/plans/NAMING.md) ·
  roadmap (history): [plans/setup/00-SETUP.md](C:/plex-server/ultimate-plex-stack/plans/setup/00-SETUP.md).

## Administration areas (one subsection per future child skill)

Each area lists its docs and first-line commands. A child skill (see
[Skills family](#skills-family--future-split)) owns one area, links back here
for the shared conventions, and obeys the *Documentation loop*.

### 1. Stack, containers & health — `plex-admin-stack`
- Docs: [docs/Command-Reference.md](C:/plex-server/ultimate-plex-stack/docs/Command-Reference.md) ·
  [docs/Configuration.md](C:/plex-server/ultimate-plex-stack/docs/Configuration.md) §Docker Compose
  profiles · [docs/Health-Watch-List.md](C:/plex-server/ultimate-plex-stack/docs/Health-Watch-List.md) ·
  [docs/Troubleshooting.md](C:/plex-server/ultimate-plex-stack/docs/Troubleshooting.md).
- `make check` (env files complete, values never printed) · `make up-d` /
  `make down` (core only) · `make logs` or `docker logs <container>` ·
  `make buildarr-apply` (fallback: `docker compose --env-file .env.config
  --profile advanced run --rm buildarr`) · `make bazarr-apply` or
  `.\scripts\bazarr-apply.ps1` / `.cmd`.
- Restart **one** service only — Command Reference §Restart / recreate one
  service. Never `docker compose down` the whole stack, never `make clean`.

### 2. Networking, remote access & Cloudflare — `plex-admin-networking`
- Docs: [docs/Networking.md](C:/plex-server/ultimate-plex-stack/docs/Networking.md) (public surface,
  tunnel, Access, VPN + kill switch) · [docs/Configuration.md](C:/plex-server/ultimate-plex-stack/docs/Configuration.md)
  §VPN (Gluetun) / §Switching provider · [docs/Maintenance.md](C:/plex-server/ultimate-plex-stack/docs/Maintenance.md)
  §Secret rotation (Cloudflare Tunnel token, IVPN keys) ·
  [docs/Services.md](C:/plex-server/ultimate-plex-stack/docs/Services.md) (`cloudflared`, `vpn`, `npm`).
- `make tunnel-up` (the only way to (re)start `cloudflared`; recreates +
  verifies) · `make tunnel-check` (read-only) ·
  `make edge-plan` / `make edge-check` / `make edge-apply` / `make edge-verify` ·
  `.\scripts\set-cloudflare-tunnel-token.ps1` / `.\scripts\set-cloudflare-api-token.cmd`
  (tokens/email → `.env.secrets` only).
- Tunnel routes, DNS CNAMEs, and Access apps/policies are remotely managed
  via IaC from `cloudflare-edge.yml` (`scripts/cloudflare-edge.py`); `site/tunnel/config.yml`
  is kept in 1:1 parity as a reference copy. The **three** `site` routes (apex, `www`, `admin.`) need an
  **HTTP Host Header** — otherwise the site container answers `444`.
  `www` → 301 → apex; public paths other than `/` and `/assets/*` are 404.
- Access-gated admin hosts must answer unauthenticated requests with **302 to
  the Access login**; a `200` without login is a misconfiguration — fix in the
  dashboard immediately. NPM is LAN-only (no proxy hosts for tunnel hostnames).
- VPN: **IVPN WireGuard, Zurich** (`VPN_PROVIDER=ivpn`, `VPN_PROTOCOL=wireguard`,
  `VPN_SERVER_CITIES=Zurich` → `SERVER_CITIES`, `WIREGUARD_*` keys in `.env.secrets`). Only
  `qbittorrent` routes through `vpn`; it **must stay bound to `tun0`** (the
  custom-init hook sets `Session\Interface`), otherwise it announces out
  `eth0` and the kill switch returns `EPERM` — every torrent stalls at 0 %.
  Kill switch working = qBittorrent WebUI reachable but `docker exec vpn wget
  -qO- https://ipinfo.io/ip` times out and peers are unreachable; that is
  correct, fix the VPN, never bypass it. No port forwarding (IVPN has none).
  Never attach qBittorrent to `proxy` or add `ports:` to it.
- Never add a `plex.` route or proxy Plex through Cloudflare; never forward
  router ports; never put LAN IPs, ports, keys or admin hostnames on the public
  landing page.

### 3. Media stack: Arrs, Bazarr, Overseerr, Buildarr — `plex-admin-media-stack`
- Docs: [docs/Services.md](C:/plex-server/ultimate-plex-stack/docs/Services.md) ·
  [docs/Configuration.md](C:/plex-server/ultimate-plex-stack/docs/Configuration.md) §Source of truth by
  service / §Automation-as-code ·
  [docs/Troubleshooting.md](C:/plex-server/ultimate-plex-stack/docs/Troubleshooting.md) §Known API quirks
  + §End-to-end verification · [docs/Health-Watch-List.md](C:/plex-server/ultimate-plex-stack/docs/Health-Watch-List.md).
- Change config at its source of truth: `buildarr.yml` → `make buildarr-apply`
  (never the Arr UI); Bazarr → `scripts/bazarr-apply.py` (`make bazarr-apply` /
  `.\scripts\bazarr-apply.cmd`); Overseerr → `scripts/overseerr-apply.py`
  (`.\scripts\overseerr-user-policy.ps1 -WhatIf` first); Plex core prefs/libraries →
  `scripts/plex-apply.py`; Maintainerr settings/integrations/rules →
  `maintainerr.yml` + `scripts/maintainerr-apply.py` (`make maintainerr-apply` /
  `make maintainerr-check`, or `make apply` / `make plan` for the whole stack);
  NPM / Plex shares / Overseerr per-user overrides → UI, verify against docs.
- Quirks not to re-learn: Bazarr form-field API + repeated list fields (provider
  name is `embeddedsubtitles`, not `embedsubtitles`; Bazarr embeds its own
  OpenSubtitles.com API key in code); Overseerr `PATCH` 405 + thin admin flag;
  claimed Plex `/:/prefs` & `/library/sections` require `PLEX_ADMIN_TOKEN` /
  `PlexOnlineToken` (`.LocalAdminToken` returns 401); Buildarr shims +
  out-of-band `PlexServer` sync; Cloudflare Host header.
- Open: real subtitle download not yet proven; notifications deferred.

### 4. Storage & retention — `plex-admin-storage`
- Docs: [docs/Storage.md](C:/plex-server/ultimate-plex-stack/docs/Storage.md) ·
  [docs/Storage-Management.md](C:/plex-server/ultimate-plex-stack/docs/Storage-Management.md) (research,
  decision pending) · [docs/Maintenance.md](C:/plex-server/ultimate-plex-stack/docs/Maintenance.md)
  §Regular small jobs / §Stale TV purge · [docs/Health-Watch-List.md](C:/plex-server/ultimate-plex-stack/docs/Health-Watch-List.md)
  §Monthly.
- Watch disk: > 15 % free on C:; `docker system df`; `downloads/`,
  `config/plex/` growth. Never `docker system prune -a --volumes` (kills the
  `transcode` volume and the `proxy` network). Disk now spans `C:` (config, Docker, transcode) and `D:`
  (library + downloads); Tdarr not started;
  retention is handled by **Maintainerr** (`127.0.0.1:6246`, behind Cloudflare Access, declaratively configured via `maintainerr.yml` + `make maintainerr-apply`) + Radarr/Sonarr 14-day Recycle Bin (`/media/.trash`) and `unmonitor_deleted_*` (`buildarr.yml`).

### 5. Users & access — `plex-admin-users`
- Docs: [docs/User-Management.md](C:/plex-server/ultimate-plex-stack/docs/User-Management.md) ·
  [docs/Networking.md](C:/plex-server/ultimate-plex-stack/docs/Networking.md) §Cloudflare Access ·
  [docs/Services.md](C:/plex-server/ultimate-plex-stack/docs/Services.md) (overseerr, plex).
- Plex is the identity source; Overseerr auto-provisions on first Plex sign-in.
  Defaults: permissions `288` (request + auto-approve), 10 movies / 5 seasons
  per 7 days. Invite: share in Plex → friend signs in at Overseerr. Removal is
  manual: unshare in Plex, then delete the Overseerr user (session window ~30 d).
- Per-user overrides and Access allow-list changes: UI. Secret:
  `.\scripts\set-plex-admin-token.ps1` / `set-plex-local-token.ps1`.

### 6. Landing / admin site — `plex-admin-site`
- Docs: [docs/Networking.md](C:/plex-server/ultimate-plex-stack/docs/Networking.md) §Landing page and
  admin page (`site/`) · [docs/Services.md](C:/plex-server/ultimate-plex-stack/docs/Services.md) (site).
- `site/index.html` public, `site/admin.html` behind Access, `site/nginx.conf`
  routes by `Host`; files are baked into the image, so edit `site/` →
  `make site-build` → `make site-check`. Public page rule: no LAN IPs, ports,
  keys or admin hostnames; links only to Plex + Overseerr.
- **Station Log announcements:** stored at runtime in `config/site/station-log.json`
  (gitignored, mounted at `/data` in `site`). Edit via the **Station Log**
  editor on `admin.cooperstation.stream` (`GET`/`PUT /api/station-log`) or
  directly in `config/site/station-log.json` (JSON array of
  `{ "date": "YYYY-MM-DD", "title": "...", "body": "..." }`, newest first;
  `[]` hides the section) — no `site` rebuild needed. Keep entries public-safe
  (no LAN IPs, ports, keys, or admin hostnames).
- Leave `site/assets/style.css` alone (uncommitted, owned by another thread)
  unless the task is about it.

### 7. Maintenance, backups & secret rotation — `plex-admin-maintenance`
- Docs: [docs/Maintenance.md](C:/plex-server/ultimate-plex-stack/docs/Maintenance.md) (backups, updates,
  restart one service, logs, secret rotation, secret hygiene, regular small
  jobs) · [docs/Decision-Log.md](C:/plex-server/ultimate-plex-stack/docs/Decision-Log.md) ·
  [docs/Future.md](C:/plex-server/ultimate-plex-stack/docs/Future.md).
- Updates are manual and explicit; back up before major updates; rotate the
  tunnel token via `set-cloudflare-tunnel-token.ps1` then `make tunnel-up`;
  rotate IVPN keys per Configuration §Switching provider (recreate `vpn`, then
  re-attach `qbittorrent`).

## Things to watch for and check

This is the "things to watch for and check" checklist; the full weekly/monthly
list and open watch items are in
[docs/Health-Watch-List.md](C:/plex-server/ultimate-plex-stack/docs/Health-Watch-List.md). Top items
(also the basis for a scheduled health-maintenance agent):

1. `make check` passes (env files complete, token in `.env.secrets` only).
2. `docker ps`: 10 core + `site` + `cloudflared` Up; `vpn`, `maintainerr`, and `site` healthy.
   A `cloudflared` that is merely `Up` proves nothing.
3. Tunnel: dashboard *Healthy*, `docker logs cloudflared` shows `Registered
   tunnel connection`, `make tunnel-check` clean.
4. **Public baseline** — verify **before and after** any tunnel/network/site
   change: apex `https://cooperstation.stream/` → **200**; `www` → 301 → apex;
   the 7 admin hosts → **302 → Access**; `overseerr.` → **307** `/login`
   (or 200 after sign-in).
5. VPN egress: `docker exec vpn wget -qO- https://ipinfo.io/ip` → IVPN exit IP
   (CH), never the home WAN IP. `docker inspect -f '{{.State.Health.Status}}' vpn`
   → `healthy`. `docker logs qbittorrent | Select-String qbittorrent-init` →
   `Session\Interface -> tun0`.
6. Disk: > 15 % free on C:; `docker system df`; `downloads/`, `config/plex/`
   growth.
7. Open watch items (full list in Health-Watch-List.md): real subtitle
   download not yet proven; notifications deferred; Plex remote access stays
   green.

## Documentation loop (mandatory — docs/ stays the source of truth)

**Before changing anything:** open the docs page(s) for the area (map above)
and any runbook you will follow; if the doc and the live stack disagree, fix
the doc in the same change.

**After changing behaviour, the docs update ships in the same commit or an
adjacent commit of the same push.** Trigger = config that lives in git
(`buildarr.yml`, `bazarr-config.sh`, `buildarr-entrypoint.sh`,
`docker-compose.yml`, `.env.config` keys, Makefile targets, `scripts/`,
`site/nginx.conf`, the tunnel route table, compose profiles, VPN
provider/keys) · a decision, incident or lesson · a watch item that was
resolved. Update whichever of these are affected (map: doc → what it holds):

| Doc | Update when… |
|---|---|
| [Architecture.md](C:/plex-server/ultimate-plex-stack/docs/Architecture.md) | containers/profiles/edge/flow/VPN or anything "not here" changes |
| [Services.md](C:/plex-server/ultimate-plex-stack/docs/Services.md) | a container's image, ports, volumes, env, config source or login changes |
| [Configuration.md](C:/plex-server/ultimate-plex-stack/docs/Configuration.md) | env keys, source-of-truth wiring, automation scripts, VPN settings change |
| [Networking.md](C:/plex-server/ultimate-plex-stack/docs/Networking.md) | routes, DNS, Access, tunnel, VPN, kill switch, NPM change |
| [Storage.md](C:/plex-server/ultimate-plex-stack/docs/Storage.md) | paths, mounts, backups, NAS migration change |
| [Maintenance.md](C:/plex-server/ultimate-plex-stack/docs/Maintenance.md) | backup/update/restart/rotation/small-job procedures change |
| [Troubleshooting.md](C:/plex-server/ultimate-plex-stack/docs/Troubleshooting.md) | a new symptom/quirk is found or fixed |
| [Decision-Log.md](C:/plex-server/ultimate-plex-stack/docs/Decision-Log.md) | a decision, incident or lesson — **dated entry: what, why, commit** |
| [Health-Watch-List.md](C:/plex-server/ultimate-plex-stack/docs/Health-Watch-List.md) | a check changes, a watch item opens or is resolved |
| [User-Management.md](C:/plex-server/ultimate-plex-stack/docs/User-Management.md) | policy, onboarding, overrides or removal change |
| [Command-Reference.md](C:/plex-server/ultimate-plex-stack/docs/Command-Reference.md) | a make target, script or diagnostic changes |
| [README.md](C:/plex-server/ultimate-plex-stack/docs/README.md) | a doc is added, renamed or deleted (index stays accurate) |

Also update *this skill's* pointer map when a docs page is added, renamed or
deleted. **Scratch/state is not docs:** `STATUS.md`, `plans/setup/*` and
`config/*` / containers / Cloudflare dashboard / DB rows are history, roadmap
or transient state — docs describe the intended current system. Docs are
internal: never copy `STATUS.md` or secrets (key names only). Don't break
relative links or anchors — verify them after editing. Writing to `docs/` needs
no permission; it is part of the change, not a separate favour.

## Skills family / future split

This skill is the **parent/umbrella** (`plex-admin`) for the whole
stack. If the family is split, child skills live beside it (canonical
`~/.agents/skills/<name>/SKILL.md`, repo copy `.opencode/skills/<name>/SKILL.md`),
each scoped to one area above: `plex-admin-stack`, `plex-admin-networking`,
`plex-admin-media-stack`, `plex-admin-storage`, `plex-admin-users`,
`plex-admin-site`, `plex-admin-maintenance`. Each child reads the parent's *Shared conventions* +
*Documentation loop* (this file, or a future `references/conventions.md` if the
shared rules move there) and the same `docs/` pages — children add only
area-specific steps, never duplicate golden rules or runbooks. Scheduled
health-maintenance agents use this parent's checklist +
`docs/Health-Watch-List.md` (read-only checks first, report what changed, then
apply the Documentation loop for anything they fix).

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
  `gluetun-readme.md`, any untracked `scripts/*` or `.opencode/` files you do
  not own. Don't touch `site/` or `cloudflared` unless the task is about them.
- **Legacy folders** `C:\plex-server\{htpc-download-box,stardarr,New folder}`
  are inactive — leave untouched unless the user asks.
- **Docs are the source of truth:** see the *Documentation loop*; runnable
  commands are written for PowerShell on Endurance + `make` (Git Bash);
  public-page rule: no LAN IPs/ports/admin hostnames on `site/index.html`.
- **Ask before anything destructive:** volume/DB deletes, legacy dirs, user
  data, media reorganisation, storage cleanup, `prune`.

## Layout & visibility

`.opencode/skills/plex-admin/SKILL.md` — the repo copy (source for
docs links and review). Agent harnesses load skills from the canonical user
store `~/.agents/skills/plex-admin/SKILL.md` (same file, copied /
synced); repo-local `.opencode/skills/` alone is not scanned by Antigravity or
by OpenCode sessions started outside the repo. `scripts/` beside this file
holds the skill-management helpers (`detect-frameworks.ps1`,
`verify-skill.ps1`, `sync-skills.ps1`) from the
`agent-skill-manager` meta skill. `references/` and the host repo's `docs/` are
the reference.
