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
failed=0
for var in PUID PGID TZ MEDIA_ROOT DOWNLOAD_ROOT CONFIG_ROOT VPN_PROVIDER VPN_ENABLED \
           VPN_DNS VPN_PROTOCOL VPN_PORT VPN_KILL_SWITCH DOMAIN ACME_EMAIL \
           PUBLIC_SITE_HOST PUBLIC_ADMIN_HOST PUBLIC_OVERSEERR_HOST; do
    # `.+' not just `=`: an empty value is a broken config, not a present key.
    if ! grep -Eq "^$var=.+" .env.config; then
        echo "MISSING in .env.config: $var"; failed=1
    fi
done
if [ "$failed" -ne 0 ]; then
    echo "Environment check FAILED for .env.config"; exit 1
fi
echo ".env.config looks OK"

echo "==> Validating expected keys in .env.secrets"
failed=0
for var in OPENVPN_USER OPENVPN_PASSWORD PLEX_CLAIM PROWLARR_API_KEY PROWLARR_AUTH_USERNAME \
           PROWLARR_AUTH_PASSWORD BAZARR_API_KEY RADARR_API_KEY RADARR_AUTH_USERNAME \
           RADARR_AUTH_PASSWORD SONARR_API_KEY SONARR_AUTH_USERNAME SONARR_AUTH_PASSWORD \
           QBITTORRENT_USERNAME QBITTORRENT_PASSWORD; do
    if ! grep -Eq "^$var=.+" .env.secrets; then
        echo "MISSING in .env.secrets: $var"; failed=1
    fi
done
if [ "$failed" -ne 0 ]; then
    echo "Environment check FAILED for .env.secrets"; exit 1
fi
echo ".env.secrets looks OK (values not displayed)"

# Tunnel token: report which file holds it (never the value). An EMPTY value in
# .env.secrets is present-but-unusable - cloudflared would start tokenless and
# die quietly - so it FAILS here instead of reading as "set".
if grep -Eq '^CLOUDFLARE_TUNNEL_TOKEN=.+' .env.config 2>/dev/null; then
    echo "ERROR: CLOUDFLARE_TUNNEL_TOKEN has a value in .env.config, which is committed - move it to .env.secrets"
    exit 1
fi
if grep -Eq '^CLOUDFLARE_TUNNEL_TOKEN=.+' .env.secrets 2>/dev/null; then
    echo "CLOUDFLARE_TUNNEL_TOKEN: set in .env.secrets"
elif grep -q '^CLOUDFLARE_TUNNEL_TOKEN=' .env.secrets 2>/dev/null; then
    echo "ERROR: CLOUDFLARE_TUNNEL_TOKEN in .env.secrets is EMPTY - make tunnel-up would start a dead tunnel"
    exit 1
else
    echo "ERROR: CLOUDFLARE_TUNNEL_TOKEN is not set in .env.secrets - Cloudflare Tunnel cannot start"
    exit 1
fi

# The token only reaches the container if Compose interpolates it from these
# files alone: fail when a compose variable is missing from both (a key in the
# wrong file is otherwise only noticed at `up` time, as an empty value).
bash scripts/tunnel-up.sh --config || exit 1

echo "==> Environment checks completed successfully"
