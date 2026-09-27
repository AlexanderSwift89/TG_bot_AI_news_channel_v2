"""A new password in the console (`moderator-password-policy-v1`, OR-9).

The owner could not see the service's password rule anywhere: the fields
said nothing, the browser cut nothing and checked nothing, and a refusal came
back as an English sentence in a toast. Every field where a person chooses a
password now states the rule, rates what is typed, refuses what the console
can check on its own under the field, and offers a generated password of the
chosen complexity. The service stays the judge (`validate_new_password`).

The pure functions run here under node, sliced from `app.js`, so a rename in
the source fails here instead of passing a test of a copy.
"""

from __future__ import annotations

import json
import re

import pytest

from app.auth_accounts import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH
from tests import _frontend as fe

BLOCK_START = "const PASSWORD_POLICY = Object.freeze("
BLOCK_END = "function createPasswordAssist("
NEW_PASSWORD_FIELDS = ("authInvitePassword", "securityNewPassword", "securityNewPasswordRepeat")
RULE_OF = {
    "authInvitePassword": "authInvitePasswordRule",
    "securityNewPassword": "securityNewPasswordRule",
    # The repeat field is described by the rule line of the field it repeats.
    "securityNewPasswordRepeat": "securityNewPasswordRule",
}


def _block() -> str:
    return fe.function_body(fe.app_js(), BLOCK_START, BLOCK_END)


def _field_limits() -> str:
    match = re.search(r"const FIELD_LIMITS = Object\.freeze\(\{.*?\}\);", fe.app_js(), re.S)
    assert match
    return match.group(0)


def _dictionary(language: str) -> str:
    i18n = fe.i18n()
    if language == "ru":
        return i18n[i18n.index("ru: {") : i18n.index("en: {")]
    return i18n[i18n.index("en: {") :]


def _entry(language: str, key: str) -> str:
    match = re.search(rf'"{re.escape(key)}":\s*"([^"]*)"', _dictionary(language))
    assert match, (language, key)
    return match.group(1)


def _tag(element_id: str) -> str:
    html = fe.index()
    position = html.index(f'id="{element_id}"')
    return html[html.rindex("<", 0, position) : html.index(">", position) + 1]


def _run(body: str, *, crypto: str = "") -> object:
    script = (
        "function t(key, params) { return params ? `${key}:${JSON.stringify(params)}` : key; }\n"
        "function dateLocale() { return 'ru-RU'; }\n"
        + crypto
        + _field_limits()
        + "\n"
        + _block()
        + "\n"
        + body
    )
    return json.loads(fe.run_node(script, timeout=60))


# --- the rule, in the markup and in the dictionary ------------------------------


def test_the_policy_is_the_services_and_comes_from_field_limits() -> None:
    block = _block()
    assert "min: FIELD_LIMITS.passwordMin," in block
    assert "max: FIELD_LIMITS.password," in block
    policy = _run("console.log(JSON.stringify(PASSWORD_POLICY));")
    assert policy["min"] == MIN_PASSWORD_LENGTH
    assert policy["max"] == MAX_PASSWORD_LENGTH
    assert fe.app_js().count("const PASSWORD_POLICY =") == 1


@pytest.mark.parametrize("language", ["ru", "en"])
def test_the_rule_and_the_length_refusals_name_the_bounds(language: str) -> None:
    for key in ("password.rule", "error.password_too_short", "error.password_too_long"):
        text = _entry(language, key)
        assert str(MIN_PASSWORD_LENGTH) in text and str(MAX_PASSWORD_LENGTH) in text, (language, key)


def test_every_new_password_field_carries_the_rule_and_never_a_cut() -> None:
    html = fe.index()
    for field_id in NEW_PASSWORD_FIELDS:
        tag = _tag(field_id)
        assert 'autocomplete="new-password"' in tag, field_id
        assert f'minlength="{MIN_PASSWORD_LENGTH}"' in tag, field_id
        assert f'passwordrules="minlength: {MIN_PASSWORD_LENGTH}; maxlength: {MAX_PASSWORD_LENGTH};"' in tag, field_id
        assert "maxlength=" not in tag.replace("passwordrules=", ""), field_id
        described = re.search(r'aria-describedby="([^"]+)"', tag)
        assert described and RULE_OF[field_id] in described.group(1).split(), field_id
        rule = _tag(RULE_OF[field_id])
        assert 'data-i18n="password.rule"' in rule, field_id
        assert "md-field__support" in rule
    # The rule line and the assist container of each field, in its field.
    for field_id in ("authInvitePassword", "securityNewPassword", "passwordInput"):
        assert f'id="{field_id}Rule"' in html and f'id="{field_id}Assist"' in html, field_id


def test_the_sign_in_field_takes_the_new_password_attributes_only_to_register() -> None:
    tag = _tag("passwordInput")
    assert "minlength" not in tag and "passwordrules" not in tag
    assert 'maxlength="1024"' in tag
    assert "hidden" in _tag("passwordInputRule") and "hidden" in _tag("passwordInputAssist")
    body = fe.function_body(fe.app_js(), "function setRegisterMode(", "\n}\n")
    for needle in (
        'setAttribute("minlength"',
        'removeAttribute("minlength")',
        'setAttribute("passwordrules"',
        'removeAttribute("passwordrules")',
        'removeAttribute("maxlength")',
        "FIELD_LIMITS.signInPassword",
        "registerPasswordAssist.setActive(active)",
        'passwordInputRule.classList.toggle("hidden", !active)',
    ):
        assert needle in body, needle


def test_the_form_checks_itself_in_the_readers_language() -> None:
    html = fe.index()
    assert '<form class="auth-box" id="authForm" novalidate>' in html
    script = fe.app_js()
    check = fe.function_body(script, "function checkAuthForm(", "\n}\n")
    assert 't("form.error.empty")' in check
    assert "checkNewPassword(passwordInput.value" in check
    assert "checkNewPassword(authInvitePassword.value" in check
    handler = script[script.index('authForm.addEventListener("submit"') :]
    handler = handler[: handler.index("accessRequestBtn.addEventListener(")]
    # Before the button is disabled and before any request.
    assert handler.index("if (!checkAuthForm()) return;") < handler.index("signInBtn.disabled = true;")


def test_a_password_refusal_is_said_under_its_field() -> None:
    script = fe.app_js()
    handler = script[script.index('authForm.addEventListener("submit"') :]
    handler = handler[: handler.index("accessRequestBtn.addEventListener(")]
    catch = handler[handler.index("} catch (error) {") :]
    assert "passwordRefusalField(error)" in catch
    field = fe.function_body(script, "function passwordRefusalField(", "\n}\n")
    # By the code, never by the English detail.
    assert 'error.code.startsWith("password_")' in field
    assert "error.message ===" not in field
    send = fe.function_body(script, "async function sendCredentialsCode(", "\n}\n")
    assert "checkNewPassword(newPassword" in send
    assert "setFieldError(securityNewPassword" in send
    assert 'error.code.startsWith("password_")' in send


def test_the_generator_draws_from_the_platform_generator_only() -> None:
    block = _block()
    assert "crypto.getRandomValues" in block
    assert "Math.random" not in block
    # Nothing leaves the page: no storage, no request.
    for leak in ("localStorage", "sessionStorage", "fetch(", "apiFetch("):
        assert leak not in fe.function_body(fe.app_js(), BLOCK_START, "function bindPasswordVisibilityToggle("), leak
    assert "<script src=\"http" not in fe.index()


def test_the_meter_speaks_only_its_level() -> None:
    assist = fe.function_body(fe.app_js(), BLOCK_END, "function bindPasswordVisibilityToggle(")
    assert '"password-meter__status", { role: "status", "aria-live": "polite" }' in assist
    assert '"password-meter__text", { "aria-hidden": "true" }' in assist
    assert "if (strength.level !== lastLevel)" in assist


ASSIST_DOM = r"""
class Node {
  constructor(tagName) {
    this.tagName = tagName.toUpperCase();
    this.attrs = {};
    this.children = [];
    this.parentNode = null;
    this.listeners = {};
    this.textContent = "";
    this.value = "";
    const names = new Set();
    this.classList = {
      add: (...list) => list.forEach((name) => names.add(name)),
      remove: (...list) => list.forEach((name) => names.delete(name)),
      contains: (name) => names.has(name),
      toggle: (name, force) => {
        const on = force === undefined ? !names.has(name) : Boolean(force);
        if (on) names.add(name); else names.delete(name);
        return on;
      },
      names,
    };
  }
  get id() { return this.attrs.id || ""; }
  set id(value) { this.attrs.id = value; }
  set className(value) { this.classList.names.clear(); String(value).split(/\s+/).filter(Boolean).forEach((n) => this.classList.names.add(n)); }
  get className() { return [...this.classList.names].join(" "); }
  setAttribute(name, value) { if (name === "class") this.className = value; else this.attrs[name] = String(value); }
  getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; }
  appendChild(child) { child.parentNode = this; this.children.push(child); return child; }
  append(...nodes) { nodes.forEach((node) => this.appendChild(node)); }
  after(node) {
    const siblings = this.parentNode.children;
    node.parentNode = this.parentNode;
    siblings.splice(siblings.indexOf(this) + 1, 0, node);
  }
  addEventListener(type, handler) { this.listeners[type] = handler; }
  closest(selector) {
    for (let node = this; node; node = node.parentNode) {
      if (selector.startsWith(".") && node.classList && node.classList.contains(selector.slice(1))) return node;
    }
    return null;
  }
}
const body = new Node("body");
function walk(node, test) {
  for (const child of node.children) {
    if (test(child)) return child;
    const deeper = walk(child, test);
    if (deeper) return deeper;
  }
  return null;
}
globalThis.document = {
  createElement: (tag) => new Node(tag),
  getElementById: (id) => walk(body, (node) => node.id === id),
};
function el(tag, attrs = {}, ...children) {
  const node = new Node(tag);
  Object.entries(attrs).forEach(([name, value]) => node.setAttribute(name, value));
  node.append(...children);
  return node;
}
function copyText() {}
function hiddenAncestor(node) {
  for (let cursor = node; cursor; cursor = cursor.parentNode) {
    if (cursor.classList && cursor.classList.contains("hidden")) return true;
  }
  return false;
}
"""


def _assist(body: str) -> object:
    assist = fe.function_body(fe.app_js(), BLOCK_END, "function bindPasswordVisibilityToggle(")
    return _run(ASSIST_DOM + assist + "\n" + body)


def test_a_new_password_field_reads_rule_refusal_meter_generator() -> None:
    """material-guide §7.2: under the field the rule line, under it the
    refusal, then the meter, then the generator. The refusal and the meter
    used to go right under the field, above the rule."""

    result = _assist(
        """
const input = el("input", { id: "newPass" });
const field = el("div", { class: "auth-field" },
  el("label", { for: "newPass" }),
  el("div", { class: "auth-password-wrap" }, input),
  el("p", { id: "newPassRule", class: "md-field__support password-rule" }),
  el("div", { id: "newPassAssist", class: "password-assist" }),
);
body.appendChild(field);
createPasswordAssist(input);
console.log(JSON.stringify(field.children.map((node) => node.id || node.className)));
"""
    )
    assert result == [
        "",
        "auth-password-wrap",
        "newPassRule",
        "newPassError",
        "newPassMeter",
        "password-meter__status",
        "newPassAssist",
    ]


def test_the_rule_line_is_followed_by_the_assist_in_every_new_password_field() -> None:
    """The assist puts the refusal and the meter right after `#<id>Rule`, so
    the generator's container has to follow the rule line."""

    html = fe.index()
    for field_id in ("passwordInput", "authInvitePassword", "securityNewPassword", "authResetPassword"):
        rule = html.index(f'id="{field_id}Rule"')
        rule_end = html.index("</p>", rule) + len("</p>")
        after = html[rule_end : html.index(f'id="{field_id}Assist"')]
        assert re.fullmatch(r"\s*<div class=\"password-assist[^\"]*\"\s*", after), field_id


def test_the_meters_live_region_is_rendered_before_the_first_keystroke() -> None:
    """A live region that joins the accessibility tree already filled is
    usually not announced. The status used to sit inside the meter, which is
    `display: none` while the field is empty, and was filled in the tick the
    meter appeared -- so «shorter than 12» was never spoken."""

    result = _assist(
        """
const input = el("input", { id: "newPass" });
const field = el("div", { class: "auth-field" },
  el("div", { class: "auth-password-wrap" }, input),
  el("p", { id: "newPassRule" }),
  el("div", { id: "newPassAssist" }),
);
body.appendChild(field);
createPasswordAssist(input);
const status = walk(field, (node) => node.getAttribute("role") === "status" && node.getAttribute("aria-live") === "polite");
const meter = document.getElementById("newPassMeter");
const before = { hidden: hiddenAncestor(status), text: status.textContent, meterHidden: meter.classList.contains("hidden") };
input.value = "a";
input.listeners.input();
const typed = { hidden: hiddenAncestor(status), text: status.textContent, same: walk(field, (node) => node === status) === status };
input.value = "";
input.listeners.input();
const cleared = { hidden: hiddenAncestor(status), text: status.textContent };
console.log(JSON.stringify({ before, typed, cleared, inMeter: meter.children.includes(status) }));
"""
    )
    assert result["before"] == {"hidden": False, "text": "", "meterHidden": True}
    assert result["typed"]["hidden"] is False and result["typed"]["same"] is True
    assert result["typed"]["text"].startswith("password.strength.shortStatus")
    assert result["cleared"] == {"hidden": False, "text": ""}
    assert result["inMeter"] is False


def _rules(css: str, needle: str) -> list[tuple[str, str]]:
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [
        (selector.strip(), body)
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)
        if needle in selector
    ]


def test_red_on_the_meter_is_only_below_the_minimum() -> None:
    rules = _rules(fe.styles(), ".password-meter")
    assert rules
    for selector, body in rules:
        red = "--md-sys-color-error" in body
        assert red == (".is-short" in selector), selector


def test_the_generator_is_closed_by_display_and_its_targets_are_44px() -> None:
    css = fe.styles()
    option = _rules(css, ".password-generator .password-option")
    assert option and "min-height: 44px" in option[0][1]
    link = [body for selector, body in _rules(css, ".auth-link") if selector == ".auth-link"]
    assert link and "min-height: 44px" in link[0]
    range_rule = [body for selector, body in _rules(css, ".password-generator__range") if selector == ".password-generator__range"]
    assert range_rule and "min-height: 44px" in range_rule[0]
    assist = fe.function_body(fe.app_js(), BLOCK_END, "function bindPasswordVisibilityToggle(")
    # Closed is the `.hidden` class (display: none), never a transparent layer.
    assert '"password-generator hidden"' in assist
    assert 'panel.classList.add("hidden")' in assist
    assert "opacity" not in "".join(body for _selector, body in _rules(css, ".password-generator"))


@pytest.mark.parametrize("language", ["ru", "en"])
def test_every_password_key_is_in_both_dictionaries(language: str) -> None:
    used = set(re.findall(r'"(password\.[\w.]+)"', fe.app_js()))
    used |= {f"password.strength.short.{form}" for form in ("one", "few", "many")}
    used |= {f"password.preset.{name}" for name in ("basic", "strong", "max", "custom")}
    used |= {f"password.set.{name}" for name in ("lower", "upper", "digits", "symbols")}
    used |= {f"password.strength.{level}" for level in ("weak", "fair", "good", "strong")}
    dictionary = _dictionary(language)
    missing = sorted(key for key in used if f'"{key}"' not in dictionary)
    assert not missing, missing


# --- the pure functions under node ----------------------------------------------


def test_the_console_refuses_what_the_service_would() -> None:
    cases = {
        "short": "elevenchars",
        "long": "a" * (MAX_PASSWORD_LENGTH + 1),
        "edge": " a good phrase of words",
        "login": "anna.petrova-and-garden-roses",
        "shortLogin": "news12345678",
        "phrase": "the good news of today",
        "emoji": "\U0001F600" * MIN_PASSWORD_LENGTH,
        "emojiShort": "\U0001F600" * (MIN_PASSWORD_LENGTH - 1),
        "fine": "correct horse battery staple",
    }
    body = "const identity = ['anna.petrova', 'anna.petrova@example.test'];\n"
    body += "const cases = " + json.dumps(cases) + ";\n"
    body += "const out = {};\n"
    body += "for (const [name, value] of Object.entries(cases)) out[name] = checkNewPassword(value, name === 'shortLogin' || name === 'phrase' ? ['news'] : identity);\n"
    body += "console.log(JSON.stringify(out));"
    out = _run(body)
    assert out == {
        "short": "password_too_short",
        "long": "password_too_long",
        "edge": "password_whitespace",
        "login": "password_contains_identity",
        # A short login refuses only when little else is left of the password.
        "shortLogin": "password_contains_identity",
        "phrase": "",
        # Code points, as the service counts them: an emoji is one character.
        "emoji": "",
        "emojiShort": "password_too_short",
        "fine": "",
    }


def test_the_meter_levels() -> None:
    cases = {
        "empty": "",
        "short": "abc",
        "repeated": "aaaaaaaaaaaa",
        "common": "password1234",
        "keyboard": "qwertyuiopas",
        "phrase": "correct horse battery staple",
        "russianPhrase": "лодка облако пружина вечер",
        "random16": "q7#Vm2!xR9$kLw4&",
    }
    body = "const cases = " + json.dumps(cases, ensure_ascii=False) + ";\n"
    body += "const out = {};\n"
    body += "for (const [name, value] of Object.entries(cases)) out[name] = estimatePasswordStrength(value, ['editor.one']);\n"
    body += "console.log(JSON.stringify(out));"
    out = _run(body)
    assert out["empty"]["level"] == "empty"
    assert out["short"] == {"level": "short", "missing": MIN_PASSWORD_LENGTH - 3}
    for name in ("repeated", "common", "keyboard"):
        assert out[name]["level"] == "weak", name
    for name in ("phrase", "russianPhrase"):
        assert out[name]["level"] in {"good", "strong"}, name
    assert out["random16"]["level"] == "strong"


def test_the_short_level_counts_what_is_missing_in_the_readers_plural() -> None:
    body = (
        "console.log(JSON.stringify([1, 2, 5].map((missing) => passwordStrengthText({ level: 'short', missing }))));"
    )
    assert _run(body) == [
        'password.strength.short.one:{"count":1}',
        'password.strength.short.few:{"count":2}',
        'password.strength.short.many:{"count":5}',
    ]


def test_every_preset_gives_its_length_its_sets_and_no_look_alikes() -> None:
    body = """
const out = {};
for (const [name, preset] of Object.entries(PASSWORD_PRESETS)) {
  const draws = [];
  for (let i = 0; i < 40; i += 1) draws.push(generatePassword(preset));
  const alphabet = preset.sets.map((set) => PASSWORD_SETS[set]).join("");
  out[name] = {
    lengths: [...new Set(draws.map((value) => value.length))],
    inAlphabet: draws.every((value) => [...value].every((char) => alphabet.includes(char))),
    everySet: draws.every((value) => preset.sets.every((set) => [...value].some((char) => PASSWORD_SETS[set].includes(char)))),
    lookAlikes: draws.some((value) => /[0O1lI]/.test(value)),
    accepted: draws.every((value) => checkNewPassword(value) === ""),
  };
}
console.log(JSON.stringify(out));
"""
    out = _run(body)
    assert out["basic"]["lengths"] == [12]
    assert out["strong"]["lengths"] == [16]
    assert out["max"]["lengths"] == [24]
    for name, result in out.items():
        assert result["inAlphabet"] and result["everySet"] and result["accepted"], name
        assert not result["lookAlikes"], name


def test_a_custom_length_is_held_to_the_generators_bounds() -> None:
    body = """
console.log(JSON.stringify({
  low: generatePassword({ length: 8, sets: ["lower"] }).length,
  high: generatePassword({ length: 100, sets: ["digits", "symbols"] }).length,
  odd: generatePassword({ length: "20", sets: ["upper"] }).length,
  none: (() => { try { generatePassword({ length: 16, sets: [] }); return "drawn"; } catch (error) { return "refused"; } })(),
  unknown: (() => { try { generatePassword({ length: 16, sets: ["emoji"] }); return "drawn"; } catch (error) { return "refused"; } })(),
}));
"""
    assert _run(body) == {"low": 12, "high": 64, "odd": 20, "none": "refused", "unknown": "refused"}


def test_a_draw_that_would_bias_the_choice_is_thrown_away() -> None:
    crypto = """
const draws = [0xFFFFFFFF, 5];
// node's own `crypto` is a getter: replaced, not assigned.
Object.defineProperty(globalThis, "crypto", {
  configurable: true,
  value: { getRandomValues(array) { array[0] = draws.shift(); return array; } },
});
"""
    body = "console.log(JSON.stringify({ index: randomIndex(3), left: draws.length }));"
    assert _run(body, crypto=crypto) == {"index": 2, "left": 0}


def test_the_draws_are_even() -> None:
    body = """
const counts = [0, 0, 0];
for (let i = 0; i < 3000; i += 1) counts[randomIndex(3)] += 1;
console.log(JSON.stringify(counts));
"""
    counts = _run(body)
    for count in counts:
        assert 900 <= count <= 1100, counts
