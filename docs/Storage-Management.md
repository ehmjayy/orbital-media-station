# Storage Management - options research (decision pending)

Status: research + one implementation done (TV stale-purge script, option B); engine choice still
waits on the user. Date: 2026-12-16. Sources checked live on that date.

## Built so far (option B, TV only)

- `scripts/purge-stale-tv.ps1` (pushed `33e75a7`): removes whole TV **series** nobody has watched in
  `-Months` (default 3). Watch signal: Plex `lastViewedAt`/`viewedLeafCount` across all users plus
  `/status/sessions/history/all`. Guards: `scripts/purge-stale-tv.keep`, Sonarr tag `tv-purge-keep`,
  playing now, `-GraceDays` 30, airing (monitored season with no files), Sonarr queue, unknown to
  Sonarr, optional `-MinSeriesKeep`. **Dry-run by default**; `-Apply` deletes through Sonarr
  (`DELETE /api/v3/series/{id}?deleteFiles=true`, never the filesystem); `-Only` for an approved
  subset; `-Json` for schedulers; logs applied deletes to `scripts/logs/purge-stale-tv.log`. No
  hardcoded media paths. Token: `PLEX_LOCAL_TOKEN` in `.env.secrets`.
- `scripts/test-purge-stale-tv.ps1`: 34 offline fixture checks, all passing. Live dry run: 0 shows
  (TV library was empty at the time). Real deletion and Overseerr re-request are unproven until real
  media exists.
- Runbook + opt-in Task Scheduler recipe: `docs/Maintenance.md` -> "Stale TV purge". Nothing is
  scheduled and nothing has been deleted.
- Not built yet: the disk-status script, the Recycle Bin / Minimum Free Space settings in
  `buildarr.yml`, any movie rule, and Maintainerr (option A) if chosen.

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

## Decision needed from user

- Which engine: Maintainerr (A), script (B), or nothing automatic yet (manual only)?
- If A: OK to add a service behind Cloudflare Access, and OK with Maintainerr's no-login model (Access is
  the only gate)?
- Recycle Bin retention days (default 14) and whether to turn on Unmonitor Deleted Movies/Episodes.
