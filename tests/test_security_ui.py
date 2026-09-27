from __future__ import annotations

import json
import re

from fastapi.testclient import TestClient

from app.moderation_api import build_app
from app.security_audit import EVENT_TYPES
from tests import _frontend as fe

# Labels the access tab composes in JavaScript. Every one has to exist in both
# dictionaries, or a reader switching language is left with the other one's text.
SECURITY_KEYS = (
    "nav.tabSecurity",
    "security.sessionsTitle",
    "security.accountTitle",
    "security.eventsTitle",
    "security.sessionCurrent",
    "security.sessionRevoke",
    "security.sessionRevokeSelf",
    "security.revokeOthers",
    "security.filterType",
    "security.filterOutcome",
    "security.filterScope",
    "security.scopeSelf",
    "security.scopeAll",
    "security.eventsEmpty",
    "security.more",
    "outcome.success",
    "outcome.failure",
    "outcome.denied",
    "method.password",
    "method.api_token",
    "event.login_succeeded",
    "event.login_failed",
    "event.login_throttled",
    "event.logout",
    "event.session_revoked",
    "event.access_denied",
    "security.sessionsScopeSelf",
    "security.sessionsScopeAll",
    "adminSessions.title",
    "adminSessions.empty",
    "adminSessions.count",
    "adminSessions.filterStatus",
    "adminSessions.filterAccount",
    "adminSessions.filterFrom",
    "adminSessions.filterTo",
    "adminSessions.filterHint",
    "adminSessions.reset",
    "adminSessions.allAccounts",
    "adminSessions.expires",
    "adminSessions.revokedAt",
    "adminSessions.revokedBy",
    "adminSessions.revoked",
    "sessionStatus.any",
    "sessionStatus.active",
    "sessionStatus.revoked",
    "sessionStatus.expired",
    "revokeReason.admin_revoked",
    "revokeReason.email_unverified",
    "admin.grant",
    "admin.decline",
    "admin.granted",
    "admin.revokeModerator",
    "admin.revoked",
    "admin.confirmRevokeModerator",
    "admin.actionFor",
    "admin.accountsCount",
    "admin.unverifiedNote",
    "admin.unverifiedDisabledNote",
    # Password recovery (`moderator-password-recovery-v1`).
    "security.forgotCurrent",
    "auth.forgot",
    "auth.forgotTitle",
    "auth.forgotIdentifier",
    "auth.forgotHint",
    "auth.forgotSubmit",
    "auth.forgotSent",
    "auth.forgotResendIn",
    "auth.forgotThrottled",
    "auth.forgotUnavailable",
    "auth.forgotFailed",
    "auth.backToSignIn",
    "auth.resetTitle",
    "auth.resetPassword",
    "auth.resetHint",
    "auth.resetSubmit",
    "auth.resetDone",
    "auth.resetLinkInvalid",
    "auth.resetFailed",
)


def _page(settings, service) -> str:
    """The document as the browser sees it, after checking the API serves the file as is.

    The markup assertions below hold on the served text; the script ones hold
    on `app.js`, which the browser loads next -- `fe.document()` splices it
    back so both read from one string. The stylesheet is `fe.styles()`.
    """

    served = TestClient(build_app(settings=settings, service=service)).get("/").text
    assert served.replace("\r\n", "\n") == fe.index()
    return fe.document()


def test_the_access_tab_ships_and_starts_hidden(settings, service) -> None:
    page = _page(settings, service)

    assert 'id="tab-security" data-tab="security"' in page
    # `account-tab`, not `restricted`: this tab belongs to anyone who is signed
    # in, including a registered guest who has no editorial rights yet and needs
    # somewhere to manage their password and request access.
    assert 'class="tab account-tab hidden" id="tab-security"' in page
    assert 'id="security" class="panel grid-main"' in page
    assert 'accountTabs.forEach' in page


def test_the_access_tab_carries_its_controls(settings, service) -> None:
    page = _page(settings, service)

    for element_id in (
        "securitySessions",
        "securityAccount",
        "securityEvents",
        "securityEventTypeSelect",
        "securityOutcomeSelect",
        "securityScopeSelect",
        "securityEventsMoreBtn",
        "revokeOtherSessionsBtn",
    ):
        assert f'id="{element_id}"' in page, element_id


def test_the_scope_filter_is_reserved_for_administrators(settings, service) -> None:
    page = _page(settings, service)

    # The server refuses `scope=all` to a moderator; the console must not offer a
    # control that can only produce an error.
    assert 'class="publish-time-unit admin-only hidden" id="securityScopeField"' in page
    assert "adminOnlyNodes.forEach" in page


def test_both_roles_open_the_console(settings, service) -> None:
    page = _page(settings, service)

    # An administrator holds every moderator permission. Gating the console on
    # the literal string "moderator" would lock the bootstrap account out of it.
    assert 'hasAccount && (session.role === "moderator" || session.role === "admin")' in page
    assert 'isAdmin = hasAccount && session.role === "admin"' in page
    # A registered guest is signed in but holds no editorial rights, so the two
    # flags cannot be the same one.
    assert "hasAccount = session.authenticated === true;" in page


def test_journal_timestamps_are_read_as_utc(settings, service) -> None:
    page = _page(settings, service)

    # The service stores naive UTC. Reading it as local time would mis-date every
    # entry by the reader's offset, which matters most in a security log.
    assert "function formatUtcStamp(" in page
    assert "formatUtcStamp(item.created_at)" in page


def test_a_language_switch_redraws_the_access_tab(settings, service) -> None:
    page = _page(settings, service)

    # Trap T9 from the publish-time change: labels built in JS keep the previous
    # language until something re-renders them.
    rerender = page[page.index("function rerenderForLanguage()") :][:2000]
    assert "fillSecurityFilters();" in rerender
    assert "renderSecuritySessions();" in rerender
    assert "renderSecurityEvents();" in rerender
    assert "renderAdminSessions();" in rerender


def test_every_new_label_exists_in_both_dictionaries() -> None:
    page = fe.document()
    ru_block = page[page.index("      ru: {") : page.index("      en: {")]
    en_block = page[page.index("      en: {") :]
    en_block = en_block[: en_block.index("\n      },")]

    ru_keys = set(re.findall(r'^\s{8}"([^"]+)":', ru_block, re.M))
    en_keys = set(re.findall(r'^\s{8}"([^"]+)":', en_block, re.M))

    missing_ru = [key for key in SECURITY_KEYS if key not in ru_keys]
    missing_en = [key for key in SECURITY_KEYS if key not in en_keys]
    assert missing_ru == []
    assert missing_en == []


def test_the_console_knows_every_event_type_the_server_writes(settings, service) -> None:
    """The filter list and the label dictionary must track `EVENT_TYPES`.

    They drifted once already: the second-factor and credential-change events
    were being recorded while the console could neither name them nor filter for
    them, so they rendered as raw identifiers.
    """

    page = _page(settings, service)
    array_body = page[page.index("const eventTypes = [") :]
    array_body = array_body[: array_body.index("]")]
    listed = set(re.findall(r'"([a-z0-9_]+)"', array_body))

    assert set(EVENT_TYPES) == listed

    page = fe.document()
    ru_block = page[page.index("      ru: {") : page.index("      en: {")]
    en_block = page[page.index("      en: {") :]
    en_block = en_block[: en_block.index("\n      },")]
    for event_type in EVENT_TYPES:
        assert f'"event.{event_type}"' in ru_block, event_type
        assert f'"event.{event_type}"' in en_block, event_type


def test_the_yandex_controls_ship(settings, service) -> None:
    page = _page(settings, service)

    assert 'id="yandexSignInBtn"' in page
    assert 'id="securityYandexLinkBtn"' in page
    assert 'id="securityYandexUnlinkBtn"' in page
    # Unlinking is a credential change, so it re-asks for the password.
    assert 'id="securityYandexPassword"' in page


def test_the_yandex_button_is_hidden_until_the_provider_is_configured(settings, service) -> None:
    page = _page(settings, service)

    # Drawn from the runtime config, which the static build must also emit --
    # otherwise the button never appears on the deployed frontend.
    assert "runtimeConfig.yandexLoginEnabled === true" in page
    assert "function refreshYandexSignInButton(" in page


def test_the_handshake_outcome_is_read_from_the_fragment(settings, service) -> None:
    page = _page(settings, service)

    # A fragment is never sent to a server, so the outcome stays out of the
    # reverse proxy's access log and out of any referrer header.
    assert "function consumeAuthFragment(" in page
    assert 'replace(/^#auth=/, "")' in page
    assert "window.history.replaceState" in page


def test_the_start_endpoint_is_navigated_to_not_fetched(settings, service) -> None:
    page = _page(settings, service)

    # `fetch` follows a redirect into an opaque response the page cannot act on,
    # so the endpoint returns a URL and the console drives the top-level window.
    assert "window.location.assign(data.authorize_url)" in page


def test_the_user_list_is_admin_only(settings, service) -> None:
    page = _page(settings, service)

    assert 'class="card admin-only hidden" id="securityAccountsCard"' in page
    assert 'id="adminInviteLogin"' in page
    assert 'id="adminInviteEmail"' in page
    assert 'id="adminInviteRole"' in page


def test_the_user_list_shares_the_sessions_column(settings, service) -> None:
    page = _page(settings, service)

    # The user list used to span both columns, which put it under a sidebar tall
    # enough to push it off the fold and made it wider than the card above it. It
    # is now a card in the same stack, so the two match in width and in behaviour.
    assert '<div class="security-column">' in page
    assert ".security-column {" in fe.styles()
    assert "#securityAccountsCard {" not in fe.styles()

    # The sidebar has to stay a direct child of the grid, or it loses its column.
    order = [
        page.index('<div class="security-column">'),
        page.index('data-i18n="security.sessionsTitle"'),
        page.index('id="securityAccountsCard"'),
        page.index('id="securitySessionsAdminCard"'),
        page.index('data-i18n="security.accountTitle"'),
    ]
    assert order == sorted(order)


def test_one_column_keeps_the_reader_own_card_next_to_their_sessions() -> None:
    # Flattened to one column the stack would otherwise push the account card --
    # email, second factor, password, journal -- below two administrative panels.
    assert ".security-column { display: contents; }" in fe.styles()
    assert "#security aside.card { order: 1; }" in fe.styles()


def test_the_session_history_is_admin_only(settings, service) -> None:
    page = _page(settings, service)

    assert 'class="card admin-only hidden" id="securitySessionsAdminCard"' in page
    assert 'class="security-filters admin-only hidden" id="securitySessionsScopeField"' in page
    for element_id in (
        "adminSessionStatusSelect",
        "adminSessionAccountSelect",
        "adminSessionFrom",
        "adminSessionTo",
        "adminSessionsMoreBtn",
        "adminSessionResetBtn",
        "adminSessions",
        "adminSessionsHint",
    ):
        assert f'id="{element_id}"' in page, element_id


def test_the_period_filter_is_sent_as_the_naive_utc_the_schema_stores(settings, service) -> None:
    page = _page(settings, service)

    # Every stamp in this tab is printed in the reader's own zone, so the bounds
    # they type are read in that zone and converted here -- unlike the publication
    # time, which is service local by contract and converted on the server.
    assert "function localInputToUtcIso(" in page
    assert 'toISOString().slice(0, 19)' in page
    assert 'type="datetime-local"' in page


def test_the_wider_listing_is_asked_of_the_administrative_route(settings, service) -> None:
    page = _page(settings, service)

    # Not a `scope` flag on the self-service route: the service refuses to widen
    # that one, so the console has to ask a different endpoint entirely.
    assert '"/api/admin/security/sessions?status=active&limit=200"' in page
    assert 'isAdmin && securitySessionsScopeSelect.value === "all"' in page


def test_the_console_no_longer_offers_the_administrator_role(settings, service) -> None:
    page = _page(settings, service)

    # `admin` follows ADMIN_EMAIL: the service answers 422 to granting it and 409
    # to taking it away, so both halves of the old toggle could only ever fail.
    # The guest/moderator toggle that replaced it sent the very request «Выдать
    # права модератора» sent, so the two buttons were one (OR-1); both are gone
    # with their dictionary lines.
    for key in ('"admin.makeAdmin"', '"admin.makeModerator"', '"admin.makeGuest"', '"admin.roleChanged"'):
        assert key not in page, key
    assert "function setAccountRole(" not in page
    assert "function grantAccess(" not in page
    assert _row_buttons([{"account_id": "acc-admin", "login": "chief", "role": "admin", "status": "active"}]) == [
        [{"text": "admin.disable", "cls": "btn", "aria": 'admin.actionFor:{"action":"admin.disable","login":"chief"}'},
         {"text": "admin.revokeSessions", "cls": "btn",
          "aria": 'admin.actionFor:{"action":"admin.revokeSessions","login":"chief"}'}],
    ]


# --- The row actions of «Пользователи» (`admin-rights-owner-overview-v1`, OR-1) ---


def _row_buttons(items: list[dict]) -> list[list[dict]]:
    """Render the user list under node and read back each row's buttons."""

    return _render_admin_list(
        items,
        """
console.log(JSON.stringify(adminAccounts.children.map((row) => row.actions.children.map((button) => ({
  text: button.textContent, cls: button.className, aria: button.attrs["aria-label"],
})))));
""",
    )


def _row_texts(items: list[dict]) -> list[dict]:
    """Render the user list under node and read back each row's badges and meta lines."""

    return _render_admin_list(
        items,
        "console.log(JSON.stringify(adminAccounts.children.map((row) => "
        "({ badges: row.badges, meta: row.meta.filter(Boolean) }))));\n",
    )


def _render_admin_list(items: list[dict], output: str) -> object:
    script = (
        "function makeNode(tag) {\n"
        "  return {\n"
        "    tag, children: [], attrs: {}, listeners: {}, className: '', textContent: '', value: '',\n"
        "    appendChild(child) { this.children.push(child); return child; },\n"
        "    append(...nodes) { this.children.push(...nodes); },\n"
        "    replaceChildren(...nodes) { this.children = nodes; },\n"
        "    setAttribute(name, value) { this.attrs[name] = String(value); },\n"
        "    addEventListener(type, handler) { this.listeners[type] = handler; },\n"
        "  };\n"
        "}\n"
        "globalThis.document = { createElement: makeNode };\n"
        "let isAdmin = true;\n"
        "let adminAccountRoles = ['moderator', 'guest'];\n"
        "const adminInviteRole = makeNode('select');\n"
        "const adminAccounts = makeNode('div');\n"
        "const adminAccountsHint = makeNode('p');\n"
        "let securityAccountData = { account_id: 'acc-admin' };\n"
        f"let adminAccountList = {json.dumps(items)};\n"
        "function t(key, params) { return params ? `${key}:${JSON.stringify(params)}` : key; }\n"
        "function formatUtcStamp(value) { return value || '-'; }\n"
        "function securityNotice() {}\n"
        "function securityRow(title, badges, meta, actions) { return { title, badges, meta, actions }; }\n"
        + fe.function_body(fe.script(), "function accountRoleActions(", "function renderAccessRequest(")
        + "\nrenderAdminAccounts();\n"
        + output
    )
    return json.loads(fe.run_node(script))


def _labels(rows: list[list[dict]]) -> list[list[str]]:
    return [[button["text"] for button in row] for row in rows]


def test_one_grant_and_one_revoke_per_row() -> None:
    """A guest gets one «Выдать права модератора» whatever brought them here, a
    moderator one «Снять права модератора», and the administrator neither."""

    rows = _row_buttons([
        {"account_id": "a1", "login": "guest.active", "role": "guest", "status": "active"},
        {"account_id": "a2", "login": "guest.invited", "role": "guest", "status": "invited"},
        {"account_id": "a3", "login": "guest.off", "role": "guest", "status": "disabled"},
        {"account_id": "a4", "login": "guest.asks", "role": "guest", "status": "active",
         "access_requested_at": "2026-09-26T10:00:00", "access_request_note": "please"},
        {"account_id": "a5", "login": "editor", "role": "moderator", "status": "active"},
        {"account_id": "a6", "login": "editor.off", "role": "moderator", "status": "disabled"},
    ])

    assert _labels(rows) == [
        ["admin.grant", "admin.disable", "admin.revokeSessions"],
        ["admin.grant", "admin.disable", "admin.revokeSessions", "admin.resend"],
        ["admin.grant", "admin.enable", "admin.revokeSessions"],
        ["admin.grant", "admin.decline", "admin.disable", "admin.revokeSessions"],
        ["admin.revokeModerator", "admin.disable", "admin.revokeSessions"],
        ["admin.revokeModerator", "admin.enable", "admin.revokeSessions"],
    ]
    # The grant confirms, so it is tonal: a list carries one per guest row, and
    # material-guide §1 p.1 allows one filled button in view (the filled one
    # below the list is «Пригласить»). Revoking and declining wear the accent
    # (§1 p.2), everything else stays outlined.
    assert rows[3][0]["cls"] == "btn tonal"
    assert rows[3][1]["cls"] == "btn reject"
    assert rows[4][0]["cls"] == "btn reject"
    assert rows[0][1]["cls"] == "btn"
    assert not [
        button for row in rows for button in row if "approve" in button["cls"].split()
    ], "no row of the list wears the filled style"
    # Every row carries identically labelled buttons, so the accessible name
    # says whose row a button acts on.
    assert rows[4][0]["aria"] == 'admin.actionFor:{"action":"admin.revokeModerator","login":"editor"}'
    assert rows[0][0]["aria"] == 'admin.actionFor:{"action":"admin.grant","login":"guest.active"}'


def test_an_unconfirmed_registration_is_offered_no_rights_and_a_disabled_one_is_offered_enabling() -> None:
    """The service refuses the grant with 409 `email_unverified`; a button that
    can only fail is not offered. «Включить» on a disabled one is: it returns
    the registration to `pending`, where the person can confirm the address
    again. Disabling stays: it grants nothing."""

    rows = _row_buttons([
        {"account_id": "p1", "login": "new.person", "role": "guest", "status": "pending",
         "self_registered_unverified": True},
        {"account_id": "p2", "login": "new.off", "role": "guest", "status": "disabled",
         "self_registered_unverified": True},
        # An invitee who never accepted is not one of these: the invitation
        # code confirms the address, so rights may be granted in advance.
        {"account_id": "p3", "login": "invitee.off", "role": "guest", "status": "disabled",
         "self_registered_unverified": False},
    ])

    assert _labels(rows) == [
        ["admin.disable", "admin.revokeSessions"],
        ["admin.enable", "admin.revokeSessions"],
        ["admin.grant", "admin.enable", "admin.revokeSessions"],
    ]


def test_an_unconfirmed_registration_says_what_comes_next() -> None:
    """A disabled, unconfirmed self-registration showed «гость · отключена»
    and «Завершить сессии» only; then a note promised enabling «после
    подтверждения адреса», which a disabled row can never reach. A pending
    row keeps that note; a disabled one says that after «Включить» the person
    can confirm the address again. Neutral meta lines, not red -- nothing
    failed."""

    rows = _row_texts([
        {"account_id": "p1", "login": "new.person", "role": "guest", "status": "pending",
         "self_registered_unverified": True},
        {"account_id": "p2", "login": "new.off", "role": "guest", "status": "disabled",
         "self_registered_unverified": True},
        {"account_id": "p3", "login": "invitee.off", "role": "guest", "status": "disabled",
         "self_registered_unverified": False},
        {"account_id": "p4", "login": "old.active", "role": "guest", "status": "active",
         "self_registered_unverified": True},
    ])

    for row in (rows[0], rows[3]):
        assert "admin.unverifiedNote" in row["meta"], row
        assert "admin.unverifiedDisabledNote" not in row["meta"], row
    assert "admin.unverifiedDisabledNote" in rows[1]["meta"]
    assert "admin.unverifiedNote" not in rows[1]["meta"]
    for row in rows[:2]:
        assert not [badge for badge in row["badges"] if badge.get("tone") == "failure" and "unverified" in badge["text"]]
    assert not {"admin.unverifiedNote", "admin.unverifiedDisabledNote"} & set(rows[2]["meta"])


def _rights_harness(confirmed: bool) -> str:
    return (
        "const calls = { fetches: [], toasts: [], confirms: [], reloads: 0, owners: 0 };\n"
        f"globalThis.window = {{ confirm: (text) => {{ calls.confirms.push(text); return {'true' if confirmed else 'false'}; }} }};\n"
        "function t(key, params) { return params ? `${key}:${JSON.stringify(params)}` : key; }\n"
        "function showToast(message, tone) { calls.toasts.push([message, tone]); }\n"
        "async function apiFetch(url, options) { calls.fetches.push([url, options.method, options.body]); return {}; }\n"
        "async function loadAdminAccounts() { calls.reloads += 1; return true; }\n"
        "async function loadSecuritySessions() {}\n"
        "let adminAccountList = [];\n"
        "async function refreshOwnerAccounts() { calls.owners += 1; }\n"
        + fe.function_body(fe.script(), "async function adminAction(", "function setAccountStatus(")
    )


def test_revoking_asks_first_and_granting_does_not() -> None:
    editor = '{ account_id: "acc 42", login: "editor.two" }'
    cancelled = json.loads(fe.run_node(
        _rights_harness(False)
        + f"(async () => {{ await setModeratorRights({editor}, false); console.log(JSON.stringify(calls)); }})();\n"
    ))
    # «Отмена» sends nothing: the confirmation guards the action, not a colour.
    assert cancelled["fetches"] == []
    assert cancelled["toasts"] == []
    assert cancelled["confirms"] == ['admin.confirmRevokeModerator:{"login":"editor.two"}']

    revoked = json.loads(fe.run_node(
        _rights_harness(True)
        + f"(async () => {{ await setModeratorRights({editor}, false); console.log(JSON.stringify(calls)); }})();\n"
    ))
    assert revoked["fetches"] == [["/api/admin/accounts/acc%2042/role", "POST", '{"role":"guest"}']]
    assert revoked["toasts"] == [['admin.revoked:{"login":"editor.two"}', "success"]]
    assert revoked["reloads"] == 1
    # The owner selector follows the role change.
    assert revoked["owners"] == 1

    granted = json.loads(fe.run_node(
        _rights_harness(False)
        + f"(async () => {{ await setModeratorRights({editor}, true); console.log(JSON.stringify(calls)); }})();\n"
    ))
    # Granting is undone by the button next to it, so it does not ask.
    assert granted["confirms"] == []
    assert granted["fetches"] == [["/api/admin/accounts/acc%2042/role", "POST", '{"role":"moderator"}']]
    assert granted["toasts"] == [['admin.granted:{"login":"editor.two"}', "success"]]


def test_the_revoke_confirmation_names_only_what_the_code_does() -> None:
    """The consequences in the text are the verified ones: the role is re-read
    on every request (`load_active_session`), the scheduler passes only active
    moderators (`_scheduled_owners`), and demotion writes the role alone."""

    dictionary = fe.i18n()
    ru = dictionary[dictionary.index("ru: {"):dictionary.index("en: {")]
    en = dictionary[dictionary.index("en: {"):]
    for block in (ru, en):
        line = next(row for row in block.splitlines() if '"admin.confirmRevokeModerator"' in row)
        assert "{login}" in line
    ru_line = next(row for row in ru.splitlines() if '"admin.confirmRevokeModerator"' in row)
    for phrase in ("сразу", "открытых сеансах", "автовыпуск", "сохранятся"):
        assert phrase in ru_line, phrase


def test_the_invitable_roles_come_from_the_service(settings, service) -> None:
    page = _page(settings, service)

    # The hard-coded list is how the console kept offering a role the service had
    # already stopped accepting.
    assert "adminAccountRoles" in page
    assert 'const roles = ["admin", "moderator"];' not in page


def test_the_invitation_step_ships(settings, service) -> None:
    page = _page(settings, service)

    assert 'id="authInviteField"' in page
    assert 'id="authInvitePassword"' in page
    assert "function consumeInviteParam(" in page
    # The link is half the invitation; the emailed code is the other half.
    assert 'get("invite")' in page


def test_the_dialog_switches_between_its_three_shapes(settings, service) -> None:
    page = _page(settings, service)

    # The password field carries `required`, so leaving it in the form during the
    # code or invitation step would make the browser refuse a complete submit.
    assert "function setLoginCodeStep(" in page
    assert "function setInviteStep(" in page
    assert "passwordInput.required = !active;" in page
    # Recovery adds two shapes: the request (a login or an address) and the
    # new password by the link. Each keeps `required` in step with what shows.
    assert "function setForgotMode(" in page
    assert "function setResetStep(" in page
    assert "authResetPassword.required = active;" in page
