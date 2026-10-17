"""The shape of the database, frozen as text.

`Database.init_schema()` and the service constructor together decide what a
fresh database looks like: tables, columns, constraints, indexes. Nothing
recorded that shape until now, so a column added by `_ensure_column`, an index
renamed, or a `UNIQUE` dropped in a table rebuild would show up only as a
failing query somewhere else -- or not at all, if no query happened to depend
on it.

The snapshot serves two purposes. It is the drift gate: a schema change is
made on purpose, in its own commit, with the snapshot edited alongside it. And
each version's file stays in the repository as the fixture of "a database of
that form" for the migration test that starts from it: `schema_v2.sql` is the
shape before the owner dimension (`docs/platform/adr/ADR-001-owner-is-account.md`),
and `tests/test_migration_v3.py` builds a database from it; `schema_v3.sql` is
the shape before a week became unique per owner, and `tests/test_migration_v4.py`
builds a database from that one. `schema_v4.sql` is also the shape before the
`leads` table (`presale-landing-leads-v1`): that one is additive, so `user_version`
stayed at 4 and no migration test starts from it -- the snapshot alone records it.
`schema_v5.sql` is the shape before `surface_showcases`, the channel showcases
of `channel-showcase-v1` -- additive in the same way, `user_version` still 4.
`schema_v6.sql` is the shape before an account kept the consent it was created
with (`registration-consent-v1`): two columns of `moderator_accounts` added by
`_ensure_column`, `user_version` still 4. `schema_v7.sql` is the shape before
schema S1 of Discovery v2: the six tables of the topic policy and the brief --
`topic_briefs`, `policy_denylist`, `policy_names`, `policy_sync_runs`,
`policy_decisions`, `discovery_queries` (`topic-policy-v1`, step DS-1.1 of
`docs/discovery/stage2/plan.md`). Additive too: `user_version` still 4.
`schema_v8.sql` is the shape before schema S2 of Discovery v2: the catalogue
and the runs -- `owner_sources`, `discovery_runs`, `discovery_operations`,
`discovery_quota_days` (`discovery-retrieval-v1`, step DS-2.1a). Additive as
well: `user_version` still 4. `schema_v9.sql` is the shape before schema S3a of
Discovery v2: the shadow's blind comparison -- `discovery_shadow_comparisons`,
one row a day with its rating, and `discovery_shadow_ratings`, the sources of
its two lists with their marks (`discovery-modes-v1`, step DS-3.8a). Additive
as well: `user_version` still 4. `schema_v10.sql` is the shape before schema
S3 of Discovery v2: `discovery_feedback`, the owner's marks on the sources of a
draft written from a pool -- «Не по теме…», «Исключить сайт…», «Добавить в
каталог» (`discovery-feedback-v1`, step DS-4.1). Additive as well:
`user_version` still 4.
The search file of Discovery v2,
`data/discovery.sqlite3`, is another file with a version of its own and a
snapshot of its own per version, `discovery_v<N>.sql` (`tests/test_discovery_store.py`).

`CURRENT` names the shape a fresh database has today. Raising it is part of the
schema change, in the same commit.

`sqlite_schema.sql` keeps the statement text as written, comments included, so
the rendering strips `--` comments and collapses whitespace: the snapshot
records structure, and rewording a comment inside `CREATE TABLE` is not a
schema change.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from app.content_generation import ContentGenerator
from app.db import Database
from app.service import AINewsService

SNAPSHOTS = Path(__file__).parent / "snapshots"
CURRENT = "schema_v11.sql"


def _normalize(sql: str) -> str:
    without_comments = re.sub(r"--[^\n]*", "", sql)
    return " ".join(without_comments.split())


def render_schema(conn: sqlite3.Connection) -> str:
    """Every object of `sqlite_schema`, one block each, in a stable order."""

    rows = conn.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_schema ORDER BY type, tbl_name, name"
    ).fetchall()
    blocks = []
    for row in rows:
        header = f"-- {row['type']} {row['name']} on {row['tbl_name']}"
        body = _normalize(row["sql"]) if row["sql"] else "(autoindex)"
        blocks.append(f"{header}\n{body}")
    return "\n\n".join(blocks) + "\n"


def fresh_schema(settings) -> str:
    database = Database(":memory:")
    AINewsService(settings, database, ContentGenerator(settings))
    return render_schema(database.conn)


def test_a_fresh_database_has_the_recorded_shape(settings) -> None:
    expected = (SNAPSHOTS / CURRENT).read_text(encoding="utf-8")
    actual = fresh_schema(settings)
    assert actual == expected, (
        "the database shape differs from tests/snapshots/" + CURRENT + "; "
        "a schema change is made on purpose, with the snapshot edited in the same commit"
    )


def test_the_snapshot_is_the_whole_schema(settings) -> None:
    """Every table the code creates is in the snapshot -- a guard against a
    rendering that silently skips objects."""

    database = Database(":memory:")
    AINewsService(settings, database, ContentGenerator(settings))
    tables = {
        row["name"]
        for row in database.conn.execute(
            "SELECT name FROM sqlite_schema WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    recorded = set(re.findall(r"^-- table (\S+) on", (SNAPSHOTS / CURRENT).read_text(encoding="utf-8"), re.M))
    assert tables <= recorded, sorted(tables - recorded)
    assert len(tables) >= 22
