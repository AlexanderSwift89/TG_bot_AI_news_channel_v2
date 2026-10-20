"""What schema S2 itself guarantees, before any code writes it.

Step DS-2.1a of `docs/discovery/stage2/plan.md` brings the four tables of the
catalogue and the runs on their own, ahead of the code that uses them
(`owner_sources`, `discovery_runs`, `discovery_operations`,
`discovery_quota_days`). Four of their rules are the database's rather than
the code's, and are held here:

- a run is one per (owner, post date, topic, brief version, attempt), and its
  `run_id` is unique: the search file's pool names its run by that id alone
  (ADR-D03);
- an operation is written before its request leaves, without the provider's
  id, and two such rows may wait side by side; once written, an id is unique
  (I-D9);
- an operation written without a state is `submitting`;
- a day's counter is one row per owner, day, kind, mode and topic, so the
  conditional `UPDATE` of a reservation always finds the one row it races for
  (I-D6).
"""

from __future__ import annotations

import sqlite3

import pytest

from app.db import Database

S2_TABLES = ("owner_sources", "discovery_runs", "discovery_operations", "discovery_quota_days")
AT = "2026-10-13T03:00:00"


def _database() -> Database:
    database = Database(":memory:")
    database.init_schema()
    return database


def _run(database: Database, run_id: str, *, attempt: int = 1, owner: str = "acct-1") -> None:
    database.conn.execute(
        "INSERT INTO discovery_runs(run_id, account_id, payer_account_id, mode, post_date, topic_slug, "
        "brief_version, policy_version, attempt, state, created_at, updated_at) "
        "VALUES(?, ?, 'acct-admin', 'shadow', '2026-10-13', 'mortgage', 3, 1, ?, 'planned', ?, ?)",
        (run_id, owner, attempt, AT, AT),
    )


def _operation(database: Database, operation_id: str | None = None) -> int:
    cursor = database.conn.execute(
        "INSERT INTO discovery_operations(operation_id, purpose, run_id, account_id, payer_account_id, "
        "topic_slug, brief_version, policy_version, created_at, updated_at) "
        "VALUES(?, 'run', 'run-1', 'acct-1', 'acct-admin', 'mortgage', 3, 1, ?, ?)",
        (operation_id, AT, AT),
    )
    return int(cursor.lastrowid)


def test_a_fresh_database_has_the_four_tables_and_keeps_user_version() -> None:
    database = _database()
    tables = {
        row["name"] for row in database.conn.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")
    }
    assert set(S2_TABLES) <= tables
    # Additive: no step in MIGRATIONS, so the version an older image expects stays.
    assert database.conn.execute("PRAGMA user_version").fetchone()[0] == 4


def test_a_run_is_one_per_owner_day_topic_brief_version_and_attempt() -> None:
    database = _database()
    _run(database, "run-1")
    with pytest.raises(sqlite3.IntegrityError):
        _run(database, "run-2")
    # «Искать заново» is the next attempt; another owner has a run of their own.
    _run(database, "run-3", attempt=2)
    _run(database, "run-4", owner="acct-2")
    # The pool in the search file names its run by `run_id` alone.
    with pytest.raises(sqlite3.IntegrityError):
        _run(database, "run-1", attempt=3)


def test_an_operation_is_written_before_its_request_without_an_id() -> None:
    database = _database()
    first = _operation(database)
    # A second request of the same run waits beside the first, both without an id.
    second = _operation(database)
    rows = database.conn.execute(
        "SELECT id, operation_id, state, submitted_at FROM discovery_operations ORDER BY id"
    ).fetchall()
    assert [(row["id"], row["operation_id"], row["state"], row["submitted_at"]) for row in rows] == [
        (first, None, "submitting", None),
        (second, None, "submitting", None),
    ]

    # The provider's answer: the id is written at once, and it is the operation's alone.
    database.conn.execute(
        "UPDATE discovery_operations SET operation_id = 'op-1', state = 'submitted', submitted_at = ? WHERE id = ?",
        (AT, first),
    )
    with pytest.raises(sqlite3.IntegrityError):
        database.conn.execute("UPDATE discovery_operations SET operation_id = 'op-1' WHERE id = ?", (second,))


def test_a_day_counter_is_one_row_per_owner_day_mode_kind_and_topic() -> None:
    database = _database()
    insert = (
        "INSERT INTO discovery_quota_days(account_id, local_day, mode, kind, topic_slug, updated_at) "
        "VALUES(?, '2026-10-13', ?, ?, ?, ?)"
    )
    database.conn.execute(insert, ("acct-1", "all", "search", "", AT))
    database.conn.execute(insert, ("acct-1", "sync", "search", "", AT))
    database.conn.execute(insert, ("acct-1", "all", "catalog_rebuild", "mortgage", AT))
    database.conn.execute(insert, ("acct-1", "all", "catalog_rebuild", "key_rate", AT))
    with pytest.raises(sqlite3.IntegrityError):
        database.conn.execute(insert, ("acct-1", "all", "search", "", AT))
    row = database.conn.execute(
        "SELECT used, returned FROM discovery_quota_days WHERE mode = 'sync' AND kind = 'search'"
    ).fetchone()
    assert (row["used"], row["returned"]) == (0, 0)


def test_a_source_is_one_per_owner_topic_and_address() -> None:
    database = _database()
    insert = (
        "INSERT INTO owner_sources(account_id, topic_slug, url, host, state, origin, added_at, added_by, "
        "updated_at) VALUES(?, ?, 'https://news.example.test/economy/', 'news.example.test', 'candidate', "
        "'brief_example', ?, 'system:catalog', ?)"
    )
    database.conn.execute(insert, ("acct-1", "mortgage", AT, AT))
    # The same site in another topic, and in another owner's catalogue.
    database.conn.execute(insert, ("acct-1", "key_rate", AT, AT))
    database.conn.execute(insert, ("acct-2", "mortgage", AT, AT))
    with pytest.raises(sqlite3.IntegrityError):
        database.conn.execute(insert, ("acct-1", "mortgage", AT, AT))
    kinds = {row["kind"] for row in database.conn.execute("SELECT kind FROM owner_sources")}
    assert kinds == {"catalog"}
