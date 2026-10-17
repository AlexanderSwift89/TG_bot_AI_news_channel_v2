"""The shadow's comparison on the desk (step DS-3.8b; change `discovery-modes-v1`).

`docs/discovery/12-topic-intake-ux.md` U2 (е), `docs/design/material-guide.ru.md`; decisions R-D17,
R-D18, R-D48. The answers below are what `shadow_day_view` writes (`app/api/serializers.py`), so the
section reads the service's own shape.

- **Where**: a folded section right under «Источники» of the draft, not drawn until the service
  says there is something of the day's test mode to show.
- **Blind**: the selections are «Подбор А» and «Подбор Б», no word of whose, no price; the
  rating opens when every source is marked, asks before it goes, and its answer names the
  selections and gives the search's price.
- **Text, never markup**: a title, a site, an excerpt of the open web stay strings; a link is an
  `http`/`https` address alone, in a new tab, `noopener noreferrer`.
- **Red is a failure alone**: a comparison that did not load, an action that broke.

The scripts run in node over the small fake DOM of `tests/test_discovery_console_ui.py`; nothing
reaches a network.
"""

from __future__ import annotations

import json
import re

from app.api import errors as api_errors
from app.discovery import shadow as sh
from tests import _frontend as fe
from tests.test_console_palette import ERROR_MARKS
from tests.test_discovery_console_ui import XSS, _dom

NODE_TIMEOUT = 30
SECTION_START = "// --- The shadow's comparison on the desk (step DS-3.8b)"
SECTION_END = "// --- Spend"
PATH = "/api/moderation/discovery/shadow"

DYNAMIC_KEYS = (
    *(f"shadow.label.{label}" for label in sh.LABELS),
    *(f"shadow.choice.{choice}" for choice in sh.CHOICES),
    *(f"shadow.side.{side}" for side in sh.SIDES),
    "shadow.originV1", "shadow.originV2",
)


def _section() -> str:
    return fe.function_body(fe.script(), SECTION_START, SECTION_END)


def _panel() -> str:
    html = fe.index()
    start = html.rindex("<details", 0, html.index('id="deskShadowPanel"'))
    return html[start : html.index("</details>", start) + len("</details>")]


def _harness(body: str, *, language: str = "ru") -> str:
    script = fe.script()
    return (
        _dom()
        + "const t = (key, params) => (params ? `${key} ${JSON.stringify(params)}` : key);\n"
        + f"let currentLanguage = {json.dumps(language)};\n"
        + "let isAdmin = false;\nlet isModeratorAuthorized = true;\nlet scopeAll = false;\n"
        + "const seen = { requests: [], states: {}, confirms: [] };\n"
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
        + "function setExpansionState(id, text, tone) { seen.states[id] = [text || '', tone || '']; }\n"
        + "function ownerScopeIsAll() { return scopeAll; }\n"
        + "function dateLocale() { return currentLanguage === 'en' ? 'en-GB' : 'ru-RU'; }\n"
        + "function formatPlanStamp(value) { return value ? `stamp(${value})` : ''; }\n"
        + fe.function_body(script, "function safeExternalHref(", "function localizedField(")
        + fe.function_body(script, "function discoveryNode(", "function discoveryChip(")
        + _section()
        + "\nconst tick = () => new Promise((resolve) => setTimeout(resolve, 0));\n"
        + "const panel = document.getElementById('deskShadowPanel');\n"
        + "const box = document.getElementById('deskShadow');\n"
        + "const line = document.getElementById('deskShadowStatus');\n"
        + "const words = () => walk(box).map((node) => node._text).filter(Boolean);\n"
        + "const chips = () => walk(box).filter((node) => node.tag === 'button' && node.className.includes('md-chip'));\n"
        + "const choices = () => walk(box).filter((node) => node.tag === 'button' && node.className === 'btn');\n"
        + "const links = () => walk(box).filter((node) => node.tag === 'a');\n"
        + "const markup = () => created.filter((node) => node.innerHTMLWrites || ['img', 'script'].includes(node.tag)).length;\n"
        + "const DRAFT = { draft_id: 'd-1', scheduled_post_date: '2026-10-19' };\n"
        + f"const PATH = {json.dumps(PATH)};\n"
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


def _source(source_id: int, url: str, title: str, *, label: int | None = None, excerpt: str | None = None) -> dict:
    view = {"id": source_id, "position": source_id, "url": url, "host": url.split("/")[2] if "://" in url else "", "title": title, "label": label}
    if excerpt is not None:
        view["excerpt"] = excerpt
    return view


def _blind(*, labels: tuple[int | None, int | None, int | None] = (None, None, None)) -> dict:
    done = sum(1 for label in labels if label is not None)
    return {
        "date": "2026-10-19",
        "state": "open",
        "comparison": {
            "id": 7, "post_date": "2026-10-19", "rated": False, "rateable": True, "can_rate": done == 3,
            "marks": {"done": done, "total": 3},
            "lists": [
                {"side": "A", "sources": [
                    _source(1, "https://alpha.example.test/news/1", XSS, label=labels[0]),
                    _source(2, "javascript:alert(1)", "Вторая новость", label=labels[1]),
                ]},
                {"side": "B", "sources": [_source(3, "https://omega.example.test/news/3", "Третья новость", label=labels[2])]},
            ],
        },
    }


def _rated() -> dict:
    return {
        "date": "2026-10-19",
        "state": "rated",
        "comparison": {
            "id": 7, "post_date": "2026-10-19", "rated": True, "rateable": False, "can_rate": False,
            "marks": {"done": 3, "total": 3},
            "rating": {"choice": "B", "verdict": "better", "by": "moderator:editor", "at": "2026-10-19T08:00:00"},
            "lists": [
                {"side": "A", "origin": "v1", "sources": [
                    _source(1, "https://alpha.example.test/news/1", "Первая", label=1, excerpt=""),
                    _source(2, "https://alpha.example.test/news/2", "Вторая", label=0, excerpt=""),
                ]},
                {"side": "B", "origin": "v2", "sources": [
                    _source(3, "https://omega.example.test/news/3", "Третья", label=2, excerpt=XSS),
                ]},
            ],
        },
        "price": {"rub": "2.40", "measured": True, "payer": "platform"},
    }


# --- the markup and the words -------------------------------------------------------------------------


def test_the_section_stands_under_the_sources_of_the_draft_folded_and_not_drawn() -> None:
    html = fe.index()
    panel = _panel()
    assert panel.startswith('<details class="md-expansion hidden" id="deskShadowPanel">')
    assert html.index('id="deskSourcesPanel"') < html.index('id="deskShadowPanel"') < html.index('<label for="comment"')
    for element_id in ("deskShadowState", "deskShadow", "deskShadowStatus"):
        assert f'id="{element_id}"' in panel
    status = panel[panel.rindex("<p", 0, panel.index('id="deskShadowStatus"')) :]
    assert 'role="status"' in status[: status.index(">")]
    # The desk asks for it with every draft it shows, as it asks for the surfaces.
    body = fe.function_body(fe.script(), "function renderDraftDetails(", "async function loadDecisionEvents(")
    assert 'if (typeof loadShadow === "function") void loadShadow(draft);' in body


def test_every_label_of_the_section_is_in_both_dictionaries() -> None:
    i18n = fe.i18n()
    ru = i18n[i18n.index("  ru: {") : i18n.index("  en: {")]
    en = i18n[i18n.index("  en: {") :]
    # Every key the section names, chosen by a condition or not.
    keys = set(re.findall(r'"(shadow\.[\w.]+)"', _section())) | set(DYNAMIC_KEYS)
    keys |= set(re.findall(r'data-i18n(?:-[a-z]+)?="([^"]+)"', _panel()))
    keys |= {f"error.{code}" for _rule, _status, code in api_errors._RULES if code.startswith("shadow_")}
    assert {"shadow.title", "shadow.lede", "shadow.rateConfirm", "shadow.price", "error.shadow_unmarked"} <= keys
    missing = [key for key in sorted(keys) if f'"{key}"' not in ru or f'"{key}"' not in en]
    assert not missing, missing
    ru_values = dict(re.findall(r'^    "(shadow\.[\w.]+)": "(.*)",$', ru, re.M))
    en_values = dict(re.findall(r'^    "(shadow\.[\w.]+)": "(.*)",$', en, re.M))
    assert ru_values.keys() == en_values.keys()
    for key, value in en_values.items():
        assert not re.search(r"[А-Яа-яЁё]", value), key
        assert sorted(re.findall(r"\{(\w+)\}", value)) == sorted(re.findall(r"\{(\w+)\}", ru_values[key])), key
    # The words of the client never name the systems (role 2): no «v1», no «v2» in either language.
    for value in (*ru_values.values(), *en_values.values()):
        assert not re.search(r"\bv[12]\b", value), value
    # The mode is «тестовый режим» (decision 1 of the texts of wave 2).
    assert "Тестовый режим" in ru_values["shadow.lede"] and "Test mode" in en_values["shadow.lede"]


def test_the_section_writes_text_never_markup() -> None:
    section = _section()
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert sink not in section, sink


def test_every_class_the_section_draws_has_a_rule_and_none_is_red_but_a_failure() -> None:
    css = fe.styles()
    defined = set(re.findall(r"\.([A-Za-z][\w-]*)", css))
    used: set[str] = set()
    for value in re.findall(r'discovery(?:Node|Button)\([^,]+, "([^"]+)"', _section()):
        used.update(value.split())
    for value in re.findall(r'class="([^"]+)"', _panel()):
        used.update(value.split())
    assert {"shadow-block", "shadow-lists", "shadow-source", "shadow-source__title", "shadow-marks", "shadow-new-tab"} <= used
    assert used <= defined, sorted(used - defined)
    stripped = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    failures = {".shadow-status.is-error"}
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", stripped):
        names = {part.strip() for part in selectors.split(",")}
        if not any(".shadow-" in name for name in names):
            continue
        if names <= failures:
            assert "--md-sys-color-error" in body
            continue
        assert not any(mark in body for mark in ERROR_MARKS), selectors


def test_the_section_reads_the_words_of_the_service() -> None:
    """The marks, the choices and the codes the section sends and branches on are the service's."""

    section = _section()
    assert re.search(r"const SHADOW_LABELS = \[(.*?)\];", section).group(1).replace(" ", "") == ",".join(str(label) for label in sorted(sh.LABELS, reverse=True))
    assert re.findall(r'"(\w+)"', re.search(r"const SHADOW_CHOICES = \[(.*?)\];", section).group(1)) == list(sh.CHOICES)
    stale = set(re.findall(r'"(\w+)"', re.search(r"const SHADOW_STALE_CODES = new Set\(\[(.*?)\]\);", section).group(1)))
    codes = {code for _rule, _status, code in api_errors._RULES}
    assert stale <= codes and {"shadow_rated", "shadow_unmarked", "shadow_not_rateable"} <= stale


# --- the section in node ------------------------------------------------------------------------------


def test_blind_selections_are_drawn_as_text_with_links_only_to_the_web() -> None:
    out = _run(
        "answers[`GET ${PATH}`] = @@blind@@;\n"
        "await loadShadow(DRAFT);\n"
        "const link = links()[0];\n"
        "console.log(JSON.stringify({\n"
        "  requests: seen.requests, hidden: panel.classList.contains('hidden'), state: seen.states.deskShadowState,\n"
        "  words: words(), links: links().length, href: link.getAttribute('href'), target: link.getAttribute('target'),\n"
        "  rel: link.getAttribute('rel'), chips: chips().length, pressed: chips().filter((chip) => chip.getAttribute('aria-pressed') === 'true').length,\n"
        "  chipsOff: chips().filter((chip) => chip.disabled).length, choices: choices().map((button) => [button._text, button.disabled]),\n"
        "  buttons: walk(box).filter((node) => node.tag === 'button').length,\n"
        "  markup: markup(), pwned: globalThis.pwned === undefined ? null : globalThis.pwned,\n"
        "}));",
        blind=_blind(),
    )

    assert out["requests"] == [["GET", f"{PATH}?date=2026-10-19", None]]
    assert out["hidden"] is False
    assert out["state"] == ['shadow.stateToMark {"done":0,"total":3}', "attention"]
    words = out["words"]
    assert XSS in words and "Вторая новость" in words
    assert 'shadow.list {"side":"shadow.side.A"}' in words and 'shadow.list {"side":"shadow.side.B"}' in words
    for word in words:
        assert "origin" not in word and "shadow.price" not in word, word
    # A link only for an `http`/`https` address; `javascript:` stays a name.
    assert (out["links"], out["href"], out["target"], out["rel"]) == (2, "https://alpha.example.test/news/1", "_blank", "noopener noreferrer")
    assert (out["chips"], out["pressed"], out["chipsOff"]) == (9, 0, 0)
    assert out["choices"] == [["shadow.choice.A", True], ["shadow.choice.same", True], ["shadow.choice.B", True]]
    # I-D5, R-D18: the marks and the rating, and no action that makes a draft of the pool.
    assert out["buttons"] == 12
    assert (out["markup"], out["pwned"]) == (0, None)


def test_a_mark_goes_out_at_once_and_a_second_press_clears_it() -> None:
    marked = _blind(labels=(2, None, None))
    out = _run(
        "answers[`GET ${PATH}`] = @@blind@@;\n"
        "answers[`PUT ${PATH}/7/sources/1`] = (body) => (body.label === 2 ? @@marked@@ : @@blind@@);\n"
        "await loadShadow(DRAFT);\n"
        "chips()[0].click();\n"
        "await tick(); await tick();\n"
        "const first = { pressed: chips()[0].getAttribute('aria-pressed'), line: line._text, focused: chips()[0].focused };\n"
        "chips()[0].click();\n"
        "await tick(); await tick();\n"
        "console.log(JSON.stringify({ first, requests: seen.requests.slice(1), pressed: chips()[0].getAttribute('aria-pressed') }));",
        blind=_blind(), marked=marked,
    )

    assert out["first"] == {"pressed": "true", "line": "shadow.saved", "focused": 1}
    assert out["requests"] == [
        ["PUT", f"{PATH}/7/sources/1", {"label": 2}],
        ["PUT", f"{PATH}/7/sources/1", {"label": None}],
    ]
    assert out["pressed"] == "false"


def test_the_rating_asks_first_then_names_the_selections_with_the_price() -> None:
    out = _run(
        "answers[`GET ${PATH}`] = @@ready@@;\n"
        "answers[`POST ${PATH}/7/rating`] = @@rated@@;\n"
        "await loadShadow(DRAFT);\n"
        "window.confirm = (text) => { seen.confirms.push(text); return false; };\n"
        "choices()[2].click();\n"
        "await tick();\n"
        "const declined = seen.requests.length;\n"
        "window.confirm = (text) => { seen.confirms.push(text); return true; };\n"
        "choices()[2].click();\n"
        "await tick(); await tick();\n"
        "console.log(JSON.stringify({\n"
        "  declined, confirms: seen.confirms, last: seen.requests[seen.requests.length - 1], words: words(),\n"
        "  state: seen.states.deskShadowState, chipsOff: chips().filter((chip) => chip.disabled).length, chips: chips().length,\n"
        "  choices: choices().length, line: line._text, markup: markup(), pwned: globalThis.pwned === undefined ? null : globalThis.pwned,\n"
        "}));",
        ready=_blind(labels=(1, 0, 2)), rated=_rated(),
    )

    assert out["declined"] == 1
    assert out["confirms"] == ['shadow.rateConfirm {"choice":"shadow.choice.B"}'] * 2
    assert out["last"] == ["POST", f"{PATH}/7/rating", {"choice": "B"}]
    words = out["words"]
    assert 'shadow.listNamed {"side":"shadow.side.A","origin":"shadow.originV1"}' in words
    assert 'shadow.listNamed {"side":"shadow.side.B","origin":"shadow.originV2"}' in words
    assert 'shadow.ratedLine {"choice":"shadow.choice.B","date":"stamp(2026-10-19T08:00:00)"}' in words
    # R-D48: the price, who pays and what it is made of -- only now.
    assert any(word.startswith("shadow.price {") and "2,40" in word for word in words), words
    assert "shadow.pricePayerPlatform" in words and "shadow.priceParts" in words
    assert XSS in words  # the excerpt of v2, as text
    assert out["state"] == ["shadow.stateRated", ""]
    # The marks stay on screen, fixed; the rating is gone.
    assert (out["chips"], out["chipsOff"], out["choices"]) == (9, 9, 0)
    assert out["line"] == "shadow.ratedSaved"
    assert (out["markup"], out["pwned"]) == (0, None)


def test_a_refused_rating_says_why_in_red_and_reads_the_day_again() -> None:
    out = _run(
        "answers[`GET ${PATH}`] = @@ready@@;\n"
        "answers[`POST ${PATH}/7/rating`] = refusal('shadow_unmarked', 'error.shadow_unmarked');\n"
        "await loadShadow(DRAFT);\n"
        "answers[`GET ${PATH}`] = @@blind@@;\n"
        "choices()[0].click();\n"
        "await tick(); await tick(); await tick();\n"
        "console.log(JSON.stringify({ line: line._text, red: line.classList.contains('is-error'), requests: seen.requests.map((r) => r[0]),\n"
        "  choices: choices().map((button) => button.disabled) }));",
        ready=_blind(labels=(1, 0, 2)), blind=_blind(),
    )

    assert out["line"] == 'shadow.actionFailed {"detail":"error.shadow_unmarked"}'
    assert out["red"] is True
    assert out["requests"] == ["GET", "POST", "GET"]
    assert out["choices"] == [True, True, True]


def test_the_day_says_how_it_stands_and_none_is_not_drawn() -> None:
    out = _run(
        "const shown = {};\n"
        "for (const [name, answer] of Object.entries(@@days@@)) {\n"
        "  answers[`GET ${PATH}`] = answer;\n"
        "  await loadShadow(DRAFT);\n"
        "  shown[name] = { hidden: panel.classList.contains('hidden'), words: words(), state: seen.states.deskShadowState };\n"
        "}\n"
        "answers[`GET ${PATH}`] = refusal('discovery_disabled', 'off');\n"
        "await loadShadow(DRAFT);\n"
        "shown.disabled = { hidden: panel.classList.contains('hidden') };\n"
        "answers[`GET ${PATH}`] = refusal('bad_request', 'boom', 500);\n"
        "await loadShadow(DRAFT);\n"
        "shown.broken = { hidden: panel.classList.contains('hidden'), line: line._text, red: line.classList.contains('is-error'), state: seen.states.deskShadowState };\n"
        "scopeAll = true;\n"
        "const before = seen.requests.length;\n"
        "await loadShadow(DRAFT);\n"
        "shown.overview = { hidden: panel.classList.contains('hidden'), asked: seen.requests.length - before };\n"
        "scopeAll = false;\n"
        "await loadShadow({ draft_id: 'd-2', scheduled_post_date: null });\n"
        "shown.undated = { hidden: panel.classList.contains('hidden'), asked: seen.requests.length - before };\n"
        "console.log(JSON.stringify(shown));",
        days={
            "none": {"date": "2026-10-19", "state": "none"},
            "running": {"date": "2026-10-19", "state": "running"},
            "pending": {"date": "2026-10-19", "state": "pending"},
            "failed": {"date": "2026-10-19", "state": "failed", "reason": "brief_changed"},
            "off": {"date": "2026-10-19", "state": "failed", "reason": "discovery_off"},
            "lost": {"date": "2026-10-19", "state": "failed", "reason": "registers_stale"},
        },
    )

    assert out["none"]["hidden"] is True
    assert out["running"] == {"hidden": False, "words": ["shadow.running"], "state": ["shadow.stateRunning", ""]}
    assert out["pending"]["words"] == ["shadow.pending"]
    assert out["failed"]["words"] == ["shadow.failedTopic"] and out["failed"]["state"] == ["shadow.stateFailed", ""]
    assert out["off"]["words"] == ["shadow.failedOff"]
    assert out["lost"]["words"] == ["shadow.failed"]
    assert out["disabled"] == {"hidden": True}
    assert out["broken"] == {
        "hidden": False, "line": 'shadow.loadFailed {"detail":"boom"}', "red": True, "state": ["shadow.stateLoadFailed", "error"],
    }
    assert out["overview"] == {"hidden": True, "asked": 0}
    assert out["undated"] == {"hidden": True, "asked": 0}


def test_one_list_alone_is_named_and_priced_once_marked() -> None:
    single = {
        "date": "2026-10-19", "state": "single",
        "comparison": {
            "id": 8, "post_date": "2026-10-19", "rated": False, "rateable": False, "can_rate": False,
            "marks": {"done": 1, "total": 1},
            "lists": [{"side": None, "origin": "v2", "sources": [_source(4, "https://omega.example.test/news/4", "Одна", label=2, excerpt="Начало")]}],
        },
        "price": {"rub": None, "measured": False, "payer": "platform"},
    }
    out = _run(
        "answers[`GET ${PATH}`] = @@single@@;\n"
        "await loadShadow(DRAFT);\n"
        "console.log(JSON.stringify({ words: words(), choices: choices().length, chipsOff: chips().filter((chip) => chip.disabled).length,\n"
        "  state: seen.states.deskShadowState }));",
        single=single,
    )

    assert out["words"][0] == "shadow.single"
    assert "shadow.listSingle" in out["words"] and "Начало" in out["words"]
    assert "shadow.priceUnknown" in out["words"]
    # Marks stay editable for one list; there is nothing to rate.
    assert (out["choices"], out["chipsOff"]) == (0, 0)
    assert out["state"] == ['shadow.stateToMark {"done":1,"total":1}', ""]


def test_the_english_desk_writes_the_price_its_way() -> None:
    out = _run(
        "answers[`GET ${PATH}`] = @@rated@@;\n"
        "await loadShadow(DRAFT);\n"
        "console.log(JSON.stringify({ words: words() }));",
        language="en", rated=_rated(),
    )

    assert 'shadow.price {"price":"2.40"}' in out["words"]
