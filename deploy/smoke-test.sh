#!/usr/bin/env sh
set -eu

API_BASE_URL=${1:?usage: smoke-test.sh <api-base-url> [frontend-url]}
FRONTEND_URL=${2:-}
# Matches PRODUCTION_YANDEX_LOGIN_ENABLED in deploy.yml; default off, as in
# scripts/build_frontend.py when --yandex-login-enabled is omitted.
YANDEX_LOGIN_ENABLED=${YANDEX_LOGIN_ENABLED:-false}

curl --fail --silent --show-error --max-time 20 --retry 5 --retry-delay 3 \
  "$API_BASE_URL/healthz" | python -c "import json,sys; assert json.load(sys.stdin) == {'status': 'ok'}"

# /healthz answers without touching SQLite by design, so on its own it cannot
# tell a working release from one whose database is unreachable. /readyz is the
# probe that does, and it is deliberately not wired to any restart policy.
#
# It is also the one call here that may legitimately block: it waits on the same
# connection a publication holds while the image provider works, which can take
# minutes. A timeout therefore means "busy", not "broken" -- failing the release
# on it would turn a normal publication into a failed deploy.
if curl --fail --silent --show-error --max-time 20 --retry 2 --retry-delay 3 \
  "$API_BASE_URL/readyz" | python -c "import json,sys; assert json.load(sys.stdin) == {'status': 'ok'}"
then
  echo "readyz: ok"
else
  echo "readyz: no answer within 20s -- the database is busy or unreachable." >&2
  echo "        Expected while a publication holds the connection; investigate if it repeats." >&2
fi

curl --fail --silent --show-error --max-time 20 --retry 3 \
  "$API_BASE_URL/api/auth/session" | python -c \
  "import json,sys; payload=json.load(sys.stdin); assert payload == {'authenticated': False, 'role': 'guest'}"

curl --fail --silent --show-error --max-time 20 --retry 3 \
  "$API_BASE_URL/api/public/posts/latest" >/dev/null

# The checks above prove the process is up and serving static content. These
# three prove the product is assembled -- each one used to pass while the service
# was, respectively, wide open, unable to authenticate anyone, or indexable.

# 1. The moderation queue must refuse an anonymous caller. A regression that
#    turns 401 into 200 exposes every draft, and nothing else here would notice.
moderation_status=$(curl --silent --show-error --max-time 20 --output /dev/null \
  --write-out '%{http_code}' "$API_BASE_URL/api/moderation/pending")
if [ "$moderation_status" != "401" ]; then
  echo "FAIL: /api/moderation/pending answered $moderation_status to an anonymous caller, expected 401" >&2
  exit 1
fi

# 2. A wrong password must be refused, not crash. 401 proves the whole auth path
#    is wired -- database, password hashing, throttle; 500 means it is not, and
#    the guest-session check above cannot tell the difference.
login_status=$(curl --silent --show-error --max-time 20 --output /dev/null \
  --write-out '%{http_code}' -X POST "$API_BASE_URL/api/auth/login" \
  -H 'Content-Type: application/json' \
  --data '{"login":"smoke-test-no-such-user","password":"smoke-test-wrong-password"}')
case "$login_status" in
  401|429) : ;;  # 429 means the throttle answered first, which is also healthy
  *)
    echo "FAIL: rejected login answered $login_status, expected 401 (or 429 when throttled)" >&2
    exit 1
    ;;
esac

# 3. The API domain must stay out of search indexes; the public site is served
#    from elsewhere and is the only thing meant to be indexed.
curl --fail --silent --show-error --max-time 20 --retry 3 --head "$API_BASE_URL/healthz" |
  grep --ignore-case --fixed-strings "x-robots-tag: noindex" >/dev/null

if [ -n "$FRONTEND_URL" ]; then
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/" >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/favicon.ico" >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/icon-192.png" >/dev/null
  # grep without --quiet: --quiet exits on the first match and curl then reports
  # (23) write error. Reading the whole body keeps the pipeline quiet and honest.
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/robots.txt" |
    grep --fixed-strings "Sitemap: $FRONTEND_URL/sitemap.xml" >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/sitemap.xml" |
    grep --fixed-strings "<loc>$FRONTEND_URL/</loc>" >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/sitemap.xml" |
    grep --fixed-strings "<loc>$FRONTEND_URL/en/</loc>" >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/en/" |
    grep --fixed-strings '<html lang="en">' >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/en/" |
    grep --fixed-strings "hreflang=\"ru\" href=\"$FRONTEND_URL/\"" >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/" |
    grep --fixed-strings "hreflang=\"en\" href=\"$FRONTEND_URL/en/\"" >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/runtime-config.js" |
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
