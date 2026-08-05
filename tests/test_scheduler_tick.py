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
