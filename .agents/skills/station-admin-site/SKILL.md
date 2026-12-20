---
name: station-admin-site
description: >-
  Author, customize, or migrate the public landing page and Access-gated admin
  dashboard for orbital-media-station. Use when the user asks to build a custom
  landing/admin site from scratch, restyle or edit their local site pages,
  enable SITE_ENABLED, troubleshoot site/nginx/log_api routing or caching, or
  migrate existing site pages and station-log.json onto a new host. Inherits
  station-admin shared conventions. Do NOT commit personal HTML/CSS/branding to
  the stack repo.
---

# Custom Landing & Admin Site (`station-admin-site`)

Guide for authoring, operating, and migrating custom-styled UI pages on top of
the decoupled `site/` engine in `orbital-media-station`. Inherit
[Shared conventions](../station-admin/SKILL.md#shared-conventions-golden-rules--inherited-by-all-sibling-skills)
and the [Documentation loop](../station-admin/SKILL.md#documentation-loop--mandatory--docs-stays-the-source-of-truth)
from [`station-admin`](../station-admin/SKILL.md).

*Link note:* Repo-relative links resolve from `.agents/skills/station-admin-site/`.
When loaded globally via `~/.agents/skills/station-admin-site`, resolve `docs/`,
`site/`, and `scripts/` against the user's `orbital-media-station` clone root.

Key references: [references/site-contract.md](references/site-contract.md) ·
[docs/Networking.md](../../../docs/Networking.md) ·
[docs/Services.md](../../../docs/Services.md) ·
[docs/Command-Reference.md](../../../docs/Command-Reference.md).

## Architectural boundary (never cross)

- **Repo owns the engine (`site/`):** [`site/Dockerfile`](../../../site/Dockerfile),
  [`site/init.sh`](../../../site/init.sh), [`site/nginx.conf`](../../../site/nginx.conf),
  [`site/nginx.conf.template`](../../../site/nginx.conf.template), and
  [`site/log_api.py`](../../../site/log_api.py).
- **Operator owns the UI (`${CONFIG_ROOT}/site/pages/`):** `index.html`,
  `admin.html`, optional `assets/` (e.g. `style.css`), `favicon.svg`, and
  `robots.txt`. This directory is gitignored (`config/*/`) — **never commit
  personal HTML/CSS/branding into the stack repo**.
- **Runtime announcements (`${CONFIG_ROOT}/site/station-log.json`):** mounted
  at `/data/station-log.json` inside `site`, editable live via the admin UI or
  on disk without restarting or rebuilding `site`.
- **No templates bundled:** Do not copy someone else's HTML/CSS into the repo or
  this skill. Read [references/site-contract.md](references/site-contract.md)
  for the exact JSON payloads, endpoints, headers, and security rules, then
  build to the user's own design.

## Step 0 — Triage

Ask which workflow applies before touching files:

- **(A) Greenfield custom site:** User wants to design and build their own
  custom-themed landing and admin pages from scratch on a new or existing stack.
- **(B) Migrate an existing site:** User has existing `index.html`, `admin.html`,
  CSS/assets, and/or `station-log.json` (from backups or another clone) to wire
  into a new or updated stack.
- **(C) Edit / troubleshoot live site:** User wants to update UI copy/styling,
  debug `444` / `502` / stale cache, or verify security isolation.

---

## Workflow A — Greenfield custom site authoring

1. **Gather user intent (before writing HTML/CSS):**
   - **Naming pair & voice:** Public station/server brand name
     (`PLEX_FRIENDLY_NAME` / display title), distinct short admin dashboard
     title (e.g. Ops / Mission Control), tagline, status-pill copy (`nominal` /
     `degraded` / `down`), idle-stream text, footer wording, and which optional
     sections to include (live status pill + drawer, Active Transmissions,
     Station Log announcements, first-time user guide).
   - **Theme, style & visual system:** Dark vs. light mode, background/surface
     and accent palette, typography/layout feel, and distinct visual cues
     between public and admin icons (e.g. badge or accent shift so they are easy
     to tell apart in tabs and on a home screen). Aim for a single
     dependency-free `assets/style.css` (no build step, no external CDNs/fonts)
     and WCAG AA contrast (`4.5:1` text, `3:1` UI — verify over any gradients
     or translucent glass panels).
   - **CSS portability & color alignment:** Keep `theme_color` /
     `background_color` aligned across `assets/style.css`,
     `<meta name="theme-color">`, and both web manifests. Prefer plain sRGB
     hex/`rgba()` values (avoid relying on `@layer`, nested CSS, or subgrid)
     and lightweight pure-CSS decorative backgrounds (see
     [§8 Theme, Branding & Frontend Patterns](references/site-contract.md#8-theme-branding--frontend-patterns-recommended)).
   - **Environment & enabled services:** Confirm `.env.config` values: `DOMAIN`,
     `PUBLIC_SITE_HOST`, `PUBLIC_ADMIN_HOST`, `PUBLIC_OVERSEERR_HOST` (and
     optional `PUBLIC_WWW_HOST`), plus which `*_ENABLED` toggles are `true` so
     `admin.html` only renders links to enabled services.
2. **Design & write UI under `${CONFIG_ROOT}/site/pages/`** (or your private
   instance repo's `<instance-dir>/site/` and run `make instance-sync`):
   - Implement `index.html` and `admin.html` (plus optional `assets/style.css`,
     `favicon.svg`, `robots.txt`) directly against the contracts in
     [references/site-contract.md](references/site-contract.md):
     - **Public `index.html`:** Consume `GET /api/status` and
       `GET /assets/station-log.json` only. Link **only** to Plex
       (`https://app.plex.tv/desktop`, switching to `https://watch.plex.tv/` on
       mobile/iPadOS) and Overseerr (`https://${PUBLIC_OVERSEERR_HOST}`). Add
       `<meta name="robots" content="index, follow">`. **Never** include LAN
       IPs, ports, API keys, viewer names, or admin hostnames.
     - **Admin `admin.html`:** Consume `GET /api/health` and
       `GET`/`PUT /api/station-log`. Link **only** to enabled Access-gated
       `https://{radarr,sonarr,prowlarr,bazarr,qbittorrent,maintainerr,npm}.${DOMAIN}`
       hosts, `https://${PUBLIC_OVERSEERR_HOST}`, and
       `https://app.plex.tv/desktop`. Add
       `<meta name="robots" content="noindex, nofollow, noarchive">`.
     - **Shared `assets/` safety:** Everything under `assets/` is copied to
       **both** `/srv/public` and `/srv/admin`, so never place private or
       sensitive files there.
     - **Safety, UX & accessibility:** Render all API and `station-log.json`
       strings with `textContent` (never `innerHTML`), handle Cloudflare Access
       session expiry on `/api/health` with `redirect: 'manual'`, poll every
       ~15 s with `?fresh=1` on manual Refresh, hide the public Station Log
       section when empty (showing top 3 + expand toggle when longer), and
       include a `.skip` link, `aria-expanded` / `aria-controls`, and
       `aria-live="polite"` on form feedback (details in
       [§8](references/site-contract.md#8-theme-branding--frontend-patterns-recommended)).
     - Use `assets/style.css` (relative or `/assets/style.css`) if using an
       external stylesheet so `init.sh` can automatically stamp `?v=<sha256>`.
     - **Optional installable PWAs:** To make the public and admin sites
       installable with distinct names and icons, follow
       [§7 Installable PWAs & Separate Icons](references/site-contract.md#7-installable-pwas--separate-icons-optional)
       (`manifest.{public,admin}.webmanifest`, `sw.public.js` / optional
       `sw.admin.js`, and separate icon files under `assets/`).
3. **Enable & verify:**
   - Set `SITE_ENABLED=true` in `.env.config`.
   - Ensure `PLEX_ADMIN_TOKEN` (or `PLEX_LOCAL_TOKEN`) is populated in
     `.env.secrets` if live Plex `Active Transmissions` telemetry is desired.
   - Run `make check`, `make site-build`, and `make site-check`.
   - Reconcile Cloudflare edge routes (`make edge-plan` → `make edge-apply` →
     `make edge-verify`) so `PUBLIC_SITE_HOST`, `www`, and `PUBLIC_ADMIN_HOST`
     have `httpHostHeader` configured and `PUBLIC_ADMIN_HOST` is Access-gated.

---

## Workflow B — Migrating an existing site onto a new stack

1. **Restore UI & state locally (keep out of Git):**
   - **Preferred (private instance repo):** Keep `.env.config` and `site/` in a
     separate private repo and run `make instance-sync` (uses `INSTANCE_DIR`,
     `--instance-dir <path>`, or the default sibling repo).
     [`scripts/sync-instance.py`](../../../scripts/sync-instance.py) mirrors
     `<instance-dir>/site/` → `${CONFIG_ROOT}/site/pages/` and `.env.config` →
     repo root while preserving `.env.secrets` and `station-log.json` (run
     `python scripts/sync-instance.py --dry-run` first if unsure).
   - **Manual copy:** Copy the user's existing `index.html`, `admin.html`,
     `favicon.svg`, `robots.txt`, and `assets/` (plus any `favicon.{ico,png}`,
     `apple-touch-icon.png`, `manifest.{public,admin}.webmanifest`, and
     `sw.{public,admin}.js`) into `${CONFIG_ROOT}/site/pages/`.
   - Copy their existing `station-log.json` into `${CONFIG_ROOT}/site/station-log.json`.
   - Verify `git status` shows zero tracked/untracked personal UI files under
     `site/` (`config/*/` is gitignored).
2. **Re-point domain references in the restored pages:**
   - Inspect `index.html` and `admin.html` for old domain links (e.g., old
     `overseerr.<old-domain>` or `<service>.<old-domain>` URLs) and update them
     to match the new `.env.config` `DOMAIN` and `PUBLIC_OVERSEERR_HOST`.
   - Confirm `index.html` still passes the public-safety rules (no LAN IPs,
     ports, secrets, or admin links).
3. **Activate & verify:**
   - Set `SITE_ENABLED=true` in `.env.config`.
   - Run `make check`, `make site-build`, `make site-check`, and `make edge-apply`
     → `make edge-verify` (per [`station-admin-bootstrap`](../station-admin-bootstrap/SKILL.md)).

---

## Workflow C — Editing & troubleshooting

- **Edit existing UI:** Edit files in your private instance repo's
  `<instance-dir>/site/` directory and run `make instance-sync` (preview with
  `python scripts/sync-instance.py --dry-run`). **Important:** `sync-instance.py`
  mirrors the tree and **deletes** files in `${CONFIG_ROOT}/site/pages/` that
  are absent from `<instance-dir>/site/` — do not edit `${CONFIG_ROOT}/site/pages/`
  directly when using an instance repo, or the next sync will overwrite/remove
  your changes. If you do not use an instance repo, edit
  `${CONFIG_ROOT}/site/pages/` directly. Then run
  `docker compose --env-file .env.config --profile advanced restart site`
  (no image rebuild needed; `init.sh` re-copies `/custom` → `/srv/{public,admin}`
  and recalculates `style.css?v=<hash>` on every start) followed by
  `make site-check` and `make edge-verify`.
- **Stale icons, images, JS, or precached files:** `init.sh` only auto-hashes
  `assets/style.css`. After replacing other files under `assets/` or icons,
  bump query strings/filenames (or purge Cloudflare's `/assets/*` cache TTL) and
  bump `CACHE_NAME` in `sw.public.js` if those paths are precached.
- **`444` / connection closed via Cloudflare:** The tunnel route is missing
  `httpHostHeader` (must match `PUBLIC_SITE_HOST`, `PUBLIC_WWW_HOST`, or
  `PUBLIC_ADMIN_HOST`) — run `make edge-check` / `make edge-apply`.
- **`502 Bad Gateway` on `/api/*` or page:** Inspect `docker logs site`; verify
  `${CONFIG_ROOT}/site/pages/{index,admin}.html` exist and `log_api.py` started.
- **Public-safety gate:** Never verify only with `200` on `/` — always run
  `make site-check` (proves `/admin.html`, `/api/health`, `/api/station-log` are
  `404` on the public host and `no-store`/`noindex` are set on the admin host)
  and `make edge-verify` (proves `PUBLIC_ADMIN_HOST` returns `302` to Access).
