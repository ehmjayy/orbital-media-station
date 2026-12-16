# Future Work (not built yet)

Nothing on this page exists on the server today. When an item lands, move the outcome into the relevant topic doc and add a line to the [Decision Log](Decision-Log.md).

## Planned in the setup roadmap

| Item | Step | Notes |
|---|---|---|
| **NAS / media-root migration** | [16](../plans/setup/16-nas-migration.md), [17](../plans/setup/17-media-processing.md), [17.1](../plans/setup/17.1-tdarr-policy.md) | Move only `MEDIA_ROOT` to `D:/media` (Gargantua, 4 TB local disk) or the NAS; configs, downloads and transcode stay local. Step 16 is being redesigned in the Storage Management thread — wait for its plan. See [Storage § NAS migration](Storage.md#nas-migration-media-only) |
| **Tdarr media processing** | [17](../plans/setup/17-media-processing.md), [17.1](../plans/setup/17.1-tdarr-policy.md) | Container defined under `advanced`, paused. Policy, plugin stack and hardware checks (no GPU passthrough on this host → CPU or QSV only if available) |
| **First real end-to-end download** | [15](../plans/setup/15-system-verification.md) | Step 15 is partial: request → grab → VPN download verified on LAN; import → Plex → Overseerr *Available* awaits a real title |
| **Notifications** | Step 13 follow-up (deferred 2026-12-14) | Pick Discord webhook or SMTP; add notification agents in Radarr/Sonarr/Overseerr. `applicationUrl` is already set so Overseerr links will work |

## Open threads (separate from the docs)

| Topic | State | Where |
|---|---|---|
| **Storage management / TV auto-purge** | options researched, decision pending (engine choice: Maintainerr vs. script vs. manual; recycle-bin + min-free-space as safety base) | [Storage-Management.md](Storage-Management.md) |
| **VPN provider switch (IVPN)** | running in a separate thread; needs user-supplied IVPN credentials. Today's stack remains NordVPN OpenVPN — [Configuration § VPN](Configuration.md#vpn-gluetun) | — |
| **Bazarr subtitle providers** | Embedded Subtitles not enabled in the live config; OpenSubtitles.com free tier needs an API key; real subtitle download unproven | [Watch items](Health-Watch-List.md#watch-items-open-on-2026-12-16) |

## Optional ideas (not scheduled)

- **Tautulli** — watch analytics and per-user history (not in `docker-compose.yml`).
- **Recyclarr** — sync TRaSH quality profiles to Radarr/Sonarr.
- **Plex hardware transcoding** — needs GPU passthrough, not available on this Windows host as configured.
- **Uptime monitoring** (Uptime Kuma) and a log viewer (Dozzle) — not deployed; today's manual [Health Watch-List](Health-Watch-List.md) is the substitute.
- **Jellyfin/Emby, Calibre, Home Assistant, …** — upstream-template ideas only; none are planned for this server.

## Upstream-template services that are NOT part of this server

`advanced-compose.yml` (DonMcD) mentions NZBGet/Usenet, Readarr, Lidarr, Autobrr, Flaresolverr, Tautulli, Plex Meta Manager, Plex Auto Languages, Membarr, Wizarr, Recyclarr, Dozzle, Cross Seed, Unpackerr. None are in `docker-compose.yml`; don't document them as present.
