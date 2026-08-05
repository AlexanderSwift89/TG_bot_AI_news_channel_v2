from __future__ import annotations

from datetime import datetime

from app.models import RawNewsItem


class SourceClient:
    """Local stub for RSS + GNews ingestion contracts."""

    def fetch_rss(self, urls: list[str]) -> list[RawNewsItem]:
        now = datetime.utcnow()
        return [
            RawNewsItem(
                source_name="rss",
                title=f"RSS item from {url}",
                url=f"{url.rstrip('/')}/article",
                language="ru",
                published_at=now,
            )
            for url in urls
        ]

    def fetch_gnews(self, api_key: str) -> list[RawNewsItem]:
        if not api_key:
            return []
        now = datetime.utcnow()
        return [
            RawNewsItem(
                source_name="gnews",
                title="GNews AI roundup",
                url="https://gnews.io/article/ai-roundup",
                language="en",
                published_at=now,
            )
        ]
