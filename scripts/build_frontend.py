from __future__ import annotations

import argparse
import hashlib
import html as html_module
import json
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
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
    # The pre-sale (`presale-landing-leads-v1`): the landing page, the policy
    # page, their stylesheet and script, the link preview and the note for
    # language-model crawlers. The dictionary of the two pages is not here: it
    # serves the build, the visitor gets Russian inline and English derived.
    "landing.css",
    "landing.js",
    "og-business.png",
    "llms.txt",
    "business/index.html",
    "privacy/index.html",
    # The page of the crawler of Discovery v2, the address its User-Agent
    # names (`app/discovery/fetcher.py`, step DS-2.3b): who it is, what it
    # takes and how to refuse it. A sibling of the policy page.
    "bot/index.html",
    # The showcase of a moderator's channel (channel-showcase-v1): the page,
    # its script and the rule of its directory -- headers in either form of
    # the address, the path form answered with the page. A static source, not
    # generated: nothing in it depends on the build's arguments.
    "channel-showcase.js",
    "c/index.html",
    "c/.htaccess",
)

# A moderator's publication pages live on the API origin (`/news/{slug}`,
# `/digest/{key}`), but the link a channel carries names PUBLIC_SITE_BASE_URL,
# which production sets to this site -- where nothing answers under those two
# directories (the series coordinator's curl, 2026-09-27; the owner's report of
# 2026-09-28: a moderator's link in MAX opened a page that does not exist). A
# message in MAX cannot be edited, so each directory gets
# one rule sending the reader on to the API (channel-showcase-v1, D10). Built
# from `--api-base-url` like the runtime config, never kept as a static source.
REDIRECT_DIRECTORIES: tuple[str, ...] = ("news", "digest")
RUNTIME_CONFIG = "runtime-config.js"
# What the build writes from its own arguments rather than copies.
GENERATED_FILES: tuple[str, ...] = (
    RUNTIME_CONFIG,
    *(f"{directory}/.htaccess" for directory in REDIRECT_DIRECTORIES),
)

LANDING_PAGE = "business/index.html"
POLICY_PAGE = "privacy/index.html"
BOT_PAGE = "bot/index.html"
CHANNEL_SHOWCASE_PAGE = "c/index.html"
LANDING_DICTIONARY = "landing.i18n.js"
LANDING_ASSETS: tuple[str, ...] = ("styles.css", "landing.css", "landing.js")
# The build fills this element with the structured data of the page.
GRAPH_PLACEHOLDER = '<script type="application/ld+json" data-build="landing-graph"></script>'
# The operator of personal data is a private individual whose name the site
# does not publish (owner, 2026-09-25); what identifies the operator to a data
# subject is the contact address. The build refuses a policy without it, or
# with the old name placeholder left in: the form on the offer page collects
# personal data, and it has to say who collects them and how to reach them.
OPERATOR_PLACEHOLDER = "ФИО оператора"
CONTACT_EMAIL = "ainewsdesk4u@gmail.com"
# The service's own channel in MAX: the organization's profile there (`sameAs`
# of the structured data) and the first example of the offer page
# (`presale-header-and-max-examples-v1`); `tests/test_landing_build.py` keeps
# the page's link and this address one address. The page's second example is
# another channel, not the organization, and stays out of `sameAs`.
MAX_CHANNEL_URL = "https://max.ru/channel_ai_news_desk"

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
    # A table, or a function that builds one from the dictionary at build
    # time (the offer and the policy: their titles and descriptions are
    # dictionary values).
    head_replacements: tuple[tuple[str, str], ...] | Callable[[], tuple[tuple[str, str], ...]]
    dictionary: str
    # Whether the page carries `GRAPH_PLACEHOLDER` for structured data.
    graph: bool = False


PAGES: tuple[Page, ...] = (
    Page(
        source="index.html",
        assets=("styles.css", "i18n.js", "app.js"),
        english=f"{EN_DIR}/index.html",
        head_replacements=EN_HEAD_REPLACEMENTS,
        dictionary="i18n.js",
    ),
    Page(
        source=LANDING_PAGE,
        assets=LANDING_ASSETS,
        english=f"{EN_DIR}/{LANDING_PAGE}",
        head_replacements=lambda: edition_head_replacements("landing", "business/"),
        dictionary=LANDING_DICTIONARY,
        graph=True,
    ),
    Page(
        source=POLICY_PAGE,
        assets=LANDING_ASSETS,
        english=f"{EN_DIR}/{POLICY_PAGE}",
        head_replacements=lambda: edition_head_replacements("privacy", "privacy/"),
        dictionary=LANDING_DICTIONARY,
    ),
    # The crawler's page (step DS-2.3b): the policy's family -- its stylesheet,
    # its script, its dictionary -- and its English edition for the owners
    # of foreign sites the crawler reads.
    Page(
        source=BOT_PAGE,
        assets=LANDING_ASSETS,
        english=f"{EN_DIR}/{BOT_PAGE}",
        head_replacements=lambda: edition_head_replacements("bot", "bot/"),
        dictionary=LANDING_DICTIONARY,
    ),
    # A moderator channel's showcase (channel-showcase-v1): Russian only in v1,
    # so there is no English edition and no dictionary -- the page's few words
    # live in `channel-showcase.js`. Not in sitemap.xml: it is `noindex`.
    Page(
        source=CHANNEL_SHOWCASE_PAGE,
        assets=("styles.css", "channel-showcase.js"),
        english=None,
        head_replacements=(),
        dictionary="",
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
# A link marked `data-localized-href` leads to the edition of the reader's
# language: in an English document its site path gains the `/en` prefix --
# `/` to `/en/`, `/privacy/` to `/en/privacy/`, `/#login` to `/en/#login`.
# The showcase does the same at run time when the reader switches language
# (`localizeLinks` in `app.js`). The language switch is never marked: its two
# links name the two editions whatever the document.
_LOCALIZED_LINK = re.compile(r"<a\b[^>]*\bdata-localized-href\b[^>]*>")
_SITE_PATH = re.compile(r'(?<![\w-])href="/(?!en/)')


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


def localize_links(html: str) -> str:
    """Point every link marked `data-localized-href` at the English edition."""

    return _LOCALIZED_LINK.sub(lambda match: _SITE_PATH.sub('href="/en/', match.group(0), count=1), html)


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
    defaults the markup carries; and the marked links lead to English pages.
    """
    for old, new in replacements:
        if old not in html:
            raise ValueError(f"English metadata anchor is missing in the source document: {old[:60]}")
        html = html.replace(old, new, 1)
    return localize_links(translate_markup(html, load_dictionary("en", dictionary_source)))


def edition_head_replacements(prefix: str, path: str) -> tuple[tuple[str, str], ...]:
    """The English head of a public page (`prefix` of its keys, `path` under the site), from the dictionary.

    The title, the description and the image alt of the offer and the policy
    are dictionary values under both languages (`<prefix>.meta.*`), so the
    anchors are the Russian values and the replacements the English ones --
    one source for the head and the body. The fixed pairs are the showcase's.
    """

    ru = load_dictionary("ru", STATIC_DIR / LANDING_DICTIONARY)
    en = load_dictionary("en", STATIC_DIR / LANDING_DICTIONARY)

    def text(table: dict[str, str], name: str) -> str:
        return html_module.escape(table[f"{prefix}.meta.{name}"], quote=False)

    def attribute(table: dict[str, str], name: str) -> str:
        return html_module.escape(table[f"{prefix}.meta.{name}"], quote=True)

    def pair(template: str, name: str) -> tuple[str, str]:
        return template.format(attribute(ru, name)), template.format(attribute(en, name))

    return (
        ('<html lang="ru">', '<html lang="en">'),
        (f"<title>{text(ru, 'title')}</title>", f"<title>{text(en, 'title')}</title>"),
        pair('<meta name="description" content="{}" />', "description"),
        (
            f'<link rel="canonical" href="{DEFAULT_SITE_URL}/{path}" />',
            f'<link rel="canonical" href="{DEFAULT_SITE_URL}/en/{path}" />',
        ),
        ('<meta property="og:locale" content="ru_RU" />', '<meta property="og:locale" content="en_US" />'),
        pair('<meta property="og:title" content="{}" />', "title"),
        pair('<meta property="og:description" content="{}" />', "description"),
        (
            f'<meta property="og:url" content="{DEFAULT_SITE_URL}/{path}" />',
            f'<meta property="og:url" content="{DEFAULT_SITE_URL}/en/{path}" />',
        ),
        pair('<meta property="og:image:alt" content="{}" />', "ogImageAlt"),
        pair('<meta name="twitter:title" content="{}" />', "title"),
        pair('<meta name="twitter:description" content="{}" />', "description"),
        ('<link rel="manifest" href="/site.webmanifest" />', '<link rel="manifest" href="/en/site.webmanifest" />'),
    )


def render_landing_graph(table: dict[str, str], language: str, edition_path: str) -> str:
    """The structured data of the landing, from the dictionary the visible text comes from.

    One `@graph`: the organization (shared `@id` with the showcase's `WebSite`
    publisher, its channel in MAX as `sameAs`), the page, the service with a
    pre-order offer and no price, the eight questions, the breadcrumb.
    Rendered with the default site URL so the site-URL substitution of the
    build rewrites it like the rest.
    """

    site = DEFAULT_SITE_URL
    page = f"{site}{edition_path}"
    organization = f"{site}/#organization"
    questions = [
        {
            "@type": "Question",
            "name": table[f"landing.faq.q{index}"],
            "acceptedAnswer": {"@type": "Answer", "text": table[f"landing.faq.a{index}"]},
        }
        for index in range(1, 9)
    ]
    graph = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Organization",
                "@id": organization,
                "name": "AI News Desk",
                "url": f"{site}/",
                "logo": f"{site}/icon-512.png",
                "contactPoint": {
                    "@type": "ContactPoint",
                    "contactType": "sales",
                    "email": CONTACT_EMAIL,
                    "availableLanguage": ["ru", "en"],
                },
                "sameAs": [MAX_CHANNEL_URL],
            },
            {
                "@type": "WebPage",
                "@id": f"{page}#webpage",
                "url": page,
                "name": table["landing.meta.title"],
                "description": table["landing.meta.description"],
                "inLanguage": language,
                "isPartOf": {"@id": f"{site}/#website"},
                "about": {"@id": f"{page}#service"},
                "dateModified": date.today().isoformat(),
            },
            {
                "@type": "Service",
                "@id": f"{page}#service",
                "name": table["landing.meta.title"],
                "description": table["landing.def.text"],
                "provider": {"@id": organization},
                "areaServed": "RU",
                "url": page,
                "offers": {"@type": "Offer", "availability": "https://schema.org/PreOrder", "url": f"{page}#lead"},
            },
            {"@type": "FAQPage", "@id": f"{page}#faq", "mainEntity": questions},
            {
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "AI News Desk", "item": f"{site}/"},
                    {"@type": "ListItem", "position": 2, "name": table["landing.meta.title"], "item": page},
                ],
            },
        ],
    }
    rendered = json.dumps(graph, ensure_ascii=False, indent=2)
    return GRAPH_PLACEHOLDER.replace("></script>", f">\n{rendered}\n  </script>", 1)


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


def redirect_rules(directory: str, api_url: str) -> str:
    """The `.htaccess` that sends `<site>/<directory>/<rest>` to `<api>/<directory>/<rest>`.

    Scoped to its own directory by where it lies; inside `<IfModule>`, so a
    host without mod_rewrite answers the 404 it answers today rather than a
    500. 302, not 301: the domain Dzen is verified on (`07-surfaces.ru.md` §5,
    variants A and B) is still open, and a permanent redirect would be cached
    by every reader for good.
    """

    return (
        "# Generated by scripts/build_frontend.py from --api-base-url; do not edit on the host.\n"
        "# Sends an old link of a moderator's material on to the API origin (channel-showcase-v1, D10).\n"
        "<IfModule mod_rewrite.c>\n"
        "RewriteEngine On\n"
        f"RewriteRule ^(.*)$ {api_url}/{directory}/$1 [R=302,L]\n"
        "</IfModule>\n"
    )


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
    policy = (STATIC_DIR / POLICY_PAGE).read_text(encoding="utf-8")
    if OPERATOR_PLACEHOLDER in policy:
        raise ValueError("the privacy policy still carries the operator placeholder; remove it before building the site")
    if CONTACT_EMAIL not in policy:
        raise ValueError(f"the privacy policy does not name the operator's contact {CONTACT_EMAIL}; add it before building the site")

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
        replacements = page.head_replacements() if callable(page.head_replacements) else page.head_replacements
        english_path.write_text(
            build_english_document(
                (STATIC_DIR / page.source).read_text(encoding="utf-8"),
                replacements=replacements,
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
    documents: list[tuple[str, Page | None]] = [
        ("robots.txt", None),
        ("sitemap.xml", None),
        ("llms.txt", None),
        (f"{EN_DIR}/site.webmanifest", None),
    ]
    for page in PAGES:
        documents.append((page.source, page))
        if page.english is not None:
            documents.append((page.english, page))
    for filename, page in documents:
        output_path = output_dir / filename
        content = output_path.read_text(encoding="utf-8")
        if page is not None and page.graph:
            # Before the site URL is rewritten: the graph names the default
            # site like the markup does, and goes through the same substitution.
            english = filename == page.english
            table = load_dictionary("en" if english else "ru", STATIC_DIR / page.dictionary)
            edition_path = "/" + filename.removesuffix("index.html")
            if GRAPH_PLACEHOLDER not in content:
                raise ValueError(f"structured-data placeholder is missing in {filename}")
            content = content.replace(
                GRAPH_PLACEHOLDER, render_landing_graph(table, "en-GB" if english else "ru-RU", edition_path), 1
            )
        content = content.replace(DEFAULT_SITE_URL, normalized_site_url)
        if page is not None:
            content = stamp_document_assets(content, output_dir, page.assets)
        output_path.write_text(content, encoding="utf-8")
    # This file is the only configuration the static artifact gets: the console
    # served from REG.RU never reaches the API's own `/runtime-config.js`. A flag
    # added on the backend but not here simply never reaches the deployed page.
    # The intake of applications is not one of them: the pages ask the service
    # (`GET /api/public/landing`) on every load, so its answer -- the page
    # switch and `LEADS_ENABLED` -- is the only switch of the form.
    config = {
        "apiBaseUrl": normalized_api_url,
        "yandexLoginEnabled": bool(yandex_login_enabled),
    }
    runtime_config = f"window.SIGNAL_DESK_CONFIG = Object.freeze({json.dumps(config)});\n"
    (output_dir / RUNTIME_CONFIG).write_text(runtime_config, encoding="utf-8")
    for directory in REDIRECT_DIRECTORIES:
        (output_dir / directory).mkdir(parents=True, exist_ok=True)
        (output_dir / directory / ".htaccess").write_text(
            redirect_rules(directory, normalized_api_url), encoding="utf-8", newline="\n"
        )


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
