# Storage Architecture

## Current reality (2026-12-16)

**Since 2026-12-16 the library and downloads live on `D:` (`Gargantua`, 4 TB)**; only runtime state, Docker's disk image and transcode scratch stay on `C:`. Both roots are on the same drive on purpose, so imports stay same-drive (hardlinks/moves stay instant).

| Root (`.env.config`) | Host path | Container path (identical everywhere) | Mounted into | Live size |
|---|---|---|---|---|
| `CONFIG_ROOT` | `C:/plex-server/ultimate-plex-stack/config` | per service `/config`, plus `/gluetun`, `/data`, … | all | ~0.8 GB |
| `MEDIA_ROOT` | `D:/media` | `/media` (Plex: `/movies`, `/tv`; Bazarr: `/movies`, `/tv`; qBittorrent: `/media`; Tdarr: `/media`) | `plex`, `radarr`, `sonarr`, `bazarr`, `qbittorrent`, `tdarr` | ~760 GB (150 Radarr movies + 13 Sonarr shows imported 2026-12-16, see [Gargantua library import](#gargantua-library-import-2026-12-16)) |
| `DOWNLOAD_ROOT` | `D:/media/downloads` | `/downloads` | `qbittorrent`, `radarr`, `sonarr` | ~37 GB |
| `${CONFIG_ROOT}/../transcode` | `C:/plex-server/ultimate-plex-stack/transcode` | `/transcode` (Plex), `/temp` (Tdarr) — named volume `ultimate-plex-stack_transcode` | `plex`, `tdarr` | 0 |

Host disk at last check (2026-12-16, after library import & cleanup): **C:** ~358 GB free (system + Docker data + config); **D:** ~3.66 TB free of 4 TB.

```
C:\plex-server\ultimate-plex-stack\        (repo + runtime state, C:)
├── config\                 runtime state for every service (gitignored; see Services § Where state lives)
│   ├── plex\ radarr\ sonarr\ prowlarr\ bazarr\ overseerr\ qbittorrent\ npm\ vpn\ tdarr\ nzbget(pre-existing, unused)
├── transcode\              /transcode for Plex and /temp for Tdarr (bind behind the transcode volume)
└── (repo files: docker-compose.yml, Makefile, scripts\, site\, docs\, plans\, .env.config, .env.secrets, …)

D:\media\                   (Gargantua – library + downloads)
├── movies\                 Plex "Movies" library – mounted as /movies (636.4 GB; 150 films in Radarr/Plex)
├── tv\                     Plex "TV" library – mounted as /tv (123.8 GB; 13 shows / 124 episodes in Sonarr/Plex)
└── downloads\              qBittorrent output – mounted as /downloads
    ├── movies\             category "movies"  (Radarr)
    ├── tv\                 category "tv"      (Sonarr)
    └── complete\ incomplete\   (qBittorrent uses incomplete/ as TempPath; complete/ is unused)
```

The old `C:\plex-server\ultimate-plex-stack\{media,downloads}` folders were moved (not copied) to `D:\media\…` and no longer exist; nothing in the stack references them.

## Paths inside each container

| Container | `/downloads` | Movies | TV | Other |
|---|---|---|---|---|
| `qbittorrent` | `DOWNLOAD_ROOT` | `/media` (whole `MEDIA_ROOT`) | same | — |
| `radarr` | `DOWNLOAD_ROOT` | `/movies` = `MEDIA_ROOT/movies` | — | — |
| `sonarr` | `DOWNLOAD_ROOT` | — | `/tv` = `MEDIA_ROOT/tv` | — |
| `bazarr` | — | `/movies` = `MEDIA_ROOT/movies` | `/tv` = `MEDIA_ROOT/tv` | — |
| `plex` | — | `/movies` = `MEDIA_ROOT/movies` | `/tv` = `MEDIA_ROOT/tv` | `/transcode` = volume `transcode` |
| `tdarr` | — | `/media` = `MEDIA_ROOT` | same | `/temp` = volume `transcode` |

Rules that keep imports and subtitles working:

1. `/downloads`, `/movies` and `/tv` are **the same strings** in qBittorrent, Radarr, Sonarr, Bazarr and Plex. Changes go through `.env.config` (`MEDIA_ROOT`, `DOWNLOAD_ROOT`) only.
2. No Remote Path Mapping in Radarr or Sonarr, no Bazarr path mapping.
3. Because downloads and media sit on the same host volume (`D:`), a completed torrent can be hardlinked/moved instantly into the library; keep them on the same drive to preserve that (one reason `DOWNLOAD_ROOT` lives under `MEDIA_ROOT`).
4. Plex's library paths are `/movies` and `/tv` (container paths). They do not change when `MEDIA_ROOT` changes — only the host side of the bind mount does.

## What grows (watch these)

| Thing | Where | Note |
|---|---|---|
| Media library | `D:/media/movies`, `D:/media/tv` | by far the largest item; `D:` is also where the pre-stack library sits (below) |
| Torrent seeding copies | `D:/media/downloads` | qBittorrent keeps seeding after import (hardlink or move helps); a stuck/long seed list grows this. **Radarr's qBittorrent client does not auto-remove completed or failed torrents**, so 1:1 copy imports (no seeding limit) leave a second full copy here until it is deleted by hand |
| Housekeeping queue | `D:/media/.trash` | *planned, not created yet* — Recycle Bin / `tmp_rescan` / `.incoming` / `tmp_curescan` / `_unmatched`, all on the media drive so renames are instant (see [Gargantua library import](#gargantua-library-import-2026-12-16)) |
| Plex metadata, art, DB | `config/plex/` | grows with the library; WAL files beside the DB while Plex runs |
| Logs | `config/{plex,overseerr,bazarr,tdarr}/…logs` and Docker logs | Plex rolls its own; `docker logs` grows without `json-file` limits (see [Health Watch-List](Health-Watch-List.md)) |
| Transcode | `transcode/` and Docker's ext4.vhdx | transient; should be near-empty when idle |
| Docker Desktop disk image | `C:\Users\…\AppData\Local\Docker\wsl\…\ext4.vhdx` | image layers + container logs; `docker system df` |
| Backups | `config/*/Backups`, `config/bazarr/backup` | small |

Quick disk check:

```powershell
Get-PSDrive C,D | Select-Object Name,@{n='UsedGB';e={[math]::Round($_.Used/1GB,1)}},@{n='FreeGB';e={[math]::Round($_.Free/1GB,1)}}
foreach ($d in 'C:\plex-server\ultimate-plex-stack\config','C:\plex-server\ultimate-plex-stack\transcode','D:\media\movies','D:\media\tv','D:\media\downloads') { $s = (Get-ChildItem $d -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum; '{0}: {1:N1} GB' -f $d, ($s/1GB) }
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
5. **Verify:** `docker inspect qbittorrent radarr sonarr plex --format '{{.Name}}{{range .Mounts}} {{.Source}}->{{.Destination}}{{end}}'` shows `D:\media\downloads` → `/downloads` and `D:\media\{movies,tv}` → `/movies`,`/tv`; `docker logs qbittorrent | Select-String 'Session\\Interface -> tun0'`; Radarr/Sonarr UI → Test the download client; Radarr → Movies → Scan; play a title in Plex.
6. Only after that, confirm the old `media\` / `downloads\` folders are gone.

Gotchas:

- Radarr and Sonarr record the **container** path of every movie/episode (`/movies/1917 (2019)`), which does not change — nothing needs re-pointing, as long as the new host root keeps `movies/` and `tv/` at its top level.
- Docker Desktop bind-mounts on another drive need that drive **available before Docker starts** (external disk plugged in, SMB share in Windows Credential Manager); otherwise containers start with an empty `/media`, and the Arrs report the root folder missing and qBittorrent re-creates `/downloads` empty.
- Hardlinks cannot cross drives: per-movie moves are fine, but **Tdarr's flow `/temp` stays on `C:`** (named volume), so any Tdarr flow that hashes or rewrites across both roots will copy rather than hardlink — budget the space for the largest file.
- Do not use `make clean` during a move — it removes the `transcode` volume.
- A *network share* instead of a local disk: map it to a fixed drive letter (e.g. `M:`) first; if qBittorrent's references dead-end on an SMB share it stalls every torrent at 0 %, so test one download before trusting it.

## Gargantua library import (2026-12-16)

Before the stack used `D:`, it held a pre-stack library (**157 movie folders, 17 show folders**), an empty `D:\media\mma` folder, and pre-existing NZBGet/layout folders under `downloads\`. On 2026-12-16 both libraries were adopted into the stack (unmonitored) and scanned into Plex:

- **Movies (`D:\media\movies`):** 150 films adopted into Radarr and scanned into Plex's **Movies** library. Three dead stub/empty folders (`50 First Dates (2004)`, `Now You See Me 2 (2016)`, `Star Wars (0)`) and one duplicate (`Rogue One A Star Wars Story (2016)`) were removed; three older alternate-copy folders (`Return of the Jedi (1983)` 6.7 GB, `Star Wars (1977)` 2.0 GB, `Star Wars Episode 5 - The Empire Strikes Back (1980)` 1.7 GB) remain on disk unclaimed by Radarr alongside the library copies.
- **TV (`D:\media\tv`):** 124 episode files across 13 shows (`123.8 GB`) were moved/renamed from `D:\media\shows` into `<Show>\Season NN\` layout, adopted into Sonarr (`124/124` matched, unmonitored), and scanned into Plex's **TV** library. The 4 empty show folders (`Brooklyn Nine-Nine`, `Letterkenny`, `OutDaughtered`, `The Orville`), `D:\media\shows`, `D:\media\mma`, and the old NZBGet leftovers (`imports`, `tmp`, `queue`, `nzb`, `nzbget.log`) were removed.
- **Leftover sidecars:** ~40% of older movie folders still carry `*.orig.txt`, `*.random-*`, `-trailer.mov`, or `Extras/` from the earlier setup; they do not affect Radarr or Plex playback.

Housekeeping queue (planned, not created yet): keep any future Recycle Bin / scratch folders on `D:\media` (e.g. `D:\media\.trash`) with a dot prefix so renames stay instant and Plex never scans queue folders directly (`D:\media` is mounted as `/media` in `qbittorrent` and `tdarr`).

## Capacity guidance (rough)

| Area | Guidance |
|---|---|
| Host C: | keep ≥ 15% free; Docker Desktop and Plex metadata live here |
| `D:` (Gargantua, 4 TB) | library + downloads + pre-stack library share the disk; 1080p movie ≈ 2–15 GB, 4K ≈ 15–60 GB, TV season ≈ 5–40 GB; ~3.66 TB free at the 2026-12-16 cutover |
| Torrents | seeding holds a copy; 1 TB of media ≈ 1 TB in `downloads/` unless hardlinks work (they do now: same disk). Radarr's qBittorrent client does not auto-remove finished torrents — deleting the torrent from qBittorrent (Files only, not "with data") is the manual step after import |
| Tdarr (future) | needs temporary room equal to the largest file being transcoded |
