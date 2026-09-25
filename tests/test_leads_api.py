"""`POST /api/public/leads` -- the public intake of the landing page.

Threat model (openspec/changes/presale-landing-leads-v1/design.md): spam and
row inflation, enumeration, personal data leaking into the journal, a cross-
site post, a stale static page after a failed upload. Every case here is one
of those, plus the happy path.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.content_generation import ContentGenerator
from app.db import Database
from app.email_sender import EmailDeliveryError
from app.landing import store_landing_enabled
from app.moderation_api import build_app
from app.security_audit import EVENT_EMAIL_SEND_FAILED, EVENT_LEAD_SUBMITTED
from app.service import AINewsService
from tests.test_production_config import production_settings

# The form of the landing page (owner, 2026-09-25): first name and e-mail
# required, last name and phone optional; `interest` is set by the button that
# opened the form -- «Записаться на пилот» (`pilot`) or «Оставить заявку» (`other`).
APPLICATION = {
    "first_name": "Анна",
    "last_name": "Петрова",
    "email": "anna@integrator.test",
    "phone": "+7 900 000-00-00",
    "interest": "pilot",
    "language": "ru",
    "source_page": "/business/",
    "utm": {"utm_source": "tg", "utm_campaign": "presale-2026-10"},
    "consent": True,
    "consent_version": "2026-10-01",
    "website": "",
}


def _app(settings, service, email_outbox, **overrides):
    enabled = settings.model_copy(update={"leads_enabled": True, **overrides})
    # The intake also waits for the page to be on (`tests/test_landing_switch.py`);
    # these tests are about the intake itself, so the page is on.
    store_landing_enabled(service.db, True, by="test")
    return build_app(enabled, service)


def _client(app, ip: str = "203.0.113.44") -> TestClient:
    return TestClient(app, client=(ip, 1))


def _events(service, event_type: str) -> list:
    rows, _total = service.db.list_security_events(limit=500, event_type=event_type)
    return rows


# --- the happy path ----------------------------------------------------------


def test_an_application_is_stored_and_the_administrator_is_mailed(settings, service, email_outbox) -> None:
    app = _app(settings, service, email_outbox, leads_notify_email="sales@ainewsdesk.test")

    response = _client(app).post("/api/public/leads", json=APPLICATION)

    assert response.status_code == 202
    assert response.json() == {"status": "accepted"}
    rows, total = service.db.list_leads(limit=10)
    assert total == 1
    row = rows[0]
    assert row["email"] == "anna@integrator.test"
    assert row["name"] == "Анна Петрова", "first and last name make the contact's name"
    assert row["phone"] == "+7 900 000-00-00"
    assert row["company"] is None and row["message"] is None, "the form asks for nothing else"
    assert row["interest"] == "pilot"
    assert row["status"] == "new"
    assert row["ip"] == "203.0.113.44"
    assert row["consent_version"] == "2026-10-01" and row["consent_at"]
    assert row["utm_json"] == '{"utm_campaign": "presale-2026-10", "utm_source": "tg"}'
    assert row["notified_at"] is not None

    assert len(email_outbox.sent) == 1
    mail = email_outbox.sent[0]
    assert mail.to == "sales@ainewsdesk.test"
    assert mail.reply_to == "anna@integrator.test"
    assert mail.subject == "Новая заявка с ainewsdesk.ru/business/"
    assert "Имя и фамилия: Анна Петрова" in mail.body
    assert "E-mail: anna@integrator.test" in mail.body
    assert "Телефон: +7 900 000-00-00" in mail.body
    assert "Кнопка: Записаться на пилот" in mail.body
    assert row["lead_id"] in mail.body

    events = _events(service, EVENT_LEAD_SUBMITTED)
    assert len(events) == 1
    assert events[0]["outcome"] == "success" and events[0]["reason"] == "created"
    assert "anna" not in events[0]["payload_json"], "the journal carries the id, never the contact"
    assert row["lead_id"] in events[0]["payload_json"]


def test_by_default_the_mail_goes_to_the_operators_mailbox(settings, service, email_outbox) -> None:
    """The owner's box is the default (2026-09-25): a server whose `.env` never
    heard of `LEADS_NOTIFY_EMAIL` still mails every application there."""

    assert settings.leads_notify_email == "ainewsdesk4u@gmail.com"
    app = _app(settings, service, email_outbox)

    _client(app).post("/api/public/leads", json=APPLICATION)

    assert email_outbox.sent[0].to == "ainewsdesk4u@gmail.com"


def test_an_empty_mailbox_setting_falls_back_to_the_administrator(settings, service, email_outbox) -> None:
    app = _app(settings, service, email_outbox, leads_notify_email="")

    _client(app).post("/api/public/leads", json=APPLICATION)

    assert email_outbox.sent[0].to == settings.admin_email


def test_the_last_name_and_the_phone_are_optional(settings, service, email_outbox) -> None:
    app = _app(settings, service, email_outbox)
    minimal = {key: value for key, value in APPLICATION.items() if key not in {"last_name", "phone"}}

    response = _client(app).post("/api/public/leads", json=minimal)

    assert response.status_code == 202
    row = service.db.list_leads(limit=10)[0][0]
    assert row["name"] == "Анна" and row["phone"] is None
    assert "Телефон: —" in email_outbox.sent[0].body


def test_a_mail_outage_keeps_the_application_and_is_journaled(settings, service, email_outbox, monkeypatch) -> None:
    app = _app(settings, service, email_outbox)

    def fail(_message):
        raise EmailDeliveryError("SMTPServerDisconnected")

    monkeypatch.setattr(email_outbox, "send", fail)

    response = _client(app).post("/api/public/leads", json=APPLICATION)

    assert response.status_code == 202
    rows, total = service.db.list_leads(limit=10)
    assert total == 1 and rows[0]["notified_at"] is None
    failures = _events(service, EVENT_EMAIL_SEND_FAILED)
    assert len(failures) == 1 and rows[0]["lead_id"] in failures[0]["payload_json"]


# --- consent and validation --------------------------------------------------


def test_no_consent_no_application(settings, service, email_outbox) -> None:
    app = _app(settings, service, email_outbox)

    response = _client(app).post("/api/public/leads", json={**APPLICATION, "consent": False})

    assert response.status_code == 422
    assert service.db.list_leads(limit=10)[1] == 0
    assert email_outbox.sent == []


def test_oversized_and_malformed_fields_are_refused(settings, service, email_outbox) -> None:
    app = _app(settings, service, email_outbox)
    client = _client(app)

    assert client.post("/api/public/leads", json={**APPLICATION, "first_name": "x" * 81}).status_code == 422
    assert client.post("/api/public/leads", json={**APPLICATION, "first_name": "   "}).status_code == 422
    assert client.post("/api/public/leads", json={**APPLICATION, "last_name": "x" * 81}).status_code == 422
    without_first_name = {key: value for key, value in APPLICATION.items() if key != "first_name"}
    assert client.post("/api/public/leads", json=without_first_name).status_code == 422
    without_email = {key: value for key, value in APPLICATION.items() if key != "email"}
    assert client.post("/api/public/leads", json=without_email).status_code == 422
    assert client.post("/api/public/leads", json={**APPLICATION, "email": "not-an-address"}).status_code == 422
    assert client.post("/api/public/leads", json={**APPLICATION, "phone": "call me"}).status_code == 422
    assert client.post("/api/public/leads", json={**APPLICATION, "interest": "buy"}).status_code == 422
    assert client.post("/api/public/leads", json={**APPLICATION, "consent_version": "v1"}).status_code == 422
    assert client.post("/api/public/leads", json={**APPLICATION, "source_page": "https://evil.test/"}).status_code == 422
    assert client.post("/api/public/leads", json={**APPLICATION, "utm": {"utm_source": "unknown"}}).status_code == 422
    assert client.post("/api/public/leads", json={**APPLICATION, "utm": {"evil": "x"}}).status_code == 422
    assert service.db.list_leads(limit=10)[1] == 0


def test_the_names_and_the_address_are_trimmed_and_cleaned(settings, service, email_outbox) -> None:
    app = _app(settings, service, email_outbox)

    response = _client(app).post(
        "/api/public/leads",
        json={**APPLICATION, "first_name": "  Анна ", "last_name": " Петрова\x00\x07 ", "email": "  anna@integrator.test "},
    )

    assert response.status_code == 202
    row = service.db.list_leads(limit=10)[0][0]
    assert row["email"] == "anna@integrator.test"
    assert row["name"] == "Анна Петрова"


# --- enumeration: the answer never changes -----------------------------------


def test_the_honeypot_answers_like_a_real_application_and_stores_nothing(settings, service, email_outbox) -> None:
    app = _app(settings, service, email_outbox)

    response = _client(app).post("/api/public/leads", json={**APPLICATION, "website": "https://spam.test"})

    assert response.status_code == 202
    assert response.json() == {"status": "accepted"}
    assert service.db.list_leads(limit=10)[1] == 0
    assert email_outbox.sent == []
    events = _events(service, EVENT_LEAD_SUBMITTED)
    assert len(events) == 1 and events[0]["outcome"] == "denied" and events[0]["reason"] == "honeypot"


def test_a_repeat_from_the_same_contact_merges_into_its_row(settings, service, email_outbox) -> None:
    app = _app(settings, service, email_outbox)
    client = _client(app)
    assert client.post("/api/public/leads", json=APPLICATION).status_code == 202
    service.db.update_lead_status(service.db.list_leads(limit=1)[0][0]["lead_id"], "closed", closed_reason="declined", admin_note=None, by="admin")

    response = client.post("/api/public/leads", json={**APPLICATION, "phone": "+7 911 111-11-11", "interest": "other"})

    assert response.status_code == 202 and response.json() == {"status": "accepted"}
    rows, total = service.db.list_leads(limit=10)
    assert total == 1, "no second row for the same contact inside the window"
    assert rows[0]["status"] == "new", "a closed lead reopens on a repeat"
    # What the repeat brought is kept with the row: which button, the name, the phone.
    assert "Оставить заявку" in rows[0]["message"] and "+7 911 111-11-11" in rows[0]["message"]
    reasons = [row["reason"] for row in _events(service, EVENT_LEAD_SUBMITTED)]
    assert sorted(reasons) == ["created", "merged"]
    assert len(email_outbox.sent) == 1, "a repeat inside a day is not a second mail"


def test_a_repeat_after_a_day_is_mailed_again(settings, service, email_outbox) -> None:
    app = _app(settings, service, email_outbox)
    client = _client(app)
    client.post("/api/public/leads", json=APPLICATION)
    lead_id = service.db.list_leads(limit=1)[0][0]["lead_id"]
    service.db.mark_lead_notified(lead_id, at="2020-01-01T00:00:00")

    client.post("/api/public/leads", json={**APPLICATION, "phone": "+7 922 222-22-22"})

    assert len(email_outbox.sent) == 2
    assert email_outbox.sent[1].subject == "Повторная заявка с ainewsdesk.ru/business/"


# --- rate limits --------------------------------------------------------------


def test_one_address_is_throttled_after_the_sign_in_limit(settings, service, email_outbox) -> None:
    app = _app(settings, service, email_outbox)
    client = _client(app)

    for index in range(settings.login_attempt_limit):
        response = client.post("/api/public/leads", json={**APPLICATION, "email": f"person{index}@example.test"})
        assert response.status_code == 202

    blocked = client.post("/api/public/leads", json={**APPLICATION, "email": "late@example.test"})

    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1
    assert service.db.list_leads(limit=100)[1] == settings.login_attempt_limit
    # Another address is not affected by this one's budget.
    assert _client(app, "203.0.113.45").post("/api/public/leads", json={**APPLICATION, "email": "other@example.test"}).status_code == 202


def test_honeypot_hits_do_not_spend_the_service_ceiling(settings, service, email_outbox) -> None:
    app = _app(settings, service, email_outbox)

    for index in range(60):
        response = _client(app, f"198.51.100.{index + 1}").post("/api/public/leads", json={**APPLICATION, "website": "x"})
        assert response.status_code == 202

    fresh = _client(app, "203.0.113.99").post("/api/public/leads", json=APPLICATION)
    assert fresh.status_code == 202
    assert service.db.list_leads(limit=100)[1] == 1


def test_the_service_ceiling_counts_created_rows(settings, service, email_outbox) -> None:
    app = _app(settings, service, email_outbox)

    for index in range(60):
        ip = f"198.51.100.{index // settings.login_attempt_limit + 1}"
        response = _client(app, ip).post("/api/public/leads", json={**APPLICATION, "email": f"p{index}@example.test"})
        assert response.status_code == 202, index

    blocked = _client(app, "203.0.113.99").post("/api/public/leads", json={**APPLICATION, "email": "late@example.test"})

    assert blocked.status_code == 429
    assert 1 <= int(blocked.headers["Retry-After"]) <= 3600
    assert service.db.list_leads(limit=100)[1] == 60
    denied = [row for row in _events(service, EVENT_LEAD_SUBMITTED) if row["reason"] == "hourly_ceiling"]
    assert len(denied) == 1 and denied[0]["outcome"] == "denied"


# --- the switch and the origin -----------------------------------------------


def test_the_intake_does_not_exist_while_it_is_switched_off(settings, service, email_outbox) -> None:
    # The operator's hard off: the page is on, `LEADS_ENABLED=false` in `.env`.
    store_landing_enabled(service.db, True, by="test")
    app = build_app(settings.model_copy(update={"leads_enabled": False}), service)
    client = _client(app)

    assert client.post("/api/public/leads", json=APPLICATION).status_code == 404
    assert client.post("/api/public/leads", json={}).status_code == 404, "an empty probe learns nothing about the form"
    assert service.db.list_leads(limit=10)[1] == 0


def test_a_cross_site_post_is_refused_in_production(email_outbox) -> None:
    settings = production_settings(cors_allow_origins=["https://ainewsdesk.example"], leads_enabled=True)
    service = AINewsService(settings=settings, db=Database(":memory:"), generator=ContentGenerator(settings=settings))
    store_landing_enabled(service.db, True, by="test")
    app = build_app(settings, service)
    client = _client(app)

    refused = client.post("/api/public/leads", json=APPLICATION)
    assert refused.status_code == 403
    assert refused.json()["detail"] == "origin is not allowed"
    assert client.post("/api/public/leads", json={}).status_code == 403, "the origin is checked before the body"

    foreign = client.post("/api/public/leads", json=APPLICATION, headers={"Origin": "https://evil.example"})
    assert foreign.status_code == 403

    accepted = client.post("/api/public/leads", json=APPLICATION, headers={"Origin": "https://ainewsdesk.example"})
    assert accepted.status_code == 202
    assert service.db.list_leads(limit=10)[1] == 1
