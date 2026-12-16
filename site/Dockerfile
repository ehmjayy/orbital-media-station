# Cooper Station site: one image, two document roots, no build step.
#
# Build context is site/ only (static files, a few KB). Nothing is generated:
# nginx picks the vhost from the Host header (nginx.conf) and cloudflared is
# the only thing that can reach it.
FROM nginxinc/nginx-unprivileged:alpine

# Default config lives in /etc/nginx (usually writable even when / is not).
COPY nginx.conf /etc/nginx/nginx.conf

# Static files go to /site (read-only source of truth).
COPY index.html admin.html favicon.svg robots.txt log_api.py /site/
COPY assets/ /site/assets/

# The entrypoint copies from /site into the two roots on every start, so edits
# to the static files only need a container restart (`docker compose restart
# site`). Switch to root for the copy, then drop back to the image user.
# /srv must be writable by uid 101 (the entrypoint rebuilds the roots there).
USER root
COPY init.sh /docker-entrypoint.d/40-site-init.sh
RUN apk add --no-cache python3 \
 && chmod 0755 /docker-entrypoint.d/40-site-init.sh \
 && rm -f /etc/nginx/conf.d/default.conf \
 && mkdir -p /srv /data && chown 101:101 /srv /data && chmod 0755 /srv /data
USER 101

EXPOSE 8080
