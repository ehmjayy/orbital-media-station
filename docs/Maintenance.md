# Maintenance

Routine operations for the running stack. Every command is written for PowerShell on Endurance from `C:\plex-server\ultimate-plex-stack`. For the full command list see [Command Reference](Command-Reference.md); for the prioritized check schedule see [Health Watch-List](Health-Watch-List.md).

## Backups

| What | How | Where | When |
|---|---|---|---|
| Arr apps (Radarr, Sonarr, Prowlarr) | built-in scheduled backup (Settings → General → Backup; zips in `Backups/scheduled`) | `config/{radarr,sonarr,prowlarr}/Backups/scheduled/` | daily, automatic |
| Bazarr | built-in backup (weekly, 31 retained) | `config/bazarr/backup/` | weekly, automatic |
| Overseerr DB + settings, qBittorrent conf, NPM data, Gluetun state, Plex DB/metadata/prefs | host copy | off-C: location (choose one; e.g. `D:\backup\plex-config`) | after config changes, and monthly |
| `.env.secrets` | manual offline copy in a password manager (never in Git, never in the repo) | password manager | after any rotation |
| Repo files (`buildarr.yml`, `bazarr-config.sh`, `scripts/`, `site/`) | Git | GitHub (`ehmjayy/ultimate-plex-stack`) | on change (push to `main`) |
| Media | not automatic. `D:\media` or NAS later | — | — |

Consistent config backup (stop-dependent; the `transcode` volume and `Cache` trees are skipped):

```powershell
$dst = 'D:\backup\plex-config\2026-12-16'
robocopy config $dst /E /XD cache Cache "Codecs" "Crash Reports" /XF *.log *.log.* /R:1 /W:1 /NFL /NDL
```

For a fully consistent copy of SQLite-backed state (Plex library DB, Overseerr, NPM) stop the stack first (`make down`; `docker compose --env-file .env.config --profile advanced stop site cloudflared`), copy, then start again. A copy while running is fine for the Arrs and Bazarr (they have their own zips) but a WAL-mode DB copied mid-write can be corrupt.

**Restore in one line each**

- Radarr/Sonarr/Prowlarr: pick a zip and use their own UI (System → Backup → Restore) or stop the container, replace `config/<app>` contents with the zip's, start.
- Bazarr: stop, unpack the zip into `config/bazarr/`, start.
- Overseerr: stop, restore `config/overseerr/settings.json` + `db/db.sqlite3` (delete `-wal`/`-shm` first), start.
- Plex: stop, restore `config/plex/`, start (library metadata lives in `Plug-in Support/Databases/`).
- Whole `config/`: stop everything, `robocopy D:\backup\plex-config\<date> config /E`, start with `make up-d`, then `make tunnel-up`.

## Updates

No watchtower; updates are manual and explicit. The images are `:latest` except the local `site` build.

### Routine monthly image update

1. Back up first: `config/` copy (above) + note current versions:
   `docker ps --format "table {{.Names}}\t{{.Image}}\t{{.Status}}"`.
2. Pull: `docker compose --env-file .env.config pull` (core 9). Then `make tunnel-up` (it pulls the cloudflared image if needed) and `make site-build`.
3. Recreate, one group at a time, checking after each:
   - `docker compose --env-file .env.config --env-file .env.secrets up -d --force-recreate vpn` → `docker inspect -f '{{.State.Health.Status}}' vpn` → healthy, `docker exec vpn wget -qO- https://ipinfo.io/ip` returns the VPN IP. Then recreate qBittorrent so it re-attaches: `docker compose --env-file .env.config --env-file .env.secrets up -d --force-recreate --no-deps qbittorrent`. After the recreate, confirm `docker logs qbittorrent | Select-String 'qbittorrent-init'` shows `Session\Interface -> tun0` and `/api/v2/app/preferences` reports `current_network_interface: "tun0"`.
   - `docker compose --env-file .env.config up -d plex overseerr` → open the UIs.
   - `docker compose --env-file .env.config up -d radarr sonarr prowlarr bazarr npm`.
4. Post-update smoke: `make check`; `make tunnel-check`; `make site-check`; each Arr UI → System → Status shows the version and no error banner; Radarr/Sonarr **Test** the download client; Prowlarr → Indexers → Test All; Bazarr → Radarr/Sonarr badges live; Overseerr loads and a request page lists a movie; Plex plays something.
5. If Bazarr lost its links after an update: `.\scripts\bazarr-apply.cmd` then restart Bazarr. If Overseerr lost its defaults: `.\scripts\overseerr-user-policy.ps1`.
6. If a new image breaks an Arr/Prowlarr API: `make buildarr-apply` may now fail or need a patch change — see [Troubleshooting § Buildarr](Troubleshooting.md#buildarr) and the patches in `buildarr-entrypoint.sh`. Pin (`radarr:lscr.io/linuxserver/radarr:x.y.z`) or roll back with a previous image tag if needed.

Do **not** run an automated updater against `vpn`/`qbittorrent` alone — the kill switch depends on the namespace being re-attached cleanly after a vpn recreate.

### In-app updates

- LinuxServer.io images self-update the app inside the container on restart, and the apps' own "Check for updates" (Plex, the Arrs) update inside their config volume. That's supported; backups are what protect you. The version in `docker ps` image name may then lag the app version shown in the UI.

### When an app version bumps the API (rare)

Buildarr plugins are pinned loosely in `buildarr-entrypoint.sh`; the compatibility patches there were needed for Radarr v6 / Sonarr v4.0.16 / Prowlarr v2.0. If a new major breaks `make buildarr-apply`, read the error (usually a schema/field mismatch), patch `buildarr-entrypoint.sh` the same way as the existing blocks, and re-test idempotency.

## Restarting one service

Always from the repo root. Restarting `qbittorrent` alone is safe. If you **recreate `vpn`**, qBittorrent must be recreated afterwards too — it runs in `vpn`'s network namespace and does not get a fresh one from a plain restart. On IVPN WireGuard an unbound qBittorrent stalls at 0 % with `Operation not permitted` — that is the missing `tun0` bind, see [Troubleshooting § VPN](Troubleshooting.md#vpn-qbittorrent-stalled-at-0-with-operation-not-permitted-wireguard--gluetun).

| I want to… | Command |
|---|---|
| Restart Radarr/Sonarr/Prowlarr/Bazarr/Overseerr/Plex/NPM | `docker compose --env-file .env.config restart radarr` |
| Restart qBittorrent only | `docker compose --env-file .env.config --env-file .env.secrets restart qbittorrent` (the custom-init hook re-binds `tun0` at every start) |
| Recreate after an `.env.config` change | `docker compose --env-file .env.config up -d --force-recreate <service>` |
| Recreate `vpn` (config/credential change) then re-attach qBittorrent | `docker compose --env-file .env.config up -d --force-recreate vpn` → wait healthy → `docker compose --env-file .env.config --env-file .env.secrets up -d --force-recreate --no-deps qbittorrent` |
| Restart the public edge | `make tunnel-up` (recreates and verifies `cloudflared`) — not `docker restart cloudflared` |
| Rebuild + restart the site | `make site-build` then `make site-check` |
| Start an advanced service | `docker compose --env-file .env.config --profile advanced up -d site` (or `cloudflared`, but use `make tunnel-up` for that) |
| Start everything core | `make up-d` |
| See logs of one service | `docker logs --tail 100 -f radarr` |
| Deleted a service container by mistake | `docker compose --env-file .env.config up -d <service>` recreates it from the same config/volume |

`make restart` restarts the **core** containers only — it does not touch `site` or `cloudflared`.

## Logs

| Source | Where |
|---|---|
| Docker stdout/stderr of a container | `docker logs --tail 200 <name>` (grows until container recreate — check `docker ps -s` / `docker inspect` LogPath sizes for `LogConfig` type `json-file` with no max-size limit) |
| Plex | `config/plex/Library/Application Support/Plex Media Server/Logs/Plex Media Server.log` (+ `.1`…`.5`), *PMS Plugin Logs/*, Logs → Troubleshooting in the UI |
| Overseerr | `docker logs overseerr`; file logs in `config/overseerr/logs/` |
| Bazarr | `docker logs bazarr`; `config/bazarr/log/` |
| Radarr/Sonarr/Prowlarr | System → Events in the UI; `docker logs` |
| Gluetun | `docker logs vpn --tail 100` (look for `Tunnel is up and running`, `public IP address is`, `openvpn` warnings) |
| cloudflared | `docker logs cloudflared --tail 50` (look for `Registered tunnel connection`, `Updated to new configuration`, `errors`) |
| site (nginx access log) | `docker logs site --tail 50` (each line has the Host and status; 444 = unknown Host) |
| qBittorrent | WebUI → Execution Log; `docker logs qbittorrent` |

Container log growth: trimming the Docker log files needs a container recreate; the practical fix is a Docker Desktop `daemon.json` log-opts default (`{"log-driver":"json-file","log-opts":{"max-size":"10m","max-file":"3"}}`) if logs become large — see [Health Watch-List](Health-Watch-List.md).

## Secret rotation

### Cloudflare Tunnel token

Use when the token is exposed, after rotating it in the dashboard, or moving to a new tunnel. Done once on 2026-12-15 (see [Decision Log](Decision-Log.md#tunnel-token-lesson-2026-12-15)).

1. Cloudflare dashboard → Zero Trust → Networks → Tunnels → `cooper-station` → Configure → **Refresh token** (or create a new tunnel and copy the Docker install snippet's token).
2. Store it without echo (hidden input, writes `.env.secrets` only, prints a character count):
   ```powershell
   .\scripts\set-cloudflare-tunnel-token.ps1
   ```
   (Clipboard variant, extracts the token from the `docker run … --token …` snippet: `python scripts/set-cloudflare-tunnel-token.py --target secret`. The script refuses anything but `.env.secrets`.)
3. Apply: `make tunnel-up` → expect `tunnel OK: cloudflared running, TUNNEL_TOKEN length …, N connection(s) registered`; exit code non-zero plus `ERROR:` lines otherwise.
4. Verify: `make check`; `make tunnel-check`; `curl -I https://cooperstation.stream/` → 200; `curl -I https://admin.cooperstation.stream/` → 302 to the Access login; Overseerr → 307 `/login`.
5. If the token was ever on a command line or in `PSReadLine` history, delete those history entries (`Clear-Host; (Get-PSReadLineOption).HistorySavePath`).
6. Old token is dead the moment the dashboard refreshes it; a running `cloudflared` with the old token drops until step 3.

### Other secrets

| Secret | Rotate where | Then |
|---|---|---|
| `WIREGUARD_PRIVATE_KEY` / `WIREGUARD_ADDRESSES` / `WIREGUARD_PRESHARED_KEY` | IVPN account -> WireGuard -> Configuration file generator (new key, tick quantum-resistant) | edit `.env.secrets` (do not echo), recreate `vpn`, then recreate `qbittorrent`, verify egress (see [Configuration § VPN](Configuration.md#vpn-gluetun)) |
| `OPENVPN_USER/PASSWORD` (legacy NordVPN fallback, unused on IVPN) | VPN account portal (service credentials) | only if switching back to `VPN_PROVIDER=nordvpn` / `VPN_PROTOCOL=openvpn` |
| `PROWLARR_AUTH_USERNAME/PASSWORD` | `.env.secrets` → `make buildarr-apply` | log in to Prowlarr with the new pair |
| `PROWLARR_API_KEY` / `RADARR_API_KEY` / `SONARR_API_KEY` / `BAZARR_API_KEY` | the app's Settings → General (regenerate), copy into `.env.secrets` | `make buildarr-apply`; `.\scripts\bazarr-apply.cmd` + restart Bazarr; note Overseerr has its own copies of the Radarr/Sonarr keys in its DB — update them in Overseerr → Settings → Services if regenerated |
| `QBITTORRENT_USERNAME/PASSWORD` | qBittorrent WebUI → Options → Web UI (changes the hash) | mirror in `.env.secrets`; `make buildarr-apply` |
| `OPENSUBTITLES_USERNAME/PASSWORD` | OpenSubtitles.com account | `.\scripts\set-opensubtitles-secret.cmd` → `.\scripts\bazarr-apply.cmd` → restart Bazarr |
| `PLEX_CLAIM` | `https://www.plex.tv/claim` (valid ~4 minutes) | only needed if the server is ever unclaimed again |
| `PLEX_ADMIN_TOKEN` | Plex account settings | `.\scripts\set-plex-admin-token.ps1` |

After any secret change: `make check` (presence only) and the service's own test (download-client test, indexer test, egress check).

## Secret hygiene checklist

- `.env.secrets` is in `.gitignore` (`**/*.env*`, `**/*.secrets*`); confirm it is untracked: `git check-ignore -v .env.secrets` → prints a match, and `git ls-files | Select-String 'env.secrets$'` → nothing.
- `.env.config` is tracked (`!.env.config` in `.gitignore`); only non-secret values. `make check` fails if `CLOUDFLARE_TUNNEL_TOKEN` has a value there.
- Config backups contain secrets (qBittorrent hash, Plex token, Overseerr API key, NPM keys, Bazarr/Arr API keys). Treat `config/` and its backups as sensitive; don't put them in a public cloud folder.
- The docs name keys, never values. Don't add example tokens that look real.
- `docker inspect` with `{{json .Labels}}` prints the compose project's env-file contents verbatim (secrets included). Use `docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' <c>` and filter for `KEY=` prefixes; never pipe raw env dumps into a log.

## Regular small jobs

| Job | When | How |
|---|---|---|
| `make check` | after any env or compose change | validates keys and interpolation without printing values |
| `make tunnel-check` | weekly / after any env change | read-only proof token interpolation is complete |
| `make site-check` | after editing `site/` | vhost assertions on `proxy` |
| Verify sync: `make buildarr-apply` is a no-op | monthly / after Arr UI experiments | output should show no changes |
| Re-apply user policy after DB restore | after restoring Overseerr | `.\scripts\overseerr-user-policy.ps1 -WhatIf` then write |
| Reference: removed-user report (not used) | optional | `.\scripts\overseerr-plex-users.ps1 -PlexUrl http://localhost:32400` (needs `PLEX_ADMIN_TOKEN`) — the chosen process is manual, see [User Management](User-Management.md#removal-checklist-manual-by-choice) |
| Stale TV purge (dry run) | weekly, or after any library change | `.\scripts\purge-stale-tv.ps1` - read-only report, see [Stale TV purge](#stale-tv-purge-dry-run-by-default) |

See the prioritized cadence in [Health Watch-List](Health-Watch-List.md).

## Stale TV purge (dry run by default)

Report, and optionally remove, TV **series** nobody has watched in N months. It is a plain PowerShell script (`scripts/purge-stale-tv.ps1`), not a service and not an LLM agent; no compose change, no new container, no new `.env.config` key. It is option B in [Storage-Management.md](Storage-Management.md) and stays a one-off dry-run checker if Maintainerr (option A) is chosen later. The storage decision there is still pending.

**What counts as stale (one decision per series)**

- No Plex watch record from any Plex account in the last `-Months` (default 3). The signal is Plex's own per-series `lastViewedAt` / `viewedLeafCount` plus the server watch history (`/status/sessions/history/all`) when Plex returns it. Overseerr requests are **not** watch data and are not used.
- Kinds reported: `never watched`, `fully watched, last <date>`, `partially watched, last <date>`.
- Always **kept**: titles in `scripts/purge-stale-tv.keep` (create it, one title per line, `#` comments) or with the Sonarr tag `tv-purge-keep`; anything playing now (Plex `/status/sessions`); anything added (series or any season) within `-GraceDays` (default 30); a series with a Sonarr-monitored season that has no files yet (airing / not yet downloaded); a download in the Sonarr queue; the N most recently watched candidates with `-MinSeriesKeep N`; anything Sonarr does not know about (deleted by hand - not the script's call).

**Run**

```powershell
.\scripts\purge-stale-tv.ps1                         # dry run: PURGE / KEEP table, changes nothing
.\scripts\purge-stale-tv.ps1 -Months 3 -GraceDays 30
.\scripts\purge-stale-tv.ps1 -Json                   # dry run; last line is JSON (for a scheduler or report)
.\scripts\purge-stale-tv.ps1 -Apply                  # remove every PURGE series via Sonarr
.\scripts\purge-stale-tv.ps1 -Apply -Only "Show A","Show B"   # remove only the approved titles
```

- Dry-run by default; nothing is deleted unless `-Apply` is passed. Read the dry run before the first `-Apply`.
- `-Apply` calls Sonarr's own `DELETE /api/v3/series/{id}?deleteFiles=true` (Sonarr updates its database and removes the files). The script never deletes files or folders itself.
- Removing the series from Sonarr means a later **Overseerr request re-adds and downloads it** (Overseerr auto-approves new requests under the user policy; a series removed here has no Sonarr record left to block it).
- Every applied decision is appended to `scripts/logs/purge-stale-tv.log` (`removed` / `FAILED` + title, year, last viewed, Sonarr id, path). Dry runs are not logged.
- Media paths are never hardcoded; they are read from the Sonarr/Plex APIs so the script keeps working when `MEDIA_ROOT` moves to `D:/media` or the NAS ([Storage](Storage.md)).
- Tokens: `SONARR_API_KEY` (already in `.env.secrets`) and `PLEX_LOCAL_TOKEN` - Plex's own server-local admin token from `config/plex/.../.LocalAdminToken`. Store it once, hidden input, never printed:

```powershell
.\scripts\set-plex-local-token.ps1          # -> PLEX_LOCAL_TOKEN in .env.secrets (.LocalAdminToken is per-install; re-run if Plex is re-installed)
.\scripts\set-plex-local-token.ps1 -Show    # only says present/absent
```

**Fixture tests (no services, no tokens, no deletions)**: `.\scripts\test-purge-stale-tv.ps1` builds a synthetic Plex + Sonarr library in `%TEMP%`, checks every keep rule, the `-Apply` / `-Only` / `-MinSeriesKeep` paths and that no KEEP show is ever deleted. Run it after editing the script. The live library was empty (0 Sonarr series, 0 Plex shows) when the script was written, so the first real dry run on populated media is still the true check.

**Optional schedule (not registered by default)**: Task Scheduler, weekly, report only. Register (works from a normal PowerShell prompt; use `-RunLevel Highest` only if Plex/Sonarr fail when the task runs) and remove:

```powershell
$d = 'C:\plex-server\ultimate-plex-stack'
$act = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$d\scripts\purge-stale-tv.ps1`" -Json *> `"$d\scripts\logs\purge-stale-tv-report.log`"" -WorkingDirectory $d
Register-ScheduledTask -TaskName 'PlexStack-PurgeStaleTV-Report' -Action $act -Trigger (New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At 03:30) -RunLevel Limited -Description 'Weekly stale-TV dry-run report'
schtasks /Query /TN "PlexStack-PurgeStaleTV-Report" /V /FO LIST          # inspect
schtasks /Delete /TN "PlexStack-PurgeStaleTV-Report" /F                 # unregister
```

For an auto-deleting schedule, change the argument to `... purge-stale-tv.ps1 -Apply` (same action/trigger, run weekly). Only do that after the user has approved the dry-run list. The summary is the `PURGE` / `KEEP` table on stdout (or the JSON last line with `-Json`); there is no notification hook yet.
