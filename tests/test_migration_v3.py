"""A database of the shape production has today, carried to the owner dimension.

The migration is the one step of this stage that cannot be tried twice on the
same data: it runs against `/opt/signal-desk/data/service.sqlite3` once, and
what it gets wrong is recovered from a backup, not from a fix. So it is
exercised here the way it will run there -- on a database built from
`tests/snapshots/schema_v2.sql`, filled with a row in every table it touches,
opened by the same `Database.init_schema()` the container calls at boot.

What is asserted is what the counters on the VM will be compared for: nothing
lost, nothing rewritten, every owner filled, the settings copied and the
originals left in place.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest

from app.content_generation import ContentGenerator
from app.db import Database
from app.migrations import latest_version
from app.service import AINewsService
from tests.test_schema_snapshot import SNAPSHOTS, fresh_schema  # noqa: F401 -- fresh_schema is used below

ADMIN = "acc-admin"
MODERATOR = "acc-moderator"

EDITORIAL_KEYS = (
    "publish_time",
    "language_quota",
    "content_provider",
    "image_provider",
    "generation_profile",
    "topic_plan",
)

# What the migration must not touch: table, the columns that existed before it,
# and the order to read them in. Compared row for row before and after.
PRESERVED: tuple[tuple[str, str, str], ...] = (
    ("post_drafts", "draft_id, state, body_ru, scheduled_post_date", "draft_id"),
    ("published_posts", "draft_id, post_date, visibility", "draft_id"),
    ("weekly_summaries", "week_key, state, body_ru, visibility", "week_key"),
    ("surface_accounts", "surface_id, kind, title, enabled", "surface_id"),
    ("surface_publications", "surface_id, entity_kind, entity_key, state", "id"),
    ("post_image_links", "image_id, owner_kind, owner_id", "id"),
    ("generation_usage", "call_id, actor, kind, provider, status", "id"),
    ("runtime_settings", "key, value, updated_at, updated_by", "key"),
    ("moderator_accounts", "account_id, login, role, status", "account_id"),
)


def _statements(snapshot: str) -> list[str]:
    """The `CREATE` statements of a rendered snapshot, autoindexes dropped.

    An autoindex is SQLite's own answer to a `UNIQUE` column; the snapshot
    records it as a placeholder because it has no statement of its own. Tables
    come back before indexes: the snapshot is ordered by object type, which
    puts every index first, and an index cannot be created before its table.
    """

    blocks = re.split(r"\n\n(?=-- )", snapshot.strip())
    bodies = [block.split("\n", 1)[1].strip() for block in blocks if "\n" in block]
    statements = [
        body
        for body in bodies
        # `sqlite_sequence` is SQLite's own bookkeeping for AUTOINCREMENT; it
        # appears in the snapshot and refuses to be created by hand.
        if body != "(autoindex)" and "sqlite_" not in body.split("(", 1)[0]
    ]
    tables = [body for body in statements if body.upper().startswith("CREATE TABLE")]
    indexes = [body for body in statements if not body.upper().startswith("CREATE TABLE")]
    return tables + indexes


def _database_of_form_v2(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    for statement in _statements((SNAPSHOTS / "schema_v2.sql").read_text(encoding="utf-8")):
        conn.execute(statement)
    conn.execute("PRAGMA user_version = 2")
    conn.commit()
    return conn


def _fill(conn: sqlite3.Connection, *, with_accounts: bool = True) -> None:
    """A row in every table the migration reads or writes, plus ones it must not."""

    if with_accounts:
        for account_id, login, role in (
            (ADMIN, "alexa", "admin"),
            (MODERATOR, "editor.two", "moderator"),
        ):
            conn.execute(
                "INSERT INTO moderator_accounts(account_id, login, role, status, created_at, updated_at) "
                "VALUES(?, ?, ?, 'active', '2026-09-01T00:00:00', '2026-09-01T00:00:00')",
                (account_id, login, role),
            )
    for draft_id, post_date in (("draft-one", "2026-09-14"), ("draft-two", "2026-09-15")):
        conn.execute(
            "INSERT INTO post_drafts(draft_id, state, body_ru, source_links_json, created_at, "
            "moderation_deadline_at, scheduled_post_date) "
            "VALUES(?, 'published', 'тело', '[]', '2026-09-14T06:00:00', '2026-09-14T09:00:00', ?)",
            (draft_id, post_date),
        )
    conn.execute(
        "INSERT INTO published_posts(draft_id, post_date, body_ru, image_url, source_links_json, created_at) "
        "VALUES('draft-one', '2026-09-14', 'тело', '/api/images/1', '[]', '2026-09-14T09:00:00')"
    )
    for week_key in ("2026-09-13", "2026-09-20"):
        conn.execute(
            "INSERT INTO weekly_summaries(week_key, state, body_ru, source_links_json, created_at) "
            "VALUES(?, 'published', 'дайджест', '[]', '2026-09-13T12:00:00')",
            (week_key,),
        )
    for surface_id, kind, title in (("surf-max", "max", "MAX"), ("surf-tg", "telegram", "Telegram")):
        conn.execute(
            "INSERT INTO surface_accounts(surface_id, kind, title, created_at, updated_at) "
            "VALUES(?, ?, ?, '2026-09-01T00:00:00', '2026-09-01T00:00:00')",
            (surface_id, kind, title),
        )
    conn.execute(
        "INSERT INTO surface_publications(surface_id, entity_kind, entity_key, state, created_at, updated_at) "
        "VALUES('surf-max', 'digest', '2026-09-13', 'published', '2026-09-13T12:00:00', '2026-09-13T12:00:00')"
    )
    conn.execute(
        "INSERT INTO post_images(sha256, media_type, bytes, created_at) "
        "VALUES('abc', 'image/png', X'00', '2026-09-14T06:00:00')"
    )
    conn.execute(
        "INSERT INTO post_image_links(image_id, owner_kind, owner_id, created_at) "
        "VALUES(1, 'digest', '2026-09-13', '2026-09-13T12:00:00')"
    )
    for index, actor in enumerate(("scheduler", "admin:alexa", "moderator:editor.two")):
        conn.execute(
            "INSERT INTO generation_usage(call_id, created_at, local_day, actor, kind, category, provider, status) "
            "VALUES(?, '2026-09-14T06:00:00', '2026-09-14', ?, 'post_summary', 'text', 'deepseek', 'ok')",
            (f"call-{index}", actor),
        )
    for key, value in (
        ("publish_time", "10:30"),
        ("language_quota", "60"),
        ("content_provider", "gigachat"),
        ("image_provider", "yandexart"),
        ("generation_profile", '{"active_preset_id": "default", "presets": []}'),
        ("topic_plan", '{"topics": [], "schedule": {}}'),
        # Not editorial: belongs to the process, must stay where it is.
        ("usage_rates_synced_at", "2026-09-14T03:00:00"),
    ):
        conn.execute(
            "INSERT INTO runtime_settings(key, value, updated_at, updated_by) "
            "VALUES(?, ?, '2026-09-10T08:00:00', 'admin:alexa')",
            (key, value),
        )
    conn.commit()


def _snapshot(conn: sqlite3.Connection) -> dict[str, list[tuple]]:
    return {
        table: [tuple(row) for row in conn.execute(f"SELECT {columns} FROM {table} ORDER BY {order}")]
        for table, columns, order in PRESERVED
    }


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")]


def _indexes(conn: sqlite3.Connection, table: str) -> dict[str, tuple[int, tuple[str, ...]]]:
    found: dict[str, tuple[int, tuple[str, ...]]] = {}
    for row in conn.execute(f"PRAGMA index_list({table})"):
        name = str(row[1])
        columns = tuple(str(entry[2]) for entry in conn.execute(f"PRAGMA index_info({name})"))
        found[name] = (int(row[2]), columns)
    return found


def _open(path: Path) -> Database:
    database = Database(str(path))
    database.init_schema()
    return database


@pytest.fixture()
def seeded(tmp_path: Path) -> Path:
    path = tmp_path / "service.sqlite3"
    conn = _database_of_form_v2(path)
    _fill(conn)
    conn.close()
    return path


def test_the_migration_runs_once_and_leaves_the_file_sound(seeded: Path) -> None:
    conn = _open(seeded).conn

    # Opening the file applies every step it has not seen, v3 among them.
    assert conn.execute("PRAGMA user_version").fetchone()[0] == latest_version()
    assert latest_version() >= 3
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_no_row_is_lost_and_no_stored_value_is_rewritten(seeded: Path) -> None:
    before_conn = sqlite3.connect(seeded)
    before = _snapshot(before_conn)
    before_conn.close()

    after = _snapshot(_open(seeded).conn)

    assert after == before


def test_every_row_gets_the_administrator_as_its_owner(seeded: Path) -> None:
    conn = _open(seeded).conn

    for table, column in (
        ("post_drafts", "owner_account_id"),
        ("weekly_summaries", "owner_account_id"),
        ("surface_accounts", "owner_account_id"),
        ("generation_usage", "account_id"),
    ):
        owners = {row[0] for row in conn.execute(f"SELECT DISTINCT {column} FROM {table}")}
        assert owners == {ADMIN}, table

    filed = dict(conn.execute("SELECT week_key, digest_id FROM weekly_summaries"))
    assert filed == {"2026-09-13": "2026-09-13", "2026-09-20": "2026-09-20"}


def test_the_editorial_keys_are_copied_and_the_originals_stay(seeded: Path) -> None:
    conn = _open(seeded).conn

    copied = dict(
        conn.execute("SELECT key, value FROM account_settings WHERE account_id = ?", (ADMIN,))
    )
    assert set(copied) == set(EDITORIAL_KEYS)
    assert copied["publish_time"] == "10:30"
    assert copied["content_provider"] == "gigachat"

    provenance = conn.execute(
        "SELECT updated_at, updated_by FROM account_settings WHERE account_id = ? AND key = 'publish_time'",
        (ADMIN,),
    ).fetchone()
    assert tuple(provenance) == ("2026-09-10T08:00:00", "admin:alexa")

    # The process's own key is not editorial and has no owner to be given to.
    assert conn.execute(
        "SELECT COUNT(*) FROM account_settings WHERE key = 'usage_rates_synced_at'"
    ).fetchone()[0] == 0
    # Nothing was moved: a rollback to the previous image still reads these.
    assert conn.execute(
        "SELECT COUNT(*) FROM runtime_settings WHERE key IN "
        "('publish_time','language_quota','content_provider','image_provider','generation_profile','topic_plan')"
    ).fetchone()[0] == 6
    assert conn.execute(
        "SELECT COUNT(*) FROM account_settings WHERE account_id = ?", (MODERATOR,)
    ).fetchone()[0] == 0


def test_opening_the_database_again_changes_nothing(seeded: Path) -> None:
    first = _snapshot(_open(seeded).conn)
    settings_first = [
        tuple(row) for row in _open(seeded).conn.execute(
            "SELECT account_id, key, value FROM account_settings ORDER BY key"
        )
    ]

    reopened = _open(seeded).conn

    assert _snapshot(reopened) == first
    assert [
        tuple(row) for row in reopened.execute(
            "SELECT account_id, key, value FROM account_settings ORDER BY key"
        )
    ] == settings_first
    assert reopened.execute("PRAGMA user_version").fetchone()[0] == latest_version()


def test_a_database_without_an_administrator_is_adopted_at_the_next_start(
    tmp_path: Path, settings
) -> None:
    """Legacy fixtures seed their accounts after the schema, so the migration
    finds no administrator and leaves the owners empty. The service fills them
    when it boots, which is also what covers rows written between the migration
    and the release that teaches the writers to set an owner."""

    path = tmp_path / "service.sqlite3"
    conn = _database_of_form_v2(path)
    _fill(conn, with_accounts=False)
    conn.close()

    migrated = _open(path)
    assert migrated.conn.execute("PRAGMA user_version").fetchone()[0] == latest_version()
    assert migrated.conn.execute(
        "SELECT COUNT(*) FROM post_drafts WHERE owner_account_id IS NULL"
    ).fetchone()[0] == 2
    migrated.conn.close()

    service = AINewsService(settings, Database(str(path)), ContentGenerator(settings))
    admin = service.admin_account_id
    assert admin is not None
    for table, column in (
        ("post_drafts", "owner_account_id"),
        ("weekly_summaries", "owner_account_id"),
        ("surface_accounts", "owner_account_id"),
        ("generation_usage", "account_id"),
    ):
        assert service.db.conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE {column} IS NOT ?", (admin,)
        ).fetchone()[0] == 0, table
    assert service.db.conn.execute(
        "SELECT COUNT(*) FROM weekly_summaries WHERE digest_id IS NULL"
    ).fetchone()[0] == 0


def test_a_migrated_database_has_the_shape_of_a_fresh_one(seeded: Path, settings) -> None:
    """Column names and indexes, not statement text: a column that arrived by
    `ALTER TABLE` is written into the stored SQL where SQLite chooses to put
    it, and that is not something a reader of the database can observe.

    Both sides are opened by the service, not by `Database` alone: the partial
    unique index that keeps one public post per date is created by
    `_reconcile_persisted_data`, so a bare `init_schema()` is not the shape a
    real installation has.
    """

    migrated = AINewsService(settings, Database(str(seeded)), ContentGenerator(settings)).db
    fresh = Database(":memory:")
    AINewsService(settings, fresh, ContentGenerator(settings))

    tables = sorted(
        str(row[0])
        for row in fresh.conn.execute(
            "SELECT name FROM sqlite_schema WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    )
    for table in tables:
        assert _columns(migrated.conn, table) == _columns(fresh.conn, table), table
        assert _indexes(migrated.conn, table) == _indexes(fresh.conn, table), table


def test_a_digest_key_cannot_be_claimed_twice(seeded: Path) -> None:
    conn = _open(seeded).conn

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO weekly_summaries(week_key, state, body_ru, source_links_json, created_at, digest_id) "
            "VALUES('2026-09-27', 'published', 'дайджест', '[]', '2026-09-27T12:00:00', '2026-09-13')"
        )
    conn.rollback()
    # Until the writers fill it, an empty key is allowed and does not collide.
    conn.execute(
        "INSERT INTO weekly_summaries(week_key, state, body_ru, source_links_json, created_at) "
        "VALUES('2026-09-27', 'published', 'дайджест', '[]', '2026-09-27T12:00:00')"
    )
    conn.execute(
        "INSERT INTO weekly_summaries(week_key, state, body_ru, source_links_json, created_at) "
        "VALUES('2026-10-04', 'published', 'дайджест', '[]', '2026-10-04T12:00:00')"
    )
    conn.commit()
