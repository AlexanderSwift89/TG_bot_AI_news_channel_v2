"""Count what a database holds, so a migration can be proved to have lost nothing.

The restore drill of 2026-09-22 closed without its step 6 -- the counts were
never compared against the baseline -- and the way not to repeat that is to
make the comparison a command rather than a checklist item
(`docs/deployment/deployment-guide.ru.md` §11.1).

Read-only by construction: the database is opened with `mode=ro`, so this can
be pointed at the live file on the VM while the service is serving.

    python3 deploy/db_counters.py data/service.sqlite3 > before.json
    #  ... deploy, the container migrates on boot ...
    python3 deploy/db_counters.py data/service.sqlite3 --compare before.json

The comparison exits non-zero when a *preserved* count moved: rows a migration
must carry over untouched. Counts that are expected to change -- how many rows
still have no owner, how many settings the new table holds -- are printed as
"changed" and do not fail the check, because that is what the migration is for.

One move of a preserved count is not a loss: `None -> 0`, a table the release
creates, absent on the older side and still empty after the first start. It is
printed as "introduced". That lets a new table enter PRESERVED in the release
that brings it, instead of waiting a release in CHANGING with nobody guarding
its rows; any other move -- rows appearing in a table the older side did not
have, a table that disappeared -- is still reported.

Standard library only, and nothing from `app`: it is uploaded to the VM with
the other operations scripts and run by the host's `python3`, against a file
the container owns and the current code may not be able to open yet.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

# Rows a migration carries over untouched. A difference here is a loss.
PRESERVED: tuple[tuple[str, str], ...] = (
    ("post_drafts", "SELECT COUNT(*) FROM post_drafts"),
    ("published_posts", "SELECT COUNT(*) FROM published_posts"),
    ("published_posts_public", "SELECT COUNT(*) FROM published_posts WHERE visibility = 'public'"),
    ("weekly_summaries", "SELECT COUNT(*) FROM weekly_summaries"),
    ("weekly_summaries_public", "SELECT COUNT(*) FROM weekly_summaries WHERE visibility = 'public'"),
    # Migration v4 rewrites `weekly_summaries` to drop a constraint, and a rewrite
    # is where row ids get renumbered. Covers and surface publications address a
    # digest by its key, the autoincrement counter follows the highest id, and
    # both break silently if the copy does not keep them.
    ("weekly_summaries_max_id", "SELECT MAX(id) FROM weekly_summaries"),
    ("surface_accounts", "SELECT COUNT(*) FROM surface_accounts"),
    ("surface_publications", "SELECT COUNT(*) FROM surface_publications"),
    ("surface_publications_published", "SELECT COUNT(*) FROM surface_publications WHERE state = 'published'"),
    ("surface_content", "SELECT COUNT(*) FROM surface_content"),
    ("post_images", "SELECT COUNT(*) FROM post_images"),
    ("post_image_links", "SELECT COUNT(*) FROM post_image_links"),
    ("moderation_events", "SELECT COUNT(*) FROM moderation_events"),
    ("moderator_accounts", "SELECT COUNT(*) FROM moderator_accounts"),
    ("moderator_sessions_live", "SELECT COUNT(*) FROM moderator_sessions WHERE revoked_at IS NULL"),
    ("generation_usage", "SELECT COUNT(*) FROM generation_usage"),
    ("generation_usage_cost_micros", "SELECT COALESCE(SUM(cost_micros), 0) FROM generation_usage"),
    ("runtime_settings", "SELECT COUNT(*) FROM runtime_settings"),
    ("security_events", "SELECT COUNT(*) FROM security_events"),
    ("usage_rates", "SELECT COUNT(*) FROM usage_rates"),
    # Applications from the landing page (presale-landing-leads-v1): the only
    # place their personal data lives, so a moved count is a lost application.
    # The release that created the table counted it in CHANGING; it is preserved
    # from the next one on, as that release promised.
    ("leads", "SELECT COUNT(*) FROM leads"),
    ("latest_post_date", "SELECT MAX(post_date) FROM published_posts"),
    ("latest_publication_at", "SELECT MAX(created_at) FROM published_posts"),
)

# What the migration is expected to move. Reported, never asserted.
CHANGING: tuple[tuple[str, str], ...] = (
    ("user_version", "PRAGMA user_version"),
    ("account_settings", "SELECT COUNT(*) FROM account_settings"),
    ("post_drafts_ownerless", "SELECT COUNT(*) FROM post_drafts WHERE owner_account_id IS NULL"),
    ("weekly_summaries_ownerless", "SELECT COUNT(*) FROM weekly_summaries WHERE owner_account_id IS NULL"),
    ("weekly_summaries_unkeyed", "SELECT COUNT(*) FROM weekly_summaries WHERE digest_id IS NULL"),
    # 1 before migration v4 and 0 after: the single-column `UNIQUE(week_key)` that
    # allowed one digest per week, whatever its owner.
    (
        "weekly_summaries_week_autoindex",
        "SELECT COUNT(*) FROM pragma_index_list('weekly_summaries') "
        "WHERE name LIKE 'sqlite_autoindex%'",
    ),
    ("surface_accounts_ownerless", "SELECT COUNT(*) FROM surface_accounts WHERE owner_account_id IS NULL"),
    ("generation_usage_ownerless", "SELECT COUNT(*) FROM generation_usage WHERE account_id IS NULL"),
)


def _value(conn: sqlite3.Connection, sql: str) -> object:
    """The first column of the first row, or `None` when the shape is not there yet.

    A table or column that does not exist is the expected answer on the older
    side of a migration, not an error to stop on.
    """

    try:
        row = conn.execute(sql).fetchone()
    except sqlite3.OperationalError:
        return None
    return row[0] if row is not None else None


def counters(path: Path) -> dict[str, object]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return {
            "database": str(path),
            "integrity_check": _value(conn, "PRAGMA integrity_check"),
            "preserved": {name: _value(conn, sql) for name, sql in PRESERVED},
            "changing": {name: _value(conn, sql) for name, sql in CHANGING},
        }
    finally:
        conn.close()


def _introduced(was: object, now: object) -> bool:
    """A table the release creates: absent on the older side, empty after."""

    return was is None and now == 0


def _preserved_moves(before: dict[str, object], after: dict[str, object]) -> list[tuple[str, object, object]]:
    before_preserved = dict(before.get("preserved", {}))  # type: ignore[arg-type]
    after_preserved = dict(after.get("preserved", {}))  # type: ignore[arg-type]
    moves = []
    for name in sorted(set(before_preserved) | set(after_preserved)):
        was, now = before_preserved.get(name), after_preserved.get(name)
        if was != now:
            moves.append((name, was, now))
    return moves


def compare(before: dict[str, object], after: dict[str, object]) -> list[str]:
    """Lines describing every preserved counter that moved. Empty means nothing lost."""

    return [
        f"{name}: {was} -> {now}"
        for name, was, now in _preserved_moves(before, after)
        if not _introduced(was, now)
    ]


def introduced(before: dict[str, object], after: dict[str, object]) -> list[str]:
    """Lines naming every preserved counter whose table this release introduced."""

    return [
        f"{name}: {was} -> {now}"
        for name, was, now in _preserved_moves(before, after)
        if _introduced(was, now)
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("database", type=Path, help="path to the SQLite file; opened read-only")
    parser.add_argument(
        "--compare",
        type=Path,
        default=None,
        metavar="BEFORE.json",
        help="an earlier run of this script; exits 1 when a preserved counter moved",
    )
    args = parser.parse_args(argv)

    if not args.database.exists():
        print(f"no such database: {args.database}", file=sys.stderr)
        return 2
    now = counters(args.database)
    print(json.dumps(now, ensure_ascii=False, indent=2, sort_keys=True))

    if args.compare is None:
        return 0

    before = json.loads(args.compare.read_text(encoding="utf-8"))
    problems = compare(before, now)
    changed = {
        name: (dict(before.get("changing", {})).get(name), value)
        for name, value in dict(now.get("changing", {})).items()
        if dict(before.get("changing", {})).get(name) != value
    }
    if changed:
        print("\nchanged as expected:", file=sys.stderr)
        for name, (was, value) in sorted(changed.items()):
            print(f"  {name}: {was} -> {value}", file=sys.stderr)
    new_tables = introduced(before, now)
    if new_tables:
        print("\nintroduced:", file=sys.stderr)
        for line in new_tables:
            print(f"  {line}", file=sys.stderr)
    if problems:
        print("\nLOST OR REWRITTEN:", file=sys.stderr)
        for line in problems:
            print(f"  {line}", file=sys.stderr)
        return 1
    if now["integrity_check"] != "ok":
        print(f"\nintegrity_check: {now['integrity_check']}", file=sys.stderr)
        return 1
    print("\nevery preserved counter matches", file=sys.stderr)
    return 0


if __name__ == "__main__":  # pragma: no cover - entry point
    raise SystemExit(main())
