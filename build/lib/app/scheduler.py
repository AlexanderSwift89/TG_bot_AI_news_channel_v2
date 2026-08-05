from __future__ import annotations

from datetime import date

from app.calendar_logic import day_decision, digest_window_dates


def scheduled_job_kind(target_date: date) -> str:
    decision = day_decision(target_date)
    if decision.should_publish_daily:
        return "daily"
    if decision.should_publish_digest:
        return "digest"
    return "skip"


def sunday_digest_days(target_date: date) -> list[date]:
    return digest_window_dates(target_date)
