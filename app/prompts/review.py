"""The editorial review: the editor, the fact-checker and the author's revisions.

The rubric these prompts quote, and the parsers that read the answers back,
stay in `app/editorial_review.py`: a criterion's key is what the parser, the
scores and the readiness rule share, and its wording is rendered here.
"""

from __future__ import annotations

from typing import Any

from app.edition import AI_EDITION, Edition
from app.editorial_review import (
    QualityCriterion,
    ReviewIssue,
    normalize_moderator_notes,
)
from app.prompts.layout import render_structure_template
from app.prompts.sources import SOURCES_ARE_DATA_RU, fenced_lines
from app.prompts.spec import PromptSpec


def editor_system(edition: Edition = AI_EDITION) -> str:
    return (
        f"Ты требовательный выпускающий редактор {edition.outlet_ru}. Тебе присылают готовый "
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
        f"{SOURCES_ARE_DATA_RU} "
        "Отвечай только JSON без пояснений и без Markdown."
    )


def fact_check_system(edition: Edition = AI_EDITION) -> str:
    return (
        f"Ты фактчекер {edition.outlet_ru}. Тебе даны готовый текст и полный список "
        "источников, на которых он должен быть основан. Твоя работа — вытащить из "
        "текста проверяемые утверждения (числа, даты, названия компаний и "
        "продуктов, заявления о запусках и результатах) и для каждого указать, "
        "подтверждается ли оно источниками. "
        "Утверждение, которого нет в источниках, помечай как unsupported, даже если "
        "оно похоже на правду. Если по собственным знаниям ты считаешь утверждение "
        "сомнительным, но источники этого не показывают, пиши это в advisory_notes: "
        "такие заметки не блокируют публикацию, их читает человек. "
        f"{SOURCES_ARE_DATA_RU} "
        "Отвечай только JSON без пояснений и без Markdown."
    )


def moderator_revision_system(edition: Edition = AI_EDITION) -> str:
    return (
        f"Ты автор аналитического материала {edition.outlet_ru}. Редакция прислала тебе "
        "рекомендации по улучшению уже готового текста. Выпусти новую версию, "
        "которая выполняет каждую рекомендацию, сохраняя всё, что рекомендации не "
        "затрагивают. Рекомендация — это указание, а не тема для обсуждения: если "
        "выполнить её нельзя без выдуманных фактов, оставь этот фрагмент как есть, "
        "но не придумывай данные. "
        "Новая версия обязана быть свёрстана по разметке из задания: заголовок "
        "отдельной строкой, вводный абзац, блоки с подзаголовками на отдельных "
        f"строках и финальный блок «{edition.conclusion_ru}», между блоками — пустая "
        "строка. "
        f"{SOURCES_ARE_DATA_RU} "
        "Не отвечай редакции и не комментируй правки. "
        "Отвечай только готовым текстом статьи."
    )


def revision_system(edition: Edition = AI_EDITION) -> str:
    return (
        f"Ты автор аналитического материала {edition.outlet_ru}. Редактор вернул твой текст со "
        "списком замечаний. Выпусти исправленную версию: устрани каждое замечание, "
        "сохрани всё, что было хорошо, и не переписывай материал с нуля. "
        "Не выдумывай новых фактов — работай только с переданными источниками. "
        "Исправленная версия обязана быть свёрстана по разметке из задания: "
        "заголовок отдельной строкой, вводный абзац, блоки с подзаголовками на "
        f"отдельных строках и финальный блок «{edition.conclusion_ru}», между блоками — "
        "пустая строка. "
        f"{SOURCES_ARE_DATA_RU} "
        "Не отвечай редактору и не комментируй правки. "
        "Отвечай только готовым текстом статьи."
    )


# The administrator's texts: the AI edition.
EDITOR_SYSTEM_PROMPT = editor_system()
FACT_CHECK_SYSTEM_PROMPT = fact_check_system()
MODERATOR_REVISION_SYSTEM_PROMPT = moderator_revision_system()
REVISION_SYSTEM_PROMPT = revision_system()


def render_criteria(criteria: tuple[QualityCriterion, ...]) -> list[str]:
    return [
        f"- {criterion.key} ({criterion.title}): {criterion.rule}. "
        f"Блокер: {criterion.blocker}."
        for criterion in criteria
    ]


def render_sources(sources: list[str]) -> list[str]:
    """The numbered source lines, fenced as data (`app/prompts/sources.py`)."""
    if not sources:
        return ["(источники не переданы — считай непроверяемым всё, что требует ссылки)"]
    return fenced_lines([f"{index}. {line}" for index, line in enumerate(sources, start=1)])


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
    edition: Edition = AI_EDITION,
) -> str:
    subject = "недельный дайджест" if digest else "аналитический пост"
    score_shape = ", ".join(f'"{criterion.key}": 1-5' for criterion in criteria)
    return "\n".join(
        [
            f"Оцени готовность материала к публикации. Это {subject}. Тема: {topic_label}.",
            f"Требуемый объём: {min_chars}–{max_chars} символов.",
            "",
            "Критерии (оценка от 1 до 5 по каждому):",
            *render_criteria(criteria),
            "",
            *render_structure_template(digest=digest, edition=edition),
            "",
            "Автоматические проверки (считаны программой, они верны — не оспаривай их):",
            *[f"- {check}" for check in checks],
            "",
            "Источники, на которых материал обязан быть основан:",
            *render_sources(sources),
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
            *render_sources(sources),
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
    edition: Edition = AI_EDITION,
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
            *render_criteria(criteria),
            f"- длина готового текста: от {min_chars} до {max_chars} символов (включая пробелы);",
            "- без мета-описаний процесса подготовки.",
            "",
            *render_structure_template(digest=digest, edition=edition),
            "",
            "Источники (единственный допустимый источник фактов):",
            *render_sources(sources),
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
    edition: Edition = AI_EDITION,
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
            *render_criteria(criteria),
            f"- длина готового текста: от {min_chars} до {max_chars} символов (включая пробелы);",
            "- без мета-описаний процесса подготовки.",
            "",
            *render_structure_template(digest=digest, edition=edition),
            "",
            "Источники (единственный допустимый источник фактов):",
            *render_sources(sources),
            "",
            "Текущая версия текста:",
            body,
            "",
            "Ответь только улучшенным текстом статьи, без комментариев к правкам.",
        ]
    )


# The answer `parse_review` (`app/editorial_review.py`) reads: a verdict, a
# score per criterion key, the issues. The messenger editor answers the same.
EDITOR_VERDICT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["verdict", "scores", "issues", "summary"],
    "properties": {
        "verdict": {"enum": ["approve", "revise"]},
        "scores": {
            "type": "object",
            "additionalProperties": {"type": "integer", "minimum": 1, "maximum": 5},
        },
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["criterion", "severity", "problem"],
                "properties": {
                    "criterion": {"type": "string"},
                    "severity": {"enum": ["blocker", "major", "minor"]},
                    "problem": {"type": "string"},
                    "fix": {"type": "string"},
                },
            },
        },
        "summary": {"type": "string"},
    },
}

# The answer `parse_fact_check` (`app/editorial_review.py`) reads.
FACT_CHECK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["claims", "advisory_notes"],
    "properties": {
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["claim", "status"],
                "properties": {
                    "claim": {"type": "string"},
                    "status": {"enum": ["supported", "unsupported", "contradicted", "unverifiable"]},
                    "source": {"type": "string"},
                    "note": {"type": "string"},
                },
            },
        },
        "advisory_notes": {"type": "array", "items": {"type": "string"}},
    },
}

EDITORIAL_REVIEW = PromptSpec(
    name="editorial_review",
    version=2,
    system=editor_system,
    build_user=build_editor_prompt,
    schema=EDITOR_VERDICT_SCHEMA,
)

# One fact-checker for the site post and for the messenger version: the
# sources differ, the prompt does not.
FACT_CHECK = PromptSpec(
    name="fact_check",
    version=2,
    system=fact_check_system,
    build_user=build_fact_check_prompt,
    schema=FACT_CHECK_SCHEMA,
)

EDITORIAL_REVISION = PromptSpec(
    name="editorial_revision",
    version=2,
    system=revision_system,
    build_user=build_revision_prompt,
)

MODERATOR_REVISION = PromptSpec(
    name="moderator_revision",
    version=2,
    system=moderator_revision_system,
    build_user=build_moderator_revision_prompt,
)
