---
name: plex-admin-bootstrap
description: >-
  Bring up Cooper Station (ultimate-plex-stack) on a fresh host or migrate an
  existing stack from backups. Use when the user asks to set up a new server,
  bootstrap from scratch, migrate/move hosts, restore config/ backups, or
  initialize .env.config/.env.secrets and run make doctor/bootstrap/apply/drift.
  Inherits plex-admin shared conventions. Do NOT use for routine single-service
  operations on an already running host (use plex-admin) or unrelated stacks.
---

# Cooper Station Bootstrap & Host Migration

Guided bring-up and migration skill for `ultimate-plex-stack`. Inherit
[Shared conventions](../plex-admin/SKILL.md#shared-conventions-golden-rules--inherited-by-all-sibling-skills)
and the [Documentation loop](../plex-admin/SKILL.md#documentation-loop--mandatory--docs-stays-the-source-of-truth)
from [`plex-admin`](../plex-admin/SKILL.md) — never duplicate golden rules or
print `.env.secrets` values.

*Link note:* Markdown links below are repo-relative from
`.agents/skills/plex-admin-bootstrap/`. When loaded globally via
`~/.agents/skills/plex-admin-bootstrap`, resolve `docs/` and `scripts/` paths
against your `ultimate-plex-stack` clone root.

Key references: [docs/Configuration.md](../../../docs/Configuration.md) ·
[docs/Command-Reference.md](../../../docs/Command-Reference.md) ·
[docs/Maintenance.md](../../../docs/Maintenance.md#backups) ·
[docs/Storage.md](../../../docs/Storage.md#moving-the-data-drive-cutover-done-2026-12-16-repeat-for-a-bigger-disk-or-nas) ·
[docs/Networking.md](../../../docs/Networking.md).

## Step 0 — Triage (ask first, before mutating state)

Before running commands or touching `.env.*`/`config/`, ask the user which path
applies:

- **(A) Fresh ground-up setup:** bringing up a brand-new stack from scratch on a
  clean host.
- **(B) Host migration:** moving an existing Cooper Station /
  `ultimate-plex-stack` instance (with `config/` backups + media) onto a new
  host.

---

## Path A — Fresh ground-up setup

### 1. Host prerequisites & storage
- Run `make doctor` (or `python scripts/bootstrap.py doctor`) to verify Docker,
  Compose v2, Python >= 3.10, `bash`, and `make`.
- Ensure `MEDIA_ROOT` and `DOWNLOAD_ROOT` sit on the **same local filesystem**
  (NTFS on Windows, POSIX FS on Linux/macOS — never exFAT) so `/media/downloads`
  hardlinks into `/media/{movies,tv}`.
- Optional skill wiring on the new host: run `make skills-install` (or
  `.\scripts\install-skills.cmd` / `bash scripts/install-skills.sh`).

### 2. Create `.env.config` and populate `.env.secrets` safely
- Copy [`.env.config.example`](../../../.env.config.example) → `.env.config`
  (tracked/keyless) and set host values: `PUID`, `PGID`, `TZ`, `MEDIA_ROOT`,
  `DOWNLOAD_ROOT`, `CONFIG_ROOT`, `PLEX_FRIENDLY_NAME`, `PLEX_LAN_URL`,
  `DOMAIN`/`PUBLIC_*`, and Cloudflare IDs (`CLOUDFLARE_ACCOUNT_ID`,
  `CLOUDFLARE_ZONE_ID`, `CLOUDFLARE_TUNNEL_ID`, `CLOUDFLARE_ACCESS_TEAM_DOMAIN`
  — or discover via `python scripts/cloudflare-edge.py --discover-ids --write-config`).
- Seed [`.env.secrets.example`](../../../.env.secrets.example) → `.env.secrets`:
  run `python scripts/bootstrap.py init-secrets --from-example` (or `make
  init-secrets`) to generate random internal API keys and UI logins without
  printing values.
- Populate external secrets **without echoing** into chat or shell history:
  - IVPN WireGuard (`WIREGUARD_PRIVATE_KEY`, `WIREGUARD_ADDRESSES`,
    `WIREGUARD_PRESHARED_KEY`) from an IVPN WireGuard `.conf` (quantum-resistant
    enabled).
  - `PLEX_CLAIM` from `https://www.plex.tv/claim` (valid ~4 min; grab right
    before `make bootstrap`).
  - Hidden-input scripts: `scripts/set-cloudflare-tunnel-token.ps1` (or
    `.py --target secret`), `scripts/set-cloudflare-api-token.cmd`,
    `scripts/set-opensubtitles-secret.cmd` *(optional)*,
    `scripts/set-plex-admin-token.ps1`.

### 3. Converge stack & edge
1. `make check` — verify env completeness, placeholder checks, and token
   placement (`.env.secrets` only).
2. `make bootstrap` — creates `proxy`, host dirs, seeds `config.xml` /
   `config.yaml` API keys, starts the 10 core services, waits healthy.
3. `make plan` (dry-run preview), then `make apply` — runs `buildarr-apply`,
   `bazarr-apply` (+ `bazarr` restart), `qbit-apply`, `overseerr-apply`,
   `plex-apply`, `maintainerr-apply`, `edge-apply` (when edge credentials are
   set), and `site` + `tunnel-up` (`--no-tunnel` if testing locally first).

### 4. Unavoidable manual steps
- **Plex shares & remote access:** Sign in on Plex, share libraries with
  friends on `plex.tv`, and forward **TCP `32400`** on the router to the host
  for native Plex remote access (never proxy Plex through Cloudflare).
- **Cloudflare Tunnel / Access (if new tunnel):** Verify Google IdP and Access
  app policy via `make edge-plan` → `make edge-apply` → `make edge-verify`.

### 5. `site/` handoff (custom UI)
- If deploying the public landing / admin status portal, load
  [`plex-admin-site`](../plex-admin-site/SKILL.md) to author custom-styled
  pages under `${CONFIG_ROOT}/site/pages/`, set `SITE_ENABLED=true` in
  `.env.config`, then run `make site-build` → `make site-check` →
  `make edge-apply` → `make edge-verify`.
- If `site` is not used on this host, keep `SITE_ENABLED=false` (default in
  `.env.config.example`); `make apply` and `make edge-apply` skip `site` and
  `site` edge routes cleanly.

### 6. Verify (Path A)
- Run **Verification checklist** below before handing back the host.

---

## Path B — Migration from an existing host

### 1. Cutover & storage guard (before starting containers)
- **Stop the old host first:** Confirm `cloudflared`, `vpn`, and `qbittorrent`
  are stopped on the source host before running `make edge-apply` or `make
  apply` on the new host. Two live `cloudflared` connectors with the same
  tunnel token split live traffic across hosts.
- **Mount media before start:** Attach/mount `MEDIA_ROOT` (same NTFS/POSIX
  filesystem for `movies`, `tv`, `downloads`) *before* starting Docker
  containers so Radarr/Sonarr/Plex do not mark libraries missing.

### 2. Restore `config/` backups & `.env.secrets` (new stack stopped)
- Ensure nothing is running on the new host (`make down` if needed).
- Restore `config/` from a consistent backup (see
  [docs/Maintenance.md § Backups](../../../docs/Maintenance.md#backups)), skipping
  `Cache`, `Codecs`, `Crash Reports`, and `*.log`:
  - **Plex:** `config/plex/` (keeps `Preferences.xml` `PlexOnlineToken` +
    `MachineIdentifier`, DB, metadata, watch history, and friend shares — no new
    `PLEX_CLAIM` needed unless re-claiming).
  - **Arrs & Bazarr:** `config/{radarr,sonarr,prowlarr,bazarr}/` (or restore
    their backup zips).
  - **Overseerr:** `config/overseerr/settings.json` + `db/db.sqlite3`.
  - **Maintainerr, qBittorrent, NPM:** `config/maintainerr/` (DB + exclusions),
    `config/qbittorrent/`, `config/npm/`.
  - **SQLite WAL safety:** If backups were taken while containers were running,
    remove stale `*-wal` / `*-shm` sidecar files before starting containers.
- **Restore `.env.secrets` offline** (from password manager, never via chat).
  **Key-mismatch rule:** `make bootstrap` checks `.env.secrets` against restored
  `config/{prowlarr,radarr,sonarr}/config.xml` and
  `config/bazarr/config/config.yaml` and **aborts on mismatch** rather than
  overwriting app configs. If `.env.secrets` is missing or mismatches, treat the
  **restored `config/`** as authoritative and update `.env.secrets` to match
  (so Overseerr/Maintainerr/Arr links stay intact) — never print secret values.

### 3. Update host-specific `.env.config`
- Copy `.env.config` from the source repo (or `.env.config.example`) and update
  only host-specific keys: `MEDIA_ROOT`, `DOWNLOAD_ROOT` (keep under
  `MEDIA_ROOT`), `CONFIG_ROOT`, `PLEX_LAN_URL` (new host LAN IP), `PUID`,
  `PGID`, `TZ` (and `DOMAIN` / `PUBLIC_*` only if changing domains).

### 4. Run P1–P5 convergence pipeline
Run in order from the new repo root:
1. `make doctor` — confirm Docker, Compose, Python, `make`, and `bash`.
2. `make check` — confirm `.env.config` + `.env.secrets` completeness and
   interpolation.
3. `make bootstrap` — verifies restored `config.xml` / `config.yaml` keys match
   `.env.secrets`, creates `proxy` / dirs, starts core 10, waits healthy.
4. `make apply` — idempotently reconciles Buildarr, Bazarr (+ restart),
   qBittorrent (`tun0`), Overseerr, Plex (`customConnections` → new LAN URL),
   and Maintainerr against the restored state.
5. `make edge-apply` — ensures Cloudflare Tunnel ingress, DNS CNAMEs, and
   Access policies match [`cloudflare-edge.yml`](../../../cloudflare-edge.yml)
   (run `make edge-plan` first if changing domains/tunnel IDs).
6. `make drift` — confirm `0` (in sync) across all layers (`--strict` optional
   to audit any unmanaged UI additions).

### 5. `site/` migration handoff (custom UI)
- Restore any custom `index.html`, `admin.html`, `assets/`, `favicon.svg`, and
  `robots.txt` into `${CONFIG_ROOT}/site/pages/` plus
  `config/site/station-log.json`, then load
  [`plex-admin-site`](../plex-admin-site/SKILL.md) to update domain links,
  set `SITE_ENABLED=true`, and run `make site-build` → `make site-check` →
  `make edge-verify`.
- Set `SITE_ENABLED=false` if `site` is not used on the new host.

---

## Verification checklist (both paths)

1. `make check` and `make drift` exit `0` (no secrets printed).
2. `docker ps`: 10 core + `cloudflared` (+ `site` if enabled) `Up`; `vpn`,
   `maintainerr`, and `site` `healthy`.
3. VPN & kill switch: `docker exec vpn wget -qO- https://ipinfo.io/ip` returns
   IVPN exit IP (`CH`), and `docker logs qbittorrent` confirms
   `Session\Interface -> tun0`.
4. Edge & site: `make tunnel-check`, `make edge-verify` (11 hostnames: apex `200`,
   `www` `301`, `overseerr.` `307`, 8 admin hosts `302 → Access`), and
   `make site-check` (if `site` enabled).
5. Hardlinks & remote access: Plex remote access green on TCP `32400`; test a
   cross-folder hardlink inside `radarr` between `/media/downloads` and
   `/media/movies` if storage changed.
