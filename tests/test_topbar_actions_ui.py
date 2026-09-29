"""The visitor's two doors in the top bar (`presale-header-and-max-examples-v1`, OR-10).

«Оставить заявку» lived on the offer page only, and registration on the
platform hid behind «Вход для редакции» at the foot of the showcase, a week of
posts away (owner, 2026-09-30). Both stand in the top bar now, like «Для
бизнеса»: on the showcase «Регистрация» opens the sign-in dialog on its
registration step and «Оставить заявку» the offer page with its form; on the
offer page the same two doors, the second one tonal because the hero carries
the page's filled action. These tests keep the markup, the words, the layout
rules and the behaviour the guide (§7.13) describes.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from tests import _frontend as fe

sys.path.insert(0, str(fe.ROOT / "scripts"))
from build_frontend import LANDING_DICTIONARY, LANDING_PAGE, build_frontend, load_dictionary  # noqa: E402

STATIC = fe.ROOT / "app" / "static"
LANDING = STATIC / LANDING_PAGE


def _showcase_bar(html: str) -> str:
    return html[html.index('<header class="topbar">') : html.index("</header>")]


def _landing() -> str:
    return LANDING.read_text(encoding="utf-8")


# --- the showcase ----------------------------------------------------------------


def test_the_showcase_bar_carries_the_two_doors_after_the_way_to_the_offer(tmp_path: Path) -> None:
    """Registration first, the application last -- the main action of a row
    stands last (guide §7.1) -- between «Для бизнеса» and the language. The
    visible words are the names: no `aria-label` over them (WCAG 2.5.3)."""

    bar = _showcase_bar(fe.index())
    group = re.search(r'<div class="topbar-actions" id="topbarActions">(.*?)</div>', bar, re.S)
    assert group, "the doors are one group of the bar"
    tags = re.findall(r"<(?:a|button) [^>]*>", group.group(1))
    assert tags == [
        '<button class="md-btn md-btn--outlined topbar-action" id="topbarRegisterBtn" type="button"'
        ' aria-haspopup="dialog" aria-controls="authDialog" data-i18n="nav.register">',
        '<a class="md-btn md-btn--filled topbar-action" id="topbarLeadLink" href="/business/#lead"'
        ' data-localized-href hidden data-i18n="nav.lead">',
    ], tags
    assert bar.index('id="topbarBusinessLink"') < group.start() < bar.index('id="langSwitch"')
    assert 'data-i18n="nav.register">Регистрация</button>' in group.group(1)
    assert 'data-i18n="nav.lead">Оставить заявку</a>' in group.group(1)
    assert all("aria-label" not in tag for tag in tags)

    build_frontend("https://api.example.test", tmp_path)
    english = _showcase_bar((tmp_path / "en/index.html").read_text(encoding="utf-8"))
    assert 'data-i18n="nav.register">Sign up</button>' in english
    assert (
        '<a class="md-btn md-btn--filled topbar-action" id="topbarLeadLink" href="/en/business/#lead"'
        ' data-localized-href hidden data-i18n="nav.lead">Get in touch</a>'
    ) in english


def test_a_door_is_named_as_what_it_opens() -> None:
    """The visitor sees on the spot what they clicked: «Оставить заявку» opens
    the dialog of that title, on both pages and in both languages."""

    for language in ("ru", "en"):
        showcase = load_dictionary(language)
        landing = load_dictionary(language, STATIC / LANDING_DICTIONARY)
        assert showcase["nav.lead"] == landing["landing.nav.lead"] == landing["landing.form.titleOther"], language
        assert showcase["nav.register"] == landing["landing.nav.register"], language
    assert load_dictionary("ru")["nav.register"] == load_dictionary("ru")["auth.registerTitle"] == "Регистрация"


def test_the_doors_are_44px_a_closed_one_is_not_drawn_and_the_console_has_none() -> None:
    styles = fe.styles()
    rule = re.search(r"^\.topbar-action \{([^}]*)\}", styles, re.M)
    assert rule and "min-height: 44px" in rule.group(1), "44 px whole, like every target of the public pages"
    # `styles.css` has no global rule for `[hidden]`, and the author `display`
    # of `.md-btn` and of the group beats the attribute.
    hidden = re.search(r"([^{}]*\.topbar-actions\[hidden\][^{}]*)\{([^{}]*)\}", styles)
    assert hidden and ".topbar-action[hidden]" in hidden.group(1)
    assert re.search(r"display:\s*none", hidden.group(2))
    assert re.search(r"\.topbar\.is-moderator \.topbar-actions\s*\{\s*display:\s*none", styles)
    # Up to 1100 px the doors stand in the first row with «Для бизнеса»; on a
    # phone they take a row of their own, the whole width, and a label is
    # never cut.
    tablet = styles[styles.index("@media (max-width: 1100px)") :]
    assert ".topbar .topbar-actions { grid-area: 1 / 3; }" in tablet[: tablet.index("\n}\n")]
    phone = styles[styles.rindex("@media (max-width: 680px)") :]
    phone = phone[: phone.index("\n}\n")]
    assert ".topbar .topbar-actions { grid-row: 3; grid-column: 1 / -1; }" in phone
    assert re.search(r"\.topbar-action \{[^}]*min-width: max-content", phone)


def test_registration_is_offered_to_a_reader_without_an_account_and_an_empty_group_is_hidden() -> None:
    script = fe.app_js()
    body = fe.function_body(script, "function refreshTopbarActions()", "// Each door is a Metrika goal")
    case = (
        "let hasAccount = false;\n"
        "const topbarRegisterBtn = { hidden: false };\n"
        "const topbarLeadLink = { hidden: true };\n"
        "const topbarActions = { hidden: false };\n"
        + body
        + """
const seen = [];
const state = () => [topbarRegisterBtn.hidden, topbarLeadLink.hidden, topbarActions.hidden];
refreshTopbarActions(); seen.push(state());
hasAccount = true; refreshTopbarActions(); seen.push(state());
topbarLeadLink.hidden = false; refreshTopbarActions(); seen.push(state());
hasAccount = false; refreshTopbarActions(); seen.push(state());
console.log(JSON.stringify(seen));
"""
    )
    assert json.loads(fe.run_node(case)) == [
        [False, True, False],  # a visitor, the offer off: registration alone
        [True, True, True],  # an account, the offer off: nothing to show, no empty cell
        [True, False, False],  # an account, the offer on: the application alone
        [False, False, False],  # a visitor, the offer on: both doors
    ]
    refresh = fe.function_body(script, "function refreshAuthUi()", "// --- owner scope ---")
    assert "refreshTopbarActions();" in refresh
    landing = fe.function_body(script, "function applyLandingState(state)", "function refreshTopbarActions()")
    assert "[topbarBusinessLink, topbarLeadLink, footerBusinessLink]" in landing
    assert "refreshTopbarActions();" in landing


REGISTER_HARNESS = r"""
const calls = { opened: 0, focused: [], modes: [] };
let hasAccount = false, isModeratorAuthorized = false;
let registerMode = false, pendingRegistration = null, pendingInvite = null, pendingReset = null, forgotMode = false;
const passwordField = { classList: { remove() {} } };
const loginInput = { id: "loginInput", readOnly: true, focus() { calls.focused.push(this.id); } };
const passwordInput = { required: false, closest() { return passwordField; } };
const authCodeInput = { id: "authCodeInput", focus() { calls.focused.push(this.id); } };
const authDialog = { open: false, showModal() { this.open = true; calls.opened += 1; } };
function resetLoginCodeStep() {}
function setRegisterMode(active) { registerMode = active; pendingRegistration = null; calls.modes.push(active); }
"""


def test_the_register_door_opens_the_dialog_on_its_registration_step() -> None:
    """«Регистрация» opens the dialog on registration and returns to one left
    half-way; the sign-in doors -- the footer, `#login`, an expired session --
    always sign in, even after «Регистрация» left the dialog on registration.
    An account holder has nothing to register; an invitation keeps its step."""

    script = fe.app_js()
    opener = fe.function_body(script, "function openAuthDialog()", "function closeAuthDialog()")
    modes = fe.function_body(script, "// The dialog's two modes and who switches them", "async function submitRegistration()")
    case = (
        REGISTER_HARNESS
        + opener
        + modes
        + """
const out = {};
openRegisterDialog();
out.visitor = { open: authDialog.open, registerMode, focused: calls.focused.at(-1), readOnly: loginInput.readOnly };
openAuthDialog();
out.signIn = { open: authDialog.open, registerMode };
authDialog.open = false; registerMode = true; pendingRegistration = { challenge_id: "c" };
const switches = calls.modes.length;
openRegisterDialog();
out.pending = { registerMode, kept: pendingRegistration !== null, switched: calls.modes.length !== switches, focused: calls.focused.at(-1) };
authDialog.open = false; registerMode = false; pendingRegistration = null; hasAccount = true;
const opened = calls.opened;
openRegisterDialog();
out.account = { opened: calls.opened - opened, registerMode };
hasAccount = false; pendingInvite = "challenge";
openRegisterDialog();
out.invite = { open: authDialog.open, registerMode };
console.log(JSON.stringify(out));
"""
    )
    out = json.loads(fe.run_node(case))
    assert out["visitor"] == {"open": True, "registerMode": True, "focused": "loginInput", "readOnly": False}
    assert out["signIn"] == {"open": True, "registerMode": False}
    assert out["pending"] == {"registerMode": True, "kept": True, "switched": False, "focused": "authCodeInput"}
    assert out["account"] == {"opened": 0, "registerMode": False}
    assert out["invite"] == {"open": True, "registerMode": False}
    # The toggle inside the dialog switches through the same function.
    assert 'toggleRegisterBtn.addEventListener("click", () => switchRegisterMode(!registerMode));' in script
    assert 'topbarRegisterBtn.addEventListener("click", openRegisterDialog);' in script


def test_the_register_address_opens_the_registration_step() -> None:
    """`/#register` is where «Регистрация» of the offer page leads: reserved,
    so the feed never looks for a publication by that name, and opened both on
    load and on a change of the fragment."""

    script = fe.app_js()
    reserved = fe.function_body(script, "function isReservedHash(", "\n}\n") + "\n}\n"
    case = reserved + (
        "console.log(JSON.stringify(['#register', '#REGISTER', '#login', '#post-7', '#digest']"
        ".map((hash) => isReservedHash(hash))));"
    )
    assert json.loads(fe.run_node(case)) == [True, True, True, False, False]
    boot = fe.function_body(script, "async function bootstrap(", "\n}\n")
    login = boot.index('if (hash === "#desk" || hash === "#login") openAuthDialog();')
    register = boot.index('if (hash === "#register") openRegisterDialog();')
    assert login < register < boot.index("await loadPublicWeek(")
    handler = script[script.index('window.addEventListener("hashchange"') :]
    handler = handler[: handler.index("});")]
    assert 'if (hash === "#register") {' in handler
    assert handler.index("openRegisterDialog();") < handler.index("applyPublicDeepLink();")


def test_each_door_is_a_metrika_goal() -> None:
    """Next to `business_nav_click`: the funnel shows which door a visitor took.
    Without the counter -- a blocker -- a click is silence, not an error."""

    script = fe.app_js()
    goal = fe.function_body(script, "const METRIKA_ID = ", "function trackBusinessLinks()")
    track = fe.function_body(script, "function trackTopbarActions()", "adminLandingSwitch.addEventListener")
    assert "trackTopbarActions();" in fe.function_body(script, "async function bootstrap(", "\n}\n")
    case = (
        "function link() { const handlers = []; return { handlers, addEventListener: (type, fn) => handlers.push([type, fn]) }; }\n"
        "const topbarLeadLink = link();\n"
        "const topbarRegisterBtn = link();\n"
        "const calls = [];\n"
        "globalThis.ym = (...args) => calls.push(args);\n"
        + goal
        + track
        + """
trackTopbarActions();
for (const [type, fn] of topbarLeadLink.handlers) if (type === "click") fn();
for (const [type, fn] of topbarRegisterBtn.handlers) if (type === "click") fn();
delete globalThis.ym;
for (const [type, fn] of topbarRegisterBtn.handlers) if (type === "click") fn();
console.log(JSON.stringify(calls));
"""
    )
    assert json.loads(fe.run_node(case)) == [
        [112013823, "reachGoal", "lead_nav_click", {"placement": "header"}],
        [112013823, "reachGoal", "register_nav_click", {"placement": "header"}],
    ]


# --- the offer page ------------------------------------------------------------


def test_the_offer_page_bar_carries_the_same_doors_the_application_tonal(tmp_path: Path) -> None:
    """The hero and the pilot block carry the page's filled action, and the bar
    is sticky on a wide screen, in view with both: its application door is
    tonal, and the page has no filled `md-btn` at all."""

    html = _landing()
    bar = html[html.index('<header class="topbar">') : html.index("</header>")]
    group = re.search(r'<div class="topbar-actions">(.*?)</div>', bar, re.S)
    assert group, "the doors are one group of the bar"
    assert re.findall(r"<a [^>]*>", group.group(1)) == [
        '<a class="md-btn md-btn--outlined topbar-action" id="topbarRegisterLink" href="/#register"'
        ' data-localized-href data-i18n="landing.nav.register">',
        '<a class="md-btn md-btn--tonal topbar-action" href="#lead" data-lead-open="other"'
        ' data-i18n="landing.nav.lead">',
    ]
    assert bar.index('class="chip"') < group.start() < bar.index('class="lang-switch"')
    assert "md-btn--filled" not in html

    build_frontend("https://api.example.test", tmp_path)
    english = (tmp_path / "en" / LANDING_PAGE).read_text(encoding="utf-8")
    assert 'id="topbarRegisterLink" href="/en/#register" data-localized-href data-i18n="landing.nav.register">Sign up</a>' in english
    assert 'data-lead-open="other" data-i18n="landing.nav.lead">Get in touch</a>' in english


def test_the_offer_page_counts_where_a_door_stands() -> None:
    """`lead_cta_click` carries `placement`: the top bar, or the section the
    button closes -- so the funnel tells the bar's door from the hero's."""

    script = (STATIC / "landing.js").read_text(encoding="utf-8")
    placement = fe.function_body(script, "  function placementOf(node)", "  function show(node)")
    case = placement + """
function node(topbar, sectionId) {
  return { closest(selector) {
    if (selector === ".topbar") return topbar ? {} : null;
    if (selector === "section[id]") return sectionId ? { id: sectionId } : null;
    return null;
  } };
}
console.log(JSON.stringify([
  placementOf(node(true, null)), placementOf(node(false, "hero")), placementOf(node(false, "plans")),
  placementOf(node(false, "lead")), placementOf(node(false, null)), placementOf({}), placementOf(null),
]));
"""
    assert json.loads(fe.run_node(case)) == ["header", "hero", "plans", "lead", "page", "page", "page"]
    assert 'goal("lead_cta_click", { placement: placementOf(button) });' in script
    assert 'goal("register_nav_click", { placement: "header" });' in script
    # Each door of the page stands where `placementOf` looks for it.
    html = _landing()
    for section, interest in (("hero", "other"), ("plans", "pilot"), ("lead", "pilot")):
        start = html.index(f'id="{section}"')
        block = html[start : html.index("</section>", start)]
        assert f'data-lead-open="{interest}"' in block, section


def test_the_offer_page_bar_takes_the_showcases_shadow_and_the_form_opens_over_the_top() -> None:
    """Sticky with the doors in it, the bar takes the showcase's shadow once
    the page scrolls under it. `/business/#lead` -- «Оставить заявку» of the
    showcase -- opens the form over the offer's first screen, not over the foot
    the anchor scrolled to."""

    script = (STATIC / "landing.js").read_text(encoding="utf-8")
    shadow = fe.function_body(script, "  function setupTopBarShadow()", "  function setupHeaderGoals()")
    assert '"is-scrolled"' in shadow and "window.scrollY > 4" in shadow
    start = fe.function_body(script, "  function start()", "  if (document.readyState")
    assert "setupTopBarShadow();" in start and "setupHeaderGoals();" in start
    lead = start[start.index('window.location.hash === "#lead"') :]
    assert lead.index("window.scrollTo(0, 0);") < lead.index('dialog.open("other", null);')
    styles = fe.styles()
    assert re.search(r"\.topbar\.is-scrolled \{[^}]*box-shadow: var\(--md-sys-elevation-2\)", styles)
