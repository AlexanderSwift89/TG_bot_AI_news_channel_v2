from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.moderation_api import build_app
from app.service import AINewsService

SATURDAY = "2026-08-08"
SUNDAY = "2026-08-09"


def saturday_now(service: AINewsService) -> datetime:
    return datetime(2026, 8, 8, 12, 0, tzinfo=ZoneInfo(service.settings.timezone))


def test_saturday_draft_requires_the_explicit_moderator_decision(
    service: AINewsService,
) -> None:
    with pytest.raises(ValueError, match=f"daily post is not scheduled for {SATURDAY}"):
        service.generate_daily_draft_now(now=saturday_now(service))


def test_saturday_draft_is_created_on_demand_and_marked_as_manual(
    service: AINewsService,
) -> None:
    result = service.generate_daily_draft_now(
        now=saturday_now(service),
        allow_skipped_day=True,
    )

    assert result["state"] == "awaiting_moderation"
    assert result["post_date"] == SATURDAY
    assert result["manual_day_post"] == "true"
    row = service.db.conn.execute(
        "SELECT scheduled_post_date, metadata_json FROM post_drafts WHERE draft_id = ?",
        (result["draft_id"],),
    ).fetchone()
    assert row["scheduled_post_date"] == SATURDAY
    assert json.loads(row["metadata_json"])["manual_day_post"] == "true"


def test_sunday_stays_reserved_for_the_digest(service: AINewsService) -> None:
    sunday = datetime(2026, 8, 9, 12, 0, tzinfo=ZoneInfo(service.settings.timezone))

    with pytest.raises(ValueError, match=f"daily post is not scheduled for {SUNDAY}"):
        service.generate_daily_draft_now(now=sunday, allow_skipped_day=True)


def test_scheduler_never_publishes_the_manual_saturday_post(
    service: AINewsService,
) -> None:
    now = saturday_now(service)
    draft = service.generate_daily_draft_now(now=now, allow_skipped_day=True)
    service.moderate(
        draft_id=draft["draft_id"],
        request_id="saturday-approve",
        action="approve",
        actor="moderator",
    )

    # Saturday stays a skipped day for the scheduler even with an approved draft.
    assert service.run_scheduler_tick(now=now)["action"] == "skip_day"
    assert service.db.conn.execute(
        "SELECT COUNT(*) AS count FROM published_posts"
    ).fetchone()["count"] == 0

    assert service.publish_if_approved(draft["draft_id"], SATURDAY) == "published"


def test_published_saturday_post_appears_in_its_week_and_digest(
    settings,
    service: AINewsService,
) -> None:
    draft = service.generate_daily_draft_now(
        now=saturday_now(service),
        allow_skipped_day=True,
    )
    service.moderate(
        draft_id=draft["draft_id"],
        request_id="saturday-week-approve",
        action="approve",
        actor="moderator",
    )
    assert service.publish_if_approved(draft["draft_id"], SATURDAY) == "published"
    client = TestClient(build_app(settings=settings, service=service))

    week = client.get(f"/api/public/weeks/{SUNDAY}")
    assert week.status_code == 200
    assert [item["post_date"] for item in week.json()["posts"]] == [SATURDAY]
    assert week.json()["window_start"] == "2026-08-03"
    assert week.json()["window_end"] == SUNDAY

    digest_body = service.build_weekly_digest(
        SUNDAY,
        [item["post_date"] for item in week.json()["posts"]],
    )
    saturday_body = service.db.conn.execute(
        "SELECT body_ru FROM published_posts WHERE post_date = ?",
        (SATURDAY,),
    ).fetchone()["body_ru"]
    assert saturday_body in digest_body


def test_generate_endpoint_creates_the_saturday_post_only_when_asked(
    settings,
    service: AINewsService,
    monkeypatch,
) -> None:
    monkeypatch.setattr(service, "_resolve_local_now", lambda value=None: saturday_now(service))
    client = TestClient(build_app(settings=settings, service=service))
    headers = {"X-Moderator-Token": settings.moderator_token}

    refused = client.post("/api/moderation/generate", headers=headers, json={})
    assert refused.status_code == 409
    assert f"daily post is not scheduled for {SATURDAY}" in refused.json()["detail"]

    created = client.post(
        "/api/moderation/generate",
        headers=headers,
        json={"allow_skipped_day": True},
    )
    assert created.status_code == 200
    payload = created.json()
    assert payload["post_date"] == SATURDAY
    assert payload["state"] == "awaiting_moderation"
    assert payload["manual_day_post"] is True
    assert "manual off-schedule draft" in payload["message"]

    pending = client.get("/api/moderation/pending", headers=headers).json()
    item = next(item for item in pending["items"] if item["draft_id"] == payload["draft_id"])
    assert item["manual_day_post"] is True

    published = client.post(
        f"/api/moderation/{payload['draft_id']}/approve",
        headers=headers,
        json={"request_id": "saturday-api-approve"},
    )
    assert published.status_code == 200
    publish = client.post(
        f"/api/moderation/{payload['draft_id']}/publish",
        headers=headers,
        json={},
    )
    assert publish.status_code == 200
    assert publish.json()["post_date"] == SATURDAY


def test_weekday_generation_ignores_the_skipped_day_flag(
    service: AINewsService,
) -> None:
    monday = datetime(2026, 8, 3, 12, 0, tzinfo=ZoneInfo(service.settings.timezone))

    result = service.generate_daily_draft_now(now=monday, allow_skipped_day=True)

    assert result["post_date"] == "2026-08-03"
    assert result["manual_day_post"] == ""
