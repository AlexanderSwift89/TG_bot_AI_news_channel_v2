from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_GUEST, ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.moderation_api import build_app
from app.security_audit import EVENT_SESSION_REVOKED, purge_if_due
from app.time_utils import utc_now_naive

MODERATOR_PASSWORD = "a-moderator-password"
GUEST_PASSWORD = "a-guest-password"

HISTORY = "/api/admin/security/sessions"


@pytest.fixture()
def app(settings, service, email_outbox):
    return build_app(settings=settings, service=service)


@pytest.fixture()
def admin(app, settings, sign_in) -> TestClient:
    client = TestClient(app)
    sign_in(client, settings.moderator_login, settings.moderator_password)
    return client


def _account(service, login: str, role: str, password: str) -> str:
    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id,
        login=login,
        role=role,
        password_hash=hash_password(password),
        email=f"{login}@ainewsdesk.ru",
    )
    return account_id


@pytest.fixture()
def moderator(app, service, sign_in) -> TestClient:
    _account(service, "editor.one", ROLE_MODERATOR, MODERATOR_PASSWORD)
    client = TestClient(app)
    sign_in(client, "editor.one", MODERATOR_PASSWORD)
    return client


@pytest.fixture()
def guest(app, service, sign_in) -> TestClient:
    _account(service, "reader.one", ROLE_GUEST, GUEST_PASSWORD)
    client = TestClient(app)
    sign_in(client, "reader.one", GUEST_PASSWORD)
    return client


def _sessions(response) -> list[dict]:
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _only_session_of(service, login: str) -> str:
    account = service.db.find_account_by_login(login)
    rows, _ = service.db.list_sessions(
        now=utc_now_naive().isoformat(), limit=50, account_id=str(account["account_id"])
    )
    return str(rows[0]["session_id"])


# --- The history itself ----------------------------------------------------


def test_the_history_keeps_sessions_that_are_no_longer_live(admin, moderator, service) -> None:
    """Revoking a session must not remove it from the record.

    The row is the history: nothing else records that a session ever existed, so
    an administrator reconstructing an incident has only this to read.
    """

    live = _only_session_of(service, "editor.one")
    service.db.revoke_session(live, "admin:test", "admin_revoked")

    items = _sessions(admin.get(HISTORY, params={"status": "all"}))

    revoked = [item for item in items if item["session_id"] == live]
    assert len(revoked) == 1
    assert revoked[0]["status"] == "revoked"
    assert revoked[0]["login"] == "editor.one"
    assert revoked[0]["revoke_reason"] == "admin_revoked"


def test_the_status_filter_partitions_the_history(admin, moderator, guest, service) -> None:
    revoked_id = _only_session_of(service, "editor.one")
    service.db.revoke_session(revoked_id, "admin:test", "manual")
    expired_id = _only_session_of(service, "reader.one")
    service.db.conn.execute(
        "UPDATE moderator_sessions SET expires_at = ? WHERE session_id = ?",
        ((utc_now_naive() - timedelta(hours=1)).isoformat(), expired_id),
    )
    service.db.conn.commit()

    def ids(status: str) -> set[str]:
        listing = admin.get(HISTORY, params={"status": status, "limit": 100})
        return {item["session_id"] for item in _sessions(listing)}

    active, revoked, expired, everything = ids("active"), ids("revoked"), ids("expired"), ids("all")

    assert revoked == {revoked_id}
    assert expired == {expired_id}
    assert active & revoked == set()
    assert active & expired == set()
    assert active | revoked | expired == everything


def test_the_default_listing_is_the_live_one(admin, moderator, service) -> None:
    revoked_id = _only_session_of(service, "editor.one")
    service.db.revoke_session(revoked_id, "admin:test", "manual")

    items = _sessions(admin.get(HISTORY))

    assert all(item["status"] == "active" for item in items)
    assert revoked_id not in {item["session_id"] for item in items}


def test_an_account_filter_narrows_the_history(admin, moderator, guest, service) -> None:
    account = service.db.find_account_by_login("editor.one")

    items = _sessions(
        admin.get(HISTORY, params={"status": "all", "account_id": account["account_id"]})
    )

    assert items
    assert {item["login"] for item in items} == {"editor.one"}


# --- The date filter -------------------------------------------------------


def test_the_period_filter_includes_the_minute_the_session_started(
    admin, moderator, service
) -> None:
    """The bound the reader typed has to include what happened inside that minute.

    `created_at` is stored with microseconds and compared as a string, so an
    inclusive upper bound of the same minute would silently exclude every session
    opened during it -- the exact minute the reader is most likely to type.
    """

    session_id = _only_session_of(service, "editor.one")
    created = service.db.find_session(session_id)["created_at"]
    minute = str(created)[:16]

    items = _sessions(
        admin.get(HISTORY, params={"status": "all", "date_from": minute, "date_to": minute})
    )

    assert session_id in {item["session_id"] for item in items}


def test_a_period_that_ended_before_the_session_finds_nothing(admin, moderator, service) -> None:
    yesterday = (utc_now_naive() - timedelta(days=1)).isoformat(timespec="minutes")

    items = _sessions(admin.get(HISTORY, params={"status": "all", "date_to": yesterday}))

    assert items == []


@pytest.mark.parametrize(
    "params",
    [
        {"date_from": "not-a-moment"},
        {"date_to": "2026-13-45T99:99"},
        {"status": "everything"},
    ],
)
def test_a_filter_the_service_cannot_read_is_refused(admin, params) -> None:
    assert admin.get(HISTORY, params=params).status_code == 422


# --- Paging ----------------------------------------------------------------


def test_the_listing_pages_without_repeating_a_row(admin, moderator, guest) -> None:
    """`moderator_sessions` has no autoincrement key, so the sort needs a tie-break.

    Two sessions can share a `created_at`; ordering by it alone lets OFFSET paging
    return one row twice and never show another.
    """

    first = admin.get(HISTORY, params={"status": "all", "limit": 100}).json()
    total = first["total"]
    assert total >= 3

    seen: list[str] = []
    for offset in range(total):
        page = admin.get(HISTORY, params={"status": "all", "limit": 1, "offset": offset}).json()
        assert page["total"] == total
        seen.extend(item["session_id"] for item in page["items"])

    assert len(seen) == total
    assert len(set(seen)) == total


# --- Ending someone elses session ------------------------------------------


def test_an_admin_ends_one_session_of_another_account(admin, moderator, service) -> None:
    session_id = _only_session_of(service, "editor.one")

    response = admin.post(f"{HISTORY}/{session_id}/revoke")

    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "self": False}
    # The point of the feature: the other browser stops working immediately.
    assert moderator.get("/api/security/sessions").status_code == 401

    account = service.db.find_account_by_login("editor.one")
    events, _ = service.db.list_security_events(limit=50, event_type=EVENT_SESSION_REVOKED)
    revoked = [row for row in events if row["target_account_id"] == account["account_id"]]
    assert revoked, "the administrator's action has to be journalled against its target"
    assert session_id in revoked[0]["payload_json"]
    assert revoked[0]["reason"] == "admin_revoked"


def test_ending_the_same_session_twice_is_refused(admin, moderator, service) -> None:
    session_id = _only_session_of(service, "editor.one")
    assert admin.post(f"{HISTORY}/{session_id}/revoke").status_code == 200

    repeated = admin.post(f"{HISTORY}/{session_id}/revoke")

    assert repeated.status_code == 409
    assert repeated.json()["detail"] == "session is already revoked"


def test_ending_a_session_nobody_has_is_a_404(admin) -> None:
    response = admin.post(f"{HISTORY}/deadbeef/revoke")

    assert response.status_code == 404
    assert response.json()["detail"] == "session is not available"


def test_an_admin_ending_their_own_session_is_signed_out(admin, settings) -> None:
    own = admin.get("/api/security/sessions").json()["items"][0]["session_id"]

    response = admin.post(f"{HISTORY}/{own}/revoke")

    assert response.json() == {"ok": True, "self": True}
    assert settings.session_cookie_name in response.headers.get("set-cookie", "")
    assert admin.get("/api/auth/session").json()["authenticated"] is False


# --- Who may look ----------------------------------------------------------


@pytest.mark.parametrize("role", ["moderator", "guest"])
def test_the_history_is_closed_to_everyone_but_an_administrator(
    role, admin, moderator, guest, request
) -> None:
    client = request.getfixturevalue(role)
    someone_elses = admin.get("/api/security/sessions").json()["items"][0]["session_id"]

    listing = client.get(HISTORY)
    revoke = client.post(f"{HISTORY}/{someone_elses}/revoke")

    assert listing.status_code == 403
    assert revoke.status_code == 403
    assert listing.json()["detail"] == "administrator role is required"


def test_the_operations_token_cannot_reach_the_history(app, settings) -> None:
    """The shared token is an integration credential, not a person.

    It issues no session row, so it has no history of its own and no business
    reading anyone else's.
    """

    client = TestClient(app)

    response = client.get(HISTORY, headers={"X-Moderator-Token": settings.moderator_token})

    assert response.status_code == 403


@pytest.mark.parametrize("role", ["moderator", "guest"])
def test_a_signed_in_account_only_ever_reaches_its_own_sessions(
    role, admin, moderator, guest, request
) -> None:
    """The self-service routes are the whole enforcement of "only your own".

    Listing is filtered by account and the revoke answers 404 for anything else,
    so neither role can read nor end a session that is not theirs.
    """

    client = request.getfixturevalue(role)
    mine = {item["session_id"] for item in client.get("/api/security/sessions").json()["items"]}
    everyone = {
        item["session_id"]
        for item in _sessions(admin.get(HISTORY, params={"status": "all", "limit": 100}))
    }
    someone_elses = sorted(everyone - mine)
    assert someone_elses, "the fixtures must leave at least one foreign session to try"

    refused = client.post(f"/api/security/sessions/{someone_elses[0]}/revoke")

    assert refused.status_code == 404
    assert refused.json()["detail"] == "session is not available"
    # A 404 that quietly revoked anyway would be worse than a 403.
    assert admin.get("/api/security/sessions").status_code == 200


# --- Retention -------------------------------------------------------------


def test_the_history_is_pruned_on_its_own_window(settings, service, moderator) -> None:
    settings.session_history_retention_days = 30
    session_id = _only_session_of(service, "editor.one")
    service.db.conn.execute(
        "UPDATE moderator_sessions SET expires_at = ? WHERE session_id = ?",
        ((utc_now_naive() - timedelta(days=45)).isoformat(), session_id),
    )
    service.db.conn.commit()

    purge_if_due(service.db, settings)

    assert service.db.find_session(session_id) is None


def test_a_session_inside_the_window_survives_the_purge(settings, service, moderator) -> None:
    settings.session_history_retention_days = 30
    session_id = _only_session_of(service, "editor.one")
    service.db.conn.execute(
        "UPDATE moderator_sessions SET expires_at = ? WHERE session_id = ?",
        ((utc_now_naive() - timedelta(days=5)).isoformat(), session_id),
    )
    service.db.conn.commit()

    purge_if_due(service.db, settings)

    assert service.db.find_session(session_id) is not None
