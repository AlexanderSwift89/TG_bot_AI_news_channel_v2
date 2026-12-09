"""The cover: the art director's prompt and the description of the offline cover."""

from __future__ import annotations

from app.edition import AI_EDITION, Edition
from app.prompts.spec import PromptSpec, fixed


def _house_style(edition: Edition) -> str:
    """The style of the covers a niche's brief names (U-12); nothing for any other edition."""

    return f"Стиль обложек издания: {edition.cover_style_ru}. " if edition.cover_style_ru else ""


def image_prompt_system(edition: Edition = AI_EDITION) -> str:
    return (
        f"Ты арт-директор {edition.outlet_ru}. По готовому тексту статьи создай один "
        "самодостаточный промпт для генератора изображения. Опиши сюжет, "
        "композицию, настроение и визуальный стиль. "
        f"{_house_style(edition)}"
        "Не добавляй текст, "
        "буквы, логотипы или пояснения вне промпта. Если модератор передал "
        "требования к обложке, они важнее твоих предпочтений. Ответ должен "
        "быть короче 450 символов с пробелами."
    )


# The administrator's text: the AI edition.
IMAGE_PROMPT_SYSTEM_PROMPT = image_prompt_system()


def build_image_prompt_request(
    *,
    topic_label: str,
    post_text: str,
    guidance: str | None = None,
) -> str:
    note = " ".join((guidance or "").split())
    # Stated after the article and marked as binding: a recommendation buried
    # above several thousand characters of body is one the model reads first
    # and forgets last.
    guidance_block = (
        f"\n\nОбязательные требования модератора к обложке:\n{note}" if note else ""
    )
    # The rubric's name, not its identifier: `ai_ethics` or a transliterated
    # slug tells an art director nothing about the picture to draw.
    return (
        f"Тема статьи: {topic_label}\n\n"
        "Полный текст статьи:\n"
        f"{post_text}"
        f"{guidance_block}"
    )


IMAGE_PROMPT = PromptSpec(
    name="image_prompt",
    # v2: the house style of a niche's brief (U-12, step DS-1.6).
    version=2,
    system=image_prompt_system,
    build_user=build_image_prompt_request,
)


# Not read by a model: the offline cover is a fixed SVG, and the audit trail
# records the description it stands for in place of a prompt.
LOCAL_COVER_NOTE = "Локальная SVG-обложка без внешнего генератора."


def build_local_cover_prompt(
    *,
    topic_label: str,
    post_text: str,
    guidance: str | None = None,
    edition: Edition = AI_EDITION,
) -> str:
    trimmed = post_text.strip()
    if len(trimmed) > 900:
        trimmed = f"{trimmed[:900]}..."
    note = " ".join((guidance or "").split())
    requirements = f"Требования модератора: {note}. " if note else ""
    # The house style of a niche's brief replaces the generic one (U-12).
    style = edition.cover_style_ru or "современная editorial-иллюстрация"
    return (
        f"Обложка для {edition.cover_ru}. Тема: {topic_label}. "
        f"Стиль: {style}, "
        "без текста и логотипов. "
        f"{requirements}"
        f"Сюжет по сводке: {trimmed}"
    )


LOCAL_COVER = PromptSpec(
    name="cover_local",
    # v2: the house style of a niche's brief (U-12, step DS-1.6).
    version=2,
    system=fixed(LOCAL_COVER_NOTE),
    build_user=build_local_cover_prompt,
)
