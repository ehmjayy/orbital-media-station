**Navigation:** _Start_ | [Next: Step 1 – Hardware & OS Verification →](01-hardware-os-verification.md)

# Ultimate Plex Stack - High-Level Implementation Plan

This document outlines the high-level step-by-step plan for implementing the Ultimate Plex Media Stack as specified in `docs/Specs.md` and `docs/Configuration.md`. 

**Note:** We will create individual detailed comprehensive plans for each phase of this high-level setup plan in separate documents.

## Phase 1: Preparation & Infrastructure

1.  **Hardware & OS Verification** [COMPLETE] ([Detail](steps/01-hardware-os-verification.md))
    *   Confirm Windows 11 Pro host requirements.
    *   Verify Docker Desktop installation and configuration (WSL2 backend).
    *   Ensure sufficient local storage availability (SSD for configs/cache).

2.  **Network Planning** [COMPLETE] ([Detail](steps/02-network-planning.md))
    *   Verify VPN subscription and credentials (for download clients).
    *   Determine domain name strategy (custom domain vs. local IP).
    *   Plan internal Docker network structure (`plex-stack`).

## Phase 2: Environment & Storage Configuration

3.  **Environment Configuration** [COMPLETE] ([Detail](steps/03-environment-configuration.md))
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

4.  **Local Directory Structure Setup** [COMPLETE] ([Detail](steps/04-local-directory-structure.md))
    *   Create host directory hierarchy for persistence:
        *   `config/` (Application data) - 11 subdirectories created.
        *   `downloads/` (Temporary download cache) - 3 subdirectories created.
        *   `transcode/` (Plex transcode buffer) - created.
        *   `media/` (Initial local media library roots) - 2 subdirectories created.

## Phase 3: Networking & Security Layer

5.  **VPN Gateway Deployment** [COMPLETE] ([Detail](steps/05-vpn-gateway-deployment.md))
    *   Deploy VPN container (gluetun with NordVPN OpenVPN).
    *   Configure firewall/iptables "kill switch" rules (built-in).
    *   Verify secure connection and IP masking (185.153.177.180).

6.  **Reverse Proxy Deployment** [COMPLETE] ([Detail](steps/06-reverse-proxy-deployment.md))
    *   Deploy Nginx Proxy Manager.
    *   Configure initial admin access.
    *   Set up SSL certificate generation (Let's Encrypt).

## Phase 4: Core Services Deployment

7.  **Plex Media Server** [COMPLETE] ([Detail](steps/07-plex-media-server.md))
    *   Deploy Plex container (`core` profile).
    *   Verify Web UI access.
    *   Claim server and configure initial libraries.

8.  **Content Acquisition Services (VPN-Routed)** [COMPLETE] ([Detail](steps/08-content-acquisition-services.md))
    *   Deploy qBittorrent and/or NZBGet.
    *   **Crucial:** Verify routing through VPN container (`network_mode: service:vpn`).
    *   Test kill switch functionality.

## Phase 5: Management & Automation

9.  **Indexer Management** [COMPLETE] ([Detail](steps/09-indexer-management.md))
    *   Deploy Prowlarr.
    *   Configure indexers (torrent/usenet sites).

10. **Configuration Automation (Buildarr)** [COMPLETE] ([Detail](steps/10-buildarr-automation.md))
    *   Introduce Buildarr as a Dockerized, one-shot configuration tool for Prowlarr/Radarr/Sonarr (and optionally Bazarr).
    *   Create and version-control a minimal `buildarr.yml` (global settings + basic Prowlarr connectivity).
    *   Establish the `docker compose run --rm buildarr apply` workflow.

10.1 **Arr Configuration-as-Code (Buildarr)** [COMPLETE] ([Detail](steps/10.1-arr-configuration-as-code.md))
    *   Fully model Prowlarr/Radarr/Sonarr (and optionally Bazarr) configuration in `buildarr.yml` (indexers, apps, root folders, quality profiles, download clients).
    *   Apply Buildarr against running services and verify that Arr/Prowlarr UIs match the YAML (treating YAML as the source of truth).
    *   Update documentation to describe Buildarr-driven configuration as the primary path for Arr services.

11. **Media Management (The "Arrs")** [COMPLETE*] ([Detail](steps/11-media-management.md))
    *   Deploy Radarr (Movies) and Sonarr (TV).
    *   Deploy Bazarr (Subtitles).
    *   Connect them to Prowlarr.
    *   Connect them to Download Clients (qBittorrent/NZBGet).
    *   *\*Bazarr is linked to Radarr/Sonarr with an "English" subtitle profile, but no subtitle provider is enabled yet (needs a user account, e.g. OpenSubtitles.com).*

12. **Request Management** [COMPLETE*] ([Detail](steps/12-request-management.md))
    *   Deploy Overseerr.
    *   Connect to Plex for authentication.
    *   Connect to Radarr/Sonarr for fulfillment.
    *   *\*Wizard completed (Plex server `plex:32400`, libraries Movies/TV, Radarr `/movies` + Sonarr `/tv`); `initialized: true`; user signed in with their own Plex account in the browser.*

## Phase 6: Integration & Final Polish

13. **Service Interlinking** [COMPLETE] ([Detail](steps/13-service-interlinking.md))
    *   Finalize API key exchanges between services.
    *   Configure download paths and categories (mappings).
    *   Notifications deferred to a follow-up issue (user choice).

14. **Public Access, Landing Page & Admin Access** [PARTIAL] ([Detail](steps/14-reverse-proxy-routing.md))
    *   **No router port-forwarding.** Expose only `cooperstation.stream` (landing page) and `overseerr.cooperstation.stream` through a Cloudflare Tunnel (`cloudflared`, outbound-only).
    *   Plex keeps its **native remote access** and is never proxied through Cloudflare or NPM.
    *   Landing page + setup guide live in `site/` (static, dependency-free); admin page at `admin.cooperstation.stream` behind **Cloudflare Access (Google)** with `no-store`/`noindex`.
    *   Admin services (Radarr/Sonarr/Prowlarr/Bazarr/qBittorrent/NPM) stay **Tailscale-only**.
    *   *\*Site image built and smoke-tested; tunnel creation, Cloudflare DNS, Access and Tailscale await the user's Cloudflare account.*
    *   NPM stays deployable for LAN TLS but is no longer the public entry point.

15. **System Verification** [PARTIAL] ([Detail](steps/15-system-verification.md))
    *   End-to-end test: Request -> Download -> Process -> Stream.
    *   Request → search → qBittorrent (VPN) → import into `/movies` → Plex scan verified; the chosen test release was oversized (10.4 GB), deleted and import clean-up deferred to a future real download.

## Phase 7: Future Migration (Post-Setup)

16. **NAS Migration** [PLANNED] ([Detail](steps/16-nas-migration.md))
    *   Mount NAS storage to host.
    *   Migrate media files.
    *   Update volume mappings in Docker Compose.
    *   Restart stack and rescan libraries.

## Phase 8: Advanced Media Processing (Optional)

17. **Media Processing** [PLANNED] ([Detail](steps/17-media-processing.md))
    *   Deploy Tdarr (optional/advanced).
    *   Configure transcoding nodes/plugins.
