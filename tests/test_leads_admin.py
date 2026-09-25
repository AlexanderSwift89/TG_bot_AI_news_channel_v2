"""`/api/admin/leads*` -- the administrator's desk for applications.

Named administrator only: the shared operations token is refused, a
moderator is refused, and an unknown identifier is a 404 with the usual
`not_found` code. The routes do not depend on `LEADS_ENABLED`: a switched-off
intake must not lock the administrator out of what was already collected,
least of all the erasure a data subject may ask for.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.moderation_api import build_app
from app.security_audit import EVENT_LEAD_DELETED, EVENT_LEAD_UPDATED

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


def _lead(service, lead_id: str, email: str | None = None, **overrides) -> str:
    fields = {
        "name": "Анна Петрова",
        "email": email or f"{lead_id}@example.test",
        "company": None,
        "phone": None,
        "interest": "pilot",
        "message": "Хотим пилот",
        "language": "ru",
        "source_page": "/business/",
        "utm_json": '{"utm_source": "tg"}',
        "consent_version": "2026-10-01",
        "consent_at": "2026-10-01T09:00:00",
        "ip": "203.0.113.44",
    }
    fields.update(overrides)
    service.db.insert_lead(lead_id, **fields)
    return lead_id


def _events(service, event_type: str) -> list:
    rows, _total = service.db.list_security_events(limit=100, event_type=event_type)
    return rows


# --- who may look ------------------------------------------------------------


def test_only_a_named_administrator_reaches_the_desk(app, admin, moderator, settings, service) -> None:
    _lead(service, "lead-1")
    anonymous = TestClient(app)
    token = TestClient(app)

    assert anonymous.get("/api/admin/leads").status_code == 401
    assert moderator.get("/api/admin/leads").status_code == 403
    assert token.get("/api/admin/leads", headers={"X-Moderator-Token": settings.moderator_token}).status_code == 403
    assert admin.get("/api/admin/leads").status_code == 200

    assert moderator.patch("/api/admin/leads/lead-1", json={"status": "contacted"}).status_code == 403
    assert moderator.delete("/api/admin/leads/lead-1").status_code == 403
    assert service.db.find_lead("lead-1") is not None


def test_the_desk_stays_open_while_the_intake_is_switched_off(admin, app, service) -> None:
    # The page is off by default (`app/landing.py`), so the intake is closed.
    assert TestClient(app).get("/api/public/landing").json()["leads_enabled"] is False
    _lead(service, "lead-1")

    listed = admin.get("/api/admin/leads")
    assert listed.status_code == 200 and listed.json()["total"] == 1
    assert admin.delete("/api/admin/leads/lead-1").status_code == 200
    assert service.db.find_lead("lead-1") is None


# --- the list -----------------------------------------------------------------


def test_the_list_is_newest_first_paged_and_filtered_by_status(admin, service) -> None:
    for index in range(3):
        _lead(service, f"lead-{index}")
        service.db.conn.execute(
            "UPDATE leads SET created_at = ? WHERE lead_id = ?", (f"2026-10-0{index + 1}T09:00:00", f"lead-{index}")
        )
    service.db.conn.commit()
    service.db.update_lead_status("lead-1", "contacted", closed_reason=None, admin_note=None, by="admin:x")

    page = admin.get("/api/admin/leads", params={"limit": 2})
    body = page.json()
    assert body["total"] == 3 and body["limit"] == 2 and body["offset"] == 0 and body["status"] == "all"
    assert [item["lead_id"] for item in body["items"]] == ["lead-2", "lead-1"]
    item = body["items"][0]
    assert item["email"] == "lead-2@example.test" and item["utm"] == {"utm_source": "tg"}
    assert item["status"] == "new" and item["consent_version"] == "2026-10-01"
    assert "utm_json" not in item

    second = admin.get("/api/admin/leads", params={"limit": 2, "offset": 2}).json()
    assert [item["lead_id"] for item in second["items"]] == ["lead-0"]

    contacted = admin.get("/api/admin/leads", params={"status": "contacted"}).json()
    assert contacted["total"] == 1 and contacted["items"][0]["lead_id"] == "lead-1"
    assert admin.get("/api/admin/leads", params={"status": "spam"}).status_code == 422


# --- status, reason, note --------------------------------------------------


def test_a_status_change_is_stored_with_its_actor_and_journaled(admin, service, settings) -> None:
    _lead(service, "lead-1")

    response = admin.patch("/api/admin/leads/lead-1", json={"status": "contacted", "admin_note": "звонок в среду"})

    assert response.status_code == 200
    item = response.json()["item"]
    assert item["status"] == "contacted" and item["admin_note"] == "звонок в среду"
    assert item["status_changed_by"] == f"admin:{settings.moderator_login}"
    events = _events(service, EVENT_LEAD_UPDATED)
    assert len(events) == 1
    assert '"lead-1"' in events[0]["payload_json"] and '"contacted"' in events[0]["payload_json"]
    assert "example.test" not in events[0]["payload_json"], "no contact in the journal"


def test_closing_needs_a_reason_and_reopening_drops_it(admin, service) -> None:
    _lead(service, "lead-1")

    assert admin.patch("/api/admin/leads/lead-1", json={"status": "closed"}).status_code == 422
    assert admin.patch("/api/admin/leads/lead-1", json={"status": "closed", "closed_reason": "bored"}).status_code == 422
    closed = admin.patch("/api/admin/leads/lead-1", json={"status": "closed", "closed_reason": "declined"})
    assert closed.status_code == 200 and closed.json()["item"]["closed_reason"] == "declined"

    reopened = admin.patch("/api/admin/leads/lead-1", json={"status": "new"})
    assert reopened.status_code == 200 and reopened.json()["item"]["closed_reason"] is None

    assert admin.patch("/api/admin/leads/lead-1", json={"status": "archived"}).status_code == 422
    assert admin.patch("/api/admin/leads/lead-1", json={"status": "new", "admin_note": "x" * 501}).status_code == 422


# --- deletion -----------------------------------------------------------------


def test_deletion_is_final_and_journaled(admin, service) -> None:
    _lead(service, "lead-1")

    response = admin.delete("/api/admin/leads/lead-1")

    assert response.status_code == 200 and response.json() == {"ok": True}
    assert service.db.find_lead("lead-1") is None
    events = _events(service, EVENT_LEAD_DELETED)
    assert len(events) == 1 and '"lead-1"' in events[0]["payload_json"]


def test_an_unknown_lead_is_not_found(admin) -> None:
    for response in (
        admin.patch("/api/admin/leads/missing", json={"status": "contacted"}),
        admin.delete("/api/admin/leads/missing"),
    ):
        assert response.status_code == 404
        assert response.json() == {"detail": "lead not found", "code": "not_found"}
