# Health Watch-List — what to look at

Prioritized for a single maintainer. The **weekly** list is ~5 minutes on the host; the **monthly** list includes the updates. Anything marked ⚠ has bitten this stack before. Commands assume `C:\plex-server\orbital-media-station` in PowerShell. "Watch" items at the bottom are things that are currently **broken or unproven** and should be checked first.

## At a glance (the 5-minute weekly pass)

| # | Check | Healthy looks like | If not |
|---|---|---|---|
| 1 | `docker ps --format "table {{.Names}}\t{{.Status}}"` + `Get-Process "Plex Media Server"` | 9 core + `site` + `cloudflared` + `flaresolverr` `Up`; `vpn`, `maintainerr`, and `site` `(healthy)`; native Windows `Plex Media Server` running | [Troubleshooting](Troubleshooting.md) |
| 2 | `curl.exe -s -o NUL -m 10 -w "%{http_code}" https://cooperstation.stream/` and `…/overseerr.cooperstation.stream/` | `200` and `307` | [§ Tunnel down](Troubleshooting.md#tunnel-and-public-edge) |
| 3 | `docker exec vpn wget -qO- https://ipinfo.io/ip` | a VPN exit IP, not the home WAN IP | [§ VPN](Troubleshooting.md#vpn-qbittorrent-downloads) |
| 4 | `docker logs --since 24h cloudflared 2>&1 \| Select-String "Registered tunnel connection"` | a few lines (one per connector, several per day is normal) | `make tunnel-up` |
| 5 | Disk: `Get-PSDrive C \| Select-Object @{n='FreeGB';e={[math]::Round($_.Free/1GB,1)}}` | > 15% free on C: | free space or move media ([Storage](Storage.md)) |

## Weekly

- [ ] **Container health** — `docker ps -a --format "table {{.Names}}\t{{.Status}}"`. Expected: `vpn` (healthy), `maintainerr` (healthy), `site` (healthy), `plex`, `radarr`, `sonarr`, `prowlarr`, `bazarr`, `overseerr`, `npm`, `qbittorrent`, `cloudflared` Up. Exited leftovers `buildarr` (exit 2) / `bazarr-config` (exit 127) / `tdarr` (exit 137) are harmless — remove them with `docker rm buildarr bazarr-config tdarr` if they clutter the list.
- [ ] **VPN egress** — `docker exec vpn wget -qO- https://ipinfo.io/ip` returns the provider IP and `docker inspect -f '{{.State.Health.Status}}' vpn` says `healthy`. If it returns the home WAN IP or a wrong country, see [VPN](Troubleshooting.md#vpn-qbittorrent-downloads). Also glance at `docker logs --since 24h vpn | Select-String -Pattern "Tunnel is up|public IP|Server country|Reconnecting|fatal"`.
- [ ] **Tunnel** — `make tunnel-check` (read-only, exits non-zero on any gap). Then `curl -I https://cooperstation.stream/` → 200, `curl -I https://admin.cooperstation.stream/` → 302 to the Access login, `curl -I https://overseerr.cooperstation.stream/login` → 200. Log check: `docker logs --since 24h cloudflared 2>&1 | Select-String -Pattern "Registered tunnel connection|ERR|WRN"` — occasional `Retrying connection`/`Connection terminated` lines followed by a new `Registered tunnel connection` are normal QUIC churn; a steady stream of `ERR` or no registrations in 24 h is not.
- [ ] **Downloads actually flowing** — qBittorrent (`http://localhost:8080`, or `https://qbittorrent.cooperstation.stream` through Access): any stalled/errored torrents? Import history in Radarr/Sonarr (Activity → History) shows recent *Moved* entries after a request is fulfilled.
- [ ] **Indexers** — Prowlarr → Indexers → **Test All** (or `GET http://localhost:9696/api/v1/indexer` and check `enable`). Public indexers (TPB, LimeTorrents, YTS) come and go; a failed test on one is not fatal if the others pass. Prowlarr → Apps shows Radarr/Sonarr last-sync OK.
- [ ] **Plex remote access** — from the Plex UI *Settings → Remote Access*: "Fully accessible outside your network", or open `https://app.plex.tv/desktop` from outside the house (a phone on cellular) and play something. Plex's remote access is independent of Cloudflare; a red indicator here is not caused by the tunnel.
- [ ] **Access logins** — Cloudflare Zero Trust → Logs → **Access** (or `https://<team>.cloudflareaccess.com` logs): only expected Google account logins; no unexpected emails or repeated denials. Optionally check Overseerr → Settings → Users is still just the invited people.
- [ ] **Disk** — `Get-PSDrive C,D | Select-Object Name,@{n='FreeGB';e={[math]::Round($_.Free/1GB,1)}}`; `docker system df`; `D:/media/downloads` and `config/plex/` sizes (Storage § What grows). C: below ~50 GB free affects Docker and Plex metadata; D: holds the library + seeding copies.

## Monthly

- [ ] **Updates** — [Maintenance § Updates](Maintenance.md#updates): pull images, recreate group by group, run the smoke checks. Record versions (`docker ps --format "{{.Names}} {{.Image}} {{.Status}}"`).
- [ ] **Config backup** — run the `robocopy` from [Maintenance § Backups](Maintenance.md#backups) to `D:\backup\plex-config\<date>`; confirm the Arr built-in zips in `config/{radarr,sonarr,prowlarr}/Backups/scheduled` are recent and `config/bazarr/backup` has a weekly one. Check that `.env.secrets` has an offline copy in the password manager.
- [ ] **Configuration drift** — run `make drift` (or `.\scripts\drift.cmd`; add `--strict` before host migrations to fail on unmanaged UI-added indexers, rules, categories, libraries, or Cloudflare entries). Exit `0` = in sync, `2` = drift detected, `1` = error. To promote UI changes back into Git, run `make export` (or `python scripts/bootstrap.py export <buildarr|prowlarr|radarr|sonarr|maintainerr|edge>`) and merge the redacted snippet into the tracked manifest; otherwise run `make apply` to let Git win.
- [ ] **Secret age / expiry watch** — inventory in `.env.secrets` (names only): `Select-String -Path .env.secrets -Pattern '^\s*[A-Z_]+=' | % { ($_.Line -split '=')[0] }`. Things that can go stale: the IVPN WireGuard keys (regenerate in the IVPN account area — an old key just stops connecting), legacy NordVPN service credentials if ever switched back, OpenSubtitles.com free-tier credentials and the 5-downloads/day quota, Prowlarr/Arr API keys after anyone regenerates them in a UI, the Cloudflare Tunnel token after a dashboard "Refresh token", `PLEX_CLAIM` (only matters if re-claiming). No automatic expiry for any of them — know when you last changed each.
- [ ] **VPN region / exit country** — `docker exec vpn wget -qO- https://ipinfo.io/country` → `CH` (IVPN Zurich pool). Rotate provider or re-check if it flaps (`docker logs vpn` shows reconnects).
- [ ] **Subtitle pipeline** — Bazarr → providers showing throttled/unauthorized? OpenSubtitles.com free tier throttles after 5 downloads/day — expected. Confirm Bazarr → Radarr/Sonarr badges are `LIVE` and the language profile exists.
- [ ] **Plex maintenance** — Plex → Settings → Manage → Troubleshooting → *Optimize Database* occasionally; check *Alerts* and *Console* for warnings; confirm the library grows as expected. Clear `transcode/` if anything is left there.
- [ ] **Docker Desktop storage** — `docker system df`; prune dangling images (`docker image prune`), old build cache (`docker builder prune`) if C: is tight. Do **not** run `docker system prune -a --volumes` (removes the `transcode` volume and the `proxy` network).
- [ ] **`PROWLARR_API_KEY`, `RADARR_API_KEY`, `SONARR_API_KEY`, `BAZARR_API_KEY` still match the apps** — each arr's `config.xml` `<ApiKey>` equals the value in `.env.secrets` (names only, compare inside the shell without printing). If mismatched: `make buildarr-apply` fails with 401 → update `.env.secrets` from the app's Settings → General.

## Daily-ish / background items (no action unless alerting)

| Item | Mechanism | What "bad" looks like |
|---|---|---|
| Automatic backup of Bazarr | weekly, `config/bazarr/backup` | no new zip in 8 days |
| Arr scheduled backups | daily | no new zip in `Backups/scheduled` in 2 days → check System → Backups in that app |
| Plex online key | Plex refreshes `PlexOnlineToken` | *Account* errors in Plex → sign out/in |

### Optional scheduled drift check (opt-in)

Not registered automatically by `make apply`. To run a weekly read-only drift check on Windows Task Scheduler (logging JSON output under `C:\plex-server\orbital-media-station\config\site\drift-last.json`, gitignored, no secrets):

```powershell
$action = New-ScheduledTaskAction -Execute 'python.exe' `
  -Argument 'scripts\bootstrap.py drift --json' `
  -WorkingDirectory 'C:\plex-server\orbital-media-station'
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At 04:00
Register-ScheduledTask -TaskName 'CooperStation-DriftCheck' -Action $action -Trigger $trigger
```

On Linux/macOS (`crontab -e`, Sunday 04:00):

```cron
0 4 * * 0 cd /path/to/orbital-media-station && python3 scripts/bootstrap.py drift --json > /tmp/cooper-drift.json 2>&1
```

## Watch items (open on 2026-12-16)

1. ~~**Bazarr `enabled_providers` = `[opensubtitlescom]` only**~~ — **Resolved 2026-12-17**: the provider name in Bazarr is `embeddedsubtitles` (not `embedsubtitles`), and Bazarr embeds its own OpenSubtitles.com consumer API key in code (no `api_key` setting in `config.yaml`). Fixed in `scripts/bazarr-apply.py` / `.ps1`; `enabled_providers` now persists across restarts as `[embeddedsubtitles, opensubtitlescom]`. *(Subtitle download on a real missing-subtitle movie is still pending live observation.)*
2. ~~**`make bazarr-apply` container path**~~ — **Resolved 2026-12-17**: `bazarr-config.sh` now delegates to `scripts/bazarr-apply.py` (Python stdlib, no `curl` needed in `python:3.11-alpine`); both `make bazarr-apply` and `.\scripts\bazarr-apply.ps1` / `make apply` verified working on this host.
3. ~~**Storage management / Maintainerr**~~ — **Resolved 2026-12-17**: `maintainerr.yml` + `scripts/maintainerr-apply.py` (`make maintainerr-apply` / `make maintainerr-check` / `make apply`) now declaratively wire Maintainerr to Plex (`PLEX_ADMIN_TOKEN`), Radarr (`maintainerr-keep`), Sonarr (`maintainerr-keep`), and Overseerr, disable telemetry, set `applicationUrl`, and enforce active Leaving Soon retention rules (14d grace period → `UNMONITOR_DELETE_ALL` on Movies > 180d unwatched and `UNMONITOR_DELETE_EXISTING` on TV Seasons > 90d unwatched → 14d `/media/.trash`). (IVPN provider switch landed 2026-12-16: IVPN WireGuard Zurich, kill switch verified, Flow 720p end-to-end proved - see [Configuration § VPN](Configuration.md#vpn-gluetun).)
4. **Notifications** — deferred; nothing notifies you of failures. This watch-list is the substitute.
5. **Plex remote access** — configured via Plex (`PublishServerOnPlexOnlineKey=1`, `ManualPortMappingMode=1`, `ManualPortMappingPort=32400`, `customConnections=http://192.168.1.124:32400`) with TCP `32400` forwarded through Quantum Fiber C5500XK (`192.168.0.1` → `192.168.0.2:32400`) and Netgear Orbi RBRE960 (`192.168.1.1` → `192.168.1.124:32400`); external HTTPS reachability verified 2026-12-16.
6. ~~**Container log growth**~~ — **Resolved 2026-12-17**: added the `x-logging` YAML anchor (`driver: json-file`, `max-size: "10m"`, `max-file: "3"`) across all services in `docker-compose.yml` and recreated running containers so rotation is active (capped at 30 MB per container).
7. **Unused leftovers** — containers `buildarr`, `bazarr-config`, `tdarr` (exit codes only), `config/nzbget/` (empty), `downloads/complete`, `downloads/incomplete`, and the untracked `gluetun-readme.md` in the repo root. Clean up only with the owner's OK; not touched by the docs work.
