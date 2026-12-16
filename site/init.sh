#!/bin/sh
# ------------------------------------------------------------------------------
# Entrypoint hook for the `site` image (runs before nginx starts).
#
# Source files are baked into the image at /site. This lays out two document
# roots so the admin page is only reachable on its own hostname:
#
#   /srv/public  = landing page only (admin.html is deliberately excluded)
#   /srv/admin   = admin page as index.html, plus shared assets
#
# The Host header selects the server block (site/nginx.conf); unknown Hosts get
# connection-refused. The layout is rebuilt on every start because it is a
# handful of small files.
# ------------------------------------------------------------------------------
set -eu

SITE_DIR=/site
PUBLIC_ROOT=/srv/public
ADMIN_ROOT=/srv/admin

rm -rf "$PUBLIC_ROOT" "$ADMIN_ROOT"
mkdir -p "$PUBLIC_ROOT/assets" "$ADMIN_ROOT/assets"

# Public root: everything except the admin page.
cp "$SITE_DIR"/index.html "$SITE_DIR"/favicon.svg "$PUBLIC_ROOT"/
cp "$SITE_DIR"/assets/* "$PUBLIC_ROOT"/assets/
cp "$SITE_DIR"/robots.txt "$PUBLIC_ROOT"/

# Admin root: admin.html presented as the index of its own host.
cp "$SITE_DIR"/admin.html "$ADMIN_ROOT"/index.html
cp "$SITE_DIR"/admin.html "$ADMIN_ROOT"/admin.html
cp "$SITE_DIR"/favicon.svg "$ADMIN_ROOT"/
cp "$SITE_DIR"/assets/* "$ADMIN_ROOT"/assets/

# Cache-bust style.css by content hash so Cloudflare's /assets/*.css cache
# never serves a stale stylesheet after a site rebuild.
CSS_HASH=$(sha256sum "$SITE_DIR/assets/style.css" | cut -c1-8)
for html in "$PUBLIC_ROOT/index.html" "$ADMIN_ROOT/index.html" "$ADMIN_ROOT/admin.html"; do
  sed -i "s|assets/style\.css[^\"]*|assets/style.css?v=$CSS_HASH|g" "$html"
done

# Fail fast (instead of serving empty 404s) if the image is missing a file.
for f in "$PUBLIC_ROOT/index.html" "$ADMIN_ROOT/index.html" "$ADMIN_ROOT/assets/style.css"; do
  [ -s "$f" ] || { echo "site: missing $f" >&2; exit 1; }
done

# Ensure the runtime Station Log file exists in the mounted /data volume.
if [ ! -f /data/station-log.json ]; then
  echo '[]' > /data/station-log.json
fi

# Start the localhost-only Station Log API (proxied only on the admin vhost).
python3 /site/log_api.py &

echo "site: roots ready (public: $(ls "$PUBLIC_ROOT" | wc -w) entries)"
