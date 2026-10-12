"""The cabinet «Тематики» of Discovery v2 in the console (step DS-1.8; change `topic-brief-v1`).

`docs/discovery/12-topic-intake-ux.md` U2-U3, `docs/design/material-guide.ru.md`.

- **Hidden until the service says so**: no cabinet while `DISCOVERY_ENABLED`
  is off or the owner's effective mode is `off`; the administrator's queue
  whatever their own mode; the registers of the policy whenever they are read.
- **Text, never markup**: every string from a model, the open web or a
  moderator goes through `textContent`; `<img onerror>` stays a string, and a
  link is made of an `http`/`https` address alone.
- **The window**: the input, the card, a chosen option applied without a call
  (with the level of its places), the refusal with its category, reason and
  number, and «Оспорить решение».
- **The plan of v1** says what the policy decided: a refused save with its
  number, a suspended rubric -- in the support colour, never red.

The scripts run in node over a small fake DOM (`_dom()`); nothing reaches a network.
"""

from __future__ import annotations

import json
import re

from annotated_types import MaxLen

from app.api.requests import BriefDecisionRequest, BriefParseRequest, DisputeRequest
from app.discovery import brief as brief_module
from app.prompts.brief import ANSWER_KEYS, TOPIC_BRIEF_DRAFT_SCHEMA
from tests import _frontend as fe

NODE_TIMEOUT = 30
XSS = '<img src=x onerror="globalThis.pwned = 1">'

DYNAMIC_KEYS = (
    *(f"topicIntake.stage.{stage}" for stage in ("brief", "answers", "save", "dispute")),
    *(f"discovery.disputeState.{state}" for state in ("open", "upheld", "overturned")),
    *(f"policyRegisters.refused.{reason}" for reason in ("shrunk", "empty")),
    *(f"topicIntake.level.{level}" for level in brief_module.GEO_LEVELS),
    *(f"topicIntake.add.{kind}" for kind in ("include", "exclude", "geography")),
    *(f"topicIntake.language.{code}" for code in ("ru", "en")),
    *(f"adminTopics.field.{field}" for field in ("label_ru", "scope_ru", "include", "exclude", "geography", "keywords", "languages")),
)


def _block() -> str:
    script = fe.script()
    return fe.function_body(script, "// --- Discovery v2: «Тематики»", "function setReviewStatus(")


def _dom() -> str:
    """Just enough of the DOM for the cabinet: elements, attributes, events, a few lookups."""

    return r"""
const created = [];
function el(tag) {
  const node = {
    tag, children: [], attrs: {}, listeners: {}, className: "", value: "", disabled: false, id: "",
    checked: false, readOnly: false, type: "", maxLength: -1, rows: 0, selected: false, name: "",
    innerHTMLWrites: 0, classes: new Set(), focused: 0, _text: "",
    get textContent() { return this._text + this.children.map((child) => child.textContent).join(""); },
    set textContent(value) { this._text = String(value); this.children = []; },
    get innerHTML() { return ""; },
    set innerHTML(value) { this.innerHTMLWrites += 1; },
    append(...nodes) { this.children.push(...nodes); },
    appendChild(child) { this.children.push(child); return child; },
    replaceChildren(...nodes) { this.children = nodes; },
    setAttribute(name, value) { this.attrs[name] = String(value); },
    getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; },
    addEventListener(type, handler) { (this.listeners[type] = this.listeners[type] || []).push(handler); },
    click() { (this.listeners.click || []).forEach((handler) => handler({ target: this, preventDefault() {} })); },
    focus() { this.focused += 1; },
    querySelector(selector) {
      const match = /^\[([\w-]+)\]$/.exec(selector);
      return match ? walk(this).find((node) => node !== this && node.attrs[match[1]] !== undefined) || null : null;
    },
    showModal() { this.open = true; },
    close() { this.open = false; },
  };
  Object.defineProperty(node, "classList", { get() {
    return {
      add: (name) => node.classes.add(name),
      remove: (name) => node.classes.delete(name),
      contains: (name) => node.classes.has(name),
      toggle: (name, on) => {
        const next = on === undefined ? !node.classes.has(name) : Boolean(on);
        if (next) node.classes.add(name); else node.classes.delete(name);
        return next;
      },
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


def _harness(body: str, *, is_admin: bool = False, language: str = "ru") -> str:
    script = fe.script()
    return (
        _dom()
        + "const t = (key, params) => (params ? `${key} ${JSON.stringify(params)}` : key);\n"
        + f"let currentLanguage = {json.dumps(language)};\n"
        + f"let isAdmin = {json.dumps(is_admin)};\nlet isModeratorAuthorized = true;\n"
        + "let topicPlanMeta = null;\nlet topicPlanDraft = null;\n"
        + "const seen = { requests: [], toasts: [], failures: [], fieldErrors: [] };\n"
        + "let answers = {};\n"
        + "async function apiFetch(url, options) {\n"
        + "  seen.requests.push([url, options ? JSON.parse(options.body || 'null') : null]);\n"
        + "  const answer = answers[url.split('?')[0]];\n"
        + "  if (answer instanceof Error) throw answer;\n"
        + "  return answer === undefined ? {} : answer;\n"
        + "}\n"
        + "function showToast(text, tone) { seen.toasts.push([text, tone || 'info']); }\n"
        + "function reportLoadFailure(error) { seen.failures.push(error.code || String(error)); }\n"
        + "function setFieldError(input, message) { seen.fieldErrors.push([input.id, message]); }\n"
        + "function clearFieldError() {}\n"
        + "function ownerScopeIsAll() { return false; }\n"
        + "function formatPlanStamp(value) { return value ? `stamp(${value})` : ''; }\n"
        + "function topicRowLabel(row) { return row ? row.label_ru : ''; }\n"
        + "function topicsEditable() { return true; }\n"
        + "function renderTopicRows() {}\nfunction renderTopicSchedule() {}\n"
        + "function scheduledWeekdays() { return [0, 1, 2, 3, 4]; }\n"
        + "function uniqueTopicSlug(base) { return base || 'topic'; }\n"
        + "function slugifyTopic(name) { return String(name).toLowerCase().replace(/[^a-z0-9]+/g, '_') || 'topic'; }\n"
        + fe.function_body(script, "const FIELD_LIMITS", "const CONSOLE_LOGIN_PATTERN")
        + _block()
        + "\n(async () => {\n"
        + body
        + "\n})().catch((error) => { console.log(JSON.stringify({ crash: String(error && error.stack || error) })); });\n"
    )


def _run(body: str, **kwargs) -> dict:
    out = json.loads(fe.run_node(_harness(body, **kwargs), timeout=NODE_TIMEOUT))
    assert "crash" not in out, out.get("crash")
    return out


def _fields(**changes) -> dict:
    fields = {
        "status": "ok", "input_language": "ru", "label_ru": "Рынок жилья", "label_en": "Housing",
        "scope_ru": "Новостройки и ипотека.", "scope_en": "New buildings and mortgages.",
        "include": [{"text_ru": "новостройки", "text_en": "new buildings", "origin": "user", "verbatim": "новостройки"}],
        "exclude": [], "entities": [], "languages": None, "geography": None, "freshness_hours": None,
        "expected_breadth": "medium", "source_examples": [], "keywords": ["ипотека"], "assumptions": [],
        "questions": [], "split": [], "edition_hint": None, "instructions_ignored": False,
    }
    fields.update(changes)
    return fields


# --- the markup ---------------------------------------------------------------------------------


def test_the_cabinet_and_its_windows_are_in_the_document_closed() -> None:
    html = fe.index()
    for element_id in ("discoveryCabinet", "policyRegistersCard"):
        tag = html[html.rindex("<", 0, html.index(f'id="{element_id}"')) : html.index(">", html.index(f'id="{element_id}"'))]
        assert "hidden" in tag.split('class="')[1].split('"')[0].split(), element_id
    for dialog in ("briefDialog", "briefReviewDialog"):
        assert '<dialog class="auth-dialog auth-dialog-wide' in html[html.rindex("<", 0, html.index(f'id="{dialog}"')) :][:60]
    add = html[html.index('id="discoveryAddTopicBtn"') - 80 : html.index('id="discoveryAddTopicBtn"') + 120]
    assert "data-owner-single" in add
    # The cabinet stands above the catalogue of v1, which is left as it was.
    assert html.index('id="discoveryCabinet"') < html.index('id="topicsRows"') < html.index('id="topicsSchedule"')


def test_every_label_of_the_cabinet_is_in_both_dictionaries() -> None:
    i18n = fe.i18n()
    ru = i18n[i18n.index("  ru: {") : i18n.index("  en: {")]
    en = i18n[i18n.index("  en: {") :]
    keys = set(re.findall(r't\("((?:discovery|niche|topicIntake|adminTopics|policyRegisters|topics)\.[\w.]+)"', _block()))
    keys |= set(DYNAMIC_KEYS)
    html = fe.index()
    start = html.index('id="discoveryCabinet"')
    keys |= set(re.findall(r'data-i18n(?:-[a-z]+)?="([^"]+)"', html[start : html.index('id="topicsRows"')]))
    for dialog in ("briefDialog", "briefReviewDialog"):
        part = html[html.index(f'id="{dialog}"') :]
        keys |= set(re.findall(r'data-i18n(?:-[a-z]+)?="([^"]+)"', part[: part.index("</dialog>")]))
    assert {"topicIntake.refusedTitle", "adminTopics.refusalStands", "policyRegisters.accept"} <= keys
    missing = [key for key in sorted(keys) if f'"{key}"' not in ru or f'"{key}"' not in en]
    assert not missing, missing


def test_the_cabinet_writes_text_never_markup() -> None:
    block = _block()
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert sink not in block, sink


def test_the_console_keeps_the_answer_keys_of_the_brief() -> None:
    found = re.search(r"const BRIEF_ANSWER_KEYS = \[(.*?)\];", _block(), re.S).group(1)
    assert tuple(re.findall(r'"([a-z_]+)"', found)) == ANSWER_KEYS


# --- the pure helpers ---------------------------------------------------------------------------


def test_a_link_is_made_of_an_http_address_alone() -> None:
    out = _run(
        """
const cases = ["https://example.test/a", "http://example.test", "javascript:alert(1)", "JAVASCRIPT:alert(1)",
  "data:text/html,<b>x</b>", "vbscript:x", "//example.test", "/relative", "", "https://"];
console.log(JSON.stringify(cases.map((value) => safeExternalHref(value))));
"""
    )
    assert out == ["https://example.test/a", "http://example.test/", "", "", "", "", "", "", "", ""]


def test_a_chosen_option_is_applied_with_the_level_of_its_places() -> None:
    option = {
        "id": "a", "label_ru": "Казань", "label_en": "Kazan",
        "apply": {
            "scope_ru": None, "scope_en": None, "add_include_ru": ["новостройки", "ЖК"], "add_exclude_ru": ["аренда"],
            "geography": [{"name_ru": "Казань", "name_en": "Kazan", "level": "city"}], "languages": ["ru"],
        },
    }
    out = _run(f"console.log(JSON.stringify(applyBriefOption({json.dumps(_fields(), ensure_ascii=False)}, {json.dumps(option, ensure_ascii=False)})));")

    assert [entry["text_ru"] for entry in out["include"]] == ["новостройки", "ЖК"]
    assert out["exclude"] == [{"text_ru": "аренда", "text_en": "", "origin": "user", "verbatim": ""}]
    assert out["geography"] == [{"name_ru": "Казань", "name_en": "Kazan", "level": "city", "origin": "user", "verbatim": ""}]
    assert out["languages"]["allowed"] == ["ru"]
    assert sorted(out) == sorted(ANSWER_KEYS)


# --- the cabinet --------------------------------------------------------------------------------


def test_nothing_shows_until_the_service_says_so() -> None:
    out = _run(
        """
answers["/api/moderation/discovery"] = Object.assign(new Error("off"), { code: "discovery_disabled", status: 409 });
await loadDiscovery();
const off = discoveryCabinet.classList.contains("hidden");
answers["/api/moderation/discovery"] = { available: false, mode: "off", registers_fresh: false };
await loadDiscovery();
const modeOff = discoveryCabinet.classList.contains("hidden");
answers["/api/moderation/discovery"] = { available: true, mode: "shadow", registers_fresh: false, niche: null, topics: [], disputes: [], dispute_usage: {} };
await loadDiscovery();
console.log(JSON.stringify({ off, modeOff, on: !discoveryCabinet.classList.contains("hidden"),
  ownShown: !discoveryOwnBlock.classList.contains("hidden"), waitShown: !discoveryRegistersNote.classList.contains("hidden"),
  queueShown: !discoveryQueueBlock.classList.contains("hidden"), failures: seen.failures,
  asked: seen.requests.map(([url]) => url) }));
"""
    )
    assert (out["off"], out["modeOff"], out["on"], out["ownShown"]) == (True, True, True, True)
    # Stale registers: every new topic waits for the administrator, said as a wait.
    assert out["waitShown"] is True and out["queueShown"] is False
    # A switched-off service is no failure to report; a moderator never asks for the queue.
    assert out["failures"] == []
    assert set(out["asked"]) == {"/api/moderation/discovery"}


def test_the_administrators_queue_shows_whatever_their_own_mode() -> None:
    queue = {
        "count": 1,
        "conditions": [],
        "items": [{
            "kind": "dispute", "owner": {"account_id": "a1", "login": "editor.one", "display_name": None},
            "dispute": {"dispute_id": "D1", "refusal_id": "R1", "created_at": "2026-10-12T10:00:00", "comment": XSS,
                        "category": {"label_ru": XSS, "label_en": XSS, "reason_ru": "r", "reason_en": "r"},
                        "refusal": {"input_text": XSS}, "overturn_allowed": True},
        }],
    }
    out = _run(
        f"""
answers["/api/moderation/discovery"] = {{ available: false, mode: "off", registers_fresh: true }};
answers["/api/admin/discovery/queue"] = {json.dumps(queue)};
await loadDiscovery();
const row = discoveryQueueList.children[0];
row.children[row.children.length - 1].children[0].click();
console.log(JSON.stringify({{
  cabinet: !discoveryCabinet.classList.contains("hidden"), own: !discoveryOwnBlock.classList.contains("hidden"),
  queue: !discoveryQueueBlock.classList.contains("hidden"), state: discoveryQueueState.textContent,
  review: briefReviewDialog.open === true, text: briefReviewBody.textContent,
  buttons: briefReviewActions.children.map((button) => button.textContent),
  markup: created.filter((node) => node.innerHTMLWrites || ["img", "script"].includes(node.tag)).length,
}}));
""",
        is_admin=True,
    )
    assert (out["cabinet"], out["own"], out["queue"], out["review"]) == (True, False, True, True)
    assert out["state"] == 'adminTopics.state {"count":1}'
    assert XSS in out["text"] and out["markup"] == 0
    assert out["buttons"] == ["topicIntake.close", "adminTopics.overturn", "adminTopics.refusalStands"]


def test_a_card_from_the_open_web_stays_text_and_a_strange_address_is_no_link() -> None:
    fields = _fields(
        label_ru=XSS,
        include=[{"text_ru": XSS, "text_en": XSS, "origin": "model", "verbatim": ""}],
        source_examples=[
            {"name": XSS, "domain": "javascript:alert(1)", "domain_status": "unverified", "source_type": "other",
             "why_ru": XSS, "why_en": XSS, "origin": "model", "verbatim": ""},
            {"name": "Пример", "domain": "realty.example.test", "domain_status": "unverified", "source_type": "specialist_media",
             "why_ru": "профильное", "why_en": "specialist", "origin": "model", "verbatim": ""},
        ],
    )
    state = {
        "available": True, "mode": "shadow", "registers_fresh": True, "niche": None, "disputes": [], "dispute_usage": {},
        "topics": [{"topic_slug": "housing", "level": "topic", "in_force": 1, "goes_out": True, "versions": 1,
                    "newest": {"topic_slug": "housing", "level": "topic", "version": 1, "state": "active",
                               "verdict_current": True, "verdict": {"status": "allowed", "category": None, "wait": None,
                                                                    "conditions": [], "decision_id": None},
                               "brief": {**fields, "source_text": XSS, "notes": []}, "admin_comment": None}}],
    }
    out = _run(
        f"""
answers["/api/moderation/discovery"] = {json.dumps(state, ensure_ascii=False)};
await loadDiscovery();
const card = discoveryTopics.children[0];
card.children[card.children.length - 1].children[0].click();
const links = walk(briefStep).filter((node) => node.tag === "a");
console.log(JSON.stringify({{
  title: briefDialogTitle.textContent, step: briefStep.textContent,
  links: links.map((node) => [node.attrs.href, node.attrs.rel, node.attrs.target]),
  markup: created.filter((node) => node.innerHTMLWrites || ["img", "script"].includes(node.tag)).length,
  pwned: globalThis.pwned || 0, open: briefDialog.open === true, asked: seen.requests.map(([url]) => url),
}}));
"""
    )
    assert out["open"] is True
    # An existing brief opens on its card: no call (K5).
    assert out["asked"] == ["/api/moderation/discovery"]
    assert XSS in out["step"] and out["markup"] == 0 and out["pwned"] == 0
    assert out["links"] == [["https://realty.example.test/", "noopener noreferrer", "_blank"]]


def test_a_parse_shows_the_card_and_a_wait_names_a_restricted_category() -> None:
    verdict = {
        "status": "pending", "wait": "category", "decision_id": None,
        "category": {"code": "О-01", "tier": "restricted", "label_ru": "Медицина", "label_en": "Medicine", "reason_ru": "r", "reason_en": "r"},
        "conditions": [{"code": "ru_only", "label_ru": "Только русские источники", "label_en": "Russian sources only"}],
    }
    out = _run(
        f"""
discoveryState = {{ available: true, registers_fresh: true, topics: [], niche: null }};
answers["/api/moderation/discovery/briefs/parse"] = {{ draft: {{ fields: {json.dumps(_fields(), ensure_ascii=False)}, notes: [], parsed_by: "model", channel_mix: "both" }}, verdict: {json.dumps(verdict, ensure_ascii=False)} }};
openBriefDialog({{ level: "topic" }});
briefSourceText.value = "  Новости рынка жилья Казани  ";
await parseBrief([]);
const [url, body] = seen.requests[0];
console.log(JSON.stringify({{ url, body, step: briefStep.textContent, actions: briefActions.children.map((b) => b.textContent),
  busy: briefForm.getAttribute("aria-busy") }}));
"""
    )
    assert out["url"] == "/api/moderation/discovery/briefs/parse"
    assert out["body"] == {"level": "topic", "topic_slug": None, "source_text": "Новости рынка жилья Казани", "answers": []}
    assert "topicIntake.restrictedText" in out["step"] and "Медицина" in out["step"]
    assert "Только русские источники" in out["step"]
    assert out["actions"] == ["topicIntake.cancel", "topicIntake.submit"]
    assert out["busy"] == "false"


def test_a_refusal_says_the_category_the_reason_and_the_number_and_offers_a_dispute() -> None:
    refusal = {
        "topic_index": None, "topic_slug": None, "category": "З-09", "category_label_ru": "Категория",
        "category_label_en": "Category", "reason_ru": "Причина.", "reason_en": "Reason.", "decision_id": "ABCDEF0123",
    }
    out = _run(
        f"""
discoveryState = {{ available: true, registers_fresh: true, topics: [], niche: null }};
answers["/api/moderation/discovery/briefs/parse"] = Object.assign(new Error("refused"), {{ code: "topic_refused", status: 422, payload: {{ refusal: {json.dumps(refusal, ensure_ascii=False)} }} }});
answers["/api/moderation/discovery/disputes"] = {{ dispute: {{ created_at: "2026-10-12T10:00:00" }} }};
openBriefDialog({{ level: "topic" }});
briefSourceText.value = "что-то";
await parseBrief([]);
const refused = {{ step: briefStep.textContent, field: briefSourceText.value, actions: briefActions.children.map((b) => b.textContent) }};
walk(briefStep).find((node) => node.tag === "button" && node.textContent === "topicIntake.appeal").click();
const disputeActions = briefActions.children.map((b) => b.textContent);
briefActions.children[1].click();
await new Promise((resolve) => setTimeout(resolve, 0));
console.log(JSON.stringify({{ refused, disputeActions, sent: seen.requests.find(([url]) => url.endsWith("/disputes")), after: briefStep.textContent }}));
"""
    )
    refused = out["refused"]
    assert "topicIntake.refusedTitle" in refused["step"] and "Категория" in refused["step"] and "Причина." in refused["step"]
    assert '"id":"ABCDEF0123"' in refused["step"]
    # The words do not stay for another try (POL-02).
    assert refused["field"] == "" and "что-то" not in refused["step"]
    assert refused["actions"] == ["topicIntake.close", "topicIntake.another"]
    assert out["disputeActions"] == ["topicIntake.cancel", "topicIntake.appealSend"]
    assert out["sent"] == ["/api/moderation/discovery/disputes", {"decision_id": "ABCDEF0123", "comment": None}]
    assert "topicIntake.appealSent" in out["after"]


def test_a_paused_input_is_a_line_instead_of_the_field_until_the_pause_ends() -> None:
    """POL-08: after five refusals in a day the window says so, and until when -- on opening and on an answer."""

    refusal = {
        "topic_index": None, "topic_slug": None, "category": "З-09", "category_label_ru": "Категория",
        "category_label_en": "Category", "reason_ru": "Причина.", "reason_en": "Reason.", "decision_id": "ABCDEF0123",
    }
    until = "2999-01-01T00:00:00"
    out = _run(
        f"""
discoveryState = {{ available: true, registers_fresh: true, topics: [], niche: null, input_paused_until: "{until}" }};
renderDiscovery();
openBriefDialog({{ level: "topic" }});
const opened = {{ step: briefStep.textContent, field: briefInputStep.classList.contains("hidden"),
  actions: briefActions.children.map((b) => b.textContent), hint: discoveryHint.textContent }};
closeBriefDialog(true);
discoveryState = {{ available: true, registers_fresh: true, topics: [], niche: null, input_paused_until: null }};
answers["/api/moderation/discovery/briefs/parse"] = Object.assign(new Error("refused"), {{ code: "topic_refused", status: 422,
  payload: {{ refusal: {json.dumps(refusal, ensure_ascii=False)}, input_paused_until: "{until}" }} }});
openBriefDialog({{ level: "topic" }});
briefSourceText.value = "что-то";
await parseBrief([]);
const fifth = {{ step: briefStep.textContent, actions: briefActions.children.map((b) => b.textContent) }};
briefActions.children[1].click();
const another = {{ step: briefStep.textContent, field: briefInputStep.classList.contains("hidden"),
  actions: briefActions.children.map((b) => b.textContent) }};
closeBriefDialog(true);
discoveryState = {{ available: true, registers_fresh: true, topics: [], niche: null, input_paused_until: null }};
answers["/api/moderation/discovery/briefs/parse"] = Object.assign(new Error("paused"), {{ code: "topic_input_paused", status: 409,
  payload: {{ code: "topic_input_paused", paused_until: "{until}" }} }});
openBriefDialog({{ level: "topic" }});
briefSourceText.value = "Новости электромобилей";
await parseBrief([]);
console.log(JSON.stringify({{ opened, fifth, another, answered: briefStep.textContent,
  answeredActions: briefActions.children.map((b) => b.textContent), state: discoveryState.input_paused_until }}));
"""
    )
    opened = out["opened"]
    assert "topicIntake.paused" in opened["step"] and until in opened["step"]
    assert opened["field"] is True and opened["actions"] == ["topicIntake.close"]
    assert "topicIntake.paused" in opened["hint"]
    # The fifth refusal is shown with its dispute; «Описать другую тему» then leads to the line.
    assert "topicIntake.refusedTitle" in out["fifth"]["step"] and "topicIntake.appeal" in out["fifth"]["step"]
    assert out["fifth"]["actions"] == ["topicIntake.close", "topicIntake.another"]
    assert "topicIntake.paused" in out["another"]["step"] and out["another"]["field"] is True
    assert out["another"]["actions"] == ["topicIntake.close"]
    # A parse the service refuses as paused turns the window into the line too.
    assert "topicIntake.paused" in out["answered"] and out["answeredActions"] == ["topicIntake.close"]
    assert out["state"] == until


def test_the_registers_card_offers_to_accept_a_real_shrink_only() -> None:
    registers = {
        "sync_enabled": True,
        "freshness": {"extremist_orgs": "ok", "foreign_agents": "stale"},
        "last_success": {"extremist_orgs": "2026-10-12T03:00:00", "foreign_agents": None},
        "registers": [
            {"code": "extremist_orgs", "title_ru": "Экстремистские", "title_en": "Extremist", "mandatory": True},
            {"code": "foreign_agents", "title_ru": "Иноагенты", "title_en": "Foreign agents", "mandatory": True},
        ],
        "runs": [
            {"id": 7, "register": "foreign_agents", "status": "refused", "error": "shrunk", "entries_in_force": 70,
             "diff": {"previous_in_force": 100}},
            {"id": 6, "register": "extremist_orgs", "status": "ok", "error": None, "entries_in_force": 10, "diff": {}},
        ],
    }
    out = _run(
        f"""
answers["/api/admin/discovery/queue"] = {{ items: [], count: 0, conditions: [] }};
answers["/api/admin/discovery/registers"] = {json.dumps(registers, ensure_ascii=False)};
await loadDiscovery();
const items = policyRegistersList.children;
const buttons = walk(policyRegistersList).filter((node) => node.tag === "button").map((node) => node.textContent);
walk(policyRegistersList).find((node) => node.tag === "button").click();
await new Promise((resolve) => setTimeout(resolve, 0));
console.log(JSON.stringify({{ shown: !policyRegistersCard.classList.contains("hidden"), count: items.length, buttons,
  accepted: seen.requests.filter(([url]) => url.includes("/accept")).map(([url]) => url) }}));
""",
        is_admin=True,
    )
    assert out["shown"] is True and out["count"] == 2
    assert out["buttons"] == ["policyRegisters.accept"]
    assert out["accepted"] == ["/api/admin/discovery/registers/runs/7/accept"]


# --- the plan of v1 -----------------------------------------------------------------------------


def test_a_refused_plan_says_the_decision_and_its_number() -> None:
    refusal = {
        "topic_index": 2, "topic_slug": "dark", "category": "З-04", "category_label_ru": "Категория",
        "category_label_en": "Category", "reason_ru": "Причина.", "reason_en": "Reason.", "decision_id": "0123456789",
    }
    out = _run(
        f"""
topicsRefusal = {{ ...{json.dumps(refusal, ensure_ascii=False)}, disputed: "" }};
renderTopicsPolicyNote();
const off = {{ shown: !topicsPolicyNote.classList.contains("hidden"), text: topicsPolicyNote.textContent }};
discoveryState = {{ available: true }};
renderTopicsPolicyNote();
const on = walk(topicsPolicyNote).filter((node) => node.tag === "button").map((node) => node.textContent);
console.log(JSON.stringify({{ off, on }}));
"""
    )
    assert out["off"]["shown"] is True
    assert 'topics.refusedNotice {"index":2,"category":"Категория","reason":"Причина.","id":"0123456789"}' in out["off"]["text"]
    # Without v2 the number goes to the administrator; with it, «Оспорить решение».
    assert "topics.refusedContact" in out["off"]["text"]
    assert out["on"] == ["topicIntake.appeal"]


def test_the_plan_of_v1_shows_a_suspended_rubric_in_the_support_colour() -> None:
    script = fe.script()
    rows = fe.function_body(script, "function renderTopicRows(", "function buildTopicSlugNote(")
    assert 'flag.className = "md-field__support topic-suspended-note";' in rows
    assert "card.appendChild(flag);" in rows and rows.index("card.append(head, fields);") < rows.index("card.appendChild(flag);")
    save = fe.function_body(script, "async function saveTopicPlan(", "async function resetTopicPlan(")
    assert 'error.code === "topic_refused"' in save and "topicsRefusalText(topicsRefusal)" in save
    css = fe.styles()
    for selector in (".topic-suspended-note", ".brief-refusal", ".discovery-item", ".topics-policy-note"):
        body = css[css.index(f"{selector} {{") : css.index("}", css.index(f"{selector} {{"))]
        assert "error" not in body, selector


# --- the wiring ---------------------------------------------------------------------------------


def test_the_cabinet_is_loaded_bound_and_redrawn_with_the_console() -> None:
    script = fe.script()
    reload = fe.function_body(script, "async function reloadOwnedViews(", "bootstrap();")
    assert reload.index("await loadTopicPlan();") < reload.index("await loadDiscovery();")
    assert "closeBriefDialog(true);" in reload and "closeBriefReview();" in reload
    assert "await loadDiscovery();" in fe.function_body(script, "async function signOut(", 'signOutBtn.addEventListener("click", signOut);')
    assert "bindDiscoveryControls();" in fe.function_body(script, "async function bootstrap(", "async function reloadOwnedViews(")
    rerender = fe.function_body(script, "function rerenderForLanguage(", "function bindCoverFallback(")
    assert "renderDiscovery();" in rerender and "renderBriefDialog();" in rerender


def test_the_limits_of_the_brief_are_the_services() -> None:
    from tests.test_form_limits import field_limits

    limits = field_limits()
    props = TOPIC_BRIEF_DRAFT_SCHEMA["properties"]
    assert limits["briefSourceMin"] == brief_module.SOURCE_MIN_CHARS
    assert limits["briefSourceMax"] == brief_module.SOURCE_MAX_CHARS
    assert limits["briefScope"] == props["scope_ru"]["maxLength"]
    assert limits["briefAspect"] == props["include"]["items"]["properties"]["text_ru"]["maxLength"]
    assert limits["briefAspects"] == props["include"]["maxItems"] == props["exclude"]["maxItems"]
    assert limits["briefPlace"] == props["geography"]["items"]["properties"]["name_ru"]["maxLength"]
    assert limits["briefPlaces"] == props["geography"]["maxItems"]
    assert limits["briefAnswer"] == brief_module.ANSWER_MAX_CHARS

    def bound(model, field: str) -> int:
        return next(item.max_length for item in model.model_fields[field].metadata if isinstance(item, MaxLen))

    assert limits["disputeComment"] == bound(DisputeRequest, "comment")
    assert limits["reviewComment"] == bound(BriefDecisionRequest, "comment")
    html = fe.index()
    for element_id, model, field in (("briefSourceText", BriefParseRequest, "source_text"), ("briefReviewComment", BriefDecisionRequest, "comment")):
        tag = html[html.rindex("<", 0, html.index(f'id="{element_id}"')) : html.index(">", html.index(f'id="{element_id}"'))]
        assert f'maxlength="{bound(model, field)}"' in tag, element_id
    # The description's field holds twice the service's limit: a pasted text is
    # never cut silently; past the limit the field refuses it.
    assert bound(BriefParseRequest, "source_text") == 2 * brief_module.SOURCE_MAX_CHARS
