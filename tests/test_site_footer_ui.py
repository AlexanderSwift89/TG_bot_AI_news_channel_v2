"""The showcase points to the offer and the policy, and tells about cookies.

`presale-landing-leads-v1`, D11: one notice across the site closes R-53
(Metrika without a word to the visitor), and the footer of `/` is where a
reader finds `/business/` and `/privacy/`. The `WebSite` node of the showcase
names the organization the landing describes, so the two pages are one entity
for a crawler.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from tests import _frontend as fe

sys.path.insert(0, str(fe.ROOT / "scripts"))
from build_frontend import build_frontend  # noqa: E402


def test_the_footer_links_to_the_offer_and_the_policy() -> None:
    html = fe.index()
    footer = html[html.index('<footer class="site-footer">') : html.index("</footer>")]
    # Hidden in the markup: shown only when the service says the page is on
    # (`tests/test_landing_switch_ui.py`). Both lead to the edition of the
    # reader's language (`test_the_links_follow_the_language`).
    assert (
        '<a href="/business/" id="footerBusinessLink" data-localized-href hidden data-i18n="footer.business">Для бизнеса</a>'
        in footer
    )
    assert '<a href="/privacy/" data-localized-href data-i18n="footer.privacy">Политика конфиденциальности</a>' in footer
    assert 'id="openSignInBtn"' in footer, "the editorial sign-in stays where it was"


def test_the_top_bar_leads_to_the_offer_from_the_first_screen(tmp_path: Path) -> None:
    """The footer is a week of posts away -- ten screens and more on a phone --
    so a visitor who came to see the service never met the offer (owner,
    2026-09-26). The top bar is the one block every screen of the showcase
    carries, sticky on a desktop: «Для бизнеса» stands there, between the chip
    of the feed and the language, as a link to a page of the same site."""

    html = fe.index()
    bar = html[html.index('<header class="topbar">') : html.index("</header>")]
    match = re.search(r'<a class="topbar-business" id="topbarBusinessLink"[^>]*>', bar)
    assert match, "the way to the offer is in the top bar"
    tag = match.group(0)
    assert tag == '<a class="topbar-business" id="topbarBusinessLink" href="/business/" data-localized-href hidden>', tag
    assert bar.index('class="chip"') < match.start() < bar.index('id="langSwitch"')
    inner = bar[match.end() : bar.index("</a>", match.end())]
    # The visible words are the name (WCAG 2.5.3): no `aria-label` over them,
    # and the arrow is decoration.
    assert '<span data-i18n="nav.business">Для бизнеса</span>' in inner
    assert re.search(r'<svg class="topbar-business-icon"[^>]*aria-hidden="true"', inner)
    assert "aria-label" not in tag

    build_frontend("https://api.example.test", tmp_path)
    english = (tmp_path / "en/index.html").read_text(encoding="utf-8")
    assert '<a class="topbar-business" id="topbarBusinessLink" href="/en/business/" data-localized-href hidden>' in english
    assert '<span data-i18n="nav.business">For business</span>' in english


def test_the_top_bar_link_is_styled_as_the_accent_and_stays_out_of_the_console() -> None:
    """A tonal pill in the blue of the offer's highlighted column: the one
    coloured control of the bar, 44 px whole like every target of the public
    pages. The console's bar holds the session and has no reader for the offer."""

    styles = fe.styles()
    rule = re.search(r"^\.topbar-business \{([^}]*)\}", styles, re.M).group(1)
    assert "var(--md-sys-color-primary-container)" in rule
    assert "var(--md-sys-color-on-primary-container)" in rule
    assert "min-height: 44px" in rule
    assert re.search(r"\.topbar\.is-moderator \.topbar-business\s*\{\s*display:\s*none", styles)


def test_the_cookie_notice_is_a_block_that_the_button_dismisses() -> None:
    html = fe.index()
    notice = re.search(r'<aside class="cookie-notice" id="cookieNotice"[^>]*>(.*?)</aside>', html, re.S)
    assert notice, "the notice sits in the document"
    assert "hidden" not in notice.group(0).split(">")[0], "visible until dismissed"
    assert 'href="/privacy/" data-localized-href' in notice.group(1)
    assert 'id="cookieNoticeBtn"' in notice.group(1)
    assert html.index('id="cookieNotice"') < html.index('<footer class="site-footer">'), "above the footer, in flow"

    script = fe.script()
    assert '"ainewsdesk.cookieNotice"' in script
    assert 'cookieNoticeBtn.addEventListener("click", dismissCookieNotice)' in script

    styles = fe.styles()
    rule = styles[styles.index(".cookie-notice {") :]
    rule = rule[: rule.index("}")]
    assert "position: fixed" not in rule and "position: sticky" not in rule


def test_the_website_node_names_its_publisher(tmp_path: Path) -> None:
    html = fe.index()
    assert '"@id": "https://ainewsdesk.ru/#website"' in html
    assert '"publisher": {"@id": "https://ainewsdesk.ru/#organization"}' in html
    build_frontend("https://api.example.test", tmp_path, site_url="https://site.example.test")
    for document in ("index.html", "en/index.html"):
        built = (tmp_path / document).read_text(encoding="utf-8")
        assert '"@id": "https://site.example.test/#website"' in built, document
        assert '"publisher": {"@id": "https://site.example.test/#organization"}' in built, document
    english = (tmp_path / "en/index.html").read_text(encoding="utf-8")
    assert 'data-i18n="footer.business">For business<' in english
    assert 'data-i18n="cookie.accept">Got it<' in english
    # Before the script runs, `/en/` already leads to the English offer and policy.
    assert '<a href="/en/privacy/" data-localized-href data-i18n="footer.privacy">' in english
    assert '<a class="cookie-notice-link" href="/en/privacy/" data-localized-href' in english


def test_the_links_follow_the_language() -> None:
    """`localizeLinks` runs on every switch: English leads to `/en/…`, Russian
    back to `/…`, the query and the anchor stay (`?preview=1` of the console)."""

    script = fe.script()
    body = fe.function_body(script, "function localizedPath(href, language)", "function setLanguage(language, options)")
    set_language = fe.function_body(script, "function setLanguage(language, options)", "const runtimeConfig")
    assert "localizeLinks(next);" in set_language
    case = body + """
console.log(JSON.stringify([
  localizedPath("/business/", "en"),
  localizedPath("/en/business/", "ru"),
  localizedPath("/en/privacy/", "en"),
  localizedPath("/business/?preview=1", "en"),
  localizedPath("/en/business/?preview=1", "ru"),
  localizedPath("/", "en"),
  localizedPath("/en/", "ru"),
]));
"""
    assert json.loads(fe.run_node(case)) == [
        "/en/business/",
        "/business/",
        "/en/privacy/",
        "/en/business/?preview=1",
        "/business/?preview=1",
        "/en/",
        "/",
    ]
