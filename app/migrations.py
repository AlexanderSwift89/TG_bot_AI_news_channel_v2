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


MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=1,
        name="covers out of the content tables",
        apply=_split_covers_from_rows,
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
