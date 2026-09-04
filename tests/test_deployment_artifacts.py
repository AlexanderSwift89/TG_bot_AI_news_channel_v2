from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.build_frontend import build_frontend


ROOT = Path(__file__).resolve().parents[1]


def _week_archive_helper() -> str:
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    start = html.index("function weekArchiveEntries(data)")
    end = html.index("\n    async function loadPublicWeek")
    return html[start:end]


def test_public_week_feed_orders_digest_above_daily_posts() -> None:
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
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
    assert 'sizes="256x256"' in html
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
    caddyfile = (ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8")

    assert '@robots path /robots.txt' in caddyfile
    assert 'respond @robots "User-agent: *\\nDisallow: /\\n" 200' in caddyfile
    assert 'X-Robots-Tag "noindex, nofollow"' in caddyfile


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
