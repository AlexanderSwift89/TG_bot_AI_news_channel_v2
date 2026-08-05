from __future__ import annotations

from datetime import datetime

import pytest

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.models import RawNewsItem
from app.service import AINewsService


@pytest.fixture()
def settings() -> Settings:
    return Settings(sqlite_path=":memory:", moderator_token="test-token")


@pytest.fixture()
def service(settings: Settings) -> AINewsService:
    db = Database(settings.sqlite_path)
    generator = ContentGenerator(settings=settings)
    return AINewsService(settings=settings, db=db, generator=generator)


@pytest.fixture()
def sample_raw_items() -> list[RawNewsItem]:
    now = datetime.utcnow()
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
