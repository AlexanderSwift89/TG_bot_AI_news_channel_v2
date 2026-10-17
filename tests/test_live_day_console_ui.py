"""The day of the search by the topic's description in the desk's queue (steps DS-3.6b, DS-3.7).

`docs/discovery/12-topic-intake-ux.md` U2 (д), Д3; decisions R-D13, R-D21; change
`discovery-selection-v1`. The answers below are what `GET /api/moderation/discovery/day`
writes (`app/discovery/desk.py`, `day_view`), so the block reads the service's own shape.

- **Where**: in the queue of a day without a draft, instead of «За {дата} материалов нет»;
  the release card keeps its diagnostic line.
- **What**: a run still going -- when the draft comes; fewer than three suitable stories --
  «Собрать всё равно» and «Искать заново»; no selection -- why, «Искать заново», and that
  «Собрать черновик дня» runs a quick paid search.
- **Text, never markup**: the topic's name is the owner's own and stays a string.
- **Red is a failure alone**: an action that broke.

The scripts run in node over the small fake DOM of `tests/test_discovery_console_ui.py`;
nothing reaches a network.
"""

from __future__ import annotations

import json
import re

from app.api import errors as api_errors
from tests import _frontend as fe
from tests.test_discovery_console_ui import XSS, _dom

NODE_TIMEOUT = 30
SECTION_START = "// --- The day of the search by the topic's description in the queue (steps DS-3.6b, DS-3.7) ---"
SECTION_END = "// --- The shadow's comparison on the desk (step DS-3.8b)"
DAY_PATH = "/api/moderation/discovery/day"
RUNS = "/api/moderation/discovery/runs/"


def _section() -> str:
    return fe.function_body(fe.script(), SECTION_START, SECTION_END)


def _harness(body: str, *, language: str = "ru") -> str:
    script = fe.script()
    return (
        _dom()
        + "const t = (key, params) => (params ? `${key} ${JSON.stringify(params)}` : key);\n"
        + f"let currentLanguage = {json.dumps(language)};\n"
        + "let isModeratorAuthorized = true;\nlet scopeAll = false;\n"
        + "let actionInFlight = false;\nlet generationInFlight = false;\nlet selectedDraftId = null;\n"
        + "let deskLiveDay = null;\n"
        + "const seen = { requests: [], toasts: [], busy: [], queues: 0, dates: 0, drafts: 0, jobs: [] };\n"
        + "const answers = {};\n"
        + "async function apiFetch(url, options) {\n"
        + "  const method = (options && options.method) || 'GET';\n"
        + "  seen.requests.push([method, url]);\n"
        + "  let answer = answers[`${method} ${url.split('?')[0]}`];\n"
        + "  if (typeof answer === 'function') answer = answer();\n"
        + "  if (answer instanceof Error) throw answer;\n"
        + "  return answer === undefined ? {} : JSON.parse(JSON.stringify(answer));\n"
        + "}\n"
        + "function refusal(code, message, status = 409) { return Object.assign(new Error(message), { code, status }); }\n"
        + "function showToast(text, tone) { seen.toasts.push([text, tone || 'info']); }\n"
        + "function ownerScopeIsAll() { return scopeAll; }\n"
        + "function refusedByOverview() { return scopeAll; }\n"
        + "function setActionBusy(busy) { actionInFlight = busy; seen.busy.push(busy); }\n"
        + "function renderQueue() { seen.queues += 1; }\n"
        + "async function loadDeskDates() { seen.dates += 1; }\n"
        + "async function loadPendingDrafts() { seen.drafts += 1; }\n"
        + "const generateJobs = {};\n"
        + "async function trackJob(tracker, kind, key, work) { seen.jobs.push([kind, key]); return work(); }\n"
        + fe.function_body(script, "function localizedField(", "function briefCategoryLabel(")
        + fe.function_body(script, "function discoveryNode(", "function discoveryChip(")
        + _section()
        + "\nconst tick = () => new Promise((resolve) => setTimeout(resolve, 0));\n"
        + "const words = (node) => walk(node).map((item) => item._text).filter(Boolean);\n"
        + "const buttons = (node) => walk(node).filter((item) => item.tag === 'button');\n"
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


def _day(state: str, **changes) -> dict:
    view = {
        "date": "2026-10-13", "mode": "live", "state": state, "reason": None, "run_id": "run/1", "attempt": 1,
        "found": None, "k": None, "need": 3, "cutoff_at": None, "generate_at": None, "cutoff_at_local": None,
        "generate_at_local": None, "topic": "housing", "topic_label": "Рынок жилья", "topic_label_en": "Housing",
        "has_draft": False, "can_build_anyway": False, "can_search_again": False,
        "limits": {"search_again": {"used": 0, "cap": 2}, "build_anyway": {"used": 0, "cap": 1}},
    }
    view.update(changes)
    return view


# --- the markup and the words -------------------------------------------------------------------------


def test_the_queue_asks_for_the_day_of_an_empty_day_and_draws_it_instead_of_the_empty_line() -> None:
    script = fe.script()
    load = fe.function_body(script, "async function loadPendingDrafts(", "// --- Access tab")
    assert "if (!pendingDrafts.length && !deskDayError) await loadDeskLiveDay(deskSelectedDate);" in load
    assert "else clearDeskLiveDay();" in load
    render = fe.function_body(script, "function renderQueue(", "async function loadPendingDrafts(")
    assert 'const liveDay = !deskDayError && typeof liveDayNode === "function" ? liveDayNode(deskLiveDay) : null;' in render
    assert "queueList.appendChild(liveDay || empty);" in render
    # The day's state sits with the desk's other state, declared before any render.
    assert script.index("let deskLiveDay = null;") < script.index("function renderQueue(")


def test_every_label_of_the_block_is_in_both_dictionaries() -> None:
    i18n = fe.i18n()
    ru = i18n[i18n.index("  ru: {") : i18n.index("  en: {")]
    en = i18n[i18n.index("  en: {") :]
    keys = set(re.findall(r'"(liveDay\.[\w.]+)"', _section()))
    keys |= {f"error.{code}" for _rule, _status, code in api_errors._RULES if code.startswith(("discovery_", "search_again"))}
    assert {"liveDay.thin", "liveDay.buildAnyway", "liveDay.searchAgain", "error.discovery_thin_day"} <= keys
    missing = [key for key in sorted(keys) if f'"{key}"' not in ru or f'"{key}"' not in en]
    assert not missing, missing
    ru_values = dict(re.findall(r'^    "(liveDay\.[\w.]+)": "(.*)",$', ru, re.M))
    en_values = dict(re.findall(r'^    "(liveDay\.[\w.]+)": "(.*)",$', en, re.M))
    assert ru_values.keys() == en_values.keys()
    for key, value in en_values.items():
        assert not re.search(r"[А-Яа-яЁё]", value), key
        assert sorted(re.findall(r"\{(\w+)\}", value)) == sorted(re.findall(r"\{(\w+)\}", ru_values[key])), key
    # The words of the client never name the systems (role 2): no «v1», no «v2».
    for value in (*ru_values.values(), *en_values.values()):
        assert not re.search(r"\bv[12]\b", value), value
    # The buttons are the ones of `12` Д3 and M5.
    assert (ru_values["liveDay.buildAnyway"], en_values["liveDay.buildAnyway"]) == ("Собрать всё равно", "Build it anyway")
    assert ru_values["liveDay.searchAgain"] == "Искать заново"


def test_the_block_writes_text_never_markup() -> None:
    section = _section()
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert sink not in section, sink


# --- what the block says ------------------------------------------------------------------------------


def test_a_thin_day_offers_both_buttons_and_says_what_was_found() -> None:
    out = _run(
        """
const day = @@day@@;
const node = liveDayNode(day);
console.log(JSON.stringify({
  className: node.className, role: node.attrs.role, words: words(node), buttons: buttons(node).map((b) => [b.className, b._text]),
  errors: walk(node).filter((item) => item.classes.has('is-error')).length,
}));
""",
        day=_day("thin", reason="thin_day", found=2, k=10, can_build_anyway=True, can_search_again=True),
    )
    assert out["className"] == "notice live-day" and out["role"] == "status"
    assert out["words"][0] == 'liveDay.thin {"label":"Рынок жилья","found":2,"need":3}'
    assert out["buttons"] == [["btn", "liveDay.buildAnyway"], ["btn", "liveDay.searchAgain"]]
    assert "liveDay.buildAnywayHint" in out["words"] and 'liveDay.searchAgainHint {"cap":2}' in out["words"]
    # A state, never red.
    assert out["errors"] == 0


def test_a_day_without_a_found_story_and_a_spent_limit_offers_what_is_left() -> None:
    out = _run(
        """
const node = liveDayNode(@@day@@);
console.log(JSON.stringify({ words: words(node), buttons: buttons(node).map((b) => b._text) }));
""",
        day=_day("thin", reason="issue_empty", found=0, can_build_anyway=False, can_search_again=True),
    )
    assert out["words"][0] == 'liveDay.empty {"label":"Рынок жилья"}'
    assert out["buttons"] == ["liveDay.searchAgain"]


def test_a_run_still_going_says_when_the_draft_comes_and_offers_nothing() -> None:
    out = _run(
        """
const first = liveDayNode(@@first@@);
const again = liveDayNode(@@again@@);
console.log(JSON.stringify({ first: words(first), again: words(again), buttons: buttons(first).length + buttons(again).length }));
""",
        first=_day("running", generate_at_local="2026-10-13T06:00"),
        again=_day("running", attempt=2, generate_at_local="2026-10-13T07:42"),
    )
    assert out["first"] == ['liveDay.running {"time":"06:00"}']
    assert out["again"] == ['liveDay.searching {"time":"07:42"}']
    assert out["buttons"] == 0


def test_no_selection_says_why_and_that_the_day_can_still_be_generated() -> None:
    out = _run(
        """
const topic = liveDayNode(@@topic@@);
const other = liveDayNode(@@other@@);
console.log(JSON.stringify({ topic: words(topic), other: words(other), buttons: buttons(topic).map((b) => b._text) }));
""",
        topic=_day("no_pool", reason="topic_not_allowed", can_search_again=True),
        other=_day("no_pool", reason="lost_operations"),
    )
    assert out["topic"][:3] == ["liveDay.noPool", "liveDay.reason.topic", "liveDay.generateHint"]
    assert out["other"] == ["liveDay.noPool", "liveDay.generateHint"]
    assert out["buttons"] == ["liveDay.searchAgain"]


def test_nothing_is_drawn_for_a_day_with_a_draft_a_pool_or_another_mode() -> None:
    out = _run(
        """
console.log(JSON.stringify([
  liveDayNode(null), liveDayNode(@@drafted@@), liveDayNode(@@pool@@), liveDayNode(@@shadow@@), liveDayNode(@@none@@),
].map((node) => node === null)));
""",
        drafted=_day("thin", has_draft=True, found=2),
        pool=_day("pool", found=8),
        shadow=_day("thin", mode="shadow", found=2),
        none=_day("none"),
    )
    assert out == [True, True, True, True, True]


def test_the_topics_name_stays_text() -> None:
    out = _run(
        """
const node = liveDayNode(@@day@@);
console.log(JSON.stringify({ words: words(node), markup: markup() }));
""",
        day=_day("thin", found=1, topic_label=XSS, can_build_anyway=True),
    )
    assert json.loads(out["words"][0].split(" ", 1)[1])["label"] == XSS and out["markup"] == 0


# --- the buttons --------------------------------------------------------------------------------------


def test_build_anyway_posts_the_runs_action_follows_the_job_and_reloads_the_day() -> None:
    out = _run(
        f"""
answers["POST {RUNS}run%2F1/build-anyway"] = {{ draft_id: "d-9", post_date: "2026-10-13", state: "awaiting_moderation" }};
const node = liveDayNode(@@day@@);
buttons(node)[0].click();
await tick(); await tick(); await tick();
console.log(JSON.stringify({{ requests: seen.requests, toasts: seen.toasts, jobs: seen.jobs, selected: selectedDraftId,
  dates: seen.dates, drafts: seen.drafts, busy: seen.busy, inFlight: generationInFlight }}));
""",
        day=_day("thin", found=2, can_build_anyway=True),
    )
    assert out["requests"] == [["POST", f"{RUNS}run%2F1/build-anyway"]]
    assert out["jobs"] == [["generate", ""]]
    assert out["toasts"] == [["desk.generateStarted", "info"], ["liveDay.built", "success"]]
    assert (out["selected"], out["dates"], out["drafts"]) == ("d-9", 1, 1)
    assert out["busy"] == [True, False] and out["inFlight"] is False


def test_a_refused_action_says_why_in_red_on_the_block() -> None:
    out = _run(
        f"""
answers["POST {RUNS}run%2F1/build-anyway"] = refusal("search_limit_reached", "Дневной лимит этого действия исчерпан");
buttons(liveDayNode(@@day@@))[0].click();
await tick(); await tick(); await tick();
const node = liveDayNode(@@day@@);
const status = walk(node).find((item) => item.className === "live-day__status");
console.log(JSON.stringify({{ text: status._text, red: status.classes.has("is-error"), queues: seen.queues, toasts: seen.toasts }}));
""",
        day=_day("thin", found=2, can_build_anyway=True),
    )
    assert out["text"] == 'liveDay.failed {"detail":"Дневной лимит этого действия исчерпан"}' and out["red"] is True
    assert out["queues"] == 1


def test_search_again_posts_the_runs_action_and_the_day_says_the_search_is_running() -> None:
    out = _run(
        f"""
answers["POST {RUNS}run%2F1/search-again"] = {{ run_id: "run/2", attempt: 2, day: @@after@@ }};
buttons(liveDayNode(@@day@@)).find((b) => b._text === "liveDay.searchAgain").click();
await tick(); await tick();
console.log(JSON.stringify({{ requests: seen.requests, toasts: seen.toasts, state: deskLiveDay.state, attempt: deskLiveDay.attempt,
  queues: seen.queues }}));
""",
        day=_day("thin", found=2, can_build_anyway=True, can_search_again=True),
        after=_day("running", run_id="run/2", attempt=2, generate_at_local="2026-10-13T07:42"),
    )
    assert out["requests"] == [["POST", f"{RUNS}run%2F1/search-again"]]
    assert out["toasts"] == [["liveDay.started", "success"]]
    assert (out["state"], out["attempt"], out["queues"]) == ("running", 2, 1)


def test_the_day_is_asked_for_one_owner_and_quietly_absent_otherwise() -> None:
    out = _run(
        f"""
answers["GET {DAY_PATH}"] = @@live@@;
const live = await loadDeskLiveDay("2026-10-13");
answers["GET {DAY_PATH}"] = @@shadow@@;
const shadow = await loadDeskLiveDay("2026-10-13");
answers["GET {DAY_PATH}"] = refusal("discovery_disabled", "off");
const off = await loadDeskLiveDay("2026-10-13");
scopeAll = true;
const overview = await loadDeskLiveDay("2026-10-13");
console.log(JSON.stringify({{ live: live && live.state, shadow, off, overview, requests: seen.requests, toasts: seen.toasts }}));
""",
        live=_day("thin", found=2),
        shadow=_day("none", mode="shadow"),
    )
    assert out["live"] == "thin" and out["shadow"] is None and out["off"] is None and out["overview"] is None
    assert out["requests"] == [["GET", f"{DAY_PATH}?date=2026-10-13"]] * 3
    assert out["toasts"] == []
