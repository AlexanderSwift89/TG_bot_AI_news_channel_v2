from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime

from fastapi.testclient import TestClient

from app.calendar_logic import digest_window_dates, week_key_for_date
from app.config import Settings
from app.content_generation import ContentGenerator, generated_by_label, provider_label
from app.db import Database
from app.models import RawNewsItem
from app.service import AINewsService
from tests import _frontend as fe

AUTH_HEADERS = {"X-Moderator-Token": "test-token"}


def provider_settings(sqlite_path: str = ":memory:", **overrides) -> Settings:
    base = dict(
        sqlite_path=sqlite_path,
        moderator_token="test-token",
        content_provider="local",
        image_provider="local",
        source_provider="local",
        deepseek_api_key="",
        gigachat_api_key="",
        yandex_art_api_key="",
        yandex_art_folder_id="",
        gnews_api_key="",
        rss_urls=[],
    )
    base.update(overrides)
    return Settings(**base)


def build_service(settings: Settings) -> AINewsService:
    return AINewsService(
        settings=settings,
        db=Database(settings.sqlite_path),
        generator=ContentGenerator(settings=settings),
    )


def publish_for_date(
    service: AINewsService,
    items: list[RawNewsItem],
    post_date: str,
    request_suffix: str,
) -> str:
    dated_items = [
        replace(item, published_at=datetime.fromisoformat(f"{post_date}T12:00:00"))
        for item in items
    ]
    draft = service.ingest_and_prepare(dated_items, scheduled_post_date=post_date)
    service.moderate(
        draft.draft_id,
        request_id=f"approve-{request_suffix}",
        action="approve",
        actor="moderator",
    )
    assert service.publish_if_approved(draft.draft_id, post_date) == "published"
    return draft.draft_id


def test_generated_by_label_matches_the_public_subtitle_format() -> None:
    assert provider_label("deepseek") == "DeepSeek"
    assert provider_label("gigachat") == "GigaChat"
    assert provider_label("yandexart") == "Alice AI ART"
    assert generated_by_label("deepseek", "yandexart") == "DeepSeek/Alice AI ART"
    assert generated_by_label("gigachat", "yandexart") == "GigaChat/Alice AI ART"
    assert generated_by_label(None, "yandexart") == "Alice AI ART"
    assert generated_by_label(None, None) == ""


def test_provider_override_wins_over_env_configuration() -> None:
    settings = provider_settings(
        content_provider="local",
        image_provider="local",
        deepseek_api_key="deepseek-key",
        yandex_art_api_key="yandex-key",
        yandex_art_folder_id="folder",
    )
    generator = ContentGenerator(settings=settings)

    assert generator.resolve_content_provider() == "local"
    assert generator.resolve_image_provider() == "local"

    generator.set_provider_overrides(content_provider="deepseek", image_provider="yandexart")

    assert generator.resolve_content_provider() == "deepseek"
    assert generator.resolve_image_provider() == "yandexart"

    # `auto` is not a provider: it clears the override and returns to `.env`.
    generator.set_provider_overrides(content_provider="auto", image_provider="auto")

    assert generator.content_provider_override is None
    assert generator.resolve_content_provider() == "local"
    assert generator.resolve_image_provider() == "local"


def test_auto_image_provider_needs_the_folder_id_not_just_the_key() -> None:
    generator = ContentGenerator(
        settings=provider_settings(
            image_provider="auto",
            yandex_art_api_key="yandex-test-key",
            yandex_art_folder_id="",
        )
    )

    # A key without a folder id cannot build `art://<folder>/<model>`, so
    # selecting the provider would only buy a failure on every cover.
    assert generator.resolve_image_provider() == "local"

    generator = ContentGenerator(
        settings=provider_settings(
            image_provider="auto",
            yandex_art_api_key="yandex-test-key",
            yandex_art_folder_id="folder-id",
        )
    )

    assert generator.resolve_image_provider() == "yandexart"


def test_provider_settings_report_availability_from_credentials() -> None:
    service = build_service(provider_settings(deepseek_api_key="deepseek-key"))

    payload = service.provider_settings()
    content = {item["value"]: item["available"] for item in payload["content_options"]}
    images = {item["value"]: item["available"] for item in payload["image_options"]}

    assert content == {"auto": True, "deepseek": True, "gigachat": False, "local": True}
    assert images == {"auto": True, "yandexart": False, "local": True}
    assert payload["content_provider"] == "auto"
    assert payload["effective_content_provider"] == "local"


def test_provider_selection_is_persisted_and_restored_after_restart(tmp_path) -> None:
    path = str(tmp_path / "providers.sqlite3")
    settings = provider_settings(
        path,
        deepseek_api_key="deepseek-key",
        yandex_art_api_key="yandex-key",
        yandex_art_folder_id="folder",
    )
    service = build_service(settings)

    result = service.update_provider_settings(
        content_provider="deepseek",
        image_provider="yandexart",
        actor="moderator",
    )

    assert result["effective_content_provider"] == "deepseek"
    assert result["effective_image_provider"] == "yandexart"

    restarted = build_service(settings)

    assert restarted.generator.resolve_content_provider() == "deepseek"
    assert restarted.generator.resolve_image_provider() == "yandexart"
    assert restarted.provider_settings()["content_provider"] == "deepseek"


def test_provider_without_credentials_is_rejected(settings, service, signed_client) -> None:
    client = signed_client(build_app_for(settings, service), service)

    response = client.post(
        "/api/moderation/providers",
        json={"content_provider": "deepseek"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 409
    assert "no API key configured" in response.json()["detail"]
    assert service.generator.resolve_content_provider() == "local"


def test_unsupported_provider_value_is_rejected(settings, service, signed_client) -> None:
    client = signed_client(build_app_for(settings, service), service)

    response = client.post(
        "/api/moderation/providers",
        json={"content_provider": "chatgpt"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 422
    assert "unsupported content provider" in response.json()["detail"]


def test_provider_endpoints_require_moderator_auth(settings, service) -> None:
    client = TestClient(build_app_for(settings, service))

    assert client.get("/api/moderation/providers").status_code == 401
    assert client.post("/api/moderation/providers", json={"content_provider": "local"}).status_code == 401


def test_provider_endpoint_reports_labels_and_credit_line(settings, service) -> None:
    client = TestClient(build_app_for(settings, service))

    payload = client.get("/api/moderation/providers", headers=AUTH_HEADERS).json()

    assert payload["generated_by"] == "Local/Local"
    labels = {item["value"]: item["label"] for item in payload["content_options"]}
    assert labels["deepseek"] == "DeepSeek"
    assert labels["gigachat"] == "GigaChat"
    assert {item["value"]: item["label"] for item in payload["image_options"]}["yandexart"] == "Alice AI ART"


def test_empty_provider_update_is_rejected(settings, service, signed_client) -> None:
    client = signed_client(build_app_for(settings, service), service)

    response = client.post("/api/moderation/providers", json={}, headers=AUTH_HEADERS)

    assert response.status_code == 422


def test_draft_metadata_records_the_networks_that_produced_it(
    service, sample_raw_items
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-08-03")

    row = service.db.conn.execute(
        "SELECT metadata_json FROM post_drafts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()
    metadata = json.loads(row["metadata_json"])

    assert metadata["content_provider"] == "local"
    assert metadata["image_provider"] == "local"


def test_moderation_queue_exposes_the_generation_credit(
    settings, service, sample_raw_items
) -> None:
    service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-08-03")
    client = TestClient(build_app_for(settings, service))

    item = client.get("/api/moderation/pending", headers=AUTH_HEADERS).json()["items"][0]

    assert item["content_provider"] == "local"
    assert item["image_provider"] == "local"
    assert item["generated_by"] == "Local/Local"


def test_public_post_subtitle_carries_the_generation_credit(
    settings, service, sample_raw_items
) -> None:
    publish_for_date(service, sample_raw_items, "2026-08-03", "public-credit")
    client = TestClient(build_app_for(settings, service))

    latest = client.get("/api/public/posts/latest").json()["item"]

    assert latest["content_provider"] == "local"
    assert latest["image_provider"] == "local"
    assert latest["generated_by"] == "Local/Local"

    week = client.get("/api/public/weeks/2026-08-09").json()
    assert week["posts"][0]["generated_by"] == "Local/Local"

    feed = client.get("/feed").json()
    assert feed["items"][0]["generated_by"] == "Local/Local"


def test_public_digest_subtitle_carries_the_generation_credit(
    settings, service, sample_raw_items
) -> None:
    post_date = "2026-08-03"
    publish_for_date(service, sample_raw_items, post_date, "digest-credit")
    week_key = week_key_for_date(datetime.fromisoformat(post_date).date()).isoformat()
    window = [item.isoformat() for item in digest_window_dates(
        week_key_for_date(datetime.fromisoformat(post_date).date())
    )]
    assert service.build_weekly_digest(week_key, window)
    service.moderate_weekly_digest(
        week_key=week_key, request_id="digest-approve", action="approve", actor="moderator"
    )
    service.publish_weekly_digest(week_key, "digest-publish", "moderator")
    client = TestClient(build_app_for(settings, service))

    digest = client.get("/api/public/digest/latest").json()["item"]

    assert digest["content_provider"] == "local"
    assert digest["image_provider"] == "local"
    assert digest["generated_by"] == "Local/Local"

    moderation_digest = client.get("/api/moderation/digests", headers=AUTH_HEADERS).json()["items"][0]
    assert moderation_digest["generated_by"] == "Local/Local"


def test_kept_digest_cover_keeps_the_provider_that_produced_it(
    service, sample_raw_items
) -> None:
    post_date = "2026-08-03"
    publish_for_date(service, sample_raw_items, post_date, "digest-cover")
    sunday = week_key_for_date(datetime.fromisoformat(post_date).date())
    week_key = sunday.isoformat()
    window = [item.isoformat() for item in digest_window_dates(sunday)]
    service.build_weekly_digest(week_key, window)

    # A moderator switch must not relabel a cover that was not regenerated.
    service.generator.set_provider_overrides(content_provider=None, image_provider="yandexart")
    service.build_weekly_digest(week_key, window)

    row = service.db.conn.execute(
        "SELECT metadata_json FROM weekly_summaries WHERE week_key = ?",
        (week_key,),
    ).fetchone()
    metadata = json.loads(row["metadata_json"])

    assert metadata["image_provider"] == "local"


def test_moderator_console_exposes_the_provider_controls() -> None:
    html = fe.document()

    assert 'id="contentProviderSelect"' in html
    assert 'id="imageProviderSelect"' in html
    assert 'id="saveProvidersBtn"' in html
    assert "Нейросети генерации" in html
    assert '"/api/moderation/providers"' in html
    assert "content_provider: contentProviderSelect.value" in html
    assert "image_provider: imageProviderSelect.value" in html
    # The networks are named to the editors only: the draft card names them,
    # the public card ends with the AI disclosure (`ai-content-disclosure-v1`).
    assert "draft.generated_by" in html
    assert "item.generated_by" not in html
    assert 'saveProvidersBtn.addEventListener("click", () => saveProviderSettings());' in html


def test_provider_controls_sit_in_the_editorial_desk_above_generate() -> None:
    """The selector decides what the next run uses, so it belongs next to Generate."""
    html = fe.document()
    panel_start = html.index('<section id="moderation"')
    panel_end = html.index('<section id="digest"', panel_start)
    panel = html[panel_start:panel_end]

    assert 'id="contentProviderSelect"' in panel
    assert 'id="imageProviderSelect"' in panel
    assert panel.index('id="contentProviderSelect"') < panel.index('id="generateDraftBtn"')


def test_provider_save_reads_the_selection_before_the_busy_repaint() -> None:
    """The busy re-render repaints the option list, so it must not run first."""
    html = fe.document()
    start = html.index("async function saveProviderSettings(")
    body = html[start : html.index("async function submitModeration(", start)]

    read_selection = body.index("content_provider: contentProviderSelect.value")
    busy_repaint = body.index("providerSaveInFlight = true;")

    assert read_selection < busy_repaint
    assert "JSON.stringify(selection)" in body


def build_app_for(settings: Settings, service: AINewsService):
    from app.moderation_api import build_app

    return build_app(settings=settings, service=service)
