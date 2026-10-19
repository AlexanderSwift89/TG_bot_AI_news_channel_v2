"""The author → editor → fact-checker chain: what one agent hands the next.

The editorial loop (`ContentGenerator.run_editorial_review`, and its messenger
twin) used to fact-check once: in round 1, and only when the editor had
mentioned the sourcing. The author's revision after that round was read by the
editor alone, so a figure the reviser invented could be approved and
published. Nothing carried over between rounds either -- the editor of round 2
did not know what it had asked for in round 1, the fact-checker never saw the
editor's doubts, and the author never learnt which claims the sources did
confirm.

This module holds the data that now travels along the chain, and the rules
read off it:

- **Every version is fact-checked.** A candidate the loop may publish carries
  the fact-check of its own text (`text_sha256`); readiness needs a readable
  check without a blocking claim.
- **Every output is the next input.** Issues get ids (`r<round>-e<n>` for the
  editor, `-f<n>` for the fact-checker, `-p<n>` for Python's own blockers); the
  next editor is handed the issues the author was asked to fix and reports
  which were fixed, the fact-checker is handed the editor's doubts about the
  sourcing and the violations it found in the previous version, the author is
  handed both lists plus the claims the sources did confirm.
- **Evidence is the sources and nothing else.** A previous ledger or the
  editor's remarks are hints of where to look; a claim is supported only by a
  source number.

Pure, like `app/editorial_review.py`: no network, no settings.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace

from app.editorial_review import (
    FACT_CHECK_KEYS,
    REVIEW_KEYS,
    ReviewCandidate,
    ReviewIssue,
    ReviewVerdict,
    parse_json_object,
)
from app.knowledge import names_something

# The shape of `editorial_review_json`: 2 adds the chain, the ledger of the
# published version and the steps after the loop. A protocol without the key
# was written by the round-1-only loop.
CHAIN_PROTOCOL_VERSION = 2

# `background` is an explanation of how a technology works or what a term
# means, with nothing in it a source would have to carry
# (`post-knowledge-sheet-v1`): it neither blocks nor counts as supported.
CLAIM_STATUSES = ("supported", "unsupported", "contradicted", "unverifiable", "background")
BACKGROUND_VETO_NOTE = "пояснение с конкретикой (цифра, цитата или название) — ему нужен источник"
BLOCKING_CLAIM_STATUSES = frozenset({"unsupported", "contradicted"})

# What the protocol in `metadata_json` keeps of a ledger. The texts are the
# model's own quotes of the post, never source text (I-D7); blocking claims
# go first so a cut never hides one.
PROTOCOL_CLAIMS_LIMIT = 30
CLAIM_MAX_CHARS = 200
NOTE_MAX_CHARS = 200

FACT_CHECK_FIX = "убери утверждение или замени формулировкой, которая прямо следует из источников"
HEADLINES_ONLY_NOTE = "проверялось только по заголовкам источников"

_ORIGIN_LETTERS = {"editor": "e", "fact_check": "f", "python": "p"}


def text_sha(text: str) -> str:
    """Twelve hexadecimal characters of a text's sha256: which version a record is about."""

    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:12]


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else f"{text[: limit - 1].rstrip()}…"


@dataclass(slots=True)
class Claim:
    """One checkable statement of the text and what the sources say about it."""

    text: str
    status: str
    source: int | None = None
    note: str = ""

    @property
    def blocking(self) -> bool:
        return self.status in BLOCKING_CLAIM_STATUSES

    def as_dict(self) -> dict[str, object]:
        return {
            "claim": _clip(self.text, CLAIM_MAX_CHARS),
            "status": self.status,
            "source": self.source,
            "note": _clip(self.note, NOTE_MAX_CHARS),
        }


@dataclass(slots=True)
class FactCheckResult:
    """The fact-checker's ledger for one version of the text.

    `ok` is false when the answer carried no list of claims at all: an
    unreadable check is not a clean one, and a version without a readable
    check is never ready.
    """

    round: int
    text_sha256: str
    claims: list[Claim] = field(default_factory=list)
    advisory_notes: list[str] = field(default_factory=list)
    ok: bool = True
    error: str = ""
    reused: bool = False

    @property
    def blockers(self) -> list[Claim]:
        return [claim for claim in self.claims if claim.blocking]

    @property
    def supported(self) -> list[Claim]:
        return [claim for claim in self.claims if claim.status == "supported"]

    @property
    def unverifiable(self) -> list[Claim]:
        return [claim for claim in self.claims if claim.status == "unverifiable"]

    def counts(self) -> dict[str, int]:
        counts = dict.fromkeys(CLAIM_STATUSES, 0)
        for claim in self.claims:
            counts[claim.status] = counts.get(claim.status, 0) + 1
        return counts

    def issues(self) -> list[ReviewIssue]:
        """Blocking claims as grounding blockers the author must fix."""

        issues: list[ReviewIssue] = []
        for claim in self.blockers:
            problem = f"«{claim.text}» — {claim.status}"
            if claim.note:
                problem = f"{problem}: {claim.note}"
            issues.append(
                ReviewIssue(
                    criterion="grounding",
                    severity="blocker",
                    problem=problem,
                    fix=FACT_CHECK_FIX,
                    origin="fact_check",
                )
            )
        return issues

    def notes(self) -> list[str]:
        """What the moderator reads and nothing blocks: unverifiable claims, outside doubts."""

        return [
            *(f"не проверяется по источникам: «{claim.text}»" for claim in self.unverifiable),
            *self.advisory_notes,
        ]

    def on_headlines(self) -> FactCheckResult:
        """The ledger read against headlines alone: absent is not the same as false.

        On a stored draft generated before its evidence lines were kept, the
        fact-checker sees the source headlines only -- less than the author
        wrote from. A claim the headlines do not carry is then a claim nobody
        can confirm here, not one the sources deny: it is shown to the
        moderator as unverifiable instead of sending the reviser to cut it.
        A contradiction stays a blocker.
        """

        claims = [
            Claim(claim.text, "unverifiable", claim.source, HEADLINES_ONLY_NOTE)
            if claim.status == "unsupported"
            else claim
            for claim in self.claims
        ]
        return replace(self, claims=claims)

    def again(self, round_no: int) -> FactCheckResult:
        """The same ledger for an unchanged text in a later round: no second call."""

        return replace(self, round=round_no, reused=True)

    def summary(self) -> dict[str, object]:
        return {
            "ran": True,
            "ok": self.ok,
            "reused": self.reused,
            "error": self.error,
            "counts": self.counts(),
        }


UNKNOWN_STATUS_NOTE = "статус не распознан:"

# Stems of the Russian words a fact-checker answers with, in the order they are
# tried: a negation («не подтверждено») before the word it negates.
_STATUS_STEMS = (
    ("не подтвержд", "unsupported"),
    ("неподтвержд", "unsupported"),
    ("нет в источник", "unsupported"),
    ("отсутств", "unsupported"),
    ("противореч", "contradicted"),
    ("опроверг", "contradicted"),
    ("не провер", "unverifiable"),
    ("непровер", "unverifiable"),
    ("нельзя провер", "unverifiable"),
    ("не удалось провер", "unverifiable"),
    ("подтвержд", "supported"),
    ("фон", "background"),
    ("контекст", "background"),
    ("пояснен", "background"),
)


def normalize_claim_status(value: str) -> str | None:
    """A claim status from its English word or a Russian one; `None` when it is neither."""

    word = " ".join(str(value or "").split()).casefold()
    if word in CLAIM_STATUSES:
        return word
    return next((status for stem, status in _STATUS_STEMS if word.startswith(stem)), None)


def _source_index(value: object, evidence_count: int) -> int | None:
    try:
        index = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return index if 1 <= index <= evidence_count else None


def parse_fact_check_result(
    answer: str,
    *,
    evidence_count: int,
    round_no: int = 0,
    text_sha256: str = "",
) -> FactCheckResult:
    """Read a fact-checker answer back into a ledger.

    A claim's `source` is kept only when it names one of the sources the
    checker was given. A status in Russian is read (`normalize_claim_status`);
    a status nobody can read makes the claim `unverifiable` with the word in
    its note, so the moderator sees it -- it used to be dropped, and a ledger
    of such claims read clean. A non-empty list none of whose entries can be
    read is no check at all (`structured-answers-v1`).
    """

    payload = parse_json_object(answer or "", aliases=FACT_CHECK_KEYS)
    raw_claims = payload.get("claims") if payload else None
    if not isinstance(raw_claims, list):
        return FactCheckResult(
            round=round_no,
            text_sha256=text_sha256,
            ok=False,
            error="fact-checker returned no readable list of claims",
        )
    claims: list[Claim] = []
    for entry in raw_claims:
        if not isinstance(entry, dict):
            continue
        text = str(entry.get("claim", "")).strip()
        if not text:
            continue
        raw_status = " ".join(str(entry.get("status", "")).split())
        status = normalize_claim_status(raw_status)
        note = str(entry.get("note", "")).strip()
        if status is None:
            status = "unverifiable"
            note = f"{UNKNOWN_STATUS_NOTE} «{raw_status}»" + (f"; {note}" if note else "")
        if status == "background" and names_something(text):
            # A model cannot excuse a figure or a name by calling it context.
            status, note = "unsupported", BACKGROUND_VETO_NOTE
        claims.append(
            Claim(
                text=text,
                status=status,
                source=_source_index(entry.get("source"), evidence_count),
                note=note,
            )
        )
    if raw_claims and not claims:
        return FactCheckResult(
            round=round_no,
            text_sha256=text_sha256,
            ok=False,
            error=f"fact-checker returned {len(raw_claims)} claims none of which can be read",
        )
    raw_notes = payload.get("advisory_notes")
    notes = (
        [str(note).strip() for note in raw_notes if str(note).strip()]
        if isinstance(raw_notes, list)
        else []
    )
    return FactCheckResult(round=round_no, text_sha256=text_sha256, claims=claims, advisory_notes=notes)


def assign_issue_ids(issues: Iterable[ReviewIssue], round_no: int) -> None:
    """Give each issue without an id one: `r<round>-<origin letter><n>`, counted per origin."""

    counters: dict[str, int] = {}
    for issue in issues:
        if issue.id:
            continue
        letter = _ORIGIN_LETTERS.get(issue.origin, "e")
        counters[letter] = counters.get(letter, 0) + 1
        issue.id = f"r{round_no}-{letter}{counters[letter]}"


def parse_issue_resolution(answer: str, known_ids: Sequence[str]) -> dict[str, bool]:
    """Which of the previous round's issues the editor says are fixed.

    Ids the previous round did not hand out are ignored: the editor reports on
    the list it was given, not on issues it makes up.
    """

    if not known_ids:
        return {}
    payload = parse_json_object(answer or "", aliases=REVIEW_KEYS)
    raw = payload.get("resolved_issues") if payload else None
    if not isinstance(raw, list):
        return {}
    known = set(known_ids)
    resolution: dict[str, bool] = {}
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        issue_id = str(entry.get("id", "")).strip()
        if issue_id not in known:
            continue
        value = entry.get("resolved")
        if isinstance(value, str):
            value = value.strip().lower() in {"true", "yes", "да", "1"}
        resolution[issue_id] = bool(value)
    return resolution


def round_record(
    *,
    round_no: int,
    author: str,
    body: str,
    verdict: ReviewVerdict,
    fact_check: FactCheckResult | None,
    fact_check_mode: str,
    resolution: dict[str, bool],
    ready: bool,
) -> dict[str, object]:
    """One round of the chain as the protocol keeps it: ids and counts, no source text."""

    if fact_check is not None:
        checked: dict[str, object] = fact_check.summary()
        checked["blockers"] = [issue.id for issue in verdict.issues if issue.origin == "fact_check"]
    else:
        checked = {"ran": False, "reason": fact_check_mode}
    return {
        "round": round_no,
        "author": author,
        "text_sha256": text_sha(body),
        "chars": len(body),
        "editor": {
            "verdict": verdict.verdict,
            "min_score": min(verdict.scores.values()) if verdict.scores else None,
            "issues": [issue.id for issue in verdict.issues if issue.origin == "editor"],
            "resolved": sorted(key for key, value in resolution.items() if value),
            "unresolved": sorted(key for key, value in resolution.items() if not value),
        },
        "fact_check": checked,
        "python": [issue.id for issue in verdict.issues if issue.origin == "python"],
        "ready": ready,
        "revised": False,
    }


def protocol_claims(result: FactCheckResult | None) -> list[dict[str, object]]:
    """The ledger of the published version for the moderator, blocking claims first."""

    if result is None or not result.ok:
        return []
    ordered = sorted(result.claims, key=lambda claim: (0 if claim.blocking else 1))
    return [claim.as_dict() for claim in ordered[:PROTOCOL_CLAIMS_LIMIT]]


def _count(candidate: ReviewCandidate, severity: str) -> int:
    """Blocking issues of a severity, the length aside: `length_gap` weighs it by distance."""

    if candidate.verdict is None:
        return 0
    return sum(
        1
        for issue in candidate.verdict.issues
        if issue.severity == severity and not issue.advisory and not issue.about_length
    )


def _average(candidate: ReviewCandidate) -> float:
    if candidate.verdict is None or not candidate.verdict.scores:
        return 0.0
    return sum(candidate.verdict.scores.values()) / len(candidate.verdict.scores)


def pick_best_checked(candidates: list[ReviewCandidate]) -> ReviewCandidate:
    """The version to publish when no round produced a ready one.

    A ready version wins. Otherwise a version whose fact-check came back
    readable beats one whose did not, and fewer claims the sources do not
    carry beat a better editor score -- a false fact outranks style. Then
    fewer blockers and fewer majors other than the length, then the version
    nearer the range (`length_gap`, `post-length-fit-v1`), then a higher
    average and the later round. The length used to count as two issues of
    every version outside the range, so a revision 365 characters over lost
    to the round before it 93 over whenever the editor scored it lower.
    """

    if not candidates:
        raise ValueError("pick_best_checked requires at least one candidate")

    def fact_check_blockers(candidate: ReviewCandidate) -> int:
        result = candidate.fact_check
        return len(result.blockers) if result is not None and result.ok else 0

    return min(
        candidates,
        key=lambda candidate: (
            0 if candidate.ready else 1,
            0 if candidate.fact_check_complete else 1,
            fact_check_blockers(candidate),
            _count(candidate, "blocker"),
            _count(candidate, "major"),
            candidate.length_gap,
            -_average(candidate),
            -candidate.round,
        ),
    )
