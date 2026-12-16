# Storage Architecture

## Current reality (2026-12-16)

Everything lives under `C:\plex-server\ultimate-plex-stack` on the host's **C:** drive. The NAS (`Gargantua`, drive `D:`) is **not** in use by the stack yet and is **not** the Phase 5 target as originally written (the plan now says `D:\media` or the NAS — see [NAS migration](#nas-migration-media-only)).

| Root (`.env.config`) | Host path | Container path (identical everywhere) | Mounted into | Live size |
|---|---|---|---|---|
| `CONFIG_ROOT` | `C:/plex-server/ultimate-plex-stack/config` | per service `/config`, plus `/gluetun`, `/data`, … | all | ~0.1 GB |
| `MEDIA_ROOT` | `C:/plex-server/ultimate-plex-stack/media` | `/media` (Plex: `/movies`, `/tv`; Bazarr: `/movies`, `/tv`; qBittorrent: `/media`; Tdarr: `/media`) | `plex`, `radarr`, `sonarr`, `bazarr`, `qbittorrent`, `tdarr` | ~0 GB (empty) |
| `DOWNLOAD_ROOT` | `C:/plex-server/ultimate-plex-stack/downloads` | `/downloads` | `qbittorrent`, `radarr`, `sonarr` | ~0 GB |
| `${CONFIG_ROOT}/../transcode` | `C:/plex-server/ultimate-plex-stack/transcode` | `/transcode` (Plex), `/temp` (Tdarr) — named volume `ultimate-plex-stack_transcode` | `plex`, `tdarr` | 0 |

Host disk at last check: **C:** ~366 GB free, ~110 GB used (system + stack + Docker data, ~475 GB total); `D:` (`Gargantua`, 4 TB) has ~3.7 TB free and is untouched by the stack.

```
C:\plex-server\ultimate-plex-stack\
├── config\                 runtime state for every service (gitignored; see Services § Where state lives)
│   ├── plex\ radarr\ sonarr\ prowlarr\ bazarr\ overseerr\ qbittorrent\ npm\ vpn\ tdarr\ nzbget(pre-existing, unused)
├── downloads\              qBittorrent output – mounted as /downloads
│   ├── movies\             category "movies"  (Radarr)
│   ├── tv\                 category "tv"      (Sonarr)
│   ├── complete\ incomplete\   (pre-existing layout dirs; unused by the current qBittorrent config)
├── media\                  Plex libraries – mounted as /media, /movies, /tv
│   ├── movies\
│   └── tv\
├── transcode\              /transcode for Plex and /temp for Tdarr (bind behind the transcode volume)
└── (repo files: docker-compose.yml, Makefile, scripts\, site\, docs\, plans\, .env.config, .env.secrets, …)
```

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
3. Because downloads and media sit on the same host volume (`C:`), a completed torrent can be hardlinked/moved instantly into the library; keep them on the same drive to preserve that.
4. Plex's library paths are `/movies` and `/tv` (container paths). They do not change when `MEDIA_ROOT` changes — only the host side of the bind mount does.

## What grows (watch these)

| Thing | Where | Note |
|---|---|---|
| Media library | `media/` | will be by far the largest item |
| Torrent seeding copies | `downloads/` | qBittorrent keeps seeding after import (hardlink or move helps); a stuck/long seed list grows this |
| Plex metadata, art, DB | `config/plex/` | grows with the library; WAL files beside the DB while Plex runs |
| Logs | `config/{plex,overseerr,bazarr,tdarr}/…logs` and Docker logs | Plex rolls its own; `docker logs` grows without `json-file` limits (see [Health Watch-List](Health-Watch-List.md)) |
| Transcode | `transcode/` and Docker's ext4.vhdx | transient; should be near-empty when idle |
| Docker Desktop disk image | `C:\Users\…\AppData\Local\Docker\wsl\…\ext4.vhdx` | image layers + container logs; `docker system df` |
| Backups | `config/*/Backups`, `config/bazarr/backup` | small |

Quick disk check:

```powershell
Get-PSDrive C,D | Select-Object Name,@{n='UsedGB';e={[math]::Round($_.Used/1GB,1)}},@{n='FreeGB';e={[math]::Round($_.Free/1GB,1)}}
foreach ($d in 'config','media','downloads','transcode') { $s = (Get-ChildItem $d -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum; '{0}: {1:N1} GB' -f $d, ($s/1GB) }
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

## NAS migration (media only)

Design rule: **only `MEDIA_ROOT` moves**; `CONFIG_ROOT`, `DOWNLOAD_ROOT` and `transcode` stay on the local disk. This is [Step 16](../plans/setup/16-nas-migration.md) / `plans/setup/17.1-tdarr-policy.md`; not started. Step 16 is being redesigned in the separate *Storage Management Design* thread (see the tracker note in `plans/setup/00-SETUP.md`) — **wait for its plan before acting on this step**; the outline below is the existing procedure and assumes nothing else changes.

Known choices:

- `MEDIA_ROOT` → `D:/media` (the 4 TB disk `Gargantua`, already formatted and mostly free) **or** a network share on the NAS; the Phase 5 plan is to rename `D:\media\shows` → `D:\media\tv` before the cutover so the folder layout matches.
- If a UNC/network share is used instead of a local drive: map it to a fixed drive letter (for example `M:`) in Windows and confirm Docker Desktop can bind-mount that drive.

Procedure (when the time comes — **nothing has been migrated**; take a backup of `config/radarr`, `config/sonarr`, `config/bazarr`, `config/plex` first):

1. **Stop the stack:** `make down` then `docker compose --env-file .env.config --profile advanced stop site cloudflared`.
2. **Copy the media** to the target, preserving layout (`movies/`, `tv/` at the root of the new media root). Example for the local disk: `robocopy .\media D:\media /E /COPY:DAT /DCOPY:T` (use `M:\media` if you mapped a share).
3. **Change one key** in `.env.config`: `MEDIA_ROOT=D:/media` (or `M:/media`). Leave `DOWNLOAD_ROOT` and `CONFIG_ROOT` local. Run `make check`.
4. **Recreate the media services** so they pick up the new bind: `docker compose --env-file .env.config up -d --force-recreate plex radarr sonarr bazarr qbittorrent` (plus `tdarr` if running).
5. **Verify in each app:** Radarr `GET /api/v3/rootfolder` → `/movies` accessible; Sonarr `/tv` accessible; Bazarr mounts point to the new files; Plex → each library → *Scan Library Files* (container path stays `/movies`, `/tv`, so nothing changes in Plex); play a title.
6. **Then (only then)** delete the old `media/` folder on C:.

Gotchas:

- Radarr/Sonarr record the `path` of every movie/episode. Because the **container path does not change** (`/movies`, `/tv`), nothing needs re-pointing as long as the new host root has the same layout. If it does not, fix paths inside each title or let a rescan pick files up as new.
- Docker Desktop bind-mounts on another drive need that drive available **before** Docker starts (USB disk plugged in, SMB share connected with credentials in Windows Credential Manager); otherwise containers start with an empty `/media` and Arrs report the root folder missing.
- Hardlinks across the two drives are impossible — after the move, imports are copy+delete, so keep enough free space for the largest file.
- Do not use `make clean` during the move — it removes the `transcode` volume.

## Capacity guidance (rough)

| Area | Guidance |
|---|---|
| Host C: | keep ≥ 15% free; Docker Desktop and Plex metadata live here |
| Media drive | 1080p movie ≈ 2–15 GB, 4K ≈ 15–60 GB; TV season ≈ 5–40 GB. With `HD-1080p` profiles as default, ~10 GB per movie is a fair planning number |
| Torrents | seeding holds a copy; 1 TB of media ≈ 1 TB in `downloads/` unless hardlinks work |
| Tdarr (future) | SSDs/NVMe target; needs temporary room equal to the largest file being transcoded |
