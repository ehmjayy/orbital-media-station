#!/bin/sh
# `make check`: validates the env files without ever printing a value.
# Kept in a script (not the recipe) so it works under cmd.exe as well as make
# on Linux/macOS.
set -u
cd "$(dirname "$0")/.." || exit 1

echo "==> Checking environment configuration files"
[ -f .env.config ] || { echo "ERROR: .env.config is missing (copy from .env.config.example)"; exit 1; }
[ -f .env.secrets ] || { echo "ERROR: .env.secrets is missing (copy from .env.secrets.example and NEVER commit it)"; exit 1; }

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

read_cfg_val() {
    tr -d '\r' < .env.config \
        | sed -n "s/^[[:space:]]*$1=//p" \
        | head -n 1 \
        | sed -e 's/[[:space:]]*#.*$//' -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//"
}

parse_bool_flag() {
    var_name="$1"
    raw_val=$(read_cfg_val "$var_name" | tr '[:upper:]' '[:lower:]')
    case "$raw_val" in
        true|1|yes|on) return 0 ;;
        false|0|no|off) return 1 ;;
        "")
            echo "MISSING in .env.config: $var_name"
            return 2
            ;;
        *)
            echo "INVALID in .env.config: $var_name='$raw_val' (expected true or false)"
            return 2
            ;;
    esac
}

echo "==> Resolving enabled services from .env.config"
failed=0
is_enabled() {
    eval "val=\${SVC_$1:-0}"
    [ "$val" = "1" ]
}

for pair in \
    "plex:PLEX_ENABLED" \
    "vpn:VPN_ENABLED" \
    "qbittorrent:QBITTORRENT_ENABLED" \
    "radarr:RADARR_ENABLED" \
    "sonarr:SONARR_ENABLED" \
    "prowlarr:PROWLARR_ENABLED" \
    "bazarr:BAZARR_ENABLED" \
    "overseerr:OVERSEERR_ENABLED" \
    "maintainerr:MAINTAINERR_ENABLED" \
    "npm:NPM_ENABLED" \
    "cloudflared:CLOUDFLARED_ENABLED" \
    "site:SITE_ENABLED" \
    "tdarr:TDARR_ENABLED" \
    "sportarr:SPORTARR_ENABLED" \
    "autobrr:AUTOBRR_ENABLED" \
    "flaresolverr:FLARESOLVERR_ENABLED"; do
    svc=${pair%%:*}
    var=${pair#*:}
    parse_bool_flag "$var"
    rc=$?
    if [ "$rc" -eq 0 ]; then
        eval "SVC_${svc}=1"
    elif [ "$rc" -eq 1 ]; then
        eval "SVC_${svc}=0"
    else
        eval "SVC_${svc}=0"
        failed=1
    fi
done

if [ "$failed" -ne 0 ]; then
    echo "Environment check FAILED for .env.config (invalid/missing service toggle)"
    exit 1
fi

plex_external=0
if has_nonempty_key PLEX_EXTERNAL .env.config 2>/dev/null; then
    if parse_bool_flag PLEX_EXTERNAL; then
        plex_external=1
    else
        rc=$?
        if [ "$rc" -ne 1 ]; then
            echo "Environment check FAILED for .env.config (invalid PLEX_EXTERNAL)"
            exit 1
        fi
    fi
fi

enabled_list=""
profile_args=""
for svc in plex vpn qbittorrent radarr sonarr prowlarr bazarr overseerr maintainerr npm cloudflared site tdarr sportarr autobrr flaresolverr; do
    if is_enabled "$svc"; then
        enabled_list="${enabled_list:+$enabled_list, }$svc"
        if [ "$svc" = "plex" ] && [ "$plex_external" -eq 1 ]; then
            continue
        fi
        profile_args="$profile_args --profile $svc"
    fi
done
echo "    Enabled services: ${enabled_list:-none}"
if [ "$plex_external" -eq 1 ]; then
    echo "    Plex mode: external/native host (PLEX_EXTERNAL=true; skipping Docker plex profile)"
fi

# Dependency validation
dep_failed=0
if is_enabled qbittorrent && ! is_enabled vpn; then
    echo "ERROR: QBITTORRENT_ENABLED=true requires VPN_ENABLED=true (qbittorrent uses network_mode: service:vpn)"
    dep_failed=1
fi
if is_enabled bazarr && ! is_enabled radarr && ! is_enabled sonarr; then
    echo "ERROR: BAZARR_ENABLED=true requires RADARR_ENABLED=true and/or SONARR_ENABLED=true"
    dep_failed=1
fi
if is_enabled overseerr && ! is_enabled plex; then
    echo "ERROR: OVERSEERR_ENABLED=true requires PLEX_ENABLED=true"
    dep_failed=1
fi
if is_enabled maintainerr; then
    if ! is_enabled plex || { ! is_enabled radarr && ! is_enabled sonarr; }; then
        echo "ERROR: MAINTAINERR_ENABLED=true requires PLEX_ENABLED=true and (RADARR_ENABLED=true or SONARR_ENABLED=true)"
        dep_failed=1
    fi
fi
if is_enabled site && ! is_enabled cloudflared && ! is_enabled npm; then
    echo "ERROR: SITE_ENABLED=true requires CLOUDFLARED_ENABLED=true or NPM_ENABLED=true (site publishes no host ports)"
    dep_failed=1
fi
if [ "$dep_failed" -ne 0 ]; then
    exit 1
fi
if is_enabled site && is_enabled npm && ! is_enabled cloudflared; then
    echo "WARN: SITE_ENABLED=true with CLOUDFLARED_ENABLED=false — PUBLIC_ADMIN_HOST has no Cloudflare Access auth unless gated in NPM"
fi
if { is_enabled radarr || is_enabled sonarr; } && ! is_enabled qbittorrent; then
    echo "WARN: radarr/sonarr enabled without qbittorrent (assuming external download client)"
fi
if { is_enabled radarr || is_enabled sonarr; } && ! is_enabled prowlarr; then
    echo "WARN: radarr/sonarr enabled without prowlarr (assuming manual indexers)"
fi

echo "==> Validating required keys in .env.config"
req_cfg="PUID PGID TZ CONFIG_ROOT"
if is_enabled plex || is_enabled qbittorrent || is_enabled radarr || is_enabled sonarr || is_enabled bazarr || is_enabled tdarr || is_enabled sportarr || is_enabled site; then
    req_cfg="$req_cfg MEDIA_ROOT"
fi
if is_enabled qbittorrent || is_enabled radarr || is_enabled sonarr || is_enabled sportarr; then
    req_cfg="$req_cfg DOWNLOAD_ROOT"
fi
if is_enabled vpn; then
    req_cfg="$req_cfg VPN_PROVIDER VPN_PROTOCOL VPN_SERVER_CITIES"
fi
if is_enabled plex; then
    req_cfg="$req_cfg PLEX_FRIENDLY_NAME PLEX_LAN_URL PLEX_SCAN_INTERVAL"
fi
if is_enabled bazarr; then
    req_cfg="$req_cfg BAZARR_SUBTITLE_PROFILE BAZARR_SUBTITLE_LANGS"
fi
if is_enabled npm; then
    req_cfg="$req_cfg ACME_EMAIL"
fi
if is_enabled site; then
    req_cfg="$req_cfg PUBLIC_SITE_HOST PUBLIC_ADMIN_HOST"
fi
if is_enabled cloudflared; then
    req_cfg="$req_cfg DOMAIN CLOUDFLARE_ACCOUNT_ID CLOUDFLARE_ZONE_ID CLOUDFLARE_TUNNEL_ID CLOUDFLARE_ACCESS_TEAM_DOMAIN"
    if is_enabled overseerr; then
        req_cfg="$req_cfg PUBLIC_OVERSEERR_HOST"
    fi
fi

for var in $req_cfg; do
    if ! has_nonempty_key "$var" .env.config; then
        echo "MISSING in .env.config: $var"; failed=1
    elif is_placeholder_key "$var" .env.config; then
        echo "PLACEHOLDER in .env.config: $var"; failed=1
    fi
done
if [ "$failed" -ne 0 ]; then
    echo "Environment check FAILED for .env.config"; exit 1
fi
echo ".env.config looks OK"

req_sec=""
if is_enabled vpn; then
    vpn_protocol=$(read_cfg_val VPN_PROTOCOL | tr '[:upper:]' '[:lower:]')
    case "$vpn_protocol" in
        wireguard)
            req_sec="$req_sec WIREGUARD_PRIVATE_KEY WIREGUARD_ADDRESSES WIREGUARD_PRESHARED_KEY"
            ;;
        openvpn)
            req_sec="$req_sec OPENVPN_USER OPENVPN_PASSWORD"
            ;;
        *)
            echo "ERROR: unsupported VPN_PROTOCOL='$vpn_protocol' in .env.config (expected wireguard or openvpn)"
            exit 1
            ;;
    esac
fi
if is_enabled plex && [ "$plex_external" -ne 1 ]; then
    req_sec="$req_sec PLEX_CLAIM"
fi
if is_enabled prowlarr; then
    req_sec="$req_sec PROWLARR_API_KEY PROWLARR_AUTH_USERNAME PROWLARR_AUTH_PASSWORD"
fi
if is_enabled radarr; then
    req_sec="$req_sec RADARR_API_KEY RADARR_AUTH_USERNAME RADARR_AUTH_PASSWORD"
fi
if is_enabled sonarr; then
    req_sec="$req_sec SONARR_API_KEY SONARR_AUTH_USERNAME SONARR_AUTH_PASSWORD"
fi
if is_enabled bazarr; then
    req_sec="$req_sec BAZARR_API_KEY"
fi
if is_enabled qbittorrent; then
    req_sec="$req_sec QBITTORRENT_USERNAME QBITTORRENT_PASSWORD"
fi

if [ -n "$req_sec" ]; then
    echo "==> Validating expected keys in .env.secrets"
    failed=0
    for var in $req_sec; do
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
else
    echo "==> No service secrets required for current selection"
fi

# Tunnel & Cloudflare Edge secrets: never allowed in .env.config, required only when cloudflared is enabled.
if has_nonempty_key CLOUDFLARE_TUNNEL_TOKEN .env.config 2>/dev/null; then
    echo "ERROR: CLOUDFLARE_TUNNEL_TOKEN has a value in .env.config, which is committed - move it to .env.secrets"
    exit 1
fi
if is_enabled cloudflared; then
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
else
    echo "CLOUDFLARE_TUNNEL_TOKEN: skipped (CLOUDFLARED_ENABLED=false, LAN-only mode)"
fi

for edge_secret in CLOUDFLARE_API_TOKEN CLOUDFLARE_ACCESS_ALLOW_EMAIL; do
    if has_nonempty_key "$edge_secret" .env.config 2>/dev/null; then
        echo "ERROR: $edge_secret has a value in .env.config, which is committed - move it to .env.secrets"
        exit 1
    fi
    if is_enabled cloudflared; then
        if has_nonempty_key "$edge_secret" .env.secrets 2>/dev/null && ! is_placeholder_key "$edge_secret" .env.secrets 2>/dev/null; then
            echo "$edge_secret: set in .env.secrets"
        else
            echo "$edge_secret: not set in .env.secrets (optional; needed only for make edge-plan/edge-apply)"
        fi
    fi
done

if [ -n "$profile_args" ]; then
    # Verify enabled compose services interpolate cleanly without unset-variable warnings.
    # shellcheck disable=SC2086
    out=$(docker compose --env-file .env.config --env-file .env.secrets $profile_args config 2>&1 >/dev/null)
    rc=$?
    warns=$(printf '%s\n' "$out" | grep 'variable is not set' || true)
    if [ "$rc" -ne 0 ] || [ -n "$warns" ]; then
        printf '%s\n' "$out" >&2
        echo "ERROR: docker compose config interpolation check failed." >&2
        exit 1
    fi
    echo "interpolation OK: .env.config + .env.secrets supply every active compose variable"
fi

echo "==> Environment checks completed successfully"
