# Cooper Station — Plex Server Documentation

**This folder is the single source of truth for running, maintaining and troubleshooting the server.**
If something on the box is not written down here, it is not part of the system.

| | |
|---|---|
| **Host** | `Endurance` (Windows 11 Pro, Docker Desktop, WSL2) |
| **Repo** | `C:\plex-server\orbital-media-station` — `github.com/ehmjayy/orbital-media-station`, branch `main` |
| **Public edge** | `https://cooperstation.stream` (Cloudflare Tunnel, no router ports) |
| **Compose file** | `docker-compose.yml` in the repo root (10 core services + `advanced` profile) |
| **Last full doc pass** | 2026-12-16 — reconciled with the live stack (see [Decision Log](Decision-Log.md)) |

## Start here (by task)

| I need to… | Read |
|---|---|
| Understand what runs where and how a request becomes a streamed movie | [Architecture](Architecture.md) |
| Do the routine checks (weekly / monthly) | [Health Watch-List](Health-Watch-List.md) |
| Fix something that is broken | [Troubleshooting](Troubleshooting.md) → [Command Reference](Command-Reference.md) |
| Change configuration/env files or the VPN | [Configuration](Configuration.md) |
| Understand hosts, DNS, Cloudflare Tunnel, Access, VPN egress | [Networking](Networking.md) |
| Look up one service (ports, volumes, settings, where its config lives) | [Services](Services.md) |
| Add/remove a user or change the default policy | [User Management](User-Management.md) |
| Back up, update, restore, rotate a secret | [Maintenance](Maintenance.md) |
| Keep Docker and the stack always running (Windows/macOS/Linux) | [Always-On](Always-On.md) |
| Know where files live and how to migrate media to the NAS | [Storage](Storage.md) |
| See why a decision was made / what changed | [Decision Log](Decision-Log.md) |
| See what is planned or not built yet | [Future](Future.md) |

## The documentation set

| File | What it covers |
|---|---|
| [Architecture.md](Architecture.md) | Component diagram, data flow (request → stream), network topology, profiles, what is *not* running |
| [Services.md](Services.md) | Every container: image, ports, volumes, env, configuration source of truth, and the account/access details |
| [Configuration.md](Configuration.md) | `.env.config` vs `.env.secrets` (key-by-key, no values), how to change each, `buildarr.yml`, `bazarr-config.sh`, `make` targets, scripts |
| [Networking.md](Networking.md) | `proxy` network, Cloudflare Tunnel routes, Cloudflare Access, public page rule, VPN egress + kill switch, NPM's remaining role, authentication model |
| [Storage.md](Storage.md) | Directory layout, `MEDIA_ROOT`/`DOWNLOAD_ROOT`/`CONFIG_ROOT`, paths inside containers, backups, moving the data drive, pre-stack library on `D:` |
| [Maintenance.md](Maintenance.md) | Backups, updates, logs, restarting one service, secret rotation, updates-as-code, restore |
| [Always-On.md](Always-On.md) | Cross-platform (Windows, macOS, Linux) auto-start, Resource Saver, watchdogs, sleep/update, and power-recovery setup |
| [User-Management.md](User-Management.md) | Provisioning model, default permissions/quotas, per-user overrides, adding/removing users |
| [Health-Watch-List.md](Health-Watch-List.md) | Prioritized "what to look at": weekly, monthly, when something breaks, plus risk list |
| [Troubleshooting.md](Troubleshooting.md) | Symptom → cause → fix table, known API quirks, end-to-end verification |
| [Command-Reference.md](Command-Reference.md) | Every `make` target and script, plus copy-paste PowerShell diagnostics |
| [Decision-Log.md](Decision-Log.md) | Phases 1–4, why things are the way they are, superseded ideas |
| [Future.md](Future.md) | Not built yet: NAS migration, Tdarr, storage management, notifications |
| [Specs.md](Specs.md) | Index of this documentation set (kept for links from `plans/`) |

### Related material outside `docs/`

- [`plans/setup/00-SETUP.md`](../plans/setup/00-SETUP.md) — the step-by-step build roadmap (phases, step 1–17, status). Steps are history; `docs/` is current state.
- [`plans/NAMING.md`](../plans/NAMING.md) — host/NAS/domain naming.
- [`docs/Storage-Management.md`](Storage-Management.md) — storage-management options research (decision pending, owned by another thread).
- [`README.md`](../README.md) — repository entry point.

## House rules

1. **No secrets in anything tracked.** `.env.config` is committed and keyless (beyond usernames); keys, tokens, passwords, claim codes live in `.env.secrets` (gitignored). Docs name keys, never values.
2. **No LAN IPs, ports, internal hostnames or admin URLs on the public landing page** (`site/index.html`). Public links are Plex and Overseerr only.
3. Commands in these docs are written for the **Windows PowerShell** on Endurance (`C:\plex-server\orbital-media-station`) and for `make` (Git Bash on PATH). Use them as written.
4. Single maintainer workflow: commit and push directly to `main`. No branches, no PRs.
5. Left off the repo on purpose: `STATUS.md` (working state), `gluetun-readme.md` (untracked), `site/assets/style.css` edits owned by another thread, `config/*` (runtime data, gitignored).
