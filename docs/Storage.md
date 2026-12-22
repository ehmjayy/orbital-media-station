# Storage Architecture

## Current reality (2026-12-16)

**Since 2026-12-16 the library and downloads live on `D:` (`Gargantua`, 5 TB / 4.66 TB usable, NTFS)**; only runtime state, Docker's disk image and transcode scratch stay on `C:`. Both roots live under `D:/media` and are mounted via a single `${MEDIA_ROOT}:/media` bind mount in `qbittorrent`, `radarr`, `sonarr`, and `bazarr` so Linux `link(2)` hardlinks work across `/media/downloads` and `/media/{movies,tv}` without hitting `EXDEV` (`Cross-device link`). *(Originally exFAT on cutover; reformatted to NTFS on 2026-12-16 after exFAT failed hardlinks.)*

| Root (`.env.config`) | Host path | Container path | Mounted into | Live size |
|---|---|---|---|---|
| `CONFIG_ROOT` | `C:/plex-server/orbital-media-station/config` | per service `/config`, plus `/gluetun`, `/data`, … | all | ~0.8 GB |
| `MEDIA_ROOT` | `D:/media` | `/media` (`qbittorrent`, `radarr`, `sonarr`, `bazarr`, `tdarr`, `site` `:ro`); Plex keeps `/movies`, `/tv` | `plex`, `radarr`, `sonarr`, `bazarr`, `qbittorrent`, `tdarr`, `site` | empty after 2026-12-16 NTFS format (re-populating) |
| `DOWNLOAD_ROOT` | `D:/media/downloads` | `/media/downloads` (via `MEDIA_ROOT` mount; key retained for `make check`) | via `MEDIA_ROOT` | — |
| `${CONFIG_ROOT}/../transcode` | `C:/plex-server/orbital-media-station/transcode` | `/transcode` (Plex), `/temp` (Tdarr) — named volume `orbital-media-station_transcode` | `plex`, `tdarr` | 0 |

Host disk at last check (2026-12-16, after NTFS format): **C:** ~359 GB free (system + Docker data + config); **D:** ~4,657 GB free of 4,657 GB (`NTFS`).

```
C:\plex-server\orbital-media-station\        (repo + runtime state, C:)
├── config\                 runtime state for every service (gitignored; see Services § Where state lives)
│   ├── plex\ radarr\ sonarr\ prowlarr\ bazarr\ overseerr\ qbittorrent\ npm\ vpn\ tdarr\ nzbget(pre-existing, unused)
├── transcode\              /transcode for Plex and /temp for Tdarr (bind behind the transcode volume)
└── (repo files: docker-compose.yml, Makefile, scripts\, site\, docs\, plans\, .env.config, .env.secrets, …)

D:\media\                   (Gargantua – NTFS, library + downloads)
├── movies\                 Plex "Movies" library – /media/movies in Arrs/Bazarr, /movies in Plex
├── tv\                     Plex "TV" library – /media/tv in Arrs/Bazarr, /tv in Plex
└── downloads\              qBittorrent output – /media/downloads in qBittorrent/Radarr/Sonarr
    ├── movies\             category "movies"  (Radarr)
    ├── tv\                 category "tv"      (Sonarr)
    └── complete\ incomplete\   (qBittorrent TempPath /media/downloads/incomplete; complete/ unused)
```

The old `C:\plex-server\ultimate-plex-stack\{media,downloads}` folders were moved (not copied) to `D:\media\…` and no longer exist; nothing in the stack references them.

## Paths inside each container

| Container | Downloads | Movies | TV | Other |
|---|---|---|---|---|
| `qbittorrent` | `/media/downloads` (`MEDIA_ROOT/downloads`) | `/media` (whole `MEDIA_ROOT`) | same | — |
| `radarr` | `/media/downloads` | `/media/movies` | — | — |
| `sonarr` | `/media/downloads` | — | `/media/tv` | — |
| `bazarr` | — | `/media/movies` | `/media/tv` | — |
| `plex` | — | `/movies` = `MEDIA_ROOT/movies` | `/tv` = `MEDIA_ROOT/tv` | `/transcode` = volume `transcode` |
| `tdarr` | — | `/media` = `MEDIA_ROOT` | same | `/temp` = volume `transcode` |

Rules that keep imports, hardlinks, and subtitles working:

1. `qbittorrent`, `radarr`, `sonarr`, and `bazarr` all share the **single** `${MEDIA_ROOT}:/media` bind mount (`D:/media` → `/media`). Do **not** split `/downloads` and `/movies`/`/tv` into separate Compose bind mounts on those containers—Docker Desktop's WSL2 mount points raise `EXDEV` (`Cross-device link`) across separate bind mounts even when both point to the same NTFS drive.
2. No Remote Path Mapping in Radarr or Sonarr, no Bazarr path mapping.
3. Because `D:` is NTFS and downloads + media share one `/media` mountpoint, completed torrents hardlink/move instantly into the library.
4. On **Endurance** (native Windows Plex since 2026-12-21), Plex reads `D:\media\movies` and `D:\media\tv` directly on NTFS with filesystem change notifications enabled (`PLEX_FS_EVENTS=true`). Radarr and Sonarr's `PlexServer` notifications map `/media/movies` → `D:\media\movies` and `/media/tv` → `D:\media\tv` (`PLEX_MOVIES_PATH`/`PLEX_TV_PATH`). For Docker-only clones (`PLEX_EXTERNAL=false`), Plex keeps `/movies` and `/tv` with `PLEX_FS_EVENTS=false` because WSL2 bind mounts do not reliably emit `inotify` events. In both modes, Plex's hourly scheduled scan (`ScheduledLibraryUpdatesEnabled=1`, `PLEX_SCAN_INTERVAL=3600`) and `autoEmptyTrash=1` (`scripts/plex-apply.py`) stay active. **USB drive safety:** because `autoEmptyTrash=1` removes missing items after a scan, never run Plex while `D:\media\{movies,tv}` is unmounted.

## What grows (watch these)

| Thing | Where | Note |
|---|---|---|
| Media library | `D:/media/movies`, `D:/media/tv` | by far the largest item; `D:` is also where the pre-stack library sits (below) |
| Torrent seeding copies | `D:/media/downloads` | qBittorrent stops seeding at `max_ratio=0` (`max_ratio_act=0`, pause) and Radarr/Sonarr (`removeCompletedDownloads=true`) delete completed torrents and download files automatically after import |
| Housekeeping / Recycle Bin | `D:/media/.trash` | Radarr & Sonarr Recycle Bin (`/media/.trash`, **14-day** cleanup) + `unmonitor_deleted_*` enabled + `minimum_free_space` 10000 MB via `buildarr.yml`; also available for `tmp_rescan` / `.incoming` / `_unmatched` on the same NTFS volume |
| Plex metadata, art, DB | `config/plex/` | grows with the library; WAL files beside the DB while Plex runs |
| Logs | `config/{plex,overseerr,bazarr,tdarr}/…logs` and Docker logs | Plex rolls its own; `docker logs` grows without `json-file` limits (see [Health Watch-List](Health-Watch-List.md)) |
| Transcode | `transcode/` and Docker's ext4.vhdx | transient; should be near-empty when idle |
| Docker Desktop disk image | `C:\Users\…\AppData\Local\Docker\wsl\…\ext4.vhdx` | image layers + container logs; `docker system df` |
| Backups | `config/*/Backups`, `config/bazarr/backup` | small |

Quick disk check:

```powershell
Get-PSDrive C,D | Select-Object Name,@{n='UsedGB';e={[math]::Round($_.Used/1GB,1)}},@{n='FreeGB';e={[math]::Round($_.Free/1GB,1)}}
foreach ($d in 'C:\plex-server\orbital-media-station\config','C:\plex-server\orbital-media-station\transcode','D:\media\movies','D:\media\tv','D:\media\downloads') { $s = (Get-ChildItem $d -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum; '{0}: {1:N1} GB' -f $d, ($s/1GB) }
docker system df
```

## Backups

| What | How | Where | Cadence |
|---|---|---|---|
| Radarr / Sonarr / Prowlarr | each app's built-in scheduled backup (zip of DB + config) | `config/{radarr,sonarr,prowlarr}/Backups/scheduled/` | daily (built-in default), retention 28 |
| Bazarr | built-in backup (`backup` settings in `config/bazarr/config/config.yaml`) | `config/bazarr/backup/` | weekly, retention 31 |
| Everything in `config/` including Plex DB/metadata, Overseerr DB, qBittorrent conf, NPM data, VPN state | host copy while the stack is stopped, or `robocopy` while running (SQLite WAL DBs should be copied with the service stopped for a consistent backup) | an external/off-C: location | weekly suggested; see [Maintenance § Backups](Maintenance.md#backups) |
| Media files | nothing automatic. A NAS (if it does snapshots) or external copy | — | when the library is worth it |
| Repo, `scripts/`, `buildarr.yml`, `bazarr-config.sh`, `site/` | Git (`main`) | GitHub | on change |
| `.env.secrets` | **not in Git** — keep an offline copy (password manager) | — | on change |

## Moving the data drive (cutover done 2026-12-16; repeat for a bigger disk or NAS)

`MEDIA_ROOT` **and** `DOWNLOAD_ROOT` move together: both sit on the same physical disk so imports stay same-drive (hardlinks and instant renames). `CONFIG_ROOT` and `transcode` stay on `C:` — they are small, hot and want the fast system disk. The host-side cutover on 2026-12-16 (`C:` → `D:\media`) took ~4 minutes and is the template for a future move to a bigger external disk:

1. **Stop qBittorrent** so nothing is writing to `/downloads`: `docker stop qbittorrent`.
2. **Move, don't copy** (preserves layout; `robocopy /MOVE` deletes source files only after each verified copy):
   ```powershell
   New-Item -ItemType Directory -Force D:\media\tv | Out-Null        # create the target layout first
   robocopy media\movies D:\media\movies /E /MOVE /COPY:DAT /DCOPY:T /R:1 /W:1 /NFL /NDL /NP /NJH
   robocopy media      D:\media         /E /MOVE /COPY:DAT /DCOPY:T /R:1 /W:1 /NFL /NDL /NP /NJH
   robocopy downloads  D:\media\downloads /E /MOVE /COPY:DAT /DCOPY:T /R:1 /W:1 /NFL /NDL /NP /NJH
   ```
   (robocopy exit codes 1–7 are success; ≥ 8 is a real failure. Do not pipe the output — it slows the copy.)
3. **Change two keys** in `.env.config` (`MEDIA_ROOT=D:/media`, `DOWNLOAD_ROOT=D:/media/downloads` for this disk; `M:/media` if you mapped a share), then `make check`.
4. **Recreate one service at a time** — `qbittorrent` first with the secrets file, then the Arrs and Plex:
   ```powershell
   docker compose --env-file .env.config --env-file .env.secrets up -d --force-recreate --no-deps qbittorrent
   docker compose --env-file .env.config up -d --force-recreate radarr sonarr plex
   ```
5. **Verify:** `docker inspect qbittorrent radarr sonarr bazarr plex --format '{{.Name}}{{range .Mounts}} {{.Source}}->{{.Destination}}{{end}}'` shows `D:\media` → `/media` on `qbittorrent`/`radarr`/`sonarr`/`bazarr` and `D:\media\{movies,tv}` → `/movies`,`/tv` on `plex`; `docker logs qbittorrent | Select-String 'Session\\Interface -> tun0'`; test cross-folder hardlink inside `radarr` (`ln` between `/media/downloads` and `/media/movies`); Radarr/Sonarr UI → Test the download client and Plex connection; play a title in Plex.
6. Only after that, confirm the old `media\` / `downloads\` folders are gone.

Gotchas:

- Radarr and Sonarr record the **container** path of every movie/episode (`/media/movies/1917 (2019)`), which stays identical across host drive changes as long as the new root keeps `movies/` and `tv/` under `MEDIA_ROOT`.
- Docker Desktop bind-mounts on another drive need that drive **available before Docker starts** (external disk plugged in, SMB share in Windows Credential Manager); otherwise containers start with an empty `/media`, and the Arrs report the root folder missing and qBittorrent re-creates `/downloads` empty.
- Hardlinks cannot cross drives: per-movie moves are fine, but **Tdarr's flow `/temp` stays on `C:`** (named volume), so any Tdarr flow that hashes or rewrites across both roots will copy rather than hardlink — budget the space for the largest file.
- Do not use `make clean` during a move — it removes the `transcode` volume.
- A *network share* instead of a local disk: map it to a fixed drive letter (e.g. `M:`) first; if qBittorrent's references dead-end on an SMB share it stalls every torrent at 0 %, so test one download before trusting it.

## Gargantua library import (2026-12-16)

Before the stack used `D:`, it held a pre-stack library (**157 movie folders, 17 show folders**), an empty `D:\media\mma` folder, and pre-existing NZBGet/layout folders under `downloads\`. On 2026-12-16 both libraries were adopted into the stack (unmonitored) and scanned into Plex:

- **Movies (`D:\media\movies`):** 150 films adopted into Radarr and scanned into Plex's **Movies** library. Three dead stub/empty folders (`50 First Dates (2004)`, `Now You See Me 2 (2016)`, `Star Wars (0)`) and one duplicate (`Rogue One A Star Wars Story (2016)`) were removed; three older alternate-copy folders (`Return of the Jedi (1983)` 6.7 GB, `Star Wars (1977)` 2.0 GB, `Star Wars Episode 5 - The Empire Strikes Back (1980)` 1.7 GB) remain on disk unclaimed by Radarr alongside the library copies.
- **TV (`D:\media\tv`):** 124 episode files across 13 shows (`123.8 GB`) were moved/renamed from `D:\media\shows` into `<Show>\Season NN\` layout, adopted into Sonarr (`124/124` matched, unmonitored), and scanned into Plex's **TV** library. The 4 empty show folders (`Brooklyn Nine-Nine`, `Letterkenny`, `OutDaughtered`, `The Orville`), `D:\media\shows`, `D:\media\mma`, and the old NZBGet leftovers (`imports`, `tmp`, `queue`, `nzb`, `nzbget.log`) were removed.
- **NTFS reformat (2026-12-16):** `D:` was originally exFAT, which does not support hardlinks (`Hardlinking ... failed, fallback to copy`). On 2026-12-16 `D:` was reformatted to **NTFS** (preserving `D:\backup\plex-config\2026-12-16`, wiping the pre-stack media copies on `D:`) and Compose mounts were unified to `${MEDIA_ROOT}:/media` for `qbittorrent`, `radarr`, `sonarr`, and `bazarr` so cross-folder hardlinks succeed. Note: Radarr/Sonarr DBs still hold the 150 movie / 13 show metadata records (unmonitored) with paths updated to `/media/{movies,tv}`; Plex Sections were refreshed.

Housekeeping queue (planned, not created yet): keep any future Recycle Bin / scratch folders on `D:\media` (e.g. `D:\media\.trash`) with a dot prefix so renames stay instant and Plex never scans queue folders directly (`D:\media` is mounted as `/media` in `qbittorrent` and `tdarr`).

## Capacity guidance (rough)

| Area | Guidance |
|---|---|
| Host C: | keep ≥ 15% free; Docker Desktop and Plex metadata live here |
| `D:` (Gargantua, 4 TB) | library + downloads + pre-stack library share the disk; 1080p movie ≈ 2–15 GB, 4K ≈ 15–60 GB, TV season ≈ 5–40 GB; ~3.66 TB free at the 2026-12-16 cutover |
| Torrents | qBittorrent stops seeding at `max_ratio=0` (`max_ratio_act=0`, pause) and Radarr/Sonarr (`remove_completed_downloads=true`) auto-remove the torrent + download files after the instant hardlink import |
| Tdarr (future) | needs temporary room equal to the largest file being transcoded |
