# User Management

**Model:** Plex is the identity source and the invitation gate. Overseerr creates the matching account on the friend's first Plex sign-in. Nothing is created by hand. The station is **invitation-only**; there is no public sign-up.

## Default policy

Set by `scripts/overseerr-apply.py` (wrapped by `scripts/overseerr-user-policy.ps1`); stored in Overseerr's DB (`config/overseerr/settings.json` + `db.sqlite3`), not in env files.

| Setting | Value | Meaning |
|---|---|---|
| `newPlexLogin` | `true` | A Plex friend's first **Sign in with Plex** self-provisions an Overseerr user |
| `localLogin` | `true` | Email/password accounts are possible in Overseerr (not used by this runbook) |
| `defaultPermissions` | `160` = `REQUEST` (32) + `AUTO_APPROVE` (128) | New users can request **and** bypass approval for both movies and TV (note: `256` is `AUTO_APPROVE_MOVIE` only, `512` is `AUTO_APPROVE_TV`) |
| `defaultQuotas.movie` | `quotaLimit: 10`, `quotaDays: 7` | Applies to every user without a per-user override |
| `defaultQuotas.tv` | `quotaLimit: 5`, `quotaDays: 7` | Series quotas count **seasons**, so 5 seasons/week is generous for binge-watching |
| `applicationUrl` | `https://overseerr.cooperstation.stream` | Correct links in notifications |
| Admin (user 1) | `ADMIN` flag only (value 2) | Settings API works for it; if a settings page ever returns 403, grant full admin permissions in Settings → Users |

Re-apply after an Overseerr reset, a DB restore, or an upgrade that loses settings (never touches existing users' own permissions/quotas):

```powershell
python scripts/overseerr-apply.py --dry-run   # show the diff only (or .\scripts\overseerr-user-policy.ps1 -WhatIf)
python scripts/overseerr-apply.py             # reconcile main, Plex, Radarr, Sonarr & verify
```

Script notes: reads the admin key from `config/overseerr/settings.json` (falling back to `PLEX_ADMIN_TOKEN` login on fresh instances; never prints secrets); uses `POST /api/v1/settings/main` because Overseerr 1.34/1.35 answers `PATCH` with 405; omits the read-only `apiKey`; syncs Plex name/libraries and Radarr/Sonarr links via `/test`; asserts user 1 is unchanged.

## Invite (onboarding)

1. **Plex** → Settings → Manage access → invite the person by Plex account (or share the library). They accept the invite email and install a Plex client.
2. They open **`https://cooperstation.stream`** and press **Request something** (goes to `https://overseerr.cooperstation.stream`).
3. Their first **Sign in with Plex** on Overseerr creates their account with the defaults above. No admin action needed.
4. Send them a plain-text onboarding message formatted for RCS/SMS (no Markdown such as `**bold**`, backticks, blockquotes, or `[label](url)` links; use bare URLs and short paragraphs):

```text
I invited you to Cooper Station on Plex. Check your email to accept the invite and install a Plex app, or watch at https://app.plex.tv/desktop and look for Cooper Station under More.

To request new movies or shows, go to https://cooperstation.stream and tap Request something, then sign in with Plex. You can also install cooperstation.stream as an app on your phone from your browser menu (Add to Home Screen).

A few quick guidelines:
- Only request content you plan to watch soon so we can conserve storage for everyone.
- You can request up to 10 movies and 5 TV seasons per week.
- Unwatched movies are removed after 180 days and unwatched TV seasons after 90 days (seasons take much more storage than movies).
- Before anything is removed, it appears in Leaving Soon on the Plex home screen for 14 days.
- If a title is removed before you get to it, you can always request it again later.
```
5. Optional: check Overseerr → Settings → Users — the new account should appear with permissions 160.

## Per-user overrides

Overseerr UI → **Settings → Users** → pick the user → **Permissions** (or the **Quotas** section). Empty quota fields fall back to the global limits.

| I want… | Do |
|---|---|
| More/less requests for one person | set *Movie quota* / *Series quota* on that user (empty = global) |
| Require approval for one person | untick **Auto-Approve** in their permissions (their requests stay Pending until approved) |
| Trusted co-admin | grant **Manage Requests** (4); a full admin is **Admin** — do this deliberately |
| Block requests | untick **Request** (32) |
| Disable a request account but keep history | **Disable** on the user (username `-`, email cleared) |

The same values can be set via `POST /api/v1/user/<id>/settings/main` (quotas) or `POST /api/v1/user/<id>` (permissions) with `X-Api-Key` (the UI is the normal path). Editing a user's own permissions/quotas is what *overrides* the global defaults.

**Checking usage & granting temporary extra quota:**

- Inspect live rolling usage via `GET /api/v1/user/<id>/quota` (returns `days`, `limit`, `used`, `remaining`, `restricted` for `movie` and `tv`).
- Quota override keys on `GET`/`POST /api/v1/user/<id>/settings/main`: `movieQuotaLimit`, `movieQuotaDays`, `tvQuotaLimit`, `tvQuotaDays`. Set higher values for a temporary boost; set `null` (or clear in the UI) to revert to the global defaults (`10` movies / `5` TV seasons per `7` days). Admins bypass quotas automatically.
- **Temporary overrides require a scheduled reversion:** Overseerr has no built-in auto-expiring quota overrides, so per-user overrides persist until cleared. Whenever granting a **temporary** quota change, also create a one-time scheduled agent task (using whatever scheduling capability the active agent environment provides) set for the intended expiry—by default after the user's current rolling `quotaDays` window elapses, unless a specific date is requested. When it fires, the task should:
  1. Clear the overridden quota field(s) back to `null` (global defaults) via `POST /api/v1/user/<id>/settings/main` (preserving any unrelated override fields that were not part of the temporary change).
  2. Verify the effective quota via `GET /api/v1/user/<id>/quota` and report the result, noting any requests still inside the rolling window.
  3. If the active environment cannot schedule future agent tasks, tell the user before finishing so the override is not left permanently applied by accident.
- There is **no manual "reset `used` counter" button** in Overseerr—`used` is computed live from request rows inside the rolling `quotaDays` window. Prefer bumping a user's limit temporarily over deleting completed request history (which drops requester metadata). For incomplete or non-started requests, use [`scripts/remove-media.py`](../scripts/remove-media.py) (`--mode request-only`, see [Storage Management](Storage-Management.md#manual-removal-procedures-scriptsremove-mediapy)) so retries stop and the slot is refunded cleanly.

## Removal checklist (manual, by choice)

Decided 2026-12-15: the user list is small and a script that disables accounts is more risk than it saves.

1. **Plex** → Settings → Manage access → remove the friend / unshare all libraries. (Do this first — Plex is the source of truth.)
2. **Overseerr** → Settings → Users → the user → **Delete**. Deleting also removes their request history; use **Disable** instead if you want to keep it.
3. Done. New sessions are already refused by the login-time Plex check.

**What removal does and does not do**

- **Does:** a removed Plex user cannot start a **new** Overseerr session — Overseerr re-checks Plex access at login.
- **Does not:** anything about a session already issued. It keeps working until it expires (default JWT expiry ~30 days). Accepted risk for a small, known user list.
- There is no "delete the Overseerr user when removed from Plex" setting or job in 1.34. *Media Availability Sync* is about titles, not people.

### Optional: automated removed-user report (not used)

Kept in the repo for reference only: `scripts/overseerr-plex-users.ps1` compares the server's Plex share list with Overseerr users and **reports only**, unless `-Apply` is passed.

```powershell
.\scripts\set-plex-admin-token.ps1                                        # once: hidden input -> PLEX_ADMIN_TOKEN in .env.secrets
.\scripts\overseerr-plex-users.ps1 -PlexUrl http://localhost:32400        # dry run (table of users + action)
.\scripts\overseerr-plex-users.ps1 -PlexUrl http://localhost:32400 -Apply # disable users no longer shared on Plex
```

- Plex answers the share list only for the **server owner's** account token → `PLEX_ADMIN_TOKEN` (or environment variable of the same name). Read in memory, never printed.
- Never touched: user 1, anyone with ADMIN or MANAGE_USERS, already-disabled users.
- `-Apply` does exactly what the UI **Disable** does (username `-`, email cleared). Never deletes; one log line per action.
- Aborts if Plex reports **zero** shared users (a stale token must not disable everyone).
- Caveat: a friend who was invited but never accepted is absent from the share list — give new invites a day before treating "missing" as "removed".
- Scheduling is opt-in (Task Scheduler, weekly). Review the dry run once before enabling; redirect output to a log file.
