"""Daily and digest first lines carry a required prefix, not a copied «Заголовок»."""

from __future__ import annotations

from app.content_generation import (
    DIGEST_TITLE_FALLBACK,
    WEEKLY_DIGEST_HEADER,
    WEEKLY_DIGEST_HEADER_EN,
    ContentGenerator,
    ensure_prefixed_headline,
)
from app.editorial_review import HEADLINE_MAX_CHARS


def test_ensure_prefixed_headline_is_idempotent() -> None:
    body = "LLM и агенты: Оркестраторы выходят в продакшен\n\nВводный абзац."

    once = ensure_prefixed_headline(body, "LLM и агенты", fallback_title="Сигнал дня")
    twice = ensure_prefixed_headline(once, "LLM и агенты", fallback_title="Сигнал дня")

    assert once == twice
    assert once.startswith("LLM и агенты: Оркестраторы")


def test_ensure_prefixed_headline_replaces_a_copied_skeleton_word() -> None:
    body = "Заголовок\n\nВводный абзац про агентов."

    result = ensure_prefixed_headline(
        body, "Недельный дайджест:", fallback_title="Агенты выходят в продакшн"
    )

    assert result.splitlines()[0] == "Недельный дайджест: Агенты выходят в продакшн"
    assert "Заголовок" not in result.splitlines()[0]


def test_ensure_prefixed_headline_fits_the_headline_limit() -> None:
    title = "Очень длинное название поста про оркестраторы агентов и продакшен " * 4
    result = ensure_prefixed_headline(title, "регулирование и безопасность ИИ")

    assert len(result.splitlines()[0]) <= HEADLINE_MAX_CHARS
    assert result.startswith("регулирование и безопасность ИИ:")


def test_local_digest_opens_with_the_required_prefix(settings) -> None:
    generator = ContentGenerator(settings=settings)
    body = generator.generate_weekly_digest(
        ["LLM и агенты: Пост понедельника\n\nТекст понедельника."],
        week_key="2026-08-30",
    )

    first = body.splitlines()[0]
    assert first.startswith(WEEKLY_DIGEST_HEADER)
    assert first != WEEKLY_DIGEST_HEADER
    assert "Пост понедельника" in first or DIGEST_TITLE_FALLBACK in first


def test_english_digest_marker_is_the_weekly_digest_prefix() -> None:
    assert WEEKLY_DIGEST_HEADER_EN == "Weekly digest:"
