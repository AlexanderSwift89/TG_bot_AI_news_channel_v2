from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.email_sender import EmailDeliveryError
from app.moderation_api import build_app
from app.security_audit import EVENT_CREDENTIALS_CHANGED, EVENT_EMAIL_SEND_FAILED

NEW_PASSWORD = "a-considered-new-password"
ADDRESS = "editor@ainewsdesk.ru"
# Учётные данные меняет себе модератор: адрес администратора закреплён
# конфигурацией, его нельзя ни увести, ни оставить без второго фактора.
MODERATOR_LOGIN = "editor.one"
MODERATOR_PASSWORD = "the-moderators-password"


def _make_moderator(service) -> str:
    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id,
        login=MODERATOR_LOGIN,
        role=ROLE_MODERATOR,
        password_hash=hash_password(MODERATOR_PASSWORD),
    )
    return account_id


def _code(outbox) -> str:
    match = re.search(r"\b(\d{6})\b", outbox.sent[-1].body)
    assert match, f"no code in the message body: {outbox.sent[-1].body!r}"
    return match.group(1)


@pytest.fixture()
def moderator_id(service) -> str:
    return _make_moderator(service)


@pytest.fixture()
def client(settings, service, email_outbox, sign_in, moderator_id) -> TestClient:
    del moderator_id
    client = TestClient(build_app(settings=settings, service=service))
    sign_in(client, MODERATOR_LOGIN, MODERATOR_PASSWORD)
    return client


def _verify_email(client: TestClient, outbox) -> None:
    started = client.post("/api/security/email/start", json={"email": ADDRESS})
    assert started.status_code == 202
    # The response says which mailbox to check without publishing the address.
    assert started.json()["destination_masked"] == "e***@ainewsdesk.ru"
    assert "challenge_id" in started.json()
    confirmed = client.post(
        "/api/security/email/verify",
        json={"challenge_id": started.json()["challenge_id"], "code": _code(outbox)},
    )
    assert confirmed.status_code == 200


def test_an_address_becomes_usable_only_after_a_code(client, email_outbox, service) -> None:
    account_id = service.db.find_account_by_login(MODERATOR_LOGIN)["account_id"]

    client.post("/api/security/email/start", json={"email": ADDRESS})
    # Not verified yet, so it is not yet the account's address.
    assert service.db.find_account(account_id)["email_verified_at"] is None

    client.post(
        "/api/security/email/verify",
        json={"challenge_id": _find_challenge(service, "email_verify"), "code": _code(email_outbox)},
    )

    account = service.db.find_account(account_id)
    assert account["email"] == ADDRESS
    assert account["email_verified_at"] is not None


def _find_challenge(service, purpose: str) -> str:
    row = service.db.conn.execute(
        "SELECT challenge_id FROM auth_challenges WHERE purpose = ? ORDER BY created_at DESC LIMIT 1",
        (purpose,),
    ).fetchone()
    return str(row["challenge_id"])


def test_the_code_never_appears_in_the_response(client, email_outbox) -> None:
    started = client.post("/api/security/email/start", json={"email": ADDRESS})

    body = started.text
    assert _code(email_outbox) not in body


def test_a_malformed_address_is_refused(client) -> None:
    assert client.post("/api/security/email/start", json={"email": "not-an-address"}).status_code == 422


def test_two_factor_needs_a_verified_address_first(client, email_outbox) -> None:
    blocked = client.post("/api/security/2fa", json={"enabled": True})
    assert blocked.status_code == 409
    assert blocked.json()["detail"] == "email is not verified"

    _verify_email(client, email_outbox)
    enabled = client.post("/api/security/2fa", json={"enabled": True})
    assert enabled.status_code == 200
    assert enabled.json() == {"two_factor_enabled": True}


def test_signing_in_with_the_second_factor(settings, service, email_outbox, sign_in) -> None:
    _make_moderator(service)
    app = build_app(settings=settings, service=service)
    first = TestClient(app)
    sign_in(first, MODERATOR_LOGIN, MODERATOR_PASSWORD)
    _verify_email(first, email_outbox)
    first.post("/api/security/2fa", json={"enabled": True})

    fresh = TestClient(app)
    # Deliberately not the shared helper: this test is about the shape of the
    # intermediate answer, which the helper exists to hide.
    challenge = fresh.post(
        "/api/auth/login",
        json={"login": MODERATOR_LOGIN, "password": MODERATOR_PASSWORD},
    )

    # The password alone now yields a challenge and no cookie.
    assert challenge.status_code == 202
    assert challenge.json()["status"] == "2fa_required"
    assert challenge.json()["destination_masked"] == "e***@ainewsdesk.ru"
    assert fresh.get("/api/auth/session").json()["authenticated"] is False

    completed = fresh.post(
        "/api/auth/login/verify",
        json={"challenge_id": challenge.json()["challenge_id"], "code": _code(email_outbox)},
    )
    assert completed.status_code == 200
    session = fresh.get("/api/auth/session").json()
    assert session["authenticated"] is True
    assert session["auth_method"] == "password_2fa"


def test_a_wrong_code_is_refused_and_the_budget_runs_out(settings, service, email_outbox, sign_in) -> None:
    _make_moderator(service)
    app = build_app(settings=settings, service=service)
    first = TestClient(app)
    sign_in(first, MODERATOR_LOGIN, MODERATOR_PASSWORD)
    _verify_email(first, email_outbox)
    first.post("/api/security/2fa", json={"enabled": True})

    fresh = TestClient(app)
    challenge_id = fresh.post(
        "/api/auth/login",
        json={"login": MODERATOR_LOGIN, "password": MODERATOR_PASSWORD},
    ).json()["challenge_id"]

    for _ in range(settings.auth_challenge_max_attempts):
        wrong = fresh.post(
            "/api/auth/login/verify", json={"challenge_id": challenge_id, "code": "000000"}
        )
        assert wrong.status_code in (401, 429)

    # Once the budget is spent the code is dead, even if the caller now guesses
    # it correctly.
    spent = fresh.post(
        "/api/auth/login/verify",
        json={"challenge_id": challenge_id, "code": _code(email_outbox)},
    )
    assert spent.status_code in (401, 429)
    assert fresh.get("/api/auth/session").json()["authenticated"] is False


def test_changing_credentials_requires_the_current_password(client, email_outbox) -> None:
    _verify_email(client, email_outbox)

    refused = client.post(
        "/api/security/credentials/start",
        json={"current_password": "not-the-password", "new_password": NEW_PASSWORD},
    )

    # A session left open on an unattended screen is not enough to take the
    # account over.
    assert refused.status_code == 401


def test_changing_credentials_needs_a_verified_address(client) -> None:
    refused = client.post(
        "/api/security/credentials/start",
        json={"current_password": MODERATOR_PASSWORD, "new_password": NEW_PASSWORD},
    )

    assert refused.status_code == 409
    assert refused.json()["detail"] == "email is not verified"


def test_a_weak_new_password_is_refused(client, email_outbox, settings) -> None:
    _verify_email(client, email_outbox)

    refused = client.post(
        "/api/security/credentials/start",
        json={"current_password": MODERATOR_PASSWORD, "new_password": "short"},
    )

    assert refused.status_code == 422
    assert refused.json()["code"] == "password_too_short"


def test_a_confirmed_change_applies_and_ends_other_sessions(settings, service, email_outbox, sign_in) -> None:
    _make_moderator(service)
    app = build_app(settings=settings, service=service)
    working = TestClient(app)
    elsewhere = TestClient(app)
    for session in (working, elsewhere):
        sign_in(session, MODERATOR_LOGIN, MODERATOR_PASSWORD)
    _verify_email(working, email_outbox)

    started = working.post(
        "/api/security/credentials/start",
        json={
            "current_password": MODERATOR_PASSWORD,
            "new_login": "editor.two",
            "new_password": NEW_PASSWORD,
        },
    )
    assert started.status_code == 202
    assert sorted(started.json()["changed_fields"]) == ["login", "password"]

    applied = working.post(
        "/api/security/credentials/verify",
        json={"challenge_id": started.json()["challenge_id"], "code": _code(email_outbox)},
    )
    assert applied.status_code == 200
    assert applied.json()["login"] == "editor.two"
    assert applied.json()["revoked_sessions"] == 1

    # The session that made the change keeps working; every other one is gone.
    assert working.get("/api/auth/session").json()["authenticated"] is True
    assert elsewhere.get("/api/auth/session").json()["authenticated"] is False

    fresh = TestClient(app)
    assert fresh.post(
        "/api/auth/login",
        json={"login": MODERATOR_LOGIN, "password": MODERATOR_PASSWORD},
    ).status_code == 401
    assert fresh.post(
        "/api/auth/login", json={"login": "editor.two", "password": NEW_PASSWORD}
    ).status_code == 200


def test_the_previous_address_is_told_about_the_change(settings, service, email_outbox, sign_in) -> None:
    _make_moderator(service)
    client = TestClient(build_app(settings=settings, service=service))
    sign_in(client, MODERATOR_LOGIN, MODERATOR_PASSWORD)
    _verify_email(client, email_outbox)
    started = client.post(
        "/api/security/credentials/start",
        json={"current_password": MODERATOR_PASSWORD, "new_password": NEW_PASSWORD},
    )
    client.post(
        "/api/security/credentials/verify",
        json={"challenge_id": started.json()["challenge_id"], "code": _code(email_outbox)},
    )

    # A takeover must not be silent, so the address on record before the change
    # is notified.
    assert email_outbox.sent[-1].to == ADDRESS
    assert "изменены" in email_outbox.sent[-1].subject


def test_a_login_code_cannot_authorise_a_credentials_change(settings, service, email_outbox, sign_in) -> None:
    _make_moderator(service)
    app = build_app(settings=settings, service=service)
    client = TestClient(app)
    sign_in(client, MODERATOR_LOGIN, MODERATOR_PASSWORD)
    _verify_email(client, email_outbox)
    client.post("/api/security/2fa", json={"enabled": True})

    fresh = TestClient(app)
    login_challenge = fresh.post(
        "/api/auth/login",
        json={"login": MODERATOR_LOGIN, "password": MODERATOR_PASSWORD},
    ).json()

    # Same account, same mailbox, different purpose. Replaying it would upgrade a
    # sign-in code into authority over the password.
    replayed = client.post(
        "/api/security/credentials/verify",
        json={"challenge_id": login_challenge["challenge_id"], "code": _code(email_outbox)},
    )
    assert replayed.status_code == 401


def test_a_failed_send_is_journalled_and_reported(settings, service, email_outbox, sign_in) -> None:
    _make_moderator(service)
    client = TestClient(build_app(settings=settings, service=service))
    sign_in(client, MODERATOR_LOGIN, MODERATOR_PASSWORD)

    def explode(_message):
        raise EmailDeliveryError("SMTPServerDisconnected")

    email_outbox.send = explode

    response = client.post("/api/security/email/start", json={"email": ADDRESS})

    assert response.status_code == 503
    assert response.json()["detail"] == "verification code could not be sent"
    rows, total = service.db.list_security_events(limit=5, event_type=EVENT_EMAIL_SEND_FAILED)
    assert total == 1
    # Only the short reason carried by the error reaches the journal. That the
    # SMTP sender reduces a provider failure to its class name -- never the
    # server's text -- is covered in `test_email_sender.py`.
    assert rows[0]["reason"] == "SMTPServerDisconnected"
    assert rows[0]["account_id"]


def test_the_change_is_recorded_without_the_new_credential(settings, service, email_outbox, sign_in) -> None:
    _make_moderator(service)
    client = TestClient(build_app(settings=settings, service=service))
    sign_in(client, MODERATOR_LOGIN, MODERATOR_PASSWORD)
    _verify_email(client, email_outbox)
    started = client.post(
        "/api/security/credentials/start",
        json={"current_password": MODERATOR_PASSWORD, "new_password": NEW_PASSWORD},
    )
    client.post(
        "/api/security/credentials/verify",
        json={"challenge_id": started.json()["challenge_id"], "code": _code(email_outbox)},
    )

    rows, total = service.db.list_security_events(limit=5, event_type=EVENT_CREDENTIALS_CHANGED)
    assert total == 1
    assert NEW_PASSWORD not in rows[0]["payload_json"]
    assert "password" in rows[0]["payload_json"]  # the field name, not the value
