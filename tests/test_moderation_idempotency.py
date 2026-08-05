from __future__ import annotations

from app.service import AINewsService


def test_same_request_id_is_idempotent(service: AINewsService, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)

    first_state = service.moderate(
        draft_id=draft.draft_id,
        request_id="req-1",
        action="approve",
        actor="moderator",
    )
    second_state = service.moderate(
        draft_id=draft.draft_id,
        request_id="req-1",
        action="reject",
        actor="moderator",
    )

    assert first_state == "approved"
    assert second_state == "approved"
