from __future__ import annotations

import json
from datetime import UTC, datetime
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


def test_scheduler_publishes_the_approved_saturday_post_at_the_common_time(
    service: AINewsService,
) -> None:
    """An approved manual Saturday post goes out at PUBLISH_TIME like any other.

    Saturday still generates nothing on its own; but once the moderator has
    created and approved a post for it, "approved" has to mean the same thing
    it means on a Friday -- otherwise the post sits there past the hour and the
    moderator is left wondering why the scheduler ignored their decision.
    """
    before = datetime(2026, 8, 8, 8, 30, tzinfo=ZoneInfo(service.settings.timezone))
    draft = service.generate_daily_draft_now(now=before, allow_skipped_day=True)

    # Not yet approved: nothing to publish, the day is skipped as before.
    assert service.run_scheduler_tick(now=before)["action"] == "skip_day"

    service.moderate(
        draft_id=draft["draft_id"],
        request_id="saturday-approve",
        action="approve",
        actor="moderator",
    )

    # Approved, but PUBLISH_TIME (09:00) has not come: the tick waits and says so.
    waiting = service.run_scheduler_tick(now=before)
    assert waiting["action"] == "waiting_publish_time"
    assert waiting["draft_id"] == draft["draft_id"]
    assert service.db.conn.execute(
        "SELECT COUNT(*) AS count FROM published_posts"
    ).fetchone()["count"] == 0

    published = service.run_scheduler_tick(now=saturday_now(service))
    assert published["action"] == "daily_published"
    assert published["draft_id"] == draft["draft_id"]
    row = service.db.conn.execute(
        "SELECT post_date, visibility FROM published_posts WHERE draft_id = ?",
        (draft["draft_id"],),
    ).fetchone()
    assert (row["post_date"], row["visibility"]) == (SATURDAY, "public")

    # The next tick does not publish it twice.
    assert service.run_scheduler_tick(now=saturday_now(service))["action"] == "already_published"


def test_a_saturday_post_with_its_own_moment_waits_for_that_moment(
    service: AINewsService,
) -> None:
    now = saturday_now(service)
    draft = service.generate_daily_draft_now(now=now, allow_skipped_day=True)
    service.moderate(
        draft_id=draft["draft_id"],
        request_id="saturday-approve-timed",
        action="approve",
        actor="moderator",
    )
    service.schedule_publication(
        draft["draft_id"],
        publish_at="2026-08-08T18:45",
        request_id="saturday-schedule",
        actor="moderator",
        now=now.astimezone(UTC).replace(tzinfo=None),
    )

    # The moderator's own moment overrides PUBLISH_TIME on a Saturday too.
    result = service.run_scheduler_tick(now=now)
    assert result["action"] == "waiting_manual_publish_time"
    assert result["scheduled_publish_at_local"] == "2026-08-08T18:45"
    assert service.db.conn.execute(
        "SELECT COUNT(*) AS count FROM published_posts"
    ).fetchone()["count"] == 0

    due = datetime(2026, 8, 8, 18, 45, tzinfo=ZoneInfo(service.settings.timezone))
    assert service.run_scheduler_tick(now=due)["action"] == "scheduled_published"


def test_a_scheduler_that_never_auto_publishes_still_skips_saturday(
    settings, service: AINewsService
) -> None:
    now = saturday_now(service)
    draft = service.generate_daily_draft_now(now=now, allow_skipped_day=True)
    service.moderate(
        draft_id=draft["draft_id"],
        request_id="saturday-approve-manual-only",
        action="approve",
        actor="moderator",
    )
    service.settings = settings.model_copy(update={"scheduler_auto_publish_approved": False})

    assert service.run_scheduler_tick(now=now)["action"] == "skip_day"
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


def test_generate_endpoint_creates_the_saturday_post_only_when_asked(settings,
    service: AINewsService,
    monkeypatch,
    signed_client,
) -> None:
    monkeypatch.setattr(service, "_resolve_local_now", lambda value=None: saturday_now(service))
    client = signed_client(build_app(settings=settings, service=service), service)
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
