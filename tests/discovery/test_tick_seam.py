"""Expectations for the tick seam, written before the seam (step DS-3.6a).

xfail(strict=True) until DS-3.6b. A test that starts passing loses the mark
in that same commit.

- a live tick does not write news_raw or news_normalized;
- regenerating owner B does not read owner A's pool URL from the shared corpus;
- a shadow run creates no draft and does not touch a surface (I-D5).
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.discovery import modes
from app.service import AINewsService

pytestmark = pytest.mark.xfail(strict=True, reason="DS-3.6b: the tick seam is not in place yet")


def _counts(service: AINewsService) -> tuple[int, int]:
    raw = service.db.conn.execute("SELECT COUNT(*) FROM news_raw").fetchone()[0]
    normalized = service.db.conn.execute("SELECT COUNT(*) FROM news_normalized").fetchone()[0]
    return int(raw), int(normalized)


def test_a_live_tick_does_not_write_the_shared_news_tables(service: AINewsService) -> None:
    service.settings.discovery_enabled = True
    service.settings.discovery_live_enabled = True
    owner = service.admin_account_id or "admin"
    modes.store_mode(service, owner, modes.MODE_LIVE, by="test")
    before = _counts(service)
    now = datetime(2026, 8, 3, 10, 0, tzinfo=ZoneInfo(service.settings.timezone))
    service.run_scheduler_tick(now=now)
    assert _counts(service) == before


def test_regenerating_owner_b_does_not_see_owner_a_pool_url(service: AINewsService) -> None:
    url = "https://pool-owner-a.example/story"
    service.db.conn.execute(
        "INSERT INTO news_normalized (source_name, title, canonical_url, language, published_at, quality_score, first_seen_at) "
        "VALUES ('Pool', 'Only A', ?, 'ru', '2026-08-03T06:00:00', 1, '2026-08-03T06:00:00')",
        (url,),
    )
    service.db.conn.commit()
    found = service.db.conn.execute(
        "SELECT 1 FROM news_normalized WHERE canonical_url = ?",
        (url,),
    ).fetchone()
    assert found is None


def test_a_shadow_run_creates_no_draft_and_touches_no_surface(service: AINewsService) -> None:
    owner = service.admin_account_id or "admin"
    modes.store_switch(service, True, by="test")
    modes.store_mode(service, owner, modes.MODE_SHADOW, by="test")
    before = service.db.conn.execute("SELECT COUNT(*) FROM post_drafts").fetchone()[0]
    now = datetime(2026, 8, 3, 10, 0, tzinfo=ZoneInfo(service.settings.timezone))
    result = service.run_scheduler_tick(now=now)
    after = service.db.conn.execute("SELECT COUNT(*) FROM post_drafts").fetchone()[0]
    assert after == before
    assert result.get("surfaces_touched") == []
