"""Whose material the console is showing, and what rides on that choice.

The selector belongs to the administrator: a moderator has one owner and no
control. What matters here is that the choice reaches the service on every
request about material and on none of the requests about a person, that a
setting is not offered while «Все владельцы» is chosen -- there is nothing to
save it to -- and that a card says whose it is when more than one owner's
material is on screen (`owner-console-v1` T1).

The behavioural cases run the real functions from `app.js` under node, so a
rename in the source shows up here as a failure rather than as a passing test of
a copy.
"""

from __future__ import annotations

import json
import re

import pytest

from tests import _frontend as fe


def _owner_scope_slice() -> str:
    return fe.function_body(fe.script(), "const OWNER_SCOPE_KEY", "function renderOwnerSelect(")


def _harness(*, is_admin: bool, scope: str) -> str:
    """The owner-scope functions with the console's globals stubbed around them."""

    return (
        f"let isAdmin = {'true' if is_admin else 'false'};\n"
        "let isModeratorAuthorized = true;\n"
        "const storage = {};\n"
        "globalThis.localStorage = {\n"
        "  getItem: (key) => (key in storage ? storage[key] : null),\n"
        "  setItem: (key, value) => { storage[key] = value; },\n"
        "};\n"
        + _owner_scope_slice()
        + f"\nownerScope = {json.dumps(scope)};\n"
    )


# --- The markup -------------------------------------------------------------------


def test_the_selector_is_the_administrators_alone() -> None:
    markup = fe.index()

    assert 'id="ownerSelect"' in markup
    # `admin-only hidden` is how every administrator control in this console is
    # written; `refreshAuthUi` reveals them together.
    selector = markup[markup.index('id="ownerSelect"') - 200 : markup.index('id="ownerSelect"') + 40]
    assert "admin-only" in selector and "hidden" in selector
    assert 'data-i18n-aria="owner.selectAria"' in markup


def test_the_forms_that_need_one_owner_are_marked_in_the_markup() -> None:
    """The publication time, the quota, the providers, the day's generation and
    the topic plan: each is saved for one owner, so each says so in the markup
    rather than in a list inside the script that would drift from it."""

    markup = fe.index()

    for anchor in (
        'id="opsPublishTimePanel" data-owner-single',
        'id="opsQuotaPanel" data-owner-single',
        'id="opsBodyLengthPanel" data-owner-single',
        'id="generateLengthPanel" data-owner-single',
        'id="deskProvidersPanel" data-owner-single',
        'id="generateDraftBtn" type="button" data-owner-single',
        'id="saveTopicsBtn" type="button" data-owner-single',
        # Adding a topic and restoring the configuration change one owner's
        # plan as much as saving it does (OR-4, OR-6).
        'id="addTopicBtn" type="button" data-owner-single',
        'id="resetTopicsBtn" type="button" data-owner-single',
        # Filling the form from the template edits one owner's plan too (OR-5).
        'id="templateTopicsBtn" type="button" data-owner-single',
    ):
        assert anchor in markup, anchor
    # The publication-time, quota and provider panels say it in their own
    # status line (`owner.singleOnly`), so a static note there would say it
    # twice. The note stays where no status line exists: under «Сгенерировать»
    # and after the two decision groups (see
    # `test_the_overview_notes_stand_where_no_status_line_does`).
    note = 'class="provider-hint owner-scope-note hidden"'
    assert markup.count(note) == 3
    queue = markup[markup.index('<div class="queue-actions">') : markup.index('<div class="queue-datebar">')]
    assert note in queue
    for panel, end in (
        ('id="opsPublishTimePanel"', 'id="opsQuotaPanel"'),
        ('id="opsQuotaPanel"', 'id="surfaceAdminHint"'),
        ('id="deskProvidersPanel"', '<div class="queue-actions">'),
    ):
        assert note not in markup[markup.index(panel) : markup.index(end)], panel


def test_the_dictionary_carries_the_owner_keys_in_both_languages() -> None:
    dictionary = fe.i18n()

    for key in ("owner.own", "owner.all", "owner.singleOnly", "owner.selectAria", "owner.viewing", "owner.remembered"):
        assert dictionary.count(f'"{key}"') == 2, key
    # The option is an overview, and its name says so (OR-6).
    assert '"owner.all": "Все владельцы (обзор)"' in dictionary
    assert '"owner.all": "All owners (overview)"' in dictionary
    # The static note carries the Russian line the script would write.
    ru_line = next(line for line in dictionary.splitlines() if '"owner.singleOnly": "' in line)
    ru_text = ru_line.split('": "', 1)[1].rsplit('"', 1)[0]
    assert f'data-i18n="owner.singleOnly">{ru_text}</p>' in fe.index()


# --- The behaviour ----------------------------------------------------------------


def test_the_owner_rides_on_requests_about_material_and_on_no_others() -> None:
    """A person's own account, the platform's accounts and the reader's site are
    not about material; naming an owner there would be noise at best."""

    script = _harness(is_admin=True, scope="acc-42") + """
console.log(JSON.stringify({
  desk: withOwnerScope("/api/moderation/pending"),
  desk_with_query: withOwnerScope("/api/moderation/pending?date=2026-09-14"),
  surfaces: withOwnerScope("/api/surfaces"),
  pipeline: withOwnerScope("/api/pipeline/status/latest"),
  security: withOwnerScope("/api/security/sessions"),
  admin: withOwnerScope("/api/admin/accounts"),
  auth: withOwnerScope("/api/auth/session"),
  public: withOwnerScope("/api/public/weeks/current"),
}));
"""

    seen = json.loads(fe.run_node(script))

    assert seen["desk"] == "/api/moderation/pending?owner=acc-42"
    assert seen["desk_with_query"] == "/api/moderation/pending?date=2026-09-14&owner=acc-42"
    assert seen["surfaces"] == "/api/surfaces?owner=acc-42"
    assert seen["pipeline"] == "/api/pipeline/status/latest?owner=acc-42"
    assert seen["security"] == "/api/security/sessions"
    assert seen["admin"] == "/api/admin/accounts"
    assert seen["auth"] == "/api/auth/session"
    assert seen["public"] == "/api/public/weeks/current"


def test_a_moderator_never_names_an_owner() -> None:
    """Their scope is themselves; the service would answer 404 for anybody else,
    and the console must not ask."""

    script = _harness(is_admin=False, scope="acc-42") + """
console.log(JSON.stringify({
  desk: withOwnerScope("/api/moderation/pending"),
  all: (() => { ownerScope = "all"; return withOwnerScope("/api/moderation/pending"); })(),
  isAll: ownerScopeIsAll(),
}));
"""

    seen = json.loads(fe.run_node(script))

    assert seen["desk"] == "/api/moderation/pending"
    assert seen["all"] == "/api/moderation/pending"
    assert seen["isAll"] is False


def test_the_administrators_own_desk_asks_for_nobody() -> None:
    script = _harness(is_admin=True, scope="own") + """
console.log(JSON.stringify({ desk: withOwnerScope("/api/moderation/pending") }));
"""

    assert json.loads(fe.run_node(script))["desk"] == "/api/moderation/pending"


def test_the_chip_names_an_owner_only_when_several_are_on_screen() -> None:
    """One owner's desk needs no chip -- every card would carry the same name."""

    script = _harness(is_admin=True, scope="all") + """
const owner = { account_id: "acc-42", login: "editor.two", display_name: "Вторая редакция" };
const seen = { all: ownerChipText(owner), none: ownerChipText(null) };
ownerScope = "acc-42";
seen.one = ownerChipText(owner);
ownerScope = "own";
seen.own = ownerChipText(owner);
console.log(JSON.stringify(seen));
"""

    seen = json.loads(fe.run_node(script))

    assert seen["all"] == "Вторая редакция"
    assert seen["none"] == ""
    assert seen["one"] == ""
    assert seen["own"] == ""


def test_the_choice_survives_a_reload_and_a_blocked_storage() -> None:
    script = _harness(is_admin=True, scope="own") + """
storeOwnerScope("acc-42");
const remembered = readStoredOwnerScope();
globalThis.localStorage = {
  getItem: () => { throw new Error("blocked"); },
  setItem: () => { throw new Error("blocked"); },
};
storeOwnerScope("acc-7");
console.log(JSON.stringify({ remembered, blocked: readStoredOwnerScope() }));
"""

    seen = json.loads(fe.run_node(script))

    assert seen["remembered"] == "acc-42"
    # A browser that refuses storage still works; it just forgets the choice.
    assert seen["blocked"] == "own"


# --- The budget card --------------------------------------------------------------


def test_the_budget_card_is_in_the_spend_tab() -> None:
    markup = fe.index()

    assert 'id="usageBudgetCard"' in markup
    assert 'id="usageBudgetFigures"' in markup
    # The limit and the rate are the administrator's to set; the figures are
    # read by whoever owns the material.
    admin_block = markup[markup.index('id="usageBudgetAdmin"') - 120 : markup.index('id="usageBudgetAdmin"')]
    assert "admin-only" in admin_block
    for control in ("usageBudgetLimitInput", "usageBudgetSaveBtn", "usageBudgetClearBtn", "usageBudgetFxInput"):
        assert f'id="{control}"' in markup, control


def _tag(markup: str, element_id: str) -> str:
    start = markup.rindex("<", 0, markup.index(f'id="{element_id}"'))
    return markup[start : markup.index(">", start) + 1]


def test_the_limit_and_the_rate_are_two_forms_with_a_hint_each() -> None:
    """OR-2: the limit is typed to the kopeck with a comma, and the reader is
    told so before a refusal, not after. Each field is its own form, so Enter
    saves the field it was pressed in and nothing else."""

    markup = fe.index()
    admin = markup[markup.index('id="usageBudgetAdmin"') : markup.index('<div class="usage-tiles"')]

    for form_id, input_id, hint_id, length in (
        ("usageBudgetLimitForm", "usageBudgetLimitInput", "usageBudgetLimitHint", "16"),
        ("usageBudgetFxForm", "usageBudgetFxInput", "usageBudgetFxHint", "12"),
    ):
        form = _tag(admin, form_id)
        assert form.startswith("<form") and "novalidate" in form, form_id
        field = _tag(admin, input_id)
        # Text, not `type=number`: some locales refuse a comma there and hand
        # the script an empty string for a value it could not read.
        for attribute in ('type="text"', 'inputmode="decimal"', 'autocomplete="off"', f'maxlength="{length}"'):
            assert attribute in field, (input_id, attribute)
        assert f'aria-describedby="{hint_id}"' in field, input_id
        hint = _tag(admin, hint_id)
        assert 'class="md-field__support"' in hint and "data-i18n=" in hint, hint_id

    limit_form = admin[admin.index('id="usageBudgetLimitForm"') : admin.index('id="usageBudgetFxForm"')]
    fx_form = admin[admin.index('id="usageBudgetFxForm"') :]
    # The main action is last in its row (guide §7.1), and the one filled
    # button of the card is the limit's.
    for form, save_id in ((limit_form, "usageBudgetSaveBtn"), (fx_form, "usageBudgetFxSaveBtn")):
        actions = form[form.index('class="usage-budget__actions"') :]
        buttons = [match for match in actions.split("<button")[1:]]
        assert f'id="{save_id}"' in buttons[-1], save_id
        assert 'type="submit"' in buttons[-1], save_id
    assert 'class="btn approve" id="usageBudgetSaveBtn"' in limit_form
    assert 'class="btn" id="usageBudgetFxSaveBtn"' in fx_form
    assert 'id="usageBudgetClearBtn" type="button"' in limit_form


def test_the_budget_keys_exist_in_both_languages() -> None:
    dictionary = fe.i18n()

    for key in (
        "usage.budget.title", "usage.budget.figures", "usage.budget.noLimit",
        "usage.budget.exhausted", "usage.budget.unconverted", "usage.budget.unpriced",
        "usage.budget.fx", "usage.budget.saved", "usage.budget.pickOwner",
        "usage.budget.limitHint", "usage.budget.fxHint", "usage.budget.fxInvalid",
    ):
        assert dictionary.count(f'"{key}"') == 2, key
    # The refusal names the rule, not the service's English detail.
    for line in dictionary.splitlines():
        if '"error.budget_invalid"' in line:
            assert "{detail}" not in line, line


def _money_harness(body: str, *, language: str = "ru") -> str:
    """The console's number helpers (the form-fields section up to the field
    refusal, which the form harness stubs) and the card's `formatMoney`."""

    script = fe.script()
    return (
        f"let currentLanguage = {json.dumps(language)};\n"
        "const DATE_LOCALES = { ru: 'ru-RU', en: 'en-GB' };\n"
        "function t(key, params) { return params ? `${key}:${JSON.stringify(params)}` : key; }\n"
        + fe.function_body(script, "function dateLocale(", "function applyStaticTranslations(")
        + fe.function_body(
            script, "// --- form fields: limits, parsing, errors ---", "// The refusal of one field, under that field"
        )
        + fe.function_body(script, "function formatMoney(", "async function loadBudget(")
        + body
    )


def test_money_is_shown_to_the_kopeck_and_nothing_is_invented() -> None:
    """The service sends exact fixed-point strings; a card reads to the kopeck
    in the reader's notation, rounded half up on the digits (a double would
    turn 1240.505 into 1240.50), and an absent figure stays absent instead of
    becoming zero."""

    script = _money_harness("""
console.log(JSON.stringify({
  exact: formatMoney("300.500000", "ru-RU"),
  grouped: formatMoney("1240.505", "ru-RU"),
  english: formatMoney("1240.505", "en-US"),
  below: formatMoney("0.004999", "ru-RU"),
  half: formatMoney("0.005", "ru-RU"),
  zero: formatMoney("0.000000", "ru-RU"),
  reader: formatMoney("1500.500000"),
  missing: formatMoney(null),
  empty: formatMoney(""),
  nonsense: formatMoney("n/a"),
}));
""")

    seen = json.loads(fe.run_node(script))

    assert seen == {
        "exact": "300,50",
        "grouped": "1 240,51",
        "english": "1,240.51",
        "below": "0,00",
        "half": "0,01",
        "zero": "0,00",
        # Without a locale, the reader's language decides.
        "reader": "1 500,50",
        "missing": "—",
        "empty": "—",
        "nonsense": "n/a",
    }


# The limit form under node: the real handlers, a document of the four
# controls, and the service stubbed.
BUDGET_DOM = r"""
function control(id, extra = {}) {
  return Object.assign({
    id, value: "", disabled: false, listeners: {}, attrs: {},
    addEventListener(type, handler) { this.listeners[type] = handler; },
    setAttribute(key, value) { this.attrs[key] = String(value); },
    removeAttribute(key) { delete this.attrs[key]; },
    focus() {},
  }, extra);
}
const controls = {
  usageBudgetLimitForm: control("usageBudgetLimitForm"),
  usageBudgetFxForm: control("usageBudgetFxForm"),
  usageBudgetLimitInput: control("usageBudgetLimitInput"),
  usageBudgetFxInput: control("usageBudgetFxInput"),
  usageBudgetSaveBtn: control("usageBudgetSaveBtn"),
  usageBudgetClearBtn: control("usageBudgetClearBtn"),
  usageBudgetFxSaveBtn: control("usageBudgetFxSaveBtn"),
};
globalThis.document = { getElementById: (id) => controls[id] || null, activeElement: null };
const seen = { requests: [], errors: [], cleared: [], toasts: [], loads: 0 };
function setFieldError(input, message) { seen.errors.push([input.id, message]); input.attrs["aria-invalid"] = "true"; }
function clearFieldError(input) { seen.cleared.push(input.id); delete input.attrs["aria-invalid"]; }
function showToast(message, kind) { seen.toasts.push([message, kind]); }
async function loadBudget() { seen.loads += 1; }
let refusal = null;
async function apiFetch(url, options) {
  seen.requests.push([url, options.method, JSON.parse(options.body)]);
  if (refusal) throw refusal;
  return {};
}
let ownerScope = "acc-42";
const OWNER_SCOPE_OWN = "own";
const OWNER_SCOPE_ALL = "all";
function submit(formId) {
  return controls[formId].listeners.submit({ preventDefault() {} });
}
"""


def _budget_form_harness(body: str, *, language: str = "ru") -> str:
    script = fe.script()
    return (
        _money_harness("", language=language)
        + BUDGET_DOM
        + fe.function_body(script, "function budgetOwnerId(", "async function loadUsageSummary(")
        + "\nbindBudgetControls();\n(async () => {\n"
        + body
        + "\nconsole.log(JSON.stringify({ seen, disabled: {"
        " save: controls.usageBudgetSaveBtn.disabled, fx: controls.usageBudgetFxSaveBtn.disabled } }));\n})();\n"
    )


def test_a_limit_with_three_decimals_is_refused_under_the_field_and_not_sent() -> None:
    out = json.loads(fe.run_node(_budget_form_harness("""
controls.usageBudgetLimitInput.value = "300,505";
await submit("usageBudgetLimitForm");
""")))

    assert out["seen"]["requests"] == []
    [(field, message)] = out["seen"]["errors"]
    assert field == "usageBudgetLimitInput"
    key, params = message.split(":", 1)
    assert key == "form.error.decimals" and json.loads(params)["digits"] == 2
    # Save stays off while the field says why; editing the field brings it back.
    assert out["disabled"]["save"] is True


def test_editing_a_refused_limit_clears_the_error_and_the_save_comes_back() -> None:
    out = json.loads(fe.run_node(_budget_form_harness("""
controls.usageBudgetLimitInput.value = "300,505";
await submit("usageBudgetLimitForm");
controls.usageBudgetLimitInput.value = "300,50";
controls.usageBudgetLimitInput.listeners.input({});
""")))

    assert "usageBudgetLimitInput" in out["seen"]["cleared"]
    assert out["disabled"]["save"] is False


def test_a_limit_with_a_comma_and_spaces_is_sent_as_the_service_reads_it() -> None:
    out = json.loads(fe.run_node(_budget_form_harness("""
controls.usageBudgetLimitInput.value = "1 500,50";
await submit("usageBudgetLimitForm");
controls.usageBudgetLimitInput.value = "0";
await submit("usageBudgetLimitForm");
""")))

    assert out["seen"]["requests"] == [
        ["/api/admin/accounts/acc-42/budget", "PUT", {"monthly_budget_rub": "1500.50"}],
        # 0 is a limit («генерация запрещена»), not an empty field.
        ["/api/admin/accounts/acc-42/budget", "PUT", {"monthly_budget_rub": "0"}],
    ]
    assert out["seen"]["errors"] == []
    assert out["seen"]["loads"] == 2


def test_the_services_refusals_land_under_their_fields() -> None:
    out = json.loads(fe.run_node(_budget_form_harness("""
refusal = Object.assign(new Error("x"), { code: "budget_fx_required" });
controls.usageBudgetLimitInput.value = "1500";
await submit("usageBudgetLimitForm");
refusal = Object.assign(new Error("x"), { code: "budget_invalid" });
await submit("usageBudgetLimitForm");
controls.usageBudgetFxInput.value = "92,5";
await submit("usageBudgetFxForm");
""")))

    assert out["seen"]["errors"] == [
        ["usageBudgetFxInput", "error.budget_fx_required"],
        ["usageBudgetLimitInput", "error.budget_invalid"],
        ["usageBudgetFxInput", "usage.budget.fxInvalid"],
    ]
    assert out["seen"]["requests"][-1] == ["/api/admin/budget/fx", "PUT", {"usd_rub": "92.5"}]
    assert out["seen"]["toasts"] == []


@pytest.mark.parametrize(("language", "limit", "rate"), [("ru", "1500,50", "92,5"), ("en", "1500.50", "92.5")])
def test_a_number_refusal_gives_an_example_its_field_accepts(language: str, limit: str, rate: str) -> None:
    """«Введите число, например 1500,50» was said under the USD->RUB rate too,
    and a reader who followed it was refused again: the rate takes 1 to
    1000. Each field names its own example, in the reader's notation."""

    out = json.loads(fe.run_node(_budget_form_harness(f"""
controls.usageBudgetLimitInput.value = "abc";
await submit("usageBudgetLimitForm");
controls.usageBudgetFxInput.value = "abc";
await submit("usageBudgetFxForm");
const refused = seen.errors.map(([field, message]) => [field, message]);
seen.errors.length = 0;
controls.usageBudgetLimitInput.value = {json.dumps(limit)};
controls.usageBudgetLimitInput.listeners.input({{}});
await submit("usageBudgetLimitForm");
controls.usageBudgetFxInput.value = {json.dumps(rate)};
controls.usageBudgetFxInput.listeners.input({{}});
await submit("usageBudgetFxForm");
seen.refused = refused;
""", language=language)))

    examples = {}
    for field, message in out["seen"]["refused"]:
        key, params = message.split(":", 1)
        assert key == "form.error.number", message
        examples[field] = json.loads(params)["example"]
    assert examples == {"usageBudgetLimitInput": limit, "usageBudgetFxInput": rate}
    # Followed as written, each example goes through.
    assert out["seen"]["errors"] == []
    assert [request[2] for request in out["seen"]["requests"]] == [
        {"monthly_budget_rub": "1500.50"},
        {"usd_rub": "92.5"},
    ]


def test_a_rate_out_of_range_is_refused_before_sending() -> None:
    out = json.loads(fe.run_node(_budget_form_harness("""
controls.usageBudgetFxInput.value = "0,5";
await submit("usageBudgetFxForm");
controls.usageBudgetFxInput.value = "92,12345";
await submit("usageBudgetFxForm");
""")))

    assert out["seen"]["requests"] == []
    assert [field for field, _ in out["seen"]["errors"]] == ["usageBudgetFxInput", "usageBudgetFxInput"]
    assert out["seen"]["errors"][0][1].startswith("form.error.range:")
    key, params = out["seen"]["errors"][1][1].split(":", 1)
    assert key == "form.error.decimals" and json.loads(params)["digits"] == 4
    assert out["disabled"]["fx"] is True


def test_the_own_desk_still_asks_for_an_owner() -> None:
    """A limit on the administrator's own desk is an owner decision still
    open (it would stop the site's release); the form names nobody there."""

    out = json.loads(fe.run_node(_budget_form_harness("""
ownerScope = "own";
controls.usageBudgetLimitInput.value = "1500";
await submit("usageBudgetLimitForm");
""")))

    assert out["seen"]["requests"] == []
    assert out["seen"]["toasts"] == [["usage.budget.pickOwner", "error"]]


def test_the_field_is_refilled_to_the_kopeck_in_the_readers_notation() -> None:
    body = fe.function_body(fe.script(), "function renderBudget(", "function formatMoney(")

    assert "moneyInputValue(limit)" in body
    assert "limitInput.value = limit || \"\"" not in body


# --- The automation switch ---------------------------------------------------------


def test_the_release_switch_is_in_the_publication_time_panel() -> None:
    markup = fe.index()

    panel = markup[markup.index('id="opsPublishTimePanel"') : markup.index('id="opsQuotaPanel"')]
    assert 'id="publishTimeAutomation"' in panel
    assert 'data-i18n="publishTime.automation"' in panel
    assert '"/api/moderation/schedule/automation"' in fe.app_js()


def test_the_automation_keys_exist_in_both_languages() -> None:
    dictionary = fe.i18n()

    for key in (
        "publishTime.automation", "publishTime.automationOn", "publishTime.automationOff",
        "publishTime.automationSaved", "publishTime.automationCleared",
    ):
        assert dictionary.count(f'"{key}"') == 2, key


def test_the_panel_state_says_whose_desk_it_is() -> None:
    """The administrator looking at a moderator's desk needs the name on screen:
    every other line on the panel reads the same for both."""

    script = (
        "let isAdmin = true;\n"
        'let ownerScope = "acc-42";\n'
        "const OWNER_SCOPE_OWN = 'own';\n"
        "const ownerAccounts = [{ account_id: 'acc-42', login: 'editor.two', display_name: 'Вторая редакция' }];\n"
        "function ownerLabel(account) { return account.display_name || account.login || account.account_id; }\n"
        + fe.function_body(fe.script(), "function ownerViewingLabel(", "async function savePublishAutomation(")
        + """
const seen = { other: ownerViewingLabel() };
ownerScope = "own";
seen.own = ownerViewingLabel();
ownerScope = "acc-nobody";
seen.unknown = ownerViewingLabel();
isAdmin = false;
ownerScope = "acc-42";
seen.moderator = ownerViewingLabel();
console.log(JSON.stringify(seen));
"""
    )

    seen = json.loads(fe.run_node(script))

    assert seen == {"other": "Вторая редакция", "own": "", "unknown": "", "moderator": ""}


# --- The selector follows «Пользователи» (`admin-rights-owner-overview-v1`, OR-1) ---


def _selector_harness(*, is_admin: bool, scope: str, owners: list[dict], fetch: str) -> str:
    """The whole owner-scope block, with a fake selector and a counting reload."""

    return (
        f"let isAdmin = {'true' if is_admin else 'false'};\n"
        "let isModeratorAuthorized = true;\n"
        "const storage = {};\n"
        "globalThis.localStorage = {\n"
        "  getItem: (key) => (key in storage ? storage[key] : null),\n"
        "  setItem: (key, value) => { storage[key] = value; },\n"
        "};\n"
        "const calls = { reloads: 0, fetches: 0 };\n"
        "function t(key) { return key; }\n"
        "const ownerSelect = {\n"
        "  options: [], value: '',\n"
        "  replaceChildren() { this.options = []; },\n"
        "  appendChild(node) { this.options.push(node.value); return node; },\n"
        "  addEventListener() {},\n"
        "};\n"
        "globalThis.document = {\n"
        "  createElement: () => ({ value: '', textContent: '' }),\n"
        "  querySelectorAll: () => [],\n"
        "};\n"
        "const dailySummary = null;\n"
        f"async function apiFetch() {{ calls.fetches += 1; {fetch} }}\n"
        "async function reloadOwnedViews() { calls.reloads += 1; }\n"
        + fe.function_body(fe.script(), "const OWNER_SCOPE_KEY", "if (ownerSelect) {")
        + f"\nownerScope = {json.dumps(scope)};\nstorage.ownerScope = {json.dumps(scope)};\n"
        + f"ownerAccounts = {json.dumps(owners)};\n"
    )


def _report() -> str:
    return (
        "console.log(JSON.stringify({ scope: ownerScope, stored: storage.ownerScope ?? null,"
        " options: ownerSelect.options, reloads: calls.reloads, fetches: calls.fetches }));\n"
    )


EDITOR = {"account_id": "acc-42", "login": "editor.two", "role": "moderator", "status": "active"}
NEWCOMER = {"account_id": "acc-7", "login": "editor.new", "role": "moderator", "status": "active"}


def test_a_granted_moderator_joins_the_selector_without_a_reload() -> None:
    script = _selector_harness(is_admin=True, scope="acc-42", owners=[EDITOR], fetch="return {};") + (
        f"(async () => {{ await refreshOwnerAccounts({json.dumps([EDITOR, NEWCOMER])});\n"
        + _report()
        + "})();\n"
    )

    seen = json.loads(fe.run_node(script))

    assert "acc-7" in seen["options"]
    assert seen["scope"] == "acc-42"
    assert seen["reloads"] == 0
    # The list the action has just loaded is reused: no second request.
    assert seen["fetches"] == 0


def test_the_viewed_moderator_leaving_the_list_brings_the_own_desk_back() -> None:
    demoted = dict(EDITOR, role="guest")
    script = _selector_harness(is_admin=True, scope="acc-42", owners=[EDITOR], fetch="return {};") + (
        f"(async () => {{ await refreshOwnerAccounts({json.dumps([demoted])});\n"
        + _report()
        + "})();\n"
    )

    seen = json.loads(fe.run_node(script))

    assert seen["scope"] == "own"
    assert seen["stored"] == "own"
    assert seen["reloads"] == 1


def test_a_moderator_console_refreshes_nothing() -> None:
    script = _selector_harness(is_admin=False, scope="own", owners=[], fetch="return {};") + (
        f"(async () => {{ await refreshOwnerAccounts({json.dumps([EDITOR])});\n"
        + _report()
        + "})();\n"
    )

    seen = json.loads(fe.run_node(script))

    assert seen["reloads"] == 0
    assert "acc-42" not in seen["options"]


def test_a_failed_owner_list_keeps_the_viewed_moderator() -> None:
    """A refresh that fails must not quietly switch the desk on screen."""

    script = _selector_harness(
        is_admin=True, scope="acc-42", owners=[EDITOR], fetch="throw new Error('offline');",
    ) + (
        "(async () => { await loadOwnerAccounts(); renderOwnerSelect();\n"
        + _report()
        + "})();\n"
    )

    seen = json.loads(fe.run_node(script))

    assert seen["scope"] == "acc-42"
    assert seen["stored"] == "acc-42"
    assert "acc-42" in seen["options"]
    assert seen["reloads"] == 0


def test_every_successful_admin_action_refreshes_the_selector() -> None:
    body = fe.function_body(fe.script(), "async function adminAction(", "async function setModeratorRights(")

    # Only a list that loaded: an empty one after a failure would read as
    # "every moderator is gone" and drop the desk on screen.
    assert "if (await loadAdminAccounts()) await refreshOwnerAccounts(adminAccountList);" in body


# --- «Все владельцы (обзор)» asks nobody's card (`admin-rights-owner-overview-v1`, OR-6) ---

# Each loader of a card that belongs to one owner, sliced up to the function
# that follows it in `app.js`.
SINGLE_OWNER_LOADERS = (
    ("async function loadPublishTime(", "async function savePublishTime("),
    ("async function loadLanguageQuota(", "async function saveLanguageQuota("),
    ("async function loadProviderSettings(", "async function saveProviderSettings("),
    ("async function loadGenerationProfile(", "function tuningDocument("),
    ("async function loadTopicPlan(", "function topicPlanPayload("),
    ("async function loadBudget(", "function budgetOwnerId("),
)


def _scope_is_all() -> str:
    return fe.function_body(fe.script(), "function ownerScopeIsAll(", "function withOwnerScope(")


def _loaders_harness(scope: str, *, signed_in: bool = True) -> str:
    script = fe.script()
    loaders = "".join(fe.function_body(script, start, end) for start, end in SINGLE_OWNER_LOADERS)
    return (
        "let isAdmin = true;\n"
        f"let isModeratorAuthorized = {'true' if signed_in else 'false'};\n"
        f"let ownerScope = {json.dumps(scope)};\n"
        "const OWNER_SCOPE_ALL = 'all';\n"
        "const seen = { urls: [], renders: [] };\n"
        "async function apiFetch(url) { seen.urls.push(url); return {}; }\n"
        "function reportLoadFailure() {}\n"
        "let tuningProfile = 'stale';\n"
        "let budgetState = 'stale';\n"
        "function renderPublishTime(data) { seen.renders.push(['publishTime', data]); }\n"
        "function renderLanguageQuota(data) { seen.renders.push(['quota', data]); }\n"
        "function renderProviderSettings(data) { seen.renders.push(['providers', data]); }\n"
        "function renderPresetSelect() { seen.renders.push(['preset', tuningProfile]); }\n"
        "function writeProviderHint() {}\n"
        "function adoptTopicPlan(data) { seen.renders.push(['topics', data]); }\n"
        "function renderBudget() { seen.renders.push(['budget', budgetState]); }\n"
        + _scope_is_all()
        + loaders
        + """
(async () => {
  await loadPublishTime();
  await loadLanguageQuota();
  await loadProviderSettings();
  await loadGenerationProfile();
  await loadTopicPlan();
  await loadBudget();
  console.log(JSON.stringify(seen));
})();
"""
    )


def test_under_all_owners_no_single_owner_card_is_requested() -> None:
    """The toast «Не удалось загрузить данные кабинета…» was these requests:
    each card belongs to one owner, the service answers «all» with 422
    owner_required by design, and the console asked anyway."""

    overview = json.loads(fe.run_node(_loaders_harness("all")))
    assert overview["urls"] == []
    assert [kind for kind, _ in overview["renders"]] == [
        "publishTime", "quota", "providers", "preset", "topics", "budget",
    ]
    assert all(data is None for _, data in overview["renders"])

    one_owner = json.loads(fe.run_node(_loaders_harness("acc-42")))
    assert one_owner["urls"] == [
        "/api/moderation/schedule",
        "/api/moderation/quota",
        "/api/moderation/providers",
        "/api/moderation/generation/profile",
        "/api/moderation/topics",
        "/api/moderation/budget",
    ]


def test_the_overview_is_an_administrators_signed_in_state() -> None:
    """Signed out, the scope a former administrator left behind means nothing:
    the cards say «sign in», not «pick an owner»."""

    script = (
        "let isAdmin = true;\nlet isModeratorAuthorized = false;\nlet ownerScope = 'all';\n"
        "const OWNER_SCOPE_ALL = 'all';\n"
        + _scope_is_all()
        + "console.log(JSON.stringify({ signedOut: ownerScopeIsAll(),"
        " signedIn: (() => { isModeratorAuthorized = true; return ownerScopeIsAll(); })() }));\n"
    )

    assert json.loads(fe.run_node(script)) == {"signedOut": False, "signedIn": True}


def _node_stub() -> str:
    return (
        "function stub(name) {\n"
        "  return {\n"
        "    name, disabled: false, checked: false, value: '', textContent: '', attrs: {},\n"
        "    setAttribute(key, value) { this.attrs[key] = String(value); },\n"
        "    replaceChildren() {}, appendChild() {},\n"
        "    classList: { toggle() {}, add() {}, remove() {}, contains() { return false; } },\n"
        "  };\n"
        "}\n"
    )


def _render_harness(scope: str, calls: str, *, signed_in: bool = True) -> str:
    script = fe.script()
    return (
        _node_stub()
        + "let isAdmin = true;\n"
        f"let isModeratorAuthorized = {'true' if signed_in else 'false'};\n"
        f"let ownerScope = {json.dumps(scope)};\n"
        "const OWNER_SCOPE_ALL = 'all';\nconst OWNER_SCOPE_OWN = 'own';\n"
        "let ownerAccounts = [];\n"
        "function ownerLabel(account) { return account.login; }\n"
        "function t(key) { return key; }\n"
        "function formatPlanStamp(value) { return value || ''; }\n"
        "function fillProviderSelect() {}\n"
        "function activePresetSideHint() { return ''; }\n"
        "function presetDisplayName(preset) { return preset ? preset.name : ''; }\n"
        "function presetEngineLabel() { return ''; }\n"
        "function writePublishTime() {}\n"
        "function readPublishTime() { return ''; }\n"
        "function publishTimePickerBusy() { return false; }\n"
        "const nodes = {};\n"
        "globalThis.document = { activeElement: null, getElementById: (id) => (nodes[id] = nodes[id] || stub(id)) };\n"
        "const contentProviderSelect = stub('content'), imageProviderSelect = stub('image'),"
        " saveProvidersBtn = stub('saveProviders'), providerHint = stub('providerHint');\n"
        "const publishTimeHourSelect = stub('hour'), publishTimeMinuteSelect = stub('minute'),"
        " savePublishTimeBtn = stub('savePublishTime'), resetPublishTimeBtn = stub('resetPublishTime'),"
        " publishTimeHint = stub('publishTimeHint');\n"
        "const quotaInput = stub('quota'), saveQuotaBtn = stub('saveQuota'), resetQuotaBtn = stub('resetQuota'),"
        " quotaHint = stub('quotaHint');\n"
        "const presetSelect = stub('presetSelect'), openTuningBtn = stub('openTuning'),"
        " applyPresetBtn = stub('applyPreset'), presetActive = stub('presetActive');\n"
        "let providerSettings = null, publishTimeSettings = null, languageQuota = null, tuningProfile = null;\n"
        "let providerSaveInFlight = false, publishTimeSaveInFlight = false, quotaSaveInFlight = false,"
        " tuningSaveInFlight = false;\n"
        + _scope_is_all()
        + fe.function_body(script, "function providerUnavailableHint(", "function renderPublishTime(")
        + fe.function_body(script, "function renderPublishTime(", "async function savePublishAutomation(")
        + fe.function_body(script, "function renderLanguageQuota(", "async function loadLanguageQuota(")
        + fe.function_body(script, "function writeProviderHint(", "function renderTuningDialog(")
        + fe.function_body(script, "function renderPresetChoice(", "// Switching the preset changes")
        + calls
        + """
const controls = [contentProviderSelect, imageProviderSelect, saveProvidersBtn, publishTimeHourSelect,
  publishTimeMinuteSelect, savePublishTimeBtn, resetPublishTimeBtn, quotaInput, saveQuotaBtn, resetQuotaBtn,
  presetSelect, openTuningBtn, applyPresetBtn, nodes.publishTimeAutomation];
console.log(JSON.stringify({
  enabled: controls.filter((node) => !node.disabled).map((node) => node.name),
  hints: { publishTime: publishTimeHint.textContent, quota: quotaHint.textContent,
           preset: presetActive.textContent, providers: providerHint.textContent,
           automation: nodes.opsPublishTimeState.textContent },
  automationChecked: nodes.publishTimeAutomation.checked,
}));
"""
    )


RENDER_WITH_DATA = """
renderProviderSettings({ content_options: [], image_options: [], generated_by: 'x' });
renderPublishTime({ publish_time: '10:00', timezone: 'Europe/Moscow', daily_schedule_enabled: true, is_custom: true });
renderLanguageQuota({ ru_percent: 60, en_percent: 40, is_custom: true });
renderPresetSelect();
"""

RENDER_NULL = """
renderProviderSettings(null);
renderPublishTime(null);
renderLanguageQuota(null);
renderPresetSelect();
"""


def test_under_all_owners_the_forms_stay_disabled() -> None:
    """The renders used to switch the forms back on after `applyOwnerScopeToForms`
    had switched them off. The overview is folded into each `editable`, and the
    card's own status line says why -- not red, it is not a failure."""

    for calls in (RENDER_WITH_DATA, RENDER_NULL):
        seen = json.loads(fe.run_node(_render_harness("all", calls)))
        assert seen["enabled"] == [], calls
        assert seen["hints"]["publishTime"] == "owner.singleOnly"
        assert seen["hints"]["quota"] == "owner.singleOnly"
        assert seen["hints"]["preset"] == "owner.singleOnly"
        assert seen["hints"]["automation"] == "owner.singleOnly"
        # One line says it; the provider line under it stays empty rather
        # than repeating it or claiming a failed load.
        assert seen["hints"]["providers"] == ""
        # The previous owner's switch does not linger under the overview.
        assert seen["automationChecked"] is False


def test_signed_out_cards_still_ask_for_a_sign_in() -> None:
    seen = json.loads(fe.run_node(_render_harness("all", RENDER_NULL, signed_in=False)))

    assert seen["hints"]["publishTime"] == "publishTime.authRequired"
    assert seen["hints"]["quota"] == "quota.authRequired"
    assert seen["hints"]["preset"] == "tuning.authRequired"


def test_one_owner_gets_the_forms_back() -> None:
    seen = json.loads(fe.run_node(_render_harness("acc-42", RENDER_WITH_DATA)))

    assert "savePublishTime" in seen["enabled"]
    assert "saveQuota" in seen["enabled"]
    assert "saveProviders" in seen["enabled"]
    assert seen["hints"]["quota"] != "owner.singleOnly"


def test_generation_is_switched_off_under_the_overview() -> None:
    script = fe.script()
    buttons = fe.function_body(script, "function updateActionButtons(", "function scheduledMomentAsDate(")
    assert "generateDraftBtn.disabled = actionInFlight || ownerScopeIsAll();" in buttons
    # Assistive technology hears the same state the pointer sees.
    assert 'generateDraftBtn.setAttribute("aria-disabled", String(actionInFlight || ownerScopeIsAll()));' in buttons
    generate = fe.function_body(script, "async function generateDraftNow(", "async function submitPublishNow(")
    assert "ownerScopeIsAll()" in generate


def test_the_topics_card_is_gated_by_the_same_rule() -> None:
    script = fe.script()
    editable = fe.function_body(script, "function topicsEditable(", "function buildTopicField(")
    assert "!ownerScopeIsAll()" in editable
    hint = fe.function_body(script, "function renderTopicsHint(", "function renderTopicPlan(")
    assert 't("owner.singleOnly")' in hint
    assert hint.index("topics.authRequired") < hint.index("owner.singleOnly") < hint.index("topics.loadFailed")


def test_the_topic_plan_is_edited_for_one_owner_only() -> None:
    """The markup switches the plan's buttons off under the overview at once;
    the same rule, run under node, keeps `renderTopicPlan` from switching them
    back on."""

    editable = fe.function_body(fe.script(), "function topicsEditable(", "function buildTopicField(")
    script = _harness(is_admin=True, scope="all") + "let topicsSaveInFlight = false;\n" + editable + """
const overview = topicsEditable();
ownerScope = "acc-42";
const oneOwner = topicsEditable();
console.log(JSON.stringify({ overview, oneOwner }));
"""

    assert json.loads(fe.run_node(script)) == {"overview": False, "oneOwner": True}
    markup = fe.index()
    for button in ("addTopicBtn", "saveTopicsBtn", "resetTopicsBtn"):
        tag = markup[markup.index(f'id="{button}"') : markup.index(">", markup.index(f'id="{button}"'))]
        assert "data-owner-single" in tag, button


def test_a_language_switch_redraws_the_overview_lines() -> None:
    """The selector's labels and the status lines written by script keep the
    old language until something redraws them."""

    rerender = fe.function_body(fe.script(), "function rerenderForLanguage(", "function bindCoverFallback(")
    for call in ("renderOwnerSelect();", "renderPresetChoice();", "writeProviderHint();", "renderTopicsHint();"):
        assert call in rerender, call


# --- «Контроль выпуска» under the overview (`admin-rights-owner-overview-v1`, OR-6) ---


def _fake_dom() -> str:
    return (
        "function el(tag) {\n"
        "  return {\n"
        "    tag, children: [], className: '', textContent: '', innerHTML: '', disabled: false,\n"
        "    classes: new Set(),\n"
        "    appendChild(child) { this.children.push(child); return child; },\n"
        "    append(...nodes) { this.children.push(...nodes); },\n"
        "    replaceChildren(...nodes) { this.children = nodes; },\n"
        "    get classList() { const self = this; return {\n"
        "      toggle(name, on) { if (on === undefined ? !self.classes.has(name) : on) self.classes.add(name); else self.classes.delete(name); },\n"
        "      add(name) { self.classes.add(name); }, remove(name) { self.classes.delete(name); },\n"
        "      contains(name) { return self.classes.has(name); } }; },\n"
        "  };\n"
        "}\n"
        "const byId = {};\n"
        "globalThis.document = { createElement: el, getElementById: (id) => (byId[id] = byId[id] || el(id)) };\n"
    )


def _pipeline_harness(scope: str) -> str:
    script = fe.script()
    return (
        _fake_dom()
        + "let isAdmin = true;\nlet isModeratorAuthorized = true;\n"
        f"let ownerScope = {json.dumps(scope)};\n"
        "const OWNER_SCOPE_ALL = 'all';\n"
        "const seen = { urls: [], prompts: [], summaries: [], storage: 0, surfaces: 0 };\n"
        "async function apiFetch(url) { seen.urls.push(url); return { stages: [], surfaces: [], kinds: [] }; }\n"
        "function t(key) { return key; }\n"
        "function formatDate(value) { return value; }\n"
        "const pipelineList = el('pipelineList');\n"
        "const pipelinePromptLogs = el('pipelinePromptLogs');\n"
        "function renderPromptLogs(container, logs, empty) { seen.prompts.push(empty); }\n"
        "function applyDaySummary(summary) { seen.summaries.push(summary); }\n"
        "let surfaceAccounts = ['stale'], surfaceKinds = [], surfacesEnabled = false, surfaceStorageProblem = '';\n"
        "const surfacePanels = [];\n"
        "let currentLanguage = 'ru';\n"
        "function renderSurfaceAccounts() { seen.surfaces += 1; }\n"
        "function renderSurfaceStorageState() { seen.storage += 1; }\n"
        + fe.function_body(script, "function ownerScopeIsAll(", "function withOwnerScope(")
        + fe.function_body(script, "async function loadPipeline(", "function providerOptionLabel(")
        + fe.function_body(script, "async function loadSurfaceAccounts(", "function bindSurfaceControls(")
        + """
(async () => {
  await loadPipeline();
  await loadSurfaceAccounts();
  const rows = pipelineList.children.map((row) => ({
    label: row.children[0].textContent, value: row.children[1].textContent, cls: row.children[1].className,
  }));
  console.log(JSON.stringify({ ...seen, rows, accounts: surfaceAccounts }));
})();
"""
    )


def test_the_release_status_asks_to_pick_an_owner_under_the_overview() -> None:
    """The status route under «all» silently answers with the administrator's
    run; a status nobody asked for is worse than none. One calm line instead:
    no request, no red, no day summary."""

    seen = json.loads(fe.run_node(_pipeline_harness("all")))

    assert seen["urls"] == []
    assert seen["rows"] == [{"label": "owner.all", "value": "owner.pickForStatus", "cls": "value"}]
    assert seen["prompts"] == ["owner.pickForStatus"]
    assert seen["summaries"] == [None]
    # The channel list of one owner is not asked either; the stale list goes.
    assert seen["accounts"] == []
    assert seen["surfaces"] == 1
    assert seen["storage"] == 1


def test_one_owner_gets_the_release_status_and_the_channels() -> None:
    seen = json.loads(fe.run_node(_pipeline_harness("acc-42")))

    assert seen["urls"] == ["/api/pipeline/status/latest", "/api/surfaces"]


def test_the_channel_card_says_why_it_is_closed_without_red() -> None:
    script = fe.script()
    harness = (
        _fake_dom()
        + "let isAdmin = true;\nlet isModeratorAuthorized = true;\nlet ownerScope = 'all';\n"
        "const OWNER_SCOPE_ALL = 'all';\n"
        "let surfaceStorageProblem = 'unloaded';\n"
        "function surfaceStorageMessage() { return 'storage.problem'; }\n"
        "function t(key) { return key; }\n"
        "const surfaceAdminHint = el('surfaceAdminHint');\n"
        + fe.function_body(script, "function ownerScopeIsAll(", "function withOwnerScope(")
        + fe.function_body(script, "function renderSurfaceStorageState(", "function openSurfaceAccountDialog(")
        + """
renderSurfaceStorageState();
const overview = { add: byId.surfaceAddBtn.disabled, hint: surfaceAdminHint.textContent,
  red: surfaceAdminHint.classList.contains("surface-error") };
ownerScope = "acc-42";
renderSurfaceStorageState();
const single = { add: byId.surfaceAddBtn.disabled, hint: surfaceAdminHint.textContent,
  red: surfaceAdminHint.classList.contains("surface-error") };
console.log(JSON.stringify({ overview, single }));
"""
    )

    seen = json.loads(fe.run_node(harness))

    assert seen["overview"] == {"add": True, "hint": "owner.singleOnly", "red": False}
    # One owner with an unusable key is a real problem, and still reads red.
    assert seen["single"] == {"add": True, "hint": "storage.problem", "red": True}


SURFACE_PANEL_DOM = r"""
function el(tag) {
  const node = {
    tagName: String(tag).toUpperCase(), children: [], className: '', textContent: '', disabled: false,
    attrs: {}, classes: new Set(), options: [],
    appendChild(child) { this.children.push(child); return child; },
    append(...nodes) { this.children.push(...nodes); },
    replaceChildren(...nodes) { this.children = nodes; },
    setAttribute(name, value) { this.attrs[name] = String(value); },
    addEventListener() {},
    querySelectorAll(selector) {
      const found = [];
      const walk = (parent) => parent.children.forEach((child) => {
        if (child.tagName === String(selector).toUpperCase()) found.push(child);
        if (child.children) walk(child);
      });
      walk(this);
      return found;
    },
  };
  node.classList = {
    toggle(name, on) { if (on === undefined ? !node.classes.has(name) : on) node.classes.add(name); else node.classes.delete(name); },
    add(name) { node.classes.add(name); }, remove(name) { node.classes.delete(name); },
    contains(name) { return node.classes.has(name); },
  };
  return node;
}
const byId = {};
globalThis.document = { createElement: el, getElementById: (id) => (byId[id] = byId[id] || el(id)) };
"""

PANEL_IDS = (
    "{ list: 'L', status: 'S', bulkAt: 'B', progress: 'P', progressLabel: 'PL', progressBar: 'PB',"
    " stateLine: 'SL', panel: 'PN', publishAll: 'PA', scheduleAll: 'SA' }"
)


def _surface_panel_harness(scope: str, body: str, *, enabled: bool = True) -> str:
    script = fe.script()
    # The flag's real starting value: what a page loaded under the overview has.
    declaration = re.search(r"^let surfacesEnabled = [^;]+;$", fe.app_js(), re.M).group(0)
    return (
        SURFACE_PANEL_DOM
        + "let isAdmin = true;\nlet isModeratorAuthorized = true;\n"
        f"let ownerScope = {json.dumps(scope)};\n"
        "const OWNER_SCOPE_ALL = 'all';\n"
        "let currentLanguage = 'ru';\n"
        "let surfaceAccounts = [], surfaceKinds = [], surfaceStorageProblem = 'unloaded';\n"
        + declaration
        + "\nconst requests = [];\n"
        # The page's list of open panels, which `loadSurfaceAccounts` redraws.
        "const surfacePanels = [];\n"
        "globalThis.window = { confirm: () => true };\n"
        "function t(key) { return key; }\n"
        "function createSurfaceProgress() { return { show() {}, hide() {} }; }\n"
        "function refreshSurfacePanelState(stateLine, panelId, entries, text) {"
        " document.getElementById(stateLine).textContent = text; }\n"
        "function openExpansion() {}\n"
        "function renderSurfaceAccounts() {}\n"
        "function renderSurfaceStorageState() {}\n"
        "async function apiFetch(url) {\n"
        "  requests.push(url);\n"
        f"  if (url === '/api/surfaces') return {{ surfaces: [], kinds: [], enabled: {json.dumps(enabled)} }};\n"
        "  return { surfaces: [{ surface_id: 's1', kind: 'max', kind_title_ru: 'MAX', title: 'pilot',"
        " state: 'published', actions: ['edit', 'publish'] }], adaptation: null };\n"
        "}\n"
        + fe.function_body(script, "function ownerScopeIsAll(", "function withOwnerScope(")
        + fe.function_body(script, "function surfaceKindTitle(", "// One panel per material kind")
        + "const SURFACE_ADAPT_POLL_MS = 1000;\n"
        + fe.function_body(script, "function createSurfacePanel(", "const postSurfaces = createSurfacePanel(")
        + fe.function_body(script, "async function loadSurfaceAccounts(", "function bindSurfaceControls(")
        + "\n(async () => {\n"
        + body
        + "\n})();\n"
    )


def _panel_view() -> str:
    return (
        "const list = document.getElementById('L');\n"
        "console.log(JSON.stringify({ requests, state: document.getElementById('SL').textContent,\n"
        "  notes: list.children.filter((c) => c.className === 'provider-hint').map((c) => c.textContent),\n"
        "  rows: list.children.filter((c) => c.className === 'surface-row').length,\n"
        "  buttons: list.querySelectorAll('button').map((b) => b.disabled) }));\n"
    )


def test_the_overview_never_claims_the_channels_are_switched_off() -> None:
    """After a reload in «Все владельцы (обзор)», every material's channel
    panel said SURFACES_ENABLED was off and hid its rows: the flag is set only
    by `GET /api/surfaces`, one owner's list the overview does not ask for.
    A flag never reported claims nothing; the rows are drawn, read-only."""

    seen = json.loads(fe.run_node(_surface_panel_harness(
        "all",
        "await loadSurfaceAccounts();\n"
        f"const panel = createSurfacePanel('post', {PANEL_IDS});\n"
        "await panel.load('draft-1', 'published');\n"
        + _panel_view(),
    )))

    assert seen["requests"] == ["/api/moderation/draft-1/surfaces?entity_kind=post"]
    assert seen["state"] != "surfaces.off"
    assert "surfaces.off" not in seen["notes"]
    assert seen["rows"] == 1
    assert seen["buttons"] and all(seen["buttons"]), "the overview reads the rows and sends nothing"


def test_a_reported_off_switch_is_still_said() -> None:
    seen = json.loads(fe.run_node(_surface_panel_harness(
        "acc-42",
        "await loadSurfaceAccounts();\n"
        f"const panel = createSurfacePanel('post', {PANEL_IDS});\n"
        "await panel.load('draft-1', 'published');\n"
        # The switch is the service's, not the owner's: it holds under the overview.
        "ownerScope = 'all';\nawait loadSurfaceAccounts();\nawait panel.load('draft-1', 'published');\n"
        + _panel_view(),
        enabled=False,
    )))

    assert seen["state"] == "surfaces.off"
    assert seen["notes"] == ["surfaces.off"]
    assert seen["rows"] == 0


PANEL_VIEW_FN = r"""
function view(ids = { list: 'L', state: 'SL', status: 'S', publishAll: 'PA', scheduleAll: 'SA' }) {
  const list = document.getElementById(ids.list);
  return {
    requests: [...requests],
    state: document.getElementById(ids.state).textContent,
    status: document.getElementById(ids.status).textContent,
    notes: list.children.filter((c) => c.className === 'provider-hint').map((c) => c.textContent),
    rows: list.children.filter((c) => c.className === 'surface-row').length,
    buttons: list.querySelectorAll('button').map((b) => [b.textContent, b.disabled]),
    bulk: [document.getElementById(ids.publishAll).disabled, document.getElementById(ids.scheduleAll).disabled],
  };
}
"""


@pytest.mark.parametrize("enabled", [False, True])
def test_a_panel_drawn_before_the_switch_is_reported_offers_nothing_to_send(enabled: bool) -> None:
    """The real order: `reloadOwnedViews` used to load the material, and with it
    the channel panel, before the channel list that carries SURFACES_ENABLED.
    With the flag still null the panel drew live «Опубликовать» and
    «Опубликовать везде», and when the service then reported the switch off
    nothing redrew it -- a click sent a message the switch was meant to stop.
    A switch not reported yet keeps the rows read-only and says why; once it is
    reported every open panel is redrawn, without asking for its rows again."""

    seen = json.loads(fe.run_node(_surface_panel_harness(
        "acc-42",
        PANEL_VIEW_FN
        + f"const panel = createSurfacePanel('post', {PANEL_IDS});\n"
        "surfacePanels.push(panel);\n"
        "await panel.load('draft-1', 'approved');\n"
        "const before = view();\n"
        "await loadSurfaceAccounts();\n"
        "console.log(JSON.stringify({ before, after: view() }));\n",
        enabled=enabled,
    )))

    before, after = seen["before"], seen["after"]
    assert before["rows"] == 1
    assert before["buttons"] and all(disabled for _label, disabled in before["buttons"]), before
    assert before["bulk"] == [True, True], "«Опубликовать везде» waits for the switch too"
    assert before["state"] != "surfaces.off"
    assert before["status"] == "surfaces.switchUnknown"
    # The redraw draws; it does not ask for the rows a second time.
    assert after["requests"] == ["/api/moderation/draft-1/surfaces?entity_kind=post", "/api/surfaces"]
    if enabled:
        assert after["rows"] == 1
        assert after["buttons"] == [["surfaces.edit", False], ["surfaces.republish", False]]
        assert after["bulk"] == [False, False]
        assert after["status"] == "surfaces.hint"
    else:
        assert after["state"] == "surfaces.off"
        assert after["notes"] == ["surfaces.off"]
        assert after["rows"] == 0
        assert after["bulk"] == [True, True], "a switch reported off closes «Опубликовать везде»"


@pytest.mark.parametrize("enabled", [None, False])
def test_a_click_sends_nothing_while_the_switch_is_not_known_to_be_on(enabled: bool | None) -> None:
    """Defence in depth, as for the overview: the buttons are off, and the
    actions themselves refuse too."""

    set_flag = "" if enabled is None else f"surfacesEnabled = {json.dumps(enabled)};\n"
    seen = json.loads(fe.run_node(_surface_panel_harness(
        "acc-42",
        PANEL_VIEW_FN
        + f"const panel = createSurfacePanel('post', {PANEL_IDS});\n"
        "await panel.load('draft-1', 'approved');\n"
        + set_flag
        + "panel.entries = panel.entries.length ? panel.entries : [{ surface_id: 's1', title: 'pilot' }];\n"
        "await panel.run(panel.entries[0], 'publish');\n"
        "console.log(JSON.stringify(view()));\n",
    )))

    assert seen["requests"] == ["/api/moderation/draft-1/surfaces?entity_kind=post"]
    assert seen["status"] == ("surfaces.switchUnknown" if enabled is None else "surfaces.off")
    panel = fe.function_body(fe.script(), "function createSurfacePanel(", "const postSurfaces = createSurfacePanel(")
    publish_all = panel[panel.index("async function publishAll(") : panel.index("const publishAllBtn")]
    assert "if (refusedBySwitch()) return;" in publish_all


DIGEST_PANEL_IDS = (
    "{ list: 'DL', status: 'DS', bulkAt: 'DB', progress: 'DP', progressLabel: 'DPL', progressBar: 'DPB',"
    " stateLine: 'DSL', panel: 'DPN', publishAll: 'DPA', scheduleAll: 'DSA' }"
)

RELOAD_LOADERS = (
    "loadDeskDates loadProviderSettings loadGenerationProfile loadTopicPlan "
    "loadPublishTime loadLanguageQuota loadSourceFeeds loadBodyLength loadPipeline loadUsage loadBudget loadDiscovery"
).split()


def _reload_order_harness(start: str, enabled: bool) -> str:
    """The real `reloadOwnedViews`, `createSurfacePanel` and `loadSurfaceAccounts`
    in the order bootstrap, the sign-in and a switch to one owner run them. The
    channel list answers slower than the material, and after every request and
    every answer the harness notes which buttons a click could use."""

    script = fe.script()
    declaration = re.search(r"^let surfacesEnabled = [^;]+;$", fe.app_js(), re.M).group(0)
    row = {
        "surface_id": "s1", "kind": "max", "kind_title_ru": "MAX", "title": "pilot",
        "state": "idle", "actions": ["adapt", "edit", "publish"],
    }
    return (
        SURFACE_PANEL_DOM
        + "let isAdmin = true;\nlet isModeratorAuthorized = true;\n"
        f"let ownerScope = {json.dumps('all' if start == 'switch' else 'acc-42')};\n"
        "const OWNER_SCOPE_ALL = 'all';\n"
        "let currentLanguage = 'ru';\n"
        "let ownerAccountsLoaded = true;\n"
        "let surfaceAccounts = [], surfaceKinds = [], surfaceStorageProblem = 'unloaded';\n"
        + declaration
        + "\nconst requests = [], samples = [];\n"
        "globalThis.window = { confirm: () => true };\n"
        "function t(key) { return key; }\n"
        "function createSurfaceProgress() { return { show() {}, hide() {} }; }\n"
        "function refreshSurfacePanelState(stateLine, panelId, entries, text) {"
        " document.getElementById(stateLine).textContent = text; }\n"
        "function openExpansion() {}\n"
        "function renderSurfaceAccounts() {}\n"
        "function renderSurfaceStorageState() {}\n"
        "async function loadOwnerAccounts() {}\n"
        "function renderOwnerSelect() {}\n"
        "function applyOwnerScopeToForms() {}\n"
        # The channel showcase dialog closes on an owner switch (channel-showcase-v1),
        # and so do the window of a brief and the review of one (step DS-1.8) and
        # the window of a topic's catalogue (step DS-2.10).
        "function closeChannelShowcaseDialog() {}\n"
        "function closeBriefDialog() {}\nfunction closeBriefReview() {}\nfunction closeCatalogDialog() {}\n"
        # What a click could use right now: an enabled button in a drawn panel.
        "function live() {\n"
        "  const found = [];\n"
        "  [['L', 'PA', 'SA'], ['DL', 'DPA', 'DSA']].forEach(([list, all, schedule]) => {\n"
        "    const node = document.getElementById(list);\n"
        "    if (!node.children.length) return;\n"
        "    node.querySelectorAll('button').forEach((b) => { if (!b.disabled) found.push(list + ':' + b.textContent); });\n"
        "    [all, schedule].forEach((id) => { if (!document.getElementById(id).disabled) found.push(id); });\n"
        "  });\n"
        "  return found;\n"
        "}\n"
        "function sample(at) { samples.push({ at, flag: surfacesEnabled, live: live() }); }\n"
        "async function apiFetch(url) {\n"
        "  requests.push(url);\n"
        "  sample('ask ' + url);\n"
        "  await new Promise((resolve) => setTimeout(resolve, url === '/api/surfaces' ? 30 : 5));\n"
        "  sample('answer ' + url);\n"
        f"  if (url === '/api/surfaces') return {{ surfaces: [], kinds: [], enabled: {json.dumps(enabled)} }};\n"
        f"  if (url.includes('/surfaces?entity_kind=')) return {{ surfaces: [{json.dumps(row)}], adaptation: null }};\n"
        "  return {};\n"
        "}\n"
        + fe.function_body(script, "function ownerScopeIsAll(", "function withOwnerScope(")
        + fe.function_body(script, "function surfaceKindTitle(", "// One panel per material kind")
        + "const SURFACE_ADAPT_POLL_MS = 1000;\n"
        + fe.function_body(script, "function createSurfacePanel(", "const postSurfaces = createSurfacePanel(")
        + f"const postSurfaces = createSurfacePanel('post', {PANEL_IDS});\n"
        + f"const digestSurfaces = createSurfacePanel('digest', {DIGEST_PANEL_IDS});\n"
        + "const surfacePanels = [postSurfaces, digestSurfaces];\n"
        + fe.function_body(script, "async function loadSurfaceAccounts(", "function bindSurfaceControls(")
        # The desk and the digest list open their material's panel without
        # waiting for it, as `renderDraftDetails` and `renderDigestDetails` do.
        + "async function loadPendingDrafts() { await apiFetch('/api/moderation/pending');"
        " void postSurfaces.load('draft-1', 'approved'); }\n"
        + "async function loadDigests() { await apiFetch('/api/moderation/digests');"
        " void digestSurfaces.load('2026-W39', 'approved'); }\n"
        + "".join(f"async function {name}() {{ await apiFetch('/{name}'); }}\n" for name in RELOAD_LOADERS)
        + fe.function_body(script, "async function reloadOwnedViews(", "bootstrap();")
        + "\n(async () => {\n"
        + (
            # «Все владельцы (обзор)» first: its panels read the rows, and
            # the flag is never asked for there.
            "await reloadOwnedViews();\nawait new Promise((resolve) => setTimeout(resolve, 60));\n"
            "ownerScope = 'acc-42';\n"
            if start == "switch" else ""
        )
        + "await reloadOwnedViews();\n"
        "await new Promise((resolve) => setTimeout(resolve, 60));\n"
        "sample('settled');\n"
        "const state = (id) => document.getElementById(id).textContent;\n"
        "console.log(JSON.stringify({ samples, requests, states: [state('SL'), state('DSL')] }));\n"
        "})();\n"
    )


@pytest.mark.parametrize("start", ["bootstrap", "switch"])
def test_after_a_load_or_an_owner_switch_an_off_switch_never_shows_a_live_button(start: str) -> None:
    """Bootstrap and the sign-in run `reloadOwnedViews` once the owner is
    settled, and so does a switch from «Все владельцы (обзор)» to one owner.
    With SURFACES_ENABLED off, no moment of that sequence offers a button
    that sends, and both panels end up saying the switch is off."""

    seen = json.loads(fe.run_node(_reload_order_harness(start, enabled=False)))

    assert [s for s in seen["samples"] if s["live"]] == [], seen["samples"]
    assert seen["states"] == ["surfaces.off", "surfaces.off"]
    assert seen["samples"][-1]["flag"] is False


@pytest.mark.parametrize("start", ["bootstrap", "switch"])
def test_the_buttons_come_on_only_once_the_switch_is_reported_on(start: str) -> None:
    seen = json.loads(fe.run_node(_reload_order_harness(start, enabled=True)))

    assert [s for s in seen["samples"] if s["live"] and s["flag"] is not True] == [], seen["samples"]
    final = seen["samples"][-1]["live"]
    assert "L:surfaces.publish" in final and "DL:surfaces.publish" in final
    assert "PA" in final and "DPA" in final
    assert seen["states"] == ["", ""]


def test_the_channel_list_is_loaded_before_the_material() -> None:
    """The flag rides on the channel list; asked first, the panels that the
    material opens are drawn knowing it."""

    reload = fe.function_body(fe.script(), "async function reloadOwnedViews(", "bootstrap();")
    flag = reload.index("await loadSurfaceAccounts();")
    assert flag < reload.index("await loadPendingDrafts();")
    assert flag < reload.index("await loadDigests();")


def test_the_unknown_switch_line_exists_in_both_languages() -> None:
    assert fe.i18n().count('"surfaces.switchUnknown"') == 2


def test_an_owner_switch_reloads_the_channels_and_hides_the_day_summary() -> None:
    script = fe.script()
    reload = fe.function_body(script, "async function reloadOwnedViews(", "bootstrap();")
    assert "await loadSurfaceAccounts();" in reload
    forms = fe.function_body(script, "function applyOwnerScopeToForms(", "async function loadOwnerAccounts(")
    assert "dailySummary" in forms and "ownerScopeIsAll()" in forms
    opener = fe.function_body(script, "function openSurfaceAccountDialog(", "function collectSurfaceAccountForm(")
    assert "ownerScopeIsAll()" in opener
    rerender = fe.function_body(script, "function rerenderForLanguage(", "function bindCoverFallback(")
    assert "renderSurfaceStorageState();" in rerender
    assert "renderPipelineOverview();" in rerender


def test_the_pick_owner_line_exists_in_both_languages() -> None:
    assert fe.i18n().count('"owner.pickForStatus"') == 2


# --- Digests of one week from two owners (`admin-rights-owner-overview-v1`, OR-6) ---

ADMIN_DIGEST = {
    "week_key": "2026-W39", "digest_id": "2026-W39", "window_start": "2026-09-21",
    "window_end": "2026-09-27", "post_count": 3, "owner": {"account_id": "acc-admin", "login": "chief"},
}
EDITOR_DIGEST = {
    "week_key": "2026-W39", "digest_id": "2026-W39-acc-42xx", "window_start": "2026-09-21",
    "window_end": "2026-09-27", "post_count": 2, "owner": {"account_id": "acc-42xx", "login": "editor.two"},
}


def _digest_list_harness(clicks: str) -> str:
    script = fe.script()
    return (
        "function el(tag) {\n"
        "  return {\n"
        "    tag, children: [], dataset: {}, attrs: {}, listeners: {}, className: '', textContent: '', tabIndex: 0,\n"
        "    appendChild(child) { this.children.push(child); return child; },\n"
        "    append(...nodes) { this.children.push(...nodes); },\n"
        "    replaceChildren(...nodes) { this.children = nodes; },\n"
        "    setAttribute(key, value) { this.attrs[key] = String(value); },\n"
        "    addEventListener(type, handler) { this.listeners[type] = handler; },\n"
        "  };\n"
        "}\n"
        "globalThis.document = { createElement: el };\n"
        "const digestList = el('digestList');\n"
        "const seen = { details: [], events: [] };\n"
        "function t(key) { return key; }\n"
        "function ownerChipText(owner) { return owner ? owner.login : ''; }\n"
        "function renderDigestDetails(digest) { seen.details.push(digest ? digest.digest_id : null); }\n"
        "function loadDigestEvents(id) { seen.events.push(id); }\n"
        "let selectedDigestKey = null;\n"
        "let selectedDigestId = null;\n"
        f"let digestWeeks = {json.dumps([ADMIN_DIGEST, EDITOR_DIGEST])};\n"
        + fe.function_body(script, "function digestEntityKey(", "// --- Surface credentials")
        + fe.function_body(script, "function renderDigestList(", "async function loadDigests(")
        + "renderDigestList();\n"
        + clicks
        + """
const rows = digestList.children.map((row) => ({
  id: row.dataset.digestId, active: row.attrs["aria-selected"],
  chips: row.children.filter((node) => String(node.className).includes("owner-chip")).map((node) => node.textContent),
}));
console.log(JSON.stringify({ ...seen, rows, week: selectedDigestKey, id: selectedDigestId }));
"""
    )


def test_two_owners_digests_of_one_week_are_chosen_one_by_one() -> None:
    """Selection was keyed by the week, so the second owner's row of the same
    week could never be picked: its click selected the first one again."""

    first = json.loads(fe.run_node(_digest_list_harness("")))
    assert [row["chips"] for row in first["rows"]] == [["chief"], ["editor.two"]]
    assert [row["active"] for row in first["rows"]] == ["true", "false"]

    picked = json.loads(fe.run_node(_digest_list_harness("digestList.children[1].listeners.click();\n")))
    assert [row["active"] for row in picked["rows"]] == ["false", "true"]
    assert picked["id"] == "2026-W39-acc-42xx"
    # The week stays what addresses, events and jobs speak.
    assert picked["week"] == "2026-W39"
    # The card and the decision history are the chosen owner's, not the
    # administrator's digest of the same week.
    assert picked["details"][-1] == "2026-W39-acc-42xx"
    assert picked["events"][-1] == "2026-W39-acc-42xx"


def test_the_decision_history_asks_for_the_digests_own_subject() -> None:
    """Events are filed under `digest:<digest_id>`; asking by the week showed the
    administrator's history under a moderator's digest."""

    script = (
        "const seen = [];\n"
        "async function apiFetch(url) { seen.push(url); return { items: [] }; }\n"
        "function t(key) { return key; }\n"
        "function formatDate(value) { return value; }\n"
        "const historyBox = {}; const digestHistoryBox = { textContent: '' };\n"
        + fe.function_body(fe.script(), "async function loadDecisionEvents(", "// The step buttons walk the index")
        + "(async () => { await loadDigestEvents('2026-W39-acc-42xx'); console.log(JSON.stringify(seen)); })();\n"
    )

    assert json.loads(fe.run_node(script)) == ["/api/moderation/digest%3A2026-W39-acc-42xx/events"]


def test_the_digest_editor_knows_one_digest_from_another_of_the_same_week() -> None:
    script = fe.script()
    config = fe.function_body(script, "digestEditor = createCorrectionEditor({", "digestEditor.bind();")
    assert "ownerIdOf: (digest) => (digest ? digestEntityKey(digest) : null)" in config
    assert "getMaterial: () => selectedDigest()" in config
    # The gallery and the saves still address the digest by its week.
    assert "getSelectedId: () => selectedDigestKey" in config
    assert "addressOf: (digest) => (digest ? digest.week_key : null)" in config
    assert "digestEditor.ownerChanged(digestEntityKey(digest))" in script


# --- The overview decides nothing (`admin-rights-owner-overview-v1`, OR-6) ---


def _button_stubs() -> str:
    return (
        "function stub(name) {\n"
        "  return { name, disabled: false, textContent: '', attrs: {},\n"
        "    setAttribute(key, value) { this.attrs[key] = String(value); } };\n"
        "}\n"
        "const nodes = {};\n"
        "globalThis.document = { getElementById: (id) => (nodes[id] = nodes[id] || stub(id)) };\n"
        "function t(key) { return key; }\n"
        "let isAdmin = true;\nlet isModeratorAuthorized = true;\n"
        "const OWNER_SCOPE_ALL = 'all';\n"
        + fe.function_body(fe.script(), "function ownerScopeIsAll(", "function withOwnerScope(")
    )


def _desk_buttons(scope: str) -> dict:
    names = (
        "regenerateTranslationBtn reviewAgainBtn scheduleBtn unscheduleBtn reviewRoundsInput editBodyRu editBodyEn "
        "editTextGuidance editImageGuidance editImagePrompt editRunReview editRegenerateImage scheduleAtInput "
        "editPolicyNotesRu editPolicyNotesEn editPolicyNotesRuReset editPolicyNotesEnReset "
        "generateDraftBtn"
    ).split()
    script = (
        _button_stubs()
        + f"let ownerScope = {json.dumps(scope)};\n"
        + "".join(f"const {name} = document.getElementById({json.dumps(name)});\n" for name in names)
        + "let actionInFlight = false, generationInFlight = false;\n"
        "function syncEditSaveState() {}\nfunction renderSchedule() {}\n"
        + fe.function_body(fe.script(), "function updateActionButtons(", "// `scheduled_publish_at` is naive UTC")
        + """
updateActionButtons({ allowed_actions: ["approve", "publish", "reject", "edit", "review", "schedule", "hide"] });
console.log(JSON.stringify(Object.values(nodes).filter((node) => !node.disabled).map((node) => node.name).sort()));
"""
    )
    return json.loads(fe.run_node(script))


def test_the_desk_decides_nothing_under_the_overview() -> None:
    """«Опубликовать» under «all» still reaches the owner's site and channels on
    the server (a backlog item); the overview is read-only in the console."""

    assert _desk_buttons("all") == []
    enabled = _desk_buttons("acc-42")
    for name in ("approveBtn", "publishBtn", "rejectBtn", "editBodyRu", "scheduleAtInput", "generateDraftBtn"):
        assert name in enabled, name


def test_the_digest_decides_nothing_under_the_overview() -> None:
    names = (
        "digestApproveBtn digestPublishBtn digestRejectBtn digestUnpublishBtn digestHideBtn digestRestoreBtn "
        "digestReopenBtn digestRegenerateBtn digestRegenerateImageBtn digestRegenerateTranslationBtn "
        "digestReviewAgainBtn"
    ).split()

    def run(scope: str) -> dict:
        script = (
            _button_stubs()
            + f"let ownerScope = {json.dumps(scope)};\n"
            + "".join(f"const {name} = document.getElementById({json.dumps(name)});\n" for name in names)
            + "let digestActionInFlight = false;\n"
            "const form = [];\n"
            "const digestEditor = { disableForm: (value) => form.push(value), syncSaveState() {} };\n"
            + fe.function_body(fe.script(), "function updateDigestButtons(", "function setDigestBusy(")
            + """
updateDigestButtons({ allowed_actions: ["approve", "publish", "reject", "edit", "regenerate"] });
console.log(JSON.stringify({ enabled: Object.values(nodes).filter((node) => !node.disabled).map((node) => node.name),
  form }));
"""
        )
        return json.loads(fe.run_node(script))

    overview = run("all")
    assert overview == {"enabled": [], "form": [True]}
    single = run("acc-42")
    assert "digestApproveBtn" in single["enabled"]
    assert single["form"] == [False]


def test_the_correction_form_and_the_cover_choice_are_closed_under_the_overview() -> None:
    script = fe.script()
    factory = fe.function_body(script, "function createCorrectionEditor(", "async function submitModeration(")
    save = factory[factory.index("function syncEditSaveState(") : factory.index("function renderDraftEditor(")]
    assert "!ownerScopeIsAll()" in save
    gallery = factory[factory.index("function renderCoverHistory(") : factory.index("function previewCover(")]
    assert "!ownerScopeIsAll()" in gallery
    # The post's gallery is read under «all» (its route answers); the digest's
    # answers 422 owner_required, so it is not asked.
    load = factory[factory.index("async function loadCoverHistory(") : factory.index("function bodyFieldForSave(")]
    assert "config.historyNeedsOneOwner && ownerScopeIsAll()" in load
    digest = fe.function_body(script, "digestEditor = createCorrectionEditor({", "digestEditor.bind();")
    assert "historyNeedsOneOwner: true" in digest
    draft = fe.function_body(script, "draftEditor = createCorrectionEditor({", "draftEditor.bind();")
    assert "historyNeedsOneOwner" not in draft


def test_the_channel_buttons_and_the_decisions_refuse_under_the_overview() -> None:
    script = fe.script()
    panel = fe.function_body(script, "function createSurfacePanel(", "const postSurfaces = createSurfacePanel(")
    busy = panel[panel.index("function setBusy(") : panel.index("function materialPublishable(")]
    assert "ownerScopeIsAll()" in busy
    run = panel[panel.index("async function run(") : panel.index("async function publishAll(")]
    assert "ownerScopeIsAll()" in run
    publish_all = panel[panel.index("async function publishAll(") : panel.index("const publishAllBtn")]
    assert "ownerScopeIsAll()" in publish_all
    refusal = fe.function_body(script, "function refusedByOverview(", "async function submitModeration(")
    assert "ownerScopeIsAll()" in refusal
    for start, end in (
        ("async function submitModeration(", "async function generateDraftNow("),
        ("async function submitPublishNow(", "async function submitSchedule("),
        ("async function submitSchedule(", "async function submitUnschedule("),
        ("async function submitUnschedule(", "\n    }"),
        ("async function submitDigestAction(", "// --- Spend"),
    ):
        assert "if (refusedByOverview()) return;" in fe.function_body(script, start, end), start


def test_the_overview_notes_stand_where_no_status_line_does() -> None:
    markup = fe.index()

    note = 'class="provider-hint owner-scope-note hidden"'
    assert markup.count(note) == 3
    for start, end in (
        ('data-i18n-aria="desk.groupDecision"', 'id="deskEditPanel"'),
        ('<div class="queue-actions">', '<div class="queue-datebar">'),
        ('data-i18n-aria="digest.groupDecision"', 'id="digestEditPanel"'),
    ):
        region = markup[markup.index(start) : markup.index(end)]
        assert region.count(note) == 1, start


# --- The chosen moderator survives a reload and a sign-in (`admin-rights-owner-overview-v1`) ---


def _remembered_harness(*, loaded: bool, owners: list[dict]) -> str:
    return (
        "let isAdmin = true;\nlet isModeratorAuthorized = true;\n"
        "const storage = { ownerScope: 'acc-42' };\n"
        "globalThis.localStorage = {\n"
        "  getItem: (key) => (key in storage ? storage[key] : null),\n"
        "  setItem: (key, value) => { storage[key] = value; },\n"
        "};\n"
        "function t(key) { return key; }\n"
        "const ownerSelect = {\n"
        "  options: [], value: '',\n"
        "  replaceChildren() { this.options = []; },\n"
        "  appendChild(node) { this.options.push([node.value, node.textContent]); return node; },\n"
        "};\n"
        "globalThis.document = { createElement: () => ({ value: '', textContent: '' }) };\n"
        + fe.function_body(fe.script(), "const OWNER_SCOPE_KEY", "function applyOwnerScopeToForms(")
        + f"\nownerAccountsLoaded = {'true' if loaded else 'false'};\n"
        + f"ownerAccounts = {json.dumps(owners)};\n"
        + """
ownerScope = readStoredOwnerScope();
renderOwnerSelect();
console.log(JSON.stringify({ scope: ownerScope, stored: storage.ownerScope, value: ownerSelect.value,
  options: ownerSelect.options }));
"""
    )


def test_a_remembered_moderator_waits_for_the_list() -> None:
    """The first render comes from the session check, before the list of
    moderators has loaded; the remembered choice used to be wiped right there."""

    seen = json.loads(fe.run_node(_remembered_harness(loaded=False, owners=[])))

    assert seen["scope"] == "acc-42"
    assert seen["stored"] == "acc-42"
    assert seen["value"] == "acc-42"
    # A placeholder stands for it until the list arrives.
    assert ["acc-42", "common.loading"] in seen["options"]


def test_the_loaded_list_decides() -> None:
    kept = json.loads(fe.run_node(_remembered_harness(loaded=True, owners=[EDITOR])))
    assert kept["scope"] == "acc-42"
    assert ["acc-42", "editor.two"] in kept["options"]

    gone = json.loads(fe.run_node(_remembered_harness(loaded=True, owners=[])))
    assert gone["scope"] == "own"
    assert gone["stored"] == "own"


def _owner_list_harness(body: str) -> str:
    return (
        "let isAdmin = true;\nlet isModeratorAuthorized = true;\n"
        "const storage = { ownerScope: 'acc-42' };\n"
        "globalThis.localStorage = {\n"
        "  getItem: (key) => (key in storage ? storage[key] : null),\n"
        "  setItem: (key, value) => { storage[key] = value; },\n"
        "};\n"
        "function t(key) { return key; }\n"
        "const ownerSelect = {\n"
        "  options: [], value: '',\n"
        "  replaceChildren() { this.options = []; },\n"
        "  appendChild(node) { this.options.push([node.value, node.textContent]); return node; },\n"
        "};\n"
        "globalThis.document = { createElement: () => ({ value: '', textContent: '' }) };\n"
        "let failing = true;\n"
        "async function apiFetch() { if (failing) throw new Error('502'); return { items: [EDITOR] }; }\n"
        f"const EDITOR = {json.dumps(EDITOR)};\n"
        + fe.function_body(fe.script(), "const OWNER_SCOPE_KEY", "if (ownerSelect) {")
        + "\n(async () => {\n"
        + body
        + "\n})();\n"
    )


def test_a_remembered_moderator_is_named_once_the_list_has_failed() -> None:
    """A failed owner list left the remembered moderator labelled «Загрузка…»
    for the rest of the session, while the views loaded that desk."""

    seen = json.loads(fe.run_node(_owner_list_harness("""
ownerScope = readStoredOwnerScope();
renderOwnerSelect();
const before = ownerSelect.options;
await loadOwnerAccounts();
renderOwnerSelect();
console.log(JSON.stringify({ before, after: ownerSelect.options, scope: ownerScope, stored: storage.ownerScope }));
""")))

    assert ["acc-42", "common.loading"] in seen["before"]
    assert ["acc-42", "owner.remembered"] in seen["after"]
    assert seen["scope"] == "acc-42" and seen["stored"] == "acc-42"


def test_the_owner_list_is_asked_again_with_the_next_reload() -> None:
    script = fe.script()
    loaders = (
        "loadDeskDates loadPendingDrafts loadDigests loadProviderSettings loadGenerationProfile loadTopicPlan "
        "loadPublishTime loadLanguageQuota loadSourceFeeds loadBodyLength loadPipeline loadSurfaceAccounts loadUsage loadBudget loadDiscovery"
    ).split()
    seen = json.loads(fe.run_node(
        "let isAdmin = true;\nlet ownerAccountsLoaded = false;\n"
        "const seen = { owners: 0, rendered: 0, forms: 0, views: [] };\n"
        "let failing = true;\n"
        "async function loadOwnerAccounts() { seen.owners += 1; if (!failing) ownerAccountsLoaded = true; }\n"
        "function renderOwnerSelect() { seen.rendered += 1; }\n"
        "function applyOwnerScopeToForms() { seen.forms += 1; }\n"
        # The channel showcase dialog closes on an owner switch (channel-showcase-v1),
        # and so do the window of a brief and the review of one (step DS-1.8) and
        # the window of a topic's catalogue (step DS-2.10).
        "function closeChannelShowcaseDialog() {}\n"
        "function closeBriefDialog() {}\nfunction closeBriefReview() {}\nfunction closeCatalogDialog() {}\n"
        + "".join(f"async function {name}() {{ seen.views.push('{name}'); }}\n" for name in loaders)
        + fe.function_body(script, "async function reloadOwnedViews(", "bootstrap();")
        + """
(async () => {
  await reloadOwnedViews();
  const failed = { ...seen, views: seen.views.length };
  failing = false;
  await reloadOwnedViews();
  const recovered = { ...seen, views: seen.views.length };
  await reloadOwnedViews();
  console.log(JSON.stringify({ failed, recovered, settled: { ...seen, views: seen.views.length } }));
})();
"""
    ))

    # Asked again on every reload while it is missing, and the views still load.
    assert seen["failed"]["owners"] == 1 and seen["failed"]["views"] == len(loaders)
    assert seen["recovered"]["owners"] == 2 and seen["recovered"]["rendered"] == 1
    assert seen["recovered"]["forms"] == 1
    # Once it is in, a reload does not ask for it.
    assert seen["settled"]["owners"] == 2


def test_the_sign_in_loads_the_owner_list_before_the_views() -> None:
    script = fe.script()
    handler = script[script.index('authForm.addEventListener("submit"') :]
    handler = handler[: handler.index("accessRequestBtn.addEventListener(")]
    check = handler.index("await checkAuth();")
    owners = handler.index("await loadOwnerAccounts();")
    scope = handler.index("await applyOwnerScope({ reload: false });")
    first_view = handler.index("await reloadOwnedViews();")
    assert check < owners < scope < first_view


def test_the_sign_in_reloads_the_channels_of_the_owner_it_settles_on() -> None:
    """The session check inside the sign-in used to fire the channel list for
    the remembered moderator before the owner list was in. A moderator who
    had since left the list fell back to «Моя редакция» -- and their
    channels stayed on screen, since nothing reloaded them. The sign-in now
    reloads every owned view, the channels among them, once the owner is
    settled; the session check loads none."""

    script = fe.script()
    handler = script[script.index('authForm.addEventListener("submit"') :]
    handler = handler[: handler.index("accessRequestBtn.addEventListener(")]
    assert "await reloadOwnedViews();" in handler
    assert "await loadSecurity();" in handler
    reload = fe.function_body(script, "async function reloadOwnedViews(", "bootstrap();")
    assert "await loadSurfaceAccounts();" in reload and "await loadBudget();" in reload
    refresh = fe.function_body(script, "function refreshAuthUi(", "// --- owner scope ---")
    assert "loadSurfaceAccounts" not in refresh


# --- Signing out ends the administrator's mode (`admin-rights-owner-overview-v1`) ---


def test_signing_out_resets_every_account_flag() -> None:
    """Only `isModeratorAuthorized` used to be reset. `hasAccount` stayed true, so
    the first loader of «Доступ» met a 401 and opened «сессия истекла» right
    after a deliberate sign-out; `isAdmin` stayed true, so the selector and the
    «all» scope outlived the session."""

    loaders = (
        "loadDeskDates loadPendingDrafts loadDigests loadProviderSettings loadGenerationProfile loadTopicPlan "
        "loadPublishTime loadLanguageQuota loadBodyLength loadPipeline loadUsage loadDiscovery"
    ).split()
    script = (
        "let hasAccount = true, isModeratorAuthorized = true, isAdmin = true;\n"
        "let deskDateIndex = [1], deskSelectedDate = 'x', deskToday = 'x', deskDayError = 'x';\n"
        "const seen = { ui: [], toasts: [], owners: 0 };\n"
        "async function apiFetch() { return {}; }\n"
        "function t(key) { return key; }\n"
        "function showToast(message) { seen.toasts.push(message); }\n"
        "function refreshAuthUi() { seen.ui.push({ hasAccount, isModeratorAuthorized, isAdmin }); }\n"
        "function activateTab() {}\n"
        "globalThis.document = { querySelector: () => null };\n"
        "async function loadOwnerAccounts() { seen.owners += 1; }\n"
        # The first loader of «Доступ» with a live `hasAccount` is where the
        # service's 401 used to open the expired-session dialog.
        "async function loadSecurity() { if (hasAccount) seen.toasts.push('auth.sessionExpired'); }\n"
        + "".join(f"async function {name}() {{}}\n" for name in loaders)
        + fe.function_body(fe.script(), "async function signOut(", 'signOutBtn.addEventListener("click", signOut);')
        + """
(async () => {
  await signOut();
  console.log(JSON.stringify({ ...seen, flags: { hasAccount, isModeratorAuthorized, isAdmin } }));
})();
"""
    )

    seen = json.loads(fe.run_node(script))

    assert seen["flags"] == {"hasAccount": False, "isModeratorAuthorized": False, "isAdmin": False}
    # The console is redrawn as nobody's, once, before the loaders run.
    assert seen["ui"] == [{"hasAccount": False, "isModeratorAuthorized": False, "isAdmin": False}]
    assert seen["owners"] == 1
    assert seen["toasts"] == ["auth.signedOut"]
