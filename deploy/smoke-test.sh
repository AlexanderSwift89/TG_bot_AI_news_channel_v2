#!/usr/bin/env sh
set -eu

API_BASE_URL=${1:?usage: smoke-test.sh <api-base-url> [frontend-url]}
FRONTEND_URL=${2:-}
# Matches PRODUCTION_YANDEX_LOGIN_ENABLED in deploy.yml; default off, as in
# scripts/build_frontend.py when --yandex-login-enabled is omitted.
YANDEX_LOGIN_ENABLED=${YANDEX_LOGIN_ENABLED:-false}

# curl does not retry "connection refused" unless asked, so a closed port
# failed this probe in one attempt. The body is captured before Python sees
# it: piping a failed curl into json.load raised JSONDecodeError on an empty
# stdin and hid the connection error (2026-10-16, curl exit 7).
healthz=$(curl --fail --silent --show-error --max-time 20 --retry 5 --retry-connrefused --retry-delay 3 \
  "$API_BASE_URL/healthz") || {
  echo "FAIL: $API_BASE_URL/healthz did not answer" >&2
  exit 1
}
printf '%s\n' "$healthz" | python -c "import json,sys; assert json.load(sys.stdin) == {'status': 'ok'}"

# /healthz answers without touching SQLite by design, so on its own it cannot
# tell a working release from one whose database is unreachable. /readyz is the
# probe that does, and it is deliberately not wired to any restart policy.
#
# It is also the one call here that may legitimately block: it waits on the
# shared connection while a write holds it. A timeout therefore means "busy",
# not "broken" -- failing the release on it would turn a busy moment into a
# failed deploy.
#
# The body also carries the marks of the three background jobs (surface
# dispatch, price check, editorial tick). They are printed, never asserted: the
# deploy has just recreated the container, so they are fresh by construction.
if readyz=$(curl --fail --silent --show-error --max-time 20 --retry 2 --retry-connrefused --retry-delay 3 \
  "$API_BASE_URL/readyz") && printf '%s\n' "$readyz" | python -c "
import json, sys
payload = json.load(sys.stdin)
assert payload['status'] == 'ok', payload
for name, job in sorted(payload.get('jobs', {}).items()):
    print('readyz: %s: finished %s, error %s' % (name, job.get('last_finished_at') or 'never', job.get('last_error') or 'none'))
"
then
  echo "readyz: ok"
else
  echo "readyz: no answer within 20s -- the database is busy or unreachable." >&2
  echo "        Expected while a publication holds the connection; investigate if it repeats." >&2
fi

# An anonymous caller is a guest and learns nothing about any account. The
# answer also carries `password_reset`, the switch the console reads to offer
# «Забыли пароль?» (moderator-password-recovery-v1); its value is the server's
# PASSWORD_RESET_ENABLED, which this job does not know, so only its type is
# checked. The key set stays exact: a field that leaks into the anonymous
# answer fails the deploy, and the refused answer is printed.
curl --fail --silent --show-error --max-time 20 --retry 3 \
  "$API_BASE_URL/api/auth/session" | python -c \
  "import json,sys; payload=json.load(sys.stdin); assert set(payload) == {'authenticated', 'role', 'password_reset'} and payload['authenticated'] is False and payload['role'] == 'guest' and isinstance(payload['password_reset'], bool), payload"

# A null item is an empty archive. This VM started that way: there was no
# snapshot (2026-10-17), and deploy.yml sets SMOKE_EXPECT_CONTENT=false until
# PRODUCTION_SMOKE_EXPECT_CONTENT is true. With the flag true, the null fails
# the release -- a 200 that hides a query no longer returning the public post.
curl --fail --silent --show-error --max-time 20 --retry 3 \
  "$API_BASE_URL/api/public/posts/latest" | python -c \
  "import json,os,sys; payload=json.load(sys.stdin); item=payload.get('item'); print('posts/latest: empty archive' if item is None else 'posts/latest: item present'); assert os.environ.get('SMOKE_EXPECT_CONTENT','true') == 'false' or payload.get('item') is not None, 'posts/latest returned no item'"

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

# 2. The sign-in path, in the two halves production actually has. A single
#    bare POST cannot test it: this check used to send one and expect 401, which
#    production never returns, because the browser-origin rule refuses the
#    request before any password is looked at. The two halves need two requests.

# 2a. A POST carrying neither `Origin` nor `Sec-Fetch-Site` is what a cross-site
#     form post looks like, and it would still arrive with the session cookie
#     attached. Production refuses it, and this is the only place that proves
#     the rule is live on the deployed instance rather than merely in the tests.
bare_post_status=$(curl --silent --show-error --max-time 20 --output /dev/null \
  --write-out '%{http_code}' -X POST "$API_BASE_URL/api/auth/login" \
  -H 'Content-Type: application/json' \
  --data '{"login":"smoke-test-no-such-user","password":"smoke-test-wrong-password"}')
if [ "$bare_post_status" != "403" ]; then
  echo "FAIL: a login POST with no Origin answered $bare_post_status, expected 403" >&2
  if [ "$bare_post_status" = "401" ]; then
    echo "      The origin rule did not run. APP_ENV in /opt/signal-desk/.env must be production;" >&2
    echo "      any other value checks the password and answers 401. CORS_ALLOW_ORIGINS must" >&2
    echo "      list ${FRONTEND_URL:-the console origin}, or sign-in from the site answers 403." >&2
  fi
  exit 1
fi

# 2b. The console is served from the static host, so its sign-in is a
#     cross-origin POST that passes only because `CORS_ALLOW_ORIGINS` lists that
#     origin. Sending the same header reproduces the real sign-in, and a 401
#     proves the whole auth path is wired -- database, password hashing,
#     throttle. It also catches a `CORS_ALLOW_ORIGINS` that no longer contains
#     the console origin, which would lock the editorial team out of login while
#     every other check here still passed.
if [ -n "$FRONTEND_URL" ]; then
  login_origin_header="Origin: $FRONTEND_URL"
else
  # Nothing to speak for the console; `Sec-Fetch-Site` is the other header a
  # real browser fetch always carries, and it reaches the same credential check.
  login_origin_header="Sec-Fetch-Site: same-origin"
fi
login_status=$(curl --silent --show-error --max-time 20 --output /dev/null \
  --write-out '%{http_code}' -X POST "$API_BASE_URL/api/auth/login" \
  -H 'Content-Type: application/json' -H "$login_origin_header" \
  --data '{"login":"smoke-test-no-such-user","password":"smoke-test-wrong-password"}')
case "$login_status" in
  401|429) : ;;  # 429 means the throttle answered first, which is also healthy
  403)
    echo "FAIL: rejected login answered 403 for origin ${FRONTEND_URL:-<none>}." >&2
    echo "      CORS_ALLOW_ORIGINS on the server must list the console origin." >&2
    exit 1
    ;;
  *)
    echo "FAIL: rejected login answered $login_status, expected 401 (or 429 when throttled)" >&2
    exit 1
    ;;
esac

# 2c. The landing page and its intake (presale-landing-leads-v1). The service
#     reports whether the page is switched on and whether the intake is open;
#     open means LEADS_ENABLED on the server *and* the page on in the console.
#     The intake has to answer what the service reports: closed, the address
#     does not exist (404); open, a POST with no Origin is refused like the
#     sign-in (403). The pages read the same answer on every load, so it is
#     the only switch of the form; a closed intake is reported, not failed --
#     the page switch is the administrator's.
landing_state=$(curl --fail --silent --show-error --max-time 20 --retry 3 \
  "$API_BASE_URL/api/public/landing" | python -c "
import json, sys
state = json.load(sys.stdin)
assert isinstance(state.get('enabled'), bool) and isinstance(state.get('leads_enabled'), bool), state
print('%s %s' % (str(state['enabled']).lower(), str(state['leads_enabled']).lower()))
")
landing_enabled=${landing_state% *}
intake_open=${landing_state#* }
echo "landing: page on: $landing_enabled, intake open: $intake_open"
# The fields of the form (first name and e-mail required): a body the
# validator accepts, so the answer is the gate's or the honeypot's, never 422.
lead_body='{"first_name":"Smoke","last_name":"Test","email":"smoke-test@example.invalid","interest":"other","language":"ru","source_page":"/business/","consent":true,"consent_version":"2026-10-01","website":"smoke"}'
lead_bare_status=$(curl --silent --show-error --max-time 20 --output /dev/null \
  --write-out '%{http_code}' -X POST "$API_BASE_URL/api/public/leads" \
  -H 'Content-Type: application/json' --data "$lead_body")
if [ "$intake_open" = "true" ]; then lead_expected=403; else lead_expected=404; fi
if [ "$lead_bare_status" != "$lead_expected" ]; then
  echo "FAIL: /api/public/leads answered $lead_bare_status, but the service reports the intake open: $intake_open (expected $lead_expected)" >&2
  exit 1
fi
# With the console origin and the honeypot filled the intake answers 202 and
# stores nothing: a live probe of CORS and validation that leaves no row.
if [ "$lead_bare_status" = "403" ] && [ -n "$FRONTEND_URL" ]; then
  lead_probe_status=$(curl --silent --show-error --max-time 20 --output /dev/null \
    --write-out '%{http_code}' -X POST "$API_BASE_URL/api/public/leads" \
    -H 'Content-Type: application/json' -H "Origin: $FRONTEND_URL" --data "$lead_body")
  if [ "$lead_probe_status" != "202" ]; then
    echo "FAIL: a honeypot probe of /api/public/leads answered $lead_probe_status, expected 202" >&2
    exit 1
  fi
fi

# 3. The API domain must stay out of search indexes; the public site is served
#    from elsewhere and is the only thing meant to be indexed.
curl --fail --silent --show-error --max-time 20 --retry 3 --head "$API_BASE_URL/healthz" |
  grep --ignore-case --fixed-strings "x-robots-tag: noindex" >/dev/null

# 3a. Dzen crawls the feed anonymously and follows each item to an article
#     URL; served with `noindex` the import fails silently, so the exemption
#     is asserted rather than assumed. Status does not matter -- Caddy sets
#     the header either way, and the feed 404s until a Dzen surface is
#     configured. `--fail` is omitted for the same reason.
curl --silent --show-error --max-time 20 --retry 3 --head "$API_BASE_URL/feeds/dzen.xml" |
  grep --ignore-case --fixed-strings "x-robots-tag: all" >/dev/null
# A publication page decides its own X-Robots-Tag (`all` only while Dzen
# carries the material) and Caddy adds none there
# (news-robots-single-source-v1). The probe slug is a 404, and on it the
# application sends no X-Robots-Tag at all, so any header seen there came from
# the proxy: the old `@crawlable` still live (`all`), or `/news/*` dropped from
# the `@private` exclusion (`noindex, nofollow`, and Dzen silently drops the
# items). One header is the defect. A request that fails fails the check.
for page in news digest; do
  page_headers=$(curl --silent --show-error --max-time 20 --retry 3 --head "$API_BASE_URL/$page/probe") || {
    echo "FAIL: HEAD /$page/probe did not complete" >&2
    exit 1
  }
  robots_headers=$(printf '%s\n' "$page_headers" | grep --ignore-case --count "^x-robots-tag:" || true)
  if [ "$robots_headers" -gt 0 ]; then
    echo "FAIL: /$page/probe carries $robots_headers X-Robots-Tag header(s); the application sends none on a 404, so the proxy added it -- the page alone decides" >&2
    exit 1
  fi
done
curl --fail --silent --show-error --max-time 20 --retry 3 "$API_BASE_URL/robots.txt" |
  grep --fixed-strings "Allow: /feeds/" >/dev/null
curl --fail --silent --show-error --max-time 20 --retry 3 "$API_BASE_URL/robots.txt" |
  grep --fixed-strings "Allow: /digest/" >/dev/null
# When a Dzen surface is configured the feed answers 200 and must be XML that
# parses; Dzen drops a malformed feed without saying so. 404 (no surface) is fine.
feed_status=$(curl --silent --show-error --max-time 20 --output /tmp/smoke-feed.xml \
  --write-out '%{http_code}' "$API_BASE_URL/feeds/dzen.xml")
if [ "$feed_status" = "200" ]; then
  python -c "import xml.etree.ElementTree as ET; ET.parse('/tmp/smoke-feed.xml')"
fi

# 3b. Messengers fetch covers from `/api/images/{id}`. `Disallow: /` without
#     an Allow, or HEAD 405, is what Bot API reports as
#     `failed to get HTTP URL content` while getMe still succeeds. Covers stay
#     `noindex`: fetch is allowed, indexing the API host is not. 404 is fine
#     (no image with id 1); 405 is not.
curl --fail --silent --show-error --max-time 20 --retry 3 "$API_BASE_URL/robots.txt" |
  grep --fixed-strings "Allow: /api/images/" >/dev/null
curl --silent --show-error --max-time 20 --retry 3 --head "$API_BASE_URL/api/images/1" |
  grep --ignore-case --fixed-strings "x-robots-tag: noindex" >/dev/null
cover_head_status=$(curl --silent --show-error --max-time 20 --output /dev/null \
  --write-out '%{http_code}' --head "$API_BASE_URL/api/images/1")
case "$cover_head_status" in
  200)
    # Content-addressed covers are cached forever by messengers and browsers;
    # losing `immutable` means every message fetch hits the API again.
    curl --silent --show-error --max-time 20 --head "$API_BASE_URL/api/images/1" |
      grep --ignore-case --fixed-strings "immutable" >/dev/null
    ;;
  404) : ;;
  405)
    echo "FAIL: HEAD /api/images/1 answered 405; Telegram sendPhoto treats that as a failed cover fetch" >&2
    exit 1
    ;;
  *)
    echo "FAIL: HEAD /api/images/1 answered $cover_head_status, expected 200 or 404" >&2
    exit 1
    ;;
esac

# 3c. A channel showcase read by its token (channel-showcase-v1). The probe
#     token has the shape of a real one and names nothing, so the answer is
#     the one 404 of everything that is not a showcase -- never a 5xx -- and
#     the API host's noindex covers it like every other /api/ answer.
showcase_status=$(curl --silent --show-error --max-time 20 --output /dev/null \
  --write-out '%{http_code}' "$API_BASE_URL/api/public/showcases/smokeprobe000000000000")
if [ "$showcase_status" != "404" ]; then
  echo "FAIL: /api/public/showcases/<probe> answered $showcase_status, expected the 404 of a showcase that is not there" >&2
  exit 1
fi
curl --silent --show-error --max-time 20 --retry 3 --output /dev/null --dump-header - \
  "$API_BASE_URL/api/public/showcases/smokeprobe000000000000" |
  grep --ignore-case --fixed-strings "x-robots-tag: noindex" >/dev/null

if [ -n "$FRONTEND_URL" ]; then
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/" >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/favicon.ico" >/dev/null
  # The stylesheet left the document; a 404 here is a page without a face.
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/styles.css" | grep --fixed-strings ":root" >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/i18n.js" | grep --fixed-strings "const I18N" >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/app.js" | grep --fixed-strings "bootstrap();" >/dev/null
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
  # The pre-sale pages (presale-landing-leads-v1): both editions of the
  # landing, the policy, their assets, the preview, the crawler note.
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/business/" |
    grep --fixed-strings '<html lang="ru">' >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/business/" |
    grep --fixed-strings 'id="leadForm"' >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/business/" |
    grep --fixed-strings "hreflang=\"en\" href=\"$FRONTEND_URL/en/business/\"" >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/en/business/" |
    grep --fixed-strings '<html lang="en">' >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/privacy/" |
    grep --fixed-strings 'data-policy-version=' >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/privacy/" |
    grep --fixed-strings "hreflang=\"en\" href=\"$FRONTEND_URL/en/privacy/\"" >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/en/privacy/" |
    grep --fixed-strings '<html lang="en">' >/dev/null
  # The page the crawler's User-Agent names (Discovery v2, step DS-2.3b): a
  # site owner who looks it up must find it, in both languages.
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/bot/" |
    grep --fixed-strings 'User-agent: AINewsDeskBot' >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/en/bot/" |
    grep --fixed-strings '<html lang="en">' >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/landing.js" |
    grep --fixed-strings "leadForm" >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/landing.css" |
    grep --fixed-strings "cookie-notice" >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/og-business.png" >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/llms.txt" |
    grep --fixed-strings "$FRONTEND_URL/business/" >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/sitemap.xml" |
    grep --fixed-strings "<loc>$FRONTEND_URL/business/</loc>" >/dev/null
  # A moderator's link names the site's /news/ or /digest/ when
  # PUBLIC_SITE_BASE_URL is the site, and the pages live on the API origin:
  # news/.htaccess and digest/.htaccess send the reader on with a 302
  # (channel-showcase-v1, D10). A host that ignores .htaccess leaves such links
  # answering the host's 404 -- reported, not failed: the release
  # itself is fine, and whether to chase the host is the operator's call.
  for directory in news digest; do
    redirect=$(curl --silent --show-error --max-time 20 --retry 3 --output /dev/null \
      --write-out '%{http_code} %{redirect_url}' "$FRONTEND_URL/$directory/smoke-probe") || redirect="no answer"
    if [ "$redirect" = "302 $API_BASE_URL/$directory/smoke-probe" ]; then
      echo "site /$directory/: sends old links on to the API origin"
    else
      echo "WARN: $FRONTEND_URL/$directory/smoke-probe answered '$redirect', expected" >&2
      echo "      '302 $API_BASE_URL/$directory/smoke-probe' -- the host does not run $directory/.htaccess," >&2
      echo "      and links to the site's /$directory/ stay dead (03-reg-ru.ru.md, section 6)" >&2
    fi
  done
  # The channel showcase page (channel-showcase-v1). /c/ is the page in the
  # fragment form of its address -- the form that needs nothing of the host --
  # so it must answer, noindex in its own markup, with its script beside it.
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/c/" |
    grep --fixed-strings 'content="noindex, nofollow"' >/dev/null
  curl --fail --silent --show-error --max-time 20 --retry 3 "$FRONTEND_URL/channel-showcase.js" |
    grep --fixed-strings "parseShowcaseAddress" >/dev/null
  # The path form of a showcase address (/c/<slug>/<token>) needs the host to
  # run c/.htaccess. Reported, not failed: CHANNEL_SHOWCASE_ADDRESSING stays
  # `fragment` until it does (deployment guide, section 13, check P-2).
  path_probe=$(curl --silent --show-error --max-time 20 --retry 3 \
    "$FRONTEND_URL/c/smoke-probe/smokeprobe000000000000") || path_probe=""
  if printf '%s' "$path_probe" | grep --fixed-strings 'id="showcaseFeed"' >/dev/null; then
    echo "site /c/: the path form of a showcase address opens the page"
  else
    echo "WARN: $FRONTEND_URL/c/smoke-probe/smokeprobe000000000000 is not the showcase page --" >&2
    echo "      the host does not run c/.htaccess; keep CHANNEL_SHOWCASE_ADDRESSING=fragment (03-reg-ru.ru.md, section 6)" >&2
  fi
  # The headers of c/.htaccess, reported the same way: the page's own meta
  # tags say noindex and no-referrer without them.
  if curl --silent --show-error --max-time 20 --retry 3 --output /dev/null --dump-header - "$FRONTEND_URL/c/" |
    grep --ignore-case --fixed-strings "x-robots-tag: noindex" >/dev/null; then
    echo "site /c/: the host adds X-Robots-Tag"
  else
    echo "WARN: $FRONTEND_URL/c/ carries no X-Robots-Tag -- the host does not apply the headers of c/.htaccess;" >&2
    echo "      the page's meta tags still say noindex and no-referrer (03-reg-ru.ru.md, section 7)" >&2
  fi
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
