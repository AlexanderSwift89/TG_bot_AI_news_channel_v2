"""The post's sources are the most relevant ones, in the order of relevance.

`openspec/changes/source-relevance-order-v1`. Topic selection asked for
«as close to 30 as possible» without a ranking, and the language quota then
sorted the pool by `quality_score` -- the length of a title and its freshness
-- so an off-topic item with a long fresh title outranked the model's best
pick and reached the post. These tests were written against that code and
failed on it.
"""

from __future__ import annotations

from datetime import datetime

from app.dedup import select_items_with_ratio
from app.models import NormalizedNewsItem
from app.prompts.selection import TOPIC_SELECTION, build_topic_selection_prompt

DAY = datetime(2026, 10, 19, 9, 0)


def _item(title: str, language: str, quality: float) -> NormalizedNewsItem:
    return NormalizedNewsItem(
        source_name="rss",
        title=title,
        canonical_url=f"https://example.com/{title.replace(' ', '-')}",
        dedup_signature=title,
        language=language,  # type: ignore[arg-type]
        quality_score=quality,
        published_at=DAY,
    )


def test_the_quota_keeps_the_order_of_a_ranked_pool() -> None:
    ranked = [
        _item("лучший сюжет об агентах", "ru", 0.2),
        _item("best agent story", "en", 0.3),
        _item("второй сюжет об агентах", "ru", 0.4),
        _item("длинный свежий заголовок не по теме про пауков", "ru", 0.99),
    ]

    selected, _reason = select_items_with_ratio(ranked, items_per_post=3, ru_ratio=0.67)

    assert [item.title for item in selected] == [
        "лучший сюжет об агентах",
        "best agent story",
        "второй сюжет об агентах",
    ]


def test_the_fallback_also_takes_the_most_relevant_first() -> None:
    ranked = [
        _item("ru one", "ru", 0.1),
        _item("ru two", "ru", 0.2),
        _item("ru three", "ru", 0.9),
    ]

    selected, reason = select_items_with_ratio(ranked, items_per_post=2, ru_ratio=0.5)

    assert [item.title for item in selected] == ["ru one", "ru two"]
    assert reason and "quota fallback" in reason


def test_the_selection_asks_for_a_ranking() -> None:
    prompt = build_topic_selection_prompt(topic_label="LLM и агенты", keywords=["агент"], limit=30, items=[])

    assert "по убыванию релевантности" in prompt
    assert "не по теме не включай" in prompt
    assert TOPIC_SELECTION.version == 2
