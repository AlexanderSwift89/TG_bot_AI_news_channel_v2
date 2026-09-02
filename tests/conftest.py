from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.models import RawNewsItem
from app.service import AINewsService


@pytest.fixture(scope="session", autouse=True)
def isolate_settings_from_local_env() -> None:
    """Build every Settings() in the suite from code defaults, never from the local .env.

    Schedule-dependent assertions (publish time, draft lead time, SLA) must not change
    with the developer's own configuration.
    """
    Settings.model_config["env_file"] = None


@pytest.fixture()
def settings() -> Settings:
    return Settings(
        sqlite_path=":memory:",
        moderator_token="test-token",
        content_provider="local",
        image_provider="local",
        source_provider="local",
        yandex_art_api_key="",
        deepseek_api_key="",
        gigachat_api_key="",
        gnews_api_key="",
        rss_urls=[],
        publish_time="09:00",
        timezone="Europe/Moscow",
        draft_lead_time_hours=3,
        moderation_sla_minutes=30,
        max_regenerate_attempts=0,
        post_body_min_chars=900,
        post_body_max_chars=1400,
        # A source now has to mention the topic to be used by a post, so the shared
        # synthetic feed ("AI update RU 1") needs a vocabulary that admits it. Tests
        # about dedup, translation or review must not depend on thematic selection;
        # the selection contract itself is covered by `test_source_relevance.py`.
        topic_keywords={
            topic: ["ai", "ии", *keywords]
            for topic, keywords in Settings().topic_keywords.items()
        },
    )


@pytest.fixture()
def service(settings: Settings) -> AINewsService:
    db = Database(settings.sqlite_path)
    generator = ContentGenerator(settings=settings)
    return AINewsService(settings=settings, db=db, generator=generator)


@pytest.fixture()
def sample_raw_items() -> list[RawNewsItem]:
    now = datetime.now(UTC).replace(tzinfo=None)
    return [
        RawNewsItem(
            source_name="rss",
            title=f"AI update RU {idx}",
            url=f"https://example.ru/news/{idx}?utm_source=x",
            language="ru",
            published_at=now,
        )
        for idx in range(1, 9)
    ] + [
        RawNewsItem(
            source_name="gnews",
            title=f"AI update EN {idx}",
            url=f"https://example.com/news/{idx}?utm_medium=y",
            language="en",
            published_at=now,
        )
        for idx in range(1, 7)
    ]
