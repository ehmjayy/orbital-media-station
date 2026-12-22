# Configuration Management

Three layers of configuration live side by side. Know which layer a setting belongs to before changing it.

| Layer | Where | Committed? | Changed by |
|---|---|---|---|
| Non-secret settings | `.env.config` (+ `.env.config.example`) | no (gitignored; `.env.config.example` is tracked) | copy from `.env.config.example` or sync from an instance repo via `make instance-sync`, then re-create the affected container |
| Secrets | `.env.secrets` (+ `.env.secrets.example`) | no (gitignored) | helper scripts only — hidden input, never echo, never paste into a command line or chat |
| Runtime state and per-app settings | `config/<service>/` | no (gitignored) | the apps themselves; to make a change permanent use the source of truth in the table below |

`.env` in the repo root is an informational stub: Compose does **not** read it. Never rely on it; every compose command passes `--env-file .env.config` (and the tunnel helper adds `--env-file .env.secrets`).

## `.env.config` — gitignored, keyless (`.env.config.example` is tracked)

Validated by `make check` (`scripts/env-check.sh`) and `scripts/bootstrap.py`: every service toggle (`*_ENABLED`) must be `true` or `false`, dependency rules must hold, and required config/secret keys are gated strictly on the enabled service set (`WIREGUARD_*` when `VPN_PROTOCOL=wireguard` and `VPN_ENABLED=true`, `OPENVPN_*` when `openvpn`, `CLOUDFLARE_*` only when `CLOUDFLARED_ENABLED=true`, etc.). `CLOUDFLARE_TUNNEL_TOKEN` must **not** have a value here.

### Service selection toggles (`*_ENABLED`)

| Toggle | `.env.config.example` default | Cooper Station | Requires |
|---|---|---|---|
| `PLEX_ENABLED` | `true` | `true` | — |
| `VPN_ENABLED` | `true` | `true` | — |
| `QBITTORRENT_ENABLED` | `true` | `true` | `VPN_ENABLED=true` |
| `RADARR_ENABLED` | `true` | `true` | — |
| `SONARR_ENABLED` | `true` | `true` | — |
| `PROWLARR_ENABLED` | `true` | `true` | — |
| `BAZARR_ENABLED` | `true` | `true` | `RADARR_ENABLED=true` or `SONARR_ENABLED=true` |
| `OVERSEERR_ENABLED` | `true` | `true` | `PLEX_ENABLED=true` |
| `MAINTAINERR_ENABLED` | `false` | `true` | `PLEX_ENABLED=true` and (`RADARR_ENABLED=true` or `SONARR_ENABLED=true`) |
| `NPM_ENABLED` | `false` | `true` | — |
| `CLOUDFLARED_ENABLED` | `false` *(LAN-only)* | `true` | — |
| `SITE_ENABLED` | `false` | `true` | `CLOUDFLARED_ENABLED=true` or `NPM_ENABLED=true` |
| `TDARR_ENABLED` | `false` | `false` | — |

Setting `CLOUDFLARED_ENABLED=false` enables **LAN-only mode**: `make check`, `make bootstrap`, `make apply`, and `make drift` do not require `DOMAIN`, `PUBLIC_*_HOST`, `CLOUDFLARE_*` IDs, or `CLOUDFLARE_TUNNEL_TOKEN`, and cleanly skip `cloudflared` / `edge-*` / `tunnel-*` checks.

| Key | Current value / control | Used by | How to change |
|---|---|---|---|
| `PUID`, `PGID` | `1000`, `1000` | every LinuxServer.io container, `vpn` | edit → recreate affected containers. File ownership mismatches on `config/`, `D:/media/` follow the next owner change |
| `TZ` | `America/Denver` | all containers | edit → recreate; container logs/schedules follow |
| `MEDIA_ROOT` | `D:/media` | `plex`, `radarr`, `sonarr`, `qbittorrent`, `bazarr`, `tdarr`, `site` (`:ro`) | edit → recreate those services. Moving the media itself = [Storage § Moving the data drive](Storage.md#moving-the-data-drive-cutover-done-2026-12-16-repeat-for-a-bigger-disk-or-nas) |
| `DOWNLOAD_ROOT` | `D:/media/downloads` | kept for `make check` (`qbittorrent`/`radarr`/`sonarr` mount `${MEDIA_ROOT}:/media` and use `/media/downloads` so hardlinks share one mountpoint) | keep under `MEDIA_ROOT` |
| `CONFIG_ROOT` | `C:/plex-server/orbital-media-station/config` | every service (mounts), named volume `transcode` (`${CONFIG_ROOT}/../transcode`) | edit → recreate all; also move the data |
| `VPN_PROVIDER` | `ivpn` → `VPN_SERVICE_PROVIDER` | `vpn` | edit → `docker compose --env-file .env.config --env-file .env.secrets up -d --force-recreate vpn`, wait healthy, then recreate `qbittorrent` (shares `vpn`'s namespace) |
| `VPN_PROTOCOL` | `wireguard` → `VPN_TYPE` | `vpn`, `make check` | `wireguard` for IVPN (`WIREGUARD_*` in `.env.secrets`); `openvpn` requires `OPENVPN_USER`/`OPENVPN_PASSWORD` — see [§ VPN](#vpn-gluetun) |
| `VPN_SERVER_CITIES` | `Zurich` → `SERVER_CITIES` | `vpn` | edit → recreate `vpn` + `qbittorrent` |
| `PLEX_EXTERNAL` | `false` (default) / `true` (Endurance) | `scripts/bootstrap.py`, `scripts/env-check.sh` | `true` skips starting the Docker `plex` container and requiring `PLEX_CLAIM`, while keeping `PLEX_ENABLED=true` so Overseerr, Maintainerr, Buildarr, `site`, `plex-apply.py`, and `drift` continue to target Plex |
| `PLEX_HOST` | `plex` (default) / `host.docker.internal` (Endurance) | `docker-compose.yml` (`site`, `buildarr`), `site/log_api.py`, `buildarr-entrypoint.sh`, `maintainerr.yml`, `scripts/overseerr-apply.py` | hostname Docker containers use to reach Plex on TCP `32400` |
| `PLEX_MOVIES_PATH`, `PLEX_TV_PATH` | `/movies`, `/tv` (default) / `D:\media\movies`, `D:\media\tv` (Endurance) | `docker-compose.yml` (`buildarr`), `buildarr-entrypoint.sh`, `scripts/plex-apply.py` | Plex-side library paths for seeding and Radarr/Sonarr Plex Connect `mapTo` |
| `PLEX_FS_EVENTS` | `false` (default) / `true` (Endurance) | `scripts/plex-apply.py` | enables `FSEventLibraryUpdatesEnabled` and `FSEventLibraryPartialScanEnabled` (recommended on native Windows NTFS; keep `false` on Docker/WSL2 bind mounts) |
| `PLEX_FRIENDLY_NAME` | `Cooper Station` | `scripts/plex-apply.py`, `scripts/overseerr-apply.py` | edit → `make apply` (or `python scripts/plex-apply.py`) |
| `PLEX_LAN_URL` | `http://192.168.1.124:32400` | `scripts/plex-apply.py` (`customConnections`) | edit → `make apply` (or `python scripts/plex-apply.py`) |
| `PLEX_SCAN_INTERVAL` | `3600` (hourly; allowed: `900`, `1800`, `3600`, `7200`, `21600`, `43200`, `86400`) | `scripts/plex-apply.py` (`ScheduledLibraryUpdateInterval`) | edit → `make apply` (or `python scripts/plex-apply.py`) |
| `BAZARR_SUBTITLE_PROFILE` | `English` | `bazarr-config`, `scripts/bazarr-apply.ps1` | edit → re-run `.\scripts\bazarr-apply.cmd` / `make bazarr-apply` (new profile name if creating) |
| `BAZARR_SUBTITLE_LANGS` | `en` | `bazarr-config`, `scripts/bazarr-apply.ps1` | comma-separated ISO 639-1 codes |
| `DOMAIN` | `cooperstation.stream` | `PUBLIC_*_HOST` reference + edge/UI links | change only with a domain move: DNS zone, `cloudflare-edge.yml`, `.env.config` `PUBLIC_*_HOST`, `.env.secrets` tunnel token, Overseerr `applicationUrl` |
| `ACME_EMAIL` | Let's Encrypt contact | NPM certificates (if NPM is used for LAN TLS) | edit |
| `SITE_ENABLED` | `true` (`.env.config`) / `false` (`.env.config.example`) | `scripts/bootstrap.py` (`step_tunnel_up`), `scripts/cloudflare-edge.py`, `scripts/site-check.sh` | `false` skips `site` and `http://site:8080` edge routes on fresh clones; set `true` once custom pages exist in `${CONFIG_ROOT}/site/pages/` |
| `PUBLIC_SITE_HOST`, `PUBLIC_ADMIN_HOST`, `PUBLIC_OVERSEERR_HOST` | `cooperstation.stream`, `admin.cooperstation.stream`, `overseerr.cooperstation.stream` | `site` (`nginx.conf.template`, `healthcheck`), `scripts/site-check.sh`, `scripts/overseerr-apply.py` | keep in sync with `cloudflare-edge.yml` and custom UI links |
| `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_ZONE_ID`, `CLOUDFLARE_TUNNEL_ID`, `CLOUDFLARE_ACCESS_TEAM_DOMAIN` | Cloudflare account/zone/tunnel UUIDs + Zero Trust team domain (`summer-wood-3429.cloudflareaccess.com`) | `scripts/cloudflare-edge.py`, `make check` | populate automatically via `python scripts/cloudflare-edge.py --discover-ids --write-config` or edit directly |

Rules: no secrets, no token, no password. After any change run `make check` and `make tunnel-check`; then recreate the services that read the value (see [Command Reference](Command-Reference.md#restart--recreate-one-service)).

## `.env.secrets` — gitignored, never printed

The tracked `.env.secrets.example` lists every key with placeholder values. `make check` requires the first block to be present and non-empty; the optional block is presence-checked by the helper scripts.

| Key | Controls | Set it with | Where it is consumed |
|---|---|---|---|
| `WIREGUARD_PRIVATE_KEY`, `WIREGUARD_ADDRESSES`, `WIREGUARD_PRESHARED_KEY` | IVPN WireGuard credentials (one downloaded `.conf`: `PrivateKey`, the IPv4 `/32` `Address`, `PresharedKey`) | edit by hand or a private secret input — never in shell history or chat | `vpn` (`env_file: .env.secrets`) |
| `OPENVPN_USER`, `OPENVPN_PASSWORD` | legacy NordVPN *service* credentials (fallback only; unused on IVPN) | edit by hand | `vpn` (`env_file: .env.secrets`); harmless leftovers |
| `PLEX_CLAIM` | Plex claim code for first-time claiming (~4 min validity); **already claimed**, keep for a re-claim | `https://www.plex.tv/claim` right before a recreate | `plex` environment (`${PLEX_CLAIM}`) — only used on an unclaimed server |
| `PLEX_LOCAL_TOKEN` | Plex server-local admin token (`.LocalAdminToken`) | `scripts\set-plex-local-token.ps1` | fallback only in `site` (`log_api.py`), `buildarr-entrypoint.sh`, and `scripts/plex-apply.py` *(note: claimed Plex servers return 401 on `/:/prefs` and Radarr/Sonarr Plex Connect validation; `PLEX_ADMIN_TOKEN` takes precedence)* |
| `PROWLARR_API_KEY` | Prowlarr API key | copy from Prowlarr → Settings → General; keep in sync with `config/prowlarr/config.xml` | `buildarr` |
| `PROWLARR_AUTH_USERNAME`, `PROWLARR_AUTH_PASSWORD` | Prowlarr forms-login | choose → `make buildarr-apply` | `buildarr` (creates/updates the login) |
| `RADARR_API_KEY`, `SONARR_API_KEY` | Radarr/Sonarr API keys | copy from each Arr's Settings → General | `buildarr`, `bazarr-config` / `bazarr-apply.ps1` |
| `RADARR_AUTH_USERNAME`, `RADARR_AUTH_PASSWORD` | Radarr forms-login | choose → `make buildarr-apply` | `buildarr` (creates/updates the login) |
| `SONARR_AUTH_USERNAME`, `SONARR_AUTH_PASSWORD` | Sonarr forms-login | choose → `make buildarr-apply` | `buildarr` (creates/updates the login) |
| `BAZARR_API_KEY` | Bazarr API key | copy from Bazarr → Settings → General | `bazarr-config` / `bazarr-apply.ps1` |
| `BAZARR_AUTH_USERNAME`, `BAZARR_AUTH_PASSWORD` *(optional)* | Bazarr UI forms-login | choose → `.\scripts\bazarr-apply.cmd` / `make bazarr-apply` | `bazarr-config` / `bazarr-apply.ps1` (enables `form` auth when both are set) |
| `QBITTORRENT_USERNAME`, `QBITTORRENT_PASSWORD` | qBittorrent WebUI login for the API | choose or generate via `make init-secrets`, then recreate `qbittorrent` (`91-configure-qbt.sh` syncs `Username` + `Password_PBKDF2`) and run `make buildarr-apply` | `qbittorrent` init hook (`env_file: .env.secrets`), `buildarr` (download client for both Arrs) |
| `OPENSUBTITLES_USERNAME`, `OPENSUBTITLES_PASSWORD` *(optional)* | OpenSubtitles.com account | `scripts\set-opensubtitles-secret.cmd` (hidden prompt, atomic rewrite, part of `.env.secrets`) | `bazarr-config` / `bazarr-apply.ps1` → Bazarr provider `opensubtitlescom` |
| `CLOUDFLARE_TUNNEL_TOKEN` *(required for the public edge)* | Cloudflare Tunnel `cooper-station`, remotely managed | `scripts\set-cloudflare-tunnel-token.ps1` (hidden prompt; refuses any file but `.env.secrets`); clipboard variant `python scripts/set-cloudflare-tunnel-token.py --target secret` | Compose interpolation of `TUNNEL_TOKEN` in `cloudflared` — only when started via `make tunnel-up` / both `--env-file`s |
| `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCESS_ALLOW_EMAIL` *(optional for runtime, required for `edge-*`)* | Scoped Cloudflare API v4 token (`Tunnel:Edit`, `Access Apps:Edit`, `Access Orgs/IdPs:Read`, `Zone DNS:Edit`) + allowed Google email | `scripts\set-cloudflare-api-token.cmd` (hidden prompt; refuses `.env.config`) | `scripts/cloudflare-edge.py` (`make edge-plan` / `edge-check` / `edge-apply`) and `make apply` when set |
| `PLEX_ADMIN_TOKEN` *(used by Plex, Maintainerr & telemetry)* | Plex server owner's account token (`== PlexOnlineToken` in `Preferences.xml`) | `scripts\set-plex-admin-token.ps1` | `scripts/plex-apply.py` (primary), `scripts/maintainerr-apply.py` (Plex + `plex.tv` auth/watchlists), `scripts/overseerr-apply.py` (fresh Plex login fallback), `site` (`log_api.py`), and `scripts/overseerr-plex-users.ps1` |

**Handling rules**

- Never `Get-Content .env.secrets` in a session that logs output. To check presence, search for key names only:
  ```powershell
  Select-String -Path .env.secrets -Pattern '^\s*[A-Z_]+=' | ForEach-Object { ($_.Line -split '=')[0] }
  ```
- Never paste a token into a command line (PowerShell history) or a chat. Use the hidden-input scripts. If a secret lands in `PSReadLine` history (`(Get-PSReadLineOption).HistorySavePath`), clear it there.
- Never put any secret in `.env.config` (tracked). `make check` fails if the tunnel token has a value there.
- Rotating the tunnel token: [Maintenance § Secret rotation](Maintenance.md#secret-rotation); why: [Decision Log](Decision-Log.md#tunnel-token-lesson-2026-12-15).

## Source of truth by service

| Service | Source of truth | Apply / edit |
|---|---|---|
| Prowlarr, Radarr, Sonarr | `buildarr.yml` | edit → `make buildarr-apply` (or `.\scripts\…` not needed — works on this host) |
| Bazarr | `scripts/bazarr-apply.py` (shared by `bazarr-config.sh` and `scripts/bazarr-apply.ps1`) | `make apply`, `make bazarr-apply`, or `.\scripts\bazarr-apply.cmd` (then restart `bazarr`) |
| Overseerr settings (`main`, `plex`, `radarr`, `sonarr`, `initialized`) | `scripts/overseerr-apply.py` (wrapped by `scripts/overseerr-user-policy.ps1`) | `make apply` / `python scripts/overseerr-apply.py [--dry-run]` (or `.\scripts\overseerr-user-policy.ps1 [-WhatIf]`) |
| Overseerr per-user overrides | Overseerr UI (`config/overseerr/db/db.sqlite3`) | UI |
| qBittorrent | `scripts/qbittorrent-init/{90-bind-tun0.sh,91-configure-qbt.sh}` + `.env.secrets` | edit hook → recreate `qbittorrent` (keeps `QBITTORRENT_USERNAME/PASSWORD` in sync automatically) |
| Plex core prefs + library seeding | `scripts/plex-apply.py` + `.env.config` (`PLEX_FRIENDLY_NAME`, `PLEX_LAN_URL`) | `make apply` / `python scripts/plex-apply.py [--dry-run]` |
| Maintainerr settings, integrations & retention rules | `maintainerr.yml` + `scripts/maintainerr-apply.py` | `make apply` / `make maintainerr-apply` (`make maintainerr-check` for dry-run) |
| Plex account claim, shares, watch history, metadata | `config/plex/` backups + `PLEX_CLAIM` in `.env.secrets` | Plex UI / config backup |
| `site/` + custom UI | engine in `site/`; custom HTML/CSS in `${CONFIG_ROOT}/site/pages/` (gitignored) | edit pages → `docker compose --env-file .env.config --profile advanced restart site` → `make site-check` (use `make site-build` only when `site/` engine changes) |
| Cloudflare Tunnel routes, DNS CNAMEs, Access apps & policy | `cloudflare-edge.yml` + `scripts/cloudflare-edge.py` | `make edge-plan` / `make edge-apply` (or `make apply` when `CLOUDFLARE_API_TOKEN` is set); `site/tunnel/config.yml` stays in sync as reference |
| Cloudflare edge cache rules (`/assets/*` TTL) | Cloudflare dashboard (optional) | dashboard (`site/init.sh` stamps `?v=<sha256>` automatically) |
| VPN provider / credentials | `.env.config` + `.env.secrets` + `docker-compose.yml` | see [§ VPN](#vpn-gluetun) |

The service UIs stay fine **to verify** what the code applied and for experiments; if you change a code-managed setting in a UI, port the change to the file or the next apply reverts it (for `enabled_integrations`/`enabled_providers` Bazarr resets to whatever the applier sends; for indexers with `delete_unmanaged: false` UI additions survive but are undocumented).

## Automation-as-code

### `buildarr.yml` (Prowlarr, Radarr, Sonarr)

- Run with `make buildarr-apply` → `docker compose --env-file .env.config --profile advanced run --rm buildarr`.
- `buildarr` runs from `cooper-station-buildarr:latest` (built from `buildarr/Dockerfile` with pinned `buildarr==0.7.1`, `buildarr-prowlarr==0.5.3`, `buildarr-radarr==0.2.6`, `buildarr-sonarr==0.6.4`, `pydantic==1.10.27`, `aenum==3.1.15`). `buildarr-entrypoint.sh` renders `${VAR}` references in `buildarr.yml` from `.env.secrets`, applies compatibility patches, runs `buildarr run`, and then idempotently syncs Radarr/Sonarr `PlexServer` notifications using `PLEX_LOCAL_TOKEN` (since `buildarr-radarr` lacks Plex notifications and `buildarr-sonarr` omits `mapFrom`/`mapTo`).
- `buildarr.watch_config: false` — it is never a daemon.
- Model: Prowlarr connectivity + forms auth + `flaresolverr` tag + proxies (`Gluetun VPN`, `FlareSolverr` when `FLARESOLVERR_ENABLED=true`) + 6 indexers (`The Pirate Bay`, `LimeTorrents`, `YTS`, `Knaben`, plus `EZTV` and `1337x` tagged `flaresolverr`, sync profile `Standard`) + 2 apps (`Radarr`, `Sonarr`, `full-sync`, `delete_unmanaged: false`); Radarr forms auth + naming config (`rename_movies: false`, `colon_replacement: space_dash_space`) + root `/media/movies` + profiles `480p`/`720p`/`1080p`/`4K` (with lower-tier fallbacks, no Remux/CAM tiers) + qBittorrent at `vpn:8080` category `movies` (`remove_completed_downloads: true`, `remove_failed_downloads: true`); Sonarr forms auth + naming config (`rename_episodes: false`, `multiepisode_style: prefixed_range`) + root `/media/tv` + profiles `480p`/`720p`/`1080p`/`4K` + qBittorrent at `vpn:8080` category `tv` (`remove_completed_downloads: true`, `remove_failed_downloads: true`).
- Known upstream incompatibilities handled by the entrypoint (do not remove the patches when touching the script): `SecretStr` serialization, `minUpgradeFormatScore >= 1`, `HostConfigResource` password confirmation/logSizeLimit/`allowedHosts` (`""` when null for Prowlarr v3) + Radarr v7 `PUT /config/host` live-merge + Sonarr `api_put /config/host` `passwordConfirmation`, Prowlarr v2's duplicate `Other` category (`0` → rewritten to `8000`), `NabCategory.OTHER = 8000`. Full list with symptoms: [Troubleshooting § Buildarr](Troubleshooting.md#buildarr).
- Test: after a change run `make buildarr-apply` again — it must be a no-op (idempotent). Run `make drift --only buildarr` (uses `BUILDARR_DRY_RUN=1` in `buildarr-entrypoint.sh` with masked-secret `GET`-diff filtering) to check for UI drift without mutating state, or `python scripts/bootstrap.py export buildarr` (`prowlarr`/`radarr`/`sonarr`) to dump live YAML with secrets scrubbed back to `${VAR}` placeholders. Errors look like `… API request failed`; read the last lines of the container output.

### `scripts/bazarr-apply.py` / `bazarr-config.sh` / `scripts/bazarr-apply.ps1` (Bazarr)

Bazarr has no Buildarr plugin and ignores environment variables, so a unified stdlib Python applier (`scripts/bazarr-apply.py`) posts to its own settings API (`POST /api/system/settings`, the same form the UI submits).

- **Host & `make apply` path:** `python scripts/bazarr-apply.py` (or `.\scripts\bazarr-apply.cmd` / `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\bazarr-apply.ps1`, which delegates to `scripts/bazarr-apply.py` when Python is available, or runs a matching pure-PowerShell fallback). Reads `BAZARR_SUBTITLE_PROFILE` / `BAZARR_SUBTITLE_LANGS` from `.env.config` and secrets from `.env.secrets`.
- **Container path (`make bazarr-apply`):** runs `bazarr-config` on the `proxy` network (`bazarr-config.sh` execs `python3 /config/bazarr-apply.py` with no `curl` dependency, receiving `BAZARR_SUBTITLE_*` and `.env.secrets`).
- What is sent: links (`radarr`/`sonarr` hosts + keys), `use_radarr`/`use_sonarr`, `use_embedded_subs=true`, default profile `English` for both, `enabled_integrations=[radarr,sonarr]`, `enabled_providers=[embeddedsubtitles(+opensubtitlescom)]`, (when non-placeholder `OPENSUBTITLES_*` credentials exist) `opensubtitlescom` username/password, and (when non-placeholder `BAZARR_AUTH_*` credentials exist) `settings-auth-type=form` + `username`/`password`. Lists are sent as **repeated fields** — never as a JSON literal. The applier reads back `enabled_providers`/`enabled_integrations` and fails if either came back nested or missing `embeddedsubtitles`.
- The language profile is created only when no profile with that name exists (Bazarr 1.5.3 re-saving bug). To change languages later: rename/delete the profile in the Bazarr UI first, or create a new profile name and pass `-Profile`/`-Langs`.
- After applying: **restart Bazarr once** (`docker compose --env-file .env.config restart bazarr`) so it reloads the changed add-on settings.

### `scripts/overseerr-apply.py` (Overseerr full settings)

Cross-platform stdlib applier (`--dry-run` / `--check` / `--apply`, default apply; `scripts/overseerr-user-policy.ps1` is a thin Windows wrapper with `-WhatIf`). Reconciles `main` (policy, quotas, `applicationUrl`, `newPlexLogin`, `localLogin`, `partialRequestsEnabled`, `region`, `originalLanguage`, `locale`), `plex` (`plex:32400` connection + `Movies`/`TV` library sync & enable), `radarr` (`radarr:7878`, `/media/movies`, `1080p` resolved dynamically via `/test`, `isDefault: true`), `sonarr` (`sonarr:8989`, `/media/tv`, `720p`, season folders on, `isDefault: true`), and `public.initialized`. Uses `POST /api/v1/settings/main` (PATCH returns 405 on 1.34/1.35) omitting read-only `apiKey`, and never modifies existing users.

### `scripts/plex-apply.py` (Plex preferences + missing library seeding)

Cross-platform stdlib applier (`--dry-run` / `--check` / `--apply`, default apply). Resolves token in order `PLEX_ADMIN_TOKEN` → `Preferences.xml` `PlexOnlineToken` → `PLEX_LOCAL_TOKEN` (never printed), enforces `FriendlyName` (`PLEX_FRIENDLY_NAME`), `customConnections` (`PLEX_LAN_URL`), `PublishServerOnPlexOnlineKey=1`, `ManualPortMappingMode=1`, `ManualPortMappingPort=32400`, `DlnaEnabled=0`, `AcceptedEULA=1`, `ScheduledLibraryUpdatesEnabled=1`, `ScheduledLibraryUpdateInterval` (`PLEX_SCAN_INTERVAL`, default `3600`), `autoEmptyTrash=1`, and `FSEventLibraryUpdatesEnabled=0` / `FSEventLibraryPartialScanEnabled=0` via `PUT /:/prefs`, and seeds missing `Movies` (`/movies`) and `TV` (`/tv`) sections via `POST /library/sections` (skip with `--no-seed-libraries`). Inherent state (`PlexOnlineToken`, `MachineIdentifier`, friend shares, watch history, DB/metadata) stays in `config/plex/` backups.

### `maintainerr.yml` + `scripts/maintainerr-apply.py` (Maintainerr)

Cross-platform stdlib applier (`--dry-run` / `--check` / `--apply`, default apply; `make maintainerr-apply` / `make maintainerr-check`). Reads `maintainerr.yml` (keyless), resolves `PLEX_ADMIN_TOKEN`, `RADARR_API_KEY`, and `SONARR_API_KEY` from `.env.secrets` plus Overseerr's `main.apiKey` from `config/overseerr/settings.json` (never printed), reconciles general/Plex settings (`POST /api/settings/plex/token` before `PATCH /api/settings`), telemetry (`POST /api/settings/telemetry`), Radarr/Sonarr/Overseerr integrations (pre-tested via `/api/settings/test/*`), and rule groups decoded natively via `POST /api/rules/yaml/decode`. Preserves unmanaged UI rules and never triggers rule execution automatically.

### `site/`, `cloudflare-edge.yml`, and the tunnel

- `site/` holds the reusable engine (`Dockerfile`, `nginx.conf`, `nginx.conf.template`, `init.sh`, `log_api.py`); operator UI pages live outside Git in `${CONFIG_ROOT}/site/pages/` (`SITE_ENABLED=true` to activate). `make site-build` rebuilds the engine image and recreates `site`; `make site-check` asserts the vhost rules on the `proxy` network using `PUBLIC_*_HOST` from `.env.config` (and skips cleanly when `SITE_ENABLED=false`).
- [`cloudflare-edge.yml`](../cloudflare-edge.yml) + `scripts/cloudflare-edge.py` reconcile Tunnel ingress rules (11 when `SITE_ENABLED=true` with `httpHostHeader` on `site` routes; 8 when `SITE_ENABLED=false` with `requires: site` routes omitted), proxied DNS CNAMEs, and Access apps + Google IdP + shared Allow policy (`Cooper Station admins (Google)`). Run `make edge-plan` (`make edge-check` for exit `2` on drift), `make edge-apply`, and `make edge-verify`. Non-destructive by default (unmanaged DNS/Access resources warn without deleting) and refuses any `plex.` route. `site/tunnel/config.yml` is kept in sync as a reference copy.

### Make targets on this host

`make` runs with `SHELL=cmd.exe` from Git for Windows; every recipe is a single plain program call and the shell logic lives in `scripts/*.sh` (pinned to LF by `.gitattributes`). Verified on this host 2026-12-16: `make check` passes; `bash` resolves to Git Bash (`/usr/bin/docker`), which is what the recipes expect. If `make` prints `bash: command not found` or a bare `bash` resolves to WSL's bash (no Docker CLI), use the direct command from the [Command Reference](Command-Reference.md) instead. Run all commands from the repo root (`C:\plex-server\orbital-media-station`).

| Target | Does |
|---|---|
| `make doctor` | read-only CLI, Docker daemon, env file, and `proxy` network check with OS-specific install hints |
| `make init-secrets` | idempotently fills missing or `your_*` placeholder internal API keys and UI passwords in `.env.secrets` (never echoes values or touches external tokens) |
| `make bootstrap` | ensures `proxy` network, `${CONFIG_ROOT}/*`, `transcode`, and `${MEDIA_ROOT}/*`, pre-seeds `config.xml` / `config.yaml` API keys on fresh hosts (fails on mismatch), starts core stack, waits healthy |
| `make apply` | single idempotent entrypoint from preflight through `up -d`, health wait, all active appliers (`buildarr`, `bazarr` + restart, `overseerr`, `plex`, `maintainerr`), `edge-apply` (when `CLOUDFLARE_API_TOKEN` + `CLOUDFLARE_ACCESS_ALLOW_EMAIL` are set), and `site` + `tunnel-up` (`--no-tunnel` to skip) |
| `make plan` | dry-run preview of `make apply` (`--dry-run`) |
| `make drift` | non-destructive drift detection (`0`=in sync, `2`=drift, `1`=error; `--strict` fails on unmanaged UI items; `--json` machine summary) |
| `make export` | exports live Buildarr (`dump-config`), Maintainerr (`/api/rules/yaml/encode`), and Cloudflare Edge (`cloudflare-edge.yml`) configs with secrets redacted/templated |
| `make maintainerr-apply` | reconciles Maintainerr settings, integrations, and rule YAML from `maintainerr.yml` |
| `make maintainerr-check` | dry-run Maintainerr drift check (`--dry-run --check`, exits `2` on drift) |
| `make edge-plan` | read-only diff of Cloudflare Tunnel ingress, DNS CNAMEs, and Access apps/policies against `cloudflare-edge.yml` |
| `make edge-check` | read-only Cloudflare Edge drift check (`--plan --check`, exits `2` on drift) |
| `make edge-apply` | reconciles Cloudflare Tunnel ingress, DNS CNAMEs, and Access apps/policies from `cloudflare-edge.yml` |
| `make edge-verify` | verifies live HTTP baseline (`apex` 200, `/admin.html` 404, `www` 301, `overseerr` 307, 8 admin hosts 302 → Access) |
| `make check` | validates `.env.config` / `.env.secrets` keys, fails on empty/missing/placeholder values, token must be in `.env.secrets` only, interpolation proves the two files supply every compose variable (prints no values) |
| `make tunnel-check` | read-only: `docker compose config` from the two env files with no warnings, plus a clean-environment (`env -i`) run proving `TUNNEL_TOKEN` interpolates (lengths only) |
| `make tunnel-up` | passes both env files, recreates `cloudflared`, then verifies container token length ≥ 100 and a fresh `Registered tunnel connection`; exits non-zero otherwise |
| `make site-build` | build `site` image + `up -d --no-deps --force-recreate site` |
| `make site-check` | starts `site`, curls it from the `proxy` network: public `/` 200, admin host `Cache-Control: no-store`, `/admin.html` 404 on the public host |
| `make skills-install` | links repo-canonical `.agents/skills/*` into `~/.agents/skills/` via Windows junctions / POSIX symlinks |
| `make buildarr-apply` | one-shot Buildarr run (`advanced`) |
| `make bazarr-apply` | one-shot Bazarr applier container (`advanced`) |
| `make up-d` / `make up` | starts enabled core runtime services (`scripts/bootstrap.py compose up [-d]`; never `site`/`cloudflared`) |
| `make down` | stops + removes containers across all profiles (no `-v`; data stays) |
| `make restart` | restarts enabled core runtime containers — **not** `site` or `cloudflared` |
| `make logs` | follows logs of enabled core runtime containers |
| `make pull` / `make build` | pulls images / builds local images for enabled core runtime services |
| `make clean` | ⚠ `down -v --remove-orphans` — **also removes the `transcode` volume**; does not touch `config/` on the host, but don't run it casually |

Stop and restart detail per service: [Command Reference](Command-Reference.md#restart--recreate-one-service).

## VPN (Gluetun)

Provider: **IVPN**, WireGuard, Zurich pool (switched 2026-12-16; before that NordVPN OpenVPN).

| Setting | Value | Changed in |
|---|---|---|
| Provider | IVPN (`VPN_SERVICE_PROVIDER=${VPN_PROVIDER}` = `ivpn`) | `.env.config` `VPN_PROVIDER` |
| Protocol | WireGuard (`VPN_TYPE=${VPN_PROTOCOL}` = `wireguard`) | `.env.config` `VPN_PROTOCOL` |
| Servers | `SERVER_CITIES=${VPN_SERVER_CITIES}` (`Zurich`) — Gluetun picks a random healthy host from the three Zurich WireGuard gateways (`ch1`/`ch2`/`ch3`, M247 + Privatelayer) per connection. Don't pin `SERVER_HOSTNAMES` long-term: the Gluetun docs warn a single-hostname pin breaks on server-list updates; the city filter already covers all three | `.env.config` `VPN_SERVER_CITIES` |
| Keepalive | `WIREGUARD_PERSISTENT_KEEPALIVE_INTERVAL=25s` | `docker-compose.yml` |
| Outbound firewall exceptions | `FIREWALL_OUTBOUND_SUBNETS=172.16.0.0/12,192.168.0.0/16` (Docker bridge + LAN; lets qBittorrent serve the WebUI to the host/Docker and Arrs reach `vpn:8080`) | `docker-compose.yml` |
| Credentials | `WIREGUARD_PRIVATE_KEY`, `WIREGUARD_ADDRESSES`, `WIREGUARD_PRESHARED_KEY` — from one `.conf` downloaded at IVPN account → WireGuard → **Configuration file generator** (tick "Enable quantum-resistant connection" for the `PresharedKey` line). Never in `.env.config` | `.env.secrets` |
| Kill switch | Gluetun built-in firewall (`OUTPUT` policy `DROP`; only loopback, established, `FIREWALL_OUTBOUND_SUBNETS`, the WireGuard endpoint UDP tuple, and `tun0` allowed) — always on | compose only |
| Port forwarding | **none** — IVPN does not offer it. qBittorrent's listen port `8694` is outgoing-only: downloads work (it connects out to peers), inbound peer connections and seeding are limited | n/a |
| Server lists | refreshed every `UPDATER_PERIOD=24h` into `/gluetun/servers.json` (`config/vpn/servers.json`) | automatic; runtime-written, not tracked (`git ls-files config` is empty) |

### qBittorrent must be bound to `tun0`

Under WireGuard Gluetun keeps `eth0`'s main default route and routes the tunnel through a policy rule (fwmark `0xca6c` → table `51820`). An **unbound** qBittorrent sends tracker announces out `eth0`, the kill switch answers `EPERM` (`Operation not permitted`) and every torrent stalls at 0 %. The fix is a session setting: `Session\Interface=tun0` and `Session\InterfaceName=tun0` in `config/qbittorrent/qBittorrent/qBittorrent.conf` (qBittorrent UI: Options → Advanced → *Network interface* = `tun0`).

It is applied automatically on every container start by the LinuxServer custom-init hook [`scripts/qbittorrent-init/90-bind-tun0.sh`](../scripts/qbittorrent-init/90-bind-tun0.sh), mounted read-only at `/custom-cont-init.d` on the `qbittorrent` service in `docker-compose.yml`. Verify: `docker logs qbittorrent | Select-String qbittorrent-init` → `Session\Interface -> tun0`; `curl` the WebUI API `/api/v2/app/preferences` → `current_network_interface == "tun0"`.

### qBittorrent queue & connection limits

Tracked by `check_qbit_drift` in `scripts/bootstrap.py` (`make drift`):

| Setting | Value | Rationale |
|---|---|---|
| `queueing_enabled` | `true` | Keep queueing active so bursts don't thrash the USB HDD |
| `max_active_downloads` | `6` | Balances queue throughput against single USB HDD random writes (`D:`) |
| `max_active_uploads` | `3` | `max_ratio=0` stops seeding on completion |
| `max_active_torrents` | `9` | Headroom for `6` downloads + `3` uploads |
| `max_active_checking_torrents` | `1` | Avoids stalling downloads or Plex reads during hash checks |
| `dont_count_slow_torrents` | `true` | Prevents stalled/slow peers (common without port forwarding) from starving the queue |
| `max_connec` / `max_connec_per_torrent` | `400` / `75` | Lighter WireGuard/NAT connection footprint |

### Switching provider (or rotating IVPN keys)

1. Edit `.env.config` (`VPN_PROVIDER`, `VPN_PROTOCOL`) and `.env.secrets` (the `WIREGUARD_*` keys for IVPN; for NordVPN use `VPN_PROVIDER=nordvpn`, `VPN_PROTOCOL=openvpn`, `OPENVPN_USER`/`OPENVPN_PASSWORD` and `SERVER_COUNTRIES`).
2. Recreate and verify:

```powershell
docker compose --env-file .env.config --env-file .env.secrets up -d --force-recreate vpn
docker inspect -f '{{.State.Health.Status}}' vpn            # healthy
docker exec vpn wget -qO- https://ipinfo.io/ip                # provider exit IP, never the home WAN IP
docker compose --env-file .env.config --env-file .env.secrets up -d --force-recreate --no-deps qbittorrent
```

The last step is mandatory: qBittorrent shares `vpn`'s namespace and a plain restart does not re-attach it. On IVPN, `SERVER_CITIES` replaces `SERVER_COUNTRIES` (must exist in Gluetun's `servers/ivpn.json`: 89 cities incl. Zurich). Kill switch proof: throwaway Gluetun with a bogus `WIREGUARD_PRIVATE_KEY` → egress fetch times out (never reaches the host IP) and the log shows `restarting VPN because it failed to pass the healthcheck`; never stop `vpn` to "test" it on the live stack.

## Docker Compose profiles (as actually defined)

Every service in `docker-compose.yml` has a profile matching its service name (`plex`, `vpn`, `qbittorrent`, `radarr`, `sonarr`, `prowlarr`, `bazarr`, `overseerr`, `maintainerr`, `npm`, `cloudflared`, `site`, `tdarr`, `buildarr`, `bazarr-config`). `cloudflared`, `site`, `tdarr`, `buildarr`, and `bazarr-config` also keep the `advanced` profile alias for compatibility with direct `--profile advanced` commands.

`make up-d` and `make apply` resolve active `--profile` flags automatically from `*_ENABLED` in `.env.config`; `make up-d` never starts `site` or `cloudflared` (managed by `make site-build` / `make tunnel-up` / `make apply`).
