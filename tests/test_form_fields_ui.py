"""The console's shared field helpers (`form-input-contracts-v1`, FORMS 5).

Every form of the console used to parse its own numbers and show its own
refusals: `parseInt` quietly turned "2.5" into 2, a limit was sent as typed and
refused by the service in English, and a pydantic refusal arrived as
"[object Object]" in a toast. The helpers below are one reading of a typed
number and one way of saying "this field was refused" under the field; the
forms that use them (the monthly limit, the invite, the topics, the password
fields) land in their own steps.

These run the real helpers from `app.js` under node against a small fake DOM,
so a rename in the source fails here instead of passing a test of a copy.
"""

from __future__ import annotations

import json
import re

import pytest

from tests import _frontend as fe

SECTION_START = "// --- form fields: limits, parsing, errors ---"


def _section() -> str:
    return fe.function_body(fe.script(), SECTION_START, "function formatDate(")


# A document small enough to read: elements with attributes, a class list,
# `closest` over class and tag selectors, `after`, `appendChild`, and the one
# `querySelectorAll` the helpers ask for.
FAKE_DOM = r"""
class FakeClassList {
  constructor() { this.set = new Set(); }
  add(...names) { names.forEach((name) => this.set.add(name)); }
  remove(...names) { names.forEach((name) => this.set.delete(name)); }
  contains(name) { return this.set.has(name); }
  toggle(name, force) {
    const on = force === undefined ? !this.set.has(name) : Boolean(force);
    if (on) this.set.add(name); else this.set.delete(name);
    return on;
  }
}
class FakeElement {
  constructor(tagName, attributes = {}) {
    this.tagName = tagName.toUpperCase();
    this.attributes = new Map();
    this.children = [];
    this.parentNode = null;
    this.classList = new FakeClassList();
    this.textContent = "";
    this.focused = 0;
    Object.entries(attributes).forEach(([name, value]) => this.setAttribute(name, value));
  }
  get id() { return this.getAttribute("id") || ""; }
  set id(value) { this.setAttribute("id", value); }
  get className() { return [...this.classList.set].join(" "); }
  set className(value) { this.classList.set = new Set(String(value).split(/\s+/).filter(Boolean)); }
  getAttribute(name) { return this.attributes.has(name) ? this.attributes.get(name) : null; }
  setAttribute(name, value) {
    if (name === "class") { this.className = value; return; }
    this.attributes.set(name, String(value));
  }
  removeAttribute(name) { this.attributes.delete(name); }
  hasAttribute(name) { return this.attributes.has(name); }
  appendChild(child) { child.parentNode = this; this.children.push(child); return child; }
  after(node) {
    const siblings = this.parentNode.children;
    node.parentNode = this.parentNode;
    siblings.splice(siblings.indexOf(this) + 1, 0, node);
  }
  matches(selector) {
    return selector.split(",").map((part) => part.trim()).some((part) => (
      part.startsWith(".") ? this.classList.contains(part.slice(1)) : this.tagName === part.toUpperCase()
    ));
  }
  closest(selector) {
    for (let node = this; node; node = node.parentNode) {
      if (node.matches && node.matches(selector)) return node;
    }
    return null;
  }
  focus() { this.focused += 1; }
  querySelectorAll(selector) {
    if (selector !== '[aria-invalid="true"]') throw new Error("unexpected selector " + selector);
    const found = [];
    const walk = (node) => node.children.forEach((child) => {
      if (child.getAttribute("aria-invalid") === "true") found.push(child);
      walk(child);
    });
    walk(this);
    return found;
  }
}
const body = new FakeElement("body");
function findById(node, id) {
  for (const child of node.children) {
    if (child.id === id) return child;
    const deeper = findById(child, id);
    if (deeper) return deeper;
  }
  return null;
}
const document = {
  body,
  createElement: (tagName) => new FakeElement(tagName),
  getElementById: (id) => findById(body, id),
};
function el(tagName, attributes, ...children) {
  const node = new FakeElement(tagName, attributes);
  children.forEach((child) => node.appendChild(child));
  return node;
}
"""


def _run(body: str, *, i18n: str = "") -> object:
    script = (
        "function t(key, params) { return params ? `${key}:${JSON.stringify(params)}` : key; }\n"
        "function dateLocale() { return 'ru-RU'; }\n"
        + i18n
        + FAKE_DOM
        + _section()
        + "\n"
        + body
    )
    return json.loads(fe.run_node(script))


# --- parseDecimalField --------------------------------------------------------

MONEY = "{fraction: 2, min: 0, max: 10000000}"


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("1 500,50", "1500.50"),
        ("1 500,50", "1500.50"),
        ("1 500,50", "1500.50"),
        ("1 500,50", "1500.50"),
        (" 1 500,50 ₽", "1500.50"),
        ("1500.50", "1500.50"),
        ("1500,5", "1500.5"),
        ("0", "0"),
        ("000", "0"),
        ("0,5", "0.5"),
        ("00012,30", "12.30"),
        ("10000000", "10000000"),
        # The budget answers with six decimals; zeros at the end of a
        # fraction are not precision, as on the server (app/budget.py).
        ("1500,000000", "1500"),
        ("1500.500000", "1500.5"),
    ],
)
def test_a_typed_sum_is_read_like_the_service_reads_it(raw: str, value: str) -> None:
    result = _run(f"console.log(JSON.stringify(parseDecimalField({json.dumps(raw)}, {MONEY})));")
    assert result == {"ok": True, "value": value}


@pytest.mark.parametrize(
    ("raw", "error"),
    [
        ("", "empty"),
        ("   ", "empty"),
        ("300.505", "decimals"),
        ("300,505000", "decimals"),
        ("300.5050001", "decimals"),
        ("1e5", "number"),
        ("NaN", "number"),
        ("Infinity", "number"),
        ("１２３", "number"),
        ("1_000", "number"),
        ("+5", "number"),
        (".5", "number"),
        ("5.", "number"),
        ("1,2,3", "number"),
        ("1,500.50", "number"),
        ("10000000.01", "range"),
        ("9" * 32, "range"),
        ("-5", "range"),
        ("-0", "range"),
    ],
)
def test_a_typed_sum_is_refused_with_a_reason_not_rounded(raw: str, error: str) -> None:
    result = _run(f"console.log(JSON.stringify(parseDecimalField({json.dumps(raw)}, {MONEY})));")
    assert result == {"ok": False, "error": error}


def test_a_price_keeps_six_decimals_and_a_currency_sign() -> None:
    result = _run(
        "console.log(JSON.stringify(["
        "parseDecimalField('$0.28', {fraction: 6, min: 0, max: 1000000}),"
        "parseDecimalField('0,000001', {fraction: 6, min: 0, max: 1000000}),"
        "parseDecimalField('0.0000001', {fraction: 6, min: 0, max: 1000000}),"
        "parseDecimalField('92,5', {fraction: 4, min: 1, max: 1000}),"
        "parseDecimalField('0,99', {fraction: 4, min: 1, max: 1000}),"
        "]));"
    )
    assert result == [
        {"ok": True, "value": "0.28"},
        {"ok": True, "value": "0.000001"},
        {"ok": False, "error": "decimals"},
        {"ok": True, "value": "92.5"},
        {"ok": False, "error": "range"},
    ]


# --- parseIntegerField --------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("3", {"ok": True, "value": 3}),
        ("05", {"ok": True, "value": 5}),
        (" 4 ", {"ok": True, "value": 4}),
        ("2.5", {"ok": False, "error": "integer"}),
        ("2,5", {"ok": False, "error": "integer"}),
        ("1e1", {"ok": False, "error": "integer"}),
        ("-1", {"ok": False, "error": "integer"}),
        ("", {"ok": False, "error": "empty"}),
        ("6", {"ok": False, "error": "range"}),
        ("0", {"ok": False, "error": "range"}),
    ],
)
def test_a_whole_number_is_not_truncated(raw: str, expected: dict) -> None:
    result = _run(f"console.log(JSON.stringify(parseIntegerField({json.dumps(raw)}, {{min: 1, max: 5}})));")
    assert result == expected


# --- moneyInputValue ----------------------------------------------------------


def test_money_goes_back_into_a_field_to_the_kopeck_by_string_arithmetic() -> None:
    result = _run(
        "console.log(JSON.stringify(["
        "moneyInputValue('300.505000', 'ru-RU'),"
        "moneyInputValue('300.504999', 'ru-RU'),"
        "moneyInputValue('300.500000', 'en-GB'),"
        "moneyInputValue('1500.000000', 'ru-RU'),"
        "moneyInputValue('0.995000', 'ru-RU'),"
        "moneyInputValue('9999999.995000', 'ru-RU'),"
        "moneyInputValue('12', 'ru-RU'),"
        # Beyond a double's precision: a Number would have lost the kopecks.
        "moneyInputValue('90071992547409.915', 'en-GB'),"
        "moneyInputValue(null, 'ru-RU'),"
        "moneyInputValue('', 'ru-RU'),"
        "moneyInputValue('n/a', 'ru-RU'),"
        "]));"
    )
    assert result == [
        "300,51", "300,50", "300.50", "1500,00", "1,00", "10000000,00", "12,00",
        "90071992547409.92", "", "", "",
    ]


def test_what_the_field_is_refilled_with_saves_back() -> None:
    """The budget answers `"1500.500000"`; the field shows `1500,50`, and
    that text parses to what the service accepts."""

    result = _run(
        "const shown = moneyInputValue('1500.500000', 'ru-RU');\n"
        f"console.log(JSON.stringify([shown, parseDecimalField(shown, {MONEY})]));"
    )
    assert result == ["1500,50", {"ok": True, "value": "1500.50"}]


# --- the login rule -----------------------------------------------------------


def test_the_login_is_checked_as_the_service_normalises_it() -> None:
    """`normalize_login` strips and lowercases before matching, so
    `Editor.One` is a login the service accepts and the console must too."""

    result = _run(
        "console.log(JSON.stringify(['Editor.One', ' ivan ', 'ab', 'ivan petrov', 'иван', 'a'.repeat(65), 'a'.repeat(64)]"
        ".map(isConsoleLogin)));"
    )
    assert result == [True, True, False, False, False, False, True]


def test_the_login_pattern_is_the_services() -> None:
    from app.auth_accounts import LOGIN_PATTERN

    source = re.search(r"const CONSOLE_LOGIN_PATTERN = /(.+?)/;", fe.app_js()).group(1)
    assert source == LOGIN_PATTERN.pattern


# The two forms that send a new login: the invite and the credentials change.
# `ab` used to reach the service and come back as a 422 the reader could not
# place; now it is refused under the field and nothing is sent.
LOGIN_FORMS = r"""
function control(id, value = "") {
  return { id, value, disabled: false, focus() {} };
}
const adminInviteLogin = control("adminInviteLogin");
const adminInviteEmail = control("adminInviteEmail", "editor@example.test");
const adminInviteRole = control("adminInviteRole", "moderator");
const adminInviteBtn = control("adminInviteBtn");
const adminInviteHint = control("adminInviteHint");
const securityCurrentPassword = control("securityCurrentPassword", "old password here");
const securityNewLogin = control("securityNewLogin");
const securityNewPassword = control("securityNewPassword");
const securityNewPasswordRepeat = control("securityNewPasswordRepeat");
const securityCredentialsSendBtn = control("securityCredentialsSendBtn");
const securityCredentialsHint = control("securityCredentialsHint");
const securityCredentialsCodeInput = control("securityCredentialsCodeInput");
const seen = { requests: [], errors: [] };
let credentialsChallenge = null;
function setFieldError(input, message) { seen.errors.push([input.id, message]); }
function clearFieldError() {}
function showToast() {}
function renderSecurityCredentials() {}
async function loadAdminAccounts() {}
async function apiFetch(url, options) {
  seen.requests.push([url, JSON.parse(options.body)]);
  return { destination_masked: "e***@example.test", challenge_id: "c1" };
}
"""


def _login_forms(body: str) -> dict:
    """The two handlers with the parsing half of the helpers (the field refusal
    itself is stubbed, so the test sees which field was refused and why)."""

    script = fe.script()
    return json.loads(fe.run_node(
        "function t(key, params) { return params ? `${key}:${JSON.stringify(params)}` : key; }\n"
        + fe.function_body(script, SECTION_START, "// The refusal of one field, under that field")
        + LOGIN_FORMS
        + fe.function_body(script, "async function sendCredentialsCode(", "async function confirmCredentialsCode(")
        + fe.function_body(script, "async function inviteAccount(", "async function startYandexHandshake(")
        + "\n(async () => {\n"
        + body
        + "\nconsole.log(JSON.stringify(seen));\n})();\n"
    ))


def test_an_invite_with_a_login_the_service_refuses_is_not_sent() -> None:
    seen = _login_forms(
        "adminInviteLogin.value = 'ab'; await inviteAccount();\n"
        "adminInviteLogin.value = 'ivan petrov'; await inviteAccount();\n"
        "adminInviteLogin.value = 'Editor.One'; await inviteAccount();\n"
    )

    assert seen["errors"] == [["adminInviteLogin", "form.error.login"], ["adminInviteLogin", "form.error.login"]]
    # The service lowercases a login before it checks it; the console sends
    # what was typed and lets the service store it.
    assert [url for url, _ in seen["requests"]] == ["/api/admin/accounts"]
    assert seen["requests"][0][1]["login"] == "Editor.One"


def test_a_new_login_the_service_refuses_is_not_sent() -> None:
    seen = _login_forms(
        "securityNewLogin.value = 'ivan petrov'; await sendCredentialsCode();\n"
        "securityNewLogin.value = 'ivan.petrov'; await sendCredentialsCode();\n"
    )

    assert seen["errors"] == [["securityNewLogin", "form.error.login"]]
    assert [url for url, _ in seen["requests"]] == ["/api/security/credentials/start"]
    assert seen["requests"][0][1]["new_login"] == "ivan.petrov"


def test_editing_a_refused_login_clears_its_error() -> None:
    script = fe.app_js()
    for element in ("adminInviteLogin", "securityNewLogin"):
        assert f'{element}.addEventListener("input", () => clearFieldError({element}));' in script, element


# --- setFieldError / clearFieldError ------------------------------------------


def test_a_refused_field_says_why_under_itself_and_keeps_its_hint() -> None:
    result = _run(
        """
const input = el("input", { id: "budgetInput", "aria-describedby": "budgetHint" });
const hint = el("p", { id: "budgetHint" });
const field = el("div", { class: "publish-time-field" }, el("label", {}), input, hint);
body.appendChild(field);

const node = setFieldError(input, "Not more than 2 decimals");
const set = {
  invalid: input.getAttribute("aria-invalid"),
  describedBy: input.getAttribute("aria-describedby"),
  nodeId: node.id,
  text: node.textContent,
  classes: node.className,
  tag: node.tagName,
  inWrapper: node.parentNode === field,
  last: field.children[field.children.length - 1] === node,
  focused: input.focused,
};
setFieldError(input, "Still wrong");
const again = {
  describedBy: input.getAttribute("aria-describedby"),
  nodes: field.children.filter((child) => child.id === "budgetInputError").length,
  text: node.textContent,
};
clearFieldError(input);
const cleared = {
  invalid: input.hasAttribute("aria-invalid"),
  describedBy: input.getAttribute("aria-describedby"),
  hidden: node.classList.contains("hidden"),
};
console.log(JSON.stringify({ set, again, cleared }));
"""
    )
    assert result["set"] == {
        "invalid": "true",
        "describedBy": "budgetHint budgetInputError",
        "nodeId": "budgetInputError",
        "text": "Not more than 2 decimals",
        "classes": "md-field__support field-error",
        "tag": "P",
        "inWrapper": True,
        "last": True,
        # A refusal that arrives after an await is read out when the field
        # takes the focus: `aria-describedby` alone is only read on focus.
        "focused": 1,
    }
    assert result["again"] == {
        "describedBy": "budgetHint budgetInputError",
        "nodes": 1,
        "text": "Still wrong",
    }
    assert result["cleared"] == {"invalid": False, "describedBy": "budgetHint", "hidden": True}


def test_the_error_never_goes_inside_a_label_and_an_idless_field_gets_an_id() -> None:
    result = _run(
        """
const input = el("input", {});
const label = el("label", { class: "publish-time-unit" }, el("span", {}), input);
const row = el("div", { class: "usage-budget__admin" }, label, el("button", {}));
body.appendChild(row);

const node = setFieldError(input, "Refused", { focus: false });
const second = el("input", {});
body.appendChild(el("div", { class: "auth-field" }, second));
setFieldError(second, "Refused too", { focus: false });
clearFieldError(input);
console.log(JSON.stringify({
  inputId: input.id,
  secondId: second.id,
  nodeId: node.id,
  afterLabel: row.children[1] === node,
  insideLabel: label.children.includes(node),
  describedBy: input.getAttribute("aria-describedby"),
  focused: input.focused,
}));
"""
    )
    assert result["inputId"].startswith("field-")
    assert result["secondId"].startswith("field-") and result["secondId"] != result["inputId"]
    assert result["nodeId"] == result["inputId"] + "Error"
    assert result["afterLabel"] is True and result["insideLabel"] is False
    # The only token was the error's own, so the attribute goes with it.
    assert result["describedBy"] is None
    assert result["focused"] == 0


def _refusable_field_ids() -> set[str]:
    """Every field of `index.html` the console can refuse with a line under it."""

    source = fe.script()
    by_name = dict(re.findall(r'const (\w+) = document\.getElementById\("([\w-]+)"\)', source))
    ids: set[str] = set()
    dynamic: set[str] = set()
    for target in re.findall(r"\b(?:setFieldError|refuseBudgetField)\(\s*([^,()]+(?:\([^()]*\))?)\s*,", source):
        target = target.strip()
        by_id = re.fullmatch(r'document\.getElementById\("([\w-]+)"\)', target)
        if by_id:
            ids.add(by_id.group(1))
        elif target in by_name:
            ids.add(by_name[target])
        else:
            dynamic.add(target)
    # The targets chosen at run time: the helpers' own parameter, the first
    # empty field of the sign-in dialog and the field a refused password
    # names. A new one fails here until it is resolved like these.
    assert dynamic == {"input", "missing", "refusedField"}, dynamic
    missing = re.search(r"const missing = \[([^\]]+)\]", source).group(1)
    ids.update(by_name[name.strip()] for name in missing.split(","))
    refusal = fe.function_body(source, "function passwordRefusalField(", "function setLoginCodeStep(")
    ids.update(by_name[name] for name in re.findall(r"return (\w+);", refusal) if name != "null")
    return ids


def test_no_refusable_field_sits_inside_a_label_wrapper() -> None:
    """A refusal after a `<label>` wrapper is the next grid item of the row.

    The price of «Тарифы» sat in `<label class="usage-chart-field">`, a cell
    of `.usage-rate-fields`: at 681-1100 px its refusal took the next cell
    beside the field and pushed «Действует с» to the column after it. Inside
    the label the line would join the field's name, so a refusable field gets
    a `<div>` container with `<label for>` and the line goes inside that.
    """

    markup = fe.index()
    ids = _refusable_field_ids()
    assert {"usageRatePrice", "usageBudgetLimitInput", "usageBudgetFxInput", "loginInput"} <= ids
    for field_id in sorted(ids):
        position = markup.index(f'id="{field_id}"')
        before = markup[:position]
        opened = max(before.rfind("<label "), before.rfind("<label>"))
        assert opened <= before.rfind("</label>"), f"#{field_id} is inside a <label> wrapper"


def test_the_price_refusal_stays_in_the_price_cell() -> None:
    result = _run(
        """
const label = el("label", { for: "usageRatePrice" });
const input = el("input", { id: "usageRatePrice" });
const cell = el("div", { class: "usage-chart-field" }, label, input);
const next = el("div", { class: "usage-chart-field" }, el("input", { id: "usageRateFrom" }));
const grid = el("div", { class: "usage-rate-fields" }, cell, next);
body.appendChild(grid);

const node = setFieldError(input, "Refused", { focus: false });
console.log(JSON.stringify({
  cells: grid.children.length,
  inCell: cell.children[cell.children.length - 1] === node,
  secondCell: grid.children[1] === next,
}));
"""
    )
    assert result == {"cells": 2, "inCell": True, "secondCell": True}


def test_clearing_a_form_clears_only_the_refused_fields() -> None:
    result = _run(
        """
const first = el("input", { id: "first" });
const second = el("input", { id: "second" });
const other = el("input", { id: "other", "aria-describedby": "otherHint" });
const form = el("form", {}, el("div", { class: "auth-field" }, first), el("div", { class: "auth-field" }, second));
body.appendChild(form);
body.appendChild(el("div", { class: "auth-field" }, other));
setFieldError(first, "a", { focus: false });
setFieldError(other, "c", { focus: false });
clearFieldErrors(form);
console.log(JSON.stringify({
  first: first.getAttribute("aria-invalid"),
  second: second.getAttribute("aria-invalid"),
  other: other.getAttribute("aria-invalid"),
  otherDescribedBy: other.getAttribute("aria-describedby"),
}));
"""
    )
    assert result == {
        "first": None,
        "second": None,
        "other": "true",
        "otherDescribedBy": "otherHint otherError",
    }


def test_a_field_problem_is_a_dictionary_line() -> None:
    result = _run(
        "console.log(JSON.stringify([fieldProblem('decimals', {digits: 2}), fieldProblem('empty')]));"
    )
    assert result == ['form.error.decimals:{"digits":2}', "form.error.empty"]


# --- the dictionary and the stylesheet ----------------------------------------

HELPER_KEYS = (
    "error.validation",
    "error.validationMany",
    "error.validationGeneric",
    "form.error.empty",
    "form.error.number",
    "form.error.decimals",
    "form.error.range",
    "form.error.integer",
    "form.error.login",
)


def test_the_helper_keys_exist_in_both_dictionaries() -> None:
    i18n = fe.i18n()
    russian = i18n[i18n.index("ru: {"):i18n.index("en: {")]
    english = i18n[i18n.index("en: {"):]
    for key in HELPER_KEYS:
        assert f'"{key}"' in russian, key
        assert f'"{key}"' in english, key


def test_the_field_labels_exist_in_both_dictionaries() -> None:
    i18n = fe.i18n()
    russian = i18n[i18n.index("ru: {"):i18n.index("en: {")]
    english = i18n[i18n.index("en: {"):]
    ru_fields = set(re.findall(r'"(field\.\w+)":', russian))
    en_fields = set(re.findall(r'"(field\.\w+)":', english))
    assert ru_fields and ru_fields == en_fields
    for name in ("comment_text", "body", "title", "image_url", "publish_at", "config", "secrets", "login", "email"):
        assert f"field.{name}" in ru_fields, name


def test_the_helpers_carry_no_russian_text() -> None:
    """What a person reads comes from the dictionary, in their language."""

    assert not re.search(r"[А-Яа-яЁё]", _section())


def _rules(css: str) -> list[tuple[list[str], str]]:
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [
        ([part.strip() for part in match.group(1).split(",")], match.group(2))
        for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css)
    ]


def test_a_refused_field_stays_red_while_it_has_the_focus() -> None:
    """The helper focuses the refused field. The focus rule paints the border
    in the primary colour, so the error rule has to come after it and carry a
    focused variant, or the red would vanish exactly when it is read."""

    css = fe.styles()
    rules = _rules(css)

    def index_of(selector: str) -> int:
        for position, (selectors, _body) in enumerate(rules):
            if selector in selectors:
                return position
        raise AssertionError(selector)

    focus = index_of(".auth-input:focus-visible")
    invalid = index_of('.auth-input[aria-invalid="true"]')
    invalid_focus = index_of('.auth-input[aria-invalid="true"]:focus-visible')
    assert focus < invalid and focus < invalid_focus
    for selector in ('.auth-input[aria-invalid="true"]', '.auth-input[aria-invalid="true"]:focus-visible'):
        body = rules[index_of(selector)][1]
        assert "--md-sys-color-error" in body, selector
    assert 'textarea[aria-invalid="true"]:focus-visible' in rules[invalid_focus][0]
    error_text = index_of(".field-error")
    assert "--md-sys-color-error" in rules[error_text][1]
    # After the neutral support colour, so the error colour wins.
    assert index_of(".md-field__support") < error_text
    # Visibility is the `.hidden` class: the stylesheet has no global rule for
    # the attribute, and an author `display` would beat it.
    assert not any("[hidden]" == selector for selectors, _ in rules for selector in selectors)



# --- whole numbers, prices, date windows (FORMS 9) ------------------------------


def _helpers() -> str:
    """The parsing half of the section: everything before the field refusal,
    which the handler harnesses below stub to see which field was refused."""

    return fe.function_body(fe.script(), SECTION_START, "// The refusal of one field, under that field")


def _run_handlers(prelude: str, slices: list[tuple[str, str]], body: str) -> dict:
    script = fe.script()
    return json.loads(fe.run_node(
        "function t(key, params) { return params ? `${key}:${JSON.stringify(params)}` : key; }\n"
        "function dateLocale() { return 'ru-RU'; }\n"
        + _helpers()
        + prelude
        + "".join(fe.function_body(script, start, end) for start, end in slices)
        + "\n(async () => {\n"
        + body
        + "\nconsole.log(JSON.stringify(seen));\n})();\n"
    ))


HANDLER_STUBS = r"""
function control(id, value = "") {
  const node = { id, value, disabled: false, textContent: "", attrs: {}, focus() {} };
  node.setAttribute = (key, val) => { node.attrs[key] = String(val); };
  node.removeAttribute = (key) => { delete node.attrs[key]; };
  node.classList = { add() {}, remove() {}, toggle() {} };
  return node;
}
const seen = { requests: [], statuses: [], errors: [], invalid: {} };
function setFieldError(input, message) { seen.errors.push([input.id, message]); }
function clearFieldError() {}
function markFieldInvalid(input, invalid) { seen.invalid[input.id] = Boolean(invalid); }
function showToast() {}
"""


def test_extra_review_cycles_are_a_whole_number() -> None:
    seen = _run_handlers(
        HANDLER_STUBS
        + "const reviewRoundsInput = control('reviewRoundsInput');\n"
        "const MAX_REVIEW_ROUNDS = 5;\n"
        "function setReviewStatus(message, isError) { seen.statuses.push([message, Boolean(isError)]); }\n"
        "async function submitModeration(action, extras) { seen.requests.push([action, extras]); }\n",
        [("async function runExtraReviewCycles(", "function setEditStatus(")],
        "reviewRoundsInput.value = '2.5'; await runExtraReviewCycles();\n"
        "const refused = { ...seen.invalid };\n"
        "reviewRoundsInput.value = '3'; await runExtraReviewCycles();\n"
        "seen.refused = refused;\n",
    )

    # "2.5" went out as 2 through parseInt; now nothing goes out.
    assert seen["requests"] == [["review", {"rounds": 3}]]
    assert seen["statuses"][0] == ['reviewAgain.range:{"max":5}', True]
    assert seen["refused"] == {"reviewRoundsInput": True}
    assert seen["invalid"] == {"reviewRoundsInput": False}


def test_digest_review_cycles_are_a_whole_number() -> None:
    seen = _run_handlers(
        HANDLER_STUBS
        + "const digestReviewRoundsInput = control('digestReviewRoundsInput');\n"
        "const digestReviewAgainStatus = control('digestReviewAgainStatus');\n"
        "const MAX_REVIEW_ROUNDS = 5;\n"
        "async function submitDigestAction(action, extras) { seen.requests.push([action, extras]); }\n",
        [("async function runExtraDigestReviewCycles(", "async function submitDigestAction(")],
        "digestReviewRoundsInput.value = '1e1'; await runExtraDigestReviewCycles();\n"
        "seen.statuses.push(digestReviewAgainStatus.textContent);\n"
        "digestReviewRoundsInput.value = '5'; await runExtraDigestReviewCycles();\n",
    )

    assert seen["requests"] == [["review", {"rounds": 5}]]
    assert seen["statuses"] == ['reviewAgain.range:{"max":5}']
    assert seen["invalid"] == {"digestReviewRoundsInput": False}


def test_the_edit_form_does_not_cut_its_rounds() -> None:
    body = fe.function_body(fe.script(), "async function saveDraftEdits(", "const touched = [")

    assert "parseIntegerField(config.roundsValue(), { min: 1, max: MAX_REVIEW_ROUNDS })" in body
    assert "Number.parseInt" not in body


def test_the_language_quota_is_a_whole_number() -> None:
    seen = _run_handlers(
        HANDLER_STUBS
        + "const quotaInput = control('quotaInput');\n"
        "const quotaHint = control('quotaHint');\n"
        "const MIN_RU_PERCENT = 1;\nconst MAX_RU_PERCENT = 99;\n"
        "let quotaSaveInFlight = false;\nlet languageQuota = { ru_percent: 50 };\n"
        "function renderLanguageQuota() {}\nasync function loadPipeline() {}\nasync function loadLanguageQuota() {}\n"
        "async function apiFetch(url, options) { seen.requests.push([url, JSON.parse(options.body)]); return { ru_percent: 60, en_percent: 40 }; }\n",
        [("async function saveLanguageQuota(", "async function resetLanguageQuota(")],
        "quotaInput.value = '50.7'; await saveLanguageQuota();\n"
        "seen.statuses.push(quotaHint.textContent);\n"
        "seen.refused = { ...seen.invalid };\n"
        "quotaInput.value = '60'; await saveLanguageQuota();\n",
    )

    assert seen["requests"] == [["/api/moderation/quota", {"ru_percent": 60}]]
    assert seen["statuses"] == ['quota.invalid:{"min":1,"max":99}']
    assert seen["refused"] == {"quotaInput": True}
    assert seen["invalid"] == {"quotaInput": False}


def test_a_status_line_refusal_only_marks_the_field() -> None:
    """Where a status line the field is described by already says why, the
    field is only marked: a second line under it would say it twice."""

    result = _run(
        """
const input = el("input", { id: "quotaInput", "aria-describedby": "quotaHint" });
body.appendChild(el("div", { class: "publish-time-field" }, input));
markFieldInvalid(input, true);
const marked = input.getAttribute("aria-invalid");
markFieldInvalid(input, false);
console.log(JSON.stringify({ marked, after: input.getAttribute("aria-invalid"),
  describedBy: input.getAttribute("aria-describedby"), children: body.children[0].children.length }));
"""
    )
    assert result == {"marked": "true", "after": None, "describedBy": "quotaHint", "children": 1}


def test_a_tuning_parameter_is_described_by_its_range_line() -> None:
    """`validateTuningDraft` marks a refused parameter `aria-invalid` only,
    because its range line says why -- which holds only if the field is
    described by that line. It had no id, so a screen reader heard
    «недопустимое значение» and nothing else."""

    script = fe.script()
    build = fe.function_body(script, "function buildTuningParamField(", "function buildTuningModelField(")
    result = _run(
        """
FakeElement.prototype.append = function (...nodes) { nodes.forEach((node) => this.appendChild(node)); };
FakeElement.prototype.addEventListener = function () {};
let currentLanguage = "ru";
function tuningEditable() { return true; }
function tuningEffectiveMinimum(spec) { return spec.minimum; }
function tuningEditorDefault() { return 0.7; }
function tuningCoerceParam(spec, value) { return Number(value); }
function tuningRangeText() { return "0 - 2"; }
function assignTuningParam() {}
function validateTuningDraft() { return true; }
"""
        + build
        + """
const field = buildTuningParamField(
  { name: "temperature", kind: "float", minimum: 0, maximum: 2, step: 0.1, label_ru: "t", label_en: "t" },
  {}, "deepseek", true,
);
const input = field.children.find((node) => node.tagName === "INPUT");
const range = field.children.find((node) => node.tagName === "P");
console.log(JSON.stringify({ rangeId: range.id, describedBy: input.getAttribute("aria-describedby") }));
"""
    )
    assert result == {"rangeId": "tuningParam-temperature-range", "describedBy": "tuningParam-temperature-range"}


def test_a_tuning_number_reaches_validation_uncut() -> None:
    script = fe.script()
    coerce = fe.function_body(script, "function tuningCoerceParam(", "function hydrateTuningDraft(")
    result = json.loads(fe.run_node(
        coerce
        + "console.log(JSON.stringify([tuningCoerceParam({kind: 'int'}, '2.5'),"
        " tuningCoerceParam({kind: 'float'}, '0.7'), tuningCoerceParam({kind: 'int'}, '3')]));"
    ))
    assert result == [2.5, 0.7, 3]
    assign = fe.function_body(script, "function assignTuningParam(", "function buildTuningParamField(")
    assert "parseInt(raw" not in assign and "parseFloat(raw" not in assign
    check = fe.function_body(script, "function validateTuningDraft(", "function writeTuningHint(")
    assert "!Number.isFinite(number)" in check
    assert '(spec.kind === "int" && !Number.isInteger(number))' in check
    assert "markFieldInvalid(node, bad)" in check


def test_a_price_is_checked_before_it_is_sent() -> None:
    prelude = (
        HANDLER_STUBS
        + "const USAGE_CUSTOM_MODEL = '__custom__';\nlet usageRatesBusy = false;\n"
        "const usageRateModel = control('usageRateModel', 'deepseek-v4-flash');\n"
        "const usageRateModelCustom = control('usageRateModelCustom');\n"
        "const usageRateProvider = control('usageRateProvider', 'deepseek');\n"
        "const usageRateUnit = control('usageRateUnit', 'input');\n"
        "const usageRateWindow = control('usageRateWindow', 'any');\n"
        "const usageRateCurrency = control('usageRateCurrency', 'USD');\n"
        "const usageRatePrice = control('usageRatePrice');\n"
        "const usageRateFromField = control('usageRateFrom', '2026-09-01');\n"
        "const usageRateNote = control('usageRateNote');\n"
        "const usageRateHint = control('usageRateHint');\n"
        "const usageRateSaveBtn = control('usageRateSaveBtn');\n"
        "function usageDateLabel(value) { return value; }\nasync function loadUsage() {}\n"
        "async function apiFetch(url, options) { seen.requests.push([url, JSON.parse(options.body).price]); return { repriced: 0 }; }\n"
    )
    seen = _run_handlers(
        prelude,
        [("async function saveUsageRate(", "usageRatesSyncBtn.addEventListener(")],
        "usageRatePrice.value = '0,0000001'; await saveUsageRate();\n"
        "usageRatePrice.value = 'Infinity'; await saveUsageRate();\n"
        "usageRatePrice.value = '1 380,50'; await saveUsageRate();\n"
        "usageRatePrice.value = JSON.parse(seen.errors[1][1].slice(seen.errors[1][1].indexOf(':') + 1)).example;\n"
        "await saveUsageRate();\n",
    )

    assert [field for field, _ in seen["errors"]] == ["usageRatePrice", "usageRatePrice"]
    assert seen["errors"][0][1].startswith("form.error.decimals:")
    key, params = seen["errors"][1][1].split(":", 1)
    # The example is the price field's own, in the reader's notation, and
    # followed as written it goes through.
    assert key == "form.error.number" and json.loads(params)["example"] == "1380,50"
    # What goes out is the service's reading of the typed price.
    assert seen["requests"] == [
        ["/api/moderation/usage/rates", "1380.50"],
        ["/api/moderation/usage/rates", "1380.50"],
    ]


def test_the_number_refusal_takes_its_example_from_the_field() -> None:
    i18n = fe.i18n()
    for dictionary in (i18n[i18n.index("ru: {") : i18n.index("en: {")], i18n[i18n.index("en: {") :]):
        line = re.search(r'"form\.error\.number":\s*"([^"]*)"', dictionary).group(1)
        assert "{example}" in line and not re.search(r"\d", line), line
    # Every caller of the refusal names an example: a parameter left out
    # would be read as "{example}".
    calls = re.findall(r"fieldProblem\([^)]*\{(.*?)\}\)", fe.script(), re.S)
    assert len(calls) == 3
    for params in calls:
        assert "example: decimalExample(" in params, params


# --- the date pickers carry the service's windows -----------------------------


def test_the_wall_clock_of_a_zone_is_a_datetime_local_value() -> None:
    result = _run(
        "console.log(JSON.stringify(["
        "wallClockIn('Europe/Moscow', new Date('2026-09-27T12:04:00Z')),"
        # Midnight is 00, never 24.
        "wallClockIn('Asia/Vladivostok', new Date('2026-09-27T14:30:00Z')),"
        "wallClockIn('UTC', new Date('2026-12-31T23:59:00Z')),"
        # A zone the browser does not know is the browser's own, not a crash.
        "wallClockIn('Nowhere/Invalid', new Date('2026-09-27T12:04:00Z')).length,"
        "]));"
    )
    assert result == ["2026-09-27T15:04", "2026-09-28T00:30", "2026-12-31T23:59", 16]


def test_the_schedule_pickers_offer_the_services_window() -> None:
    script = fe.script()
    window = fe.function_body(script, "function applyScheduleWindow(", "function renderSchedule(")
    for element in ("scheduleAtInput", '"surfaceBulkAt"', '"digestSurfaceBulkAt"'):
        assert element in window, element
    assert "FIELD_LIMITS.scheduleDays" in window
    assert "input.min = min;" in window and "input.max = max;" in window
    render = fe.function_body(script, "function renderSchedule(", "function setActionBusy(")
    assert "applyScheduleWindow(timezone || deskTimezone);" in render


def test_the_spend_pickers_offer_the_services_window() -> None:
    from app.api.usage import USAGE_EARLIEST_DAY

    markup = fe.index()
    for element_id, earliest in (
        ("usageChartFrom", f"{USAGE_EARLIEST_DAY.isoformat()}T00:00"),
        ("usageChartTo", f"{USAGE_EARLIEST_DAY.isoformat()}T00:00"),
        ("usageRateFrom", USAGE_EARLIEST_DAY.isoformat()),
    ):
        start = markup.rindex("<", 0, markup.index(f'id="{element_id}"'))
        tag = markup[start : markup.index(">", start)]
        assert f'min="{earliest}"' in tag, element_id
    window = fe.function_body(fe.script(), "function applyUsageDateWindow(", "function applyUsageChartPreset(")
    # Tomorrow on the desk's clock: the service's own latest moment.
    assert "usageShiftLocal(usageLocalNow(), { days: 1 })" in window
    for element in ("usageChartFrom.max", "usageChartTo.max", "usageRateFromField.max"):
        assert element in window, element
    assert "applyUsageDateWindow();" in fe.function_body(fe.script(), "async function loadUsage(", "function usageShiftRange(")
