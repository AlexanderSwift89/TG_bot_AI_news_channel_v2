from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo


def utc_now_naive() -> datetime:
    """Return the current UTC time in the schema's legacy naive representation."""

    return datetime.now(UTC).replace(tzinfo=None)


def as_utc_naive(value: datetime) -> datetime:
    """Normalize an aware timestamp to UTC while preserving naive UTC values."""

    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


# The moderator types a publication moment as a local wall-clock value; the schema
# stores every timestamp as naive UTC. These two helpers are the only place where
# that conversion happens, so the console and the scheduler cannot disagree.
LOCAL_DATETIME_FORMAT = "%Y-%m-%dT%H:%M"
_ACCEPTED_LOCAL_FORMATS = (LOCAL_DATETIME_FORMAT, "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M")


def parse_local_datetime(value: str, timezone: str) -> datetime:
    """Read a `YYYY-MM-DDTHH:MM` moment in `timezone` and return it as naive UTC.

    An explicit UTC offset in the value is honoured; anything else is read as service
    local time, because that is what the moderator sees next to the input.
    """

    text = (value or "").strip()
    if not text:
        raise ValueError("publish time must be a local moment in YYYY-MM-DDTHH:MM format")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        parsed = None
    if parsed is None:
        for pattern in _ACCEPTED_LOCAL_FORMATS:
            try:
                parsed = datetime.strptime(text, pattern)
                break
            except ValueError:
                continue
    if parsed is None:
        raise ValueError("publish time must be a local moment in YYYY-MM-DDTHH:MM format")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(timezone))
    return parsed.astimezone(UTC).replace(tzinfo=None)


def format_local_datetime(value: datetime | None, timezone: str) -> str:
    """Render a naive-UTC timestamp back as the `YYYY-MM-DDTHH:MM` the moderator typed."""

    if value is None:
        return ""
    aware = value.replace(tzinfo=UTC) if value.tzinfo is None else value
    return aware.astimezone(ZoneInfo(timezone)).strftime(LOCAL_DATETIME_FORMAT)


def local_date_from_utc(value: str | None, timezone: str) -> str | None:
    """Calendar day of a naive-UTC stamp in the service timezone, as `YYYY-MM-DD`.

    The editorial desk groups material by the day it is filed under, and a draft
    created late in the evening belongs to that local day, not to the UTC one.
    `None` and unparsable values return `None` so a SQL `COALESCE` can fall through.
    """

    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    aware = parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed
    return aware.astimezone(ZoneInfo(timezone)).date().isoformat()
