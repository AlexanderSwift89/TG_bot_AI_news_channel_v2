"""Transparency of the day in the console (step DS-4.3).

`docs/discovery/12-topic-intake-ux.md` U2 (д), Д1-Д3; `02-product.md` FB-05 and COST-04;
decision R-D48; change `discovery-feedback-v1`. The answers below are the service's own
shapes: `discovery_issue` of a draft and `discovery` of «Сводка дня» (`issue_view`), the
day of `GET /api/moderation/discovery/day` (`day_view`, `live_day_view`), `discovery_day` of
the release card, `by_discovery` of «Расходы».

- **The draft** -- a short issue gets a banner over its sources and a chip in the queue:
  «нашлось N из K», the window searched, the extra search, nothing from other topics; a full
  issue gets neither; a day of the usual sources says why.
- **«Сводка дня»** -- the line of the search in words; its markup is `#public-feed`'s and is
  not touched (`tests/test_material_console_gates.py`).
- **The stages** of the day's run, in words, in the queue's block and on «Контроль выпуска»,
  where «Собрать всё равно» and «Искать заново» stand in place of the English line.
- **The price** of «Собрать черновик дня» before the click, and who pays.
- **«Расходы»** -- the lines of the search and the owner's day limits.
- **Text, never markup; never «v1» or «v2»; a state, never red.**

The scripts run in node over the small fake DOM of `tests/test_discovery_console_ui.py`.
"""

from __future__ import annotations

import json
import re

from tests import _frontend as fe
from tests.test_discovery_console_ui import XSS, _dom

NODE_TIMEOUT = 30
SECTION_START = "// --- Transparency of the day (step DS-4.3)"
SECTION_END = "// --- new passwords: the rule, the strength meter, the generator ---"
LIVE_DAY_START = "// --- The day of the search by the topic's description in the queue (steps DS-3.6b, DS-3.7) ---"
LIVE_DAY_END = "// --- The shadow's comparison on the desk (step DS-3.8b)"
DAY_PATH = "/api/moderation/discovery/day"
PREFIXES = ("thinDay.", "daySummary.", "runStage.", "runReason.", "topUp.", "opsDay.", "usage.discovery.", "usage.limits.")


def _section() -> str:
    return fe.function_body(fe.script(), SECTION_START, SECTION_END)


def _harness(body: str, *, admin: bool = False, scope: str = "own") -> str:
    script = fe.script()
    return (
        _dom()
        # The small DOM has no `removeAttribute`; the title of a line is taken off with it.
        + "const withRemove = (node) => Object.assign(node, { removeAttribute(name) { delete node.attrs[name]; } });\n"
        + "const createElement = document.createElement;\nconst getElementById = document.getElementById;\n"
        + "document.createElement = (tag) => withRemove(createElement(tag));\n"
        + "document.getElementById = (id) => withRemove(getElementById(id));\n"
        + "const t = (key, params) => (params ? `${key} ${JSON.stringify(params)}` : key);\n"
        + "let currentLanguage = 'ru';\n"
        + "function dateLocale() { return currentLanguage === 'en' ? 'en-GB' : 'ru-RU'; }\n"
        + f"let isAdmin = {json.dumps(admin)};\nlet isModeratorAuthorized = true;\n"
        + "const OWNER_SCOPE_OWN = 'own';\n"
        + f"let ownerScope = {json.dumps(scope)};\nlet scopeAll = false;\n"
        + "let actionInFlight = false;\nlet generationInFlight = false;\nlet selectedDraftId = null;\n"
        + "let deskLiveDay = null;\nlet deskToday = '2026-10-13';\nlet usageSummary = null;\n"
        + "const seen = { requests: [], toasts: [], busy: [], queues: 0, dates: 0, drafts: 0, jobs: [], pipelines: 0 };\n"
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
        + "async function loadPipeline() { seen.pipelines += 1; }\n"
        + "const generateJobs = {};\n"
        + "async function trackJob(tracker, kind, key, work) { seen.jobs.push([kind, key]); return work(); }\n"
        + "function formatDeskDay(value) { return `day(${value})`; }\n"
        + "function usageRow(name, totals, meta, badges) { const row = el('div'); row.className = 'usage-row';"
        + " row._text = `${name} | ${JSON.stringify(totals)} | ${meta} | ${(badges || []).length}`; return row; }\n"
        + "function usageGroup(key, rows) { const group = el('details'); group.className = 'usage-group'; group._text = key;"
        + " group.append(...rows); return group; }\n"
        + "function usageTokenLine(entry) { return `calls ${entry.calls}`; }\n"
        + "function usageBadgesFor(entry, match) { return Number(entry.unpriced) > 0 ? ['badge'] : []; }\n"
        + fe.function_body(script, "function localizedField(", "function briefCategoryLabel(")
        + fe.function_body(script, "function discoveryNode(", "function discoveryChip(")
        + fe.function_body(script, "function catalogRub(", "function catalogFree(")
        + fe.function_body(script, LIVE_DAY_START, LIVE_DAY_END)
        + _section()
        + "\nconst tick = () => new Promise((resolve) => setTimeout(resolve, 0));\n"
        + "const words = (node) => walk(node).map((item) => item._text).filter(Boolean);\n"
        + "const buttons = (node) => walk(node).filter((item) => item.tag === 'button');\n"
        + "const markup = () => created.filter((node) => node.innerHTMLWrites || ['img', 'script'].includes(node.tag)).length;\n"
        + "const red = (node) => walk(node).filter((item) => item.classes.has('is-error')).length;\n"
        + "\n(async () => {\n"
        + body
        + "\n})().catch((error) => { console.log(JSON.stringify({ crash: String(error && error.stack || error) })); });\n"
    )


def _run(body: str, *, admin: bool = False, scope: str = "own", **values) -> dict:
    for name, value in values.items():
        body = body.replace(f"@@{name}@@", json.dumps(value, ensure_ascii=False))
    assert "@@" not in body
    out = json.loads(fe.run_node(_harness(body, admin=admin, scope=scope), timeout=NODE_TIMEOUT))
    assert "crash" not in out, out.get("crash")
    return out


def _issue(**changes) -> dict:
    """`issue_view` of a draft of a pool, as `app/discovery/desk.py` writes it."""

    issue = {
        "source": "pool", "fallback": None, "run_state": "ready", "reason": None, "built_anyway": False,
        "outcome": "short", "found": 4, "k": 10, "need": 3, "window": "extended", "window_hours": 72, "round": "sent",
    }
    issue.update(changes)
    return issue


def _day(state: str, **changes) -> dict:
    """`live_day_view` of a day, as `app/api/serializers.py` writes it."""

    view = {
        "date": "2026-10-13", "mode": "live", "state": state, "reason": None, "run_id": "run/1", "attempt": 1,
        "found": None, "k": None, "need": 3, "cutoff_at": None, "generate_at": None, "cutoff_at_local": None,
        "generate_at_local": None, "topic": "housing", "topic_label": "Рынок жилья", "topic_label_en": "Housing",
        "has_draft": False, "can_build_anyway": False, "can_search_again": False,
        "limits": {"search_again": {"used": 0, "cap": 2}, "build_anyway": {"used": 0, "cap": 1}},
        "topic_limits": [], "limits_day": "2026-10-13", "stages": [], "ladder": {}, "top_up": None,
    }
    view.update(changes)
    return view


STAGES = [
    {"code": "claim", "status": "schedule", "attempt": 1, "at": "2026-10-12T21:05:00", "at_local": "2026-10-13T00:05"},
    {"code": "search", "status": "sent"},
    {"code": "cutoff", "status": "partial", "reason": "late_operations"},
    {"code": "issue", "status": "thin", "found": 2, "k": 10, "need": 3, "window": "extended", "window_hours": 72, "round": "not_in_mix"},
]


# --- the markup and the words -------------------------------------------------------------------------


def test_the_places_of_the_step_are_in_the_document_closed() -> None:
    html = fe.index()
    for element_id in ("draftThinDayNotice", "generateTopUpPrice", "opsLiveDay", "usageDayLimits", "usageDayLimitsNote"):
        tag = html[html.rindex("<", 0, html.index(f'id="{element_id}"')) : html.index(">", html.index(f'id="{element_id}"'))]
        assert "hidden" in tag.split('class="')[1].split('"')[0].split(), element_id
    # The banner stands over the draft's sources; the price under the button it prices.
    assert html.index('id="draftThinDayNotice"') < html.index('id="deskSourcesPanel"')
    assert html.index('id="generateDraftBtn"') < html.index('id="generateTopUpPrice"') < html.index('id="deskDatePrevBtn"')
    assert html.index('id="pipelineList"') < html.index('id="opsLiveDay"') < html.index('id="opsPublishTimePanel"')
    # `index.html` keeps its line endings: every line ends in CRLF.
    raw = fe.INDEX_HTML.read_bytes()
    assert raw.count(b"\n") == raw.count(b"\r\n")


def test_every_word_of_the_step_is_in_both_dictionaries_and_names_no_system() -> None:
    i18n = fe.i18n()
    ru = i18n[i18n.index("  ru: {") : i18n.index("  en: {")]
    en = i18n[i18n.index("  en: {") :]
    pattern = re.compile(r'^    "((?:' + "|".join(re.escape(prefix) for prefix in PREFIXES) + r')[\w.]+)": "(.*)",$', re.M)
    ru_values = dict(pattern.findall(ru))
    en_values = dict(pattern.findall(en))
    assert ru_values and ru_values.keys() == en_values.keys()
    used = set(re.findall(r'"((?:' + "|".join(re.escape(prefix) for prefix in PREFIXES) + r')[\w.]+)"', _section()))
    # Keys built from codes: `runReason.<code>`, `usage.limits.<name>`, `usage.discovery.line.<line>`.
    assert {key for key in used if not key.endswith(".")} <= ru_values.keys(), sorted(used - ru_values.keys())
    for key, value in en_values.items():
        assert not re.search(r"[А-Яа-яЁё]", value), key
        assert sorted(re.findall(r"\{(\w+)\}", value)) == sorted(re.findall(r"\{(\w+)\}", ru_values[key])), key
    # The words of the client never name the systems (role 2).
    for value in (*ru_values.values(), *en_values.values()):
        assert not re.search(r"\bv[12]\b", value), value
    # Every reason the section has words for is in both dictionaries.
    codes = re.findall(r'"([a-z_]+)"', fe.function_body(_section(), "const RUN_REASON_CODES", "]);"))
    assert codes and all(f"runReason.{code}" in ru_values for code in codes)
    limits = re.findall(r'"([a-z_]+)"', fe.function_body(_section(), "const USAGE_DAY_LIMIT_ORDER", "];"))
    assert all(f"usage.limits.{name}" in ru_values for name in (*limits, "catalog_rebuild", "catalog_add"))
    assert all(f"usage.discovery.line.{line}" in ru_values for line in ("search", "search_sync", "wordstat", "embedding", "grades", "topic"))


def test_the_section_writes_text_never_markup() -> None:
    section = _section()
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert sink not in section, sink


def test_the_console_calls_the_step_where_it_draws_the_day() -> None:
    script = fe.script()
    summary = fe.function_body(script, "function applyDaySummary(", "function renderTranslationNotice(")
    assert "daySummaryDiscoveryText(summary.discovery)" in summary
    details = fe.function_body(script, "function renderDraftDetails(", "if (!draft) {")
    assert "renderThinDayNotice(draft)" in details
    queue = fe.function_body(script, "function renderQueue(", "async function loadPendingDrafts(")
    assert "thinDayChipText(draft)" in queue
    pipeline = fe.function_body(script, "async function loadPipeline(", "function renderPipelineOverview(")
    assert "pipelineStageWords(stage, data)" in pipeline and "renderOpsLiveDay(data)" in pipeline
    spend = fe.function_body(script, "function renderUsageSummary(", "function usageRateUnitLabel(")
    assert "usageDiscoveryGroup()" in spend


# --- the draft: the banner and the chip (Д1) -------------------------------------------------------------


def test_a_short_issue_gets_the_banner_with_the_window_the_round_and_no_other_topics() -> None:
    out = _run(
        """
renderThinDayNotice({ discovery_issue: @@short@@ });
const box = document.getElementById("draftThinDayNotice");
const shown = { hidden: box.classes.has("hidden"), words: words(box), red: red(box) };
renderThinDayNotice({ discovery_issue: @@full@@ });
const full = box.classes.has("hidden");
renderThinDayNotice({ discovery_issue: null });
const v1 = box.classes.has("hidden");
renderThinDayNotice(null);
console.log(JSON.stringify({ shown, full, v1, none: box.classes.has("hidden"), chip: thinDayChipText({ discovery_issue: @@short@@ }),
  fullChip: thinDayChipText({ discovery_issue: @@full@@ }) }));
""",
        short=_issue(),
        full=_issue(outcome="full", found=10, window="not_needed", round="not_in_mix"),
    )
    assert out["shown"]["hidden"] is False and out["shown"]["red"] == 0
    assert out["shown"]["words"] == [
        'thinDay.short {"found":4,"k":10} thinDay.windowRound {"hours":72} thinDay.noOthers',
        "thinDay.tip",
    ]
    assert out["full"] is True and out["v1"] is True and out["none"] is True
    assert out["chip"] == 'thinDay.chip {"found":4,"k":10}' and out["fullChip"] == ""


def test_a_thin_day_built_anyway_and_a_day_of_the_usual_sources_say_so() -> None:
    out = _run(
        """
console.log(JSON.stringify({
  anyway: thinDayLines(@@anyway@@),
  fallback: thinDayLines(@@fallback@@),
  unknown: thinDayLines(@@unknown@@),
}));
""",
        anyway=_issue(outcome="thin", found=2, built_anyway=True, window="not_needed", window_hours=48, round="not_in_mix"),
        fallback={**_issue(), "source": "fallback", "fallback": "thin_day", "found": None, "k": None},
        unknown={**_issue(), "source": "fallback", "fallback": "something_new", "found": None, "k": None},
    )
    assert out["anyway"] == ['thinDay.builtAnyway {"found":2,"need":3}', 'thinDay.window {"hours":48}', "thinDay.noOthers"]
    assert out["fallback"] == ['thinDay.fallbackWhy {"reason":"runReason.thin_day"}']
    assert out["unknown"] == ['thinDay.fallbackWhy {"reason":"runReason.other"}']


# --- «Сводка дня» (Д2) ---------------------------------------------------------------------------------


def test_the_summary_says_the_issue_the_ladder_and_the_reason_in_words() -> None:
    out = _run(
        """
console.log(JSON.stringify({
  short: daySummaryDiscoveryText(@@short@@),
  partial: daySummaryDiscoveryText(@@partial@@),
  fallback: daySummaryDiscoveryText(@@fallback@@),
  v1: daySummaryDiscoveryText(null),
}));
""",
        short=_issue(),
        partial=_issue(outcome="full", found=10, window="not_needed", window_hours=48, round="not_in_mix", run_state="partial",
                       reason="late_operations"),
        fallback={**_issue(), "source": "fallback", "fallback": "run_failed"},
    )
    assert out["short"] == (
        'daySummary.issue {"found":4,"k":10} · daySummary.windowExtended {"hours":72} · daySummary.round · daySummary.thin'
    )
    assert out["partial"] == (
        'daySummary.issue {"found":10,"k":10} · daySummary.window {"hours":48} · '
        'daySummary.partialWhy {"reason":"runReason.late_operations"}'
    )
    assert out["fallback"] == 'daySummary.fallbackWhy {"reason":"runReason.run_failed"}'
    assert out["v1"] == ""


# --- the stages, «Контроль выпуска» (Д3) -----------------------------------------------------------------


def test_the_stages_of_the_run_are_words_in_the_queues_block() -> None:
    out = _run(
        """
const node = liveDayNode(@@day@@);
const running = liveDayNode(@@running@@);
console.log(JSON.stringify({ words: words(node), running: words(running), red: red(node) }));
""",
        day=_day("thin", found=2, k=10, can_build_anyway=True, stages=STAGES),
        running=_day("running", generate_at_local="2026-10-13T06:00", stages=[
            {"code": "claim", "status": "search_again", "attempt": 2, "at_local": "2026-10-13T10:12"},
            {"code": "search", "status": "due", "at_local": "2026-10-13T10:12"},
            {"code": "cutoff", "status": "due", "at_local": "2026-10-13T11:02"},
        ]),
    )
    stages = out["words"][out["words"].index("runStage.title") + 1 :][:4]
    assert stages == [
        'runStage.claim.schedule {"time":"00:05"}',
        "runStage.search.sent",
        'runStage.cutoff.partialWhy {"reason":"runReason.late_operations"}',
        'runStage.issue.thin {"found":2,"need":3}',
    ]
    assert out["running"][2:] == [
        'runStage.claim.search_again {"time":"10:12","attempt":2}',
        'runStage.search.due {"time":"10:12"}',
        'runStage.cutoff.due {"time":"11:02"}',
    ]
    assert out["red"] == 0


def test_the_search_of_a_top_up_and_a_search_held_are_said_with_their_reasons() -> None:
    out = _run(
        """
console.log(JSON.stringify((@@stages@@).map(runStageText)));
""",
        stages=[
            {"code": "claim", "status": "top_up", "at_local": "2026-10-13T10:12"},
            {"code": "search", "status": "top_up", "count": 5},
            {"code": "search", "status": "none", "reason": "feeds_only"},
            {"code": "search", "status": "skipped", "reason": "search_limit"},
            {"code": "search", "status": "not_sent"},
            {"code": "cutoff", "status": "failed", "reason": "brief_changed"},
            {"code": "issue", "status": "full", "found": 10, "k": 10},
            {"code": "unknown"},
        ],
    )
    assert out == [
        'runStage.claim.top_up {"time":"10:12"}',
        'runStage.search.top_up {"count":5}',
        'runStage.search.noneWhy {"reason":"runReason.feeds_only"}',
        'runStage.search.skippedWhy {"reason":"runReason.search_limit"}',
        "runStage.search.skipped",
        'runStage.cutoff.failedWhy {"reason":"runReason.topic"}',
        'runStage.issue.full {"found":10,"k":10}',
        "",
    ]


def test_the_release_card_draws_the_day_with_its_buttons_in_place_of_the_english_line() -> None:
    out = _run(
        """
const data = { discovery_day: @@thin@@, stages: [{ name: "scheduler", status: "pending", code: "discovery_day", result: "discovery day waits" }] };
const line = pipelineStageWords(data.stages[0], data);
const other = pipelineStageWords({ name: "scheduler", status: "pending", result: "waiting" }, data);
renderOpsLiveDay(data);
const box = document.getElementById("opsLiveDay");
const shown = { hidden: box.classes.has("hidden"), buttons: buttons(box).map((b) => b._text), words: words(box), red: red(box) };
buttons(box)[1].click();
await tick(); await tick();
renderOpsLiveDay({ discovery_day: @@pool@@ });
const pool = words(box);
renderOpsLiveDay(null);
console.log(JSON.stringify({ line, other, shown, pool, gone: box.classes.has("hidden"), requests: seen.requests,
  pipelines: seen.pipelines, waiting: pipelineStageWords({ code: "discovery_day" }, {}) }));
""",
        thin=_day("thin", found=2, k=10, can_build_anyway=True, can_search_again=True, stages=STAGES),
        pool=_day("pool", found=8, k=10, stages=STAGES[:3]),
    )
    assert out["line"] == 'liveDay.thin {"label":"Рынок жилья","found":2,"need":3}'
    assert out["other"] == "" and out["waiting"] == "opsDay.waiting"
    assert out["shown"]["hidden"] is False and out["shown"]["red"] == 0
    assert out["shown"]["buttons"] == ["liveDay.buildAnyway", "liveDay.searchAgain"]
    assert "runStage.title" in out["shown"]["words"]
    # «Искать заново» on the card is the queue's action, and the card follows it.
    assert out["requests"] == [["POST", "/api/moderation/discovery/runs/run%2F1/search-again"]] and out["pipelines"] == 1
    assert out["pool"][0] == "opsDay.pool" and "runStage.title" in out["pool"]
    assert out["gone"] is True


# --- the price of «Собрать черновик дня» (R-D48) ------------------------------------------------------


def test_the_price_of_the_quick_search_and_who_pays_are_said_before_the_click() -> None:
    out = _run(
        f"""
answers["GET {DAY_PATH}"] = @@day@@;
await loadTopUpPrice();
const hint = document.getElementById("generateTopUpPrice");
const own = {{ text: hint._text, hidden: hint.classes.has("hidden"), title: hint.attrs.title }};
answers["GET {DAY_PATH}"] = @@unknown@@;
await loadTopUpPrice();
const unknown = hint._text;
answers["GET {DAY_PATH}"] = @@pool@@;
await loadTopUpPrice();
const pool = {{ text: hint._text, hidden: hint.classes.has("hidden") }};
answers["GET {DAY_PATH}"] = refusal("discovery_disabled", "off");
await loadTopUpPrice();
console.log(JSON.stringify({{ own, unknown, pool, off: hint.classes.has("hidden"), requests: seen.requests.length,
  noPool: liveDayNode(@@noPool@@) && words(liveDayNode(@@noPool@@)) }}));
""",
        day=_day("none", top_up={"queries": 5, "price_rub": "7.36", "payer": "owner"}),
        unknown=_day("none", top_up={"queries": 5, "price_rub": None, "payer": "owner"}),
        pool=_day("pool", found=8, k=10),
        noPool=_day("no_pool", reason="run_failed", top_up={"queries": 5, "price_rub": "7.36", "payer": "owner"}),
    )
    assert out["own"] == {
        "text": 'topUp.price {"queries":5,"price":"7,36","payer":"topUp.payer.own"}', "hidden": False, "title": "topUp.parts",
    }
    assert out["unknown"] == 'topUp.priceUnknown {"queries":5}'
    assert out["pool"] == {"text": "", "hidden": True}
    assert out["off"] is True and out["requests"] == 4
    # The queue's block of a day without a pool says the same price instead of «платно».
    assert 'topUp.price {"queries":5,"price":"7,36","payer":"topUp.payer.own"}' in out["noPool"]


def test_the_administrator_on_a_moderators_desk_is_told_the_owner_pays() -> None:
    out = _run(
        """
console.log(JSON.stringify({ text: topUpHintText(@@day@@), platform: topUpPayerText({ payer: "platform" }) }));
""",
        admin=True,
        scope="acct-moderator",
        day=_day("none", top_up={"queries": 5, "price_rub": "7.36", "payer": "owner"}),
    )
    assert out["text"] == 'topUp.price {"queries":5,"price":"7,36","payer":"topUp.payer.owner"}'
    assert out["platform"] == "topUp.payer.platform"


def test_the_overview_of_every_owner_asks_no_price() -> None:
    out = _run(
        f"""
scopeAll = true;
answers["GET {DAY_PATH}"] = @@day@@;
await loadTopUpPrice();
console.log(JSON.stringify({{ requests: seen.requests, hidden: document.getElementById("generateTopUpPrice").classes.has("hidden") }}));
""",
        day=_day("none", top_up={"queries": 5, "price_rub": "7.36", "payer": "owner"}),
    )
    assert out == {"requests": [], "hidden": True}


# --- «Расходы» (COST-04) -------------------------------------------------------------------------------


def test_the_spend_has_the_lines_of_the_search_and_the_day_limits() -> None:
    out = _run(
        f"""
usageSummary = {{ by_discovery: @@lines@@ }};
const group = usageDiscoveryGroup();
usageSummary = {{ by_discovery: [] }};
const empty = usageDiscoveryGroup();
answers["GET {DAY_PATH}"] = @@shadow@@;
await loadUsageDayLimits();
const card = document.getElementById("usageDayLimits");
const list = document.getElementById("usageDayLimitsList");
const note = document.getElementById("usageDayLimitsNote");
const shown = {{ hidden: card.classes.has("hidden"), items: list.children.map((item) => words(item)),
  spent: walk(list).filter((item) => item.classes.has("is-spent")).length, red: red(card),
  lede: document.getElementById("usageDayLimitsLede")._text, note: note._text, noteHidden: note.classes.has("hidden") }};
answers["GET {DAY_PATH}"] = @@off@@;
await loadUsageDayLimits();
console.log(JSON.stringify({{ group: group && words(group), empty, shown, off: card.classes.has("hidden") }}));
""",
        lines=[
            {"line": "search", "calls": 12, "unpriced": 0, "totals": {"RUB": "0.366000"}},
            {"line": "grades", "calls": 4, "unpriced": 1, "totals": {"USD": "0.010000"}},
        ],
        shadow=_day(
            "none",
            mode="shadow",
            limits={
                "search": {"used": 12, "cap": 150}, "search_sync": {"used": 30, "cap": 30}, "wordstat": {"used": 0, "cap": 10},
                "preview": {"used": 0, "cap": 3}, "preview_sync": {"used": 0, "cap": 2}, "brief_parse": {"used": 1, "cap": 20},
                "brief_save": {"used": 0, "cap": 10}, "search_again": {"used": 0, "cap": 2}, "build_anyway": {"used": 0, "cap": 1},
            },
            topic_limits=[{"name": "catalog_rebuild", "topic": "housing", "used": 1, "cap": 2, "topic_label": XSS, "topic_label_en": "Housing"}],
        ),
        off=_day("none", mode="off", limits={}, limits_day=None),
    )
    assert out["group"] == [
        "usage.group.discovery",
        'usage.discovery.line.search | {"RUB":"0.366000"} | calls 12 | 0',
        'usage.discovery.line.grades | {"USD":"0.010000"} | calls 4 | 1',
    ]
    assert out["empty"] is None
    shown = out["shown"]
    assert shown["hidden"] is False and shown["red"] == 0 and shown["lede"] == 'usage.limits.lede {"date":"day(2026-10-13)"}'
    assert shown["items"][0] == ["usage.limits.search", 'usage.limits.value {"used":12,"cap":150}']
    assert shown["items"][1] == ["usage.limits.search_sync", 'usage.limits.value {"used":30,"cap":30}', " · usage.limits.spent"]
    assert shown["spent"] == 1 and len(shown["items"]) == 10
    # The topic's name stays text.
    assert shown["items"][-1][0] == "usage.limits.catalog_rebuild " + json.dumps({"label": XSS}, ensure_ascii=False, separators=(",", ":"))
    assert shown["note"] == "usage.limits.shadow" and shown["noteHidden"] is False
    assert out["off"] is True
