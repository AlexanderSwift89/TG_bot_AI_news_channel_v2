from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo


@dataclass(slots=True)
class CalendarDecision:
    should_publish_daily: bool
    should_publish_digest: bool
    should_skip_day: bool
    allows_manual_post: bool


def day_decision(target_date: date) -> CalendarDecision:
    weekday = target_date.weekday()  # Monday=0, Sunday=6
    if weekday <= 4:
        return CalendarDecision(True, False, False, True)
    if weekday == 5:
        # Saturday is skipped by the scheduler, but a moderator may still publish manually.
        return CalendarDecision(False, False, True, True)
    return CalendarDecision(False, True, False, False)


def normalize_publish_time(value: str) -> str:
    """Validated `HH:MM` from `00:00` to `23:59`, or `ValueError` naming what is wrong.

    The rule lives here rather than in `Settings` because it now has two callers:
    the `.env` validator at startup and the moderator changing the time in the
    console. Two copies of it would eventually disagree about what a valid time is.
    """
    candidate = (value or "").strip()
    if len(candidate) != 5 or candidate[2] != ":":
        raise ValueError("publish time must be in HH:MM format")
    hours, minutes = candidate.split(":")
    if not (hours.isdigit() and minutes.isdigit()):
        raise ValueError("publish time must contain digits")
    if not (0 <= int(hours) <= 23 and 0 <= int(minutes) <= 59):
        raise ValueError("publish time has invalid range")
    return candidate


def parse_publish_time(value: str) -> time:
    hours, minutes = value.split(":")
    return time(hour=int(hours), minute=int(minutes))


def draft_generation_time(publish_time: str, lead_time_hours: int) -> time:
    """Local time when the daily draft may be prepared: `publish_time` minus lead time.

    Stage 1 keeps preparation inside the publication day, so a lead time that would
    cross midnight opens the window at 00:00 instead of the previous evening.
    """
    publish = parse_publish_time(publish_time)
    start_minutes = publish.hour * 60 + publish.minute - lead_time_hours * 60
    start_minutes = max(start_minutes, 0)
    return time(hour=start_minutes // 60, minute=start_minutes % 60)


def publish_moment_for_date(target_date: date, publish_time: str, timezone: str) -> datetime:
    local_tz = ZoneInfo(timezone)
    local_dt = datetime.combine(target_date, parse_publish_time(publish_time), tzinfo=local_tz)
    return local_dt


def digest_window_dates(sunday_date: date) -> list[date]:
    """Monday-Saturday of the week that ends on `sunday_date`.

    Saturday belongs to the window because a moderator may publish a manual
    Saturday post; on a week without one the date simply has no publication.
    """
    if sunday_date.weekday() != 6:
        raise ValueError("digest_window_dates expects Sunday date")
    return [sunday_date - timedelta(days=offset) for offset in range(6, 0, -1)]


def week_key_for_date(target_date: date) -> date:
    """Return the Sunday key for the Monday-Sunday week containing target_date."""
    return target_date + timedelta(days=6 - target_date.weekday())
