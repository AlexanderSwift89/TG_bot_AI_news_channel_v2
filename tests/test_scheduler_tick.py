from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from app.service import AINewsService


def test_scheduler_daily_tick_creates_and_publishes_after_approval(service: AINewsService) -> None:
    now = datetime(2026, 8, 3, 10, 0, tzinfo=ZoneInfo(service.settings.timezone))  # Monday
    first = service.run_scheduler_tick(now=now)
    assert first["action"] == "daily_awaiting_moderation"
    draft_id = first["draft_id"]

    state = service.moderate(
        draft_id=draft_id,
        request_id="scheduler-approve-1",
        action="approve",
        actor="moderator",
    )
    assert state == "approved"

    second = service.run_scheduler_tick(now=now)
    assert second["action"] == "daily_published"


def test_scheduler_skips_saturday(service: AINewsService) -> None:
    saturday = datetime(2026, 8, 1, 12, 0, tzinfo=ZoneInfo(service.settings.timezone))
    result = service.run_scheduler_tick(now=saturday)
    assert result["action"] == "skip_day"


def test_scheduler_waits_until_publish_time(service: AINewsService) -> None:
    before_publish = datetime(2026, 8, 3, 8, 59, tzinfo=ZoneInfo(service.settings.timezone))

    result = service.run_scheduler_tick(now=before_publish)

    assert result["action"] == "waiting_publish_time"
    count = service.db.conn.execute("SELECT COUNT(*) AS count FROM post_drafts").fetchone()["count"]
    assert count == 0


def test_scheduler_does_not_create_another_draft_after_reject(service: AINewsService) -> None:
    now = datetime(2026, 8, 3, 10, 0, tzinfo=ZoneInfo(service.settings.timezone))
    first = service.run_scheduler_tick(now=now)
    draft_id = first["draft_id"]
    assert service.moderate(
        draft_id=draft_id,
        request_id="scheduler-reject-1",
        action="reject",
        actor="moderator",
    ) == "rejected"

    second = service.run_scheduler_tick(now=now)

    assert second == {
        "date": "2026-08-03",
        "action": "daily_rejected",
        "draft_id": draft_id,
    }
    count = service.db.conn.execute(
        "SELECT COUNT(*) AS count FROM post_drafts WHERE scheduled_post_date = ?",
        ("2026-08-03",),
    ).fetchone()["count"]
    assert count == 1


def test_scheduler_builds_sunday_digest_from_previous_week(
    service: AINewsService,
    sample_raw_items,
) -> None:
    weekdays = [
        "2026-08-03",
        "2026-08-04",
        "2026-08-05",
        "2026-08-06",
        "2026-08-07",
    ]
    for index, post_date in enumerate(weekdays):
        draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date=post_date)
        service.moderate(
            draft_id=draft.draft_id,
            request_id=f"digest-approve-{index}",
            action="approve",
            actor="moderator",
        )
        assert service.publish_if_approved(draft.draft_id, post_date) == "published"

    sunday = datetime(2026, 8, 9, 10, 0, tzinfo=ZoneInfo(service.settings.timezone))
    result = service.run_scheduler_tick(now=sunday)

    assert result["action"] == "digest_built"
    digest = service.db.conn.execute(
        "SELECT body_ru FROM weekly_summaries WHERE week_key = ?",
        ("2026-08-09",),
    ).fetchone()
    assert digest is not None
    assert digest["body_ru"].startswith("Недельный AI digest:")
    sunday_posts = service.db.conn.execute(
        "SELECT COUNT(*) AS count FROM published_posts WHERE post_date = ?",
        ("2026-08-09",),
    ).fetchone()["count"]
    assert sunday_posts == 0
