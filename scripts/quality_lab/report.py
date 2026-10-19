"""The quality report over a copy of the production database (`docs/quality_lab.md`).

    python -m scripts.quality_lab.report --db /path/to/copy.sqlite3 --since 2026-10-19

The database is opened read-only (`mode=ro`): the report is run on a copy taken
from the VM, never on the live file, and it cannot write even to the copy. One
row per daily draft in `post_drafts`; the spend comes from `generation_usage`
by the `call_id` each prompt of the draft's log carries. Prompts, answers and
source text are read to measure them and are not written out: the report holds
numbers, the draft id and its first line.

Writes the Russian report to `data/quality_lab/report-<since>.md` (git-ignored)
unless `--out` says otherwise, and the per-post numbers as JSON with `--json`.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

from scripts.quality_lab import DEFAULT_DATA_ROOT
from scripts.quality_lab.measure import PostMeasure, measure_post, render_markdown, summarize

RUB = "RUB"


def connect_read_only(path: Path) -> sqlite3.Connection:
    """The database file, read-only; a missing file is an error rather than a new empty base."""

    if not path.is_file():
        raise FileNotFoundError(f"no database at {path}")
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {str(row["name"]) for row in connection.execute(f"PRAGMA table_info({table})")}


def load_costs(connection: sqlite3.Connection) -> dict[str, float]:
    """Rubles per `call_id`, every attempt of a call summed; other currencies are left out."""

    if "generation_usage" not in {
        str(row["name"]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }:
        return {}
    rows = connection.execute(
        "SELECT call_id, SUM(cost_micros) AS micros FROM generation_usage "
        "WHERE currency = ? AND cost_micros IS NOT NULL GROUP BY call_id",
        (RUB,),
    )
    return {str(row["call_id"]): int(row["micros"]) / 1_000_000 for row in rows}


def load_measures(
    connection: sqlite3.Connection,
    *,
    since: str = "",
    owner: str = "",
) -> list[PostMeasure]:
    """One measure per draft created on or after `since`, oldest first."""

    columns = _columns(connection, "post_drafts")
    clauses, params = [], []
    if since:
        clauses.append("created_at >= ?")
        params.append(since)
    if owner and "owner_account_id" in columns:
        clauses.append("owner_account_id = ?")
        params.append(owner)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = connection.execute(
        f"SELECT draft_id, created_at, body_ru, metadata_json FROM post_drafts {where} ORDER BY created_at",
        params,
    ).fetchall()
    costs = load_costs(connection)
    measures: list[PostMeasure] = []
    for row in rows:
        try:
            metadata = json.loads(row["metadata_json"] or "{}")
        except ValueError:
            metadata = {}
        measures.append(
            measure_post(
                draft_id=str(row["draft_id"]),
                created_at=str(row["created_at"]),
                body=str(row["body_ru"] or ""),
                metadata=metadata if isinstance(metadata, dict) else {},
                costs=costs,
            )
        )
    return measures


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Quality report over a read-only copy of the database.")
    parser.add_argument("--db", required=True, help="path to a copy of the SQLite database")
    parser.add_argument("--since", default="", help="first day to include, YYYY-MM-DD")
    parser.add_argument("--owner", default="", help="only drafts of this account id")
    parser.add_argument("--out", default="", help="Markdown report path")
    parser.add_argument("--json", default="", help="also write the per-post numbers here")
    args = parser.parse_args(argv)

    connection = connect_read_only(Path(args.db))
    try:
        measures = load_measures(connection, since=args.since, owner=args.owner)
    finally:
        connection.close()
    summary = summarize(measures)
    title = f"Качество статей: черновики с {args.since}" if args.since else "Качество статей: все черновики"
    out = Path(args.out) if args.out else DEFAULT_DATA_ROOT / f"report-{args.since or 'all'}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_markdown(summary, measures, title=title), encoding="utf-8")
    if args.json:
        Path(args.json).write_text(
            json.dumps(
                {"summary": summary, "posts": [m.as_dict() for m in measures]}, ensure_ascii=False, indent=2
            ),
            encoding="utf-8",
        )
    print(f"{len(measures)} drafts measured; report: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
