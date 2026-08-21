from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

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


def test_concurrent_publish_is_idempotent(service: AINewsService, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    service.moderate(
        draft_id=draft.draft_id,
        request_id="concurrent-publish-approve",
        action="approve",
        actor="moderator",
    )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(
            executor.map(
                lambda _: service.publish_if_approved(draft.draft_id, "2026-08-03"),
                range(2),
            )
        )

    assert results == ["published", "published"]
    count = service.db.conn.execute(
        "SELECT COUNT(*) AS count FROM published_posts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()["count"]
    assert count == 1
