"""The language quota sees a bilingual pool: host, keywords, and recorded counts."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi.testclient import TestClient

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.dedup import select_items_with_ratio
from app.ingestion import normalize_items
from app.models import RawNewsItem
from app.moderation_api import build_app
from app.service import AINewsService
from app.sources import SourceClient

AUTH = {"X-Moderator-Token": "test-token"}


def _default_keywords() -> dict[str, list[str]]:
    factory = Settings.model_fields["topic_keywords"].default_factory
    assert factory is not None
    return factory()


def _settings() -> Settings:
    return Settings(
        sqlite_path=":memory:",
        moderator_token="test-token",
        topic_keywords=_default_keywords(),
    )


def _raw(title: str, language: str, index: int, url: str | None = None) -> RawNewsItem:
    host = "example.ru" if language == "ru" else "example.com"
    return RawNewsItem(
        source_name="rss",
        title=title,
        url=url or f"https://{host}/{language}/{index}",
        language=language,
        published_at=datetime.now(UTC).replace(tzinfo=None),
    )


def test_a_latin_habr_headline_is_guessed_russian() -> None:
    assert (
        SourceClient._guess_language(
            "GPT agents ship a new SDK",
            "https://habr.com/ru/articles/local-demo-sdk",
        )
        == "ru"
    )
    assert (
        SourceClient._guess_language(
            "OpenAI ships a model",
            "https://techcrunch.com/2026/09/01/openai-ships",
        )
        == "en"
    )
    assert (
        SourceClient._guess_language(
            "Нейросети меняют отрасль",
            "https://example.com/latin-host",
        )
        == "ru"
    )


def test_a_russian_robotics_headline_matches_the_thursday_topic() -> None:
    settings = _settings()
    generator = ContentGenerator(settings=settings)
    items = normalize_items(
        [
            _raw("Промышленный робот с ИИ на складе снижает задержки", "ru", 1),
            _raw("New drone chip ships to edge AI teams this quarter", "en", 1),
        ]
    )

    filtered = generator.filter_items_by_topic(items, "robotics_and_hardware")
    languages = {item.language for item in filtered}

    assert "ru" in languages
    assert "en" in languages


def test_quota_keeps_russian_robotics_items_when_the_pool_is_bilingual() -> None:
    settings = _settings()
    ru = [
        _raw(f"Промышленный робот с ИИ на складе {index}", "ru", index)
        for index in range(10)
    ]
    en = [
        _raw(f"New drone chip and GPU for edge AI {index}", "en", index)
        for index in range(10)
    ]
    generator = ContentGenerator(settings=settings)
    pool = generator.filter_items_by_topic(
        normalize_items(ru + en), "robotics_and_hardware"
    )
    selected, reason = select_items_with_ratio(
        pool, items_per_post=10, ru_ratio=0.7, en_ratio=0.3
    )

    assert reason is None
    assert sum(1 for item in selected if item.language == "ru") == 7
    assert sum(1 for item in selected if item.language == "en") == 3


def test_ingest_records_feed_pool_and_selected_language_counts(settings: Settings) -> None:
    service = AINewsService(
        settings=settings,
        db=Database(":memory:"),
        generator=ContentGenerator(settings=settings),
    )
    draft = service.ingest_and_prepare(
        [_raw(f"Нейросети, LLM и agent {index}", "ru", index) for index in range(15)]
        + [_raw(f"LLM agent prompt work {index}", "en", index) for index in range(15)],
        scheduled_post_date="2026-01-05",
        topic="llm_and_agents",
    )

    assert int(draft.metadata["feed_ru"]) == 15
    assert int(draft.metadata["feed_en"]) == 15
    assert int(draft.metadata["selected_ru"]) + int(draft.metadata["selected_en"]) == len(
        draft.source_links
    )
    client = TestClient(build_app(settings, service))
    quota = client.get("/api/pipeline/status/latest", headers=AUTH).json()["summary"][
        "quota"
    ]
    assert "selected RU" in quota
    assert "feed RU" in quota
