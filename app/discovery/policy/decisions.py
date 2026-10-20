"""The journal of decisions on topics, `policy_decisions`: appended, never rewritten (`07` §1.7, POL-01..POL-10).

Schema S1 (step DS-1.1) made the table; this module is its only writer. Every
verdict of level T goes in with its votes and dictionary hits, and every
check of a v1 rubric; the administrator's decisions and the disputes join it
with step 1.7. A row is never updated, with the one exception the policy
makes: `input_text`, the raw input of a topic that was refused and so never
saved anywhere else, is cleared after 90 days, while the category, the codes
and `input_sha256` stay (POL-03). The journal itself is kept twelve months
(plan §2.3). Both purges are functions here; the job that runs them is the
`discovery` job's retention (step 1.3b).

What a row holds for whom: the votes (with `rationale_admin`) and the
dictionary hits are the administrator's; a moderator is shown a category and a
reason text, never these (change `topic-brief-v1`). Nothing here is logged:
an input is a moderator's words.

Every function takes `db.lock` itself -- callers come from HTTP threads and
from the saving of a plan, which already holds it (the lock is re-entrant).
"""

from __future__ import annotations

import hashlib
import json
import secrets
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

from app.db import Database
from app.discovery.policy.catalogue import POLICY_VERSION
from app.time_utils import utc_now_naive

# What was decided on, and what set it off.
KIND_TOPIC = "topic_verdict"
KIND_RUBRIC = "rubric_check"
# The administrator's decision on a version awaiting one (`BriefDesk.decide`).
KIND_ADMIN_DECISION = "admin_decision"
# A moderator's dispute of a refusal, and the administrator's answer to it
# (POL-06, step DS-1.7, `app/discovery/disputes.py`): the dispute refers to the
# refusal, the review to the dispute.
KIND_DISPUTE = "dispute"
KIND_DISPUTE_REVIEW = "dispute_review"
# A version in force sent back to the administrator by the gates of its own
# plan: three queries of it in a row stopped (`07` §1.2, step DS-2.9,
# `BriefDesk.hold_for_review`).
KIND_QUERY_REVIEW = "query_review"
TRIGGER_PARSE = "parse"
TRIGGER_SAVE = "save"
TRIGGER_RECLASSIFY = "reclassify"
TRIGGER_PLAN_SAVE = "plan_save"
TRIGGER_PLAN_PASS = "plan_pass"
TRIGGER_QUERY_GATES = "query_gates"

# Outcomes beyond the verdicts of `verdict.py`: a v1 rubric found forbidden
# once saved is suspended, one that touches a category is flagged, and the
# rest is clear.
OUTCOME_SUSPENDED = "suspended"
OUTCOME_FLAGGED = "flagged"
OUTCOME_CLEAR = "clear"
# A dispute is open until the administrator answers it: the refusal stands
# («Отказ верен») or it was a misclassification.
OUTCOME_OPEN = "open"
OUTCOME_UPHELD = "upheld"
OUTCOME_OVERTURNED = "overturned"
# The version is the administrator's to look at again: «на ручную проверку».
OUTCOME_HELD = "held_for_review"

INPUT_RETENTION_DAYS = 90
JOURNAL_RETENTION_DAYS = 365


def input_digest(text: str) -> str:
    """sha256 of an input as written, up to Unicode normal form and outer spaces: what stays after 90 days."""

    normal = unicodedata.normalize("NFC", str(text or "")).strip()
    return hashlib.sha256(normal.encode("utf-8")).hexdigest()


def new_decision_id() -> str:
    """The number a refusal shows for a dispute: short, unambiguous, unguessable."""

    return secrets.token_hex(5).upper()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def record_decision(
    db: Database,
    *,
    account_id: str,
    kind: str,
    outcome: str,
    actor: str,
    trigger: str | None = None,
    topic_slug: str | None = None,
    brief_version: int | None = None,
    tier: str | None = None,
    primary_code: str | None = None,
    codes: Sequence[str] = (),
    votes: Sequence[Mapping[str, Any]] = (),
    dictionary: Sequence[Mapping[str, Any]] = (),
    conditions: Sequence[str] = (),
    comment: str | None = None,
    refers_to: str | None = None,
    input_text: str | None = None,
    keep_input: bool = False,
    input_sha256: str | None = None,
    policy_version: int = POLICY_VERSION,
    now: datetime | None = None,
) -> str:
    """Append one decision and return its number.

    `input_text` is hashed always and kept only with `keep_input` -- the raw
    input of a refused topic, the one place it lives (POL-03). A decision about
    another decision -- a dispute, a review -- carries the hash of the input it
    is about (`input_sha256`) and never the text.
    """

    decision_id = new_decision_id()
    created_at = (now or utc_now_naive()).isoformat()
    digest = input_digest(input_text) if input_text is not None else input_sha256
    with db.lock:
        db.conn.execute(
            """
            INSERT INTO policy_decisions(
              decision_id, created_at, account_id, topic_slug, brief_version, kind, trigger,
              policy_version, tier, primary_code, codes_json, outcome, votes_json,
              dictionary_json, conditions_json, actor, comment, refers_to, input_sha256, input_text
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                decision_id, created_at, account_id, topic_slug, brief_version, kind, trigger,
                policy_version, tier, primary_code, _json(list(codes)), outcome, _json(list(votes)),
                _json(list(dictionary)), _json(list(conditions)), actor, comment, refers_to, digest,
                input_text if keep_input else None,
            ),
        )
        db.conn.commit()
    return decision_id


def _row(row: Any) -> dict[str, Any]:
    entry = dict(row)
    for column in ("codes_json", "votes_json", "dictionary_json", "conditions_json"):
        entry[column.removesuffix("_json")] = json.loads(entry.pop(column) or "[]")
    return entry


def decisions_for(
    db: Database, account_id: str, topic_slug: str | None = None, *, limit: int = 50
) -> list[dict[str, Any]]:
    """An owner's decisions, newest first -- the administrator's view, votes included."""

    query = "SELECT * FROM policy_decisions WHERE account_id = ?"
    params: list[Any] = [account_id]
    if topic_slug is not None:
        query += " AND topic_slug = ?"
        params.append(topic_slug)
    query += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with db.lock:
        rows = db.conn.execute(query, tuple(params)).fetchall()
    return [_row(row) for row in rows]


def find_decision(db: Database, decision_id: str) -> dict[str, Any] | None:
    with db.lock:
        row = db.conn.execute("SELECT * FROM policy_decisions WHERE decision_id = ?", (decision_id,)).fetchone()
    return _row(row) if row is not None else None


def latest_verdict_id(db: Database, account_id: str, topic_slug: str, brief_version: int) -> str | None:
    """The number of the newest verdict of level T on one version of a brief: what a decision on it answers."""

    with db.lock:
        row = db.conn.execute(
            "SELECT decision_id FROM policy_decisions WHERE account_id = ? AND topic_slug = ? AND brief_version = ?"
            " AND kind = ? ORDER BY id DESC LIMIT 1",
            (account_id, topic_slug, brief_version, KIND_TOPIC),
        ).fetchone()
    return str(row["decision_id"]) if row is not None else None


def journal_rows(
    db: Database,
    *,
    account_id: str | None = None,
    topic_slug: str | None = None,
    kind: str | None = None,
    before_id: int | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """The journal for the administrator, newest first, a page at a time: everything a row holds."""

    query = "SELECT * FROM policy_decisions WHERE 1 = 1"
    params: list[Any] = []
    for column, value in (("account_id", account_id), ("topic_slug", topic_slug), ("kind", kind)):
        if value is not None:
            query += f" AND {column} = ?"
            params.append(value)
    if before_id is not None:
        query += " AND id < ?"
        params.append(before_id)
    query += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with db.lock:
        rows = db.conn.execute(query, tuple(params)).fetchall()
    return [_row(row) for row in rows]


def latest_hold(db: Database, account_id: str, topic_slug: str, brief_version: int) -> dict[str, Any] | None:
    """The newest «на ручную проверку» of one version of a brief (`KIND_QUERY_REVIEW`): when, and the gates' codes in `comment`."""

    with db.lock:
        row = db.conn.execute(
            "SELECT * FROM policy_decisions WHERE account_id = ? AND topic_slug = ? AND brief_version = ? AND kind = ?"
            " AND outcome = ? ORDER BY id DESC LIMIT 1",
            (account_id, topic_slug, brief_version, KIND_QUERY_REVIEW, OUTCOME_HELD),
        ).fetchone()
    return _row(row) if row is not None else None


def latest_admin_decisions(db: Database, account_id: str, topic_slug: str) -> dict[int, dict[str, Any]]:
    """The administrator's newest decision on each version of one brief, by version: its outcome and comment."""

    with db.lock:
        rows = db.conn.execute(
            "SELECT * FROM policy_decisions WHERE account_id = ? AND topic_slug = ? AND kind = ? ORDER BY id",
            (account_id, topic_slug, KIND_ADMIN_DECISION),
        ).fetchall()
    found: dict[int, dict[str, Any]] = {}
    for row in rows:
        if row["brief_version"] is not None:
            found[int(row["brief_version"])] = _row(row)
    return found


def dispute_of(db: Database, refusal_id: str) -> dict[str, Any] | None:
    """The dispute of one refusal, if it was disputed: one per refusal (POL-06)."""

    with db.lock:
        row = db.conn.execute(
            "SELECT * FROM policy_decisions WHERE kind = ? AND refers_to = ? ORDER BY id LIMIT 1",
            (KIND_DISPUTE, refusal_id),
        ).fetchone()
    return _row(row) if row is not None else None


def review_of(db: Database, dispute_id: str) -> dict[str, Any] | None:
    """The administrator's answer to one dispute, or `None` while it is open."""

    with db.lock:
        row = db.conn.execute(
            "SELECT * FROM policy_decisions WHERE kind = ? AND refers_to = ? ORDER BY id LIMIT 1",
            (KIND_DISPUTE_REVIEW, dispute_id),
        ).fetchone()
    return _row(row) if row is not None else None


def disputes(db: Database, *, account_id: str | None = None, open_only: bool = False, limit: int = 50) -> list[dict[str, Any]]:
    """Disputes, newest first -- one owner's or everybody's -- each with its review under `review` (or `None`)."""

    query = "SELECT * FROM policy_decisions d WHERE d.kind = ?"
    params: list[Any] = [KIND_DISPUTE]
    if account_id is not None:
        query += " AND d.account_id = ?"
        params.append(account_id)
    if open_only:
        query += " AND NOT EXISTS (SELECT 1 FROM policy_decisions r WHERE r.kind = ? AND r.refers_to = d.decision_id)"
        params.append(KIND_DISPUTE_REVIEW)
    query += " ORDER BY d.id DESC LIMIT ?"
    params.append(limit)
    reviews: dict[str, dict[str, Any]] = {}
    with db.lock:
        rows = db.conn.execute(query, tuple(params)).fetchall()
        numbers = [str(row["decision_id"]) for row in rows]
        if numbers:
            marks = ",".join("?" * len(numbers))
            for row in db.conn.execute(
                f"SELECT * FROM policy_decisions WHERE kind = ? AND refers_to IN ({marks})",
                (KIND_DISPUTE_REVIEW, *numbers),
            ).fetchall():
                reviews[str(row["refers_to"])] = _row(row)
    found = []
    for row in rows:
        entry = _row(row)
        entry["review"] = reviews.get(str(entry["decision_id"]))
        found.append(entry)
    return found


def disputes_since(db: Database, account_id: str, since: str) -> int:
    """How many disputes one owner opened from `since` (naive UTC, ISO): the monthly limit of POL-06."""

    with db.lock:
        row = db.conn.execute(
            "SELECT COUNT(*) AS opened FROM policy_decisions WHERE kind = ? AND account_id = ? AND created_at >= ?",
            (KIND_DISPUTE, account_id, since),
        ).fetchone()
    return int(row["opened"] or 0)


def overturned_refusal(db: Database, account_id: str, digest: str, policy_version: int) -> str | None:
    """The administrator's «отказ ошибочен» on this owner's input under this policy version, by its number.

    The review carries the hash of the refused input (`record_decision`,
    `input_sha256`), so level T finds it by the input it is classifying.
    """

    with db.lock:
        row = db.conn.execute(
            "SELECT decision_id FROM policy_decisions WHERE kind = ? AND outcome = ? AND account_id = ?"
            " AND input_sha256 = ? AND policy_version = ? ORDER BY id DESC LIMIT 1",
            (KIND_DISPUTE_REVIEW, OUTCOME_OVERTURNED, account_id, digest, policy_version),
        ).fetchone()
    return str(row["decision_id"]) if row is not None else None


def purge_refused_inputs(db: Database, *, now: datetime | None = None) -> int:
    """Clear the raw input of every decision older than 90 days; the hash and the category stay (POL-03)."""

    before = ((now or utc_now_naive()) - timedelta(days=INPUT_RETENTION_DAYS)).isoformat()
    with db.lock:
        cursor = db.conn.execute(
            "UPDATE policy_decisions SET input_text = NULL WHERE input_text IS NOT NULL AND created_at < ?",
            (before,),
        )
        db.conn.commit()
    return int(cursor.rowcount or 0)


def purge_decisions(db: Database, *, now: datetime | None = None) -> int:
    """Drop the decisions past the journal's twelve months (plan §2.3)."""

    before = ((now or utc_now_naive()) - timedelta(days=JOURNAL_RETENTION_DAYS)).isoformat()
    with db.lock:
        cursor = db.conn.execute("DELETE FROM policy_decisions WHERE created_at < ?", (before,))
        db.conn.commit()
    return int(cursor.rowcount or 0)
