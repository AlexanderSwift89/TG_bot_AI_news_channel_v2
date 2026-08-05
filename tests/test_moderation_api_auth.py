from __future__ import annotations

from fastapi.testclient import TestClient

from app.moderation_api import build_app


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


def test_ops_endpoints_require_auth(settings, service) -> None:
    app = build_app(settings=settings, service=service)
    client = TestClient(app)

    no_auth = client.post("/ops/ingest")
    assert no_auth.status_code == 401

    with_auth = client.post("/ops/ingest", headers={"X-Moderator-Token": settings.moderator_token})
    assert with_auth.status_code == 200
    assert with_auth.json()["state"] == "awaiting_moderation"
