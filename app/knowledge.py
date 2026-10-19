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
  (`_grounded`, `post-thesis-analysis-v1`): it reaches the author alone;
- every list is capped, every text clipped and cleaned of fence marks.

What survives travels to the author (`render_knowledge_block`), the context
to the reviser and the fact-checker as "the edition's context, not a source";
the fact-checker never receives the sheet's facts, so a fact cannot launder
itself into "supported".

Pure: no network, no settings. The sheet answers `None` when nothing usable
survives -- the author then writes from the sources alone, as before.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from app.editorial_review import KNOWLEDGE_KEYS, parse_json_object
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

_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_DIGIT_GROUP_SPACE = re.compile(r"(?<=\d)[\s  ](?=\d{3}\b)")
_QUOTED = re.compile(r"«([^»]{2,})»|\"([^\"]{2,})\"|“([^”]{2,})”")
# Inner dots belong to the name (Node.js), a sentence's full stop does not.
_LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z0-9\-+]*(?:\.[A-Za-z0-9]+)*")
_WORD = re.compile(r"[^\W\d_][\w\-+]*", re.UNICODE)
_SENTENCE_BREAK = re.compile(r"(?<=[.!?…])\s+")
# Acronyms a sentence may explain without naming anyone: LLM, RAG, API, GPU.
_ACRONYM_MAX = 5


def _clean(text: object) -> str:
    # Imported here: `app.prompts` imports the prompt modules, one of which
    # renders this sheet, and a module-level import would make the two wait
    # for each other.
    from app.prompts.data import clean

    return " ".join(clean(str(text or "")).split())


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:—- ")
    return f"{cut}…"


# A number with the word of its scale after it: «50 тыс.», «1,5 млрд», «$1.5 billion», «70B».
_SCALED_NUMBER = re.compile(r"(\d+(?:[.,]\d+)?)\s*([^\W\d_]+)?", re.UNICODE)
# An English thousands separator: a comma before exactly three digits («50,000»);
# a Russian decimal comma («1,5») has fewer.
_THOUSANDS_COMMA = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_SCALES: tuple[tuple[re.Pattern[str], float], ...] = (
    (re.compile(r"^(?:тыс|тысяч|thousand|k$)", re.IGNORECASE), 1e3),
    (re.compile(r"^(?:млн|миллион|million|mln$|m$)", re.IGNORECASE), 1e6),
    (re.compile(r"^(?:млрд|миллиард|billion|bn$|b$)", re.IGNORECASE), 1e9),
    (re.compile(r"^(?:трлн|триллион|trillion|tn$)", re.IGNORECASE), 1e12),
)


def _numbers(text: str) -> set[str]:
    """The values a text states, so «50 тыс.», «50 000», «50,000» and «50k» are one number.

    Compared by value (`post-thesis-analysis-v1`): the veto used to compare
    digits as written, and a fact that said «50 тыс.» of a source that said
    «50 000» was dropped as invented.
    """

    joined = _THOUSANDS_COMMA.sub("", _DIGIT_GROUP_SPACE.sub("", text))
    values: set[str] = set()
    for match in _SCALED_NUMBER.finditer(joined):
        value = float(match.group(1).replace(",", "."))
        word = match.group(2) or ""
        factor = next((scale for pattern, scale in _SCALES if pattern.match(word)), 1.0)
        values.add(f"{value * factor:g}")
    return values


def _quotes(text: str) -> list[str]:
    return [next(group for group in match.groups() if group) for match in _QUOTED.finditer(text)]


def _is_acronym(word: str) -> bool:
    letters = word.replace("-", "")
    return letters.isupper() and letters.isalpha() and len(letters) <= _ACRONYM_MAX


def _named_latin(text: str) -> list[str]:
    """Latin words that name something: a capital or a digit inside, acronyms aside."""

    return [
        word
        for word in _LATIN_WORD.findall(text)
        if not _is_acronym(word) and (any(ch.isupper() for ch in word) or any(ch.isdigit() for ch in word))
    ]


def names_something(text: str) -> bool:
    """Whether a sentence states rather than explains: a figure, a quote or a name.

    A name is a capitalised word after the first one (Cyrillic or Latin) or a
    Latin word with a capital or a digit; short all-capital acronyms do not
    count. The fact-checker's `background` claims are held to the same rule.
    """

    if _NUMBER.search(text) or _quotes(text):
        return True
    if _named_latin(text):
        return True
    # The first word of each sentence is capitalised by grammar, not by name.
    for sentence in _SENTENCE_BREAK.split(text):
        words = _WORD.findall(sentence)
        if any(word[:1].isupper() and not _is_acronym(word) for word in words[1:]):
            return True
    return False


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

    def as_dict(self) -> dict[str, object]:
        return {
            "facts": [{"source": fact.source, "fact": fact.fact} for fact in self.facts],
            "context": list(self.context),
            "terms": [{"term": term.term, "explain": term.explain} for term in self.terms],
            "implications": list(self.implications),
            "angle": self.angle,
            "questions": list(self.questions),
            "dropped": dict(self.dropped),
        }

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


def _fact_holds(fact: str, source_text: str) -> bool:
    """Every figure, quote and Latin name of a fact stands in its source."""

    source_lower = source_text.lower()
    if not _numbers(fact) <= _numbers(source_text):
        return False
    if any(quote.lower() not in source_lower for quote in _quotes(fact)):
        return False
    return all(word.lower() in source_lower for word in _named_latin(fact))


def _grounded(text: str, sources_text: str) -> bool:
    """Every figure, quote and name of a sentence stands somewhere in the day's sources.

    The thesis is checked this way rather than refused for naming anything
    (`post-thesis-analysis-v1`): it goes to the author alone, and a thesis
    about the day's news names the day's companies -- refused for that, the
    sheet lost its thesis almost every time. Latin names are matched by
    spelling (`_fact_holds`); a capitalised Cyrillic word after the first of
    a sentence, by its stem, so «Сбера» finds «Сбер».
    """

    if not _fact_holds(text, sources_text):
        return False
    lower = sources_text.lower()
    for sentence in _SENTENCE_BREAK.split(text):
        for word in _WORD.findall(sentence)[1:]:
            if not word[:1].isupper() or _is_acronym(word) or not ("А" <= word[:1] <= "Я" or word[:1] == "Ё"):
                continue
            if word.lower()[: max(4, len(word) - 2)] not in lower:
                return False
    return True


def _strings(raw: object) -> list[str]:
    return [str(item) for item in raw] if isinstance(raw, list) else []


def parse_knowledge(answer: str, items: Sequence[NormalizedNewsItem]) -> KnowledgeSheet | None:
    """Read the knowledge call's answer through the veto; `None` when nothing usable is left."""

    payload = parse_json_object(answer or "", aliases=KNOWLEDGE_KEYS)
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
        fact = _clean(entry.get("fact"))
        if not fact or not 1 <= source <= len(items):
            drop("facts")
            continue
        source_text = _source_text(items[source - 1])
        if not _fact_holds(fact, source_text):
            drop("facts")
            continue
        fact = _clip(fact, FACT_MAX_CHARS)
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
            text = _clean(value)
            if not text or names_something(text) or len(kept) >= limit:
                drop(kind)
                continue
            kept.append(_clip(text, max_chars))
        return kept

    context = explanations("context", payload.get("context"), MAX_CONTEXT, CONTEXT_MAX_CHARS)
    implications = explanations("implications", payload.get("implications"), MAX_IMPLICATIONS, IMPLICATION_MAX_CHARS)

    terms: list[KnowledgeTerm] = []
    raw_terms = payload.get("terms")
    for entry in raw_terms if isinstance(raw_terms, list) else []:
        if not isinstance(entry, dict):
            drop("terms")
            continue
        term = _clip(_clean(entry.get("term")), TERM_MAX_CHARS)
        explain = _clean(entry.get("explain"))
        # The term itself may be a name (RAG, LangChain); its explanation may not.
        if not term or not explain or names_something(explain) or len(terms) >= MAX_TERMS:
            drop("terms")
            continue
        terms.append(KnowledgeTerm(term, _clip(explain, EXPLAIN_MAX_CHARS)))

    angle = _clean(payload.get("angle"))
    if angle and not _grounded(angle, " ".join(_source_text(item) for item in items)):
        drop("angle")
        angle = ""
    angle = _clip(angle, ANGLE_MAX_CHARS)

    questions: list[str] = []
    for value in _strings(payload.get("questions")):
        text = _clean(value)
        # A question can smuggle a figure or a name into the author's prompt as
        # well as a statement can («Почему OpenAI потратила 5 млрд?»).
        if not text or names_something(text) or len(questions) >= MAX_QUESTIONS:
            drop("questions")
            continue
        questions.append(_clip(text, QUESTION_MAX_CHARS))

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
    )
