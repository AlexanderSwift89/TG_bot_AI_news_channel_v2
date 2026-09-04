from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.moderation_api import build_app

MODERATOR_PASSWORD = "a-moderator-password"


@pytest.fixture()
def app(settings, service, email_outbox):
    return build_app(settings=settings, service=service)


@pytest.fixture()
def moderator_client(app, service, sign_in) -> TestClient:
    """A signed-in account with the plain moderator role."""

    service.db.insert_account(
        account_id=new_account_id(),
        login="editor.one",
        role=ROLE_MODERATOR,
        password_hash=hash_password(MODERATOR_PASSWORD),
        email="editor@ainewsdesk.ru",
    )
    client = TestClient(app)
    sign_in(client, "editor.one", MODERATOR_PASSWORD)
    return client


@pytest.fixture()
def admin_client(app, settings, sign_in) -> TestClient:
    client = TestClient(app)
    sign_in(client, settings.moderator_login, settings.moderator_password)
    return client


def test_a_moderator_signs_in_with_their_own_role(moderator_client) -> None:
    session = moderator_client.get("/api/auth/session").json()

    assert session["role"] == ROLE_MODERATOR
    assert session["account"]["login"] == "editor.one"


def test_a_moderator_cannot_reach_administration(moderator_client) -> None:
    accounts = moderator_client.get("/api/admin/accounts")
    sessions = moderator_client.get("/api/admin/security/sessions")
    # Ending someone else's session is administrative too, whichever session it is.
    revoke = moderator_client.post("/api/admin/security/sessions/any-session/revoke")

    assert accounts.status_code == 403
    assert sessions.status_code == 403
    assert revoke.status_code == 403
    assert accounts.json()["detail"] == "administrator role is required"


def test_an_admin_can_reach_administration(admin_client, settings) -> None:
    response = admin_client.get("/api/admin/accounts")

    assert response.status_code == 200
    logins = {item["login"] for item in response.json()["items"]}
    assert settings.moderator_login in logins
    # The listing is safe to render: it never carries a credential.
    assert all("password_hash" not in item for item in response.json()["items"])


def test_an_admin_keeps_every_moderator_permission(admin_client) -> None:
    # Admin is a superset, so the editorial desk stays reachable. A one-person
    # team must not need two accounts to do a day's work.
    assert admin_client.get("/api/moderation/pending").status_code == 200


def test_a_moderator_keeps_the_editorial_desk(moderator_client) -> None:
    assert moderator_client.get("/api/moderation/pending").status_code == 200


def test_the_journal_scope_is_the_caller_unless_they_are_an_admin(
    moderator_client, admin_client
) -> None:
    own = moderator_client.get("/api/security/events")
    assert own.status_code == 200
    assert own.json()["scope"] == "self"
    # Every entry belongs to the caller.
    account_ids = {item["account_id"] for item in own.json()["items"]}
    assert len(account_ids) <= 1

    escalated = moderator_client.get("/api/security/events", params={"scope": "all"})
    assert escalated.status_code == 403

    service_wide = admin_client.get("/api/security/events", params={"scope": "all"})
    assert service_wide.status_code == 200
    assert service_wide.json()["scope"] == "all"


def test_a_refused_escalation_is_journalled(moderator_client, admin_client, service) -> None:
    moderator_client.get("/api/admin/accounts")

    events = admin_client.get(
        "/api/security/events", params={"scope": "all", "event_type": "access_denied"}
    ).json()["items"]

    assert events, "a refused administrative request must leave a trace"
    assert events[0]["outcome"] == "denied"
    assert events[0]["reason"] == "admin_role_required"
    assert events[0]["payload"]["path"] == "/api/admin/accounts"


def test_an_unknown_event_type_filter_is_rejected(admin_client) -> None:
    response = admin_client.get("/api/security/events", params={"event_type": "made-up"})

    assert response.status_code == 422


def test_the_moderation_trail_names_the_person(admin_client, service, settings) -> None:
    """`moderation_events.actor` used to be one of two constants.

    Naming the account is the whole point of the change: an audit that cannot
    say who approved a publication is not an audit.
    """

    admin_client.post("/ops/ingest", headers={"X-Moderator-Token": settings.moderator_token})
    pending = admin_client.get("/api/moderation/pending").json()["items"]
    assert pending, "the ops ingest should have produced a draft"

    response = admin_client.post(
        f"/api/moderation/{pending[0]['draft_id']}/approve",
        json={"request_id": "named-actor-approve-1"},
    )
    assert response.status_code == 200

    row = service.db.conn.execute(
        "SELECT actor FROM moderation_events WHERE request_id = 'named-actor-approve-1'"
    ).fetchone()
    assert row["actor"] == f"admin:{settings.moderator_login}"
