"""The `leads` table and its `Database` methods (presale-landing-leads-v1).

A lead is a visitor's application from the public landing page: personal data
that the public intake writes from HTTP threads and the administrator reads,
updates and deletes from the console. Every method takes `db.lock` itself, the
rule the accounts module follows (`tests/test_account_writers_lock.py`).
"""

from __future__ import annotations

import threading

from app.db import Database

FAR_PAST = "2020-01-01T00:00:00"
NOW = "2026-10-01T09:00:00"
LATER = "2026-10-02T09:00:00"


def _database() -> Database:
    db = Database(":memory:")
    db.init_schema()
    return db


def _insert(db: Database, lead_id: str = "lead-1", email: str = "anna@integrator.test", **overrides: object) -> None:
    fields: dict[str, object] = {
        "name": "Анна Петрова",
        "email": email,
        "company": "ООО «Интегратор»",
        "phone": "+7 900 000-00-00",
        "interest": "pilot",
        "message": "Хотим канал про ИИ в промышленности",
        "language": "ru",
        "source_page": "/business/",
        "utm_json": '{"utm_source": "tg"}',
        "consent_version": "2026-10-01",
        "consent_at": NOW,
        "ip": "203.0.113.44",
    }
    fields.update(overrides)
    db.insert_lead(lead_id, **fields)


def test_inserting_a_lead_waits_for_the_database_lock() -> None:
    db = _database()
    done = threading.Event()

    def run() -> None:
        _insert(db)
        done.set()

    with db.lock:
        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        assert not done.wait(0.3), "insert_lead wrote while another thread held db.lock"
    assert done.wait(2.0)
    with db.lock:
        _insert(db, lead_id="lead-2")
    assert db.list_leads(limit=10)[1] == 2


def test_a_lead_round_trips_with_its_fields_and_starts_new() -> None:
    db = _database()
    _insert(db)
    row = db.find_lead("lead-1")
    assert row is not None
    assert row["name"] == "Анна Петрова"
    assert row["email"] == "anna@integrator.test"
    assert row["company"] == "ООО «Интегратор»"
    assert row["phone"] == "+7 900 000-00-00"
    assert row["interest"] == "pilot"
    assert row["message"] == "Хотим канал про ИИ в промышленности"
    assert row["language"] == "ru"
    assert row["source_page"] == "/business/"
    assert row["utm_json"] == '{"utm_source": "tg"}'
    assert row["consent_version"] == "2026-10-01"
    assert row["consent_at"] == NOW
    assert row["ip"] == "203.0.113.44"
    assert row["status"] == "new"
    assert row["closed_reason"] is None and row["admin_note"] is None
    assert row["created_at"] == row["updated_at"]
    assert row["notified_at"] is None and row["status_changed_at"] is None
    assert db.find_lead("missing") is None


def test_a_recent_lead_is_found_by_email_within_the_window_only() -> None:
    db = _database()
    _insert(db)
    assert db.find_recent_lead_by_email("anna@integrator.test", since=FAR_PAST)["lead_id"] == "lead-1"
    assert db.find_recent_lead_by_email("ANNA@integrator.test", since=FAR_PAST) is None, "emails are compared as stored: callers normalize"
    assert db.find_recent_lead_by_email("anna@integrator.test", since="2999-01-01T00:00:00") is None
    # Two leads of one contact: the most recently touched one wins.
    _insert(db, lead_id="lead-2")
    db.conn.execute("UPDATE leads SET updated_at = ? WHERE lead_id = 'lead-1'", (FAR_PAST,))
    db.conn.commit()
    assert db.find_recent_lead_by_email("anna@integrator.test", since=FAR_PAST)["lead_id"] == "lead-2"


def test_appending_a_message_merges_the_repeat_and_reopens_a_closed_lead() -> None:
    db = _database()
    _insert(db)
    assert db.update_lead_status("lead-1", "closed", closed_reason="declined", admin_note="не наш профиль", by="admin")
    db.append_lead_message("lead-1", "Передумали, давайте пилот", at=LATER)
    row = db.find_lead("lead-1")
    assert row["message"] == "Хотим канал про ИИ в промышленности\n\n[2026-10-02T09:00:00] Передумали, давайте пилот"
    assert row["status"] == "new"
    assert row["closed_reason"] is None
    assert row["admin_note"] == "не наш профиль", "the administrator's note survives a repeat"
    assert row["updated_at"] == LATER
    # An empty message gets no separator.
    _insert(db, lead_id="lead-2", message=None)
    db.append_lead_message("lead-2", "Первое сообщение", at=LATER)
    assert db.find_lead("lead-2")["message"] == "[2026-10-02T09:00:00] Первое сообщение"


def test_listing_leads_pages_newest_first_and_filters_by_status() -> None:
    db = _database()
    for index in range(3):
        _insert(db, lead_id=f"lead-{index}", email=f"person{index}@example.test")
        db.conn.execute("UPDATE leads SET created_at = ? WHERE lead_id = ?", (f"2026-10-0{index + 1}T09:00:00", f"lead-{index}"))
    db.conn.commit()
    db.update_lead_status("lead-1", "contacted", closed_reason=None, admin_note=None, by="admin")

    rows, total = db.list_leads(limit=2)
    assert total == 3
    assert [row["lead_id"] for row in rows] == ["lead-2", "lead-1"]
    rows, total = db.list_leads(limit=2, offset=2)
    assert total == 3 and [row["lead_id"] for row in rows] == ["lead-0"]
    rows, total = db.list_leads(limit=10, status="contacted")
    assert total == 1 and rows[0]["lead_id"] == "lead-1"
    rows, total = db.list_leads(limit=10, status="new")
    assert total == 2


def test_status_updates_record_who_and_when_and_report_unknown_ids() -> None:
    db = _database()
    _insert(db)
    assert db.update_lead_status("lead-1", "contacted", closed_reason=None, admin_note="звонок в среду", by="admin")
    row = db.find_lead("lead-1")
    assert row["status"] == "contacted"
    assert row["admin_note"] == "звонок в среду"
    assert row["status_changed_by"] == "admin"
    assert row["status_changed_at"] is not None and row["updated_at"] == row["status_changed_at"]
    assert db.update_lead_status("missing", "closed", closed_reason="spam", admin_note=None, by="admin") is False


def test_notification_and_deletion() -> None:
    db = _database()
    _insert(db)
    db.mark_lead_notified("lead-1", at=NOW)
    assert db.find_lead("lead-1")["notified_at"] == NOW
    assert db.delete_lead("lead-1") is True
    assert db.delete_lead("lead-1") is False
    assert db.find_lead("lead-1") is None


def test_retention_removes_stale_contacts_and_clears_old_addresses() -> None:
    db = _database()
    _insert(db, lead_id="old", email="old@example.test")
    _insert(db, lead_id="fresh", email="fresh@example.test")
    db.conn.execute("UPDATE leads SET created_at = ?, updated_at = ? WHERE lead_id = 'old'", (FAR_PAST, FAR_PAST))
    db.conn.commit()

    assert db.clear_lead_ips_before("2021-01-01T00:00:00") == 1
    assert db.find_lead("old")["ip"] is None
    assert db.find_lead("fresh")["ip"] == "203.0.113.44"
    assert db.clear_lead_ips_before("2021-01-01T00:00:00") == 0, "already cleared rows are not counted again"

    assert db.delete_leads_before("2021-01-01T00:00:00") == 1
    assert db.find_lead("old") is None and db.find_lead("fresh") is not None
