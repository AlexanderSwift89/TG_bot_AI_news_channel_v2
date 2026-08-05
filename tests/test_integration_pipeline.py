from __future__ import annotations

from app.service import AINewsService


def test_ingest_to_publish_happy_path(service: AINewsService, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    assert draft.state == "awaiting_moderation"

    state = service.moderate(
        draft_id=draft.draft_id,
        request_id="integration-1",
        action="approve",
        actor="moderator",
    )
    assert state == "approved"

    publish_state = service.publish_if_approved(draft.draft_id, "2026-08-03")
    assert publish_state == "published"

    rows = service.db.conn.execute("SELECT draft_id FROM published_posts WHERE draft_id = ?", (draft.draft_id,)).fetchall()
    assert len(rows) == 1
