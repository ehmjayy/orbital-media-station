# Troubleshooting and Known Quirks

Symptom first, then commands to confirm and fix. Run everything from `C:\plex-server\orbital-media-station`. Read-only diagnostics are in [Command Reference](Command-Reference.md#health-and-diagnostics-powershell). Never print secrets while diagnosing.

## Symptom → cause → fix

### Tunnel and public edge

| Symptom | Likely cause | Check | Fix |
|---|---|---|---|
| `cooperstation.stream`, `overseerr.` and every admin host unreachable from the internet; LAN/localhost works | Tunnel down | `docker ps -a --filter name=cloudflared`; `docker logs --tail 30 cloudflared` | `make tunnel-up` (reads the token from `.env.secrets`, fails loud) |
| `cloudflared` container `Up` but no public host answers | Container started with an **empty token** (compose interpolation got nothing — see below) | `bash scripts/verify-tunnel-env.sh` → `ERROR: TUNNEL_TOKEN in cloudflared is empty/too short` | `make tunnel-up`; never `docker compose up cloudflared` without both `--env-file`s |
| `make tunnel-up` prints `Cloudflare rejected the token` | Token refreshed in the dashboard, revoked, or from another tunnel | Compare length; Cloudflare dashboard → tunnel status | Re-store token: `.\scripts\set-cloudflare-tunnel-token.ps1` → `make tunnel-up` |
| `make tunnel-up` says `cloudflared did not register within Ns` | No outbound QUIC/HTTPS or DNS | `curl.exe -I https://api.cloudflare.com` from host; `docker logs cloudflared --tail 50` | Fix host network/DNS; retry `bash scripts/verify-tunnel-env.sh --wait 40` |
| Public site returns **502** or **444**; `make site-check` passes | Route's **HTTP Host Header** missing/wrong in Cloudflare dashboard → origin answers 444 (unknown Host) | Cloudflare Zero Trust → Tunnels → `cooper-station` → Public Hostnames | Set Host header to `cooperstation.stream` / `www.cooperstation.stream` / `admin.cooperstation.stream` |
| Admin host serves **200 without a login** | Cloudflare Access app/policy missing for that hostname | `curl.exe -I https://radarr.cooperstation.stream/` → must be 302 to `…cloudflareaccess.com/…` | Recreate the Access application + Allow policy (single email) in the dashboard |
| `www.cooperstation.stream` lands at the apex; `/anything` then 404 | **Correct** — `www` only redirects; the apex only serves `/` and `/assets/*` | `curl.exe -L -o NUL -w "%{http_code} %{url_effective}" https://www.cooperstation.stream/` → 200 at apex | nothing to do |
| Browser shows the old landing page style after a rebuild | Browser HTTP cache (origin `max-age=300`/`3600`) or a Cloudflare edge cache rule on `/assets/*` | View source shows new bytes? `curl -I` the asset | Hard reload; purge `cooperstation.stream/assets/*` in Cloudflare → Caching → Configuration |
| `admin.cooperstation.stream/admin` 404 | By design — admin vhost serves only its root and assets | — | link to the host root only |
| A new hostname on the tunnel returns 404 | Not in the tunnel's Public Hostnames (catch-all `http_status:404`), or missing DNS CNAME | dashboard → Public Hostnames | add hostname; use container name as service (`http://radarr:7878`) |
| Site up to date in the repo but not live | Image not rebuilt (`site` runs from the baked image, no host volume) | `docker image inspect cooper-station-site:latest --format '{{.Created}}'` | `make site-build` → `make site-check` |

**Tunnel token — why and how:** `TUNNEL_TOKEN=${CLOUDFLARE_TUNNEL_TOKEN:-}` in `docker-compose.yml` is a Compose **interpolation** variable. Compose resolves it from the `--env-file` list and the calling process environment — never from the container's `env_file`, and not from `.env.secrets` unless that file is passed with `--env-file`. A shell without the value starts `cloudflared` with an empty token: the container is `Up` and the tunnel is dead. `make tunnel-up` (`scripts/tunnel-up.sh`) passes `--env-file .env.config --env-file .env.secrets`, then runs `scripts/verify-tunnel-env.sh`, which inspects the container's own `TUNNEL_TOKEN` (length only) and waits for a `Registered tunnel connection` **since the container start** (stale log lines don't count, cloudflared retries bad tokens forever). `make tunnel-check` proves the interpolation read-only from a clean environment (`scripts/fresh-shell-check.sh`). The token is only ever in `.env.secrets`; `\scripts\set-cloudflare-tunnel-token.ps1` refuses `.env.config`.

### VPN, qBittorrent, downloads

| Symptom | Likely cause | Check | Fix |
|---|---|---|---|
| Radarr/Sonarr "Test" of qBittorrent fails; downloads never start; qBittorrent has no internet but its WebUI (localhost:8080) loads | VPN is down and the **kill switch is doing its job** | `docker inspect -f '{{.State.Health.Status}}' vpn`; `docker logs vpn --tail 80` (look for `Tunnel is up and running`, `public IP address is`); `docker exec vpn wget -qO- https://ipinfo.io/ip` | Fix VPN: check provider status, service credentials (`OPENVPN_USER`/`OPENVPN_PASSWORD`), `docker rules` in `docker logs vpn`. Recreate: `docker compose --env-file .env.config up -d --force-recreate vpn`, wait healthy, then `docker compose --env-file .env.config --env-file .env.secrets up -d --force-recreate --no-deps qbittorrent` |
| `docker exec vpn wget https://ipinfo.io/ip` returns the home WAN IP | VPN is NOT active / firewall bypassed | `docker logs vpn --tail 50` for `Firewall`/`VPN` lines | Treat as critical: check `docker-compose.yml` has `VPN_TYPE=openvpn` path, `FIREWALL_OUTBOUND_SUBNETS` does not include internet; recreate vpn; verify egress before allowing traffic |
| VPN flaps every few minutes | UDP/TCP 443 blocked/ISP issues, or congested server | `docker logs --since 1h vpn \| Select-String -Pattern "Reconnecting|Tunnel is up"` | check `VPN_SERVER_CITIES` in `.env.config` (or switch provider/city) |
| qBittorrent WebUI asks for a login you don't know | password changed in UI, `.env.secrets` not mirrored | — | log in with the known one; if lost, set via qBittorrent config (`WebUI\Password_PBKDF2`) or recreate config; always mirror it to `QBITTORRENT_PASSWORD` in `.env.secrets` and re-run `make buildarr-apply` |
| Torrent "stalled" at 0% for public torrents | no peers reachable on port 8694 (no port-forward; tunnel egress) or indexer returned a dead torrent | qBittorrent → trackers tab; try another release via Radarr *Manual Search* | expected for low-seed releases; pick a release with seeders |
| Import fails "not found in `/downloads`" | qBittorrent category/save path changed, or a Remote Path Mapping exists | `curl` on qBittorrent `/api/v2/torrents/categories` → `movies`/`tv` with empty savePath (default `/downloads/`) | fix in qBittorrent Options → Downloads; remove any Remote Path Mapping in Radarr/Sonarr |
| Import "not an upgrade / already imported" and the release never appears | Radarr/Sonarr rejected the file (custom format score, quality cutoff, size) — profile rejection not a failure | Radarr/Sonarr → Activity → Queue/History, or `GET /api/v3/release?movieId=…` → `rejections` | choose a release that meets the profile or adjust the profile in `buildarr.yml` |

### Arrs and indexers (Radarr, Sonarr, Prowlarr)

| Symptom | Likely cause | Check | Fix |
|---|---|---|---|
| Manual Search empty | profile rejection, not indexer failure | Radarr `GET /api/v3/release?movieId=<id>` → `rejections` (e.g. "Quality for release in queue already meets cutoff", custom format score, size) | expected; pick another release or change profile |
| Radarr "Test All" indexer fails for LimeTorrents | sync validation with only Movie categories (keyword-less test returns category 8000 = Other) | Prowlarr → Apps → Radarr `syncCategories` includes `Other` | already fixed in `buildarr.yml` + entrypoint patch; re-run `make buildarr-apply` |
| Prowlarr indexer test fails | indexer down / blocks the host | Prowlarr → Indexers → Test All | wait or disable that indexer; add another via `buildarr.yml` or the UI |
| `make buildarr-apply` fails with `minUpgradeFormatScore` / SecretStr / `HostConfigResource` / duplicate `Other` errors | the entrypoint's compatibility patches didn't run (script edited or upstream plugin changed) | error text, `buildarr-entrypoint.sh` | keep/refresh the patches; see [§ Buildarr quirks](#buildarr) |
| `make buildarr-apply` returns 401 | API key in `.env.secrets` ≠ the app's `config.xml` key | compare `config/{radarr,sonarr,prowlarr}/config.xml` `<ApiKey>` with `.env.secrets` | update `.env.secrets` from the app UI's Settings → General |
| UI change disappeared after the next `make buildarr-apply` | expected for anything modelled in `buildarr.yml` (`delete_unmanaged: false` keeps UI-added items, but edits to managed fields are overwritten) | — | put the change in `buildarr.yml`, or don't run buildarr for that field |
| Prowlarr login lost after Buildarr | `PROWLARR_AUTH_USERNAME/PASSWORD` in `.env.secrets` was applied | try those credentials | update `.env.secrets` and re-apply |

### Bazarr

| Symptom | Likely cause | Check | Fix |
|---|---|---|---|
| `scripts\bazarr-apply.ps1` / `.cmd` prints `ERROR: Bazarr rejected the language profile … UNIQUE constraint failed: table_languages_profiles.profileId` (HTTP 500) | Bazarr 1.5.3 re-saving a profile whose languages are all `enabled` re-inserts profile 1 | profile `English` already exists | do not delete/re-create; the applier skips existing profiles. To change languages: rename/delete profile in the UI first or use `-Profile <NewName> -Langs en,es` |
| `enabled_providers` looks like `[[embeddedsubtitles, opensubtitlescom]]` or Bazarr fails to start after a change | a list was sent as a JSON literal instead of repeated form fields → stored nested; only the last provider survives next restart | `curl.exe -s -H "X-API-KEY: <BAZARR_API_KEY>" http://localhost:6767/api/system/settings` → look at `"enabled_providers":[…]` and `"enabled_integrations":[…]` (paste the key from your shell variable, not in docs) | `scripts/bazarr-apply.py` / `.ps1` send repeated fields and verify flat lists. Fix nested lists in Bazarr UI, then restart |
| Settings posted by the applier seem ignored | Bazarr ignores add-on fields unless `settings-general-use_radarr=true` / `…use_sonarr=true` accompany them in the same request; after change, restart | — | the scripts include them; if editing by hand, restart Bazarr |
| `settings-…` JSON bodies ignored | the endpoint reads `request.form` only; the UI uses the same POST | — | send form-urlencoded fields `settings-<section>-<key>` |
| OpenSubtitles.com shows throttled / unauthorized | free tier = 5 downloads/day, or username/password wrong (note: Bazarr embeds its own consumer `api_key` in code; `config.yaml` has no `api_key` field) | Bazarr → Settings → Providers → OpenSubtitles.com | re-set credentials: `.\scripts\set-opensubtitles-secret.cmd` → `make bazarr-apply` (or `.\scripts\bazarr-apply.cmd`) → restart; the provider panel validates only at first search |
| Embedded subtitles provider missing after Bazarr restart | old scripts sent `embedsubtitles` instead of **`embeddedsubtitles`**; `init.py` strips unknown names from `enabled_providers` on boot | read-back above | fixed in `scripts/bazarr-apply.py` and `.ps1` (2026-12-17); re-run `make bazarr-apply` and restart Bazarr |
| SignalR badges not `LIVE` | Bazarr lost Radarr/Sonarr link or keys | `docker logs bazarr --tail 50`; `GET /api/badges` | re-run `.\scripts\bazarr-apply.cmd`, restart Bazarr |

### Overseerr

| Symptom | Likely cause | Check | Fix |
|---|---|---|---|
| `scripts\overseerr-user-policy.ps1` / `overseerr-apply.py` throws `405` | 1.34/1.35 answers `PATCH` with 405 — both scripts already use `POST /api/v1/settings/main` | — | use `python scripts/overseerr-apply.py` (or the `.ps1` wrapper); omit `apiKey` from the body |
| Settings pages 403 for the admin | user 1 carries only the `ADMIN` flag (value 2) — thin permissions | `GET /api/v1/user/1` → `permissions` | for a full admin: Settings → Users → user 1 → Permissions → grant all; normal path works as-is |
| Overseerr doesn't show a finished download as **Available** | Plex scan hasn't run yet or library path wrong | Overseerr → Jobs → *Plex Recently Added Scan* | run the job; Plex → Scan Library Files; confirm Plex library folders are `/movies`, `/tv` |
| New friend can't sign in with Plex | no Overseerr account yet and `newPlexLogin` off; or Plex share not accepted | Overseerr → Settings → Users (new row?), Plex Manage access | keep `newPlexLogin: true`; see [User Management](User-Management.md) |
| Overseerr logs `Failed to retrieve watchlist items 404` | harmless (Plex user with empty watchlist) | — | ignore |
| Request links point to wrong host | `applicationUrl` differs | `.\scripts\overseerr-user-policy.ps1 -WhatIf` | re-run script without `-WhatIf` |
| Overseerr requests fail to reach Radarr/Sonarr or show stale Plex name | wrong profiles/roots/Plex name after a restore or server rename | `python scripts/overseerr-apply.py --dry-run` | run `python scripts/overseerr-apply.py` (or `make apply`) |

### Plex

| Symptom | Likely cause | Check | Fix |
|---|---|---|---|
| `scripts/plex-apply.py` returns HTTP 401 on `/:/prefs` or `/library/sections` | `.LocalAdminToken` / `PLEX_LOCAL_TOKEN` is rejected by a claimed Plex server | check token source line in `plex-apply.py` output | store `PlexOnlineToken` via `.\scripts\set-plex-admin-token.ps1` (or keep `Preferences.xml` readable on the host) |
| Remote playback fails; LAN works | Plex remote access down (router/UPnP, Plex account) — Cloudflare is not involved | Plex → Settings → Remote Access; `https://app.plex.tv/desktop` from cellular | run `python scripts/plex-apply.py`, or Plex → Remote Access → Retry / set manual port; do **not** add Plex to the tunnel |
| Newly imported or deleted file stale in Plex | waiting for hourly scheduled scan (Windows WSL2 bind mounts skip `inotify`) or missed Arr notification | Plex → Movies → ⋯ → Scan Library Files; `python scripts/plex-apply.py --dry-run` | scan manually or wait up to `PLEX_SCAN_INTERVAL` (`3600`s); `ScheduledLibraryUpdatesEnabled=1` + `autoEmptyTrash=1` clear deleted files automatically. Never start `plex` with `D:` unmounted (`autoEmptyTrash=1` would purge missing items) |
| Plex shows metadata for the wrong movie | file naming/mismatch | Fix Match in Plex | rename the folder/file to `Title (Year)`; Radarr naming |
| Plex DB WAL grows | normal while running; checkpoint on idle | `config/plex/Library/Application Support/Plex Media Server/Plug-in Support/Databases/` | restart Plex occasionally; never delete `-wal` files while Plex runs |

### Host, Docker, storage

| Symptom | Likely cause | Check | Fix |
|---|---|---|---|
| Docker Desktop not running / all containers gone after reboot | engine not started or `settings-store.json` corrupted (happened 2026-12-15; fixed by Docker update 4.103) | Docker Desktop UI → Troubleshoot | start Docker Desktop; if a settings file is corrupted check for BOM; see [Decision Log](Decision-Log.md#docker-desktop-stability-2026-12-15) |
| `make check` fails `MISSING in .env.secrets: …` / `MISSING in .env.config: …` | key missing or empty | script output names the key | add the key (value via helper script where one exists — never echo it) |
| `make check` fails `CLOUDFLARE_TUNNEL_TOKEN has a value in .env.config` | token accidentally committed | `git diff .env.config` | move it: `scripts\set-cloudflare-tunnel-token.ps1` rewrites `.env.secrets`; remove the line from `.env.config`; `git diff` must show no token; rotate the token |
| `make check` fails interpolation (`a fresh shell lacks values…`) | a `${VAR}` in compose is not supplied by either env file | message lists the variable | add the key to the right file |
| Import fails "free space" / Plex stalls | C: full | `Get-PSDrive C`; `docker system df` | free space; move media ([Storage](Storage.md)); `docker image prune` |
| Media "disappeared" after a media-root change | target drive not mounted / path typo | Arrs → System → Status → Health "root folder missing"; `Get-PSDrive` | fix mount/path; restart containers |

## Known API quirks (do not re-learn the hard way)

### Bazarr

- **Form fields only.** `POST /api/system/settings` reads `request.form` (same as the UI). Field names are `settings-<section>-<key>` (e.g. `settings-radarr-use_radarr=true`). JSON bodies are silently ignored.
- **Enable flags matter.** Add-on fields (Radarr/Sonarr endpoint or API key) are ignored unless `settings-general-use_radarr` / `settings-general-use_sonarr` are in the same request. Restart Bazarr after changing add-on settings.
- **Language profile re-save → HTTP 500** `UNIQUE constraint failed: table_languages_profiles.profileId` when re-sending `languages-profiles` after every language is already `enabled`. Only create a profile when its name is missing; to change, delete/rename in the UI first.
- **Lists must be repeated fields.** Send `settings-general-enabled_providers=embeddedsubtitles` **and** `…=opensubtitlescom` as separate form keys (provider name is `embeddedsubtitles`, not `embedsubtitles`, or Bazarr's `init.py` strips it on startup). A JSON literal (`["embeddedsubtitles","opensubtitlescom"]`) is stored as a one-element nested list, written to `config.yaml` as `[ - - embeddedsubtitles ]`, and Bazarr then drops all but the last provider on restart. Fixed in `scripts/bazarr-apply.py` / `.ps1`.
- **Provider + credentials order** (1.5.3): send providers first, credentials last in the same request.
- **OpenSubtitles.com credentials are accepted blindly** (used at first search); free tier 5 downloads/day.

### Overseerr

- **PATCH is 405; use POST** for `/api/v1/settings/main` on 1.34 and omit the read-only `apiKey`.
- **`apiKey`** is in `config/overseerr/settings.json` → `main.apiKey`; the header is `X-Api-Key`.
- **First admin via API** is created with the `ADMIN` flag only (value 2) when the wizard is driven through `POST /api/v1/auth/plex`; most `/api/v1/settings*` endpoints return 403 until the browser wizard is completed or full admin is granted. Here: browser Plex sign-in was done, flag-only admin; settings API works.
- **`defaultPermissions`**: `ADMIN` 2, `MANAGE_USERS` 8, `MANAGE_REQUESTS` 16, `REQUEST` 32, `VOTE` 64, `AUTO_APPROVE` 128 (movies & TV), `AUTO_APPROVE_MOVIE` 256, `AUTO_APPROVE_TV` 512. Quotas live under `defaultQuotas.movie` / `defaultQuotas.tv` (`quotaLimit`, `quotaDays`), not `globalMovieLimit` / `globalSeriesLimit`.
- **Removing requests vs. media records:** `DELETE /api/v1/request/{id}` removes the request and immediately refunds the requester's rolling quota (`GET /api/v1/user/{id}/quota`), **without** stopping Radarr/Sonarr/qBittorrent. `DELETE /api/v1/media/{id}` clears the media record so the title resets to unrequested instead of lingering as `PROCESSING`/`AVAILABLE` (skip it when another user still has an active request or another TV season is still available). Use `scripts/remove-media.py` instead of ad-hoc deletes.

### Maintainerr (v3.34.0)

- **Plex token ordering & `plex.tv`:** `PATCH /api/settings` rejects Plex host updates while `plex_auth_token` is unset, so `POST /api/settings/plex/token` must run first. Never call `DELETE /api/settings/plex/auth` in an applier — it revokes the token on `plex.tv`. `PLEX_ADMIN_TOKEN` is required (not `PLEX_LOCAL_TOKEN`) for `/api/settings/test/plex/auth`, per-user watch checks, and `Plex.watchlist_isWatchlisted`.
- **Secret masking on read-back:** `GET /api/settings` masks `plex_auth_token` using `maskSecret` (`<first3>...<last3>`, or `****` for `<= 6` chars); compare against the masked form when checking for drift.
- **Telemetry endpoint:** `PATCH /api/settings` strips `telemetryEnabled`; use `POST /api/settings/telemetry` with `{"enabled": false}`.
- **Collection media & exclusion removal (v3.34.0):** `DELETE /api/collections/media?mediaId=<mediaServerId>&collectionId=<id>` uses query parameters (not a JSON body). Exclusions are listed at `GET /api/rules/exclusion` (singular; `/api/rules/exclusions` returns 400) and deleted via `DELETE /api/rules/exclusion/<id>`.
- **Null `lastViewedAt` / `sw_lastWatched` in `BEFORE` rules:** Maintainerr's `BEFORE` date comparator returns `false` when a date field is `null` (never watched), so unwatched retention rules must `OR` two sections (`lastViewedAt NOT_EXISTS` OR `lastViewedAt BEFORE <days>`).

### Radarr / Sonarr / Prowlarr

- Radarr v6 / Sonarr v4 reject quality profiles with `minUpgradeFormatScore` 0 → patched to 1 by the Buildarr entrypoint.
- Radarr/Sonarr profile cutoffs behave as "upgrade until"; `buildarr.yml` defines `480p`, `720p`, `1080p`, and `4K` with lower-tier fallbacks (no Remux/CAM tiers). Factory defaults `Any` and `HD - 720p/1080p` were removed.
- Prowlarr v2 `HostConfigResource` requires `passwordConfirmation` matching `password` and a `logSizeLimit` → entrypoint patch; `Other` category duplicate (0 vs 8000) → rewritten to 8000; Sonarr `NabCategory` extended with `OTHER = 8000` so LimeTorrents syncs.
- Prowlarr App `syncCategories` for Radarr/Sonarr must include `Other`; with `FLARESOLVERR_ENABLED=true`, Radarr gets 5 indexers (all except TV-only EZTV) and Sonarr gets 5 (all except movie-only YTS).

### Buildarr

- Buildarr (`make buildarr-apply`) runs from `cooper-station-buildarr:latest` (`buildarr/Dockerfile`, pinned `buildarr==0.7.1`, `buildarr-prowlarr==0.5.3`, `buildarr-radarr==0.2.6`, `buildarr-sonarr==0.6.4`, `pydantic==1.10.27`, `aenum==3.1.15`, with a pinned pip fallback in `buildarr-entrypoint.sh`). Entrypoint patches: shimmed `SecretStr` serialization; `QualityProfileResource.minUpgradeFormatScore >= 1`; `HostConfigResource` `passwordConfirmation`/`logSizeLimit`/`allowedHosts`; Prowlarr v2 `ApplicationResource` duplicate `Other` category (0 → 8000); Sonarr `NabCategory.OTHER = 8000`; plus post-apply `PlexServer` Connect sync (`PLEX_LOCAL_TOKEN`). `buildarr.watch_config: false`.
- `buildarr-radarr` emits a harmless warning `Unsupported remote notification connection 'Plex' with implementation 'PlexServer', ignoring` during `buildarr run`; the entrypoint's post-apply step manages that notification cleanly over `/api/v3/notification`.
- `delete_unmanaged: false` for indexers, apps, sync profiles, root folders, profiles, download clients → things added in a UI survive, things edited in a UI are reverted on the next apply.

### Cloudflare

- Tunnel is **remotely managed** (token install method). The dashboard Public Hostnames are authoritative; `site/tunnel/config.yml` is a reference only and is not read by the container.
- Remote tunnels send `Host: localhost` unless the route sets **HTTP Host Header**; `site` answers 444 for unknown Hosts → the three `site` routes need it.
- `www` is its own tunnel route and proxied DNS record, so Cloudflare's "www → apex" redirect rule never fires for it; the redirect is the origin's 301.
- Cache: origin sends `public, max-age=300` (HTML) and `max-age=3600` (assets); a Cloudflare cache rule for `/assets/*` (if set to 4 h) can hold an old stylesheet — purge in the dashboard.
- Cloudflare Access redirects to `https://summer-wood-3429.cloudflareaccess.com/cdn-cgi/access/login/<host>` (the team domain is visible in redirects; that is expected, not a leak).

## VPN: qBittorrent stalled at 0 % with `Operation not permitted` (WireGuard + Gluetun)

Under WireGuard, Gluetun leaves `eth0`'s main default route in place and routes the tunnel through a policy rule (fwmark `0xca6c` -> table `51820`). qBittorrent/libtorrent with no interface bound picks the main route, sends tracker UDP out `eth0`, and the kill-switch firewall answers `EPERM`. Trackers show `Operation not permitted` or `timed out`, DHT may show nodes, and every torrent sits in `metaDL`/`stalledDL` at 0 %.

- **Fix**: bind the session to `tun0` — `Session\Interface=tun0` and `Session\InterfaceName=tun0` in `config/qbittorrent/qBittorrent/qBittorrent.conf` (UI: Options -> Advanced -> Network interface = `tun0`). It is applied automatically at container start by `scripts/qbittorrent-init/90-bind-tun0.sh` (mounted read-only at `/custom-cont-init.d`). Check: `docker logs qbittorrent | Select-String qbittorrent-init` -> `Session\Interface -> tun0`; API `/api/v2/app/preferences` -> `current_network_interface == "tun0"`.
- **Not the cause**: the tunnel, the server or DNS — from the same namespace a raw UDP announce succeeds and HTTPS egress works. Switching IVPN host did not change it (ch1 M247 and ch2/ch3 Privatelayer behaved identically before the fix).
- If it regresses after an image update (e.g. the hook stops running or the config key is reset), re-open Options -> Advanced -> Network interface, or check that the `qbittorrent-init` mount is present in `docker compose config`.

## End-to-end verification ("a request never showed up" or after VPN/Arr/compose changes)

Read-only checks; run in order:

1. **VPN egress** — `docker exec vpn wget -qO- https://ipinfo.io/ip` must return the VPN exit IP, never the home WAN IP.
2. **Download client** — Radarr/Sonarr → Settings → Download Clients → Test; or `GET /api/v3/downloadclient` shows host `vpn`, port `8080`, category `movies`/`tv`. qBittorrent UI at `http://localhost:8080` loads.
3. **Indexers** — `GET http://localhost:9696/api/v1/applications` shows Radarr/Sonarr `fullSync`; `GET http://localhost:7878/api/v3/indexer` lists the synced movie indexers (5 with FlareSolverr enabled) with RSS + auto + interactive search enabled.
4. **Search** — Radarr movie page → *Manual Search*; an empty list usually means profile rejection, not indexer failure: `GET /api/v3/release?movieId=<id>` → `rejections`.
5. **Grab + download** — Radarr → Activity → Queue shows the item with progress; qBittorrent `/api/v2/torrents/info` shows the same hash in category `movies`.
6. **Import** — on completion Radarr logs `ImportDecision` → "Moved 1 file"; History shows *Moved*; `Get-ChildItem media/movies`. `/downloads` is mounted identically in qBittorrent, Radarr and Sonarr — no Remote Path Mapping exists or is needed.
7. **Plex** — the *Movies* library picks the file up on its periodic scan (or *Scan Library Files*); Overseerr's *Plex Recently Added Scan* flips the request to **Available**.
8. **Subtitles** — Bazarr → History shows a downloaded subtitle; the `.srt` sits next to the video; Plex shows the caption track.
9. **Tunnel + Access** — `make tunnel-check`, `make site-check`, and the public smoke: apex 200, `www` 301 → apex, `overseerr` 307 `/login`, 7 admin hosts 302 → Access.

## Personal / host security gotchas

- `docker inspect --format '{{json .Labels}}'` prints the compose env-file verbatim → leaks `.env.secrets`. Use `docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' <c>` and grep only the `KEY=` prefix (or use length).
- PowerShell's `Select-String` may render secrets as placeholders in some tool outputs, but the raw text can still reach a terminal scrollback — never dump config files that contain keys (`config/overseerr/settings.json`, `config/qbittorrent/qBittorrent/qBittorrent.conf`, `config/npm/data/*`, `config/plex/.../Preferences.xml`).
- `*.sh` must stay LF (`.gitattributes` enforces it) — a CRLF checkout breaks the `#!/bin/sh` shebang and make recipes under cmd.exe.
- Windows ExecutionPolicy `AllSigned`/`Restricted` blocks `.ps1`; the `.cmd` wrappers (`bazarr-apply.cmd`, `set-opensubtitles-secret.cmd`) call PowerShell with `-ExecutionPolicy Bypass` **for that one invocation only** — nothing system-wide changes.
