# Networking and Security

**Only one router port is forwarded: TCP `32400` for Plex native remote access** (to `192.168.1.124:32400`). Every other service enters only through the outbound-only Cloudflare Tunnel. Plex is never proxied through Cloudflare. Admin apps are published as `https://<service>.cooperstation.stream` hostnames behind **Cloudflare Access**.

## Internal networking

| Thing | Value |
|---|---|
| Docker network | `proxy` — external bridge, created once with `docker network create proxy`; every container in `docker-compose.yml` is on it |
| Service discovery | Container names on `proxy`: `plex`, `radarr`, `sonarr`, `prowlarr`, `bazarr`, `overseerr`, `npm`, `site`, `vpn` |
| Special case | `qbittorrent` has `network_mode: "service:vpn"` — it has no address of its own. Reach it as **`vpn:8080`** from `proxy` services; `localhost:8080` from the host (published by `vpn`) |
| Host-published ports | See the [port map](Services.md#quick-port-map-host--container). They are reachable from the LAN; only TCP `32400` (Plex) is forwarded on the router |
| Host LAN address | fixed by a DHCP reservation on the router (Netgear Orbi RBRE960 mesh router in Router mode at `http://192.168.1.1`, WAN IP `192.168.0.2` behind Quantum Fiber C5500XK gateway at `https://192.168.0.1`; Wi-Fi MAC `28-CD-C4-AB-7E-FD` → `192.168.1.124`; see `plans/setup/02-network-planning.md`) — used for LAN access (Plex `customConnections`) and the Plex TCP `32400` port forward (`192.168.0.1` → `192.168.0.2:32400` → `192.168.1.124:32400`) |

## Public surface

Domain: **`cooperstation.stream`**, DNS at Cloudflare (authoritative), proxied for the tunnel hostnames. **All** public hostnames and all admin hostnames are routes of the one tunnel `cooper-station`; the difference is whether Cloudflare Access is in front.

| Hostname | Tunnel route → origin | Access | Notes |
|---|---|---|---|
| `cooperstation.stream` | `http://site:8080`, Host header `cooperstation.stream` | **public** | Landing page. `/`, `/api/status` (public-safe aggregate Plex + Overseerr state, `no-store`), `/assets/*`, `/favicon.{svg,ico,png}`, `/apple-touch-icon.png`, `/manifest.webmanifest`, `/sw.js`, `/robots.txt`. Any other path (incl. `/admin`, `/admin.html`, `/api/health`, `/api/station-log`) is 404 by design. `Cache-Control: public, max-age=300` on `/` |
| `www.cooperstation.stream` | `http://site:8080`, Host header `www.cooperstation.stream` | public | Origin answers **301 → `https://cooperstation.stream<path+query>`** (the `www` vhost in `site/nginx.conf`). Its own DNS record and its own tunnel route |
| `overseerr.cooperstation.stream` | `http://overseerr:5055` | **public** — Overseerr's own Plex sign-in | The only non-Plex service meant for remote users. Unauthenticated requests 307 → `/login` |
| `admin.cooperstation.stream` | `http://site:8080`, Host header `admin.cooperstation.stream` | **Cloudflare Access** | Admin page: `Cache-Control: no-store`, `X-Robots-Tag: noindex`, `Referrer-Policy: no-referrer`. Unauthenticated → 302 to the Access login |
| `radarr.cooperstation.stream` | `http://radarr:7878` | **Cloudflare Access** | Admin |
| `sonarr.cooperstation.stream` | `http://sonarr:8989` | **Cloudflare Access** | Admin |
| `prowlarr.cooperstation.stream` | `http://prowlarr:9696` | **Cloudflare Access** | Admin (plus Prowlarr's own forms login) |
| `bazarr.cooperstation.stream` | `http://bazarr:6767` | **Cloudflare Access** | Admin (Bazarr itself: API key only) |
| `qbittorrent.cooperstation.stream` | `http://vpn:8080` | **Cloudflare Access** | Admin (plus qBittorrent WebUI login) |
| `npm.cooperstation.stream` | `http://npm:81` | **Cloudflare Access** | Admin (plus NPM login) |
| `maintainerr.cooperstation.stream` | `http://maintainerr:6246` | **Cloudflare Access** | Admin (Maintainerr has no built-in login; Access is its only gate) |
| `*.cooperstation.stream` (anything else) | `http_status:404` | — | Catch-all |
| Plex (`app.plex.tv` → server) | **not a tunnel route** | Plex account | Plex native remote access only (`PublishServerOnPlexOnlineKey=1`). Never add a `plex.` route and never proxy Plex through Cloudflare — streaming over Cloudflare is against their terms |

Live verification (2026-12-17, from the host): apex 200 (and `/admin.html` 404); `www` 301 → apex; `admin|radarr|sonarr|prowlarr|bazarr|qbittorrent|npm|maintainerr` → 302 to the Access login; `overseerr` → 307 `/login` (`make edge-verify`).

### Cloudflare Access

- One Identity Provider: **Google** sign-in (Cloudflare Zero Trust team `summer-wood-3429` — the login URL is visible in redirects).
- One self-hosted Access application per admin hostname (`Cooper Station - mission control`, `Cooper Station - radarr`, `Cooper Station - sonarr`, `Cooper Station - prowlarr`, `Cooper Station - bazarr`, `Cooper Station - qbittorrent`, `Cooper Station - npm`, `Cooper Station - maintainerr`), all attached to the shared reusable **Allow** policy `Cooper Station admins (Google)` listing `CLOUDFLARE_ACCESS_ALLOW_EMAIL`; session duration **24 h**; auto-redirect to Google enabled.
- `cooperstation.stream`, `www` and `overseerr.cooperstation.stream` have **no** Access application (Overseerr authenticates with Plex itself; `cloudflare-edge.py` fails loud if a public route ever acquires an Access app).
- A redirect to `https://<team>.cloudflareaccess.com/cdn-cgi/access/login/...` is the expected answer for an unauthenticated request to any admin host. `200` without a login means an Access app or policy is misconfigured — fix with `make edge-apply` (or in the dashboard) immediately.
- Access is the outer door only; several services also have their own login (Prowlarr forms, qBittorrent, NPM). Radarr/Sonarr/Bazarr/Maintainerr rely on Access (Radarr/Sonarr/Bazarr have API-key/forms or no auth when local; Maintainerr has no native auth).

### Cloudflare Tunnel (`cloudflared`)

- **Remotely managed (IaC via `cloudflare-edge.yml`)**: `cloudflare-edge.yml` is the canonical source of truth for Tunnel ingress, Zone DNS CNAMEs, and Cloudflare Access apps/policies, reconciled via `scripts/cloudflare-edge.py` (`make edge-plan`, `make edge-check`, `make edge-apply`, `make edge-verify`, and automatically during `make apply` when `CLOUDFLARE_API_TOKEN` + `CLOUDFLARE_ACCESS_ALLOW_EMAIL` are set). `cloudflared` still runs with `tunnel --no-autoupdate run` and only needs `CLOUDFLARE_TUNNEL_TOKEN`. `site/tunnel/config.yml` is kept in 1:1 parity with `cloudflare-edge.yml` as the reference ingress file (verified by `make edge-plan` and `scripts/test_phase6.py`); it is not mounted by the container.
- **Host header**: `cloudflared` sends the route's configured **HTTP Host Header** to the origin. The `site` container refuses unknown Hosts (`444`) and routes only by Host, so the three `site` routes must set it: `cooperstation.stream` (for apex), `www.cooperstation.stream` (for `www`), `admin.cooperstation.stream`. If a site path gives 502/444 from the internet while `make site-check` passes, check that setting in the dashboard. If cloudflared ever sends `Host: localhost` (or the route lacks the header for a new hostname), the `site` vhost will not match → 444.
- **Token**: `CLOUDFLARE_TUNNEL_TOKEN` in `.env.secrets` only. Start or restart **only** with `make tunnel-up`, which passes both env files, recreates the container and then verifies the container (token present, fresh registered connection) — exits non-zero otherwise. `make tunnel-check` proves the interpolation read-only from a shell with nothing exported. See [Services § cloudflared](Services.md#cloudflared--cloudflare-tunnel) and [Decision Log](Decision-Log.md#tunnel-token-lesson-2026-12-15).
- **Status**: Zero Trust dashboard tunnel list shows *Healthy*; `docker logs --tail 20 cloudflared` shows `Registered tunnel connection` lines; `make tunnel-check`.
- **If the tunnel is down**: `cooperstation.stream`, `www`, `overseerr.` and every admin host are unreachable from the internet. Plex, LAN access, and the host-side ports are unaffected (existing streams from Plex don't touch the tunnel). Run `make tunnel-up` — a container that is `Up` proves nothing on its own.
- **Recreate recipe (hand-run, only if `make` is unavailable)**: always pass both files — never rely on a shell variable being exported:
  ```powershell
  docker compose --env-file .env.config --env-file .env.secrets --profile advanced up -d --no-deps cloudflared
  bash scripts/verify-tunnel-env.sh
  ```
  Do not run `docker compose up cloudflared` with `--env-file .env.config` only: `TUNNEL_TOKEN` interpolates to empty and the container stays `Up` with a dead tunnel.

Live tunnel config (`make edge-plan` / `cloudflare-edge.yml`, 2026-12-17) shows routes for all eleven hostnames listed above, `httpHostHeader` set on the three `site` routes, and a catch-all `http_status:404`.

### Landing page and admin page (`site/` + `${CONFIG_ROOT}/site/pages/`)

Reusable engine in `site/` (`orbital-media-station-site:latest`, nginx-unprivileged, uid 101, port 8080, reachable only on `proxy`), paired with operator-owned custom UI files in `${CONFIG_ROOT}/site/pages/` (gitignored, mounted read-only at `/custom`) and enabled via `SITE_ENABLED=true` in `.env.config`. Authoring or migrating custom pages is documented in `.agents/skills/station-admin-site/SKILL.md`.

- `index.html` (in `${CONFIG_ROOT}/site/pages/`) — public: consumes `GET /api/status` (Plex + Overseerr aggregate + `nowWatching` titles only, zero viewer details) and `GET /assets/station-log.json` (announcements from `${CONFIG_ROOT}/site/station-log.json`, hidden when empty); links only to Plex (`https://app.plex.tv/desktop` / `https://watch.plex.tv/`) and Overseerr (`https://${PUBLIC_OVERSEERR_HOST}`). No personal names, no admin links, no LAN details.
- `admin.html` (in `${CONFIG_ROOT}/site/pages/`) — admin (behind Cloudflare Access): consumes `GET /api/health` (11 service probes across `proxy` + CPU/RAM/disk/uptime telemetry + live Plex sessions) and `GET`/`PUT /api/station-log`; links to Access-gated admin hosts, Overseerr, and Plex. Root only; `/admin` is 404 on the admin host too.
- `nginx.conf` + `nginx.conf.template` — vhost selected by `Host` (`PUBLIC_SITE_HOST`, `PUBLIC_WWW_HOST`, `PUBLIC_ADMIN_HOST`): public root serves `/`, `/api/status` (`no-store`), `/assets/*`, `/favicon.{svg,ico,png}`, `/apple-touch-icon.png`, `/manifest.webmanifest` (`application/manifest+json`), `/sw.js` (`no-cache`), `/robots.txt` and 404s everything else (including `/admin.html`, `/api/health`, `/api/station-log`, `/manifest.admin.webmanifest`, `/sw.admin.js`); `www` issues 301 to apex; admin root serves admin + `/api/health` + `/api/station-log` with `no-store` + `noindex` on every response including assets; default `444`. `etag off; if_modified_since off;` prevents stale 304s.
- `init.sh` — entrypoint hook that validates `/custom/{index,admin}.html`, renders `/tmp/site-vhosts.conf` from `nginx.conf.template`, copies `/custom` into container-local `/srv/public` (admin files excluded, mapping `manifest.public.webmanifest` / `sw.public.js` when present) and `/srv/admin` (mapping `manifest.admin.webmanifest` / `sw.admin.js` when present), stamps `assets/style.css?v=<sha256>` when `assets/style.css` is present, starts `log_api.py`, and waits for `127.0.0.1:8081` before nginx accepts connections.
- **Edit → publish**: edit files in `${CONFIG_ROOT}/site/pages/` → `docker compose --env-file .env.config --profile advanced restart site` → `make site-check` (rebuild via `make site-build` only when `site/` engine files change). On fresh clones with `SITE_ENABLED=false`, `make site-check`, `make apply`, and `make edge-apply` skip `site` cleanly.
- **Verifying the live site**: `curl -I https://cooperstation.stream/` → 200; `curl -L -o NUL -w "%{http_code} %{url_effective}" https://www.cooperstation.stream/` → 200 at `https://cooperstation.stream/`; `curl -I https://www.cooperstation.stream/assets/style.css` → 301 to the apex path. The apex 404s anything but `/` and `/assets/*`, so an invented path ending in 404 after the redirect is correct, not a failure.
- **Cache**: the apex HTML is `max-age=300`, assets `max-age=3600` at the origin. If the browser holds an old stylesheet, Cloudflare's edge TTL/cache rule for `/assets/*` is dashboard-side (not in the repo) — purge the asset in Cloudflare or wait out the TTL.
- **Security rule for the public page**: `index.html` carries no LAN IPs, ports, API keys, admin hostnames or internal links. Only Plex and Overseerr.

### Admin access model (summary)

1. **Cloudflare Access** (Google, one email, 24 h) on `admin.` and every `<service>.` admin host.
2. **Service logins** where they exist: Prowlarr forms auth, qBittorrent WebUI, NPM admin, Overseerr (Plex sign-in; the admin is user 1).
3. **LAN**: the same services on `http://localhost:<port>` / `http://<host-LAN-IP>:<port>` without Access.
4. **NPM** is kept for LAN TLS only (see below). **Tailscale is not used** (dropped 2026-12-15).

## VPN integration

Only the torrent path runs through the VPN. Everything else talks to the internet directly (Plex metadata, Prowlarr indexer searches, Bazarr subtitle downloads, Overseerr metadata, Cloudflare tunnel, site).

| | |
|---|---|
| Container | `vpn` (Gluetun), healthcheck `/gluetun-entrypoint healthcheck` |
| Provider / protocol | IVPN, WireGuard (`VPN_SERVICE_PROVIDER=${VPN_PROVIDER}` = `ivpn`, `VPN_TYPE=${VPN_PROTOCOL}` = `wireguard`, both from `.env.config`) |
| Servers | `SERVER_CITIES=${VPN_SERVER_CITIES}` (`Zurich`) — Gluetun picks a random healthy host from the three Zurich WireGuard gateways (ch1/ch2/ch3, M247 + Privatelayer) on each connect |
| Credentials | `WIREGUARD_PRIVATE_KEY`, `WIREGUARD_ADDRESSES`, `WIREGUARD_PRESHARED_KEY` in `.env.secrets`, injected to the container via `env_file` (from one IVPN WireGuard `.conf` made with the account area's Configuration file generator) |
| Tunnel interface | `tun0` inside the `vpn` namespace (policy route in table `51820`, fwmark `0xca6c`) |
| DNS | Gluetun's own DNS-over-TLS server (Cloudflare upstream) |
| Health | `docker inspect -f '{{.State.Health.Status}}' vpn` → `healthy`; healthcheck target `cloudflare.com:443`, `github.com:443` plus ICMP to 1.1.1.1 / 8.8.8.8; `HEALTH_RESTART_VPN=on` reconnects on failure |
| Exit IP check | `docker exec vpn wget -qO- https://ipinfo.io/ip` → must be the IVPN exit IP (CH), never the home WAN IP |
| Port forwarding | **None.** IVPN does not forward ports, so qBittorrent's listen port (`8694`) is outgoing-only — peers with open ports can still be reached for downloads; seeding and inbound peer connections are limited |

### Services using the VPN

- **qBittorrent** (only) — `network_mode: "service:vpn"`. It has no network stack of its own: all its sockets live in the `vpn` container. Protection is infrastructure-level, not client configuration.
- **qBittorrent must be bound to `tun0`** (`Session\Interface=tun0` in `qBittorrent.conf`, set automatically at startup by the read-only custom-init mount `./scripts/qbittorrent-init:/custom-cont-init.d:ro` in `docker-compose.yml`). Under WireGuard, Gluetun routes the tunnel via a policy rule (fwmark `0xca6c` → table `51820`) while `eth0` keeps the main default route; an unbound libtorrent session picks the main route, its tracker announces leave via `eth0` and the kill-switch firewall returns `EPERM` (`Operation not permitted`) — every torrent stalls at 0 %. Without the bind, downloads do not work over IVPN. With the bind, traffic goes out `tun0` and the kill-switch path is the one exercised.

### Services not using the VPN

`plex`, `radarr`, `sonarr`, `prowlarr`, `bazarr`, `overseerr`, `npm`, `site`, `cloudflared`, `tdarr`, and the one-shot jobs. They are on the `proxy` bridge with a normal route to the internet. `radarr`/`sonarr`/`bazarr` reach qBittorrent by calling `http://vpn:8080` on `proxy` (the firewall allows Docker subnets `172.16.0.0/12`).

### Kill switch

- **How**: Gluetun's built-in firewall (iptables) in the `vpn` namespace. `OUTPUT` policy is `DROP`; it allows only loopback, established/related replies, the `FIREWALL_OUTBOUND_SUBNETS` (`172.16.0.0/12`, `192.168.0.0/16`, so Docker networking and the LAN still work), the one WireGuard endpoint UDP tuple, and `-o tun0`. Everything else is dropped.
- **WireGuard failure behaviour**: `tun0` stays up with no handshake, so packets sent into the tunnel silently die (downloads stall) — they do not fall back to `eth0`. `HEALTH_RESTART_VPN=on` + the 60 s healthcheck detect it and reconnect. Verified 2026-12-16 with a throwaway Gluetun container with a bogus key: egress fetch timed out, never reached the host WAN IP; log showed `restarting VPN because it failed to pass the healthcheck`.
- **Extra containment**: qBittorrent is bound to `tun0`, so it never even tries `eth0`.
- **Symptom of a working kill switch**: `qbittorrent` WebUI reachable, `docker exec vpn wget -qO- https://ipinfo.io/ip` times out or errors, qBittorrent shows no peers/trackers reachable. That is **correct**, not a fault — fix the VPN (see [Troubleshooting § VPN](Troubleshooting.md#vpn-qbittorrent-downloads)), don't bypass it.
- **Never** attach qBittorrent to `proxy` or map its WebUI with `ports:` on the qBittorrent service — either breaks the guarantee (and `docker-compose.yml` uses `network_mode`, so it cannot also have `ports:`).

## Nginx Proxy Manager (LAN only)

- Container `npm`, `jc21/nginx-proxy-manager:latest`, on `proxy`, host ports `80`, `443`, `81`. Admin UI `http://localhost:81`.
- **Not** the public entry point. **Do not create proxy hosts** for `cooperstation.stream`, `www.`, `overseerr.`, `admin.`, `plex.` or any tunnel hostname — the tunnel routes directly to container names. No Let's Encrypt host is needed for the public domain (Cloudflare terminates TLS at the edge).
- Remaining use: optional local TLS for LAN names (for example `radarr.home.arpa` → `radarr:7878` with a local CA certificate) and local DNS if you set that up at the router.
- NPM hosts: `config/npm/data` (`database.sqlite`, logs), `config/npm/letsencrypt`. Login is the NPM admin account; it sits behind Cloudflare Access on its public hostname like the other admin apps.

## Authentication overview

| Service | Own auth | Access gate | Notes |
|---|---|---|---|
| Plex | Plex account (required) | — | invited friends only; Plex "Manage access" is the user list of record |
| Overseerr | Plex sign-in (`newPlexLogin: true`), local login allowed | none (public host) | new users auto-provision with the default policy; see [User Management](User-Management.md) |
| Radarr, Sonarr | none enabled | Access + LAN | reachable on `localhost:7878/8989` only on the host/LAN |
| Bazarr | API key only (`BAZARR_API_KEY`) | Access + LAN | |
| Prowlarr | forms login (`PROWLARR_AUTH_*`, applied by Buildarr) | Access + LAN | |
| qBittorrent | WebUI username/password (PBKDF2 in `qBittorrent.conf`) | Access + LAN | |
| NPM | admin account | Access + LAN | |
| Tdarr | none configured | not exposed | paused; no tunnel hostname |
| `site` admin page | none (static) | **Access** | the page itself lists only Access-gated links |

Best practices: unique strong passwords per service (qBittorrent, NPM, Prowlarr), the Access policy kept to the single admin email, and no secrets in `site/`.
