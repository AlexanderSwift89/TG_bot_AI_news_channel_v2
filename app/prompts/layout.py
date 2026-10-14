"""The two layouts a model is asked for, written out as skeletons it can copy.

The structure contract itself -- the limits, how a body is measured and
repaired -- stays in `app/editorial_review.py`; these are its renderings into
prompt lines, quoted verbatim by the author, the reviser and the editor alike.
The closing heading is the edition's (`app/edition.py`).
"""

from __future__ import annotations

from app.edition import AI_EDITION, Edition
from app.editorial_review import (
    HEADLINE_MAX_CHARS,
    MAX_SEMANTIC_BLOCKS,
    MESSENGER_MAX_THESES,
    MESSENGER_MIN_THESES,
    MIN_SEMANTIC_BLOCKS,
    PARAGRAPH_MAX_CHARS,
    SUBHEADING_MAX_CHARS,
)


def render_structure_template(*, digest: bool = False, edition: Edition = AI_EDITION) -> list[str]:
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
        edition.conclusion_ru,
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
        f"- последний блок открывается строкой «{edition.conclusion_ru}» слово в слово;",
        "- между всеми блоками — пустая строка; сплошное полотно текста недопустимо;",
        f"- абзац — 2–4 предложения, не длиннее {PARAGRAPH_MAX_CHARS} символов;",
        "- никаких маркированных и нумерованных списков, никаких Markdown-маркеров "
        "(**, __, #, обратные кавычки) и никаких URL.",
    ]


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
