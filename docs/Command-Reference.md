# Command Reference

Everything runnable on Endurance from `C:\plex-server\orbital-media-station` (PowerShell). Compose commands always pass `--env-file .env.config`; the tunnel helper adds `--env-file .env.secrets`. None of these print secret values.

## Make targets

| Target | Under the hood | Notes |
|---|---|---|
| `make doctor` | `python scripts/bootstrap.py doctor` | checks host CLIs (`docker`, `compose`, `python`, `bash`, `make`), Docker daemon, env files, and `proxy` network; prints OS install hints |
| `make init-secrets` | `python scripts/bootstrap.py init-secrets` | idempotently generates random internal API keys and UI passwords (`admin`) for missing/`your_*` placeholders in `.env.secrets` (never prints values) |
| `make bootstrap` | `python scripts/bootstrap.py bootstrap` | runs `check`, creates `proxy` + `${CONFIG_ROOT}/*` + `transcode` + `${MEDIA_ROOT}/*`, seeds `config.xml`/`config.yaml` API keys, runs `up -d`, waits healthy |
| `make apply` | `python scripts/bootstrap.py apply` | full idempotent convergence: `env-check` → `prereqs` → `up -d` → `wait-healthy` → `buildarr-apply` → `bazarr-apply` (+ `bazarr` restart) → `qbit-apply` → `overseerr-apply` → `plex-apply` → `maintainerr-apply` → `edge-apply` (when edge secrets are set) → `site` + `tunnel-up` (`--no-tunnel` / `--no-restart` available) |
| `make plan` | `python scripts/bootstrap.py apply --dry-run` | read-only preview of `make apply` without mutating containers, dirs, or secrets |
| `make drift` | `python scripts/bootstrap.py drift` | non-destructive drift check across env, tunnel, secret/auth parity, Buildarr, Bazarr, qBittorrent, Overseerr, Plex, Maintainerr, and Cloudflare Edge (`0`=in sync, `2`=drift, `1`=error; `--strict` fails on unmanaged UI items; `--json` outputs machine summary) |
| `make export` | `python scripts/bootstrap.py export` | exports live Buildarr (`dump-config`), Maintainerr (`/api/rules/yaml/encode`), and Cloudflare Edge (`cloudflare-edge.yml`) configs with secrets redacted/templated |
| `make maintainerr-apply` | `python scripts/maintainerr-apply.py` | reconciles Maintainerr settings, Plex/Arr/Overseerr links, and retention rule YAML from `maintainerr.yml` |
| `make maintainerr-check` | `python scripts/maintainerr-apply.py --dry-run --check` | read-only drift check against `maintainerr.yml` (exits `2` on drift) |
| `make edge-plan` | `python scripts/cloudflare-edge.py --plan` | read-only diff of live Cloudflare Tunnel, DNS CNAMEs, and Access apps/policies against `cloudflare-edge.yml` |
| `make edge-check` | `python scripts/cloudflare-edge.py --plan --check` | read-only Cloudflare Edge drift check (exits `2` on drift) |
| `make edge-apply` | `python scripts/cloudflare-edge.py --apply` | applies `cloudflare-edge.yml` to Cloudflare Tunnel ingress, DNS CNAMEs, and Access apps/policies, then re-checks zero drift |
| `make edge-verify` | `python scripts/cloudflare-edge.py --verify` | verifies live HTTP baseline across all 11 hostnames (`apex` 200, `/admin.html` 404, `www` 301, `overseerr` 307, 8 admin hosts 302 → Access) |
| `make check` | `bash scripts/env-check.sh` | key + placeholder validation + interpolation + token location; prints no values; the main pre-flight |
| `make tunnel-check` | `bash scripts/tunnel-up.sh --config` then `bash scripts/fresh-shell-check.sh` | read-only; proves the tunnel token interpolates from a clean shell (lengths only) |
| `make tunnel-up` | `bash scripts/tunnel-up.sh` → compose `up -d --no-deps cloudflared` (both env files, `advanced`) → `bash scripts/verify-tunnel-env.sh` | the **only** supported way to start/restart the tunnel; exits non-zero with `ERROR:` if not connected |
| `make site-build` | compose `build site` + `up -d --no-deps --force-recreate site` (`--env-file .env.config`, `advanced`) | rebuilds `site/` engine image (requires `SITE_ENABLED=true` + custom pages in `${CONFIG_ROOT}/site/pages` to start) |
| `make site-check` | `bash scripts/site-check.sh` | uses `PUBLIC_*_HOST` and `SITE_ENABLED` from `.env.config` (skips cleanly if `SITE_ENABLED=false`); asserts public `/` 200, admin `no-store`/`noindex`, `www` 301, `/admin.html` & `/api/health` & `/api/station-log` 404 on public host, `/api/status` 200, `/api/health` 200, unknown `Host` 444 |
| `make skills-install` | `scripts/install-skills.ps1` (Windows) / `sh scripts/install-skills.sh` (Linux/macOS) | links `.agents/skills/*` into `~/.agents/skills/` via directory junctions / symlinks (`-DryRun`, `-Force`, `-Verify`, `-Uninstall` supported directly) |
| `make instance-sync` | `python scripts/sync-instance.py` | syncs `.env.config` and `site/` from a sibling private instance repo (e.g., `../cooper-station` or `INSTANCE_DIR`) into gitignored stack runtime paths without touching `.env.secrets` or `station-log.json` |
| `make buildarr-apply` | compose `run --rm buildarr` | one-shot using baked pinned image (`cooper-station-buildarr:latest`); applies `buildarr.yml` + Radarr/Sonarr `PlexServer` Connect sync |
| `make bazarr-apply` | compose `run --rm bazarr-config` | container path (`bazarr-config.sh` → `scripts/bazarr-apply.py`, no `curl` needed) |
| `make up-d` | `python scripts/bootstrap.py compose up -d` | starts enabled core runtime services only (never `site`/`cloudflared`) |
| `make up` | `python scripts/bootstrap.py compose up` | starts enabled core runtime services attached |
| `make down` | `python scripts/bootstrap.py compose down` | stops + removes containers across all profiles (no `-v`; data stays) |
| `make restart` | `python scripts/bootstrap.py compose restart` | restarts enabled core runtime services (not `site`/`cloudflared`) |
| `make logs` | `python scripts/bootstrap.py compose logs -f` | follows logs of enabled core runtime services |
| `make pull` | `python scripts/bootstrap.py compose pull` | pulls images for enabled core runtime services |
| `make build` | `python scripts/bootstrap.py compose build` | builds local images for enabled core runtime services (`site` is built by `make site-build`) |
| `make clean` | `python scripts/bootstrap.py compose down -v --remove-orphans` | ⚠ removes the `transcode` volume and orphans; not routine |

Note on `make` on this host: recipes run through `cmd.exe`; `make check`, `make tunnel-*`, `make site-*` work (Git Bash provides `bash` + Docker CLI). If `make bazarr-apply` or `make buildarr-apply` fails under cmd.exe, run the compose command directly (below).

## Direct compose commands

Written out for copy-paste (the `--env-file .env.config` flag is always explicit).

```powershell
# Core stack
docker compose --env-file .env.config up -d
docker compose --env-file .env.config ps
docker compose --env-file .env.config restart radarr
docker compose --env-file .env.config up -d --force-recreate sonarr

# VPN recreate, then re-attach qBittorrent (it lives in vpn's namespace)
docker compose --env-file .env.config up -d --force-recreate vpn
docker inspect -f '{{.State.Health.Status}}' vpn          # wait for "healthy"
docker compose --env-file .env.config --env-file .env.secrets up -d --force-recreate --no-deps qbittorrent

# Advanced services
docker compose --env-file .env.config --profile advanced up -d --no-deps site
docker compose --env-file .env.config --env-file .env.secrets --profile advanced up -d --no-deps cloudflared   # prefer: make tunnel-up
bash scripts/verify-tunnel-env.sh                           # after the line above
docker compose --env-file .env.config --profile advanced run --rm buildarr
docker compose --env-file .env.config --profile advanced run --rm bazarr-config
docker compose --env-file .env.config --profile advanced up -d tdarr    # only when Step 17 is ready (paused)

# Logs
docker logs --tail 100 -f radarr
docker logs --since 24h cloudflared
```

## Scripts

| Script | Run | What it does |
|---|---|---|
| `scripts/bootstrap.py` | `python scripts/bootstrap.py {doctor\|init-secrets\|bootstrap\|apply\|drift\|export}` | cross-platform stdlib orchestrator behind `make doctor` / `init-secrets` / `bootstrap` / `apply` / `plan` / `drift` / `export`; supports `--dry-run`/`--plan`, `--only`, `--skip`, `--no-tunnel`, `--no-restart`, `--strict`, `--json`, `--export` |
| `scripts/bootstrap.cmd` | `.\scripts\bootstrap.cmd [--dry-run]` | Windows `cmd`/PowerShell wrapper for `bootstrap.py bootstrap` without `make` |
| `scripts/apply.cmd` / `.ps1` | `.\scripts\apply.cmd [--dry-run]` or `.\scripts\apply.ps1` | Windows wrappers for `bootstrap.py apply` without `make` |
| `scripts/drift.cmd` / `.ps1` | `.\scripts\drift.cmd [--strict] [--json]` or `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\drift.ps1` | Windows wrappers for `bootstrap.py drift` (`--export <target>` supported too) without `make` |
| `scripts/env-check.sh` | via `make check` | validates `.env.config` + `.env.secrets`; fails on missing/empty/placeholder keys, token in `.env.config`, or any compose variable neither file supplies |
| `scripts/tunnel-up.sh` | via `make tunnel-up` (or `bash scripts/tunnel-up.sh --config` read-only) | starts `cloudflared` with both env files, then verifies |
| `scripts/verify-tunnel-env.sh` | `bash scripts/verify-tunnel-env.sh` (`--wait 40` optional) | checks the `cloudflared` container: running, `TUNNEL_TOKEN` length ≥ 100, a `Registered tunnel connection` logged since container start |
| `scripts/fresh-shell-check.sh` | via `make tunnel-check` | `env -i` run of `docker compose config`; asserts `TUNNEL_TOKEN` length ≥ 100 and 0 unset-variable warnings |
| `scripts/site-check.sh` | via `make site-check` | reads `SITE_ENABLED` and `PUBLIC_*_HOST` from `.env.config`; asserts vhost routing, `no-store`/`noindex`, `/admin.html` & internal API 404s on public host, and `444` on unknown `Host` |
| `scripts/set-cloudflare-tunnel-token.ps1` | `.\scripts\set-cloudflare-tunnel-token.ps1` | hidden prompt → rewrites `CLOUDFLARE_TUNNEL_TOKEN` in `.env.secrets` atomically (keeps BOM/EOL); refuses `.env.config`; prints only the length |
| `scripts/set-cloudflare-tunnel-token.py` | `python scripts/set-cloudflare-tunnel-token.py --target secret [--stdin]` | clipboard variant: extracts the token from the dashboard's `docker run … --token` snippet and stores it in `.env.secrets`; `--stdin` for a hidden prompt. Default `--target config` exists only for upstream use — don't use it here |
| `scripts/set-opensubtitles-secret.cmd` / `.ps1` | double-click the `.cmd`, or `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\set-opensubtitles-secret.ps1` | hidden prompt for `OPENSUBTITLES_USERNAME`/`OPENSUBTITLES_PASSWORD`; atomic rewrite of `.env.secrets`; never echoed |
| `scripts/bazarr-apply.py` | `python scripts/bazarr-apply.py [--dry-run] [--check] [--bazarr-url …] [--profile …] [--langs …]` | unified stdlib Bazarr applier used by `make apply`, `make bazarr-apply` (`bazarr-config.sh`), `make drift`, and `scripts/bazarr-apply.ps1`; pushes links/keys/profile/`embeddedsubtitles`+`opensubtitlescom` and asserts flat provider lists |
| `scripts/bazarr-apply.cmd` / `.ps1` | `.\scripts\bazarr-apply.cmd` (or `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\bazarr-apply.ps1 [-EnvFile …] [-BazarrUrl http://localhost:6767] [-Profile English] [-Langs en]`) | Windows wrapper that delegates to `scripts/bazarr-apply.py` when Python is available (with matching pure-PowerShell fallback). Then restart Bazarr |
| `scripts/qbittorrent-init/90-bind-tun0.sh`, `91-configure-qbt.sh` | automatic on `qbittorrent` start (`/custom-cont-init.d:ro`) | binds `Session\Interface=tun0`, enforces `qBittorrent.conf` defaults (`DefaultSavePath`, `TempPath`, `GlobalMaxRatio=0`, `ShareLimitAction=Stop`, `Port=8694`, `LegalNotice\Accepted=true`, `WebUI\Address=*`, `ServerDomains=*`, `Username`/`Password_PBKDF2` from `.env.secrets`), and ensures `movies`/`tv` in `categories.json` |
| `scripts/overseerr-apply.py` | `python scripts/overseerr-apply.py [--dry-run] [--check]` | cross-platform stdlib Overseerr applier used by `make apply` / `make plan`; reconciles `main` policy/defaults, Plex link + `Movies`/`TV` libraries, Radarr/Sonarr links (`isDefault: true`, `/test` profile lookup), and `public.initialized`; user 1 untouched |
| `scripts/overseerr-user-policy.ps1` | `.\scripts\overseerr-user-policy.ps1 [-WhatIf]` | thin PowerShell wrapper delegating to `scripts/overseerr-apply.py` (with pure-PowerShell fallback for `main` policy fields when Python is unavailable) |
| `scripts/plex-apply.py` | `python scripts/plex-apply.py [--dry-run] [--check] [--no-seed-libraries]` | cross-platform stdlib Plex applier used by `make apply` / `make plan`; enforces `FriendlyName`, `customConnections`, remote access (`32400`), `DlnaEnabled=0`, `AcceptedEULA=1`, and seeds missing `Movies`/`TV` libraries via `PLEX_ADMIN_TOKEN` (or `Preferences.xml` `PlexOnlineToken`) |
| `scripts/maintainerr-apply.py` | `python scripts/maintainerr-apply.py [--dry-run] [--check] [--strict] [--export]` | cross-platform stdlib Maintainerr applier used by `make apply` / `make maintainerr-apply` / `make maintainerr-check` / `make drift` / `make export`; reconciles settings, telemetry, Plex/Radarr/Sonarr/Overseerr integrations, and native YAML retention rules from `maintainerr.yml` |
| `scripts/remove-media.py` | `python scripts/remove-media.py [--list-stuck] [--mode request-only\|full] [--title …\|--request-id …] [--apply]` | dry-run-by-default stdlib helper for cancelling incomplete/non-started Overseerr requests (refunds quota, refuses completed downloads) or comprehensively removing library content across qBittorrent, Radarr/Sonarr (`/media/.trash`), Overseerr, Maintainerr, and Plex; see [Storage Management](Storage-Management.md#manual-removal-procedures-scriptsremove-mediapy) |
| `scripts/cloudflare-edge.py` | `python scripts/cloudflare-edge.py {--plan\|--apply\|--verify\|--discover-ids\|--export}` | stdlib Cloudflare Edge IaC reconciler (`make edge-plan` / `edge-check` / `edge-apply` / `edge-verify` / `make drift` / `make export`); reconciles Tunnel ingress, DNS CNAMEs, and Access apps/policies from `cloudflare-edge.yml` (`--strict` fails on unmanaged entries) |
| `scripts/set-cloudflare-api-token.cmd` / `.ps1` | `.\scripts\set-cloudflare-api-token.cmd` | hidden prompt → stores `CLOUDFLARE_API_TOKEN` + `CLOUDFLARE_ACCESS_ALLOW_EMAIL` in `.env.secrets` atomically; refuses `.env.config` |
| `scripts/overseerr-plex-users.ps1` | `.\scripts\overseerr-plex-users.ps1 -PlexUrl http://localhost:32400` (dry run) / `-Apply` | reference only: reports Overseerr users no longer shared on Plex; `-Apply` disables them; needs `PLEX_ADMIN_TOKEN` |
| `scripts/set-plex-admin-token.ps1` | `.\scripts\set-plex-admin-token.ps1` | hidden prompt → `PLEX_ADMIN_TOKEN` in `.env.secrets` (used by `plex-apply.py`, `overseerr-apply.py` fallback, `site/log_api.py`, and `overseerr-plex-users.ps1`) |
| `scripts/install-skills.cmd` / `.ps1` / `.sh` | `make skills-install` (or `.\scripts\install-skills.cmd [-DryRun] [-Force] [-Verify]`) | links repo-canonical `.agents/skills/*` into `~/.agents/skills/` via Windows junctions or POSIX symlinks (copy fallback with `-Copy`); `-Verify` validates frontmatter & links |
| `scripts/stack-watchdog.ps1` | via Scheduled Task (or directly) | Windows watchdog: starts Docker Desktop if unreachable, then `docker start`s any stopped `unless-stopped`/`always` containers for the project (leaves one-shot containers untouched; logs only actions/errors) |
| `scripts/install-watchdog.ps1` | `.\scripts\install-watchdog.ps1 [-DryRun] [-LockOnLogon] [-Uninstall]` | opt-in Windows Scheduled Task installer for `stack-watchdog.ps1` (at logon + every 5 min, headless) and optional post-logon `LockWorkStation` task; see [Always-On](Always-On.md) for Windows, macOS, and Linux setup |

## Health and diagnostics (PowerShell)

```powershell
# Who is up (and healthy)
docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
docker inspect -f '{{.Name}} {{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}' vpn site

# VPN egress (IP only) and exit country
docker exec vpn wget -qO- https://ipinfo.io/ip
docker exec vpn wget -qO- https://ipinfo.io/country
docker inspect -f '{{.State.Health.Status}}' vpn

# Tunnel health
bash scripts/verify-tunnel-env.sh
docker logs --since 24h cloudflared 2>&1 | Select-String 'Registered tunnel connection|ERR|WRN'
make tunnel-check

# Public endpoints
curl.exe -s -o NUL -w "apex %{http_code}`n" https://cooperstation.stream/
curl.exe -s -o NUL -w "www  %{http_code} -> %{redirect_url}`n" https://www.cooperstation.stream/
curl.exe -s -o NUL -w "overseerr %{http_code} -> %{redirect_url}`n" https://overseerr.cooperstation.stream/
foreach ($h in 'admin','radarr','sonarr','prowlarr','bazarr','qbittorrent','npm','maintainerr') {
  curl.exe -s -o NUL -w "$h %{http_code} -> %{redirect_url}`n" "https://$h.cooperstation.stream/"   # expect 302 -> cloudflareaccess.com
}

# Disk and Docker footprint
Get-PSDrive C,D | Select-Object Name,@{n='UsedGB';e={[math]::Round($_.Used/1GB,1)}},@{n='FreeGB';e={[math]::Round($_.Free/1GB,1)}}
foreach ($d in 'config','media','downloads','transcode') { $s = (Get-ChildItem $d -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum; '{0}: {1:N1} GB' -f $d, ($s/1GB) }
docker system df

# Container log sizes (top 5)
Get-ChildItem "$env:LOCALAPPDATA\Docker\wsl" -Recurse -Filter *-json.log -ErrorAction SilentlyContinue | Sort-Object Length -Descending | Select-Object -First 5 FullName,@{n='MB';e={[math]::Round($_.Length/1MB,1)}}

# Key names in .env.secrets (names only, never values)
Select-String -Path .env.secrets -Pattern '^\s*[A-Z_]+=' | ForEach-Object { ($_.Line -split '=')[0] }

# Recent Arr/Bazarr/Prowlarr backup zips
Get-ChildItem config\radarr\Backups\scheduled,config\sonarr\Backups\scheduled,config\prowlarr\Backups\scheduled -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 6 Directory,Name,LastWriteTime
```

### API read-backs (keys supplied by PowerShell itself, values never printed)

```powershell
# Load keys into variables without echoing anything
$sec = @{}; Get-Content .env.secrets | Where-Object { $_ -match '^\s*([A-Z0-9_]+)=(.*)$' } | ForEach-Object { $sec[$Matches[1]] = $Matches[2].Trim().Trim('"') }

# Radarr / Sonarr / Prowlarr versions and wiring
(Invoke-RestMethod http://localhost:7878/api/v3/system/status -Headers @{ 'X-Api-Key' = $sec.RADARR_API_KEY }).version
(Invoke-RestMethod http://localhost:7878/api/v3/rootfolder -Headers @{ 'X-Api-Key' = $sec.RADARR_API_KEY }) | Select-Object path,accessible
(Invoke-RestMethod http://localhost:7878/api/v3/downloadclient -Headers @{ 'X-Api-Key' = $sec.RADARR_API_KEY }) | Select-Object name,enable
(Invoke-RestMethod http://localhost:7878/api/v3/indexer -Headers @{ 'X-Api-Key' = $sec.RADARR_API_KEY }) | Select-Object name,enableAutomaticSearch,priority
(Invoke-RestMethod http://localhost:8989/api/v3/indexer -Headers @{ 'X-Api-Key' = $sec.SONARR_API_KEY }) | Select-Object name,enableAutomaticSearch,priority
(Invoke-RestMethod http://localhost:9696/api/v1/applications -Headers @{ 'X-Api-Key' = $sec.PROWLARR_API_KEY }) | Select-Object name,syncLevel
(Invoke-RestMethod http://localhost:9696/api/v1/indexer -Headers @{ 'X-Api-Key' = $sec.PROWLARR_API_KEY }) | Select-Object name,enable,priority

# Bazarr: signalr badges, language profiles, provider list (flat?)
Invoke-RestMethod http://localhost:6767/api/badges -Headers @{ 'X-API-KEY' = $sec.BAZARR_API_KEY }
Invoke-RestMethod http://localhost:6767/api/system/languages/profiles -Headers @{ 'X-API-KEY' = $sec.BAZARR_API_KEY } | Select-Object profileId,name
$j = Invoke-RestMethod http://localhost:6767/api/system/settings -Headers @{ 'X-API-KEY' = $sec.BAZARR_API_KEY }
$j.general | Select-Object enabled_integrations,enabled_providers,use_radarr,use_sonarr,movie_default_profile,serie_default_profile

# Overseerr: default policy (admin key from its own settings.json)
$ov = Get-Content config/overseerr/settings.json -Raw | ConvertFrom-Json
$ov.main | Select-Object defaultPermissions,newPlexLogin,localLogin,defaultQuotas,applicationUrl
(Invoke-RestMethod http://localhost:5055/api/v1/user/1 -Headers @{ 'X-Api-Key' = $ov.main.apiKey }) | Select-Object id,displayName,permissions

# qBittorrent 5.3.x: list categories / torrents (login with .env.secrets credentials; cookie jar stays temp)
# (v5.3+ returns HTTP 204 with cookie QBT_SID_8080 and requires Referer/Origin headers)
$jar = "$env:TEMP\qbt_cookies.txt"
curl.exe -s -c $jar -X POST "http://localhost:8080/api/v2/auth/login" -H "Referer: http://localhost:8080" -H "Origin: http://localhost:8080" --data-urlencode "username=$($sec.QBITTORRENT_USERNAME)" --data-urlencode "password=$($sec.QBITTORRENT_PASSWORD)"
curl.exe -s -b $jar http://localhost:8080/api/v2/torrents/categories          # {"movies":{...},"tv":{...}}
curl.exe -s -b $jar http://localhost:8080/api/v2/torrents/info | ConvertFrom-Json | Select-Object name,state,category,progress,size
Remove-Item $jar -ErrorAction SilentlyContinue

# Plex identity (XML, version only)
([xml](Invoke-WebRequest http://localhost:32400/identity -UseBasicParsing).Content).MediaContainer.version
```

`config/overseerr/settings.json` contains the API key — never `Get-Content` it raw into a transcript; the first line above loads it into a variable only.

## Restart / recreate one service

| Goal | Command |
|---|---|
| restart (same config) | `docker compose --env-file .env.config restart <svc>` |
| recreate (pick up `.env.config` or compose change) | `docker compose --env-file .env.config up -d --force-recreate <svc>` |
| recreate vpn and re-attach qBittorrent | see the two-line block above |
| tunnel | `make tunnel-up` |
| site | `make site-build` |
| verify nothing is missing from env | `make check` |
