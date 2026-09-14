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

# --------------------------------------------------------------------------
# Structure contract
# --------------------------------------------------------------------------
# One layout, quoted verbatim into the author prompt, the revision prompt and
# the editor prompt, measured by `analyze_structure()` and repaired by
# `normalize_structure()`. A weaker model (GigaChat in particular) ignores a
# prose description of "write it structured" but follows a literal skeleton it
# can copy, so the skeleton -- not an adjective -- is what the prompts carry.

# The closing block opens with this line, letter for letter. The console styles
# a standalone short line ending in a colon as a subheading, so this wording is
# also what makes the block render as one.
CONCLUSION_HEADING = "Что это значит для индустрии:"
CONCLUSION_HEADING_EN = "What this means for the industry:"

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

_STRUCTURE = QualityCriterion(
    key="structure",
    title="Структура",
    rule=(
        "заголовок отдельной первой строкой в формате «рубрика: название» "
        "(для дайджеста «Недельный дайджест: название»), где рубрика названа один "
        "раз, а после двоеточия стоит факт или вопрос; вводный абзац; "
        f"{MIN_SEMANTIC_BLOCKS}–{MAX_SEMANTIC_BLOCKS} смысловых блока, у каждого "
        "подзаголовок отдельной строкой с двоеточием и следующий за ним абзац; "
        f"финальный блок, открывающийся строкой «{CONCLUSION_HEADING}»; "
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
        "источников»), нет нумерации источников; префикс названия рубрики или "
        "«Недельный дайджест:» в первой строке — обязательная часть заголовка, "
        "а не мета-описание"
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

_MESSENGER_SPECIFICITY = QualityCriterion(
    key="specificity",
    title="Конкретность",
    rule=(
        "названы компании, продукты, цифры; каждый тезис сообщает то, чего "
        "читатель не знал, без подводок и повторов"
    ),
    blocker="текст состоит из общих утверждений вроде «ИИ меняет отрасль»",
)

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


def criteria_for(*, digest: bool) -> tuple[QualityCriterion, ...]:
    """Rubric for a daily post or for the weekly digest.

    The two differ only in the second axis: a post is judged against the day's
    topic, a digest against the coherence of the week it summarises.
    """
    return DIGEST_QUALITY_CRITERIA if digest else QUALITY_CRITERIA


def render_structure_template(*, digest: bool = False) -> list[str]:
    """The required layout, written out as a skeleton the model can copy.

    Returned as prompt lines rather than one string so every builder can splice
    it into its own list. The author, the reviser and the editor all receive
    this exact text: when they disagree about "structured", they disagree about
    a skeleton with measurable parts instead of about a word.
    """
    # The wording stays neutral: these same lines are read by the author, who
    # has to reproduce the skeleton, and by the editor, who has to check a body
    # against it.
    subject = "дайджеста" if digest else "поста"
    lead = "сквозной тезис недели" if digest else "главный факт или вопрос дня"
    block_topic = (
        "повторяющийся сюжет недели"
        if digest
        else "конкретная практика, решение или событие"
    )
    headline = (
        "Недельный дайджест: <название, выведенное из текстов постов недели>"
        if digest
        else "<Название рубрики>: <заголовок поста>"
    )
    headline_rule = (
        "заголовок — первая строка вида «Недельный дайджест: <название>», "
        f"до {HEADLINE_MAX_CHARS} символов, без точки в конце; не копируй слово "
        "«Заголовок»;"
        if digest
        else "заголовок — первая строка вида «<Название рубрики>: <заголовок поста>», "
        f"до {HEADLINE_MAX_CHARS} символов, без точки в конце; название рубрики "
        "копируй дословно, не пиши слова «Тема дня» и «Заголовок»; название рубрики "
        "стоит в заголовке ровно один раз — после двоеточия новый факт или вопрос, "
        "а не повтор рубрики и не другая рубрика перед ней;"
    )
    return [
        f"Обязательная разметка {subject} — блоки строго в этом порядке, каждый "
        "отделён от соседнего пустой строкой:",
        "",
        headline,
        "",
        "<Вводный абзац>",
        "",
        "<Подзаголовок первого блока>:",
        "",
        "<Абзац первого блока>",
        "",
        "<Подзаголовок второго блока>:",
        "",
        "<Абзац второго блока>",
        "",
        CONCLUSION_HEADING,
        "",
        "<Абзац с выводом>",
        "",
        "Правила разметки:",
        f"- {headline_rule}",
        f"- вводный абзац — 2–3 предложения, первое из них даёт {lead};",
        f"- смысловых блоков {MIN_SEMANTIC_BLOCKS}–{MAX_SEMANTIC_BLOCKS}, в каждом — "
        f"{block_topic};",
        f"- подзаголовок блока — ОТДЕЛЬНАЯ строка до {SUBHEADING_MAX_CHARS} символов, "
        "заканчивается двоеточием; текст блока начинается со следующего абзаца, "
        "а не в одной строке с подзаголовком;",
        f"- последний блок открывается строкой «{CONCLUSION_HEADING}» слово в слово;",
        "- между всеми блоками — пустая строка; сплошное полотно текста недопустимо;",
        f"- абзац — 2–4 предложения, не длиннее {PARAGRAPH_MAX_CHARS} символов;",
        "- никаких маркированных и нумерованных списков, никаких Markdown-маркеров "
        "(**, __, #, обратные кавычки) и никаких URL.",
    ]


EDITOR_SYSTEM_PROMPT = (
    "Ты требовательный выпускающий редактор AI-издания. Тебе присылают готовый "
    "текст, и ты решаешь, можно ли его публиковать. Ты не переписываешь текст: "
    "ты ставишь оценку по каждому критерию и формулируешь замечания так, чтобы "
    "автор мог их исправить за один заход. Замечание без конкретной цитаты и "
    "без предложенного исправления бесполезно. Не придирайся к стилю ради "
    "придирки: если материал готов, так и скажи. "
    "Вёрстку проверяй так же строго, как факты: читатель видит текст блоками, "
    "поэтому отсутствие заголовка отдельной строкой, подзаголовок, склеенный с "
    "абзацем, пропущенный финальный блок с выводом или сплошное полотно без "
    "пустых строк — это замечание уровня blocker по критерию structure, даже "
    "если содержание безупречно. "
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

MODERATOR_REVISION_SYSTEM_PROMPT = (
    "Ты автор аналитического материала AI-издания. Редакция прислала тебе "
    "рекомендации по улучшению уже готового текста. Выпусти новую версию, "
    "которая выполняет каждую рекомендацию, сохраняя всё, что рекомендации не "
    "затрагивают. Рекомендация — это указание, а не тема для обсуждения: если "
    "выполнить её нельзя без выдуманных фактов, оставь этот фрагмент как есть, "
    "но не придумывай данные. "
    "Новая версия обязана быть свёрстана по разметке из задания: заголовок "
    "отдельной строкой, вводный абзац, блоки с подзаголовками на отдельных "
    f"строках и финальный блок «{CONCLUSION_HEADING}», между блоками — пустая "
    "строка. "
    "Не отвечай редакции и не комментируй правки. "
    "Отвечай только готовым текстом статьи."
)

REVISION_SYSTEM_PROMPT = (
    "Ты автор аналитического материала AI-издания. Редактор вернул твой текст со "
    "списком замечаний. Выпусти исправленную версию: устрани каждое замечание, "
    "сохрани всё, что было хорошо, и не переписывай материал с нуля. "
    "Не выдумывай новых фактов — работай только с переданными источниками. "
    "Исправленная версия обязана быть свёрстана по разметке из задания: "
    "заголовок отдельной строкой, вводный абзац, блоки с подзаголовками на "
    f"отдельных строках и финальный блок «{CONCLUSION_HEADING}», между блоками — "
    "пустая строка. "
    "Не отвечай редактору и не комментируй правки. "
    "Отвечай только готовым текстом статьи."
)

MESSENGER_EDITOR_SYSTEM_PROMPT = (
    "Ты требовательный выпускающий редактор канала об искусственном интеллекте "
    "в мессенджере (Telegram и MAX получают один и тот же пост). Тебе присылают "
    "короткую версию готового материала с сайта, и ты решаешь, можно ли её "
    "публиковать в канале. Ты не переписываешь текст: ты ставишь оценку по "
    "каждому критерию и формулируешь замечания так, чтобы автор мог их "
    "исправить за один заход. Замечание без конкретной цитаты и без "
    "предложенного исправления бесполезно. Не придирайся к стилю ради "
    "придирки: если материал готов, так и скажи. "
    "Вёрстку проверяй так же строго, как факты: нет заголовка отдельной "
    "строкой, тезисы склеены без пустой строки, тезис без эмодзи в начале или "
    "их не три–пять — это замечание уровня blocker по критерию structure. "
    "Отвечай только JSON без пояснений и без Markdown."
)

MESSENGER_REVISION_SYSTEM_PROMPT = (
    "Ты автор короткой версии поста для канала об искусственном интеллекте "
    "(Telegram и MAX получают один и тот же текст). Редактор вернул твой текст "
    "со списком замечаний. Выпусти исправленную версию: устрани каждое "
    "замечание, сохрани факты и вывод, не переписывай материал с нуля. "
    "Не выдумывай новых фактов — работай только с каноническим текстом с сайта. "
    "Исправленная версия: заголовок первой строкой, затем три–пять тезисов, "
    "каждый с новой строки с эмодзи и пробела в начале, между тезисами ровно "
    "одна пустая строка. Без Markdown, без URL, без списка источников. "
    "Не отвечай редактору и не комментируй правки. "
    "Ответь только текстом поста."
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


def _normalize_block(block: str, *, preserve_capital_headline: bool = False) -> list[str]:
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
            if (
                preserve_capital_headline
                and remainder[:1].isupper()
            ):
                sentences.append(line)
                preserve_capital_headline = False
                continue
            flush()
            result.append(heading)
            sentences.append(remainder)
            preserve_capital_headline = False
            continue
        sentences.append(line)
        preserve_capital_headline = False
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
        # glued-subheading regex. Keep the first block intact when the remainder
        # starts with a capital — that is a title, not a paragraph glued to a
        # subheading (those continue in lowercase).
        blocks.extend(
            _normalize_block(raw_block, preserve_capital_headline=index == 0)
        )
    return "\n\n".join(blocks)


def structure_checks(body: str) -> list[str]:
    """Layout facts for the editor prompt, phrased as verdicts it must not re-derive."""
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
        checks.append(f"финального блока «{CONCLUSION_HEADING}» НЕТ")
    elif report.conclusion_index < len(report.blocks) - 1:
        checks.append(f"финальный блок «{CONCLUSION_HEADING}» есть")
    else:
        checks.append(
            f"строка «{CONCLUSION_HEADING}» есть, но за ней НЕТ абзаца с выводом"
        )

    if report.longest_paragraph > PARAGRAPH_MAX_CHARS:
        checks.append(
            f"самый длинный абзац: {report.longest_paragraph} символов — ПОЛОТНО, "
            f"максимум {PARAGRAPH_MAX_CHARS}; его нужно разбить на блоки"
        )
    else:
        checks.append(f"самый длинный абзац: {report.longest_paragraph} символов")
    return checks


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

    checks.append(f"блоков (разделённых пустой строкой): {len(split_blocks(text))}")
    checks.extend(structure_checks(text))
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


def render_moderator_notes(notes: str | None, *, binding: bool) -> list[str]:
    """The moderator block for a prompt, or nothing when there is no note.

    `binding` distinguishes the two readers. The author is told to carry the
    recommendations out; the editor is told to check that they were, which is
    what stops a round from approving a text that quietly ignored them.
    """

    normalized = normalize_moderator_notes(notes)
    if not normalized:
        return []
    heading = (
        "Рекомендации модератора, обязательные к выполнению:"
        if binding
        else "Рекомендации модератора (проверь, что текст их выполняет; "
        "невыполненная рекомендация — замечание уровня major):"
    )
    return ["", heading, *[f"- {line}" for line in normalized.splitlines()]]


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
    moderator_notes: str | None = None,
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
            *render_structure_template(digest=digest),
            "",
            "Автоматические проверки (считаны программой, они верны — не оспаривай их):",
            *[f"- {check}" for check in checks],
            "",
            "Источники, на которых материал обязан быть основан:",
            *_render_sources(sources),
            *render_moderator_notes(moderator_notes, binding=False),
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
    moderator_notes: str | None = None,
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
            "- без мета-описаний процесса подготовки.",
            "",
            *render_structure_template(digest=digest),
            "",
            "Источники (единственный допустимый источник фактов):",
            *_render_sources(sources),
            *render_moderator_notes(moderator_notes, binding=True),
            "",
            "Текущая версия текста:",
            body,
            "",
            "Ответь только исправленным текстом статьи, без комментариев к правкам.",
        ]
    )


def build_moderator_revision_prompt(
    body: str,
    *,
    topic_label: str,
    sources: list[str],
    notes: str,
    criteria: tuple[QualityCriterion, ...],
    min_chars: int,
    max_chars: int,
    digest: bool = False,
) -> str:
    """The author's first pass, driven by the moderator instead of the editor.

    `build_revision_prompt` answers an editor's list of defects; this one answers
    a human's list of wishes, which is a different task: there is nothing wrong
    with the text yet, and the author must not treat the absence of defects as
    permission to leave it alone. Sharing one builder would have meant faking a
    `ReviewIssue` per recommendation and losing the distinction in the process.
    """

    subject = "недельный дайджест" if digest else "аналитический пост"
    normalized = normalize_moderator_notes(notes)
    return "\n".join(
        [
            f"Улучши материал по рекомендациям редакции. Это {subject}. Тема: {topic_label}.",
            "",
            "Рекомендации, каждая из которых должна быть выполнена:",
            *[f"- {line}" for line in normalized.splitlines()],
            "",
            "Требования, которые должны остаться выполненными:",
            *_render_criteria(criteria),
            f"- длина готового текста: от {min_chars} до {max_chars} символов (включая пробелы);",
            "- без мета-описаний процесса подготовки.",
            "",
            *render_structure_template(digest=digest),
            "",
            "Источники (единственный допустимый источник фактов):",
            *_render_sources(sources),
            "",
            "Текущая версия текста:",
            body,
            "",
            "Ответь только улучшенным текстом статьи, без комментариев к правкам.",
        ]
    )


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


def render_messenger_structure_template() -> list[str]:
    """Skeleton the author, reviser and editor copy for a channel post."""

    return [
        "Обязательная разметка короткой версии — строго в этом порядке:",
        "",
        "<Название рубрики>: <факт или вопрос>",
        "",
        "🚀 Первый тезис. Одно-два предложения.",
        "",
        "📊 Второй тезис. Одно-два предложения.",
        "",
        "💡 Третий тезис. Одно-два предложения.",
        "",
        "Правила разметки:",
        "- заголовок — первая строка, без точки в конце;",
        f"- тезисов {MESSENGER_MIN_THESES}–{MESSENGER_MAX_THESES};",
        "- каждый тезис с новой строки, начинается с одного эмодзи и пробела;",
        "- между заголовком и первым тезисом и между тезисами — ровно одна пустая строка;",
        "- никаких URL, списка источников, Markdown-маркеров и нумерации.",
    ]


def build_messenger_editor_prompt(
    body: str,
    *,
    topic_label: str,
    canonical: str,
    checks: list[str],
    limit_chars: int,
    min_score: int,
) -> str:
    score_shape = ", ".join(
        f'"{criterion.key}": 1-5' for criterion in MESSENGER_QUALITY_CRITERIA
    )
    return "\n".join(
        [
            "Оцени готовность короткой версии к публикации в канале "
            f"(Telegram и MAX). Тема: {topic_label}.",
            f"Жёсткий лимит: не больше {limit_chars} символов, включая пробелы и переводы строк.",
            "",
            "Критерии (оценка от 1 до 5 по каждому):",
            *_render_criteria(MESSENGER_QUALITY_CRITERIA),
            "",
            *render_messenger_structure_template(),
            "",
            "Автоматические проверки (считаны программой, они верны — не оспаривай их):",
            *[f"- {check}" for check in checks],
            "",
            "Канонический текст с сайта — единственный допустимый источник фактов:",
            canonical or "(канон не передан — считай непроверяемым всё, что требует опоры)",
            "",
            "Проверяемый текст:",
            body,
            "",
            "Формат ответа — только JSON:",
            '{"verdict": "approve" | "revise",',
            f' "scores": {{{score_shape}}},',
            ' "issues": [{"criterion": "<ключ критерия>", "severity": "blocker|major|minor",'
            ' "problem": "<что именно не так, с цитатой>", "fix": "<что сделать автору>"}],',
            ' "summary": "<одно предложение об общем состоянии короткой версии>"}',
            "",
            f"Ставь verdict=approve только если ни по одному критерию оценка не ниже {min_score} "
            "и нет замечаний уровня blocker или major.",
        ]
    )


def build_messenger_revision_prompt(
    body: str,
    *,
    topic_label: str,
    canonical: str,
    issues: list[ReviewIssue],
    limit_chars: int,
) -> str:
    actionable = [issue for issue in issues if not issue.advisory]
    issue_lines = [
        f"- [{issue.severity}] {issue.criterion}: {issue.problem}"
        + (f" → {issue.fix}" if issue.fix else "")
        for issue in actionable
    ] or ["- (замечаний нет, доведи текст до требований ниже)"]
    return "\n".join(
        [
            f"Выпусти исправленную короткую версию для канала. Тема: {topic_label}.",
            f"Весь ответ должен уместиться в {limit_chars} знаков.",
            "",
            "Замечания редактора, которые нужно устранить:",
            *issue_lines,
            "",
            "Требования, которые должны остаться выполненными:",
            *_render_criteria(MESSENGER_QUALITY_CRITERIA),
            "",
            *render_messenger_structure_template(),
            "",
            "Канонический текст с сайта (единственный допустимый источник фактов):",
            canonical or "(канон не передан)",
            "",
            "Текущая версия текста:",
            body,
            "",
            "Ответь только исправленным текстом поста, без комментариев к правкам.",
        ]
    )

