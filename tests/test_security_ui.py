from __future__ import annotations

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
    "admin.makeGuest",
    "admin.accountsCount",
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
    assert '"admin.makeAdmin"' not in page
    assert "admin.makeGuest" in page
    assert 'item.role !== "admin"' in page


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
