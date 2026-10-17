"""What schema S3 itself guarantees, before any code writes it.

Step DS-4.1 of `docs/discovery/stage2/plan.md` brings `discovery_feedback` on
its own, ahead of the desk that writes it (step DS-4.2): the owner's marks on
the sources of a draft written from a pool. Its rules that are the database's
rather than the code's are held here:

- a mark «Не по теме…» carries one of the six reasons of FB-03, and nothing
  else carries one; the owner's words of «Другое…» go with that reason alone,
  200 characters at most;
- «Исключить сайт…» names its scope -- the topic or the whole niche -- and
  nothing else does;
- an owner has one mark in force on an address of an issue; «Отменить» is a
  moment and an author on the row, never a deleted row, and leaves room for a
  new mark; only a mark is withdrawn;
- the questions of decision R-D24 (how many marks a site has from its owner)
  and of FB-08 (which issues of an owner carry a mark) are answered by an
  index, not by a scan of a table that is kept for good.
"""

from __future__ import annotations

import sqlite3

import pytest

from app.db import Database

AT = "2026-10-19T07:00:00"
REASONS = ("off_topic", "outdated", "advertising", "duplicate", "unreliable", "other")


def _database() -> Database:
    database = Database(":memory:")
    database.init_schema()
    return database


def _row(
    database: Database,
    *,
    kind: str = "off_topic",
    reason: str | None = "off_topic",
    note: str | None = None,
    scope: str | None = None,
    owner: str = "acct-1",
    url: str = "https://news.example.test/a",
    post_date: str = "2026-10-19",
    withdrawn: bool = False,
) -> int:
    cursor = database.conn.execute(
        "INSERT INTO discovery_feedback(account_id, draft_id, run_id, post_date, topic_slug, brief_version, source_url, "
        "source_host, kind, reason, note, scope, created_by, created_at, withdrawn_by, withdrawn_at) "
        "VALUES(?, 'draft-1', 'run-1', ?, 'housing', 1, ?, 'news.example.test', ?, ?, ?, ?, 'moderator:editor', ?, ?, ?)",
        (
            owner, post_date, url, kind, reason, note, scope, AT,
            "moderator:editor" if withdrawn else None, AT if withdrawn else None,
        ),
    )
    return int(cursor.lastrowid)


def test_a_fresh_database_has_the_table_and_keeps_user_version() -> None:
    database = _database()
    tables = {row["name"] for row in database.conn.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
    assert "discovery_feedback" in tables
    # Additive: no step in MIGRATIONS, so the version an older image expects stays.
    assert database.conn.execute("PRAGMA user_version").fetchone()[0] == 4


@pytest.mark.parametrize("reason", REASONS)
def test_a_mark_carries_one_of_the_six_reasons(reason: str) -> None:
    database = _database()
    _row(database, reason=reason, url=f"https://news.example.test/{reason}")


def test_a_mark_without_a_reason_or_with_another_one_is_refused() -> None:
    database = _database()
    for reason in (None, "boring", ""):
        with pytest.raises(sqlite3.IntegrityError):
            _row(database, reason=reason)


def test_only_a_mark_carries_a_reason() -> None:
    database = _database()
    with pytest.raises(sqlite3.IntegrityError):
        _row(database, kind="catalog_add", reason="off_topic")
    with pytest.raises(sqlite3.IntegrityError):
        _row(database, kind="exclude_site", reason="unreliable", scope="topic")
    _row(database, kind="catalog_add", reason=None)
    with pytest.raises(sqlite3.IntegrityError):
        _row(database, kind="something_else", reason=None)


def test_the_owners_words_go_with_another_reason_alone_and_two_hundred_characters_at_most() -> None:
    database = _database()
    _row(database, reason="other", note="Это реклама застройщика под видом новости", url="https://news.example.test/1")
    _row(database, reason="other", note="я" * 200, url="https://news.example.test/2")
    for kind, reason, note in (
        ("off_topic", "other", "я" * 201),
        ("off_topic", "other", ""),
        ("off_topic", "off_topic", "не та тема"),
        ("catalog_add", None, "добавьте"),
    ):
        with pytest.raises(sqlite3.IntegrityError):
            _row(database, kind=kind, reason=reason, note=note, url="https://news.example.test/3")


def test_an_exclusion_names_its_scope_and_nothing_else_does() -> None:
    database = _database()
    _row(database, kind="exclude_site", reason=None, scope="topic")
    _row(database, kind="exclude_site", reason=None, scope="niche")
    for kind, reason, scope in (
        ("exclude_site", None, None),
        ("exclude_site", None, "everything"),
        ("off_topic", "off_topic", "topic"),
        ("catalog_add", None, "niche"),
    ):
        with pytest.raises(sqlite3.IntegrityError):
            _row(database, kind=kind, reason=reason, scope=scope, url="https://news.example.test/b")


def test_one_mark_in_force_on_an_address_of_an_issue_and_a_withdrawn_one_leaves_room() -> None:
    database = _database()
    first = _row(database)
    with pytest.raises(sqlite3.IntegrityError):
        _row(database, reason="unreliable")
    # «Отменить» is a moment and an author on the row: the row stays, a new mark may follow.
    database.conn.execute(
        "UPDATE discovery_feedback SET withdrawn_at = ?, withdrawn_by = 'moderator:editor' WHERE id = ?", (AT, first)
    )
    _row(database, reason="unreliable")
    # Another owner, another day, another address -- each a mark of its own.
    _row(database, owner="acct-2")
    _row(database, post_date="2026-10-20")
    _row(database, url="https://news.example.test/other")
    # An exclusion and an addition are what was asked from a source, not a mark: they may repeat.
    for _ in range(2):
        _row(database, kind="exclude_site", reason=None, scope="topic")
        _row(database, kind="catalog_add", reason=None)
    assert database.conn.execute("SELECT COUNT(*) FROM discovery_feedback").fetchone()[0] == 9


def test_a_withdrawal_has_its_author_and_moment_and_only_a_mark_is_withdrawn() -> None:
    database = _database()
    mark = _row(database)
    with pytest.raises(sqlite3.IntegrityError):
        database.conn.execute("UPDATE discovery_feedback SET withdrawn_at = ? WHERE id = ?", (AT, mark))
    with pytest.raises(sqlite3.IntegrityError):
        database.conn.execute("UPDATE discovery_feedback SET withdrawn_by = 'moderator:editor' WHERE id = ?", (mark,))
    with pytest.raises(sqlite3.IntegrityError):
        _row(database, kind="exclude_site", reason=None, scope="topic", withdrawn=True)
    with pytest.raises(sqlite3.IntegrityError):
        _row(database, kind="catalog_add", reason=None, withdrawn=True)
    _row(database, url="https://news.example.test/withdrawn", withdrawn=True)


# --- the questions R-D24 and FB-08 ask of the table ---------------------------------------------

# How many addresses of each site an owner marked, the marks in force (R-D24).
SITE_MARKS = (
    "SELECT source_host, COUNT(DISTINCT source_url) FROM discovery_feedback "
    "WHERE account_id = ? AND kind = 'off_topic' AND withdrawn_at IS NULL AND reason IN ('off_topic', 'unreliable') "
    "GROUP BY source_host"
)
# Which issues of an owner over a window carry a mark in force (FB-08).
MARKED_ISSUES = (
    "SELECT post_date, COUNT(*) FROM discovery_feedback "
    "WHERE account_id = ? AND kind = 'off_topic' AND withdrawn_at IS NULL AND post_date BETWEEN ? AND ? "
    "GROUP BY post_date"
)
# The marks in force of an issue, as the desk shows them on its sources.
ISSUE_MARKS = (
    "SELECT id, source_url, reason FROM discovery_feedback "
    "WHERE account_id = ? AND post_date = ? AND topic_slug = ? AND kind = 'off_topic' AND withdrawn_at IS NULL"
)


@pytest.mark.parametrize(
    ("query", "params"),
    [
        (SITE_MARKS, ("acct-1",)),
        (MARKED_ISSUES, ("acct-1", "2026-10-01", "2026-10-31")),
        (ISSUE_MARKS, ("acct-1", "2026-10-19", "housing")),
    ],
)
def test_the_questions_of_the_rules_and_the_metric_are_answered_by_an_index(query: str, params: tuple[str, ...]) -> None:
    database = _database()
    plan = [str(row[3]) for row in database.conn.execute(f"EXPLAIN QUERY PLAN {query}", params).fetchall()]
    touching = [line for line in plan if "discovery_feedback" in line]
    assert touching, plan
    for line in touching:
        assert line.startswith("SEARCH") and "INDEX" in line, plan
