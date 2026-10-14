"""Password recovery in the console (`moderator-password-recovery-v1`, OR-8).

A reset link is a single-secret capability: `/#reset=<id>.<secret>`. The
fragment never reaches a server log or a Referer, but the Metrika counter in
`<head>` reports `location.href`, fragment included, to mc.yandex.ru. So a
small script in `<head>`, before the counter, moves the secret into a variable
of the window and takes it off the address -- and does the same with the
`?invite=` id, the half of an invitation that rides in the query string.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from scripts.build_frontend import EN_DIR, build_frontend
from tests import _frontend as fe

COUNTER_COMMENT = "<!-- Yandex.Metrika counter -->"
COUNTER_INIT = "ym(112013823, 'init'"
# A 32-hex challenge id and a `token_urlsafe(32)` secret, mixed case on purpose:
# the secret is case-sensitive and must arrive exactly as mailed.
CHALLENGE_ID = "0123456789abcdef0123456789abcdef"
SECRET = "AbCdEf-_GhIjKlMnOpQrStUvWxYz0123456789aBcDe"


def _scrubber(html: str) -> str:
    """The body of the `<script>` that carries the reset secret away."""

    marker = html.index("window.__passwordResetFragment")
    start = html.rindex("<script", 0, marker)
    body = html.index(">", start) + 1
    return html[body : html.index("</script>", marker)]


def _run_scrubber(*, pathname: str = "/", search: str = "", hash_: str = "") -> dict:
    script = (
        "const calls = [];\n"
        "globalThis.window = {\n"
        f"  location: {{ pathname: {json.dumps(pathname)}, search: {json.dumps(search)}, hash: {json.dumps(hash_)} }},\n"
        "  history: { replaceState(state, title, url) { calls.push(url); } },\n"
        "};\n"
        + _scrubber(fe.index())
        + "\nconsole.log(JSON.stringify({\n"
        "  calls,\n"
        "  reset: window.__passwordResetFragment === undefined ? null : window.__passwordResetFragment,\n"
        "  invite: window.__inviteChallengeId === undefined ? null : window.__inviteChallengeId,\n"
        "}));\n"
    )
    return json.loads(fe.run_node(script))


def _order_in(html: str) -> tuple[int, int, int]:
    scrubber = html.index("window.__passwordResetFragment")
    return scrubber, html.index(COUNTER_COMMENT), html.index(COUNTER_INIT)


# --- the scrubber in <head> (AUTH 5) --------------------------------------------


def test_the_reset_secret_leaves_the_address_before_the_counter_reads_it() -> None:
    html = fe.index()
    head = html[: html.index("</head>")]
    scrubber, comment, init = _order_in(html)
    assert scrubber < comment < init < len(head)
    body = _scrubber(html)
    assert "history.replaceState" in body
    # It moves the secret into memory and nowhere else.
    for leak in ("localStorage", "sessionStorage", "document.cookie", "fetch(", "XMLHttpRequest", "sendBeacon"):
        assert leak not in body, leak


def test_the_secret_is_kept_exactly_and_the_address_keeps_the_rest() -> None:
    seen = _run_scrubber(
        search="?week=2026-09-14&invite=4f2a",
        hash_=f"#reset={CHALLENGE_ID}.{SECRET}",
    )
    assert seen["reset"] == f"{CHALLENGE_ID}.{SECRET}"
    assert seen["invite"] == "4f2a"
    # One rewrite: the invitation id and the fragment are gone, the week stays.
    assert seen["calls"] == ["/?week=2026-09-14"]


def test_the_prefix_is_read_without_case_but_the_secret_is_not_folded() -> None:
    seen = _run_scrubber(hash_=f"#RESET={CHALLENGE_ID}.{SECRET}")
    assert seen["reset"] == f"{CHALLENGE_ID}.{SECRET}"
    assert seen["calls"] == ["/"]


def test_an_invitation_alone_leaves_the_address_too() -> None:
    seen = _run_scrubber(pathname="/en/", search="?invite=9c1d")
    assert seen == {"calls": ["/en/"], "reset": None, "invite": "9c1d"}


def test_an_ordinary_address_is_left_alone() -> None:
    seen = _run_scrubber(search="?week=2026-09-14", hash_="#post-42")
    assert seen == {"calls": [], "reset": None, "invite": None}


def test_the_built_documents_keep_the_scrubber_first(tmp_path: Path) -> None:
    build_frontend("https://api.example.test", tmp_path)
    for document in (tmp_path / "index.html", tmp_path / EN_DIR / "index.html"):
        html = document.read_text(encoding="utf-8")
        scrubber, comment, init = _order_in(html)
        assert scrubber < comment < init, document


def test_the_counter_never_records_sessions() -> None:
    """A session recording would capture the new password as it is typed."""

    init = re.search(r"ym\(112013823, 'init', \{([^}]*)\}\);", fe.index())
    assert init, "the counter's init call moved"
    assert "webvisor:false" in init.group(1)


def test_the_console_takes_the_invitation_the_scrubber_kept() -> None:
    body = fe.function_body(fe.app_js(), "function consumeInviteParam(", "function resetLoginCodeStep(")
    assert "window.__inviteChallengeId" in body
    # An address the scrubber never saw (a browser without `history`) still works.
    assert 'get("invite")' in body


# --- «Забыли пароль?» and «Новый пароль» (AUTH 12) ------------------------------

RECOVERY_START = "// --- password recovery ("
RECOVERY_END = 'authForm.addEventListener("submit"'


def _recovery() -> str:
    return fe.function_body(fe.app_js(), RECOVERY_START, RECOVERY_END)


def test_the_forgot_button_sits_in_the_password_field_and_starts_hidden() -> None:
    html = fe.index()
    field = html[html.index('id="passwordInput"') : html.index('id="authRegisterEmailField"')]
    tag = re.search(r'<button[^>]*id="forgotPasswordBtn"[^>]*>', field)
    assert tag, "«Забыли пароль?» is not in the password field"
    assert 'type="button"' in tag.group(0)
    assert re.search(r'class="[^"]*\bhidden\b', tag.group(0))
    assert 'data-i18n="auth.forgot"' in tag.group(0)


def test_the_new_password_field_of_the_reset() -> None:
    html = fe.index()
    start = html.index('id="authResetPassword"')
    tag = html[html.rindex("<input", 0, start) : html.index(">", start)]
    for attribute in (
        'type="password"',
        'autocomplete="new-password"',
        'minlength="12"',
        'passwordrules="minlength: 12; maxlength: 256;"',
        'aria-describedby="authResetPasswordRule"',
    ):
        assert attribute in tag, attribute
    assert "maxlength=" not in tag.replace("passwordrules=", "")
    assert 'id="authResetPasswordRule" data-i18n="password.rule"' in html
    assert 'id="authResetPasswordAssist"' in html
    assert re.search(r'<div class="auth-field hidden" id="authResetField">', html)


def test_the_back_button_comes_before_the_main_action() -> None:
    html = fe.index()
    row = re.search(r'<div class="auth-actions">((?:(?!</div>).)*id="signInBtn".*?)</div>', html, re.S).group(1)
    assert row.index('id="authBackBtn"') < row.index('id="signInBtn"')
    back = re.search(r'<button[^>]*id="authBackBtn"[^>]*>', row).group(0)
    assert 'type="button"' in back and re.search(r'class="auth-btn hidden"', back)


def test_the_link_is_read_before_the_deep_links() -> None:
    boot = fe.function_body(fe.app_js(), "async function bootstrap(", "\n}\n")
    check = boot.index("await checkAuth();")
    invite = boot.index("consumeInviteParam();")
    reset = boot.index("consumeResetFragment();")
    deep = boot.index('if (hash === "#desk" || hash === "#login")')
    week = boot.index("await loadPublicWeek(")
    assert check < invite < reset < deep < week


def test_a_reset_fragment_is_no_publication() -> None:
    body = fe.function_body(fe.app_js(), "function isReservedHash(", "\n}\n") + "\n}\n"
    script = body + (
        "console.log(JSON.stringify(['#reset=abc.def', '#RESET=x', '#auth=ok', '#desk', '#post-42', '#digest']"
        ".map((hash) => isReservedHash(hash))));"
    )
    assert json.loads(fe.run_node(script)) == [True, True, True, True, False, False]


def test_hashchange_takes_the_secret_raw() -> None:
    script = fe.app_js()
    handler = script[script.index('window.addEventListener("hashchange"') :]
    handler = handler[: handler.index("});")]
    assert "RESET_FRAGMENT_PREFIX.test(location.hash" in handler
    assert handler.index("consumeResetFragment(location.hash)") < handler.index(".toLowerCase()")


def test_the_session_says_whether_recovery_is_on() -> None:
    script = fe.app_js()
    check = fe.function_body(script, "async function checkAuth(", "\n}\n")
    assert "passwordResetAvailable = session.password_reset === true;" in check
    refresh = fe.function_body(script, "function refreshForgotPasswordButton(", "\n}\n")
    assert 'forgotPasswordBtn.classList.toggle("hidden", !passwordResetAvailable)' in refresh
    # Not for the administrator, whose way back is the operator's command.
    assert "isAdmin" in refresh and "securityForgotHint" in refresh
    assert "refreshForgotPasswordButton();" in fe.function_body(script, "function refreshAuthUi(", "\n}\n")


def test_the_request_step_holds_an_address_and_gives_the_login_back() -> None:
    body = fe.function_body(_recovery(), "function setForgotMode(", "\n}\n")
    assert "loginInput.maxLength = active ? FIELD_LIMITS.email : FIELD_LIMITS.login;" in body
    assert 'setI18nText(loginLabel, active ? "auth.forgotIdentifier" : "auth.login");' in body


def test_recovery_decides_by_status_and_code_never_by_the_detail() -> None:
    section = _recovery()
    assert "error.message ===" not in section
    assert "detail ===" not in section
    for status in ("401", "410", "429", "404"):
        assert f"error.status === {status}" in section, status


# A document small enough for the recovery section: every element it touches,
# a class list, attributes, `closest` for the two fields it hides whole.
RECOVERY_HARNESS = r"""
const calls = { replaced: [], fetched: [], checked: 0, opened: 0, focused: [], intervals: 0 };
class FakeClassList {
  constructor(names) { this.set = new Set(names || []); }
  add(name) { this.set.add(name); }
  remove(name) { this.set.delete(name); }
  contains(name) { return this.set.has(name); }
  toggle(name, force) { const on = force === undefined ? !this.set.has(name) : Boolean(force); if (on) this.set.add(name); else this.set.delete(name); return on; }
}
function node(id, hidden = false) {
  const element = {
    id, value: "", required: false, readOnly: false, maxLength: 64, disabled: false, textContent: "",
    attributes: {}, classList: new FakeClassList(hidden ? ["hidden"] : []), field: null,
    setAttribute(name, value) { this.attributes[name] = String(value); },
    getAttribute(name) { return this.attributes[name] === undefined ? null : this.attributes[name]; },
    closest() { return this.field; },
    focus() { calls.focused.push(this.id); },
  };
  return element;
}
const loginInput = node("loginInput"); loginInput.field = node("loginField"); loginInput.required = true;
const passwordInput = node("passwordInput"); passwordInput.field = node("passwordField"); passwordInput.required = true;
const loginLabel = node("loginLabel");
const authRegisterEmailField = node("authRegisterEmailField", true);
const authInviteField = node("authInviteField", true);
const authConsentField = node("authConsentField", true);
const authCodeField = node("authCodeField", true);
const authResetField = node("authResetField", true);
const authResetPassword = node("authResetPassword");
const authCodeHint = node("authCodeHint", true);
const authDialogTitle = node("authDialogTitle");
const signInBtn = node("signInBtn");
const toggleRegisterBtn = node("toggleRegisterBtn");
const authBackBtn = node("authBackBtn", true);
const forgotPasswordBtn = node("forgotPasswordBtn", true);
const securityForgotHint = node("securityForgotHint", true);
const authForm = node("authForm");
const authDialog = { open: false, showModal() { this.open = true; calls.opened += 1; } };
const FIELD_LIMITS = { login: 64, email: 320 };
let passwordResetAvailable = true, hasAccount = false, isAdmin = false;
let forgotMode = false, pendingReset = null, forgotCooldownUntil = 0, forgotCooldownTimer = null;
let registerMode = false, pendingInvite = null;
const resetPasswordAssist = null;
function t(key, params) { return params ? `${key}:${JSON.stringify(params)}` : key; }
function clearFieldErrors() {}
function refreshYandexSignInButton() {}
function setRegisterMode(active) { registerMode = active; }
function resetLoginCodeStep() {}
function setInviteStep() {}
async function checkAuth() { calls.checked += 1; }
globalThis.setInterval = () => { calls.intervals += 1; return 1; };
globalThis.clearInterval = () => {};
globalThis.window = {
  location: { pathname: "/", search: "?week=2026-09-14", hash: "" },
  history: { replaceState(state, title, url) { calls.replaced.push(url); } },
};
const responses = [];
async function apiFetch(url, options) {
  calls.fetched.push([url, JSON.parse(options.body)]);
  const next = responses.shift();
  if (next instanceof Error) throw next;
  return next;
}
function refused(status) { const error = new Error("refused " + status); error.status = status; error.code = ""; return error; }
function state() {
  return {
    forgotMode, pendingReset,
    title: authDialogTitle.getAttribute("data-i18n"),
    submit: signInBtn.getAttribute("data-i18n"),
    submitText: signInBtn.textContent,
    disabled: signInBtn.disabled,
    hint: authCodeHint.textContent,
    hintShown: !authCodeHint.classList.contains("hidden"),
    loginShown: !loginInput.field.classList.contains("hidden"),
    passwordShown: !passwordInput.field.classList.contains("hidden"),
    resetShown: !authResetField.classList.contains("hidden"),
    backShown: !authBackBtn.classList.contains("hidden"),
    loginMax: loginInput.maxLength,
    login: loginInput.value,
  };
}
"""

LINK = f"{CHALLENGE_ID}.{SECRET}"


def _recovery_run(body: str) -> dict:
    return json.loads(fe.run_node(RECOVERY_HARNESS + _recovery() + "\n(async () => {\n" + body + "\n})();\n"))


def test_the_link_opens_the_new_password_step_and_leaves_memory() -> None:
    out = _recovery_run(
        f"window.__passwordResetFragment = {json.dumps(LINK)};\n"
        "const opened = consumeResetFragment();\n"
        "console.log(JSON.stringify({ opened, left: window.__passwordResetFragment === undefined, state: state(), calls }));"
    )
    assert out["opened"] is True and out["left"] is True
    assert out["state"]["pendingReset"] == {"challengeId": CHALLENGE_ID, "token": SECRET}
    assert out["state"]["title"] == "auth.resetTitle" and out["state"]["submit"] == "auth.resetSubmit"
    assert out["state"]["resetShown"] and out["state"]["backShown"]
    assert not out["state"]["loginShown"] and not out["state"]["passwordShown"]
    assert out["calls"]["opened"] == 1 and out["calls"]["focused"][-1] == "authResetPassword"
    # The `<head>` script already rewrote the address.
    assert out["calls"]["replaced"] == []


def test_a_malformed_link_leads_to_the_request_step() -> None:
    out = _recovery_run(
        "window.__passwordResetFragment = 'not-a-link';\n"
        "const opened = consumeResetFragment();\n"
        "console.log(JSON.stringify({ opened, state: state() }));"
    )
    assert out["opened"] is False
    assert out["state"]["pendingReset"] is None and out["state"]["forgotMode"] is True
    assert out["state"]["hint"] == "auth.resetLinkInvalid" and out["state"]["hintShown"]


def test_a_link_followed_while_the_page_is_open_keeps_its_case() -> None:
    out = _recovery_run(
        f"consumeResetFragment({json.dumps('#RESET=' + LINK)});\n"
        "console.log(JSON.stringify({ state: state(), calls }));"
    )
    assert out["state"]["pendingReset"] == {"challengeId": CHALLENGE_ID, "token": SECRET}
    assert out["calls"]["replaced"] == ["/?week=2026-09-14"]


def test_the_request_says_one_thing_for_every_answer_and_waits_a_minute() -> None:
    out = _recovery_run(
        "setForgotMode(true);\n"
        "const shown = state();\n"
        "loginInput.value = '  someone@example.test ';\n"
        "responses.push({ status: 'accepted', expires_in_minutes: 30 });\n"
        "await submitForgot();\n"
        "refreshForgotCooldown();\n"
        "const first = state();\n"
        "loginInput.value = 'nobody';\n"
        "responses.push({ status: 'accepted', expires_in_minutes: 30 });\n"
        "await submitForgot();\n"
        "const second = state();\n"
        "console.log(JSON.stringify({ shown, first, second, calls }));"
    )
    assert out["shown"]["title"] == "auth.forgotTitle" and out["shown"]["loginMax"] == 320
    assert out["shown"]["hint"] == "auth.forgotHint" and not out["shown"]["passwordShown"]
    assert out["calls"]["fetched"][0] == ["/api/auth/password/forgot", {"identifier": "someone@example.test"}]
    assert out["first"]["hint"] == 'auth.forgotSent:{"minutes":30}'
    assert out["first"]["hint"] == out["second"]["hint"]
    assert out["first"]["disabled"] is True
    assert out["first"]["submitText"] == 'auth.forgotResendIn:{"seconds":60}'
    assert out["calls"]["intervals"] == 1


def test_leaving_the_request_step_gives_the_login_field_back() -> None:
    out = _recovery_run(
        "setForgotMode(true);\n"
        "returnToSignIn();\n"
        "console.log(JSON.stringify(state()));"
    )
    assert out["forgotMode"] is False and out["loginMax"] == 64
    assert out["title"] == "auth.title" and out["submit"] == "auth.submit"
    assert out["passwordShown"] and not out["backShown"] and not out["hintShown"]


def test_a_saved_password_returns_to_sign_in_with_the_login() -> None:
    out = _recovery_run(
        f"consumeResetFragment({json.dumps('#reset=' + LINK)});\n"
        "authResetPassword.value = 'лодка облако пружина вечер';\n"
        "responses.push({ ok: true, login: 'editor.one' });\n"
        "await submitReset();\n"
        "console.log(JSON.stringify({ state: state(), calls, typed: authResetPassword.value }));"
    )
    fetched = out["calls"]["fetched"][0]
    assert fetched[0] == "/api/auth/password/reset"
    assert fetched[1] == {"challenge_id": CHALLENGE_ID, "token": SECRET, "new_password": "лодка облако пружина вечер"}
    state = out["state"]
    assert state["pendingReset"] is None and state["forgotMode"] is False
    assert state["login"] == "editor.one" and state["title"] == "auth.title"
    assert state["hint"] == "auth.resetDone" and state["hintShown"]
    assert out["typed"] == "" and out["calls"]["checked"] == 1


@pytest.mark.parametrize("status", [401, 410, 429])
def test_a_dead_link_asks_for_a_new_one(status: int) -> None:
    out = _recovery_run(
        f"consumeResetFragment({json.dumps('#reset=' + LINK)});\n"
        f"failReset(refused({status}));\n"
        "console.log(JSON.stringify(state()));"
    )
    assert out["pendingReset"] is None and out["forgotMode"] is True
    assert out["hint"] == "auth.resetLinkInvalid"


def test_a_switched_off_reset_says_so() -> None:
    out = _recovery_run(
        f"consumeResetFragment({json.dumps('#reset=' + LINK)});\n"
        "failReset(refused(404));\n"
        "console.log(JSON.stringify(state()));"
    )
    assert out["pendingReset"] is None and out["forgotMode"] is False
    assert out["hint"] == "auth.forgotUnavailable" and out["hintShown"]


def test_a_refused_new_password_keeps_the_link() -> None:
    script = fe.app_js()
    field = fe.function_body(script, "function passwordRefusalField(", "\n}\n")
    assert field.index("if (pendingReset) return authResetPassword;") < field.index("registerMode")
    handler = script[script.index('authForm.addEventListener("submit"') :]
    handler = handler[: handler.index("accessRequestBtn.addEventListener(")]
    catch = handler[handler.index("} catch (error) {") :]
    assert catch.index("passwordRefusalField(error)") < catch.index("failReset(error)") < catch.index("failForgot(error)")
    body = handler[: handler.index("} catch (error) {")]
    assert body.index("await submitReset();") < body.index("await submitForgot();") < body.index("const acceptedInvite")
    check = fe.function_body(script, "function checkAuthForm(", "\n}\n")
    assert "checkNewPassword(authResetPassword.value" in check
