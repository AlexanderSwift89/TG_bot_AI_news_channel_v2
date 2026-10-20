"""What schema S1 itself guarantees, before any code writes it.

Step DS-1.1 of `docs/discovery/stage2/plan.md` brings the six tables of the
topic policy and the brief on their own, ahead of the code that uses them.
Two of their rules are the database's rather than the code's, and are held
here: a topic has one version per number, and at most one version in force.
An edit awaiting the administrator's decision does not displace the version in
force (K10 of `docs/discovery/12-topic-intake-ux.md` proposes that the
approved version keeps going out meanwhile), and a second 'active' row would
put the pending edit beside it.
"""

from __future__ import annotations

import sqlite3

import pytest

from app.db import Database

S1_TABLES = (
    "topic_briefs",
    "policy_denylist",
    "policy_names",
    "policy_sync_runs",
    "policy_decisions",
    "discovery_queries",
)


def _database() -> Database:
    database = Database(":memory:")
    database.init_schema()
    return database


def _version(database: Database, version: int, state: str, *, slug: str = "mortgage") -> None:
    database.conn.execute(
        "INSERT INTO topic_briefs(account_id, topic_slug, version, state, brief_json, origin, "
        "created_at, created_by, updated_at) VALUES('acct-1', ?, ?, ?, '{}', 'parse', "
        "'2026-10-12T06:00:00', 'moderator:editor', '2026-10-12T06:00:00')",
        (slug, version, state),
    )


def test_a_fresh_database_has_the_six_tables_and_keeps_user_version() -> None:
    database = _database()
    tables = {
        row["name"] for row in database.conn.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")
    }
    assert set(S1_TABLES) <= tables
    # Additive: no step in MIGRATIONS, so the version an older image expects stays.
    assert database.conn.execute("PRAGMA user_version").fetchone()[0] == 4


def test_a_topic_has_at_most_one_version_in_force() -> None:
    database = _database()
    _version(database, 1, "active")
    # An edit waits beside the version in force, and so does a refused one.
    _version(database, 2, "pending_approval")
    _version(database, 3, "rejected")
    with pytest.raises(sqlite3.IntegrityError):
        _version(database, 4, "active")
    # Another topic of the same owner has its own version in force.
    _version(database, 1, "active", slug="key_rate")

    # Approving an edit retires the old version first, in one transaction.
    database.conn.execute("UPDATE topic_briefs SET state = 'superseded' WHERE topic_slug = 'mortgage' AND version = 1")
    database.conn.execute("UPDATE topic_briefs SET state = 'active' WHERE topic_slug = 'mortgage' AND version = 2")
    in_force = database.conn.execute(
        "SELECT version FROM topic_briefs WHERE topic_slug = 'mortgage' AND state = 'active'"
    ).fetchall()
    assert [row["version"] for row in in_force] == [2]


def test_a_version_number_is_taken_once() -> None:
    database = _database()
    _version(database, 1, "superseded")
    with pytest.raises(sqlite3.IntegrityError):
        _version(database, 1, "pending_approval")
