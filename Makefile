.PHONY: buildarr-apply bazarr-apply tunnel-up site-build site-check up up-d down restart logs clean pull build check

# Apply buildarr configuration
buildarr-apply:
	docker compose --env-file .env.config --profile advanced run --rm buildarr

# Push Bazarr settings from .env.secrets into the running Bazarr (idempotent)
bazarr-apply:
	docker compose --env-file .env.config --profile advanced run --rm bazarr-config

# Public edge: landing page + Cloudflare Tunnel (needs CLOUDFLARE_TUNNEL_TOKEN)
tunnel-up:
	@if grep -Eq "^CLOUDFLARE_TUNNEL_TOKEN=.+" .env.config 2>/dev/null || grep -Eq "^CLOUDFLARE_TUNNEL_TOKEN=.+" .env.secrets 2>/dev/null; then :; else \
	  echo "ERROR: CLOUDFLARE_TUNNEL_TOKEN is not set in .env.config or .env.secrets"; exit 1; fi
	docker compose --env-file .env.config --profile advanced up -d cloudflared site

# Rebuild the landing/admin site image (edit files in site/, then this)
site-build:
	docker compose --env-file .env.config --profile advanced build site
	docker compose --env-file .env.config --profile advanced up -d --no-deps --force-recreate site

# Smoke-test the site on the proxy network (no Cloudflare needed).
# Checks: public page reachable, admin page reachable with no-store, admin
# path missing from the public host.
site-check:
	docker compose --env-file .env.config --profile advanced up -d --no-deps site
	docker run --rm --network proxy curlimages/curl:latest -fsS -H "Host: cooperstation.stream" http://site:8080/ >/dev/null
	docker run --rm --network proxy curlimages/curl:latest -fsS -o /dev/null -D - -H "Host: admin.cooperstation.stream" http://site:8080/ | grep -qi "cache-control: no-store"
	@if docker run --rm --network proxy curlimages/curl:latest -s -o /dev/null -w "%{http_code}" -H "Host: cooperstation.stream" http://site:8080/admin.html | grep -q "^404$$"; then echo "site OK (public index, admin no-store, admin hidden from public host)"; else echo "FAIL: /admin.html reachable on the public host"; exit 1; fi

# Start services (attached) - load config from .env.config
up:
	docker compose --env-file .env.config up

# Start services in background (detached)
up-d:
	docker compose --env-file .env.config up -d

# Stop services
down:
	docker compose --env-file .env.config down

# Restart services
restart:
	docker compose --env-file .env.config restart

# View logs
logs:
	docker compose --env-file .env.config logs -f

# Clean up containers and volumes
clean:
	docker compose --env-file .env.config down -v --remove-orphans

# Pull latest images
pull:
	docker compose --env-file .env.config pull

# Build custom images (if any)
build:
	docker compose --env-file .env.config build

# Validate environment configuration files
check:
	@echo "==> Checking environment configuration files"
	@if [ ! -f .env.config ]; then echo "ERROR: .env.config is missing (copy from .env.config.example)"; exit 1; fi
	@if [ ! -f .env.secrets ]; then echo "ERROR: .env.secrets is missing (copy from .env.secrets.example and NEVER commit it)"; exit 1; fi
	@echo "==> Validating required keys in .env.config"
	@failed=0; \
	for var in PUID PGID TZ MEDIA_ROOT DOWNLOAD_ROOT CONFIG_ROOT VPN_PROVIDER VPN_ENABLED VPN_DNS VPN_PROTOCOL VPN_PORT VPN_KILL_SWITCH DOMAIN ACME_EMAIL PUBLIC_SITE_HOST PUBLIC_ADMIN_HOST PUBLIC_OVERSEERR_HOST; do \
	  if ! grep -Eq "^$$var=" .env.config; then \
	    echo "MISSING in .env.config: $$var"; failed=1; \
	  fi; \
	done; \
	if [ "$$failed" -ne 0 ]; then \
	  echo "Environment check FAILED for .env.config"; exit 1; \
	else \
	  echo ".env.config looks OK"; \
	fi
	@echo "==> Validating expected keys in .env.secrets"
	@failed=0; \
	for var in OPENVPN_USER OPENVPN_PASSWORD PLEX_CLAIM PROWLARR_API_KEY PROWLARR_AUTH_USERNAME PROWLARR_AUTH_PASSWORD BAZARR_API_KEY RADARR_API_KEY SONARR_API_KEY QBITTORRENT_USERNAME QBITTORRENT_PASSWORD; do \
	  if ! grep -Eq "^$$var=" .env.secrets; then \
	    echo "MISSING in .env.secrets: $$var"; failed=1; \
	  fi; \
	done; \
	if [ "$$failed" -ne 0 ]; then \
	  echo "Environment check FAILED for .env.secrets"; exit 1; \
	else \
	  echo ".env.secrets looks OK (values not displayed)"; \
	fi
	@# Tunnel token is optional until Step 14; report which file holds it, never the value.
	@if grep -Eq "^CLOUDFLARE_TUNNEL_TOKEN=.+" .env.config 2>/dev/null; then echo "CLOUDFLARE_TUNNEL_TOKEN: set in .env.config"; \
	elif grep -Eq "^CLOUDFLARE_TUNNEL_TOKEN=.+" .env.secrets 2>/dev/null; then echo "CLOUDFLARE_TUNNEL_TOKEN: set in .env.secrets"; \
	else echo "CLOUDFLARE_TUNNEL_TOKEN: not set (tunnel stays off until Step 14)"; fi
	@echo "==> Environment checks completed successfully"
