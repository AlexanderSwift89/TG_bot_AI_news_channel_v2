from __future__ import annotations

import json
from datetime import timedelta

from fastapi.testclient import TestClient

from app.moderation_api import build_app
from app.security_audit import (
    EVENT_LOGIN_FAILED,
    EVENT_LOGIN_SUCCEEDED,
    EVENT_LOGOUT,
    OUTCOME_SUCCESS,
    SECURITY_PURGE_SETTING_KEY,
    purge_if_due,
    record_event,
)
from app.time_utils import utc_now_naive

# Anything that must never reach a journal row, whatever a future call site
# passes. The keys are checked, not the values, because the values are what a
# leak would look like.
SECRET_SHAPED_KEYS = ("password", "secret", "token", "code", "cookie", "hash")


def _sign_in(client: TestClient, settings, sign_in) -> None:
    sign_in(client, settings.moderator_login, settings.moderator_password)


def test_a_sign_in_and_a_sign_out_are_both_recorded(settings, service, sign_in) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    account_id = service.db.list_accounts()[0]["account_id"]

    _sign_in(client, settings, sign_in)
    assert client.post("/api/auth/logout", json={}).status_code == 200

    rows, _total = service.db.list_security_events(limit=50, account_id=account_id)
    types = [row["event_type"] for row in rows]

    assert EVENT_LOGIN_SUCCEEDED in types
    assert EVENT_LOGOUT in types
    # Both entries name the account, which is the whole point of the change: the
    # trail used to say only "moderator_web_user".
    assert all(row["account_id"] == account_id for row in rows if row["event_type"] in types)


def test_a_failed_sign_in_is_recorded_with_its_source(settings, service) -> None:
    client = TestClient(
        build_app(settings=settings, service=service), client=("203.0.113.7", 1)
    )

    client.post("/api/auth/login", json={"login": "ghost", "password": "nope"})

    rows, total = service.db.list_security_events(limit=10, event_type=EVENT_LOGIN_FAILED)
    assert total == 1
    assert rows[0]["outcome"] == "failure"
    assert rows[0]["login_attempted"] == "ghost"
    assert rows[0]["ip"] == "203.0.113.7"
    assert rows[0]["reason"] == "unknown_login"
    # The attempted password is not part of the record, under any key.
    assert "nope" not in json.dumps(dict(rows[0]))


def test_the_journal_never_stores_a_secret_shaped_value(settings, service) -> None:
    record_event(
        service.db,
        EVENT_LOGIN_SUCCEEDED,
        OUTCOME_SUCCESS,
        payload={
            "password": "hunter2",
            "session_token": "abc",
            "verification_code": "123456",
            "kept": "this one is fine",
        },
    )

    rows, _ = service.db.list_security_events(limit=1)
    payload = json.loads(rows[0]["payload_json"])

    # The rule is that callers do not pass secrets; this backstop means a future
    # call site cannot quietly turn the journal into a credential store.
    assert payload == {"kept": "this one is fine"}
    assert not any(key in payload for key in SECRET_SHAPED_KEYS)


def test_the_console_pages_and_filters_the_journal(settings, service, sign_in) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    for _ in range(3):
        client.post("/api/auth/login", json={"login": "ghost", "password": "nope"})
    _sign_in(client, settings, sign_in)

    page = client.get("/api/security/events", params={"limit": 2}).json()
    assert len(page["items"]) <= 2
    assert page["limit"] == 2
    assert page["offset"] == 0

    successes = client.get(
        "/api/security/events", params={"outcome": "success", "scope": "all"}
    ).json()
    assert successes["items"]
    assert {item["outcome"] for item in successes["items"]} == {"success"}


def test_retention_drops_old_rows_and_runs_at_most_hourly(settings, service) -> None:
    settings.security_audit_retention_days = 30
    record_event(service.db, EVENT_LOGIN_FAILED, "failure", login_attempted="old")
    stale = (utc_now_naive() - timedelta(days=60)).isoformat()
    # Only the row under test is backdated: the fixture's own bootstrap event is
    # in this table too, and aging it would make the count meaningless.
    service.db.conn.execute(
        "UPDATE security_events SET created_at = ? WHERE login_attempted = 'old'",
        (stale,),
    )
    service.db.conn.commit()
    record_event(service.db, EVENT_LOGIN_FAILED, "failure", login_attempted="fresh")

    first = purge_if_due(service.db, settings)

    assert first is not None
    assert first["events"] == 1
    rows, _total = service.db.list_security_events(limit=10, event_type=EVENT_LOGIN_FAILED)
    assert [row["login_attempted"] for row in rows] == ["fresh"]

    # Called again straight away it does nothing: the tick runs every 30 seconds
    # and this must not become a delete scan on each one.
    assert purge_if_due(service.db, settings) is None
    assert service.db.read_runtime_setting(SECURITY_PURGE_SETTING_KEY)


def test_retention_runs_from_the_scheduler_tick(settings, service) -> None:
    service.run_scheduler_tick()

    assert service.db.read_runtime_setting(SECURITY_PURGE_SETTING_KEY)


def test_journal_rows_survive_a_rebuild_of_the_app(settings, service, sign_in) -> None:
    first = TestClient(build_app(settings=settings, service=service))
    first.post("/api/auth/login", json={"login": "ghost", "password": "nope"})

    second = TestClient(build_app(settings=settings, service=service))
    _sign_in(second, settings, sign_in)
    events = second.get("/api/security/events", params={"scope": "all"}).json()["items"]

    # The journal is in SQLite, so a restart keeps the history the console shows.
    assert any(item["event_type"] == EVENT_LOGIN_FAILED for item in events)
