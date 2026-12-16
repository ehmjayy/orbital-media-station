#!/bin/bash
# Last leg of `make site-check` (kept out of the recipe so it works unde
# cmd.exe too): /admin.html must be 404 on the PUBLIC host.
set -euo pipefail
cd "$(dirname "$0")/.." || exit 1
code=$(docker run --rm --network proxy curlimages/curl:latest -s -o /dev/null -w '%{http_code}' \
        -H 'Host: cooperstation.stream' http://site:8080/admin.html)
if [ "$code" != "404" ]; then
    echo "FAIL: /admin.html returned $code on the public host (expected 404)" >&2
    exit 1
fi
health_pub=$(docker run --rm --network proxy curlimages/curl:latest -s -o /dev/null -w '%{http_code}' \
        -H 'Host: cooperstation.stream' http://site:8080/api/health)
if [ "$health_pub" != "404" ]; then
    echo "FAIL: /api/health returned $health_pub on the public host (expected 404)" >&2
    exit 1
fi
docker run --rm --network proxy curlimages/curl:latest -fsS -H 'Host: cooperstation.stream' http://site:8080/api/status >/dev/null
docker run --rm --network proxy curlimages/curl:latest -fsS -H 'Host: admin.cooperstation.stream' http://site:8080/api/health >/dev/null
echo "site OK (public index + /api/status, admin no-store + /api/health, admin & /api/health hidden from public host)"

