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
