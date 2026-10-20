"""The landing page and the policy page in the static artifact (`presale-landing-leads-v1`).

Gates for what a crawler, a visitor and the intake see: both pages have an
English edition that is English before any script runs, and its links lead
to English pages; the structured data is generated from the same dictionary
as the visible text; every call to action opens the application form -- four
fields in a dialog -- which carries the consent version the policy page
declares; the questions fold into disclosures; the honeypot and the analytics
are configured as the threat model says, and the page never promises what the
service does not do.
"""

from __future__ import annotations

import inspect
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

from tests import _frontend as fe

ROOT = fe.ROOT
sys.path.insert(0, str(ROOT / "scripts"))
import build_frontend as build_module  # noqa: E402
from build_frontend import (  # noqa: E402
    BOT_PAGE,
    CONTACT_EMAIL,
    LANDING_DICTIONARY,
    LANDING_PAGE,
    MAX_CHANNEL_URL,
    OPERATOR_PLACEHOLDER,
    PAGES,
    POLICY_PAGE,
    STATIC_ASSETS,
    build_frontend,
    load_dictionary,
)

STATIC = ROOT / "app" / "static"
LANDING = STATIC / LANDING_PAGE
POLICY = STATIC / POLICY_PAGE
BOT = STATIC / BOT_PAGE
SCRIPT = STATIC / "landing.js"
STYLES = STATIC / "landing.css"
CYRILLIC = re.compile(r"[А-Яа-яЁё]")
# The public pages: the source, the path of each edition under the site, the
# prefix of the page's own dictionary keys. The crawler's page (Discovery v2,
# step DS-2.3b) is the policy's sibling.
PUBLIC_PAGES = (
    (LANDING_PAGE, "business/", "landing"),
    (POLICY_PAGE, "privacy/", "privacy"),
    (BOT_PAGE, "bot/", "bot"),
)

# The page may name Telegram and Dzen only as "on request"; everything else on
# this list is a promise the service cannot keep (plan §6, decision of the
# owner on 2026-09-25).
FORBIDDEN = (
    "российских сервисах",
    "без VPN",
    "ваши источники уже",
    "ваша тональность",
    "гарантируем",
    "SLA",
    "аптайм",
    "оплат",
    "купить",
    "оферт",
    "себестоим",
)
# The form of the owner's decision on 2026-09-25: first name and e-mail
# required, last name and phone optional, and the consent.
FORM_FIELDS = ("first_name", "last_name", "email", "phone", "consent")
# The examples in MAX the owner named on 2026-09-30, in the order of the page:
# the service's own channel first.
MAX_CHANNELS = (
    ("AI News Desk", "https://max.ru/channel_ai_news_desk"),
    ("AutoNewsAI", "https://max.ru/channel_autonews_ai"),
)
# The edition line of the policy names its date in words.
MONTHS_RU = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)
MONTHS_EN = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
# Who receives texts from the desk (policy section 8): today -- the model that
# prepares the post, the cover generator, GNews; once the search for news by a
# topic description is launched -- DeepSeek's new tasks, Yandex Search API and
# AI Studio with its Alice AI LLM.
POLICY_RECIPIENTS = (
    "DeepSeek", "GigaChat", "Alice AI ART", "GNews",
    "Yandex Search API", "Yandex AI Studio", "Alice AI LLM",
)
# What the client never reads on a public page: the names of the two
# pipelines (the stage's rule for role 2), registry codes, env switches.
INTERNAL_NAMES = re.compile(r"\b(?:v[12]|DS-\d|DISCOVERY_\w+)\b|\b[ЮЗ]-\d|Р-Д\d")


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _i18n_elements(html: str) -> list[tuple[str, str]]:
    """(key, inner markup up to the closing tag) for every `data-i18n` element."""

    found = []
    for match in re.finditer(r'<([a-z][a-z0-9]*)\b[^>]*\bdata-i18n="([^"]+)"[^>]*>(.*?)</\1>', html, re.S):
        found.append((match.group(2), match.group(3)))
    return found


def _body_before_landing_script(html: str) -> str:
    start = html.index("<body")
    return html[start : html.index('<script src="/landing.js')]


def _site_links(html: str) -> list[tuple[str, str]]:
    """(the `<a>` tag, its href) for every link to a path of the site."""

    links = []
    for tag in re.findall(r"<a\b[^>]*>", html):
        href = re.search(r'(?<![\w-])href="([^"]*)"', tag)
        if href and href.group(1).startswith("/"):
            links.append((tag, href.group(1)))
    return links


def _graph(html: str) -> dict:
    match = re.search(r'<script type="application/ld\+json" data-build="landing-graph">(.*?)</script>', html, re.S)
    assert match, "the build fills the structured-data placeholder"
    return json.loads(match.group(1))


def _dialog(html: str) -> str:
    start = html.index('<dialog class="auth-dialog lead-dialog" id="leadDialog"')
    return html[start : html.index("</dialog>", start)]


@pytest.fixture(scope="module")
def artifact(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("frontend")
    build_frontend("https://api.example.test", out, site_url="https://site.example.test")
    return out


# --- the artifact ------------------------------------------------------------


def test_the_landing_and_policy_pages_are_rows_of_the_pages_table() -> None:
    sources = {page.source: page for page in PAGES}
    assert LANDING_PAGE in sources and POLICY_PAGE in sources
    for source, _path, _prefix in PUBLIC_PAGES:
        page = sources[source]
        assert page.english == f"en/{source}", "both public pages have an English edition"
        assert page.assets == ("styles.css", "landing.css", "landing.js")
        assert page.dictionary == LANDING_DICTIONARY
    assert sources[LANDING_PAGE].graph and not sources[POLICY_PAGE].graph and not sources[BOT_PAGE].graph
    for name in (LANDING_PAGE, POLICY_PAGE, BOT_PAGE, "landing.css", "landing.js", "og-business.png", "llms.txt"):
        assert name in STATIC_ASSETS, name
    assert LANDING_DICTIONARY not in STATIC_ASSETS, "the dictionary is for the build, not for the visitor"


def test_the_artifact_carries_every_page_with_the_site_url_and_stamps(artifact: Path) -> None:
    editions = (LANDING_PAGE, f"en/{LANDING_PAGE}", POLICY_PAGE, f"en/{POLICY_PAGE}", BOT_PAGE, f"en/{BOT_PAGE}")
    for name in (*editions, "landing.css", "landing.js", "og-business.png", "llms.txt"):
        assert (artifact / name).exists(), name
    css_hash = fe.sha256_prefix((artifact / "landing.css").read_bytes())
    js_hash = fe.sha256_prefix((artifact / "landing.js").read_bytes())
    for name in editions:
        html = _text(artifact / name)
        assert f'href="/landing.css?v={css_hash}"' in html, name
        assert f'src="/landing.js?v={js_hash}"' in html, name
        assert "https://ainewsdesk.ru" not in html, name
        assert "/app.js" not in html and "/i18n.js" not in html, name
    for source, path, _prefix in PUBLIC_PAGES:
        for name in (source, f"en/{source}"):
            html = _text(artifact / name)
            assert f'hreflang="ru" href="https://site.example.test/{path}"' in html, name
            assert f'hreflang="en" href="https://site.example.test/en/{path}"' in html, name
            assert f'hreflang="x-default" href="https://site.example.test/{path}"' in html, name
    assert 'rel="canonical" href="https://site.example.test/business/"' in _text(artifact / LANDING_PAGE)
    assert "https://site.example.test/" in _text(artifact / "llms.txt")
    assert "https://site.example.test/en/privacy/" in _text(artifact / "llms.txt")
    sitemap = _text(artifact / "sitemap.xml")
    for path in ("business/", "en/business/", "privacy/", "en/privacy/", "bot/", "en/bot/"):
        assert f"<loc>https://site.example.test/{path}</loc>" in sitemap, path
    assert "https://site.example.test/en/bot/" in _text(artifact / "llms.txt")


def test_the_runtime_config_carries_no_intake_switch(tmp_path: Path) -> None:
    """The pages ask the service on every load (`GET /api/public/landing`), so
    the service's answer -- the page switch and `LEADS_ENABLED` -- is the only
    switch of the form. A second one in the build hid a working form behind a
    default nobody had turned (2026-09-25)."""

    build_frontend("https://api.example.test", tmp_path)
    assert "leadsEnabled" not in _text(tmp_path / "runtime-config.js")
    assert "leads_enabled" not in inspect.signature(build_frontend).parameters
    assert "--leads-enabled" not in _text(ROOT / "scripts" / "build_frontend.py")
    assert "leadsEnabled" not in _text(SCRIPT)


def test_no_build_ships_a_policy_without_the_operators_contact(tmp_path: Path, monkeypatch) -> None:
    """A form that collects personal data has to say who collects them and how to
    reach them. The owner decided (2026-09-25) that the policy names a private
    individual without a name, so the contact address is what the build insists
    on -- every build, since the form is on whenever the service says so."""

    static = tmp_path / "static"
    shutil.copytree(STATIC, static)
    policy = static / POLICY_PAGE
    monkeypatch.setattr(build_module, "STATIC_DIR", static)

    policy.write_bytes(_text(POLICY).replace(CONTACT_EMAIL, "someone@example.test").encode("utf-8"))
    with pytest.raises(ValueError, match="contact"):
        build_frontend("https://api.example.test", tmp_path / "no-contact")

    policy.write_bytes((_text(POLICY) + f"<!-- {OPERATOR_PLACEHOLDER} -->\n").encode("utf-8"))
    with pytest.raises(ValueError, match="placeholder"):
        build_frontend("https://api.example.test", tmp_path / "placeholder")


# --- the English editions ----------------------------------------------------


@pytest.mark.parametrize(("source", "path", "prefix"), PUBLIC_PAGES)
def test_the_english_edition_is_english_before_any_script_runs(artifact: Path, source: str, path: str, prefix: str) -> None:
    english = _text(artifact / f"en/{source}")
    en = load_dictionary("en", STATIC / LANDING_DICTIONARY)
    head = english[: english.index("<body")]
    assert '<html lang="en">' in english
    assert f'rel="canonical" href="https://site.example.test/en/{path}"' in english
    assert f'<meta property="og:url" content="https://site.example.test/en/{path}" />' in english
    assert '<meta property="og:locale" content="en_US" />' in english
    assert 'href="/en/site.webmanifest"' in english
    assert f"<title>{en[f'{prefix}.meta.title']}</title>" in english
    assert not CYRILLIC.search(re.sub(r"<script type=\"application/ld\+json\".*?</script>", "", head, flags=re.S)), "Cyrillic in the English head"
    assert not CYRILLIC.search(_body_before_landing_script(english)), "Cyrillic in the English body"
    assert fe.cyrillic_i18n_nodes(_body_before_landing_script(english)) == 0


@pytest.mark.parametrize(("source", "path", "prefix"), PUBLIC_PAGES)
def test_the_links_of_an_edition_lead_to_pages_of_its_language(artifact: Path, source: str, path: str, prefix: str) -> None:
    """A reader of `/en/privacy/` who follows «News feed» lands on `/en/`, not on
    the Russian showcase. Only the language switch names both editions."""

    for name, english in ((source, False), (f"en/{source}", True)):
        links = _site_links(_text(artifact / name))
        switch = [href for tag, href in links if "lang-btn" in tag]
        assert switch == [f"/{path}", f"/en/{path}"], (name, switch)
        for tag, href in links:
            if "lang-btn" in tag:
                continue
            assert href.startswith("/en/") is english, (name, href)


def test_every_site_link_of_the_sources_is_marked_to_follow_the_language() -> None:
    for page in (LANDING, POLICY, BOT):
        for tag, href in _site_links(_text(page)):
            if "lang-btn" in tag:
                assert "data-localized-href" not in tag and "hreflang=" in tag, tag
                continue
            assert "data-localized-href" in tag, (page.name, href)


def test_the_structured_data_is_generated_from_the_dictionary(artifact: Path) -> None:
    ru = load_dictionary("ru", STATIC / LANDING_DICTIONARY)
    en = load_dictionary("en", STATIC / LANDING_DICTIONARY)
    for name, table, language, path in (
        (LANDING_PAGE, ru, "ru-RU", "business/"),
        (f"en/{LANDING_PAGE}", en, "en-GB", "en/business/"),
    ):
        html = _text(artifact / name)
        graph = _graph(html)
        assert graph["@context"] == "https://schema.org"
        nodes = {node["@type"]: node for node in graph["@graph"]}
        assert set(nodes) >= {"Organization", "WebPage", "Service", "FAQPage", "BreadcrumbList"}
        assert nodes["Organization"]["@id"] == "https://site.example.test/#organization"
        assert nodes["WebPage"]["inLanguage"] == language
        assert nodes["WebPage"]["name"] == table["landing.meta.title"]
        assert nodes["Service"]["provider"] == {"@id": "https://site.example.test/#organization"}
        assert nodes["Service"]["offers"]["availability"] == "https://schema.org/PreOrder"
        # The offer's address is the call to action, which opens the form.
        assert nodes["Service"]["offers"]["url"] == f"https://site.example.test/{path}#lead"
        assert "price" not in json.dumps(nodes["Service"])
        questions = nodes["FAQPage"]["mainEntity"]
        assert len(questions) == 8
        for index, question in enumerate(questions, start=1):
            assert question["name"] == table[f"landing.faq.q{index}"]
            assert question["acceptedAnswer"]["text"] == table[f"landing.faq.a{index}"]
            # The visible text and the structured text are the same text.
            assert f'>{table[f"landing.faq.q{index}"]}<' in html
        if language == "en-GB":
            assert not CYRILLIC.search(json.dumps(graph, ensure_ascii=False))


# --- the dictionary and the markup -------------------------------------------


def test_every_translatable_node_is_a_leaf_with_its_russian_text_in_the_dictionary() -> None:
    ru = load_dictionary("ru", STATIC / LANDING_DICTIONARY)
    en = load_dictionary("en", STATIC / LANDING_DICTIONARY)
    assert set(ru) == set(en), sorted(set(ru) ^ set(en))
    used: set[str] = set()
    for page in (LANDING, POLICY, BOT):
        html = _text(page)
        elements = _i18n_elements(html)
        assert elements, f"{page.name} carries translatable text"
        for key, inner in elements:
            assert "<" not in inner, f"{key}: a data-i18n element holds text only"
            assert key in ru, key
            assert inner.strip() == ru[key], key
            used.add(key)
        for attribute in ("data-i18n-aria", "data-i18n-alt", "data-i18n-placeholder"):
            for key in re.findall(rf'{attribute}="([^"]+)"', html):
                assert key in ru, (attribute, key)
                used.add(key)
    for key in ("landing.meta.title", "landing.meta.description", "landing.meta.ogImageAlt", "landing.def.text"):
        assert key in ru, key
    for prefix in ("privacy", "bot"):
        for key in (f"{prefix}.meta.title", f"{prefix}.meta.description", f"{prefix}.meta.ogImageAlt"):
            assert key in ru, key
    for index in range(1, 9):
        assert f"landing.faq.q{index}" in ru and f"landing.faq.a{index}" in ru
    for state in ("sent", "failed", "throttled", "offline", "disabled"):
        assert f"landing.form.status.{state}" in ru
    for field in FORM_FIELDS:
        assert f"landing.form.error.{field}" in ru
    # The head and the structured data read the rest; nothing else is dead.
    head_only = {key for key in ru if ".meta." in key}
    assert set(ru) - used - head_only == set(), sorted(set(ru) - used - head_only)


def test_the_head_names_the_page_the_dictionary_names() -> None:
    ru = load_dictionary("ru", STATIC / LANDING_DICTIONARY)
    for page, prefix in ((LANDING, "landing"), (POLICY, "privacy"), (BOT, "bot")):
        html = _text(page)
        assert f"<title>{ru[f'{prefix}.meta.title']}</title>" in html, page.name
        description = ru[f"{prefix}.meta.description"]
        for attribute in ('name="description"', 'property="og:description"', 'name="twitter:description"'):
            assert f'<meta {attribute} content="{description}" />' in html, (page.name, attribute)
        assert 'clickmap:false' in html and 'webvisor:false' in html
        assert 'mc.yandex.ru/metrika/tag.js?id=112013823' in html
    assert '<script type="application/ld+json" data-build="landing-graph"></script>' in _text(LANDING)


def test_both_pages_carry_the_showcases_language_switch() -> None:
    """The switch of `index.html` (`.lang-btn`, RU/EN), made of links: the two
    editions are two documents, so it works before -- and without -- the script."""

    for page, path in ((LANDING, "business/"), (POLICY, "privacy/"), (BOT, "bot/")):
        html = _text(page)
        group = re.search(r'<div class="lang-switch" role="group"[^>]*>(.*?)</div>', html, re.S)
        assert group, page.name
        assert 'data-i18n-aria="landing.nav.langAria"' in group.group(0)
        links = re.findall(r"<a [^>]*>", group.group(1))
        assert links == [
            f'<a class="lang-btn" href="/{path}" hreflang="ru" lang="ru" data-lang="ru">',
            f'<a class="lang-btn" href="/en/{path}" hreflang="en" lang="en" data-lang="en">',
        ], links
    styles = _text(STYLES)
    assert 'html[lang="ru"] .lang-btn[data-lang="ru"]' in styles
    assert 'html[lang="en"] .lang-btn[data-lang="en"]' in styles
    assert ".lang-link" not in styles


# --- the form, the questions and the policy ------------------------------------


def test_every_call_to_action_opens_the_application_dialog() -> None:
    html = _text(LANDING)
    openers = re.findall(r"<a [^>]*\bdata-lead-open=\"([a-z]+)\"[^>]*>", html)
    # The top bar and the hero open «Оставить заявку», the plans and the foot
    # «Записаться на пилот».
    assert sorted(openers) == ["other", "other", "pilot", "pilot"], openers
    for tag in re.findall(r"<a [^>]*\bdata-lead-open=\"[a-z]+\"[^>]*>", html):
        assert 'href="#lead"' in tag, "without a script the button is a link to the call to action"
    section = html[html.index('<section class="landing-card landing-cta" id="lead"') :]
    section = section[: section.index("</section>")]
    assert "<noscript>" in section and f'href="mailto:{CONTACT_EMAIL}"' in section
    assert "#leadForm" not in html


def test_the_pilot_block_has_one_door_into_the_form() -> None:
    """«Начнём с пилота» carried «Оставить заявку» and «Записаться на пилот»
    side by side: two buttons into the same dialog, and the visitor had to
    choose between them (owner, 2026-09-26). The block is titled by the pilot,
    so its one button is the pilot, filled -- the action of its screen."""

    html = _text(LANDING)
    section = html[html.index('<section class="landing-card landing-cta" id="lead"') :]
    section = section[: section.index("</section>")]
    buttons = re.findall(r"<a [^>]*>", section[: section.index("<noscript>")])
    assert buttons == [
        '<a class="btn landing-primary" href="#lead" data-lead-open="pilot" data-i18n="landing.cta.pilot">'
    ], buttons
    ru = load_dictionary("ru", STATIC / LANDING_DICTIONARY)
    en = load_dictionary("en", STATIC / LANDING_DICTIONARY)
    assert "landing.cta.button" not in ru and "landing.cta.button" not in en
    assert ru["landing.cta.pilot"] == ru["landing.form.titlePilot"] == "Записаться на пилот"
    assert en["landing.cta.pilot"] == en["landing.form.titlePilot"]


def test_the_weekly_digest_link_asks_the_showcase_for_the_latest_digest(artifact: Path) -> None:
    """«Открыть дайджест недели» names a publication, not a week: `/#digest`
    without `?week=` is the showcase's address of the latest published digest
    (`loadPublicWeek` in `app.js`). A week written into the link would go stale
    the next Sunday; the current week has no digest until its own Sunday."""

    html = _text(LANDING)
    link = re.search(r'<a [^>]*data-i18n="landing.proof.linkDigest"[^>]*>', html).group(0)
    assert 'href="/#digest"' in link and "data-localized-href" in link, link
    english = _text(artifact / f"en/{LANDING_PAGE}")
    link = re.search(r'<a [^>]*data-i18n="landing.proof.linkDigest"[^>]*>', english).group(0)
    assert 'href="/en/#digest"' in link, link


def test_the_proof_block_links_to_the_examples_in_max(artifact: Path) -> None:
    """«Уже работает — посмотрите» shows the site and, after it, two channels
    in MAX the visitor opens to see the posts as a subscriber does (owner,
    2026-09-30). Each card is one link to another site: a new tab, so the offer
    stays open, without `opener` and `Referer`, and a hidden line tells a screen
    reader so; the arrow is decoration. Names and addresses are the same in both
    editions: the English one keeps the links as they are."""

    html = _text(LANDING)
    proof = html[html.index('<section class="landing-card" id="proof"') :]
    proof = proof[: proof.index("</section>")]
    assert proof.index('data-i18n="landing.proof.linkDigest"') < proof.index('<div class="landing-channels">')
    block = proof[proof.index('<div class="landing-channels">') :]
    assert '<h3 data-i18n="landing.proof.channelsTitle">Примеры публикаций в MAX</h3>' in block
    cards = re.findall(r'<a class="landing-channel" ([^>]*)>(.*?)</a>', block, re.S)
    assert [re.search(r'href="([^"]+)"', attrs).group(1) for attrs, _ in cards] == [url for _, url in MAX_CHANNELS]
    for (attrs, inner), (name, url) in zip(cards, MAX_CHANNELS):
        assert 'target="_blank"' in attrs and 'rel="noopener noreferrer"' in attrs, url
        assert "aria-label" not in attrs, "the visible name is the name of the link"
        assert f'<span class="landing-channel-name">{name}</span>' in inner
        address = re.search(r'<span class="landing-channel-address">(.*?)</span>', inner).group(1)
        assert address.replace("<wbr />", "") == url.removeprefix("https://")
        assert '<span class="landing-channel-hint" data-i18n="landing.proof.channelNewTab">' in inner
        assert re.search(r'<svg class="landing-channel-icon"[^>]*aria-hidden="true"', inner)
    english = _text(artifact / f"en/{LANDING_PAGE}")
    for _name, url in MAX_CHANNELS:
        assert english.count(f'href="{url}"') == 1, url
    assert ">(opens in a new tab)<" in english and ">Examples of posts in MAX<" in english
    llms = _text(STATIC / "llms.txt")
    assert all(url in llms for _name, url in MAX_CHANNELS)
    # The card is the target, and the hint is heard, not seen.
    styles = _text(STYLES)
    assert re.search(r"\.landing-channel \{[^}]*min-height: 72px", styles)
    assert re.search(r"\.landing-channel-hint \{[^}]*clip-path: inset\(50%\)", styles)


def test_the_organization_names_its_channel_in_max(artifact: Path) -> None:
    """The service's own channel is its profile in MAX: `sameAs` of the
    organization, and the first example of the page -- one address. The second
    example is another channel, not the organization."""

    for name in (LANDING_PAGE, f"en/{LANDING_PAGE}"):
        nodes = {node["@type"]: node for node in _graph(_text(artifact / name))["@graph"]}
        assert nodes["Organization"]["sameAs"] == [MAX_CHANNEL_URL], name
    first = re.search(r'<a class="landing-channel" href="([^"]+)"', _text(LANDING)).group(1)
    assert first == MAX_CHANNEL_URL == MAX_CHANNELS[0][1]


def test_the_form_is_built_as_the_threat_model_says() -> None:
    html = _text(LANDING)
    dialog = _dialog(html)
    assert 'aria-labelledby="leadDialogTitle"' in dialog
    for title in ("leadTitleOther", "leadTitlePilot"):
        assert f'id="{title}"' in dialog, title
    assert re.search(r'<span id="leadTitlePilot" hidden', dialog), "the «other» title shows until a button says otherwise"
    assert 'id="leadCloseBtn"' in dialog and 'data-i18n-aria="landing.form.close"' in dialog
    form = dialog[dialog.index('<form id="leadForm"') : dialog.index("</form>")]
    policy = _text(POLICY)
    consent_version = re.search(r'data-consent-version="(\d{4}-\d{2}-\d{2})"', form).group(1)
    assert f'data-policy-version="{consent_version}"' in policy
    assert "novalidate" in form
    # Four fields: first name and e-mail required, last name and phone not.
    for field, required in (("first_name", True), ("last_name", False), ("email", True), ("phone", False)):
        tag = re.search(rf'<input[^>]*name="{field}"[^>]*>', form)
        assert tag, field
        assert (" required" in tag.group(0)) is required, field
    for gone in ("company", "message"):
        assert f'name="{gone}"' not in form, gone
    assert "<select" not in form and "<textarea" not in form and "<details" not in form
    assert re.search(r'<input type="hidden" name="interest" value="other" />', form)
    consent = re.search(r'<input[^>]*name="consent"[^>]*>', form).group(0)
    assert 'type="checkbox"' in consent and "checked" not in consent
    honeypot = re.search(r'<input[^>]*name="website"[^>]*>', form).group(0)
    assert 'tabindex="-1"' in honeypot and 'autocomplete="off"' in honeypot and 'aria-hidden="true"' in honeypot
    for state in ("Sent", "Failed", "Throttled", "Offline", "Disabled"):
        assert re.search(rf'<p[^>]*id="leadStatus{state}"[^>]*\bhidden\b', form), state
    for field in FORM_FIELDS:
        assert re.search(rf'<p[^>]*id="leadError-{field}"[^>]*\bhidden\b', form), field
    assert 'aria-live="polite"' in form
    assert re.search(r'<button[^>]*id="leadDoneBtn"[^>]*\bhidden\b[^>]*aria-describedby="leadStatusSent"', form)
    assert re.search(r'id="leadFallback"[^>]*\bhidden\b|\bhidden\b[^>]*id="leadFallback"', dialog)
    assert f"mailto:{CONTACT_EMAIL}" in dialog


def test_the_questions_fold_into_disclosures() -> None:
    html = _text(LANDING)
    faq = html[html.index('<section class="landing-card" id="faq"') :]
    faq = faq[: faq.index("</section>")]
    items = re.findall(r'<details class="landing-faq-item">(.*?)</details>', faq, re.S)
    assert len(items) == 8
    for index, item in enumerate(items, start=1):
        summary = re.search(r"<summary>(.*?)</summary>", item, re.S).group(1)
        assert f'data-i18n="landing.faq.q{index}"' in summary, "the question is the control"
        assert 'aria-hidden="true"' in summary, "the chevron is decoration"
        answer = item[item.index("</summary>") :]
        assert f'<p class="landing-faq-answer" data-i18n="landing.faq.a{index}">' in answer
    assert "<details class=\"landing-faq-item\" open" not in faq, "every answer starts folded"
    styles = _text(STYLES)
    assert ".landing-faq-item[open] .landing-faq-chevron" in styles
    assert "summary::-webkit-details-marker" in styles


def test_the_script_never_writes_markup_and_treats_a_missing_intake_as_off() -> None:
    script = _text(SCRIPT)
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in script, forbidden
    assert "/api/public/leads" in script
    assert "credentials" in script and '"omit"' in script or "'omit'" in script
    assert "Retry-After" in script
    assert "404" in script and "405" in script
    assert "ainewsdesk.leadDraft" in script and "ainewsdesk.cookieNotice" in script
    assert "lead_submitted" in script and "lead_failed" in script and "lead_cta_click" in script
    assert "typeof ym" in script
    # The dialog: every button that names an interest opens it, modal where the
    # browser can; the draft keeps the four fields and nothing else.
    assert "[data-lead-open]" in script and "showModal" in script
    assert 'var DRAFT_FIELDS = ["first_name", "last_name", "email", "phone"];' in script
    # One choice of language for the whole site: the showcase's key.
    assert '"ainewsdesk.language"' in script and '"ainewsdesk.language"' in fe.app_js()


def test_the_stylesheet_keeps_the_cookie_notice_in_flow_and_hidden_means_hidden() -> None:
    styles = _text(STYLES)
    notice = styles[styles.index(".cookie-notice") :]
    notice = notice[: notice.index("}")]
    assert "position: fixed" not in notice and "position: sticky" not in notice
    assert re.search(r"\[hidden\]\s*\{[^}]*display:\s*none", styles)
    # A closed dialog is not drawn even where the element is unknown.
    assert re.search(r"\.lead-dialog:not\(\[open\]\)\s*\{\s*display:\s*none", styles)
    assert "--md-sys-color" in styles


def test_the_page_promises_only_what_the_service_does() -> None:
    html = _text(LANDING)
    body = _body_before_landing_script(html)
    lowered = body.lower()
    for marker in FORBIDDEN:
        assert marker.lower() not in lowered, marker
    for channel in ("Telegram", "Дзен"):
        for match in re.finditer(rf"<([a-z][a-z0-9]*)\b[^>]*>([^<]*{channel}[^<]*)</\1>", body):
            assert "по запросу" in match.group(2), match.group(2)
    assert not re.search(r"\d[\d\s]*(₽|руб)", body), "no prices on the page"


def test_the_policy_page_names_the_operator_and_where_the_data_goes(artifact: Path) -> None:
    policy = _text(POLICY)
    assert "TODO" not in policy and "{{" not in policy
    # A private individual, deliberately without a name (owner, 2026-09-25).
    assert OPERATOR_PLACEHOLDER not in policy and 'id="operatorName"' not in policy
    assert "физическое лицо" in policy
    assert policy.count(f'href="mailto:{CONTACT_EMAIL}"') == 2, "the operator's section and the rights section"
    assert "История редакций" in policy
    for term in ("152-ФЗ", "Метрик", "Google Fonts", "Yandex Cloud", "REG.RU"):
        assert term in policy, term
    # The form's fields, as the form has them.
    assert "имя и электронная почта (обязательно), фамилия и телефон (по желанию)" in policy
    # The contact is a Gmail box, so correspondence about an application leaves
    # Russia: the policy says so, in both editions, rather than promising the
    # data stays in the country.
    assert "Gmail" in policy and "Google LLC" in policy
    assert "трансграничн" in policy
    english = _text(artifact / f"en/{POLICY_PAGE}")
    assert "Gmail" in english and "cross-border" in english and "152-FZ" in english
    assert english.count(f'href="mailto:{CONTACT_EMAIL}"') == 2
    # Two editions of one text: which one prevails is said in both.
    assert "при расхождении текстов действует русская редакция" in policy
    assert "the Russian version prevails" in english
    assert 'id="summary-en"' not in policy, "the English edition replaces the summary"


def _policy_section(html: str, section_id: str) -> str:
    start = html.index(f'<section class="policy-card" id="{section_id}"')
    return html[start : html.index("</section>", start)]


def test_the_policy_says_what_the_models_and_the_search_receive(artifact: Path) -> None:
    """Section 8 answers the client's question «what of mine leaves the
    service, and where to» (the lawyer's question on DeepSeek is open, so the
    text names the transfer rather than its legal basis). Today: the model
    that prepares the post, the cover generator, GNews. The search for news by
    a topic description adds its own list, which says -- without a date --
    that until the launch those transfers do not happen. The transfer to
    DeepSeek is called cross-border, full texts of articles reach no model,
    and the journals and the search data have their terms."""

    checks = (
        (
            POLICY_PAGE,
            load_dictionary("ru", STATIC / LANDING_DICTIONARY),
            (
                "Китая", "трансграничная передача", "хеш", "не длиннее 1200 знаков",
                "Полные тексты статей ни одной модели не передаются",
                "12 месяцев", "90 дней", "14 дней", "72 часа", "не дольше 7 суток",
            ),
            "Пока такой поиск не запущен, этих передач нет.",
            re.compile(r"раздел[еа]? 8\b"),
        ),
        (
            f"en/{POLICY_PAGE}",
            load_dictionary("en", STATIC / LANDING_DICTIONARY),
            (
                "China", "cross-border transfer", "hash", "no more than 1200 characters",
                "The full texts of articles are not passed to any model",
                "12 months", "90 days", "14 days", "72 hours", "no longer than 7 days",
            ),
            "Until that search is launched, these transfers do not take place.",
            re.compile(r"section 8\b"),
        ),
    )
    for name, table, facts, not_yet, reference in checks:
        html = _text(artifact / name)
        section = _policy_section(html, "models")
        for recipient in POLICY_RECIPIENTS:
            assert recipient in section, (name, recipient)
        for fact in facts:
            assert fact in section, (name, fact)
        # The search's list is not in force until the launch, and says so
        # without promising a day.
        assert not_yet in table["privacy.models.searchLead"], name
        assert not re.search(r"\d", table["privacy.models.searchLead"]), name
        assert section.index('data-i18n="privacy.models.searchLead"') < section.index(
            'data-i18n="privacy.models.search.deepseek"'
        )
        # The data, retention, storage and third parties lead the reader to
        # section 8.
        for section_id in ("data", "retention", "storage", "third-parties"):
            assert reference.search(_policy_section(html, section_id)), (name, section_id)
        # The sections are numbered in order, and the numbers the text cites
        # still name the sections it means: 6 storage, 7 third parties.
        numbers = [int(number) for number in re.findall(r'<h2 id="[a-zA-Z]+Title"[^>]*>(\d+)\. ', html)]
        assert numbers == list(range(1, len(numbers) + 1)), (name, numbers)
        assert re.search(r'id="storageTitle"[^>]*>6\. ', html) and re.search(r'id="thirdTitle"[^>]*>7\. ', html)
        assert re.search(r'id="modelsTitle"[^>]*>8\. ', html), name
        for key, value in table.items():
            if key.startswith("privacy."):
                assert not INTERNAL_NAMES.search(value), (name, key)


def test_a_new_edition_of_the_policy_is_dated_everywhere_it_shows() -> None:
    """A change of the text is a new date: the version the form's consent
    carries, the edition line in both languages and the first row of the
    history table (newest first) name the same day."""

    policy = _text(POLICY)
    edition = re.search(r'data-policy-version="(\d{4}-\d{2}-\d{2})"', policy).group(1)
    year, month, day = (int(part) for part in edition.split("-"))
    ru = load_dictionary("ru", STATIC / LANDING_DICTIONARY)
    en = load_dictionary("en", STATIC / LANDING_DICTIONARY)
    assert ru["privacy.version"].startswith(f"Редакция от {day} {MONTHS_RU[month - 1]} {year} года. ")
    assert en["privacy.version"].startswith(f"Version of {day} {MONTHS_EN[month - 1]} {year}. ")
    dates = re.findall(r"<td>(\d{4}-\d{2}-\d{2})</td>", _policy_section(policy, "history"))
    assert dates[0] == edition, dates
    assert dates == sorted(set(dates), reverse=True), "one row per edition, newest first"


def test_the_consent_names_the_fields_and_the_transfer_through_gmail() -> None:
    ru = load_dictionary("ru", STATIC / LANDING_DICTIONARY)
    en = load_dictionary("en", STATIC / LANDING_DICTIONARY)
    assert "(имя, фамилия, электронная почта, телефон)" in ru["landing.form.consent"]
    assert "(first name, last name, e-mail, phone)" in en["landing.form.consent"]
    for table in (ru, en):
        assert "Gmail" in table["landing.form.consent"] and "Google LLC" in table["landing.form.consent"]
        assert "compan" not in table["landing.form.consent"] and "компани" not in table["landing.form.consent"]


def test_every_public_file_carries_the_operators_contact_and_not_the_old_one() -> None:
    graph_source = (ROOT / "scripts" / "build_frontend.py").read_text(encoding="utf-8")
    assert f'CONTACT_EMAIL = "{CONTACT_EMAIL}"' in graph_source
    for path in (LANDING, POLICY, BOT, STATIC / LANDING_DICTIONARY, STATIC / "llms.txt"):
        text = _text(path)
        assert "sales@ainewsdesk.ru" not in text, path.name
        assert CONTACT_EMAIL in text, path.name


def test_the_pages_and_the_dictionary_use_lf() -> None:
    for path in (LANDING, POLICY, BOT, SCRIPT, STYLES, STATIC / LANDING_DICTIONARY, STATIC / "llms.txt"):
        assert b"\r\n" not in path.read_bytes(), path.name


# --- the language, run -------------------------------------------------------


def _run_language(pathname: str, search: str, hash_: str, stored: str | None) -> dict:
    script = _text(SCRIPT)
    functions = fe.function_body(script, "  function pathLanguage()", "  function setupLanguageSwitch()")
    storage = "null" if stored is None else json.dumps(stored)
    case = f"""
const moves = [];
const window = {{
  location: {{
    pathname: {json.dumps(pathname)}, search: {json.dumps(search)}, hash: {json.dumps(hash_)},
    replace: (address) => moves.push(address),
  }},
  localStorage: {{ getItem: () => {storage} }},
}};
const LANGUAGE_KEY = "ainewsdesk.language";
{functions}
const left = followPreferredLanguage();
console.log(JSON.stringify({{
  current: pathLanguage(),
  preferred: preferredLanguage(),
  ru: editionAddress("ru"),
  en: editionAddress("en"),
  left,
  moves,
}}));
"""
    return json.loads(fe.run_node(case))


def test_the_language_is_the_showcases_choice_and_the_address_keeps_the_rest() -> None:
    # The switch leads to the other edition with the query and the anchor,
    # without `lang`: a click is a choice, and it is stored.
    result = _run_language("/business/", "?utm_source=tg&lang=en", "#lead", None)
    assert result["current"] == "ru" and result["preferred"] == "en"
    assert result["ru"] == "/business/?utm_source=tg#lead"
    assert result["en"] == "/en/business/?utm_source=tg#lead"
    # An explicit `?lang` moves the reader with the whole query: on the other
    # edition it holds again, so the stored choice cannot send them back.
    assert result["left"] is True and result["moves"] == ["/en/business/?utm_source=tg&lang=en#lead"]
    held = _run_language("/en/business/", "?utm_source=tg&lang=en", "#lead", "ru")
    assert held["left"] is False and held["moves"] == []
    # The stored choice of the showcase, when the address names none.
    stored = _run_language("/privacy/", "?preview=1", "", "en")
    assert stored["current"] == "ru" and stored["preferred"] == "en"
    assert stored["moves"] == ["/en/privacy/?preview=1"]
    assert stored["ru"] == "/privacy/?preview=1" and stored["en"] == "/en/privacy/?preview=1"
    # Nothing chosen: the address decides, nobody moves.
    idle = _run_language("/privacy/", "", "", None)
    assert idle["preferred"] is None and idle["left"] is False and idle["moves"] == []
    # The API origin serves the Russian source under `/en/` (`app/api/web.py`):
    # compared by address, the page does not send itself to itself.
    local = _run_language("/en/business/", "", "", "en")
    assert local["left"] is False
