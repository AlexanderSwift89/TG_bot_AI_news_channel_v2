from __future__ import annotations

from datetime import date, datetime, timedelta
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


def test_scheduler_waits_until_the_draft_window_opens(service: AINewsService) -> None:
    # PUBLISH_TIME=09:00 minus DRAFT_LEAD_TIME_HOURS=3 opens the window at 06:00.
    before_window = datetime(2026, 8, 3, 5, 59, tzinfo=ZoneInfo(service.settings.timezone))

    result = service.run_scheduler_tick(now=before_window)

    assert result["action"] == "waiting_draft_window"
    assert result["draft_window_opens_at"] == "06:00"
    count = service.db.conn.execute("SELECT COUNT(*) AS count FROM post_drafts").fetchone()["count"]
    assert count == 0


def test_scheduler_prepares_draft_inside_lead_window_without_publishing(
    service: AINewsService,
) -> None:
    inside_window = datetime(2026, 8, 3, 6, 30, tzinfo=ZoneInfo(service.settings.timezone))

    prepared = service.run_scheduler_tick(now=inside_window)

    assert prepared["action"] == "daily_draft_prepared"
    assert prepared["state"] == "awaiting_moderation"
    draft_id = prepared["draft_id"]

    assert service.moderate(
        draft_id=draft_id,
        request_id="lead-window-approve-1",
        action="approve",
        actor="moderator",
    ) == "approved"

    # Approved inside the window: publication still waits for PUBLISH_TIME.
    still_waiting = service.run_scheduler_tick(now=inside_window.replace(hour=8, minute=59))
    assert still_waiting["action"] == "daily_draft_prepared"
    assert still_waiting["state"] == "approved"
    assert still_waiting["draft_id"] == draft_id
    published_count = service.db.conn.execute(
        "SELECT COUNT(*) AS count FROM published_posts"
    ).fetchone()["count"]
    assert published_count == 0

    at_publish_time = inside_window.replace(hour=9, minute=0)
    assert service.run_scheduler_tick(now=at_publish_time)["action"] == "daily_published"
    reused = service.db.conn.execute(
        "SELECT COUNT(*) AS count FROM post_drafts WHERE scheduled_post_date = ?",
        ("2026-08-03",),
    ).fetchone()["count"]
    assert reused == 1


def stored_deadline(service: AINewsService, draft_id: str) -> datetime:
    row = service.db.conn.execute(
        "SELECT moderation_deadline_at FROM post_drafts WHERE draft_id = ?",
        (draft_id,),
    ).fetchone()
    return datetime.fromisoformat(row["moderation_deadline_at"])


def test_prepared_draft_stays_reviewable_until_publish_time(service: AINewsService) -> None:
    """SLA must not expire a draft that was prepared hours before PUBLISH_TIME."""
    future_date = (date.today() + timedelta(days=30)).isoformat()
    floor = service._daily_moderation_deadline_floor(future_date)

    draft = service.ingest_from_sources(
        scheduled_post_date=future_date,
        moderation_deadline_floor=floor,
    )

    assert stored_deadline(service, draft.draft_id) == floor


def test_sla_window_is_never_shortened_by_the_publish_moment(service: AINewsService) -> None:
    """A draft created after PUBLISH_TIME keeps the full moderation SLA."""
    past_date = (date.today() - timedelta(days=30)).isoformat()
    floor = service._daily_moderation_deadline_floor(past_date)

    draft = service.ingest_from_sources(
        scheduled_post_date=past_date,
        moderation_deadline_floor=floor,
    )

    assert stored_deadline(service, draft.draft_id) == draft.created_at + timedelta(
        minutes=service.settings.moderation_sla_minutes
    )


def test_scheduler_waits_for_publish_time_before_building_the_digest(
    service: AINewsService,
) -> None:
    sunday_morning = datetime(2026, 8, 9, 6, 30, tzinfo=ZoneInfo(service.settings.timezone))

    result = service.run_scheduler_tick(now=sunday_morning)

    assert result["action"] == "waiting_publish_time"
    digests = service.db.conn.execute(
        "SELECT COUNT(*) AS count FROM weekly_summaries"
    ).fetchone()["count"]
    assert digests == 0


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
