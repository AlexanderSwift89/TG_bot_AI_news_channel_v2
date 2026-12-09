"""The pause of an owner's topic input after refusals (POL-08; decision R-D21 of the stage 2 plan).

Five refusals of one owner's topic input within 24 hours pause that input for
24 hours from the fifth: a parse or a save of a niche or a topic is refused
with `409 topic_input_paused` before a model is asked anything
(`BriefDesk.parse`, `BriefDesk.save`), and the security journal tells the
administrator once, at the fifth (`topic_input_paused`). A dispute stays open
during the pause: it asks nothing of a model.

What counts is what the owner wrote -- a refused parse or save, of a niche or
of a topic (`topic_verdict`, triggers `parse` and `save`). A reclassification
under a new policy version is not the owner's input, a rubric of v1 the
dictionaries refuse is the plan's own decision (`rubric_check`), and a refusal
the administrator found mistaken («Отказ ошибочен») is no refusal. Counted
from the journal of decisions (`policy_decisions`, its owner index), nothing
stored besides: the pause ends by itself, and an overturned refusal lifts the
pause it set off.

The administrator's own input is not paused: the pause is there to tell the
administrator, and nobody would lift theirs. The limits are R-D21's defaults;
the store of limits the administrator changes (`discovery_limits`) comes with
wave 2.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from app.db import Database
from app.discovery.policy import decisions as journal
from app.discovery.policy.verdict import OUTCOME_REFUSED
from app.time_utils import as_utc_naive, utc_now_naive

REFUSALS_PER_DAY = 5
WINDOW = timedelta(hours=24)
PAUSE = timedelta(hours=24)
INPUT_PAUSED_DETAIL = f"topic input is paused after {REFUSALS_PER_DAY} refusals in 24 hours"
# The triggers of a verdict that are the owner's own input.
INPUT_TRIGGERS = (journal.TRIGGER_PARSE, journal.TRIGGER_SAVE)


class InputPaused(ValueError):
    """The owner's topic input waits out a pause; `until` is naive UTC."""

    def __init__(self, until: datetime) -> None:
        super().__init__(INPUT_PAUSED_DETAIL)
        self.until = until


def refusal_times(db: Database, account_id: str, since: datetime) -> list[datetime]:
    """When the owner's topic input was refused from `since` (naive UTC), oldest first, overturned ones left out."""

    with db.lock:
        rows = db.conn.execute(
            """
            SELECT refusal.created_at FROM policy_decisions AS refusal
            WHERE refusal.account_id = ? AND refusal.kind = ? AND refusal.outcome = ?
              AND refusal.trigger IN (?, ?) AND refusal.created_at >= ?
              AND NOT EXISTS (
                SELECT 1 FROM policy_decisions AS dispute
                JOIN policy_decisions AS review ON review.refers_to = dispute.decision_id
                WHERE dispute.account_id = refusal.account_id AND dispute.kind = ?
                  AND dispute.refers_to = refusal.decision_id
                  AND review.account_id = refusal.account_id AND review.kind = ? AND review.outcome = ?
              )
            ORDER BY refusal.created_at, refusal.id
            """,
            (
                account_id,
                journal.KIND_TOPIC,
                OUTCOME_REFUSED,
                *INPUT_TRIGGERS,
                as_utc_naive(since).isoformat(),
                journal.KIND_DISPUTE,
                journal.KIND_DISPUTE_REVIEW,
                journal.OUTCOME_OVERTURNED,
            ),
        ).fetchall()
    return [datetime.fromisoformat(str(row["created_at"])) for row in rows]


def pause_end(times: Sequence[datetime]) -> datetime | None:
    """When the latest pause the refusals at `times` (oldest first) set off ends, or `None`.

    A pause starts at a refusal that is the fifth within 24 hours and lasts 24
    hours from it. No refusal of the owner's input happens during a pause, so
    the four before a fifth are older than 24 hours once it ends: a new pause
    takes five new refusals.
    """

    end: datetime | None = None
    for index in range(REFUSALS_PER_DAY - 1, len(times)):
        if times[index] - times[index - REFUSALS_PER_DAY + 1] <= WINDOW:
            candidate = times[index] + PAUSE
            end = candidate if end is None or candidate > end else end
    return end


def _recent(db: Database, account_id: str, moment: datetime) -> list[datetime]:
    # A pause still on began at most 24 hours ago, with a fifth refusal whose
    # four before it lie at most 24 hours further back.
    return refusal_times(db, account_id, moment - WINDOW - PAUSE)


def paused_until(db: Database, account_id: str, now: datetime | None = None) -> datetime | None:
    """When the owner's paused topic input opens again (naive UTC), or `None` while it is open."""

    moment = as_utc_naive(now or utc_now_naive())
    end = pause_end(_recent(db, account_id, moment))
    return end if end is not None and end > moment else None


def pause_started(db: Database, account_id: str, now: datetime | None = None) -> datetime | None:
    """The end of the pause the owner's newest refusal set off, or `None` when it set off none.

    Read right after a refusal is journaled. A refusal while a pause is
    already on -- two parses sent at once -- extends it and starts nothing, so
    the administrator is told once.
    """

    moment = as_utc_naive(now or utc_now_naive())
    times = _recent(db, account_id, moment)
    if len(times) < REFUSALS_PER_DAY or times[-1] - times[-REFUSALS_PER_DAY] > WINDOW:
        return None
    before = pause_end(times[:-1])
    if before is not None and before > times[-1]:
        return None
    return times[-1] + PAUSE
