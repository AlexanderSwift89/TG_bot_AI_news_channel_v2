from __future__ import annotations

from datetime import date, time

from app.calendar_logic import day_decision, digest_window_dates, draft_generation_time


def test_weekday_daily_publish() -> None:
    decision = day_decision(date(2026, 8, 3))  # Monday
    assert decision.should_publish_daily is True
    assert decision.should_publish_digest is False
    assert decision.should_skip_day is False


def test_saturday_is_skipped_by_the_scheduler_but_stays_manually_publishable() -> None:
    decision = day_decision(date(2026, 8, 1))  # Saturday
    assert decision.should_skip_day is True
    assert decision.should_publish_daily is False
    assert decision.allows_manual_post is True


def test_sunday_is_reserved_for_the_digest() -> None:
    decision = day_decision(date(2026, 8, 2))  # Sunday
    assert decision.should_publish_digest is True
    assert decision.allows_manual_post is False


def test_sunday_digest_window_covers_monday_to_saturday() -> None:
    window = digest_window_dates(date(2026, 8, 2))  # Sunday
    assert len(window) == 6
    assert [d.weekday() for d in window] == [0, 1, 2, 3, 4, 5]
    assert window[0] == date(2026, 7, 27)
    assert window[-1] == date(2026, 8, 1)


def test_draft_generation_time_subtracts_the_lead_time() -> None:
    assert draft_generation_time("09:00", 3) == time(6, 0)
    assert draft_generation_time("18:30", 3) == time(15, 30)


def test_draft_generation_time_stays_inside_the_publication_day() -> None:
    assert draft_generation_time("02:00", 3) == time(0, 0)
    assert draft_generation_time("09:00", 24) == time(0, 0)
