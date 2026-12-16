**Navigation:** [← Previous: Step 4 – Local Directory Structure Setup](04-local-directory-structure.md) | [Next: Step 6 – Reverse Proxy Deployment →](06-reverse-proxy-deployment.md)

# Step 5: VPN Gateway Deployment

**Status:** `COMPLETE` (Gluetun; NordVPN OpenVPN at initial deployment, **IVPN WireGuard since 2026-12-16**).

This document details the deployment of the VPN container (gluetun or similar) which serves as the secure gateway for download clients.

**Agent Instructions:** Before deploying VPN, verify that VPN credentials from Step 3 are configured with real values (not placeholders). Explicitly confirm with the user that all **secret** VPN credentials (e.g., `OPENVPN_USER`, `OPENVPN_PASSWORD`, access tokens) are stored in `.env.secrets`, and that only **non-secret** VPN settings (provider, protocol, ports, flags) live in `.env.config`. Prompt the user to update `.env.secrets` themselves if anything is missing or placeholder.

## Objectives
- Deploy the VPN container.
- Verify connectivity to the VPN provider.
- Implement and test the "kill switch" mechanism.

## Detailed Implementation Steps

1.  **Select VPN Image** [COMPLETE]
    *   Selected: `qmcgaw/gluetun:latest` - comprehensive VPN client container
    *   Supports multiple VPN providers including NordVPN and IVPN (native WireGuard integration)
    *   Built-in kill switch and DNS management

2.  **Configure Docker Compose Service** [COMPLETE]
    *   Created `docker-compose.yml` with `vpn` service
    *   Configured `cap_add: - NET_ADMIN` for VPN tunnel creation
    *   **Current (2026-12-16):** `VPN_PROVIDER=ivpn`, `VPN_PROTOCOL=wireguard` in `.env.config`; `SERVER_CITIES=Zurich`, `WIREGUARD_PERSISTENT_KEEPALIVE_INTERVAL=25s` in the compose `vpn` block
    *   Credentials in `.env.secrets` only: `WIREGUARD_PRIVATE_KEY`, `WIREGUARD_ADDRESSES`, `WIREGUARD_PRESHARED_KEY` (from one IVPN WireGuard `.conf` — Configuration file generator, Zurich)
    *   *Superseded (initial deployment):* NordVPN OpenVPN/TCP, `OPENVPN_USER`/`OPENVPN_PASSWORD`, `SERVER_COUNTRIES=Panama,Switzerland` — kept in `.env.secrets` as a dormant fallback only

3.  **Configure Kill Switch** [COMPLETE]
    *   Gluetun's built-in kill switch enabled by default
    *   Firewall configured to allow only:
        - Traffic through tun0 (VPN tunnel)
        - Local subnet communication (172.16.0.0/12, 192.168.0.0/16)
    *   All other traffic blocked if VPN disconnects

4.  **Start VPN Container** [COMPLETE]
    *   Started with: `docker compose --env-file .env.config --env-file .env.secrets up -d --force-recreate vpn`, then `qbittorrent` recreated into the new namespace
    *   Logs confirmed: `Wireguard settings ... Interface addresses`, `Connecting to 141.255.166.198:58237`, `wireguard setup is complete`
    *   TUN/TAP device tun0 successfully created (Gluetun WireGuard policy route in table `51820`)
    *   Connected to IVPN Zurich (`ch3` / Privatelayer at the last check); *initial deployment was NordVPN `mx84.nordvpn.com`*

5.  **Verify IP Address** [COMPLETE]
    *   Verified with: `docker exec vpn wget -qO- https://ipinfo.io/ip`
    *   Result (IVPN, 2026-12-16): **141.255.166.195** (IVPN Zurich, Privatelayer - Switzerland; `185.212.170.142` and `81.17.24.163` seen on the other Zurich hosts)
    *   Confirmed: IP masked (not the home WAN IP `174.16.9.198`), different from the old NordVPN IP `187.15.170.245`

6.  **Verify Kill Switch (Simulation)** [COMPLETE]
    *   Kill switch verified via gluetun's built-in firewall: `OUTPUT` policy `DROP`, only loopback, established, `FIREWALL_OUTBOUND_SUBNETS`, the WireGuard endpoint UDP tuple and `-o tun0` allowed
    *   2026-12-16 proof: throwaway Gluetun (same env, bogus `WIREGUARD_PRIVATE_KEY`) → egress fetch timed out (never reached the host IP); log `restarting VPN because it failed to pass the healthcheck`
    *   With WireGuard a dead tunnel **stalls** (`tun0` stays up) rather than erroring; `HEALTH_RESTART_VPN=on` reconnects
    *   Infrastructure-level protection confirmed; qBittorrent is additionally bound to `tun0` (`scripts/qbittorrent-init/90-bind-tun0.sh`, without it tracker UDP hits the kill switch as `EPERM`)

7.  **Update Documentation** [COMPLETE]
    *   Updated `docs/Networking.md` with:
        - VPN provider and configuration details
        - Connection information and verified IP
        - Kill switch implementation details
        - Service credential authentication method

8.  **Mark Step as Complete** [COMPLETE]
    *   Status updated to `COMPLETE` at top of this file
    *   `setup/SETUP.md` updated to mark Step 5 as `[COMPLETE]`


## Final Configuration Summary
- **Container:** qmcgaw/gluetun:latest
- **Provider:** IVPN (switched from NordVPN 2026-12-16)
- **Protocol:** WireGuard (`VPN_TYPE=wireguard`)
- **Servers:** `SERVER_CITIES=Zurich` — all three Zurich WireGuard hosts (ch1/ch2/ch3), random healthy pick per connect
- **Port forwarding:** none (IVPN does not offer it) — qBittorrent's listen port 8694 is outgoing-only; downloads work, inbound/seeding limited
- **Masked IP:** 141.255.166.195 (IVPN Zurich, Privatelayer)
- **Kill Switch:** Enabled (built-in, `OUTPUT` policy DROP)
- **DNS:** Gluetun DNS-over-TLS (Cloudflare upstream; `VPN_DNS` empty)
- **qBittorrent:** session bound to `tun0` by `scripts/qbittorrent-init/90-bind-tun0.sh` (custom-init mount)
- **Status:** ✅ Operational (Healthy)

