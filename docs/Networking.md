# Networking and Security

## Internal Networking
- **Docker Network**: `proxy` (isolated bridge network)
- **Service Discovery**: Container names for inter-service communication
- **Port Exposure**: Only expose necessary ports to host

## External Access

**No router ports are forwarded.** Public access is an outbound-only Cloudflare Tunnel; **every admin hostname is behind Cloudflare Access (Google sign-in)**. *Tailscale was dropped (2026-12-16)* — no tailnet is required. Plex uses its own remote access. See [Step 14](../plans/setup/14-reverse-proxy-routing.md) for the full procedure.

### Domain Name Strategy
- **Selected Domain**: `cooperstation.stream`
- **DNS**: Cloudflare (authoritative), proxy enabled on the tunnel hostnames only.

| Hostname | Reached via | Auth | Notes |
|---|---|---|---|
| `cooperstation.stream` (+ `www`) | Cloudflare Tunnel → `site:8080` | none (public) | Landing page + setup guide. Links to Plex and Overseerr only. |
| `overseerr.cooperstation.stream` | Cloudflare Tunnel → `overseerr:5055` | Overseerr / Plex sign-in | User requests. |
| `admin.cooperstation.stream` | Cloudflare Tunnel → `site:8080` | **Cloudflare Access (Google)** | Admin page; buttons open `https://<service>.cooperstation.stream`. `Cache-Control: no-store`, `X-Robots-Tag: noindex`. |
| Plex (`app.plex.tv` → server) | **Plex native remote access** | Plex account | Not proxied by Cloudflare (streaming is against their terms) and not by NPM. |
| `radarr.`, `sonarr.`, `prowlarr.`, `bazarr.`, `qbittorrent.`, `npm.` | Cloudflare Tunnel → per-service container | **Cloudflare Access (Google)** — same policy as `admin.` | Each admin host is gated by Access (verified 302 → Access); each service keeps its own login as a second layer. Tailscale is not used. |

### DHCP Reservation
- **Objective**: This system always receives the same LAN address, for LAN/Tailscale use (not for port forwarding).
- **Device MAC Address (Wi-Fi)**: `28-CD-C4-AB-7E-FD`
- **Reserved IP**: `192.168.1.124`

### Cloudflare Tunnel

**Container:** `cloudflared` (`cloudflare/cloudflared:latest`, `advanced` profile, `proxy` network). Outbound-only connection to Cloudflare's edge, so there is nothing to scan from outside.

- **Token**: `CLOUDFLARE_TUNNEL_TOKEN` - a secret. Store it with `scripts\set-cloudflare-tunnel-token.ps1` (hidden input; writes `.env.secrets`, which is gitignored). `make check` fails when the key is missing or empty (it reads both `.env.config` and `.env.secrets`, and never prints the value).
- **Start/restart: `make tunnel-up` only** (or `bash scripts/tunnel-up.sh`). Do **not** hand-run `docker compose … up cloudflared`, and do not rely on the token being *exported* in your shell: `TUNNEL_TOKEN=${CLOUDFLARE_TUNNEL_TOKEN:-}` in `docker-compose.yml` is resolved by Compose from the `--env-file` list and the caller's process environment - **not** from the container's `env_file`, not from `.env.secrets` by itself and not from `./.env`. A shell without the variable used to produce an **empty** token, and the container stayed `Up` while the tunnel was dead. `make tunnel-up` therefore passes **both** `--env-file .env.config --env-file .env.secrets`, then checks the container itself (token length, and a `Registered tunnel connection` logged after its start) and exits non-zero if the tunnel is not really up.
- **Verify (read-only):** `make tunnel-check` - proves that a shell with *nothing exported* interpolates every compose variable (including the token) from the two files. `make check` also fails when the token key exists in `.env.secrets` but is empty.
- **Never** put the token in `.env.config` (committed) and never paste it into a command line or chat - `scripts\set-cloudflare-tunnel-token.ps1` refuses any other file.
- **Routes**: the tunnel created in the dashboard is **remotely managed** — routes live in *Zero Trust → Networks → Tunnels → Public Hostnames*. [`site/tunnel/config.yml`](../site/tunnel/config.yml) is the reference copy of the same routes for a locally-managed tunnel.
- **Origins are container names** on the `proxy` network (`site:8080`, `overseerr:5055`); nothing is published on the host.
- **Status checks**: tunnel *Healthy* in the dashboard; `docker logs cloudflared`; `https://cooperstation.stream` from a private window.
- **If the tunnel is down**: the landing page, Overseerr and the admin page are unreachable from the internet; Plex, LAN and Tailscale are unaffected. Start from `make tunnel-up` (it fails loudly); a container that is `Up` proves nothing on its own.

### Landing Page & Admin Page (`site/`)

Static, dependency-free, responsive, no build step for content. Built into a small nginx image (`site/Dockerfile`, `cooperstation-site:latest`) so it does not depend on Windows bind-mount permissions.

- `site/index.html` — public page: nameplate, one status line ("All systems nominal" / *Captain's note* block, hidden by default), **Watch on Plex** and **Request something** buttons, onboarding steps. No personal names (invitation-only circle), no announcement log.
- `site/admin.html` — admin page: same look; buttons for Radarr, Sonarr, Prowlarr, Bazarr, qBittorrent, Overseerr, NPM pointing at the Cloudflare-Access-protected hostnames `https://<service>.cooperstation.stream` (commit `506b893`; container names still work on the home LAN).
- `site/nginx.conf` — picks the vhost by `Host` header:
  - `cooperstation.stream`: `index.html` at `/` only (cache 5 min), assets (1 h). **Any other path is 404 by design** — the landing page is single-route; `/some/path` is not a regression. `/admin` and `/admin.html` are **404** too.
  - `www.cooperstation.stream`: **301 → `https://cooperstation.stream$request_uri`** (keeps path and query). `www` has its own DNS record *and its own tunnel route* (`Host: www…`), so it never reaches the apex vhost; the redirect lives here rather than in a Cloudflare edge rule.
  - `admin.cooperstation.stream`: `admin.html`; every response carries `Cache-Control: no-store, no-cache, must-revalidate, private` and `X-Robots-Tag: noindex, nofollow, noarchive, nosnippet` — including assets, since asset paths are shared with the public page.
  - any other `Host`: connection refused (`444`).
- **Edit → publish**: change files in `site/`, then `make site-build` (rebuild + recreate). `make site-check` asserts public 200, admin `no-store`, `/admin.html` 404 on the public host.
- **Verifying the live site** (checklist): `curl -L https://www.cooperstation.stream/` → 200 at the apex; `curl -I https://www.cooperstation.stream/assets/style.css` → 301 to `https://cooperstation.stream/assets/style.css`. Do **not** use an invented path for the end-to-end check — the apex 404s anything but `/` and `/assets/*`, so `/some/path` ending at 404 after the redirect is correct, not a failure.

**Security rule for the public page:** never add LAN IPs, ports, API keys or admin hostnames to `index.html`. The only public destinations are `https://app.plex.tv/desktop` and `https://overseerr.cooperstation.stream`.

### Admin Access (Cloudflare Access — Tailscale dropped 2026-12-16)

Admin tools are never published unauthenticated. Each admin service is a Cloudflare Tunnel hostname behind the same **Cloudflare Access (Google)** policy as `admin.cooperstation.stream`:

1. Open `https://admin.cooperstation.stream` → Google sign-in (Access session, 24 h) → the buttons open `https://radarr.cooperstation.stream`, `https://sonarr.cooperstation.stream`, etc. (each goes through Access again if the session is missing).
2. On the home LAN the container names (`http://radarr:7878`, …) still work directly.
3. Optional second layer: the services' own auth (`PROWLARR_AUTH_*` is already applied; qBittorrent and NPM have logins).
4. **Tailscale / tailnet is not used** — nothing in compose, the site, the tunnel, or the router depends on it. The old "Tailscale for admin" section was dropped.

### Nginx Proxy Manager (kept, no longer the public entry point)

`npm` remains in the core stack for LAN/Tailscale TLS termination, but **Cloudflare Tunnel + Cloudflare Access replace it as the internet-facing edge**. No proxy hosts should be created for the tunnel routes; the tunnel talks to container names directly. See *Reverse Proxy (NPM)* below for its remaining role.

## VPN Integration

**VPN is used exclusively for content acquisition clients to protect download traffic.**

### VPN Configuration
- **Provider:** NordVPN
- **Protocol:** WireGuard (switched from OpenVPN for better performance)
- **Authentication:** Service Credentials
- **Server Preference:** Panama (primary), Switzerland (fallback)
- **Container:** gluetun (qmcgaw/gluetun:latest)
- **Status:** ✅ Active and verified

### Connection Details
- **Current Server:** Switzerland (Zurich region)
- **Verified Public IP:** 185.255.128.57 (Masked through NordVPN)
- **Connection Type:** WireGuard UDP
- **Tunnel Interface:** tun0
- **DNS:** Cloudflare (via gluetun built-in DNS)
- **Health Status:** ✅ Healthy

### Services Using VPN
- **qBittorrent** (torrent client) - ✅ **DEPLOYED**: Routes ALL traffic through VPN
- **NZBGet** (usenet client) - PLANNED: Routes ALL traffic through VPN

### Services NOT Using VPN (Direct Internet Connection)
- **Plex Media Server** - Direct connection for streaming
- **Radarr, Sonarr** - Direct connection for indexer searches and metadata
- **Prowlarr** - Direct connection for indexer management
- **Bazarr** - Direct connection for subtitle providers
- **Tdarr** - Direct connection (no external traffic typically)
- **Overseerr** - Direct connection for user requests
- **Nginx Proxy Manager** - Direct connection for LAN reverse proxy
- **cloudflared** - Outbound tunnel to Cloudflare's edge (public entry point)
- **site** - Static landing/admin pages, reached only by `cloudflared` on `proxy`

### Kill Switch Implementation

**Critical Security Feature**: The kill switch ensures torrent and usenet clients **CANNOT access the internet** if the VPN connection drops. This prevents any possibility of IP address leaks during downloads.

**Implementation Method**: Infrastructure-level protection via gluetun's built-in firewall - **NOT client configuration**

**Status:** ✅ Enabled by default in gluetun

**Firewall Rules:**
- Allows outbound traffic only through tun0 (VPN tunnel)
- Allows local network communication: 172.16.0.0/12, 192.168.0.0/16
- Blocks ALL other traffic if VPN disconnects
- Automatic enforcement - no manual iptables required

**How It Works**:
1. **Docker Network Management**: Clients use `network_mode: "service:vpn"` to share VPN container's network stack
2. **Forced VPN Routing**: Clients have NO direct network access - they inherit VPN container's network interface
3. **iptables Kill Switch**: Rules on VPN container block all non-VPN traffic
4. **Automatic Enforcement**: If VPN disconnects, tunnel interface disappears and iptables blocks everything
5. **No Client Configuration Needed**: Protection is enforced at infrastructure level, clients cannot bypass it
6. **IP Leak Prevention**: NO traffic can reach your real IP address - mathematically impossible with this setup

**Key Advantages**:
- ✅ Clients cannot bypass VPN (they don't have their own network stack)
- ✅ No client configuration required (works with default settings)
- ✅ Infrastructure-level security (more reliable than client-level settings)
- ✅ Automatic protection (no manual setup per client)

### Network Architecture
- **Torrent/Usenet containers** use `network_mode: "service:vpn"` to route through VPN
  - This is **Docker Compose configuration**, not client application settings
  - Clients inherit VPN container's entire network stack automatically
- **All other services** use standard Docker bridge networking (no VPN)
- **Kill switch** completely blocks internet access for torrent/usenet if VPN disconnects
  - Enforced at infrastructure level (iptables on VPN container)
  - Clients have no ability to bypass this protection

## Access Control

### Authentication Overview
Each service in the stack requires individual authentication configuration. The stack is designed with security-first defaults, requiring explicit setup of credentials for all web interfaces.

**User Access Patterns:**
- **End Users**: Primarily access Plex (streaming) and Overseerr (content requests)
- **Administrators**: Access all management services (Radarr, Sonarr, Bazarr, Tdarr, Prowlarr)
- **Services without native authentication** are never public without Cloudflare Access (admin hostnames sit behind Access; LAN access stays direct)

### Service Authentication Details

**Plex Media Server**
- **Authentication**: Native - Required, uses Plex account integration
- **Setup**: Claim token required during initial setup
- **User Management**: Plex account users, family sharing support
- **Remote Access**: Configurable through Plex account settings

**Overseerr**
- **Authentication**: Native - Required
- **Methods**: Plex account integration (recommended) or local accounts
- **Setup**: Must configure authentication during initial setup
- **Integration**: Seamlessly integrates with Plex user management

**Management Services (Radarr, Sonarr, Bazarr, Prowlarr)**
- **Authentication**: Network isolation (no native auth for Radarr/Sonarr)
- **Default State**: Admin hostname `https://<service>.cooperstation.stream` behind Cloudflare Access; never unauthenticated
- **Prowlarr**: built-in auth enabled (`PROWLARR_AUTH_*` from `.env.secrets`, applied via Buildarr)
- **Access**: `admin.cooperstation.stream` page (behind Cloudflare Access) → per-service Access-protected hostnames; container names on the home LAN

**Tdarr**
- **Authentication**: Optional native auth available
- **Default State**: No authentication
- **Setup**: Configure in web interface or secure via reverse proxy

**Content Acquisition (qBittorrent, NZBGet)**
- **Authentication**: Required
- **Setup**: Configure strong username/password during initial setup
- **Security Note**: These services handle sensitive download operations

**Tdarr**
- **Authentication**: Optional
- **Default State**: No authentication
- **Setup**: Configure in web interface if needed

**Nginx Proxy Manager**
- **Authentication**: Required for admin interface
- **Setup**: Configure admin credentials during initial setup
- **Purpose**: Manages SSL certificates and routing

### Authentication Best Practices
- **Strong Passwords**: Use complex passwords for all services
- **Unique Credentials**: Different passwords for each service
- **Plex Integration**: Leverage Plex's built-in user management where possible
- **Network Security**: Combine authentication with network restrictions
- **Regular Updates**: Change default passwords immediately after setup
- **VPN Protection**: Torrent and usenet clients are automatically protected via VPN gateway

### Admin Access Model

Admin services are **never public without Cloudflare Access**. Each admin host is a tunnel hostname behind the same Google sign-in policy:

1. **Cloudflare Access** (primary): `admin.cooperstation.stream` is the admin page (`no-store`/`noindex`); its buttons open `https://<service>.cooperstation.stream`, each gated by the same Access policy. *Tailscale was dropped 2026-12-16.*
2. **LAN** (home only): container names / host ports still work directly (`http://radarr:7878`, …).
3. **NPM** is kept for LAN-side TLS if wanted (e.g. `radarr.home.arpa` → `radarr:7878` with a local certificate). It is **not** exposed to the internet.

## Reverse Proxy (NPM) — LAN only

**NPM is no longer the public entry point.** The internet-facing edge is the Cloudflare Tunnel; NPM remains available for local TLS and routing.

**Deployment Details:**
- **Container**: `jc21/nginx-proxy-manager:latest`
- **Service Name**: `npm`
- **Status**: ✅ Deployed and running
- **Admin Interface**: `http://localhost:81` (local access only)
- **Host Ports**: 80 (HTTP), 443 (HTTPS) — bound to the host, **not forwarded on the router**

**Configuration:**
- **Data Directory**: `./config/npm/data` - Stores configuration, SSL certificates, and proxy hosts
- **Let's Encrypt Directory**: `./config/npm/letsencrypt` - Stores Let's Encrypt certificates and keys
- **Network**: Connected to `proxy` network for internal service communication
- **Environment Variables**: Standard PUID/PGID and timezone configuration

**Security Features:**
- **SSL Termination**: Automatic SSL certificate management via Let's Encrypt (needs a public DNS challenge or local CA)
- **Access Control**: Per-proxy-host authentication and IP restrictions
- **Rate Limiting**: Built-in protection against abuse

**Do not:**
- Create proxy hosts for `plex.`, `overseerr.`, `admin.` or `cooperstation.stream` — the tunnel routes those directly to containers.
- Forward ports 80/443 on the router.

**Optional next steps (LAN only):**
- Local DNS names (e.g. Pi-hole / router DNS) for `radarr.home.arpa` etc.
- A local CA certificate in NPM for HTTPS on the LAN

### Multi-User Considerations
- **Plex Accounts**: Primary user management system
- **Overseerr Integration**: Provides request management with user authentication
- **Access Levels**: Configure appropriate permissions for different users
- **Family Sharing**: Plex supports multiple user accounts with different access levels

