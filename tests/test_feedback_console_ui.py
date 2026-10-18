"""The sources of a draft of the search on the desk (step DS-4.2; change `discovery-feedback-v1`).

`docs/discovery/12-topic-intake-ux.md` U2 (г), `docs/design/material-guide.ru.md`; decision R-D24.
The answers below are the shape `FeedbackDesk` writes (`app/discovery/feedback.py`), so the section
reads the service's own words.

- **Where**: «Источники» of a draft whose `discovery` came with it -- drawn after the plain list,
  which a draft of v1 keeps as it was.
- **What a source says**: its site, how old, its language, «старше N ч», «ещё N о том же»,
  «Почему» from the ranking's codes and the brief's own words, «вне каталога», a mark in force.
- **Actions**: «Не по теме…» -- a menu of the six reasons, arrows and `Esc`; «Другое…» takes the
  owner's words; «Отменить»; «Исключить сайт…» asks first, with the topic or the niche;
  «Добавить в каталог»; «Перегенерировать без них» asks first and follows the job.
- **Text, never markup**: a headline, a site, the owner's words stay strings; a link is an
  `http`/`https` address alone, in a new tab, `noopener noreferrer`.
- **Red is a failure alone**, and the overview of every owner offers nothing.

The scripts run in node over a small fake DOM; nothing reaches a network.
"""

from __future__ import annotations

import json
import re

from app.api import errors as api_errors
from app.discovery import feedback as fb
from tests import _frontend as fe
from tests.test_console_palette import ERROR_MARKS

NODE_TIMEOUT = 30
SECTION_START = "// --- The sources of a draft of the search (step DS-4.2)"
SECTION_END = "// --- Level P: the administrator's check"
XSS = '<img src=x onerror="globalThis.pwned = 1">'
PATH = "/api/moderation/discovery/drafts/d-1"
DYNAMIC_KEYS = (
    *(f"deskSources.reason.{reason}" for reason in fb.REASONS),
    *(f"deskSources.reasonShort.{reason}" for reason in fb.REASONS),
    *(f"deskSources.grade.{grade}" for grade in fb.GRADES),
    *(
        f"deskSources.signal.{signal}"
        for signal in (fb.SIGNAL_FIRST_HAND, fb.SIGNAL_FRESH, fb.SIGNAL_TOP_UP, fb.SIGNAL_LANGUAGE_FILLED)
    ),
    *(f"deskSources.story.{form}" for form in ("one", "few", "many")),
)


def _section() -> str:
    return fe.function_body(fe.script(), SECTION_START, SECTION_END)


def _dom() -> str:
    """Enough of the DOM for the section: elements with parents, attributes, events, focus and two selectors."""

    return r"""
const created = [];
function hasClass(node, name) { return String(node.className || "").split(/\s+/).includes(name) || node.classes.has(name); }
function el(tag) {
  const node = {
    tag, children: [], attrs: {}, listeners: {}, className: "", value: "", disabled: false, id: "", checked: false,
    type: "", maxLength: -1, name: "", hidden: false, start: 1, parent: null, title: "",
    innerHTMLWrites: 0, classes: new Set(), focused: 0, _text: "",
    get textContent() { return this._text + this.children.map((child) => child.textContent).join(""); },
    set textContent(value) { this._text = String(value); this.children = []; },
    get innerHTML() { return ""; },
    set innerHTML(value) { this.innerHTMLWrites += 1; },
    append(...nodes) { nodes.forEach((child) => this.appendChild(child)); },
    appendChild(child) { if (child.parent) child.remove(); child.parent = this; this.children.push(child); return child; },
    replaceChildren(...nodes) { this.children.forEach((child) => { child.parent = null; }); this.children = []; nodes.forEach((child) => this.appendChild(child)); },
    remove() { if (this.parent) { this.parent.children = this.parent.children.filter((child) => child !== this); this.parent = null; } },
    setAttribute(name, value) { this.attrs[name] = String(value); },
    getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; },
    removeAttribute(name) { delete this.attrs[name]; },
    addEventListener(type, handler) { (this.listeners[type] = this.listeners[type] || []).push(handler); },
    fire(type, event) { (this.listeners[type] || []).forEach((handler) => handler(Object.assign({ target: this, preventDefault() {} }, event || {}))); },
    click() { this.fire("click"); },
    focus() { this.focused += 1; document.activeElement = this; },
    contains(other) { return walk(this).includes(other); },
    querySelectorAll(selector) {
      const role = /^\[role="([\w-]+)"\]$/.exec(selector);
      const cls = /^\.([\w-]+)$/.exec(selector);
      return walk(this).filter((other) => other !== this && (role ? other.attrs.role === role[1] : cls ? hasClass(other, cls[1]) : false));
    },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
  };
  Object.defineProperty(node, "classList", { get() {
    return {
      add: (name) => node.classes.add(name),
      remove: (name) => node.classes.delete(name),
      contains: (name) => hasClass(node, name),
      toggle: (name, on) => { const next = on === undefined ? !node.classes.has(name) : Boolean(on); if (next) node.classes.add(name); else node.classes.delete(name); return next; },
    };
  } });
  created.push(node);
  return node;
}
function walk(node, out = []) { out.push(node); (node.children || []).forEach((child) => walk(child, out)); return out; }
const byId = {};
globalThis.document = {
  createElement: el,
  getElementById: (id) => (byId[id] = byId[id] || Object.assign(el("div"), { id })),
  activeElement: null,
};
globalThis.window = { confirm: () => true };
"""


def _harness(body: str, *, language: str = "ru") -> str:
    script = fe.script()
    return (
        _dom()
        + "const t = (key, params) => (params ? `${key} ${JSON.stringify(params)}` : key);\n"
        + f"let currentLanguage = {json.dumps(language)};\n"
        + "function dateLocale() { return currentLanguage === 'en' ? 'en-GB' : 'ru-RU'; }\n"
        + "let scopeAll = false;\nlet actionInFlight = false;\nlet selectedDraftId = 'd-1';\nlet pendingDrafts = [];\n"
        + "const seen = { requests: [], toasts: [], confirms: [], jobs: [], loads: [], busy: [] };\n"
        + "const answers = {};\n"
        + "async function apiFetch(url, options) {\n"
        + "  const method = (options && options.method) || 'GET';\n"
        + "  const body = options && options.body ? JSON.parse(options.body) : null;\n"
        + "  seen.requests.push([method, url, body]);\n"
        + "  let answer = answers[`${method} ${url.split('?')[0]}`];\n"
        + "  if (typeof answer === 'function') answer = answer(body);\n"
        + "  if (answer instanceof Error) throw answer;\n"
        + "  return answer === undefined ? {} : JSON.parse(JSON.stringify(answer));\n"
        + "}\n"
        + "function refusal(code, message, status = 409) { return Object.assign(new Error(message), { code, status }); }\n"
        + "function showToast(text, tone) { seen.toasts.push([text, tone || 'info']); }\n"
        + "function ownerScopeIsAll() { return scopeAll; }\n"
        + "function refusedByOverview() { if (!scopeAll) return false; seen.toasts.push(['owner.singleOnly', 'info']); return true; }\n"
        + "function setActionBusy(busy) { actionInFlight = busy; seen.busy.push(busy); }\n"
        + "const deskJobs = { name: 'desk' };\n"
        + "async function trackJob(tracker, kind, key, work) { seen.jobs.push([tracker.name, kind, key]); return work(); }\n"
        + "async function loadDeskDates() { seen.loads.push('dates'); }\n"
        + "async function loadPendingDrafts() { seen.loads.push('drafts'); }\n"
        + fe.function_body(script, "function safeExternalHref(", "function briefCategoryLabel(")
        + fe.function_body(script, "function discoveryNode(", "function discoveryChip(")
        + fe.function_body(script, "function uniqueSourceLinks(", "function appendSourceListItem(")
        + _section()
        + "\nconst tick = () => new Promise((resolve) => setTimeout(resolve, 0));\n"
        + "const box = document.getElementById('draftSources');\n"
        + "const words = () => walk(box).map((node) => node._text).filter(Boolean);\n"
        + "const buttons = () => walk(box).filter((node) => node.tag === 'button');\n"
        + "const byLabel = (label) => buttons().filter((node) => node._text === label);\n"
        + "const links = () => walk(box).filter((node) => node.tag === 'a');\n"
        + "const markup = () => created.filter((node) => node.innerHTMLWrites || ['img', 'script'].includes(node.tag)).length;\n"
        + "\n(async () => {\n"
        + body
        + "\n})().catch((error) => { console.log(JSON.stringify({ crash: String(error && error.stack || error) })); });\n"
    )


def _run(body: str, *, language: str = "ru", **values) -> dict:
    for name, value in values.items():
        body = body.replace(f"@@{name}@@", json.dumps(value, ensure_ascii=False))
    assert "@@" not in body
    out = json.loads(fe.run_node(_harness(body, language=language), timeout=NODE_TIMEOUT))
    assert "crash" not in out, out.get("crash")
    return out


URLS = ("https://alpha.example.test/news/1", "javascript:alert(1)", "https://omega.example.test/news/3", "https://beta.example.test/news/4")


def _source(url: str, host: str, **changes) -> dict:
    source = {
        "url": url, "host": host, "language": "ru", "age_hours": 5, "story_more": 0,
        "why": {"grade": "on_topic", "aspect": None, "signals": [], "window_extended": False},
        "catalog": "in", "site_excluded": False, "site_marks": 0, "mark": None,
    }
    source.update(changes)
    return source


def _draft(*, marked: bool = False, pool: bool = True, regenerate: bool = True) -> dict:
    sources = [
        _source(
            URLS[0], "alpha.example.test", story_more=3,
            why={"grade": "main", "aspect": {"ru": "ставка ЦБ", "en": "key rate"}, "signals": ["first_hand", "fresh"], "window_extended": True},
        ),
        _source(URLS[1], "beta.example.test", catalog="out"),
        _source(URLS[2], "omega.example.test", mark={"id": 7, "reason": "advertising", "note": None, "at": "2026-08-03T07:00:00"} if marked else None),
        _source(URLS[3], "beta.example.test", site_marks=6),
    ]
    if not pool:
        for source in sources:
            source.update(age_hours=None, language=None, why=None, story_more=0)
    return {
        "draft_id": "d-1",
        "topic_label": "Рынок жилья",
        "topic_label_en": "Housing",
        "source_links": [
            {"title": XSS, "url": URLS[0], "language": "ru"},
            {"title": "Вторая новость", "url": URLS[1], "language": "ru"},
            {"title": "Третья новость", "url": URLS[2], "language": "ru"},
            {"title": "Четвёртая новость", "url": URLS[3], "language": "ru"},
        ],
        "discovery": {
            "run_id": "run-1", "attempt": 1, "topic": "housing", "post_date": "2026-08-03", "pool": pool, "window_hours": 48,
            "sources": sources, "marked": 1 if marked else 0, "can_regenerate_without": bool(marked and pool and regenerate),
        },
    }


def _answer(draft: dict, **extra) -> dict:
    return {"draft_id": "d-1", "discovery": draft["discovery"], **extra}


# --- the markup and the words -------------------------------------------------------------------------


def test_the_desk_draws_the_sources_of_a_draft_after_its_plain_list() -> None:
    body = fe.function_body(fe.script(), "function renderDraftDetails(", "async function loadDecisionEvents(")
    assert body.count('if (typeof renderDraftSources === "function") renderDraftSources(') == 2
    assert body.index("draft.source_links,") < body.index("renderDraftSources(draft);")
    script = fe.script()
    refresh = script[script.index("function refreshExpansionStates(") : script.index('setExpansionState("digestSourcesState"')]
    assert 'getAttribute("data-marked")' in refresh and '"panel.sourcesMarked"' in refresh


def test_every_label_of_the_section_is_in_both_dictionaries() -> None:
    i18n = fe.i18n()
    ru = i18n[i18n.index("  ru: {") : i18n.index("  en: {")]
    en = i18n[i18n.index("  en: {") :]
    # «ещё N о том же» is named by its plural forms (`feedbackPlural`), not by the prefix the section passes.
    keys = (set(re.findall(r'"(deskSources\.[\w.]+)"', _section())) - {"deskSources.story"}) | set(DYNAMIC_KEYS)
    keys |= {"panel.sourcesMarked"}
    keys |= {f"error.{code}" for _rule, _status, code in api_errors._RULES if code in ("discovery_not_pool_draft", "discovery_nothing_marked", "source_mark_invalid")}
    assert {"deskSources.offTopic", "deskSources.excludeText", "deskSources.regenerateConfirm", "error.discovery_nothing_marked"} <= keys
    missing = [key for key in sorted(keys) if f'"{key}"' not in ru or f'"{key}"' not in en]
    assert not missing, missing
    ru_values = dict(re.findall(r'^    "(deskSources\.[\w.]+)": "(.*)",$', ru, re.M))
    en_values = dict(re.findall(r'^    "(deskSources\.[\w.]+)": "(.*)",$', en, re.M))
    assert ru_values.keys() == en_values.keys()
    for key, value in en_values.items():
        assert not re.search(r"[А-Яа-яЁё]", value), key
        assert sorted(re.findall(r"\{(\w+)\}", value)) == sorted(re.findall(r"\{(\w+)\}", ru_values[key])), key
    # The words of the client never name the systems: no «v1», no «v2».
    for value in (*ru_values.values(), *en_values.values()):
        assert not re.search(r"\bv[12]\b", value), value
    # The six reasons of FB-03, in `12` U2 (г)'s words.
    assert [ru_values[f"deskSources.reason.{reason}"] for reason in fb.REASONS] == [
        "Не по теме", "Устарело", "Реклама", "Повтор", "Ненадёжный источник", "Другое…",
    ]


def test_the_section_writes_text_never_markup() -> None:
    section = _section()
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert sink not in section, sink


def test_every_class_the_section_draws_has_a_rule_and_none_is_red() -> None:
    css = fe.styles()
    defined = set(re.findall(r"\.([A-Za-z][\w-]*)", css))
    used: set[str] = set()
    for value in re.findall(r'discovery(?:Node|Button)\([^,]+, "([^"]+)"', _section()):
        used.update(value.split())
    used.update(re.findall(r'discoveryButton\([^)]*?"(auth-link|btn)"', _section()))
    assert {"feedback-source", "feedback-source__meta", "feedback-source__why", "feedback-menu", "feedback-panel", "feedback-marked"} <= used
    assert used <= defined, sorted(used - defined)
    stripped = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", stripped):
        if ".feedback-" not in selectors:
            continue
        assert not any(mark in body for mark in ERROR_MARKS), selectors


def test_the_section_reads_the_words_of_the_service() -> None:
    section = _section()
    reasons = re.findall(r'"(\w+)"', re.search(r"const SOURCE_REASONS = \[(.*?)\];", section).group(1))
    assert reasons == list(fb.REASONS)
    assert re.search(r'const SOURCE_REASON_OTHER = "(\w+)";', section).group(1) == fb.REASON_OTHER
    assert int(re.search(r"const SOURCE_NOTE_MAX = (\d+);", section).group(1)) == fb.NOTE_MAX_CHARS
    assert re.findall(r'"(\w+)"', re.search(r"const SOURCE_GRADES = \[(.*?)\];", section).group(1)) == list(fb.GRADES)
    assert set(re.findall(r'"(\w+)"', re.search(r"const SOURCE_SIGNALS = \[(.*?)\];", section).group(1))) == {
        fb.SIGNAL_FIRST_HAND, fb.SIGNAL_FRESH, fb.SIGNAL_TOP_UP, fb.SIGNAL_LANGUAGE_FILLED,
    }
    assert int(re.search(r"const SOURCE_TRUST_MARKS = (\d+);", section).group(1)) == fb.TRUST_MARKS_MIN
    stale = set(re.findall(r'"(\w+)"', re.search(r"const SOURCE_STALE_CODES = new Set\(\[(.*?)\]\);", section, re.S).group(1)))
    assert stale <= {code for _rule, _status, code in api_errors._RULES}


# --- the section in node ------------------------------------------------------------------------------


def test_the_sources_are_drawn_as_text_with_links_only_to_the_web() -> None:
    out = _run(
        "const draft = @@draft@@;\n"
        "renderDraftSources(draft);\n"
        "const link = links()[0];\n"
        "console.log(JSON.stringify({\n"
        "  words: words(), links: links().length, href: link.getAttribute('href'), target: link.getAttribute('target'),\n"
        "  rel: link.getAttribute('rel'), marked: box.getAttribute('data-marked'),\n"
        "  labels: buttons().map((node) => [node._text, node.getAttribute('aria-label')]),\n"
        "  menus: walk(box).filter((node) => node.attrs.role === 'menu').map((node) => node.hidden),\n"
        "  markup: markup(), pwned: globalThis.pwned === undefined ? null : globalThis.pwned,\n"
        "}));",
        draft=_draft(),
    )

    words = out["words"]
    assert XSS in words and "Вторая новость" in words
    # A link only for an `http`/`https` address; `javascript:` stays a headline.
    assert (out["links"], out["href"], out["target"], out["rel"]) == (3, URLS[0], "_blank", "noopener noreferrer")
    assert ' deskSources.newTab' in words
    # «домен · давность · язык», «старше N ч» past the owner's window, the story, «Почему».
    assert 'alpha.example.test · deskSources.ageHours {"count":5} · RU · deskSources.older {"hours":48}' in words
    assert 'deskSources.story.few {"count":3}' in words
    assert 'deskSources.why {"reasons":"ставка ЦБ · deskSources.signal.first_hand · deskSources.signal.fresh"}' in words
    assert 'deskSources.why {"reasons":"deskSources.grade.on_topic"}' in words
    # A site outside the catalogue offers «Добавить в каталог»; a site lowered by six marks says so (R-D24, FB-07).
    assert words.count("deskSources.offCatalog") == 1
    assert 'deskSources.siteLowered {"count":6}' in words
    labels = dict(out["labels"])
    assert labels["deskSources.addCatalog"] == 'deskSources.addCatalogFor {"host":"beta.example.test"}'
    assert ["deskSources.offTopic", 'deskSources.offTopicFor {"title":"' + XSS.replace('"', '\\"') + '"}'] in out["labels"]
    # The six reasons stand in closed menus until asked; nothing is marked, nothing to regenerate.
    assert out["menus"] == [True, True, True, True] and out["marked"] == "0"
    assert "deskSources.regenerateWithout" not in words
    assert (out["markup"], out["pwned"]) == (0, None)


def test_the_menu_of_reasons_sends_a_mark_and_the_answer_redraws_the_source() -> None:
    out = _run(
        "const draft = @@draft@@;\n"
        "pendingDrafts = [draft];\n"
        "answers['POST ' + @@path@@ + '/marks'] = @@marked@@;\n"
        "renderDraftSources(draft);\n"
        "const menuButton = () => byLabel('deskSources.offTopic')[2];\n"
        "const menu = () => menuButton().parent.children[1];\n"
        "menuButton().click();\n"
        "const opened = { hidden: menu().hidden, expanded: menuButton().getAttribute('aria-expanded'), focus: document.activeElement._text };\n"
        "menu().fire('keydown', { key: 'ArrowDown' });\n"
        "const second = document.activeElement._text;\n"
        "menu().fire('keydown', { key: 'Escape' });\n"
        "const closed = { hidden: menu().hidden, expanded: menuButton().getAttribute('aria-expanded'), focus: document.activeElement === menuButton() };\n"
        "menuButton().click();\n"
        "menu().children[2].children[0].click();\n"
        "await tick(); await tick();\n"
        "console.log(JSON.stringify({ opened, second, closed, requests: seen.requests, words: words(), toasts: seen.toasts,\n"
        "  focus: document.activeElement._text, marked: box.getAttribute('data-marked'), listed: pendingDrafts[0].discovery.marked,\n"
        "  regenerate: byLabel('deskSources.regenerateWithout').length }));",
        draft=_draft(), marked=_answer(_draft(marked=True)), path=PATH,
    )

    assert out["opened"] == {"hidden": False, "expanded": "true", "focus": "deskSources.reason.off_topic"}
    assert out["second"] == "deskSources.reason.outdated"
    assert out["closed"] == {"hidden": True, "expanded": "false", "focus": True}
    assert out["requests"] == [["POST", f"{PATH}/marks", {"url": URLS[2], "reason": "advertising", "note": None}]]
    assert 'deskSources.marked {"reason":"deskSources.reasonShort.advertising"}' in out["words"]
    assert 'deskSources.markedNotice {"count":1}' in out["words"]
    assert out["toasts"] == [["deskSources.saved", "success"]]
    # The focus comes back to the source's own «Отменить»; the desk's list keeps the new answer.
    assert out["focus"] == "deskSources.unmark"
    assert (out["marked"], out["listed"], out["regenerate"]) == ("1", 1, 1)


def test_other_takes_the_owners_words_and_undo_withdraws_the_mark() -> None:
    out = _run(
        "const draft = @@draft@@;\n"
        "answers['POST ' + @@path@@ + '/marks'] = @@marked@@;\n"
        "answers['DELETE ' + @@path@@ + '/marks/7'] = @@unmarked@@;\n"
        "renderDraftSources(draft);\n"
        "const menuButton = byLabel('deskSources.offTopic')[2];\n"
        "menuButton.click();\n"
        "menuButton.parent.children[1].children[5].children[0].click();\n"
        "const input = walk(box).find((node) => node.tag === 'input');\n"
        "const field = { focused: document.activeElement === input, max: input.maxLength, label: walk(box).find((node) => node.tag === 'label')._text };\n"
        "input.value = '  Это <b>реклама</b> застройщика  ';\n"
        "byLabel('deskSources.otherSave')[0].click();\n"
        "await tick(); await tick();\n"
        "const afterMark = { words: words(), panels: walk(box).filter((node) => String(node.className).includes('feedback-panel')).length };\n"
        "byLabel('deskSources.unmark')[0].click();\n"
        "await tick(); await tick();\n"
        "console.log(JSON.stringify({ field, afterMark, requests: seen.requests, focus: document.activeElement._text, toasts: seen.toasts }));",
        draft=_draft(),
        marked=_answer(_draft(marked=True) | {"discovery": {**_draft(marked=True)["discovery"], "sources": [
            *_draft()["discovery"]["sources"][:2],
            _source(URLS[2], "omega.example.test", mark={"id": 7, "reason": "other", "note": "Это <b>реклама</b> застройщика", "at": "x"}),
            _draft()["discovery"]["sources"][3],
        ]}}),
        unmarked=_answer(_draft()), path=PATH,
    )

    assert out["field"] == {"focused": True, "max": fb.NOTE_MAX_CHARS, "label": "deskSources.otherField"}
    assert out["requests"][0] == ["POST", f"{PATH}/marks", {"url": URLS[2], "reason": "other", "note": "Это <b>реклама</b> застройщика"}]
    # The owner's words are text: the markup in them stays a string.
    assert 'deskSources.markedNote {"reason":"deskSources.reasonShort.other","note":"Это <b>реклама</b> застройщика"}' in out["afterMark"]["words"]
    assert out["afterMark"]["panels"] == 0
    assert out["requests"][1] == ["DELETE", f"{PATH}/marks/7", None]
    assert out["focus"] == "deskSources.offTopic"
    assert out["toasts"] == [["deskSources.saved", "success"], ["deskSources.unmarked", "success"]]


def test_excluding_a_site_asks_first_with_the_topic_or_the_niche() -> None:
    excluded = _draft()
    excluded["discovery"]["sources"][0] = {**excluded["discovery"]["sources"][0], "site_excluded": True}
    out = _run(
        "const draft = @@draft@@;\n"
        "answers['POST ' + @@path@@ + '/excluded'] = @@excluded@@;\n"
        "renderDraftSources(draft);\n"
        "byLabel('deskSources.exclude')[0].click();\n"
        "const radios = walk(box).filter((node) => node.tag === 'input' && node.type === 'radio');\n"
        "const opened = walk(box).find((node) => node.tag === 'div' && String(node.className).includes('feedback-panel'));\n"
        "const panel = { words: walk(opened).map((node) => node._text).filter(Boolean), checked: radios.map((radio) => [radio.value, radio.checked]),\n"
        "  focus: document.activeElement._text, asked: seen.requests.length };\n"
        "byLabel('deskSources.cancel')[0].click();\n"
        "const cancelled = { radios: walk(box).filter((node) => node.tag === 'input').length, focus: document.activeElement._text };\n"
        "byLabel('deskSources.exclude')[0].click();\n"
        "const again = walk(box).filter((node) => node.tag === 'input' && node.type === 'radio');\n"
        "again[0].checked = false; again[1].checked = true;\n"
        "byLabel('deskSources.excludeConfirm')[0].click();\n"
        "await tick(); await tick();\n"
        "console.log(JSON.stringify({ panel, cancelled, requests: seen.requests, toasts: seen.toasts, words: words() }));",
        draft=_draft(), excluded=_answer(excluded, site="alpha.example.test", sources_left=0), path=PATH,
    )

    assert out["panel"]["words"] == [
        'deskSources.excludeTitle {"host":"alpha.example.test"}', "deskSources.excludeText", "deskSources.excludeScope",
        'deskSources.excludeTopic {"label":"Рынок жилья"}', "deskSources.excludeNiche", "deskSources.cancel",
        "deskSources.excludeConfirm",
    ]
    assert out["panel"]["checked"] == [["topic", True], ["niche", False]]
    assert out["panel"]["focus"].startswith("deskSources.excludeTitle") and out["panel"]["asked"] == 0
    assert out["cancelled"] == {"radios": 0, "focus": "deskSources.exclude"}
    assert out["requests"] == [["POST", f"{PATH}/excluded", {"url": URLS[0], "scope": "niche"}]]
    assert out["toasts"] == [['deskSources.excludedDone {"host":"alpha.example.test"}', "success"]]
    assert "deskSources.excluded" in out["words"]


def test_regenerating_without_them_asks_first_and_follows_the_job() -> None:
    out = _run(
        "const draft = @@draft@@;\n"
        "answers['POST ' + @@path@@ + '/regenerate'] = { draft_id: 'd-1', effective_draft_id: 'd-2', state: 'awaiting_moderation' };\n"
        "renderDraftSources(draft);\n"
        "window.confirm = (text) => { seen.confirms.push(text); return false; };\n"
        "byLabel('deskSources.regenerateWithout')[0].click();\n"
        "await tick();\n"
        "const declined = seen.requests.length;\n"
        "window.confirm = (text) => { seen.confirms.push(text); return true; };\n"
        "byLabel('deskSources.regenerateWithout')[0].click();\n"
        "await tick(); await tick(); await tick();\n"
        "console.log(JSON.stringify({ declined, confirms: seen.confirms, requests: seen.requests.map((r) => [r[0], r[1]]),\n"
        "  jobs: seen.jobs, loads: seen.loads, busy: seen.busy, selected: selectedDraftId, toasts: seen.toasts }));",
        draft=_draft(marked=True), path=PATH,
    )

    assert out["declined"] == 0
    assert out["confirms"] == ["deskSources.regenerateConfirm"] * 2
    assert out["requests"] == [["POST", f"{PATH}/regenerate"]]
    assert out["jobs"] == [["desk", "regenerate", "d-1"]]
    assert (out["loads"], out["busy"], out["selected"]) == (["dates", "drafts"], [True, False], "d-2")
    assert out["toasts"] == [["deskSources.regenerated", "success"]]


def test_a_refusal_says_why_in_red_and_reads_the_desk_again() -> None:
    out = _run(
        "const draft = @@draft@@;\n"
        "answers['POST ' + @@path@@ + '/catalog'] = refusal('not_found', 'error.not_found', 404);\n"
        "renderDraftSources(draft);\n"
        "byLabel('deskSources.addCatalog')[0].click();\n"
        "await tick(); await tick();\n"
        "console.log(JSON.stringify({ toasts: seen.toasts, loads: seen.loads, offCatalog: words().includes('deskSources.offCatalog'),\n"
        "  disabled: buttons().filter((node) => node.disabled).length }));",
        draft=_draft(), path=PATH,
    )

    assert out["toasts"] == [['deskSources.failed {"detail":"error.not_found"}', "error"]]
    assert out["loads"] == ["drafts"]
    assert out["offCatalog"] is True and out["disabled"] == 0


def test_the_overview_of_every_owner_offers_nothing_and_a_draft_of_v1_keeps_its_list() -> None:
    out = _run(
        "scopeAll = true;\n"
        "renderDraftSources(@@marked@@);\n"
        "const overview = { offered: buttons().filter((node) => !node.disabled && node.className !== 'md-menu__item').length,\n"
        "  disabled: buttons().filter((node) => node.disabled).length };\n"
        "scopeAll = false;\n"
        "box.replaceChildren(document.createElement('ol'));\n"
        "renderDraftSources({ draft_id: 'd-9', source_links: [{ title: 'x', url: 'https://x.example.test/' }], discovery: null });\n"
        "console.log(JSON.stringify({ overview, plain: box.children.length, marked: box.getAttribute('data-marked'), requests: seen.requests.length }));",
        marked=_draft(marked=True),
    )

    assert out["overview"]["offered"] == 0 and out["overview"]["disabled"] >= 5
    assert (out["plain"], out["marked"], out["requests"]) == (1, None, 0)


def test_a_pool_gone_keeps_the_sites_and_the_marks() -> None:
    out = _run(
        "renderDraftSources(@@gone@@);\n"
        "console.log(JSON.stringify({ words: words(), regenerate: byLabel('deskSources.regenerateWithout').length }));",
        gone=_draft(marked=True, pool=False),
    )

    words = out["words"]
    assert words[0] == "deskSources.poolGone"
    assert "alpha.example.test" in words and not any(word.startswith("deskSources.why") for word in words)
    assert 'deskSources.marked {"reason":"deskSources.reasonShort.advertising"}' in words
    assert out["regenerate"] == 0


def test_the_english_desk_draws_its_own_headline_and_plural() -> None:
    draft = _draft()
    draft["source_links"][0] = {"title": "Первая новость", "title_en": "First story", "url": URLS[0], "language": "ru"}
    out = _run(
        "renderDraftSources(@@draft@@);\n"
        "console.log(JSON.stringify({ words: words() }));",
        draft=draft, language="en",
    )

    assert "First story" in out["words"] and 'deskSources.story.many {"count":3}' in out["words"]
    assert 'deskSources.why {"reasons":"key rate · deskSources.signal.first_hand · deskSources.signal.fresh"}' in out["words"]
