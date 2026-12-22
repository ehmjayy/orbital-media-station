# Storage Management

Status: **Option A (Maintainerr) chosen and deployed** (2026-12-16), plus Radarr/Sonarr 14-day Recycle Bin, Unmonitor Deleted Movies/Episodes, and Minimum Free Space (10000 MB) applied via Buildarr. The standalone TV stale-purge script (`scripts/purge-stale-tv.ps1`) was retired in favor of Maintainerr rules.

## Implemented setup

- **Safety base (`buildarr.yml`, applied to Radarr + Sonarr):**
  - `recycling_bin`: `/media/.trash` (`D:/media/.trash` on host, same NTFS filesystem so deletes are instant moves)
  - `recycling_bin_cleanup`: `14` days
  - `unmonitor_deleted_movies` / `unmonitor_deleted_episodes`: `true`
  - `minimum_free_space`: `10000` MB (10 GB import brake)
- **Engine (`docker-compose.yml`):** `maintainerr` (`ghcr.io/maintainerr/maintainerr:latest`), core service on `proxy`, `user: "${PUID}:${PGID}"`, data in `${CONFIG_ROOT}/maintainerr:/opt/data`, host port bound to `127.0.0.1:6246:6246` only. Exposed externally only via `https://maintainerr.cooperstation.stream` behind Cloudflare Access (Google, single email, 24 h).
- **TV & movie purge rules:** handled inside Maintainerr (unwatched > N months + Leaving Soon collection grace period), replacing `scripts/purge-stale-tv.ps1` and any Task Scheduler job.
- **Cloudflare Tunnel & Access:** `maintainerr.cooperstation.stream` → `http://maintainerr:6246` added to `cooper-station` tunnel routes, gated by Access app `Cooper Station - maintainerr` (`Cooper Station admins (Google)` allow policy, Google-only auto-redirect, 24 h session; verified `302` to Cloudflare Access).
- **Config-as-code (`maintainerr.yml` + `scripts/maintainerr-apply.py`):** Declaratively configures general settings (`applicationUrl: https://maintainerr.cooperstation.stream`, `telemetryEnabled: false`), Plex (`plex:32400` via `PLEX_ADMIN_TOKEN`), Radarr (`http://radarr:7878`, exclusion tag `maintainerr-keep`), Sonarr (`http://sonarr:8989`, exclusion tag `maintainerr-keep`), Overseerr (`http://overseerr:5055`), and active retention rules (`deleteAfterDays: 14`, `forceSeerr: true`, `listExclusions: false`, Plex `visibleOnHome` / `visibleOnRecommended: true`):
  - **Movies (`Leaving Soon - Unwatched Movies`):** `arrAction: UNMONITOR_DELETE_ALL` (`1`) — added > 180 days and (never watched or `lastViewedAt` > 180 days), excluding Plex watchlisted items (`Plex.watchlist_isWatchlisted == false`).
  - **TV Seasons (`Leaving Soon - Unwatched TV Seasons`):** `arrAction: UNMONITOR_DELETE_EXISTING` (`2`) — added > 90 days and (never watched or `sw_lastWatched` > 90 days), excluding Plex watchlisted shows (`Plex.watchlist_isWatchlisted == false`).
  - Apply via `make maintainerr-apply` (or `make apply`); check drift via `make maintainerr-check` (`--dry-run --check`). Deletes route through Radarr/Sonarr into `/media/.trash` (14-day retention) before permanent removal.

## Problem

Grow the Plex library and free space "when necessary". There is no watch tracking beyond
Plex itself (Overseerr requests are not watch data). Media root is `MEDIA_ROOT=D:/media`
(`Gargantua`, ~770 GB of which is the pre-stack library) and has sat there since 2026-12-16, so anything
built must follow `MEDIA_ROOT`, not hardcode a path.

## Options

| Tool | What it is for | "Not watched" detection | Deletes or unmonitors | Effort in this stack | Safety | Upkeep |
|---|---|---|---|---|---|---|
| **Plex built-in "Delete episodes after playing" / "Keep"** | Per-show auto-delete of *played* episodes (day / week / month) and max unwatched count | Plex **server admin account only**, played state | Deletes the file (Plex trash only, no file recovery) | Zero: per-show Advanced setting in Plex | None: no exclusions, no grace period, admin-only trigger; forum reports of surprises | None, but does not do movies, unwatched-forever, or other users' plays |
| **Radarr / Sonarr native** | Media management: *Unmonitor Deleted Movies/Episodes*, *Recycle Bin* + cleanup days, *Minimum Free Space* (import block), root-folder free-space display | None (no watch data) | Only unmonitors on external delete; never deletes on its own | Buildarr can set these (media_management block in buildarr.yml) | Recycle bin = undo window; min free space = brake | None; not a storage manager by itself, but the **safety base** for any other tool |
| **Tautulli** | Watch analytics (per user, per item, history) + custom notification scripts | Real per-user history, richer than Plex's flag | Only through scripts you write/import (JBOPS etc.) | New service + Plex token + script maintenance | Depends entirely on script; no built-in dry-run | Medium: you own the scripts |
| **Maintainerr** (v3.34) | Rule engine over Plex + *arr + Seerr: build collections, hold N days, then act | Plex `lastViewedAt` per item (any user), "never watched", added date, watch counts; optional Tautulli | Delete from Radarr/Sonarr (or unmonitor, or unmonitor+delete files); clears Seerr requests | New service (1 container, ~100-200 MB, SQLite in `/opt/data`), Plex admin login, Radarr/Sonarr/Seerr URLs+keys, optional media mount for leftover-folder cleanup | Collection grace period, "Leaving soon" shelf, per-item/global exclusions, manual trigger, Test Media, skips items in Plex trash, defers items being streamed; **no true dry-run switch** | Low-medium: UI rules, runs every 8 h; **no login - must stay LAN-only or sit behind Cloudflare Access**; stores keys unencrypted in its DB |
| **Janitorr** | Same idea, config-file driven (YAML) | Grab history age by default; Jellyfin/Emby stats only (no Plex watch data) | Deletes via *arr | New service + YAML + keys | Dry-run on by default, `janitorr_keep` tag | Not a fit: author points Plex users to Maintainerr; no Plex watch source |
| **Decluttarr** | Download-queue cleanup: stalled/slow/failed/orphaned/unmonitored downloads, seed cleanup | Not watch-based | Deletes downloads from the queue (not the library) | New service + *arr keys + qBittorrent | Dry-run mode, blocklist, keep tags | Not a storage manager; useful only for queue hygiene |
| **Recyclarr** | Syncs TRaSH quality profiles/custom formats to Radarr/Sonarr | n/a | Nothing deleted | CLI/one-shot container | `--preview` sync preview | **Not a storage tool**; only indirectly relevant (quality size limits) |
| **Deleterr / Librariarr / Prunarr / JBOPS scripts** | Community watch-based cleaners (need Tautulli or their own history) | Tautulli/Plex | Delete via *arr | Extra service or scripts + keys | Varies; Deleterr/Librariarr have dry-run | Smaller projects, more moving parts than Maintainerr for the same job |
| **Tdarr** (already in compose, `advanced`) | Transcode/re-encode to save space (HEVC, audio cleanup) + health checks; Flow has a *Delete File* plugin | None built-in (no watch awareness) | Deletes/replaces files through flows | Already defined; needs policy (Step 17.1) and hardware checks | Flows can delete; needs pilot on copies | Medium; the **space-saver** (shrink files) rather than the **space-reclaimer** (remove things) |
| **NAS / filesystem** | ZFS/Btrfs datasets, quotas, snapshots with retention | None (no media awareness) | No automatic media retention on mainstream NAS UIs | Depends on Gargantua (not yet identified) | Snapshots keep deleted blocks until they expire - can *hold* space, not free it | Low once known; decide at Phase 5 |

Sources: Plex Library settings (support.plex.tv/articles/200289526-library), Plex DVR "Keep / Delete
episodes after watching" (support.plex.tv/articles/226074728-setting-up-recordings), Radarr settings
(wiki.servarr.com/radarr/settings), Sonarr settings (wiki.servarr.com/en/sonarr/settings), Maintainerr
docs (docs.maintainerr.info: installation, rules, collections, security), Janitorr README
(github.com/Schaka/janitorr), Decluttarr README (github.com/ManiMatter/decluttarr), Recyclarr README
(github.com/recyclarr/recyclarr), Tautulli custom scripts (docs.tautulli.com/custom-scripts), Tdarr
Delete File plugin (docs.tdarr.io), Deleterr (github.com/rfsbraz/deleterr), Librariarr
(librariarr.dev), TrueNAS/Synology snapshot retention docs.

## Fit with the TV auto-purge thread

Both threads would use the same signal (Plex last-watched per show/season). Build the storage layer once:
the TV purge should be a **rule inside the chosen engine**, not a second script. If Maintainerr is chosen,
the TV purge is a season-rule group ("unwatched > N months" + "action after days"), the storage side adds
movie rules and the disk check.

## Recommended path (awaiting sign-off)

1. **Now, manual + cheap:** a read-only disk report script (`scripts/storage-status.ps1`) that prints free
   space for the drive behind `MEDIA_ROOT`, downloads, and Plex config, plus the biggest media folders. No
   service, no keys. The existing Overseerr "requests" view and Radarr/Sonarr root-folder free-space
   readouts stay the quickest manual checks.
2. **Safety base in Radarr/Sonarr (code):** enable Recycle Bin (e.g. `MEDIA_ROOT/.recycle`, 14 days) and
   Minimum Free Space in `buildarr.yml`, so every delete below is recoverable and imports stop before a
   full disk.
3. **Engine (pick one):**
   - **A. Maintainerr (recommended if automation is wanted):** new optional `storage` compose profile (or
     plain service) on the `proxy` network, no published port, reachable only through Cloudflare Access
     like the other admin hosts; needs Plex admin sign-in once, Radarr/Sonarr/Overseerr URLs + existing
     keys from `.env.secrets`. Rules start in "collection only" / long grace period; pilot one movie rule
     first. Cost: one more container to keep updated, and a third-party app holding keys.
   - **B. Script only (no new service):** PowerShell/Python run on demand (or Task Scheduler) using Plex
     + Radarr/Sonarr APIs, dry-run by default, Recycle Bin for undo. Cheapest in moving parts; you own it.
   - **C. Tdarr flow (space saving, not deletion):** revisit with Step 17.1 - re-encode to shrink files,
     not to remove titles.
4. **TV purge:** built as option B (`scripts/purge-stale-tv.ps1`, see above). If Maintainerr (A) is
   chosen later, that script stays a dry-run checker and the same rule moves into Maintainerr.

## Decision (2026-12-16)

- **Engine:** Option A (**Maintainerr**) behind Cloudflare Access (`maintainerr.cooperstation.stream`), replacing `scripts/purge-stale-tv.ps1`.
- **Safety base:** 14-day Recycle Bin (`D:/media/.trash`), Unmonitor Deleted Movies/Episodes enabled, Minimum Free Space 10000 MB.

## Manual removal procedures (`scripts/remove-media.py`)

Self-service deletion is **not** built into the public landing page (no custom Plex OAuth/session surface). Use [`scripts/remove-media.py`](../scripts/remove-media.py) (stdlib-only, **dry-run by default**, never prints secrets, mutates only with `--apply`) for both manual workflows:

```powershell
# List stuck / non-AVAILABLE Overseerr requests with Arr queue status
python scripts/remove-media.py --list-stuck

# Procedure A: cancel an incomplete or non-started request (refunds quota)
python scripts/remove-media.py --mode request-only --request-id <ID>          # dry-run
python scripts/remove-media.py --mode request-only --request-id <ID> --apply  # execute

# Procedure B: comprehensively remove library content (ask user first!)
python scripts/remove-media.py --mode full --title "<Title>"                  # dry-run
python scripts/remove-media.py --mode full --title "<Title>" --apply          # execute
```

Optional flags: `--type movie|tv`, `--year YYYY`, `--tmdb ID`, `--tvdb ID`, `--user <name>`, `--season N` (repeatable), `--blocklist`, `--keep-unmonitored`, `--allow-partial-tv`, `--json`.

### Procedure A — Cancel / remove an incomplete or non-started request (`--mode request-only`)

Use when a user requested a movie or TV season that never started or got stuck downloading and wants their rolling Overseerr quota slot back (without touching completed downloads).

1. **Completed-download safety stop:** Refuse if a movie is `AVAILABLE` (`5`) in Overseerr, `hasFile=true` in Radarr, or already present in Plex (catches lagging Overseerr scans). For TV, refuse if **any** requested season is `AVAILABLE` or has `episodeFileCount > 0` in Sonarr; pass `--allow-partial-tv` only when intentionally cancelling the un-downloaded season(s) of a mixed request (note: deleting an Overseerr request that spans completed + incomplete seasons refunds *all* seasons in that request).
2. **Multi-user / shared-title check:** Check all active Overseerr requests for the same `tmdbId`/`tvdbId`. If another user also has an active request for the movie (or overlapping season), delete **only** the target user's request (`--request-id` or `--user`) and leave Radarr/Sonarr/qBittorrent and the Overseerr media record intact.
3. **Order of operations (when no other requester wants it):**
   1. Remove matching Radarr/Sonarr queue item(s) (`DELETE /api/v3/queue/{id}?removeFromClient=true&blocklist={true|false}&skipRedownload=true`; use `--blocklist` for dead/bad releases) and delete any leftover **incomplete** qBittorrent torrent (`progress < 1.0`, or `missingFiles`/`error`) matching the queue `downloadId` hash with `deleteFiles=true`. Never delete a 100% completed seeding torrent in `request-only` mode.
   2. Delete the Overseerr request (`DELETE /api/v1/request/{id}`), which immediately refunds the rolling quota slot (`GET /api/v1/user/{id}/quota` before/after).
   3. Delete the orphaned Overseerr media record (`DELETE /api/v1/media/{id}`) **only** when no other requests remain, media status is not `PARTIALLY_AVAILABLE`/`AVAILABLE`, and zero files exist on disk/Plex.
   4. Clean up Radarr/Sonarr with **`deleteFiles=false`**: delete a zero-file movie/series (or unmonitor it with `--keep-unmonitored`); for a TV series that has files in other seasons, only **unmonitor** the cancelled un-downloaded season(s).

### Procedure B — Comprehensively remove library content (`--mode full`)

Destructive workflow: **always run dry-run first and get explicit user confirmation before `--apply`**.

1. **Pre-stack / Plex-only guard:** If an item exists in Plex but **not** in Radarr/Sonarr, the script prints the exact Plex file path(s) and stops rather than deleting files outside the 14-day `/media/.trash` Recycle Bin.
2. **Order of operations (prevents ghost re-downloads and stale UI records):**
   1. Remove matching Radarr/Sonarr queue item(s) (`removeFromClient=true`, `skipRedownload=true`, optional `--blocklist`) and any remaining matched qBittorrent torrent(s) with `deleteFiles=true` (`/downloads` payload only — hardlinked library entries stay separate).
   2. Delete matching Overseerr request(s) (`DELETE /api/v1/request/{id}`, refunding quota if still inside the rolling window). For a whole movie/series removal, also delete the Overseerr media record (`DELETE /api/v1/media/{id}`) so it resets cleanly to unrequested. For a single-season TV removal (`--season N`), only delete requests covering solely those season(s) and leave multi-season requests/media record intact.
   3. Delete via Radarr/Sonarr so files move to **`/media/.trash` (14-day Recycle Bin)**:
      - Movie: `DELETE /api/v3/movie/{id}?deleteFiles=true&addImportExclusion=false`
      - Whole TV series: `DELETE /api/v3/series/{id}?deleteFiles=true&addImportListExclusion=false`
      - Single TV season (`--season N`): unmonitor season(s) and delete each episode file via `DELETE /api/v3/episodefile/{fileId}`.
   4. Remove matching Maintainerr collection entries (`DELETE /api/collections/media?mediaId=<ratingKey>&collectionId=<id>`) and rule exclusions (`DELETE /api/rules/exclusion/<id>`) so a future re-request isn't stuck on stale exclusions.
   5. Trigger Plex library section scan (`GET /library/sections/{id}/refresh`) so `autoEmptyTrash=1` clears the removed title promptly (Bazarr syncs removal over SignalR automatically).
3. **Post-check:** Confirm the Overseerr record/request is gone or updated, Radarr/Sonarr entry or season is removed/unmonitored, qBittorrent has no leftover torrent, and note any leftover empty folder or sidecar `.srt` if manually inspecting `D:\media`.
