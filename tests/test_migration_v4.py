"""A database of the v3 shape, carried to one digest per owner per week.

Migration v4 does one thing, and it is the one thing `init_schema` cannot do:
it removes the `UNIQUE` that made a week's digest unique on its own. That is a
table constraint, so SQLite only drops it by rewriting the table -- and a
rewrite is exactly the kind of step that has to be tried on a copy before it
runs on `/opt/signal-desk/data/service.sqlite3`.

Built the way `tests/test_migration_v4`'s predecessor is: a database of the
previous recorded shape (`tests/snapshots/schema_v3.sql`), filled with the rows
the rewrite copies, opened by the same `Database.init_schema()` the container
calls at boot. What is asserted is what the counters on the VM are compared
for: every row and every stored value intact, the row ids unchanged -- covers
and surface publications address a digest by them -- and the constraint swapped.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.content_generation import ContentGenerator
from app.db import Database
from app.migrations import latest_version
from app.service import AINewsService
from tests.test_migration_v3 import _columns, _indexes, _statements
from tests.test_schema_snapshot import SNAPSHOTS

ADMIN = "acc-admin"
MODERATOR = "acc-moderator"

DIGESTS = (
    # week_key, body, visibility, digest_id
    ("2026-09-13", "дайджест недели 1", "public", "2026-09-13"),
    ("2026-09-20", "дайджест недели 2", "unpublished", "2026-09-20"),
)


def _database_of_form_v3(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    for statement in _statements((SNAPSHOTS / "schema_v3.sql").read_text(encoding="utf-8")):
        conn.execute(statement)
    conn.execute("PRAGMA user_version = 3")
    conn.commit()
    return conn


def _fill(conn: sqlite3.Connection) -> None:
    """The administrator, their two digests, and what points at them."""

    conn.execute(
        "INSERT INTO moderator_accounts(account_id, login, role, status, created_at, updated_at) "
        "VALUES(?, 'alexa', 'admin', 'active', '2026-09-01T00:00:00', '2026-09-01T00:00:00')",
        (ADMIN,),
    )
    conn.execute(
        "INSERT INTO moderator_accounts(account_id, login, role, status, created_at, updated_at) "
        "VALUES(?, 'editor.two', 'moderator', 'active', '2026-09-01T00:00:00', '2026-09-01T00:00:00')",
        (MODERATOR,),
    )
    for week_key, body, visibility, digest_id in DIGESTS:
        conn.execute(
            """
            INSERT INTO weekly_summaries(
              week_key, state, body_ru, body_en, image_url, source_links_json, created_at,
              visibility, metadata_json, owner_account_id, digest_id
            )
            VALUES(?, 'published', ?, 'digest', '/api/images/1', '[]', ?, ?, '{"post_count": "5"}', ?, ?)
            """,
            (week_key, body, f"{week_key}T12:00:00", visibility, ADMIN, digest_id),
        )
    # A cover and a surface publication filed under the digest's key: the two
    # references the rewrite must not invalidate.
    conn.execute(
        "INSERT INTO post_images(sha256, media_type, bytes, created_at) "
        "VALUES('f00d', 'image/png', X'89504e47', '2026-09-13T12:00:00')"
    )
    conn.execute(
        "INSERT INTO post_image_links(image_id, owner_kind, owner_id, created_at) "
        "VALUES(1, 'digest', '2026-09-13', '2026-09-13T12:00:00')"
    )
    conn.commit()


@pytest.fixture()
def seeded(tmp_path: Path) -> Path:
    path = tmp_path / "service.sqlite3"
    conn = _database_of_form_v3(path)
    _fill(conn)
    conn.close()
    return path


def _open(path: Path) -> Database:
    database = Database(str(path))
    database.init_schema()
    return database


def _rows(conn: sqlite3.Connection) -> list[tuple]:
    return [
        tuple(row)
        for row in conn.execute(
            "SELECT id, week_key, state, body_ru, body_en, image_url, source_links_json, "
            "created_at, visibility, metadata_json, owner_account_id, digest_id "
            "FROM weekly_summaries ORDER BY id"
        )
    ]


def test_the_migration_runs_and_leaves_the_file_sound(seeded: Path) -> None:
    conn = _open(seeded).conn

    assert conn.execute("PRAGMA user_version").fetchone()[0] == latest_version()
    assert latest_version() >= 4
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_every_digest_survives_the_rewrite_with_its_row_id(seeded: Path) -> None:
    """Not only the values: the ids. A cover is filed under `post_image_links`
    by the digest's key and the autoincrement counter must not restart, or the
    next digest would take an id that is already referenced."""

    before_conn = sqlite3.connect(seeded)
    before_conn.row_factory = sqlite3.Row
    before = _rows(before_conn)
    before_conn.close()

    after_conn = _open(seeded).conn

    assert _rows(after_conn) == before
    assert len(before) == len(DIGESTS)
    assert after_conn.execute(
        "SELECT seq FROM sqlite_sequence WHERE name = 'weekly_summaries'"
    ).fetchone()[0] == len(DIGESTS)
    # And what pointed at a digest still points at it.
    assert after_conn.execute(
        "SELECT COUNT(*) FROM post_image_links WHERE owner_kind = 'digest' AND owner_id = '2026-09-13'"
    ).fetchone()[0] == 1


def test_a_week_is_unique_per_owner_and_not_on_its_own(seeded: Path) -> None:
    conn = _open(seeded).conn

    # The same week for another owner is a second digest, which is the point.
    conn.execute(
        "INSERT INTO weekly_summaries(week_key, state, body_ru, source_links_json, created_at, "
        "owner_account_id, digest_id) "
        "VALUES('2026-09-13', 'awaiting_moderation', 'их дайджест', '[]', '2026-09-13T13:00:00', ?, ?)",
        (MODERATOR, f"2026-09-13-{MODERATOR[:8]}"),
    )
    conn.commit()

    # The same week for the same owner is not.
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO weekly_summaries(week_key, state, body_ru, source_links_json, created_at, "
            "owner_account_id, digest_id) "
            "VALUES('2026-09-13', 'awaiting_moderation', 'снова', '[]', '2026-09-13T14:00:00', ?, 'other')",
            (MODERATOR,),
        )
    conn.rollback()

    # And no two digests share a key, whoever owns them.
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO weekly_summaries(week_key, state, body_ru, source_links_json, created_at, "
            "owner_account_id, digest_id) "
            "VALUES('2026-09-27', 'awaiting_moderation', 'третий', '[]', '2026-09-27T14:00:00', ?, '2026-09-13')",
            (MODERATOR,),
        )
    conn.rollback()


def test_opening_the_database_again_changes_nothing(seeded: Path) -> None:
    """The rewrite is skipped on a database already in the new form -- the check
    is the autoindex, not a version, so a database restored from a backup taken
    after v4 is left alone too."""

    first = _open(seeded)
    shape = (_columns(first.conn, "weekly_summaries"), _indexes(first.conn, "weekly_summaries"))
    rows = _rows(first.conn)
    first.conn.close()

    second = _open(seeded)

    assert (_columns(second.conn, "weekly_summaries"), _indexes(second.conn, "weekly_summaries")) == shape
    assert _rows(second.conn) == rows
    assert second.conn.execute(
        "SELECT COUNT(*) FROM sqlite_schema WHERE name = 'weekly_summaries__v4'"
    ).fetchone()[0] == 0


def test_a_migrated_database_has_the_shape_of_a_fresh_one(seeded: Path, settings) -> None:
    migrated = AINewsService(settings, Database(str(seeded)), ContentGenerator(settings)).db
    fresh = Database(":memory:")
    AINewsService(settings, fresh, ContentGenerator(settings))

    assert _columns(migrated.conn, "weekly_summaries") == _columns(fresh.conn, "weekly_summaries")
    assert _indexes(migrated.conn, "weekly_summaries") == _indexes(fresh.conn, "weekly_summaries")
