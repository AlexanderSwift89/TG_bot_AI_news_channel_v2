"""The author: the daily post and the Sunday digest."""

from __future__ import annotations

from collections.abc import Sequence

from app.edition import AI_EDITION, Edition
from app.editorial_review import (
    HEADLINE_MAX_CHARS,
    MAX_SEMANTIC_BLOCKS,
    MIN_SEMANTIC_BLOCKS,
    PARAGRAPH_MAX_CHARS,
    SUBHEADING_MAX_CHARS,
)
from app.models import NormalizedNewsItem
from app.prompts.layout import render_structure_template
from app.prompts.spec import PromptSpec

# How much of a source's description the author's prompt quotes: 400
# characters, v1's length since before the catalogue (its legal side is the
# lawyer's question Ю-6). The issue of Discovery v2 quotes up to 1 200 of a
# page's full text (decision R-D29): `ContentGenerator.source_excerpts` passes
# the larger number, and the prompt log of such a draft keeps at most 300
# characters of a source all the same (I-D7, `app/discovery/desk.py`).
SOURCE_EXCERPT_CHARS = 400


def _readers(edition: Edition) -> str:
    """What a niche's brief tells the author about the channel (U-12); nothing for any other edition."""

    told = ""
    if edition.audience_ru:
        told += f"Аудитория издания — {edition.audience_ru}. "
    if edition.vocabulary_ru:
        told += (
            "Термины предметной области, которые читатель знает и которые нужно употреблять точно: "
            f"{edition.vocabulary_ru}. "
        )
    return told


# The layout is spelled out as a skeleton rather than described, and the
# separators are named literally ("пустая строка", "отдельная строка"):
# a weaker model reads "структурированно" as an adjective and answers with
# one paragraph, but it does copy a shape it can see. The same contract is
# rendered into the user prompt by `render_structure_template()`, checked by
# the editor agent and repaired by `normalize_structure()`.
def post_summary_system(edition: Edition = AI_EDITION) -> str:
    return (
        f"Ты аналитический редактор {edition.outlet_ru}. {_readers(edition)}"
        "Пиши самостоятельный аналитический материал "
        "на русском языке. Без мета-описаний процесса («тема дня», «ниже обзор», "
        "«собрано из источников»). "
        "Первая строка — заголовок вида «<название рубрики>: <факт или вопрос>»: "
        "название рубрики копируй дословно из задания, не пиши слова «Тема дня» и "
        "«Заголовок». Название рубрики встречается в заголовке ровно один раз: "
        "после двоеточия стоит новый факт или вопрос, а не повтор рубрики и не "
        "другая рубрика перед ней. "
        "Материал верстается блоками, и разметка так же обязательна, как содержание:\n"
        f"1) заголовок — первая строка «рубрика: название», до {HEADLINE_MAX_CHARS} "
        "символов, без точки в конце;\n"
        "2) вводный абзац — 2–3 предложения сразу с главного факта или вопроса;\n"
        f"3) {MIN_SEMANTIC_BLOCKS}–{MAX_SEMANTIC_BLOCKS} смысловых блока: у каждого "
        f"подзаголовок ОТДЕЛЬНОЙ строкой до {SUBHEADING_MAX_CHARS} символов с двоеточием "
        "в конце, а текст блока — со следующего абзаца;\n"
        f"4) финальный блок открывается строкой «{edition.conclusion_ru}», вывод — "
        "следующим абзацем.\n"
        "Между всеми блоками — пустая строка. Никогда не ставь подзаголовок в одну строку "
        "с текстом абзаца и не выдавай материал сплошным полотном. "
        f"Абзац — 2–4 предложения, не длиннее {PARAGRAPH_MAX_CHARS} символов. "
        "Не перечисляй URL и не используй маркированные или нумерованные списки. "
        "Используй обычный текст без Markdown-разметки: "
        "не добавляй **, __, #, обратные кавычки и другие служебные маркеры. "
        "Объём текста: строго от 900 до 1400 символов включая пробелы и знаки препинания."
    )


# The administrator's text: the AI edition.
POST_SYSTEM_PROMPT = post_summary_system()


def build_post_summary_prompt(
    *,
    items: Sequence[NormalizedNewsItem],
    topic_label: str,
    min_chars: int,
    max_chars: int,
    edition: Edition = AI_EDITION,
    excerpt_chars: int = SOURCE_EXCERPT_CHARS,
) -> str:
    lines = [
        f"Подготовь русскоязычный аналитический пост по теме: {topic_label}.",
        "",
        *render_structure_template(edition=edition),
        "",
        "Содержательные требования:",
        "- пиши как самостоятельный аналитический материал, а не техническую сводку;",
        f"- первая строка строго «{topic_label}: » + заголовок-факт "
        "или вопрос; название рубрики копируй дословно, не пиши «Тема дня» и "
        "«Заголовок»;",
        f"- название рубрики в заголовке ровно один раз: «{topic_label}» "
        "после двоеточия не повторяй и не ставь перед ним другую рубрику "
        f"(«Технологии: {topic_label}» — ошибка);",
        "- каждый блок сообщает то, чего читатель не знал: компании, продукты, цифры, практики;",
        "- конкретно и по делу, без воды;",
        f"- длина готового текста: от {min_chars} до {max_chars} символов (включая пробелы);",
        f"- опирайся на все {len(items)} перечисленных ниже источников: только их "
        "заголовки и краткие описания, не выдумывай факты.",
        "",
        "Новости:",
    ]
    for idx, item in enumerate(items, start=1):
        snippet = " ".join((item.summary or "").split())
        if len(snippet) > excerpt_chars:
            snippet = f"{snippet[: excerpt_chars - 3]}..."
        extra = f" Кратко: {snippet}" if snippet else ""
        lines.append(f"{idx}. [{item.language}] {item.title}.{extra}")
    return "\n".join(lines)


POST_SUMMARY = PromptSpec(
    name="post_summary",
    # v2: a niche's brief adds its audience and vocabulary (U-12, step DS-1.6);
    # every edition without a brief reads as v1 did.
    version=2,
    system=post_summary_system,
    build_user=build_post_summary_prompt,
)


def build_empty_post_note(*, topic_label: str) -> str:
    return f"Нет источников для темы: {topic_label}"


# Not read by a model: the day had no material, the offline text says so, and
# the audit trail records the author's prompt with this in place of the news.
POST_SUMMARY_EMPTY = PromptSpec(
    name="post_summary_empty",
    # v2 with `post_summary`, whose system part it shares.
    version=2,
    system=post_summary_system,
    build_user=build_empty_post_note,
)


def digest_system(edition: Edition = AI_EDITION) -> str:
    return (
        f"Ты выпускающий редактор {edition.outlet_ru} и готовишь недельный дайджест. {_readers(edition)}"
        "На вход даны опубликованные посты недели. Собери из них один связный "
        "обзор на русском языке: что было главным на неделе, какие сюжеты "
        "повторялись, какие выводы можно сделать. Не пересказывай посты по "
        "очереди и не нумеруй дни. Без мета-описаний процесса сборки и без URL. "
        "Первая строка — «Недельный дайджест: <название>», где название выведено "
        "из текстов постов; не копируй слово «Заголовок». "
        "Разметка обязательна и совпадает с разметкой дневного поста:\n"
        f"1) заголовок — первая строка «Недельный дайджест: <название>», "
        f"до {HEADLINE_MAX_CHARS} символов, без точки в конце;\n"
        "2) вводный абзац — сквозной тезис недели;\n"
        f"3) {MIN_SEMANTIC_BLOCKS}–{MAX_SEMANTIC_BLOCKS} блока с повторяющимися сюжетами "
        f"недели: подзаголовок ОТДЕЛЬНОЙ строкой до {SUBHEADING_MAX_CHARS} символов "
        "с двоеточием, текст блока — со следующего абзаца;\n"
        f"4) финальный блок открывается строкой «{edition.conclusion_ru}».\n"
        "Между всеми блоками — пустая строка; подзаголовок никогда не стоит в одной "
        f"строке с текстом абзаца. Абзац — не длиннее {PARAGRAPH_MAX_CHARS} символов. "
        "Никаких маркированных и нумерованных списков. "
        "Используй обычный текст без Markdown-разметки: не добавляй **, __, #, "
        "обратные кавычки и другие служебные маркеры. "
        "Объём текста: строго от 900 до 1400 символов включая пробелы и знаки препинания."
    )


DIGEST_SYSTEM_PROMPT = digest_system()


def build_weekly_digest_prompt(
    *,
    bodies: Sequence[str],
    week_key: str,
    min_chars: int,
    max_chars: int,
    edition: Edition = AI_EDITION,
) -> str:
    lines = [
        f"Подготовь {edition.digest_ru} за неделю, завершающуюся {week_key}.",
        "",
        *render_structure_template(digest=True, edition=edition),
        "",
        "Содержательные требования:",
        "- собери связный обзор недели, а не пересказ постов по очереди;",
        "- первая строка строго «Недельный дайджест: » + название, выведенное "
        "из текстов постов ниже; не копируй слово «Заголовок»;",
        "- конкретно и по делу, без воды;",
        f"- длина готового текста: от {min_chars} до {max_chars} символов (включая пробелы);",
        "- опирайся только на приведённые публикации, не выдумывай факты.",
        "",
        "Опубликованные посты недели:",
    ]
    for idx, body in enumerate(bodies, start=1):
        lines.append(f"{idx}. {body}")
    return "\n".join(lines)


WEEKLY_DIGEST = PromptSpec(
    name="weekly_digest",
    # v2: a niche's brief adds its audience and vocabulary (U-12, step DS-1.6).
    version=2,
    system=digest_system,
    build_user=build_weekly_digest_prompt,
)
