from __future__ import annotations

import json

import pytest

from app.content_generation import (
    WEEKLY_DIGEST_HEADER,
    WEEKLY_DIGEST_HEADER_EN,
    ContentGenerator,
)
from app.db import Database
from app.models import RawNewsItem
from app.service import AINewsService


def test_local_translation_is_deterministic_and_english(service: AINewsService) -> None:
    body = "Заголовок дня\n\nПервый абзац.\n\nЧто это значит для индустрии:\nВывод."

    first = service.generator.translate_to_en(body)
    second = service.generator.translate_to_en(body)

    assert first == second
    assert service.generator.last_translation_provider == "local"
    # The offline stand-in must not pass itself off as a real translation.
    assert "offline English edition" in first
    assert service.settings.post_body_min_chars <= len(first) <= service.settings.post_body_max_chars


def test_digest_translation_keeps_its_own_english_marker(service: AINewsService) -> None:
    body = f"{WEEKLY_DIGEST_HEADER}\n\nРусский текст дайджеста недели."

    translated = service.generator.translate_to_en(body, digest=True)

    assert translated.startswith(WEEKLY_DIGEST_HEADER_EN)
    assert WEEKLY_DIGEST_HEADER not in translated


def test_draft_carries_the_english_edition(
    service: AINewsService,
    sample_raw_items: list[RawNewsItem],
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-01-05")

    assert draft.body_en
    assert draft.body_en != draft.body_ru
    row = service.db.conn.execute(
        "SELECT body_ru, body_en, metadata_json FROM post_drafts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()
    assert row["body_en"] == draft.body_en
    metadata = json.loads(row["metadata_json"])
    assert metadata["translation_provider"] == "local"
    assert metadata["topic_label_en"]
    assert draft.body_ru.startswith(f"{metadata['topic_label']}:")
    assert draft.body_en.startswith(f"{metadata['topic_label_en']}:")
    assert "translation_error" not in metadata


def test_publication_copies_both_editions(
    service: AINewsService,
    sample_raw_items: list[RawNewsItem],
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-01-05")
    service.moderate(draft.draft_id, "req-approve", "approve", "tester")
    service.publish_if_approved(draft.draft_id, "2026-01-05")

    row = service.db.conn.execute(
        "SELECT body_ru, body_en FROM published_posts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()
    assert row["body_ru"] == draft.body_ru
    assert row["body_en"] == draft.body_en


def test_required_translation_blocks_the_draft(
    service: AINewsService,
    sample_raw_items: list[RawNewsItem],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(service.generator, "translate_to_en", lambda *args, **kwargs: None)
    monkeypatch.setattr(service.generator, "last_translation_error", "provider is down", raising=False)

    with pytest.raises(ValueError, match="translation failed"):
        service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-01-05")

    stored = service.db.conn.execute("SELECT COUNT(*) AS total FROM post_drafts").fetchone()
    assert stored["total"] == 0


def test_optional_translation_keeps_the_draft_and_records_the_reason(
    settings,
    sample_raw_items: list[RawNewsItem],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relaxed = settings.model_copy(update={"translation_required": False})
    service = AINewsService(
        settings=relaxed,
        db=Database(relaxed.sqlite_path),
        generator=ContentGenerator(settings=relaxed),
    )
    monkeypatch.setattr(service.generator, "translate_to_en", lambda *args, **kwargs: None)
    monkeypatch.setattr(service.generator, "last_translation_error", "provider is down", raising=False)

    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-01-05")

    assert draft.body_en is None
    metadata = json.loads(
        service.db.conn.execute(
            "SELECT metadata_json FROM post_drafts WHERE draft_id = ?",
            (draft.draft_id,),
        ).fetchone()["metadata_json"]
    )
    assert metadata["translation_error"] == "provider is down"


def test_weekly_digest_stores_the_english_edition(
    service: AINewsService,
    sample_raw_items: list[RawNewsItem],
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-01-05")
    service.moderate(draft.draft_id, "req-approve", "approve", "tester")
    service.publish_if_approved(draft.draft_id, "2026-01-05")

    service.build_weekly_digest("2026-01-11", ["2026-01-05"])

    row = service.db.conn.execute(
        "SELECT body_ru, body_en, metadata_json FROM weekly_summaries WHERE week_key = ?",
        ("2026-01-11",),
    ).fetchone()
    assert row["body_ru"].startswith(WEEKLY_DIGEST_HEADER)
    assert row["body_en"].startswith(WEEKLY_DIGEST_HEADER_EN)
    assert json.loads(row["metadata_json"])["translation_provider"] == "local"


def test_legacy_row_without_translation_survives_startup(
    service: AINewsService,
    sample_raw_items: list[RawNewsItem],
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-01-05")
    service.db.conn.execute(
        "UPDATE post_drafts SET body_en = NULL WHERE draft_id = ?",
        (draft.draft_id,),
    )
    service.db.conn.commit()

    # Reconciliation must never call a provider at startup; the row stays as-is.
    service._reconcile_persisted_data()

    row = service.db.conn.execute(
        "SELECT body_en FROM post_drafts WHERE draft_id = ?",
        (draft.draft_id,),
    ).fetchone()
    assert row["body_en"] is None
