"""The knowledge sheet: Generated Knowledge Prompting before the author writes.

`openspec/changes/post-knowledge-sheet-v1`. Generated Knowledge Prompting
(Liu et al., 2022) splits an answer in two: the model first generates the
knowledge the task needs, then answers with that knowledge in its prompt. Here
the first step is one structured call (`post_knowledge`, `app/prompts/
knowledge.py`): from the day's sources the model writes a sheet -- the facts
each source carries, the context that explains the subject, the terms a
reader needs explained, what it changes for practitioners, one thesis, the
reader's questions -- and the author writes the article with the sheet beside
the sources.

The sheet is model output, so it is never evidence. Python holds it to that
before anyone reads it:

- a fact must name a source the model was given, and every figure, quote and
  Latin name in it must stand in that source -- otherwise it is dropped;
  figures are compared by value («50 тыс.» is «50 000»);
- context, explanations, implications and the reader's questions may not
  carry figures, quotes or names at all: they explain, the sources state;
- the thesis may name what the day's sources name, and nothing else
  (`grounded`, `post-thesis-analysis-v1`): it reaches the author alone;
- every list is capped, every text clipped and cleaned of fence marks.

The checks themselves are `app/grounding.py`, shared with the fact-checker's
`background` rule.

What survives travels to the author (`render_knowledge_block`), the context
to the reviser and the fact-checker as "the edition's context, not a source";
the fact-checker never receives the sheet's facts, so a fact cannot launder
itself into "supported".

Pure: no network, no settings. The sheet answers `None` when nothing usable
survives -- the author then writes from the sources alone, as before.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from app.editorial_review import KNOWLEDGE_KEYS, KNOWLEDGE_RESEARCH_KEYS, parse_json_object
from app.grounding import clean_text, clip, fact_holds, grounded, names_something
from app.models import NormalizedNewsItem

# `metadata_json` key of a post's sheet: `{"enabled", "sheet", "error", "reason"}`.
# `reason` says why a sheet is missing (`structured-answers-v1`): the switch is
# off, the model gave no answer, its answer was not JSON, or nothing survived
# the veto.
REASON_DISABLED = "disabled"
REASON_NO_ANSWER = "no_answer"
REASON_UNPARSEABLE = "unparseable"
REASON_VETO = "veto"
KNOWLEDGE_METADATA_KEY = "knowledge_json"

MAX_FACTS = 12
MAX_FACTS_PER_SOURCE = 3
FACT_MAX_CHARS = 220
# I-D7 (`docs/discovery/stage2/plan.md`): at most 300 characters of any one
# source in the protocol of a material -- the facts of one source together.
SOURCE_TEXT_IN_SHEET_MAX = 300
MAX_CONTEXT = 5
CONTEXT_MAX_CHARS = 240
MAX_TERMS = 5
TERM_MAX_CHARS = 60
EXPLAIN_MAX_CHARS = 200
MAX_IMPLICATIONS = 4
IMPLICATION_MAX_CHARS = 240
ANGLE_MAX_CHARS = 240
MAX_QUESTIONS = 5
QUESTION_MAX_CHARS = 160

# The five questions the research form of the sheet asks of its thesis
# (`post-author-dossier-v1`, D2), in the order the article answers them: how
# it works, what in the sources proves or refutes the thesis, what changed,
# where its limits are, what to do. The dossier answers them by these keys.
QUESTION_SLOTS: tuple[str, ...] = ("mechanism", "proof", "novelty", "limits", "practice")


@dataclass(frozen=True, slots=True)
class KnowledgeFact:
    source: int
    fact: str


@dataclass(frozen=True, slots=True)
class KnowledgeTerm:
    term: str
    explain: str


@dataclass(slots=True)
class KnowledgeSheet:
    """What survived the veto, and how much did not."""

    facts: list[KnowledgeFact] = field(default_factory=list)
    context: list[str] = field(default_factory=list)
    terms: list[KnowledgeTerm] = field(default_factory=list)
    implications: list[str] = field(default_factory=list)
    angle: str = ""
    questions: list[str] = field(default_factory=list)
    dropped: dict[str, int] = field(default_factory=dict)
    # The key of each question (`QUESTION_SLOTS`), only in the research form;
    # empty -- and absent from `as_dict` -- in the reader's form, so a sheet of
    # that form is stored byte for byte as before.
    question_slots: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "facts": [{"source": fact.source, "fact": fact.fact} for fact in self.facts],
            "context": list(self.context),
            "terms": [{"term": term.term, "explain": term.explain} for term in self.terms],
            "implications": list(self.implications),
            "angle": self.angle,
            "questions": list(self.questions),
            "dropped": dict(self.dropped),
        }
        if self.question_slots:
            payload["question_slots"] = list(self.question_slots)
        return payload

    def slotted_questions(self) -> list[tuple[str, str]]:
        """`(key, question)` of the research form, in `QUESTION_SLOTS` order; empty otherwise."""

        if len(self.question_slots) != len(self.questions):
            return []
        return list(zip(self.question_slots, self.questions, strict=True))

    def summary(self) -> dict[str, object]:
        """What the review protocol keeps: the thesis and the counts."""

        return {
            "angle": self.angle,
            "facts": len(self.facts),
            "context": len(self.context),
            "terms": len(self.terms),
            "implications": len(self.implications),
            "questions": len(self.questions),
            "dropped": sum(self.dropped.values()),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, object] | None) -> KnowledgeSheet | None:
        """A sheet read back from `metadata_json.knowledge_json`; `None` for anything else."""

        if not isinstance(payload, Mapping):
            return None
        try:
            sheet = cls(
                facts=[
                    KnowledgeFact(int(entry["source"]), str(entry["fact"]))
                    for entry in payload.get("facts") or []
                    if isinstance(entry, Mapping)
                ],
                context=[str(line) for line in payload.get("context") or []],
                terms=[
                    KnowledgeTerm(str(entry["term"]), str(entry["explain"]))
                    for entry in payload.get("terms") or []
                    if isinstance(entry, Mapping)
                ],
                implications=[str(line) for line in payload.get("implications") or []],
                angle=str(payload.get("angle") or ""),
                questions=[str(line) for line in payload.get("questions") or []],
                question_slots=[str(slot) for slot in payload.get("question_slots") or []],
            )
        except (KeyError, TypeError, ValueError):
            return None
        return sheet if sheet.facts or sheet.context else None


def knowledge_record(metadata: Mapping[str, object] | None) -> dict[str, object] | None:
    """The stored sheet record for the console: the sheet, or why there is none; `None` for older material."""

    raw = (metadata or {}).get(KNOWLEDGE_METADATA_KEY)
    if not isinstance(raw, str) or not raw:
        return None
    try:
        payload = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    sheet = payload.get("sheet")
    return {
        "enabled": bool(payload.get("enabled")),
        "sheet": sheet if isinstance(sheet, dict) else None,
        "error": str(payload.get("error") or ""),
        "reason": str(payload.get("reason") or ("" if payload.get("enabled") else REASON_DISABLED)),
    }


def knowledge_from_metadata(metadata: Mapping[str, object] | None) -> KnowledgeSheet | None:
    """The sheet a stored post was written with; `None` for a post without one."""

    raw = (metadata or {}).get(KNOWLEDGE_METADATA_KEY)
    if not isinstance(raw, str) or not raw:
        return None
    try:
        payload = json.loads(raw)
    except ValueError:
        return None
    return KnowledgeSheet.from_dict(payload.get("sheet")) if isinstance(payload, dict) else None


def _source_text(item: NormalizedNewsItem) -> str:
    return f"{item.title} {item.summary or ''}"


def _strings(raw: object) -> list[str]:
    return [str(item) for item in raw] if isinstance(raw, list) else []


def _slotted(raw: object) -> list[tuple[str, object]]:
    """The research form's questions as `(key, text)`: by key, or in order when the model listed them."""

    if isinstance(raw, dict):
        return [(slot, raw.get(slot)) for slot in QUESTION_SLOTS if slot in raw]
    if isinstance(raw, list):
        return list(zip(QUESTION_SLOTS, raw, strict=False))
    return []


def parse_knowledge(
    answer: str, items: Sequence[NormalizedNewsItem], *, slots: bool = False
) -> KnowledgeSheet | None:
    """Read the knowledge call's answer through the veto; `None` when nothing usable is left.

    `slots` -- the research form (`post_knowledge_research`): the questions
    are five, one per key of `QUESTION_SLOTS`, and each is held to the
    thesis's rule (`grounded`) rather than to naming nothing, because the
    dossier answers them from the sources and a question that names the
    day's company is one the sources can answer (`post-author-dossier-v1`, D3).
    """

    payload = parse_json_object(answer or "", aliases=KNOWLEDGE_RESEARCH_KEYS if slots else KNOWLEDGE_KEYS)
    if not payload:
        return None
    dropped: dict[str, int] = {}

    def drop(kind: str) -> None:
        dropped[kind] = dropped.get(kind, 0) + 1

    facts: list[KnowledgeFact] = []
    per_source: dict[int, int] = {}
    per_source_chars: dict[int, int] = {}
    raw_facts = payload.get("facts")
    for entry in raw_facts if isinstance(raw_facts, list) else []:
        if not isinstance(entry, dict):
            drop("facts")
            continue
        try:
            source = int(str(entry.get("source", "")).strip())
        except ValueError:
            source = 0
        fact = clean_text(entry.get("fact"))
        if not fact or not 1 <= source <= len(items):
            drop("facts")
            continue
        source_text = _source_text(items[source - 1])
        if not fact_holds(fact, source_text):
            drop("facts")
            continue
        fact = clip(fact, FACT_MAX_CHARS)
        if (
            per_source.get(source, 0) >= MAX_FACTS_PER_SOURCE
            or per_source_chars.get(source, 0) + len(fact) > SOURCE_TEXT_IN_SHEET_MAX
            or len(facts) >= MAX_FACTS
        ):
            drop("facts")
            continue
        per_source[source] = per_source.get(source, 0) + 1
        per_source_chars[source] = per_source_chars.get(source, 0) + len(fact)
        facts.append(KnowledgeFact(source, fact))

    def explanations(kind: str, raw: object, limit: int, max_chars: int) -> list[str]:
        kept: list[str] = []
        for value in _strings(raw):
            text = clean_text(value)
            if not text or names_something(text) or len(kept) >= limit:
                drop(kind)
                continue
            kept.append(clip(text, max_chars))
        return kept

    context = explanations("context", payload.get("context"), MAX_CONTEXT, CONTEXT_MAX_CHARS)
    implications = explanations("implications", payload.get("implications"), MAX_IMPLICATIONS, IMPLICATION_MAX_CHARS)

    terms: list[KnowledgeTerm] = []
    raw_terms = payload.get("terms")
    for entry in raw_terms if isinstance(raw_terms, list) else []:
        if not isinstance(entry, dict):
            drop("terms")
            continue
        term = clip(clean_text(entry.get("term")), TERM_MAX_CHARS)
        explain = clean_text(entry.get("explain"))
        # The term itself may be a name (RAG, LangChain); its explanation may not.
        if not term or not explain or names_something(explain) or len(terms) >= MAX_TERMS:
            drop("terms")
            continue
        terms.append(KnowledgeTerm(term, clip(explain, EXPLAIN_MAX_CHARS)))

    sources_text = " ".join(_source_text(item) for item in items)
    angle = clean_text(payload.get("angle"))
    if angle and not grounded(angle, sources_text):
        drop("angle")
        angle = ""
    angle = clip(angle, ANGLE_MAX_CHARS)

    questions: list[str] = []
    question_slots: list[str] = []
    if slots:
        for slot, value in _slotted(payload.get("questions")):
            text = clean_text(value)
            if not text or not grounded(text, sources_text):
                drop("questions")
                continue
            questions.append(clip(text, QUESTION_MAX_CHARS))
            question_slots.append(slot)
    else:
        for value in _strings(payload.get("questions")):
            text = clean_text(value)
            # A question can smuggle a figure or a name into the author's prompt as
            # well as a statement can («Почему OpenAI потратила 5 млрд?»).
            if not text or names_something(text) or len(questions) >= MAX_QUESTIONS:
                drop("questions")
                continue
            questions.append(clip(text, QUESTION_MAX_CHARS))

    if not facts and not context:
        return None
    return KnowledgeSheet(
        facts=facts,
        context=context,
        terms=terms,
        implications=implications,
        angle=angle,
        questions=questions,
        dropped=dropped,
        question_slots=question_slots,
    )
