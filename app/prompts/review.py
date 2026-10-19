"""The editorial review: the editor, the fact-checker and the author's revisions.

The rubric these prompts quote, and the parsers that read the answers back,
stay in `app/editorial_review.py`: a criterion's key is what the parser, the
scores and the readiness rule share, and its wording is rendered here.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.edition import AI_EDITION, Edition
from app.editorial_review import (
    QualityCriterion,
    ReviewIssue,
    normalize_moderator_notes,
)
from app.prompts.knowledge import render_knowledge_context
from app.prompts.layout import render_block_budget, render_structure_template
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
        "Если в задании есть замечания прошлого раунда или нарушения, найденные фактчекером, "
        "всё равно перечитай текст целиком по всем критериям: прошлые замечания — "
        "дополнительная проверка, а не единственная; по каждому из них скажи, исправлено ли оно. "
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
        "Проверяй каждую версию текста заново и целиком: сомнения редактора и нарушения "
        "прошлой версии — подсказки, где искать, а не доказательства; подтверждает "
        "утверждение только источник, и его номер ты указываешь в поле source. "
        "Не больше 20 утверждений; в первую очередь — числа, даты, названия компаний и "
        "продуктов, цитаты и заявления о запусках и результатах. "
        "Общее пояснение того, как устроена технология или что значит термин, — без цифр, дат, "
        "цитат, названий компаний, продуктов и имён — помечай background: источника оно не требует. "
        "Всё конкретное проверяй только по источникам. "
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
        "Утверждения, которые фактчекер подтвердил, сохрани по смыслу; утверждения, "
        "которые источники не подтверждают, убери или смягчи до того, что из них прямо "
        "следует; новых цифр, дат, имён и названий сверх источников не добавляй. "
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


def render_issue_line(issue: ReviewIssue) -> str:
    """One issue as the next agent reads it: its id, severity, criterion, problem, fix."""
    marker = f"[{issue.id}] " if issue.id else ""
    line = f"- {marker}[{issue.severity}] {issue.criterion}: {issue.problem}"
    return f"{line} → {issue.fix}" if issue.fix else line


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
    previous_issues: Sequence[ReviewIssue] = (),
    previous_fact_check: Sequence[str] = (),
    paragraphs_per_block: int = 1,
) -> str:
    """The editor's prompt; a later round also carries what the last round handed on.

    `previous_issues` are the issues the author was asked to fix, with their
    ids: the editor reports on each of them in `resolved_issues`.
    `previous_fact_check` are the claims the fact-checker found unsupported in
    the previous version, so the editor sees whether they are gone.
    """
    subject = "недельный дайджест" if digest else "аналитический пост"
    score_shape = ", ".join(f'"{criterion.key}": 1-5' for criterion in criteria)
    history: list[str] = []
    if previous_issues:
        history += [
            "",
            "Замечания прошлого раунда, которые автор должен был исправить "
            "(по каждому укажи в resolved_issues, исправлено ли оно):",
            *[render_issue_line(issue) for issue in previous_issues],
        ]
    if previous_fact_check:
        history += [
            "",
            "Утверждения прошлой версии, которые фактчекер не нашёл в источниках "
            "(проверь, что в тексте их больше нет):",
            *[f"- «{claim}»" for claim in previous_fact_check],
        ]
    resolution_shape = (
        [' "resolved_issues": [{"id": "<id замечания прошлого раунда>", "resolved": true}],']
        if previous_issues
        else []
    )
    return "\n".join(
        [
            f"Оцени готовность материала к публикации. Это {subject}. Тема: {topic_label}.",
            f"Объём {min_chars}–{max_chars} символов задан владельцем. Длину текста меряет программа "
            "(см. автоматические проверки) и сама передаст автору, сколько добавить или убрать: "
            "замечаний о длине не пиши и оценку format за длину не снижай.",
            "",
            "Критерии (оценка от 1 до 5 по каждому):",
            *render_criteria(criteria),
            "",
            *render_structure_template(digest=digest, edition=edition, paragraphs_per_block=paragraphs_per_block),
            "",
            "Автоматические проверки (считаны программой, они верны — не оспаривай их):",
            *[f"- {check}" for check in checks],
            "",
            "Источники, на которых материал обязан быть основан:",
            *render_sources(sources),
            *render_moderator_notes(moderator_notes, binding=False),
            *history,
            "",
            "Проверяемый текст:",
            body,
            "",
            "Формат ответа — только JSON:",
            '{"verdict": "approve" | "revise",',
            f' "scores": {{{score_shape}}},',
            ' "issues": [{"criterion": "<ключ критерия>", "severity": "blocker|major|minor",'
            ' "problem": "<что именно не так, с цитатой>", "fix": "<что сделать автору>"}],',
            *resolution_shape,
            ' "summary": "<одно предложение об общем состоянии материала>"}',
            "",
            f"Ставь verdict=approve только если ни по одному критерию оценка не ниже {min_score} "
            "и нет замечаний уровня blocker или major.",
        ]
    )


def build_fact_check_prompt(
    body: str,
    *,
    sources: list[str],
    editor_issues: Sequence[ReviewIssue] = (),
    previous_blockers: Sequence[str] = (),
    background: Sequence[str] = (),
) -> str:
    """The fact-checker's prompt; the editor's doubts and the last violations are hints.

    `editor_issues` are the editor's grounding remarks on this very version;
    `previous_blockers` are the claims the previous version was refused for.
    Neither is evidence -- the prompt says so -- they only point at what to
    look at first.
    """
    hints: list[str] = []
    if editor_issues:
        hints += [
            "",
            "Сомнения редактора в опоре на источники (подсказка, где искать, а не доказательство):",
            *[render_issue_line(issue) for issue in editor_issues],
        ]
    if previous_blockers:
        hints += [
            "",
            "Утверждения прошлой версии, которых не было в источниках (проверь, исправлены ли):",
            *[f"- «{claim}»" for claim in previous_blockers],
        ]
    return "\n".join(
        [
            "Проверь проверяемые утверждения текста по источникам.",
            "",
            "Источники:",
            *render_sources(sources),
            *hints,
            *render_knowledge_context(background, reader="fact_check"),
            "",
            "Проверяемый текст:",
            body,
            "",
            "Формат ответа — только JSON:",
            '{"claims": [{"claim": "<утверждение из текста>",'
            ' "status": "supported|unsupported|contradicted|unverifiable|background",'
            ' "source": "<номер подтверждающего источника или пусто>", "note": "<пояснение>"}],',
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
    verified_claims: Sequence[str] = (),
    unverifiable_claims: Sequence[str] = (),
    paragraphs_per_block: int = 1,
    knowledge_context: Sequence[str] = (),
) -> str:
    """The author's revision: the editor's and the fact-checker's output as its input.

    `issues` carry the editor's remarks, the fact-checker's blocking claims and
    Python's measured blockers, each with its id. `verified_claims` are what
    the fact-checker confirmed -- the author keeps them -- and
    `unverifiable_claims` what the sources neither confirm nor refute.
    """
    subject = "недельный дайджест" if digest else "аналитический пост"
    actionable = [issue for issue in issues if not issue.advisory]
    issue_lines = [render_issue_line(issue) for issue in actionable] or [
        "- (замечаний нет, доведи текст до требований ниже)"
    ]
    ledger: list[str] = []
    if verified_claims:
        ledger += [
            "",
            "Утверждения, которые фактчекер подтвердил источниками (сохрани их смысл):",
            *[f"- «{claim}»" for claim in verified_claims],
        ]
    if unverifiable_claims:
        ledger += [
            "",
            "Утверждения, которые источники не подтверждают и не опровергают "
            "(смягчи до того, что из источников прямо следует, или убери):",
            *[f"- «{claim}»" for claim in unverifiable_claims],
        ]
    return "\n".join(
        [
            f"Выпусти исправленную версию материала. Это {subject}. Тема: {topic_label}.",
            "",
            "Замечания редактора и фактчекера, которые нужно устранить:",
            *issue_lines,
            *ledger,
            "",
            "Требования, которые должны остаться выполненными:",
            *render_criteria(criteria),
            f"- длина готового текста: от {min_chars} до {max_chars} символов (включая пробелы);",
            render_block_budget(min_chars, max_chars),
            "- без мета-описаний процесса подготовки.",
            "",
            *render_structure_template(digest=digest, edition=edition, paragraphs_per_block=paragraphs_per_block),
            "",
            "Источники (единственный допустимый источник фактов):",
            *render_sources(sources),
            *render_knowledge_context(knowledge_context, reader="author"),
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
    paragraphs_per_block: int = 1,
    knowledge_context: Sequence[str] = (),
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
            render_block_budget(min_chars, max_chars),
            "- без мета-описаний процесса подготовки.",
            "",
            *render_structure_template(digest=digest, edition=edition, paragraphs_per_block=paragraphs_per_block),
            "",
            "Источники (единственный допустимый источник фактов):",
            *render_sources(sources),
            *render_knowledge_context(knowledge_context, reader="author"),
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
        # Asked for only when the prompt lists the previous round's issues.
        "resolved_issues": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["id", "resolved"],
                "properties": {"id": {"type": "string"}, "resolved": {"type": "boolean"}},
            },
        },
    },
}

def editor_verdict_schema(criteria: tuple[QualityCriterion, ...]) -> dict[str, Any]:
    """`EDITOR_VERDICT_SCHEMA` with a score per criterion of this rubric, every one required.

    What the provider is given in JSON mode (`structured-answers-v1`). The
    catalogue's schema leaves `scores` open because the rubric differs by
    material; a strict schema with an open object lets the model return no
    score at all, and a missing score is not counted against readiness.
    """
    keys = [criterion.key for criterion in criteria]
    score = {"type": "integer", "minimum": 1, "maximum": 5}
    properties = dict(EDITOR_VERDICT_SCHEMA["properties"])
    properties["scores"] = {
        "type": "object",
        "properties": {key: dict(score) for key in keys},
        "required": keys,
    }
    return {**EDITOR_VERDICT_SCHEMA, "properties": properties}


# The answer `parse_fact_check_result` (`app/editorial_chain.py`) reads.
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
                    "status": {"enum": ["supported", "unsupported", "contradicted", "unverifiable", "background"]},
                    "source": {"type": ["integer", "string"]},
                    "note": {"type": "string"},
                },
            },
        },
        "advisory_notes": {"type": "array", "items": {"type": "string"}},
    },
}

EDITORIAL_REVIEW = PromptSpec(
    name="editorial_review",
    version=7,
    system=editor_system,
    build_user=build_editor_prompt,
    schema=EDITOR_VERDICT_SCHEMA,
)

# One fact-checker for the site post and for the messenger version: the
# sources differ, the prompt does not.
FACT_CHECK = PromptSpec(
    name="fact_check",
    version=4,
    system=fact_check_system,
    build_user=build_fact_check_prompt,
    schema=FACT_CHECK_SCHEMA,
)

EDITORIAL_REVISION = PromptSpec(
    name="editorial_revision",
    version=8,
    system=revision_system,
    build_user=build_revision_prompt,
)

MODERATOR_REVISION = PromptSpec(
    name="moderator_revision",
    version=7,
    system=moderator_revision_system,
    build_user=build_moderator_revision_prompt,
)
