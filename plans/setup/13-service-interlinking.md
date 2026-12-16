**Navigation:** [← Previous: Step 12 – Request Management](12-request-management.md) | [Next: Step 14 – Reverse Proxy Routing →](14-reverse-proxy-routing.md)

# Step 13: Service Interlinking

**Status:** `COMPLETE` (notifications intentionally deferred)

This document serves as a checklist and guide to finalize the connections between all services, ensuring the flow of data is correct.

**Agent Instructions:** This is a verification and finalization step. Retrieve API keys from previous steps. If user wants notifications, prompt for Discord webhook URL or email settings.

## Objectives
- Verify complete end-to-end connectivity.
- Finalize "Remote Path Mappings" if needed (crucial for Docker setups).

## Detailed Implementation Steps

1.  **API Key Audit** [COMPLETE][PROMPT_USER]
    *   Ensure Prowlarr has valid keys for Radarr/Sonarr.
    *   Ensure Overseerr has valid keys for Radarr/Sonarr.
    *   Ensure Bazarr has valid keys for Radarr/Sonarr.
    *   **Audited 2026-12-14** — every link authenticated successfully, no key rotation needed:
        *   Prowlarr → Radarr `http://radarr:7878`, → Sonarr `http://sonarr:8989`, both `fullSync`.
        *   Overseerr → Radarr `radarr:7878` / Sonarr `sonarr:8989` (keys from `.env.secrets`; `/settings/radarr/test` + `/settings/sonarr/test` returned profiles and root folders).
        *   Bazarr → Radarr `radarr:7878`, → Sonarr `sonarr:8989` (SignalR `LIVE` for both).
        *   `.env.secrets` holds `PROWLARR_API_KEY`, `RADARR_API_KEY`, `SONARR_API_KEY`, `BAZARR_API_KEY`; all still match the running services.
    *   Update the status of this sub-step to `[COMPLETE]`.

2.  **Path Mapping Verification** [COMPLETE]
    *   **Concept:** Download client sees `/downloads`, Radarr sees `/downloads`.
    *   If they are mapped identically in Docker Compose (e.g., both `- ./downloads:/downloads`), no remote path mapping is needed.
    *   *Check:* If Radarr says "File not found" after download, verify the internal paths match perfectly.
    *   **Verified:** `qbittorrent`, `radarr` and `sonarr` all mount `${DOWNLOAD_ROOT}:/downloads`; qBittorrent save path `/downloads`, categories `movies` → `/downloads/movies` and `tv` → `/downloads/tv`; Radarr/Sonarr download clients use the same categories and host `vpn:8080`. Bazarr mounts the libraries read/write at `/movies` and `/tv` (same paths as the Arrs), so no Bazarr path mapping is needed either. **No remote path mappings anywhere.**
    *   Update the status of this sub-step to `[COMPLETE]`.

3.  **Naming Formats** [COMPLETE][PROMPT_USER]
    *   **Agent Instructions:** Ask user if they have specific naming format preferences or use recommended standard.
    *   Configure Radarr/Sonarr standard movie format (e.g., `{Movie Title} ({Release Year}) {Quality Full}`).
    *   This ensures clean file names for Plex.
    *   **User choice 2026-12-14: keep the current formats.** Radarr: `{Movie Title} ({Release Year}) {Quality Full}`; Sonarr: `{Series Title} - S{season:00}E{episode:00} - {Episode Title} {Quality Full}`, season folders `Season {season}`.
    *   Update the status of this sub-step to `[COMPLETE]`.

4.  **Notification Agents (Optional)** [DEFERRED][PROMPT_USER]
    *   **Agent Instructions:** Ask user if they want notifications. If yes, prompt for Discord webhook URL or email SMTP settings.
    *   Set up Discord/Email notifications in Radarr/Sonarr/Overseerr for "On Download" or "On Request".
    *   **User choice 2026-12-14: no notification agents for now — deferred, not an open issue** (GitHub Issues were disabled at the time; re-enabled 2026-12-16, so open work can now be tracked there). Nothing enabled in Radarr/Sonarr/Overseerr (`/api/v3/notification` is empty; Overseerr agents all `enabled: false`). When picked up, choose Discord webhook or SMTP and store credentials in `.env.secrets`. Overseerr `applicationUrl` is now `https://overseerr.cooperstation.stream`, so links will work.
    *   Stays `[DEFERRED]` — not blocking any other step.

5.  **Update Documentation** [COMPLETE]
    *   Once all preceding steps in this document are `[COMPLETE]`:
    *   Update `docs/Configuration.md` or `docs/Services.md` with final interlinking details (API keys, path mappings).
    *   Update the status of this sub-step to `[COMPLETE]`.

6.  **Mark Step as Complete** [COMPLETE] (with sub-step 4 deferred by user choice)
    *   Once all preceding steps in this document are `[COMPLETE]`:
    *   Update the status at the top of this file to `COMPLETE`.
    *   Update `setup/SETUP.md` to mark Step 13 as `[COMPLETE]`.
    *   Update the status of this sub-step to `[COMPLETE]`.




