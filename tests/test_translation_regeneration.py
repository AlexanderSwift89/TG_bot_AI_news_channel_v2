from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.models import RawNewsItem
from app.moderation_api import build_app
from app.service import AINewsService


@pytest.fixture()
def client(settings, service: AINewsService) -> TestClient:
    return TestClient(build_app(settings, service))


HEADERS = {"X-Moderator-Token": "test-token"}


def _published_draft(service: AINewsService, items: list[RawNewsItem]) -> str:
    draft = service.ingest_and_prepare(items, scheduled_post_date="2026-01-05")
    service.moderate(draft.draft_id, "req-approve", "approve", "tester")
    service.publish_if_approved(draft.draft_id, "2026-01-05")
    return draft.draft_id


def test_regenerate_translation_touches_only_the_english_text(
    service: AINewsService,
    sample_raw_items: list[RawNewsItem],
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-01-05")
    service.db.conn.execute(
        "UPDATE post_drafts SET body_en = 'stale english text' WHERE draft_id = ?",
        (draft.draft_id,),
    )
    service.db.conn.commit()

    result = service.regenerate_draft_translation(draft.draft_id, "req-tr", "tester")

    row = service.db.conn.execute(
        "SELECT state, body_ru, body_en, image_url FROM post_drafts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()
    assert row["body_en"] == result["body_en"] != "stale english text"
    assert row["body_ru"] == draft.body_ru
    assert row["image_url"] == draft.image_url
    assert row["state"] == "awaiting_moderation"


def test_regenerate_translation_syncs_the_publication(
    service: AINewsService,
    sample_raw_items: list[RawNewsItem],
) -> None:
    draft_id = _published_draft(service, sample_raw_items)
    service.db.conn.execute("UPDATE published_posts SET body_en = 'stale' WHERE draft_id = ?", (draft_id,))
    service.db.conn.commit()

    service.regenerate_draft_translation(draft_id, "req-tr", "tester")

    draft_row = service.db.conn.execute(
        "SELECT body_en FROM post_drafts WHERE draft_id = ?", (draft_id,)
    ).fetchone()
    published_row = service.db.conn.execute(
        "SELECT body_en FROM published_posts WHERE draft_id = ?", (draft_id,)
    ).fetchone()
    assert published_row["body_en"] == draft_row["body_en"]


def test_regenerate_translation_is_idempotent_per_request_id(
    service: AINewsService,
    sample_raw_items: list[RawNewsItem],
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-01-05")

    first = service.regenerate_draft_translation(draft.draft_id, "req-same", "tester")
    second = service.regenerate_draft_translation(draft.draft_id, "req-same", "tester")

    assert first["body_en"] == second["body_en"]
    events = service.db.conn.execute(
        "SELECT COUNT(*) AS total FROM moderation_events WHERE action = 'regenerate_translation'"
    ).fetchone()
    assert events["total"] == 1


def test_failed_regeneration_keeps_the_previous_translation(
    service: AINewsService,
    sample_raw_items: list[RawNewsItem],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-01-05")
    monkeypatch.setattr(service.generator, "translate_to_en", lambda *args, **kwargs: None)
    monkeypatch.setattr(service.generator, "last_translation_error", "provider is down", raising=False)

    with pytest.raises(ValueError, match="translation failed"):
        service.regenerate_draft_translation(draft.draft_id, "req-fail", "tester")

    row = service.db.conn.execute(
        "SELECT body_en, metadata_json FROM post_drafts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()
    assert row["body_en"] == draft.body_en
    assert json.loads(row["metadata_json"])["translation_error"] == "provider is down"


def test_api_exposes_the_translation_endpoints(
    client: TestClient,
    service: AINewsService,
    sample_raw_items: list[RawNewsItem],
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-01-05")

    response = client.post(
        f"/api/moderation/{draft.draft_id}/regenerate-translation",
        headers=HEADERS,
        json={"request_id": "api-tr"},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["action"] == "regenerate_translation"
    assert payload["body_en"]
    queue = client.get("/api/moderation/pending", headers=HEADERS).json()
    assert "regenerate_translation" in queue["items"][0]["allowed_actions"]


def test_public_payload_carries_both_editions(
    client: TestClient,
    service: AINewsService,
    sample_raw_items: list[RawNewsItem],
) -> None:
    _published_draft(service, sample_raw_items)

    item = client.get("/api/public/posts/latest").json()["item"]

    assert item["body_ru"]
    assert item["body_en"]
    assert item["title_ru"]
    assert item["title_en"]


def test_public_payload_survives_a_row_without_translation(
    client: TestClient,
    service: AINewsService,
    sample_raw_items: list[RawNewsItem],
) -> None:
    draft_id = _published_draft(service, sample_raw_items)
    service.db.conn.execute("UPDATE published_posts SET body_en = NULL WHERE draft_id = ?", (draft_id,))
    service.db.conn.commit()

    item = client.get("/api/public/posts/latest").json()["item"]

    assert item["body_ru"]
    assert item["body_en"] is None
    assert item["title_en"] is None


def test_digest_translation_regeneration_endpoint(
    client: TestClient,
    service: AINewsService,
    sample_raw_items: list[RawNewsItem],
) -> None:
    _published_draft(service, sample_raw_items)
    service.build_weekly_digest("2026-01-11", ["2026-01-05"])
    service.db.conn.execute(
        "UPDATE weekly_summaries SET body_en = 'stale' WHERE week_key = ?", ("2026-01-11",)
    )
    service.db.conn.commit()

    response = client.post(
        "/api/moderation/digests/2026-01-11/regenerate-translation",
        headers=HEADERS,
        json={"request_id": "api-digest-tr"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["action"] == "regenerate_digest_translation"
    row = service.db.conn.execute(
        "SELECT body_ru, body_en FROM weekly_summaries WHERE week_key = ?", ("2026-01-11",)
    ).fetchone()
    assert row["body_en"] != "stale"
    assert row["body_ru"]
