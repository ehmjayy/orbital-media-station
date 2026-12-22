---
name: station-admin
description: Administer an Orbital Media Station deployment (repo orbital-media-station, Endurance host C:\plex-server\orbital-media-station). Use for any task touching media servers (Plex), Radarr, Sonarr, Prowlarr, Bazarr, Overseerr, Maintainerr, qBittorrent, Gluetun/VPN (IVPN WireGuard), Buildarr, the Cloudflare Tunnel/Access edge, the landing/admin site, Docker Compose profiles, the Makefile, the docs/ source of truth, or the .env.config / .env.secrets files of this repo — including cancelling/removing stuck Overseerr requests, refunding request quotas, or deleting/purging movies or TV shows from the library. Do NOT use for unrelated Docker projects or other media servers.
---

# Orbital Media Station administration (`station-admin`) — parent skill

This skill is the **entry point of a skills family and a router, not an
encyclopedia**. **`docs/` is the single source of truth** — open the linked page
in the repo root (`C:\plex-server\orbital-media-station` on Endurance, or your
local clone root) before acting, and keep it current after any behaviour change
(see *Documentation loop* below). If this skill and `docs/` disagree, `docs/`
wins (and fix the skill).

*Link note:* Markdown links below are repo-relative from
`.agents/skills/station-admin/`. When loaded globally via `~/.agents/skills/station-admin`,
resolve `docs/` and `plans/` paths against your `orbital-media-station` clone root.

Entry point: [docs/README.md](../../../docs/README.md) (task-oriented index) ·
[docs/Architecture.md](../../../docs/Architecture.md) ·
[docs/Services.md](../../../docs/Services.md) (per-container reference) ·
[docs/Command-Reference.md](../../../docs/Command-Reference.md) (make targets,
scripts, copy-paste PowerShell) · [docs/Specs.md](../../../docs/Specs.md)
(legacy index kept for links from `plans/`).

For **brand-new host bring-up or migrating Cooper Station to a new host**, load
sibling skill [`station-admin-bootstrap`](../station-admin-bootstrap/SKILL.md).

## Server at a glance

- **Host** `Endurance` — Windows 11 Pro, Docker Desktop (WSL2), repo
  `C:\plex-server\orbital-media-station`, remote `ehmjayy/orbital-media-station`.
- **Domain** `cooperstation.stream`. Public: apex landing page + `www` (301 at
  origin) + `overseerr.`. Admin hosts (`admin.`, `radarr.`, `sonarr.`,
  `prowlarr.`, `bazarr.`, `qbittorrent.`, `maintainerr.`, `npm.`) → Cloudflare
  Tunnel → **Cloudflare Access (Google, single email, 24 h)**. Plex = native
  remote access (TCP `32400`), never proxied through Cloudflare.
- **Containers & modular toggles** on the external `proxy` network. Every
  runtime service has a matching Compose profile and `*_ENABLED` toggle in
  `.env.config`: core media/infra (`plex`, `vpn` Gluetun → **IVPN WireGuard,
  Zurich pool**, `qbittorrent` with `network_mode: "service:vpn"` bound to `tun0`
  via `90-bind-tun0.sh` + `91-configure-qbt.sh`, `radarr`, `sonarr`, `prowlarr`,
  `bazarr`, `overseerr`, `maintainerr`, `npm`), plus `site`, `cloudflared`,
  `tdarr` (paused), and one-shot jobs `buildarr` + `bazarr-config` (which also
  retain the `advanced` profile alias). `make up-d` starts enabled core runtime
  services only — never `site`/`cloudflared`.
- **Data** `MEDIA_ROOT` = `D:/media`, `DOWNLOAD_ROOT` = `D:/media/downloads`,
  `CONFIG_ROOT` = `C:/plex-server/orbital-media-station/config`. Library +
  downloads live on `D:` (Gargantua, NTFS) so imports hardlink across one
  `${MEDIA_ROOT}:/media` mountpoint.
- Topology & data flow: [docs/Architecture.md](../../../docs/Architecture.md) ·
  naming: [plans/NAMING.md](../../../plans/NAMING.md) ·
  roadmap (history): [plans/setup/00-SETUP.md](../../../plans/setup/00-SETUP.md).

## Administration areas (one subsection per sibling / future child skill)

Each area lists its docs and first-line commands. Sibling/child skills live
under `.agents/skills/<name>/SKILL.md`, inherit *Shared conventions* +
*Documentation loop* from this file, and never duplicate golden rules or runbooks.

### 0. Fresh-host setup & host migration — `station-admin-bootstrap` (active)
- Skill: [station-admin-bootstrap](../station-admin-bootstrap/SKILL.md).
- Entrypoints: `make doctor` · `make init-secrets` · `make check` ·
  `make bootstrap` · `make apply` (`make plan` dry-run) · `make edge-apply` ·
  `make drift` (`make export`).

### 1. Stack, containers & health — `station-admin-stack`
- Docs: [docs/Command-Reference.md](../../../docs/Command-Reference.md) ·
  [docs/Configuration.md](../../../docs/Configuration.md) §Docker Compose
  profiles · [docs/Health-Watch-List.md](../../../docs/Health-Watch-List.md) ·
  [docs/Troubleshooting.md](../../../docs/Troubleshooting.md).
- `make check` (env validation, no secrets printed) · `make apply` / `make plan`
  (idempotent convergence) · `make drift` (`0` sync, `2` drift, `1` error) ·
  `make up-d` / `make down` (core only) · `make logs` or `docker logs <container>`.
- Restart **one** service only — Command Reference §Restart / recreate one
  service. Never `docker compose down` the whole stack, never `make clean`.

### 2. Networking, remote access & Cloudflare — `station-admin-networking`
- Docs: [docs/Networking.md](../../../docs/Networking.md) (public surface,
  tunnel, Access, VPN + kill switch) · [docs/Configuration.md](../../../docs/Configuration.md)
  §VPN (Gluetun) / §Switching provider · [docs/Maintenance.md](../../../docs/Maintenance.md)
  §Secret rotation · [docs/Services.md](../../../docs/Services.md) (`cloudflared`, `vpn`, `npm`).
- Edge IaC: [`cloudflare-edge.yml`](../../../cloudflare-edge.yml) +
  [`scripts/cloudflare-edge.py`](../../../scripts/cloudflare-edge.py) →
  `make edge-plan` · `make edge-check` · `make edge-apply` · `make edge-verify`.
  `make tunnel-up` is the only way to (re)start `cloudflared` (recreates +
  verifies); `make tunnel-check` is read-only.
- Tunnel routes (`cooper-station`): `cloudflare-edge.yml` → `make edge-apply` is
  the source of truth; `site/tunnel/config.yml` stays in sync as reference. The
  **three** `site` routes (apex, `www`, `admin.`) need `httpHostHeader` —
  otherwise `site` answers `444`. `www` → 301 → apex; public paths other than
  `/` and `/assets/*` (plus `/api/status`) are 404.
- Access-gated admin hosts must answer unauthenticated requests with **302 to
  the Access login**; a `200` without login is a misconfiguration — run
  `make edge-verify` / fix immediately. NPM is LAN-only.
- VPN: **IVPN WireGuard, Zurich** (`VPN_PROVIDER=ivpn`, `VPN_PROTOCOL=wireguard`,
  `VPN_SERVER_CITIES=Zurich`, `WIREGUARD_*` keys in `.env.secrets`). Only
  `qbittorrent` routes through `vpn`; it **must stay bound to `tun0`** (custom
  init hooks [`90-bind-tun0.sh`](../../../scripts/qbittorrent-init/90-bind-tun0.sh)
  and [`91-configure-qbt.sh`](../../../scripts/qbittorrent-init/91-configure-qbt.sh)).
  Kill switch working = qBittorrent WebUI reachable, `tun0` down causes `EPERM`;
  fix the VPN, never bypass it. Never attach qBittorrent to `proxy` or add `ports:`.
- Never add a `plex.` route or proxy Plex through Cloudflare; never expose
  admin hostnames, LAN IPs, or keys on the public landing page.

### 3. Media stack: Arrs, Bazarr, Overseerr, Maintainerr, Buildarr — `station-admin-media-stack`
- Docs: [docs/Services.md](../../../docs/Services.md) ·
  [docs/Configuration.md](../../../docs/Configuration.md) §Source of truth by
  service / §Automation-as-code ·
  [docs/Troubleshooting.md](../../../docs/Troubleshooting.md) §Known API quirks ·
  [docs/Health-Watch-List.md](../../../docs/Health-Watch-List.md).
- Change config at its source of truth (or run `make apply`):
  - Prowlarr/Radarr/Sonarr: [`buildarr.yml`](../../../buildarr.yml) → `make buildarr-apply`
  - Bazarr: [`scripts/bazarr-apply.py`](../../../scripts/bazarr-apply.py) → `make bazarr-apply` / `.\scripts\bazarr-apply.cmd` (+ restart `bazarr`)
  - Overseerr: [`scripts/overseerr-apply.py`](../../../scripts/overseerr-apply.py) (`.\scripts\overseerr-user-policy.ps1` wrapper)
  - Plex core prefs/libraries: [`scripts/plex-apply.py`](../../../scripts/plex-apply.py)
  - Maintainerr: [`maintainerr.yml`](../../../maintainerr.yml) + [`scripts/maintainerr-apply.py`](../../../scripts/maintainerr-apply.py) → `make maintainerr-apply` / `make maintainerr-check`
  - **Request cancellation & library removal:** read [docs/Storage-Management.md](../../../docs/Storage-Management.md#manual-removal-procedures-scriptsremove-mediapy) and run [`scripts/remove-media.py`](../../../scripts/remove-media.py) (dry-run by default; `--apply` to mutate):
    - Incomplete / non-started request (refunds quota, never deletes completed downloads): `--list-stuck` to inspect, then `--mode request-only --request-id <ID>` (check blockers for completed movies/seasons, shared requests, and `--allow-partial-tv` / `--blocklist`).
    - Comprehensive library removal (movie, whole show, or `--season N`): `--mode full --title "<Title>"` dry-run first, **get explicit user confirmation**, then re-run with `--apply` (routes files through `/media/.trash` 14-day Recycle Bin; stops on Plex-only pre-stack items).
- Quirks not to re-learn: Bazarr form-field API needs repeated list fields
  (`embeddedsubtitles` + `opensubtitlescom`); Overseerr `PATCH` returns 405 (use
  `POST`, omit `apiKey`); `.LocalAdminToken` returns 401 on claimed Plex
  `/:/prefs` (`plex-apply.py` uses `PLEX_ADMIN_TOKEN` / `PlexOnlineToken`).

### 4. Storage & retention — `station-admin-storage`
- Docs: [docs/Storage.md](../../../docs/Storage.md) ·
  [docs/Storage-Management.md](../../../docs/Storage-Management.md) ·
  [docs/Maintenance.md](../../../docs/Maintenance.md) ·
  [docs/Health-Watch-List.md](../../../docs/Health-Watch-List.md) §Monthly.
- Watch disk: > 15 % free on C:; `docker system df`; `downloads/`,
  `config/plex/` growth. Never `docker system prune -a --volumes` (kills the
  `transcode` volume and the `proxy` network). Disk spans `C:` (config, Docker,
  transcode) and `D:` (library + downloads); Tdarr not started; retention is
  managed via [`maintainerr.yml`](../../../maintainerr.yml) + Radarr/Sonarr
  14-day Recycle Bin (`/media/.trash`) + `unmonitor_deleted_*`.

### 5. Users & access — `station-admin-users`
- Docs: [docs/User-Management.md](../../../docs/User-Management.md) ·
  [docs/Networking.md](../../../docs/Networking.md) §Cloudflare Access ·
  [docs/Services.md](../../../docs/Services.md) (overseerr, plex).
- Plex is the identity source; Overseerr auto-provisions on first Plex sign-in.
  Defaults: permissions `160` (`REQUEST` 32 + `AUTO_APPROVE` 128), 10 movies /
  5 seasons per 7 days. Removal is manual: unshare in Plex, then delete the
  Overseerr user.
- For extra quota or checking usage (`GET /api/v1/user/<id>/quota`, per-user
  overrides via `POST /api/v1/user/<id>/settings/main` or UI, no manual `used`
  reset), see
  [docs/User-Management.md](../../../docs/User-Management.md#per-user-overrides).
  Overseerr overrides do **not** auto-expire: for any **temporary** quota
  change, pair it with a one-time scheduled agent task (chosen by the active
  agent environment) to revert the overridden fields to `null`, verify via
  `GET /api/v1/user/<id>/quota`, and report back. If scheduling is unavailable,
  say so explicitly rather than leaving the override silently permanent.

### 6. Landing / admin site — `station-admin-site` (active)
- Skill: [station-admin-site](../station-admin-site/SKILL.md).
- Docs: [docs/Networking.md](../../../docs/Networking.md) §Landing page and
  admin page (`site/`) · [docs/Services.md](../../../docs/Services.md) (site).
- Reusable engine in `site/` (`nginx.conf.template`, `init.sh`, `log_api.py`,
  `Dockerfile`); operator-owned custom UI lives outside Git in
  `${CONFIG_ROOT}/site/pages/` (copied to `/srv/{public,admin}` on start).
  Toggle via `SITE_ENABLED` in `.env.config`; edit pages → `restart site` →
  `make site-check` (rebuild image via `make site-build` only when `site/`
  engine changes). Public page rule: no LAN IPs, ports, keys or admin
  hostnames; links only to Plex + Overseerr; `/api/status` public, `/api/health`
  admin-only.
- **Station Log announcements:** `config/site/station-log.json` (gitignored,
  mounted at `/data` in `site`), editable on `PUBLIC_ADMIN_HOST` or
  directly on disk without restarting `site`.

### 7. Maintenance, backups & secret rotation — `station-admin-maintenance`
- Docs: [docs/Maintenance.md](../../../docs/Maintenance.md) ·
  [docs/Decision-Log.md](../../../docs/Decision-Log.md) ·
  [docs/Future.md](../../../docs/Future.md).
- Updates are manual and explicit; back up `config/` before major updates or
  host moves; rotate secrets via the hidden-input scripts in `scripts/`.
- **`.env.secrets` backup reminder:** Remind the user to update their offline
  password-manager copy (e.g., 1Password) of `.env.secrets` after initial
  generation or any secret rotation (`set-*.ps1`/`.cmd`/`.py`, IVPN key regen,
  or `make init-secrets`), since `.env.secrets` is gitignored.

## Things to watch for and check

Full schedule and open watch items:
[docs/Health-Watch-List.md](../../../docs/Health-Watch-List.md). Top checks:

1. `make check` and `make drift` pass (`0` = in sync, no secrets printed).
2. `docker ps`: 10 core + `site` + `cloudflared` Up; `vpn`, `maintainerr`, and
   `site` healthy.
3. Tunnel & edge: `make tunnel-check`, `make edge-check`, `make edge-verify`
   (apex `200`, `www` `301`, 8 admin hosts `302 → Access`, `overseerr.` `307`).
4. VPN egress: `docker exec vpn wget -qO- https://ipinfo.io/ip` → IVPN exit IP
   (CH), `vpn` `healthy`, `qbittorrent` bound to `tun0`.
5. Disk: > 15 % free on C:; `docker system df`; `downloads/`, `config/plex/`
   growth.

## Documentation loop (mandatory — docs/ stays the source of truth)

**Before changing anything:** open the docs page(s) for the area (map above);
if the doc and the live stack disagree, fix the doc in the same change.

**After changing behaviour, the docs update ships in the same commit or an
adjacent commit of the same push.** Trigger = config in git (`buildarr.yml`,
`maintainerr.yml`, `cloudflare-edge.yml`, `docker-compose.yml`, `.env.config`
keys, `Makefile`, `scripts/`, `site/`) · a decision, incident or lesson · a
watch item resolved:

| Doc | Update when… |
|---|---|
| [Architecture.md](../../../docs/Architecture.md) | containers/profiles/edge/flow/VPN or anything "not here" changes |
| [Services.md](../../../docs/Services.md) | a container's image, ports, volumes, env, config source or login changes |
| [Configuration.md](../../../docs/Configuration.md) | env keys, source-of-truth wiring, automation scripts, VPN settings change |
| [Networking.md](../../../docs/Networking.md) | routes, DNS, Access, tunnel, VPN, kill switch, NPM change |
| [Storage.md](../../../docs/Storage.md) | paths, mounts, backups, NAS migration change |
| [Maintenance.md](../../../docs/Maintenance.md) | backup/update/restart/rotation/small-job procedures change |
| [Troubleshooting.md](../../../docs/Troubleshooting.md) | a new symptom/quirk is found or fixed |
| [Decision-Log.md](../../../docs/Decision-Log.md) | a decision, incident or lesson — **dated entry: what, why, commit** |
| [Health-Watch-List.md](../../../docs/Health-Watch-List.md) | a check changes, a watch item opens or is resolved |
| [User-Management.md](../../../docs/User-Management.md) | policy, onboarding, overrides or removal change |
| [Command-Reference.md](../../../docs/Command-Reference.md) | a make target, script or diagnostic changes |
| [README.md](../../../docs/README.md) | a doc is added, renamed or deleted (index stays accurate) |

Also update *this skill's* pointer map when a doc or sibling skill is added,
renamed, or deleted. **Scratch/state is not docs:** `STATUS.md`, `plans/setup/*`
and `config/*` are history, roadmap or transient state.

## Skills family / future split

This skill is the **parent/umbrella** (`station-admin`). Active siblings:
[`station-admin-bootstrap`](../station-admin-bootstrap/SKILL.md),
[`station-admin-site`](../station-admin-site/SKILL.md). Future area splits
(`station-admin-stack`, `station-admin-networking`, `station-admin-media-stack`,
`station-admin-storage`, `station-admin-users`,
`station-admin-maintenance`) live beside them under `.agents/skills/<name>/SKILL.md`,
inherit *Shared conventions* + *Documentation loop* from this file, and never
duplicate golden rules or runbooks.

## Shared conventions (golden rules — inherited by all sibling skills)

- **Never commit or print secrets.** Key names only; presence checks only
  (`make check`, key-prefix checks). `.env.config` is tracked and keyless;
  `.env.secrets` is gitignored; `.env` is a stub. Always pass
  `--env-file .env.config` (plus `.env.secrets` for tunnel/tooling).
- **Single maintainer: commit and push directly to `main`**
  (`ehmjayy/orbital-media-station`). Fetch/rebase on `origin/main` first.
- **Never proxy Plex**; admin hosts stay behind Cloudflare Access; tunnel token
  lives in `.env.secrets` only; `make tunnel-up` is the only way to (re)start
  `cloudflared`.
- **Public baseline before and after** any tunnel/network/site change (`make edge-verify`).
- **Never `docker compose down` / `make down` the whole stack or `make clean`**
  for a one-service change — recreate only that service.
- **Don't touch other threads' work.**
- **Docs are the source of truth:** see *Documentation loop*; runnable commands
  support PowerShell + `make` / Python cross-platform; public-page rule: no
  LAN IPs/ports/admin hostnames on `site/index.html`.
- **Ask before anything destructive:** volume/DB deletes, legacy dirs, user
  data, media reorganisation, storage cleanup, `prune`.

## Layout & visibility

`.agents/skills/<name>/SKILL.md` is the **single repo-canonical source of
truth** (scanned natively by Antigravity, OpenCode, Codex, and Copilot CLI). On
Endurance and fresh hosts, run `make skills-install` (or
`scripts/install-skills.cmd` / `scripts/install-skills.sh`) to link
`~/.agents/skills/<name>` via directory junction (`mklink /J` on Windows) or
symlink (`ln -s` on Linux/macOS) so sessions outside the repo root load the
same skills with zero copy drift.
