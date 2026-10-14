"""Daily and digest first lines carry a required prefix, not a copied «Заголовок»."""

from __future__ import annotations

from datetime import UTC, datetime

from app.content_generation import (
    DIGEST_TITLE_FALLBACK,
    WEEKLY_DIGEST_HEADER,
    WEEKLY_DIGEST_HEADER_EN,
    ContentGenerator,
    ensure_prefixed_headline,
)
from app.editorial_review import (
    HEADLINE_MAX_CHARS,
    QUALITY_CRITERIA,
)
from app.models import NormalizedNewsItem
from app.prompts.author import POST_SYSTEM_PROMPT
from app.prompts.layout import render_structure_template
from app.topic_plan import TopicDefinition, TopicPlan

# The rubric a moderator added through «Тематики» in the console; it is the one
# that exposed the echo, because its name is also a plausible headline.
URBAN_LABEL = "ИИ в городской среде"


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


def test_a_headline_that_only_echoes_the_rubric_takes_the_lead_sentence() -> None:
    body = (
        f"Технологии: {URBAN_LABEL}\n\n"
        "Городские власти подключили нейросеть к светофорам Москвы. "
        "Пилот идёт на четырёх магистралях."
    )

    result = ensure_prefixed_headline(
        body, URBAN_LABEL, fallback_title="Что меняется в теме сегодня"
    )

    first = result.splitlines()[0]
    assert first == (
        f"{URBAN_LABEL}: Городские власти подключили нейросеть к светофорам Москвы"
    )
    assert first.count(URBAN_LABEL) == 1
    assert "Технологии" not in first


def test_a_repeated_prefix_collapses_to_one() -> None:
    body = f"{URBAN_LABEL}: {URBAN_LABEL}: Светофоры научились считать пробки\n\nАбзац."

    result = ensure_prefixed_headline(body, URBAN_LABEL)

    assert result.splitlines()[0] == f"{URBAN_LABEL}: Светофоры научились считать пробки"


def test_the_echo_repair_is_idempotent() -> None:
    body = (
        f"Технологии: {URBAN_LABEL}\n\n"
        "Городские власти подключили нейросеть к светофорам Москвы."
    )

    once = ensure_prefixed_headline(body, URBAN_LABEL, fallback_title="Сигнал дня")
    twice = ensure_prefixed_headline(once, URBAN_LABEL, fallback_title="Сигнал дня")

    assert once == twice


def test_an_echoed_rubric_without_a_usable_lead_falls_back_to_the_given_title() -> None:
    body = f"{URBAN_LABEL}\n\nКоротко."

    result = ensure_prefixed_headline(body, URBAN_LABEL, fallback_title="Сигнал дня")

    assert result.splitlines()[0] == f"{URBAN_LABEL}: Сигнал дня"


def test_a_title_equal_to_the_rubric_leaves_the_rubric_alone() -> None:
    # The English edition composes the line from `topic_label_en` with the label
    # itself as the fallback name, so nothing may recover but the rubric.
    body = "Technology: AI in urban environment\n\nShort."

    result = ensure_prefixed_headline(
        body, "AI in urban environment", fallback_title="AI in urban environment"
    )
    twice = ensure_prefixed_headline(
        result, "AI in urban environment", fallback_title="AI in urban environment"
    )

    assert result.splitlines()[0] == "AI in urban environment"
    assert twice == result


def test_a_headline_with_its_own_colon_survives() -> None:
    body = "LLM и агенты: Умный город: как оркестраторы выходят в продакшен\n\nАбзац."

    result = ensure_prefixed_headline(body, "LLM и агенты", fallback_title="Сигнал дня")

    assert result.splitlines()[0] == (
        "LLM и агенты: Умный город: как оркестраторы выходят в продакшен"
    )


def test_the_local_post_title_does_not_name_the_rubric_twice(settings) -> None:
    generator = ContentGenerator(settings=settings)
    generator.set_topic_catalogue(
        TopicPlan(
            topics=[
                TopicDefinition(
                    slug="ai_in_urban_environment",
                    label_ru=URBAN_LABEL,
                    label_en="AI in urban environment",
                    keywords=["smart city", "городск"],
                )
            ],
            schedule={0: "ai_in_urban_environment"},
        )
    )

    items = [
        NormalizedNewsItem(
            source_name="Smart City Daily",
            title="Москва",
            canonical_url="https://example.com/traffic",
            dedup_signature="urban-1",
            language="ru",
            quality_score=0.9,
            published_at=datetime(2026, 9, 4, 9, 0, tzinfo=UTC),
            summary="Светофоры",
        )
    ]

    empty_body, _ = generator.generate_post([], "ai_in_urban_environment")
    body, _ = generator.generate_post(items, "ai_in_urban_environment")

    for first in (empty_body.splitlines()[0], body.splitlines()[0]):
        assert first.startswith(f"{URBAN_LABEL}:")
        assert first.count(URBAN_LABEL) == 1


def test_every_prompt_layer_forbids_repeating_the_rubric(settings) -> None:
    generator = ContentGenerator(settings=settings)
    user_prompt = generator._build_summary_prompt([], "llm_and_agents")
    skeleton = "\n".join(render_structure_template())

    structure = next(item for item in QUALITY_CRITERIA if item.key == "structure")

    assert "ровно один раз" in POST_SYSTEM_PROMPT
    assert "ровно один раз" in user_prompt
    assert "ровно один раз" in skeleton
    assert "повторяет название рубрики" in structure.blocker
