**Navigation:** [← Previous: Step 13 – Service Interlinking](13-service-interlinking.md) | [Next: Step 15 – System Verification →](15-system-verification.md)

# Step 14: Public Access (Cloudflare Tunnel), Landing Page & Admin Access

**Status:** `[COMPLETE]` (updated 2026-12-16) — site built, tunnel live, Cloudflare Access live on the admin host and the per-service admin hostnames; **Tailscale was dropped** (see *Superseded* below). Verified live by parent: apex 200, `www` 301 → apex, 7 admin hosts 302 → Access, Overseerr 307 → `/login`.

> **Superseded / dropped.** Tailscale is **not** used. Each admin service is published as its own Cloudflare Tunnel hostname behind the same **Cloudflare Access (Google)** policy (`radarr.`, `sonarr.`, `prowlarr.`, `bazarr.`, `qbittorrent.`, `npm.`). `site/admin.html` points at those `https://<service>.cooperstation.stream` URLs (`506b893`). The sections below that say "tailnet-only", "Tailscale only", or "Wait for Tailscale" are kept for history only; treat the table in *Design decisions* plus the *Admin access* note as current.

## Admin access (current, 2026-12-16)

- **Public surface:** `cooperstation.stream` + `www` (301 → apex), `overseerr.cooperstation.stream`, `admin.cooperstation.stream` — plus the per-service admin hostnames listed above. Every admin host is a Cloudflare Tunnel route gated by Cloudflare Access (Google sign-in), not a public unauthenticated service.
- **Tailscale:** dropped; nothing in the compose file, the site, the tunnel, or the router depends on a tailnet.
- **NPM:** still deployed for LAN TLS only; not the internet-facing edge.
- **Tunnel token:** rotated 2026-12-15; lives in `.env.secrets` only. Start/restart with `make tunnel-up` (fails loud); `make tunnel-check` is the read-only proof.

## Design decisions (settled with the user, 2026-12-15)

| Surface | How it is reached | Notes |
|---|---|---|
| **Plex** | Plex's native remote access (`PublishServerOnPlexOnlineKey=1`) | **Never** proxied through Cloudflare (streaming media violates their terms) and NPM is not in its path. |
| **Landing page** `cooperstation.stream` | Cloudflare Tunnel → `site` container | Public, static, no secrets. Links to Plex + Overseerr only. |
| **Requests** `overseerr.cooperstation.stream` | Cloudflare Tunnel → `overseerr:5055` | Overseerr keeps its own Plex sign-in. |
| **Admin page** `admin.cooperstation.stream` | Cloudflare Tunnel → `site` container, behind **Cloudflare Access (Google)** | `no-store` + `noindex`; buttons open `https://<service>.cooperstation.stream` (each behind the same Access policy). |
| **Admin services** (Radarr, Sonarr, Prowlarr, Bazarr, qBittorrent, NPM, Overseerr settings) | **Cloudflare Tunnel + Cloudflare Access (Google)** — `https://<service>.cooperstation.stream` | *Updated 2026-12-16:* Tailscale was dropped; each admin host is gated by the same Access policy. No unauthenticated public hostname. |

**Rejected:** router port-forwarding to NPM (the previous version of this step). Nothing is forwarded on the router; the tunnel is outbound-only, so no public "open port" is scanned.

**Hard rule:** the public page never contains LAN IPs, ports, API keys or admin hostnames. The only public links are `https://app.plex.tv/desktop` and `https://overseerr.cooperstation.stream`.

**Do not touch in this step:** the VPN provider (gluetun / qBittorrent). (The separate IVPN switch landed 2026-12-16 - see [Configuration § VPN](../../docs/Configuration.md#vpn-gluetun).)

## What is already in the repo (built and verified)

- **`site/`** — dependency-free static site, no build step for content:
  - `index.html` — landing page (nameplate, single status line, *Watch on Plex* / *Request something* buttons, onboarding guide). No names or contact details: the station is for family and close friends who already know who to ask. No announcement log (user choice).
  - `admin.html` — admin page with the same visual language; buttons now point at `https://<service>.cooperstation.stream` (`506b893`), each gated by Cloudflare Access. *(Earlier revision pointed at tailnet/container names.)*
  - `assets/style.css`, `favicon.svg`, `robots.txt` (`Disallow: /admin`).
  - `nginx.conf` — three server blocks selected by `Host`: `cooperstation.stream` (public root, cacheable 5 min), `admin.cooperstation.stream` (admin root, `Cache-Control: no-store` + `X-Robots-Tag: noindex` on **every** response, incl. assets), default → `444` (refuse).
  - `Dockerfile` + `init.sh` — image built from `site/`; the entrypoint splits files into `/srv/public` (no admin page) and `/srv/admin` (admin page as index). No host volumes, so Windows bind-mount permission quirks can't break it. Edit files in `site/` → `make site-build`.
  - `tunnel/config.yml` — reference ingress for a locally-managed tunnel: root → `site:8080`, `admin.` → `site:8080`, `overseerr.` → `overseerr:5055`, everything else → 404. The dashboard-created tunnel is remotely managed, so the dashboard routes below are authoritative.
- **`docker-compose.yml`** (`advanced` profile): `site` (build from `site/`) and `cloudflared` (image `cloudflare/cloudflared`, `TUNNEL_TOKEN` from `CLOUDFLARE_TUNNEL_TOKEN`, remotely managed — dashboard `Public Hostnames` define the routes). Nothing is published on the host; only `cloudflared` on the `proxy` network can reach the site. `npm` stays deployable for LAN/Tailscale TLS but is **no longer the public entry point**.
- **If a route 502s / returns 444:** remote tunnels send `Host: localhost` to origin servers, and the site container refuses unknown hosts. Set **HTTP Host Header** on the two `site` routes (step 2 below). Overseerr does not check the Host header.
- **Token handling:** `scripts/set-cloudflare-tunnel-token.ps1` (hidden input → `.env.secrets`, gitignored; prints only a character count). It refuses to write anywhere else — `.env.config` is committed, so it must never hold a token. `.env.secrets.example` carries a placeholder.
- **Commands:** `make site-build` (rebuild+restart), `make site-check` (smoke test: public 200, admin `no-store`, `/admin.html` 404 on the public host), `make tunnel-up` (recreates `cloudflared` and **verifies** it: non-empty token in the container + a `Registered tunnel connection` logged since its start, else exits non-zero), `make tunnel-check` (read-only: proves a shell with nothing exported interpolates the token from the env files).
- **Why tunnel startup is a wrapper:** `TUNNEL_TOKEN=${CLOUDFLARE_TUNNEL_TOKEN:-}` is a Compose *interpolation* variable - resolved from the `--env-file` list and the caller's process environment, **not** from the container's `env_file` and not from `.env.secrets` on its own. A shell that has not exported the token used to start `cloudflared` with an empty token; the container stayed `Up` and the tunnel silently died. `make tunnel-up` now passes **both** `--env-file .env.config --env-file .env.secrets` (works with the Go `docker compose` plugin 2.29.7 and the v5.8.1 `docker-compose` shim) and then checks the container itself - so nothing may assume "the token is in the environment". Never hand-run `compose up cloudflared`.
- **Verified 2026-12-15:** `docker compose config` OK; smoke test pass:

  ```
  public /            -> 200  cache-control: public, max-age=300
  public /admin.html  -> 404
  admin  /            -> 200  cache-control: no-store...  x-robots-tag: noindex...
  admin  /admin       -> 404  (headers still no-store)
  ```

## Work the user must do (needs the Cloudflare account)

### 1. Create the tunnel [PROMPT_USER]
1. Cloudflare dashboard → **Zero Trust** → **Networks → Tunnels** → **Create a tunnel** → **Cloudflared**.
2. Name it `cooper-station`. Choose **Token** as the install method (no JSON file to copy).
3. Copy the token from the Docker snippet on the install page. It is long and starts with `eyJ`.
4. Store it without pasting it into chat: run `.\scripts\set-cloudflare-tunnel-token.ps1` (or let an agent collect it with a secret prompt). Then `make tunnel-up` from a normal shell - **no need to export the token**; the target reads it from `.env.secrets` and fails loudly if the container did not get it.
5. Tunnel list should show *Healthy* within ~30 s; `make tunnel-up` prints `tunnel OK: cloudflared running, TUNNEL_TOKEN length …, N connection(s) registered` when it is. If it prints `ERROR: …`, follow the message (`docker logs cloudflared`).

### 2. Public hostnames + DNS (created automatically by the tunnel) [PROMPT_USER]
The tunnel is **remotely managed**: dashboard routes decide which hostname reaches which service (the CNAME records are created for you). [`site/tunnel/config.yml`](../site/tunnel/config.yml) is the reference copy of the same rules for a locally-managed tunnel. In **Zero Trust → Networks → Tunnels → cooper-station → Public Hostname → Add**:

| Subdomain | Domain | Path | Service | Extra setting |
|---|---|---|---|---|
| *(none)* | `cooperstation.stream` | — | `http://site:8080` | **HTTP Host Header** = `cooperstation.stream` |
| `www` | `cooperstation.stream` | — | `http://site:8080` | Host Header = `cooperstation.stream` |
| `overseerr` | `cooperstation.stream` | — | `http://overseerr:5055` | none |
| `admin` | `cooperstation.stream` | — | `http://site:8080` | **HTTP Host Header** = `admin.cooperstation.stream` |

- **Host header is required** on the two `site` routes: the container refuses unknown `Host`s (returns `444`), so without it the page never loads through the tunnel.
- `www` may instead be a Redirect Rule to the apex; if a redirect is too much setup, skip `www`.
- The `site` container serves `/admin` and `/admin.html` as **404** on the public host and sends `no-store` on the admin host, so a stray CNAME cannot leak the admin page.
- **Do NOT** add routes or DNS for `plex.` (Plex keeps native remote access). *Updated 2026-12-16:* the admin hosts `radarr.`, `sonarr.`, `prowlarr.`, `bazarr.`, `qbittorrent.`, `npm.` **are** published through the tunnel, but each must sit behind **Cloudflare Access** — never as an unauthenticated route.
- Open `https://cooperstation.stream` in a private window. If it returns `502`/`444`, re-check the Host Header above; `docker logs site` shows the request.

### 3. Cloudflare Access for the admin page [PROMPT_USER]
User chose **Google sign-in**.
1. **Zero Trust → Settings → Authentication → Login methods → Add new → Google**. Cloudflare's page walks through creating a Google Cloud OAuth client (OAuth consent screen: *External*, add your Google account as a test user; create an *OAuth client ID* of type *Web application* with redirect URI `https://<your-team-name>.cloudflareaccess.com/cdn-cgi/access/callback`); paste the client ID/secret into Cloudflare. Set an appropriate **session duration** (e.g. 24 h).
2. **Access → Applications → Add an application → Self-hosted**:
   - Application name: `Cooper Station – Admin`
   - Public hostname: `admin.cooperstation.stream`
   - Add an **Allow** policy: *Emails* → your Google address (and any other admin address).
   - Disable "Bypass" for any other identity provider.
3. Verify from a private window: `https://admin.cooperstation.stream` shows the Cloudflare login page and, after sign-in, the admin buttons. View Response Headers in DevTools and confirm `Cache-Control: no-store`.
4. **Check the admin host is not indexed:** `https://admin.cooperstation.stream` must return `X-Robots-Tag: noindex` (Cloudflare Access may itself answer the unauthenticated request; the container headers are what matter behind the Access cookie).

### 4. Plex remote access — leave it alone, just verify
Plex → Settings → Remote Access: *Fully accessible outside your network*. This uses Plex's own relay/punch-through and `PublishServerOnPlexOnlineKey=1`. Do **not** point Plex at the tunnel and do **not** port-forward 32400.

### 5. Tailscale for admin — [DROPPED]
Superseded 2026-12-15/16: the admin services are published as Cloudflare Tunnel hostnames behind Cloudflare Access, so no tailnet is installed or needed. Kept as history only:
1. ~~Install Tailscale on the host and the admin phone/laptop; create a tailnet.~~
2. ~~Enable HTTPS and `tailscale serve` per service.~~
3. ~~Point `site/admin.html` buttons at `*.ts.net` URLs — they now point at `https://<service>.cooperstation.stream`.~~

## Security hardening summary
- **Public hostnames:** `cooperstation.stream`, `www`, `overseerr.cooperstation.stream`, `admin.cooperstation.stream`, and the per-service admin hostnames — all through the Cloudflare Tunnel, all behind Cloudflare proxy/Access; no direct-origin bypass (no port-forward).
- **Admin page + admin services:** Cloudflare Access (Google), one Allow policy, `no-store` + `noindex` on the site; the admin buttons are `https://<service>.cooperstation.stream` hostnames gated by the same Access policy.
- **NPM** (81/80/443) remains host-bound for LAN use only; if the host is ever reachable from the WAN, keep the Windows firewall closed.
- **Overseerr:** rely on its own Plex sign-in; optionally enable its "prevent search on unauthenticated" settings.
- **Rate limiting:** Cloudflare dashboard → Security → WAF rate-limit rule on `overseerr.cooperstation.stream` (optional, not required for closeout).
- No LAN IPs, ports, API keys or admin hostnames on the public page.

## Update Documentation [COMPLETE — recheck in the "Docs: Source of Truth" thread]
- `docs/Networking.md` — tunnel/landing sections updated; the Tailscale / tailnet wording in that file may still be stale (owned by the docs thread).
- `plans/setup/00-SETUP.md` step 14 — retitled, linked here, marked `[COMPLETE]` (2026-12-16).

## Mark Step as Complete [COMPLETE — 2026-12-16]
Status set to `COMPLETE` here and in `00-SETUP.md`. Remaining optional: confirm `cooperstation.stream` renders the new style after a hard reload (stale-cache fix `ac04f58`), phone Google sign-in test, Gargantua zoom-scroll decision — none block this step.
