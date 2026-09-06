from __future__ import annotations

import json
from datetime import UTC, datetime
from xml.etree import ElementTree as ET

from fastapi.testclient import TestClient

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.ingestion import normalize_items
from app.moderation_api import build_app
from app.models import RawNewsItem
from app.service import AINewsService
from app.sources import SourceClient, _looks_like_feed_url


def _offline_service() -> AINewsService:
    settings = Settings(
        sqlite_path=":memory:",
        moderator_token="test-token",
        source_provider="local",
        content_provider="local",
        image_provider="local",
        rss_urls=[],
        gnews_api_key="",
    )
    return AINewsService(
        settings=settings,
        db=Database(settings.sqlite_path),
        generator=ContentGenerator(settings),
    )


def test_offline_mode_uses_demo_corpus_when_no_live_sources() -> None:
    settings = Settings(
        sqlite_path=":memory:",
        moderator_token="test-token",
        source_provider="local",
        rss_urls=[],
        gnews_api_key="",
    )
    client = SourceClient(settings)
    rss_items = client.fetch_rss(settings.rss_urls)
    gnews_items = client.fetch_gnews(settings.gnews_api_key)

    assert rss_items
    assert gnews_items
    assert all("RSS item from" not in item.title for item in rss_items)
    assert all(not _looks_like_feed_url(item.url) for item in rss_items)


def test_rss_parser_reads_namespaced_items(monkeypatch) -> None:
    xml = """
    <rss version="2.0" xmlns="http://backend.userland.com/rss2">
      <channel>
        <item>
          <title>Namespaced GPT agent launch</title>
          <link>https://techcrunch.com/2026/08/17/namespaced-gpt-agent/</link>
          <description>A live article about GPT agents.</description>
        </item>
      </channel>
    </rss>
    """.strip()
    settings = Settings(
        sqlite_path=":memory:",
        moderator_token="test-token",
        source_provider="real",
        rss_urls=["https://techcrunch.com/category/artificial-intelligence/feed/"],
        gnews_api_key="",
    )
    client = SourceClient(settings)
    monkeypatch.setattr(
        "app.sources.get_bytes",
        lambda url, headers=None, timeout=20, allow_insecure_retry=False: xml.encode("utf-8"),
    )
    items = client.fetch_rss(settings.rss_urls)
    assert len(items) == 1
    assert items[0].title == "Namespaced GPT agent launch"
    assert items[0].url.endswith("/namespaced-gpt-agent/")


def test_gnews_fetch_uses_json_accept_and_reports_api_errors(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_get_bytes(url: str, headers=None, timeout=20, allow_insecure_retry: bool = False):
        captured["headers"] = headers
        captured["url"] = url
        return b'{"errors": {"message": "Invalid API key"}}'

    settings = Settings(
        sqlite_path=":memory:",
        moderator_token="test-token",
        source_provider="real",
        rss_urls=[],
        gnews_api_key="test-gnews-key",
    )
    client = SourceClient(settings)
    monkeypatch.setattr("app.sources.get_bytes", fake_get_bytes)
    items = client.fetch_gnews(settings.gnews_api_key)
    assert items == []
    assert captured["headers"]["Accept"].startswith("application/json")
    assert "apikey=test-gnews-key" in str(captured["url"])
    assert client.fetch_warnings
    assert "Invalid API key" in client.fetch_warnings[0]


def test_rss_fetch_records_transport_errors(monkeypatch) -> None:
    from urllib.error import URLError

    settings = Settings(
        sqlite_path=":memory:",
        moderator_token="test-token",
        source_provider="real",
        rss_urls=["https://nplus1.ru/rss"],
        gnews_api_key="",
    )
    client = SourceClient(settings)
    def boom(url: str, headers=None, timeout: int = 20, allow_insecure_retry: bool = False):
        raise URLError("timed out")

    monkeypatch.setattr("app.sources.get_bytes", boom)
    assert client.fetch_rss(settings.rss_urls) == []
    assert client.fetch_warnings
    assert "nplus1.ru/rss" in client.fetch_warnings[0]
    assert "timed out" in client.fetch_warnings[0]


def test_http_client_redacts_apikey_and_decodes_gzip() -> None:
    import gzip

    from app.http_client import decode_payload, redact_url

    url = "https://gnews.io/api/v4/search?q=ai&apikey=super-secret"
    assert "super-secret" not in redact_url(url)
    assert "apikey=***" in redact_url(url)
    raw = gzip.compress(b"<rss/>")
    assert decode_payload(raw, {"Content-Encoding": "gzip"}) == b"<rss/>"


def test_rss_parser_extracts_article_permalink_and_summary() -> None:
    xml = """
    <rss version="2.0">
      <channel>
        <item>
          <title>OpenAI releases GPT agent for copilot workflows</title>
          <link>https://techcrunch.com/2026/08/17/openai-gpt-agent-copilot/</link>
          <description>The company said the agent can run multi-step tasks in production IDEs.</description>
          <pubDate>Sun, 17 Aug 2026 10:00:00 GMT</pubDate>
        </item>
        <item>
          <title>Feed itself must be ignored</title>
          <link>https://techcrunch.com/category/artificial-intelligence/feed/</link>
          <description>Not an article.</description>
        </item>
      </channel>
    </rss>
    """
    settings = Settings(sqlite_path=":memory:", moderator_token="test-token")
    client = SourceClient(settings)
    parsed = [
        item
        for item in client._parse_rss_like(ET.fromstring(xml), "https://techcrunch.com/feed/")
        if not _looks_like_feed_url(item.url)
    ]
    assert len(parsed) == 1
    assert parsed[0].title.startswith("OpenAI releases GPT agent")
    assert parsed[0].url == "https://techcrunch.com/2026/08/17/openai-gpt-agent-copilot/"
    assert "multi-step tasks" in parsed[0].summary


def test_source_datetime_is_normalized_to_naive_utc() -> None:
    parsed = SourceClient._parse_datetime("2026-08-17T10:00:00+03:00")

    assert parsed == datetime(2026, 8, 17, 7, 0)
    assert parsed.tzinfo is None


def test_local_review_summarizes_article_snippets_not_feed_list() -> None:
    settings = Settings(
        sqlite_path=":memory:",
        moderator_token="test-token",
        content_provider="local",
        image_provider="local",
    )
    generator = ContentGenerator(settings)
    items = normalize_items(
        [
            RawNewsItem(
                source_name="rss",
                title="GPT-агент вышел в copilot для аналитиков",
                url="https://habr.com/ru/articles/current-gpt-agent/",
                language="ru",
                published_at=datetime.now(UTC).replace(tzinfo=None),
                summary="Команды начали использовать агента для многошаговых проверок отчётов.",
            ),
            RawNewsItem(
                source_name="rss",
                title="Claude prompt-интерфейс ускорил исследование",
                url="https://nplus1.ru/news/current-claude-prompt",
                language="ru",
                published_at=datetime.now(UTC).replace(tzinfo=None),
                summary="Новый интерфейс сокращает цикл проверки гипотез в продуктовых командах.",
            ),
            RawNewsItem(
                source_name="gnews",
                title="Enterprise AI startup closes funding round",
                url="https://venturebeat.com/ai/current-funding-round/",
                language="en",
                published_at=datetime.now(UTC).replace(tzinfo=None),
                summary="The round targets productivity software for large companies.",
            ),
        ]
    )
    body, links = generator.generate_post(items, topic="llm_and_agents")
    assert "RSS item from" not in body
    assert "многошаговых проверок" in body
    assert "проверки гипотез" in body
    assert "productivity software" in body
    assert all(link["url"] not in body for link in links)
    assert [link["url"] for link in links] == [
        "https://habr.com/ru/articles/current-gpt-agent",
        "https://nplus1.ru/news/current-claude-prompt",
        "https://venturebeat.com/ai/current-funding-round",
    ]
    assert [link["title"] for link in links] == [
        "GPT-агент вышел в copilot для аналитиков",
        "Claude prompt-интерфейс ускорил исследование",
        "Enterprise AI startup closes funding round",
    ]


def test_configured_rss_urls_fetch_live_articles_even_in_local_provider(monkeypatch) -> None:
    settings = Settings(
        sqlite_path=":memory:",
        moderator_token="test-token",
        source_provider="local",
        rss_urls=["https://techcrunch.com/category/artificial-intelligence/feed/"],
        gnews_api_key="",
    )
    client = SourceClient(settings)
    live_item = RawNewsItem(
        source_name="rss",
        title="Live GPT copilot article",
        url="https://techcrunch.com/2026/08/17/live-gpt-copilot/",
        language="en",
        published_at=datetime.now(UTC).replace(tzinfo=None),
        summary="A current article about GPT copilot agents.",
    )
    monkeypatch.setattr(client, "_fetch_rss_real", lambda urls: [live_item])
    items = client.fetch_rss(settings.rss_urls)
    assert items == [live_item]
    assert client.fetch_gnews("") == []


def test_offline_ingest_builds_review_cover_and_source_metrics() -> None:
    service = _offline_service()
    draft = service.ingest_from_sources(scheduled_post_date="2026-08-17")

    assert "RSS item from" not in draft.body_ru
    assert draft.body_ru.startswith("LLM и агенты:")
    assert "Тема дня:" not in draft.body_ru
    assert "Что это значит для индустрии:" in draft.body_ru
    assert "\n-" not in draft.body_ru
    assert all(link["url"] not in draft.body_ru for link in draft.source_links)
    assert draft.image_url is not None
    assert draft.image_url.startswith("/api/images/")
    # The offline provider draws an SVG placeholder; the cover is now stored
    # rather than inlined, so the format is checked on the stored media type.
    stored = service.db.load_image(int(draft.image_url.rsplit("/", 1)[1]))
    assert stored["media_type"] == "image/svg+xml"
    assert service.settings.post_body_min_chars <= len(draft.body_ru) <= service.settings.post_body_max_chars
    assert all(isinstance(link, dict) and "title" in link and "url" in link for link in draft.source_links)
    urls = [link["url"] for link in draft.source_links]
    titles = [link["title"].casefold() for link in draft.source_links]
    assert len(urls) == len(set(urls))
    assert len(titles) == len(set(titles))
    assert draft.metadata["topic"] == "llm_and_agents"
    assert draft.metadata["topic_label"] == "LLM и агенты"
    assert int(draft.metadata["rss_count"]) == 10
    assert int(draft.metadata["gnews_count"]) == 5
    # The corpus holds 15 items, five per topic. A post cites the five that belong
    # to its topic instead of being padded to `items_per_post` with the other ten:
    # a source list is the evidence the post rests on, not a fixed-length block.
    assert int(draft.metadata["selected_count"]) == 5
    assert len(draft.source_links) == 5
    # Every listed source has to be about the topic the post was written on.
    vocabulary = service.generator.topic_keywords("llm_and_agents")
    assert all(
        any(word.lower() in link["title"].lower() for word in vocabulary)
        for link in draft.source_links
    )
    prompt_logs = json.loads(draft.metadata["prompt_logs_json"])
    assert isinstance(prompt_logs, list)
    assert prompt_logs
    assert {entry["kind"] for entry in prompt_logs} >= {"topic_selection", "post_summary", "image_generation"}


def test_pipeline_summary_uses_draft_metadata_not_body_title() -> None:
    local_service = _offline_service()
    draft = local_service.ingest_from_sources(scheduled_post_date="2026-08-17")
    app = build_app(settings=local_service.settings, service=local_service)
    client = TestClient(app)

    pending = client.get(
        "/api/moderation/pending",
        headers={"X-Moderator-Token": local_service.settings.moderator_token},
    )
    assert pending.status_code == 200
    item = pending.json()["items"][0]
    assert item["draft_id"] == draft.draft_id
    assert item["topic"] == "llm_and_agents"
    assert item["topic_label"] == "LLM и агенты"

    pipeline = client.get(
        "/api/pipeline/status/latest",
        headers={"X-Moderator-Token": local_service.settings.moderator_token},
    )
    assert pipeline.status_code == 200
    summary = pipeline.json()["summary"]
    assert summary["topic"] == "LLM и агенты"
    assert "Selected: 5" in summary["sources"]
    assert "RSS: 10" in summary["sources"]
    assert summary["moderation"] == "Awaiting decision"
    assert isinstance(pipeline.json().get("prompt_logs"), list)
    assert pipeline.json()["prompt_logs"]

    prompts = client.get(
        f"/api/moderation/{draft.draft_id}/prompts",
        headers={"X-Moderator-Token": local_service.settings.moderator_token},
    )
    assert prompts.status_code == 200
    assert prompts.json()["draft_id"] == draft.draft_id
    assert prompts.json()["items"]
    assert item["prompt_logs"]


def test_published_local_post_is_review_not_rss_plumbing() -> None:
    service = _offline_service()
    draft = service.ingest_from_sources(scheduled_post_date="2026-08-17")
    service.moderate(draft.draft_id, request_id="local-approve", action="approve", actor="moderator")
    assert service.publish_if_approved(draft.draft_id, "2026-08-17") == "published"

    app = build_app(settings=service.settings, service=service)
    client = TestClient(app)
    payload = client.get("/api/public/posts/latest").json()["item"]
    assert payload is not None
    assert "RSS item from" not in payload["body_ru"]
    assert "Тема дня:" not in payload["title"]
    assert payload["title"].startswith("LLM и агенты:")
    assert "Что это значит для индустрии:" in payload["body_ru"]
    assert payload["image_url"].startswith("/api/images/")
    # The offline provider draws an SVG placeholder. The cover is stored rather
    # than inlined, so the format is checked where it now lives.
    stored = service.db.load_image(int(payload["image_url"].rsplit("/", 1)[1]))
    assert stored["media_type"] == "image/svg+xml"
    assert payload["source_links"]
    assert all(isinstance(link, dict) and link.get("title") and link.get("url") for link in payload["source_links"])
    metadata = json.loads(
        service.db.conn.execute(
            "SELECT metadata_json FROM post_drafts WHERE draft_id = ?",
            (draft.draft_id,),
        ).fetchone()["metadata_json"]
    )
    assert metadata["topic_label"] == "LLM и агенты"
