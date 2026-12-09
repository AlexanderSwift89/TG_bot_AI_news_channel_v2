from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.moderation_api import build_app
from scripts.build_frontend import build_frontend
from tests import _frontend as fe
from tests.test_production_config import production_settings

ROOT = Path(__file__).resolve().parents[1]


def _week_archive_helper() -> str:
    html = fe.document()
    start = html.index("function weekArchiveEntries(data)")
    end = html.index("\n    async function loadPublicWeek")
    return html[start:end]


def test_public_week_feed_orders_digest_above_daily_posts() -> None:
    html = fe.document()
    helper = _week_archive_helper()
    assert "data.digest.week_key" in helper
    assert "item.post_date" in helper
    assert "localeCompare" in helper
    assert html.index("weekArchiveEntries(data)") < html.index(
        "createArchiveItem(item, isDigest)"
    )


def test_frontend_builder_creates_production_safe_artifact(tmp_path: Path) -> None:
    output = tmp_path / "frontend"

    build_frontend("https://api.signal-desk.example/", output)

    html = (output / "index.html").read_text(encoding="utf-8")
    assert "AI News Desk" in html
    assert 'id="authDialog"' in html
    assert "Вход для редакции" in html
    assert '<link rel="canonical" href="https://ainewsdesk.ru/"' in html
    assert '<meta name="robots" content="index, follow, max-image-preview:large"' in html
    assert 'href="/icon-192.png"' in html
    assert 'type="image/png"' in html
    assert 'sizes="192x192"' in html
    runtime_config = (output / "runtime-config.js").read_text(encoding="utf-8")
    assert '"apiBaseUrl": "https://api.signal-desk.example"' in runtime_config
    assert '"yandexLoginEnabled": false' in runtime_config
    assert "demoLoginEnabled" not in runtime_config
    for filename in (
        "favicon.ico",
        "apple-touch-icon.png",
        "icon-192.png",
        "icon-512.png",
        "site.webmanifest",
        "robots.txt",
        "sitemap.xml",
    ):
        assert (output / filename).is_file()
    assert "Sitemap: https://ainewsdesk.ru/sitemap.xml" in (
        output / "robots.txt"
    ).read_text(encoding="utf-8")
    sitemap = (output / "sitemap.xml").read_text(encoding="utf-8")
    assert "<loc>https://ainewsdesk.ru/</loc>" in sitemap
    assert "<loc>https://ainewsdesk.ru/en/</loc>" in sitemap
    assert (output / "en" / "index.html").is_file()
    assert (output / "en" / "site.webmanifest").is_file()
    manifest = json.loads((output / "site.webmanifest").read_text(encoding="utf-8"))
    assert manifest["name"] == "AI News Desk"
    assert manifest["lang"] == "ru"


def test_frontend_builder_rewrites_canonical_site_url(tmp_path: Path) -> None:
    output = tmp_path / "frontend"

    build_frontend(
        "https://api.example.test",
        output,
        site_url="https://news.example.test/",
    )

    html = (output / "index.html").read_text(encoding="utf-8")
    robots = (output / "robots.txt").read_text(encoding="utf-8")
    sitemap = (output / "sitemap.xml").read_text(encoding="utf-8")
    assert '<link rel="canonical" href="https://news.example.test/"' in html
    assert "Sitemap: https://news.example.test/sitemap.xml" in robots
    assert "<loc>https://news.example.test/</loc>" in sitemap
    english = (output / "en" / "index.html").read_text(encoding="utf-8")
    assert '<link rel="canonical" href="https://news.example.test/en/"' in english
    assert "https://ainewsdesk.ru" not in html + robots + sitemap + english


def test_frontend_builder_embeds_yandex_login_flag(tmp_path: Path) -> None:
    output = tmp_path / "frontend"

    build_frontend(
        "https://api.example.test",
        output,
        yandex_login_enabled=True,
    )

    runtime_config = (output / "runtime-config.js").read_text(encoding="utf-8")
    assert '"apiBaseUrl": "https://api.example.test"' in runtime_config
    assert '"yandexLoginEnabled": true' in runtime_config
    assert "demoLoginEnabled" not in runtime_config


def test_local_runtime_config_template_has_no_demo_login() -> None:
    runtime_config = (ROOT / "app" / "static" / "runtime-config.js").read_text(
        encoding="utf-8"
    )

    assert "demoLoginEnabled" not in runtime_config
    assert "yandexLoginEnabled" in runtime_config


@pytest.mark.parametrize(
    "api_base_url",
    [
        "",
        "api.signal-desk.example",
        "http://api.signal-desk.example",
        "https://api.signal-desk.example/path",
    ],
)
def test_frontend_builder_rejects_non_https_api_urls(tmp_path: Path, api_base_url: str) -> None:
    with pytest.raises(ValueError, match="api_base_url"):
        build_frontend(api_base_url, tmp_path / "frontend")


@pytest.mark.parametrize(
    "site_url",
    ["", "ainewsdesk.ru", "http://ainewsdesk.ru", "https://ainewsdesk.ru/path"],
)
def test_frontend_builder_rejects_invalid_site_urls(tmp_path: Path, site_url: str) -> None:
    with pytest.raises(ValueError, match="site_url"):
        build_frontend(
            "https://api.ainewsdesk.ru",
            tmp_path / "frontend",
            site_url=site_url,
        )


def test_production_compose_uses_immutable_external_image_and_persistent_data() -> None:
    compose = (ROOT / "compose.production.yml").read_text(encoding="utf-8")

    assert "IMAGE_REF must contain an immutable image tag" in compose
    assert "build:" not in compose
    assert "./data:/app/data" in compose
    assert "replicas:" not in compose


def test_api_proxy_blocks_search_indexing() -> None:
    """The API domain stays out of search results -- everywhere but three paths.

    The blanket `Disallow` used to be the whole rule. It now carries an
    exception, because Dzen fetches the RSS feed as an anonymous crawler and
    follows each item to an article URL: served under `noindex` the import
    fails silently, with the feed fetched and every item dropped.
    Covers are *fetched* by messengers, not indexed: they stay under `@private`.
    """

    caddyfile = (ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8")

    assert '@robots path /robots.txt' in caddyfile
    assert "Disallow: /" in caddyfile
    assert 'X-Robots-Tag "noindex, nofollow"' in caddyfile
    # ...and the default must still be the closed one: the `noindex` header is
    # bound to everything that is *not* the feed or a publication page, so a
    # new route is private unless someone deliberately opens it. Covers must not
    # join either matcher: that would put the API host in image search.
    assert '@private not path /feeds/* /news/* /digest/*\n' in caddyfile
    assert "/api/images/*" not in _matcher_line(caddyfile, "@private")
    assert "/api/images/*" not in _matcher_line(caddyfile, "@crawlable")
    assert 'header @private X-Robots-Tag "noindex, nofollow"' in caddyfile


def _matcher_line(caddyfile: str, name: str) -> str:
    """The single line that defines the named Caddy matcher."""

    lines = [line.strip() for line in caddyfile.splitlines() if line.strip().startswith(f"{name} ")]
    assert len(lines) == 1, lines
    return lines[0]


def test_the_dzen_feed_and_publication_pages_are_crawlable() -> None:
    """The exception is asserted as well as the rule, on both halves.

    A header exemption without the matching `robots.txt` line, or the reverse,
    reads as working and is not.

    The feed gets `all` from the proxy. A publication page (`/news/*`,
    `/digest/*`) gets nothing from it: the page decides for itself -- `all`
    while Dzen carries the material, `noindex` otherwise -- and the proxy
    passing the application's header next to its own sent two contradicting
    headers (`news-robots-single-source-v1`).
    """

    caddyfile = (ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8")
    smoke_test = (ROOT / "deploy" / "smoke-test.sh").read_text(encoding="utf-8")

    assert _matcher_line(caddyfile, "@crawlable") == "@crawlable path /feeds/*"
    assert 'header @crawlable X-Robots-Tag "all"' in caddyfile
    assert 'Allow: /feeds/' in caddyfile
    assert 'Allow: /news/\nAllow: /digest/\n' in caddyfile
    # And the deployment checks it against the running service, because the
    # Caddyfile is not exercised by any test that runs before it is deployed.
    assert '"$API_BASE_URL/feeds/dzen.xml"' in smoke_test
    assert "x-robots-tag: all" in smoke_test
    # The probe slug is a 404, and the application sends no X-Robots-Tag on
    # it (`test_the_probe_slugs_carry_no_robots_header_from_the_app`), so any
    # header there came from the proxy: one is already the defect -- the old
    # Caddyfile's `all`, or a `noindex` that makes Dzen drop the items.
    assert '"$API_BASE_URL/$page/probe"' in smoke_test
    assert "for page in news digest; do" in smoke_test
    assert 'grep --ignore-case --count "^x-robots-tag:"' in smoke_test
    assert '[ "$robots_headers" -gt 0 ]' in smoke_test
    assert "-gt 1" not in smoke_test, "a single proxy header must fail the check"
    # A request that fails is a failed check, not "no header".
    assert 'page_headers=$(curl --silent --show-error --max-time 20 --retry 3 --head "$API_BASE_URL/$page/probe")' in smoke_test
    assert '"$API_BASE_URL/$page/probe" |' not in smoke_test
    assert '"$API_BASE_URL/news/probe" |\n  grep --ignore-case --fixed-strings "x-robots-tag: all"' not in smoke_test


def test_the_probe_slugs_carry_no_robots_header_from_the_app(settings, service) -> None:
    """What the smoke test's `/news/probe` and `/digest/probe` rely on.

    The page sets X-Robots-Tag only on a page it renders; on the probe slug
    (no such publication) it sends none, for HEAD and GET alike. That is what
    lets the smoke test read any header there as the proxy's.
    """

    client = TestClient(build_app(settings=settings, service=service))
    for page in ("news", "digest"):
        for method in ("HEAD", "GET"):
            response = client.request(method, f"/{page}/probe")
            assert response.status_code >= 400, (page, method)
            assert "x-robots-tag" not in response.headers, (page, method)


def _smoke_session_check() -> str:
    """The Python the smoke test runs on the anonymous `GET /api/auth/session`."""

    smoke_test = (ROOT / "deploy" / "smoke-test.sh").read_text(encoding="utf-8")
    match = re.search(
        r'"\$API_BASE_URL/api/auth/session" \| python -c \\\n\s*"(.*?)"\n', smoke_test, re.S
    )
    assert match, "the smoke test no longer checks the anonymous session"
    return match.group(1)


def _run_smoke_check(check: str, payload: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", check],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("password_reset_enabled", [False, True])
def test_the_smoke_session_check_accepts_what_the_app_answers(settings, service, password_reset_enabled) -> None:
    """The deploy of R1 failed here: the check compared the anonymous session
    with an exact dictionary, and `password_reset` (moderator-password-recovery-v1)
    joined the answer. The production service was healthy; its verification was
    not. The check is run on the real answer, with the flag off and on, so the
    next field added to the session fails this test, not a production deploy.
    """

    settings.password_reset_enabled = password_reset_enabled
    anonymous = TestClient(build_app(settings=settings, service=service)).get("/api/auth/session")
    assert anonymous.status_code == 200

    result = _run_smoke_check(_smoke_session_check(), anonymous.json())

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "payload",
    [
        {"authenticated": True, "role": "guest", "password_reset": False},
        {"authenticated": False, "role": "admin", "password_reset": False},
        {"authenticated": False, "role": "guest", "password_reset": "false"},
        {"authenticated": False, "role": "guest", "password_reset": False, "account": {"login": "x"}},
    ],
)
def test_the_smoke_session_check_still_refuses_what_an_anonymous_answer_must_not_carry(payload) -> None:
    """Loosening the equality must not turn the check into a formality: a
    signed-in answer, a role, a non-boolean flag or any extra field (an account
    leaking to an anonymous caller) still fails the deploy, and says why."""

    result = _run_smoke_check(_smoke_session_check(), payload)

    assert result.returncode != 0
    assert "AssertionError" in result.stderr
    assert repr(payload) in result.stderr, "the failure must print the answer it refused"


def test_the_lead_intake_has_a_body_limit_at_the_proxy() -> None:
    """`POST /api/public/leads` is anonymous and writes rows; the app bounds
    every field, and the proxy bounds the whole body before the app sees it."""

    caddyfile = (ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8")

    assert "@leads path /api/public/leads" in caddyfile
    assert "request_body @leads {" in caddyfile
    assert "max_size 16KB" in caddyfile
    # The limit is for the intake alone: covers and feeds keep their defaults.
    assert "request_body {" not in caddyfile


def test_cover_urls_are_fetchable_without_indexing_the_api_host() -> None:
    """Telegram/MAX must be able to download a cover; Google must not index it.

    `sendPhoto` by URL fails with `failed to get HTTP URL content` when
    `robots.txt` is a single line of literal `\\n` (parsers ignore Disallow and
    also ignore Allow) or when HEAD is 405. Fixing the newlines without an
    Allow would start enforcing `Disallow: /` against Telegram. Indexing the
    API host is a different requirement and stays `noindex` on this path.
    """

    caddyfile = (ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8")
    smoke_test = (ROOT / "deploy" / "smoke-test.sh").read_text(encoding="utf-8")

    assert "Allow: /api/images/\nDisallow: /" in caddyfile
    assert '@crawlable path /feeds/* /news/* /api/images/*' not in caddyfile
    assert "Allow: /api/images/" in smoke_test
    assert '"$API_BASE_URL/api/images/1"' in smoke_test
    assert "HEAD /api/images/1 answered 405" in smoke_test
    assert "x-robots-tag: noindex" in smoke_test


def test_deploy_parameterizes_and_verifies_frontend_site_url() -> None:
    workflow = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(
        encoding="utf-8"
    )
    smoke_test = (ROOT / "deploy" / "smoke-test.sh").read_text(encoding="utf-8")

    assert '--site-url "$FRONTEND_URL"' in workflow
    assert "put dist/frontend/robots.txt robots.txt" in workflow
    assert "put dist/frontend/sitemap.xml sitemap.xml" in workflow
    assert "put dist/frontend/icon-192.png icon-192.png" in workflow
    assert "-mkdir en" in workflow
    assert "put dist/frontend/en/index.html en/index.html" in workflow
    assert "put dist/frontend/en/site.webmanifest en/site.webmanifest" in workflow
    assert "Sitemap: $FRONTEND_URL/sitemap.xml" in smoke_test
    assert "<loc>$FRONTEND_URL/</loc>" in smoke_test
    assert "$FRONTEND_URL/icon-192.png" in smoke_test
    assert "$FRONTEND_URL/favicon.ico" in smoke_test
    assert "<loc>$FRONTEND_URL/en/</loc>" in smoke_test
    assert "$FRONTEND_URL/en/" in smoke_test
    # The pre-sale pages (`presale-landing-leads-v1`): uploaded before the
    # documents, probed by the smoke test, listed in the sitemap.
    for line in (
        "put dist/frontend/landing.css landing.css",
        "put dist/frontend/landing.js landing.js",
        "put dist/frontend/og-business.png og-business.png",
        "put dist/frontend/llms.txt llms.txt",
        "-mkdir en/business",
        "-mkdir en/privacy",
        "-mkdir business",
        "-mkdir privacy",
        "put dist/frontend/en/business/index.html en/business/index.html",
        "put dist/frontend/en/privacy/index.html en/privacy/index.html",
        "put dist/frontend/privacy/index.html privacy/index.html",
        "put dist/frontend/business/index.html business/index.html",
        # The page the crawler's User-Agent names (Discovery v2, step DS-2.3b).
        "-mkdir en/bot",
        "-mkdir bot",
        "put dist/frontend/en/bot/index.html en/bot/index.html",
        "put dist/frontend/bot/index.html bot/index.html",
    ):
        assert line in workflow, line
    # The form follows the service alone (`GET /api/public/landing`): no flag
    # of the build, no variable of the environment (2026-09-25).
    for gone in ("PRODUCTION_LEADS_ENABLED", "--leads-enabled", "LEADS_ENABLED"):
        assert gone not in workflow, gone
    for probe in (
        '"$FRONTEND_URL/business/"',
        '"$FRONTEND_URL/en/business/"',
        '"$FRONTEND_URL/privacy/"',
        '"$FRONTEND_URL/en/privacy/"',
        '"$FRONTEND_URL/bot/"',
        '"$FRONTEND_URL/en/bot/"',
        '"$FRONTEND_URL/landing.js"',
        '"$FRONTEND_URL/og-business.png"',
        '"$FRONTEND_URL/llms.txt"',
        "<loc>$FRONTEND_URL/business/</loc>",
        '"$API_BASE_URL/api/public/leads"',
        # The intake is checked against what the service reports, page switch
        # included -- the same answer the pages read.
        '"$API_BASE_URL/api/public/landing"',
        'if [ "$intake_open" = "true" ]; then lead_expected=403; else lead_expected=404; fi',
    ):
        assert probe in smoke_test, probe
    assert "leadsEnabled" not in smoke_test and "LEADS_ENABLED=" not in smoke_test
    # The probe body is one the validator accepts -- the form's own fields --
    # so the honeypot answers 202 rather than a 422 for a field that is gone.
    body = json.loads(re.search(r"lead_body='(\{.*?\})'", smoke_test).group(1))
    assert body["first_name"] and body["email"] and body["website"] and body["consent"] is True
    assert "name" not in body
    assert 'assert "demoLoginEnabled" not in payload' in smoke_test
    assert "demoLoginEnabled\\\": false" not in smoke_test
    assert "yandexLoginEnabled" in smoke_test
    assert "YANDEX_LOGIN_ENABLED" in smoke_test
    # --quiet closes the pipe on the first match; curl then prints (23).
    assert "grep --fixed-strings --quiet" not in smoke_test


def _smoke_runtime_config_python() -> str:
    smoke_test = (ROOT / "deploy" / "smoke-test.sh").read_text(encoding="utf-8")
    match = re.search(r"python -c '(.*?)'\s*fi", smoke_test, re.S)
    assert match is not None
    return match.group(1)


def _run_smoke_runtime_config(payload: str, api_base_url: str, yandex: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["API_BASE_URL"] = api_base_url
    env["YANDEX_LOGIN_ENABLED"] = yandex
    return subprocess.run(
        [sys.executable, "-c", _smoke_runtime_config_python()],
        input=payload,
        text=True,
        env=env,
        capture_output=True,
        check=False,
    )


def test_smoke_runtime_config_accepts_production_artifact_without_demo_login() -> None:
    payload = (
        'window.SIGNAL_DESK_CONFIG = Object.freeze('
        '{"apiBaseUrl": "https://api.ainewsdesk.ru", "yandexLoginEnabled": true}'
        ');\n'
    )
    result = _run_smoke_runtime_config(payload, "https://api.ainewsdesk.ru", "true")
    assert result.returncode == 0, result.stderr


def test_smoke_runtime_config_rejects_removed_demo_login_flag() -> None:
    payload = (
        'window.SIGNAL_DESK_CONFIG = Object.freeze('
        '{"apiBaseUrl": "https://api.ainewsdesk.ru", '
        '"demoLoginEnabled": false, "yandexLoginEnabled": true}'
        ');\n'
    )
    result = _run_smoke_runtime_config(payload, "https://api.ainewsdesk.ru", "true")
    assert result.returncode != 0


def test_smoke_runtime_config_rejects_yandex_flag_mismatch() -> None:
    payload = (
        'window.SIGNAL_DESK_CONFIG = Object.freeze('
        '{"apiBaseUrl": "https://api.ainewsdesk.ru", "yandexLoginEnabled": false}'
        ');\n'
    )
    result = _run_smoke_runtime_config(payload, "https://api.ainewsdesk.ru", "true")
    assert result.returncode != 0


def _deploy_script(name: str) -> str:
    return (ROOT / "deploy" / name).read_text(encoding="utf-8")


def test_deploy_replaces_only_the_api_container_so_its_own_health_gate_runs() -> None:
    """A bare `up -d` hands the health gate to compose, which cannot recover.

    Caddy declares `depends_on: api: condition: service_healthy`, so `up -d`
    blocks on the api healthcheck and exits non-zero when it never passes. Under
    `set -eu` that ends the script on the spot -- before `wait_for_api`, before
    the container log is read, and before the rollback. A release once failed
    exactly that way, reporting `container signal-desk-api-1 is unhealthy` and
    nothing more, with the previous image left un-restored.

    Every `up` that starts api must therefore carry `--no-deps`; the wait
    belongs to the script, which can report and roll back.
    """

    for name in ("deploy-backend.sh", "rollback-backend.sh"):
        script = _deploy_script(name)
        for line in script.splitlines():
            stripped = line.strip()
            if stripped.startswith("#") or "up -d" not in stripped:
                continue
            if "caddy" in stripped:
                # Brought up last, once api is already known to be healthy.
                continue
            assert "--no-deps" in stripped, f"{name}: {stripped}"


def test_deploy_checks_the_configuration_before_replacing_the_release() -> None:
    """`app.main` builds Settings at import, so a rejected setting is an outage.

    Asking the new image about the deployed `.env` first turns that outage into
    a failed deployment with a readable reason, while the previous release keeps
    serving.
    """

    script = _deploy_script("deploy-backend.sh")

    assert "python -m app.preflight" in script
    assert script.index("if ! preflight; then") < script.index("compose up -d --no-deps api")
    assert "Nothing was replaced" in script


def test_deploy_prints_the_container_log_when_the_health_check_fails() -> None:
    """The failure that started all this was diagnosable only from this log."""

    deploy = _deploy_script("deploy-backend.sh")
    assert deploy.count("dump_api_log") >= 3  # definition, failed release, failed rollback
    assert "logs --no-color --tail 200 api" in deploy
    assert "logs --no-color --tail 200 api" in _deploy_script("rollback-backend.sh")


def test_api_healthcheck_tolerates_a_boot_that_runs_a_migration() -> None:
    """Migrations run at import, before uvicorn binds; the budget must cover it."""

    compose = (ROOT / "compose.production.yml").read_text(encoding="utf-8")
    match = re.search(r"start_period:\s*(\d+)s", compose)
    assert match is not None
    assert int(match.group(1)) >= 60


def test_the_timezone_database_is_a_declared_dependency() -> None:
    """`Settings.timezone` is resolved with `zoneinfo` while `app.main` imports.

    Without the IANA database that is not a runtime error, it is a process that
    never starts -- and relying on the base image to ship one makes the failure
    depend on something this repository does not control.
    """

    assert 'tzdata' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")


CONSOLE_ORIGIN = "https://ainewsdesk.example"

SMOKE_CREDENTIALS = {
    "login": "smoke-test-no-such-user",
    "password": "smoke-test-wrong-password",
}


def test_smoke_login_probe_expects_what_production_actually_answers(service) -> None:
    """The smoke test has to assert statuses the deployed service returns.

    It did not. It sent one bare POST and expected 401, but production answers
    403 to a POST carrying neither `Origin` nor `Sec-Fetch-Site`: the
    browser-origin rule runs before any password is looked at, so that request
    never reaches the credential check the assertion was written for. The
    deployment failed on it, and nothing in the suite noticed, because nothing
    tied the script's expectations to the behaviour of the app.

    This test is that tie. Both halves of the sign-in path are exercised here in
    the shapes `smoke-test.sh` sends, and the script is read back to confirm it
    still sends them.
    """

    settings = production_settings(cors_allow_origins=[CONSOLE_ORIGIN])
    client = TestClient(build_app(settings=settings, service=service))

    # No headers: a cross-site form post, refused before the session cookie
    # means anything.
    bare = client.post("/api/auth/login", json=SMOKE_CREDENTIALS)
    # The console posts from the static host, so this is a cross-origin request
    # that passes only because the allow-list names that origin.
    from_console = client.post(
        "/api/auth/login", json=SMOKE_CREDENTIALS, headers={"Origin": CONSOLE_ORIGIN}
    )
    # The fallback the script uses when it is given no frontend URL.
    same_site = client.post(
        "/api/auth/login", json=SMOKE_CREDENTIALS, headers={"Sec-Fetch-Site": "same-origin"}
    )
    # An origin the allow-list does not name is refused, which is what makes 2b
    # a real check of `CORS_ALLOW_ORIGINS` and not just of the auth path.
    from_elsewhere = client.post(
        "/api/auth/login", json=SMOKE_CREDENTIALS, headers={"Origin": "https://evil.example"}
    )

    assert bare.status_code == 403
    assert from_console.status_code == 401
    assert same_site.status_code == 401
    assert from_elsewhere.status_code == 403

    script = _deploy_script("smoke-test.sh")
    assert '"$bare_post_status" != "403"' in script
    assert "The origin rule did not run" in script
    assert "APP_ENV" in script
    assert "Origin: $FRONTEND_URL" in script
    assert "Sec-Fetch-Site: same-origin" in script


def test_smoke_explains_a_403_on_the_console_sign_in() -> None:
    """A 403 there means one thing, and the operator should not have to guess.

    The console origin missing from `CORS_ALLOW_ORIGINS` locks the whole
    editorial team out of sign-in while every other check in this script passes.
    """

    script = _deploy_script("smoke-test.sh")

    assert "CORS_ALLOW_ORIGINS on the server must list the console origin" in script


def test_the_static_upload_ends_with_the_document_and_then_its_config() -> None:
    """An interrupted SFTP upload must never leave a new runtime-config.js next to
    an old index.html, or a new document pointing at assets not yet uploaded.
    Assets go first, then the documents, then the config that binds the
    document to the API -- last, because it is the smallest and the most
    consequential file."""

    workflow = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    order = [
        line.strip()
        for line in workflow.splitlines()
        if line.strip().startswith("put dist/frontend/")
    ]
    assert order[-1] == "put dist/frontend/runtime-config.js runtime-config.js"
    assert order[-2] == "put dist/frontend/index.html index.html"
    assert order.index("put dist/frontend/icon-192.png icon-192.png") < order.index(
        "put dist/frontend/en/index.html en/index.html"
    )


def test_the_site_sends_a_moderators_old_links_to_the_api_origin(tmp_path: Path) -> None:
    """A moderator's «Читать полностью» names PUBLIC_SITE_BASE_URL/news/<slug>
    (or /digest/<key>), production sets that to the static site, and the
    static host has neither: the series coordinator's curl of 2026-09-27 got
    404 for both, and the owner saw a moderator's link in MAX open a page that
    does not exist (2026-09-28).
    A message in MAX cannot be edited, so the site sends such a link on to the
    API origin, where the pages live (channel-showcase-v1, D10). One rule per
    directory, inside `<IfModule>` so a host without the module serves its
    404 instead of a 500, and a 302 because the Dzen domain is still open."""

    build_frontend("https://api.signal-desk.example/", tmp_path)

    for directory in ("news", "digest"):
        rules = (tmp_path / directory / ".htaccess").read_text(encoding="utf-8")
        directives = [
            line.strip() for line in rules.splitlines() if line.strip() and not line.lstrip().startswith("#")
        ]
        assert directives == [
            "<IfModule mod_rewrite.c>",
            "RewriteEngine On",
            f"RewriteRule ^(.*)$ https://api.signal-desk.example/{directory}/$1 [R=302,L]",
            "</IfModule>",
        ], directives
        # The API origin is the only address the file names.
        assert re.findall(r"https?://[^\s/]+", rules) == ["https://api.signal-desk.example"]

    workflow = [
        line.strip()
        for line in (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8").splitlines()
    ]
    document = workflow.index("put dist/frontend/index.html index.html")
    for directory in ("news", "digest"):
        upload = workflow.index(f"put dist/frontend/{directory}/.htaccess {directory}/.htaccess")
        assert workflow.index(f"-mkdir {directory}") < upload < document

    # The deploy reports a host that does not run the rule and carries on: the
    # release is fine, and the links stay as dead as they were.
    smoke = (ROOT / "deploy" / "smoke-test.sh").read_text(encoding="utf-8")
    start = smoke.index("for directory in news digest; do")
    probe = smoke[start:smoke.index("\n  done", start)]
    assert '"$FRONTEND_URL/$directory/smoke-probe"' in probe
    assert '"302 $API_BASE_URL/$directory/smoke-probe"' in probe
    assert "WARN" in probe
    assert "exit" not in probe
    assert start > smoke.index('if [ -n "$FRONTEND_URL" ]; then\n  curl')


def test_the_smoke_test_checks_content_feed_and_cover_caching() -> None:
    smoke_test = (ROOT / "deploy" / "smoke-test.sh").read_text(encoding="utf-8")
    assert "SMOKE_EXPECT_CONTENT" in smoke_test
    assert "payload.get('item') is not None" in smoke_test
    assert "ET.parse('/tmp/smoke-feed.xml')" in smoke_test
    assert '"immutable"' in smoke_test


def test_rollback_keeps_the_release_before_the_previous_one() -> None:
    deploy = (ROOT / "deploy" / "deploy-backend.sh").read_text(encoding="utf-8")
    rollback = (ROOT / "deploy" / "rollback-backend.sh").read_text(encoding="utf-8")
    assert 'OLDER_IMAGE_FILE="$APP_DIR/.previous-image.2"' in deploy
    assert 'cp "$PREVIOUS_IMAGE_FILE" "$OLDER_IMAGE_FILE"' in deploy
    assert 'mv "$OLDER_IMAGE_FILE" "$PREVIOUS_IMAGE_FILE"' in rollback


def test_the_restore_script_ships_with_the_release_and_refuses_a_bad_backup() -> None:
    workflow = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    script = (ROOT / "deploy" / "restore-backend.sh").read_text(encoding="utf-8")
    assert "deploy/restore-backend.sh" in workflow
    assert "pragma integrity_check" in script
    assert 'rm -f "$DB_FILE-wal" "$DB_FILE-shm"' in script
    assert 'chown "$APP_UID:$APP_UID" "$DB_FILE"' in script
    assert "SURFACE_SECRET_KEY" in script


def test_every_operations_script_ships_to_the_vm() -> None:
    """The guide runs `sudo python3 deploy/<script>` from /opt/signal-desk. A
    script missing from the upload, or uploaded and never moved into `deploy/`,
    is absent on the VM exactly when the operator is sent to it."""

    workflow = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    upload = workflow[workflow.index("scp -i"):workflow.index('"$YC_USER@$YC_HOST:/opt/signal-desk/"')]
    scripts = sorted(path.name for path in (ROOT / "deploy").iterdir() if path.suffix in {".sh", ".py"})
    assert {"db_counters.py", "ops_check.py", "restore-backend.sh"} <= set(scripts)
    for name in scripts:
        assert f"deploy/{name}" in upload, name
        assert f"mv /opt/signal-desk/{name} /opt/signal-desk/deploy/{name}" in workflow, name


def test_the_operator_commands_after_a_release_can_be_pasted() -> None:
    """Twice the counters act broke on a placeholder pasted into bash, where
    `<name>` is a redirection. The command blocks of the act (§11.2) and of the
    daily check (§10.2) carry no `<`, and they run the scripts the release ships."""

    guide = (ROOT / "docs" / "deployment" / "deployment-guide.ru.md").read_text(encoding="utf-8")
    act = guide[guide.index("### 11.2 "):guide.index("**Миграция v3")]
    daily = guide[guide.index("### 10.2 "):guide.index("## 11. ")]
    commands = {
        name: "\n".join(re.findall(r"```bash\n(.*?)```", section, re.S)) for name, section in (("act", act), ("daily", daily))
    }
    for name, block in commands.items():
        assert block, name
        assert "<" not in block, name
        # A real stamp in a block is a past release's backup, still on the VM for
        # a month: pasted at the next release, the act compares against it.
        assert re.search(r"\d{8}T\d{2}", block) is None, name
    assert "sudo python3 deploy/db_counters.py data/service.sqlite3 --against-backup" in commands["act"]
    assert "head -1" not in commands["act"]
    assert "sudo python3 deploy/ops_check.py --logs" in commands["daily"]
    assert "--against-backup" in (ROOT / "deploy" / "db_counters.py").read_text(encoding="utf-8")
    assert '"--logs"' in (ROOT / "deploy" / "ops_check.py").read_text(encoding="utf-8")


def test_the_act_commands_pasted_as_they_are_compare_nothing(tmp_path: Path, monkeypatch, capsys) -> None:
    """The blocks of §11.2 run line by line, unchanged, on a VM that still holds
    the backups of R1 and PR #24: every line ends with exit 2 and no verdict,
    because the parts the operator must fill in are forms the script refuses."""

    import shlex

    from tests.test_db_counters import _backup, _migrated, db_counters

    vm = tmp_path / "opt-signal-desk"
    (vm / "data").mkdir(parents=True)
    live = _migrated(tmp_path)
    live.rename(vm / "data" / "service.sqlite3")
    for stamp in ("20260927T204912Z", "20260927T213005Z"):
        _backup(vm / "data" / "service.sqlite3", vm / "data" / "backups", stamp)
    monkeypatch.chdir(vm)

    guide = (ROOT / "docs" / "deployment" / "deployment-guide.ru.md").read_text(encoding="utf-8")
    act = guide[guide.index("### 11.2 "):guide.index("**Миграция v3")]
    lines = [
        line.strip()
        for block in re.findall(r"```bash\n(.*?)```", act, re.S)
        for line in block.splitlines()
        if line.strip().startswith("sudo python3 deploy/db_counters.py")
    ]
    assert len(lines) >= 2
    for line in lines:
        words = shlex.split(line, comments=True)[3:]
        target = None
        if ">" in words:
            words, target = words[: words.index(">")], words[words.index(">") + 1]
        words = [str(tmp_path) + word if word.startswith("/tmp/") else word for word in words]
        code = db_counters.main(words)
        captured = capsys.readouterr()
        if target is not None:
            redirected = Path(str(tmp_path) + target)
            redirected.parent.mkdir(parents=True, exist_ok=True)
            redirected.write_text(captured.out, encoding="utf-8")
        assert code == 2, (line, captured.err)
        assert captured.out == "", line
        assert "baseline: " not in captured.err, line


def test_the_disk_measurement_only_reads_and_runs_on_the_current_schema(tmp_path: Path) -> None:
    """The block of §11.3 is pasted on the production VM: its shell lines only
    measure and list, and its python part runs as it is against a database of
    the current schema without changing a byte of it."""

    import hashlib
    import sqlite3
    from datetime import datetime, timezone

    from app.db import Database

    guide = (ROOT / "docs" / "deployment" / "deployment-guide.ru.md").read_text(encoding="utf-8")
    # §11.3 alone: up to the next heading, §11.4 (the search file) has a block of its own.
    section = guide[guide.index("### 11.3 "):guide.index("### 11.4 ")]
    (block,) = re.findall(r"```bash\n(.*?)```", section, re.S)
    shell, _, rest = block.partition(" <<'PY'\n")
    script, _, tail = rest.partition("\nPY\n")
    assert script and tail == ""
    assert ">" not in shell
    for line in shell.splitlines():
        for command in line.split("#")[0].split("|"):
            words = command.split()
            words = words[1:] if words[:1] == ["sudo"] else words
            assert words and words[0] in {"cd", "df", "du", "ls", "grep", "python3"}, line
    assert "?mode=ro" in script
    assert re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|VACUUM|REPLACE)\b", script, re.I) is None

    vm = tmp_path / "opt-signal-desk"
    path = vm / "data" / "service.sqlite3"
    database = Database(str(path))
    database.init_schema()
    database.conn.close()
    conn = sqlite3.connect(path)
    conn.executemany(
        "INSERT INTO post_images(sha256, media_type, bytes, created_at) VALUES(?, 'image/png', zeroblob(?), ?)",
        [
            ("old", 3 * 2**20, "2026-01-05 06:00:00"),
            ("new", 2**20, datetime.now(timezone.utc).replace(tzinfo=None).isoformat()),
        ],
    )
    conn.commit()
    conn.close()
    before = hashlib.sha256(path.read_bytes()).hexdigest()

    result = subprocess.run(
        [sys.executable, "-", "data/service.sqlite3"],
        input=script, cwd=vm, capture_output=True, text=True, timeout=60, check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "covers: 2, 4.0 MiB, 2.00 MiB each",
        "covers, 30 days: 1, 1.0 MiB, 1.00 MiB each",
    ]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_backups_are_compact_verified_and_kept_by_age() -> None:
    script = (ROOT / "deploy" / "backup-backend.sh").read_text(encoding="utf-8")
    deploy = (ROOT / "deploy" / "deploy-backend.sh").read_text(encoding="utf-8")
    workflow = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    assert 'source.execute("VACUUM INTO ?", (str(target),))' in script
    assert 'pragma quick_check' in script
    assert "BACKUP_RETENTION_DAYS" in script and "BACKUP_KEEP_MIN" in script
    assert "backup-backend.sh\" pre-deploy" in deploy
    assert "source.backup(target)" not in deploy
    assert "deploy/backup-backend.sh" in workflow


def test_the_image_and_ci_install_from_the_hashed_lock() -> None:
    """Without a lock the image resolved PyPI afresh on every build and CI ran
    on a different set than the image (the review found the venv and the
    image on different FastAPI releases). The lock is the resolution; both
    consumers must read it, and every declared runtime dependency must be in it."""

    import re
    import tomllib

    lock = (ROOT / "requirements.lock").read_text(encoding="utf-8")
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "--require-hashes -r requirements.lock" in dockerfile
    assert "pip install --no-cache-dir --no-deps ." in dockerfile
    assert "--require-hashes -r requirements.lock" in workflow
    assert (ROOT / "uv.lock").exists()
    declared = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    pinned = {line.split("==")[0].lower() for line in lock.splitlines() if "==" in line and not line.startswith(" ")}
    for requirement in declared:
        name = re.split(r"[<>=!~\[ ]", requirement, 1)[0].lower()
        assert name in pinned, f"{name} declared in pyproject but absent from requirements.lock"


def test_ci_installs_the_test_tools_from_the_hashed_dev_lock() -> None:
    """An unpinned `pip install .[dev]` let a new httpx2 release (2.16.0,
    2026-10-22) fail a test on `main` with no change in the repository, and
    the production deploy waits on a green CI. The test tools come from the
    hashed export of `uv.lock` with the `dev` extra; its runtime pins must be
    exactly those of `requirements.lock`, or the second install in CI would
    move a runtime package away from what the image runs."""

    import tomllib

    def blocks(text: str) -> dict[str, str]:
        found: dict[str, str] = {}
        name = ""
        for line in text.splitlines():
            # `# via` annotations name the dependents, which differ between the two exports.
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            if not line.startswith(" "):
                name = line.split("==")[0].lower()
                found[name] = ""
            found[name] += line.strip()
        return found

    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "--require-hashes -r requirements-dev.lock" in workflow
    assert "pip install --no-deps ." in workflow
    assert ".[dev]" not in workflow

    runtime = blocks((ROOT / "requirements.lock").read_text(encoding="utf-8"))
    dev = blocks((ROOT / "requirements-dev.lock").read_text(encoding="utf-8"))
    for name, block in runtime.items():
        assert dev.get(name) == block, f"{name} differs between requirements.lock and requirements-dev.lock"

    resolved = {package["name"]: package["version"] for package in tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]}
    for name, block in dev.items():
        assert block.split()[0] == f"{name}=={resolved.get(name)}", f"{name} in requirements-dev.lock is not the uv.lock version"
    declared = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["optional-dependencies"]["dev"]
    for requirement in declared:
        name = re.split(r"[<>=!~\[ ]", requirement, 1)[0].lower()
        assert name in dev, f"{name} declared in the dev extra but absent from requirements-dev.lock"


def test_the_image_smoke_checks_the_extraction_stack() -> None:
    """Discovery v2 parses XML and HTML from the open web. CI prints the expat
    the image really carries -- defusedxml refuses entity expansion, not
    expat's own bugs (docs/discovery/stage2/plan.md, R13) -- and the
    extraction stack must import in the image, not only in a developer's venv."""

    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "pyexpat.EXPAT_VERSION" in workflow
    assert "import pyexpat, resource, trafilatura, defusedxml.ElementTree" in workflow


def test_the_operator_cli_ships_in_the_image() -> None:
    """The break-glass CLI must be part of what the image installs.

    The image copies only `app/` and installs only the `app*` packages, so a
    CLI kept under `scripts/` is absent in production: the documented
    `docker compose exec api python -m scripts.manage_moderator` could not run
    there, and the administrator had no working way back in.
    """

    import importlib
    import tomllib

    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "COPY app ./app" in dockerfile
    assert "COPY scripts" not in dockerfile
    assert pyproject["tool"]["setuptools"]["packages"]["find"]["include"] == ["app*"]

    assert (ROOT / "app" / "manage_moderator.py").is_file()
    cli = importlib.import_module("app.manage_moderator")
    assert cli.build_parser().prog == "manage_moderator"
    # `python -m app.manage_moderator` is the command the documents give; it
    # must start without the repository's `scripts/` on the path.
    result = subprocess.run(
        [sys.executable, "-m", "app.manage_moderator", "--help"],
        cwd=ROOT, capture_output=True, text=True, timeout=60, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "hash-password" in result.stdout


def test_the_scripts_entry_is_a_shim_over_the_package_cli() -> None:
    """`python -m scripts.manage_moderator` keeps working locally, and runs the
    one CLI there is rather than a second copy that could drift."""

    import importlib
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "manage_moderator_shim", ROOT / "scripts" / "manage_moderator.py"
    )
    assert spec is not None and spec.loader is not None
    shim = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(shim)
    cli = importlib.import_module("app.manage_moderator")

    assert shim.main is cli.main
    assert not hasattr(shim, "build_parser")
    assert not hasattr(shim, "cmd_hash_password")


def test_the_package_cli_prints_a_hash_the_service_accepts(monkeypatch, capsys) -> None:
    """Same behaviour after the move: the password comes from stdin (never from
    argv) and the printed line is a hash the sign-in path verifies."""

    import importlib
    import io

    from app.auth_passwords import MIN_PBKDF2_ITERATIONS, describe_hash_problem, verify_password

    cli = importlib.import_module("app.manage_moderator")
    monkeypatch.setattr(sys, "stdin", io.StringIO("operator-break-glass-pass\n"))

    assert cli.main(["hash-password", "--iterations", str(MIN_PBKDF2_ITERATIONS)]) == 0
    encoded = capsys.readouterr().out.strip()
    assert describe_hash_problem(encoded) is None
    assert verify_password("operator-break-glass-pass", encoded)


def test_documented_operator_commands_name_the_package_module() -> None:
    """Every operator document names the module the image carries."""

    documents = [
        ROOT / "README.md",
        ROOT / "docs" / "runbook-local.md",
        ROOT / "docs" / "runbook-local.ru.md",
        *sorted((ROOT / "docs" / "deployment").glob("*.md")),
        *sorted((ROOT / "openspec" / "specs").rglob("*.md")),
    ]
    stale = [
        str(path.relative_to(ROOT))
        for path in documents
        if "scripts.manage_moderator" in path.read_text(encoding="utf-8")
    ]
    assert stale == []


PRODUCTION_OPERATOR_COMMAND = (
    "cd /opt/signal-desk && docker compose --env-file .release.env -f compose.production.yml "
    "exec api python -m app.manage_moderator"
)


def test_production_documents_run_the_operator_cli_with_the_production_compose_file() -> None:
    """`/opt/signal-desk` holds `compose.production.yml` and `.release.env` only.

    A bare `docker compose exec api ...` there answers "no configuration file
    provided", so the break-glass command an operator copies from a
    deployment document must name both, as every operator script does
    (`deploy/deploy-backend.sh`). The bare form belongs to the local
    `docker-compose.yml` alone.
    """

    documents = sorted((ROOT / "docs" / "deployment").glob("*.md"))
    bare = re.compile(r"docker compose exec[^\n`]*app\.manage_moderator")
    stale = [
        str(path.relative_to(ROOT))
        for path in documents
        if bare.search(path.read_text(encoding="utf-8"))
    ]
    assert stale == []
    for name in ("06-access-manual-setup.ru.md", "deployment-guide.ru.md"):
        text = (ROOT / "docs" / "deployment" / name).read_text(encoding="utf-8")
        assert PRODUCTION_OPERATOR_COMMAND in text, name
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert PRODUCTION_OPERATOR_COMMAND in readme


def test_the_deploy_runner_stays_on_ubuntu_24_04_and_repairs_the_ssh_key() -> None:
    """ubuntu-latest moves to Ubuntu 26.04 on 2026-10-19. The deploy of
    2026-10-16 failed before that, on the key: GitHub stores a secret without
    its final newline, OpenSSH said ``error in libcrypto``, and the smoke test
    then parsed the empty body of a refused connection as JSON."""

    deploy = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "runs-on: ubuntu-latest" not in deploy
    assert "runs-on: ubuntu-latest" not in ci
    assert deploy.count("runs-on: ubuntu-24.04") == 1
    assert ci.count("runs-on: ubuntu-24.04") == 3
    assert "scripts/normalize_ssh_material.py" in deploy
    assert "printf '%s' \"$YC_SSH_PRIVATE_KEY\"" not in deploy
    assert "YC_SSH_KEY_PASSPHRASE" in deploy
    assert "steps.backend.outcome != 'skipped'" in deploy
    assert "vars.PRODUCTION_SMOKE_EXPECT_CONTENT || 'false'" in deploy

    smoke = (ROOT / "deploy" / "smoke-test.sh").read_text(encoding="utf-8")
    assert '"$API_BASE_URL/healthz" | python' not in smoke
    assert "--retry-connrefused" in smoke
    assert "did not answer" in smoke


def test_ssh_material_repairs_the_forms_a_github_secret_stores(tmp_path: Path) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    from normalize_ssh_material import normalize_ssh_material

    pem = "-----BEGIN OPENSSH PRIVATE KEY-----\nABC\n-----END OPENSSH PRIVATE KEY-----\n"
    assert normalize_ssh_material(pem[:-1]) == pem
    assert normalize_ssh_material(pem.replace("\n", "\r\n")) == pem
    assert normalize_ssh_material(pem.strip("\n").replace("\n", "\\n")) == pem
    assert normalize_ssh_material('"' + pem.strip("\n") + '"') == pem
    assert normalize_ssh_material("\ufeff" + pem) == pem

    ssh_keygen = shutil.which("ssh-keygen")
    if ssh_keygen is None:
        pytest.skip("ssh-keygen is not available")
    key_file = tmp_path / "id_ed25519"
    subprocess.run(
        [ssh_keygen, "-t", "ed25519", "-N", "", "-q", "-f", str(key_file)],
        check=True,
    )
    original = key_file.read_bytes()
    stored = original.replace(b"\n", b"\r\n").removesuffix(b"\r\n")
    env = os.environ.copy()
    env["YC_SSH_PRIVATE_KEY"] = stored.decode("ascii")
    env["YC_SSH_KNOWN_HOSTS"] = "vm.example ssh-ed25519 AAAAtest\r\n"
    env["REG_RU_SSH_KNOWN_HOSTS"] = "sftp.example ssh-ed25519 BBBBtest"
    out_key = tmp_path / "yc_deploy"
    out_hosts = tmp_path / "known_hosts"
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "normalize_ssh_material.py"),
            "--private-key",
            str(out_key),
            "--known-hosts",
            str(out_hosts),
        ],
        check=False,
        capture_output=True,
        env=env,
    )
    assert out_key.read_bytes() == original
    hosts = out_hosts.read_bytes()
    assert b"\r" not in hosts
    assert hosts == b"vm.example ssh-ed25519 AAAAtest\nsftp.example ssh-ed25519 BBBBtest\n"
    # OpenSSH on Windows rejects the POSIX 0600 this writer sets, before it
    # reads the key. The runner is Linux, where that mode is what ssh-keygen
    # requires; there the load has to succeed.
    if result.returncode != 0 and os.name == "nt" and b"bad permissions" in result.stderr:
        return
    assert result.returncode == 0, result.stderr
    loaded = subprocess.run(
        [ssh_keygen, "-y", "-P", "", "-f", str(out_key)],
        check=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
    )
    assert loaded.stdout.startswith(b"ssh-ed25519 ")


def test_an_encrypted_deploy_key_is_named_and_unlocked_only_with_its_passphrase(
    tmp_path: Path,
) -> None:
    """OpenSSH reports a truncated body and a real passphrase with the same
    sentence. The deploy of 2026-10-16 19:58 hit that sentence after the
    newline repair. The cipher name in the key is what tells them apart."""

    sys.path.insert(0, str(ROOT / "scripts"))
    from normalize_ssh_material import normalize_ssh_material, private_key_protection

    ssh_keygen = shutil.which("ssh-keygen")
    if ssh_keygen is None:
        pytest.skip("ssh-keygen is not available")
    encrypted = tmp_path / "encrypted"
    subprocess.run(
        [ssh_keygen, "-t", "ed25519", "-N", "desk-pass", "-q", "-f", str(encrypted)],
        check=True,
        stdin=subprocess.DEVNULL,
    )
    plain = tmp_path / "plain"
    subprocess.run(
        [ssh_keygen, "-t", "ed25519", "-N", "", "-q", "-f", str(plain)],
        check=True,
        stdin=subprocess.DEVNULL,
    )
    encrypted_text = encrypted.read_text(encoding="ascii")
    plain_text = plain.read_text(encoding="ascii")
    assert private_key_protection(encrypted_text) == "encrypted"
    assert private_key_protection(plain_text) == "unencrypted"

    lines = plain_text.strip().splitlines()
    one_line = f"{lines[0]} {' '.join(lines[1:-1])} {lines[-1]}"
    assert normalize_ssh_material(one_line) == normalize_ssh_material(plain_text)

    public = subprocess.run(
        [ssh_keygen, "-y", "-P", "desk-pass", "-f", str(encrypted)],
        check=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
    )

    def run(passphrase: str | None) -> subprocess.CompletedProcess[bytes]:
        env = os.environ.copy()
        env["YC_SSH_PRIVATE_KEY"] = encrypted_text
        env["YC_SSH_KNOWN_HOSTS"] = "vm.example ssh-ed25519 AAAAtest"
        env.pop("YC_SSH_KEY_PASSPHRASE", None)
        env.pop("REG_RU_SSH_KNOWN_HOSTS", None)
        if passphrase is not None:
            env["YC_SSH_KEY_PASSPHRASE"] = passphrase
        out_key = tmp_path / ("yc_deploy" if passphrase else "yc_deploy_locked")
        return subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "normalize_ssh_material.py"),
                "--private-key",
                str(out_key),
                "--known-hosts",
                str(tmp_path / ("hosts" if passphrase else "hosts_locked")),
            ],
            check=False,
            capture_output=True,
            env=env,
        )

    refused = run(None)
    assert refused.returncode != 0
    assert b"encrypted" in refused.stderr
    assert b"BEGIN" not in refused.stderr
    assert b"desk-pass" not in refused.stderr

    # OpenSSH on Windows rejects the POSIX 0600 this writer sets, before it
    # reads the key. Classifying the key does not need that read; unlocking it
    # does, and that is what the Linux runner does.
    if os.name == "nt":
        return
    unlocked = run("desk-pass")
    assert unlocked.returncode == 0, unlocked.stderr
    loaded = subprocess.run(
        [ssh_keygen, "-y", "-P", "", "-f", str(tmp_path / "yc_deploy")],
        check=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
    )
    assert loaded.stdout == public.stdout
    wrong = run("not-the-passphrase")
    assert wrong.returncode != 0
    assert b"did not unlock" in wrong.stderr
    assert b"not-the-passphrase" not in wrong.stderr
