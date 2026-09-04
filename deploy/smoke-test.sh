#!/usr/bin/env sh
set -eu

API_BASE_URL=${1:?usage: smoke-test.sh <api-base-url> [frontend-url]}
FRONTEND_URL=${2:-}
# Matches PRODUCTION_YANDEX_LOGIN_ENABLED in deploy.yml; default off, as in
# scripts/build_frontend.py when --yandex-login-enabled is omitted.
YANDEX_LOGIN_ENABLED=${YANDEX_LOGIN_ENABLED:-false}

curl --fail --silent --show-error --retry 5 --retry-delay 3 \
  "$API_BASE_URL/healthz" | python -c "import json,sys; assert json.load(sys.stdin) == {'status': 'ok'}"

curl --fail --silent --show-error --retry 3 \
  "$API_BASE_URL/api/auth/session" | python -c \
  "import json,sys; payload=json.load(sys.stdin); assert payload == {'authenticated': False, 'role': 'guest'}"

curl --fail --silent --show-error --retry 3 \
  "$API_BASE_URL/api/public/posts/latest" >/dev/null

if [ -n "$FRONTEND_URL" ]; then
  curl --fail --silent --show-error --retry 3 "$FRONTEND_URL/" >/dev/null
  curl --fail --silent --show-error --retry 3 "$FRONTEND_URL/favicon.ico" >/dev/null
  curl --fail --silent --show-error --retry 3 "$FRONTEND_URL/icon-192.png" >/dev/null
  # grep without --quiet: --quiet exits on the first match and curl then reports
  # (23) write error. Reading the whole body keeps the pipeline quiet and honest.
  curl --fail --silent --show-error --retry 3 "$FRONTEND_URL/robots.txt" |
    grep --fixed-strings "Sitemap: $FRONTEND_URL/sitemap.xml" >/dev/null
  curl --fail --silent --show-error --retry 3 "$FRONTEND_URL/sitemap.xml" |
    grep --fixed-strings "<loc>$FRONTEND_URL/</loc>" >/dev/null
  curl --fail --silent --show-error --retry 3 "$FRONTEND_URL/sitemap.xml" |
    grep --fixed-strings "<loc>$FRONTEND_URL/en/</loc>" >/dev/null
  curl --fail --silent --show-error --retry 3 "$FRONTEND_URL/en/" |
    grep --fixed-strings '<html lang="en">' >/dev/null
  curl --fail --silent --show-error --retry 3 "$FRONTEND_URL/en/" |
    grep --fixed-strings "hreflang=\"ru\" href=\"$FRONTEND_URL/\"" >/dev/null
  curl --fail --silent --show-error --retry 3 "$FRONTEND_URL/" |
    grep --fixed-strings "hreflang=\"en\" href=\"$FRONTEND_URL/en/\"" >/dev/null
  curl --fail --silent --show-error --retry 3 "$FRONTEND_URL/runtime-config.js" |
    API_BASE_URL="$API_BASE_URL" YANDEX_LOGIN_ENABLED="$YANDEX_LOGIN_ENABLED" python -c '
import json, os, re, sys

payload = sys.stdin.read()
assert "demoLoginEnabled" not in payload, payload
match = re.search(r"Object\.freeze\((\{.*\})\)", payload, re.S)
assert match, payload
config = json.loads(match.group(1))
assert config.get("apiBaseUrl") == os.environ["API_BASE_URL"], config
enabled = os.environ.get("YANDEX_LOGIN_ENABLED", "false").strip().lower() == "true"
assert config.get("yandexLoginEnabled") is enabled, config
'
fi

echo "Smoke checks passed."
