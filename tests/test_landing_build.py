"""The landing page and the policy page in the static artifact (`presale-landing-leads-v1`).

Gates for what a crawler, a visitor and the intake see: the English edition
is English before any script runs, the structured data is generated from the
same dictionary as the visible text, the form carries the consent version the
policy page declares, the honeypot and the analytics are configured as the
threat model says, and the page never promises what the service does not do.
"""

from __future__ import annotations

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
    CONTACT_EMAIL,
    LANDING_DICTIONARY,
    LANDING_PAGE,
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
SCRIPT = STATIC / "landing.js"
STYLES = STATIC / "landing.css"
CYRILLIC = re.compile(r"[А-Яа-яЁё]")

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
FORM_FIELDS = ("name", "email", "company", "phone", "interest", "message", "consent")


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


def _graph(html: str) -> dict:
    match = re.search(r'<script type="application/ld\+json" data-build="landing-graph">(.*?)</script>', html, re.S)
    assert match, "the build fills the structured-data placeholder"
    return json.loads(match.group(1))


@pytest.fixture(scope="module")
def artifact(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("frontend")
    build_frontend("https://api.example.test", out, site_url="https://site.example.test")
    return out


# --- the artifact ------------------------------------------------------------


def test_the_landing_and_policy_pages_are_rows_of_the_pages_table() -> None:
    sources = {page.source: page for page in PAGES}
    assert LANDING_PAGE in sources and POLICY_PAGE in sources
    landing = sources[LANDING_PAGE]
    assert landing.english == f"en/{LANDING_PAGE}"
    assert landing.assets == ("styles.css", "landing.css", "landing.js")
    assert landing.dictionary == LANDING_DICTIONARY
    assert sources[POLICY_PAGE].english is None
    for name in (LANDING_PAGE, POLICY_PAGE, "landing.css", "landing.js", "og-business.png", "llms.txt"):
        assert name in STATIC_ASSETS, name
    assert LANDING_DICTIONARY not in STATIC_ASSETS, "the dictionary is for the build, not for the visitor"


def test_the_artifact_carries_every_page_with_the_site_url_and_stamps(artifact: Path) -> None:
    for name in (LANDING_PAGE, f"en/{LANDING_PAGE}", POLICY_PAGE, "landing.css", "landing.js", "og-business.png", "llms.txt"):
        assert (artifact / name).exists(), name
    css_hash = fe.sha256_prefix((artifact / "landing.css").read_bytes())
    js_hash = fe.sha256_prefix((artifact / "landing.js").read_bytes())
    for name in (LANDING_PAGE, f"en/{LANDING_PAGE}", POLICY_PAGE):
        html = _text(artifact / name)
        assert f'href="/landing.css?v={css_hash}"' in html, name
        assert f'src="/landing.js?v={js_hash}"' in html, name
        assert "https://ainewsdesk.ru" not in html, name
        assert "/app.js" not in html and "/i18n.js" not in html, name
    landing = _text(artifact / LANDING_PAGE)
    assert 'href="https://site.example.test/business/"' in landing
    assert 'hreflang="en" href="https://site.example.test/en/business/"' in landing
    assert "https://site.example.test/" in _text(artifact / "llms.txt")
    assert "<loc>https://site.example.test/business/</loc>" in _text(artifact / "sitemap.xml")
    assert "<loc>https://site.example.test/en/business/</loc>" in _text(artifact / "sitemap.xml")
    assert "<loc>https://site.example.test/privacy/</loc>" in _text(artifact / "sitemap.xml")


def test_the_runtime_config_carries_the_intake_switch(tmp_path: Path) -> None:
    build_frontend("https://api.example.test", tmp_path)
    assert '"leadsEnabled": false' in _text(tmp_path / "runtime-config.js")
    build_frontend("https://api.example.test", tmp_path / "on", leads_enabled=True)
    assert '"leadsEnabled": true' in _text(tmp_path / "on" / "runtime-config.js")


def test_the_intake_cannot_be_switched_on_without_the_operators_contact(tmp_path: Path, monkeypatch) -> None:
    """A form that collects personal data has to say who collects them and how to
    reach them. The owner decided (2026-09-25) that the policy names a private
    individual without a name, so the contact address is what the build insists on."""

    static = tmp_path / "static"
    shutil.copytree(STATIC, static)
    policy = static / POLICY_PAGE
    monkeypatch.setattr(build_module, "STATIC_DIR", static)

    policy.write_bytes(_text(POLICY).replace(CONTACT_EMAIL, "someone@example.test").encode("utf-8"))
    with pytest.raises(ValueError, match="contact"):
        build_frontend("https://api.example.test", tmp_path / "no-contact", leads_enabled=True)

    policy.write_bytes((_text(POLICY) + f"<!-- {OPERATOR_PLACEHOLDER} -->\n").encode("utf-8"))
    with pytest.raises(ValueError, match="placeholder"):
        build_frontend("https://api.example.test", tmp_path / "placeholder", leads_enabled=True)

    # Off, the switch asks nothing of the policy: the page ships with the mailbox.
    build_frontend("https://api.example.test", tmp_path / "off")


# --- the English edition -----------------------------------------------------


def test_the_english_edition_is_english_before_any_script_runs(artifact: Path) -> None:
    english = _text(artifact / f"en/{LANDING_PAGE}")
    head = english[: english.index("<body")]
    assert '<html lang="en">' in english
    assert 'rel="canonical" href="https://site.example.test/en/business/"' in english
    assert '<meta property="og:locale" content="en_US" />' in english
    assert 'href="/en/site.webmanifest"' in english
    assert not CYRILLIC.search(re.sub(r"<script type=\"application/ld\+json\".*?</script>", "", head, flags=re.S)), "Cyrillic in the English head"
    assert not CYRILLIC.search(_body_before_landing_script(english)), "Cyrillic in the English body"
    assert fe.cyrillic_i18n_nodes(_body_before_landing_script(english)) == 0


def test_the_structured_data_is_generated_from_the_dictionary(artifact: Path) -> None:
    ru = load_dictionary("ru", STATIC / LANDING_DICTIONARY)
    en = load_dictionary("en", STATIC / LANDING_DICTIONARY)
    for name, table, language in ((LANDING_PAGE, ru, "ru-RU"), (f"en/{LANDING_PAGE}", en, "en-GB")):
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
    html = _text(LANDING)
    ru = load_dictionary("ru", STATIC / LANDING_DICTIONARY)
    en = load_dictionary("en", STATIC / LANDING_DICTIONARY)
    assert set(ru) == set(en), sorted(set(ru) ^ set(en))
    elements = _i18n_elements(html)
    assert elements, "the landing carries translatable text"
    for key, inner in elements:
        assert "<" not in inner, f"{key}: a data-i18n element holds text only"
        assert key in ru, key
        assert inner.strip() == ru[key], key
    for attribute in ("data-i18n-aria", "data-i18n-alt", "data-i18n-placeholder"):
        for key in re.findall(rf'{attribute}="([^"]+)"', html):
            assert key in ru, (attribute, key)
    for key in ("landing.meta.title", "landing.meta.description", "landing.meta.ogImageAlt", "landing.def.text"):
        assert key in ru, key
    for index in range(1, 9):
        assert f"landing.faq.q{index}" in ru and f"landing.faq.a{index}" in ru
    for state in ("sent", "failed", "throttled", "offline", "disabled"):
        assert f"landing.form.status.{state}" in ru
    for field in FORM_FIELDS:
        assert f"landing.form.error.{field}" in ru


def test_the_head_names_the_page_the_dictionary_names() -> None:
    html = _text(LANDING)
    ru = load_dictionary("ru", STATIC / LANDING_DICTIONARY)
    assert f"<title>{ru['landing.meta.title']}</title>" in html
    assert f'<meta name="description" content="{ru["landing.meta.description"]}" />' in html
    assert '<script type="application/ld+json" data-build="landing-graph"></script>' in html
    assert 'clickmap:false' in html and 'webvisor:false' in html
    assert 'mc.yandex.ru/metrika/tag.js?id=112013823' in html


# --- the form and the policy --------------------------------------------------


def test_the_form_is_built_as_the_threat_model_says() -> None:
    html = _text(LANDING)
    form = html[html.index('<form id="leadForm"') : html.index("</form>")]
    policy = _text(POLICY)
    consent_version = re.search(r'data-consent-version="(\d{4}-\d{2}-\d{2})"', form).group(1)
    assert f'data-policy-version="{consent_version}"' in policy
    consent = re.search(r'<input[^>]*name="consent"[^>]*>', form).group(0)
    assert 'type="checkbox"' in consent and "checked" not in consent
    honeypot = re.search(r'<input[^>]*name="website"[^>]*>', form).group(0)
    assert 'tabindex="-1"' in honeypot and 'autocomplete="off"' in honeypot and 'aria-hidden="true"' in honeypot
    for field in ("name", "email", "interest", "company", "phone", "message"):
        assert re.search(rf'name="{field}"', form), field
    for state in ("Sent", "Failed", "Throttled", "Offline", "Disabled"):
        assert f'id="leadStatus{state}"' in html and re.search(rf'<p[^>]*id="leadStatus{state}"[^>]*\bhidden\b', html), state
    for field in FORM_FIELDS:
        assert re.search(rf'<p[^>]*id="leadError-{field}"[^>]*\bhidden\b', html), field
    assert 'aria-live="polite"' in html
    assert re.search(r'id="leadFallback"[^>]*\bhidden\b|\bhidden\b[^>]*id="leadFallback"', html)
    assert "<noscript>" in form or "<noscript>" in html[html.index('<form id="leadForm"') :]
    assert f"mailto:{CONTACT_EMAIL}" in html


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


def test_the_stylesheet_keeps_the_cookie_notice_in_flow_and_hidden_means_hidden() -> None:
    styles = _text(STYLES)
    notice = styles[styles.index(".cookie-notice") :]
    notice = notice[: notice.index("}")]
    assert "position: fixed" not in notice and "position: sticky" not in notice
    assert re.search(r"\[hidden\]\s*\{[^}]*display:\s*none", styles)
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


def test_the_policy_page_names_the_operator_and_where_the_data_goes() -> None:
    policy = _text(POLICY)
    assert "TODO" not in policy and "{{" not in policy
    # A private individual, deliberately without a name (owner, 2026-09-25).
    assert OPERATOR_PLACEHOLDER not in policy and 'id="operatorName"' not in policy
    assert "физическое лицо" in policy
    assert f'href="mailto:{CONTACT_EMAIL}"' in policy
    assert 'lang="en"' in policy, "an English summary for the English form"
    assert "История редакций" in policy
    for term in ("152-ФЗ", "Метрик", "Google Fonts", "Yandex Cloud", "REG.RU"):
        assert term in policy, term
    # The contact is a Gmail box, so correspondence about an application leaves
    # Russia: the policy says so, in both languages, rather than promising the
    # data stays in the country.
    assert "Gmail" in policy and "Google LLC" in policy
    assert "трансграничн" in policy
    summary = policy[policy.index('id="summary-en"') :]
    assert "Gmail" in summary and "cross-border" in summary
    assert "data-i18n" not in policy, "the policy has no English edition"


def test_the_consent_names_the_transfer_through_gmail() -> None:
    ru = load_dictionary("ru", STATIC / LANDING_DICTIONARY)
    en = load_dictionary("en", STATIC / LANDING_DICTIONARY)
    assert "Gmail" in ru["landing.form.consent"] and "Google LLC" in ru["landing.form.consent"]
    assert "Gmail" in en["landing.form.consent"] and "Google LLC" in en["landing.form.consent"]


def test_every_public_file_carries_the_operators_contact_and_not_the_old_one() -> None:
    graph_source = (ROOT / "scripts" / "build_frontend.py").read_text(encoding="utf-8")
    assert f'CONTACT_EMAIL = "{CONTACT_EMAIL}"' in graph_source
    for path in (LANDING, POLICY, STATIC / LANDING_DICTIONARY, STATIC / "llms.txt"):
        text = _text(path)
        assert "sales@ainewsdesk.ru" not in text, path.name
        assert CONTACT_EMAIL in text, path.name


def test_the_pages_and_the_dictionary_use_lf() -> None:
    for path in (LANDING, POLICY, SCRIPT, STYLES, STATIC / LANDING_DICTIONARY, STATIC / "llms.txt"):
        assert b"\r\n" not in path.read_bytes(), path.name
