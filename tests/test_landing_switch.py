"""The switch of the «Для бизнеса» page (`presale-landing-leads-v1`, decision 12).

The page is static on REG.RU, so nothing on the service can take the files
down; what the service holds is the switch. The administrator flips it from the
console, the pages ask the service on load whether to show themselves, and the
intake of applications stays closed while the page is off -- on top of
`LEADS_ENABLED`, which remains the operator's gate. Off by default: the page is
launched on purpose, not by a deploy.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.landing import LANDING_SETTING_KEY, store_landing_enabled
from app.moderation_api import build_app
from app.security_audit import EVENT_LANDING_TOGGLED
from tests.test_leads_api import APPLICATION

MODERATOR_PASSWORD = "a-moderator-password"


@pytest.fixture()
def app(settings, service, email_outbox):
    return build_app(settings=settings, service=service)


@pytest.fixture()
def admin(app, settings, sign_in) -> TestClient:
    client = TestClient(app)
    sign_in(client, settings.moderator_login, settings.moderator_password)
    return client


@pytest.fixture()
def moderator(app, service, sign_in) -> TestClient:
    service.db.insert_account(
        account_id=new_account_id(),
        login="editor",
        role=ROLE_MODERATOR,
        password_hash=hash_password(MODERATOR_PASSWORD),
    )
    client = TestClient(app)
    sign_in(client, "editor", MODERATOR_PASSWORD)
    return client


def _toggles(service) -> list[bool]:
    rows, _total = service.db.list_security_events(limit=20, event_type=EVENT_LANDING_TOGGLED)
    return [json.loads(row["payload_json"])["enabled"] for row in rows]


def test_the_page_is_off_until_the_administrator_turns_it_on(app) -> None:
    response = TestClient(app).get("/api/public/landing")

    assert response.status_code == 200
    assert response.json() == {"enabled": False, "leads_enabled": False}
    # Read on every page view of the site: a cached "off" would outlive the switch.
    assert response.headers["cache-control"] == "no-store"


def test_the_administrator_turns_the_page_on_and_off(admin, app, service, settings) -> None:
    visitor = TestClient(app)

    turned_on = admin.put("/api/admin/landing", json={"enabled": True})

    assert turned_on.status_code == 200
    state = turned_on.json()
    assert state["enabled"] is True
    assert state["updated_by"] == f"admin:{settings.moderator_login}"
    assert state["updated_at"]
    # `LEADS_ENABLED` is on by default (2026-09-25): the page switch alone opens
    # the form. The server setting stays the hard off (`test_the_server_setting_...`).
    assert state["leads_configured"] is True and state["leads_enabled"] is True
    assert visitor.get("/api/public/landing").json() == {"enabled": True, "leads_enabled": True}
    assert admin.get("/api/admin/landing").json() == state

    turned_off = admin.put("/api/admin/landing", json={"enabled": False})

    assert turned_off.status_code == 200 and turned_off.json()["enabled"] is False
    assert visitor.get("/api/public/landing").json()["enabled"] is False
    assert _toggles(service) == [False, True], "each flip is journaled, newest first"


def test_the_switch_is_stored_and_survives_a_restart(admin, service, settings) -> None:
    admin.put("/api/admin/landing", json={"enabled": True})

    assert service.db.read_runtime_setting(LANDING_SETTING_KEY) == "true"
    restarted = TestClient(build_app(settings, service))
    assert restarted.get("/api/public/landing").json()["enabled"] is True


def test_only_a_named_administrator_reaches_the_switch(app, moderator, settings) -> None:
    anonymous = TestClient(app)
    token = {"X-Moderator-Token": settings.moderator_token}

    for client, expected in ((anonymous, 401), (moderator, 403)):
        assert client.get("/api/admin/landing").status_code == expected
        assert client.put("/api/admin/landing", json={"enabled": True}).status_code == expected
    # The shared operations token is refused like everywhere under `admin_auth`.
    assert anonymous.put("/api/admin/landing", json={"enabled": True}, headers=token).status_code == 403
    assert anonymous.get("/api/public/landing").json()["enabled"] is False


def test_a_cross_site_flip_and_a_malformed_body_are_refused(admin) -> None:
    foreign = admin.put("/api/admin/landing", json={"enabled": True}, headers={"Origin": "https://evil.example"})

    assert foreign.status_code == 403
    assert admin.put("/api/admin/landing", json={}).status_code == 422
    assert admin.put("/api/admin/landing", json={"enabled": "maybe"}).status_code == 422
    assert admin.get("/api/admin/landing").json()["enabled"] is False


def test_the_intake_is_closed_while_the_page_is_off(settings, service, sign_in) -> None:
    app = build_app(settings.model_copy(update={"leads_enabled": True}), service)
    visitor = TestClient(app, client=("203.0.113.44", 1))
    admin = TestClient(app)
    sign_in(admin, settings.moderator_login, settings.moderator_password)

    assert visitor.get("/api/public/landing").json() == {"enabled": False, "leads_enabled": False}
    assert visitor.post("/api/public/leads", json=APPLICATION).status_code == 404
    assert visitor.post("/api/public/leads", json={}).status_code == 404, "an empty probe learns nothing"

    assert admin.put("/api/admin/landing", json={"enabled": True}).json()["leads_enabled"] is True
    assert visitor.get("/api/public/landing").json() == {"enabled": True, "leads_enabled": True}
    assert visitor.post("/api/public/leads", json=APPLICATION).status_code == 202

    admin.put("/api/admin/landing", json={"enabled": False})
    assert visitor.post("/api/public/leads", json={**APPLICATION, "email": "late@example.test"}).status_code == 404
    assert service.db.list_leads(limit=10)[1] == 1


def test_the_desk_stays_open_while_the_page_is_off(admin, service) -> None:
    """Switching the page off hides it from visitors; the applications already
    collected, and their erasure on a data subject's request, stay reachable."""

    store_landing_enabled(service.db, False, by="test")
    assert admin.get("/api/admin/leads").status_code == 200


def test_the_server_setting_keeps_the_intake_shut_whatever_the_page(settings, service, sign_in) -> None:
    """`LEADS_ENABLED=false` in `.env` is the operator's hard off: the page may be
    on, the form still does not accept."""

    app = build_app(settings.model_copy(update={"leads_enabled": False}), service)
    admin = TestClient(app)
    sign_in(admin, settings.moderator_login, settings.moderator_password)

    state = admin.put("/api/admin/landing", json={"enabled": True}).json()

    assert state["enabled"] is True and state["leads_configured"] is False and state["leads_enabled"] is False
    visitor = TestClient(app, client=("203.0.113.44", 1))
    assert visitor.post("/api/public/leads", json=APPLICATION).status_code == 404
