#!/bin/sh
# Spec for the cloudflared service, from the two env files only.
#
# TUNNEL_TOKEN=${CLOUDFLARE_TUNNEL_TOKEN:-} is interpolated by Compose from the
# env files passed with --env-file and from the caller's process environment -
# NOT from ./.env and not from the container's env_file.
#
#   bash scripts/tunnel-up.sh            # up -d + fail-loud verification
#   bash scripts/tunnel-up.sh --config   # interpolation check only (starts nothing)
cd "$(dirname "$0")/.." || exit 1

# Both files on every tunnel command: .env.config = project values,
# .env.secrets = token. Order does not matter (keys are disjoint).
TUNNEL_ENV_FILES="--env-file .env.config --env-file .env.secrets"

read_cfg_val() {
    [ -f .env.config ] || return 0
    tr -d '\r' < .env.config \
        | sed -n "s/^[[:space:]]*$1=//p" \
        | head -n 1 \
        | sed -e 's/[[:space:]]*#.*$//' -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//"
}

cf_enabled=$(printf '%s' "$(read_cfg_val CLOUDFLARED_ENABLED)" | tr '[:upper:]' '[:lower:]')
case "${cf_enabled:-true}" in
    1|true|yes|on) cf_enabled=true ;;
    *) cf_enabled=false ;;
esac

if [ "${1:-}" = "--config" ]; then
    # Read-only. `config` warns "variable X is not set" for anything neither
    # file supplies, so silence (exit 0, no warnings) proves a fresh shell -
    # with nothing exported - interpolates every service completely.
    out=$(docker compose $TUNNEL_ENV_FILES --profile advanced config 2>&1 >/dev/null)
    warns=$(printf '%s\n' "$out" | grep 'variable is not set')
    if [ -n "$warns" ]; then
        echo "$warns" >&2
        echo "ERROR: a fresh shell lacks values that docker-compose.yml interpolates." >&2
        echo "       Add them to .env.config (non-secret) or .env.secrets (secret)." >&2
        exit 1
    fi
    echo "interpolation OK: .env.config + .env.secrets supply every compose variable"
    exit 0
fi

if [ "$cf_enabled" != "true" ]; then
    echo "[skip] tunnel-up: CLOUDFLARED_ENABLED=false in .env.config (LAN-only mode)"
    exit 0
fi

docker compose $TUNNEL_ENV_FILES --profile cloudflared up -d --no-deps cloudflared || exit 1
exec bash scripts/verify-tunnel-env.sh
