#!/bin/sh
# Fail-loud health check for the cloudflared container (used by `make tunnel-up`).
#
# Why: TUNNEL_TOKEN=${CLOUDFLARE_TUNNEL_TOKEN:-} in docker-compose.yml is a
# Compose *interpolation* variable. It is resolved from the env files given with
# --env-file and from the process environment of `compose up` - never from the
# container's env_file. An empty value starts cloudflared with an empty token:
# the container stays "Up" and the tunnel dies quietly. So check the container,
# not the .env files.
#
# Checks (each one prints an error and exits non-zero):
#   1. the container exists and is running;
#   2. its TUNNEL_TOKEN env var is non-empty (length only - the value is never read out);
#   3. it logged "Registered tunnel connection" after it (re)started.
#
#   bash scripts/verify-tunnel-env.sh           # check now, wait up to 20 s for #3
#   bash scripts/verify-tunnel-env.sh --wait 40 # wait longer (first pull, slow edge)
set -u
cd "$(dirname "$0")/.." || exit 1

CONTAINER=${TUNNEL_CONTAINER:-cloudflared}   # override only for testing this script
MIN_TOKEN_LEN=100   # real tokens are ~250 chars; anything shorter is empty/placeholder
WAIT=20
if [ "${1:-}" = "--wait" ] && [ -n "${2:-}" ]; then WAIT="$2"; fi

fail() {
    echo "ERROR: $*" >&2
    echo "       Tunnel NOT connected: cooperstation.stream, Overseerr and the admin" >&2
    echo "       page are unreachable from the internet (Plex/LAN unaffected)." >&2
    echo "       Logs: docker logs $CONTAINER --tail 30" >&2
    exit 1
}

state=$(docker inspect -f '{{.State.Status}}' "$CONTAINER" 2>/dev/null) \
    || fail "$CONTAINER container does not exist - compose up did not create it"
[ "$state" = "running" ] || fail "$CONTAINER is '$state', not running"

# Length of the container's own TUNNEL_TOKEN. `wc -c` counts bytes, the token is ASCII.
len=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$CONTAINER" \
      | grep '^TUNNEL_TOKEN=' | head -n 1 | cut -d= -f2- | tr -d '\r\n' | wc -c | tr -d ' ')
[ -n "$len" ] || fail "cannot read TUNNEL_TOKEN from $CONTAINER"
if [ "$len" -lt "$MIN_TOKEN_LEN" ]; then
    fail "TUNNEL_TOKEN in $CONTAINER is empty/too short (length $len, expected >= $MIN_TOKEN_LEN).
       Compose interpolated CLOUDFLARE_TUNNEL_TOKEN as empty. Put the token in
       .env.secrets (scripts/set-cloudflare-tunnel-token.ps1), then re-run make tunnel-up."
fi

# Only accept a registration newer than this container start: cloudflared
# retries a bad token forever, so stale lines from a previous run prove nothing.
started=$(docker inspect -f '{{.State.StartedAt}}' "$CONTAINER")
ok=0
tries=$WAIT
while [ "$tries" -gt 0 ]; do
    if docker logs --since "$started" "$CONTAINER" 2>&1 | grep -q 'Registered tunnel connection'; then
        ok=1
        break
    fi
    tries=$(( tries - 2 ))
    [ "$tries" -gt 0 ] && sleep 2
done
if [ "$ok" -ne 1 ]; then
    # Distinguish "token refused" from "no network" in the guidance.
    if docker logs --since "$started" "$CONTAINER" 2>&1 | grep -qi 'certificate\|unauthorized\|invalid token\|Provided Tunnel token is not valid'; then
        why="Cloudflare rejected the token (revoked or wrong tunnel) - rotate only if you must"
    else
        why="cloudflared did not register within ${WAIT}s - check outbound HTTPS/DNS"
    fi
    fail "no 'Registered tunnel connection' in $CONTAINER logs since $started (token length is $len, so the token is present): $why"
fi

conns=$(docker logs --since "$started" "$CONTAINER" 2>&1 | grep -c 'Registered tunnel connection')
echo "tunnel OK: $CONTAINER running, TUNNEL_TOKEN length $len, $conns connection(s) registered"
