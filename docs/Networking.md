# Networking and Security

**No router ports are forwarded.** The only way in from the internet is an outbound-only Cloudflare Tunnel. Plex keeps its own native remote access and is never proxied. Admin apps are published as `https://<service>.cooperstation.stream` hostnames behind **Cloudflare Access**.

## Internal networking

| Thing | Value |
|---|---|
| Docker network | `proxy` — external bridge, created once with `docker network create proxy`; every container in `docker-compose.yml` is on it |
| Service discovery | Container names on `proxy`: `plex`, `radarr`, `sonarr`, `prowlarr`, `bazarr`, `overseerr`, `npm`, `site`, `vpn` |
| Special case | `qbittorrent` has `network_mode: "service:vpn"` — it has no address of its own. Reach it as **`vpn:8080`** from `proxy` services; `localhost:8080` from the host (published by `vpn`) |
| Host-published ports | See the [port map](Services.md#quick-port-map-host--container). They are reachable from the LAN; nothing is forwarded on the router |
| Host LAN address | fixed by a DHCP reservation on the router (Wi-Fi MAC `28-CD-C4-AB-7E-FD` → `192.168.1.124`; router `192.168.1.1`; see `plans/setup/02-network-planning.md`) — for LAN access only, never forwarded |

## Public surface

Domain: **`cooperstation.stream`**, DNS at Cloudflare (authoritative), proxied for the tunnel hostnames. **All** public hostnames and all admin hostnames are routes of the one tunnel `cooper-station`; the difference is whether Cloudflare Access is in front.

| Hostname | Tunnel route → origin | Access | Notes |
|---|---|---|---|
| `cooperstation.stream` | `http://site:8080`, Host header `cooperstation.stream` | **public** | Landing page. `/` only; assets `/assets/*`, `/favicon.svg`, `/robots.txt`. Any other path (incl. `/admin`, `/admin.html`) is 404 by design. `Cache-Control: public, max-age=300` |
| `www.cooperstation.stream` | `http://site:8080`, Host header `www.cooperstation.stream` | public | Origin answers **301 → `https://cooperstation.stream<path+query>`** (the `www` vhost in `site/nginx.conf`). Its own DNS record and its own tunnel route |
| `overseerr.cooperstation.stream` | `http://overseerr:5055` | **public** — Overseerr's own Plex sign-in | The only non-Plex service meant for remote users. Unauthenticated requests 307 → `/login` |
| `admin.cooperstation.stream` | `http://site:8080`, Host header `admin.cooperstation.stream` | **Cloudflare Access** | Admin page: `Cache-Control: no-store`, `X-Robots-Tag: noindex`, `Referrer-Policy: no-referrer`. Unauthenticated → 302 to the Access login |
| `radarr.cooperstation.stream` | `http://radarr:7878` | **Cloudflare Access** | Admin |
| `sonarr.cooperstation.stream` | `http://sonarr:8989` | **Cloudflare Access** | Admin |
| `prowlarr.cooperstation.stream` | `http://prowlarr:9696` | **Cloudflare Access** | Admin (plus Prowlarr's own forms login) |
| `bazarr.cooperstation.stream` | `http://bazarr:6767` | **Cloudflare Access** | Admin (Bazarr itself: API key only) |
| `qbittorrent.cooperstation.stream` | `http://vpn:8080` | **Cloudflare Access** | Admin (plus qBittorrent WebUI login) |
| `npm.cooperstation.stream` | `http://npm:81` | **Cloudflare Access** | Admin (plus NPM login) |
| `*.cooperstation.stream` (anything else) | `http_status:404` | — | Catch-all |
| Plex (`app.plex.tv` → server) | **not a tunnel route** | Plex account | Plex native remote access only (`PublishServerOnPlexOnlineKey=1`). Never add a `plex.` route and never proxy Plex through Cloudflare — streaming over Cloudflare is against their terms |

Live verification (2026-12-16, from the host): apex 200; `www` 301 → apex; `admin|radarr|sonarr|prowlarr|bazarr|qbittorrent|npm` → 302 to the Access login; `overseerr` → 307 `/login`.

### Cloudflare Access

- One Identity Provider: **Google** sign-in (Cloudflare Zero Trust team `summer-wood-3429` — the login URL is visible in redirects).
- One self-hosted Access application per admin hostname (or a shared application covering the admin hostnames), each with an **Allow** policy listing the one admin email; session duration **24 h**; auto-redirect to Google if that IdP is the only one configured.
- `cooperstation.stream`, `www` and `overseerr.cooperstation.stream` have **no** Access application (Overseerr authenticates with Plex itself).
- A redirect to `https://<team>.cloudflareaccess.com/cdn-cgi/access/login/...` is the expected answer for an unauthenticated request to any admin host. `200` without a login means an Access app or policy is misconfigured — fix it in the dashboard immediately.
- Access is the outer door only; several services also have their own login (Prowlarr forms, qBittorrent, NPM). Radarr/Sonarr/Bazarr rely on Access (they have no native auth enabled).

### Cloudflare Tunnel (`cloudflared`)

- **Remotely managed**: routes, DNS, and Access policies live in the Zero Trust dashboard → Networks → Tunnels → `cooper-station`. `cloudflared` runs with `tunnel --no-autoupdate run` and only needs the token. `site/tunnel/config.yml` is a **reference copy** of the routes for a locally-managed setup; it is not mounted or read by the container.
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

Live tunnel config (from `docker logs cloudflared`, 2026-12-16) shows routes for all eleven hostnames listed above, `httpHostHeader` set on the three `site` routes, and a catch-all `http_status:404`.

### Landing page and admin page (`site/`)

Static files in `site/`, packaged into `cooper-station-site:latest` (nginx-unprivileged, uid 101, port 8080) and reachable only on `proxy`.

- `index.html` — public: nameplate, status line, *Watch on Plex* (`https://app.plex.tv/desktop`) and *Request something* (`https://overseerr.cooperstation.stream`), first-time guide. No personal names, no admin links, no LAN details.
- `admin.html` — admin: buttons to `https://{radarr,sonarr,prowlarr,bazarr,qbittorrent,npm}.cooperstation.stream`, Overseerr at its public host (settings behind its own login), and a short "sign in once" guide. Root only; `/admin` is 404 on the admin host too (nginx serves `/` and the assets).
- `nginx.conf` — vhost selected by `Host`: apex (public root, `/` only, 404 everywhere else), `www` (301 to apex), admin (admin root, `no-store` + `noindex` on every response including assets), default `444`. `etag off; if_modified_since off;` — files are served unconditionally with `Cache-Control` deciding freshness, so a rebuild can never yield a stale 304 (see [Decision Log](Decision-Log.md#stale-cache-fix-2026-12-15)).
- `init.sh` — entrypoint hook that splits `/site` into `/srv/public` (admin page excluded) and `/srv/admin` on every container start.
- **Edit → publish**: change files in `site/` → `make site-build` → `make site-check` (asserts public 200, admin `no-store`, `/admin.html` 404 on the public host — no Cloudflare needed).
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
| Provider / protocol | NordVPN, OpenVPN over TCP (`VPN_SERVICE_PROVIDER`, `VPN_TYPE` interpolated from `.env.config`) |
| Servers | `SERVER_COUNTRIES=Panama,Switzerland` — Switzerland (CH) was the live exit at the last check |
| Credentials | `OPENVPN_USER` / `OPENVPN_PASSWORD` (service credentials) in `.env.secrets`, injected to the container via `env_file` |
| Tunnel interface | `tun0` inside the `vpn` namespace |
| DNS | Provided by the OpenVPN push (the `VPN_DNS` key in `.env.config` is not consumed) |
| Health | `docker inspect -f '{{.State.Health.Status}}' vpn` → `healthy` |
| Exit IP check | `docker exec vpn wget -qO- https://ipinfo.io/ip` → must be the provider's IP, never the home WAN IP |

### Services using the VPN

- **qBittorrent** (only) — `network_mode: "service:vpn"`. It has no network stack of its own: all its sockets live in the `vpn` container. Protection is infrastructure-level, not client configuration.

### Services not using the VPN

`plex`, `radarr`, `sonarr`, `prowlarr`, `bazarr`, `overseerr`, `npm`, `site`, `cloudflared`, `tdarr`, and the one-shot jobs. They are on the `proxy` bridge with a normal route to the internet. `radarr`/`sonarr`/`bazarr` reach qBittorrent by calling `http://vpn:8080` on `proxy` (the firewall allows Docker subnets `172.16.0.0/12`).

### Kill switch

- **How**: Gluetun's built-in firewall (iptables) in the `vpn` namespace. It allows outbound traffic only through `tun0` plus the `FIREWALL_OUTBOUND_SUBNETS` (`172.16.0.0/12`, `192.168.0.0/16`, so Docker networking and the LAN still work), and drops everything else. If the OpenVPN tunnel drops, `tun0` loses its route and qBittorrent's internet stops until the tunnel is re-established.
- **Auto-recovery**: `OPENVPN_FLAGS=--ping-restart 60` makes OpenVPN re-establish the tunnel after ~60 s of silence.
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
