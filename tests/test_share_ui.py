from __future__ import annotations

import json
from pathlib import Path

from tests import _frontend as fe

ROOT = Path(__file__).resolve().parents[1]






def _share_helpers() -> str:
    return fe.function_body(
        fe.document(),
        "const WEEK_KEY_PATTERN =",
        "function prefersNativeShare(",
    )


def test_share_i18n_keys_exist_in_both_dictionaries() -> None:
    html = fe.document()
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
    card = fe.function_body(
        fe.document(),
        "function createArchiveItem(",
        "function weekArchiveEntries(",
    )
    assert "publicationAnchor(item, isDigest)" in card
    assert "if (anchor) article.id = anchor" in card
    assert 'head.className = "archive-item-head"' in card
    assert "head.append(meta, createShareButton(item, isDigest, heading, weekKey))" in card
    assert "item.public_url" not in card


def test_share_button_is_icon_only() -> None:
    helper = fe.function_body(
        fe.document(),
        "function createShareButton(",
        "function createArchiveItem(",
    )
    assert "button.title = t(\"share.label\")" in helper
    assert "button.append(icon)" in helper
    assert "label.textContent" not in helper
    assert 't("share.aria"' in helper


def test_share_url_builder_ignores_logical_public_url() -> None:
    helper = fe.function_body(
        fe.document(),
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
    payload = json.loads(fe.run_node(script))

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
    payload = json.loads(fe.run_node(script))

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
    payload = json.loads(fe.run_node(script))

    assert payload["post"] == "post-12"
    assert payload["digest"] == "digest"
    assert payload["desk"] is True
    assert payload["login"] is True
    assert payload["postHash"] is False


def test_bootstrap_opens_requested_week_and_applies_the_hash() -> None:
    html = fe.document()
    bootstrap = fe.function_body(html, "async function bootstrap() {", "bootstrap();")
    week_nav = fe.function_body(
        html,
        "previousWeekBtn.addEventListener(",
        "async function bootstrap() {",
    )
    load = fe.function_body(html, "async function loadPublicWeek(", "function renderPublicWeek(")
    render = fe.function_body(html, "function renderPublicWeek(", "function applyDaySummary(")

    assert "loadPublicWeek(requestedWeekKey(), { applyDeepLink: true })" in bootstrap
    assert 'if (hash === "#desk" || hash === "#login") openAuthDialog()' in bootstrap
    assert "clearPublicationHash()" in week_nav
    assert "options.applyDeepLink" in load
    assert "syncWeekUrl(currentWeekKey)" in render


def test_hashchange_keeps_desk_login_and_scrolls_to_a_card() -> None:
    html = fe.document()
    handler = html[html.index('window.addEventListener("hashchange"'):]
    handler = handler[: handler.index("document.getElementById(\"approveBtn\")")]

    assert 'hash === "#desk" || hash === "#login"' in handler
    assert "openAuthDialog()" in handler
    assert "applyPublicDeepLink()" in handler


def test_mobile_share_button_does_not_stretch_full_width() -> None:
    css = fe.styles()
    block = css[css.index("@media (max-width: 680px)"):css.index("@media (max-width: 390px)")]

    assert ".btn { width: 100%; }" in block
    assert ".share-btn { width: 44px; min-width: 44px; }" in block
    assert "scroll-margin-top: 24px" in css
    assert ".archive-item.is-shared-target" in css
    assert ".archive-item-head" in css
    assert "justify-content: space-between" in css


def _reload_an_empty_week(hash_: str) -> dict:
    """`loadPublicWeek` for a week key the API answers 404 to -- a week without
    public posts -- with the current week behind it."""

    html = fe.document()
    helpers = fe.function_body(html, "function isReservedHash(", "// Shareable client URL")
    load = fe.function_body(html, "async function loadPublicWeek(", "function renderPublicWeek(")
    script = (
        "globalThis.window = { location: { hash: " + json.dumps(hash_) + ", search: '?week=2026-09-27' },"
        " requestAnimationFrame: (fn) => fn() };\n"
        "const toasts = [];\n"
        "function showToast(message, kind) { toasts.push([message, kind]); }\n"
        "function t(key) { return key; }\n"
        "let lastWeekData = null;\n"
        "const rendered = [];\n"
        "function renderPublicWeek(data) { rendered.push(data.week_key); }\n"
        "function setPostFallback() { rendered.push('fallback'); }\n"
        "function applyPublicDeepLink() {}\n"
        "async function apiFetch(url) {\n"
        "  if (url.endsWith('/current')) return { week_key: '2026-09-27', posts: [] };\n"
        "  throw new Error('week has no public publications');\n"
        "}\n"
        + helpers
        + load
        + "\n(async () => {\n"
        "  await loadPublicWeek('2026-09-27', { applyDeepLink: true });\n"
        "  console.log(JSON.stringify({ toasts, rendered }));\n"
        "})();\n"
    )
    return json.loads(fe.run_node(script))


def test_reloading_an_empty_current_week_is_not_an_error() -> None:
    """The page writes `?week=` for the week it shows, the current one too; an
    empty week answers 404 by key. A reload on a Monday morning used to say
    "publication unavailable" to someone who had followed no link at all."""

    outcome = _reload_an_empty_week("")

    assert outcome["toasts"] == []
    assert outcome["rendered"] == ["2026-09-27"]


def test_a_shared_publication_that_is_gone_still_says_so() -> None:
    outcome = _reload_an_empty_week("#post-42")

    assert outcome["toasts"] == [["share.missing", "error"]]
    assert outcome["rendered"] == ["2026-09-27"]


def test_the_desk_and_login_hashes_are_not_publications() -> None:
    assert _reload_an_empty_week("#desk")["toasts"] == []
