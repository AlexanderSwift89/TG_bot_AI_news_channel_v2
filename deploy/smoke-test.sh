#!/usr/bin/env sh
set -eu

API_BASE_URL=${1:?usage: smoke-test.sh <api-base-url> [frontend-url]}
FRONTEND_URL=${2:-}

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
  curl --fail --silent --show-error --retry 3 "$FRONTEND_URL/robots.txt" |
    grep --fixed-strings --quiet "Sitemap: $FRONTEND_URL/sitemap.xml"
  curl --fail --silent --show-error --retry 3 "$FRONTEND_URL/sitemap.xml" |
    grep --fixed-strings --quiet "<loc>$FRONTEND_URL/</loc>"
  curl --fail --silent --show-error --retry 3 "$FRONTEND_URL/sitemap.xml" |
    grep --fixed-strings --quiet "<loc>$FRONTEND_URL/en/</loc>"
  curl --fail --silent --show-error --retry 3 "$FRONTEND_URL/en/" |
    grep --fixed-strings --quiet '<html lang="en">'
  curl --fail --silent --show-error --retry 3 "$FRONTEND_URL/en/" |
    grep --fixed-strings --quiet "hreflang=\"ru\" href=\"$FRONTEND_URL/\""
  curl --fail --silent --show-error --retry 3 "$FRONTEND_URL/" |
    grep --fixed-strings --quiet "hreflang=\"en\" href=\"$FRONTEND_URL/en/\""
  curl --fail --silent --show-error --retry 3 "$FRONTEND_URL/runtime-config.js" |
    API_BASE_URL="$API_BASE_URL" python -c \
      "import os,sys; payload=sys.stdin.read(); assert os.environ['API_BASE_URL'] in payload; assert 'demoLoginEnabled\": false' in payload"
fi

echo "Smoke checks passed."
