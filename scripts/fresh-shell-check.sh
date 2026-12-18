#!/bin/sh
# Proof that tunnel startup works from a CLEAN shell: no CLOUDFLARE_TUNNEL_TOKEN
# (or any other key) exported - only the explicit env files, never ./.env.
#
#   bash scripts/fresh-shell-check.sh   # read-only `config`, exit 0 = correct
#
# Reports the interpolated TUNNEL_TOKEN length only - never the value.
# Columns: effective token | registry token | stderr warnings (should be 0).
set -u
cd "$(dirname "$0")/.." || exit 1

if [ "${1:-}" = "--in-clean-env" ]; then
    out=$(docker compose --env-file .env.config --env-file .env.secrets --profile advanced config 2>/dev/null)
    # Effective container env (`TUNNEL_TOKEN:` under environment) and the
    # registry copy compose derives from the interpolation (CLOUDFLARE_TUNNEL_TOKEN:).
    eff=$(printf '%s\n' "$out" | grep '^      TUNNEL_TOKEN:' | head -n 1 \
          | sed 's/^ *TUNNEL_TOKEN: *//; s/^"//; s/"$//' | tr -d '\r\n' | wc -c | tr -d ' ')
    reg=$(printf '%s\n' "$out" | grep -E '^ *CLOUDFLARE_TUNNEL_TOKEN:' | head -n 1 \
          | sed 's/^ *CLOUDFLARE_TUNNEL_TOKEN: *//; s/^"//; s/"$//' | tr -d '\r\n' | wc -c | tr -d ' ')
    warn=$(docker compose --env-file .env.config --env-file .env.secrets --profile advanced config 2>&1 >/dev/null \
           | grep -c 'variable is not set')
    echo "${eff:-0} ${reg:-0} ${warn:-0}"
    exit 0
fi

cf_enabled=true
if [ -f .env.config ]; then
    cf_raw=$(tr -d '\r' < .env.config | sed -n 's/^[[:space:]]*CLOUDFLARED_ENABLED=//p' | head -n 1 | sed -e 's/[[:space:]]*#.*$//' -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//" | tr '[:upper:]' '[:lower:]')
    case "${cf_raw:-true}" in
        1|true|yes|on) cf_enabled=true ;;
        *) cf_enabled=false ;;
    esac
fi

# env -i: no inherited variables at all (least of all CLOUDFLARE_TUNNEL_TOKEN).
# PATH/SystemRoot are needed by the docker CLI.
res=$(env -i PATH="$PATH" SystemDrive="${SystemDrive:-}" SystemRoot="${SystemRoot:-}" bash "$0" --in-clean-env 2>&1)
set -- $res
eff=${1:-0}; reg=${2:-0}; warn=${3:-0}
if [ "$cf_enabled" != "true" ]; then
    if [ "$warn" -ne 0 ]; then
        echo "FAIL: fresh shell (CLOUDFLARED_ENABLED=false) -> $warn unset-variable warning(s); expected 0" >&2
        exit 1
    fi
    echo "PASS: fresh shell (CLOUDFLARED_ENABLED=false, LAN-only) -> 0 warnings"
    exit 0
fi
if [ "$eff" -lt 100 ] || [ "$reg" -lt 100 ] || [ "$warn" -ne 0 ]; then
    echo "FAIL: fresh shell -> container TUNNEL_TOKEN length $eff, registry $reg, $warn unset-variable warning(s); expected >= 100 / >= 100 / 0" >&2
    exit 1
fi
echo "PASS: fresh shell (nothing exported) -> TUNNEL_TOKEN length $eff, registry $reg, 0 warnings"
