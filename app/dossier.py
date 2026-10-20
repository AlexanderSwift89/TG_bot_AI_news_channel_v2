"""The author's dossier: the thesis's five questions answered from the sources before the article.

`openspec/changes/post-author-dossier-v1`. The owner's Generated Knowledge
Prompting chain for the author -- theses, five questions to them, a
specialist's answers from the articles, the article. The knowledge sheet asks
the questions in its research form (`QUESTION_SLOTS`, `app/knowledge.py`);
one structured call, `post_dossier` (`app/prompts/dossier.py`), answers them:
verbatim quotes first, then per question a status, an answer and a
specialist's explanation, and a check of the thesis. This module picks the
sources the call sees and reads its answer through a veto.

The dossier is model output read from untrusted sources, so Python holds it to
the sources before the author reads it (design D5-D8, D13):

- a quote must stand, after normalisation, in the text of its source the
  model was shown (`source_line`) -- a paraphrase or a quote of a source the
  call did not see is dropped; two quotes a question, 300 characters of one
  source across the dossier (I-D7);
- an answer may state a figure, a quote or a Latin name only from its own
  quotes, and a Russian name only from its own sources; otherwise it is
  dropped and the question becomes "not in the sources";
- an explanation may not name anything at all: it is the specialist's
  mechanism, never a fact;
- a revised thesis may name only what the dossier's sources name.

The dossier never reaches the editor, the fact-checker or the reviser: an
answer cannot launder itself into "supported" (D12).

Pure: no network, no settings. The dossier answers `None` when fewer than two
of the four argument questions keep an answer -- the author then writes from
the sheet and the sources, as before.
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from app.editorial_review import DOSSIER_KEYS, parse_json_object
from app.grounding import clean_text, clip, fact_holds, grounded, names_something
from app.knowledge import QUESTION_SLOTS, KnowledgeSheet
from app.models import NormalizedNewsItem
from app.prompts.sources import SNIPPET_MAX_CHARS, source_line, source_snippet

# `metadata_json` key of a post's dossier: `{"enabled", "dossier", "error",
# "reason"}`; written only while `EDITORIAL_DOSSIER_ENABLED` is on (D14).
DOSSIER_METADATA_KEY = "dossier_json"
# Why a dossier is missing, besides the sheet's `no_answer`, `unparseable` and
# `veto` (`app/knowledge.py`): no sheet, thesis or two questions to answer; or
# sources with no description to quote -- a regeneration from headlines.
REASON_NO_SHEET = "no_sheet"
REASON_THIN_SOURCES = "thin_sources"

STATUS_ANSWERED = "answered"
STATUS_PARTIAL = "partial"
STATUS_NOT_IN_SOURCES = "not_in_sources"
STATUSES = (STATUS_ANSWERED, STATUS_PARTIAL, STATUS_NOT_IN_SOURCES)
VERDICT_HOLDS = "holds"
VERDICT_NARROW = "narrow"
VERDICT_FAILS = "fails"

# The questions whose answers argue the thesis in the article's blocks; the
# fifth, `practice`, is its conclusion (D11).
ARGUMENT_SLOTS: tuple[str, ...] = QUESTION_SLOTS[:4]
MIN_ARGUMENTS = 2
MIN_QUESTIONS = 2

MAX_SOURCES = 5
QUOTE_MIN_CHARS = 15
QUOTE_MAX_CHARS = 120
QUOTES_PER_QUESTION = 2
# I-D7 (`docs/discovery/stage2/plan.md`): at most 300 characters of any one
# source in the protocol of a material -- the quotes of one source together.
SOURCE_QUOTES_MAX = 300
ANSWER_MAX_CHARS = 200
EXPLAIN_MAX_CHARS = 140
THESIS_MAX_CHARS = 240

# Status and verdict words, tried in this order: «не отвечают» before «отвеч…».
_STATUS_STEMS = (
    ("not_in", STATUS_NOT_IN_SOURCES),
    ("not ", STATUS_NOT_IN_SOURCES),
    ("нет", STATUS_NOT_IN_SOURCES),
    ("не ", STATUS_NOT_IN_SOURCES),
    ("partial", STATUS_PARTIAL),
    ("частич", STATUS_PARTIAL),
    ("answer", STATUS_ANSWERED),
    ("отвеч", STATUS_ANSWERED),
    ("есть", STATUS_ANSWERED),
)
_VERDICT_STEMS = (
    ("fail", VERDICT_FAILS),
    ("не подтвер", VERDICT_FAILS),
    ("не держ", VERDICT_FAILS),
    ("опроверг", VERDICT_FAILS),
    ("narrow", VERDICT_NARROW),
    ("суж", VERDICT_NARROW),
    ("частич", VERDICT_NARROW),
    ("hold", VERDICT_HOLDS),
    ("подтвер", VERDICT_HOLDS),
    ("держ", VERDICT_HOLDS),
)
# A question named by its Russian label, or by its number in `QUESTION_SLOTS`.
_SLOT_STEMS = (
    ("механ", "mechanism"),
    ("устро", "mechanism"),
    ("доказ", "proof"),
    ("подтвер", "proof"),
    ("новиз", "novelty"),
    ("что нов", "novelty"),
    ("измен", "novelty"),
    ("предел", "limits"),
    ("огранич", "limits"),
    ("риск", "limits"),
    ("практ", "practice"),
    ("делать", "practice"),
)
_QUOTE_MARKS = str.maketrans({mark: '"' for mark in "«»“”„‟\"'‘’‚"})
_DASHES = str.maketrans({mark: "-" for mark in "—–−‐‑‒"})


@dataclass(frozen=True, slots=True)
class DossierQuote:
    question: str
    source: int
    quote: str


@dataclass(frozen=True, slots=True)
class DossierAnswer:
    question: str
    status: str
    answer: str
    explain: str
    sources: tuple[int, ...] = ()

    @property
    def has_answer(self) -> bool:
        return self.status in (STATUS_ANSWERED, STATUS_PARTIAL) and bool(self.answer)


@dataclass(slots=True)
class AuthorDossier:
    """What survived the veto: the thesis the author leads with, the answers, the quotes."""

    thesis: str
    verdict: str
    revised: bool
    answers: list[DossierAnswer] = field(default_factory=list)
    quotes: list[DossierQuote] = field(default_factory=list)
    dropped: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "thesis": self.thesis,
            "verdict": self.verdict,
            "revised": self.revised,
            "answers": [
                {
                    "question": answer.question,
                    "status": answer.status,
                    "answer": answer.answer,
                    "explain": answer.explain,
                    "sources": list(answer.sources),
                }
                for answer in self.answers
            ],
            "quotes": [{"question": q.question, "source": q.source, "quote": q.quote} for q in self.quotes],
            "dropped": dict(self.dropped),
        }

    def summary(self) -> dict[str, object]:
        """The verdict and the counts, for the protocol and the console's heading."""

        counts = {status: 0 for status in STATUSES}
        for answer in self.answers:
            counts[STATUS_NOT_IN_SOURCES if not answer.has_answer else answer.status] += 1
        return {
            "verdict": self.verdict,
            "revised": self.revised,
            **counts,
            "quotes": len(self.quotes),
            "dropped": sum(self.dropped.values()),
        }


def dossier_sources(
    sheet: KnowledgeSheet, items: Sequence[NormalizedNewsItem]
) -> list[tuple[int, NormalizedNewsItem]]:
    """The sources the dossier call sees, by their numbers in the post (D10).

    Those the sheet's facts cite, topped up in the pool's order -- relevance,
    `source-relevance-order-v1` -- up to `MAX_SOURCES`, in the order of their
    numbers. The numbers stay the post's, so «ист. 3» means one source in the
    sheet, the dossier, the author's prompt and the fact-check.
    """

    chosen: list[int] = []
    for fact in sheet.facts:
        if 1 <= fact.source <= len(items) and fact.source not in chosen and len(chosen) < MAX_SOURCES:
            chosen.append(fact.source)
    for number in range(1, len(items) + 1):
        if len(chosen) >= MAX_SOURCES:
            break
        if number not in chosen:
            chosen.append(number)
    return [(number, items[number - 1]) for number in sorted(chosen)]


def thin_sources(sources: Sequence[tuple[int, NormalizedNewsItem]], limit: int = SNIPPET_MAX_CHARS) -> bool:
    """No source of the dossier has a description to quote: headlines alone (a regeneration)."""

    return not any(source_snippet(item, limit) for _, item in sources)


def normalize_quote(text: str) -> str:
    """The form a quote and its source are compared in (D5): NFKC, case, ё, spaces, quote marks, dashes."""

    folded = unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")
    return " ".join(folded.translate(_QUOTE_MARKS).translate(_DASHES).split())


def _by_stem(value: object, exact: Sequence[str], stems: Sequence[tuple[str, str]], default: str) -> str:
    text = " ".join(str(value or "").split()).casefold()
    if text in exact:
        return text
    return next((meaning for stem, meaning in stems if stem in text), default)


def _slot(value: object) -> str:
    text = " ".join(str(value or "").split()).casefold()
    if text in QUESTION_SLOTS:
        return text
    if text.isdigit() and 1 <= int(text) <= len(QUESTION_SLOTS):
        return QUESTION_SLOTS[int(text) - 1]
    return next((slot for stem, slot in _SLOT_STEMS if stem in text), "")


def _source_number(value: object) -> int:
    try:
        return int(str(value).strip())
    except ValueError:
        return 0


def _trim_quote(quote: str) -> str:
    """A quote stripped of the marks around it and cut to `QUOTE_MAX_CHARS` by a word -- still verbatim."""

    quote = quote.strip().strip("«»“”\"'").strip()
    if len(quote) > QUOTE_MAX_CHARS:
        quote = quote[:QUOTE_MAX_CHARS].rsplit(" ", 1)[0].rstrip(",;:—- ")
    return quote


def _list(raw: object) -> list[dict[str, object]]:
    return [entry for entry in raw if isinstance(entry, dict)] if isinstance(raw, list) else []


def parse_dossier(
    answer: str,
    *,
    sources: Sequence[tuple[int, NormalizedNewsItem]],
    questions: Sequence[tuple[str, str]],
    thesis: str,
    limit: int = SNIPPET_MAX_CHARS,
) -> AuthorDossier | None:
    """Read the dossier call's answer through the veto; `None` when it would argue too little.

    `sources` -- what the call was shown, `(number, item)`; `questions` --
    `(key, question)` of the sheet; `thesis` -- the sheet's thesis, kept unless
    the check of the thesis brings a grounded narrower one; `limit` -- the
    description length the call was shown (`source_line`).
    """

    payload = parse_json_object(answer or "", aliases=DOSSIER_KEYS)
    if not payload:
        return None
    dropped: dict[str, int] = {}

    def drop(kind: str) -> None:
        dropped[kind] = dropped.get(kind, 0) + 1

    asked = [slot for slot, _ in questions]
    shown = {number: source_line(item, limit) for number, item in sources}
    shown_normalized = {number: normalize_quote(text) for number, text in shown.items()}

    quotes: list[DossierQuote] = []
    per_question: dict[str, int] = {}
    per_source_chars: dict[int, int] = {}
    for entry in _list(payload.get("evidence")):
        slot = _slot(entry.get("question"))
        source = _source_number(entry.get("source"))
        quote = _trim_quote(clean_text(entry.get("quote")))
        if (
            slot not in asked
            or source not in shown
            or len(quote) < QUOTE_MIN_CHARS
            or normalize_quote(quote) not in shown_normalized[source]
            or per_question.get(slot, 0) >= QUOTES_PER_QUESTION
            or per_source_chars.get(source, 0) + len(quote) > SOURCE_QUOTES_MAX
        ):
            drop("quotes")
            continue
        per_question[slot] = per_question.get(slot, 0) + 1
        per_source_chars[source] = per_source_chars.get(source, 0) + len(quote)
        quotes.append(DossierQuote(slot, source, quote))

    given: dict[str, DossierAnswer] = {}
    for entry in _list(payload.get("answers")):
        slot = _slot(entry.get("question"))
        if slot not in asked or slot in given:
            drop("answers")
            continue
        status = _by_stem(entry.get("status"), STATUSES, _STATUS_STEMS, STATUS_NOT_IN_SOURCES)
        text = clean_text(entry.get("answer"))
        explain = clean_text(entry.get("explain"))
        if explain and names_something(explain):
            drop("explain")
            explain = ""
        own = [quote for quote in quotes if quote.question == slot]
        numbers = tuple(sorted({quote.source for quote in own}))
        if status != STATUS_NOT_IN_SOURCES:
            quoted = " ".join(quote.quote for quote in own)
            cited = " ".join(shown[number] for number in numbers)
            if not own or not text or not (fact_holds(text, quoted) and grounded(text, cited)):
                if text:
                    drop("answers")
                status = STATUS_NOT_IN_SOURCES
        if status == STATUS_NOT_IN_SOURCES:
            text, numbers = "", ()
        given[slot] = DossierAnswer(
            slot,
            status,
            clip(text, ANSWER_MAX_CHARS),
            clip(explain, EXPLAIN_MAX_CHARS),
            numbers,
        )
    # A question the model left out is one the sources did not answer.
    answers = [given.get(slot) or DossierAnswer(slot, STATUS_NOT_IN_SOURCES, "", "") for slot in asked]

    check = payload.get("thesis_check")
    check = check if isinstance(check, dict) else {}
    verdict = _by_stem(
        check.get("verdict"), (VERDICT_HOLDS, VERDICT_NARROW, VERDICT_FAILS), _VERDICT_STEMS, VERDICT_NARROW
    )
    revised_text = clean_text(check.get("thesis"))
    lead, revised = thesis, False
    if verdict != VERDICT_HOLDS and revised_text:
        if grounded(revised_text, " ".join(shown.values())):
            lead, revised = clip(revised_text, THESIS_MAX_CHARS), True
        else:
            drop("thesis")

    if sum(answer.has_answer for answer in answers if answer.question in ARGUMENT_SLOTS) < MIN_ARGUMENTS:
        return None
    return AuthorDossier(
        thesis=lead,
        verdict=verdict,
        revised=revised,
        answers=answers,
        quotes=quotes,
        dropped=dropped,
    )


def dossier_record(metadata: Mapping[str, object] | None) -> dict[str, object] | None:
    """The stored dossier record for the console: the dossier, or why there is none; `None` without one."""

    raw = (metadata or {}).get(DOSSIER_METADATA_KEY)
    if not isinstance(raw, str) or not raw:
        return None
    try:
        payload = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    dossier = payload.get("dossier")
    return {
        "enabled": bool(payload.get("enabled")),
        "dossier": dossier if isinstance(dossier, dict) else None,
        "error": str(payload.get("error") or ""),
        "reason": str(payload.get("reason") or ""),
    }
