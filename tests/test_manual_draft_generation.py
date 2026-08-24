from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.moderation_api import build_app
from app.service import AINewsService


def local_now(service: AINewsService, *, weekday: bool = True) -> datetime:
    """A fixed moment before the draft window (PUBLISH_TIME 09:00 minus 3h) opens."""
    day = 3 if weekday else 1  # 2026-08-03 is Monday, 2026-08-01 is Saturday
    return datetime(2026, 8, day, 5, 30, tzinfo=ZoneInfo(service.settings.timezone))


def test_manual_generation_creates_draft_before_the_draft_window(service: AINewsService) -> None:
    now = local_now(service)
    assert service.run_scheduler_tick(now=now)["action"] == "waiting_draft_window"

    result = service.generate_daily_draft_now(now=now)

    assert result["state"] == "awaiting_moderation"
    assert result["post_date"] == "2026-08-03"
    row = service.db.conn.execute(
        "SELECT scheduled_post_date FROM post_drafts WHERE draft_id = ?",
        (result["draft_id"],),
    ).fetchone()
    assert row["scheduled_post_date"] == "2026-08-03"


def test_manual_generation_is_reused_by_the_scheduler(service: AINewsService) -> None:
    now = local_now(service)
    manual = service.generate_daily_draft_now(now=now)

    at_publish_time = now.replace(hour=9, minute=0)
    tick = service.run_scheduler_tick(now=at_publish_time)

    assert tick["draft_id"] == manual["draft_id"]
    count = service.db.conn.execute(
        "SELECT COUNT(*) AS count FROM post_drafts WHERE scheduled_post_date = ?",
        ("2026-08-03",),
    ).fetchone()["count"]
    assert count == 1


def test_repeated_generation_adds_a_version_instead_of_failing(service: AINewsService) -> None:
    now = local_now(service)
    first = service.generate_daily_draft_now(now=now)

    second = service.generate_daily_draft_now(now=now)

    assert second["draft_id"] != first["draft_id"]
    assert second["previous_draft_id"] == first["draft_id"]
    assert second["state"] == "awaiting_moderation"
    # The replaced version is kept and stays reopenable, nothing is deleted.
    assert service._draft_state(first["draft_id"]) == "superseded"
    rows = service.db.conn.execute(
        """
        SELECT draft_id, state, parent_draft_id, regenerate_attempts
        FROM post_drafts WHERE scheduled_post_date = ? ORDER BY created_at
        """,
        ("2026-08-03",),
    ).fetchall()
    assert len(rows) == 2
    assert rows[1]["parent_draft_id"] == first["draft_id"]
    assert rows[1]["regenerate_attempts"] == 1
    # Only the newest version stays in the moderation queue for that date.
    assert service._existing_daily_draft("2026-08-03") == second["draft_id"]

    third = service.generate_daily_draft_now(now=now)
    assert third["previous_draft_id"] == second["draft_id"]
    assert service._draft_state(second["draft_id"]) == "superseded"


def test_manual_generation_still_refuses_non_daily_days(service: AINewsService) -> None:
    with pytest.raises(ValueError, match="daily post is not scheduled for 2026-08-01"):
        service.generate_daily_draft_now(now=local_now(service, weekday=False))


def test_regeneration_keeps_the_previous_draft_when_generation_fails(
    service: AINewsService,
    monkeypatch,
) -> None:
    now = local_now(service)
    first = service.generate_daily_draft_now(now=now)

    def fail(*_args: object, **_kwargs: object) -> None:
        raise ValueError("image generation failed: provider unreachable")

    monkeypatch.setattr(service, "ingest_from_sources", fail)
    with pytest.raises(ValueError, match="provider unreachable"):
        service.generate_daily_draft_now(now=now)

    assert service._draft_state(first["draft_id"]) == "awaiting_moderation"
    assert service._existing_daily_draft("2026-08-03") == first["draft_id"]
    assert service.last_pipeline_error is not None


def test_regenerated_draft_inherits_the_previous_cover(
    service: AINewsService,
    monkeypatch,
) -> None:
    now = local_now(service)
    first = service.generate_daily_draft_now(now=now)
    parent_cover = service._draft_cover_url(first["draft_id"])
    assert parent_cover

    monkeypatch.setattr(service.generator, "generate_image", lambda *args, **kwargs: None)
    second = service.generate_daily_draft_now(now=now)

    row = service.db.conn.execute(
        "SELECT image_url, metadata_json FROM post_drafts WHERE draft_id = ?",
        (second["draft_id"],),
    ).fetchone()
    assert row["image_url"] == parent_cover
    assert "inherited_parent_cover" in row["metadata_json"]


def test_generation_after_publication_creates_a_replacement_draft(
    service: AINewsService,
) -> None:
    now = local_now(service)
    first = service.generate_daily_draft_now(now=now)
    service.moderate(
        draft_id=first["draft_id"],
        request_id="publish-before-regenerate-1",
        action="approve",
        actor="moderator",
    )
    assert service.publish_if_approved(first["draft_id"], "2026-08-03") == "published"

    second = service.generate_daily_draft_now(now=now)

    assert second["previous_draft_id"] == first["draft_id"]
    assert service._draft_state(first["draft_id"]) == "superseded"
    # The published post stays visible until the replacement is approved and published.
    visibility = service.db.conn.execute(
        "SELECT visibility FROM published_posts WHERE draft_id = ?",
        (first["draft_id"],),
    ).fetchone()["visibility"]
    assert visibility == "public"

    service.moderate(
        draft_id=second["draft_id"],
        request_id="publish-after-regenerate-1",
        action="approve",
        actor="moderator",
    )
    assert service.publish_if_approved(second["draft_id"], "2026-08-03") == "published"
    public_posts = service.db.conn.execute(
        "SELECT COUNT(*) AS count FROM published_posts WHERE post_date = ? AND visibility = 'public'",
        ("2026-08-03",),
    ).fetchone()["count"]
    assert public_posts == 1


def test_generate_endpoint_requires_auth_and_regenerates_on_repeat(
    settings,
    service: AINewsService,
    monkeypatch,
) -> None:
    now = local_now(service)
    monkeypatch.setattr(service, "_resolve_local_now", lambda value=None: now)
    client = TestClient(build_app(settings=settings, service=service))
    headers = {"X-Moderator-Token": settings.moderator_token}

    assert client.post("/api/moderation/generate").status_code == 401

    created = client.post("/api/moderation/generate", headers=headers)
    assert created.status_code == 200
    assert created.json()["state"] == "awaiting_moderation"
    assert created.json()["post_date"] == "2026-08-03"
    assert created.json()["previous_draft_id"] is None

    repeated = client.post("/api/moderation/generate", headers=headers)
    assert repeated.status_code == 200
    assert repeated.json()["draft_id"] != created.json()["draft_id"]
    assert repeated.json()["previous_draft_id"] == created.json()["draft_id"]
    assert "superseded" in repeated.json()["message"]

    # The queue keeps both versions, newest first, so the previous one can still be reopened.
    pending = client.get("/api/moderation/pending", headers=headers).json()
    states = {item["draft_id"]: item["state"] for item in pending["items"]}
    assert [item["draft_id"] for item in pending["items"]] == [
        repeated.json()["draft_id"],
        created.json()["draft_id"],
    ]
    assert states[repeated.json()["draft_id"]] == "awaiting_moderation"
    assert states[created.json()["draft_id"]] == "superseded"
    assert "reopen" in next(
        item["allowed_actions"]
        for item in pending["items"]
        if item["draft_id"] == created.json()["draft_id"]
    )


def test_generate_endpoint_reports_non_daily_day_as_conflict(
    settings,
    service: AINewsService,
    monkeypatch,
) -> None:
    saturday = local_now(service, weekday=False)
    monkeypatch.setattr(service, "_resolve_local_now", lambda value=None: saturday)
    client = TestClient(build_app(settings=settings, service=service))

    response = client.post(
        "/api/moderation/generate",
        headers={"X-Moderator-Token": settings.moderator_token},
    )

    assert response.status_code == 409
    assert "daily post is not scheduled for 2026-08-01" in response.json()["detail"]


def test_empty_pipeline_status_explains_when_the_draft_window_opens(
    settings,
    service: AINewsService,
) -> None:
    client = TestClient(build_app(settings=settings, service=service))

    status = client.get(
        "/api/pipeline/status/latest",
        headers={"X-Moderator-Token": settings.moderator_token},
    ).json()

    scheduler_stage = next(item for item in status["stages"] if item["name"] == "scheduler")
    assert scheduler_stage["status"] == "pending"
    assert "06:00" in scheduler_stage["result"]  # 09:00 minus DRAFT_LEAD_TIME_HOURS=3
    assert settings.timezone in scheduler_stage["result"]


def test_failed_generation_is_reported_instead_of_being_silently_dropped(
    settings,
    service: AINewsService,
    monkeypatch,
) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise ValueError("image generation failed: provider unreachable")

    monkeypatch.setattr(service, "ingest_from_sources", fail)
    now = datetime(2026, 8, 3, 10, 0, tzinfo=ZoneInfo(service.settings.timezone))

    tick = service.run_scheduler_tick(now=now)

    assert tick["action"] == "daily_generation_failed"
    assert "provider unreachable" in tick["error"]
    assert service.last_pipeline_error is not None

    client = TestClient(build_app(settings=settings, service=service))
    status = client.get(
        "/api/pipeline/status/latest",
        headers={"X-Moderator-Token": settings.moderator_token},
    ).json()
    assert "provider unreachable" in status["last_error"]
    scheduler_stage = next(item for item in status["stages"] if item["name"] == "scheduler")
    assert scheduler_stage["status"] == "failed"
    assert "provider unreachable" in scheduler_stage["result"]


def test_successful_generation_clears_the_previous_failure(
    service: AINewsService,
    monkeypatch,
) -> None:
    original = service.ingest_from_sources

    def fail(*_args: object, **_kwargs: object) -> None:
        raise ValueError("image generation failed: provider unreachable")

    monkeypatch.setattr(service, "ingest_from_sources", fail)
    now = local_now(service)
    with pytest.raises(ValueError):
        service.generate_daily_draft_now(now=now)
    assert service.last_pipeline_error is not None

    monkeypatch.setattr(service, "ingest_from_sources", original)
    service.generate_daily_draft_now(now=now)

    assert service.last_pipeline_error is None
