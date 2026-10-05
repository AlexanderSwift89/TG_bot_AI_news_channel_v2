"""The channel showcase page, `/c/` (`channel-showcase-v1`, OR-7, step 8).

A reader who followed a link out of a moderator's channel lands here with the
token in the address -- in the fragment (`/c/#<slug>/<token>[/<anchor>]`) or
in the path (`/c/<slug>/<token>[#<anchor>]`), and the page reads both forever,
because a link in a MAX message is never edited. The token is a capability, so
the page hands its address to no third party: no indexing, no Referer, no
canonical, Metrika told a sanitised address, the API asked without cookies.
Text reaches the page through `textContent` only; a link only when it is http
or https. Like the site's feed, it shows one week at a time and every card has
«Поделиться», which gives the reader the card's link and nobody else
(`channel-showcase-weeks-v1`).

The markup and the build are read as text; the script runs under node over a
fake window, as the console's tests do.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.moderation_api import build_app
from tests import _frontend as fe

ROOT = fe.ROOT
sys.path.insert(0, str(ROOT / "scripts"))
from build_frontend import DOCUMENT_ASSETS, PAGES, STATIC_ASSETS, build_frontend  # noqa: E402

PAGE = fe.STATIC_DIR / "c" / "index.html"
SCRIPT = fe.STATIC_DIR / "channel-showcase.js"
HTACCESS = fe.STATIC_DIR / "c" / ".htaccess"
NODE_TIMEOUT = 30
TOKEN = "AbCdEfGhIjKlMnOpQrSt_-"
OTHER_TOKEN = "zzzzzzzzzzzzzzzzzzzzzz"


def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


def _script() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def _head() -> str:
    """The head as a browser reads it: the comments that explain it dropped."""

    page = _page()
    return re.sub(r"<!--.*?-->", "", page[: page.index("</head>")], flags=re.S)


# --- the document ----------------------------------------------------------------


def test_the_page_hands_its_address_to_nobody() -> None:
    head = _head()
    assert '<html lang="ru">' in _page()
    assert '<meta name="robots" content="noindex, nofollow" />' in head
    assert '<meta name="referrer" content="no-referrer" />' in head
    for absent in ('rel="canonical"', "hreflang", 'property="og:url"', "application/ld+json", 'rel="manifest"'):
        assert absent not in head, absent
    # Metrika is told `<origin>/c/`, never the address itself.
    assert "location.href" not in _page()
    assert 'url: location.origin + "/c/"' in head
    for option in ("clickmap:false", "webvisor:false", "trackLinks:false", "trackHash:false"):
        assert option in head.replace(" ", ""), option
    # The referrer Metrika is given is cut to its origin.
    assert "new URL(document.referrer).origin" in head


def test_the_page_is_the_sites_own_without_the_console() -> None:
    page = _page()
    assert '<body class="showcase-page">' in page
    for asset in ('href="/styles.css"', 'src="/runtime-config.js"', 'src="/channel-showcase.js"'):
        assert asset in page, asset
    assert "/app.js" not in page and "/i18n.js" not in page and "/landing.js" not in page
    # The cookie notice of every public page, above the footer, with the policy.
    notice = page[page.index('<aside class="cookie-notice" id="cookieNotice"') :]
    notice = notice[: notice.index("</aside>")]
    assert 'href="/privacy/"' in notice and 'id="cookieNoticeBtn"' in notice
    assert page.index('id="cookieNotice"') < page.index('<footer class="site-footer"')
    for element_id in (
        "showcaseTitle", "showcaseKind", "showcaseWeekNav", "showcasePrevWeek", "showcaseNextWeek",
        "showcaseWeekTitle", "showcaseWeekRange", "showcaseStatus", "showcaseRetry", "showcaseFeed", "showcaseToast",
    ):
        assert f'id="{element_id}"' in page, element_id
    # Paging by «Показать ещё» and the separate «Публикация по ссылке» block are gone:
    # a page is a week, and the linked material stands in its own week.
    for gone in ('id="showcaseMore"', 'id="showcaseFocus"', "Показать ещё"):
        assert gone not in page, gone
    # Closed is `hidden` until the script says otherwise.
    for element_id in ("showcaseRetry", "showcaseWeekNav"):
        tag = re.search(rf'<[a-z]+\b[^>]*id="{element_id}"[^>]*>', page).group(0)
        assert " hidden" in tag, element_id
    assert re.search(r'id="showcaseStatus"[^>]*role="status"', page) or re.search(r'role="status"[^>]*id="showcaseStatus"', page)
    assert 'class="skip-link" id="showcaseSkip" href="#showcaseFeed"' in page
    # The site's week bar: its classes, its names for a screen reader, the
    # arrows off until a week arrives, the week a heading under the channel's.
    nav = page[page.index('id="showcaseWeekNav"') - 40 : page.index("</nav>", page.index('id="showcaseWeekNav"'))]
    assert '<nav class="week-nav showcase-week-nav"' in nav and 'aria-label="Навигация по неделям"' in nav
    for button, name in (("showcasePrevWeek", "Предыдущая неделя"), ("showcaseNextWeek", "Следующая неделя")):
        tag = re.search(rf'<button\b[^>]*id="{button}"[^>]*>', nav).group(0)
        assert f'aria-label="{name}"' in tag and " disabled" in tag and 'type="button"' in tag, button
    assert '<h2 class="week-range" id="showcaseWeekRange" tabindex="-1">' in nav
    assert 'class="week-nav-label">Предыдущая<' in nav and 'class="week-nav-label">Следующая<' in nav
    # The feed is named by its week; the snackbar region speaks politely.
    assert 'id="showcaseFeed" aria-labelledby="showcaseWeekRange"' in page
    assert '<div class="toast-region" id="showcaseToast" aria-live="polite" aria-atomic="true"></div>' in page


def test_the_script_writes_text_never_markup() -> None:
    script = _script()
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert sink not in script, sink
    assert 'credentials: "omit"' in script
    assert 'referrerPolicy: "no-referrer"' in script
    assert "history.replaceState(" in script
    # Its own script: nothing of the console's is on this page.
    for console_name in ("apiFetch", "I18N", "SIGNAL_DESK_CONFIG.apiBaseUrl ="):
        assert console_name not in script, console_name
    # «Поделиться» hands the link to the reader alone: the device's share sheet
    # or the clipboard, never a sharing service, which would get the token in
    # its own address (channel-showcase-weeks-v1, D4).
    assert "navigator.share(" in script and "clipboard.writeText(" in script
    for service in ("vk.com", "t.me/share", "telegram.me", "ok.ru", "wa.me", "facebook.com", "twitter.com", "x.com/intent", "yandex.ru/share", "max.ru"):
        assert service not in script, service
    # The paging of channel-showcase-v1 is gone.
    for gone in ("cursor", "limit=", "showcaseMore", "showcaseFocus"):
        assert gone not in script, gone


def test_closed_is_hidden_on_this_page() -> None:
    """The page loads `styles.css` alone, which has no global rule for
    `[hidden]` (an author `display` -- `.btn`, `.notice`, `.cookie-notice` --
    beats the attribute). «Показать ещё» and the cookie notice stayed on
    screen without this one, scoped to the page."""

    css = fe.styles()
    assert ".showcase-page [hidden] { display: none !important; }" in css


def test_the_week_bar_and_the_share_button_are_the_sites_own() -> None:
    """The page borrows the site's components rather than drawing its own:
    `.week-nav` (44 px circles on a phone), `.archive-item-head` with
    `.share-btn`, the snackbar. What it adds is spacing inside its column."""

    css = fe.styles()
    for rule in (".week-nav {", ".archive-item-head {", ".share-btn {", ".md-snackbar {", ".toast-region {"):
        assert rule in css, rule
    block = css[css.index("/* The channel showcase page, `/c/`") :]
    block = block[: block.index("/* Below one column the bar wraps")]
    assert ".showcase-page .week-nav { margin-bottom: 0; }" in block
    assert "#showcasePrevWeek:hover:not(:disabled) .week-nav-icon" in block
    assert "#showcaseNextWeek:hover:not(:disabled) .week-nav-icon" in block
    assert "showcase-more" not in css


# --- the address, the links, the text (node) -------------------------------------


def _helpers() -> str:
    script = _script()
    return fe.function_body(script, "  var TOKEN =", "  // --- the page")


def _run(body: str) -> object:
    output = fe.run_node(_helpers() + "\n" + body, timeout=NODE_TIMEOUT)
    return json.loads(output)


def test_both_forms_of_the_address_are_read() -> None:
    cases = [
        ["/c/", f"#novosti-ii/{TOKEN}"],
        ["/c/", f"#novosti-ii/{TOKEN}/2026-09-14-1a2b3c4d"],
        ["/c/", f"#novosti-ii/{TOKEN}/digest-2026-09-13"],
        ["/c", f"#novosti-ii/{TOKEN}"],
        ["/c/index.html", f"#novosti-ii/{TOKEN}"],
        [f"/c/novosti-ii/{TOKEN}", ""],
        [f"/c/novosti-ii/{TOKEN}/", "#2026-09-14-1a2b3c4d"],
        [f"/c/%D0%BD%D0%BE%D0%B2%D0%BE%D1%81%D1%82%D0%B8/{TOKEN}", ""],
        # A foreign anchor is dropped, the showcase still opens.
        ["/c/", f"#novosti-ii/{TOKEN}/<script>"],
        [f"/c/novosti-ii/{TOKEN}", "#javascript:alert(1)"],
        # Not a showcase address.
        ["/c/", ""],
        ["/c/", "#novosti-ii"],
        ["/c/", "#novosti-ii/short"],
        ["/c/", f"#novosti-ii/{TOKEN}x"],
        [f"/c/novosti-ii/{TOKEN}/extra", ""],
        ["/c/", f"#a/{TOKEN}/2026-09-14-1a2b3c4d/more"],
        ["/business/", f"#novosti-ii/{TOKEN}"],
    ]
    seen = _run(f"console.log(JSON.stringify({json.dumps(cases)}.map(([p, h]) => parseShowcaseAddress(p, h))));")
    fragment = {"form": "fragment", "slug": "novosti-ii", "token": TOKEN}
    path = {"form": "path", "slug": "novosti-ii", "token": TOKEN}
    assert seen[0] == {**fragment, "anchor": ""}
    assert seen[1] == {**fragment, "anchor": "2026-09-14-1a2b3c4d"}
    assert seen[2] == {**fragment, "anchor": "digest-2026-09-13"}
    assert seen[3] == {**fragment, "anchor": ""}
    assert seen[4] == {**fragment, "anchor": ""}
    assert seen[5] == {**path, "anchor": ""}
    assert seen[6] == {**path, "anchor": "2026-09-14-1a2b3c4d"}
    assert seen[7] == {**path, "slug": "новости", "anchor": ""}
    assert seen[8] == {**fragment, "anchor": ""}
    assert seen[9] == {**path, "anchor": ""}
    assert seen[10:] == [None] * 7


def test_the_corrected_address_keeps_the_form_and_the_anchor() -> None:
    seen = _run(
        "const cases = [\n"
        f"  [{{ form: 'fragment', slug: 'old', token: '{TOKEN}', anchor: '2026-09-14-1a2b3c4d' }}, ''],\n"
        f"  [{{ form: 'fragment', slug: 'old', token: '{TOKEN}', anchor: '' }}, '?utm_source=max'],\n"
        f"  [{{ form: 'path', slug: 'old', token: '{TOKEN}', anchor: 'digest-2026-09-13' }}, ''],\n"
        f"  [{{ form: 'path', slug: 'old', token: '{TOKEN}', anchor: '' }}, ''],\n"
        "];\n"
        "console.log(JSON.stringify(cases.map(([address, search]) => canonicalAddress(address, 'novosti-ii', search))));"
    )
    assert seen == [
        f"/c/#novosti-ii/{TOKEN}/2026-09-14-1a2b3c4d",
        f"/c/?utm_source=max#novosti-ii/{TOKEN}",
        f"/c/novosti-ii/{TOKEN}#digest-2026-09-13",
        f"/c/novosti-ii/{TOKEN}",
    ]


def test_only_http_links_are_links() -> None:
    """The scheme is what makes a link a link (`tests/test_source_url_schemes.py`):
    escaping does nothing against `javascript:`."""

    samples = [
        "https://news.site/a", "http://news.site/b", "javascript:alert(1)", "JavaScript:alert(1)",
        "data:text/html,<script>1</script>", "vbscript:x", "/relative/path", "//news.site/c", "", None, 42,
        "https://api.example.test/api/images/abc.png",
    ]
    seen = _run(f"console.log(JSON.stringify({json.dumps(samples)}.map((s) => safeHttpUrl(s))));")
    assert seen == [
        "https://news.site/a", "http://news.site/b", "", "", "", "", "", "", "", "", "",
        "https://api.example.test/api/images/abc.png",
    ]


def test_the_body_is_text_and_drops_the_headline() -> None:
    seen = _run(
        "function el(tag) { return { tag, children: [], className: '', textContent: '',"
        " appendChild(c) { this.children.push(c); return c; }, replaceChildren() { this.children = []; } }; }\n"
        "globalThis.document = { createElement: el };\n"
        "const box = el('div');\n"
        "renderEditorialText(box, 'Заголовок поста\\n\\n**Первый** абзац <b>не</b> разметка.\\n\\nЧто это значит:\\n\\nВывод.', 1);\n"
        "console.log(JSON.stringify(box.children.map((c) => [c.tag, c.className, c.textContent])));"
    )
    # h4: the page is h1 the channel, h2 the week, h3 a card.
    assert seen == [
        ["p", "", "Первый абзац <b>не</b> разметка."],
        ["h4", "text-heading", "Что это значит:"],
        ["p", "", "Вывод."],
    ]


def test_a_week_in_the_query_is_a_real_sunday_and_the_rest_is_kept() -> None:
    seen = _run(
        "console.log(JSON.stringify({\n"
        "  read: ['?week=2026-09-20', '?utm_source=max&week=2026-09-06', '?week=2026-09-21', '?week=2026-02-29',"
        " '?week=2027-02-28', '?week=%3Cscript%3E', '', '?week='].map((s) => requestedWeek(s)),\n"
        "  written: [withWeek('', '2026-09-06'), withWeek('?utm_source=max', '2026-09-06'),"
        " withWeek('?week=2026-09-20&utm_source=max', '2026-09-13'), withWeek('?week=2026-09-20', '')],\n"
        "}));"
    )
    assert seen["read"] == ["2026-09-20", "2026-09-06", "", "", "2027-02-28", "", "", ""]
    assert seen["written"] == [
        "?week=2026-09-06", "?utm_source=max&week=2026-09-06", "?week=2026-09-13&utm_source=max", "",
    ]


def test_the_shared_link_is_the_channels_own_link_to_the_card() -> None:
    """The link a channel message carries: the showcase's slug, the form the
    reader came by, the card's anchor -- and no query, neither a week nor a
    campaign mark."""

    seen = _run(
        "console.log(JSON.stringify([\n"
        f"  shareAddress('https://site.test/', {{ form: 'fragment', slug: 'old', token: '{TOKEN}', anchor: 'digest-2026-09-13' }}, 'novosti-ii', '2026-09-14-1a2b3c4d'),\n"
        f"  shareAddress('https://site.test', {{ form: 'path', slug: 'novosti-ii', token: '{TOKEN}', anchor: '' }}, 'novosti-ii', 'digest-2026-09-20'),\n"
        f"  shareAddress('https://site.test', {{ form: 'fragment', slug: 'x', token: '{TOKEN}', anchor: '' }}, 'kanal 2', ''),\n"
        # An anchor the API never gives is not passed on.
        f"  shareAddress('https://site.test', {{ form: 'fragment', slug: 'x', token: '{TOKEN}', anchor: '' }}, 'novosti-ii', '../evil?x=1'),\n"
        "]));"
    )
    assert seen == [
        f"https://site.test/c/#novosti-ii/{TOKEN}/2026-09-14-1a2b3c4d",
        f"https://site.test/c/novosti-ii/{TOKEN}#digest-2026-09-20",
        f"https://site.test/c/#kanal%202/{TOKEN}",
        f"https://site.test/c/#novosti-ii/{TOKEN}",
    ]


# --- the page at work (node) -------------------------------------------------------

FAKE_PAGE = r"""
const registry = {};
function el(tag) {
  const node = {
    tagName: String(tag).toUpperCase(), children: [], parent: null, attrs: {}, classes: new Set(), listeners: {},
    textContent: '', hidden: false, disabled: false, src: '', href: '', alt: '', value: '', type: '', title: '',
    style: {}, scrolled: null, focused: 0, selected: 0, ns: null,
    append(...nodes) { nodes.forEach((c) => { c.parent = this; this.children.push(c); }); },
    appendChild(c) { this.append(c); return c; },
    removeChild(c) { this.children = this.children.filter((n) => n !== c); c.parent = null; return c; },
    replaceChildren(...nodes) { this.children = []; this.append(...nodes); },
    setAttribute(name, value) { this.attrs[name] = String(value); if (name === 'id') this.id = String(value); },
    getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; },
    removeAttribute(name) { delete this.attrs[name]; if (name === 'src') this.src = ''; },
    addEventListener(type, handler) { (this.listeners[type] = this.listeners[type] || []).push(handler); },
    fire(type) { const event = { target: this, prevented: false, preventDefault() { this.prevented = true; } }; (this.listeners[type] || []).forEach((handler) => handler(event)); return event; },
    scrollIntoView(options) { this.scrolled = options; },
    focus() { this.focused += 1; },
    select() { this.selected += 1; },
  };
  Object.defineProperty(node, 'id', { get() { return this._id || ''; }, set(v) { this._id = v; if (v) registry[v] = this; } });
  Object.defineProperty(node, 'className', {
    get() { return [...this.classes].join(' '); },
    set(v) { this.classes = new Set(String(v).split(/\s+/).filter(Boolean)); },
  });
  node.classList = {
    add: (n) => node.classes.add(n), remove: (n) => node.classes.delete(n), contains: (n) => node.classes.has(n),
    toggle: (n, on) => { const next = on === undefined ? !node.classes.has(n) : Boolean(on); if (next) node.classes.add(n); else node.classes.delete(n); return next; },
  };
  return node;
}
function walk(node, out = []) { out.push(node); node.children.forEach((c) => walk(c, out)); return out; }
function byTag(node, tag) { return walk(node).filter((n) => n.tagName === tag.toUpperCase()); }
const copies = [];
let execResult = true;
globalThis.document = {
  title: 'Витрина канала — AI News Desk',
  createElement: el,
  createElementNS: (ns, tag) => { const node = el(tag); node.ns = ns; return node; },
  getElementById: (id) => registry[id] || null,
  body: el('body'),
  execCommand(command) { const field = this.body.children[this.body.children.length - 1]; copies.push([command, field && field.value, field && field.parent === this.body]); return execResult; },
};
for (const id of [
  'showcaseSkip', 'showcaseTitle', 'showcaseKind', 'showcaseWeekNav', 'showcasePrevWeek', 'showcaseNextWeek',
  'showcaseWeekTitle', 'showcaseWeekRange', 'showcaseStatus', 'showcaseRetry', 'showcaseFeed', 'showcaseToast',
  'cookieNotice', 'cookieNoticeBtn',
]) {
  el('div').id = id;
}
registry.showcaseRetry.hidden = true;
registry.showcaseWeekNav.hidden = true;
registry.showcasePrevWeek.disabled = true;
registry.showcaseNextWeek.disabled = true;
// The snackbar's six seconds must not keep node waiting: a long timer is
// unreferenced, the zero-delay ticks below are untouched.
const realSetTimeout = setTimeout;
globalThis.setTimeout = (fn, ms, ...rest) => { const timer = realSetTimeout(fn, ms, ...rest); if (ms > 1000 && timer.unref) timer.unref(); return timer; };
const replaced = [];
const storage = {};
const requests = [];
const clipboard = [];
const shared = [];
let responses = [];
let reloads = 0;
const windowListeners = {};
globalThis.window = {
  addEventListener(type, handler) { (windowListeners[type] = windowListeners[type] || []).push(handler); },
  navigate(hash) { this.location.hash = hash; (windowListeners.hashchange || []).forEach((handler) => handler({})); },
  SIGNAL_DESK_CONFIG: { apiBaseUrl: 'https://api.example.test/' },
  location: { pathname: PATHNAME, hash: HASH, search: SEARCH, origin: 'https://site.example.test', reload() { reloads += 1; } },
  history: { replaceState(state, title, url) { replaced.push(url); } },
  localStorage: { getItem: (k) => (k in storage ? storage[k] : null), setItem: (k, v) => { storage[k] = String(v); } },
  matchMedia: () => ({ matches: false }),
  navigator: { clipboard: { writeText: async (value) => { clipboard.push(value); } } },
};
globalThis.fetch = async (url, init) => {
  requests.push({ url, init: { ...init, headers: undefined } });
  const next = responses.shift();
  if (!next) throw new TypeError('Failed to fetch');
  if (next === 'network') throw new TypeError('Failed to fetch');
  return { ok: next.status === 200, status: next.status, json: async () => next.body };
};
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
const settle = async () => { for (let i = 0; i < 6; i += 1) await tick(); };
function cards(root) { return walk(root).filter((n) => n.tagName === 'ARTICLE'); }
function shareButton(index) { return walk(cards(registry.showcaseFeed)[index]).find((n) => n.tagName === 'BUTTON' && n.classes.has('share-btn')); }
function view() {
  const $ = (id) => registry[id];
  const arrow = (id) => [$(id).disabled, $(id).getAttribute('aria-disabled')];
  return {
    title: document.title,
    h1: $('showcaseTitle').textContent,
    kind: [$('showcaseKind').textContent, $('showcaseKind').hidden],
    week: { hidden: $('showcaseWeekNav').hidden, title: $('showcaseWeekTitle').textContent, range: $('showcaseWeekRange').textContent, previous: arrow('showcasePrevWeek'), next: arrow('showcaseNextWeek'), rangeFocused: $('showcaseWeekRange').focused },
    status: [$('showcaseStatus').textContent, $('showcaseStatus').hidden],
    retry: $('showcaseRetry').hidden,
    busy: $('showcaseFeed').getAttribute('aria-busy'),
    feed: cards($('showcaseFeed')).map((a) => a.id),
    target: walk($('showcaseFeed')).filter((n) => n.classes.has('is-shared-target')).map((n) => [n.id, n.scrolled, n.focused]),
    toast: walk($('showcaseToast')).filter((n) => n.classes.has('md-snackbar')).map((n) => [n.className, byTag(n, 'p')[0].textContent]),
    replaced: [...replaced],
    requests: requests.map((r) => [r.url, r.init.credentials, r.init.referrerPolicy, r.init.cache]),
  };
}
"""

WEEK = "2026-09-20"


def _item(anchor: str, **overrides) -> dict:
    digest = anchor.startswith("digest-")
    item = {
        "kind": "digest" if digest else "post",
        "anchor": anchor,
        "title": "Недельный итог" if digest else f"Пост {anchor}",
        "body_ru": "Заголовок\n\nТекст публикации.",
        "image_url": "https://api.example.test/api/images/cover.png",
        "source_links": [{"title": "Источник", "url": "https://news.site/a", "language": "en"}],
        "post_date": None if digest else anchor[:10],
        "week_key": anchor[len("digest-"):] if digest else None,
        "window_start": "2026-09-07" if digest else None,
        "window_end": "2026-09-13" if digest else None,
        "published_at": "2026-09-14T07:00:00",
        "generated_by": "DeepSeek",
    }
    item.update(overrides)
    return item


def _page_answer(
    items: list[dict],
    *,
    focus: dict | None = None,
    slug: str = "novosti-ii",
    week: str | None = WEEK,
    previous: str | None = None,
    next_: str | None = None,
    current: bool = True,
) -> dict:
    """An answer of `GET /api/public/showcases/{token}`; `week=None` is the
    service before weeks (channel-showcase-v1), which a rolled-back image gives."""

    body: dict = {"channel": {"title": "Новости ИИ", "kind": "max", "slug": slug}, "items": items, "focus": focus}
    if week is None:
        body["next_cursor"] = None
    else:
        monday = (date.fromisoformat(week) - timedelta(days=6)).isoformat()
        body.update({
            "week_key": week, "window_start": monday, "window_end": week, "is_current": current,
            "previous_week_key": previous, "next_week_key": next_,
        })
    return {"status": 200, "body": body}


def _flow(pathname: str, hash_: str, answers: list, body: str, *, prelude: str = "", search: str = "") -> dict:
    """The whole script over the fake page; `prelude` runs before it does."""

    harness = (
        f"const PATHNAME = {json.dumps(pathname)};\nconst HASH = {json.dumps(hash_)};\n"
        f"const SEARCH = {json.dumps(search)};\n"
        + FAKE_PAGE
        + f"responses = {json.dumps(answers, ensure_ascii=False)};\n"
        + prelude
        + _script()
        + "\n(async () => {\n"
        + body
        + "\n})().catch((error) => console.log(JSON.stringify({ crashed: String(error && error.stack || error) })));\n"
    )
    seen = json.loads(fe.run_node(harness, timeout=NODE_TIMEOUT))
    assert "crashed" not in seen, seen.get("crashed")
    return seen


def test_a_fragment_link_opens_on_its_post_and_the_name_is_corrected() -> None:
    anchor = "2026-09-14-1a2b3c4d"
    items = [_item("digest-2026-09-20"), _item("2026-09-15-99999999"), _item(anchor)]
    seen = _flow(
        "/c/", f"#old-name/{TOKEN}/{anchor}",
        [_page_answer(items, focus=items[2], previous="2026-09-06")],
        "await settle();\nconsole.log(JSON.stringify(view()));",
    )
    # The anchor alone: the service opens the week of the linked post.
    assert seen["requests"] == [[
        f"https://api.example.test/api/public/showcases/{TOKEN}?focus={anchor}", "omit", "no-referrer", "no-cache",
    ]]
    assert seen["replaced"] == [f"/c/#novosti-ii/{TOKEN}/{anchor}"]
    assert seen["h1"] == "Новости ИИ"
    assert "Новости ИИ" in seen["title"] and "AI News Desk" in seen["title"]
    assert seen["kind"] == ["Публикации канала в MAX", False]
    assert seen["feed"] == ["digest-2026-09-20", "2026-09-15-99999999", anchor]
    # In its week: highlighted and scrolled to where it stands, not repeated.
    assert seen["target"] == [[anchor, {"behavior": "smooth", "block": "start"}, 1]]
    assert seen["status"][1] is True and seen["retry"] is True
    assert seen["busy"] == "false"
    # The site's week bar: the current week, an earlier one to step to.
    assert seen["week"]["hidden"] is False
    assert seen["week"]["title"] == "Текущая неделя"
    assert seen["week"]["range"] == "14 сентября — 20 сентября 2026"
    assert seen["week"]["previous"] == [False, "false"] and seen["week"]["next"] == [True, "true"]


def test_a_path_link_opens_the_same_page_and_a_right_name_is_left_alone() -> None:
    items = [_item("2026-09-15-99999999")]
    seen = _flow(
        f"/c/novosti-ii/{TOKEN}", "", [_page_answer(items)],
        "await settle();\nconsole.log(JSON.stringify(view()));",
    )
    assert seen["requests"][0][0] == f"https://api.example.test/api/public/showcases/{TOKEN}"
    assert seen["replaced"] == []
    assert seen["feed"] == ["2026-09-15-99999999"]
    assert seen["target"] == []
    # A channel with one week: both arrows off.
    assert seen["week"]["previous"] == [True, "true"] and seen["week"]["next"] == [True, "true"]

    wrong = _flow(
        f"/c/old/{TOKEN}", "#digest-2026-09-13",
        [_page_answer([_item("digest-2026-09-13")], focus=_item("digest-2026-09-13"), week="2026-09-13")],
        "await settle();\nconsole.log(JSON.stringify(view()));",
    )
    assert wrong["replaced"] == [f"/c/novosti-ii/{TOKEN}#digest-2026-09-13"]


def test_the_arrows_step_between_weeks_and_the_address_keeps_the_week() -> None:
    """«Предыдущая» and «Следующая» as on the site: the next week replaces the
    feed, the arrows are off while it loads, the week goes into the query --
    so a reload stays on it -- and the anchor of the link that opened the page
    leaves the address with its week. The arrow that reached the end hands
    the focus to the week it opened."""

    anchor = "2026-09-14-1a2b3c4d"
    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}/{anchor}",
        [
            _page_answer([_item(anchor)], focus=_item(anchor), previous="2026-09-06"),
            _page_answer([_item("2026-09-01-abcdef12")], week="2026-09-06", next_=WEEK, current=False),
            _page_answer([_item(anchor)], previous="2026-09-06"),
        ],
        "await settle();\n"
        "registry.showcasePrevWeek.fire('click');\n"
        "const during = view();\n"
        "await settle();\n"
        "const earlier = view();\n"
        "registry.showcaseNextWeek.fire('click');\n"
        "await settle();\n"
        "console.log(JSON.stringify({ during, earlier, later: view() }));",
        search="?utm_source=max",
    )
    during, earlier, later = seen["during"], seen["earlier"], seen["later"]
    assert during["status"] == ["Загружаем публикации недели…", False]
    assert during["week"]["previous"][0] is True and during["week"]["next"][0] is True
    assert during["busy"] == "true"

    assert earlier["requests"][1][0] == f"https://api.example.test/api/public/showcases/{TOKEN}?week=2026-09-06"
    assert earlier["feed"] == ["2026-09-01-abcdef12"] and earlier["target"] == []
    assert earlier["week"]["title"] == "Архив недели"
    assert earlier["week"]["range"] == "31 августа — 6 сентября 2026"
    assert earlier["week"]["previous"] == [True, "true"] and earlier["week"]["next"] == [False, "false"]
    assert earlier["replaced"][-1] == f"/c/?utm_source=max&week=2026-09-06#novosti-ii/{TOKEN}"
    assert earlier["week"]["rangeFocused"] == 1
    assert earlier["status"][1] is True

    assert later["requests"][2][0] == f"https://api.example.test/api/public/showcases/{TOKEN}?week={WEEK}"
    assert later["feed"] == [anchor]
    assert later["replaced"][-1] == f"/c/?utm_source=max&week={WEEK}#novosti-ii/{TOKEN}"
    assert later["week"]["rangeFocused"] == 2, "the next arrow is off at the newest week too"


def test_the_path_form_keeps_the_week_in_its_query() -> None:
    seen = _flow(
        f"/c/novosti-ii/{TOKEN}", "#2026-09-14-1a2b3c4d",
        [
            _page_answer([_item("2026-09-14-1a2b3c4d")], focus=_item("2026-09-14-1a2b3c4d"), previous="2026-09-06"),
            _page_answer([], week="2026-09-06", next_=WEEK, current=False),
        ],
        "await settle();\nregistry.showcasePrevWeek.fire('click');\nawait settle();\nconsole.log(JSON.stringify(view()));",
    )
    assert seen["replaced"] == [f"/c/novosti-ii/{TOKEN}?week=2026-09-06"]


def test_a_reload_opens_the_week_of_the_query_and_a_link_beats_it() -> None:
    def first_request(hash_: str, search: str) -> str:
        seen = _flow("/c/", hash_, [_page_answer([])], "await settle();\nconsole.log(JSON.stringify(view()));", search=search)
        return seen["requests"][0][0].split("?", 1)[1] if "?" in seen["requests"][0][0] else ""

    assert first_request(f"#novosti-ii/{TOKEN}", "?week=2026-09-06") == "week=2026-09-06"
    assert first_request(f"#novosti-ii/{TOKEN}/2026-09-14-1a2b3c4d", "?week=2026-09-06") == "focus=2026-09-14-1a2b3c4d"
    # A date that is no Sunday is not asked: the API would refuse it.
    assert first_request(f"#novosti-ii/{TOKEN}", "?week=2026-09-07") == ""
    assert first_request(f"#novosti-ii/{TOKEN}", "?week=%3Cscript%3E") == ""


def test_an_answer_without_weeks_still_shows_the_linked_post() -> None:
    """A rollback of the image to the service before weeks answers a page of
    the old kind: no bar, and the linked post first rather than missing."""

    anchor = "2026-08-01-abcdef12"
    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}/{anchor}",
        [_page_answer([_item("2026-09-15-99999999")], focus=_item(anchor), week=None)],
        "await settle();\nconsole.log(JSON.stringify(view()));",
    )
    assert seen["week"]["hidden"] is True
    assert seen["feed"] == [anchor, "2026-09-15-99999999"]
    assert seen["target"] == [[anchor, {"behavior": "smooth", "block": "start"}, 1]]


def test_a_link_to_a_post_that_left_the_showcase_says_so() -> None:
    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}/2026-09-14-1a2b3c4d",
        [_page_answer([_item("2026-09-15-99999999")], focus=None)],
        "await settle();\nconsole.log(JSON.stringify(view()));",
    )
    assert seen["status"][1] is False and "больше нет" in seen["status"][0]
    assert "последние публикации канала" in seen["status"][0]
    assert seen["feed"] == ["2026-09-15-99999999"]


def test_an_empty_showcase_and_an_empty_week_say_so() -> None:
    seen = _flow("/c/", f"#novosti-ii/{TOKEN}", [_page_answer([])], "await settle();\nconsole.log(JSON.stringify(view()));")
    assert seen["status"] == ["В этом канале пока ничего не вышло.", False]
    assert seen["feed"] == [] and seen["week"]["hidden"] is False

    between = _flow(
        "/c/", f"#novosti-ii/{TOKEN}",
        [_page_answer([], week="2026-09-13", previous="2026-09-06", next_=WEEK, current=False)],
        "await settle();\nconsole.log(JSON.stringify(view()));", search="?week=2026-09-13",
    )
    assert between["status"] == ["На этой неделе в канале ничего не выходило.", False]
    assert between["week"]["previous"][0] is False and between["week"]["next"][0] is False


def test_a_failed_week_offers_another_try_of_that_week() -> None:
    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}",
        [
            _page_answer([_item("2026-09-15-99999999")], previous="2026-09-06"),
            "network",
            _page_answer([_item("2026-09-01-abcdef12")], week="2026-09-06", next_=WEEK, current=False),
        ],
        "await settle();\n"
        "registry.showcasePrevWeek.fire('click');\nawait settle();\nconst failed = view();\n"
        "registry.showcaseRetry.fire('click');\nawait settle();\n"
        "console.log(JSON.stringify({ failed, after: view() }));",
    )
    failed, after = seen["failed"], seen["after"]
    assert failed["status"] == ["Не удалось загрузить неделю. Попробуйте ещё раз.", False]
    assert failed["retry"] is False
    # The week shown stays, and so do its arrows.
    assert failed["feed"] == ["2026-09-15-99999999"] and failed["week"]["previous"][0] is False
    assert after["requests"][2][0] == f"https://api.example.test/api/public/showcases/{TOKEN}?week=2026-09-06"
    assert after["feed"] == ["2026-09-01-abcdef12"] and after["retry"] is True


def test_every_card_has_the_sites_share_button() -> None:
    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}",
        [_page_answer([_item("digest-2026-09-20"), _item("2026-09-15-99999999")])],
        "await settle();\n"
        "console.log(JSON.stringify(cards(registry.showcaseFeed).map((card) => {\n"
        "  const head = card.children.find((n) => n.classes.has('archive-item-head'));\n"
        "  const button = shareButton(cards(registry.showcaseFeed).indexOf(card));\n"
        "  const svg = walk(button).find((n) => n.tagName === 'SVG');\n"
        "  return {\n"
        "    order: card.children.map((n) => n.tagName + (n.className ? '.' + n.className : '')).slice(0, 2),\n"
        "    head: head.children.map((n) => n.tagName + '.' + n.className),\n"
        "    button: [button.type, button.title, button.getAttribute('aria-label')],\n"
        "    icon: [svg.ns, svg.getAttribute('aria-hidden'), svg.children.map((n) => n.tagName)],\n"
        "  };\n"
        "})));",
    )
    digest, post = seen
    assert digest["order"] == ["H3.title", "DIV.archive-item-head"]
    assert digest["head"] == ["DIV.meta", "BUTTON.btn share-btn"]
    assert digest["button"] == ["button", "Поделиться", "Поделиться: Недельный итог"]
    assert post["button"][2] == "Поделиться: Пост 2026-09-15-99999999"
    assert post["icon"] == ["http://www.w3.org/2000/svg", "true", ["CIRCLE", "CIRCLE", "CIRCLE", "PATH"]]


@pytest.mark.xfail(strict=True, reason="ai-content-disclosure-v1 T2: the expectation is written before the code")
def test_a_card_ends_with_the_ai_disclosure_and_its_meta_names_no_model() -> None:
    """The channel's message ends with the AI disclosure, and so does its card
    here (`ai-content-disclosure-v1`): after the sources, in Russian, while the
    meta line no longer names the networks (`generated_by` stays in the API)."""

    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}",
        [_page_answer([
            _item("digest-2026-09-20", ai_disclosure="text_and_cover", generated_by="GigaChat/Alice AI ART"),
            _item("2026-09-15-99999999", ai_disclosure="text"),
            _item("2026-09-14-1a2b3c4d", ai_disclosure=None, generated_by="Local/Local"),
        ])],
        "await settle();\n"
        "console.log(JSON.stringify(cards(registry.showcaseFeed).map((card) => {\n"
        "  const last = card.children[card.children.length - 1];\n"
        "  const meta = walk(card).find((n) => n.classes.has('meta'));\n"
        "  return { last: [last.tagName, last.className, last.textContent], meta: meta.textContent };\n"
        "})));",
    )
    digest, post, local = seen
    assert digest["last"] == ["P", "ai-disclosure", "Текст и обложка подготовлены с помощью ИИ и могут содержать неточности"]
    assert post["last"] == ["P", "ai-disclosure", "Текст подготовлен с помощью ИИ и может содержать неточности"]
    # Nothing a model made, nothing to say: the card ends with its sources.
    assert local["last"][1] == "sources-block"
    for card in seen:
        assert "ИИ" not in card["meta"]
        assert "Alice AI ART" not in card["meta"] and "DeepSeek" not in card["meta"] and "Local" not in card["meta"]


def test_share_copies_the_cards_channel_link_and_says_so() -> None:
    """On a desktop the link goes to the clipboard: the channel's own link to
    the card, with the showcase's slug and none of the address's query."""

    seen = _flow(
        "/c/", f"#old-name/{TOKEN}",
        [_page_answer([_item("digest-2026-09-20"), _item("2026-09-15-99999999")])],
        "await settle();\n"
        "shareButton(1).fire('click');\nawait settle();\n"
        "const first = { clipboard: [...clipboard], toast: view().toast };\n"
        "shareButton(0).fire('click');\nawait settle();\n"
        "console.log(JSON.stringify({ first, clipboard, toast: view().toast, copies }));",
        search="?utm_source=max&week=2026-09-20",
    )
    assert seen["first"]["clipboard"] == [f"https://site.example.test/c/#novosti-ii/{TOKEN}/2026-09-15-99999999"]
    assert seen["first"]["toast"] == [["md-snackbar is-success", "Ссылка скопирована"]]
    assert seen["clipboard"][1] == f"https://site.example.test/c/#novosti-ii/{TOKEN}/digest-2026-09-20"
    # One snackbar at a time.
    assert seen["toast"] == [["md-snackbar is-success", "Ссылка скопирована"]]
    assert seen["copies"] == []

    path = _flow(
        f"/c/novosti-ii/{TOKEN}", "",
        [_page_answer([_item("2026-09-15-99999999")])],
        "await settle();\nshareButton(0).fire('click');\nawait settle();\nconsole.log(JSON.stringify(clipboard));",
    )
    assert path == [f"https://site.example.test/c/novosti-ii/{TOKEN}#2026-09-15-99999999"]


def test_share_on_a_touch_screen_opens_the_share_sheet() -> None:
    touch = (
        "window.matchMedia = (query) => ({ matches: /pointer: coarse/.test(query) });\n"
        "let refusal = null;\n"
        "window.navigator.share = async (data) => { shared.push(data); if (refusal) { const error = new Error('no'); error.name = refusal; throw error; } };\n"
    )
    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}",
        [_page_answer([_item("2026-09-15-99999999")])],
        "await settle();\n"
        "shareButton(0).fire('click');\nawait settle();\n"
        "const sheet = { shared: [...shared], clipboard: [...clipboard], toast: view().toast };\n"
        "refusal = 'AbortError';\nshareButton(0).fire('click');\nawait settle();\n"
        "const cancelled = { clipboard: [...clipboard], toast: view().toast };\n"
        "refusal = 'NotAllowedError';\nshareButton(0).fire('click');\nawait settle();\n"
        "console.log(JSON.stringify({ sheet, cancelled, failed: { clipboard, toast: view().toast } }));",
        prelude=touch,
    )
    link = f"https://site.example.test/c/#novosti-ii/{TOKEN}/2026-09-15-99999999"
    title = "Пост 2026-09-15-99999999"
    assert seen["sheet"] == {"shared": [{"title": title, "text": title, "url": link}], "clipboard": [], "toast": []}
    # Cancelled by the reader: nothing more. Refused by the device: the clipboard.
    assert seen["cancelled"] == {"clipboard": [], "toast": []}
    assert seen["failed"] == {"clipboard": [link], "toast": [["md-snackbar is-success", "Ссылка скопирована"]]}


def test_share_without_a_clipboard_falls_back_and_says_when_it_cannot() -> None:
    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}",
        [_page_answer([_item("2026-09-15-99999999")])],
        "await settle();\n"
        "shareButton(0).fire('click');\nawait settle();\n"
        "const copied = { copies: [...copies], toast: view().toast, left: document.body.children.length };\n"
        "execResult = false;\nshareButton(0).fire('click');\nawait settle();\n"
        "const toastRoot = registry.showcaseToast;\n"
        "const close = walk(toastRoot).find((n) => n.tagName === 'BUTTON');\n"
        "const failed = { toast: view().toast, close: close.getAttribute('aria-label'), left: document.body.children.length };\n"
        "close.fire('click');\n"
        "console.log(JSON.stringify({ copied, failed, closed: view().toast }));",
        prelude="window.navigator = {};\n",
    )
    link = f"https://site.example.test/c/#novosti-ii/{TOKEN}/2026-09-15-99999999"
    assert seen["copied"] == {"copies": [["copy", link, True]], "toast": [["md-snackbar is-success", "Ссылка скопирована"]], "left": 0}
    assert seen["failed"] == {"toast": [["md-snackbar is-error", "Не удалось скопировать ссылку"]], "close": "Закрыть", "left": 0}
    assert seen["closed"] == []


def test_a_showcase_that_is_not_there_says_nothing_more() -> None:
    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}", [{"status": 404, "body": {"detail": "showcase not found"}}],
        "await settle();\nconsole.log(JSON.stringify(view()));",
    )
    assert seen["status"] == ["Витрина недоступна — возможно, ссылка устарела.", False]
    assert seen["h1"] == "Витрина канала" and "недоступна" in seen["title"]
    assert seen["replaced"] == [] and seen["feed"] == [] and seen["retry"] is True
    assert seen["kind"][1] is True

    no_token = _flow("/c/", "", [], "await settle();\nconsole.log(JSON.stringify(view()));")
    assert no_token["requests"] == []
    assert no_token["status"] == ["Витрина недоступна — возможно, ссылка устарела.", False]


def test_a_single_origin_run_asks_the_pages_own_origin() -> None:
    """An empty `apiBaseUrl` is the integrated local run (`PUBLIC_API_BASE_URL`
    empty, the API serving `/c/` itself): the API is this page's origin, as
    for `app.js`, not a reason to call a live link stale. Its covers come as
    `/api/images/<id>` then, with no base to prefix, and belong to this origin
    too; any other relative or protocol-relative address is still refused."""

    items = [
        _item("2026-09-15-99999999", image_url="/api/images/cover.png"),
        _item("2026-09-14-1a2b3c4d", image_url="//elsewhere.example/cover.png"),
        _item("2026-09-13-abcdef12", image_url="/cover.png"),
    ]
    script = (
        "await settle();\n"
        "console.log(JSON.stringify({ view: view(), images: cards(registry.showcaseFeed)"
        ".map((a) => byTag(a, 'img').map((i) => i.src)) }));"
    )
    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}", [_page_answer(items)], script,
        prelude="window.SIGNAL_DESK_CONFIG = { apiBaseUrl: '' };\n",
    )
    assert seen["view"]["requests"] == [[f"/api/public/showcases/{TOKEN}", "omit", "no-referrer", "no-cache"]]
    assert seen["view"]["h1"] == "Новости ИИ" and seen["view"]["status"][1] is True
    assert seen["view"]["feed"] == [item["anchor"] for item in items]
    assert seen["images"] == [["https://site.example.test/api/images/cover.png"], [], []]

    # With an API origin of its own the API answers absolute covers, and a
    # relative one is not ours.
    absolute = _flow("/c/", f"#novosti-ii/{TOKEN}", [_page_answer(items[:1])], script)
    assert absolute["view"]["requests"][0][0] == f"https://api.example.test/api/public/showcases/{TOKEN}"
    assert absolute["images"] == [[]]


def test_a_failed_request_offers_another_try() -> None:
    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}", ["network", _page_answer([_item("2026-09-15-99999999")])],
        "await settle();\nconst failed = view();\n"
        "registry.showcaseRetry.fire('click');\nawait settle();\n"
        "console.log(JSON.stringify({ failed, after: view() }));",
    )
    failed, after = seen["failed"], seen["after"]
    assert failed["retry"] is False and "Не удалось загрузить" in failed["status"][0]
    assert after["retry"] is True and after["status"][1] is True
    assert after["feed"] == ["2026-09-15-99999999"]


def test_a_stored_link_or_cover_of_a_foreign_scheme_is_not_followed() -> None:
    bad = _item(
        "2026-09-15-99999999",
        image_url="javascript:alert(1)",
        body_ru="Заголовок\n\n<img src=x onerror=alert(1)>",
        source_links=[
            {"title": "плохой", "url": "javascript:alert(1)", "language": "en"},
            {"title": "хороший", "url": "https://news.site/ok", "language": "en"},
        ],
    )
    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}", [_page_answer([bad])],
        "await settle();\n"
        "const article = cards(registry.showcaseFeed)[0];\n"
        "console.log(JSON.stringify({\n"
        "  links: byTag(article, 'a').map((a) => [a.href, a.getAttribute('rel'), a.getAttribute('target'), a.textContent]),\n"
        "  images: byTag(article, 'img').map((i) => i.src),\n"
        "  text: byTag(article, 'p').map((p) => p.textContent),\n"
        "}));",
    )
    assert seen["links"] == [["https://news.site/ok", "noopener noreferrer", "_blank", "хороший"]]
    assert seen["images"] == []
    assert "<img src=x onerror=alert(1)>" in seen["text"]


def test_a_broken_cover_hides_itself() -> None:
    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}", [_page_answer([_item("2026-09-15-99999999")])],
        "await settle();\n"
        "const cover = byTag(cards(registry.showcaseFeed)[0], 'img')[0];\n"
        "const before = [cover.src, cover.hidden, cover.alt, cover.getAttribute('referrerpolicy')];\n"
        "cover.fire('error');\n"
        "console.log(JSON.stringify({ before, after: [cover.src, cover.hidden] }));",
    )
    assert seen["before"] == ["https://api.example.test/api/images/cover.png", False, "Пост 2026-09-15-99999999", "no-referrer"]
    assert seen["after"] == ["", True]


def test_the_cookie_notice_is_dismissed_for_good() -> None:
    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}", [_page_answer([])],
        "await settle();\nconst before = registry.cookieNotice.hidden;\n"
        "registry.cookieNoticeBtn.fire('click');\n"
        "console.log(JSON.stringify({ before, after: registry.cookieNotice.hidden, stored: storage['ainewsdesk.cookieNotice'] }));",
    )
    assert seen == {"before": False, "after": True, "stored": "1"}
    # The key the showcase and the landing keep: dismissed there, not shown here.
    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}", [_page_answer([])],
        "await settle();\nconsole.log(JSON.stringify({ hidden: registry.cookieNotice.hidden }));",
        prelude="storage['ainewsdesk.cookieNotice'] = '1';\n",
    )
    assert seen == {"hidden": True}


def test_a_reader_who_prefers_less_motion_is_not_scrolled_smoothly() -> None:
    anchor = "2026-09-14-1a2b3c4d"
    items = [_item(anchor)]
    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}/{anchor}", [_page_answer(items, focus=items[0])],
        "await settle();\nconsole.log(JSON.stringify(view()));",
        prelude="window.matchMedia = (query) => ({ matches: /prefers-reduced-motion: reduce/.test(query) });\n",
    )
    assert seen["target"] == [[anchor, {"behavior": "auto", "block": "start"}, 1]]


def test_a_new_link_in_the_same_tab_loads_the_page_again() -> None:
    """Opening another post's link in the same tab changes only the fragment,
    and a fragment change does not load the page: without this the reader
    stayed on the previous post. A fragment that names no showcase is left
    alone."""

    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}/2026-09-14-1a2b3c4d", [_page_answer([_item("2026-09-14-1a2b3c4d")])],
        "await settle();\n"
        "const log = [];\n"
        f"window.navigate('#novosti-ii/{TOKEN}/2026-09-14-1a2b3c4d'); log.push(reloads);\n"
        "window.navigate('#showcaseFeed'); log.push(reloads);\n"
        f"window.navigate('#novosti-ii/{TOKEN}'); log.push(reloads);\n"
        f"window.navigate('#novosti-ii/{TOKEN}/2026-09-15-99999999'); log.push(reloads);\n"
        f"window.navigate('#novosti-ii/{OTHER_TOKEN}'); log.push(reloads);\n"
        "console.log(JSON.stringify(log));",
    )
    assert seen == [0, 0, 0, 1, 2]


def test_the_skip_link_moves_the_focus_and_leaves_the_address() -> None:
    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}", [_page_answer([_item("2026-09-14-1a2b3c4d")])],
        "await settle();\n"
        "const event = registry.showcaseSkip.fire('click');\n"
        "console.log(JSON.stringify({ prevented: event.prevented, focused: registry.showcaseFeed.focused, hash: window.location.hash }));",
    )
    assert seen == {"prevented": True, "focused": 1, "hash": f"#novosti-ii/{TOKEN}"}


# --- the build, the host, the API origin -------------------------------------------


def test_the_page_is_a_row_of_the_build(tmp_path: Path) -> None:
    rows = {page.source: page for page in PAGES}
    page = rows["c/index.html"]
    assert page.english is None, "Russian only in v1 (design, «Принятые по умолчанию»)"
    assert page.assets == ("styles.css", "channel-showcase.js")
    for name in ("c/index.html", "c/.htaccess", "channel-showcase.js"):
        assert name in STATIC_ASSETS, name
    assert "channel-showcase.js" in DOCUMENT_ASSETS

    build_frontend("https://api.example.test", tmp_path, site_url="https://site.example.test")
    html = (tmp_path / "c" / "index.html").read_text(encoding="utf-8")
    for asset in ("styles.css", "channel-showcase.js"):
        digest = fe.sha256_prefix((tmp_path / asset).read_bytes())
        assert f"/{asset}?v={digest}" in html, asset
    assert "https://ainewsdesk.ru" not in html and "https://site.example.test/icon-512.png" in html
    assert (tmp_path / "c" / ".htaccess").read_bytes() == HTACCESS.read_bytes()
    assert not (tmp_path / "en" / "c").exists()
    # Not in the map of the site, and not hidden from crawlers either: a
    # `Disallow` would keep them from ever reading the noindex.
    assert "/c/" not in (tmp_path / "sitemap.xml").read_text(encoding="utf-8")
    assert "/c" not in (tmp_path / "robots.txt").read_text(encoding="utf-8")


def test_the_host_rule_is_scoped_to_its_directory_and_every_directive_is_guarded() -> None:
    """Every directive inside `<IfModule>`: a host without the module ignores
    it instead of answering 500. The headers hold in either addressing form;
    the rewrite serves the path form (`/c/<slug>/<token>`) and is harmless
    under the fragment form, where the browser asks only for `/c/`."""

    rules = HTACCESS.read_text(encoding="utf-8")
    assert "\r\n" not in rules
    directives = [line.strip() for line in rules.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    assert directives == [
        "<IfModule mod_headers.c>",
        'Header always set X-Robots-Tag "noindex, nofollow"',
        'Header always set Referrer-Policy "no-referrer"',
        '<FilesMatch "\\.html$">',
        'Header set Cache-Control "no-cache"',
        "</FilesMatch>",
        "</IfModule>",
        "<IfModule mod_rewrite.c>",
        "RewriteEngine On",
        "RewriteCond %{REQUEST_FILENAME} !-f",
        "RewriteRule ^[^/]+/[^/]+/?$ /c/index.html [L]",
        "</IfModule>",
    ], directives
    assert re.findall(r"(?<![\w.])/[\w./-]+", "\n".join(d for d in directives if d.startswith("Rewrite"))) == ["/c/index.html"]
    assert "http" not in rules.lower().replace("x-robots-tag", "")


def test_the_api_origin_serves_the_page_for_local_development(settings, service) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    for path in ("/c", "/c/", f"/c/novosti-ii/{TOKEN}", f"/c/%D0%BD%D0%BE%D0%B2/{OTHER_TOKEN}"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.headers["cache-control"] == "no-store", path
        assert 'id="showcaseFeed"' in response.text, path
    script = client.get("/channel-showcase.js")
    assert script.status_code == 200
    assert script.headers["cache-control"] == "no-store"
    assert "javascript" in script.headers["content-type"]
    assert "parseShowcaseAddress" in script.text
    # Two segments only: anything deeper is not a showcase address.
    assert client.get(f"/c/novosti-ii/{TOKEN}/extra").status_code == 404


def test_the_upload_and_the_smoke_test_carry_the_page() -> None:
    workflow = [line.strip() for line in (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8").splitlines()]
    document = workflow.index("put dist/frontend/index.html index.html")
    directory = workflow.index("-mkdir c")
    for line in (
        "put dist/frontend/channel-showcase.js channel-showcase.js",
        "put dist/frontend/c/.htaccess c/.htaccess",
        "put dist/frontend/c/index.html c/index.html",
    ):
        assert line in workflow, line
        assert workflow.index(line) < document, line
    assert directory < workflow.index("put dist/frontend/c/.htaccess c/.htaccess")
    # The script before the page that loads it.
    assert workflow.index("put dist/frontend/channel-showcase.js channel-showcase.js") < workflow.index(
        "put dist/frontend/c/index.html c/index.html"
    )

    smoke = (ROOT / "deploy" / "smoke-test.sh").read_text(encoding="utf-8")
    assert '"$FRONTEND_URL/channel-showcase.js"' in smoke
    assert '"$FRONTEND_URL/c/"' in smoke
    assert '"$FRONTEND_URL/c/smoke-probe/smokeprobe000000000000"' in smoke
    assert '"$API_BASE_URL/api/public/showcases/smokeprobe000000000000"' in smoke
    # The path form is reported, not failed: the host may not run the rule yet (P-2).
    start = smoke.index("# The path form of a showcase address")
    probe = smoke[start : smoke.index("\n  fi", start)]
    assert "WARN" in probe and "exit" not in probe
    assert "grep --fixed-strings --quiet" not in smoke
