"""The channel showcase page, `/c/` (`channel-showcase-v1`, OR-7, step 8).

A reader who followed a link out of a moderator's channel lands here with the
token in the address -- in the fragment (`/c/#<slug>/<token>[/<anchor>]`) or
in the path (`/c/<slug>/<token>[#<anchor>]`), and the page reads both forever,
because a link in a MAX message is never edited. The token is a capability, so
the page hands its address to nobody: no indexing, no Referer, no canonical,
Metrika told a sanitised address, the API asked without cookies. Text reaches
the page through `textContent` only; a link only when it is http or https.

The markup and the build are read as text; the script runs under node over a
fake window, as the console's tests do.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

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
    for element_id in ("showcaseTitle", "showcaseKind", "showcaseStatus", "showcaseRetry", "showcaseFocus", "showcaseFeed", "showcaseMore"):
        assert f'id="{element_id}"' in page, element_id
    # Closed is `hidden` until the script says otherwise.
    for element_id in ("showcaseRetry", "showcaseFocus", "showcaseMore"):
        tag = re.search(rf'<[a-z]+\b[^>]*id="{element_id}"[^>]*>', page).group(0)
        assert " hidden" in tag, element_id
    assert re.search(r'id="showcaseStatus"[^>]*role="status"', page) or re.search(r'role="status"[^>]*id="showcaseStatus"', page)
    assert 'class="skip-link" id="showcaseSkip" href="#showcaseFeed"' in page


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
    # No share buttons: forwarding is accepted, not encouraged (design D8).
    assert "navigator.share" not in script and "share-btn" not in script


def test_closed_is_hidden_on_this_page() -> None:
    """The page loads `styles.css` alone, which has no global rule for
    `[hidden]` (an author `display` -- `.btn`, `.notice`, `.cookie-notice` --
    beats the attribute). «Показать ещё» and the cookie notice stayed on
    screen without this one, scoped to the page."""

    css = fe.styles()
    assert ".showcase-page [hidden] { display: none !important; }" in css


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
    assert seen == [
        ["p", "", "Первый абзац <b>не</b> разметка."],
        ["h3", "text-heading", "Что это значит:"],
        ["p", "", "Вывод."],
    ]


# --- the page at work (node) -------------------------------------------------------

FAKE_PAGE = r"""
const registry = {};
function el(tag) {
  const node = {
    tagName: String(tag).toUpperCase(), children: [], parent: null, attrs: {}, classes: new Set(), listeners: {},
    textContent: '', hidden: false, disabled: false, src: '', href: '', alt: '', scrolled: null, focused: 0,
    append(...nodes) { nodes.forEach((c) => { c.parent = this; this.children.push(c); }); },
    appendChild(c) { this.append(c); return c; },
    replaceChildren(...nodes) { this.children = []; this.append(...nodes); },
    setAttribute(name, value) { this.attrs[name] = String(value); if (name === 'id') this.id = String(value); },
    getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; },
    removeAttribute(name) { delete this.attrs[name]; if (name === 'src') this.src = ''; },
    addEventListener(type, handler) { (this.listeners[type] = this.listeners[type] || []).push(handler); },
    fire(type) { const event = { target: this, prevented: false, preventDefault() { this.prevented = true; } }; (this.listeners[type] || []).forEach((handler) => handler(event)); return event; },
    scrollIntoView(options) { this.scrolled = options; },
    focus() { this.focused += 1; },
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
globalThis.document = { title: 'Витрина канала — AI News Desk', createElement: el, getElementById: (id) => registry[id] || null };
for (const id of ['showcaseSkip', 'showcaseTitle', 'showcaseKind', 'showcaseStatus', 'showcaseRetry', 'showcaseFocus', 'showcaseFeed', 'showcaseMore', 'cookieNotice', 'cookieNoticeBtn']) {
  el('div').id = id;
}
registry.showcaseRetry.hidden = true;
registry.showcaseFocus.hidden = true;
registry.showcaseMore.hidden = true;
const replaced = [];
const storage = {};
const requests = [];
let responses = [];
let reloads = 0;
const windowListeners = {};
globalThis.window = {
  addEventListener(type, handler) { (windowListeners[type] = windowListeners[type] || []).push(handler); },
  navigate(hash) { this.location.hash = hash; (windowListeners.hashchange || []).forEach((handler) => handler({})); },
  SIGNAL_DESK_CONFIG: { apiBaseUrl: 'https://api.example.test/' },
  location: { pathname: PATHNAME, hash: HASH, search: '', origin: 'https://site.example.test', reload() { reloads += 1; } },
  history: { replaceState(state, title, url) { replaced.push(url); } },
  localStorage: { getItem: (k) => (k in storage ? storage[k] : null), setItem: (k, v) => { storage[k] = String(v); } },
  matchMedia: () => ({ matches: false }),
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
function view() {
  const $ = (id) => registry[id];
  return {
    title: document.title,
    h1: $('showcaseTitle').textContent,
    kind: [$('showcaseKind').textContent, $('showcaseKind').hidden],
    status: [$('showcaseStatus').textContent, $('showcaseStatus').hidden],
    retry: $('showcaseRetry').hidden,
    more: $('showcaseMore').hidden,
    busy: $('showcaseFeed').getAttribute('aria-busy'),
    focusHidden: $('showcaseFocus').hidden,
    feed: cards($('showcaseFeed')).map((a) => a.id),
    focus: cards($('showcaseFocus')).map((a) => a.id),
    target: walk($('showcaseFeed')).concat(walk($('showcaseFocus'))).filter((n) => n.classes.has('is-shared-target')).map((n) => [n.id, n.scrolled, n.focused]),
    replaced: [...replaced],
    requests: requests.map((r) => [r.url, r.init.credentials, r.init.referrerPolicy, r.init.cache]),
  };
}
"""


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


def _page_answer(items: list[dict], *, focus: dict | None = None, next_cursor: str | None = None, slug: str = "novosti-ii") -> dict:
    return {
        "status": 200,
        "body": {
            "channel": {"title": "Новости ИИ", "kind": "max", "slug": slug},
            "items": items,
            "focus": focus,
            "next_cursor": next_cursor,
        },
    }


def _flow(pathname: str, hash_: str, answers: list, body: str, *, prelude: str = "") -> dict:
    """The whole script over the fake page; `prelude` runs before it does."""

    harness = (
        f"const PATHNAME = {json.dumps(pathname)};\nconst HASH = {json.dumps(hash_)};\n"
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
    items = [_item("2026-09-15-99999999"), _item(anchor), _item("digest-2026-09-13")]
    seen = _flow(
        "/c/", f"#old-name/{TOKEN}/{anchor}",
        [_page_answer(items, focus=items[1], next_cursor="2026-09-13T08:00:00|4")],
        "await settle();\nconsole.log(JSON.stringify(view()));",
    )
    assert seen["requests"] == [[
        f"https://api.example.test/api/public/showcases/{TOKEN}?limit=10&focus={anchor}", "omit", "no-referrer", "no-cache",
    ]]
    assert seen["replaced"] == [f"/c/#novosti-ii/{TOKEN}/{anchor}"]
    assert seen["h1"] == "Новости ИИ"
    assert "Новости ИИ" in seen["title"] and "AI News Desk" in seen["title"]
    assert seen["kind"] == ["Публикации канала в MAX", False]
    assert seen["feed"] == ["2026-09-15-99999999", anchor, "digest-2026-09-13"]
    # On the first page: highlighted and scrolled to where it stands, not repeated.
    assert seen["focusHidden"] is True and seen["focus"] == []
    assert seen["target"] == [[anchor, {"behavior": "smooth", "block": "start"}, 1]]
    assert seen["more"] is False and seen["status"][1] is True and seen["retry"] is True
    assert seen["busy"] == "false"


def test_a_path_link_opens_the_same_page_and_a_right_name_is_left_alone() -> None:
    items = [_item("2026-09-15-99999999")]
    seen = _flow(
        f"/c/novosti-ii/{TOKEN}", "", [_page_answer(items)],
        "await settle();\nconsole.log(JSON.stringify(view()));",
    )
    assert seen["requests"][0][0] == f"https://api.example.test/api/public/showcases/{TOKEN}?limit=10"
    assert seen["replaced"] == []
    assert seen["feed"] == ["2026-09-15-99999999"]
    assert seen["more"] is True, "no next page, no «Показать ещё»"
    assert seen["target"] == []

    wrong = _flow(
        f"/c/old/{TOKEN}", "#digest-2026-09-13",
        [_page_answer([_item("digest-2026-09-13")], focus=_item("digest-2026-09-13"))],
        "await settle();\nconsole.log(JSON.stringify(view()));",
    )
    assert wrong["replaced"] == [f"/c/novosti-ii/{TOKEN}#digest-2026-09-13"]


def test_a_post_beyond_the_first_page_is_shown_first_and_not_twice() -> None:
    anchor = "2026-08-01-abcdef12"
    first = [_item("2026-09-15-99999999")]
    focus = _item(anchor)
    second = [_item("2026-09-01-11111111"), _item(anchor)]
    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}/{anchor}",
        [_page_answer(first, focus=focus, next_cursor="2026-09-15T07:00:00|9"), _page_answer(second)],
        "await settle();\nconst before = view();\n"
        "registry.showcaseMore.fire('click');\nawait settle();\n"
        "console.log(JSON.stringify({ before, after: view() }));",
    )
    before, after = seen["before"], seen["after"]
    assert before["focusHidden"] is False and before["focus"] == [anchor]
    assert before["target"] == [[anchor, {"behavior": "smooth", "block": "start"}, 1]]
    assert after["requests"][1][0] == (
        f"https://api.example.test/api/public/showcases/{TOKEN}?limit=10&cursor=2026-09-15T07%3A00%3A00%7C9"
    )
    assert after["feed"] == ["2026-09-15-99999999", "2026-09-01-11111111"]
    assert after["more"] is True


def test_a_link_to_a_post_that_left_the_showcase_says_so() -> None:
    seen = _flow(
        "/c/", f"#novosti-ii/{TOKEN}/2026-09-14-1a2b3c4d",
        [_page_answer([_item("2026-09-15-99999999")], focus=None)],
        "await settle();\nconsole.log(JSON.stringify(view()));",
    )
    assert seen["status"][1] is False and "больше нет" in seen["status"][0]
    assert seen["feed"] == ["2026-09-15-99999999"]


def test_an_empty_showcase_says_so() -> None:
    seen = _flow("/c/", f"#novosti-ii/{TOKEN}", [_page_answer([])], "await settle();\nconsole.log(JSON.stringify(view()));")
    assert seen["status"][1] is False and "ничего не вышло" in seen["status"][0]
    assert seen["feed"] == [] and seen["more"] is True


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
    assert seen["view"]["requests"] == [[f"/api/public/showcases/{TOKEN}?limit=10", "omit", "no-referrer", "no-cache"]]
    assert seen["view"]["h1"] == "Новости ИИ" and seen["view"]["status"][1] is True
    assert seen["view"]["feed"] == [item["anchor"] for item in items]
    assert seen["images"] == [["https://site.example.test/api/images/cover.png"], [], []]

    # With an API origin of its own the API answers absolute covers, and a
    # relative one is not ours.
    absolute = _flow("/c/", f"#novosti-ii/{TOKEN}", [_page_answer(items[:1])], script)
    assert absolute["view"]["requests"][0][0] == f"https://api.example.test/api/public/showcases/{TOKEN}?limit=10"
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
