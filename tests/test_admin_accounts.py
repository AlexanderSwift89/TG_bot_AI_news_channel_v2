from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_ADMIN, ROLE_GUEST, ROLE_MODERATOR
from app.moderation_api import build_app
from app.security_audit import EVENT_ACCOUNT_CREATED, EVENT_INVITE_ACCEPTED

INVITEE = {"login": "editor.one", "email": "editor.one@ainewsdesk.ru", "role": ROLE_MODERATOR}
CHOSEN_PASSWORD = "a-password-the-admin-never-sees"

# Registration and an accepted invitation carry the consent of the privacy
# policy (`registration-consent-v1`); `tests/test_registration_consent.py` covers it.
CONSENT = {"consent": True, "consent_version": "2026-10-01"}


def _code(outbox) -> str:
    return re.search(r"\b(\d{6})\b", outbox.sent[-1].body).group(1)


@pytest.fixture()
def app(settings, service, email_outbox):
    return build_app(settings=settings, service=service)


@pytest.fixture()
def admin(app, settings, sign_in) -> TestClient:
    client = TestClient(app)
    sign_in(client, settings.moderator_login, settings.moderator_password)
    return client


def _invite(admin: TestClient, **overrides) -> dict:
    payload = {**INVITEE, **overrides}
    response = admin.post("/api/admin/accounts", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_an_admin_invites_rather_than_setting_a_password(admin, service, email_outbox) -> None:
    created = _invite(admin)

    account = service.db.find_account_by_login("editor.one")
    assert account["status"] == "invited"
    # Nobody but the invited person ever knows their password, so the account is
    # created without one and cannot sign in yet.
    assert account["password_hash"] is None
    assert created["invite_link"].endswith(f"?invite={created['challenge_id']}")
    assert created["destination_masked"] == "e***@ainewsdesk.ru"

    message = email_outbox.sent[-1]
    assert message.to == INVITEE["email"]
    assert "editor.one" in message.body
    assert created["challenge_id"] in message.body


def test_an_invited_account_cannot_sign_in_until_it_is_accepted(admin, app, settings) -> None:
    _invite(admin)
    guest = TestClient(app)

    response = guest.post(
        "/api/auth/login", json={"login": "editor.one", "password": "anything-at-all"}
    )

    assert response.status_code == 401


def test_accepting_an_invitation_sets_the_password_and_signs_in(
    admin, app, service, email_outbox
) -> None:
    created = _invite(admin)
    invitee = TestClient(app)

    response = invitee.post(
        "/api/auth/invite/accept",
        json={**CONSENT,
            "challenge_id": created["challenge_id"],
            "code": _code(email_outbox),
            "password": CHOSEN_PASSWORD,
        },
    )

    assert response.status_code == 200
    assert response.json()["role"] == ROLE_MODERATOR
    session = invitee.get("/api/auth/session").json()
    assert session["authenticated"] is True
    assert session["account"]["login"] == "editor.one"

    account = service.db.find_account_by_login("editor.one")
    assert account["status"] == "active"
    # Receiving the code is itself proof the address works.
    assert account["email_verified_at"] is not None

    rows, total = service.db.list_security_events(limit=5, event_type=EVENT_INVITE_ACCEPTED)
    assert total == 1


def test_a_weak_password_is_refused_at_acceptance(admin, app, email_outbox) -> None:
    created = _invite(admin)
    invitee = TestClient(app)

    response = invitee.post(
        "/api/auth/invite/accept",
        json={**CONSENT, "challenge_id": created["challenge_id"], "code": _code(email_outbox), "password": "short"},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "password_too_short"


def test_the_link_alone_is_not_enough(admin, app) -> None:
    created = _invite(admin)
    invitee = TestClient(app)

    response = invitee.post(
        "/api/auth/invite/accept",
        json={**CONSENT, "challenge_id": created["challenge_id"], "code": "000000", "password": CHOSEN_PASSWORD},
    )

    # Both halves of the message are needed; a forwarded link cannot be redeemed.
    assert response.status_code == 401


def test_a_duplicate_login_is_refused(admin, settings) -> None:
    _invite(admin)

    same = admin.post("/api/admin/accounts", json=INVITEE)
    bootstrap = admin.post(
        "/api/admin/accounts",
        json={**INVITEE, "login": settings.moderator_login, "email": "x@ainewsdesk.ru"},
    )

    assert same.status_code == 409
    assert bootstrap.status_code == 409


def test_an_invalid_role_or_address_is_refused(admin) -> None:
    assert admin.post("/api/admin/accounts", json={**INVITEE, "role": "superuser"}).status_code == 422
    assert admin.post("/api/admin/accounts", json={**INVITEE, "email": "nope"}).status_code == 422


def test_an_admin_changes_a_role(admin, service) -> None:
    created = _invite(admin)
    account_id = created["account"]["account_id"]

    demoted = admin.post(f"/api/admin/accounts/{account_id}/role", json={"role": ROLE_GUEST})

    assert demoted.status_code == 200
    assert demoted.json()["account"]["role"] == ROLE_GUEST
    assert service.db.find_account(account_id)["role"] == ROLE_GUEST

    restored = admin.post(f"/api/admin/accounts/{account_id}/role", json={"role": ROLE_MODERATOR})
    assert restored.status_code == 200
    assert service.db.find_account(account_id)["role"] == ROLE_MODERATOR


def test_the_admin_role_cannot_be_handed_out(admin, service) -> None:
    """Роль администратора следует за настроенным адресом, а не за решением.

    Иначе одного скомпрометированного администратора хватило бы, чтобы завести
    второго и закрепиться.
    """

    created = _invite(admin)
    account_id = created["account"]["account_id"]

    promoted = admin.post(f"/api/admin/accounts/{account_id}/role", json={"role": ROLE_ADMIN})
    invited_as_admin = admin.post(
        "/api/admin/accounts",
        json={**INVITEE, "login": "second.admin", "email": "second@ainewsdesk.ru", "role": ROLE_ADMIN},
    )

    assert promoted.status_code == 422
    assert invited_as_admin.status_code == 422
    assert service.db.find_account(account_id)["role"] == ROLE_MODERATOR


def test_the_administrator_cannot_be_demoted_or_disabled(admin, service) -> None:
    admin_id = service.db.list_accounts()[0]["account_id"]

    demoted = admin.post(f"/api/admin/accounts/{admin_id}/role", json={"role": ROLE_MODERATOR})
    disabled = admin.post(f"/api/admin/accounts/{admin_id}/status", json={"active": False})

    assert demoted.status_code == 409
    assert disabled.status_code == 409
    assert service.db.find_account(admin_id)["role"] == ROLE_ADMIN


def test_the_reserved_address_cannot_be_taken(admin, settings) -> None:
    response = admin.post(
        "/api/admin/accounts",
        json={**INVITEE, "login": "impostor", "email": settings.admin_email},
    )

    assert response.status_code == 409


def test_disabling_an_account_ends_its_sessions(admin, app, service, email_outbox) -> None:
    created = _invite(admin)
    invitee = TestClient(app)
    invitee.post(
        "/api/auth/invite/accept",
        json={**CONSENT,
            "challenge_id": created["challenge_id"],
            "code": _code(email_outbox),
            "password": CHOSEN_PASSWORD,
        },
    )
    account_id = created["account"]["account_id"]
    assert invitee.get("/api/auth/session").json()["authenticated"] is True

    response = admin.post(f"/api/admin/accounts/{account_id}/status", json={"active": False})

    assert response.status_code == 200
    assert response.json()["revoked_sessions"] == 1
    # A live session must not outlive the access it was granted under.
    assert invitee.get("/api/auth/session").json()["authenticated"] is False
    # The row is disabled, never deleted.
    assert service.db.find_account(account_id)["status"] == "disabled"


def test_an_admin_can_end_someone_elses_sessions(admin, app, service, email_outbox) -> None:
    created = _invite(admin)
    invitee = TestClient(app)
    invitee.post(
        "/api/auth/invite/accept",
        json={**CONSENT,
            "challenge_id": created["challenge_id"],
            "code": _code(email_outbox),
            "password": CHOSEN_PASSWORD,
        },
    )
    account_id = created["account"]["account_id"]

    response = admin.post(f"/api/admin/accounts/{account_id}/revoke-sessions")

    assert response.json() == {"ok": True, "revoked": 1}
    assert invitee.get("/api/auth/session").json()["authenticated"] is False


def test_an_invitation_can_be_sent_again(admin, service, email_outbox) -> None:
    created = _invite(admin)
    account_id = created["account"]["account_id"]
    # The cooldown applies to the account, so age the first invitation.
    service.db.conn.execute(
        "UPDATE auth_challenges SET last_sent_at = '2020-01-01T00:00:00', created_at = '2020-01-01T00:00:00'"
    )
    service.db.conn.commit()

    response = admin.post(f"/api/admin/accounts/{account_id}/invite")

    assert response.status_code == 200
    assert response.json()["challenge_id"] != created["challenge_id"]


def test_an_invitation_is_not_resent_to_an_account_with_a_password(
    admin, app, service, email_outbox
) -> None:
    """An invitation sets a first password; it is not a second recovery path.

    Resending one to an account that already chose its password would let the
    administrator -- or whoever holds the admin session -- replace that password
    through the invite, skipping the reset's rules (`moderator-password-recovery-v1`).
    """

    created = _invite(admin)
    TestClient(app).post(
        "/api/auth/invite/accept",
        json={**CONSENT,
            "challenge_id": created["challenge_id"],
            "code": _code(email_outbox),
            "password": CHOSEN_PASSWORD,
        },
    )
    account_id = created["account"]["account_id"]
    service.db.conn.execute(
        "UPDATE auth_challenges SET last_sent_at = '2020-01-01T00:00:00', created_at = '2020-01-01T00:00:00'"
    )
    service.db.conn.commit()
    mails_before = len(email_outbox.sent)

    response = admin.post(f"/api/admin/accounts/{account_id}/invite")

    assert response.status_code == 409
    assert len(email_outbox.sent) == mails_before, "nothing is mailed"


def test_an_invitation_code_cannot_replace_an_existing_password(
    app, service, settings, email_outbox, sign_in
) -> None:
    from app.auth_accounts import new_account_id
    from app.auth_challenges import PURPOSE_INVITE, issue_challenge
    from app.auth_passwords import hash_password, verify_password

    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id,
        login="editor.three",
        role=ROLE_MODERATOR,
        password_hash=hash_password(CHOSEN_PASSWORD),
        email="editor.three@ainewsdesk.ru",
    )
    owner = TestClient(app)
    sign_in(owner, "editor.three", CHOSEN_PASSWORD)
    # A code of the invite purpose for an account that already has a password:
    # the route must not treat it as a way to set a new one.
    issued = issue_challenge(
        service.db,
        settings,
        email_outbox,
        account_id=account_id,
        purpose=PURPOSE_INVITE,
        destination="editor.three@ainewsdesk.ru",
        payload={"login": "editor.three"},
    )

    response = TestClient(app).post(
        "/api/auth/invite/accept",
        json={**CONSENT,
            "challenge_id": issued.challenge_id,
            "code": _code(email_outbox),
            "password": "a-replacement-nobody-agreed-to",
        },
    )

    assert response.status_code == 401
    assert verify_password(CHOSEN_PASSWORD, service.db.find_account(account_id)["password_hash"])
    assert owner.get("/api/auth/session").json()["authenticated"] is True


def test_administration_is_closed_to_moderators(admin, app, service, email_outbox) -> None:
    created = _invite(admin)
    invitee = TestClient(app)
    invitee.post(
        "/api/auth/invite/accept",
        json={**CONSENT,
            "challenge_id": created["challenge_id"],
            "code": _code(email_outbox),
            "password": CHOSEN_PASSWORD,
        },
    )
    account_id = created["account"]["account_id"]

    assert invitee.get("/api/admin/accounts").status_code == 403
    assert invitee.post("/api/admin/accounts", json=INVITEE).status_code == 403
    assert invitee.post(f"/api/admin/accounts/{account_id}/role", json={"role": ROLE_ADMIN}).status_code == 403


def test_administration_is_closed_to_the_operations_token(settings, service) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    headers = {"X-Moderator-Token": settings.moderator_token}

    # The token grants admin rights on the ops routes it has always served, but
    # it has no owner, so it must not be able to hand out access to the console.
    assert client.post("/api/admin/accounts", json=INVITEE, headers=headers).status_code == 403


def test_acting_on_an_unknown_account_is_a_404(admin) -> None:
    assert admin.post("/api/admin/accounts/nope/role", json={"role": ROLE_ADMIN}).status_code == 404
    assert admin.post("/api/admin/accounts/nope/status", json={"active": False}).status_code == 404
    assert admin.post("/api/admin/accounts/nope/revoke-sessions").status_code == 404
    assert admin.post("/api/admin/accounts/nope/invite").status_code == 404


def test_the_admin_listing_names_who_created_whom(admin, service) -> None:
    _invite(admin)

    listing = admin.get("/api/admin/accounts").json()

    assert {item["login"] for item in listing["items"]} == {"moderator", "editor.one"}
    # Роль администратора в списке назначаемых отсутствует: её держит
    # настроенный адрес, а не решение в кабинете.
    assert listing["roles"] == [ROLE_MODERATOR, ROLE_GUEST]
    rows, total = service.db.list_security_events(limit=5, event_type=EVENT_ACCOUNT_CREATED)
    assert total == 1
    # The administrator who granted the access is named, and the account they
    # granted it to is the target.
    assert rows[0]["account_id"] == service.db.list_accounts()[0]["account_id"]
    assert rows[0]["target_account_id"] == service.db.find_account_by_login("editor.one")["account_id"]
