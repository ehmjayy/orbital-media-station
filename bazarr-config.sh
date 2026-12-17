#!/bin/sh
# Idempotent, environment-driven configuration for Bazarr.
#
# Bazarr has no Buildarr/Lidarr-style declarative plugin, and it does not read
# its settings from container environment variables. This one-shot applier
# pushes the values held in .env.secrets into a running Bazarr over its API
# (the same endpoint the web UI uses), so configuration lives in version
# control / env files rather than only in config/bazarr/config/config.yaml.
#
# Run from the host:  make bazarr-apply
# Windows (no POSIX shell / Docker TCP API):  .\scripts\bazarr-apply.ps1
# Set the provider credentials without exposing them: .\scripts\set-opensubtitles-secret.ps1
# Safe to re-run: every field is overwritten with the env value on each run
# (the language profile is only re-created when its name is missing).
#
# Required env (already in .env.secrets): BAZARR_API_KEY, RADARR_API_KEY, SONARR_API_KEY
# Optional env:
#   BAZARR_URL                  default http://bazarr:6767 (the container name)
#   BAZARR_SUBTITLE_PROFILE     language profile to create/update, default "English"
#   BAZARR_SUBTITLE_LANGS       comma-separated ISO 639-1 codes, default "en"
#   BAZARR_AUTH_USERNAME        Bazarr UI Forms-login username
#   BAZARR_AUTH_PASSWORD        Bazarr UI Forms-login password
#   OPENSUBTITLES_USERNAME      OpenSubtitles.com (api.opensubtitles.com) account
#   OPENSUBTITLES_PASSWORD
# Without the BAZARR_AUTH_* or OPENSUBTITLES_* pair, that section is left untouched.
# Values are never echoed: only a present/missing marker is printed.

set -e

if [ -z "$BAZARR_API_KEY" ] || [ -z "$RADARR_API_KEY" ] || [ -z "$SONARR_API_KEY" ]; then
  echo "ERROR: BAZARR_API_KEY, RADARR_API_KEY and SONARR_API_KEY must be set in .env.secrets." >&2
  exit 1
fi

BAZARR_URL="${BAZARR_URL:-http://bazarr:6767}"
API="$BAZARR_URL/api"
PROFILE="${BAZARR_SUBTITLE_PROFILE:-English}"
LANGS="${BAZARR_SUBTITLE_LANGS:-en}"

echo "==> Bazarr config applier -> $BAZARR_URL (profile: $PROFILE, languages: $LANGS)"
echo "    Bazarr API key:    present"
echo "    Radarr API key:    present"
echo "    Sonarr API key:    present"
if [ -n "$OPENSUBTITLES_USERNAME" ] && [ -n "$OPENSUBTITLES_PASSWORD" ]; then
  echo "    OpenSubtitles.com: present"
  OSCOM=1
else
  echo "    OpenSubtitles.com: missing (provider left unchanged)"
  OSCOM=0
fi
if [ -n "$BAZARR_AUTH_USERNAME" ] && [ -n "$BAZARR_AUTH_PASSWORD" ]; then
  echo "    Bazarr UI auth:    present"
  BAZARR_AUTH=1
else
  echo "    Bazarr UI auth:    missing (auth left unchanged)"
  BAZARR_AUTH=0
fi

# Build a curl config file with the form fields so secrets never appear on the
# process command line. (Bazarr's settings endpoint only reads request.form;
# JSON bodies are silently ignored.)
CFG="$(mktemp)"
trap 'rm -f "$CFG"' EXIT

post() {
  code="$(curl -sS -o /dev/null -w '%{http_code}' -X POST "$API/system/settings" -K "$CFG")"
  if [ "$code" != "204" ]; then
    echo "ERROR: Bazarr rejected settings (HTTP $code)." >&2
    exit 1
  fi
}

echo "==> Applying application links and API keys"
{
  echo "header = \"X-API-KEY: $BAZARR_API_KEY\""
  echo 'data-urlencode = "settings-general-use_radarr=true"'
  echo 'data-urlencode = "settings-general-use_sonarr=true"'
  echo 'data-urlencode = "settings-radarr-use_radarr=true"'
  echo 'data-urlencode = "settings-radarr-ip=radarr"'
  echo 'data-urlencode = "settings-radarr-port=7878"'
  echo 'data-urlencode = "settings-radarr-base_url=/"'
  echo "data-urlencode = \"settings-radarr-apikey=$RADARR_API_KEY\""
  echo 'data-urlencode = "settings-sonarr-use_sonarr=true"'
  echo 'data-urlencode = "settings-sonarr-ip=sonarr"'
  echo 'data-urlencode = "settings-sonarr-port=8989"'
  echo 'data-urlencode = "settings-sonarr-base_url=/"'
  echo "data-urlencode = \"settings-sonarr-apikey=$SONARR_API_KEY\""
  echo 'data-urlencode = "settings-general-movie_default_enabled=true"'
  echo 'data-urlencode = "settings-general-serie_default_enabled=true"'
  echo "data-urlencode = \"settings-general-movie_default_profile=$PROFILE\""
  echo "data-urlencode = \"settings-general-serie_default_profile=$PROFILE\""
  # One repeated field per value: a literal ["a","b"] gets stored as a nested
  # list, which Bazarr then cannot read back from config.yaml on restart.
  echo 'data-urlencode = "settings-general-enabled_integrations=radarr"'
  echo 'data-urlencode = "settings-general-enabled_integrations=sonarr"'
  echo 'data-urlencode = "settings-general-enabled_providers=embedsubtitles"'
} > "$CFG"
post
echo "    OK"

if [ "$OSCOM" = "1" ]; then
  echo "==> Applying OpenSubtitles.com account"
  {
    echo "header = \"X-API-KEY: $BAZARR_API_KEY\""
    # Providers first, credentials last: the reverse order leaves a
    # multi-value 'enabled_providers' request in which Bazarr keeps only the
    # last value and drops the credentials (observed on 1.5.3).
    echo 'data-urlencode = "settings-general-enabled_providers=embedsubtitles"'
    echo 'data-urlencode = "settings-general-enabled_providers=opensubtitlescom"'
    echo "data-urlencode = \"settings-opensubtitlescom-username=$OPENSUBTITLES_USERNAME\""
    echo "data-urlencode = \"settings-opensubtitlescom-password=$OPENSUBTITLES_PASSWORD\""
  } > "$CFG"
  post
  # Bazarr accepts the credentials blindly (they are only used at search time);
  # the first subtitle search validates them. Don't worry if the OpenSubtitles.com
  # panel shows "throttled"/"unauthorized" - fix the credentials and re-run.
  echo "    OK"
fi

if [ "$BAZARR_AUTH" = "1" ]; then
  echo "==> Applying Bazarr UI authentication (forms)"
  {
    echo "header = \"X-API-KEY: $BAZARR_API_KEY\""
    echo 'data-urlencode = "settings-auth-type=form"'
    echo "data-urlencode = \"settings-auth-username=$BAZARR_AUTH_USERNAME\""
    echo "data-urlencode = \"settings-auth-password=$BAZARR_AUTH_PASSWORD\""
  } > "$CFG"
  post
  echo "    OK"
fi

# Language profile:
#   - Bazarr creates profile 1 when a `languages-enabled` field accompanies the
#     profile. Re-sending the profile alone is NOT safe on Bazarr 1.5.3: any PATCH
#     to /system/settings re-applies the saved `enabled` language list, and an
#     all-enabled list makes the stored profile look new -> UNIQUE constraint on
#     table_languages_profiles.profileId. So the profile is only pushed when no
#     profile with this name exists yet.
echo "==> Applying language profile"
items=""
id=0
for code2 in $(echo "$LANGS" | sed 's/,/ /g'); do
  [ -n "$items" ] && items="$items,"
  id=$((id + 1))
  items="$items{\"id\":$id,\"language\":\"$code2\",\"audio_exclude\":\"False\",\"audio_include\":\"\",\"forced\":\"False\",\"hi\":\"False\",\"audio_only_include\":\"false\"}"
done
PROFILES="[{\"profileId\":\"1\",\"name\":\"$PROFILE\",\"cutoff\":null,\"items\":[$items],\"mustContain\":\"\",\"mustNotContain\":\"\",\"originalFormat\":null,\"tag\":null}]"

# Profile already saved under this name?
curl -sS -H "X-API-KEY: $BAZARR_API_KEY" "$API/system/languages/profiles" > /tmp/bazarr-profiles.json || true
PROFILE_OK=0
if tr '}' '\n' < /tmp/bazarr-profiles.json \
    | grep -q "\"name\": \"$PROFILE\""; then
  PROFILE_OK=1
fi

if [ "$PROFILE_OK" = "1" ]; then
  echo "    OK (profile \"$PROFILE\" already holds: $LANGS)"
else
  {
    echo "header = \"X-API-KEY: $BAZARR_API_KEY\""
    echo "data-urlencode = \"languages-profiles=$PROFILES\""
    for code2 in $(echo "$LANGS" | sed 's/,/ /g'); do
      echo "data-urlencode = \"languages-enabled=$code2\""
    done
  } > "$CFG"
  post
  echo "    OK (created/updated profile \"$PROFILE\" with: $LANGS)"
fi

echo "==> Verifying"
curl -sS -H "X-API-KEY: $BAZARR_API_KEY" "$API/badges" > /tmp/bazarr-badges.json || true
curl -sS -H "X-API-KEY: $BAZARR_API_KEY" "$API/system/languages/profiles" > /tmp/bazarr-profiles.json || true
python3 - /tmp/bazarr-badges.json /tmp/bazarr-profiles.json << 'PY' || echo "    (summary skipped: python missing)"
import json, sys

try:
    badges = json.load(open(sys.argv[1]))
    print(f"    signalr: sonarr={badges.get('sonarr_signalr')} radarr={badges.get('radarr_signalr')}")
except Exception:
    print("    signalr: unknown")
try:
    profiles = json.load(open(sys.argv[2]))
    print("    language profiles: " + (", ".join(p.get("name", "?") for p in profiles) or "none"))
except Exception:
    print("    language profiles: unknown")
PY

echo "==> Bazarr configuration applied"
