from __future__ import annotations

from fastapi.testclient import TestClient

from app.moderation_api import build_app
from app.security_audit import (
    EVENT_LOGIN_FAILED,
    EVENT_LOGIN_THROTTLED,
    resolve_client_ip,
)


def _wrong_password(settings) -> dict[str, str]:
    return {"login": settings.moderator_login, "password": "wrong-password"}


def test_throttle_survives_a_process_restart(settings, service) -> None:
    """The point of moving the counter out of process memory.

    The old counter was a dictionary inside `build_app`, so restarting the
    container cleared every lockout. Rebuilding the app over the same database
    is what a restart looks like from the outside.
    """

    first_boot = TestClient(build_app(settings=settings, service=service))
    for _ in range(settings.login_attempt_limit):
        assert first_boot.post("/api/auth/login", json=_wrong_password(settings)).status_code == 401

    second_boot = TestClient(build_app(settings=settings, service=service))
    blocked = second_boot.post("/api/auth/login", json=_wrong_password(settings))

    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) > 0


def test_a_throttled_attempt_does_not_extend_its_own_lockout(settings, service) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    for _ in range(settings.login_attempt_limit):
        client.post("/api/auth/login", json=_wrong_password(settings))

    first = client.post("/api/auth/login", json=_wrong_password(settings))
    second = client.post("/api/auth/login", json=_wrong_password(settings))

    assert (first.status_code, second.status_code) == (429, 429)
    # A refused attempt is journalled under its own type, so it never feeds the
    # counter -- otherwise retrying during a lockout would extend it forever.
    failures = service.db.count_security_events(EVENT_LOGIN_FAILED, "2000-01-01T00:00:00")
    throttled = service.db.count_security_events(EVENT_LOGIN_THROTTLED, "2000-01-01T00:00:00")
    assert failures == settings.login_attempt_limit
    assert throttled == 2


def test_the_correct_password_still_works_below_the_limit(settings, service, sign_in) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    for _ in range(settings.login_attempt_limit - 1):
        client.post("/api/auth/login", json=_wrong_password(settings))

    response = sign_in(client, settings.moderator_login, settings.moderator_password)

    assert response.status_code == 200


def test_an_unknown_login_is_counted_and_answered_the_same_way(settings, service) -> None:
    client = TestClient(build_app(settings=settings, service=service))

    response = client.post("/api/auth/login", json={"login": "ghost", "password": "whatever"})

    # Same status and same message as a wrong password: the response must not
    # reveal which logins exist.
    assert response.status_code == 401
    assert response.json()["detail"] == "invalid credentials"
    assert service.db.count_security_events(
        EVENT_LOGIN_FAILED, "2000-01-01T00:00:00", login_attempted="ghost"
    ) == 1


def test_the_login_bucket_blocks_an_attacker_who_rotates_addresses(settings, service) -> None:
    settings.trusted_proxy_ips = ["127.0.0.1"]
    client = TestClient(build_app(settings=settings, service=service), client=("127.0.0.1", 1))

    for attempt in range(settings.login_attempt_limit):
        response = client.post(
            "/api/auth/login",
            json=_wrong_password(settings),
            headers={"X-Forwarded-For": f"203.0.113.{attempt}"},
        )
        assert response.status_code == 401

    # Every attempt came from a different address, so only the per-login bucket
    # can catch this.
    blocked = client.post(
        "/api/auth/login",
        json=_wrong_password(settings),
        headers={"X-Forwarded-For": "203.0.113.250"},
    )
    assert blocked.status_code == 429


def test_forwarded_for_is_believed_only_from_a_trusted_proxy() -> None:
    trusted = ["10.0.0.0/8"]

    # Behind our own proxy: the header names the real caller.
    assert resolve_client_ip("10.1.2.3", "203.0.113.9", trusted) == "203.0.113.9"
    # The last hop is the address that proxy actually saw; earlier ones are
    # attacker-controlled.
    assert resolve_client_ip("10.1.2.3", "198.51.100.7, 203.0.113.9", trusted) == "203.0.113.9"
    # From anywhere else the header is ignored, or anyone could mint buckets.
    assert resolve_client_ip("203.0.113.5", "10.0.0.1", trusted) == "203.0.113.5"
    # With no proxy configured the socket peer is the client.
    assert resolve_client_ip("203.0.113.5", "10.0.0.1", []) == "203.0.113.5"
    assert resolve_client_ip(None, None, trusted) is None


def test_a_spoofed_forwarded_for_cannot_dodge_the_address_bucket(settings, service) -> None:
    # No trusted proxies configured, which is the default and the local-run case.
    client = TestClient(build_app(settings=settings, service=service), client=("203.0.113.5", 1))

    for attempt in range(settings.login_attempt_limit):
        client.post(
            "/api/auth/login",
            json={"login": f"ghost{attempt}", "password": "wrong"},
            headers={"X-Forwarded-For": f"198.51.100.{attempt}"},
        )

    # Each attempt used a different login and a different forged header, so only
    # the socket peer ties them together.
    blocked = client.post(
        "/api/auth/login",
        json={"login": "ghost-final", "password": "wrong"},
        headers={"X-Forwarded-For": "198.51.100.250"},
    )
    assert blocked.status_code == 429
