# Always-On Host Setup (Windows, macOS, Linux)

Orbital Media Station's Compose file already sets `restart: unless-stopped` on persistent services (`plex`, `vpn`, `qbittorrent`, `radarr`, `sonarr`, `prowlarr`, `bazarr`, `overseerr`, `maintainerr`, `npm`, `site`, `cloudflared`). Whenever the Docker engine starts, all previously running persistent containers come back automatically.

What Compose **cannot** manage is the host itself: keeping the OS awake, starting Docker after a reboot (even before someone sits down at the keyboard), preventing Docker Desktop from pausing the VM, and recovering if the desktop engine crashes.

All steps in this guide are **opt-in** and live on the host—none run automatically from `make apply`, and no usernames, passwords, or machine-specific BIOS changes belong in Git.

## At a glance

| Concern | Windows (Docker Desktop) | macOS (Docker Desktop) | Linux (Docker Engine) |
|---|---|---|---|
| **Recommended unattended boot** | Sysinternals **Autologon** (encrypted LSA secret) + optional `LockOnLogon` | **Automatic login** (only if FileVault is off) or manual unlock after reboot | Native `dockerd` via `systemd` (no desktop login required) |
| **Keep engine active** | `AutoStart: true` + `UseResourceSaver: false` | Start at sign-in + `UseResourceSaver: false` | `systemctl enable --now docker` |
| **Crash / drift watchdog** | [`scripts/install-watchdog.ps1`](../scripts/install-watchdog.ps1) (Scheduled Task) | Optional `launchd` LaunchAgent | `systemd` handles `dockerd`; containers use `unless-stopped` |
| **Sleep / hibernate** | AC sleep & hibernate = `0` (Never) | `pmset` sleep `0`, `autorestart 1` | Mask sleep/suspend targets if desktop-installed |
| **OS updates** | Set Windows Update Active Hours | Disable automatic restart on updates | Configure unattended-upgrades reboot policy |
| **Power recovery** | BIOS **Restore on AC Power Loss** (or laptop **Wake on AC**) | `sudo pmset -a autorestart 1` | BIOS **Restore on AC Power Loss** |

---

## Windows (Docker Desktop — recommended pattern)

Using Docker Desktop with **Sysinternals Autologon** keeps a full interactive desktop session for Docker Desktop and any companion user-level services, and survives app updates without having to edit Scheduled Task logon types.

1. **Unattended boot (Autologon):**
   - Set a password on the host user account if it does not have one.
   - Use Microsoft Sysinternals **Autologon** (`Autologon64.exe`) so the password is stored as an encrypted **LSA secret** — never store a plaintext `DefaultPassword` in the registry.
   - *(Recommended when others have physical access)* Install a post-logon lock task (`-LockOnLogon` below) that calls `rundll32.exe user32.dll,LockWorkStation` ~20s after logon so the session locks while Docker and background services keep running.

2. **Docker Desktop settings:**
   - Enable **Start Docker Desktop when you sign in** (`"AutoStart": true`).
   - Disable **Resource Saver** (`"UseResourceSaver": false` in `%APPDATA%\Docker\settings-store.json` and `%APPDATA%\Docker\settings.json`, or **Settings → Resources → Resource Saver**). Restart Docker Desktop once after editing JSON directly.

3. **Watchdog Scheduled Task (opt-in):**
   Run from the repo root in PowerShell:
   ```powershell
   .\scripts\install-watchdog.ps1 -DryRun
   .\scripts\install-watchdog.ps1 -LockOnLogon
   ```
   - Runs [`scripts/stack-watchdog.ps1`](../scripts/stack-watchdog.ps1) headlessly (`conhost.exe --headless`) at logon (+30s) and every 5 minutes (`IgnoreNew`, 3-minute timeout).
   - Starts Docker Desktop if `docker info` fails, then runs `docker start` on any persistent (`unless-stopped` / `always`) container belonging to the project that is not `running`.
   - Leaves one-shot containers (restart policy `no`) and other Compose projects untouched.
   - Logs only actions, warnings, and errors to `%LOCALAPPDATA%\Logs\<project>-watchdog.log` (auto-rotates at 512 KB).
   - Remove later with `.\scripts\install-watchdog.ps1 -Uninstall -LockOnLogon`.

4. **Power, updates, and firmware:**
   - Set **AC** sleep and hibernate timeouts to `0` (Never).
   - Configure **Windows Update Active Hours** to minimize unexpected daytime restarts.
   - Enable **Restore on AC Power Loss** (desktops) or **Wake on AC** (laptops) in BIOS/UEFI. Some OEMs expose this through WMI/CLI (for example, Dell `root\dcim\sysman\biosattributes` exposes `WakeOnAc` on supported models), while others require entering firmware setup manually.
   - On laptops kept plugged in permanently, prefer the vendor's AC/conservation battery charge limit (e.g., Dell **Primarily AC Use**).

*(Alternative: running native Docker Engine inside WSL2 with `systemd` avoids Windows auto-logon, but requires migrating the Compose stack and volumes out of Docker Desktop.)*

---

## macOS (Docker Desktop)

1. **Docker Desktop settings:**
   - Enable **Start Docker Desktop when you sign in**.
   - Disable **Resource Saver** (`"UseResourceSaver": false` in `~/Library/Group Containers/group.com.docker/settings-store.json`, or **Settings → Resources → Resource Saver**).

2. **Power & restart after power failure:**
   ```sh
   sudo pmset -a sleep 0 displaysleep 10 autorestart 1
   ```
   - On **Mac desktop** hardware (Mac mini / Studio / iMac), `autorestart 1` boots back up after power loss.
   - On **MacBook** hardware kept closed, check lid-close / clamshell behavior and battery charge-limit settings.

3. **Unattended boot & FileVault trade-off:**
   - macOS **Automatic Login** lets Docker Desktop start immediately after a reboot, **but only when FileVault is turned off**. With FileVault enabled, macOS stops at the pre-boot unlock prompt after a reboot until a password is entered (or unlocked via `fdesetup authrestart` for a single planned restart).
   - If using automatic login, pair it with immediate screen lock (e.g., a short Login Item/LaunchAgent calling `pmset displaysleepnow` or screen-lock shortcut).

4. **Optional `launchd` watchdog:**
   - Create a per-user `LaunchAgent` plist under `~/Library/LaunchAgents/` with `StartInterval` = `300` (5 minutes) running a small shell script that checks `docker info`, launches `/Applications/Docker.app` (`open -a Docker`) if unreachable, and runs `docker start` on any stopped `unless-stopped`/`always` container labeled `com.docker.compose.project=<project>`.
   - Load with `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/<label>.plist`.

---

## Linux (Native Docker Engine — simplest headless option)

On Linux servers, native Docker Engine runs as a system daemon and needs **no** GUI session or auto-logon:

1. **Enable Docker at boot:**
   ```sh
   sudo systemctl enable --now docker
   ```
   Compose services with `restart: unless-stopped` start automatically with `dockerd`.

2. **Disable sleep / suspend (if a desktop edition or laptop is used):**
   ```sh
   sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target
   ```

3. **Updates & power recovery:**
   - Configure `unattended-upgrades` (or your distro's equivalent) to reboot only during a maintenance window, or notify before rebooting.
   - Enable **Restore on AC Power Loss** in BIOS/UEFI.

4. **Optional note for Docker Desktop on Linux:**
   - If you run Docker Desktop instead of native Docker Engine, it behaves like macOS/Windows (tied to a user login session and subject to Resource Saver). Prefer native Docker Engine for always-on Linux hosts.

---

## General rules across all platforms

- **Do not duplicate watchdogs:** Before wrapping a companion host service (for example, T3 Code or another background daemon), check whether it already registers its own Scheduled Task / `launchd` / `systemd` watchdog. Leave built-in watchdogs alone so updates do not overwrite custom task definitions.
- **Avoid `docker compose up -d` loops in a watchdog:** Starting already-created stopped containers with `docker start` covers `site` and `cloudflared` too, avoids touching one-shot containers, and never risks recreating `cloudflared` without `.env.secrets` interpolation.
- **Keep host-specific state out of Git:** Never commit usernames, hostnames, Autologon/login credentials, or automated firmware edits to the repository.
