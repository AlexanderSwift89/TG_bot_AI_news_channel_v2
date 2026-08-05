from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.service import AINewsService


def test_quota_fallback_reason_is_saved(service: AINewsService, sample_raw_items) -> None:
    only_ru = [item for item in sample_raw_items if item.language == "ru"][: service.settings.items_per_post]
    draft = service.ingest_and_prepare(only_ru)
    row = service.db.conn.execute("SELECT metadata_json FROM post_drafts WHERE draft_id = ?", (draft.draft_id,)).fetchone()
    assert row is not None
    assert "quota_fallback_reason" in row["metadata_json"]


def test_sla_timeout_moves_to_skipped(service: AINewsService, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    expired = (datetime.utcnow() - timedelta(minutes=1)).isoformat()
    service.db.conn.execute(
        "UPDATE post_drafts SET moderation_deadline_at = ? WHERE draft_id = ?",
        (expired, draft.draft_id),
    )
    service.db.conn.commit()
    state = service.moderation_deadline_action(draft.draft_id)
    assert state == "skipped"


def test_regenerate_keeps_original_deadline(service: AINewsService, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    before = service.db.conn.execute(
        "SELECT moderation_deadline_at FROM post_drafts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()["moderation_deadline_at"]

    state = service.moderate(draft.draft_id, request_id="regen-1", action="regenerate", actor="moderator")
    assert state == "awaiting_moderation"

    after = service.db.conn.execute(
        "SELECT moderation_deadline_at FROM post_drafts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()["moderation_deadline_at"]
    assert before == after


def test_publish_is_blocked_without_image(service: AINewsService, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    service.db.conn.execute(
        "UPDATE post_drafts SET image_url = NULL WHERE draft_id = ?",
        (draft.draft_id,),
    )
    service.db.conn.commit()
    service.moderate(draft.draft_id, request_id="approve-image", action="approve", actor="moderator")
    state = service.publish_if_approved(draft.draft_id, post_date="2026-08-03")
    assert state == "skipped"


def test_regenerate_limit_is_enforced(service: AINewsService, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    for idx in range(service.settings.max_regenerate_attempts):
        state = service.moderate(
            draft.draft_id, request_id=f"regen-{idx}", action="regenerate", actor="moderator"
        )
        assert state == "awaiting_moderation"
    with pytest.raises(ValueError):
        service.moderate(draft.draft_id, request_id="regen-over", action="regenerate", actor="moderator")
