from __future__ import annotations

import base64
import hashlib
import hmac
from datetime import timedelta

from fastapi.testclient import TestClient

from app.auth_sessions import decode_session_cookie, encode_session_cookie
from app.moderation_api import build_app
from app.time_utils import utc_now_naive


def _sign_in(client: TestClient, settings, sign_in) -> None:
    response = sign_in(client, settings.moderator_login, settings.moderator_password)
    assert response.status_code == 200


def _legacy_cookie(settings) -> str:
    """A correctly signed cookie in the format this service used to issue."""

    expires_at = int((utc_now_naive() + timedelta(hours=1)).timestamp())
    payload = f"moderator:{expires_at}:legacy-nonce".encode("utf-8")
    encoded = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    signature = hmac.new(
        settings.session_secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256
    ).hexdigest()
    return f"{encoded}.{signature}"


def test_signing_in_records_a_revocable_session(settings, service, sign_in) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    _sign_in(client, settings, sign_in)

    account_id = service.db.list_accounts()[0]["account_id"]
    sessions = service.db.list_account_sessions(account_id, "2000-01-01T00:00:00")

    assert len(sessions) == 1
    # Администратор обязан предъявить код, поэтому метод — не просто пароль.
    assert sessions[0]["auth_method"] == "password_2fa"
    # The row names the session; it never stores the cookie or anything that
    # could be replayed as one.
    assert "signature" not in sessions[0].keys()


def test_a_revoked_session_stops_working_on_the_next_request(settings, service, sign_in) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    _sign_in(client, settings, sign_in)
    assert client.get("/api/auth/session").json()["authenticated"] is True

    account_id = service.db.list_accounts()[0]["account_id"]
    service.db.revoke_account_sessions(account_id, "test", "admin_revoked")

    # This is what a stateless cookie could not do: the browser still holds a
    # correctly signed cookie and is nevertheless signed out.
    assert client.get("/api/auth/session").json()["authenticated"] is False
    assert client.get("/api/moderation/pending").status_code == 401


def test_logout_revokes_the_row_not_only_the_cookie(settings, service, sign_in) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    _sign_in(client, settings, sign_in)
    account_id = service.db.list_accounts()[0]["account_id"]

    assert client.post("/api/auth/logout", json={}).status_code == 200

    assert service.db.list_account_sessions(account_id, "2000-01-01T00:00:00") == []


def test_a_legacy_cookie_is_not_honoured(settings, service) -> None:
    client = TestClient(build_app(settings=settings, service=service))

    client.cookies.set(settings.session_cookie_name, _legacy_cookie(settings))

    # Authentically signed, but it names no row, so a replay cannot be told from
    # the original. Everyone signs in once more after the deploy.
    assert client.get("/api/auth/session").json()["authenticated"] is False


def test_a_tampered_or_foreign_cookie_is_rejected(settings) -> None:
    far_future = int((utc_now_naive() + timedelta(days=1)).timestamp())
    signed_elsewhere = encode_session_cookie("another-service-secret", "sid", far_future)
    mine = encode_session_cookie(settings.session_secret, "sid", far_future)
    body, _, _signature = mine.partition(".")

    assert decode_session_cookie(settings.session_secret, signed_elsewhere) is None
    assert decode_session_cookie(settings.session_secret, f"{body}.deadbeef") is None
    assert decode_session_cookie(settings.session_secret, "not-a-cookie") is None
    assert decode_session_cookie(settings.session_secret, "") is None
    # The one it should accept, so the negatives above mean something.
    assert decode_session_cookie(settings.session_secret, mine) == ("sid", far_future)


def test_a_cookie_past_its_expiry_is_rejected_before_touching_the_database(settings) -> None:
    expired = int((utc_now_naive() - timedelta(minutes=1)).timestamp())
    token = encode_session_cookie(settings.session_secret, "sid", expired)

    assert decode_session_cookie(settings.session_secret, token) is None


def test_last_seen_is_not_rewritten_on_every_request(settings, service, sign_in) -> None:
    settings.session_touch_interval_seconds = 3600
    client = TestClient(build_app(settings=settings, service=service))
    _sign_in(client, settings, sign_in)
    account_id = service.db.list_accounts()[0]["account_id"]
    first = service.db.list_account_sessions(account_id, "2000-01-01T00:00:00")[0]["last_seen_at"]

    for _ in range(5):
        client.get("/api/auth/session")

    unchanged = service.db.list_account_sessions(account_id, "2000-01-01T00:00:00")[0]["last_seen_at"]
    assert unchanged == first

    # With the interval at zero every request refreshes it, which is what the
    # sessions list needs when someone is actively watching it.
    settings.session_touch_interval_seconds = 0
    service.db.touch_session(
        service.db.list_account_sessions(account_id, "2000-01-01T00:00:00")[0]["session_id"],
        "2020-01-01T00:00:00",
    )
    client.get("/api/auth/session")
    refreshed = service.db.list_account_sessions(account_id, "2000-01-01T00:00:00")[0]["last_seen_at"]
    assert refreshed != "2020-01-01T00:00:00"


def test_console_lists_and_revokes_its_own_sessions(settings, service, sign_in) -> None:
    app = build_app(settings=settings, service=service)
    first = TestClient(app)
    second = TestClient(app)
    _sign_in(first, settings, sign_in)
    _sign_in(second, settings, sign_in)

    listing = first.get("/api/security/sessions").json()["items"]
    assert len(listing) == 2
    assert sum(1 for item in listing if item["current"]) == 1

    other = next(item for item in listing if not item["current"])
    revoked = first.post(f"/api/security/sessions/{other['session_id']}/revoke")

    assert revoked.status_code == 200
    assert revoked.json() == {"ok": True, "self": False}
    assert second.get("/api/auth/session").json()["authenticated"] is False
    assert first.get("/api/auth/session").json()["authenticated"] is True


def test_revoke_others_keeps_the_current_session(settings, service, sign_in) -> None:
    app = build_app(settings=settings, service=service)
    keeper = TestClient(app)
    doomed = TestClient(app)
    _sign_in(keeper, settings, sign_in)
    _sign_in(doomed, settings, sign_in)

    response = keeper.post("/api/security/sessions/revoke-others")

    assert response.json() == {"ok": True, "revoked": 1}
    assert keeper.get("/api/auth/session").json()["authenticated"] is True
    assert doomed.get("/api/auth/session").json()["authenticated"] is False


def test_revoking_an_unknown_session_is_a_404(settings, service, sign_in) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    _sign_in(client, settings, sign_in)

    assert client.post("/api/security/sessions/no-such-session/revoke").status_code == 404


def test_the_operations_token_cannot_reach_the_security_console(settings, service) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    headers = {"X-Moderator-Token": settings.moderator_token}

    # The shared token has no owner, so it must not be able to end a session or
    # read the addresses in the journal.
    assert client.get("/api/security/sessions", headers=headers).status_code == 403
    assert client.get("/api/security/events", headers=headers).status_code == 403
    assert client.get("/api/security/account", headers=headers).status_code == 403
    # It still works where it always did.
    assert client.post("/ops/ingest", headers=headers).status_code == 200
