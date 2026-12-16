# Health Watch-List — what to look at

Prioritized for a single maintainer. The **weekly** list is ~5 minutes on the host; the **monthly** list includes the updates. Anything marked ⚠ has bitten this stack before. Commands assume `C:\plex-server\ultimate-plex-stack` in PowerShell. "Watch" items at the bottom are things that are currently **broken or unproven** and should be checked first.

## At a glance (the 5-minute weekly pass)

| # | Check | Healthy looks like | If not |
|---|---|---|---|
| 1 | `docker ps --format "table {{.Names}}\t{{.Status}}"` | 9 core + `site` + `cloudflared` `Up`; `vpn` and `site` say `(healthy)` | [Troubleshooting](Troubleshooting.md) |
| 2 | `curl.exe -s -o NUL -m 10 -w "%{http_code}" https://cooperstation.stream/` and `…/overseerr.cooperstation.stream/` | `200` and `307` | [§ Tunnel down](Troubleshooting.md#tunnel-and-public-edge) |
| 3 | `docker exec vpn wget -qO- https://ipinfo.io/ip` | a VPN exit IP, not the home WAN IP | [§ VPN](Troubleshooting.md#vpn-qbittorrent-downloads) |
| 4 | `docker logs --since 24h cloudflared 2>&1 \| Select-String "Registered tunnel connection"` | a few lines (one per connector, several per day is normal) | `make tunnel-up` |
| 5 | Disk: `Get-PSDrive C \| Select-Object @{n='FreeGB';e={[math]::Round($_.Free/1GB,1)}}` | > 15% free on C: | free space or move media ([Storage](Storage.md)) |

## Weekly

- [ ] **Container health** — `docker ps -a --format "table {{.Names}}\t{{.Status}}"`. Expected: `vpn` (healthy), `site` (healthy), `plex`, `radarr`, `sonarr`, `prowlarr`, `bazarr`, `overseerr`, `npm`, `qbittorrent`, `cloudflared` Up. Exited leftovers `buildarr` (exit 2) / `bazarr-config` (exit 127) / `tdarr` (exit 137) are harmless — remove them with `docker rm buildarr bazarr-config tdarr` if they clutter the list.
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
- [ ] **Configuration drift** — `make buildarr-apply` must be a no-op (no changes reported). A change here means someone edited the Arrs/Prowlarr in a UI; either move the change into `buildarr.yml` or let the YAML win. Then `.\scripts\bazarr-apply.cmd` (it should print the same values) and `.\scripts\overseerr-user-policy.ps1 -WhatIf` (expect "no changes").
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

## Watch items (open on 2026-12-16)

1. ⚠ **Bazarr `enabled_providers` = `[opensubtitlescom]` only** — Embedded Subtitles is **not** enabled in the running config even though both appliers send it. Also `use_opensubtitlescom` reads empty via the API, and the OpenSubtitles.com free tier requires an API key that is not an env key here. To fix: enable *Embedded Subtitles* and *OpenSubtitles.com* in Bazarr → Settings → Providers (add the OpenSubtitles.com API key from your OpenSubtitles.com account → API consumers), re-run `.\scripts\bazarr-apply.cmd`, restart Bazarr, and verify `enabled_providers` is a flat list with both names. Subtitle download has not been proven with a real missing-subtitle movie yet.
2. **`make buildarr-apply` / `make bazarr-apply` execution on this host** — `make check` runs fine; the two `run --rm` targets invoke `docker compose … run` through `cmd.exe` + Git Bash and were left untested in this audit. `scripts\bazarr-apply.ps1` is the proven Windows path. If `make buildarr-apply` fails on path/flag mangling, run the underlying command directly: `docker compose --env-file .env.config --profile advanced run --rm buildarr`.
3. **Storage management / TV auto-purge** — the dry-run purge script + runbook landed (`33e75a7`, see [Maintenance § Stale TV purge](Maintenance.md#stale-tv-purge-dry-run-by-default)); `-Apply` and a scheduled run are still pending, and the storage engine choice is still pending in the Storage Management Design thread. When the engine lands, update [Storage](Storage.md) and the [Decision Log](Decision-Log.md). (IVPN provider switch landed 2026-12-16: IVPN WireGuard Zurich, kill switch verified, Flow 720p end-to-end proved - see [Configuration § VPN](Configuration.md#vpn-gluetun).)
4. **Notifications** — deferred; nothing notifies you of failures. This watch-list is the substitute.
5. **Plex remote access** — configured via Plex (`PublishServerOnPlexOnlineKey=1`, `ManualPortMappingMode=1`, `ManualPortMappingPort=32400`, `customConnections=http://192.168.1.124:32400`) with TCP `32400` forwarded through Quantum Fiber C5500XK (`192.168.0.1` → `192.168.0.2:32400`) and Netgear Orbi RBRE960 (`192.168.1.1` → `192.168.1.124:32400`); external HTTPS reachability verified 2026-12-16.
6. **Container log growth** — no `max-size` log-opts configured for this compose project; long-lived containers accumulate `json-file` logs under Docker's data root. Check `(Get-ChildItem "$env:LOCALAPPDATA\Docker\wsl" -Recurse -Filter *-json.log -ErrorAction SilentlyContinue | Sort-Object Length -Descending | Select-Object -First 5 FullName,@{n='MB';e={[math]::Round($_.Length/1MB,1)}})`, and add a Docker Desktop `daemon.json` log-opts default if it grows.
7. **Unused leftovers** — containers `buildarr`, `bazarr-config`, `tdarr` (exit codes only), `config/nzbget/` (empty), `downloads/complete`, `downloads/incomplete`, and the untracked `gluetun-readme.md` in the repo root. Clean up only with the owner's OK; not touched by the docs work.
