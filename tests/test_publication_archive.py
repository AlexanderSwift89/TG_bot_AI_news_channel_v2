from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.calendar_logic import week_key_for_date
from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.models import RawNewsItem
from app.moderation_api import build_app
from app.service import AINewsService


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


def test_legacy_schema_migration_preserves_rows_and_reconciles_public_duplicates(tmp_path) -> None:
    path = str(tmp_path / "legacy.sqlite3")
    db = Database(path)
    db.conn.execute(
        """
        CREATE TABLE published_posts (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          draft_id TEXT NOT NULL UNIQUE,
          post_date TEXT NOT NULL,
          body_ru TEXT NOT NULL,
          image_url TEXT NOT NULL,
          source_links_json TEXT NOT NULL,
          created_at TEXT NOT NULL
        )
        """
    )
    for draft_id in ("old", "new"):
        db.conn.execute(
            """
            INSERT INTO published_posts(
              draft_id, post_date, body_ru, image_url, source_links_json, created_at
            ) VALUES(?, '2026-08-03', 'body', 'image', '[]', '2026-08-03T09:00:00')
            """,
            (draft_id,),
        )
    db.conn.commit()
    settings = Settings(
        sqlite_path=path,
        moderator_token="test-token",
        content_provider="local",
        image_provider="local",
        source_provider="local",
    )
    AINewsService(settings, db, ContentGenerator(settings))

    rows = db.conn.execute(
        "SELECT draft_id, visibility FROM published_posts ORDER BY id"
    ).fetchall()
    assert [(row["draft_id"], row["visibility"]) for row in rows] == [
        ("old", "unpublished"),
        ("new", "public"),
    ]
    with pytest.raises(sqlite3.IntegrityError):
        db.conn.execute(
            """
            INSERT INTO published_posts(
              draft_id, post_date, body_ru, image_url, source_links_json, created_at, visibility
            ) VALUES('third', '2026-08-03', 'body', 'image', '[]', '2026-08-03T10:00:00', 'public')
            """
        )


def test_legacy_digest_is_migrated_to_published_state(tmp_path) -> None:
    path = str(tmp_path / "legacy-digest.sqlite3")
    db = Database(path)
    db.conn.execute(
        """
        CREATE TABLE weekly_summaries (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          week_key TEXT NOT NULL UNIQUE,
          body_ru TEXT NOT NULL,
          image_url TEXT,
          source_links_json TEXT NOT NULL,
          created_at TEXT NOT NULL,
          visibility TEXT NOT NULL DEFAULT 'public',
          metadata_json TEXT NOT NULL DEFAULT '{}'
        )
        """
    )
    db.conn.execute(
        """
        INSERT INTO weekly_summaries(
          week_key, body_ru, image_url, source_links_json, created_at, visibility
        ) VALUES('2026-08-09', 'digest', 'image', '[]', '2026-08-09T09:00:00', 'public')
        """
    )
    db.conn.execute(
        """
        INSERT INTO weekly_summaries(
          week_key, body_ru, image_url, source_links_json, created_at, visibility
        ) VALUES('2026-08-16', 'draft digest', 'image', '[]', '2026-08-16T09:00:00', 'unpublished')
        """
    )
    db.conn.commit()
    settings = Settings(
        sqlite_path=path,
        moderator_token="test-token",
        content_provider="local",
        image_provider="local",
        source_provider="local",
    )

    AINewsService(settings, db, ContentGenerator(settings))

    rows = db.conn.execute(
        "SELECT week_key, state, visibility FROM weekly_summaries ORDER BY week_key"
    ).fetchall()
    assert [(row["week_key"], row["state"], row["visibility"]) for row in rows] == [
        ("2026-08-09", "published", "public"),
        ("2026-08-16", "awaiting_moderation", "unpublished"),
    ]


def test_unpublish_is_soft_and_private_by_direct_link(
    service: AINewsService,
    settings,
    sample_raw_items,
) -> None:
    draft_id = publish_for_date(service, sample_raw_items, "2026-08-03", "soft")
    post_id = service.db.conn.execute(
        "SELECT id FROM published_posts WHERE draft_id = ?",
        (draft_id,),
    ).fetchone()["id"]

    assert service.unpublish(draft_id, "unpublish-soft", "moderator") == "awaiting_moderation"
    row = service.db.conn.execute(
        "SELECT visibility FROM published_posts WHERE id = ?",
        (post_id,),
    ).fetchone()
    assert row["visibility"] == "unpublished"

    client = TestClient(build_app(settings=settings, service=service))
    assert client.get(f"/api/public/posts/{post_id}").status_code == 404
    assert client.get("/api/public/posts/latest").json()["item"] is None


def test_hide_restore_and_publish_keep_one_public_post_per_date(service: AINewsService,
    settings,
    sample_raw_items,
    signed_client,
) -> None:
    first_id = publish_for_date(service, sample_raw_items, "2026-08-04", "first")
    post_id = service.db.conn.execute(
        "SELECT id FROM published_posts WHERE draft_id = ?",
        (first_id,),
    ).fetchone()["id"]
    client = signed_client(build_app(settings=settings, service=service), service)
    headers = {"X-Moderator-Token": settings.moderator_token}
    hidden = client.post(
        f"/api/moderation/{first_id}/hide",
        headers=headers,
        json={"request_id": "hide-first"},
    )
    assert hidden.status_code == 200
    assert hidden.json()["visibility"] == "hidden"
    assert client.get(f"/api/public/posts/{post_id}").status_code == 404
    restored = client.post(
        f"/api/moderation/{first_id}/restore",
        headers=headers,
        json={"request_id": "restore-first"},
    )
    assert restored.status_code == 200
    assert restored.json()["visibility"] == "public"

    second_id = publish_for_date(service, sample_raw_items, "2026-08-04", "second")
    rows = service.db.conn.execute(
        """
        SELECT draft_id, visibility
        FROM published_posts
        WHERE post_date = '2026-08-04'
        ORDER BY id
        """
    ).fetchall()
    assert [(row["draft_id"], row["visibility"]) for row in rows] == [
        (first_id, "unpublished"),
        (second_id, "public"),
    ]

    service.hide(first_id, "hide-old", "moderator")
    assert service.restore(first_id, "restore-old", "moderator") == "public"
    public_count = service.db.conn.execute(
        """
        SELECT COUNT(*) AS count
        FROM published_posts
        WHERE post_date = '2026-08-04' AND visibility = 'public'
        """
    ).fetchone()["count"]
    assert public_count == 1


def test_allowed_actions_follow_publication_visibility(
    service: AINewsService,
    settings,
    sample_raw_items,
) -> None:
    draft_id = publish_for_date(service, sample_raw_items, "2026-08-07", "actions")
    client = TestClient(build_app(settings=settings, service=service))
    headers = {"X-Moderator-Token": settings.moderator_token}

    def load_item() -> dict[str, object]:
        response = client.get("/api/moderation/pending", headers=headers)
        assert response.status_code == 200
        return next(item for item in response.json()["items"] if item["draft_id"] == draft_id)

    public_item = load_item()
    assert public_item["state"] == "published"
    assert set(public_item["allowed_actions"]) == {
        "edit",
        "hide",
        "regenerate",
        "regenerate_image",
        "select_image",
        "regenerate_translation",
        "review",
        "unpublish",
    }

    assert service.hide(draft_id, "actions-hide", "moderator") == "hidden"
    hidden_item = load_item()
    assert hidden_item["publication_visibility"] == "hidden"
    assert set(hidden_item["allowed_actions"]) == {
        "edit",
        "regenerate",
        "regenerate_image",
        "select_image",
        "regenerate_translation",
        "review",
        "restore",
    }

    assert service.restore(draft_id, "actions-restore", "moderator") == "public"
    assert service.unpublish(draft_id, "actions-unpublish", "moderator") == "awaiting_moderation"
    unpublished_item = load_item()
    assert unpublished_item["state"] == "awaiting_moderation"
    assert unpublished_item["publication_visibility"] == "unpublished"
    assert set(unpublished_item["allowed_actions"]) == {
        "approve",
        "edit",
        "hide",
        "regenerate",
        "regenerate_image",
        "select_image",
        "regenerate_translation",
        "review",
        "reject",
    }


def test_regenerate_published_post_uses_original_day_corpus_without_live_fetch(
    monkeypatch,
    service: AINewsService,
    sample_raw_items,
) -> None:
    draft_id = publish_for_date(service, sample_raw_items, "2026-08-05", "regen")
    monkeypatch.setattr(
        service.sources,
        "fetch_rss",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("live RSS used")),
    )
    monkeypatch.setattr(
        service.sources,
        "fetch_gnews",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("live GNews used")),
    )

    result = service.moderate_with_result(
        draft_id,
        request_id="regenerate-historical",
        action="regenerate",
        actor="moderator",
    )
    replacement = service.db.conn.execute(
        "SELECT scheduled_post_date, parent_draft_id FROM post_drafts WHERE draft_id = ?",
        (result["effective_draft_id"],),
    ).fetchone()
    assert replacement["scheduled_post_date"] == "2026-08-05"
    assert replacement["parent_draft_id"] == draft_id
    original = service.db.conn.execute(
        """
        SELECT d.state, p.visibility
        FROM post_drafts d JOIN published_posts p ON p.draft_id = d.draft_id
        WHERE d.draft_id = ?
        """,
        (draft_id,),
    ).fetchone()
    assert (original["state"], original["visibility"]) == ("superseded", "public")
    assert service.unpublish(draft_id, "unpublish-regenerated-parent", "moderator") == "awaiting_moderation"


def test_regenerate_reports_empty_historical_corpus(
    service: AINewsService,
    sample_raw_items,
) -> None:
    draft_id = publish_for_date(service, sample_raw_items, "2026-08-06", "empty")
    service.db.conn.execute("DELETE FROM news_normalized")
    service.db.conn.execute("DELETE FROM news_raw")
    service.db.conn.commit()

    with pytest.raises(ValueError, match="news corpus is empty for 2026-08-06"):
        service.moderate_with_result(
            draft_id,
            request_id="regenerate-empty",
            action="regenerate",
            actor="moderator",
        )
    assert service.db.conn.execute(
        "SELECT state FROM post_drafts WHERE draft_id = ?",
        (draft_id,),
    ).fetchone()["state"] == "published"


def test_week_page_contains_only_public_daily_posts_and_public_digest(
    service: AINewsService,
    settings,
    sample_raw_items,
) -> None:
    # Anchor the archive relative to the current week so that `weeks/current` always has to
    # fall back to a past week, whatever calendar date the suite runs on.
    current_sunday = week_key_for_date(datetime.now(tz=ZoneInfo(settings.timezone)).date())
    archive_sunday = current_sunday - timedelta(days=21)
    gap_sundays = [archive_sunday + timedelta(days=7), archive_sunday + timedelta(days=14)]
    later_sunday = current_sunday + timedelta(days=7)
    archive_week = [(archive_sunday - timedelta(days=6 - offset)).isoformat() for offset in range(5)]
    archive_key = archive_sunday.isoformat()

    monday_id = publish_for_date(service, sample_raw_items, archive_week[0], "week-mon")
    publish_for_date(service, sample_raw_items, archive_week[1], "week-tue")
    publish_for_date(
        service,
        sample_raw_items,
        (later_sunday - timedelta(days=6)).isoformat(),
        "week-next",
    )
    service.build_weekly_digest(archive_key, archive_week)
    service.moderate_weekly_digest(
        archive_key,
        request_id="archive-digest-approve",
        action="approve",
        actor="moderator",
    )
    service.publish_weekly_digest(
        archive_key,
        request_id="archive-digest-publish",
        actor="moderator",
    )
    client = TestClient(build_app(settings=settings, service=service))

    page = client.get(f"/api/public/weeks/{archive_key}")
    assert page.status_code == 200
    posts = page.json()["posts"]
    digest = page.json()["digest"]
    assert [item["post_date"] for item in posts] == list(reversed(archive_week[:2]))
    assert digest["week_key"] == archive_key
    assert all(item["post_date"] < archive_key for item in posts)
    feed = [("digest", digest["week_key"])] + [("post", item["post_date"]) for item in posts]
    feed.sort(key=lambda pair: pair[1], reverse=True)
    assert feed[0] == ("digest", archive_key)
    monday_body = next(item["body_ru"] for item in posts if item["post_date"] == archive_week[0])
    assert page.json()["previous_week_key"] is None
    assert page.json()["next_week_key"] == later_sunday.isoformat()
    assert page.json()["is_current"] is False
    current = client.get("/api/public/weeks/current")
    assert current.status_code == 200
    assert current.json()["week_key"] == archive_key
    assert current.json()["is_current"] is False
    assert client.get("/api/public/digest/latest").status_code == 200
    assert client.get(f"/api/public/digest/{archive_key}").status_code == 200
    assert client.get(f"/api/public/digest/{gap_sundays[0].isoformat()}").status_code == 404

    service.hide(monday_id, "hide-week-monday", "moderator")
    refreshed = client.get(f"/api/public/weeks/{archive_key}").json()
    assert [item["post_date"] for item in refreshed["posts"]] == archive_week[1:2]
    assert refreshed["digest"] is None
    moderated_digest = service.db.conn.execute(
        """
        SELECT state, visibility, body_ru
        FROM weekly_summaries
        WHERE week_key = ?
        """,
        (archive_key,),
    ).fetchone()
    assert (moderated_digest["state"], moderated_digest["visibility"]) == (
        "awaiting_moderation",
        "unpublished",
    )
    assert monday_body not in moderated_digest["body_ru"]

    for gap_sunday in gap_sundays:
        assert client.get(f"/api/public/weeks/{gap_sunday.isoformat()}").status_code == 404
    next_page = client.get(f"/api/public/weeks/{later_sunday.isoformat()}")
    assert next_page.status_code == 200
    assert next_page.json()["previous_week_key"] == archive_key
    assert next_page.json()["next_week_key"] is None


def test_empty_archive_has_no_navigation_and_empty_week_is_not_addressable(
    service: AINewsService,
    settings,
) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    current = client.get("/api/public/weeks/current")
    assert current.status_code == 200
    payload = current.json()
    assert payload["is_empty"] is True
    assert payload["previous_week_key"] is None
    assert payload["next_week_key"] is None
    assert client.get(f"/api/public/weeks/{payload['week_key']}").status_code == 404
