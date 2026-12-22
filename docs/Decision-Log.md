# Decision Log — what changed and why

Concise record of the choices that shape the stack today. Git history has the blow-by-blow; `plans/setup/` has the build steps. Dates are 2025-12 for the upstream baseline and 2026-12 for this deployment.

## Phases and current status

| Phase / step | Status | Outcome |
|---|---|---|
| 1–2 Preparation, network plan, env files, directories | done | Windows 11 + Docker Desktop; `proxy` network; `.env.config` / `.env.secrets` split |
| 3 VPN gateway (Gluetun) | done | IVPN WireGuard (Zurich pool) since 2026-12-16 (initial: NordVPN OpenVPN/TCP), kill switch by default, `qbittorrent` shares its namespace and is bound to `tun0` |
| 4–8 Core services (NPM, Plex, qBittorrent, Prowlarr, Buildarr, Radarr/Sonarr/Bazarr, Overseerr) | done | core 9 containers on `proxy`; Plex claimed; libraries Movies + TV |
| 9–10.1 Configuration as code | done | `buildarr.yml` + patched `buildarr-entrypoint.sh` apply Prowlarr/Radarr/Sonarr |
| 11–13 Arrs, Overseerr, interlinking | done | Bazarr ↔ Arrs (SignalR live), Overseerr → Radarr/Sonarr, identical `/downloads` |
| 14 Public access, landing, admin | **done** (updated 2026-12-16) | Cloudflare Tunnel + Access; Tailscale dropped; landing page live |
| 15 System verification | **done** (2026-12-16) | Full chain verified over IVPN with *Flow (2024)* 720p: request/grab → qBittorrent 100 % → Radarr `downloadFolderImported` → `media/movies` → Plex Movies. Test item removed afterwards (not kept) |
| 16 NAS migration / 17 Tdarr | **16 done** (2026-12-16) / 17 planned | Library **and** downloads moved to `D:/media` (`Gargantua`); `shows/` there is the pre-stack library, not yet imported. Tdarr defined, paused, blocked on the storage decision |
| Storage management / TV auto-purge (2026-12-16) | **done** (engine deployed; UI setup pending) | Option A (**Maintainerr**) deployed on `proxy` (`127.0.0.1:6246`, behind Cloudflare Access at `maintainerr.cooperstation.stream`); 14-day Recycle Bin (`/media/.trash`), Unmonitor Deleted Movies/Episodes, and 10000 MB Minimum Free Space applied via `buildarr.yml`. Standalone `scripts/purge-stale-tv.ps1` retired |
| IVPN switch (2026-12-16) | done | IVPN WireGuard Zurich pool; kill switch verified; Flow 720p end-to-end; qBittorrent bound to `tun0` |
| Native Windows Plex migration (2026-12-21) | done | Plex Media Server `1.43.5.11079` installed via Chocolatey on Endurance; DB (`media_parts` 58 movies + 39 TV eps, `section_locations` updated to `D:\media\{movies,tv}`), metadata/cache, and 28 `Preferences.xml` keys migrated into `%LOCALAPPDATA%\Plex Media Server` + `HKCU:\Software\Plex, Inc.\Plex Media Server` (preserving `MachineIdentifier`, 23 accounts, watch history, shares). Intel Quick Sync HW transcoding verified (`d3d11va` decode + `h264_qsv` zero-copy encode, `6.0x` realtime on 1080p REMUX). Stack decoupled via `PLEX_EXTERNAL=true`, `PLEX_HOST=host.docker.internal`, `PLEX_MOVIES_PATH`, `PLEX_TV_PATH`, `PLEX_FS_EVENTS=true`; `buildarr-entrypoint.sh` token precedence fixed (`PLEX_ADMIN_TOKEN` before `PLEX_LOCAL_TOKEN`). `config/plex/` retained untouched as rollback backup |

## Decisions that still hold

| Decision | Why |
|---|---|
| **Selective VPN**: only `qbittorrent` in `vpn`'s network namespace; everything else direct | torrent privacy without slowing/breaking metadata, indexers, streaming |
| **IVPN WireGuard** (switched 2026-12-16, user chose IVPN over NordVPN) | user prefers IVPN (prepaid a year); native Gluetun WireGuard integration; **no port forwarding** accepted: listen port outgoing-only, downloads verified |
| **qBittorrent session bound to `tun0`** (LinuxServer custom-init hook `scripts/qbittorrent-init/90-bind-tun0.sh`) | Gluetun's WireGuard policy route needs the bind: an unbound libtorrent session picks `eth0`'s main route and the kill switch drops its tracker UDP as `EPERM` (`Operation not permitted`), stalling every torrent at 0 % |
| **No router port-forwarding except Plex TCP `32400`** (updated 2026-12-16); outbound-only Cloudflare Tunnel for everything else | avoids Plex Relay bandwidth caps (`1–2 Mbps`) for remote users while keeping all admin/Arr/qBittorrent services unexposed; `customConnections=http://192.168.1.124:32400` lets LAN clients connect locally instead of falling back through Docker's `172.20.0.x` bridge |
| **Plex native remote access**, never proxied through Cloudflare or NPM | streaming via Cloudflare violates their terms; Plex app.plex.tv handles punch-through/relay |
| **Public surface = landing + Overseerr**; admin hosts behind Cloudflare Access (Google, single email, 24 h) | minimal public exposure; admin convenience; no second network to join |
| **Tailscale dropped** (2026-12-15) | Access-gated hostnames replaced it; nothing depends on a tailnet |
| **NPM kept, LAN only** (2026-12-16) | still useful for local TLS names; not the public edge; no proxy hosts for tunnel hostnames |
| **Bazarr configured by script, not Buildarr** | no Buildarr plugin for Bazarr; settings live in env → API applier |
| **Template repo origin** (DonMcD/ultimate-plex-stack) | `basic-compose.yaml` / `advanced-compose.yml` remain as upstream reference only; the real compose file is `docker-compose.yml` |
| **Single maintainer, direct to `main`** | no branches or PRs; commit per topic |
| **Docs structure**: topic files + `README` index in `docs/` | flat folder with an index is enough at this size; no subfolders |
| **Secrets only in `.env.secrets`**; `.env.config` tracked and keyless | a blank token in the committed `.env.config` was the root cause of the tunnel incident (below) |
| **Manual user removal** (Dec 2026-12-15) | small known list; a disabling script was more risk than value; `overseerr-plex-users.ps1` kept as reference only |
| **Default user policy 160 + 10 movies / 5 series-seasons per 7 days, auto-approve** | friends request freely without admin approval (movies & TV); quotas stop runaway queues (corrected 2026-12-20 from 288/`global*Limit`, which only auto-approved movies and didn't enforce quotas) |
| **Default TV quality profile `720p`** (changed 2026-12-20; Movies stays `1080p`) | lower storage/bandwidth footprint for TV series; Overseerr `sonarr` server default set to `720p` in `scripts/overseerr-apply.py` |
| **Storage on `D:` (`Gargantua`)** (changed 2026-12-16; supersedes "stay on C:") | library **and** downloads both live on `D:/media` so imports stay same-drive (hardlinks, instant renames); `CONFIG_ROOT` and transcode stay on `C:` for speed. A future bigger disk/NAS repeats the same two-key + recreate procedure ([Storage.md](Storage.md#moving-the-data-drive-cutover-done-2026-12-16-repeat-for-a-bigger-disk-or-nas)) |
| **qBittorrent queue limits: `6` DL / `3` UL / `9` total, `dont_count_slow_torrents=true`, `400`/`75` conns** (updated 2026-12-20) | balances queue clearing against single USB HDD (`D:`) writes, avoids stalled peers blocking slots on IVPN without port forwarding; enforced via `check_qbit_drift` |
| **Maintainerr + 14d Recycle Bin + Unmonitor Deleted** (2026-12-16) | user chose Maintainerr (Option A) behind Cloudflare Access for both TV and movie retention, retiring `scripts/purge-stale-tv.ps1`; Radarr/Sonarr configured via `buildarr.yml` with `/media/.trash` (14 days), `unmonitor_deleted_*`, and `10000` MB minimum free space |
| **Manual request/library removal via script + skill, not self-service UI** (2026-12-22) | skipped adding custom Plex OAuth/session auth + delete endpoints to the public landing page for a small invite-only server; documented both workflows (incomplete/non-started request cancellation with quota refund vs. full library purge) in [Storage-Management.md](Storage-Management.md#manual-removal-procedures-scriptsremove-mediapy) and added dry-run-by-default `scripts/remove-media.py` routed from `station-admin` |
| **Temporary Overseerr quota overrides paired with a scheduled agent task** (2026-12-22) | Overseerr overrides do not auto-expire; skill/docs declaratively require a one-time scheduled agent task (mechanism chosen by the active agent environment) to revert temporary quota overrides to `null`, verify, and report |

## Incidents and lessons (concise)

### Tunnel token lesson (2026-12-15)

- **What happened:** the landing page and admin hosts were unreachable from the internet while `cloudflared` showed `Up`. The token was empty in the running container.
- **Root causes (two):**
  1. A token value had been stored in the **committed** `.env.config` (`5d7fe7f` moved it out; `set-cloudflare-tunnel-token.ps1` now refuses any target except `.env.secrets`).
  2. `TUNNEL_TOKEN=${CLOUDFLARE_TUNNEL_TOKEN:-}` in `docker-compose.yml` is a Compose **interpolation** variable — resolved from `--env-file` files and the calling process environment, never from the container `env_file`. Any plain `compose up cloudflared` from a shell without the value exported started a token-less, silently dead tunnel (`979d941`).
- **What changed:** token rotated (dashboard); `make tunnel-up` (`scripts/tunnel-up.sh`) always passes both `--env-file .env.config --env-file .env.secrets`, then `scripts/verify-tunnel-env.sh` inspects the container itself (token length ≥ 100, fresh `Registered tunnel connection` since start) and exits non-zero otherwise; `make tunnel-check` / `scripts/fresh-shell-check.sh` prove interpolation from a clean environment; `make check` fails if the token is missing/empty or lives in `.env.config`. Verified live twice from a clean shell (248-char token, 2–4 connectors).
- **Also learned:** a Cloudflare dashboard "copy" gives the whole `docker run … --token …` snippet, not just the token → `scripts/set-cloudflare-tunnel-token.py --target secret` extracts it from the clipboard without echo. Tunnel tokens are long `eyJ…` strings; the team login host is `summer-wood-3429.cloudflareaccess.com`. Do not paste a token into a command line or chat (history).

### Stale-cache fix (2026-12-15)

- **What happened:** after the SpaceTrekk restyle, returning visitors still saw the old stylesheet although the image had the new file (`4189fe3`). A browser-held pre-restyle ETag/Last-Modified got a 304 whose body came from the old build, and Cloudflare served the old asset `public, max-age=14400` regardless of nginx.
- **Fix (`ac04f58`):** `site/nginx.conf` sets `etag off; if_modified_since off;` — files are served unconditionally with `Cache-Control` deciding freshness. Verified: stale validators → 200 + new bytes.
- **Also:** the stylesheet has zero `var()` in declarations and no `@layer`/nesting (plain hex/rgba with fallbacks; `:root` tokens kept) — `4a7393b`, because the integrated browser rendered old rules that weren't in the file (viewer-layer artifact; still, plain CSS is safer). Starfield is ~30 `box-shadow` dots on pseudo-elements (`320cb03`); `repeating-gradient` tiles paint nothing in the embedded browser.
- **Left open:** Cloudflare's cache TTL for `/assets/*` is a dashboard setting (not in the repo) — purge or wait out the TTL. (Mitigated 2026-12-16: `site/init.sh` now stamps `assets/style.css?v=<sha256>` in the served HTML on start so Cloudflare never serves a stale cached stylesheet for an updated `style.css`.)

### Bazarr `enabled_providers` nested-list bug (2026-12-15, `0d19529`)

- **What happened:** a JSON-literal `enabled_providers` was stored as a one-element nested list and Bazarr silently dropped all but the last provider on restart (config.yaml became `[ - - embedsubtitles ]` on a single line).
- **Fix:** both Bazarr appliers send repeated form fields and the PowerShell applier verifies the lists are flat (warns if nested). Running value today is flat: `[opensubtitlescom]` — see [Services § Bazarr](Services.md#bazarr--subtitles) for the still-open embedded-subtitles gap.
- **Creating profile 1:** Bazarr creates profile 1 only when a `languages-enabled` field accompanies `languages-profiles`; re-saving an all-enabled profile makes it re-insert profile 1 → `UNIQUE constraint failed` (HTTP 500). Appliers therefore only create a profile when its name is missing.

### Buildarr vs. newer Arr versions (2026-12-14, `0dca114`)

- Radarr v6 / Sonarr v4.0.16 / Prowlarr v2.0 ship API shapes that upstream `buildarr-*` plugins (radarr 0.2.6, sonarr 0.6.4, prowlarr 0.5.3) do not fully match. Rather than pin old apps, `buildarr-entrypoint.sh` monkey-patches the clients at run time: `SecretStr` unwrapping, `minUpgradeFormatScore >= 1`, `HostConfigResource` password confirmation + `logSizeLimit`, Prowlarr v2 duplicate `Other` category (0 → 8000), `NabCategory.OTHER = 8000` (LimeTorrents). `delete_unmanaged: false` everywhere so UI additions survive.
- Live apply is idempotent (second run: no changes).

### Overseerr 1.34 admin + user policy (2026-12-14/15, `7d812a8`, `6578e76`)

- Driving the first-admin login through the API creates user 1 with the `ADMIN` flag only (value 2) — enough for settings APIs once the browser wizard has also been completed. If a settings page 403s, grant full admin permissions in the UI.
- The settings endpoint answers `PATCH` with 405; `scripts/overseerr-user-policy.ps1` uses `POST /api/v1/settings/main`, omits the read-only `apiKey`, merges the rest of the settings object, reads back and asserts. Sets 160 (`REQUEST` 32 + `AUTO_APPROVE` 128), `defaultQuotas` (10 movies / 5 TV seasons per 7 days), `applicationUrl`. `newPlexLogin` was already true. *(Corrected 2026-12-20: earlier config used 288 = `REQUEST` + `AUTO_APPROVE_MOVIE` and non-standard `globalMovieLimit`/`globalSeriesLimit` keys, so TV requests stayed Pending and movie quotas were ignored.)*
- Removal is manual: unshare in Plex, then Delete the Overseerr user (expired sessions accepted). `overseerr-plex-users.ps1` (dry-run default, disable not delete, aborts on 0 sharers) is unused reference.

### Windows entry points (2026-12-14, `5580863`, `b89a35d`, `09151fa`)

- No POSIX shell for `make` in cmd.exe and Docker Desktop not exposed on TCP → `scripts\set-opensubtitles-secret.ps1` (hidden input, atomic rewrite) and `scripts\bazarr-apply.ps1` (PowerShell port of the container applier). `.cmd` wrappers bypass ExecutionPolicy for one invocation only. `$PSScriptRoot` is resolved at runtime because it is empty inside `param()` defaults when started with `-File`.

### Docker Desktop stability (2026-12-15)

- Docker Desktop crashed repeatedly; cause was a BOM-corrupted `settings-store.json`; cleaned and Docker updated 4.53 → 4.103. Stable since. Not a plex-server repo concern — don't store config edits in a way that reintroduces a BOM.

### Cloudflare Tunnel setup quirks (2026-12-15/16)

- Tunnel `cooper-station` is **remotely managed** (token install): dashboard Public Hostnames are authoritative; `site/tunnel/config.yml` is a reference copy only.
- `site` refuses unknown Hosts (444) and routes by Host; cloudflared sends `Host: localhost` unless the route sets **HTTP Host Header** → the three `site` routes (`cooperstation.stream`, `www.cooperstation.stream`, `admin.cooperstation.stream`) need it.
- `www` is its own route + proxied DNS record so Cloudflare's "www → apex" redirect rule never fires; the 301 lives in `site/nginx.conf`.
- The landing page is single-route: `/` 200, everything else 404 (incl. `/admin`, `/admin.html`); `admin.html` carries `no-store` + `noindex`; `www` 301 → apex; unknown host 444. `make site-check` asserts this without Cloudflare.
- Public hostnames: apex, `www`, `overseerr.` public; `admin.` + `radarr./sonarr./prowlarr./bazarr./qbittorrent./npm.` Access-gated (Google, one allowed email, 24 h).

### Plex server renamed to `Cooper Station` (2026-12-16)

- **What:** the server appeared as `Cooper` in Plex clients; renamed to **`Cooper Station`** to match the host, domain and docs.
- **How:** `PUT /:/prefs?FriendlyName=Cooper%20Station` inside the container with the server's own `PlexOnlineToken` (no token printed). Live `Preferences.xml` → `FriendlyName="Cooper Station"`, `/` API reports the new name, and plex.tv `resources` already shows `Cooper Station`.
- **Lesson:** the **first** Preferences key is `PlexOnlineToken`, not `PlexOnlinePlexOnlineToken` — a wrong key in a script fails silently with an empty token. Rename in Settings → General is the no-script path; no container restart needed.

### Live site status & admin health telemetry (2026-12-16)

- **What:** Replaced the static status pills on `site/index.html` and `site/admin.html` with interactive, live-probed telemetry (`All systems nominal` green, `Partial telemetry — degraded` amber, `Signal lost — systems offline` red) and clickable detail drawers.
- **How:** `site/log_api.py` (`ThreadingHTTPServer` on `127.0.0.1:8081`) probes core services in parallel across `proxy` (1.5 s timeout, 10 s cache, `?fresh=1` bypass). `site/nginx.conf` exposes `/api/status` on the public host (`cooperstation.stream`, `no-store`, returning only `Streaming (Plex)` + `Requests` with zero internal names/ports) and gates `/api/health` (full 10-service breakdown with latency/versions) exclusively on `admin.cooperstation.stream` (`/api/health` returns 404 on the public vhost).
- **Note:** Only active core services + `site` are probed; `tdarr` (paused) and `buildarr`/`bazarr-config` (one-shot jobs) are excluded so they never trigger false degradation.
- **Admin Live Ops & Now Watching (2026-12-16):** Added `env_file: .env.secrets` (`PLEX_LOCAL_TOKEN`) and `${MEDIA_ROOT}:/media:ro` to `site` in `docker-compose.yml` so `/api/health` (admin-only) also reports live Plex `/status/sessions`, Docker VM CPU/RAM/uptime (`/proc`), and `Gargantua`/`C:` free space (`statvfs`) without mounting `/var/run/docker.sock` or adding another container. Public `/api/status` remains strictly limited to `Streaming (Plex)` + `Requests`.

### NTFS reformat, unified `/media` mounts, seeding stop & Plex Connect (2026-12-16)

- **What happened:** On 2026-12-16 a 39.6 GB movie import (`1917`) stalled in a slow fallback copy because `D:` (`Gargantua`) was formatted **exFAT** (no hardlink support), stayed seeding indefinitely, and had no Radarr/Sonarr → Plex connection to trigger a scan.
- **Even after formatting `D:` to NTFS** (recreating `D:\media\...` and restoring `D:\backup\plex-config\2026-12-16`), testing `ln` between `/downloads` and `/movies` inside `radarr` still failed with `EXDEV` (`Cross-device link`) because `docker-compose.yml` mounted `${DOWNLOAD_ROOT}:/downloads` and `${MEDIA_ROOT}/{movies,tv}` as separate bind mounts.
- **Fixes:**
  1. Unified `qbittorrent`, `radarr`, `sonarr`, and `bazarr` onto a single `${MEDIA_ROOT}:/media` mount (`plex` keeps `/movies` and `/tv`); updated Radarr (`/media/movies`), Sonarr (`/media/tv`), `buildarr.yml`, and Overseerr root directories. Cross-folder `ln` hardlink verified (`link count 2`, identical inode).
  2. Configured qBittorrent `save_path=/media/downloads`, `temp_path=/media/downloads/incomplete`, `max_ratio_enabled=true`, `max_ratio=0`, `max_ratio_act=0` (pause on completion), with `remove_completed_downloads: true` / `remove_failed_downloads: true` in `buildarr.yml` so Arrs import and auto-remove finished torrents.
  3. Added `PlexServer` notifications (`plex:32400`, `updateLibrary=true`) to both Radarr (maps `/media/movies` → `/movies`) and Sonarr (maps `/media/tv` → `/tv`), tested live.
  4. Normalized `buildarr-entrypoint.sh` checkout to LF and added `allowedHosts=""` when `None` in the `HostConfigResource` patch so `make buildarr-apply` completes cleanly against Prowlarr v3.

## 2026-12-18 — Rename repo-bundled skills to `station-admin*`

- **What:** Renamed `.agents/skills/plex-admin`, `plex-admin-bootstrap`, and `plex-admin-site` to `station-admin`, `station-admin-bootstrap`, and `station-admin-site`, updated frontmatter `name:` fields, internal links, docs/script references, and `scripts/install-skills.{ps1,sh}` stale-link pruning, and re-linked `~/.agents/skills/*`.
- **Why:** Align skill names with `orbital-media-station` and keep them media-server-agnostic as the stack evolves beyond Plex.

## 2026-12-18 — Instance-vs-engine split (`cooper-station` + `orbital-media-station`)

- **What:**
  1. Created a separate private instance repo (`C:\plex-server\cooper-station`) holding Cooper Station's `.env.config` and custom `site/` pages (`index.html`, `admin.html`, `favicon.svg`, `robots.txt`, `assets/style.css`), keeping `.env.secrets` and runtime `config/site/station-log.json` out of both repos.
  2. Untracked `.env.config` in the stack repo (`.gitignore`d alongside `.env.secrets`, keeping `.env.config.example` tracked) and sanitized `.env.config.example` to generic placeholders.
  3. Added `${VAR}` / `${VAR:-default}` YAML scalar expansion (`expand_env_vars`) to `scripts/cloudflare-edge.py` and `scripts/maintainerr-apply.py`, parameterized `cloudflare-edge.yml`, `site/tunnel/config.yml`, and `maintainerr.yml`, and replaced Cooper Station defaults across `docker-compose.yml` and `scripts/`.
  4. Added `make instance-sync` (`scripts/sync-instance.py`) to sync `.env.config` and `site/` from the sibling instance repo into gitignored stack runtime paths (preserving Docker Desktop WSL2 bind mounts).
  5. Prepared stack repo branding for renaming to **Orbital Media Station** (`orbital-media-station`) while preserving MIT `LICENSE` (`Copyright (c) 2024 Donavon McDowell`) and attribution in `README.md`.
- **Why:** Keep the public stack repo 100% generic and safe to share without leaking instance domains, IDs, or personal UI, while keeping Endurance's live Cooper Station deployment and `make` workflows seamless.

## 2026-12-18 — Modular & optional service selection (Phase 9 / P8)

- **What:**
  1. Added explicit per-service `*_ENABLED=true|false` toggles in `.env.config` / `.env.config.example` (`PLEX_ENABLED`, `VPN_ENABLED`, `QBITTORRENT_ENABLED`, `RADARR_ENABLED`, `SONARR_ENABLED`, `PROWLARR_ENABLED`, `BAZARR_ENABLED`, `OVERSEERR_ENABLED`, `MAINTAINERR_ENABLED`, `NPM_ENABLED`, `CLOUDFLARED_ENABLED`, `SITE_ENABLED`, `TDARR_ENABLED`) plus dependency validation (`qbittorrent` → `vpn`, `bazarr` → `radarr|sonarr`, `overseerr` → `plex`, `maintainerr` → `plex + (radarr|sonarr)`, `site` → `cloudflared|npm`). Fresh clones default `plex`, `vpn`, `qbittorrent`, `radarr`, `sonarr`, `prowlarr`, `bazarr`, `overseerr` to `true` and `maintainerr`, `npm`, `cloudflared`, `site`, `tdarr` to `false` (LAN-only out of the box), while Cooper Station keeps its full service set active.
  2. Added per-service `profiles:` to `docker-compose.yml` (retaining `advanced` on `cloudflared`, `site`, `tdarr`, `buildarr`, `bazarr-config`), dropped `cloudflared.depends_on: [overseerr]`, added safe `:-` Compose interpolation defaults, and routed `Makefile` lifecycle targets through `scripts/bootstrap.py compose`.
  3. Gated `scripts/env-check.sh`, `scripts/bootstrap.py` (`init-secrets`, `prereqs`, `ensure_api_keys_seeded`, `up`, `wait-healthy`, `apply`, `drift`, `secrets-parity`, `export`), `scripts/tunnel-up.sh`, and `scripts/fresh-shell-check.sh` on the enabled service set, including first-class LAN-only support when `CLOUDFLARED_ENABLED=false`.
  4. Made cross-service appliers & edge/site tools modular: structural YAML pruning + gated `PlexServer` sync in `buildarr-entrypoint.sh`, partial-Arr support in `scripts/bazarr-apply.py`/`.ps1` and `scripts/overseerr-apply.py`, conditional Arr/Overseerr/rule-group filtering in `scripts/maintainerr-apply.py`, `requires: <service>` route filtering across all routes in `cloudflare-edge.yml` / `scripts/cloudflare-edge.py`, and env-filtered probes in `site/log_api.py`.
  5. Updated `.agents/skills/plex-admin-bootstrap/SKILL.md` (Step 0 service-selection triage), `plex-admin`, `plex-admin-site`, `docs/`, and added `scripts/test_phase9_modular.py`.
- **Why:** Let fresh hosts deploy any valid subset of services (including LAN-only without Cloudflare or single-Arr setups) without forcing unwanted containers, configs, or secrets, while keeping Cooper Station 100% unchanged.

## 2026-12-18 — Decouple `site/` UI & add `plex-admin-site` skill (Phase 8 / P7)

- **What:**
  1. Separated the reusable `site/` engine (`site/Dockerfile`, `site/init.sh`, `site/nginx.conf`, `site/nginx.conf.template`, `site/log_api.py`) from personal Cooper Station UI files (`index.html`, `admin.html`, `favicon.svg`, `robots.txt`, `assets/style.css`), moving the live Cooper Station pages into gitignored `${CONFIG_ROOT}/site/pages/` (mounted read-only at `/custom` and copied into container-local `/srv/{public,admin}` on start).
  2. Parameterized `site/nginx.conf.template` via `PUBLIC_SITE_HOST`, `PUBLIC_ADMIN_HOST`, and `PUBLIC_WWW_HOST` (`docker-compose.yml`, `site/init.sh`, `scripts/site-check.sh`), parameterized `site` healthcheck and `log_api.py` display name, and added a TCP readiness wait on `127.0.0.1:8081` in `site/init.sh`.
  3. Made `site` optional for fresh clones via `SITE_ENABLED` (`false` in `.env.config.example`, `true` in `.env.config`): dropped `site` from `cloudflared.depends_on`, gated `site` startup in `scripts/bootstrap.py` (`step_tunnel_up`), and gated `requires: site` routes in `cloudflare-edge.yml` / `scripts/cloudflare-edge.py`.
  4. Added repo-bundled skill [`.agents/skills/plex-admin-site/SKILL.md`](../.agents/skills/plex-admin-site/SKILL.md) + [`references/site-contract.md`](../.agents/skills/plex-admin-site/references/site-contract.md) documenting the `/api/status`, `/api/health`, `/api/station-log`, vhost, and security contracts (with zero bundled HTML/CSS templates) plus greenfield and migration workflows.
- **Why:** Keep the stack repo generic and clean on fresh clones without breaking live Cooper Station operations, avoid Windows NTFS bind-mount serving issues by copying `/custom` → `/srv/*` in `init.sh`, and avoid accidental Cloudflare route deletion by gating `site` edge routes explicitly on `SITE_ENABLED`.

## 2026-12-18 — Repo-bundled agent skills & `plex-admin-bootstrap` (Phase 6)

- **What:**
  1. Moved `plex-admin` from `.opencode/skills/plex-admin/` to the cross-framework repo path [`.agents/skills/plex-admin/SKILL.md`](../.agents/skills/plex-admin/SKILL.md), removed `.opencode/skills/` and the 3 duplicated `agent-skill-manager` scripts inside `plex-admin/scripts/`, converted `docs/` and `plans/` links to repo-relative paths, and updated `plex-admin` to cover P1–P5.5 (`bootstrap.py`, `maintainerr.yml`, `cloudflare-edge.yml`, `make drift`).
  2. Added [`.agents/skills/plex-admin-bootstrap/SKILL.md`](../.agents/skills/plex-admin-bootstrap/SKILL.md) with Fresh Ground-Up vs. Host Migration triage, the P1–P5 `make` convergence pipeline, restored `config/` vs `.env.secrets` key-mismatch and old-host cutover guards, and `site/` handoff coordination for P7.
  3. Added `scripts/install-skills.{ps1,cmd,sh}` and `make skills-install` (`Makefile` dispatches directly to PowerShell on `Windows_NT` and `sh` on Linux/macOS) to link `.agents/skills/*` into `~/.agents/skills/` via directory junctions / symlinks with `-DryRun`, `-Force`, `-Verify`, and `-Uninstall`.
- **Why:** Eliminate copy drift between the repo and `~/.agents/skills/plex-admin/`, support Antigravity + OpenCode + Codex + Copilot CLI natively at `.agents/skills/`, keep skills accessible from outside-repo T3 Code scratch sessions via `~/.agents/skills/` junctions, and provide repeatable agent-guided setup/migration for fresh hosts.

## 2026-12-17 — Post-bootstrap drift detection & export (Phase 5.5)

- **What:**
  1. Added `make drift` (`python scripts/bootstrap.py drift`, plus `scripts/drift.cmd` / `scripts/drift.ps1`) with standardized exit codes (`0` = in sync, `2` = drift detected, `1` = error), `--only`/`--skip` step filtering, `--strict`, and `--json` summary across `env-check`, `tunnel-check` (clean-env compose check + live `cloudflared`), `secrets-parity` (XML/YAML `<ApiKey>`/`apikey`, live Arr/Bazarr API keys, Servarr `/login` forms auth, qBittorrent login, Overseerr `main.apiKey`, Plex tokens), `buildarr`, `bazarr`, `qbittorrent`, `overseerr`, `plex`, `maintainerr`, and `edge`.
  2. Closed remaining read-only check gaps: added `--dry-run --check` (with root `base_url` normalization) to `scripts/bazarr-apply.py`, added `check_qbit_drift` (`tun0` bind, download/temp paths, ratio `0`, port `8694`, `movies`/`tv` categories), added `BUILDARR_DRY_RUN=1` HTTP mutation interception + masked-secret `GET`-diff filtering in `buildarr-entrypoint.sh`, and added unmanaged UI-added resource audits (`delete_unmanaged: false` items across Prowlarr/Radarr/Sonarr excluding factory-default profiles, qBittorrent categories, Plex libraries, Maintainerr rules, and Cloudflare DNS/Access).
  3. Added reverse-sync `make export` (`python scripts/bootstrap.py export <target>` / `drift --export`) wrapping `buildarr <app> dump-config` (scrubbing secrets back to `${VAR}`), Maintainerr `/api/rules/yaml/encode`, and `cloudflare-edge.py --export`, plus unit tests (`scripts/test_p55_drift.py`) and an opt-in scheduled drift-check recipe in `docs/Health-Watch-List.md`.
- **Why:** Unify post-bootstrap configuration and secret parity verification under one non-destructive CLI command without breaking UI experimentation (`delete_unmanaged: false` resources warn with `0` by default and fail with `2` only under `--strict`), keep `site/admin.html` CLI-coupled unless an automated schedule is opted into (avoiding stale-status UI lies), and provide secret-safe YAML exports for the three manifest-backed layers (`buildarr.yml`, `maintainerr.yml`, `cloudflare-edge.yml`).

## 2026-12-17 — Cloudflare Tunnel, DNS & Access IaC (Phase 6 / P5)

- **What:**
  1. Added canonical edge manifest [`cloudflare-edge.yml`](../cloudflare-edge.yml) (11 Tunnel routes with `httpHostHeader` on `cooperstation.stream`/`www.`/`admin.`, 11 proxied DNS CNAMEs, 8 Access apps + Google IdP + shared Allow policy, catch-all `http_status:404`, and `npm.` kept in sync with P0) and brought [`site/tunnel/config.yml`](../site/tunnel/config.yml) into 1:1 parity.
  2. Added stdlib Python reconciler `scripts/cloudflare-edge.py` (`--plan`, `--check`, `--apply`, `--verify`, `--discover-ids --write-config`), hidden-input secret helper `scripts/set-cloudflare-api-token.ps1`/`.cmd`, `Makefile` targets (`edge-plan`, `edge-check`, `edge-apply`, `edge-verify`), `scripts/bootstrap.py` `step_edge_apply`, `.env.config`/`.env.config.example`/`.env.secrets.example`/`.env-check.sh` validation, and unit tests in `scripts/test_phase6.py`.
  3. Discovered live Account/Zone/Tunnel/Access IDs into `.env.config`, consolidated the 8 Access apps onto the single shared reusable policy `Cooper Station admins (Google)`, verified zero post-apply drift (`make edge-check`), and verified the full public HTTP baseline (`make edge-verify`).
- **Why:** Eliminate dashboard-only drift across Tunnel ingress, DNS CNAMEs, and Access apps without introducing a Terraform/OpenTofu binary or `.tfstate` ceremony for already-live resources. Keeping `cooper-station` remotely managed via API preserves `make tunnel-up`, `TUNNEL_TOKEN`, and `verify-tunnel-env.sh` unchanged while making the entire edge declarative and idempotent.

## 2026-12-17 — Maintainerr config-as-code & pilot retention rules (Phase 5)

- **What:**
  1. Added declarative [`maintainerr.yml`](../maintainerr.yml) (keyless) and cross-platform stdlib `scripts/maintainerr-apply.py` (`--dry-run` / `--check` / `--apply`, default apply), wired into `scripts/bootstrap.py` (`step_maintainerr_apply` after `plex-apply`) and `Makefile` (`maintainerr-apply`, `maintainerr-check`), with unit tests in `scripts/test_phase5.py`.
  2. Configured Maintainerr live via API: `applicationUrl: https://maintainerr.cooperstation.stream`, `telemetryEnabled: false`, Plex (`plex:32400` using `PLEX_ADMIN_TOKEN`), Radarr (`http://radarr:7878`, `exclusionTag: maintainerr-keep`), Sonarr (`http://sonarr:8989`, `exclusionTag: maintainerr-keep`), Overseerr (`http://overseerr:5055`), and two retention rule groups decoded natively via `POST /api/rules/yaml/decode` (`Leaving Soon - Unwatched Movies` > 180d with `UNMONITOR_DELETE_ALL`, `Leaving Soon - Unwatched TV Seasons` > 90d with `UNMONITOR_DELETE_EXISTING`, 14d collection grace period + 14d `/media/.trash`, `forceSeerr: true`, `listExclusions: false`, both excluding Plex watchlisted items).
- **Why:** Replace the last manual UI setup step with repeatable config-as-code using Maintainerr's native rule YAML schema, promote from initial `DO_NOTHING` verification to active Arr-backed cleanup (`UNMONITOR_DELETE_ALL` / `UNMONITOR_DELETE_EXISTING`) backed by 14d Plex grace + 14d `/media/.trash`, and use `PLEX_ADMIN_TOKEN` so Maintainerr's `plex.tv` auth check and `Plex.watchlist_isWatchlisted` work.

## 2026-12-17 — Overseerr & Plex declarative appliers (Phase 4)

- **What:**
  1. Added cross-platform stdlib `scripts/overseerr-apply.py` (default `apply`, `--dry-run`, `--check`) reconciling all Overseerr settings (`main` policy + auth/locale/region defaults, `plex:32400` link + `Movies`/`TV` library sync/enable, `radarr:7878` + `sonarr:8989` links with `isDefault: true` and `/test`-resolved `HD-1080p` profile IDs, and `public.initialized`) without touching existing users. Converted `scripts/overseerr-user-policy.ps1` into a thin PowerShell wrapper with `-WhatIf` support.
  2. Added cross-platform stdlib `scripts/plex-apply.py` (default `apply`, `--dry-run`, `--check`, `--no-seed-libraries`) enforcing core Plex preferences (`FriendlyName` from `PLEX_FRIENDLY_NAME`, `customConnections` from `PLEX_LAN_URL`, `PublishServerOnPlexOnlineKey=1`, `ManualPortMappingMode=1`, `ManualPortMappingPort=32400`, `DlnaEnabled=0`, `AcceptedEULA=1`, `ScheduledLibraryUpdatesEnabled=1`, `ScheduledLibraryUpdateInterval` from `PLEX_SCAN_INTERVAL=3600`, `autoEmptyTrash=1`, `FSEventLibraryUpdatesEnabled=0`, `FSEventLibraryPartialScanEnabled=0`) via `PUT /:/prefs` and seeding missing `Movies` (`/movies`) and `TV` (`/tv`) sections via `POST /library/sections`. Inherent state (`PlexOnlineToken`, `MachineIdentifier`, friend shares, watch history, DB/metadata) remains in `config/plex/` backups.
  3. Wired `step_plex_apply` into `scripts/bootstrap.py` (`make apply` / `make plan`), added unit tests in `scripts/test_phase4.py`, and applied live — refreshing Overseerr's stale `plex.name` from `"Cooper"` to `"Cooper Station"`, setting `radarr.isDefault` / `sonarr.isDefault` to `true`, and enabling Plex hourly scheduled library scans (`3600`s) with `autoEmptyTrash=1` (avoiding unreliable WSL2 NTFS `inotify` watchers).
- **Why:** Close the remaining Overseerr wizard/Arr-link gap and separate API-reproducible Plex preferences/libraries from inherent server identity/DB backups. Confirmed live that `.LocalAdminToken` / `PLEX_LOCAL_TOKEN` return HTTP 401 on `/:/prefs` and `/library/sections` on a claimed server, so `plex-apply.py` resolves `PLEX_ADMIN_TOKEN` → `Preferences.xml` `PlexOnlineToken` → `PLEX_LOCAL_TOKEN`.

## 2026-12-17 — Arrs naming/Plex Connect sync, Bazarr applier unification & qBittorrent declarative init (Phase 3)

- **What:**
  1. Baked pinned Buildarr image (`buildarr/Dockerfile` + `buildarr/requirements.txt`: `buildarr==0.7.1`, `buildarr-prowlarr==0.5.3`, `buildarr-radarr==0.2.6`, `buildarr-sonarr==0.6.4`, `pydantic==1.10.27`, `aenum==3.1.15`), added explicit Radarr/Sonarr naming config to `buildarr.yml` (keeping `rename_movies`/`rename_episodes: false` with `colon_replacement: space_dash_space` and `multiepisode_style: prefixed_range`), and added an idempotent post-apply `PlexServer` notification sync in `buildarr-entrypoint.sh` using `PLEX_LOCAL_TOKEN`.
  2. Created unified stdlib `scripts/bazarr-apply.py` (invoked by `make apply`, `bazarr-config.sh` in `bazarr-config`, and `scripts/bazarr-apply.ps1`), fixed the `embedsubtitles` → `embeddedsubtitles` provider typo, and verified in Bazarr v1.6.3 source that OpenSubtitles.com's consumer `api_key` is embedded in Bazarr (`config.yaml` has no `api_key` key).
  3. Added `env_file: .env.secrets` to `qbittorrent` and `scripts/qbittorrent-init/91-configure-qbt.sh` to idempotently enforce `qBittorrent.conf` defaults, `categories.json` (`movies`, `tv`), and `WebUI\Username` / `Password_PBKDF2` (verified via `pbkdf2_hmac('sha512')` before rewriting to avoid salt churn).
- **Why:** Close remaining UI/manual config gaps for clean portable re-deploys: `buildarr-radarr` has no Plex notification model and `buildarr-sonarr` omits `mapFrom`/`mapTo`; `bazarr-config` (`python:3.11-alpine`) lacked `curl` and Bazarr's `init.py` stripped the misspelled `embedsubtitles` on every boot; qBittorrent needed declarative download/seeding/WebUI settings on fresh start.

## 2026-12-17 — Bootstrap & single apply entrypoint (`scripts/bootstrap.py`)

- **What:** Added cross-platform stdlib orchestrator `scripts/bootstrap.py` with `Makefile` targets (`doctor`, `init-secrets`, `bootstrap`, `apply`, `plan`), Windows wrappers (`scripts/bootstrap.cmd`, `scripts/apply.cmd`, `scripts/apply.ps1`), unit tests (`scripts/test_bootstrap.py`), and placeholder detection in `scripts/env-check.sh`.
- **Why:** Eliminate manual fresh-host setup steps (creating `proxy`, `${CONFIG_ROOT}/*`, `transcode`, `${MEDIA_ROOT}/*`, and resolving first-boot API key generation vs `.env.secrets`) and provide one idempotent cross-platform `make apply` entrypoint with `--dry-run`/`--plan`, Bazarr post-apply restart, and automatic `site` + `cloudflared` convergence (`--no-tunnel` opt-out).
- **Choice made:** Explicit `make init-secrets` + strict `make check` + seed-first (`config.xml` / `config.yaml`) before `up -d`, failing loud if an existing config key drifts from `.env.secrets`.

## 2026-12-17 — Env cleanup, protocol-aware validation & Compose logging hardening

- **What:**
  1. Removed 5 unused placeholder keys (`VPN_ENABLED`, `VPN_DNS`, `VPN_PORT`, `VPN_KILL_SWITCH`, `OPENVPN_FLAGS`) from `.env.config`, `.env.config.example`, and `scripts/env-check.sh`.
  2. Made `scripts/env-check.sh` protocol-aware (`WIREGUARD_*` required when `VPN_PROTOCOL=wireguard`, `OPENVPN_*` when `openvpn`, plus `RADARR_AUTH_*`/`SONARR_AUTH_*`) and stripped `\r` before matching so empty CRLF lines fail validation.
  3. Synced `.env.config.example` (`D:/media`, `D:/media/downloads`, Cloudflare Access comment instead of Tailscale) and `.env.secrets.example` (`PLEX_LOCAL_TOKEN`).
  4. Parameterized `VPN_SERVER_CITIES`, `PLEX_FRIENDLY_NAME`, `PLEX_LAN_URL`, `BAZARR_SUBTITLE_PROFILE`, and `BAZARR_SUBTITLE_LANGS` in `.env.config`/`.env.config.example`; wired `SERVER_CITIES=${VPN_SERVER_CITIES}` on `vpn`, passed `BAZARR_SUBTITLE_*` into `bazarr-config`, and updated `scripts/bazarr-apply.ps1` to default `-Profile`/`-Langs` from `.env.config`.
  5. Added `x-logging` (`driver: json-file`, `max-size: "10m"`, `max-file: "3"`) across all 15 services in `docker-compose.yml` (resolving the container log-growth watch item) and reconciled docs from `9 core` to `10 core` (`maintainerr` + `npm` kept in core).

## 2026-12-16 docs pass

- Audited every file in `docs/` against the live stack and `docker-compose.yml`; rewrote stale/contradictory material (VPN WireGuard, NZBGet, Tailscale, NPM as public entry, fake profiles, wrong mounts/ports/images, `MOVIES_PATH`/`TV_PATH`, duplicated specs) and added the missing operations pages (watch-list, troubleshooting/quirks, user management, command reference, decision log).
- Found and documented the Bazarr `enabled_providers` gap (unresolved in config — out of scope for a docs commit).
- No service configuration was changed by this pass.
