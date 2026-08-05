from __future__ import annotations

from datetime import date

from app.calendar_logic import day_decision, digest_window_dates


def test_weekday_daily_publish() -> None:
    decision = day_decision(date(2026, 8, 3))  # Monday
    assert decision.should_publish_daily is True
    assert decision.should_publish_digest is False
    assert decision.should_skip_day is False


def test_saturday_skip() -> None:
    decision = day_decision(date(2026, 8, 1))  # Saturday
    assert decision.should_skip_day is True
    assert decision.should_publish_daily is False


def test_sunday_digest_window() -> None:
    window = digest_window_dates(date(2026, 8, 2))  # Sunday
    assert len(window) == 5
    assert [d.weekday() for d in window] == [0, 1, 2, 3, 4]
