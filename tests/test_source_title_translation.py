from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.dedup import source_link_language, unique_source_links
from app.models import RawNewsItem
from app.moderation_api import build_app
from app.service import AINewsService, normalize_source_links


@pytest.fixture()
def mixed_raw_items() -> list[RawNewsItem]:
    now = datetime.now(UTC).replace(tzinfo=None)
    russian = [
        RawNewsItem(
            source_name="rss",
            title=f"Нейросети меняют отрасль {idx}",
            url=f"https://example.ru/news/{idx}",
            language="ru",
            published_at=now,
        )
        for idx in range(1, 6)
    ]
    english = [
        RawNewsItem(
            source_name="gnews",
            title=f"OpenAI ships model {idx}",
            url=f"https://example.com/news/{idx}",
            language="en",
            published_at=now,
        )
        for idx in range(1, 4)
    ]
    return russian + english


def _translating_generator(settings: Settings, answers: dict[str, str]) -> ContentGenerator:
    """Generator whose text provider is configured but answered by a stub."""
    configured = settings.model_copy(
        update={
            "content_provider": "deepseek",
            "deepseek_api_key": "k",
            # These tests assert on the headline-translation call; the editorial
            # review has its own suite.
            "editorial_review_enabled": False,
        }
    )
    generator = ContentGenerator(settings=configured)

    def complete(provider, system_prompt, user_prompt, kind="llm_completion", **_):
        generator._log_prompt(
            kind=kind, provider=provider, system_prompt=system_prompt, user_prompt=user_prompt
        )
        return answers.get(kind)

    generator._complete_text = complete  # type: ignore[method-assign]
    return generator


def test_language_is_recorded_on_every_source_link(
    service: AINewsService,
    mixed_raw_items: list[RawNewsItem],
) -> None:
    draft = service.ingest_and_prepare(mixed_raw_items, scheduled_post_date="2026-01-05")

    stored = json.loads(
        service.db.conn.execute(
            "SELECT source_links_json FROM post_drafts WHERE draft_id = ?",
            (draft.draft_id,),
        ).fetchone()["source_links_json"]
    )
    assert stored
    for link in stored:
        expected = "ru" if "example.ru" in link["url"] else "en"
        assert link["language"] == expected


def test_only_russian_titles_are_sent_for_translation(settings: Settings) -> None:
    generator = _translating_generator(
        settings,
        {"source_titles_translation": '{"titles": {"1": "Neural networks reshape the industry"}}'},
    )
    links = [
        {"title": "Нейросети меняют отрасль", "url": "https://example.ru/a", "language": "ru"},
        {"title": "OpenAI ships a model", "url": "https://example.com/b", "language": "en"},
    ]

    result = generator.translate_source_titles(links)

    assert result[0]["title_en"] == "Neural networks reshape the industry"
    assert result[0]["title"] == "Нейросети меняют отрасль"
    assert "title_en" not in result[1]
    prompt = next(
        log for log in generator.drain_prompt_logs() if log["kind"] == "source_titles_translation"
    )["user_prompt"]
    assert "Нейросети меняют отрасль" in prompt
    assert "OpenAI ships a model" not in prompt


def test_failed_title_translation_degrades_to_the_original(settings: Settings) -> None:
    generator = _translating_generator(settings, {"source_titles_translation": None})
    links = [{"title": "Нейросети меняют отрасль", "url": "https://example.ru/a", "language": "ru"}]

    result = generator.translate_source_titles(links)

    assert "title_en" not in result[0]
    assert result[0]["title"] == "Нейросети меняют отрасль"
    assert result[0]["language"] == "ru"
    assert generator.last_source_titles_error


def test_already_translated_links_are_not_retranslated(settings: Settings) -> None:
    generator = _translating_generator(settings, {"source_titles_translation": '{"titles": {}}'})
    links = [
        {
            "title": "Нейросети меняют отрасль",
            "url": "https://example.ru/a",
            "language": "ru",
            "title_en": "Neural networks reshape the industry",
        }
    ]

    result = generator.translate_source_titles(links)

    assert result[0]["title_en"] == "Neural networks reshape the industry"
    assert not [
        log for log in generator.drain_prompt_logs() if log["kind"] == "source_titles_translation"
    ]


def test_translated_titles_reach_the_public_payload(
    settings: Settings,
    mixed_raw_items: list[RawNewsItem],
) -> None:
    titles = {str(idx): f"Neural networks reshape the industry {idx}" for idx in range(1, 8)}
    generator = _translating_generator(
        settings,
        {
            "source_titles_translation": json.dumps({"titles": titles}),
            "post_translation": "Headline\n\n" + "Body of the story. " * 60,
        },
    )
    service = AINewsService(
        settings=settings, db=Database(settings.sqlite_path), generator=generator
    )
    draft = service.ingest_and_prepare(mixed_raw_items, scheduled_post_date="2026-01-05")
    service.moderate(draft.draft_id, "req-approve", "approve", "tester")
    service.publish_if_approved(draft.draft_id, "2026-01-05")
    client = TestClient(build_app(settings, service))

    item = client.get("/api/public/posts/latest").json()["item"]

    russian = [link for link in item["source_links"] if link["language"] == "ru"]
    english = [link for link in item["source_links"] if link["language"] == "en"]
    assert russian, "the fixture must contain Russian sources"
    for link in russian:
        assert link["title_en"].startswith("Neural networks reshape the industry")
        assert link["title"] != link["title_en"]
    for link in english:
        assert "title_en" not in link


def test_regenerate_translation_refreshes_source_titles(
    settings: Settings,
    mixed_raw_items: list[RawNewsItem],
) -> None:
    titles = {str(idx): f"Fresh English headline {idx}" for idx in range(1, 8)}
    generator = _translating_generator(
        settings,
        {
            "source_titles_translation": json.dumps({"titles": titles}),
            "post_translation": "Headline\n\n" + "Body of the story. " * 60,
        },
    )
    service = AINewsService(
        settings=settings, db=Database(settings.sqlite_path), generator=generator
    )
    draft = service.ingest_and_prepare(mixed_raw_items, scheduled_post_date="2026-01-05")
    service.db.conn.execute(
        "UPDATE post_drafts SET source_links_json = ? WHERE draft_id = ?",
        (
            json.dumps(
                [
                    {
                        "title": "Нейросети меняют отрасль",
                        "url": "https://example.ru/news/1",
                        "language": "ru",
                        "title_en": "Stale English headline",
                    }
                ],
                ensure_ascii=False,
            ),
            draft.draft_id,
        ),
    )
    service.db.conn.commit()

    service.regenerate_draft_translation(draft.draft_id, "req-tr", "tester")

    stored = json.loads(
        service.db.conn.execute(
            "SELECT source_links_json FROM post_drafts WHERE draft_id = ?",
            (draft.draft_id,),
        ).fetchone()["source_links_json"]
    )
    assert stored[0]["title_en"] == "Fresh English headline 1"
    assert stored[0]["title"] == "Нейросети меняют отрасль"


def test_optional_keys_survive_storage_round_trip(service: AINewsService) -> None:
    payload = json.dumps(
        [
            {
                "title": "Нейросети меняют отрасль",
                "url": "https://example.ru/a",
                "title_en": "Neural networks reshape the industry",
                "language": "ru",
            }
        ],
        ensure_ascii=False,
    )

    resolved = service.resolve_source_links_json(payload)

    assert resolved[0]["title_en"] == "Neural networks reshape the industry"
    assert resolved[0]["language"] == "ru"
    assert normalize_source_links(json.loads(payload))[0]["title_en"]
    assert unique_source_links(resolved)[0]["language"] == "ru"


def test_language_of_a_legacy_link_is_inferred_from_the_headline() -> None:
    assert source_link_language({"title": "Нейросети меняют отрасль", "url": "u"}) == "ru"
    assert source_link_language({"title": "OpenAI ships a model", "url": "u"}) == "en"
    # A recorded value always wins over the script check.
    assert (
        source_link_language({"title": "OpenAI ships a model", "url": "u", "language": "ru"})
        == "ru"
    )


def test_api_marks_a_legacy_russian_link_without_a_translation(
    settings: Settings,
    service: AINewsService,
    sample_raw_items: list[RawNewsItem],
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-01-05")
    service.moderate(draft.draft_id, "req-approve", "approve", "tester")
    service.publish_if_approved(draft.draft_id, "2026-01-05")
    service.db.conn.execute(
        "UPDATE published_posts SET source_links_json = ? WHERE draft_id = ?",
        (
            json.dumps(
                [{"title": "Нейросети меняют отрасль", "url": "https://example.ru/legacy"}],
                ensure_ascii=False,
            ),
            draft.draft_id,
        ),
    )
    service.db.conn.commit()
    client = TestClient(build_app(settings, service))

    link = client.get("/api/public/posts/latest").json()["item"]["source_links"][0]

    assert link["language"] == "ru"
    assert "title_en" not in link
