"""Ordered, recorded schema changes.

`init_schema` creates the current tables and `_ensure_column` adds columns to a
database that predates them. Both are idempotent, and between them they carried
Stage 1 to production -- but neither leaves a record. There is no way to ask a
database which changes it has seen, no way to express anything other than "add a
column", and no way to run a backfill exactly once. The first change that is not
an `ALTER TABLE ADD COLUMN` needs all three.

The mechanism is deliberately small: a version number in `PRAGMA user_version`
(SQLite keeps it in the file header, so it costs no table and no query) plus an
ordered list of steps. `init_schema` remains the definition of the current
tables; migrations only carry what cannot be expressed there -- data backfills,
table rewrites, and anything whose "already done" is not visible from the schema.

Version 0 is the baseline: every database that existed before this module,
including production. Its schema is whatever `init_schema` and the twelve
`_ensure_column` calls produce, and nothing is replayed against it.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    apply: Callable[[sqlite3.Connection], None]


def _split_covers_from_rows(conn: sqlite3.Connection) -> None:
    """Move base64 cover payloads out of the three content tables.

    Covers were stored as `data:` URIs in a TEXT column, which put ~1.9 MiB per
    row into the database and into every API response that carried the row. They
    now live in `post_images`, addressed by content hash, and the columns keep a
    `/api/images/<id>` reference instead.

    Written to be safe to interrupt: each row is converted independently and a
    row that already holds a reference is skipped, so a half-finished run
    resumes rather than corrupts. `sha256` is unique, so a cover shared by a
    draft and its publication is stored once instead of twice.
    """

    import base64
    import hashlib

    for table, key in (
        ("post_drafts", "draft_id"),
        ("published_posts", "id"),
        ("weekly_summaries", "week_key"),
    ):
        rows = conn.execute(
            f"SELECT {key} AS row_key, image_url FROM {table} "
            "WHERE image_url LIKE 'data:%'"
        ).fetchall()
        for row in rows:
            value = row["image_url"]
            header, _, payload = value.partition(",")
            media_type = header[5:].split(";")[0] or "image/png"
            try:
                raw = base64.b64decode("".join(payload.split()), validate=True)
            except Exception:
                # An undecodable payload is not an image; leaving it in place
                # keeps the row readable and lets a human decide.
                continue
            digest = hashlib.sha256(raw).hexdigest()
            conn.execute(
                "INSERT OR IGNORE INTO post_images (sha256, media_type, bytes, created_at) "
                "VALUES (?, ?, ?, datetime('now'))",
                (digest, media_type, raw),
            )
            image_id = conn.execute(
                "SELECT id FROM post_images WHERE sha256 = ?", (digest,)
            ).fetchone()["id"]
            conn.execute(
                f"UPDATE {table} SET image_url = ? WHERE {key} = ?",
                (f"/api/images/{image_id}", row["row_key"]),
            )


def _bind_existing_covers_to_their_material(conn: sqlite3.Connection) -> None:
    """Give every cover already in the database the post it belongs to.

    `post_images` is keyed by content hash and says nothing about ownership, so
    until `post_image_links` existed the only trace of "which post is this cover
    for" was the `image_url` of the row pointing at it. This walks those three
    columns once and writes the link the generator now writes as it goes.

    A publication is filed under the draft it came from -- they share the same
    cover and the same `draft_id`, and the `UNIQUE` constraint collapses the two
    into one row. The prompt is unknown for these: it was never stored. `NULL`
    says so, where an invented prompt would lie about what produced the bytes.
    """

    for table, key, owner_kind, owner_column in (
        ("post_drafts", "draft_id", "draft", "draft_id"),
        ("published_posts", "id", "draft", "draft_id"),
        ("weekly_summaries", "week_key", "digest", "week_key"),
    ):
        rows = conn.execute(
            f"SELECT {owner_column} AS owner_id, image_url FROM {table} "
            "WHERE image_url LIKE '/api/images/%'"
        ).fetchall()
        for row in rows:
            owner_id = row["owner_id"]
            if not owner_id:
                continue
            suffix = str(row["image_url"]).rsplit("/", 1)[-1]
            if not suffix.isdigit():
                continue
            conn.execute(
                "INSERT OR IGNORE INTO post_image_links("
                "  image_id, owner_kind, owner_id, image_prompt, prompt_source, provider, created_at"
                ") VALUES(?, ?, ?, NULL, NULL, NULL, datetime('now'))",
                (int(suffix), owner_kind, str(owner_id)),
            )


# The keys of `runtime_settings` that belong to whoever owns the material
# rather than to the process. Copied into `account_settings` under the
# administrator, because until now the administrator was the only owner there
# could be. The originals stay where they are: a release can be rolled back to
# an image that still reads them, and a second copy that nobody writes cannot
# drift. A later migration removes them, once the owner model has run in
# production long enough that rolling back to a pre-owner image is no longer
# something anybody would do.
_EDITORIAL_SETTING_KEYS: tuple[str, ...] = (
    "publish_time",
    "language_quota",
    "content_provider",
    "image_provider",
    "generation_profile",
    "topic_plan",
)


def _default_owner(conn: sqlite3.Connection) -> str | None:
    """The administrator's account: the owner of everything that predates owners.

    The oldest one, if a database somehow holds two: the role follows
    `ADMIN_EMAIL` and cannot be handed out from the console, so a second
    administrator is a fixture or an accident, and picking the oldest is the
    same choice `find_admin_account` makes. `None` on a database with no
    accounts at all -- a legacy fixture; the backfill is then skipped and the
    service adopts the rows at its next start (`_adopt_ownerless_material`).
    """

    row = conn.execute(
        "SELECT account_id FROM moderator_accounts WHERE role = 'admin' "
        "ORDER BY created_at, account_id LIMIT 1"
    ).fetchone()
    return str(row[0]) if row is not None else None


def _owner_dimension(conn: sqlite3.Connection) -> None:
    """Give every existing row an owner, and the administrator their settings.

    Data only. The columns, the table and the indexes are `init_schema`'s work
    and are already in place when this runs -- what cannot be expressed there is
    *filling* them, exactly once, from a fact that the schema does not carry:
    which account is the administrator.

    Deliberately not here: swapping `weekly_summaries`'s uniqueness from
    `week_key` to `(owner_account_id, week_key)`. That rewrite would break the
    running code the moment it lands -- `digest_desk` upserts `ON
    CONFLICT(week_key)`, and SQLite refuses a conflict target that matches no
    constraint -- so it belongs in the same release as the writers that give a
    digest its owner, as migration v4.
    """

    owner = _default_owner(conn)
    if owner is None:
        return

    # One transaction for the whole step, rolled back explicitly on any error.
    # `apply_pending` commits after the step and records the version, so a
    # half-applied backfill would otherwise wait for the process to die to be
    # undone -- true today, and not something the next caller should have to
    # know.
    try:
        for table, column in (
            ("post_drafts", "owner_account_id"),
            ("weekly_summaries", "owner_account_id"),
            ("surface_accounts", "owner_account_id"),
            ("generation_usage", "account_id"),
        ):
            conn.execute(f"UPDATE {table} SET {column} = ? WHERE {column} IS NULL", (owner,))

        # Every digest that exists is the administrator's, so its key stays the
        # week itself and every reference recorded under it keeps resolving.
        conn.execute("UPDATE weekly_summaries SET digest_id = week_key WHERE digest_id IS NULL")

        placeholders = ", ".join("?" for _ in _EDITORIAL_SETTING_KEYS)
        conn.execute(
            "INSERT OR IGNORE INTO account_settings(account_id, key, value, updated_at, updated_by) "
            f"SELECT ?, key, value, updated_at, updated_by FROM runtime_settings WHERE key IN ({placeholders})",
            (owner, *_EDITORIAL_SETTING_KEYS),
        )
    except Exception:
        conn.rollback()
        raise


def _week_is_unique_per_owner(conn: sqlite3.Connection) -> None:
    """Rebuild `weekly_summaries` without `UNIQUE` on `week_key`.

    The week is no longer unique on its own -- each owner has their own digest
    of it -- and the pair is enforced by `uq_weekly_summaries_owner_week`, which
    `init_schema` creates. What `init_schema` cannot do is *remove* the old
    single-column constraint: it is a table constraint, and SQLite only drops
    one by rewriting the table (sqlite.org/lang_altertable.html, section 7).

    A database created after the split has no such constraint and is left alone,
    which is what the autoindex check asks. `id` is copied so that every
    reference by row id -- and `sqlite_sequence` -- survives, and the column list
    is explicit because a legacy database has some of these columns from
    `ALTER TABLE` and in its own order.

    This must ship in the same release as the writers that fill
    `owner_account_id` and `digest_id`: the moment the old constraint is gone,
    an upsert `ON CONFLICT(week_key)` finds no constraint to conflict on and
    raises, which would stop the Sunday digest from being written at all.
    """

    autoindexes = [
        row["name"]
        for row in conn.execute("PRAGMA index_list(weekly_summaries)")
        if str(row["name"]).startswith("sqlite_autoindex")
        and [str(entry["name"]) for entry in conn.execute(f"PRAGMA index_info({row['name']})")] == ["week_key"]
    ]
    if not autoindexes:
        return

    columns = (
        "id, week_key, state, body_ru, body_en, image_url, source_links_json, "
        "created_at, visibility, metadata_json, owner_account_id, digest_id"
    )
    try:
        conn.execute("DROP TABLE IF EXISTS weekly_summaries__v4")
        conn.execute(
            """
            CREATE TABLE weekly_summaries__v4 (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              week_key TEXT NOT NULL,
              state TEXT NOT NULL DEFAULT 'published',
              body_ru TEXT NOT NULL,
              body_en TEXT,
              image_url TEXT,
              source_links_json TEXT NOT NULL,
              created_at TEXT NOT NULL,
              visibility TEXT NOT NULL DEFAULT 'public',
              metadata_json TEXT NOT NULL DEFAULT '{}',
              owner_account_id TEXT,
              digest_id TEXT
            )
            """
        )
        conn.execute(
            f"INSERT INTO weekly_summaries__v4({columns}) SELECT {columns} FROM weekly_summaries"
        )
        conn.execute("DROP TABLE weekly_summaries")
        conn.execute("ALTER TABLE weekly_summaries__v4 RENAME TO weekly_summaries")
        # Dropping the table dropped its indexes with it, and `init_schema` has
        # already run for this start: recreated here so the database is whole
        # when this step returns, not at the next boot.
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_weekly_summaries_digest_id "
            "ON weekly_summaries(digest_id)"
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_weekly_summaries_owner_week "
            "ON weekly_summaries(owner_account_id, week_key)"
        )
    except Exception:
        conn.rollback()
        raise


MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=1,
        name="covers out of the content tables",
        apply=_split_covers_from_rows,
    ),
    Migration(
        version=2,
        name="bind existing covers to their material",
        apply=_bind_existing_covers_to_their_material,
    ),
    Migration(
        version=3,
        name="owner dimension",
        apply=_owner_dimension,
    ),
    Migration(
        version=4,
        name="week unique per owner",
        apply=_week_is_unique_per_owner,
    ),
)


def latest_version() -> int:
    return max((step.version for step in MIGRATIONS), default=0)


def apply_pending(conn: sqlite3.Connection) -> list[str]:
    """Run every migration the database has not seen, in order.

    Returns the names applied, so a caller can log them. Each step commits on
    its own: a failure leaves the versions before it applied and recorded, which
    is what makes a retry meaningful.
    """

    current = conn.execute("PRAGMA user_version").fetchone()[0]
    applied: list[str] = []
    for step in sorted(MIGRATIONS, key=lambda item: item.version):
        if step.version <= current:
            continue
        step.apply(conn)
        # `PRAGMA user_version` takes no parameters, and the value is an int
        # from a frozen dataclass in this module, never from input.
        conn.execute(f"PRAGMA user_version = {step.version:d}")
        conn.commit()
        applied.append(step.name)
    return applied
