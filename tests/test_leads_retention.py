"""Retention of applications (`presale-landing-leads-v1`).

Two windows, because two different data: the contact itself lives for
`LEADS_RETENTION_DAYS` counted from the last time the person wrote; the
address it came from follows the security journal's own window, like every
other address the service keeps. Both run from the scheduler's hourly purge,
so no new job and no change to `runtime_scheduler.py`.
"""

from __future__ import annotations

from datetime import timedelta

from app.db import Database
from app.security_audit import purge_if_due
from app.time_utils import utc_now_naive


def _lead(db: Database, lead_id: str, created_at: str, updated_at: str) -> None:
    db.insert_lead(
        lead_id,
        name="Анна",
        email=f"{lead_id}@example.test",
        company=None,
        phone=None,
        interest="pilot",
        message=None,
        language="ru",
        source_page="/business/",
        utm_json="{}",
        consent_version="2026-10-01",
        consent_at=created_at,
        ip="203.0.113.44",
    )
    db.conn.execute("UPDATE leads SET created_at = ?, updated_at = ? WHERE lead_id = ?", (created_at, updated_at, lead_id))
    db.conn.commit()


def test_the_purge_drops_stale_contacts_and_clears_old_addresses(settings) -> None:
    db = Database(":memory:")
    db.init_schema()
    now = utc_now_naive()
    day = timedelta(days=1)
    stamp = lambda days: (now - day * days).isoformat()  # noqa: E731
    retention = settings.leads_retention_days
    journal = settings.security_audit_retention_days
    assert retention > journal, "the test relies on the contact outliving the address"

    # Written long ago and never touched again: gone.
    _lead(db, "stale", created_at=stamp(retention + 1), updated_at=stamp(retention + 1))
    # Written long ago but the person wrote again recently: stays, address cleared.
    _lead(db, "revived", created_at=stamp(retention + 1), updated_at=stamp(1))
    # Older than the journal's window but inside the contact's: stays, address cleared.
    _lead(db, "aging", created_at=stamp(journal + 1), updated_at=stamp(journal + 1))
    # Fresh: untouched.
    _lead(db, "fresh", created_at=stamp(1), updated_at=stamp(1))

    result = purge_if_due(db, settings)

    assert result is not None
    assert result["leads"] == 1
    assert result["lead_ips"] == 2
    assert db.find_lead("stale") is None
    assert db.find_lead("revived")["ip"] is None
    assert db.find_lead("aging")["ip"] is None
    assert db.find_lead("fresh")["ip"] == "203.0.113.44"

    # At most hourly: a second call inside the hour does nothing.
    assert purge_if_due(db, settings) is None


def test_the_retention_window_is_the_operators_setting(settings) -> None:
    db = Database(":memory:")
    db.init_schema()
    now = utc_now_naive()
    short = settings.model_copy(update={"leads_retention_days": 30})
    _lead(db, "month-old", created_at=(now - timedelta(days=31)).isoformat(), updated_at=(now - timedelta(days=31)).isoformat())
    _lead(db, "week-old", created_at=(now - timedelta(days=7)).isoformat(), updated_at=(now - timedelta(days=7)).isoformat())

    result = purge_if_due(db, short)

    assert result["leads"] == 1
    assert db.find_lead("month-old") is None and db.find_lead("week-old") is not None
