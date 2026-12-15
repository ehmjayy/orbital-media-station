# Service Specifications

## Media Server Core

### Plex Media Server
- **Purpose**: Primary media streaming and library management
- **Image**: `lscr.io/linuxserver/plex:latest`
- **Status**: ✅ **DEPLOYED AND CONFIGURED**
- **Access**: http://localhost:32400/web
- **Ports**:
  - `32400/tcp` - Plex Web UI and streaming
- **Volumes**:
  - `/config` - Plex configuration and metadata
  - `/movies` - Movie library (mapped to `MEDIA_ROOT/movies`)
  - `/tv` - TV show library (mapped to `MEDIA_ROOT/tv`)
  - `/transcode` - Temporary transcoding files
- **Environment Variables**:
  - `PLEX_CLAIM` - Plex account claim token (used for initial setup)
  - `PUID` - User ID for file permissions
  - `PGID` - Group ID for file permissions
  - `TZ` - Timezone
  - `VERSION` - Docker versioning
- **Libraries Configured**:
  - Movies: `/movies` folder
  - TV Shows: `/tv` folder
- **Network**: Direct internet connection (NOT via VPN)
- **Notes**:
  - Remote access not yet configured (will be added in Step 14)
  - Hardware transcoding disabled (no GPU passthrough on Windows)

## Content Management Services

### Radarr (Movie Automation)
- **Purpose**: Automated movie downloading and management
- **Image**: `lscr.io/linuxserver/radarr:latest` (running v6.0.4)
- **Status**: ✅ **DEPLOYED AND CONFIGURED (Buildarr)**
- **Access**: http://localhost:7878
- **Network**: Direct internet connection (NOT via VPN); attached to the `proxy` network
- **Ports**: `7878/tcp`
- **Volumes**:
  - `/config` - Radarr configuration (`CONFIG_ROOT/radarr`)
  - `/downloads` - qBittorrent's download tree, **same path as qBittorrent and Sonarr** (`DOWNLOAD_ROOT`)
  - `/movies` - Final movie library (`MEDIA_ROOT/movies`)
- **Environment Variables**:
  - `PUID` - User ID for file permissions
  - `PGID` - Group ID for file permissions
  - `TZ` - Timezone
- **Configuration** (source of truth = `buildarr.yml`):
  - Root folder `/movies`; quality profiles `HD-1080p`, `Ultra-HD`
  - Download client: qBittorrent at `vpn:8080`, category `movies`
  - Indexers: synced from Prowlarr (`fullSync`) — The Pirate Bay, LimeTorrents, YTS
  - Naming: `{Movie Title} ({Release Year}) {Quality Full}`
  - API key: `.env.secrets` `RADARR_API_KEY`

### Sonarr (TV Show Automation)
- **Purpose**: Automated TV show downloading and management
- **Image**: `lscr.io/linuxserver/sonarr:latest` (running v4.0.16)
- **Status**: ✅ **DEPLOYED AND CONFIGURED (Buildarr)**
- **Access**: http://localhost:8989
- **Network**: Direct internet connection (NOT via VPN); attached to the `proxy` network
- **Ports**: `8989/tcp`
- **Volumes**:
  - `/config` - Sonarr configuration (`CONFIG_ROOT/sonarr`)
  - `/downloads` - qBittorrent's download tree, **same path as qBittorrent and Radarr**
  - `/tv` - Final TV library (`MEDIA_ROOT/tv`)
- **Environment Variables**:
  - `PUID` - User ID for file permissions
  - `PGID` - Group ID for file permissions
  - `TZ` - Timezone
- **Configuration** (source of truth = `buildarr.yml`):
  - Root folder `/tv`; quality profile `HD-1080p`
  - Download client: qBittorrent at `vpn:8080`, category `tv`
  - Indexers: synced from Prowlarr (`fullSync`)
  - Naming: `{Series Title} - S{season:00}E{episode:00} - {Episode Title} {Quality Full}`, folders `Season {season}`
  - API key: `.env.secrets` `SONARR_API_KEY`

### Bazarr (Subtitle Management)
- **Purpose**: Automated subtitle downloading and management
- **Image**: `lscr.io/linuxserver/bazarr:latest` (running v1.5.3)
- **Status**: ✅ **DEPLOYED; LINKED TO RADARR/SONARR** (no external subtitle provider yet)
- **Access**: http://localhost:6767
- **Network**: `proxy` (direct internet, NOT via VPN)
- **Ports**: `6767/tcp`
- **Volumes**:
  - `/config` - Bazarr configuration (`CONFIG_ROOT/bazarr`)
  - `/movies` - Movie library (`MEDIA_ROOT/movies`) — same internal path as Radarr
  - `/tv` - TV library (`MEDIA_ROOT/tv`) — same internal path as Sonarr
- **Environment Variables**:
  - `PUID` - User ID for file permissions
  - `PGID` - Group ID for file permissions
  - `TZ` - Timezone
- **Configuration** (no Buildarr plugin → applied from env with `make bazarr-apply` / `.\scripts\bazarr-apply.ps1`, see `bazarr-config.sh`):
  - Sonarr `sonarr:8989` and Radarr `radarr:7878`, API keys from `.env.secrets`; SignalR feeds `LIVE`
  - Language profile **English** (non-forced), default for both series and movies
  - Providers: **Embedded Subtitles** + **OpenSubtitles.com** (enabled when `OPENSUBTITLES_USERNAME`/`OPENSUBTITLES_PASSWORD` are in `.env.secrets`; free tier = 5 downloads/day)
  - No path mappings (library paths already match the Arrs)

### Prowlarr (Indexer Manager)
- **Purpose**: Centralized indexer management for Radarr/Sonarr
- **Image**: `lscr.io/linuxserver/prowlarr:latest`
- **Status**: ✅ **DEPLOYED AND CONFIGURED**
- **Access**: http://localhost:9696
- **Ports**: `9696/tcp`
- **Volumes**:
  - `/config` - Prowlarr configuration (mapped to `CONFIG_ROOT/prowlarr`)
- **Environment Variables**:
  - `PUID` - User ID for file permissions
  - `PGID` - Group ID for file permissions
  - `TZ` - Timezone
- **Network**: Direct internet connection (NOT via VPN)
- **Authentication**: Currently set to none (local access only)
- **API Key**: Configured (available in Prowlarr settings)
- **Notes**:
  - Indexers can be added through the web interface
  - Supports both public and private torrent trackers
  - FlareSolverr integration available for Cloudflare-protected sites (not currently configured)

### Overseerr (Request Management)
- **Purpose**: User request management and media discovery
- **Image**: `lscr.io/linuxserver/overseerr:latest` (running v1.34.0)
- **Status**: ✅ **DEPLOYED AND INITIALIZED** (`initialized: true`)
- **Access**: http://localhost:5055 (later exposed externally as `overseerr.cooperstation.stream` in Step 14 — the only non-Plex service meant for remote users)
- **Network**: `proxy` (direct internet, NOT via VPN)
- **Ports**: `5055/tcp`
- **Volumes**:
  - `/config` - Overseerr configuration + SQLite DB (`CONFIG_ROOT/overseerr`)
- **Environment Variables**:
  - `PUID` - User ID for file permissions
  - `PGID` - Group ID for file permissions
  - `TZ` - Timezone
- **Configuration**:
  - Plex server: `plex:32400` (`Cooper`, machineId `8c226572…`), libraries `Movies` and `TV` both enabled
  - Radarr: `radarr:7878`, profile `HD-1080p`, root `/movies`, default instance
  - Sonarr: `sonarr:8989`, profile `HD-1080p`, root `/tv`, default instance, season folders on
  - API key: `config/overseerr/settings.json` → `main.apiKey` (local file, never committed)
  - Admin: user 1 (`Ehmjayy`, Plex ID 5261995) — browser Plex sign-in confirmed working 2026-12-14; still carries only the `ADMIN` flag (value `2`), which is compatible with Overseerr 1.34 settings endpoints. If a settings page ever 403s, grant full admin permissions in Settings → Users.

## Automation & Configuration

### Buildarr (Arr Configuration-as-Code)
- **Purpose**: Declarative configuration for Prowlarr, Radarr, Sonarr (and optionally Bazarr) via `buildarr.yml`.
- **Image**: `ghcr.io/buildarr/buildarr:latest`
- **Status**: ✅ **AVAILABLE (ONE-SHOT TOOL)**
- **Invocation**: Run on demand from the project root:
  - `make buildarr-apply` (or `docker compose --env-file .env.config --profile advanced run --rm buildarr`)
- **Configuration**:
  - Reads `buildarr.yml` from the project root (mounted into the container).
  - `buildarr.watch_config` is disabled; Buildarr runs once and exits.
- **Scope**:
  - Prowlarr connectivity, authentication, indexers, and App definitions for Radarr/Sonarr.
  - Radarr/Sonarr connectivity, root folders (`/movies`, `/tv`), quality profiles, and download clients (qBittorrent).
  - Optional Bazarr preferences (documented in YAML until a first-class Buildarr plugin is available).
- **Network**: Attached to the `proxy` network so it can reach Arr/Prowlarr containers.
- **Notes**:
  - Treat `buildarr.yml` as the source of truth; Arr/Prowlarr UIs are primarily for verification and diagnostics.
  - When making changes to Arr or Prowlarr configuration, prefer **editing `buildarr.yml` + re-running Buildarr** over manual UI edits.

## Content Processing

### Tdarr (Media Transcoding)
- **Purpose**: Automated media transcoding and optimization
- **Image**: `haveagitgat/tdarr:latest`
- **Ports**:
  - `8265/tcp` - Web UI
  - `8266/tcp` - Server
- **Volumes**:
  - `/config` - Tdarr configuration
  - `/logs` - Tdarr logs
  - `/media` - Media library for processing
  - `/temp` - Temporary processing files
- **Environment Variables**:
  - `PUID` - User ID for file permissions
  - `PGID` - Group ID for file permissions
  - `TZ` - Timezone
  - `NVIDIA_VISIBLE_DEVICES` - GPU device ID (if using GPU transcoding)

## Content Acquisition

**Note**: These are the ONLY services that route through VPN. All other services use direct internet connection.

### Torrent Client (qBittorrent)
- **Purpose**: BitTorrent downloading
- **Image**: `lscr.io/linuxserver/qbittorrent:latest`
- **Status**: ✅ **DEPLOYED AND CONFIGURED**
- **Network Mode**: `service:vpn` - ALL traffic routes through VPN gateway
- **Ports**: `8080/tcp` (Web UI, exposed via VPN container)
- **Access**: http://localhost:8080 (static password configured via config file)
- **Volumes**:
  - `/config` - qBittorrent configuration (mapped to `CONFIG_ROOT/qbittorrent`)
  - `/downloads` - Download directory (mapped to `DOWNLOAD_ROOT`)
- **Environment Variables**:
  - `PUID` - User ID for file permissions
  - `PGID` - Group ID for file permissions
  - `TZ` - Timezone
  - `WEBUI_PORT` - Web UI port (8080)
  - `TORRENTING_PORT` - Torrent connection port (8694)
- **VPN Protection**: Kill switch **completely blocks ALL internet access** if VPN disconnects - client cannot operate without active VPN connection
- **Configuration Note**: VPN protection is enforced via Docker networking - **no VPN configuration needed in qBittorrent settings**
- **Password Configuration**: Static password set via PBKDF2 hash in `qBittorrent.conf` (not environment variable)
- **Download Paths**:
  - Default Save Path: `/downloads`
  - Categories: `movies` → `/downloads/movies`, `tv` → `/downloads/tv` (used by Radarr/Sonarr)
- **Network**: Routes through the `vpn` container (NordVPN OpenVPN). Verified egress IP `187.14.103.2`

### Usenet Client (NZBGet)
- **Purpose**: Usenet downloading
- **Image**: `linuxserver/nzbget:latest`
- **Network Mode**: `service:vpn` - ALL traffic routes through VPN gateway
- **Ports**: `6789/tcp` (exposed via VPN container)
- **Volumes**:
  - `/config` - NZBGet configuration
  - `/downloads` - Download directory
- **Environment Variables**:
  - `PUID` - User ID for file permissions
  - `PGID` - Group ID for file permissions
  - `TZ` - Timezone
- **VPN Protection**: Kill switch **completely blocks ALL internet access** if VPN disconnects - client cannot operate without active VPN connection
- **Configuration Note**: VPN protection is enforced via Docker networking - **no VPN configuration needed in NZBGet settings**

## Network Security

### VPN Gateway (WireGuard/OpenVPN)
- **Purpose**: Secure gateway **exclusively for torrent and usenet traffic**
- **Image**: `linuxserver/wireguard:latest` or `dperson/openvpn-client:latest`
- **Ports**:
  - `51820/udp` - WireGuard
  - `1194/udp` - OpenVPN (alternative)
- **Volumes**:
  - `/config` - VPN configuration files
- **Environment Variables**:
  - `PUID` - User ID for file permissions
  - `PGID` - Group ID for file permissions
  - `TZ` - Timezone
  - `VPN_ENDPOINT` - VPN server endpoint
  - `VPN_USERNAME` - VPN username
  - `VPN_PASSWORD` - VPN password
- **Kill Switch Configuration**: iptables rules to **completely block all traffic** when VPN disconnects
- **Kill Switch Behavior**: If VPN connection drops, torrent/usenet clients lose ALL internet access and stop working (intentional security feature to prevent IP leaks)
- **Implementation**: Docker `network_mode: "service:vpn"` - clients share VPN container's network stack
- **Configuration Location**: VPN is configured in **this container only** - download clients require NO VPN settings
- **Services Using VPN**: qBittorrent and NZBGet ONLY (via network_mode)
- **Services NOT Using VPN**: Plex, Radarr, Sonarr, Bazarr, Prowlarr, Overseerr, Tdarr, Nginx Proxy Manager

### Reverse Proxy (Nginx Proxy Manager)
- **Purpose**: SSL termination and traffic routing
- **Image**: `jc21/nginx-proxy-manager:latest`
- **Ports**:
  - `80/tcp` - HTTP
  - `81/tcp` - Admin interface
  - `443/tcp` - HTTPS
- **Volumes**:
  - `/config` - NPM configuration
  - `/data` - SSL certificates and data
  - `/letsencrypt` - Let's Encrypt certificates
- **Environment Variables**:
  - `PUID` - User ID for file permissions
  - `PGID` - Group ID for file permissions
  - `TZ` - Timezone

