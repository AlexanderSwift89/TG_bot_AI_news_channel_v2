from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from app.config import Settings
from app.content_generation import ContentGenerator
from app.ingestion import normalize_items
from app.service import AINewsService


def test_quota_fallback_reason_is_saved(service: AINewsService, sample_raw_items) -> None:
    only_ru = [item for item in sample_raw_items if item.language == "ru"][: service.settings.items_per_post]
    draft = service.ingest_and_prepare(only_ru)
    row = service.db.conn.execute("SELECT metadata_json FROM post_drafts WHERE draft_id = ?", (draft.draft_id,)).fetchone()
    assert row is not None
    assert "quota_fallback_reason" in row["metadata_json"]


def test_sla_timeout_moves_to_expired_sla(service: AINewsService, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    expired = (datetime.utcnow() - timedelta(minutes=1)).isoformat()
    service.db.conn.execute(
        "UPDATE post_drafts SET moderation_deadline_at = ? WHERE draft_id = ?",
        (expired, draft.draft_id),
    )
    service.db.conn.commit()
    state = service.moderation_deadline_action(draft.draft_id)
    assert state == "expired_sla"


def test_regenerate_creates_new_content_variant(service: AINewsService, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    before = service.db.conn.execute(
        "SELECT moderation_deadline_at, body_ru, image_url FROM post_drafts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()

    result = service.moderate_with_result(
        draft.draft_id,
        request_id="regen-1",
        action="regenerate",
        actor="moderator",
    )
    assert result["state"] == "awaiting_moderation"
    assert result["effective_draft_id"] != draft.draft_id

    after = service.db.conn.execute(
        "SELECT moderation_deadline_at, body_ru, image_url, parent_draft_id, regenerate_attempts FROM post_drafts WHERE draft_id = ?",
        (result["effective_draft_id"],),
    ).fetchone()
    assert after["parent_draft_id"] == draft.draft_id
    assert after["regenerate_attempts"] == 1
    assert after["image_url"]
    assert after["moderation_deadline_at"] >= before["moderation_deadline_at"]
    parent = service.db.conn.execute(
        "SELECT state FROM post_drafts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()
    assert parent["state"] == "superseded"


def test_publish_is_blocked_without_image(service: AINewsService, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    service.db.conn.execute(
        "UPDATE post_drafts SET image_url = NULL WHERE draft_id = ?",
        (draft.draft_id,),
    )
    service.db.conn.commit()
    service.moderate(draft.draft_id, request_id="approve-image", action="approve", actor="moderator")
    with pytest.raises(ValueError, match="image missing"):
        service.publish_if_approved(draft.draft_id, post_date="2026-08-03")


def test_regenerate_is_unlimited_by_default(service: AINewsService, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    current_draft_id = draft.draft_id
    for idx in range(3):
        result = service.moderate_with_result(
            current_draft_id,
            request_id=f"regen-{idx}",
            action="regenerate",
            actor="moderator",
        )
        assert result["state"] == "awaiting_moderation"
        current_draft_id = str(result["effective_draft_id"])
    row = service.db.conn.execute(
        "SELECT regenerate_attempts FROM post_drafts WHERE draft_id = ?",
        (current_draft_id,),
    ).fetchone()
    assert row["regenerate_attempts"] == 3


def test_manual_unpublish_and_republish(service: AINewsService, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-08-03")
    service.moderate(draft.draft_id, request_id="approve-1", action="approve", actor="moderator")
    assert service.publish_if_approved(draft.draft_id, "2026-08-03") == "published"
    assert service.unpublish(draft.draft_id, request_id="unpub-1", actor="moderator") == "awaiting_moderation"
    published = service.db.conn.execute(
        "SELECT COUNT(*) AS count FROM published_posts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()["count"]
    assert published == 0
    service.moderate(draft.draft_id, request_id="approve-2", action="approve", actor="moderator")
    assert service.publish_if_approved(draft.draft_id, "2026-08-03") == "published"


def test_reject_can_be_reopened(service: AINewsService, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    assert service.moderate(draft.draft_id, request_id="reject-1", action="reject", actor="moderator") == "rejected"
    assert service.moderate(draft.draft_id, request_id="reopen-1", action="reopen", actor="moderator") == "awaiting_moderation"


def test_daily_draft_contains_topic_metadata(service: AINewsService, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-08-03")
    row = service.db.conn.execute(
        "SELECT metadata_json FROM post_drafts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()
    assert row is not None
    metadata = json.loads(row["metadata_json"])
    assert metadata["topic"] == "llm_and_agents"


def test_local_generator_builds_summary_not_raw_links(service: AINewsService, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items, topic="ai_in_business")
    assert "Тема дня: ИИ в бизнесе." not in draft.body_ru
    assert "Что это значит для индустрии:" in draft.body_ru
    assert "В центре повестки" not in draft.body_ru
    assert "\n-" not in draft.body_ru
    assert service.settings.post_body_min_chars <= len(draft.body_ru) <= service.settings.post_body_max_chars
    assert all(isinstance(link, dict) and link["title"] and link["url"] for link in draft.source_links)
    assert all(link["url"] not in draft.body_ru for link in draft.source_links)
    assert draft.image_url


def test_yandexart_uses_a_separate_llm_image_prompt_call(monkeypatch, sample_raw_items) -> None:
    settings = Settings(
        sqlite_path=":memory:",
        moderator_token="test-token",
        content_provider="deepseek",
        deepseek_api_key="deepseek-test-key",
        image_provider="yandexart",
        yandex_art_api_key="yandex-test-key",
        yandex_art_folder_id="folder-id",
    )
    generator = ContentGenerator(settings)
    calls: list[dict[str, str]] = []

    def fake_complete_text(*, provider: str, system_prompt: str, user_prompt: str, kind: str = "llm_completion") -> str:
        calls.append(
            {
                "provider": provider,
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                "kind": kind,
            }
        )
        return "Связный обзор дня" if len(calls) == 1 else "Точный промпт для YandexART"

    supplied_prompts: list[str] = []
    monkeypatch.setattr(generator, "_complete_text", fake_complete_text)
    monkeypatch.setattr(
        generator,
        "_generate_image_via_yandexart",
        lambda prompt: supplied_prompts.append(prompt) or "https://images.example/cover.png",
    )

    body, _ = generator.generate_post(normalize_items(sample_raw_items[:2]), topic="llm_and_agents")
    image_url = generator.generate_image(body, topic="llm_and_agents")

    assert "Связный обзор дня" in body
    assert image_url == "https://images.example/cover.png"
    assert len(calls) == 2
    assert calls[0]["provider"] == calls[1]["provider"] == "deepseek"
    assert "арт-директор" in calls[1]["system_prompt"]
    assert supplied_prompts == ["Точный промпт для YandexART"]


def test_yandexart_is_not_called_without_text_llm(monkeypatch) -> None:
    settings = Settings(
        sqlite_path=":memory:",
        moderator_token="test-token",
        content_provider="local",
        image_provider="yandexart",
        yandex_art_api_key="yandex-test-key",
        yandex_art_folder_id="folder-id",
    )
    generator = ContentGenerator(settings)
    called = False

    def fake_yandexart(prompt: str) -> str:
        nonlocal called
        called = True
        return "https://images.example/cover.png"

    monkeypatch.setattr(generator, "_generate_image_via_yandexart", fake_yandexart)

    assert generator.generate_image("Готовый текст статьи", topic="llm_and_agents") is None
    assert called is False


def test_yandexart_failure_does_not_use_local_stub(monkeypatch) -> None:
    settings = Settings(
        sqlite_path=":memory:",
        moderator_token="test-token",
        content_provider="deepseek",
        deepseek_api_key="deepseek-test-key",
        image_provider="yandexart",
        yandex_art_api_key="yandex-test-key",
        yandex_art_folder_id="folder-id",
    )
    generator = ContentGenerator(settings)
    local_called = False

    monkeypatch.setattr(
        generator,
        "_generate_image_prompt_via_llm",
        lambda post_text, topic: "Точный промпт для YandexART",
    )
    monkeypatch.setattr(generator, "_generate_image_via_yandexart", lambda prompt: None)

    def fake_local(prompt: str) -> str:
        nonlocal local_called
        local_called = True
        return "https://images.local/ai-news-mvp.png"

    monkeypatch.setattr(generator, "_generate_image_local", fake_local)

    assert generator.generate_image("Готовый текст статьи", topic="llm_and_agents") is None
    assert local_called is False


def test_ingest_requires_image_when_configured(monkeypatch, service: AINewsService, sample_raw_items) -> None:
    monkeypatch.setattr(service.generator, "generate_image", lambda post_text, topic: None)
    with pytest.raises(ValueError, match="image generation failed"):
        service.ingest_and_prepare(sample_raw_items)
