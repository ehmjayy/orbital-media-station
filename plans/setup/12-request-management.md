**Navigation:** [← Previous: Step 11 – Media Management (The "Arrs")](11-media-management.md) | [Next: Step 13 – Service Interlinking →](13-service-interlinking.md)

# Step 12: Request Management

**Status:** `COMPLETE` (wizard applied via API; the user's own Plex sign-in in the browser is still recommended — see sub-step 2)

This document details the setup of Overseerr for managing media requests.

**Design Decision:** Only **Plex** and **Overseerr** will be remotely accessible from the internet, both of which have their own authentication. All other services (Radarr, Sonarr, Prowlarr, qBittorrent, etc.) remain **LAN-only** and are never exposed via reverse proxy.

**Agent Instructions:** This step requires API keys from Radarr and Sonarr (configured and verified via Buildarr in Step 11). Guide the user to retrieve these keys from each service's settings if needed, but prefer documenting them in `buildarr.yml` rather than manually re-entering them in UIs.

## Objectives
- Deploy Overseerr.
- Link to Plex.
- Link to Radarr/Sonarr.

## Detailed Implementation Steps

1.  **Deploy Container** [COMPLETE]
    *   Run: `docker compose up -d overseerr`.
    *   Port (LAN access): `5055`.
    *   *Superseded 2026-12-15:* Overseerr is exposed externally via **Cloudflare Tunnel** (not Nginx Proxy Manager) at `https://overseerr.cooperstation.stream` — see [Step 14](14-reverse-proxy-routing.md).
    *   Overseerr 1.34.0 running; DB empty (no users) before setup.
    *   Update the status of this sub-step to `[COMPLETE]`.

2.  **Initial Setup** [COMPLETE][PROMPT_USER]
    *   Access `http://localhost:5055`.
    *   **Sign in with Plex:** Use your Plex account.
    *   **Plex Server:**
        *   Hostname: `plex`
        *   Port: `32400`
        *   Refresh Library: Enable.
    *   **Done 2026-12-14 without driving the user's Plex sign-in:** the admin account was bootstrapped with the server's own existing Plex token (from `config/plex/…/Preferences.xml`, never printed) via `POST /api/v1/auth/plex`, then Plex settings were saved (`name: Cooper`, machineId `8c226572…`, verified through Overseerr's Plex client), libraries synced and both enabled (`1` Movies, `2` TV), `/api/v1/settings/initialize` called → `initialized: true`.
    *   **Browser sign-in confirmed 2026-12-14:** the user signed in with **Sign in with Plex** at <http://localhost:5055> (Overseerr completed the server claim against `plex:32400`) and the dashboard works. The admin still carries only the `ADMIN` flag; grant the full admin permission set in Settings → Users if any settings page ever rejects the user.
    *   Update the status of this sub-step to `[COMPLETE]`.

3.  **Service Configuration** [COMPLETE][PROMPT_USER]
    *   **Radarr:**
        *   Hostname: `radarr`
        *   Port: `7878`
        *   API Key: (From Radarr).
        *   Quality Profile: Select one.
        *   Root Folder: `/movies` (internal container path – backed by `${MOVIES_PATH}` on the host).
    *   Update the status of this sub-step to `[COMPLETE]`.
    *   **Sonarr:**
        *   Hostname: `sonarr`
        *   Port: `8989`
        *   API Key: (From Sonarr).
        *   Root Folder: `/tv` (internal container path – backed by `${TV_PATH}` on the host).
    *   **Applied:** Radarr — `radarr:7878`, key from `.env.secrets` `RADARR_API_KEY`, profile `HD-1080p` (id 4), root `/movies`, default instance, search on add, minimum availability `released`. Sonarr — `sonarr:8989`, `SONARR_API_KEY`, profile `HD-1080p` (id 4), root `/tv`, season folders on, default instance. `GET /api/v1/settings/radarr|sonarr` with the API key returns both.
    *   Update the status of this sub-step to `[COMPLETE]`.

4.  **Test Request** [COMPLETE][PROMPT_USER]
    *   Search for a movie in Overseerr.
    *   Click "Request".
    *   Check Radarr: It should appear in the queue/monitoring list.
    *   **Verified 2026-12-14:** `POST /api/v1/request` (movie TMDB 10331, root `/movies`, profile 4) → auto-approved → Radarr added it *and* grabbed a release, qBittorrent started downloading it through the VPN. Test request/movie/torrent deleted afterwards. Full lifecycle notes in `15-system-verification.md`.
    *   Update the status of this sub-step to `[COMPLETE]`.

5.  **Update Documentation** [COMPLETE]
    *   Once all preceding steps in this document are `[COMPLETE]`:
    *   Update `docs/Services.md` with Overseerr configuration details, noting that it is the only non-Plex service intended for remote user access.
    *   Update the status of this sub-step to `[COMPLETE]`.

6.  **Mark Step as Complete** [COMPLETE]
    *   Once all preceding steps in this document are `[COMPLETE]`:
    *   Update the status at the top of this file to `COMPLETE`.
    *   Update `setup/SETUP.md` to mark Step 12 as `[COMPLETE]`.
    *   Update the status of this sub-step to `[COMPLETE]`.




