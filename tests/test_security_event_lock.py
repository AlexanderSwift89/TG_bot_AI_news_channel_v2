from __future__ import annotations

import threading

from app.db import Database
from app.security_audit import record_event


def test_recording_a_security_event_waits_for_the_database_lock() -> None:
    """`insert_security_event` commits on the shared connection.

    It is called from HTTP threads without any lock of their own -- every
    anonymous 401 goes through it -- and a `commit()` from a foreign thread
    would commit whatever half-written transaction the scheduler thread holds
    under `db.lock`. So the write must take the lock itself, and, because the
    lock is re-entrant, callers that already hold it must not deadlock.
    """

    db = Database(":memory:")
    db.init_schema()
    done = threading.Event()

    def record() -> None:
        record_event(db, "login_failed", "failure", login_attempted="someone")
        done.set()

    with db.lock:
        worker = threading.Thread(target=record, daemon=True)
        worker.start()
        assert not done.wait(0.3), "the write went through while another thread held db.lock"
    assert done.wait(2.0)

    # Re-entrancy: a caller already holding the lock records without blocking.
    with db.lock:
        record_event(db, "login_failed", "failure", login_attempted="again")
    rows = db.conn.execute("SELECT COUNT(*) FROM security_events").fetchone()[0]
    assert rows == 2
