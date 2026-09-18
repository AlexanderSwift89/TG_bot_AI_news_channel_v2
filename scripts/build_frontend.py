from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "app" / "static"
DEFAULT_SITE_URL = "https://ainewsdesk.ru"


STATIC_ASSETS = (
    "index.html",
    "styles.css",
    "i18n.js",
    "app.js",
    "favicon.ico",
    "apple-touch-icon.png",
    "icon-192.png",
    "icon-512.png",
    "site.webmanifest",
    "robots.txt",
    "sitemap.xml",
)

# Files the document links to by absolute path (`/styles.css`, `/app.js`).
# They are cached -- `max-age=86400` on the API origin, the browser's own
# heuristics on the static host -- while the document is `no-store`, so a new
# document would load the old file. The build therefore stamps every
# reference with `?v=<sha256 of the file>[:10]`: a changed file is a new URL,
# an unchanged one stays cached. `app.api.web.DOCUMENT_ASSETS` is the same
# list, served `no-store` for local development; `tests/test_frontend_gates.py`
# keeps the two equal.
DOCUMENT_ASSETS: tuple[str, ...] = ("styles.css", "i18n.js", "app.js")

# Assets that make up the English edition served from `<site>/en/`.
EN_DIR = "en"
EN_MANIFEST_SOURCE = "site.en.webmanifest"


# Head metadata of the English document. The English artifact is derived from the
# same `index.html` by applying this table, never kept as a second copy of the
# markup: a duplicated file would drift apart on the first layout change.
EN_TITLE = "AI News Desk - artificial intelligence news and analysis"
EN_DESCRIPTION = (
    "AI News Desk - English news, reviews and weekly digests on artificial "
    "intelligence technology."
)
EN_HEAD_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ('<html lang="ru">', '<html lang="en">'),
    (
        '<meta name="description" content="AI News Desk — русскоязычные новости, обзоры '
        'и еженедельные дайджесты о технологиях искусственного интеллекта." />',
        f'<meta name="description" content="{EN_DESCRIPTION}" />',
    ),
    (
        "<title>AI News Desk — новости и аналитика об искусственном интеллекте</title>",
        f"<title>{EN_TITLE}</title>",
    ),
    (
        f'<link rel="canonical" href="{DEFAULT_SITE_URL}/" />',
        f'<link rel="canonical" href="{DEFAULT_SITE_URL}/en/" />',
    ),
    ('<meta property="og:locale" content="ru_RU" />', '<meta property="og:locale" content="en_US" />'),
    (
        '<meta property="og:title" content="AI News Desk — новости и аналитика '
        'об искусственном интеллекте" />',
        f'<meta property="og:title" content="{EN_TITLE}" />',
    ),
    (
        '<meta property="og:description" content="Русскоязычные новости, обзоры '
        'и еженедельные дайджесты о технологиях искусственного интеллекта." />',
        f'<meta property="og:description" content="{EN_DESCRIPTION}" />',
    ),
    (
        f'<meta property="og:url" content="{DEFAULT_SITE_URL}/" />',
        f'<meta property="og:url" content="{DEFAULT_SITE_URL}/en/" />',
    ),
    ('<meta property="og:image:alt" content="Логотип AI News Desk" />',
     '<meta property="og:image:alt" content="AI News Desk logo" />'),
    (
        '<meta name="twitter:title" content="AI News Desk — новости и аналитика '
        'об искусственном интеллекте" />',
        f'<meta name="twitter:title" content="{EN_TITLE}" />',
    ),
    (
        '<meta name="twitter:description" content="Русскоязычные новости, обзоры '
        'и еженедельные дайджесты о технологиях искусственного интеллекта." />',
        f'<meta name="twitter:description" content="{EN_DESCRIPTION}" />',
    ),
    ('<link rel="manifest" href="/site.webmanifest" />',
     '<link rel="manifest" href="/en/site.webmanifest" />'),
    ('"inLanguage": "ru-RU"', '"inLanguage": "en-GB"'),
    (
        '"description": "Русскоязычные новости, обзоры и еженедельные дайджесты '
        'о технологиях искусственного интеллекта."',
        f'"description": "{EN_DESCRIPTION}"',
    ),
    (f'"url": "{DEFAULT_SITE_URL}/"', f'"url": "{DEFAULT_SITE_URL}/en/"'),
)


def build_english_document(html: str) -> str:
    """Derive the English document from the Russian one.

    Every replacement must apply: a silently skipped one would ship an English
    page still advertising itself to crawlers as Russian.
    """
    for old, new in EN_HEAD_REPLACEMENTS:
        if old not in html:
            raise ValueError(f"English metadata anchor is missing in index.html: {old[:60]}")
        html = html.replace(old, new, 1)
    return html


def stamp_document_assets(html: str, assets_dir: Path, assets: tuple[str, ...] = DOCUMENT_ASSETS) -> str:
    """Rewrite `/name` references to `/name?v=<hash>` for every document asset.

    Every asset must be referenced, in one of the two attributes a document
    uses: a file listed here but not linked is either dead or, worse, linked
    under a spelling the stamp misses -- and then it is served stale.
    """
    for name in assets:
        digest = hashlib.sha256((assets_dir / name).read_bytes()).hexdigest()[:10]
        stamped = html
        for attribute in ("href", "src"):
            stamped = stamped.replace(f'{attribute}="/{name}"', f'{attribute}="/{name}?v={digest}"')
        if stamped == html:
            raise ValueError(f"document asset is not referenced by the document: {name}")
        html = stamped
    return html


def _normalize_https_url(value: str, field_name: str) -> str:
    normalized_url = value.rstrip("/")
    parsed = urlparse(normalized_url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError(f"{field_name} must be an absolute HTTPS URL")
    if parsed.path or parsed.params or parsed.query or parsed.fragment:
        raise ValueError(f"{field_name} must not contain a path, query, or fragment")
    return normalized_url


def build_frontend(
    api_base_url: str,
    output_dir: Path,
    site_url: str = DEFAULT_SITE_URL,
    yandex_login_enabled: bool = False,
) -> None:
    normalized_api_url = _normalize_https_url(api_base_url, "api_base_url")
    normalized_site_url = _normalize_https_url(site_url, "site_url")

    output_dir.mkdir(parents=True, exist_ok=True)
    for filename in STATIC_ASSETS:
        source = STATIC_DIR / filename
        if not source.exists():
            raise FileNotFoundError(f"missing frontend asset: {filename}")
        shutil.copy2(source, output_dir / filename)
    # The English document is derived before the site URL is rewritten, so both
    # copies go through exactly the same substitution afterwards.
    en_dir = output_dir / EN_DIR
    en_dir.mkdir(parents=True, exist_ok=True)
    (en_dir / "index.html").write_text(
        build_english_document((STATIC_DIR / "index.html").read_text(encoding="utf-8")),
        encoding="utf-8",
    )
    en_manifest_source = STATIC_DIR / EN_MANIFEST_SOURCE
    if not en_manifest_source.exists():
        raise FileNotFoundError(f"missing frontend asset: {EN_MANIFEST_SOURCE}")
    (en_dir / "site.webmanifest").write_text(
        en_manifest_source.read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    for filename in (
        "index.html",
        "robots.txt",
        "sitemap.xml",
        f"{EN_DIR}/index.html",
        f"{EN_DIR}/site.webmanifest",
    ):
        output_path = output_dir / filename
        content = output_path.read_text(encoding="utf-8")
        content = content.replace(DEFAULT_SITE_URL, normalized_site_url)
        if filename.endswith("index.html"):
            content = stamp_document_assets(content, output_dir)
        output_path.write_text(content, encoding="utf-8")
    # This file is the only configuration the static artifact gets: the console
    # served from REG.RU never reaches the API's own `/runtime-config.js`. A flag
    # added on the backend but not here simply never reaches the deployed page.
    config = {
        "apiBaseUrl": normalized_api_url,
        "yandexLoginEnabled": bool(yandex_login_enabled),
    }
    runtime_config = f"window.SIGNAL_DESK_CONFIG = Object.freeze({json.dumps(config)});\n"
    (output_dir / "runtime-config.js").write_text(runtime_config, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the static REG.RU frontend artifact.")
    parser.add_argument("--api-base-url", required=True)
    parser.add_argument("--site-url", default=DEFAULT_SITE_URL)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist" / "frontend")
    parser.add_argument(
        "--yandex-login-enabled",
        action="store_true",
        help="draw the Yandex ID sign-in button; must match YANDEX_OAUTH_ENABLED on the API",
    )
    args = parser.parse_args()
    build_frontend(
        args.api_base_url,
        args.output_dir,
        site_url=args.site_url,
        yandex_login_enabled=args.yandex_login_enabled,
    )


if __name__ == "__main__":
    main()
