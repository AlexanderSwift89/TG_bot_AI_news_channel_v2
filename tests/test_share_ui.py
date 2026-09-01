from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
INDEX_HTML = ROOT / "app" / "static" / "index.html"


def _index_html() -> str:
    return INDEX_HTML.read_text(encoding="utf-8")


def _function_body(html: str, start_needle: str, end_needle: str) -> str:
    start = html.index(start_needle)
    end = html.index(end_needle, start)
    return html[start:end]


def _require_node() -> str:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not available")
    return node


def _run_node(script: str) -> str:
    """Run `script` from a file rather than through `node -e`.

    The script carries whole slices of `index.html`, translation dictionaries
    included, and a command line has a hard length ceiling -- 32 KiB on Windows.
    Passing it inline made the suite fail with `WinError 206` the moment a
    dictionary grew, which is a property of the harness, not of the code it tests.
    """

    with tempfile.TemporaryDirectory() as workdir:
        entry = Path(workdir) / "case.mjs"
        entry.write_text(script, encoding="utf-8")
        completed = subprocess.run(
            [_require_node(), str(entry)],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
    return completed.stdout


def _share_helpers() -> str:
    return _function_body(
        _index_html(),
        "const WEEK_KEY_PATTERN =",
        "function prefersNativeShare(",
    )


def test_share_i18n_keys_exist_in_both_dictionaries() -> None:
    html = _index_html()
    keys = (
        '"share.label"',
        '"share.aria"',
        '"share.copied"',
        '"share.failed"',
        '"share.missing"',
    )
    russian = html[html.index("ru: {"):html.index("en: {")]
    english = html[html.index("en: {"):html.index("const LANGUAGE_STORAGE_KEY")]
    for key in keys:
        assert key in russian
        assert key in english
    assert '"Поделиться"' in russian
    assert '"Share"' in english
    assert "{title}" in russian
    assert "{title}" in english


def test_archive_cards_get_a_share_button_and_anchor() -> None:
    card = _function_body(
        _index_html(),
        "function createArchiveItem(",
        "function weekArchiveEntries(",
    )
    assert "publicationAnchor(item, isDigest)" in card
    assert "if (anchor) article.id = anchor" in card
    assert 'head.className = "archive-item-head"' in card
    assert "head.append(meta, createShareButton(item, isDigest, heading, weekKey))" in card
    assert "item.public_url" not in card


def test_share_button_is_icon_only() -> None:
    helper = _function_body(
        _index_html(),
        "function createShareButton(",
        "function createArchiveItem(",
    )
    assert "button.title = t(\"share.label\")" in helper
    assert "button.append(icon)" in helper
    assert "label.textContent" not in helper
    assert 't("share.aria"' in helper


def test_share_url_builder_ignores_logical_public_url() -> None:
    helper = _function_body(
        _index_html(),
        "function shareUrlFor(",
        "function prefersNativeShare(",
    )
    assert "public_url" not in helper
    assert 'url.searchParams.set("week", week)' in helper
    assert "publicationAnchor(item, isDigest)" in helper


def test_share_url_uses_locale_path_week_query_and_hash() -> None:
    script = (
        "globalThis.window = {"
        "  location: {"
        '    origin: "https://ainewsdesk.ru",'
        '    protocol: "https:",'
        '    host: "ainewsdesk.ru",'
        '    pathname: "/",'
        '    search: "",'
        "  },"
        "};\n"
        + _share_helpers()
        + """
const post = shareUrlFor(
  { id: 42, public_url: "/news/42" },
  false,
  "2026-08-30",
);
const digest = shareUrlFor(
  { week_key: "2026-08-30", public_url: "/news/digest/2026-08-30" },
  true,
  "2026-08-30",
);
window.location.pathname = "/en/";
const english = shareUrlFor({ id: 7 }, false, "2026-08-23");
console.log(JSON.stringify({ post, digest, english }));
"""
    )
    payload = json.loads(_run_node(script))

    assert payload["post"] == "https://ainewsdesk.ru/?week=2026-08-30#post-42"
    assert payload["digest"] == "https://ainewsdesk.ru/?week=2026-08-30#digest"
    assert payload["english"] == "https://ainewsdesk.ru/en/?week=2026-08-23#post-7"
    assert "/news/" not in payload["post"]
    assert "/news/" not in payload["digest"]


def test_requested_week_key_reads_only_valid_iso_dates() -> None:
    script = (
        "globalThis.window = { location: { search: '' } };\n"
        + _share_helpers()
        + """
function probe(search) {
  window.location = { search };
  return requestedWeekKey();
}
console.log(JSON.stringify({
  ok: probe("?week=2026-08-30&lang=en"),
  invalid: probe("?week=not-a-date"),
  missing: probe(""),
}));
"""
    )
    payload = json.loads(_run_node(script))

    assert payload["ok"] == "2026-08-30"
    assert payload["invalid"] is None
    assert payload["missing"] is None


def test_publication_anchors_do_not_collide_with_desk_login() -> None:
    script = (
        "globalThis.window = { location: { search: '', pathname: '/' } };\n"
        + _share_helpers()
        + """
console.log(JSON.stringify({
  post: publicationAnchor({ id: 12 }, false),
  digest: publicationAnchor({ week_key: "2026-08-30" }, true),
  desk: isReservedHash("#desk"),
  login: isReservedHash("#login"),
  postHash: isReservedHash("#post-12"),
}));
"""
    )
    payload = json.loads(_run_node(script))

    assert payload["post"] == "post-12"
    assert payload["digest"] == "digest"
    assert payload["desk"] is True
    assert payload["login"] is True
    assert payload["postHash"] is False


def test_bootstrap_opens_requested_week_and_applies_the_hash() -> None:
    html = _index_html()
    bootstrap = _function_body(html, "async function bootstrap() {", "bootstrap();")
    week_nav = _function_body(
        html,
        "previousWeekBtn.addEventListener(",
        "async function bootstrap() {",
    )
    load = _function_body(html, "async function loadPublicWeek(", "function renderPublicWeek(")
    render = _function_body(html, "function renderPublicWeek(", "function applyDaySummary(")

    assert "loadPublicWeek(requestedWeekKey(), { applyDeepLink: true })" in bootstrap
    assert 'if (hash === "#desk" || hash === "#login") openAuthDialog()' in bootstrap
    assert "clearPublicationHash()" in week_nav
    assert "options.applyDeepLink" in load
    assert "syncWeekUrl(currentWeekKey)" in render


def test_hashchange_keeps_desk_login_and_scrolls_to_a_card() -> None:
    html = _index_html()
    handler = html[html.index('window.addEventListener("hashchange"'):]
    handler = handler[: handler.index("document.getElementById(\"approveBtn\")")]

    assert 'hash === "#desk" || hash === "#login"' in handler
    assert "openAuthDialog()" in handler
    assert "applyPublicDeepLink()" in handler


def test_mobile_share_button_does_not_stretch_full_width() -> None:
    html = _index_html()
    block = html[html.index("@media (max-width: 680px)"):html.index("@media (max-width: 390px)")]

    assert ".btn { width: 100%; }" in block
    assert ".share-btn { width: 44px; min-width: 44px; }" in block
    assert "scroll-margin-top: 24px" in html
    assert ".archive-item.is-shared-target" in html
    assert ".archive-item-head" in html
    assert "justify-content: space-between" in html
