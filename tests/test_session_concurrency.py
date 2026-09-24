"""Parallel requests on the one SQLite connection each get their own row.

The service shares one `sqlite3.Connection` between the worker threads of the
server, and the `sqlite3` module keeps a per-connection cache of prepared
statements. Two threads running the same SQL at the same moment were handed
the same statement: one rebound it with its own parameters while the other
was still reading, so a session lookup came back with another account's row,
with no row at all, or with an `InterfaceError`. Measured before the fix on
3.13 and 3.14: about one lookup in seven, sixteen threads, two accounts.

The console fires several requests at once on every tab switch, which is where
it surfaced: a spurious 401 threw the moderator back to the sign-in dialog.
A lookup answered with somebody else's session is worse -- a request
authorized under the wrong name.
"""

from __future__ import annotations

import threading
import uuid
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from app.auth_sessions import issue_session, resolve_session
from app.config import Settings
from app.db import Database

THREADS = 16
LOGINS = ("admin.one", "editor.two")


def _database(tmp_path: Path) -> Database:
    db = Database(str(tmp_path / "sessions.sqlite3"))
    db.init_schema()
    return db


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    return Settings(sqlite_path=str(tmp_path / "sessions.sqlite3"), **overrides)


def _sessions(db: Database, settings: Settings) -> dict[str, tuple[str, str]]:
    """`login -> (session_id, cookie)` for two live sessions of two accounts."""

    issued = {}
    for login in LOGINS:
        account_id = uuid.uuid4().hex
        db.insert_account(account_id=account_id, login=login, role="moderator", password_hash=None)
        issued[login] = issue_session(db, settings, account_id=account_id, auth_method="password")
    return issued


def _in_parallel(rounds: int, attempt: Callable[[str], str]) -> Counter:
    """Run `attempt(login)` from every thread at once; tally what came back.

    Half of the threads ask for one account, half for the other, all released
    by one barrier -- the shape of a tab switch in two browsers.
    """

    tally: Counter = Counter()
    guard = threading.Lock()
    start = threading.Barrier(THREADS)

    def run(index: int) -> None:
        login = LOGINS[index % len(LOGINS)]
        start.wait()
        outcomes = Counter(attempt(login) for _ in range(rounds))
        with guard:
            tally.update(outcomes)

    threads = [threading.Thread(target=run, args=(index,)) for index in range(THREADS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return tally


def _outcome(login: str, lookup: Callable[[], object]) -> str:
    # Reading the row is inside the `try`: a statement shared between threads
    # can hand back a row of another query's shape, and `row["login"]` fails.
    try:
        row = lookup()
        if row is None:
            return "no row"
        return "own row" if row["login"] == login else "another account's row"
    except Exception as exc:  # noqa: BLE001 -- the kind of failure is the result
        return type(exc).__name__


def test_parallel_session_lookups_resolve_their_own_account(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    db = _database(tmp_path)
    cookies = {login: cookie for login, (_, cookie) in _sessions(db, settings).items()}

    tally = _in_parallel(150, lambda login: _outcome(login, lambda: resolve_session(db, settings, cookies[login])))

    assert tally == Counter({"own row": THREADS * 150})


def test_parallel_lookups_that_also_touch_the_session_stay_consistent(tmp_path: Path) -> None:
    """With `last_seen_at` written on every lookup the read shares the
    connection with a commit -- the case the lock, not the statement cache,
    has to answer for."""

    settings = _settings(tmp_path, session_touch_interval_seconds=0)
    db = _database(tmp_path)
    cookies = {login: cookie for login, (_, cookie) in _sessions(db, settings).items()}

    tally = _in_parallel(25, lambda login: _outcome(login, lambda: resolve_session(db, settings, cookies[login])))

    assert tally == Counter({"own row": THREADS * 25})


def test_the_connection_never_hands_one_threads_statement_to_another(tmp_path: Path) -> None:
    """Below any lock: most reads of the accounts module still use the shared
    connection without `db.lock` -- the sign-in form looks its account up this
    way -- so the connection itself must not let two identical statements meet."""

    db = _database(tmp_path)
    _sessions(db, _settings(tmp_path))

    tally = _in_parallel(150, lambda login: _outcome(login, lambda: db.find_account_by_login(login)))

    assert tally == Counter({"own row": THREADS * 150})
