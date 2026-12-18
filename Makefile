.PHONY: doctor init-secrets bootstrap apply plan drift export buildarr-apply bazarr-apply maintainerr-apply maintainerr-check edge-plan edge-check edge-apply edge-verify tunnel-up tunnel-check site-build site-check skills-install up up-d down restart logs clean pull build check

# Windows host without a POSIX shell: make + cmd.exe mangle `if ... then`,
# `$(...)` and quoting, and a bare `sh`/`bash` resolves to nothing or to WSL
# (which has no Docker CLI). So every recipe below is a single plain program
# call and the shell logic lives in scripts/*.sh or scripts/*.py, run with `bash`
# or `$(PYTHON)`.
ifneq ($(and $(OS),$(filter Windows_NT,$(OS))),)
override SHELL := cmd.exe
PYTHON ?= python
SKILLS_INSTALL_CMD := powershell -NoProfile -ExecutionPolicy Bypass -File scripts/install-skills.ps1
else
PYTHON ?= python3
SKILLS_INSTALL_CMD := sh scripts/install-skills.sh
endif

# Verify required host CLIs, Docker daemon, and env files
doctor:
	$(PYTHON) scripts/bootstrap.py doctor

# Generate secure random internal API keys and UI logins for placeholders in .env.secrets
init-secrets:
	$(PYTHON) scripts/bootstrap.py init-secrets

# Create network/dirs, seed API keys, start core stack, and wait healthy
bootstrap:
	$(PYTHON) scripts/bootstrap.py bootstrap

# Full idempotent convergence across prereqs, core stack, config appliers, and tunnel
apply:
	$(PYTHON) scripts/bootstrap.py apply

# Dry-run preview of `make apply` without mutating state
plan:
	$(PYTHON) scripts/bootstrap.py apply --dry-run

# Non-destructive drift detection across env, secrets, appliers, and edge (0=sync, 2=drift, 1=err)
drift:
	$(PYTHON) scripts/bootstrap.py drift

# Export live Buildarr, Maintainerr, and Cloudflare Edge config with secrets redacted
export:
	$(PYTHON) scripts/bootstrap.py export

# Apply buildarr configuration
buildarr-apply:
	docker compose --env-file .env.config --profile advanced run --rm buildarr

# Push Bazarr settings from .env.secrets into the running Bazarr (idempotent)
bazarr-apply:
	docker compose --env-file .env.config --profile advanced run --rm bazarr-config

# Reconcile Maintainerr settings, integrations, and retention rules from maintainerr.yml
maintainerr-apply:
	$(PYTHON) scripts/maintainerr-apply.py

# Dry-run preview of Maintainerr drift without mutating state (exits 2 on drift)
maintainerr-check:
	$(PYTHON) scripts/maintainerr-apply.py --dry-run --check

# Preview Cloudflare Tunnel, DNS, and Access diff without mutating live state
edge-plan:
	$(PYTHON) scripts/cloudflare-edge.py --plan

# Dry-run drift check for Cloudflare Edge (exits 2 on drift)
edge-check:
	$(PYTHON) scripts/cloudflare-edge.py --plan --check

# Reconcile Cloudflare Tunnel ingress, DNS CNAMEs, and Access apps from cloudflare-edge.yml
edge-apply:
	$(PYTHON) scripts/cloudflare-edge.py --apply

# Verify public HTTP baseline across all declared Cloudflare Edge hostnames
edge-verify:
	$(PYTHON) scripts/cloudflare-edge.py --verify

# Link repo-canonical skills (.agents/skills/*) into ~/.agents/skills/
skills-install:
	$(SKILLS_INSTALL_CMD)

# Public edge: Cloudflare Tunnel (token lives ONLY in .env.secrets).
#
# TUNNEL_TOKEN=${CLOUDFLARE_TUNNEL_TOKEN:-} in docker-compose.yml is a Compose
# *interpolation* variable: it is resolved from the --env-file list and from the
# caller's process environment, never from the container's env_file. A fresh
# shell that has not exported the token used to start cloudflared with an EMPTY
# token, and the container stayed "Up" while the tunnel was dead.
#
# Fix: pass BOTH env files to every tunnel command (`--env-file` also sets the
# project environment, so one flag pair covers interpolation and the ${VAR}
# registry; verified with the Go plugin 2.29.7 and the v1 shim 5.8.1), then
# check the container itself - non-empty token and a fresh registered
# connection - and fail non-zero. See scripts/tunnel-up.sh / verify-tunnel-env.sh.
# `make tunnel-check` proves it from a shell with NOTHING exported.
tunnel-up:
	bash scripts/tunnel-up.sh

# Read-only proof that .env.config + .env.secrets cover every compose variable
# (starts/recreates nothing).
tunnel-check:
	bash scripts/tunnel-up.sh --config
	bash scripts/fresh-shell-check.sh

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
	docker run --rm --network proxy curlimages/curl:latest -fsS -o /dev/null -D - -H "Host: admin.cooperstation.stream" http://site:8080/ 2>&1 | grep -qi "cache-control: no-store"
	bash scripts/site-check.sh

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

# Validate environment configuration files. Checks that every compose
# interpolates is supplied (so nothing silently defaults to empty), that each
# required key has a NON-empty value, and that the tunnel token is in
# .env.secrets only. Prints the file that holds the token, never the value.
check:
	bash scripts/env-check.sh
