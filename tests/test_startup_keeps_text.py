"""A service start does not rewrite the text of stored material.

`openspec/changes/startup-keeps-material-text-v1`. `_reconcile_persisted_data`
upgrades rows older versions wrote -- states, visibility, source links -- and
used to pass every `post_drafts` and `published_posts` body through
`enforce_body_length` with the `.env` range on every start. That broke the
promise of `edit_draft` (a human's text is stored as typed), changed published
site text on a deploy, and would cut every post written under an owner's own
length range back to the `.env` maximum.
"""

from __future__ import annotations

from pathlib import Path

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.service import AINewsService

LONG_EDIT = "Правка модератора на длинный текст. " * 70  # ~2500 characters
SHORT_EDIT = "Короткая правка модератора."
LONG_EN = "A long English edition sentence. " * 80


def _service(settings: Settings) -> AINewsService:
    return AINewsService(settings=settings, db=Database(settings.sqlite_path), generator=ContentGenerator(settings))


def _bodies(service: AINewsService, table: str) -> list[tuple[str, str | None]]:
    return [
        (row["body_ru"], row["body_en"])
        for row in service.db.conn.execute(f"SELECT body_ru, body_en FROM {table} ORDER BY rowid")
    ]


def test_a_start_keeps_every_stored_body_as_it_is(settings: Settings, sample_raw_items, tmp_path: Path) -> None:
    settings = settings.model_copy(update={"sqlite_path": str(tmp_path / "start.db")})
    service = _service(settings)
    long_draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-10-19")
    short_draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-10-20")
    with service.db.lock:
        service.db.conn.execute(
            "UPDATE post_drafts SET body_ru = ?, body_en = ? WHERE draft_id = ?",
            (LONG_EDIT, LONG_EN, long_draft.draft_id),
        )
        service.db.conn.execute(
            "UPDATE post_drafts SET body_ru = ? WHERE draft_id = ?",
            (SHORT_EDIT, short_draft.draft_id),
        )
        service.db.conn.commit()
    service.moderate(long_draft.draft_id, request_id="approve-long", action="approve", actor="moderator")
    assert service.publish_if_approved(long_draft.draft_id, "2026-10-19") == "published"

    drafts_before = _bodies(service, "post_drafts")
    published_before = _bodies(service, "published_posts")
    assert (LONG_EDIT, LONG_EN) in drafts_before
    assert any(ru == SHORT_EDIT for ru, _ in drafts_before)
    assert any(ru == LONG_EDIT for ru, _ in published_before)

    service._reconcile_persisted_data()
    assert _bodies(service, "post_drafts") == drafts_before
    assert _bodies(service, "published_posts") == published_before

    restarted = _service(settings)
    assert _bodies(restarted, "post_drafts") == drafts_before
    assert _bodies(restarted, "published_posts") == published_before
