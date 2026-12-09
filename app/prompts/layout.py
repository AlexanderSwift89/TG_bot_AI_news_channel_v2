"""The two layouts a model is asked for, written out as skeletons it can copy.

The structure contract itself -- the limits, how a body is measured and
repaired -- stays in `app/editorial_review.py`; these are its renderings into
prompt lines, quoted verbatim by the author, the reviser and the editor alike.
The closing heading is the edition's (`app/edition.py`).
"""

from __future__ import annotations

from app.body_length import BodyLength, block_budget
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


def render_structure_template(
    *,
    digest: bool = False,
    edition: Edition = AI_EDITION,
    paragraphs_per_block: int = 1,
) -> list[str]:
    """The required layout, written out as a skeleton the model can copy.

    Returned as prompt lines rather than one string so every builder can splice
    it into its own list. The author, the reviser and the editor all receive
    this exact text: when they disagree about "structured", they disagree about
    a skeleton with measurable parts instead of about a word.

    `paragraphs_per_block` grows a long article (`app/body_length.py`,
    `block_paragraphs`) by paragraphs inside a block rather than by blocks, so
    the structure contract -- two to four blocks, a paragraph of at most 700
    characters -- holds for any range an owner may choose. At one paragraph the
    skeleton is the one every prompt has always carried, byte for byte.
    """
    # The wording stays neutral: these same lines are read by the author, who
    # has to reproduce the skeleton, and by the editor, who has to check a body
    # against it.
    subject = "дайджеста" if digest else "поста"
    # A post is one thesis argued by its blocks (`post-thesis-analysis-v1`):
    # a block per event read as a retelling of the sources one by one.
    lead_rule = (
        "- вводный абзац — 2–3 предложения, первое из них даёт сквозной тезис недели;"
        if digest
        else "- вводный абзац — 2–3 предложения: главный факт дня и тезис, который докажут блоки;"
    )
    block_topic = (
        "повторяющийся сюжет недели"
        if digest
        else "аргумент главного тезиса: событие из источников и то, что из него следует"
    )
    conclusion_rule = (
        []
        if digest
        else ["- вывод — что из этого следует и что делать тем, кого касается тема, а не повтор вводного абзаца;"]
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
    def block(ordinal: str) -> list[str]:
        lines = [f"<Подзаголовок {ordinal} блока>:", "", f"<Абзац {ordinal} блока>", ""]
        for _ in range(paragraphs_per_block - 1):
            lines += [f"<Ещё абзац {ordinal} блока>", ""]
        return lines

    paragraph_rule = (
        [
            f"- в каждом смысловом блоке {paragraphs_per_block} абзаца, каждый с новой строки "
            "после пустой строки; объём набирается абзацами, а не новыми блоками;"
        ]
        if paragraphs_per_block > 1
        else []
    )
    return [
        f"Обязательная разметка {subject} — блоки строго в этом порядке, каждый "
        "отделён от соседнего пустой строкой:",
        "",
        headline,
        "",
        "<Вводный абзац>",
        "",
        *block("первого"),
        *block("второго"),
        edition.conclusion_ru,
        "",
        "<Абзац с выводом>",
        "",
        "Правила разметки:",
        f"- {headline_rule}",
        lead_rule,
        f"- смысловых блоков {MIN_SEMANTIC_BLOCKS}–{MAX_SEMANTIC_BLOCKS}, в каждом — "
        f"{block_topic};",
        *paragraph_rule,
        f"- подзаголовок блока — ОТДЕЛЬНАЯ строка до {SUBHEADING_MAX_CHARS} символов, "
        "заканчивается двоеточием; текст блока начинается со следующего абзаца, "
        "а не в одной строке с подзаголовком;",
        f"- последний блок открывается строкой «{edition.conclusion_ru}» слово в слово;",
        *conclusion_rule,
        "- между всеми блоками — пустая строка; сплошное полотно текста недопустимо;",
        f"- абзац — 2–4 предложения, не длиннее {PARAGRAPH_MAX_CHARS} символов;",
        "- никаких маркированных и нумерованных списков, никаких Markdown-маркеров "
        "(**, __, #, обратные кавычки) и никаких URL.",
    ]


def render_block_budget(min_chars: int, max_chars: int) -> str:
    """The range split into the parts of the skeleton, as a line of requirements.

    Read by whoever writes the text -- the author, the reviser, the digest's
    author -- never by the editor, who does not judge the length
    (`post-length-fit-v1`, `app/body_length.py` `block_budget`).
    """
    budget = block_budget(BodyLength(min_chars, max_chars))
    return (
        f"- ориентир по частям: вводный абзац ≈ {budget.lead} знаков, каждый смысловой блок ≈ "
        f"{budget.block}, вывод ≈ {budget.conclusion} — при {budget.blocks} блоках; так текст "
        "попадает в диапазон и вывод не приходится резать;"
    )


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
