# Maintenance and Monitoring

## Backup Strategy
- **Configurations**: Daily backup of `/config` directories
- **Media**: Weekly incremental backups
- **Automation**: Cron jobs for automated backups

## Monitoring
- **Health Checks**: Docker health checks for all services
- **Logs**: Centralized logging with Dozzle or similar
- **Metrics**: Uptime monitoring with Uptime Kuma

## Updates
- **Automated**: Watchtower for container updates
- **Manual**: Test updates in staging environment
- **Backup**: Always backup before major updates

## Troubleshooting
- **Logs**: `make logs` or `docker compose logs <service>`
- **Network**: `docker network inspect plex-stack`
- **Disk Space**: Monitor storage usage
- **VPN**: Verify kill switch functionality - if qBittorrent/NZBGet are not working, check VPN connection status
- **VPN Kill Switch**: Torrent/usenet clients intentionally stop working when VPN disconnects (this is correct behavior)
- **Stop Services**: `make down`
- **Restart Services**: `make restart`
- **Site / tunnel**: `docker logs site`, `docker logs cloudflared`, `make site-check` (public 200, admin `no-store`, admin page 404 on the public host). After editing files in `site/`, run `make site-build`.
- **Landing page unreachable from the internet but fine on LAN**: the tunnel is down — check that the Cloudflare dashboard shows it *Healthy* and that `CLOUDFLARE_TUNNEL_TOKEN` is set (`make check` says which file holds it). Plex is unaffected.

## End-to-End Verification

Run this when diagnosing "a request never showed up" or after VPN/Arr/Compose changes. Every check is read-only.

1. **VPN egress** — `docker exec vpn wget -qO- https://ipinfo.io/ip` must return the NordVPN exit IP, never the home WAN IP. If it fails, qBittorrent has no internet (kill switch working as designed).
2. **Download client** — Radarr/Sonarr → Settings → Download Clients → Test, or `GET /api/v3/downloadclient` shows host `vpn`, port `8080`, category `movies`/`tv`. qBittorrent UI: <http://localhost:8080>.
3. **Indexers** — `GET http://localhost:9696/api/v1/applications` (Prowlarr) shows Radarr/Sonarr as `fullSync`; `GET http://localhost:7878/api/v3/indexer` lists all three indexers with RSS + auto + interactive search enabled.
4. **Search** — Radarr movie page → *Manual Search*. An empty list usually means profile rejection, not indexer failure: `GET http://localhost:7878/api/v3/release?movieId=<id>` and read `rejections` (e.g. "Quality for release in queue already meets cutoff", custom-format score, size).
5. **Grab → download** — Radarr → Activity → Queue shows the item with a progress bar; qBittorrent (`/api/v2/torrents/info`) shows the same hash in the `movies` category.
6. **Import** — on completion Radarr logs `ImportDecision` → "Moved 1 file"; History shows *Moved* — `Get-ChildItem media/movies`. `/downloads` is mounted identically (`DOWNLOAD_ROOT:/downloads`) in qBittorrent, Radarr and Sonarr, so no remote path mapping exists or should be needed.
7. **Plex** — Plex *Movies* library picks the file up on its periodic scan (or ↻ *Scan Library Files*); Overseerr's "Plex Recently Added Scan" then flips the request to Available.

### Known quirks

- **Bazarr API** — the UI saves through the same `POST /api/system/settings` endpoint. Send settings as **form fields named `settings-<section>-<key>`** (e.g. `settings-radarr-use_radarr=true`); the key for "use Radarr/Sonarr" is `settings-general-use_radarr`, not `settings-radarr-use_radarr`. JSON bodies are silently ignored.
- **Overseerr first admin** — if the wizard is driven through the API (`POST /api/v1/auth/plex` with your Plex token), the first user is created with the `ADMIN` flag **only** (value `2`), not the full admin bitmask (`2 | 8 | 16`, …), so most `/api/v1/settings*` endpoints return 403 until you sign in through the browser wizard (or the user is granted full admin permissions).
- **Bazarr settings caching** — Bazarr's add-ons (Radarr/Sonarr endpoint or API-key fields) are ignored by an API `POST /api/system/settings` unless the matching `settings-general-use_radarr` / `settings-general-use_sonarr` field is included in the same request; after changing them, restart Bazarr once.
- **Bazarr 1.5.3 language-profile re-save** — re-sending `languages-profiles` once every language is already enabled makes Bazarr re-apply the full enabled list and then re-insert profile 1 → `UNIQUE constraint failed: table_languages_profiles.profileId` (HTTP 500). The profile is therefore only created when its name is missing; to change languages later, delete/rename the profile in the UI first.
- **Bazarr list settings must be repeated fields** — send `settings-general-enabled_providers=embedsubtitles` *and* `…=opensubtitlescom` as separate form keys. A JSON literal (`["embedsubtitles","opensubtitlescom"]`) is stored as a one-element *nested* list (`enabled_providers: [ - - embedsubtitles`) and Bazarr then refuses to load — only the last provider survives the next restart. Both appliers were fixed for this (2026-12-15) and the running config is flat: `- embedsubtitles`, `- opensubtitlescom`.
- **Bazarr config source of truth** — `make bazarr-apply` (`bazarr-config.sh` → `bazarr-config` container) pushes `.env.secrets` values (Radarr/Sonarr links + keys, default subtitle profile, optional `OPENSUBTITLES_USERNAME`/`OPENSUBTITLES_PASSWORD`) into Bazarr. On Windows, where there is no POSIX shell and Docker Desktop does not expose the API on TCP, use `.\scripts\bazarr-apply.ps1` (`-EnvFile`, `-BazarrUrl`, `-Profile`, `-Langs`) instead — same writes, same idempotency.
- **OpenSubtitles.com credentials without exposing them** — run `scripts\set-opensubtitles-secret.cmd` (or `.\scripts\set-opensubtitles-secret.ps1` if scripts are allowed); it prompts with hidden input (`Read-Host -AsSecureString`), rewrites only the two `OPENSUBTITLES_*` lines in `.env.secrets` (atomically, keeping BOM/line endings) and prints only character counts. Then `scripts\bazarr-apply.cmd`. The `.cmd` wrappers call PowerShell with `-ExecutionPolicy Bypass` for one invocation only, which is what works on machines whose policy is `AllSigned`/`Restricted` — nothing is changed system-wide. Don't have the script fed by an agent/harness that echoes stdin — that would defeat it.

