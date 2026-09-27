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
