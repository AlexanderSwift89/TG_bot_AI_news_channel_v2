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


def _open_the_showcase(hash_: str, search: str, latest: object) -> dict:
    """`bootstrap`'s call -- `loadPublicWeek(requestedWeekKey(), { applyDeepLink: true })`
    -- against an API whose `digest/latest` answers `latest` (`"throw"`: a
    network error). Returns the requests in order and the week rendered."""

    html = fe.document()
    helpers = fe.function_body(html, "const WEEK_KEY_PATTERN =", "// Shareable client URL")
    latest_digest = fe.function_body(html, "async function latestDigestWeekKey(", "async function loadPublicWeek(")
    load = fe.function_body(html, "async function loadPublicWeek(", "function renderPublicWeek(")
    script = (
        "globalThis.window = { location: { hash: " + json.dumps(hash_) + ", search: " + json.dumps(search) + " },"
        " requestAnimationFrame: (fn) => fn() };\n"
        "const toasts = [];\n"
        "function showToast(message, kind) { toasts.push([message, kind]); }\n"
        "function t(key) { return key; }\n"
        "let lastWeekData = null;\n"
        "const rendered = [];\n"
        "const requests = [];\n"
        "const deepLinks = [];\n"
        "function renderPublicWeek(data) { rendered.push(data.week_key); }\n"
        "function setPostFallback() { rendered.push('fallback'); }\n"
        "function applyPublicDeepLink() { deepLinks.push(window.location.hash); }\n"
        "const LATEST = " + json.dumps(latest) + ";\n"
        "async function apiFetch(url) {\n"
        "  requests.push(url);\n"
        "  if (url === '/api/public/digest/latest') {\n"
        "    if (LATEST === 'throw') throw new Error('Failed to fetch');\n"
        "    return LATEST;\n"
        "  }\n"
        "  if (url.endsWith('/current')) return { week_key: '2026-09-27', posts: [] };\n"
        "  return { week_key: decodeURIComponent(url.split('/').pop()), posts: [] };\n"
        "}\n"
        + helpers
        + latest_digest
        + load
        + "\n(async () => {\n"
        "  await loadPublicWeek(requestedWeekKey(), { applyDeepLink: true });\n"
        "  console.log(JSON.stringify({ requests, rendered, toasts, deepLinks }));\n"
        "})();\n"
    )
    return json.loads(fe.run_node(script))


def test_a_bare_digest_anchor_opens_the_latest_published_digest() -> None:
    """«Открыть дайджест недели» on the offer links to `/#digest`. The current
    week holds a digest only from its Sunday on, so on a weekday the link used
    to open a week without one; it now names the latest public digest, and the
    week is the one that digest belongs to."""

    outcome = _open_the_showcase("#digest", "", {"item": {"week_key": "2026-09-20"}})

    assert outcome["requests"] == ["/api/public/digest/latest", "/api/public/weeks/2026-09-20"]
    assert outcome["rendered"] == ["2026-09-20"]
    assert outcome["deepLinks"] == ["#digest"], "the card is scrolled to as for a shared link"
    assert outcome["toasts"] == []


def test_a_digest_anchor_with_a_week_keeps_that_week() -> None:
    outcome = _open_the_showcase("#digest", "?week=2026-09-13", {"item": {"week_key": "2026-09-20"}})

    assert outcome["requests"] == ["/api/public/weeks/2026-09-13"]
    assert outcome["rendered"] == ["2026-09-13"]


def test_other_addresses_still_open_the_current_week() -> None:
    for hash_ in ("", "#post-42", "#login"):
        outcome = _open_the_showcase(hash_, "", {"item": {"week_key": "2026-09-20"}})
        assert outcome["requests"] == ["/api/public/weeks/current"], hash_


def test_no_public_digest_yet_falls_back_to_the_current_week() -> None:
    for latest in ({"item": None}, "throw", {"item": {"week_key": "not-a-date"}}):
        outcome = _open_the_showcase("#digest", "", latest)
        assert outcome["requests"] == ["/api/public/digest/latest", "/api/public/weeks/current"], latest
        assert outcome["rendered"] == ["2026-09-27"], latest


def test_a_digest_anchor_never_lands_on_the_consoles_digest_tab() -> None:
    """`digest` is also the id of the console's digest tab, which every
    visitor's document carries, hidden. A week without its public digest used
    to find that tab, scroll nowhere and say nothing; now it says the
    publication is unavailable, as it does for a missing post."""

    html = fe.document()
    helpers = fe.function_body(html, "function isReservedHash(", "// Shareable client URL")
    apply = fe.function_body(html, "function applyPublicDeepLink()", "function createShareButton(")
    script = (
        "const toasts = [];\n"
        "function showToast(message, kind) { toasts.push([message, kind]); }\n"
        "function t(key) { return key; }\n"
        "function element(inFeed) {\n"
        "  const classes = new Set();\n"
        "  return { inFeed, scrolled: false, classList: { add: (name) => classes.add(name), remove: (name) => classes.delete(name), has: (name) => classes.has(name) },\n"
        "    scrollIntoView() { this.scrolled = true; } };\n"
        "}\n"
        "const publicFeed = { contains: (node) => Boolean(node && node.inFeed) };\n"
        "const consoleTab = element(false);\n"
        "const card = element(true);\n"
        "let elements = { digest: consoleTab };\n"
        "globalThis.document = { getElementById: (id) => elements[id] || null };\n"
        "globalThis.window = { location: { hash: '#digest' }, setTimeout: () => 0 };\n"
        + helpers
        + apply
        + """
applyPublicDeepLink();
const missing = { toasts: toasts.splice(0), scrolled: consoleTab.scrolled };
elements = { digest: card };
applyPublicDeepLink();
console.log(JSON.stringify({ missing, found: { toasts, scrolled: card.scrolled, marked: card.classList.has("is-shared-target") } }));
"""
    )
    outcome = json.loads(fe.run_node(script))

    assert outcome["missing"] == {"toasts": [["share.missing", "error"]], "scrolled": False}
    assert outcome["found"] == {"toasts": [], "scrolled": True, "marked": True}
