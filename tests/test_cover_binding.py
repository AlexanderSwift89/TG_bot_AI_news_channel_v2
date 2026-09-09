"""Every generated cover is bound to the material it was generated for.

`post_images` is keyed by content hash and says nothing about ownership, which
made the answer to "which post is this cover for" a reverse lookup through three
`image_url` columns -- and unanswerable at all for a cover that had since been
replaced. `post_image_links` records the binding as the cover is stored, so the
history survives the regeneration that supersedes it.
"""

from __future__ import annotations

import base64
from dataclasses import replace
from datetime import datetime

from fastapi.testclient import TestClient

from app.models import RawNewsItem
from app.moderation_api import build_app
from app.service import IMAGE_OWNER_DIGEST, IMAGE_OWNER_DRAFT, AINewsService

# 2026-08-03..05 are Monday-Wednesday; 2026-08-09 is the Sunday they roll up into.
WEEK_KEY = "2026-08-09"
WEEKDAYS = ("2026-08-03", "2026-08-04", "2026-08-05")


def publish_week(
    service: AINewsService, items: list[RawNewsItem], dates: tuple[str, ...]
) -> None:
    for post_date in dates:
        dated = [
            replace(item, published_at=datetime.fromisoformat(f"{post_date}T12:00:00"))
            for item in items
        ]
        draft = service.ingest_and_prepare(dated, scheduled_post_date=post_date)
        service.moderate(
            draft_id=draft.draft_id,
            request_id=f"binding-approve-{post_date}",
            action="approve",
            actor="moderator",
        )
        assert service.publish_if_approved(draft.draft_id, post_date) == "published"


def cover_payload(marker: bytes) -> str:
    return f"data:image/png;base64,{base64.b64encode(marker).decode('ascii')}"


def stub_cover(service: AINewsService, monkeypatch, value: str | None, prompt: str = "") -> None:
    """Stand in for the image provider, keeping the prompt it reports.

    The prompt is what the binding stores beside the bytes, so a stub that did
    not set one would let the columns under test stay empty and still pass.
    """

    def fake_generate_image(post_text, topic, *, guidance=None, prompt_override=None):
        service.generator.last_image_prompt = prompt_override or prompt or None
        service.generator.last_image_prompt_source = "moderator" if prompt_override else "llm"
        service.generator.last_image_provider = "yandexart"
        return value

    monkeypatch.setattr(service.generator, "generate_image", fake_generate_image)


def test_a_generated_cover_records_the_draft_it_was_made_for(
    service: AINewsService,
    sample_raw_items,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)

    history = service.cover_history(IMAGE_OWNER_DRAFT, draft.draft_id)
    assert len(history) == 1
    assert history[0]["image_url"] == draft.image_url
    # The offline provider builds its prompt from a local template, and that is
    # what the binding must say -- not a guess and not an empty string.
    assert history[0]["prompt_source"] == "local"
    assert history[0]["image_prompt"]


def test_regenerating_a_cover_keeps_the_one_it_replaced_in_the_history(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    original = draft.image_url

    stub_cover(service, monkeypatch, cover_payload(b"second"), prompt="second prompt")
    service.regenerate_draft_image(
        draft_id=draft.draft_id, request_id="cover-history-1", actor="moderator"
    )

    history = service.cover_history(IMAGE_OWNER_DRAFT, draft.draft_id)
    assert len(history) == 2
    # Newest first: the cover in force is the head of the list.
    assert history[0]["image_prompt"] == "second prompt"
    assert history[1]["image_url"] == original


def test_two_drafts_never_share_one_binding_even_with_identical_bytes(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    """Deduplicated bytes are still two covers, one per material.

    `post_images.sha256` is unique, so a cover that comes back byte-identical is
    stored once. That is a storage decision, not an editorial one: each draft
    still gets its own binding, and asking either of them for its covers must not
    return the other's.
    """

    first = service.ingest_and_prepare(sample_raw_items)
    stub_cover(service, monkeypatch, cover_payload(b"shared"), prompt="shared prompt")
    service.regenerate_draft_image(
        draft_id=first.draft_id, request_id="shared-1", actor="moderator"
    )
    second = service.ingest_and_prepare(sample_raw_items)
    service.regenerate_draft_image(
        draft_id=second.draft_id, request_id="shared-2", actor="moderator"
    )

    first_history = service.cover_history(IMAGE_OWNER_DRAFT, first.draft_id)
    second_history = service.cover_history(IMAGE_OWNER_DRAFT, second.draft_id)
    assert first_history[0]["image_url"] == second_history[0]["image_url"]
    assert {entry["image_url"] for entry in first_history} != {
        entry["image_url"] for entry in second_history
    }


def test_publishing_does_not_split_a_cover_from_its_draft(
    service: AINewsService,
    sample_raw_items,
) -> None:
    """A publication shares its draft's id, so it shares its cover history."""

    draft = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date="2026-08-03"
    )
    service.moderate(
        draft_id=draft.draft_id,
        request_id="publish-approve",
        action="approve",
        actor="moderator",
    )
    assert service.publish_if_approved(draft.draft_id, "2026-08-03") == "published"

    row = service.db.conn.execute(
        "SELECT image_url FROM published_posts WHERE draft_id = ?", (draft.draft_id,)
    ).fetchone()
    history = service.cover_history(IMAGE_OWNER_DRAFT, draft.draft_id)
    assert [entry["image_url"] for entry in history] == [row["image_url"]]


def test_a_digest_cover_is_bound_to_its_week(
    service: AINewsService,
    sample_raw_items,
) -> None:
    publish_week(service, sample_raw_items, WEEKDAYS)
    service.build_weekly_digest(WEEK_KEY, list(WEEKDAYS))

    history = service.cover_history(IMAGE_OWNER_DIGEST, WEEK_KEY)
    assert len(history) == 1
    row = service.db.conn.execute(
        "SELECT image_url FROM weekly_summaries WHERE week_key = ?", (WEEK_KEY,)
    ).fetchone()
    assert history[0]["image_url"] == row["image_url"]


def test_the_console_reads_a_drafts_cover_history_over_http(
    settings,
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    stub_cover(service, monkeypatch, cover_payload(b"api"), prompt="api prompt")
    service.regenerate_draft_image(
        draft_id=draft.draft_id, request_id="api-cover-1", actor="moderator"
    )
    client = TestClient(build_app(settings=settings, service=service))
    headers = {"X-Moderator-Token": settings.moderator_token}

    assert client.get(f"/api/moderation/{draft.draft_id}/images").status_code == 401

    response = client.get(f"/api/moderation/{draft.draft_id}/images", headers=headers)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["owner_kind"] == "draft"
    assert payload["owner_id"] == draft.draft_id
    assert len(payload["items"]) == 2
    assert payload["items"][0]["image_prompt"] == "api prompt"
    # Absolute, like every other cover reference in an API answer: the console is
    # served from a different origin than the API in production.
    assert payload["items"][0]["image_url"].startswith(
        settings.public_api_base_url.rstrip("/")
    )
    # The bytes behind the reference are actually retrievable.
    image_id = payload["items"][0]["image_id"]
    assert client.get(f"/api/images/{image_id}").status_code == 200

    assert client.get("/api/moderation/missing-draft/images", headers=headers).status_code == 404


def test_the_migration_binds_covers_that_predate_the_link_table(tmp_path) -> None:
    """A database written before `post_image_links` gets its bindings backfilled.

    Built by hand rather than through the service: the point is a schema that
    already carries rows, which is what production looked like the moment before
    this feature shipped.
    """

    import sqlite3

    from app.db import Database

    path = str(tmp_path / "legacy.sqlite3")
    raw = sqlite3.connect(path)
    raw.executescript(
        """
        CREATE TABLE post_drafts (
          draft_id TEXT PRIMARY KEY,
          state TEXT NOT NULL,
          body_ru TEXT NOT NULL,
          body_en TEXT,
          image_url TEXT,
          source_links_json TEXT NOT NULL,
          created_at TEXT NOT NULL,
          moderation_deadline_at TEXT NOT NULL,
          regenerate_attempts INTEGER NOT NULL DEFAULT 0,
          skip_reason TEXT,
          metadata_json TEXT NOT NULL DEFAULT '{}'
        );
        CREATE TABLE post_images (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          sha256 TEXT NOT NULL UNIQUE,
          media_type TEXT NOT NULL,
          bytes BLOB NOT NULL,
          created_at TEXT NOT NULL
        );
        INSERT INTO post_images(id, sha256, media_type, bytes, created_at)
        VALUES(7, 'deadbeef', 'image/png', X'00', '2026-08-01T00:00:00');
        INSERT INTO post_drafts(
          draft_id, state, body_ru, image_url, source_links_json,
          created_at, moderation_deadline_at
        )
        VALUES('legacy-1', 'approved', 'text', '/api/images/7', '[]',
               '2026-08-01T00:00:00', '2026-08-01T01:00:00');
        """
    )
    raw.commit()
    raw.close()

    db = Database(path)
    db.init_schema()

    rows = db.images_for_owner("draft", "legacy-1")
    assert [row["image_id"] for row in rows] == [7]
    # The prompt was never stored for these, and `NULL` says exactly that where an
    # invented one would lie about what produced the bytes.
    assert rows[0]["image_prompt"] is None


def test_an_inherited_cover_is_still_bound_to_the_draft_that_shows_it(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    """A regeneration whose image provider failed keeps the parent's cover.

    That cover is genuinely the new draft's -- it is what readers see under it --
    so leaving it unbound is the one state where "every cover is bound to its
    post" stops being true: the gallery would be empty while a cover is on
    screen. It is bound, and `prompt_source` says the draft inherited it rather
    than commissioning it, so the history never claims this text produced it.
    """

    parent = service.ingest_and_prepare(sample_raw_items)
    monkeypatch.setattr(service.generator, "generate_image", lambda *_a, **_k: None)

    child = service.ingest_and_prepare(
        sample_raw_items,
        parent_draft_id=parent.draft_id,
        fallback_image_url=parent.image_url,
    )

    assert child.metadata["image_fallback"] == "inherited_parent_cover"
    history = service.cover_history(IMAGE_OWNER_DRAFT, child.draft_id)
    assert [entry["image_url"] for entry in history] == [child.image_url]
    assert history[0]["prompt_source"] == "inherited"
    # The prompt describes the bytes, so it travels with them; the parent's own
    # binding still records that *it* commissioned them.
    assert history[0]["image_prompt"]
    parent_history = service.cover_history(IMAGE_OWNER_DRAFT, parent.draft_id)
    assert parent_history[0]["prompt_source"] == "local"
