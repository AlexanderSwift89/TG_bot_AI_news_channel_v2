"""Topic selection: which of the day's items a post about the rubric may cite."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.models import NormalizedNewsItem
from app.prompts.spec import PromptSpec, fixed

TOPIC_SELECTION_SYSTEM_PROMPT = (
    "Ты отбираешь релевантные новости по теме и ранжируешь их. "
    "Набирай широкий двуязычный пул, а не три-четыре лучших. "
    "Ответ только JSON без пояснений."
)


def build_topic_selection_prompt(
    *,
    topic_label: str,
    keywords: Sequence[str],
    limit: int,
    items: Sequence[NormalizedNewsItem],
) -> str:
    # The model is given the topic's name, not its slug: a moderator-defined
    # rubric can be called anything, and `custom_topic_2` says nothing to a
    # model being asked to judge relevance. The vocabulary goes with it for
    # the same reason -- it is the only place the moderator states what the
    # rubric actually covers.
    prompt_lines = [
        f"Тема: {topic_label}",
    ]
    if keywords:
        prompt_lines.append(f"Ключевые слова темы: {', '.join(keywords)}")
    prompt_lines += [
        f"Выбери как можно ближе к {limit} самых релевантных новостей по теме — "
        f"не меньше, чем есть среди кандидатов, и не больше {limit}.",
        "Не отбрасывай англоязычные карточки: если среди кандидатов есть оба "
        "языка, выборка должна содержать оба.",
        "Перечисли индексы по убыванию релевантности: первым — самый близкий к теме; "
        "новость не по теме не включай, даже если кандидатов мало.",
        "Верни строго JSON: {\"selected_indices\":[...]}",
        "Используй целые индексы в диапазоне 1..N, без кавычек вокруг чисел.",
        "",
        "Кандидаты:",
    ]
    for idx, item in enumerate(items, start=1):
        prompt_lines.append(f"{idx}. [{item.language}] {item.title}")
    return "\n".join(prompt_lines)


# The answer `parse_selected_indices` (`app/content_generation.py`) reads.
TOPIC_SELECTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["selected_indices"],
    "properties": {
        "selected_indices": {"type": "array", "items": {"type": "integer", "minimum": 1}},
    },
}

TOPIC_SELECTION = PromptSpec(
    name="topic_selection",
    version=2,
    system=fixed(TOPIC_SELECTION_SYSTEM_PROMPT),
    build_user=build_topic_selection_prompt,
    schema=TOPIC_SELECTION_SCHEMA,
)


# Not read by a model: what the audit trail shows in place of a prompt when the
# topic's keywords chose the items because no model could.
LOCAL_SELECTION_NOTE = "Локальный отбор по ключевым словам темы."


def build_local_selection_note(*, topic: str, limit: int, keywords: Sequence[str]) -> str:
    return f"topic={topic}; limit={limit}; keywords={', '.join(keywords)}"


TOPIC_SELECTION_LOCAL = PromptSpec(
    name="topic_selection_local",
    version=1,
    system=fixed(LOCAL_SELECTION_NOTE),
    build_user=build_local_selection_note,
)
