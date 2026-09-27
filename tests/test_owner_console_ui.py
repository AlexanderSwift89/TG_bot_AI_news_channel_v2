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

from tests import _frontend as fe


def _owner_scope_slice() -> str:
    return fe.function_body(fe.script(), "const OWNER_SCOPE_KEY", "function renderOwnerSelect(")


def _harness(*, is_admin: bool, scope: str) -> str:
    """The owner-scope functions with the console's globals stubbed around them."""

    return (
        f"let isAdmin = {'true' if is_admin else 'false'};\n"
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
        'id="deskProvidersPanel" data-owner-single',
        'id="generateDraftBtn" type="button" data-owner-single',
        'id="saveTopicsBtn" type="button" data-owner-single',
    ):
        assert anchor in markup, anchor
    assert markup.count('class="provider-hint owner-scope-note hidden"') == 3


def test_the_dictionary_carries_the_owner_keys_in_both_languages() -> None:
    dictionary = fe.i18n()

    for key in ("owner.own", "owner.all", "owner.singleOnly", "owner.selectAria", "owner.viewing"):
        assert dictionary.count(f'"{key}"') == 2, key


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


def test_the_budget_keys_exist_in_both_languages() -> None:
    dictionary = fe.i18n()

    for key in (
        "usage.budget.title", "usage.budget.figures", "usage.budget.noLimit",
        "usage.budget.exhausted", "usage.budget.unconverted", "usage.budget.unpriced",
        "usage.budget.fx", "usage.budget.saved", "usage.budget.pickOwner",
    ):
        assert dictionary.count(f'"{key}"') == 2, key


def test_money_is_shown_to_the_kopeck_and_nothing_is_invented() -> None:
    """The service sends exact fixed-point strings; a card reads to two decimals,
    and an absent figure stays absent instead of becoming zero."""

    script = fe.function_body(fe.script(), "function formatMoney(", "async function loadBudget(") + """
console.log(JSON.stringify({
  exact: formatMoney("300.500000"),
  zero: formatMoney("0.000000"),
  missing: formatMoney(null),
  empty: formatMoney(""),
  nonsense: formatMoney("n/a"),
}));
"""

    seen = json.loads(fe.run_node(script))

    assert seen == {"exact": "300.50", "zero": "0.00", "missing": "—", "empty": "—", "nonsense": "n/a"}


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
