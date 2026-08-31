from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import Settings
from app.moderation_api import build_app, verify_password


def _production_settings() -> Settings:
    return Settings(
        app_env="production",
        demo_login_enabled=False,
        cors_allow_origins=["https://signal-desk.example"],
        moderator_password_hash=f"pbkdf2_sha256$390000$salt${'0' * 64}",
        moderator_token="production-operations-token",
        session_secret="a-production-session-secret-over-32-characters",
        session_cookie_secure=True,
    )


def test_web_ui_has_accessible_editorial_controls(settings, service) -> None:
    client = TestClient(build_app(settings=settings, service=service))

    response = client.get("/")

    assert response.status_code == 200
    assert 'lang="ru"' in response.text
    assert "AI News Desk" in response.text
    assert "Signal Desk" not in response.text
    assert 'id="authDialog"' in response.text
    assert "Вход для редакции" in response.text
    assert 'id="openSignInBtn"' in response.text
    assert 'class="session-bar hidden"' in response.text or "session-bar hidden" in response.text
    assert 'role="tablist"' in response.text
    assert 'aria-live="polite"' in response.text
    assert 'role="listbox"' in response.text
    assert "renderEditorialText" in response.text
    assert 'id="demoAccessBtn"' in response.text
    assert 'id="dailySummaryGuest"' not in response.text
    assert 'id="tab-moderation" data-tab="moderation"' in response.text
    assert 'class="tab restricted hidden" id="tab-moderation"' in response.text
    assert 'class="tabs hidden" id="primaryTabs"' in response.text
    assert ">Editorial desk</button>" in response.text
    assert ">Release control</button>" in response.text
    assert "alert(" not in response.text
    assert 'rel="icon"' in response.text
    assert 'href="/icon-192.png"' in response.text
    assert 'sizes="192x192"' in response.text


def test_brand_assets_are_served(settings, service) -> None:
    client = TestClient(build_app(settings=settings, service=service))

    svg = client.get("/favicon.svg")
    ico = client.get("/favicon.ico")
    png = client.get("/icon-192.png")
    manifest = client.get("/site.webmanifest")
    apple = client.get("/apple-touch-icon.png")

    assert svg.status_code == 200
    assert "image/svg+xml" in svg.headers["content-type"]
    assert ico.status_code == 200
    assert png.status_code == 200
    assert png.headers["content-type"].startswith("image/png")
    assert manifest.status_code == 200
    assert "AI News Desk" in manifest.text
    assert apple.status_code == 200
    assert apple.headers["content-type"].startswith("image/png")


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


def test_session_endpoint_reports_guest_then_moderator(settings, service) -> None:
    client = TestClient(build_app(settings=settings, service=service))

    assert client.get("/api/auth/session").json() == {
        "authenticated": False,
        "role": "guest",
    }
    login = client.post(
        "/api/auth/login",
        json={"login": settings.moderator_login, "password": settings.moderator_password},
    )
    assert login.status_code == 200
    assert client.get("/api/auth/session").json() == {
        "authenticated": True,
        "role": "moderator",
    }
    assert client.post("/api/auth/logout", json={}).status_code == 200
    assert client.get("/api/auth/session").json() == {
        "authenticated": False,
        "role": "guest",
    }


def test_tampered_session_cookie_is_rejected(settings, service) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    assert client.post(
        "/api/auth/login",
        json={"login": settings.moderator_login, "password": settings.moderator_password},
    ).status_code == 200
    cookie = client.cookies.get(settings.session_cookie_name)
    assert cookie
    client.cookies.set(settings.session_cookie_name, f"{cookie}tampered")

    assert client.get("/api/moderation/pending").status_code == 401


def test_session_mutation_rejects_untrusted_browser_origin(settings, service, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    client = TestClient(build_app(settings=settings, service=service))
    assert client.post(
        "/api/auth/login",
        json={"login": settings.moderator_login, "password": settings.moderator_password},
    ).status_code == 200

    response = client.post(
        f"/api/moderation/{draft.draft_id}/approve",
        headers={"Origin": "https://evil.example"},
        json={"request_id": "untrusted-origin"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "origin is not allowed"


def test_hashed_moderator_password_is_supported(service) -> None:
    salt = "test-salt"
    iterations = 120_000
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        b"production-password",
        salt.encode("utf-8"),
        iterations,
    ).hex()
    encoded = f"pbkdf2_sha256${iterations}${salt}${digest}"
    settings = Settings(
        sqlite_path=":memory:",
        moderator_token="test-token",
        moderator_password_hash=encoded,
    )
    client = TestClient(build_app(settings=settings, service=service))

    assert verify_password("production-password", encoded) is True
    assert verify_password("wrong-password", encoded) is False
    assert client.post(
        "/api/auth/login",
        json={"login": settings.moderator_login, "password": "production-password"},
    ).status_code == 200


def test_runtime_config_exposes_environment_safe_ui_settings(settings, service) -> None:
    settings.public_api_base_url = "https://api.signal-desk.example/"
    settings.demo_login_enabled = False
    client = TestClient(build_app(settings=settings, service=service))

    response = client.get("/runtime-config.js")

    assert response.status_code == 200
    assert '"apiBaseUrl": "https://api.signal-desk.example"' in response.text
    assert '"demoLoginEnabled": false' in response.text
    assert response.headers["cache-control"] == "no-store"


def test_healthcheck_verifies_database_connection(settings, service) -> None:
    client = TestClient(build_app(settings=settings, service=service))

    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_production_rejects_demo_auth_defaults() -> None:
    with pytest.raises(ValidationError, match="demo_login_enabled must be false"):
        Settings(app_env="production")


def test_production_accepts_hardened_auth_and_exact_https_origin() -> None:
    settings = _production_settings()

    assert settings.app_env == "production"


def test_production_disables_interactive_api_docs(service) -> None:
    client = TestClient(build_app(settings=_production_settings(), service=service))

    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_login_is_throttled_after_repeated_failures(settings, service) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    payload = {"login": settings.moderator_login, "password": "wrong-password"}

    for _ in range(5):
        assert client.post("/api/auth/login", json=payload).status_code == 401

    blocked = client.post("/api/auth/login", json=payload)
    assert blocked.status_code == 429
    assert blocked.headers["retry-after"] == "900"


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
        (
            (datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)).isoformat(),
            draft.draft_id,
        ),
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
    assert set(item["allowed_actions"]) == {
        "approve",
        "reject",
        "regenerate",
        "regenerate_image",
    }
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
