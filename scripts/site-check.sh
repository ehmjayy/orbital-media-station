#!/bin/bash
# Smoke-test the `site` container on the `proxy` network (no Cloudflare needed).
# Uses PUBLIC_SITE_HOST, PUBLIC_ADMIN_HOST, PUBLIC_WWW_HOST, and SITE_ENABLED
# from .env.config.
set -euo pipefail
cd "$(dirname "$0")/.." || exit 1

[ -f .env.config ] || { echo "ERROR: .env.config is missing" >&2; exit 1; }

read_cfg() {
    tr -d '\r' < .env.config \
        | sed -n "s/^[[:space:]]*$1=//p" \
        | head -n 1 \
        | sed -e 's/[[:space:]]*#.*$//' -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//"
}

site_enabled=$(printf '%s' "$(read_cfg SITE_ENABLED)" | tr '[:upper:]' '[:lower:]')
if [ -z "$site_enabled" ]; then
    site_enabled=false
fi

case "$site_enabled" in
    1|true|yes|on) ;;
    *)
        echo "[skip] site-check: SITE_ENABLED=$site_enabled (configure custom pages in \${CONFIG_ROOT}/site/pages and set SITE_ENABLED=true)"
        exit 0
        ;;
esac

public_host=$(read_cfg PUBLIC_SITE_HOST)
admin_host=$(read_cfg PUBLIC_ADMIN_HOST)
www_host=$(read_cfg PUBLIC_WWW_HOST)
if [ -z "$www_host" ] && [ -n "$public_host" ] && [ "${public_host#www.}" = "$public_host" ]; then
    www_host="www.$public_host"
fi

[ -n "$public_host" ] || { echo "ERROR: PUBLIC_SITE_HOST is empty in .env.config" >&2; exit 1; }
[ -n "$admin_host" ] || { echo "ERROR: PUBLIC_ADMIN_HOST is empty in .env.config" >&2; exit 1; }

export MSYS_NO_PATHCONV=1
export MSYS2_ARG_CONV_EXCL="*"

if [ "$(docker inspect -f '{{.State.Running}}' site 2>/dev/null || echo false)" != "true" ]; then
    MSYSTEM= docker compose --env-file .env.config --profile advanced up -d --no-deps site
fi

# Wait briefly for nginx + log_api.py readiness on `proxy`.
ready=0
for _ in 1 2 3 4 5 6 7 8 9 10; do
    if docker run --rm --network proxy curlimages/curl:latest -fsS -H "Host: $public_host" http://site:8080/ >/dev/null 2>&1; then
        ready=1
        break
    fi
    sleep 1
done
if [ "$ready" -ne 1 ]; then
    echo "FAIL: site did not answer 200 on http://site:8080/ for Host: $public_host" >&2
    exit 1
fi

admin_hdrs=$(docker run --rm --network proxy curlimages/curl:latest -fsS -o /dev/null -D - -H "Host: $admin_host" http://site:8080/)
printf '%s\n' "$admin_hdrs" | grep -qi "cache-control:.*no-store" || {
    echo "FAIL: admin host $admin_host missing Cache-Control: no-store" >&2
    exit 1
}
printf '%s\n' "$admin_hdrs" | grep -qi "x-robots-tag:.*noindex" || {
    echo "FAIL: admin host $admin_host missing X-Robots-Tag: noindex" >&2
    exit 1
}

if [ -n "$www_host" ] && [ "$www_host" != "$public_host" ]; then
    www_code=$(docker run --rm --network proxy curlimages/curl:latest -s -o /dev/null -w '%{http_code}' -H "Host: $www_host" http://site:8080/)
    if [ "$www_code" != "301" ]; then
        echo "FAIL: $www_host returned $www_code (expected 301 -> https://$public_host/)" >&2
        exit 1
    fi
fi

for blocked_path in /admin.html /api/health /api/station-log /manifest.admin.webmanifest /sw.admin.js; do
    code=$(docker run --rm --network proxy curlimages/curl:latest -s -o /dev/null -w '%{http_code}' \
        -H "Host: $public_host" "http://site:8080${blocked_path}")
    if [ "$code" != "404" ]; then
        echo "FAIL: ${blocked_path} returned $code on public host $public_host (expected 404)" >&2
        exit 1
    fi
done

for host_check in "$public_host" "$admin_host"; do
    manifest_hdrs=$(docker run --rm --network proxy curlimages/curl:latest -s -D - -o /dev/null -H "Host: $host_check" http://site:8080/manifest.webmanifest)
    manifest_code=$(printf '%s\n' "$manifest_hdrs" | head -n 1 | awk '{print $2}')
    if [ "$manifest_code" = "200" ]; then
        printf '%s\n' "$manifest_hdrs" | grep -qi "content-type:.*application/manifest+json" || {
            echo "FAIL: $host_check /manifest.webmanifest missing Content-Type: application/manifest+json" >&2
            exit 1
        }
    elif [ "$manifest_code" != "404" ]; then
        echo "FAIL: $host_check /manifest.webmanifest returned $manifest_code (expected 200 or 404)" >&2
        exit 1
    fi
done

docker run --rm --network proxy curlimages/curl:latest -fsS -H "Host: $public_host" http://site:8080/api/status >/dev/null
docker run --rm --network proxy curlimages/curl:latest -fsS -H "Host: $public_host" http://site:8080/api/push/key >/dev/null
push_bad_code=$(docker run --rm --network proxy curlimages/curl:latest -s -o /dev/null -w '%{http_code}' \
    -X POST -H "Host: $public_host" -H "Content-Type: application/json" -d '{}' http://site:8080/api/push/subscribe)
if [ "$push_bad_code" != "400" ] && [ "$push_bad_code" != "503" ]; then
    echo "FAIL: invalid POST /api/push/subscribe returned $push_bad_code (expected 400 or 503)" >&2
    exit 1
fi
docker run --rm --network proxy curlimages/curl:latest -fsS -H "Host: $admin_host" http://site:8080/api/health >/dev/null
docker run --rm --network proxy curlimages/curl:latest -fsS -H "Host: $admin_host" http://site:8080/api/station-log >/dev/null

# Unknown Host must be rejected (444 closes connection -> curl exits non-zero / code 000).
unknown_code=$(docker run --rm --network proxy curlimages/curl:latest -s -o /dev/null -w '%{http_code}' -H "Host: unknown.invalid" http://site:8080/ || true)
if [ "$unknown_code" = "200" ]; then
    echo "FAIL: unknown Host returned 200 (expected 444 connection close)" >&2
    exit 1
fi

echo "site OK ($public_host 200 + /api/status, $admin_host no-store/noindex + /api/health + /api/station-log, admin & internal APIs 404 on public host)"
