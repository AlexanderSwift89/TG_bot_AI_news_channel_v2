from __future__ import annotations

import argparse
import hashlib
import html as html_module
import json
import re
import shutil
from dataclasses import dataclass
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


@dataclass(frozen=True)
class Page:
    """One HTML document of the artifact and how its English edition is made.

    `source` is the Russian document under `app/static/` and its path in the
    artifact; `english` is where the derived English document goes (`None`
    for a page with no English edition). `assets` are the files the document
    links to by absolute path -- stamped with a content hash on build, served
    `no-store` by the API origin (`app.api.web.DOCUMENT_ASSETS`). The English
    head comes from `head_replacements`, the English body from `dictionary`
    (a file in the `i18n.js` shape, one `"key": "value",` per line).
    """

    source: str
    assets: tuple[str, ...]
    english: str | None
    head_replacements: tuple[tuple[str, str], ...]
    dictionary: str


PAGES: tuple[Page, ...] = (
    Page(
        source="index.html",
        assets=("styles.css", "i18n.js", "app.js"),
        english=f"{EN_DIR}/index.html",
        head_replacements=EN_HEAD_REPLACEMENTS,
        dictionary="i18n.js",
    ),
)

# Files the documents link to by absolute path (`/styles.css`, `/app.js`).
# They are cached -- `max-age=86400` on the API origin, the browser's own
# heuristics on the static host -- while the document is `no-store`, so a new
# document would load the old file. The build therefore stamps every
# reference with `?v=<sha256 of the file>[:10]`: a changed file is a new URL,
# an unchanged one stays cached. `app.api.web.DOCUMENT_ASSETS` is the same
# list, served `no-store` for local development; `tests/test_frontend_gates.py`
# keeps the two equal. The union over `PAGES`, in first-seen order.
DOCUMENT_ASSETS: tuple[str, ...] = tuple(dict.fromkeys(asset for page in PAGES for asset in page.assets))


# One dictionary entry per line, `"key": "value",` -- the shape `i18n.js` has
# kept since the dictionary was written, and what lets the build read it
# without a JavaScript engine. Values use JSON escapes only (`—`).
_DICTIONARY_PAIR = re.compile(r'^\s+"((?:[^"\\]|\\.)*)": "((?:[^"\\]|\\.)*)",?$')
_I18N_ATTRIBUTES = (
    ("data-i18n-aria", "aria-label"),
    ("data-i18n-alt", "alt"),
    ("data-i18n-placeholder", "placeholder"),
)


def load_dictionary(language: str, source: Path = STATIC_DIR / "i18n.js") -> dict[str, str]:
    """The `I18N[language]` map of `app/static/i18n.js`, read as text."""
    text = source.read_text(encoding="utf-8")
    start = text.index(f"\n  {language}: {{\n")
    end = text.index("\n  },", start)
    table: dict[str, str] = {}
    for line in text[start:end].splitlines():
        match = _DICTIONARY_PAIR.match(line)
        if match:
            table[json.loads(f'"{match.group(1)}"')] = json.loads(f'"{match.group(2)}"')
    if not table:
        raise ValueError(f"no {language} dictionary in {source}")
    return table


def translate_markup(html: str, table: dict[str, str]) -> str:
    """Apply the dictionary to the markup the way `applyStaticTranslations` does at run time.

    `data-i18n` replaces the element's text (text-only elements: the client
    sets `textContent`, and every such element in the document holds text
    alone), the three attribute forms replace the named attribute. A key the
    table lacks leaves the Russian default, which is what the client does too.
    Static labels carry no `{placeholders}`; `tests/test_surface_ui.py` pins it.
    """

    html = re.sub(r'(<[a-z][^>]*\bdata-i18n="([^"]+)"[^>]*>)([^<]*)(<)', lambda m: _text(m, table), html)
    for data_attribute, attribute in _I18N_ATTRIBUTES:
        html = re.sub(
            rf'<[a-z][^>]*\b{data_attribute}="([^"]+)"[^>]*>',
            lambda m, attribute=attribute: _attribute(m, attribute, table),
            html,
        )
    return html


def _text(match: re.Match[str], table: dict[str, str]) -> str:
    value = table.get(match.group(2))
    if value is None:
        return match.group(0)
    return f"{match.group(1)}{html_module.escape(value, quote=False)}{match.group(4)}"


def _attribute(match: re.Match[str], attribute: str, table: dict[str, str]) -> str:
    tag = match.group(0)
    value = table.get(match.group(1))
    if value is None:
        return tag
    escaped = html_module.escape(value, quote=True)
    # `(?<![\w-])`, not `\b`: a word boundary sits after the hyphen of
    # `data-i18n-alt=`, and `alt=` would match inside the marker it serves.
    if re.search(rf'(?<![\w-]){attribute}="', tag):
        return re.sub(rf'(?<![\w-]){attribute}="[^"]*"', f'{attribute}="{escaped}"', tag, count=1)
    return tag[:-1].rstrip("/").rstrip() + f' {attribute}="{escaped}"' + (" />" if tag.endswith("/>") else ">")


def build_english_document(
    html: str,
    replacements: tuple[tuple[str, str], ...] = EN_HEAD_REPLACEMENTS,
    dictionary_source: Path = STATIC_DIR / "i18n.js",
) -> str:
    """Derive the English document from the Russian one.

    Every head replacement must apply: a silently skipped one would ship an
    English page still advertising itself to crawlers as Russian. The body is
    then translated from the dictionary, so a crawler of `/en/` -- and a
    reader before the script runs -- sees English rather than the Russian
    defaults the markup carries.
    """
    for old, new in replacements:
        if old not in html:
            raise ValueError(f"English metadata anchor is missing in index.html: {old[:60]}")
        html = html.replace(old, new, 1)
    return translate_markup(html, load_dictionary("en", dictionary_source))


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
        target = output_dir / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    # The English documents are derived before the site URL is rewritten, so both
    # editions of a page go through exactly the same substitution afterwards.
    for page in PAGES:
        if page.english is None:
            continue
        english_path = output_dir / page.english
        english_path.parent.mkdir(parents=True, exist_ok=True)
        english_path.write_text(
            build_english_document(
                (STATIC_DIR / page.source).read_text(encoding="utf-8"),
                replacements=page.head_replacements,
                dictionary_source=STATIC_DIR / page.dictionary,
            ),
            encoding="utf-8",
        )
    en_dir = output_dir / EN_DIR
    en_dir.mkdir(parents=True, exist_ok=True)
    en_manifest_source = STATIC_DIR / EN_MANIFEST_SOURCE
    if not en_manifest_source.exists():
        raise FileNotFoundError(f"missing frontend asset: {EN_MANIFEST_SOURCE}")
    (en_dir / "site.webmanifest").write_text(
        en_manifest_source.read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    # Every text file that names the site: the documents of each page (both
    # editions, stamped with their own assets) and the crawler files.
    documents: list[tuple[str, tuple[str, ...] | None]] = [
        ("robots.txt", None),
        ("sitemap.xml", None),
        (f"{EN_DIR}/site.webmanifest", None),
    ]
    for page in PAGES:
        documents.append((page.source, page.assets))
        if page.english is not None:
            documents.append((page.english, page.assets))
    for filename, assets in documents:
        output_path = output_dir / filename
        content = output_path.read_text(encoding="utf-8")
        content = content.replace(DEFAULT_SITE_URL, normalized_site_url)
        if assets is not None:
            content = stamp_document_assets(content, output_dir, assets)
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
