"""Quality rubric, structure contract and verdict parsing for the editorial review.

The generated post used to go straight from the model to the moderator: the only
things between them were `clean_editorial_text()` and `enforce_body_length()`,
and the latter pads a short body with a canned filler paragraph instead of
improving it. This module holds the vocabulary of an actual review -- what
"ready" means, how an editor states an objection, and how a verdict is read back
from a model answer.

The prompts that quote this vocabulary -- the editor's, the fact-checker's, the
revisions', the skeletons of both layouts -- are in the prompt catalogue,
`app/prompts/` (step DS-0.7a). A criterion stays here: its key is what the
parser, the scores and the readiness rule share; the catalogue renders its words.

Everything here is pure: no network, no `Settings`, no domain models. The loop
that spends LLM calls lives in `ContentGenerator.run_editorial_review()`, so the
rubric and its parsing stay testable on their own.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.edition import AI_EDITION, Edition

if TYPE_CHECKING:
    from app.editorial_chain import FactCheckResult

# Ordered by how much damage the issue does to a published post. Only the first
# two block readiness; a `minor` remark is advice the author may take or leave.
SEVERITIES = ("blocker", "major", "minor")
BLOCKING_SEVERITIES = frozenset({"blocker", "major"})

MIN_SCORE = 1
MAX_SCORE = 5

# --------------------------------------------------------------------------
# Structure contract
# --------------------------------------------------------------------------
# One layout, quoted verbatim into the author prompt, the revision prompt and
# the editor prompt (`app/prompts/layout.py`), measured by `analyze_structure()`
# and repaired by `normalize_structure()`. A weaker model (GigaChat in
# particular) ignores a prose description of "write it structured" but follows
# a literal skeleton it can copy, so the skeleton -- not an adjective -- is what
# the prompts carry.

# The closing block opens with this line, letter for letter. The console styles
# a standalone short line ending in a colon as a subheading, so this wording is
# also what makes the block render as one. These are the administrator's -- the
# AI edition's; another edition has its own (`app/edition.py`), and the parser
# below recognises any heading of the form «Что это значит[ для <слово>]:».
CONCLUSION_HEADING = AI_EDITION.conclusion_ru
CONCLUSION_HEADING_EN = AI_EDITION.conclusion_en

HEADLINE_MAX_CHARS = 120
SUBHEADING_MAX_CHARS = 70
PARAGRAPH_MAX_CHARS = 700
MIN_SEMANTIC_BLOCKS = 2
MAX_SEMANTIC_BLOCKS = 4

MESSENGER_MIN_THESES = 3
MESSENGER_MAX_THESES = 5


@dataclass(frozen=True, slots=True)
class QualityCriterion:
    """One axis of the rubric, phrased for both the editor and the author.

    `rule` is what a 5 looks like and `blocker` is the failure that cannot be
    published; both are rendered verbatim into the prompts, so the editor and
    the reviser always argue about the same definition.
    """

    key: str
    title: str
    rule: str
    blocker: str


_GROUNDING = QualityCriterion(
    key="grounding",
    title="Опора на источники",
    rule=(
        "каждый факт, цифра, дата, название компании или продукта прослеживается "
        "до переданных ниже источников"
    ),
    blocker="в тексте есть число, дата или событие, которых нет в источниках",
)

_TOPIC_RELEVANCE = QualityCriterion(
    key="topic_relevance",
    title="Соответствие теме",
    rule="материал раскрывает заявленную тему дня, а не соседнюю",
    blocker="текст не о заявленной теме",
)

_WEEK_COHERENCE = QualityCriterion(
    key="topic_relevance",
    title="Связность недели",
    rule=(
        "дайджест собирает сквозные сюжеты недели в один обзор, а не пересказывает "
        "посты по очереди"
    ),
    blocker="дайджест распадается на пересказ отдельных постов или нумерует дни",
)


# Two criteria quote the edition: the closing heading and the example of an
# empty claim. Built by a function so that every edition gets the same words
# around its own; the module-level ones below are the AI edition's.
def _structure(conclusion_heading: str) -> QualityCriterion:
    return QualityCriterion(
        key="structure",
        title="Структура",
        rule=(
            "заголовок отдельной первой строкой в формате «рубрика: название» "
            "(для дайджеста «Недельный дайджест: название»), где рубрика названа один "
            "раз, а после двоеточия стоит факт или вопрос; вводный абзац; "
            f"{MIN_SEMANTIC_BLOCKS}–{MAX_SEMANTIC_BLOCKS} смысловых блока, у каждого "
            "подзаголовок отдельной строкой с двоеточием и следующий за ним абзац; "
            f"финальный блок, открывающийся строкой «{conclusion_heading}»; "
            "между всеми блоками — пустая строка"
        ),
        blocker=(
            "нет заголовка отдельной строкой, заголовок — голое слово «Заголовок», "
            "заголовок повторяет название рубрики вместо факта или вопроса, "
            "нет финального блока с выводом, подзаголовок стоит в одной строке с "
            "текстом абзаца или материал идёт сплошным полотном без пустых строк "
            "между блоками"
        ),
    )


def _specificity(vague_claim: str) -> QualityCriterion:
    return QualityCriterion(
        key="specificity",
        title="Конкретность",
        rule=(
            "названы компании, продукты, цифры и практики; каждый блок сообщает то, "
            "чего читатель не знал"
        ),
        blocker=f"текст состоит из общих утверждений вроде {vague_claim}",
    )


_STRUCTURE = _structure(CONCLUSION_HEADING)
_SPECIFICITY = _specificity(AI_EDITION.vague_claim_ru)

# The rubric had no word for analysis, so a retelling of the sources one per
# block scored 4-5 on every axis (`post-thesis-analysis-v1`). The daily post's
# alone: a digest is judged by the coherence of the week, a channel version is
# a handful of theses of an article already argued.
_ANALYSIS = QualityCriterion(
    key="analysis",
    title="Анализ",
    rule=(
        "вводный абзац ставит один тезис, смысловые блоки его доказывают и объясняют, почему так "
        "и что из этого следует, вывод говорит, что делать"
    ),
    blocker="текст пересказывает новости по одной на блок без общего тезиса и без объяснения, что из них следует",
)

_NO_META = QualityCriterion(
    key="no_meta",
    title="Без мета-описаний",
    rule=(
        "нет фраз о процессе сборки («тема дня», «ниже обзор», «собрано из "
        "источников»), нет нумерации источников; префикс названия рубрики или "
        "«Недельный дайджест:» в первой строке — обязательная часть заголовка, "
        "а не мета-описание"
    ),
    blocker="в тексте описан процесс подготовки материала",
)

# Length is not the editor's to judge (`post-length-fit-v1`): Python measures
# it and hands the author the shortfall or the overrun (`length_blockers`).
# When the rule said «длина в заданном диапазоне», an overrun was counted
# twice -- the editor's `format` blocker and Python's `major` -- and the two
# outweighed how far a version actually was from the range.
_FORMAT = QualityCriterion(
    key="format",
    title="Формат",
    rule="обычный текст без Markdown-маркеров (**, __, #, обратные кавычки) и без URL",
    blocker="в тексте есть Markdown-маркеры или URL",
)

_LANGUAGE = QualityCriterion(
    key="language",
    title="Язык",
    rule="живая русская редакторская речь без кальки с английского",
    blocker="текст читается как машинный перевод",
)

QUALITY_CRITERIA: tuple[QualityCriterion, ...] = (
    _GROUNDING,
    _TOPIC_RELEVANCE,
    _STRUCTURE,
    _ANALYSIS,
    _SPECIFICITY,
    _NO_META,
    _FORMAT,
    _LANGUAGE,
)

DIGEST_QUALITY_CRITERIA: tuple[QualityCriterion, ...] = (
    _GROUNDING,
    _WEEK_COHERENCE,
    _STRUCTURE,
    _SPECIFICITY,
    _NO_META,
    _FORMAT,
    _LANGUAGE,
)

CRITERION_KEYS = frozenset(criterion.key for criterion in QUALITY_CRITERIA)

_MESSENGER_GROUNDING = QualityCriterion(
    key="grounding",
    title="Опора на канон",
    rule=(
        "каждый факт, цифра, дата, название компании или продукта прослеживается "
        "до канонического текста с сайта, переданного ниже"
    ),
    blocker="в короткой версии есть число, дата или событие, которых нет в каноне",
)

_MESSENGER_TOPIC = QualityCriterion(
    key="topic_relevance",
    title="Соответствие теме",
    rule="короткая версия раскрывает ту же тему, что канонический пост, а не соседнюю",
    blocker="текст не о заявленной теме",
)

_MESSENGER_STRUCTURE = QualityCriterion(
    key="structure",
    title="Структура канала",
    rule=(
        "заголовок отдельной первой строкой; дальше "
        f"{MESSENGER_MIN_THESES}–{MESSENGER_MAX_THESES} тезисов; каждый тезис "
        "с новой строки, начинается с одного уместного эмодзи и пробела, "
        "между тезисами ровно одна пустая строка"
    ),
    blocker=(
        "нет заголовка отдельной строкой, тезисов меньше трёх или больше пяти, "
        "тезис без эмодзи в начале, тезисы склеены в одну строку или нет пустой "
        "строки между ними"
    ),
)


def _messenger_specificity(vague_claim: str) -> QualityCriterion:
    return QualityCriterion(
        key="specificity",
        title="Конкретность",
        rule=(
            "названы компании, продукты, цифры; каждый тезис сообщает то, чего "
            "читатель не знал, без подводок и повторов"
        ),
        blocker=f"текст состоит из общих утверждений вроде {vague_claim}",
    )


_MESSENGER_SPECIFICITY = _messenger_specificity(AI_EDITION.vague_claim_ru)

_MESSENGER_NO_META = QualityCriterion(
    key="no_meta",
    title="Без мета-описаний",
    rule=(
        "нет фраз о процессе сборки, нет списка источников, нет призыва "
        "«читайте полностью» — ссылку на сайт добавит сервис"
    ),
    blocker="в тексте описан процесс подготовки или перечислены источники",
)

_MESSENGER_FORMAT = QualityCriterion(
    key="format",
    title="Формат",
    rule=(
        "обычный текст без Markdown-маркеров (**, __, #, обратные кавычки), "
        "без URL, длина не больше заданного лимита знаков"
    ),
    blocker="расхождение с автоматическими проверками ниже",
)

_MESSENGER_LANGUAGE = QualityCriterion(
    key="language",
    title="Язык",
    rule="живая русская редакторская речь без кальки с английского, тезисы читаются с телефона",
    blocker="текст читается как машинный перевод",
)

MESSENGER_QUALITY_CRITERIA: tuple[QualityCriterion, ...] = (
    _MESSENGER_GROUNDING,
    _MESSENGER_TOPIC,
    _MESSENGER_STRUCTURE,
    _MESSENGER_SPECIFICITY,
    _MESSENGER_NO_META,
    _MESSENGER_FORMAT,
    _MESSENGER_LANGUAGE,
)

MESSENGER_CRITERION_KEYS = frozenset(
    criterion.key for criterion in MESSENGER_QUALITY_CRITERIA
)


def criteria_for(*, digest: bool, edition: Edition = AI_EDITION) -> tuple[QualityCriterion, ...]:
    """Rubric for a daily post or for the weekly digest, in the edition's words.

    The two differ only in the second axis: a post is judged against the day's
    topic, a digest against the coherence of the week it summarises. An edition
    changes words, never keys: the parser, the scores and the readiness rule
    read the same criteria whoever the owner is.
    """
    if edition == AI_EDITION:
        return DIGEST_QUALITY_CRITERIA if digest else QUALITY_CRITERIA
    return (
        _GROUNDING,
        _WEEK_COHERENCE if digest else _TOPIC_RELEVANCE,
        _structure(edition.conclusion_ru),
        *(() if digest else (_ANALYSIS,)),
        _specificity(edition.vague_claim_ru),
        _NO_META,
        _FORMAT,
        _LANGUAGE,
    )


def messenger_criteria(edition: Edition = AI_EDITION) -> tuple[QualityCriterion, ...]:
    """The channel version's rubric, in the edition's words; the keys are the same."""
    if edition == AI_EDITION:
        return MESSENGER_QUALITY_CRITERIA
    return (
        _MESSENGER_GROUNDING,
        _MESSENGER_TOPIC,
        _MESSENGER_STRUCTURE,
        _messenger_specificity(edition.vague_claim_ru),
        _MESSENGER_NO_META,
        _MESSENGER_FORMAT,
        _MESSENGER_LANGUAGE,
    )


@dataclass(slots=True)
class ReviewIssue:
    criterion: str
    severity: str
    problem: str
    fix: str = ""
    advisory: bool = False
    # Who raised it -- `editor`, `fact_check` or `python` (a measured blocker) --
    # and its id in the chain (`app/editorial_chain.py`), so the next agent can
    # report on this very issue.
    origin: str = "editor"
    id: str = ""
    # A remark about the length: Python's measured one (`length_blockers`) or
    # an editor's, which `mark_length_remarks` turns advisory. The version
    # choice weighs length by the distance to the range, not by these counts.
    about_length: bool = False

    @property
    def blocking(self) -> bool:
        """Advisory remarks never block: they are shown to the moderator only."""
        return not self.advisory and self.severity in BLOCKING_SEVERITIES

    def as_dict(self) -> dict[str, object]:
        shape: dict[str, object] = {
            "criterion": self.criterion,
            "severity": self.severity,
            "problem": self.problem,
            "fix": self.fix,
            "advisory": self.advisory,
        }
        if self.id:
            shape["id"] = self.id
            shape["origin"] = self.origin
        return shape


@dataclass(slots=True)
class ReviewVerdict:
    verdict: str
    scores: dict[str, int] = field(default_factory=dict)
    issues: list[ReviewIssue] = field(default_factory=list)
    summary: str = ""
    advisory_notes: list[str] = field(default_factory=list)

    @property
    def blocking_issues(self) -> list[ReviewIssue]:
        return [issue for issue in self.issues if issue.blocking]

    def touches(self, criterion: str) -> bool:
        return any(issue.criterion == criterion for issue in self.issues)

    def as_dict(self) -> dict[str, object]:
        return {
            "verdict": self.verdict,
            "scores": dict(self.scores),
            "issues": [issue.as_dict() for issue in self.issues],
            "summary": self.summary,
            "advisory_notes": list(self.advisory_notes),
        }


@dataclass(slots=True)
class ReviewCandidate:
    """One version of the body together with the verdict and the fact-check it earned.

    `fact_check_complete` is true when the fact-check of this very text came
    back readable, or when the service has the fact-check switched off.
    """

    round: int
    body: str
    verdict: ReviewVerdict | None = None
    ready: bool = False
    fact_check: FactCheckResult | None = None
    fact_check_complete: bool = True
    text_sha256: str = ""
    # Characters outside the range in force (`length_gap`).
    length_gap: int = 0


def length_gap(chars: int, min_chars: int, max_chars: int) -> int:
    """How far a length is from the range: 0 inside it, the shortfall or the overrun outside."""

    if chars < min_chars:
        return min_chars - chars
    if chars > max_chars:
        return chars - max_chars
    return 0


# --------------------------------------------------------------------------
# Reading a model's JSON (`structured-answers-v1`)
# --------------------------------------------------------------------------
# The prompts ask for JSON in English keys, and the answers still arrive fenced
# in Markdown, with a trailing comma, after a sentence with braces in it, or in
# Russian keys and words. Each used to read as «no verdict», «no ledger» or a
# `minor` issue that blocked nothing; what the model meant is read instead.

_FENCE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)
_TRAILING_COMMA = re.compile(r",\s*([}\]])")


def _json_spans(text: str) -> list[str]:
    """Top-level balanced `{…}` spans, with strings and escapes inside them respected.

    A quote outside any object is prose, not a string, so «нужна {правка}» in a
    sentence never swallows the object after it.
    """

    spans: list[str] = []
    depth, start, in_string, escaped = 0, -1, False, False
    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"' and depth > 0:
            in_string = True
        elif char == "{":
            if depth == 0:
                start = index
            depth += 1
        elif char == "}" and depth > 0:
            depth -= 1
            if depth == 0:
                spans.append(text[start : index + 1])
    return spans


def _loads_object(text: str) -> dict[str, object] | None:
    for candidate in (text, _TRAILING_COMMA.sub(r"\1", text)):
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _canonical_keys(value: object, aliases: dict[str, str]) -> object:
    """The same JSON with the Russian keys of `aliases` renamed to the schema's own."""

    if isinstance(value, list):
        return [_canonical_keys(item, aliases) for item in value]
    if not isinstance(value, dict):
        return value
    renamed: dict[str, object] = {}
    for key, item in value.items():
        name = " ".join(str(key).split()).casefold()
        canonical = aliases.get(name, aliases.get(name.replace(" ", "_"), str(key)))
        renamed.setdefault(canonical, _canonical_keys(item, aliases))
    return renamed


def parse_json_object(answer: str, *, aliases: dict[str, str] | None = None) -> dict[str, object]:
    """The JSON object a model answered with; `{}` when there is none.

    Read in this order: the whole answer; else every balanced object inside
    a Markdown fence or in the prose, a trailing comma forgiven, the last
    readable one winning -- a model that quotes an example first answers
    after it. `aliases` renames the Russian keys a model writes instead of
    the schema's (`REVIEW_KEYS`, `FACT_CHECK_KEYS`, `KNOWLEDGE_KEYS`).
    """

    text = (answer or "").strip()
    if not text:
        return {}
    parsed = _loads_object(text)
    if parsed is None:
        candidates = [span for block in _FENCE.findall(text) for span in _json_spans(block)]
        candidates += _json_spans(text)
        readable = [obj for obj in (_loads_object(span) for span in candidates) if obj is not None]
        parsed = readable[-1] if readable else None
    if parsed is None:
        return {}
    return _canonical_keys(parsed, aliases) if aliases else parsed  # type: ignore[return-value]


def _aliases(table: dict[str, tuple[str, ...]]) -> dict[str, str]:
    return {alias.casefold(): key for key, names in table.items() for alias in names}


# The Russian keys each structured answer has been seen to use.
REVIEW_KEYS = _aliases(
    {
        "verdict": ("вердикт", "решение"),
        "scores": ("оценки", "баллы"),
        "issues": ("замечания", "проблемы"),
        "summary": ("итог", "резюме"),
        "advisory_notes": ("заметки",),
        "resolved_issues": ("исправленные замечания", "исправленные_замечания"),
        "criterion": ("критерий",),
        "severity": ("важность", "уровень", "серьёзность", "серьезность", "критичность"),
        "problem": ("проблема", "описание"),
        "fix": ("исправление", "как исправить", "рекомендация"),
        "id": ("ид", "номер"),
        "resolved": ("исправлено",),
    }
)
FACT_CHECK_KEYS = _aliases(
    {
        "claims": ("утверждения",),
        "claim": ("утверждение",),
        "status": ("статус",),
        "source": ("источник", "номер источника"),
        "note": ("пояснение", "примечание", "комментарий"),
        "advisory_notes": ("заметки",),
    }
)
KNOWLEDGE_KEYS = _aliases(
    {
        "facts": ("факты",),
        "fact": ("факт",),
        "source": ("источник", "номер источника"),
        "context": ("контекст",),
        "terms": ("термины",),
        "term": ("термин",),
        "explain": ("объяснение", "пояснение"),
        "implications": ("следствия",),
        "angle": ("тезис", "главный тезис"),
        "questions": ("вопросы", "вопросы читателя"),
    }
)
# The research form of the sheet (`post-author-dossier-v1`): its five question
# keys besides. A table of its own, so the reader's form is read exactly as before.
KNOWLEDGE_RESEARCH_KEYS = {
    **KNOWLEDGE_KEYS,
    **_aliases(
        {
            "questions": ("вопросы к тезису",),
            "mechanism": ("механизм", "как устроено"),
            "proof": ("доказательства", "доказательство", "подтверждение"),
            "novelty": ("новизна", "что нового", "что изменилось"),
            "limits": ("пределы", "ограничения", "риски"),
            "practice": ("практика", "что делать"),
        }
    ),
}
# The author's dossier (`post_dossier`). «ответ» and «ответы» name different keys.
DOSSIER_KEYS = _aliases(
    {
        "evidence": ("доказательства", "цитаты"),
        "answers": ("ответы",),
        "thesis_check": ("проверка тезиса", "проверка_тезиса"),
        "question": ("вопрос", "ключ вопроса"),
        "source": ("источник", "номер источника"),
        "quote": ("цитата",),
        "status": ("статус",),
        "answer": ("ответ",),
        "explain": ("объяснение", "пояснение"),
        "verdict": ("вердикт",),
        "thesis": ("тезис", "уточнённый тезис", "уточненный тезис"),
    }
)

_VERDICT_WORDS = {
    "approve": "approve",
    "approved": "approve",
    "revise": "revise",
}
# Stems, in the order they are tried: «не одобр…» is a refusal before «одобр…».
_VERDICT_STEMS = (
    ("не одобр", "revise"),
    ("одобр", "approve"),
    ("принят", "approve"),
    ("готов", "approve"),
    ("дораб", "revise"),
    ("исправ", "revise"),
    ("верну", "revise"),
)
# «незначительное» carries «значит», so the minor stems go first.
_SEVERITY_STEMS = (
    ("незнач", "minor"),
    ("мелк", "minor"),
    ("мелоч", "minor"),
    ("низк", "minor"),
    ("совет", "minor"),
    ("блок", "blocker"),
    ("крит", "blocker"),
    ("серь", "major"),
    ("существ", "major"),
    ("значит", "major"),
    ("важн", "major"),
    ("высок", "major"),
)


def _match_stem(word: str, stems: tuple[tuple[str, str], ...]) -> str | None:
    return next((value for stem, value in stems if word.startswith(stem)), None)


def normalize_verdict(value: object) -> str:
    """`approve` or `revise`; anything unreadable is `revise`."""

    word = " ".join(str(value or "").split()).casefold()
    return _VERDICT_WORDS.get(word) or _match_stem(word, _VERDICT_STEMS) or ""


def _clamp_score(value: object) -> int | None:
    try:
        score = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return max(MIN_SCORE, min(MAX_SCORE, score))


def _normalize_severity(value: object) -> str:
    """The issue's level; a level nobody can read blocks as `major` instead of passing as `minor`."""

    severity = " ".join(str(value or "").split()).casefold()
    if severity in SEVERITIES:
        return severity
    return _match_stem(severity, _SEVERITY_STEMS) or "major"


def _criterion_names(criteria: tuple[QualityCriterion, ...]) -> dict[str, str]:
    names = {criterion.key: criterion.key for criterion in criteria}
    names.update({criterion.title.casefold(): criterion.key for criterion in criteria})
    return names


def _normalize_criterion(value: object, known: dict[str, str] | frozenset[str]) -> str:
    """A criterion's key, from the key itself or its title («Опора на источники» → grounding)."""

    criterion = " ".join(str(value or "").split()).casefold()
    if isinstance(known, dict):
        return known.get(criterion, "general")
    return criterion if criterion in known else "general"


def parse_review(
    answer: str,
    *,
    criteria: tuple[QualityCriterion, ...] = QUALITY_CRITERIA,
) -> ReviewVerdict | None:
    """Read an editor answer back into a verdict.

    Returns `None` only when the answer carries no review at all -- no verdict,
    no scores, no issues. That is the signal for the caller to stop the loop and
    keep the body it already has: a review nobody can read must not silently
    count as approval.
    """
    payload = parse_json_object(answer or "", aliases=REVIEW_KEYS)
    if not payload:
        return None

    known = _criterion_names(criteria)
    raw_verdict = normalize_verdict(payload.get("verdict", ""))

    scores: dict[str, int] = {}
    raw_scores = payload.get("scores")
    if isinstance(raw_scores, dict):
        for key, value in raw_scores.items():
            criterion = _normalize_criterion(key, known)
            score = _clamp_score(value)
            if criterion != "general" and score is not None:
                scores[criterion] = score

    issues: list[ReviewIssue] = []
    raw_issues = payload.get("issues")
    if isinstance(raw_issues, list):
        for entry in raw_issues:
            if not isinstance(entry, dict):
                continue
            problem = str(entry.get("problem", "")).strip()
            if not problem:
                continue
            issues.append(
                ReviewIssue(
                    criterion=_normalize_criterion(entry.get("criterion"), known),
                    severity=_normalize_severity(entry.get("severity")),
                    problem=problem,
                    fix=str(entry.get("fix", "")).strip(),
                )
            )

    raw_notes = payload.get("advisory_notes")
    advisory_notes = (
        [str(note).strip() for note in raw_notes if str(note).strip()]
        if isinstance(raw_notes, list)
        else []
    )

    if raw_verdict not in {"approve", "revise"} and not scores and not issues:
        return None

    verdict = raw_verdict if raw_verdict in {"approve", "revise"} else "revise"
    return ReviewVerdict(
        verdict=verdict,
        scores=scores,
        issues=issues,
        summary=str(payload.get("summary", "")).strip(),
        advisory_notes=advisory_notes,
    )


def parse_fact_check(answer: str) -> tuple[list[ReviewIssue], list[str]]:
    """Split a fact-checker answer into blocking issues and advisory notes.

    A claim the sources do not carry is a grounding blocker. A claim the model
    merely doubts from its own knowledge is advisory: this service has no way to
    verify the outside world, so such a doubt informs the moderator instead of
    rewriting the post. The loops read the whole ledger
    (`app.editorial_chain.parse_fact_check_result`); this is its short form.
    """
    from app.editorial_chain import parse_fact_check_result

    result = parse_fact_check_result(answer or "", evidence_count=0)
    if not result.ok:
        return [], []
    return result.issues(), result.notes()


def is_ready(verdict: ReviewVerdict | None, *, min_score: int) -> bool:
    """Readiness is decided here, not by the word the model chose.

    The model has to say `approve`, but that alone is not enough: any blocking
    issue it listed, or any score it reported below the threshold, overrides its
    own conclusion. Scores the model omitted are treated as not reported rather
    than as failures -- a missing number is not evidence of a defect.
    """
    if verdict is None or verdict.verdict != "approve":
        return False
    if verdict.blocking_issues:
        return False
    return all(score >= min_score for score in verdict.scores.values())


def _severity_count(candidate: ReviewCandidate, severity: str) -> int:
    if candidate.verdict is None:
        return 0
    return sum(
        1
        for issue in candidate.verdict.issues
        if issue.severity == severity and not issue.advisory
    )


def _average_score(candidate: ReviewCandidate) -> float:
    if candidate.verdict is None or not candidate.verdict.scores:
        return 0.0
    scores = candidate.verdict.scores.values()
    return sum(scores) / len(scores)


def pick_best(candidates: list[ReviewCandidate]) -> ReviewCandidate:
    """Best version when the loop ran out of rounds without an approval.

    An approved candidate always wins. Otherwise: fewer blockers, then fewer
    major issues, then a higher average score, then the later round -- later
    rounds have already absorbed the earlier feedback.
    """
    if not candidates:
        raise ValueError("pick_best requires at least one candidate")
    return min(
        candidates,
        key=lambda candidate: (
            0 if candidate.ready else 1,
            _severity_count(candidate, "blocker"),
            _severity_count(candidate, "major"),
            -_average_score(candidate),
            -candidate.round,
        ),
    )


_MARKDOWN_PATTERNS = (
    ("**", re.compile(r"\*\*")),
    ("__", re.compile(r"__")),
    ("#", re.compile(r"(?m)^\s{0,3}#{1,6}\s")),
    ("`", re.compile(r"`")),
)

_URL_PATTERN = re.compile(r"https?://\S+|\bwww\.\S+", re.IGNORECASE)

_BULLET_PREFIX = re.compile(r"^[ \t]*(?:[-–—*•·]|\d{1,2}[.)])[ \t]+")

# A subheading glued to the first sentence of its own paragraph: the failure the
# console cannot recover from, because it splits blocks on blank lines only. The
# remainder has to be long enough to be a paragraph, so "По данным отчёта: 12%"
# stays one sentence.
_INLINE_HEADING = re.compile(
    rf"^([^.!?:\n]{{8,{SUBHEADING_MAX_CHARS - 1}}}:)[ \t]+(\S[^\n]{{40,}})$"
)

_CONCLUSION_LINE = re.compile(
    r"^что (?:это|всё это) значит(?: для [а-яё]+)?\s*[:?!.]*$", re.IGNORECASE
)

# The closing heading swallowed by the preceding sentence -- the shape a weaker
# model reproduces most often ("...множеством агентов. Что это значит для
# индустрии? Применение..."). Matched only at a sentence boundary and only when
# what follows opens a new sentence, so an ordinary clause carrying the same
# words is left alone.
_CONCLUSION_INLINE = re.compile(
    r"(?:(?<=[.!?…])[ \t]+|^)"
    r"(Что (?:это|всё это) значит(?: для [а-яё]+)?)"
    r"[ \t]*[:?!.]*[ \t]*(?=\n|$|[А-ЯЁ])",
    re.MULTILINE,
)


@dataclass(frozen=True, slots=True)
class StructureReport:
    """What the layout of a body actually is, measured rather than judged.

    `deterministic_checks()` renders this into the editor prompt for the same
    reason it renders the character count: a structural defect is arithmetic
    over blank lines, and handing the editor the measurement stops it from
    guessing at one.
    """

    blocks: tuple[str, ...]
    headline: str
    subheadings: tuple[str, ...]
    paragraphs: tuple[str, ...]
    conclusion_index: int
    longest_paragraph: int

    @property
    def has_headline(self) -> bool:
        return bool(self.headline)

    @property
    def has_conclusion(self) -> bool:
        return self.conclusion_index >= 0


def split_blocks(text: str) -> list[str]:
    """Blocks as the reader sees them: text separated by at least one blank line."""
    return [
        block.strip()
        for block in re.split(r"\n{2,}", (text or "").strip())
        if block.strip()
    ]


def is_subheading(block: str) -> bool:
    """A short standalone line ending in a colon -- what the console styles as one."""
    line = block.strip()
    if not line or "\n" in line:
        return False
    if _CONCLUSION_LINE.match(line):
        return True
    return line.endswith(":") and len(line) <= SUBHEADING_MAX_CHARS


def _is_conclusion(block: str) -> bool:
    lowered = block.strip().lower()
    return lowered.startswith("что это значит") or lowered.startswith("what this means")


def analyze_structure(body: str) -> StructureReport:
    blocks = tuple(split_blocks(body))
    headline = ""
    if blocks:
        first = blocks[0]
        if (
            "\n" not in first
            and len(first) <= HEADLINE_MAX_CHARS
            and not is_subheading(first)
        ):
            headline = first
    body_blocks = blocks[1:] if headline else blocks
    subheadings = tuple(block for block in body_blocks if is_subheading(block))
    paragraphs = tuple(block for block in body_blocks if not is_subheading(block))
    conclusion_index = next(
        (index for index, block in enumerate(blocks) if _is_conclusion(block)),
        -1,
    )
    return StructureReport(
        blocks=blocks,
        headline=headline,
        subheadings=subheadings,
        paragraphs=paragraphs,
        conclusion_index=conclusion_index,
        longest_paragraph=max((len(block) for block in paragraphs), default=0),
    )


def _split_inline_heading(line: str) -> tuple[str, str]:
    match = _INLINE_HEADING.match(line)
    if not match:
        return "", ""
    heading = match.group(1).strip()
    if " " not in heading.rstrip(":"):
        return "", ""
    return heading, match.group(2).strip()


# A sentence boundary inside a line: what a headline never has.
_SENTENCE_INSIDE = re.compile(r"[.!?…][ \t]+\S")


def looks_like_headline(line: str) -> bool:
    """One sentence within the headline budget, without a full stop at its end.

    The first line «Рубрика: название» matches the glued-subheading pattern.
    It used to be kept whole only when the title opened with a capital, but a
    model writes «LLM и агенты: контроль и ответственность …» as often: the
    split left the rubric alone on the first line, `ensure_prefixed_headline`
    put the fallback title there and the real title became a paragraph of its
    own (`headline-title-case-v1`). A glued paragraph ends with a full stop or
    carries a second sentence, so it is still split.
    """
    text = line.strip()
    return (
        bool(text)
        and len(text) <= HEADLINE_MAX_CHARS
        and not text.endswith((".", "!", "…", ",", ";", ":"))
        and not _SENTENCE_INSIDE.search(text)
    )


def _normalize_block(block: str, *, preserve_headline: bool = False) -> list[str]:
    result: list[str] = []
    sentences: list[str] = []

    def flush() -> None:
        if sentences:
            result.append(" ".join(sentences))
            sentences.clear()

    for raw_line in block.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        bullet = _BULLET_PREFIX.match(line)
        if bullet:
            item = line[bullet.end():].strip()
            if item:
                flush()
                result.append(f"— {item}")
            continue
        if is_subheading(line):
            flush()
            result.append(line)
            continue
        heading, remainder = _split_inline_heading(line)
        if heading:
            if preserve_headline and (looks_like_headline(line) or remainder[:1].isupper()):
                sentences.append(line)
                preserve_headline = False
                continue
            flush()
            result.append(heading)
            sentences.append(remainder)
            preserve_headline = False
            continue
        sentences.append(line)
        preserve_headline = False
    flush()
    return [item for item in result if item]


def normalize_structure(text: str) -> str:
    """Rebuild the block layout of a body the model returned as a wall of text.

    The prompts ask for the skeleton; this is the answer to a model that ignores
    it anyway -- subheadings glued to their paragraphs, list markers, the closing
    heading swallowed by the previous sentence. The console splits blocks on
    blank lines, so a missing blank line is invisible to the reader: recovering
    it is the difference between a formatted post and one long paragraph.

    It only moves text between blocks. Nothing is rewritten, dropped or invented,
    a body that already follows the skeleton passes through unchanged, and a
    second pass changes nothing.
    """
    source = (text or "").strip()
    if not source:
        return ""
    source = _CONCLUSION_INLINE.sub(lambda match: f"\n\n{match.group(1)}:\n\n", source)
    blocks: list[str] = []
    for index, raw_block in enumerate(re.split(r"\n{2,}", source)):
        # A topic-prefixed headline ("LLM и агенты: Оркестраторы …") matches the
        # glued-subheading regex. The first line of the first block stays whole
        # when it is shaped like a headline, in either case, or when the
        # remainder opens with a capital (`looks_like_headline`).
        blocks.extend(_normalize_block(raw_block, preserve_headline=index == 0))
    return "\n\n".join(blocks)


def structure_checks(body: str, *, conclusion_heading: str = CONCLUSION_HEADING) -> list[str]:
    """Layout facts for the editor prompt, phrased as verdicts it must not re-derive.

    `conclusion_heading` is the line the edition's skeleton asks for; any
    heading the parser recognises counts as the closing block.
    """
    report = analyze_structure(body)
    checks: list[str] = []

    if report.has_headline:
        checks.append(f"заголовок: отдельная строка, {len(report.headline)} символов")
    else:
        first = report.blocks[0] if report.blocks else ""
        checks.append(
            f"ЗАГОЛОВКА НЕТ отдельной строкой — первый блок это абзац из {len(first)} "
            f"символов (лимит заголовка {HEADLINE_MAX_CHARS})"
        )

    count = len(report.subheadings)
    if MIN_SEMANTIC_BLOCKS <= count <= MAX_SEMANTIC_BLOCKS:
        checks.append(f"подзаголовков-строк: {count} — в норме")
    else:
        checks.append(
            f"подзаголовков-строк: {count} — вне нормы "
            f"{MIN_SEMANTIC_BLOCKS}–{MAX_SEMANTIC_BLOCKS}; подзаголовок должен стоять "
            "отдельной строкой и заканчиваться двоеточием"
        )

    if not report.has_conclusion:
        checks.append(f"финального блока «{conclusion_heading}» НЕТ")
    elif report.conclusion_index < len(report.blocks) - 1:
        checks.append(f"финальный блок «{conclusion_heading}» есть")
    else:
        checks.append(
            f"строка «{conclusion_heading}» есть, но за ней НЕТ абзаца с выводом"
        )

    if report.longest_paragraph > PARAGRAPH_MAX_CHARS:
        checks.append(
            f"самый длинный абзац: {report.longest_paragraph} символов — ПОЛОТНО, "
            f"максимум {PARAGRAPH_MAX_CHARS}; его нужно разбить на блоки"
        )
    else:
        checks.append(f"самый длинный абзац: {report.longest_paragraph} символов")
    return checks


def deterministic_checks(
    body: str,
    *,
    min_chars: int,
    max_chars: int,
    conclusion_heading: str = CONCLUSION_HEADING,
) -> list[str]:
    """Mechanical facts about the body, measured in Python.

    These go into the editor prompt as given. Length and Markdown residue are
    arithmetic, not judgement: handing the editor the numbers stops it from
    guessing at them and frees its attention for the criteria that need reading.
    """
    text = body or ""
    length = len(text)
    checks: list[str] = []

    if length < min_chars:
        checks.append(
            f"длина {length} символов — НЕДОБОР {min_chars - length} "
            f"до нижней границы {min_chars}"
        )
    elif length > max_chars:
        checks.append(
            f"длина {length} символов — ПРЕВЫШЕНИЕ {length - max_chars} "
            f"над верхней границей {max_chars}"
        )
    else:
        checks.append(f"длина {length} символов — в диапазоне {min_chars}–{max_chars}")

    found = [marker for marker, pattern in _MARKDOWN_PATTERNS if pattern.search(text)]
    if found:
        checks.append("обнаружены Markdown-маркеры: " + ", ".join(found))

    urls = _URL_PATTERN.findall(text)
    if urls:
        checks.append(f"в тексте есть URL ({len(urls)} шт.) — их быть не должно")

    checks.append(f"блоков (разделённых пустой строкой): {len(split_blocks(text))}")
    checks.extend(structure_checks(text, conclusion_heading=conclusion_heading))
    return checks


def length_blockers(body: str, *, min_chars: int, max_chars: int) -> list[ReviewIssue]:
    """The length range as an issue the editor cannot waive (`post-body-length-range-v1`).

    The range is the owner's order. The editor is told the measured length
    (`deterministic_checks`), but a model still approves a text a third short
    now and then; this keeps such a version unready, so the author fills the
    shortfall with content instead of `enforce_body_length` appending the
    edition's fixed paragraph, and cuts an overrun himself instead of losing
    the closing block to a trim.
    """

    length = len(body or "")
    if length < min_chars:
        return [
            ReviewIssue(
                criterion="format",
                severity="major",
                problem=f"длина {length} знаков — меньше нижней границы {min_chars}",
                fix=(
                    f"дописать не меньше {min_chars - length} знаков содержанием из источников: "
                    "пример, контекст, следствие для практики — без воды и повторов"
                ),
                origin="python",
                about_length=True,
            )
        ]
    if length > max_chars:
        return [
            ReviewIssue(
                criterion="format",
                severity="major",
                problem=f"длина {length} знаков — больше верхней границы {max_chars}",
                fix=(
                    f"сократить не меньше чем на {length - max_chars} знаков, сохранив блок вывода: "
                    "убрать повторы и второстепенные детали"
                ),
                origin="python",
                about_length=True,
            )
        ]
    return []


# What an editor's remark about the length says: the words of a length, a cut
# or a shortfall, or a count of characters.
_LENGTH_REMARK = re.compile(
    r"длин|объ[её]м|сократ|превыш|недобор|короче|длиннее|\d{3,}\s*(?:знак|символ)",
    re.IGNORECASE,
)


def mark_length_remarks(issues: list[ReviewIssue]) -> None:
    """An editor's `format` remark about the length becomes advisory (`post-length-fit-v1`).

    Python measures the length and states the overrun or the shortfall once
    (`length_blockers`); the editor is told not to judge it, but a model
    still writes «длина 1765 знаков превышает лимит» now and then. Kept for
    the moderator to read, it no longer blocks or counts a second time.
    """

    for issue in issues:
        if issue.origin != "editor" or issue.criterion != "format":
            continue
        if _LENGTH_REMARK.search(f"{issue.problem} {issue.fix}"):
            issue.advisory = True
            issue.about_length = True


_SENTENCE_BREAK = re.compile(r"(?<=[.!?…])\s+")


def _sentences(paragraph: str) -> list[str]:
    return [part for part in _SENTENCE_BREAK.split(paragraph.strip()) if part]


def cut_at_sentence(text: str, max_chars: int, min_chars: int = 0) -> str:
    """The text cut at the last full stop before `max_chars`; an ellipsis when that is too early."""

    trimmed = text[:max_chars].rstrip()
    cut = max(trimmed.rfind("."), trimmed.rfind("!"), trimmed.rfind("?"))
    if cut + 1 >= min(min_chars, max_chars):
        return trimmed[: cut + 1]
    return f"{trimmed[: max_chars - 1].rstrip(',:; ')}…"


def fit_to_max(text: str, max_chars: int, *, min_chars: int = 0) -> tuple[str, str]:
    """Bring a long body under `max_chars` without losing its headline or its conclusion.

    The safety net after the loop used to cut the text at the last full stop
    before the limit. The closing block stands last, so an overrun of a few
    hundred characters took it whole -- the 2026-10-19 draft lost its
    conclusion going from 1793 to 1228 characters (`post-length-fit-v1`).
    This cuts by structure instead, in the order that costs the reader least:

    1. the last sentences of the longest paragraphs of the lead and the meaning
       blocks, down to two sentences each;
    2. the last meaning block, while more than `MIN_SEMANTIC_BLOCKS` remain;
    3. the same paragraphs down to one sentence;
    4. the conclusion down to its first sentence;
    5. only then the old cut at a sentence boundary (`cut_at_sentence`).

    The headline and the closing heading are never removed. Returns the text
    and the last step it took: `none`, `sentences`, `block`, `conclusion` or
    `cut`. Nothing is rewritten or added: every sentence left is the author's.
    """

    if len(text) <= max_chars:
        return text, "none"
    blocks = split_blocks(text)
    first = 1 if analyze_structure(text).has_headline else 0
    method = "none"

    def joined() -> str:
        return "\n\n".join(blocks)

    def closing() -> int:
        return next((index for index, block in enumerate(blocks) if _is_conclusion(block)), len(blocks))

    def shorten(keep: int) -> None:
        nonlocal method
        while len(joined()) > max_chars:
            candidates = [
                index
                for index in range(first, closing())
                if not is_subheading(blocks[index]) and len(_sentences(blocks[index])) > keep
            ]
            if not candidates:
                return
            longest = max(candidates, key=lambda index: len(blocks[index]))
            blocks[longest] = " ".join(_sentences(blocks[longest])[:-1])
            method = "sentences"

    def drop_blocks() -> None:
        nonlocal method
        while len(joined()) > max_chars:
            end = closing()
            # A meaning block is a subheading with text under it; a heading
            # straight over another one only groups them.
            filled = [
                index
                for index in range(first, end)
                if is_subheading(blocks[index]) and index + 1 < end and not is_subheading(blocks[index + 1])
            ]
            if len(filled) <= MIN_SEMANTIC_BLOCKS:
                return
            del blocks[filled[-1] : end]
            # A grouping heading left with nothing under it goes with its block.
            end = closing()
            while end > first and is_subheading(blocks[end - 1]):
                del blocks[end - 1]
                end -= 1
            method = "block"

    shorten(2)
    drop_blocks()
    shorten(1)
    end = closing()
    if len(joined()) > max_chars and end < len(blocks) - 1:
        lead_sentence = _sentences(blocks[end + 1])[:1]
        blocks[end + 1 :] = lead_sentence
        method = "conclusion"
    result = joined()
    if len(result) > max_chars:
        return cut_at_sentence(result, max_chars, min_chars), "cut"
    return result, method


def normalize_moderator_notes(notes: str | None) -> str:
    """The moderator's recommendation as one clean block, or an empty string.

    A note arrives from a textarea, so it carries the reader's own line breaks
    and trailing whitespace. Blank lines are dropped and the rest is kept
    line by line: a moderator who wrote three numbered requirements means three
    requirements, and joining them into one paragraph is how the third stops
    being read as a requirement at all.
    """

    lines = [" ".join(line.split()) for line in str(notes or "").splitlines()]
    return "\n".join(line for line in lines if line)


# Pictographic / dingbat / flag sequences that typically open a messenger thesis.
_EMOJI_CHAR = (
    r"[\U0001F1E6-\U0001F1FF\U0001F300-\U0001FAFF\U00002700-\U000027BF"
    r"\U00002600-\U000026FF\U0000FE00-\U0000FE0F\U0001F3FB-\U0001F3FF"
    r"\U0000200D\U000020E3]"
)
_THESIS_START = re.compile(rf"(?:(?<=\s)|(?<=^))({_EMOJI_CHAR}+)\s+")


def _split_inline_theses(line: str) -> list[str]:
    """Cut a line that packed several emoji-led theses into separate items."""

    stripped = (line or "").strip()
    if not stripped:
        return []
    starts = [match.start() for match in _THESIS_START.finditer(stripped)]
    if len(starts) <= 1:
        return [stripped]
    parts: list[str] = []
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(stripped)
        chunk = stripped[start:end].strip()
        if chunk:
            parts.append(chunk)
    prefix = stripped[: starts[0]].strip()
    if prefix:
        if parts:
            parts[0] = f"{prefix} {parts[0]}"
        else:
            parts = [prefix]
    return parts


def parse_messenger_theses(body: str) -> tuple[str, list[str]]:
    """Headline and theses of a messenger version, ignoring blank lines.

    A line that does not open with an emoji continues the emoji-led thesis
    before it: models wrap a long thesis onto a second line often enough that
    treating the wrap as a thesis of its own would send the text back to the
    author for nothing. A line with no emoji-led thesis before it -- plain
    prose, the offline fallback -- stays a thesis of its own.
    """

    lines = [line.strip() for line in (body or "").splitlines() if line.strip()]
    if not lines:
        return "", []
    theses: list[str] = []
    for line in lines[1:]:
        for part in _split_inline_theses(line):
            if theses and _starts_with_emoji(theses[-1]) and not _starts_with_emoji(part):
                theses[-1] = f"{theses[-1]} {part}"
            else:
                theses.append(part)
    return lines[0], theses


def normalize_messenger_layout(text: str) -> str:
    """Headline, then theses separated by a blank line.

    The site `normalize_structure()` joins neighbouring lines into one paragraph,
    which is the opposite of what a channel post needs. This rebuilds the
    messenger skeleton without inventing or dropping words.
    """

    headline, theses = parse_messenger_theses(text)
    if not headline:
        return ""
    if not theses:
        return headline
    return headline + "\n\n" + "\n\n".join(theses)


def _starts_with_emoji(line: str) -> bool:
    return bool(_THESIS_START.match((line or "").lstrip()))


def messenger_structure_checks(body: str) -> list[str]:
    """Layout facts for the messenger editor, measured in Python."""

    headline, theses = parse_messenger_theses(body)
    checks: list[str] = []
    if headline:
        checks.append(f"заголовок: отдельная строка, {len(headline)} символов")
    else:
        checks.append("ЗАГОЛОВКА НЕТ отдельной строкой")

    count = len(theses)
    if MESSENGER_MIN_THESES <= count <= MESSENGER_MAX_THESES:
        checks.append(f"тезисов: {count} — в норме {MESSENGER_MIN_THESES}–{MESSENGER_MAX_THESES}")
    else:
        checks.append(
            f"тезисов: {count} — вне нормы {MESSENGER_MIN_THESES}–{MESSENGER_MAX_THESES}"
        )

    missing_emoji = [
        index for index, thesis in enumerate(theses, start=1) if not _starts_with_emoji(thesis)
    ]
    if missing_emoji:
        checks.append(
            "тезисы без эмодзи в начале: " + ", ".join(f"№{index}" for index in missing_emoji)
        )
    elif theses:
        checks.append("каждый тезис начинается с эмодзи")

    raw_lines = [line for line in (body or "").splitlines()]
    nonempty = [index for index, line in enumerate(raw_lines) if line.strip()]
    glued = 0
    for left, right in zip(nonempty, nonempty[1:]):
        if right == left + 1:
            glued += 1
    if glued:
        checks.append(
            f"между соседними непустыми строками нет пустой строки ({glued} стык.)"
        )
    elif theses:
        checks.append("между тезисами есть пустая строка")
    return checks


def messenger_blockers(body: str, *, limit_chars: int) -> list[ReviewIssue]:
    """What Python can refuse on its own, as blockers the editor cannot waive.

    The editor is told these facts and asked not to dispute them, but a model
    still approves a 780-character text now and then. Readiness is decided
    here as well: a candidate with one of these is never ready, the revision
    prompt carries the issue like any editor's remark, and `pick_best` counts
    it as the blocker it is -- so the loop keeps working on the text instead
    of handing the trim function something to cut mid-sentence.
    """

    text = body or ""
    issues: list[ReviewIssue] = []
    length = len(text)
    if length > limit_chars:
        issues.append(ReviewIssue(
            criterion="format", severity="blocker",
            problem=f"длина {length} знаков при лимите {limit_chars}",
            fix=f"сократить на {length - limit_chars} знаков: убрать подводки, "
                "укоротить самый длинный тезис или снять наименее важный",
        ))
    found = [marker for marker, pattern in _MARKDOWN_PATTERNS if pattern.search(text)]
    if found:
        issues.append(ReviewIssue(
            criterion="format", severity="blocker",
            problem="в тексте Markdown-маркеры: " + ", ".join(found),
            fix="убрать разметку, оставить обычный текст",
        ))
    if _URL_PATTERN.search(text):
        issues.append(ReviewIssue(
            criterion="format", severity="blocker",
            problem="в тексте есть URL",
            fix="убрать адреса — ссылку на сайт добавит сервис",
        ))

    headline, theses = parse_messenger_theses(text)
    if not headline:
        issues.append(ReviewIssue(
            criterion="structure", severity="blocker",
            problem="нет заголовка отдельной первой строкой",
            fix="вынести заголовок первой строкой",
        ))
    count = len(theses)
    if count < MESSENGER_MIN_THESES or count > MESSENGER_MAX_THESES:
        issues.append(ReviewIssue(
            criterion="structure", severity="blocker",
            problem=f"тезисов {count} при норме {MESSENGER_MIN_THESES}–{MESSENGER_MAX_THESES}",
            fix=(
                "добавить тезис из канона" if count < MESSENGER_MIN_THESES
                else "объединить или снять лишние тезисы"
            ),
        ))
    missing = [index for index, thesis in enumerate(theses, start=1) if not _starts_with_emoji(thesis)]
    if missing:
        issues.append(ReviewIssue(
            criterion="structure", severity="blocker",
            problem="тезисы без эмодзи в начале: " + ", ".join(f"№{index}" for index in missing),
            fix="начать каждый тезис с одного уместного эмодзи и пробела",
        ))
    for issue in issues:
        issue.origin = "python"
    return issues


def trim_messenger_to_limit(text: str, limit_chars: int) -> str:
    """Fit a messenger version into the limit by dropping whole theses.

    The last resort after the loop, not a substitute for it. A thesis is a
    unit the reader sees; cutting inside one leaves half a sentence in a
    public channel, so trailing theses go first. Only when the headline and a
    single thesis still do not fit is the text cut at a sentence boundary.
    """

    if len(text) <= limit_chars:
        return text
    headline, theses = parse_messenger_theses(text)
    while len(theses) > 1:
        theses.pop()
        candidate = normalize_messenger_layout(headline + "\n\n" + "\n\n".join(theses))
        if len(candidate) <= limit_chars:
            return candidate
    remaining = normalize_messenger_layout(headline + "\n\n" + "\n\n".join(theses))
    if len(remaining) <= limit_chars:
        return remaining
    cut = remaining[:limit_chars].rstrip()
    boundary = max(cut.rfind(". "), cut.rfind(".\n"), cut.rfind("!"), cut.rfind("?"))
    if boundary > len(headline):
        return cut[: boundary + 1].rstrip()
    return cut.rstrip(" ,;:—-") + "…"


def messenger_deterministic_checks(body: str, *, limit_chars: int) -> list[str]:
    """Mechanical facts about a messenger version, measured in Python."""

    text = body or ""
    length = len(text)
    checks: list[str] = []
    if length > limit_chars:
        checks.append(
            f"длина {length} символов — ПРЕВЫШЕНИЕ {length - limit_chars} "
            f"над лимитом {limit_chars}"
        )
    else:
        checks.append(f"длина {length} символов — в пределах {limit_chars}")

    found = [marker for marker, pattern in _MARKDOWN_PATTERNS if pattern.search(text)]
    if found:
        checks.append("обнаружены Markdown-маркеры: " + ", ".join(found))

    urls = _URL_PATTERN.findall(text)
    if urls:
        checks.append(f"в тексте есть URL ({len(urls)} шт.) — их быть не должно")

    checks.extend(messenger_structure_checks(text))
    return checks
