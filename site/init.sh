#!/bin/sh
# ------------------------------------------------------------------------------
# Entrypoint hook for the `site` image (runs before nginx starts).
#
# Custom UI files live outside the image (mounted at /custom from
# ${CONFIG_ROOT}/site/pages) and are copied into two container-local document
# roots on every start so Windows bind-mount permissions cannot break nginx and
# admin.html is never reachable from the public vhost:
#
#   /srv/public  = landing page only (admin.html is deliberately excluded)
#   /srv/admin   = admin page as index.html, plus shared assets
#
# Hostnames are rendered from site/nginx.conf.template using PUBLIC_SITE_HOST,
# PUBLIC_WWW_HOST, and PUBLIC_ADMIN_HOST; unknown Hosts receive 444.
# ------------------------------------------------------------------------------
set -eu

CUSTOM_DIR=${SITE_CUSTOM_DIR:-/custom}
TEMPLATE_PATH=/site/nginx.conf.template
VHOSTS_CONF=/tmp/site-vhosts.conf
PUBLIC_ROOT=/srv/public
ADMIN_ROOT=/srv/admin

# Require custom index.html and admin.html before starting nginx.
if [ ! -s "$CUSTOM_DIR/index.html" ] || [ ! -s "$CUSTOM_DIR/admin.html" ]; then
  echo "site: custom pages missing in $CUSTOM_DIR (expected index.html and admin.html)." >&2
  echo "site: place your custom UI in \${CONFIG_ROOT}/site/pages (see station-admin-site skill), or set SITE_ENABLED=false." >&2
  exit 1
fi

# Render nginx vhost config from env vars (validated to avoid config injection).
python3 - <<'PY' "$TEMPLATE_PATH" "$VHOSTS_CONF"
import os
import re
import sys

tpl_path, out_path = sys.argv[1], sys.argv[2]
host_re = re.compile(r"^[A-Za-z0-9.-]+$")

site_host = (os.environ.get("PUBLIC_SITE_HOST") or "localhost").strip().lower()
admin_host = (os.environ.get("PUBLIC_ADMIN_HOST") or (f"admin.{site_host}" if site_host != "localhost" else "admin.localhost")).strip().lower()
raw_www = os.environ.get("PUBLIC_WWW_HOST")
if raw_www is None:
    www_host = f"www.{site_host}" if site_host != "localhost" and not site_host.startswith("www.") else ""
else:
    www_host = raw_www.strip().lower()

for label, val in (("PUBLIC_SITE_HOST", site_host), ("PUBLIC_ADMIN_HOST", admin_host)):
    if not host_re.match(val):
        raise SystemExit(f"site: invalid {label}={val!r}")
if www_host and not host_re.match(www_host):
    raise SystemExit(f"site: invalid PUBLIC_WWW_HOST={www_host!r}")

www_block = ""
if www_host and www_host != site_host:
    www_block = (
        "# ---------------------------------------------------------------------------\n"
        f"# www: canonicalise {www_host} -> https://{site_host}\n"
        "# ---------------------------------------------------------------------------\n"
        "server {\n"
        "  listen 8080;\n"
        f"  server_name {www_host};\n"
        f"  return 301 https://{site_host}$request_uri;\n"
        "}\n\n"
    )

with open(tpl_path, "r", encoding="utf-8") as fh:
    rendered = fh.read()

rendered = (
    rendered.replace("{{PUBLIC_SITE_HOST}}", site_host)
    .replace("{{PUBLIC_ADMIN_HOST}}", admin_host)
    .replace("{{WWW_REDIRECT_BLOCK}}", www_block)
)

with open(out_path, "w", encoding="utf-8") as fh:
    fh.write(rendered)
PY

rm -rf "$PUBLIC_ROOT" "$ADMIN_ROOT"
mkdir -p "$PUBLIC_ROOT/assets" "$ADMIN_ROOT/assets"

# Copy first existing candidate file from $CUSTOM_DIR to destination path.
copy_first() {
  _dest="$1"
  shift
  for _name in "$@"; do
    if [ -f "$CUSTOM_DIR/$_name" ]; then
      cp "$CUSTOM_DIR/$_name" "$_dest"
      return 0
    fi
  done
  return 0
}

# Public root: landing page + optional icons/PWA manifest/SW/assets/robots (never admin.*).
cp "$CUSTOM_DIR/index.html" "$PUBLIC_ROOT/index.html"
for icon in favicon.svg favicon.ico favicon.png apple-touch-icon.png; do
  if [ -f "$CUSTOM_DIR/$icon" ]; then
    cp "$CUSTOM_DIR/$icon" "$PUBLIC_ROOT/$icon"
  fi
done
copy_first "$PUBLIC_ROOT/manifest.webmanifest" manifest.public.webmanifest manifest.webmanifest
copy_first "$PUBLIC_ROOT/sw.js" sw.public.js sw.js
if [ -f "$CUSTOM_DIR/robots.txt" ]; then
  cp "$CUSTOM_DIR/robots.txt" "$PUBLIC_ROOT/robots.txt"
else
  printf "User-agent: *\nDisallow: /admin\nDisallow: /admin.html\n" > "$PUBLIC_ROOT/robots.txt"
fi
if [ -d "$CUSTOM_DIR/assets" ]; then
  cp -R "$CUSTOM_DIR/assets/." "$PUBLIC_ROOT/assets/"
fi

# Admin root: admin.html served as the root index (and /admin.html) + shared icons/assets.
cp "$CUSTOM_DIR/admin.html" "$ADMIN_ROOT/index.html"
cp "$CUSTOM_DIR/admin.html" "$ADMIN_ROOT/admin.html"
for icon in favicon.svg favicon.ico favicon.png apple-touch-icon.png; do
  if [ -f "$CUSTOM_DIR/$icon" ]; then
    cp "$CUSTOM_DIR/$icon" "$ADMIN_ROOT/$icon"
  fi
done
copy_first "$ADMIN_ROOT/manifest.webmanifest" manifest.admin.webmanifest manifest.webmanifest
copy_first "$ADMIN_ROOT/sw.js" sw.admin.js sw.js
if [ -d "$CUSTOM_DIR/assets" ]; then
  cp -R "$CUSTOM_DIR/assets/." "$ADMIN_ROOT/assets/"
fi

# Cache-bust assets/style.css by content hash when present so Cloudflare's
# /assets/*.css cache never serves a stale stylesheet after UI updates.
if [ -s "$PUBLIC_ROOT/assets/style.css" ]; then
  CSS_HASH=$(sha256sum "$PUBLIC_ROOT/assets/style.css" | cut -c1-8)
  for html in "$PUBLIC_ROOT/index.html" "$ADMIN_ROOT/index.html" "$ADMIN_ROOT/admin.html"; do
    sed -i "s|assets/style\.css[^\"]*|assets/style.css?v=$CSS_HASH|g" "$html"
  done
fi

# Fail fast if copied HTML roots are empty.
for f in "$PUBLIC_ROOT/index.html" "$ADMIN_ROOT/index.html"; do
  [ -s "$f" ] || { echo "site: missing $f" >&2; exit 1; }
done

# Ensure the runtime Station Log and push subscription files exist in the mounted /data volume.
if [ ! -f /data/station-log.json ]; then
  echo '[]' > /data/station-log.json
fi
if [ ! -f /data/push-subscriptions.json ]; then
  echo '[]' > /data/push-subscriptions.json
fi

# Start the localhost-only Station Log / health API and wait until port 8081 is listening
# before nginx starts accepting requests.
python3 /site/log_api.py &
python3 - <<'PY'
import socket, time
deadline = time.monotonic() + 5.0
while time.monotonic() < deadline:
    try:
        with socket.create_connection(("127.0.0.1", 8081), timeout=0.2):
            break
    except OSError:
        time.sleep(0.05)
PY

echo "site: roots ready (public: $(ls "$PUBLIC_ROOT" | wc -w) entries)"
