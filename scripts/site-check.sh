#!/bin/bash
# Last leg of `make site-check` (kept out of the recipe so it works under
# cmd.exe too): /admin.html must be 404 on the PUBLIC host.
set -euo pipefail
cd "$(dirname "$0")/.." || exit 1
code=$(docker run --rm --network proxy curlimages/curl:latest -s -o /dev/null -w '%{http_code}' \
        -H 'Host: cooperstation.stream' http://site:8080/admin.html)
if [ "$code" = "404" ]; then
    echo "site OK (public index, admin no-store, admin hidden from public host)"
else
    echo "FAIL: /admin.html returned $code on the public host (expected 404)" >&2
    exit 1
fi

