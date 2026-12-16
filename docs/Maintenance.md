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
- **Landing page unreachable from the internet but fine on LAN**: the tunnel is down — check that the Cloudflare dashboard shows it *Healthy*, then `make tunnel-up` (it reads the token from `.env.secrets`, needs nothing exported, and fails with an `ERROR:` line if the container has no/empty token or never registers a connection). `make check` fails if the token key is missing or empty. Plex is unaffected.

## End-to-End Verification

Run this when diagnosing "a request never showed up" or after VPN/Arr/Compose changes. Every check is read-only.

1. **VPN egress** — `docker exec vpn wget -qO- https://ipinfo.io/ip` must return the NordVPN exit IP, never the home WAN IP. If it fails, qBittorrent has no internet (kill switch working as designed).
2. **Download client** — Radarr/Sonarr → Settings → Download Clients → Test, or `GET /api/v3/downloadclient` shows host `vpn`, port `8080`, category `movies`/`tv`. qBittorrent UI: <http://localhost:8080>.
3. **Indexers** — `GET http://localhost:9696/api/v1/applications` (Prowlarr) shows Radarr/Sonarr as `fullSync`; `GET http://localhost:7878/api/v3/indexer` lists all three indexers with RSS + auto + interactive search enabled.
4. **Search** — Radarr movie page → *Manual Search*. An empty list usually means profile rejection, not indexer failure: `GET http://localhost:7878/api/v3/release?movieId=<id>` and read `rejections` (e.g. "Quality for release in queue already meets cutoff", custom-format score, size).
5. **Grab → download** — Radarr → Activity → Queue shows the item with a progress bar; qBittorrent (`/api/v2/torrents/info`) shows the same hash in the `movies` category.
6. **Import** — on completion Radarr logs `ImportDecision` → "Moved 1 file"; History shows *Moved* — `Get-ChildItem media/movies`. `/downloads` is mounted identically (`DOWNLOAD_ROOT:/downloads`) in qBittorrent, Radarr and Sonarr, so no remote path mapping exists or should be needed.
7. **Plex** — Plex *Movies* library picks the file up on its periodic scan (or ↻ *Scan Library Files*); Overseerr's "Plex Recently Added Scan" then flips the request to Available.

## Adding and removing users

**Model:** Plex is the identity source. Overseerr creates the matching account on the friend's first Plex sign-in; nothing is created by hand. The station is invitation-only.

### Default policy (set 2026-12-15, `scripts/overseerr-user-policy.ps1`)

| Setting | Value | Meaning |
|---|---|---|
| `newPlexLogin` | `true` | A Plex friend's first **Sign in with Plex** self-provisions an Overseerr user. |
| `localLogin` | `true` | Email/password accounts also possible (not used by the runbook). |
| `defaultPermissions` | `288` = `REQUEST` (32) + `AUTO_APPROVE` (256) | New users can request **and** bypass approval. |
| `globalMovieLimit` | `10` per `7` days | Applies to every user without a personal override. |
| `globalSeriesLimit` | `5` per `7` days | Series quotas count **seasons**, so this is generous for binge-watching. |
| `applicationUrl` | `https://overseerr.cooperstation.stream` | Correct links in notifications. |

The usual permissions for new users: 288 (request + auto-approve). Add `4` (MANAGE_REQUESTS) only if someone should handle other people's requests.

Re-apply after an Overseerr reset or upgrade that loses settings:

```powershell
.\scripts\overseerr-user-policy.ps1 -WhatIf   # show the diff
.\scripts\overseerr-user-policy.ps1           # write, read back and assert
```

Notes: Overseerr 1.34 rejects `PATCH /api/v1/settings/main` (405); the script uses `POST` and omits the read-only `apiKey`. Existing users (incl. the admin) keep their own permissions and quotas - the script never touches them.

### Invite (onboarding)

1. **Plex** → *Settings → Manage access* → invite the person by Plex account (or share the library). They accept the invite email.
2. **They open `https://cooperstation.stream`** and press **Request something**.
3. **Their first Plex sign-in on Overseerr** creates their account automatically with the defaults above. No admin action needed.
4. Tell them what they get: requests auto-approved, **10 movies and 5 series seasons per week**.

### Per-user overrides

Overseerr UI → *Settings → Users* → pick the user → *Permissions* (or *Quotas* tab). Quotas left empty fall back to the global limits above. Common cases:

- **More/less requests:** set *Movie/Series quota* on that user (empty = global).
- **Require approval for one person:** untick *Auto-Approve* on their permissions (request stays *Pending* until approved).
- **Trusted co-admin:** grant *Manage Requests*; for a full admin, grant *Admin* (do this deliberately).
- **Block requests:** untick *Request*.

The same values can be set via `POST /api/v1/user/<id>` with `X-Api-Key`; the UI is the normal path.

### Removal checklist

1. **Plex** → *Manage access* → remove the friend / unshare all libraries. (Do this first: it is the source of truth.)
2. **Overseerr** → *Settings → Users* → the user → **Delete**. Manual, on purpose (decided 2026-12-15): the list is small and a script that disables accounts is more risk than it saves. Deleting also removes their request history; use **Disable** instead if you want to keep it.
3. Done. New sessions are already refused by the login-time Plex check.

**What removal does and does not do**

- **Does:** a removed Plex user cannot start a **new** Overseerr session - Overseerr re-checks Plex access at login (since 1.29).
- **Does not:** anything about a session already issued. It keeps working until it expires (default JWT expiry ~30 days). Accepted by the user 2026-12-15: with a small, known user list this window is not worth an automation.
- There is no "delete user when removed from Plex" setting or job in 1.34. *Media Availability Sync* is about titles, not people.
- Editing their own permissions/quotas is what *overrides* the global defaults; deleting the user is the only "revoke" that really stops access.

### Optional: automated removed-user check (not used)

Kept in the repo for reference only - the manual step above is the chosen process.

`scripts/overseerr-plex-users.ps1` compares the server's Plex share list with Overseerr's users and **reports only** unless `-Apply` is passed.

```powershell
.\scripts\set-plex-admin-token.ps1        # once: hidden input -> PLEX_ADMIN_TOKEN in .env.secrets
.\scripts\overseerr-plex-users.ps1 -PlexUrl http://localhost:32400            # dry run
.\scripts\overseerr-plex-users.ps1 -PlexUrl http://localhost:32400 -Apply     # disable removed users
```

- Plex only answers the share list for the **server owner's** token, so `PLEX_ADMIN_TOKEN` is required. It is read in memory and never printed.
- Never touched: user 1, anyone with ADMIN or MANAGE_USERS, already-disabled users.
- `-Apply` does exactly what **Disable** does in the UI (username `-`, email cleared). One log line per removal - redirect output to a log file if scheduling.
- Aborts if Plex reports **zero** shared users, so a stale token cannot silently disable everyone.
- **Caveat:** a Plex friend who was invited but never accepted the invite is absent from the share list; give new invites a day before treating "missing" as "removed".
- Scheduling is opt-in: Task Scheduler → weekly, action `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\overseerr-plex-users.ps1 -PlexUrl http://localhost:32400 -Apply >> removals.log`. Review the dry run once before enabling.

### Known quirks

- **Bazarr API** — the UI saves through the same `POST /api/system/settings` endpoint. Send settings as **form fields named `settings-<section>-<key>`** (e.g. `settings-radarr-use_radarr=true`); the key for "use Radarr/Sonarr" is `settings-general-use_radarr`, not `settings-radarr-use_radarr`. JSON bodies are silently ignored.
- **Overseerr first admin** — if the wizard is driven through the API (`POST /api/v1/auth/plex` with your Plex token), the first user is created with the `ADMIN` flag **only** (value `2`), not the full admin bitmask (`2 | 8 | 16`, …), so most `/api/v1/settings*` endpoints return 403 until you sign in through the browser wizard (or the user is granted full admin permissions).
- **Bazarr settings caching** — Bazarr's add-ons (Radarr/Sonarr endpoint or API-key fields) are ignored by an API `POST /api/system/settings` unless the matching `settings-general-use_radarr` / `settings-general-use_sonarr` field is included in the same request; after changing them, restart Bazarr once.
- **Bazarr 1.5.3 language-profile re-save** — re-sending `languages-profiles` once every language is already enabled makes Bazarr re-apply the full enabled list and then re-insert profile 1 → `UNIQUE constraint failed: table_languages_profiles.profileId` (HTTP 500). The profile is therefore only created when its name is missing; to change languages later, delete/rename the profile in the UI first.
- **Bazarr list settings must be repeated fields** — send `settings-general-enabled_providers=embedsubtitles` *and* `…=opensubtitlescom` as separate form keys. A JSON literal (`["embedsubtitles","opensubtitlescom"]`) is stored as a one-element *nested* list (`enabled_providers: [ - - embedsubtitles`) and Bazarr then refuses to load — only the last provider survives the next restart. Both appliers were fixed for this (2026-12-15) and the running config is flat: `- embedsubtitles`, `- opensubtitlescom`.
- **Bazarr config source of truth** — `make bazarr-apply` (`bazarr-config.sh` → `bazarr-config` container) pushes `.env.secrets` values (Radarr/Sonarr links + keys, default subtitle profile, optional `OPENSUBTITLES_USERNAME`/`OPENSUBTITLES_PASSWORD`) into Bazarr. On Windows, where there is no POSIX shell and Docker Desktop does not expose the API on TCP, use `.\scripts\bazarr-apply.ps1` (`-EnvFile`, `-BazarrUrl`, `-Profile`, `-Langs`) instead — same writes, same idempotency.
- **OpenSubtitles.com credentials without exposing them** — run `scripts\set-opensubtitles-secret.cmd` (or `.\scripts\set-opensubtitles-secret.ps1` if scripts are allowed); it prompts with hidden input (`Read-Host -AsSecureString`), rewrites only the two `OPENSUBTITLES_*` lines in `.env.secrets` (atomically, keeping BOM/line endings) and prints only character counts. Then `scripts\bazarr-apply.cmd`. The `.cmd` wrappers call PowerShell with `-ExecutionPolicy Bypass` for one invocation only, which is what works on machines whose policy is `AllSigned`/`Restricted` — nothing is changed system-wide. Don't have the script fed by an agent/harness that echoes stdin — that would defeat it.

