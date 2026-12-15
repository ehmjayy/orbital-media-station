**Navigation:** [← Previous: Step 14 – Reverse Proxy Routing](14-reverse-proxy-routing.md) | [Next: Step 16 – NAS Migration →](16-nas-migration.md)

# Step 15: System Verification

**Status:** `PARTIAL` — request → search → VPN download start verified; post-download import/scan pending a real (right-sized) download

This document details the end-to-end testing of the complete stack.

**Agent Instructions:** Guide user through the full request-to-stream test. Monitor each step and help troubleshoot any issues that arise during the verification process.

## Objectives
- Perform a "Request to Stream" lifecycle test.

## Detailed Implementation Steps

1.  **The "Request to Stream" Test** [PARTIAL][PROMPT_USER]
    **Agent Instructions:** Walk through each stage with user, verifying each step completes successfully. This flow can be tested either:
    *   Entirely on the LAN using `http://localhost:5055` (Overseerr) and `http://localhost:32400/web` (Plex), or
    *   End‑to‑end over the internet using `https://overseerr.cooperstation.stream` and `https://plex.cooperstation.stream` after Step 14 is finished.
    1.  **Request:** User logs into Overseerr (LAN or `overseerr.cooperstation.stream`) and requests a movie.
    2.  **Approval:** (Auto-approve or Admin approves).
    3.  **Search:** Radarr picks up request, searches indexers (via Prowlarr).
    4.  **Download:** Radarr sends NZB/Magnet to qBittorrent (via VPN).
    5.  **Acquisition:** qBittorrent downloads file to `/downloads/complete`.
    6.  **Import:** Radarr detects completion, moves/renames file to `/media/movies`.
    7.  **Scan:** Plex detects new file in `/movies` and downloads metadata.
    8.  **Notification:** Overseerr sends "Available" notification.
    9.  **Stream:** User plays movie on Plex.
    *   **2026-12-14 LAN test (agent-driven):** Requested *Night of the Living Dead (1968)* (TMDB 10331, root `/movies`, profile HD-1080p) via Overseerr API → auto-approved → Radarr added & searched → 32 releases found across TPB/LimeTorrents/YTS → Radarr grabbed `…1080p.BluRay.X264-AMIABLE` → qBittorrent grabbed it with the `movies` category, downloading inside the VPN container (egress confirmed `187.14.103.2`).
    *   **Stopped before import:** the grabbed release is 10.4 GB (the only 1080p/multi-seed options were 1–10 GB; nothing smaller passed the `HD-1080p` profile). Test records were deleted (Overseerr request + Radarr movie + torrent); no files remained. **Step 6 (import → `/media/movies`) and 7 (Plex scan) are therefore unproven end-to-end** — they will be validated by the first real download (watch Radarr → Activity → History for "Moved" and Plex `Recently Added`).
    *   Everything upstream of import is verified; leave this sub-step `[PARTIAL]` until an import is observed.

2.  **Troubleshooting Points** [COMPLETE]
    *   If stuck at download: Check VPN/Seeds.
    *   If stuck at import: Check permissions/path mapping.
    *   If not appearing in Plex: Check Plex library scan settings.
    *   Verified during the LAN test: VPN egress = NordVPN IP (not the LAN WAN IP); Prowlarr apps sync (`fullSync`), Radarr/Sonarr each expose all 3 Prowlarr indexers with RSS + auto + interactive search enabled; qBittorrent reachable from the Arrs at `vpn:8080`; `/downloads` is mounted identically (`DOWNLOAD_ROOT:/downloads`) in qBittorrent, Radarr and Sonarr, so no remote path mapping is needed.
    *   Watch out: Radarr silently bypasses releases that fail the *active* quality profile. Use `/api/v3/release?movieId=…` and check `rejections` (e.g. "Quality for release in queue already meets cutoff") before blaming the indexer.
    *   Update the status of this sub-step to `[COMPLETE]`.

3.  **Update Documentation** [COMPLETE]
    *   Verification checklist (request → grab → import → Plex) recorded in `docs/Maintenance.md` under "End-to-End Verification".
    *   Remaining: repeat after the first real import to close out sub-step 1.
    *   Update the status of this sub-step to `[COMPLETE]`.

4.  **Mark Step as Complete** [PARTIAL]
    *   Blocked on sub-step 1 (import + Plex scan on a real download).
    *   Status stays `PARTIAL`; `00-SETUP.md` shows `[PARTIAL]` accordingly.




