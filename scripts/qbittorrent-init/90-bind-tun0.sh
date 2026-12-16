#!/usr/bin/with-contenv bash
# LinuxServer.io custom-cont-init hook for qBittorrent.
#
# Why: Gluetun puts VPN traffic on tun0 via its WireGuard policy-routing table
# (fwmark 0xca6c -> table 51820) and leaves eth0's main default route in place.
# An unbound qBittorrent picks the main route, sends tracker announces out eth0
# and Gluetun's kill-switch firewall answers EPERM ("Operation not permitted"),
# so every torrent stalls at 0 %. Binding the libtorrent session to tun0 sends
# all peer/tracker traffic through the tunnel and keeps it there.
#
# Installed by the compose mount scripts/qbittorrent-init -> /custom-cont-init.d
# (see docker-compose.yml, service qbittorrent).
set -eu

CONF=/config/qBittorrent/qBittorrent.conf
IFACE=tun0

# Wait for the tun0 interface (vpn is healthy before qbittorrent starts, but be safe).
for _ in $(seq 1 30); do
    [ -d "/sys/class/net/${IFACE}" ] && break
    sleep 1
done
if [ ! -d "/sys/class/net/${IFACE}" ]; then
    echo "[qbittorrent-init] ${IFACE} not found, skipping interface bind (is vpn up?)"
    exit 0
fi

# qBittorrent only writes the Session\Interface keys when the UI option is used.
# Make sure the [BitTorrent] section exists, then set/replace both keys.
if [ ! -f "$CONF" ]; then
    mkdir -p "$(dirname "$CONF")"
    printf '[BitTorrent]\n' > "$CONF"
fi
if ! grep -q '^\[BitTorrent\]' "$CONF"; then
    printf '\n[BitTorrent]\n' >> "$CONF"
fi
if ! grep -q '^Session\\Interface=' "$CONF"; then
    sed -i "/^\[BitTorrent\]/a Session\\\\Interface=${IFACE}" "$CONF"
fi
if ! grep -q '^Session\\InterfaceName=' "$CONF"; then
    sed -i "/^\[BitTorrent\]/a Session\\\\InterfaceName=${IFACE}" "$CONF"
fi
sed -i "s|^Session\\\\Interface=.*|Session\\\\Interface=${IFACE}|" "$CONF"
sed -i "s|^Session\\\\InterfaceName=.*|Session\\\\InterfaceName=${IFACE}|" "$CONF"
sed -i "s|^Session\\\\InterfaceAddress=.*|Session\\\\InterfaceAddress=|" "$CONF" 2>/dev/null || true

echo "[qbittorrent-init] Session\\\\Interface -> ${IFACE}"
