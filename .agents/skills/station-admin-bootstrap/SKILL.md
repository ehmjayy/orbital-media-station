---
name: station-admin-bootstrap
description: >-
  Bring up Orbital Media Station on a fresh host or migrate an
  existing stack from backups. Use when the user asks to set up a new server,
  bootstrap from scratch, migrate/move hosts, restore config/ backups, or
  initialize .env.config/.env.secrets and run make doctor/bootstrap/apply/drift.
  Inherits station-admin shared conventions. Do NOT use for routine single-service
  operations on an already running host (use station-admin) or unrelated stacks.
---

# Orbital Media Station Bootstrap & Host Migration

Guided bring-up and migration skill for `orbital-media-station`. Inherit
[Shared conventions](../station-admin/SKILL.md#shared-conventions-golden-rules--inherited-by-all-sibling-skills)
and the [Documentation loop](../station-admin/SKILL.md#documentation-loop--mandatory--docs-stays-the-source-of-truth)
from [`station-admin`](../station-admin/SKILL.md) — never duplicate golden rules or
print `.env.secrets` values.

*Link note:* Markdown links below are repo-relative from
`.agents/skills/station-admin-bootstrap/`. When loaded globally via
`~/.agents/skills/station-admin-bootstrap`, resolve `docs/` and `scripts/` paths
against your `orbital-media-station` clone root.

Key references: [docs/Configuration.md](../../../docs/Configuration.md) ·
[docs/Command-Reference.md](../../../docs/Command-Reference.md) ·
[docs/Maintenance.md](../../../docs/Maintenance.md#backups) ·
[docs/Storage.md](../../../docs/Storage.md#moving-the-data-drive-cutover-done-2026-12-16-repeat-for-a-bigger-disk-or-nas) ·
[docs/Networking.md](../../../docs/Networking.md).

## Step 0 — Triage & Service Selection (ask first, before mutating state)

Before running commands or touching `.env.*`/`config/`, confirm two things with
the user:

1. **Setup path:**
   - **(A) Fresh ground-up setup:** bringing up a brand-new stack from scratch on
     a clean host.
   - **(B) Host migration:** moving an existing Cooper Station /
     `orbital-media-station` instance (with `config/` backups + media) onto a new
     host.
2. **Enabled service set (`*_ENABLED` in `.env.config`):**
   - Present the toggles from `.env.config.example` so the user only configures
     and provides secrets for services they actually want:
     - **Fresh-clone defaults (`true`):** `PLEX_ENABLED`, `VPN_ENABLED`,
       `QBITTORRENT_ENABLED`, `RADARR_ENABLED`, `SONARR_ENABLED`,
       `PROWLARR_ENABLED`, `BAZARR_ENABLED`, `OVERSEERR_ENABLED`.
     - **Fresh-clone defaults (`false`):** `MAINTAINERR_ENABLED`, `NPM_ENABLED`,
       `CLOUDFLARED_ENABLED` (LAN-only until set `true`), `SITE_ENABLED`,
       `TDARR_ENABLED`.
   - Enforce dependencies before writing `.env.config` (`make check` also checks
     these): `qbittorrent` → requires `vpn`; `bazarr` → `radarr` and/or
     `sonarr`; `overseerr` → `plex`; `maintainerr` → `plex` + (`radarr` and/or
     `sonarr`); `site` → `cloudflared` or `npm`.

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
  (tracked/keyless), set the chosen `*_ENABLED` toggles, and set host values
  for **enabled services only**:
  - Always: `PUID`, `PGID`, `TZ`, `CONFIG_ROOT` (+ `MEDIA_ROOT`/`DOWNLOAD_ROOT`
    when media/download services are enabled).
  - When `PLEX_ENABLED=true`: `PLEX_FRIENDLY_NAME`, `PLEX_LAN_URL`,
    `PLEX_SCAN_INTERVAL`.
  - When `VPN_ENABLED=true`: `VPN_PROVIDER`, `VPN_PROTOCOL`, `VPN_SERVER_CITIES`.
  - When `BAZARR_ENABLED=true`: `BAZARR_SUBTITLE_PROFILE`, `BAZARR_SUBTITLE_LANGS`.
  - When `CLOUDFLARED_ENABLED=true`: `DOMAIN`, `PUBLIC_*_HOST`, and Cloudflare
    IDs (`CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_ZONE_ID`, `CLOUDFLARE_TUNNEL_ID`,
    `CLOUDFLARE_ACCESS_TEAM_DOMAIN` — or discover via
    `python scripts/cloudflare-edge.py --discover-ids --write-config`). When
    `CLOUDFLARED_ENABLED=false` (LAN-only mode), none of these are required.
- Seed [`.env.secrets.example`](../../../.env.secrets.example) → `.env.secrets`:
  run `python scripts/bootstrap.py init-secrets --from-example` (or `make
  init-secrets`) to generate random internal API keys and UI logins for
  enabled services without printing values.
- Populate external secrets **only for enabled services** without echoing into
  chat or shell history:
  - If `VPN_ENABLED=true`: IVPN WireGuard (`WIREGUARD_PRIVATE_KEY`,
    `WIREGUARD_ADDRESSES`, `WIREGUARD_PRESHARED_KEY`) from an IVPN WireGuard
    `.conf` (quantum-resistant enabled).
  - If `PLEX_ENABLED=true`: `PLEX_CLAIM` from `https://www.plex.tv/claim`
    (valid ~4 min; grab right before `make bootstrap`).
  - Hidden-input scripts (when applicable): `scripts/set-cloudflare-tunnel-token.ps1`
    / `.py --target secret` (`CLOUDFLARED_ENABLED=true`),
    `scripts/set-cloudflare-api-token.cmd` (`CLOUDFLARED_ENABLED=true`),
    `scripts/set-opensubtitles-secret.cmd` *(optional, Bazarr)*,
    `scripts/set-plex-admin-token.ps1` *(optional, Plex/Maintainerr/Site)*.
- **Back up `.env.secrets` offline now:** Once initial internal keys (`make
  init-secrets`) and external secrets are populated, remind the user to store
  the full `.env.secrets` in their password manager (e.g., 1Password) since it
  is gitignored and not in Git.

### 3. Converge stack & edge
1. `make check` — verify enabled-service env completeness, dependency rules,
   placeholder checks, and token placement (`.env.secrets` only).
2. `make bootstrap` — creates `proxy`, host dirs for enabled services, seeds
   enabled `config.xml` / `config.yaml` API keys, starts enabled core runtime
   services, and waits healthy.
3. `make plan` (dry-run preview), then `make apply` — runs appliers for enabled
   services only (`buildarr-apply`, `bazarr-apply` + `bazarr` restart,
   `qbit-apply`, `overseerr-apply`, `plex-apply`, `maintainerr-apply`),
   `edge-apply` (when `CLOUDFLARED_ENABLED=true` and edge credentials are set),
   and `site` + `tunnel-up` (skips `cloudflared` automatically when
   `CLOUDFLARED_ENABLED=false` or `--no-tunnel`).

### 4. Unavoidable manual steps
- **Plex shares & remote access:** Sign in on Plex, share libraries with
  friends on `plex.tv`, and forward **TCP `32400`** on the router to the host
  for native Plex remote access (never proxy Plex through Cloudflare).
- **Cloudflare Tunnel / Access (if new tunnel):** Verify Google IdP and Access
  app policy via `make edge-plan` → `make edge-apply` → `make edge-verify`.

### 5. `site/` handoff (custom UI)
- If deploying the public landing / admin status portal, load
  [`station-admin-site`](../station-admin-site/SKILL.md) to author custom-styled
  pages under `${CONFIG_ROOT}/site/pages/` (or in a separate private instance
  repo synced via `make instance-sync` / `scripts/sync-instance.py`), set
  `SITE_ENABLED=true` in `.env.config`, then run `make site-build` →
  `make site-check` → `make edge-apply` → `make edge-verify`.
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
  (so Overseerr/Maintainerr/Arr links stay intact) — never print secret values,
  and remind the user to update their password-manager backup of `.env.secrets`
  afterward.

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
- If you keep `.env.config` and `site/` in a private instance repo, run
  `make instance-sync` (set `INSTANCE_DIR` or pass `--instance-dir <path>` to
  `scripts/sync-instance.py`; `--dry-run` previews changes). It copies
  `.env.config` and **mirrors** `<instance-dir>/site/` →
  `${CONFIG_ROOT}/site/pages/` (removing extra files in the target dir) while
  preserving `.env.secrets` and `config/site/station-log.json`.
- Otherwise, restore any custom `index.html`, `admin.html`, `assets/`,
  `favicon.svg`, and `robots.txt` (plus any PWA manifests/service workers) into
  `${CONFIG_ROOT}/site/pages/` plus `config/site/station-log.json`.
- Then load [`station-admin-site`](../station-admin-site/SKILL.md) to update
  domain links, set `SITE_ENABLED=true`, and run `make site-build` →
  `make site-check` → `make edge-verify`.
- Set `SITE_ENABLED=false` if `site` is not used on the new host.

---

## Verification checklist (both paths, scoped to enabled services)

1. `make check` and `make drift` exit `0` (no secrets printed; disabled services
   report `[skip]`).
2. `docker ps`: enabled core containers + enabled edge/site containers `Up`;
   `vpn`, `maintainerr`, and `site` `healthy` when enabled.
3. VPN & kill switch (when `VPN_ENABLED=true` / `QBITTORRENT_ENABLED=true`):
   `docker exec vpn wget -qO- https://ipinfo.io/ip` returns IVPN exit IP (`CH`),
   and `docker logs qbittorrent` confirms `Session\Interface -> tun0`.
4. Edge & site (when `CLOUDFLARED_ENABLED=true`): `make tunnel-check`,
   `make edge-verify` (enabled hostnames only), and `make site-check` (if
   `SITE_ENABLED=true`).
5. Hardlinks & remote access (when `PLEX_ENABLED=true`): Plex remote access
   green on TCP `32400`; test a cross-folder hardlink inside `radarr` between
   `/media/downloads` and `/media/movies` if storage changed.

---

## Optional: Always-on / unattended boot (Windows, macOS, Linux)

After the stack verifies clean, offer to configure host-level always-on startup
(opt-in only; never automate credentials or firmware mutations). Full guide:
[docs/Always-On.md](../../../docs/Always-On.md).

- **Windows (Docker Desktop — recommended pattern):**
  - Use Sysinternals **Autologon** (encrypted LSA secret, never plaintext
    registry password) so Docker Desktop and user-level services keep a full
    interactive desktop session across updates.
  - Disable Docker Desktop **Resource Saver** (`UseResourceSaver: false`) and
    keep `AutoStart: true`.
  - Register the opt-in watchdog task via
    `.\scripts\install-watchdog.ps1 -LockOnLogon` (preview with `-DryRun`;
    monitors Docker Desktop and all `unless-stopped`/`always` project
    containers, including `site` and `cloudflared`, without recreating them).
  - Disable AC sleep/hibernate, set Windows Update Active Hours, and enable
    BIOS **Restore on AC Power Loss** (or laptop **Wake on AC**).
- **macOS (Docker Desktop):**
  - Enable Docker Desktop start-at-login and disable **Resource Saver**
    (`UseResourceSaver: false`).
  - Configure `pmset` (`sleep 0`, `autorestart 1` on desktops) and optionally
    add a 5-minute `launchd` LaunchAgent watchdog.
  - Note the **FileVault trade-off**: macOS Automatic Login only works when
    FileVault is off.
- **Linux (native Docker Engine):**
  - Prefer native `dockerd` with `sudo systemctl enable --now docker` — no
    desktop session or auto-login is needed (`unless-stopped` brings the stack
    up at boot). Mask sleep/suspend targets on desktop installs and enable BIOS
    **Restore on AC Power Loss**.
- **All platforms:** Do not add redundant watchdogs for companion host apps
  that already register their own Scheduled Task / `launchd` / `systemd`
  watchdog (e.g., T3 Code).
