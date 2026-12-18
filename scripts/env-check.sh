#!/bin/sh
# `make check`: validates the env files without ever printing a value.
# Kept in a script (not the recipe) so it works under cmd.exe as well as make
# on Linux/macOS.
set -u
cd "$(dirname "$0")/.." || exit 1

echo "==> Checking environment configuration files"
[ -f .env.config ] || { echo "ERROR: .env.config is missing (copy from .env.config.example)"; exit 1; }
[ -f .env.secrets ] || { echo "ERROR: .env.secrets is missing (copy from .env.secrets.example and NEVER commit it)"; exit 1; }

echo "==> Validating required keys in .env.config"
# Strip CR so Windows CRLF files with an empty `KEY=` cannot satisfy `.+`.
has_nonempty_key() {
    tr -d '\r' < "$2" | grep -Eq "^$1=.*[^[:space:]]"
}

has_key_line() {
    tr -d '\r' < "$2" | grep -q "^$1="
}

is_placeholder_key() {
    tr -d '\r' < "$2" | grep -Eq "^$1=[\"']?your_"
}

failed=0
for var in PUID PGID TZ MEDIA_ROOT DOWNLOAD_ROOT CONFIG_ROOT VPN_PROVIDER VPN_PROTOCOL \
           VPN_SERVER_CITIES PLEX_FRIENDLY_NAME PLEX_LAN_URL PLEX_SCAN_INTERVAL \
           BAZARR_SUBTITLE_PROFILE BAZARR_SUBTITLE_LANGS DOMAIN ACME_EMAIL \
           SITE_ENABLED PUBLIC_SITE_HOST PUBLIC_ADMIN_HOST PUBLIC_OVERSEERR_HOST \
           CLOUDFLARE_ACCOUNT_ID CLOUDFLARE_ZONE_ID CLOUDFLARE_TUNNEL_ID \
           CLOUDFLARE_ACCESS_TEAM_DOMAIN; do
    if ! has_nonempty_key "$var" .env.config; then
        echo "MISSING in .env.config: $var"; failed=1
    elif is_placeholder_key "$var" .env.config; then
        echo "PLACEHOLDER in .env.config: $var"; failed=1
    fi
done
site_enabled=$(tr -d '\r' < .env.config | sed -n 's/^SITE_ENABLED=//p' | head -n 1 | sed -e 's/[[:space:]]*#.*$//' -e 's/^[[:space:]]*//; s/[[:space:]]*$//; s/^"//; s/"$//; s/^'\''//; s/'\''$//' | tr '[:upper:]' '[:lower:]')
case "$site_enabled" in
    true|false|1|0|yes|no|on|off) ;;
    "") ;;
    *)
        echo "INVALID in .env.config: SITE_ENABLED='$site_enabled' (expected true or false)"; failed=1
        ;;
esac
if [ "$failed" -ne 0 ]; then
    echo "Environment check FAILED for .env.config"; exit 1
fi
echo ".env.config looks OK"

vpn_protocol=$(tr -d '\r' < .env.config | sed -n 's/^VPN_PROTOCOL=//p' | head -n 1 | sed -e 's/^[[:space:]]*//; s/[[:space:]]*$//; s/^"//; s/"$//; s/^'\''//; s/'\''$//')
case "$vpn_protocol" in
    wireguard)
        vpn_secret_vars="WIREGUARD_PRIVATE_KEY WIREGUARD_ADDRESSES WIREGUARD_PRESHARED_KEY"
        ;;
    openvpn)
        vpn_secret_vars="OPENVPN_USER OPENVPN_PASSWORD"
        ;;
    *)
        echo "ERROR: unsupported VPN_PROTOCOL='$vpn_protocol' in .env.config (expected wireguard or openvpn)"
        exit 1
        ;;
esac

echo "==> Validating expected keys in .env.secrets (VPN_PROTOCOL=$vpn_protocol)"
failed=0
for var in $vpn_secret_vars PLEX_CLAIM PROWLARR_API_KEY PROWLARR_AUTH_USERNAME \
           PROWLARR_AUTH_PASSWORD BAZARR_API_KEY RADARR_API_KEY RADARR_AUTH_USERNAME \
           RADARR_AUTH_PASSWORD SONARR_API_KEY SONARR_AUTH_USERNAME SONARR_AUTH_PASSWORD \
           QBITTORRENT_USERNAME QBITTORRENT_PASSWORD; do
    if ! has_nonempty_key "$var" .env.secrets; then
        echo "MISSING in .env.secrets: $var"; failed=1
    elif is_placeholder_key "$var" .env.secrets; then
        echo "PLACEHOLDER in .env.secrets: $var (run 'make init-secrets' for internal keys/passwords, or set external secrets)"; failed=1
    fi
done
if [ "$failed" -ne 0 ]; then
    echo "Environment check FAILED for .env.secrets"; exit 1
fi
echo ".env.secrets looks OK (values not displayed)"

# Tunnel token: report which file holds it (never the value). An EMPTY value in
# .env.secrets is present-but-unusable - cloudflared would start tokenless and
# die quietly - so it FAILS here instead of reading as "set".
if has_nonempty_key CLOUDFLARE_TUNNEL_TOKEN .env.config 2>/dev/null; then
    echo "ERROR: CLOUDFLARE_TUNNEL_TOKEN has a value in .env.config, which is committed - move it to .env.secrets"
    exit 1
fi
if has_nonempty_key CLOUDFLARE_TUNNEL_TOKEN .env.secrets 2>/dev/null; then
    if is_placeholder_key CLOUDFLARE_TUNNEL_TOKEN .env.secrets 2>/dev/null; then
        echo "ERROR: CLOUDFLARE_TUNNEL_TOKEN in .env.secrets is still a placeholder - set the real token"
        exit 1
    fi
    echo "CLOUDFLARE_TUNNEL_TOKEN: set in .env.secrets"
elif has_key_line CLOUDFLARE_TUNNEL_TOKEN .env.secrets 2>/dev/null; then
    echo "ERROR: CLOUDFLARE_TUNNEL_TOKEN in .env.secrets is EMPTY - make tunnel-up would start a dead tunnel"
    exit 1
else
    echo "ERROR: CLOUDFLARE_TUNNEL_TOKEN is not set in .env.secrets - Cloudflare Tunnel cannot start"
    exit 1
fi

# Cloudflare Edge IaC secrets: optional for everyday runtime, never allowed in .env.config.
for edge_secret in CLOUDFLARE_API_TOKEN CLOUDFLARE_ACCESS_ALLOW_EMAIL; do
    if has_nonempty_key "$edge_secret" .env.config 2>/dev/null; then
        echo "ERROR: $edge_secret has a value in .env.config, which is committed - move it to .env.secrets"
        exit 1
    fi
    if has_nonempty_key "$edge_secret" .env.secrets 2>/dev/null && ! is_placeholder_key "$edge_secret" .env.secrets 2>/dev/null; then
        echo "$edge_secret: set in .env.secrets"
    else
        echo "$edge_secret: not set in .env.secrets (optional; needed only for make edge-plan/edge-apply)"
    fi
done

# The token only reaches the container if Compose interpolates it from these
# files alone: fail when a compose variable is missing from both (a key in the
# wrong file is otherwise only noticed at `up` time, as an empty value).
bash scripts/tunnel-up.sh --config || exit 1

echo "==> Environment checks completed successfully"
