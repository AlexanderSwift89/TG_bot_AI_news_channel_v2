"""Sources of a post must be the material the post actually rests on.

The reported defect: a post about AI in industry listed ten sources, among them a
general-science article about a new species of spider. The day had little on-topic
material, and the pool was widened to the whole fetched feed.
"""
from __future__ import annotations

from datetime import UTC, datetime

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.models import NormalizedNewsItem, RawNewsItem
from app.service import AINewsService

TOPIC = "llm_and_agents"


def _generator(settings: Settings) -> ContentGenerator:
    return ContentGenerator(settings=settings)


def _service(settings: Settings) -> AINewsService:
    return AINewsService(
        settings=settings, db=Database(":memory:"), generator=_generator(settings)
    )


def _item(title: str, quality: float = 1.0) -> NormalizedNewsItem:
    return NormalizedNewsItem(
        source_name="rss",
        title=title,
        canonical_url=f"https://example.ru/{abs(hash(title))}",
        dedup_signature=title[:20],
        language="ru",
        quality_score=quality,
        published_at=datetime.now(UTC).replace(tzinfo=None),
        summary="",
    )


def _raw(title: str, url: str, language: str = "ru") -> RawNewsItem:
    return RawNewsItem(
        source_name="rss",
        title=title,
        url=url,
        language=language,
        published_at=datetime.now(UTC).replace(tzinfo=None),
    )


def test_material_outside_the_subject_is_never_cited(settings: Settings) -> None:
    generator = _generator(settings)
    spider = _item("Новый вид пауков из Скалистых гор поселился восточнее родственников")

    assert generator.is_ai_related(spider) is False
    pool, reason = generator.select_topic_pool([spider], TOPIC, minimum=3)
    assert pool == []
    assert "no related AI material" in (reason or "")


def test_a_thin_day_tops_up_only_to_the_minimum(settings: Settings) -> None:
    """A quiet day may borrow related material -- but only up to the floor."""
    generator = _generator(settings)
    on_topic = [_item("Новый LLM-agent ускоряет поддержку", quality=0.9)]
    related = [_item(f"Нейросети меняют отрасль {idx}", quality=0.5) for idx in range(6)]
    off_subject = [_item("Пауки переселились на 500 километров восточнее", quality=1.0)]

    pool, reason = generator.select_topic_pool(
        on_topic + related + off_subject, TOPIC, minimum=3
    )

    assert len(pool) == 3, "the pool stops at the minimum instead of filling the post"
    assert pool[0] == on_topic[0], "on-topic material is cited first"
    assert all(generator.is_ai_related(item) for item in pool)
    assert "topped up with 2 related AI items" in (reason or "")


def test_a_day_with_enough_on_topic_material_cites_only_that(settings: Settings) -> None:
    generator = _generator(settings)
    on_topic = [_item(f"Agent и prompt меняют практику {idx}") for idx in range(4)]
    related = [_item(f"Нейросети меняют отрасль {idx}") for idx in range(5)]

    pool, reason = generator.select_topic_pool(on_topic + related, TOPIC, minimum=3)

    assert len(pool) == 4
    assert reason is None
    assert all(generator.topic_relevance(item, TOPIC) > 0 for item in pool)


def test_the_domain_gate_does_not_fire_on_a_lookalike_word(settings: Settings) -> None:
    """`ai` must not be found inside `Airlines`, or the gate would admit anything."""
    generator = _generator(settings)
    assert generator.is_ai_related(_item("Airlines report record profits")) is False
    assert generator.is_ai_related(_item("AI update in production")) is True


def test_a_generated_post_cites_no_unrelated_article(settings: Settings) -> None:
    """End to end: an off-subject article in the feed never reaches `source_links`."""
    service = _service(settings)
    feed = [
        _raw("Новый LLM-agent ускоряет корпоративную поддержку", "https://example.ru/a"),
        _raw("Prompt-инженерия входит в стандарт разработки", "https://example.ru/b"),
        _raw("Copilot для аналитиков вышел из пилота", "https://example.ru/c"),
        _raw("Новый вид пауков поселился в 500 километрах восточнее", "https://nplus1.ru/s"),
    ]

    draft = service.ingest_and_prepare(feed, scheduled_post_date="2026-01-05", topic=TOPIC)

    cited = {link["url"] for link in draft.source_links}
    assert "https://nplus1.ru/s" not in cited
    assert cited, "the on-topic articles are still cited"
    assert all("пауков" not in link["title"] for link in draft.source_links)
