"""The dispute of a refusal and the administrator's answer to it (POL-06; step DS-1.7).

`docs/discovery/02-product.md` POL-06, `docs/discovery/07-topic-policy.md`
§1.7, `docs/discovery/12-topic-intake-ux.md` (в1, в4, в5), decision R-D21. A
refusal of level T is never saved anywhere but the journal of decisions
(POL-03): what a moderator disputes is the decision itself, by the number the
refusal showed them. Both the dispute and the answer are rows of that journal
(`app/discovery/policy/decisions.py`), appended and never rewritten: the
dispute refers to the refusal, the review to the dispute.

**A dispute** is the owner's, one per refusal -- a refusal is one version of
one input (POL-06) --, at most three a calendar month of the service's time
zone (R-D21), and only while the input of the refusal is still in the journal:
after 90 days (POL-03) the administrator would have nothing to read. The
moderator may add a comment; the text of the topic is already in the journal.

**The answer** is the administrator's alone:
- «Отказ верен» (`uphold`) -- final for this input under this policy;
- «Отказ ошибочен» (`overturn`) -- the classification was a mistake. It is
  never possible for the categories whose refusal is final (`refusal_final`
  of the catalogue: «З-01»..«З-06», «З-12»), and not for a rubric of v1: the
  dictionaries alone refuse such a rubric, and a mistake there is mended in
  the dictionaries, under a new policy version, not for one owner. An
  overturned refusal does not make a brief out of nothing -- the parse of the
  refused input was discarded with it (POL-03): the same description, parsed
  again by its owner, comes back «на одобрении» instead of refused
  (`app/discovery/policy/topic_level.py`), and the administrator approves the
  version like any restricted topic.

Nothing here goes to a network or a model, and every function takes the
locks of the journal it reads.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from app.discovery.policy import decisions as journal
from app.discovery.policy.catalogue import CATALOGUE, Catalogue
from app.discovery.policy.verdict import OUTCOME_REFUSED
from app.time_utils import as_utc_naive, utc_now_naive

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.service import AINewsService

DISPUTES_PER_MONTH = 3
COMMENT_MAX_CHARS = 500
DECISION_UPHOLD = "uphold"
DECISION_OVERTURN = "overturn"
DECISIONS = (DECISION_UPHOLD, DECISION_OVERTURN)
# What a moderator may dispute: a refusal of level T, of a topic of v2 or of a
# rubric of v1. A suspension of a saved rubric is lifted by editing it.
DISPUTABLE = ((journal.KIND_TOPIC, OUTCOME_REFUSED), (journal.KIND_RUBRIC, OUTCOME_REFUSED))

STATE_OPEN = journal.OUTCOME_OPEN
STATE_UPHELD = journal.OUTCOME_UPHELD
STATE_OVERTURNED = journal.OUTCOME_OVERTURNED

DISPUTE_LIMIT_DETAIL = f"disputes are limited to {DISPUTES_PER_MONTH} a month"


@dataclass(frozen=True, slots=True)
class Dispute:
    """One dispute, its refusal and the answer to it, as the journal holds them."""

    dispute_id: str
    account_id: str
    created_at: str
    actor: str
    comment: str | None
    refusal: dict[str, Any]
    review: dict[str, Any] | None

    @property
    def state(self) -> str:
        return STATE_OPEN if self.review is None else str(self.review["outcome"])

    @property
    def refusal_id(self) -> str:
        return str(self.refusal["decision_id"])

    @property
    def category(self) -> str | None:
        return self.refusal.get("primary_code")


def overturn_allowed(refusal: dict[str, Any], catalogue: Catalogue = CATALOGUE) -> bool:
    """Whether «Отказ ошибочен» is the administrator's to give: a topic of v2, a category the law lets be wrong."""

    return refusal.get("kind") == journal.KIND_TOPIC and refusal.get("primary_code") not in catalogue.final_refusal_codes


def month_start(now: datetime, timezone: str) -> tuple[str, date]:
    """The start of the calendar month of `now` in the service's zone, as naive UTC (ISO), and the first day of the next."""

    zone = ZoneInfo(timezone)
    local = as_utc_naive(now).replace(tzinfo=UTC).astimezone(zone)
    first = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    following = (first + timedelta(days=32)).replace(day=1)
    return first.astimezone(UTC).replace(tzinfo=None).isoformat(), following.date()


class DisputeDesk:
    """Disputes of one service: opened by an owner, answered by the administrator."""

    def __init__(self, service: AINewsService, *, catalogue: Catalogue = CATALOGUE) -> None:
        self.service = service
        self.catalogue = catalogue

    @property
    def db(self):
        return self.service.db

    def _dispute(self, row: dict[str, Any]) -> Dispute:
        refusal = journal.find_decision(self.db, str(row["refers_to"])) or {}
        review = row.get("review") if "review" in row else journal.review_of(self.db, str(row["decision_id"]))
        return Dispute(
            dispute_id=str(row["decision_id"]),
            account_id=str(row["account_id"]),
            created_at=str(row["created_at"]),
            actor=str(row["actor"]),
            comment=row.get("comment"),
            refusal=refusal,
            review=review,
        )

    def usage(self, owner: str, now: datetime | None = None) -> dict[str, Any]:
        """How many disputes the owner opened this month, the limit, and from when the next is possible."""

        since, following = month_start(now or utc_now_naive(), self.service.settings.timezone)
        used = journal.disputes_since(self.db, owner, since)
        return {
            "used": used,
            "limit": DISPUTES_PER_MONTH,
            "next_from": following.isoformat() if used >= DISPUTES_PER_MONTH else None,
        }

    def open(self, owner: str, refusal_id: str, *, actor: str, comment: str | None = None, now: datetime | None = None) -> Dispute:
        """Dispute the refusal `refusal_id` of `owner`. Another owner's refusal does not exist here (I-D1)."""

        moment = as_utc_naive(now or utc_now_naive())
        refusal = journal.find_decision(self.db, refusal_id)
        if refusal is None or refusal["account_id"] != owner:
            raise ValueError("decision not found")
        if (refusal["kind"], refusal["outcome"]) not in DISPUTABLE:
            raise ValueError("decision is not a refusal")
        made = datetime.fromisoformat(str(refusal["created_at"]))
        if moment - made > timedelta(days=journal.INPUT_RETENTION_DAYS):
            raise ValueError("refusal is too old to dispute")
        if journal.dispute_of(self.db, refusal_id) is not None:
            raise ValueError("refusal is already disputed")
        text = " ".join(str(comment or "").split())
        if len(text) > COMMENT_MAX_CHARS:
            raise ValueError(f"dispute comment must be at most {COMMENT_MAX_CHARS} characters")
        if self.usage(owner, moment)["next_from"] is not None:
            raise ValueError(DISPUTE_LIMIT_DETAIL)
        dispute_id = journal.record_decision(
            self.db,
            account_id=owner,
            kind=journal.KIND_DISPUTE,
            trigger=journal.KIND_DISPUTE,
            outcome=journal.OUTCOME_OPEN,
            actor=actor,
            topic_slug=refusal["topic_slug"],
            brief_version=refusal["brief_version"],
            tier=refusal["tier"],
            primary_code=refusal["primary_code"],
            codes=refusal["codes"],
            comment=text or None,
            refers_to=refusal_id,
            input_sha256=refusal["input_sha256"],
            policy_version=int(refusal["policy_version"]),
            now=moment,
        )
        found = journal.find_decision(self.db, dispute_id)
        assert found is not None
        return self._dispute(found)

    def find(self, dispute_id: str) -> Dispute | None:
        row = journal.find_decision(self.db, dispute_id)
        if row is None or row["kind"] != journal.KIND_DISPUTE:
            return None
        return self._dispute(row)

    def for_owner(self, owner: str, *, limit: int = 20) -> list[Dispute]:
        return [self._dispute(row) for row in journal.disputes(self.db, account_id=owner, limit=limit)]

    def open_disputes(self, *, limit: int = 100) -> list[Dispute]:
        """Every owner's disputes the administrator has not answered, newest first."""

        return [self._dispute(row) for row in journal.disputes(self.db, open_only=True, limit=limit)]

    def decide(self, dispute_id: str, *, decision: str, actor: str, comment: str | None = None) -> Dispute:
        """The administrator's answer: `uphold` («Отказ верен») or `overturn` («Отказ ошибочен»)."""

        found = self.find(dispute_id)
        if found is None:
            raise ValueError("dispute not found")
        if decision not in DECISIONS:
            raise ValueError(f"decision must be one of {', '.join(DECISIONS)}")
        if found.review is not None:
            raise ValueError("dispute is already decided")
        if decision == DECISION_OVERTURN and not overturn_allowed(found.refusal, self.catalogue):
            raise ValueError(
                "refusal cannot be overturned: its category's refusal is final, or it is a rubric of v1 "
                "the dictionaries refuse"
            )
        refusal = found.refusal
        journal.record_decision(
            self.db,
            account_id=found.account_id,
            kind=journal.KIND_DISPUTE_REVIEW,
            trigger=decision,
            outcome=STATE_OVERTURNED if decision == DECISION_OVERTURN else STATE_UPHELD,
            actor=actor,
            topic_slug=refusal.get("topic_slug"),
            brief_version=refusal.get("brief_version"),
            tier=refusal.get("tier"),
            primary_code=refusal.get("primary_code"),
            codes=refusal.get("codes") or (),
            comment=" ".join(str(comment or "").split()) or None,
            refers_to=dispute_id,
            input_sha256=refusal.get("input_sha256"),
            # The review holds under the policy the refusal was given under:
            # level T finds an overturn by the input and the policy version.
            policy_version=int(refusal.get("policy_version") or self.catalogue.version),
        )
        updated = self.find(dispute_id)
        assert updated is not None
        return updated
