"""Every writer of the accounts module takes `db.lock` itself.

The routes of `app/api/accounts.py` -- sign-in, session issue and revoke,
account edits, invitations, external identities, verification codes -- run on
HTTP threads that hold no lock of their own, and all of them share the one
SQLite connection. A `commit()` from such a thread commits whatever half-written
transaction the scheduler thread holds under `db.lock`, and the scheduler's
rollback then undoes nothing. `insert_security_event`, `load_active_session`
and `touch_session` already follow the rule; this test holds the rest of the
module to it (platform queue item U-1).

Each case: a thread that calls the writer while the test holds the lock must
wait; once the lock is released the write goes through; and a caller that
already holds the lock is not blocked (`RLock`).
"""

from __future__ import annotations

import threading
from collections.abc import Callable

import pytest

from app.db import Database
from app.time_utils import utc_now_naive

FAR_FUTURE = "2999-01-01T00:00:00"


def _database() -> Database:
    db = Database(":memory:")
    db.init_schema()
    db.insert_account("acc-1", "one", "moderator", "hash", email="one@example.test")
    db.insert_account("acc-2", "two", "moderator", "hash", email="two@example.test")
    db.insert_session("sess-1", "acc-1", FAR_FUTURE, "password")
    db.insert_session("sess-2", "acc-1", FAR_FUTURE, "password")
    db.insert_identity("acc-1", "yandex", "subject-1")
    db.insert_oauth_state("state-1", "yandex", "login", "verifier", "/", FAR_FUTURE)
    db.insert_challenge("ch-1", "login", "acc-1", "one@example.test", "code-hash", FAR_FUTURE, 5)
    db.insert_challenge("ch-2", "login", "acc-1", "one@example.test", "code-hash", FAR_FUTURE, 5)
    return db


def _identity_id(db: Database) -> int:
    row = db.find_identity("yandex", "subject-1")
    assert row is not None
    return int(row["id"])


WRITERS: dict[str, Callable[[Database], object]] = {
    "insert_account": lambda db: db.insert_account("acc-3", "three", "guest", None),
    "update_account": lambda db: db.update_account("acc-1", display_name="One"),
    "insert_session": lambda db: db.insert_session("sess-3", "acc-2", FAR_FUTURE, "password"),
    "revoke_session": lambda db: db.revoke_session("sess-1", "acc-1", "logout"),
    "revoke_account_sessions": lambda db: db.revoke_account_sessions("acc-1", "admin", "manual"),
    "insert_identity": lambda db: db.insert_identity("acc-2", "yandex", "subject-2"),
    "touch_identity_login": lambda db: db.touch_identity_login(_identity_id(db)),
    "delete_identity": lambda db: db.delete_identity("acc-1", "yandex"),
    "insert_oauth_state": lambda db: db.insert_oauth_state("state-2", "yandex", "login", "v", "/", FAR_FUTURE),
    "take_oauth_state": lambda db: db.take_oauth_state("state-1", utc_now_naive().isoformat()),
    "delete_account_oauth_states": lambda db: db.delete_account_oauth_states("acc-1"),
    "insert_challenge": lambda db: db.insert_challenge("ch-3", "login", "acc-2", "two@example.test", "h", FAR_FUTURE, 5),
    "consume_challenge": lambda db: db.consume_challenge("ch-1", "verified"),
    "supersede_challenges": lambda db: db.supersede_challenges("acc-1", "login"),
    "supersede_account_challenges": lambda db: db.supersede_account_challenges("acc-1", "email_changed"),
    "register_challenge_attempt": lambda db: db.register_challenge_attempt("ch-2"),
}


@pytest.mark.parametrize("name", sorted(WRITERS))
def test_an_account_writer_waits_for_the_database_lock(name: str) -> None:
    db = _database()
    write = WRITERS[name]
    done = threading.Event()

    def run() -> None:
        write(db)
        done.set()

    with db.lock:
        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        assert not done.wait(0.3), f"{name} wrote while another thread held db.lock"
    assert done.wait(2.0), f"{name} never finished after the lock was released"


@pytest.mark.parametrize("name", sorted(WRITERS))
def test_an_account_writer_is_reentrant_for_a_caller_holding_the_lock(name: str) -> None:
    db = _database()
    finished = threading.Event()

    def run() -> None:
        with db.lock:
            WRITERS[name](db)
        finished.set()

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    assert finished.wait(2.0), f"{name} deadlocked for a caller that already held db.lock"


# --- the readers a reset calls off the request (`moderator-password-recovery-v1`)
#
# The password-reset request mints and mails its link in a FastAPI background
# task, after the response, on a pool thread that holds no lock of its own --
# and `issue_challenge` reads the send limits before it writes. The reset
# itself reads the challenge and the account the same way. On the one shared
# connection an unlocked read can see another thread's half-written
# transaction, so these readers take the lock like the writers above.

READERS: dict[str, Callable[[Database], object]] = {
    "find_account": lambda db: db.find_account("acc-1"),
    "find_account_by_login": lambda db: db.find_account_by_login("one"),
    "list_accounts_by_email": lambda db: db.list_accounts_by_email("one@example.test", 3),
    "list_identities": lambda db: db.list_identities("acc-1"),
    "find_challenge": lambda db: db.find_challenge("ch-1"),
    "latest_live_challenge": lambda db: db.latest_live_challenge("acc-1", "login", utc_now_naive().isoformat()),
    "count_challenges_since": lambda db: db.count_challenges_since("acc-1", "login", "2000-01-01T00:00:00"),
}


@pytest.mark.parametrize("name", sorted(READERS))
def test_a_reader_called_off_the_request_waits_for_the_database_lock(name: str) -> None:
    db = _database()
    read = READERS[name]
    done = threading.Event()

    def run() -> None:
        read(db)
        done.set()

    with db.lock:
        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        assert not done.wait(0.3), f"{name} read while another thread held db.lock"
    assert done.wait(2.0), f"{name} never finished after the lock was released"


@pytest.mark.parametrize("name", sorted(READERS))
def test_a_reader_is_reentrant_for_a_caller_holding_the_lock(name: str) -> None:
    db = _database()
    finished = threading.Event()

    def run() -> None:
        with db.lock:
            READERS[name](db)
        finished.set()

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    assert finished.wait(2.0), f"{name} deadlocked for a caller that already held db.lock"
