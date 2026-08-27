from __future__ import annotations

from datetime import UTC, datetime

from app.dedup import select_items_with_ratio, unique_news_items, unique_source_links
from app.ingestion import canonicalize_url, dedup_signature, normalize_items
from app.models import NormalizedNewsItem, RawNewsItem
from app.service import AINewsService, normalize_source_links


def test_canonical_url_removes_utm() -> None:
    raw = "https://news.site/path?utm_source=x&a=1&utm_medium=y"
    assert canonicalize_url(raw) == "https://news.site/path?a=1"


def test_dedup_signature_is_stable() -> None:
    url = "https://news.site/path?a=1"
    a = dedup_signature("Title", url, "ru")
    b = dedup_signature("Title", url, "ru")
    assert a == b


def _item(
    title: str,
    url: str,
    language: str = "ru",
    quality: float = 0.8,
) -> NormalizedNewsItem:
    canonical = canonicalize_url(url)
    return NormalizedNewsItem(
        source_name="rss",
        title=title,
        canonical_url=canonical,
        dedup_signature=dedup_signature(title, canonical, language),
        language=language,  # type: ignore[arg-type]
        quality_score=quality,
        published_at=datetime.now(UTC).replace(tzinfo=None),
    )


def test_normalize_items_drops_duplicate_canonical_urls() -> None:
    now = datetime.now(UTC).replace(tzinfo=None)
    raw = [
        RawNewsItem("rss", "First", "https://news.site/path?utm_source=x", "ru", now),
        RawNewsItem("gnews", "First copy", "https://news.site/path/", "en", now),
        RawNewsItem("rss", "Other", "https://news.site/other", "ru", now),
    ]
    normalized = normalize_items(raw)
    assert [item.canonical_url for item in normalized] == [
        "https://news.site/path",
        "https://news.site/other",
    ]


def test_unique_news_items_drops_same_title() -> None:
    items = [
        _item("Same headline", "https://habr.com/article-1"),
        _item("Same headline", "https://news.google.com/articles/xyz"),
        _item("Different", "https://vc.ru/article-2"),
    ]
    unique = unique_news_items(items, by_title=True)
    assert [item.canonical_url for item in unique] == [
        "https://habr.com/article-1",
        "https://vc.ru/article-2",
    ]


def test_unique_source_links_collapses_url_and_title_duplicates() -> None:
    links = unique_source_links(
        [
            {"title": "Same story", "url": "https://news.site/path?utm_source=x"},
            {"title": "Later copy", "url": "https://news.site/path/"},
            {"title": "Same story", "url": "https://mirror.site/path"},
            {"title": "Another story", "url": "https://news.site/other"},
        ]
    )
    assert links == [
        {"title": "Same story", "url": "https://news.site/path"},
        {"title": "Another story", "url": "https://news.site/other"},
    ]


def test_normalize_source_links_returns_unique_entries() -> None:
    links = normalize_source_links(
        [
            "https://news.site/path?utm_medium=rss",
            {"title": "Story", "url": "https://news.site/path/"},
            {"title": "Story", "url": "https://other.site/story"},
            {"title": "Fresh", "url": "https://news.site/fresh"},
        ]
    )
    urls = [link["url"] for link in links]
    titles = [link["title"].casefold() for link in links]
    assert len(urls) == len(set(urls))
    assert len(titles) == len(set(titles))
    assert "https://news.site/fresh" in urls


def test_select_items_with_ratio_does_not_repeat_sources() -> None:
    items = [
        _item("RU one", "https://example.ru/1", "ru", 0.9),
        _item("RU one", "https://example.ru/1-dup", "ru", 0.85),
        _item("RU two", "https://example.ru/2", "ru", 0.8),
        _item("RU three", "https://example.ru/3", "ru", 0.78),
        _item("EN one", "https://example.com/1", "en", 0.7),
        _item("EN one copy", "https://example.com/1?utm_source=gnews", "en", 0.65),
        _item("EN two", "https://example.com/2", "en", 0.6),
    ]
    selected, reason = select_items_with_ratio(items, items_per_post=4, ru_ratio=0.7, en_ratio=0.3)
    urls = [item.canonical_url for item in selected]
    titles = [item.title.casefold() for item in selected]
    assert len(selected) == 4
    assert len(urls) == len(set(urls))
    assert len(titles) == len(set(titles))
    assert reason is None


def test_post_source_links_are_unique_when_raw_feed_repeats(
    service: AINewsService,
) -> None:
    now = datetime.now(UTC).replace(tzinfo=None)
    raw_items = [
        RawNewsItem("rss", f"AI update RU {idx}", f"https://example.ru/news/{idx}", "ru", now)
        for idx in range(1, 9)
    ] + [
        RawNewsItem("gnews", f"AI update EN {idx}", f"https://example.com/news/{idx}", "en", now)
        for idx in range(1, 7)
    ]
    raw_items.extend(
        [
            RawNewsItem("gnews", "AI update RU 1", "https://news.google.com/rss/articles/ru-1", "en", now),
            RawNewsItem("rss", "Duplicate URL", "https://example.ru/news/2?utm_source=rss", "ru", now),
        ]
    )
    draft = service.ingest_and_prepare(raw_items, scheduled_post_date="2026-08-17")
    urls = [link["url"] for link in draft.source_links]
    titles = [link["title"].casefold() for link in draft.source_links]
    assert draft.source_links
    assert len(urls) == len(set(urls))
    assert len(titles) == len(set(titles))
