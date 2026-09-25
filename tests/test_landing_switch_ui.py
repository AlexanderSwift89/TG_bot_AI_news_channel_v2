"""The switch of the «Для бизнеса» page as the pages and the console see it.

The page asks `GET /api/public/landing` on load: off, a visitor is sent to the
showcase (`location.replace`, so Back does not loop), unless the address carries
`?preview=1` -- the administrator's look at a page that is off, marked with a
banner. Every link that leads to the page is hidden in the markup and shown only
when the service says the page is on. The administrator's switch sits on the
Access tab next to the applications it produces.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from tests import _frontend as fe

ROOT = fe.ROOT
sys.path.insert(0, str(ROOT / "scripts"))
from build_frontend import LANDING_DICTIONARY, LANDING_PAGE, POLICY_PAGE, build_frontend, load_dictionary  # noqa: E402

STATIC = ROOT / "app" / "static"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _admin_card(html: str) -> str:
    start = html.index('id="adminLandingCard"')
    return html[start : html.index("</article>", start)]


# --- the public pages ----------------------------------------------------------


def test_the_landing_asks_the_service_before_it_shows_itself() -> None:
    script = _text(STATIC / "landing.js")
    assert '"/api/public/landing"' in script
    assert "window.location.replace(" in script, "no history entry for the page that is off"
    assert 'has("preview")' in script
    assert "data-landing-page" in script, "only the landing redirects; the policy page stays"
    assert "[data-landing-link]" in script
    assert "leads_enabled" in script
    # An unreachable service leaves the page as it is: the switch is a
    # publication switch, not an access control over public static files.
    assert "AbortController" in script


def test_the_landing_carries_the_gate_marker_and_a_hidden_preview_banner() -> None:
    html = _text(STATIC / LANDING_PAGE)
    assert re.search(r'<main id="main" class="landing-main" data-landing-page>', html)
    banner = re.search(r'<p[^>]*id="landingPreview"[^>]*>', html).group(0)
    assert " hidden" in banner and 'data-i18n="landing.preview.banner"' in banner
    ru = load_dictionary("ru", STATIC / LANDING_DICTIONARY)
    en = load_dictionary("en", STATIC / LANDING_DICTIONARY)
    assert "landing.preview.banner" in ru and "landing.preview.banner" in en


def test_links_to_the_landing_wait_for_the_service(tmp_path: Path) -> None:
    policy = _text(STATIC / POLICY_PAGE)
    assert (
        '<a href="/business/" data-localized-href data-landing-link hidden data-i18n="privacy.footer.business">Для бизнеса</a>'
        in policy
    )

    showcase = fe.index()
    footer = showcase[showcase.index('<footer class="site-footer">') : showcase.index("</footer>")]
    assert (
        '<a href="/business/" id="footerBusinessLink" data-localized-href hidden data-i18n="footer.business">Для бизнеса</a>'
        in footer
    )
    script = fe.script()
    reveal = fe.function_body(script, "async function loadLandingState()", "function applyLandingState(")
    assert '"/api/public/landing"' in reveal

    build_frontend("https://api.example.test", tmp_path)
    english = (tmp_path / "en/index.html").read_text(encoding="utf-8")
    assert (
        '<a href="/en/business/" id="footerBusinessLink" data-localized-href hidden data-i18n="footer.business">For business<'
        in english
    )
    english_policy = (tmp_path / "en" / POLICY_PAGE).read_text(encoding="utf-8")
    assert '<a href="/en/business/" data-localized-href data-landing-link hidden' in english_policy


# --- the console -----------------------------------------------------------------


def test_the_administrator_has_the_switch_on_the_access_tab() -> None:
    html = fe.index()
    assert '<article class="card admin-only hidden" id="adminLandingCard">' in html
    assert html.index('id="adminLandingCard"') < html.index('id="adminLeadsCard"')
    card = _admin_card(html)
    assert re.search(
        r'<label class="md-switch" for="adminLandingSwitch">\s*<input type="checkbox" role="switch" id="adminLandingSwitch" />',
        card,
    ), "a Material switch: the setting acts at once (guide §7.3)"
    assert 'href="/business/?preview=1" data-localized-href' in card and 'target="_blank"' in card
    for element_id in ("adminLandingState", "adminLandingLeads", "adminLandingPreview", "adminLandingLedeTip"):
        assert f'id="{element_id}"' in card, element_id


def test_the_switch_reads_and_writes_through_the_administrators_route() -> None:
    script = fe.script()
    load_security = fe.function_body(script, "async function loadSecurity()", "async function revokeUserSession")
    assert "await loadAdminLanding();" in load_security
    save = fe.function_body(script, "async function saveLandingEnabled(enabled)", "function renderAdminLanding(")
    assert '"/api/admin/landing"' in save and 'method: "PUT"' in save
    assert "JSON.stringify({ enabled })" in save
    load = fe.function_body(script, "async function loadAdminLanding()", "async function saveLandingEnabled(enabled)")
    assert '"/api/admin/landing"' in load
    render = fe.function_body(script, "function renderAdminLanding(", "async function loadLandingState()")
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML"):
        assert forbidden not in render, forbidden


def test_every_label_of_the_switch_is_in_both_dictionaries() -> None:
    html = fe.index()
    script = fe.script()
    i18n = fe.i18n()
    ru = i18n[i18n.index("  ru: {") : i18n.index("  en: {")]
    en = i18n[i18n.index("  en: {") :]
    keys = set(re.findall(r'data-i18n(?:-[a-z]+)?="([^"]+)"', _admin_card(html)))
    keys |= set(re.findall(r'"(adminLanding\.[a-zA-Z]+)"', script))
    assert {"adminLanding.title", "adminLanding.switch", "adminLanding.on", "adminLanding.off"} <= keys
    missing = [key for key in sorted(keys) if f'"{key}"' not in ru or f'"{key}"' not in en]
    assert not missing, missing
