"""The consent of the privacy policy, taken where an account is created (`registration-consent-v1`).

Section 4 of `/privacy/` says that consent to processing the data of an account
is given when registering in the console, but the console's registration asked
for nothing: no box to tick, no link to the policy. A person's data now enters
an account only with their consent, the way the application form on
`/business/` takes it -- a box that must be ticked and the edition of the policy
it was given to -- and the account keeps both. That holds for both doors into
an account: a self-registration and an accepted invitation (the administrator
types the invitee's login and address, the invitee consents on accepting).
"""

from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR
from app.moderation_api import build_app
from app.security_audit import EVENT_ACCOUNT_REGISTERED, EVENT_INVITE_ACCEPTED
from tests import _frontend as fe

POLICY_EDITION = "2026-10-01"
CONSENT = {"consent": True, "consent_version": POLICY_EDITION}
NEW_USER = {
    "login": "consenting.person",
    "email": "consenting.person@example.com",
    "password": "a-password-of-their-own",
    **CONSENT,
}
INVITEE = {"login": "invited.editor", "email": "invited.editor@ainewsdesk.ru", "role": ROLE_MODERATOR}
CHOSEN_PASSWORD = "a-password-the-admin-never-sees"


def _code(outbox) -> str:
    return re.search(r"\b(\d{6})\b", outbox.sent[-1].body).group(1)


def _without(payload: dict, key: str) -> dict:
    return {name: value for name, value in payload.items() if name != key}


@pytest.fixture()
def app(settings, service, email_outbox):
    return build_app(settings=settings, service=service)


@pytest.fixture()
def admin(app, settings, sign_in) -> TestClient:
    client = TestClient(app)
    sign_in(client, settings.moderator_login, settings.moderator_password)
    return client


# --- the service --------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        _without(NEW_USER, "consent"),
        {**NEW_USER, "consent": False},
        _without(NEW_USER, "consent_version"),
        {**NEW_USER, "consent_version": "latest"},
    ],
    ids=["no-consent", "consent-false", "no-version", "version-not-a-date"],
)
def test_a_registration_without_the_consent_creates_nothing(app, service, email_outbox, payload) -> None:
    response = TestClient(app).post("/api/auth/register", json=payload)

    assert response.status_code == 422, response.text
    # Refused before the handler: no account, no code in the mail.
    assert service.db.find_account_by_login(NEW_USER["login"]) is None
    assert email_outbox.sent == []


def test_the_account_keeps_the_edition_consented_to_and_when(app, service) -> None:
    response = TestClient(app).post("/api/auth/register", json=NEW_USER)

    assert response.status_code == 202, response.text
    account = service.db.find_account_by_login(NEW_USER["login"])
    assert account["privacy_consent_version"] == POLICY_EDITION
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", account["privacy_consent_at"])


def test_a_restarted_registration_keeps_the_consent_it_was_restarted_with(app, service) -> None:
    client = TestClient(app)
    assert client.post("/api/auth/register", json=NEW_USER).status_code == 202
    # Past the pause between two codes, as `_age_codes` of the registration tests.
    service.db.conn.execute(
        "UPDATE auth_challenges SET last_sent_at = '2020-01-01T00:00:00', created_at = '2020-01-01T00:00:00'"
    )
    service.db.conn.commit()

    # The same login, address and password start the unfinished registration
    # again (`moderator-password-recovery-v1`) -- under the policy's newer edition.
    again = client.post("/api/auth/register", json={**NEW_USER, "consent_version": "2026-10-11"})

    assert again.status_code == 202, again.text
    account = service.db.find_account_by_login(NEW_USER["login"])
    assert account["privacy_consent_version"] == "2026-10-11"


def test_a_taken_login_records_no_consent_on_the_holders_account(app, service) -> None:
    client = TestClient(app)
    assert client.post("/api/auth/register", json=NEW_USER).status_code == 202

    stranger = client.post(
        "/api/auth/register",
        json={**NEW_USER, "password": "a-stranger-guessing-here", "consent_version": "2026-10-11"},
    )

    assert stranger.status_code == 409
    account = service.db.find_account_by_login(NEW_USER["login"])
    assert account["privacy_consent_version"] == POLICY_EDITION


def test_the_journal_names_the_edition_consented_to(app, service) -> None:
    TestClient(app).post("/api/auth/register", json=NEW_USER)

    rows, _ = service.db.list_security_events(limit=5, event_type=EVENT_ACCOUNT_REGISTERED)
    assert json.loads(rows[0]["payload_json"])["consent_version"] == POLICY_EDITION


def test_an_invitation_is_accepted_only_with_the_consent(admin, app, service, email_outbox) -> None:
    created = admin.post("/api/admin/accounts", json=INVITEE)
    assert created.status_code == 201, created.text
    challenge_id = created.json()["challenge_id"]
    code = _code(email_outbox)
    acceptance = {"challenge_id": challenge_id, "code": code, "password": CHOSEN_PASSWORD}
    invitee = TestClient(app)

    refused = invitee.post("/api/auth/invite/accept", json=acceptance)

    assert refused.status_code == 422, refused.text
    account = service.db.find_account_by_login(INVITEE["login"])
    assert account["password_hash"] is None and account["privacy_consent_version"] is None

    # The refusal spent nothing: the same invitation is accepted with the consent.
    accepted = invitee.post("/api/auth/invite/accept", json={**acceptance, **CONSENT})

    assert accepted.status_code == 200, accepted.text
    account = service.db.find_account_by_login(INVITEE["login"])
    assert account["privacy_consent_version"] == POLICY_EDITION
    assert account["privacy_consent_at"]
    rows, _ = service.db.list_security_events(limit=5, event_type=EVENT_INVITE_ACCEPTED)
    assert json.loads(rows[0]["payload_json"])["consent_version"] == POLICY_EDITION


# --- the console --------------------------------------------------------------


def _consent_block(html: str) -> str:
    start = html.index('id="authConsentField"')
    return html[html.rindex("<div", 0, start) : html.index("</a>", start) + len("</a>")]


def test_the_console_asks_for_the_consent_with_the_policys_edition() -> None:
    html = fe.index()
    form = html[html.index('id="authForm"') : html.index("</form>", html.index('id="authForm"'))]
    block = _consent_block(form)
    box = re.search(r'<input[^>]*id="authConsent"[^>]*>', block).group(0)
    assert 'type="checkbox"' in box and "checked" not in box
    # The edition the box is ticked to is the policy page's, like the lead form's.
    edition = re.search(r'data-consent-version="(\d{4}-\d{2}-\d{2})"', box).group(1)
    policy = (fe.ROOT / "app" / "static" / "privacy" / "index.html").read_text(encoding="utf-8")
    assert f'data-policy-version="{edition}"' in policy
    link = re.search(r'<a[^>]*href="/privacy/"[^>]*>', block).group(0)
    assert "data-localized-href" in link and 'target="_blank"' in link and 'rel="noopener"' in link
    # Hidden until registration or an invitation shows it.
    opening = block[: block.index(">") + 1]
    assert re.search(r'class="[^"]*\bhidden\b', opening), opening


@pytest.mark.parametrize("key", ["auth.consent", "auth.consentLink", "auth.consentRequired"])
def test_the_consent_reads_in_both_languages(key: str) -> None:
    i18n = fe.i18n()
    ru = i18n[i18n.index("ru: {") : i18n.index("en: {")]
    en = i18n[i18n.index("en: {") :]
    assert f'"{key}"' in ru and f'"{key}"' in en, key


def test_the_consent_names_the_data_of_an_account_as_the_policy_does() -> None:
    i18n = fe.i18n()
    ru = i18n[i18n.index("ru: {") : i18n.index("en: {")]
    en = i18n[i18n.index("en: {") :]
    ru_line = re.search(r'"auth\.consent":\s*"([^"]+)"', ru).group(1)
    en_line = re.search(r'"auth\.consent":\s*"([^"]+)"', en).group(1)
    # Section 3 of the policy: login, e-mail, IP address and user-agent.
    for word in ("логин", "электронн", "IP-адрес"):
        assert word in ru_line, word
    for word in ("login", "e-mail", "IP address"):
        assert word in en_line, word


def test_the_console_refuses_without_the_box_and_sends_the_edition() -> None:
    script = fe.app_js()
    check = fe.function_body(script, "function checkAuthForm(", "\n}\n")
    assert "authConsent.checked" in check
    assert 'setFieldError(authConsent, t("auth.consentRequired"))' in check
    for sender in ("async function submitRegistration(", "async function submitInvite("):
        body = fe.function_body(script, sender, "\n}\n")
        assert "consent: true" in body, sender
        assert "consent_version: authConsent.dataset.consentVersion" in body, sender


def test_the_box_shows_where_an_account_is_created_and_nowhere_else() -> None:
    script = fe.app_js()
    register = fe.function_body(script, "function setRegisterMode(", "\n}\n")
    assert 'authConsentField.classList.toggle("hidden", !active)' in register
    invite = fe.function_body(script, "function setInviteStep(", "\n}\n")
    assert 'authConsentField.classList.toggle("hidden", !active)' in invite
    # The code step of a registration: the consent is given already.
    step_two = fe.function_body(script, "async function submitRegistration(", "\n}\n")
    assert 'authConsentField.classList.add("hidden")' in step_two
    for other in ("function setForgotMode(", "function setResetStep("):
        assert 'authConsentField.classList.add("hidden")' in fe.function_body(script, other, "\n}\n"), other
