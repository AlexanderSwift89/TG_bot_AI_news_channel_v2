"""The channel versions: the messengers and Dzen, and the messenger's editorial loop."""

from __future__ import annotations

from collections.abc import Sequence

from app.edition import AI_EDITION, Edition
from app.editorial_review import MESSENGER_QUALITY_CRITERIA, QualityCriterion, ReviewIssue
from app.prompts.layout import render_messenger_structure_template
from app.prompts.review import EDITOR_VERDICT_SCHEMA, render_criteria, render_issue_line
from app.prompts.spec import PromptSpec


# Adaptation for a publication surface. Not a translation and not a rewrite:
# the facts, the conclusion and the voice stay, the shape changes to fit
# somewhere the canonical post does not. The messengers -- Telegram and MAX
# -- share one prompt because they share one post: a headline, a few
# emoji-led theses and a link to the site, inside 700 characters. The
# source list is not the model's concern; the service adds only the site
# link, and the titles stay on the site. A rubric's name is text a moderator
# typed and may hold braces: the parts are composed, never `str.format`-ted.
def messenger_adapt_system(*, limit: int, edition: Edition = AI_EDITION) -> str:
    return (
        f"Ты — автор короткой версии поста для {edition.channel_ru} "
        "(Telegram и MAX получают один и тот же пост). Тебе дают готовый пост "
        "с сайта, и ты делаешь из него короткую версию для канала. "
        "Первой строкой оставь заголовок. Дальше — от трёх до пяти главных "
        "тезисов: каждый с новой строки, каждый начинается с одного уместного "
        "по смыслу эмодзи и пробела, затем одно-два предложения; между тезисами "
        "ровно одна пустая строка. Сохрани факты, цифры, названия продуктов и "
        "итоговый вывод; убери подводки и повторы: в канале читают с телефона "
        "и по диагонали. "
        f"Весь ответ должен уместиться в {limit} знаков, включая пробелы и "
        "переводы строк; это жёсткий предел, а не пожелание. "
        "Пиши обычным текстом: без Markdown, без **, __, #, обратных кавычек, "
        "без маркеров и нумерации, без ссылок и без списка источников — "
        "ссылку на сайт добавит сервис. Ответь только текстом поста."
    )


# Dzen is the opposite pressure: the reader arrived to read, the format
# rewards length, and the block structure the editorial pipeline already
# produces maps directly onto Dzen's headings.
def dzen_adapt_system(*, limit: int, edition: Edition = AI_EDITION) -> str:
    return (
        f"Ты — редактор {edition.dzen_channel_ru}. Тебе дают "
        "готовый пост с сайта, и ты делаешь из него версию для Дзена. "
        "Сохрани заголовок первой строкой, все факты, цифры и итоговый вывод. "
        "Формат Дзена вознаграждает развёрнутый текст: раскрой контекст и "
        "последствия там, где на сайте была сжатая формулировка. "
        "Держи структуру блоками: подзаголовок на отдельной строке с двоеточием "
        "на конце, затем абзацы, блоки разделены пустой строкой. "
        f"Ориентир объёма — около {limit} знаков. "
        "Пиши обычным текстом: без Markdown, без **, __, #, обратных кавычек и "
        "без списков. Ответь только текстом статьи."
    )


def _adapt_prompt(
    *,
    source: str,
    topic_label: str,
    messenger: bool,
    limit: int | None,
    previous_length: int | None,
) -> str:
    rubric_line = f"Рубрика: {topic_label}\n\n" if topic_label else ""
    # The author sees the same skeleton the editor will hold the text to,
    # so the first draft already has the layout and the loop spends its
    # rounds on substance rather than on blank lines and emoji.
    layout = (
        "\n".join(render_messenger_structure_template()) + "\n\n" if messenger else ""
    )
    prompt = f"{rubric_line}{layout}Исходный пост:\n\n{source}"
    if previous_length is None:
        return prompt
    # The second request of `ContentGenerator.adapt_for_surface`, after an
    # answer over the budget. The loop asks twice at most, so a request never
    # carries more than one such note.
    return (
        f"{prompt}\n\nПредыдущий вариант был длиннее {limit} знаков "
        f"({previous_length}). Сократи его, сохранив факты и вывод."
    )


def build_messenger_adapt_prompt(
    *,
    source: str,
    topic_label: str = "",
    limit: int | None = None,
    previous_length: int | None = None,
) -> str:
    return _adapt_prompt(
        source=source,
        topic_label=topic_label,
        messenger=True,
        limit=limit,
        previous_length=previous_length,
    )


def build_dzen_adapt_prompt(
    *,
    source: str,
    topic_label: str = "",
    limit: int | None = None,
    previous_length: int | None = None,
) -> str:
    return _adapt_prompt(
        source=source,
        topic_label=topic_label,
        messenger=False,
        limit=limit,
        previous_length=previous_length,
    )


# Telegram and MAX: one prompt, one budget -- the two messengers cannot be
# asked for different posts.
MESSENGER_ADAPT = PromptSpec(
    name="surface_adapt_messenger",
    version=1,
    system=messenger_adapt_system,
    build_user=build_messenger_adapt_prompt,
)

DZEN_ADAPT = PromptSpec(
    name="surface_adapt_dzen",
    version=1,
    system=dzen_adapt_system,
    build_user=build_dzen_adapt_prompt,
)


def messenger_editor_system(edition: Edition = AI_EDITION) -> str:
    return (
        f"Ты требовательный выпускающий редактор {edition.channel_ru} "
        "в мессенджере (Telegram и MAX получают один и тот же пост). Тебе присылают "
        "короткую версию готового материала с сайта, и ты решаешь, можно ли её "
        "публиковать в канале. Ты не переписываешь текст: ты ставишь оценку по "
        "каждому критерию и формулируешь замечания так, чтобы автор мог их "
        "исправить за один заход. Замечание без конкретной цитаты и без "
        "предложенного исправления бесполезно. Не придирайся к стилю ради "
        "придирки: если материал готов, так и скажи. "
        "Если в задании есть замечания прошлого раунда или нарушения, найденные фактчекером, "
        "всё равно перечитай текст целиком; по каждому прошлому замечанию скажи, исправлено ли оно. "
        "Вёрстку проверяй так же строго, как факты: нет заголовка отдельной "
        "строкой, тезисы склеены без пустой строки, тезис без эмодзи в начале или "
        "их не три–пять — это замечание уровня blocker по критерию structure. "
        "Отвечай только JSON без пояснений и без Markdown."
    )


def messenger_revision_system(edition: Edition = AI_EDITION) -> str:
    return (
        f"Ты автор короткой версии поста для {edition.channel_ru} "
        "(Telegram и MAX получают один и тот же текст). Редактор вернул твой текст "
        "со списком замечаний. Выпусти исправленную версию: устрани каждое "
        "замечание, сохрани факты и вывод, не переписывай материал с нуля. "
        "Не выдумывай новых фактов — работай только с каноническим текстом с сайта. "
        "Утверждения, которые фактчекер подтвердил, сохрани по смыслу; то, чего нет в каноне, "
        "убери; новых цифр, дат, имён и названий не добавляй. "
        "Исправленная версия: заголовок первой строкой, затем три–пять тезисов, "
        "каждый с новой строки с эмодзи и пробела в начале, между тезисами ровно "
        "одна пустая строка. Без Markdown, без URL, без списка источников. "
        "Не отвечай редактору и не комментируй правки. "
        "Ответь только текстом поста."
    )


# The administrator's texts: the AI edition.
MESSENGER_EDITOR_SYSTEM_PROMPT = messenger_editor_system()
MESSENGER_REVISION_SYSTEM_PROMPT = messenger_revision_system()


def build_messenger_editor_prompt(
    body: str,
    *,
    topic_label: str,
    canonical: str,
    checks: list[str],
    limit_chars: int,
    min_score: int,
    criteria: tuple[QualityCriterion, ...] = MESSENGER_QUALITY_CRITERIA,
    previous_issues: Sequence[ReviewIssue] = (),
    previous_fact_check: Sequence[str] = (),
) -> str:
    """The channel editor's prompt; a later round carries what the last one handed on."""
    score_shape = ", ".join(
        f'"{criterion.key}": 1-5' for criterion in criteria
    )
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
            "Утверждения прошлой версии, которых фактчекер не нашёл в каноне "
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
            "Оцени готовность короткой версии к публикации в канале "
            f"(Telegram и MAX). Тема: {topic_label}.",
            f"Жёсткий лимит: не больше {limit_chars} символов, включая пробелы и переводы строк.",
            "",
            "Критерии (оценка от 1 до 5 по каждому):",
            *render_criteria(criteria),
            "",
            *render_messenger_structure_template(),
            "",
            "Автоматические проверки (считаны программой, они верны — не оспаривай их):",
            *[f"- {check}" for check in checks],
            "",
            "Канонический текст с сайта — единственный допустимый источник фактов:",
            canonical or "(канон не передан — считай непроверяемым всё, что требует опоры)",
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
    criteria: tuple[QualityCriterion, ...] = MESSENGER_QUALITY_CRITERIA,
    verified_claims: Sequence[str] = (),
) -> str:
    """The short version's revision: the channel editor's, the fact-checker's and Python's issues."""
    actionable = [issue for issue in issues if not issue.advisory]
    issue_lines = [render_issue_line(issue) for issue in actionable] or [
        "- (замечаний нет, доведи текст до требований ниже)"
    ]
    ledger = (
        [
            "",
            "Утверждения, которые фактчекер подтвердил каноном (сохрани их смысл):",
            *[f"- «{claim}»" for claim in verified_claims],
        ]
        if verified_claims
        else []
    )
    return "\n".join(
        [
            f"Выпусти исправленную короткую версию для канала. Тема: {topic_label}.",
            f"Весь ответ должен уместиться в {limit_chars} знаков.",
            "",
            "Замечания редактора и фактчекера, которые нужно устранить:",
            *issue_lines,
            *ledger,
            "",
            "Требования, которые должны остаться выполненными:",
            *render_criteria(criteria),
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


MESSENGER_REVIEW = PromptSpec(
    name="messenger_editorial_review",
    version=2,
    system=messenger_editor_system,
    build_user=build_messenger_editor_prompt,
    schema=EDITOR_VERDICT_SCHEMA,
)

MESSENGER_REVISION = PromptSpec(
    name="messenger_editorial_revision",
    version=2,
    system=messenger_revision_system,
    build_user=build_messenger_revision_prompt,
)
