**Navigation:** _Start_ | [Next: Step 1 – Hardware & OS Verification →](01-hardware-os-verification.md)

> **Tracker (updated 2026-12-16):** GitHub Issues are **enabled** on this repo (re-enabled 2026-12-16) and are the place for open questions and new work — e.g. #2 is the Usenet spike. This page + the step files (and the `plans/setup/` checkbox statuses) remain the roadmap. Live thread state lives in the local `STATUS.md` (not committed). Legend: `[COMPLETE]`, `[PARTIAL]` (waiting on the user or a real event), `[DEFERRED]` (user choice, revisit later), `[PLANNED]` (optional or future work), `[DROPPED]` (decision changed, kept for record only). Detail links point at `NN-*.md` in this folder.

# Ultimate Plex Stack - High-Level Implementation Plan

This document outlines the high-level step-by-step plan for implementing the Ultimate Plex Media Stack as specified in `docs/Specs.md` and `docs/Configuration.md`. 

**Note:** We will create individual detailed comprehensive plans for each phase of this high-level setup plan in separate documents.

## Phase 1: Preparation & Infrastructure

1.  **Hardware & OS Verification** [COMPLETE] ([Detail](01-hardware-os-verification.md))
    *   Confirm Windows 11 Pro host requirements.
    *   Verify Docker Desktop installation and configuration (WSL2 backend).
    *   Ensure sufficient local storage availability (SSD for configs/cache).

2.  **Network Planning** [COMPLETE] ([Detail](02-network-planning.md))
    *   Verify VPN subscription and credentials (for download clients).
    *   Determine domain name strategy (custom domain vs. local IP).
    *   Plan internal Docker network structure (`plex-stack`).

## Phase 2: Environment & Storage Configuration

3.  **Environment Configuration** [COMPLETE] ([Detail](03-environment-configuration.md))
    *   Create `.env.config` and `.env.secrets` (see detailed guidance in Step 3 and in `docs/Configuration.md`).
    *   Use the tracked templates as a starting point:
        *   Copy `.env.config.example` → `.env.config` and adjust non-secret values.
        *   Copy `.env.secrets.example` → `.env.secrets` and fill in real secret values (never commit).
    *   Populate **non-secret configuration** in `.env.config`:
        *   User/Group IDs (`PUID`, `PGID`).
        *   Timezone (`TZ`).
        *   Media and download paths.
        *   Domain and ACME email.
        *   VPN provider settings and other feature flags.
    *   Populate **secret values** (VPN credentials, access tokens, API keys, Plex claim token, etc.) in `.env.secrets` (this file is `.gitignored`).
    *   Run `make check` to validate that both env files exist and contain the expected keys before starting the stack.
    *   **Note:** Plex Claim Token is configured just-in-time in Step 7 due to its 4-minute expiration window.
    *   **Agent Instructions:** For any **secret** values, instruct the user exactly which keys to add or update in `.env.secrets` and wait for confirmation. For **non-secret configuration**, you may directly modify `.env.config` as needed when applying this plan.

4.  **Local Directory Structure Setup** [COMPLETE] ([Detail](04-local-directory-structure.md))
    *   Create host directory hierarchy for persistence:
        *   `config/` (Application data) - 11 subdirectories created.
        *   `downloads/` (Temporary download cache) - 3 subdirectories created.
        *   `transcode/` (Plex transcode buffer) - created.
        *   `media/` (Initial local media library roots) - 2 subdirectories created.

## Phase 3: Networking & Security Layer

5.  **VPN Gateway Deployment** [COMPLETE] ([Detail](05-vpn-gateway-deployment.md))
    *   Deploy VPN container (gluetun). **IVPN WireGuard since 2026-12-16** (initial deployment was NordVPN OpenVPN).
    *   Configure firewall/iptables "kill switch" rules (built-in; verified with a throwaway Gluetun).
    *   Verify secure connection and IP masking (IVPN Zurich 141.255.166.195; initial NordVPN 185.153.177.180).

6.  **Reverse Proxy Deployment** [COMPLETE] ([Detail](06-reverse-proxy-deployment.md))
    *   Deploy Nginx Proxy Manager.
    *   Configure initial admin access.
    *   Set up SSL certificate generation (Let's Encrypt).

## Phase 4: Core Services Deployment

7.  **Plex Media Server** [COMPLETE] ([Detail](07-plex-media-server.md))
    *   Deploy Plex container (`core` profile).
    *   Verify Web UI access.
    *   Claim server and configure initial libraries.

8.  **Content Acquisition Services (VPN-Routed)** [COMPLETE] ([Detail](08-content-acquisition-services.md))
    *   Deploy qBittorrent and/or NZBGet.
    *   **Crucial:** Verify routing through VPN container (`network_mode: service:vpn`).
    *   Test kill switch functionality.

## Phase 5: Management & Automation

9.  **Indexer Management** [COMPLETE] ([Detail](09-indexer-management.md))
    *   Deploy Prowlarr.
    *   Configure indexers (torrent/usenet sites).

10. **Configuration Automation (Buildarr)** [COMPLETE] ([Detail](10-buildarr-automation.md))
    *   Introduce Buildarr as a Dockerized, one-shot configuration tool for Prowlarr/Radarr/Sonarr (and optionally Bazarr).
    *   Create and version-control a minimal `buildarr.yml` (global settings + basic Prowlarr connectivity).
    *   Establish the `docker compose run --rm buildarr apply` workflow.

10.1 **Arr Configuration-as-Code (Buildarr)** [COMPLETE] ([Detail](10.1-arr-configuration-as-code.md))
    *   Fully model Prowlarr/Radarr/Sonarr (and optionally Bazarr) configuration in `buildarr.yml` (indexers, apps, root folders, quality profiles, download clients).
    *   Apply Buildarr against running services and verify that Arr/Prowlarr UIs match the YAML (treating YAML as the source of truth).
    *   Update documentation to describe Buildarr-driven configuration as the primary path for Arr services.

11. **Media Management (The "Arrs")** [COMPLETE] ([Detail](11-media-management.md))
    *   Deploy Radarr (Movies) and Sonarr (TV).
    *   Deploy Bazarr (Subtitles).
    *   Connect them to Prowlarr.
    *   Connect them to Download Clients (qBittorrent/NZBGet).
    *   *Updated 2026-12-15:* Bazarr is linked to Radarr/Sonarr with an "English" subtitle profile; `Embedded Subtitles` **and** `OpenSubtitles.com` are enabled (account present, free tier 5 downloads/day, applied via `bazarr-apply`). Remaining: confirm a real subtitle download once a movie with a missing subtitle exists.

12. **Request Management** [COMPLETE] ([Detail](12-request-management.md))
    *   Deploy Overseerr.
    *   Connect to Plex for authentication.
    *   Connect to Radarr/Sonarr for fulfillment.
    *   *Wizard completed (Plex server `plex:32400`, libraries Movies/TV, Radarr `/movies` + Sonarr `/tv`); `initialized: true`; user signed in with their own Plex account in the browser.*
    *   *2026-12-15:* user provisioning in code — defaults 288 (REQUEST + AUTO_APPROVE), 10 movies / 5 seasons per 7 days, `applicationUrl` set. **Removal is manual by choice**: unshare in Plex, then Delete the Overseerr user (runbook in `docs/Maintenance.md`).*

## Phase 6: Integration & Final Polish

13. **Service Interlinking** [COMPLETE] ([Detail](13-service-interlinking.md))
    *   Finalize API key exchanges between services.
    *   Configure download paths and categories (mappings).
    *   **Notification agents** (Discord/SMTP): **deferred by user choice** (2026-12-14) — not an issue, tracked here as `[DEFERRED]` until picked up.

14. **Public Access, Landing Page & Admin Access** [COMPLETE] — *updated 2026-12-16; verified live by parent* ([Detail](14-reverse-proxy-routing.md))
    *   **No router port-forwarding.** Public surface = `cooperstation.stream` (+ `www`, 301 → apex), `overseerr.cooperstation.stream`, `admin.cooperstation.stream`, all through a Cloudflare Tunnel (`cloudflared` on the `advanced` profile, outbound-only).
    *   Plex keeps its **native remote access** and is never proxied through Cloudflare or NPM.
    *   Landing page + setup guide live in `site/` (static, dependency-free); admin page at `admin.cooperstation.stream` behind **Cloudflare Access (Google)** with `no-store`/`noindex`.
    *   Admin services (Radarr/Sonarr/Prowlarr/Bazarr/qBittorrent/NPM) each have a Cloudflare Tunnel hostname behind the **same Cloudflare Access (Google)** sign-in — no public unauthenticated route. **Tailscale was dropped** (decision changed); no tailnet is required.
    *   Tunnel token: rotated 2026-12-15, lives in `.env.secrets` only; start with `make tunnel-up` (fails loud), never hand-run `compose up cloudflared`.
    *   NPM stays deployable for LAN TLS but is no longer the public entry point.
    *   *Superseded:* "Tailscale for admin" (`[DROPPED]`), router port-forwarding to NPM, the old `plex.cooperstation.stream` / `tars.cooperstation.stream` plan.

15. **System Verification** [COMPLETE] ([Detail](15-system-verification.md))
    *   End-to-end test: Request → Download → Process → Stream.
    *   Verified 2026-12-14: request → search → Radarr grab → qBittorrent (VPN).
    *   **Closed 2026-12-16 over IVPN:** Flow (2024) 720p (1.7 GB) → grabbed → qBittorrent 100 % (bound to `tun0`, egress 141.255.166.195) → Radarr import (`downloadFolderImported`, 1780 MB → `media/movies`) → Plex Movies listed it. Test item removed afterwards (not kept).

## Phase 7: Future Migration (Post-Setup)

16. **NAS Migration** [PLANNED] ([Detail](16-nas-migration.md)) — *currently being redesigned in the "Storage Management Design" thread (2026-12-16); wait for its plan before acting on this step*
    *   Mount NAS (`Gargantua`) storage to host.
    *   Migrate media files.
    *   Update volume mappings in Docker Compose.
    *   Restart stack and rescan libraries.

## Phase 8: Advanced Media Processing (Optional)

17. **Media Processing** [PLANNED] ([Detail](17-media-processing.md)) — optional; `tdarr` is already behind the `advanced` profile. Blocked on the Phase 5 storage decision.
    *   Deploy Tdarr (optional/advanced).
    *   Configure transcoding nodes/plugins.
    *   Policy: [17.1-tdarr-policy.md](17.1-tdarr-policy.md) [PLANNED].
