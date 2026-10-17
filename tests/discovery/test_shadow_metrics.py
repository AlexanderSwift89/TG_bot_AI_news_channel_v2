"""Gate G-S3 read from schema S3a alone: P@k of v2, the coverage of the marks, the sign test (step DS-3.8a).

`docs/discovery/stage2/plan.md` §3, gate G-S3 and decision R-D17: P@k by the
owner's marks of the sources of v2, at least 0.85 (0.80 for narrow and regional
topics), over every weekday run -- a failed run is a loss; the marks cover at
least 90 %; the blind comparison is the secondary signal, a sign test without
the ties. `docs/discovery/09-evaluation.md` §3.2 and §3.4: P@k is the share of
the issue marked on the topic, an empty issue is 0.

The rows are synthetic, written straight into a fresh schema; the SQL is the
protocol the summary of step DS-3.8b runs. It reads the two shadow tables and
nothing else: the runs they name go after 90 days, the metric does not.
"""

from __future__ import annotations

import sqlite3
from math import comb

import pytest

from app.db import Database

WINDOW = ("2026-10-19", "2026-10-24")

# One row per comparison: the counts of its two lists, and whether its day counts.
DAYS_SQL = """
SELECT c.id, c.account_id, c.topic_slug, c.post_date, c.run_state, c.k, c.rating,
       COUNT(CASE WHEN r.list_side = 'v2' THEN 1 END) AS shown_v2,
       COUNT(CASE WHEN r.list_side = 'v2' AND r.label IS NOT NULL THEN 1 END) AS labeled_v2,
       COUNT(CASE WHEN r.list_side = 'v2' AND r.label >= 1 THEN 1 END) AS relevant_v2,
       COUNT(CASE WHEN r.list_side = 'v1' AND r.label IS NOT NULL THEN 1 END) AS labeled_v1,
       COUNT(CASE WHEN r.list_side = 'v1' AND r.label >= 1 THEN 1 END) AS relevant_v1
FROM discovery_shadow_comparisons c
LEFT JOIN discovery_shadow_ratings r ON r.comparison_id = c.id
WHERE c.post_date BETWEEN :date_from AND :date_to
  AND CAST(strftime('%w', c.post_date) AS INTEGER) BETWEEN 1 AND 5
  AND (:owner IS NULL OR c.account_id = :owner)
GROUP BY c.id
"""

GATE_SQL = f"""
WITH days AS ({DAYS_SQL})
SELECT
  COUNT(*) AS days,
  COALESCE(SUM(run_state = 'failed'), 0) AS failed,
  COALESCE(SUM(run_state <> 'failed' AND shown_v2 = 0), 0) AS empty_issue,
  COALESCE(SUM(run_state <> 'failed' AND shown_v2 > 0 AND labeled_v2 = 0), 0) AS unlabeled_days,
  AVG(CASE WHEN run_state = 'failed' OR shown_v2 = 0 THEN 0.0
           WHEN labeled_v2 = 0 THEN NULL
           ELSE CAST(relevant_v2 AS REAL) / labeled_v2 END) AS precision_mean,
  COUNT(CASE WHEN run_state = 'failed' OR shown_v2 = 0 OR labeled_v2 > 0 THEN 1 END) AS precision_days,
  COALESCE(SUM(relevant_v2), 0) AS relevant_v2,
  COALESCE(SUM(labeled_v2), 0) AS labeled_v2,
  COALESCE(SUM(shown_v2), 0) AS shown_v2,
  COALESCE(SUM(CASE WHEN run_state = 'failed' OR shown_v2 = 0 THEN k ELSE 0 END), 0) AS missed_slots,
  AVG(CASE WHEN labeled_v1 > 0 THEN CAST(relevant_v1 AS REAL) / labeled_v1 END) AS precision_v1_mean,
  COALESCE(SUM(rating IS NOT NULL), 0) AS rated,
  COALESCE(SUM(rating = 'better'), 0) AS better,
  COALESCE(SUM(rating = 'same'), 0) AS same,
  COALESCE(SUM(rating = 'worse'), 0) AS worse
FROM days
"""


def _comparison(
    conn: sqlite3.Connection,
    owner: str,
    post_date: str,
    *,
    topic: str = "housing",
    state: str = "ready",
    k: int = 10,
    side: str | None = "A",
    v2: tuple[int | None, ...] = (),
    v1: tuple[int | None, ...] = (),
    rating: str | None = None,
) -> int:
    rated = ("moderator:editor", f"{post_date}T09:00:00") if rating else (None, None)
    cursor = conn.execute(
        "INSERT INTO discovery_shadow_comparisons(account_id, post_date, topic_slug, run_id, run_state, k, v1_side, "
        "rating, rated_by, rated_at, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (owner, post_date, topic, f"run-{owner}-{post_date}", state, k, side, rating, *rated, f"{post_date}T03:00:00"),
    )
    comparison = int(cursor.lastrowid)
    for list_side, labels in (("v1", v1), ("v2", v2)):
        for position, label in enumerate(labels, start=1):
            marked = ("moderator:editor", f"{post_date}T08:00:00") if label is not None else (None, None)
            conn.execute(
                "INSERT INTO discovery_shadow_ratings(comparison_id, list_side, position, source_url, source_host, title, "
                "excerpt, label, labeled_by, labeled_at, created_at) VALUES(?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?)",
                (
                    comparison, list_side, position, f"https://{list_side}-{position}.example.test/{post_date}",
                    f"{list_side}-{position}.example.test", f"Синтетический заголовок {position}", label, *marked,
                    f"{post_date}T03:00:00",
                ),
            )
    return comparison


@pytest.fixture()
def conn() -> sqlite3.Connection:
    database = Database(":memory:")
    database.init_schema()
    connection = database.conn
    # Owner A, topic «housing», the week of 2026-10-19 (Monday) to 2026-10-23 (Friday).
    _comparison(connection, "owner-a", "2026-10-19", v2=(2, 1, 0, 1), v1=(1, 0, 0), rating="better")  # P = 3/4
    _comparison(connection, "owner-a", "2026-10-20", state="failed", side=None)  # a failed run: a loss
    _comparison(connection, "owner-a", "2026-10-21", state="partial", v2=(2, 2, None), v1=(None, None))  # P = 2/2
    _comparison(connection, "owner-a", "2026-10-22", k=5, side="B", v1=(1, 1), rating="worse")  # an empty issue: 0
    _comparison(connection, "owner-a", "2026-10-23", side=None, v2=(None, None))  # nothing marked yet
    # A Saturday and the week before: outside what the gate counts.
    _comparison(connection, "owner-a", "2026-10-24", v2=(0, 0))
    _comparison(connection, "owner-a", "2026-10-12", v2=(0,))
    # Owner B, topic «auto», Monday.
    _comparison(connection, "owner-b", "2026-10-19", topic="auto", v2=(1, 1), v1=(0, 1), rating="same")
    connection.commit()
    return connection


def _gate(conn: sqlite3.Connection, owner: str | None = None) -> sqlite3.Row:
    return conn.execute(GATE_SQL, {"date_from": WINDOW[0], "date_to": WINDOW[1], "owner": owner}).fetchone()


def test_every_weekday_run_counts_and_a_failed_run_is_a_loss(conn: sqlite3.Connection) -> None:
    gate = _gate(conn)

    assert gate["days"] == 6  # five days of A and one of B; not the Saturday, not the week before
    assert (gate["failed"], gate["empty_issue"], gate["unlabeled_days"]) == (1, 1, 1)
    # Monday 3/4, the failed Tuesday 0, Wednesday 2/2, the empty Thursday 0, B's Monday 2/2;
    # Friday, nothing marked, waits for its marks and is not in the mean.
    assert gate["precision_days"] == 5
    assert gate["precision_mean"] == pytest.approx((0.75 + 0 + 1 + 0 + 1) / 5)
    # Pooled: the relevant marks over the marks, a failed run and an empty issue missing all their places.
    assert (gate["relevant_v2"], gate["labeled_v2"], gate["missed_slots"]) == (7, 8, 15)
    assert gate["relevant_v2"] / (gate["labeled_v2"] + gate["missed_slots"]) == pytest.approx(7 / 23)


def test_the_coverage_is_the_share_of_marked_sources_of_v2(conn: sqlite3.Connection) -> None:
    gate = _gate(conn)

    assert (gate["labeled_v2"], gate["shown_v2"]) == (8, 11)
    assert gate["labeled_v2"] / gate["shown_v2"] == pytest.approx(8 / 11)


def test_the_marks_of_v1_are_read_apart(conn: sqlite3.Connection) -> None:
    """The lists are marked alike, so a mark does not tell them apart; v1's precision is a reference, never the gate."""

    assert _gate(conn)["precision_v1_mean"] == pytest.approx((1 / 3 + 1 + 0.5) / 3)


def test_the_sign_test_drops_the_ties(conn: sqlite3.Connection) -> None:
    gate = _gate(conn)
    assert (gate["rated"], gate["better"], gate["same"], gate["worse"]) == (3, 1, 1, 1)

    # Eight days of owner C from Monday 2026-10-26, each «v2 better».
    for day in ("2026-10-26", "2026-10-27", "2026-10-28", "2026-10-29", "2026-10-30", "2026-10-31", "2026-11-01", "2026-11-02"):
        _comparison(conn, "owner-c", day, topic="auto", v2=(1,), v1=(0,), rating="better")
    rows = conn.execute(GATE_SQL, {"date_from": "2026-10-19", "date_to": "2026-11-30", "owner": None}).fetchone()
    better, worse = rows["better"], rows["worse"]
    assert (better, rows["same"], worse) == (7, 1, 1)  # two of the eight fall on a weekend
    n, low = better + worse, min(better, worse)
    p = min(1.0, 2 * sum(comb(n, i) for i in range(low + 1)) / 2**n)
    assert p == pytest.approx(2 * (1 + 8) / 256)


def test_one_owner_is_read_alone(conn: sqlite3.Connection) -> None:
    assert _gate(conn, "owner-b")["days"] == 1
    assert _gate(conn, "owner-a")["days"] == 5
    assert _gate(conn, "nobody")["days"] == 0


def test_a_day_has_one_comparison_and_one_rating(conn: sqlite3.Connection) -> None:
    """One comparison an owner's day and a run; a rating needs two lists, its author and its moment; a mark too."""

    with pytest.raises(sqlite3.IntegrityError):
        _comparison(conn, "owner-a", "2026-10-19")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO discovery_shadow_comparisons(account_id, post_date, topic_slug, run_id, run_state, k, created_at) "
            "VALUES('owner-z', '2026-10-19', 'auto', 'run-owner-a-2026-10-19', 'ready', 10, '2026-10-19T03:00:00')"
        )
    with pytest.raises(sqlite3.IntegrityError):
        _comparison(conn, "owner-z", "2026-10-21", side=None, rating="better")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE discovery_shadow_comparisons SET rating = 'better' WHERE post_date = '2026-10-21' AND account_id = 'owner-a'"
        )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE discovery_shadow_ratings SET label = 1 WHERE label IS NULL")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE discovery_shadow_ratings SET label = 3, labeled_by = 'x', labeled_at = 'y' WHERE label IS NULL")
    # The price is the rating's: none before it.
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE discovery_shadow_comparisons SET cost_rub_micros = 1 WHERE rating IS NULL")


def test_an_excerpt_and_a_title_stay_within_300_characters(conn: sqlite3.Connection) -> None:
    """I-D7: no more than 300 characters of a source in the main database."""

    for column in ("excerpt", "title"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(f"UPDATE discovery_shadow_ratings SET {column} = ? WHERE id = 1", ("я" * 301,))
    conn.execute("UPDATE discovery_shadow_ratings SET excerpt = ? WHERE id = 1", ("я" * 300,))
