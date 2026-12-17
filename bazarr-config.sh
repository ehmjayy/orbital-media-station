#!/bin/sh
# Container entrypoint for `make bazarr-apply` (`bazarr-config` service).
# Delegates to the shared Python applier (`scripts/bazarr-apply.py`), which uses
# Python stdlib only (no curl required in python:3.11-alpine).
set -e

export BAZARR_URL="${BAZARR_URL:-http://bazarr:6767}"
exec python3 /config/bazarr-apply.py "$@"
