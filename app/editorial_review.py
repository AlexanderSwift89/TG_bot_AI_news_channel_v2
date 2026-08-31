"""Quality rubric and prompt builders for the multi-agent editorial review.

The generated post used to go straight from the model to the moderator: the only
things between them were `clean_editorial_text()` and `enforce_body_length()`,
and the latter pads a short body with a canned filler paragraph instead of
improving it. This module holds the vocabulary of an actual review -- what
"ready" means, how an editor states an objection, and how a verdict is read back
from a model answer.

Everything here is pure: no network, no `Settings`, no domain models. The loop
that spends LLM calls lives in `ContentGenerator.run_editorial_review()`, so the
rubric and its parsing stay testable on their own.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

# Ordered by how much damage the issue does to a published post. Only the first
# two block readiness; a `minor` remark is advice the author may take or leave.
SEVERITIES = ("blocker", "major", "minor")
BLOCKING_SEVERITIES = frozenset({"blocker", "major"})

MIN_SCORE = 1
MAX_SCORE = 5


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

_STRUCTURE = QualityCriterion(
    key="structure",
    title="Структура",
    rule=(
        "заголовок, вводный абзац, 2–4 смысловых блока, финальный блок "
        "«Что это значит для индустрии:»"
    ),
    blocker="нет заголовка или нет финального блока с выводом",
)

_SPECIFICITY = QualityCriterion(
    key="specificity",
    title="Конкретность",
    rule=(
        "названы компании, продукты, цифры и практики; каждый блок сообщает то, "
        "чего читатель не знал"
    ),
    blocker="текст состоит из общих утверждений вроде «ИИ меняет отрасль»",
)

_NO_META = QualityCriterion(
    key="no_meta",
    title="Без мета-описаний",
    rule=(
        "нет фраз о процессе сборки («тема дня», «ниже обзор», «собрано из "
        "источников»), нет нумерации источников"
    ),
    blocker="в тексте описан процесс подготовки материала",
)

_FORMAT = QualityCriterion(
    key="format",
    title="Формат",
    rule=(
        "обычный текст без Markdown-маркеров (**, __, #, обратные кавычки), без URL, "
        "длина в заданном диапазоне"
    ),
    blocker="расхождение с автоматическими проверками ниже",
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


def criteria_for(*, digest: bool) -> tuple[QualityCriterion, ...]:
    """Rubric for a daily post or for the weekly digest.

    The two differ only in the second axis: a post is judged against the day's
    topic, a digest against the coherence of the week it summarises.
    """
    return DIGEST_QUALITY_CRITERIA if digest else QUALITY_CRITERIA


EDITOR_SYSTEM_PROMPT = (
    "Ты требовательный выпускающий редактор AI-издания. Тебе присылают готовый "
    "текст, и ты решаешь, можно ли его публиковать. Ты не переписываешь текст: "
    "ты ставишь оценку по каждому критерию и формулируешь замечания так, чтобы "
    "автор мог их исправить за один заход. Замечание без конкретной цитаты и "
    "без предложенного исправления бесполезно. Не придирайся к стилю ради "
    "придирки: если материал готов, так и скажи. "
    "Отвечай только JSON без пояснений и без Markdown."
)

FACT_CHECK_SYSTEM_PROMPT = (
    "Ты фактчекер AI-издания. Тебе даны готовый текст и полный список "
    "источников, на которых он должен быть основан. Твоя работа — вытащить из "
    "текста проверяемые утверждения (числа, даты, названия компаний и "
    "продуктов, заявления о запусках и результатах) и для каждого указать, "
    "подтверждается ли оно источниками. "
    "Утверждение, которого нет в источниках, помечай как unsupported, даже если "
    "оно похоже на правду. Если по собственным знаниям ты считаешь утверждение "
    "сомнительным, но источники этого не показывают, пиши это в advisory_notes: "
    "такие заметки не блокируют публикацию, их читает человек. "
    "Отвечай только JSON без пояснений и без Markdown."
)

REVISION_SYSTEM_PROMPT = (
    "Ты автор аналитического материала AI-издания. Редактор вернул твой текст со "
    "списком замечаний. Выпусти исправленную версию: устрани каждое замечание, "
    "сохрани всё, что было хорошо, и не переписывай материал с нуля. "
    "Не выдумывай новых фактов — работай только с переданными источниками. "
    "Не отвечай редактору и не комментируй правки. "
    "Отвечай только готовым текстом статьи."
)


@dataclass(slots=True)
class ReviewIssue:
    criterion: str
    severity: str
    problem: str
    fix: str = ""
    advisory: bool = False

    @property
    def blocking(self) -> bool:
        """Advisory remarks never block: they are shown to the moderator only."""
        return not self.advisory and self.severity in BLOCKING_SEVERITIES

    def as_dict(self) -> dict[str, object]:
        return {
            "criterion": self.criterion,
            "severity": self.severity,
            "problem": self.problem,
            "fix": self.fix,
            "advisory": self.advisory,
        }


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
    """One version of the body together with the verdict it earned."""

    round: int
    body: str
    verdict: ReviewVerdict | None = None
    ready: bool = False


def parse_json_object(answer: str) -> dict[str, object]:
    """Best-effort JSON object out of a model answer, bare or fenced in prose."""
    try:
        parsed = json.loads(answer)
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", answer)
        if not match:
            return {}
        try:
            parsed = json.loads(match.group(0))
        except json.JSONDecodeError:
            return {}
    return parsed if isinstance(parsed, dict) else {}


def _clamp_score(value: object) -> int | None:
    try:
        score = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return max(MIN_SCORE, min(MAX_SCORE, score))


def _normalize_severity(value: object) -> str:
    severity = str(value or "").strip().lower()
    return severity if severity in SEVERITIES else "minor"


def _normalize_criterion(value: object, known: frozenset[str]) -> str:
    criterion = str(value or "").strip().lower()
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
    payload = parse_json_object(answer or "")
    if not payload:
        return None

    known = frozenset(criterion.key for criterion in criteria)
    raw_verdict = str(payload.get("verdict", "")).strip().lower()

    scores: dict[str, int] = {}
    raw_scores = payload.get("scores")
    if isinstance(raw_scores, dict):
        for key, value in raw_scores.items():
            criterion = str(key).strip().lower()
            score = _clamp_score(value)
            if criterion in known and score is not None:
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
    rewriting the post.
    """
    payload = parse_json_object(answer or "")
    if not payload:
        return [], []

    issues: list[ReviewIssue] = []
    notes: list[str] = []

    raw_claims = payload.get("claims")
    if isinstance(raw_claims, list):
        for entry in raw_claims:
            if not isinstance(entry, dict):
                continue
            claim = str(entry.get("claim", "")).strip()
            if not claim:
                continue
            status = str(entry.get("status", "")).strip().lower()
            note = str(entry.get("note", "")).strip()
            if status in {"unsupported", "contradicted"}:
                problem = f"«{claim}» — {status}"
                if note:
                    problem = f"{problem}: {note}"
                issues.append(
                    ReviewIssue(
                        criterion="grounding",
                        severity="blocker",
                        problem=problem,
                        fix=(
                            "убери утверждение или замени формулировкой, которая "
                            "прямо следует из источников"
                        ),
                    )
                )
            elif status == "unverifiable":
                notes.append(f"не проверяется по источникам: «{claim}»")

    raw_notes = payload.get("advisory_notes")
    if isinstance(raw_notes, list):
        notes.extend(str(note).strip() for note in raw_notes if str(note).strip())

    return issues, notes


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


def deterministic_checks(body: str, *, min_chars: int, max_chars: int) -> list[str]:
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

    paragraphs = [block for block in re.split(r"\n{2,}", text.strip()) if block.strip()]
    checks.append(f"абзацев: {len(paragraphs)}")
    return checks


def _render_criteria(criteria: tuple[QualityCriterion, ...]) -> list[str]:
    return [
        f"- {criterion.key} ({criterion.title}): {criterion.rule}. "
        f"Блокер: {criterion.blocker}."
        for criterion in criteria
    ]


def _render_sources(sources: list[str]) -> list[str]:
    if not sources:
        return ["(источники не переданы — считай непроверяемым всё, что требует ссылки)"]
    return [f"{index}. {line}" for index, line in enumerate(sources, start=1)]


def build_editor_prompt(
    body: str,
    *,
    topic_label: str,
    sources: list[str],
    checks: list[str],
    criteria: tuple[QualityCriterion, ...],
    min_chars: int,
    max_chars: int,
    min_score: int,
    digest: bool = False,
) -> str:
    subject = "недельный дайджест" if digest else "аналитический пост"
    score_shape = ", ".join(f'"{criterion.key}": 1-5' for criterion in criteria)
    return "\n".join(
        [
            f"Оцени готовность материала к публикации. Это {subject}. Тема: {topic_label}.",
            f"Требуемый объём: {min_chars}–{max_chars} символов.",
            "",
            "Критерии (оценка от 1 до 5 по каждому):",
            *_render_criteria(criteria),
            "",
            "Автоматические проверки (считаны программой, они верны — не оспаривай их):",
            *[f"- {check}" for check in checks],
            "",
            "Источники, на которых материал обязан быть основан:",
            *_render_sources(sources),
            "",
            "Проверяемый текст:",
            body,
            "",
            "Формат ответа — только JSON:",
            '{"verdict": "approve" | "revise",',
            f' "scores": {{{score_shape}}},',
            ' "issues": [{"criterion": "<ключ критерия>", "severity": "blocker|major|minor",'
            ' "problem": "<что именно не так, с цитатой>", "fix": "<что сделать автору>"}],',
            ' "summary": "<одно предложение об общем состоянии материала>"}',
            "",
            f"Ставь verdict=approve только если ни по одному критерию оценка не ниже {min_score} "
            "и нет замечаний уровня blocker или major.",
        ]
    )


def build_fact_check_prompt(body: str, *, sources: list[str]) -> str:
    return "\n".join(
        [
            "Проверь проверяемые утверждения текста по источникам.",
            "",
            "Источники:",
            *_render_sources(sources),
            "",
            "Проверяемый текст:",
            body,
            "",
            "Формат ответа — только JSON:",
            '{"claims": [{"claim": "<утверждение из текста>",'
            ' "status": "supported|unsupported|contradicted|unverifiable",'
            ' "source": "<номер источника или пусто>", "note": "<пояснение>"}],',
            ' "advisory_notes": ["<сомнение по твоим собственным знаниям, которое источники'
            ' не подтверждают и не опровергают>"]}',
        ]
    )


def build_revision_prompt(
    body: str,
    *,
    topic_label: str,
    sources: list[str],
    issues: list[ReviewIssue],
    criteria: tuple[QualityCriterion, ...],
    min_chars: int,
    max_chars: int,
    digest: bool = False,
) -> str:
    subject = "недельный дайджест" if digest else "аналитический пост"
    actionable = [issue for issue in issues if not issue.advisory]
    issue_lines = [
        f"- [{issue.severity}] {issue.criterion}: {issue.problem}"
        + (f" → {issue.fix}" if issue.fix else "")
        for issue in actionable
    ] or ["- (замечаний нет, доведи текст до требований ниже)"]
    return "\n".join(
        [
            f"Выпусти исправленную версию материала. Это {subject}. Тема: {topic_label}.",
            "",
            "Замечания редактора, которые нужно устранить:",
            *issue_lines,
            "",
            "Требования, которые должны остаться выполненными:",
            *_render_criteria(criteria),
            f"- длина готового текста: от {min_chars} до {max_chars} символов (включая пробелы);",
            "- только обычный текст: без Markdown-маркеров **, __, # и обратных кавычек;",
            "- без URL и без мета-описаний процесса подготовки.",
            "",
            "Источники (единственный допустимый источник фактов):",
            *_render_sources(sources),
            "",
            "Текущая версия текста:",
            body,
            "",
            "Ответь только исправленным текстом статьи, без комментариев к правкам.",
        ]
    )
