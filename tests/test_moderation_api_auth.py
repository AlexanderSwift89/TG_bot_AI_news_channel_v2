from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.auth_passwords import verify_password
from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.moderation_api import build_app
from app.service import AINewsService
from tests import _frontend as fe


def _production_settings() -> Settings:
    return Settings(
        app_env="production",
        cors_allow_origins=["https://signal-desk.example"],
        moderator_password_hash=f"pbkdf2_sha256$390000$salt${'0' * 64}",
        moderator_token="production-operations-token",
        moderator_password="a-real-production-password",
        session_secret="a-production-session-secret-over-32-characters",
        session_cookie_secure=True,
        trusted_proxy_ips=["10.0.0.0/8"],
        # Without a transport there is no way to change a password and no second
        # factor, so production requires one.
        smtp_host="postbox.cloud.yandex.net",
        smtp_from="desk@ainewsdesk.example",
        frontend_base_url="https://ainewsdesk.example",
        admin_email="desk-admin@ainewsdesk.example",
        # A production instance with the scheduler off publishes nothing and
        # stops purging the security journal, and neither is visible from
        # outside. It is reported rather than refused -- see
        # `tests/test_production_config.py` for why the difference matters.
        scheduler_enabled=True,
    )


def test_web_ui_has_accessible_editorial_controls(settings, service) -> None:
    client = TestClient(build_app(settings=settings, service=service))

    response = client.get("/")

    assert response.status_code == 200
    # The served document is the file on disk; the script it links is read
    # through the helper below, where the behavioural assertions look.
    assert response.text.replace("\r\n", "\n") == fe.index()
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
    assert "renderEditorialText" in fe.document()  # the script the document links
    # The demo sign-in shipped `moderator`/`stage1-demo` as literals in the
    # bundle that is published to the static host, hidden only by a client-side
    # flag. It is gone rather than gated.
    assert 'id="demoAccessBtn"' not in response.text
    assert "stage1-demo" not in fe.document()
    assert 'id="dailySummaryGuest"' not in response.text
    assert 'id="tab-moderation" data-tab="moderation"' in response.text
    assert 'class="tab restricted hidden" id="tab-moderation"' in response.text
    assert 'class="tabs hidden" id="primaryTabs"' in response.text
    assert ">Editorial desk</button>" in response.text
    assert ">Release control</button>" in response.text
    assert "alert(" not in fe.document()
    assert 'rel="icon"' in response.text
    assert 'href="/icon-192.png"' in response.text
    assert 'sizes="192x192"' in response.text


def test_brand_assets_are_served(settings, service) -> None:
    client = TestClient(build_app(settings=settings, service=service))

    ico = client.get("/favicon.ico")
    png = client.get("/icon-192.png")
    manifest = client.get("/site.webmanifest")
    apple = client.get("/apple-touch-icon.png")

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


def test_login_session_allows_moderation_without_token(settings, service, sample_raw_items, sign_in) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    app = build_app(settings=settings, service=service)
    client = TestClient(app)

    login = sign_in(client, settings.moderator_login, settings.moderator_password)
    assert login.status_code == 200

    with_session = client.post(
        "/api/moderation/{draft_id}/approve".format(draft_id=draft.draft_id),
        json={"request_id": "cookie-auth-approve-1"},
    )
    assert with_session.status_code == 200
    assert with_session.json()["state"] == "approved"


def test_session_endpoint_reports_guest_then_moderator(settings, service, sign_in) -> None:
    client = TestClient(build_app(settings=settings, service=service))

    # The guest shape: the public page reads it on every load. `password_reset`
    # tells the sign-in dialog whether «Забыли пароль?» exists
    # (`moderator-password-recovery-v1`); off unless PASSWORD_RESET_ENABLED.
    assert client.get("/api/auth/session").json() == {
        "authenticated": False,
        "role": "guest",
        "password_reset": False,
    }
    login = sign_in(client, settings.moderator_login, settings.moderator_password)
    assert login.status_code == 200

    session = client.get("/api/auth/session").json()
    assert session["authenticated"] is True
    # The bootstrap account is an administrator: somebody has to be able to grant
    # access to the second account.
    assert session["role"] == "admin"
    # Администратор обязан предъявить код с почты, поэтому метод входа
    # именно составной.
    assert session["auth_method"] == "password_2fa"
    assert session["account"]["login"] == settings.moderator_login
    assert "password_hash" not in session["account"]

    assert client.post("/api/auth/logout", json={}).status_code == 200
    assert client.get("/api/auth/session").json() == {
        "authenticated": False,
        "role": "guest",
        "password_reset": False,
    }


def test_tampered_session_cookie_is_rejected(settings, service, sign_in) -> None:
    """The request must carry the tampered cookie alone.

    `client.cookies.set` without the server's domain does not replace the
    cookie the login set: it adds a second one of the same name, the request
    carries both, Starlette keeps the last, and which one is last is the
    client's choice. httpx2 2.16.0 put the genuine cookie last, so the test
    read a signed-in 200 and the CI of 2026-10-22 went red with no change in
    the server. The login's cookie is removed first, and the jar is checked
    to hold the tampered value only.
    """

    client = TestClient(build_app(settings=settings, service=service))
    sign_in(client, settings.moderator_login, settings.moderator_password)
    cookie = client.cookies.get(settings.session_cookie_name)
    assert cookie
    client.cookies.delete(settings.session_cookie_name)
    client.cookies.set(settings.session_cookie_name, f"{cookie}tampered")
    assert [item.value for item in client.cookies.jar if item.name == settings.session_cookie_name] == [
        f"{cookie}tampered"
    ]

    assert client.get("/api/moderation/pending").status_code == 401


def test_session_mutation_rejects_untrusted_browser_origin(settings, service, sample_raw_items, sign_in) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    client = TestClient(build_app(settings=settings, service=service))
    sign_in(client, settings.moderator_login, settings.moderator_password)

    response = client.post(
        f"/api/moderation/{draft.draft_id}/approve",
        headers={"Origin": "https://evil.example"},
        json={"request_id": "untrusted-origin"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "origin is not allowed"


def test_hashed_moderator_password_is_supported() -> None:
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
        content_provider="local",
        image_provider="local",
        source_provider="local",
        moderator_password_hash=encoded,
    )
    # The service has to be built from these settings rather than reusing the
    # shared fixture: the configured hash reaches login by seeding the account
    # row at startup, and the fixture's database was already seeded from its own.
    service = AINewsService(
        settings=settings,
        db=Database(settings.sqlite_path),
        generator=ContentGenerator(settings=settings),
    )
    client = TestClient(build_app(settings=settings, service=service))

    assert verify_password("production-password", encoded) is True
    assert verify_password("wrong-password", encoded) is False
    # Пароль верный, но администратору его недостаточно: ответ — вызов кода,
    # а не сессия. Именно это и подтверждает, что настроенный хеш дошёл до входа.
    challenge = client.post(
        "/api/auth/login",
        json={"login": settings.moderator_login, "password": "production-password"},
    )
    assert challenge.status_code == 202
    assert challenge.json()["status"] == "2fa_required"
    assert client.post(
        "/api/auth/login",
        json={"login": settings.moderator_login, "password": "wrong-password"},
    ).status_code == 401


def test_runtime_config_exposes_environment_safe_ui_settings(settings, service) -> None:
    settings.public_api_base_url = "https://api.signal-desk.example/"
    client = TestClient(build_app(settings=settings, service=service))

    response = client.get("/runtime-config.js")

    assert response.status_code == 200
    assert '"apiBaseUrl": "https://api.signal-desk.example"' in response.text
    assert "demoLoginEnabled" not in response.text
    assert "yandexLoginEnabled" in response.text
    assert response.headers["cache-control"] == "no-store"


def test_healthcheck_verifies_database_connection(settings, service) -> None:
    client = TestClient(build_app(settings=settings, service=service))

    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_production_rejects_auth_defaults() -> None:
    # The published defaults must never survive into a production deployment.
    with pytest.raises(ValidationError, match="moderator_password_hash must be configured"):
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
    # `Retry-After` — это время до устаревания самой старой неудачи в окне, а не
    # само окно: оно уменьшается по мере того, как попытки стареют. Проверять
    # точное значение значило бы проверять, насколько быстро выполнился тест.
    retry_after = int(blocked.headers["retry-after"])
    window_seconds = settings.login_attempt_window_minutes * 60
    assert 0 < retry_after <= window_seconds


def test_ops_endpoints_require_auth(settings, service) -> None:
    app = build_app(settings=settings, service=service)
    client = TestClient(app)

    no_auth = client.post("/ops/ingest")
    assert no_auth.status_code == 401

    with_auth = client.post("/ops/ingest", headers={"X-Moderator-Token": settings.moderator_token})
    assert with_auth.status_code == 200
    assert with_auth.json()["state"] == "awaiting_moderation"


def test_approve_after_sla_still_allowed(settings, service, sample_raw_items, signed_client) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    service.db.conn.execute(
        "UPDATE post_drafts SET moderation_deadline_at = ? WHERE draft_id = ?",
        (
            (datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)).isoformat(),
            draft.draft_id,
        ),
    )
    service.db.conn.commit()
    client = signed_client(build_app(settings=settings, service=service), service)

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
        "select_image",
        "regenerate_translation",
        "review",
        "edit",
    }
    assert 900 <= item["body_length"] <= 1400
    assert item["image_url"]
    assert all(link["title"] != link["url"] for link in item["source_links"])


def test_repeated_status_action_returns_clear_conflict(settings,
    service,
    sample_raw_items,
    signed_client,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    client = signed_client(build_app(settings=settings, service=service), service)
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


def test_publish_endpoint_disables_repeated_publication(settings,
    service,
    sample_raw_items,
    signed_client,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    service.moderate(
        draft.draft_id,
        request_id="publish-approve",
        action="approve",
        actor="moderator",
    )
    client = signed_client(build_app(settings=settings, service=service), service)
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


def test_production_rejects_a_mutation_with_no_origin(service) -> None:
    """The pre-existing CSRF hole: a missing `Origin` skipped the check entirely.

    A cross-site form post can be crafted without one and would still carry the
    session cookie. Browsers always send `Origin` on a cross-origin POST and
    `Sec-Fetch-Site` on every fetch, so requiring one of them costs nothing real.
    """

    client = TestClient(build_app(settings=_production_settings(), service=service))
    client.cookies.set("ai_news_session", "irrelevant-the-check-runs-first")

    refused = client.post("/api/auth/login", json={"login": "x", "password": "y"})
    assert refused.status_code == 403
    assert refused.json()["detail"] == "origin is not allowed"

    # A real browser's fetch carries `Sec-Fetch-Site` and gets through to the
    # credential check, which is what should reject it.
    allowed = client.post(
        "/api/auth/login",
        json={"login": "x", "password": "y"},
        headers={"Sec-Fetch-Site": "same-site"},
    )
    assert allowed.status_code == 401


def test_development_still_accepts_a_bare_request(settings, service) -> None:
    # Enforcing this outside production would break `curl` against a local run
    # and every existing test, for no gain: the exposure is the deployed site.
    client = TestClient(build_app(settings=settings, service=service))

    response = client.post("/api/auth/login", json={"login": "x", "password": "y"})

    assert response.status_code == 401
