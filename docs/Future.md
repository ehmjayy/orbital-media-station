# Future Work (not built yet)

Nothing on this page exists on the server today. When an item lands, move the outcome into the relevant topic doc and add a line to the [Decision Log](Decision-Log.md).

## Planned in the setup roadmap

| Item | Step | Notes |
|---|---|---|
| **NAS / media-root migration** | [16](../plans/setup/16-nas-migration.md), [17](../plans/setup/17-media-processing.md), [17.1](../plans/setup/17.1-tdarr-policy.md) | **Done for `D:` on 2026-12-16** — `MEDIA_ROOT` + `DOWNLOAD_ROOT` live on `D:/media` (Gargantua). Remaining: import the pre-stack `shows/`/`movies` library into Radarr/Sonarr, and repeat the same cutover if a bigger disk or NAS replaces `D:`. Configs and transcode stay on `C:`. See [Storage § Moving the data drive](Storage.md#moving-the-data-drive-cutover-done-2026-12-16-repeat-for-a-bigger-disk-or-nas) |
| **Tdarr media processing** | [17](../plans/setup/17-media-processing.md), [17.1](../plans/setup/17.1-tdarr-policy.md) | Container defined under `advanced`, paused. Policy, plugin stack and hardware checks (no GPU passthrough on this host → CPU or QSV only if available) |
| **Notifications** | Step 13 follow-up (deferred 2026-12-14) | Pick Discord webhook or SMTP; add notification agents in Radarr/Sonarr/Overseerr. `applicationUrl` is already set so Overseerr links will work |

## Open threads (separate from the docs)

| Topic | State | Where |
|---|---|---|
| **Storage management / TV auto-purge** | options researched, decision pending (engine choice: Maintainerr vs. script vs. manual; recycle-bin + min-free-space as safety base) | [Storage-Management.md](Storage-Management.md) |
| **Bazarr subtitle providers** | Embedded Subtitles not enabled in the live config; OpenSubtitles.com free tier needs an API key; real subtitle download unproven | [Watch items](Health-Watch-List.md#watch-items-open-on-2026-12-16) |

## Optional ideas (not scheduled)

- **Tautulli** — watch analytics and per-user history (not in `docker-compose.yml`).
- **Recyclarr** — sync TRaSH quality profiles to Radarr/Sonarr.
- **Plex hardware transcoding** — needs GPU passthrough, not available on this Windows host as configured.
- **Uptime monitoring** (Uptime Kuma) and a log viewer (Dozzle) — not deployed; today's manual [Health Watch-List](Health-Watch-List.md) is the substitute.
- **Jellyfin/Emby, Calibre, Home Assistant, …** — upstream-template ideas only; none are planned for this server.

## Upstream-template services that are NOT part of this server

`advanced-compose.yml` (DonMcD) mentions NZBGet/Usenet, Readarr, Lidarr, Autobrr, Flaresolverr, Tautulli, Plex Meta Manager, Plex Auto Languages, Membarr, Wizarr, Recyclarr, Dozzle, Cross Seed, Unpackerr. None are in `docker-compose.yml`; don't document them as present.
