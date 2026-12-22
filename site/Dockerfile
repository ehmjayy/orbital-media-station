# Reusable status & admin site engine: one image, two document roots, zero personal UI baked in.
#
# Build context is site/ only (nginx config, template, entrypoint hook, log_api.py).
# Custom pages (index.html, admin.html, optional assets/, favicon.svg, robots.txt)
# are mounted read-only at /custom from ${CONFIG_ROOT}/site/pages and copied into
# container-local /srv/public and /srv/admin on startup.
FROM nginxinc/nginx-unprivileged:alpine

# Global nginx config lives in /etc/nginx; per-host vhosts are rendered at startup
# into /tmp/site-vhosts.conf from nginx.conf.template using PUBLIC_*_HOST env vars.
COPY nginx.conf /etc/nginx/nginx.conf
COPY nginx.conf.template log_api.py webpush.py /site/

# Switch to root briefly to install python3 + py3-cryptography (for Web Push) and prepare uid-101 directories.
USER root
COPY init.sh /docker-entrypoint.d/40-site-init.sh
RUN apk add --no-cache python3 py3-cryptography \
 && chmod 0755 /docker-entrypoint.d/40-site-init.sh \
 && rm -f /etc/nginx/conf.d/default.conf \
 && mkdir -p /srv /data /custom && chown 101:101 /srv /data /custom && chmod 0755 /srv /data /custom
USER 101

EXPOSE 8080
