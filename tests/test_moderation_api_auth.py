from __future__ import annotations

from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from app.moderation_api import build_app


def test_web_ui_has_accessible_editorial_controls(settings, service) -> None:
    client = TestClient(build_app(settings=settings, service=service))

    response = client.get("/")

    assert response.status_code == 200
    assert 'role="tablist"' in response.text
    assert 'aria-live="polite"' in response.text
    assert 'role="listbox"' in response.text
    assert "renderEditorialText" in response.text
    assert 'id="demoAccessBtn"' in response.text
    assert "alert(" not in response.text


def test_moderation_requires_auth(settings, service, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    app = build_app(settings=settings, service=service)
    client = TestClient(app)

    no_auth = client.post(
        "/moderation/decision",
        json={"draft_id": draft.draft_id, "request_id": "auth-1", "action": "approve"},
    )
    assert no_auth.status_code == 401

    with_auth = client.post(
        "/moderation/decision",
        headers={"X-Moderator-Token": settings.moderator_token},
        json={"draft_id": draft.draft_id, "request_id": "auth-2", "action": "approve"},
    )
    assert with_auth.status_code == 200


def test_login_session_allows_moderation_without_token(settings, service, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    app = build_app(settings=settings, service=service)
    client = TestClient(app)

    login = client.post(
        "/api/auth/login",
        json={"login": settings.moderator_login, "password": settings.moderator_password},
    )
    assert login.status_code == 200

    with_session = client.post(
        "/api/moderation/{draft_id}/approve".format(draft_id=draft.draft_id),
        json={"request_id": "cookie-auth-approve-1"},
    )
    assert with_session.status_code == 200
    assert with_session.json()["state"] == "approved"


def test_ops_endpoints_require_auth(settings, service) -> None:
    app = build_app(settings=settings, service=service)
    client = TestClient(app)

    no_auth = client.post("/ops/ingest")
    assert no_auth.status_code == 401

    with_auth = client.post("/ops/ingest", headers={"X-Moderator-Token": settings.moderator_token})
    assert with_auth.status_code == 200
    assert with_auth.json()["state"] == "awaiting_moderation"


def test_approve_after_sla_still_allowed(settings, service, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    service.db.conn.execute(
        "UPDATE post_drafts SET moderation_deadline_at = ? WHERE draft_id = ?",
        ((datetime.utcnow() - timedelta(minutes=1)).isoformat(), draft.draft_id),
    )
    service.db.conn.commit()
    client = TestClient(build_app(settings=settings, service=service))

    response = client.post(
        f"/api/moderation/{draft.draft_id}/approve",
        headers={"X-Moderator-Token": settings.moderator_token},
        json={"request_id": "late-approve-1"},
    )

    assert response.status_code == 200
    assert response.json()["state"] == "approved"
    row = service.db.conn.execute(
        "SELECT state FROM post_drafts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()
    assert row["state"] == "approved"


def test_reject_returns_rejected_and_writes_event(settings, service, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    client = TestClient(build_app(settings=settings, service=service))

    response = client.post(
        f"/api/moderation/{draft.draft_id}/reject",
        headers={"X-Moderator-Token": settings.moderator_token},
        json={"request_id": "reject-api-1", "comment_text": "not relevant"},
    )

    assert response.status_code == 200
    assert response.json()["state"] == "rejected"
    event = service.db.conn.execute(
        "SELECT action, comment_text FROM moderation_events WHERE request_id = ?",
        ("reject-api-1",),
    ).fetchone()
    assert (event["action"], event["comment_text"]) == ("reject", "not relevant")


def test_api_exposes_allowed_actions_and_titled_sources(
    settings,
    service,
    sample_raw_items,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    client = TestClient(build_app(settings=settings, service=service))
    headers = {"X-Moderator-Token": settings.moderator_token}

    pending = client.get("/api/moderation/pending", headers=headers)

    assert pending.status_code == 200
    item = next(
        item for item in pending.json()["items"] if item["draft_id"] == draft.draft_id
    )
    assert set(item["allowed_actions"]) == {"approve", "reject", "regenerate"}
    assert 900 <= item["body_length"] <= 1400
    assert item["image_url"]
    assert all(link["title"] != link["url"] for link in item["source_links"])


def test_repeated_status_action_returns_clear_conflict(
    settings,
    service,
    sample_raw_items,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    client = TestClient(build_app(settings=settings, service=service))
    headers = {"X-Moderator-Token": settings.moderator_token}
    first = client.post(
        f"/api/moderation/{draft.draft_id}/approve",
        headers=headers,
        json={"request_id": "approve-first"},
    )
    assert first.status_code == 200

    repeated = client.post(
        f"/api/moderation/{draft.draft_id}/approve",
        headers=headers,
        json={"request_id": "approve-second"},
    )

    assert repeated.status_code == 409
    assert repeated.json()["detail"] == "publication is already in status 'approved'"


def test_publish_endpoint_disables_repeated_publication(
    settings,
    service,
    sample_raw_items,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    service.moderate(
        draft.draft_id,
        request_id="publish-approve",
        action="approve",
        actor="moderator",
    )
    client = TestClient(build_app(settings=settings, service=service))
    headers = {"X-Moderator-Token": settings.moderator_token}
    first = client.post(
        f"/api/moderation/{draft.draft_id}/publish",
        headers=headers,
        json={},
    )
    assert first.status_code == 200

    repeated = client.post(
        f"/api/moderation/{draft.draft_id}/publish",
        headers=headers,
        json={},
    )
    assert repeated.status_code == 409
    assert repeated.json()["detail"] == "publication is already in status 'published'"
