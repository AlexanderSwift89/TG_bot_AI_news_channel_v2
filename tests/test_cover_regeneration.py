from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.moderation_api import build_app
from app.service import AINewsService


def stub_cover(service: AINewsService, monkeypatch, value: str | None) -> None:
    """Replace the image provider so a regenerated cover is distinguishable."""
    monkeypatch.setattr(
        service.generator,
        "generate_image",
        lambda *_args, **_kwargs: value,
    )


def cover_bytes(service: AINewsService, image_url: str) -> bytes:
    """The bytes a stored cover reference resolves to.

    Covers are kept in `post_images` and referenced as `/api/images/<id>`, so a
    test that wants to know *which* cover a row holds has to follow the
    reference. Comparing the reference string alone would still work here, but
    resolving it keeps these tests describing the cover rather than the way it
    happens to be stored.
    """

    assert image_url.startswith("/api/images/"), image_url
    row = service.db.load_image(int(image_url.rsplit("/", 1)[1]))
    assert row is not None
    return bytes(row["bytes"])


def draft_row(service: AINewsService, draft_id: str):
    return service.db.conn.execute(
        "SELECT body_ru, image_url, source_links_json, metadata_json FROM post_drafts WHERE draft_id = ?",
        (draft_id,),
    ).fetchone()


def test_regenerate_image_replaces_only_the_cover(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    before = draft_row(service, draft.draft_id)
    stub_cover(service, monkeypatch, "data:image/png;base64,QUJD")

    result = service.regenerate_draft_image(
        draft_id=draft.draft_id,
        request_id="cover-1",
        actor="moderator",
    )

    after = draft_row(service, draft.draft_id)
    assert cover_bytes(service, result["image_url"]) == b"ABC"
    assert after["image_url"] == result["image_url"]
    assert after["image_url"] != before["image_url"]
    # The moderated content the cover was generated from is untouched.
    assert after["body_ru"] == before["body_ru"]
    assert after["source_links_json"] == before["source_links_json"]
    assert service._draft_state(draft.draft_id) == "awaiting_moderation"
    event = service.db.conn.execute(
        "SELECT action, actor FROM moderation_events WHERE request_id = ?",
        ("cover-1",),
    ).fetchone()
    assert (event["action"], event["actor"]) == ("regenerate_image", "moderator")


def test_regenerate_image_appends_prompt_logs_and_clears_inherited_flags(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    service.db.conn.execute(
        """
        UPDATE post_drafts
        SET metadata_json = json_set(
              json_set(metadata_json, '$.image_fallback', 'inherited_parent_cover'),
              '$.image_inherited_from', 'parent-draft'
            )
        WHERE draft_id = ?
        """,
        (draft.draft_id,),
    )
    service.db.conn.commit()
    before_logs = len(json.loads(json.loads(draft_row(service, draft.draft_id)["metadata_json"])["prompt_logs_json"]))

    service.regenerate_draft_image(
        draft_id=draft.draft_id,
        request_id="cover-logs",
        actor="moderator",
    )

    metadata = json.loads(draft_row(service, draft.draft_id)["metadata_json"])
    assert "image_fallback" not in metadata
    assert "image_inherited_from" not in metadata
    assert len(json.loads(metadata["prompt_logs_json"])) > before_logs


def test_regenerate_image_keeps_the_previous_cover_when_the_provider_fails(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    original_cover = draft_row(service, draft.draft_id)["image_url"]
    assert original_cover
    stub_cover(service, monkeypatch, None)
    monkeypatch.setattr(service.generator, "last_image_error", "provider unreachable")

    with pytest.raises(ValueError, match="image generation failed: provider unreachable"):
        service.regenerate_draft_image(
            draft_id=draft.draft_id,
            request_id="cover-failed",
            actor="moderator",
        )

    row = draft_row(service, draft.draft_id)
    assert row["image_url"] == original_cover
    assert "provider unreachable" in json.loads(row["metadata_json"])["image_generation_error"]
    # A failed attempt is not recorded as a completed moderation action.
    assert service.db.conn.execute(
        "SELECT COUNT(*) AS count FROM moderation_events WHERE request_id = ?",
        ("cover-failed",),
    ).fetchone()["count"] == 0


def test_regenerate_image_is_idempotent_per_request_id(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    stub_cover(service, monkeypatch, "data:image/png;base64,Rklyc3Q=")
    first = service.regenerate_draft_image(
        draft_id=draft.draft_id,
        request_id="cover-repeat",
        actor="moderator",
    )

    stub_cover(service, monkeypatch, "data:image/png;base64,U2Vjb25k")
    repeated = service.regenerate_draft_image(
        draft_id=draft.draft_id,
        request_id="cover-repeat",
        actor="moderator",
    )

    assert repeated["image_url"] == first["image_url"]
    assert draft_row(service, draft.draft_id)["image_url"] == first["image_url"]


def test_regenerate_image_syncs_the_published_cover(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-08-03")
    service.moderate(
        draft_id=draft.draft_id,
        request_id="cover-approve",
        action="approve",
        actor="moderator",
    )
    assert service.publish_if_approved(draft.draft_id, "2026-08-03") == "published"
    stub_cover(service, monkeypatch, "data:image/png;base64,UHVibGlj")

    service.regenerate_draft_image(
        draft_id=draft.draft_id,
        request_id="cover-published",
        actor="moderator",
    )

    published = service.db.conn.execute(
        "SELECT image_url FROM published_posts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()
    assert cover_bytes(service, published["image_url"]) == b"Public"
    assert service._draft_state(draft.draft_id) == "published"


def test_regenerate_image_endpoint_requires_auth_and_reports_unknown_drafts(
    settings,
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    client = TestClient(build_app(settings=settings, service=service))
    headers = {"X-Moderator-Token": settings.moderator_token}

    assert client.post(
        f"/api/moderation/{draft.draft_id}/regenerate-image",
        json={},
    ).status_code == 401

    stub_cover(service, monkeypatch, "data:image/png;base64,QVBJ")
    response = client.post(
        f"/api/moderation/{draft.draft_id}/regenerate-image",
        headers=headers,
        json={"request_id": "cover-api", "comment_text": "cover looks off"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["action"] == "regenerate_image"
    assert cover_bytes(service, payload["image_url"]) == b"API"
    assert payload["effective_draft_id"] == draft.draft_id

    # The reference the API hands out has to resolve for an unauthenticated
    # reader: covers are part of every published post.
    served = client.get(payload["image_url"])
    assert served.status_code == 200
    assert served.content == b"API"
    assert served.headers["cache-control"] == "public, max-age=31536000, immutable"

    missing = client.post(
        "/api/moderation/unknown-draft/regenerate-image",
        headers=headers,
        json={"request_id": "cover-missing"},
    )
    assert missing.status_code == 404


def test_regenerate_image_is_offered_by_the_moderation_api(
    settings,
    service: AINewsService,
    sample_raw_items,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    client = TestClient(build_app(settings=settings, service=service))

    pending = client.get(
        "/api/moderation/pending",
        headers={"X-Moderator-Token": settings.moderator_token},
    ).json()

    item = next(item for item in pending["items"] if item["draft_id"] == draft.draft_id)
    assert "regenerate_image" in item["allowed_actions"]
