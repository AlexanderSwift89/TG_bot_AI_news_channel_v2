from __future__ import annotations

import base64
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.config import Settings
from app.content_generation import ContentGenerator
from app.ingestion import normalize_items
from app.service import AINewsService

# A real 1x1 PNG. These tests used to stand in base64("hello"), which let them
# assert extraction while saying nothing about whether the bytes were an image --
# and pinned a blind `image/png` label for payloads that were not images at all.
_PNG_1X1 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def test_quota_fallback_reason_is_saved(service: AINewsService, sample_raw_items) -> None:
    only_ru = [item for item in sample_raw_items if item.language == "ru"][: service.settings.items_per_post]
    draft = service.ingest_and_prepare(only_ru)
    row = service.db.conn.execute("SELECT metadata_json FROM post_drafts WHERE draft_id = ?", (draft.draft_id,)).fetchone()
    assert row is not None
    assert "quota_fallback_reason" in row["metadata_json"]


def test_sla_timeout_moves_to_expired_sla(service: AINewsService, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    expired = (datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)).isoformat()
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


def test_failed_regenerate_keeps_parent_workable(
    monkeypatch,
    service: AINewsService,
    sample_raw_items,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    monkeypatch.setattr(
        service.drafts,
        "_regenerate_from_sources",
        lambda **kwargs: (_ for _ in ()).throw(ValueError("image generation failed")),
    )

    with pytest.raises(ValueError, match="image generation failed"):
        service.moderate_with_result(
            draft.draft_id,
            request_id="regen-failed",
            action="regenerate",
            actor="moderator",
        )

    state = service.db.conn.execute(
        "SELECT state FROM post_drafts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()["state"]
    assert state == "awaiting_moderation"


def test_regenerate_inherits_parent_cover_when_image_provider_fails(
    monkeypatch,
    service: AINewsService,
    sample_raw_items,
) -> None:
    draft = service.ingest_and_prepare(
        sample_raw_items,
        scheduled_post_date=sample_raw_items[0]
        .published_at.replace(tzinfo=UTC)
        .astimezone(ZoneInfo(service.settings.timezone))
        .date()
        .isoformat(),
    )
    parent_cover = draft.image_url

    def fail_image(post_text: str, topic: str) -> None:
        _ = (post_text, topic)
        service.generator.last_image_error = "temporary YandexART outage"
        return None

    monkeypatch.setattr(service.generator, "generate_image", fail_image)
    result = service.moderate_with_result(
        draft.draft_id,
        request_id="regen-cover-fallback",
        action="regenerate",
        actor="moderator",
    )

    child = service.db.conn.execute(
        "SELECT image_url, metadata_json FROM post_drafts WHERE draft_id = ?",
        (result["effective_draft_id"],),
    ).fetchone()
    metadata = json.loads(child["metadata_json"])
    assert child["image_url"] == parent_cover
    assert metadata["image_fallback"] == "inherited_parent_cover"
    assert metadata["image_inherited_from"] == draft.draft_id
    assert metadata["image_generation_error"] == "temporary YandexART outage"


def test_regenerate_without_fallback_cover_reports_provider_error(
    monkeypatch,
    service: AINewsService,
    sample_raw_items,
) -> None:
    draft = service.ingest_and_prepare(
        sample_raw_items,
        scheduled_post_date=sample_raw_items[0]
        .published_at.replace(tzinfo=UTC)
        .astimezone(ZoneInfo(service.settings.timezone))
        .date()
        .isoformat(),
    )
    service.db.conn.execute(
        "UPDATE post_drafts SET image_url = NULL WHERE draft_id = ?",
        (draft.draft_id,),
    )
    service.db.conn.commit()

    def fail_image(post_text: str, topic: str) -> None:
        _ = (post_text, topic)
        service.generator.last_image_error = "YandexART quota exhausted"
        return None

    monkeypatch.setattr(service.generator, "generate_image", fail_image)
    with pytest.raises(ValueError, match="image generation failed: YandexART quota exhausted"):
        service.moderate_with_result(
            draft.draft_id,
            request_id="regen-no-cover-fallback",
            action="regenerate",
            actor="moderator",
        )

    parent = service.db.conn.execute(
        "SELECT state FROM post_drafts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()
    assert parent["state"] == "awaiting_moderation"
    assert service.generator.drain_prompt_logs() == []


def test_publish_repairs_legacy_draft_without_image(
    service: AINewsService,
    sample_raw_items,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    service.db.conn.execute(
        "UPDATE post_drafts SET image_url = NULL WHERE draft_id = ?",
        (draft.draft_id,),
    )
    service.db.conn.commit()
    service.moderate(draft.draft_id, request_id="approve-image", action="approve", actor="moderator")
    assert service.publish_if_approved(draft.draft_id, post_date="2026-08-03") == "published"
    published = service.db.conn.execute(
        "SELECT image_url FROM published_posts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()
    assert published["image_url"]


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


def test_regenerate_raw_fallback_uses_source_utc_day(
    service: AINewsService,
    sample_raw_items,
) -> None:
    source_time = datetime(2026, 8, 27, 21, 15)
    items = [replace(item, published_at=source_time) for item in sample_raw_items]
    draft = service.ingest_and_prepare(items, scheduled_post_date="2026-08-28")
    service.db.conn.execute("DELETE FROM news_normalized")
    service.db.conn.commit()

    result = service.moderate_with_result(
        draft.draft_id,
        request_id="raw-fallback-next-local-day",
        action="regenerate",
        actor="moderator",
    )

    assert result["effective_draft_id"] != draft.draft_id
    assert result["state"] == "awaiting_moderation"


def test_manual_unpublish_and_republish(service: AINewsService, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-08-03")
    service.moderate(draft.draft_id, request_id="approve-1", action="approve", actor="moderator")
    assert service.publish_if_approved(draft.draft_id, "2026-08-03") == "published"
    assert service.unpublish(draft.draft_id, request_id="unpub-1", actor="moderator") == "awaiting_moderation"
    published = service.db.conn.execute(
        """
        SELECT COUNT(*) AS count
        FROM published_posts
        WHERE draft_id = ? AND visibility = 'unpublished'
        """,
        (draft.draft_id,),
    ).fetchone()["count"]
    assert published == 1
    service.moderate(draft.draft_id, request_id="approve-2", action="approve", actor="moderator")
    assert service.publish_if_approved(draft.draft_id, "2026-08-03") == "published"


def test_reject_can_be_reopened(service: AINewsService, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    assert service.moderate(draft.draft_id, request_id="reject-1", action="reject", actor="moderator") == "rejected"
    assert service.moderate(draft.draft_id, request_id="reopen-1", action="reopen", actor="moderator") == "awaiting_moderation"


def test_legacy_suspended_draft_is_reconciled_and_reopenable(
    service: AINewsService,
    sample_raw_items,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    legacy_links = [link["url"] for link in draft.source_links]
    service.db.conn.execute(
        """
        UPDATE post_drafts
        SET state = 'suspended', body_ru = ?, source_links_json = ?
        WHERE draft_id = ?
        """,
        ("Очень длинный текст. " * 300, json.dumps(legacy_links), draft.draft_id),
    )
    service.db.conn.commit()

    service._reconcile_persisted_data()

    row = service.db.conn.execute(
        "SELECT state, body_ru, source_links_json FROM post_drafts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()
    assert row["state"] == "superseded"
    # The state and the links are upgraded; the text is not touched
    # (`openspec/changes/startup-keeps-material-text-v1`).
    assert row["body_ru"] == "Очень длинный текст. " * 300
    links = json.loads(row["source_links_json"])
    assert all(link["title"] != link["url"] for link in links)
    assert "reopen" in service.actions_for_state(row["state"])
    assert service.moderate(
        draft.draft_id,
        request_id="legacy-reopen",
        action="reopen",
        actor="moderator",
    ) == "awaiting_moderation"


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
    assert draft.body_ru.startswith("ИИ в бизнесе:")
    assert "Что это значит для индустрии:" in draft.body_ru
    assert "В центре повестки" not in draft.body_ru
    assert "\n-" not in draft.body_ru
    assert service.settings.post_body_min_chars <= len(draft.body_ru) <= service.settings.post_body_max_chars
    assert all(isinstance(link, dict) and link["title"] and link["url"] for link in draft.source_links)
    assert all(link["url"] not in draft.body_ru for link in draft.source_links)
    urls = [link["url"] for link in draft.source_links]
    titles = [link["title"].casefold() for link in draft.source_links]
    assert len(urls) == len(set(urls))
    assert len(titles) == len(set(titles))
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
        # This test counts the calls of the image path; the editorial review is
        # exercised in tests/test_editorial_review.py, the knowledge sheet in
        # tests/test_knowledge_sheet.py.
        editorial_review_enabled=False,
        editorial_knowledge_enabled=False,
    )
    generator = ContentGenerator(settings)
    calls: list[dict[str, str]] = []

    def fake_complete_text(
        *, provider: str, system_prompt: str, user_prompt: str, kind: str = "llm_completion", **_: object
    ) -> str:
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
        lambda post_text, topic, **_kwargs: "Точный промпт для YandexART",
    )
    monkeypatch.setattr(generator, "_generate_image_via_yandexart", lambda prompt: None)

    def fake_local(prompt: str) -> str:
        nonlocal local_called
        local_called = True
        return "https://images.local/ai-news-mvp.png"

    monkeypatch.setattr(generator, "_generate_image_local", fake_local)

    assert generator.generate_image("Готовый текст статьи", topic="llm_and_agents") is None
    assert local_called is False


def test_yandexart_extracts_nested_image_list() -> None:
    encoded = _PNG_1X1
    payload = {"response": {"images": [{"imageBytes": encoded}]}}
    assert ContentGenerator._extract_image_from_payload(payload) == (
        f"data:image/png;base64,{encoded}"
    )


def test_line_wrapped_base64_still_yields_a_cover() -> None:
    """A REST payload may wrap its base64; that must not cost us the cover.

    `validate=True` rejects the newline, so the strictness has to apply to the
    data rather than to its formatting -- otherwise a transport convention turns
    into a lost cover and, with `image_required` on, a discarded draft.
    """

    wrapped = "\n".join(_PNG_1X1[i : i + 24] for i in range(0, len(_PNG_1X1), 24))
    assert "\n" in wrapped
    payload = {"data": [{"b64_json": wrapped}]}
    assert ContentGenerator._extract_image_from_payload(payload) == (
        f"data:image/png;base64,{_PNG_1X1}"
    )


def test_bytes_that_are_not_an_image_are_refused() -> None:
    """Unrecognised bytes are refused rather than mislabelled as PNG.

    Guessing `image/png` let a non-image payload through as a cover. The caller
    already reports the miss through `last_image_error`.
    """

    not_an_image = base64.b64encode(b"hello").decode("ascii")
    assert ContentGenerator._extract_image_from_payload({"data": [{"b64_json": not_an_image}]}) is None


def test_an_error_envelope_url_is_not_taken_for_a_cover() -> None:
    """Only URL-shaped keys may carry a cover URL.

    The response walk visits every key, so an HTTP-200 error body -- or an
    RFC 7807 payload whose `type` points at documentation -- used to be stored as
    the cover.
    """

    rfc7807 = {"type": "https://example.test/errors/quota", "title": "quota exceeded"}
    assert ContentGenerator._extract_image_from_payload(rfc7807) is None

    envelope = {"error": {"docs": "https://example.test/help", "request_id": "abc"}}
    assert ContentGenerator._extract_image_from_payload(envelope) is None

    # A genuine URL key still works.
    assert ContentGenerator._extract_image_from_payload(
        {"data": [{"url": "https://example.test/cover.jpg"}]}
    ) == "https://example.test/cover.jpg"


def test_body_length_enforcement_never_cuts_below_minimum(service: AINewsService) -> None:
    body = ("Короткое предложение. " * 200).strip()
    result = service.generator.enforce_body_length(body)
    assert service.settings.post_body_min_chars <= len(result)
    assert len(result) <= service.settings.post_body_max_chars


def test_body_cleanup_removes_markdown_artifacts(service: AINewsService) -> None:
    body = (
        "# **Главный вывод**\n\n"
        "Это __важный__ абзац без необходимости показывать служебную разметку. "
        * 30
    )
    result = service.generator.enforce_body_length(body)
    assert "**" not in result
    assert "__" not in result
    assert not result.startswith("#")
    assert service.settings.post_body_min_chars <= len(result) <= service.settings.post_body_max_chars


def test_yandexart_prompt_is_trimmed_to_provider_limit(monkeypatch) -> None:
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
    sent_prompts: list[str] = []

    def fake_post(url, payload, headers=None, timeout=30):
        sent_prompts.append(payload["prompt"])
        return {"data": [{"b64_json": _PNG_1X1}]}

    monkeypatch.setattr(generator, "_post_json", fake_post)

    assert generator._generate_image_via_yandexart("детальная сцена " * 100)
    assert len(sent_prompts) == 1
    assert 1 <= len(sent_prompts[0]) <= settings.yandex_art_prompt_max_chars
    assert not sent_prompts[0].endswith((" ", ",", ";", ":", "-", "."))


def images_api_settings(**overrides) -> Settings:
    base = dict(
        sqlite_path=":memory:",
        moderator_token="test-token",
        content_provider="deepseek",
        deepseek_api_key="deepseek-test-key",
        image_provider="yandexart",
        yandex_art_api_key="yandex-test-key",
        yandex_art_folder_id="folder-id",
    )
    base.update(overrides)
    return Settings(**base)


def test_images_api_posts_once_to_the_openai_compatible_endpoint(monkeypatch) -> None:
    generator = ContentGenerator(images_api_settings())
    calls: list[tuple[str, dict, dict, int]] = []

    def fake_post(url, payload, headers=None, timeout=30):
        calls.append((url, payload, headers or {}, timeout))
        return {"data": [{"b64_json": _PNG_1X1}]}

    monkeypatch.setattr(generator, "_post_json", fake_post)
    # There is nothing left to poll: the generator no longer owns a GET helper
    # at all, which is a stronger guarantee than the assertion that stood here.
    assert not hasattr(generator, "_get_json")

    assert generator._generate_image_via_yandexart("яркая сцена")

    assert len(calls) == 1
    url, payload, headers, timeout = calls[0]
    assert url == "https://ai.api.cloud.yandex.net/v1/images/generations"
    assert payload["model"] == "art://folder-id/aliceai-image-art-3.0"
    assert payload["prompt"].endswith("яркая сцена")
    assert payload["n"] == 1
    assert payload["response_format"] == "b64_json"
    assert payload["size"] == "1024x1024"
    assert "messages" not in payload and "modelUri" not in payload
    assert headers["Authorization"] == "Api-Key yandex-test-key"
    assert headers["x-folder-id"] == "folder-id"
    assert timeout == 120


def test_images_api_omits_size_when_it_is_not_configured(monkeypatch) -> None:
    generator = ContentGenerator(images_api_settings(yandex_art_image_size=""))
    payloads: list[dict] = []

    monkeypatch.setattr(
        generator,
        "_post_json",
        lambda url, payload, headers=None, timeout=30: (
            payloads.append(payload) or {"data": [{"b64_json": _PNG_1X1}]}
        ),
    )

    assert generator._generate_image_via_yandexart("сцена")
    assert "size" not in payloads[0]


def test_images_api_labels_the_data_uri_from_the_actual_bytes(monkeypatch) -> None:
    # The old API was asked for PNG explicitly; the Images API has no such
    # field and Yandex documents JPEG, so the media type is read off the bytes.
    jpeg = base64.b64encode(bytes.fromhex("ffd8ff") + b"payload").decode("ascii")
    generator = ContentGenerator(images_api_settings())

    monkeypatch.setattr(
        generator,
        "_post_json",
        lambda url, payload, headers=None, timeout=30: {"data": [{"b64_json": jpeg}]},
    )

    assert generator._generate_image_via_yandexart("сцена") == f"data:image/jpeg;base64,{jpeg}"


def test_images_api_accepts_a_url_response(monkeypatch) -> None:
    generator = ContentGenerator(images_api_settings())

    monkeypatch.setattr(
        generator,
        "_post_json",
        lambda url, payload, headers=None, timeout=30: {
            "data": [{"url": "https://storage.example/cover.jpg"}]
        },
    )

    assert generator._generate_image_via_yandexart("сцена") == "https://storage.example/cover.jpg"


def test_images_api_failure_reports_the_error_and_never_falls_back_to_local(monkeypatch) -> None:
    generator = ContentGenerator(images_api_settings())

    def failing_post(url, payload, headers=None, timeout=30):
        generator._last_request_error = "HTTP 400 Bad Request | unknown field"
        return None

    monkeypatch.setattr(generator, "_post_json", failing_post)
    monkeypatch.setattr(
        generator,
        "_generate_image_prompt_via_llm",
        lambda post_text, topic, **_kwargs: "промпт",
    )
    monkeypatch.setattr(
        generator,
        "_generate_image_local",
        lambda prompt: (_ for _ in ()).throw(AssertionError("no silent local fallback")),
    )

    assert generator.generate_image(post_text="текст", topic="ai") is None
    assert "HTTP 400" in generator.last_image_error


def test_images_api_retries_once_on_a_transient_error(monkeypatch) -> None:
    generator = ContentGenerator(images_api_settings())
    attempts: list[int] = []

    def flaky_post(url, payload, headers=None, timeout=30):
        attempts.append(1)
        if len(attempts) == 1:
            generator._last_request_error = "HTTP 429 Too Many Requests"
            return None
        return {"data": [{"b64_json": _PNG_1X1}]}

    monkeypatch.setattr(generator, "_post_json", flaky_post)
    monkeypatch.setattr("app.content_generation.time.sleep", lambda seconds: None)

    assert generator._generate_image_via_yandexart("сцена")
    assert len(attempts) == 2


def test_images_api_does_not_retry_a_rejected_request(monkeypatch) -> None:
    generator = ContentGenerator(images_api_settings())
    attempts: list[int] = []

    def rejecting_post(url, payload, headers=None, timeout=30):
        attempts.append(1)
        generator._last_request_error = "HTTP 401 Unauthorized"
        return None

    monkeypatch.setattr(generator, "_post_json", rejecting_post)

    assert generator._generate_image_via_yandexart("сцена") is None
    assert len(attempts) == 1


def test_ingest_requires_image_when_configured(monkeypatch, service: AINewsService, sample_raw_items) -> None:
    monkeypatch.setattr(service.generator, "generate_image", lambda post_text, topic, **_kwargs: None)
    with pytest.raises(ValueError, match="image generation failed"):
        service.ingest_and_prepare(sample_raw_items)
