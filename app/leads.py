"""Applications from the public landing page (`presale-landing-leads-v1`).

A visitor of `/business/` leaves a first name and an e-mail, and if they like a
last name and a phone (owner, 2026-09-25); the button that opened the form is
the interest. The administrator answers by mail and moves the lead through
`new -> contacted -> closed`. This module holds the vocabulary, the intake and
the notification. Nothing here is HTTP: the router (`app/api/leads.py`)
parses and gates, this decides.

Personal data goes into the `leads` table and into the notification mail, and
nowhere else -- the security journal carries only `lead_id`.
"""

from __future__ import annotations

import json
import math
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.config import Settings
from app.db import Database
from app.email_sender import EmailDeliveryError, EmailSender, OutgoingEmail
from app.security_audit import (
    EVENT_EMAIL_SEND_FAILED,
    EVENT_LEAD_SUBMITTED,
    OUTCOME_DENIED,
    OUTCOME_FAILURE,
    OUTCOME_SUCCESS,
    public_post_throttle,
    record_event,
)
from app.time_utils import utc_now_naive

LEAD_STATUSES: tuple[str, ...] = ("new", "contacted", "closed")
CLOSED_REASONS: tuple[str, ...] = ("pilot_started", "declined", "no_response", "spam")
INTERESTS: tuple[str, ...] = ("pilot", "editorial", "agency", "other")
# How the notification names the interest: the label of the button that
# opened the form, so the administrator reads what the visitor clicked.
INTEREST_LABELS: dict[str, str] = {
    "pilot": "Записаться на пилот",
    "other": "Оставить заявку",
    "editorial": "Тариф «Редакция»",
    "agency": "Тариф «Агентство»",
}
LANGUAGES: tuple[str, ...] = ("ru", "en")
# The sources the launch plan names; anything else is a typo in a link, not a
# campaign, and is refused so the funnel numbers stay comparable.
UTM_SOURCES: tuple[str, ...] = ("max", "tg", "email", "direct", "site")
UTM_KEY_PATTERN = re.compile(r"^utm_[a-z]{1,20}$")
UTM_MAX_KEYS = 8
UTM_MAX_VALUE_LENGTH = 120

# A ceiling for the whole service, counted on rows actually created: a bot
# rotating addresses can spend its per-address budget on the honeypot as often
# as it likes without locking real visitors out.
LEADS_HOURLY_CEILING = 60
# A contact who writes again inside the window lands in the same row.
DUPLICATE_WINDOW_DAYS = 7
# ...and the administrator hears about a repeat at most this often.
NOTIFY_MERGED_INTERVAL_HOURS = 24

# Subjects are constants: nothing a visitor typed reaches a mail header.
NOTIFICATION_SUBJECT = "Новая заявка с ainewsdesk.ru/business/"
NOTIFICATION_SUBJECT_MERGED = "Повторная заявка с ainewsdesk.ru/business/"

# Tabs and line breaks stay (a message is prose); other control characters go.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@dataclass(slots=True, frozen=True)
class LeadSubmission:
    """What the form sent, already validated by `LeadRequest`."""

    first_name: str
    last_name: str | None
    email: str
    phone: str | None
    interest: str
    language: str
    source_page: str | None
    utm: dict[str, str]
    consent_version: str
    website: str


@dataclass(slots=True, frozen=True)
class LeadOutcome:
    kind: str  # created | merged | honeypot
    lead_id: str | None
    notified: bool


def _clean(value: str | None) -> str:
    return _CONTROL.sub("", value or "").strip()


def _seconds_until(oldest: str | None, now: datetime, window_seconds: int) -> int:
    if not oldest:
        return window_seconds
    try:
        elapsed = (now - datetime.fromisoformat(str(oldest))).total_seconds()
    except (TypeError, ValueError):
        return window_seconds
    return max(1, math.ceil(window_seconds - elapsed))


def throttle_retry_after(db: Database, settings: Settings, ip: str | None) -> int | None:
    """Seconds the caller has to wait, or `None` when the request may proceed.

    Two limits. Per address: every intake event of the address, whatever its
    outcome, counts against the sign-in window and limit -- no new knobs. For
    the service: rows created in the last hour against `LEADS_HOURLY_CEILING`;
    a refusal here is journaled with its reason so the administrator can tell
    a campaign from an attack.
    """

    per_address = public_post_throttle(db, settings, EVENT_LEAD_SUBMITTED, ip)
    if per_address is not None:
        return per_address
    now = utc_now_naive()
    since = (now - timedelta(hours=1)).isoformat()
    created, oldest = db.leads_created_since(since)
    if created >= LEADS_HOURLY_CEILING:
        record_event(db, EVENT_LEAD_SUBMITTED, OUTCOME_DENIED, ip=ip, reason="hourly_ceiling")
        return _seconds_until(oldest, now, 3600)
    return None


def full_name(first_name: str, last_name: str | None) -> str:
    """The contact's name as the desk shows it: first name, then the last one if given."""

    return " ".join(part for part in (_clean(first_name), _clean(last_name)) if part)


def interest_label(interest: str | None) -> str:
    return INTEREST_LABELS.get(interest or "", interest or "—")


def _merge_text(submission: LeadSubmission) -> str:
    """What a repeat brings, appended to the contact's row with its date."""

    details = [
        f"кнопка: {interest_label(submission.interest)}",
        f"имя: {full_name(submission.first_name, submission.last_name)}",
        f"телефон: {_clean(submission.phone) or '—'}",
    ]
    return "Повторная заявка (" + "; ".join(details) + ")"


def _notified_recently(notified_at: str | None, now: datetime) -> bool:
    if not notified_at:
        return False
    try:
        age = now - datetime.fromisoformat(str(notified_at))
    except (TypeError, ValueError):
        return False
    return age < timedelta(hours=NOTIFY_MERGED_INTERVAL_HOURS)


def accept_lead(
    db: Database,
    settings: Settings,
    sender: EmailSender,
    submission: LeadSubmission,
    ip: str | None,
    user_agent: str | None,
) -> LeadOutcome:
    """Store the application and tell the administrator.

    The honeypot answers exactly like a real submission from the outside and
    leaves only a journal row. Lookup and write of the contact happen under one
    hold of the lock so two simultaneous repeats cannot make two rows. The
    mail goes out after the row is committed and outside the lock: SMTP is the
    network, and a slow provider must not stall every other writer.
    """

    now = utc_now_naive()
    if submission.website.strip():
        record_event(db, EVENT_LEAD_SUBMITTED, OUTCOME_DENIED, ip=ip, user_agent=user_agent, reason="honeypot")
        return LeadOutcome("honeypot", None, False)

    since = (now - timedelta(days=DUPLICATE_WINDOW_DAYS)).isoformat()
    with db.lock:
        existing = db.find_recent_lead_by_email(submission.email, since)
        if existing is not None:
            lead_id = str(existing["lead_id"])
            db.append_lead_message(lead_id, _merge_text(submission), at=now.isoformat())
            kind = "merged"
            wants_mail = not _notified_recently(existing["notified_at"], now)
        else:
            lead_id = uuid.uuid4().hex
            db.insert_lead(
                lead_id,
                name=full_name(submission.first_name, submission.last_name),
                email=submission.email,
                company=None,
                phone=_clean(submission.phone) or None,
                interest=submission.interest,
                message=None,
                language=submission.language,
                source_page=submission.source_page,
                utm_json=json.dumps(submission.utm, ensure_ascii=False, sort_keys=True),
                consent_version=submission.consent_version,
                consent_at=now.isoformat(),
                ip=ip,
            )
            kind = "created"
            wants_mail = True
        record_event(
            db,
            EVENT_LEAD_SUBMITTED,
            OUTCOME_SUCCESS,
            ip=ip,
            user_agent=user_agent,
            reason=kind,
            payload={"lead_id": lead_id},
        )

    notified = False
    if wants_mail:
        row = db.find_lead(lead_id)
        notified = _notify(db, settings, sender, row, merged=kind == "merged", ip=ip, user_agent=user_agent)
    return LeadOutcome(kind, lead_id, notified)


def _notify(db: Database, settings: Settings, sender: EmailSender, row, merged: bool, ip: str | None, user_agent: str | None) -> bool:
    message = notification_email(row, settings, merged=merged)
    try:
        sender.send(message)
    except EmailDeliveryError as exc:
        # The visitor still gets 202: the row is safe, and the console shows the
        # lead. The failure is journaled so a silent mail outage is visible.
        record_event(
            db,
            EVENT_EMAIL_SEND_FAILED,
            OUTCOME_FAILURE,
            ip=ip,
            user_agent=user_agent,
            reason=str(exc),
            payload={"lead_id": str(row["lead_id"]), "purpose": "lead_notification"},
        )
        return False
    db.mark_lead_notified(str(row["lead_id"]), at=utc_now_naive().isoformat())
    return True


def utm_of(row) -> dict[str, str]:
    try:
        parsed = json.loads(row["utm_json"] or "{}")
    except (TypeError, ValueError):
        return {}
    return {str(k): str(v) for k, v in parsed.items()} if isinstance(parsed, dict) else {}


def notification_email(row, settings: Settings, merged: bool = False) -> OutgoingEmail:
    """The administrator's mail: labelled fields, plain text, reply goes to the visitor."""

    utm = utm_of(row)
    lines = [
        f"Имя и фамилия: {_clean(row['name'])}",
        f"E-mail: {row['email']}",
        f"Телефон: {_clean(row['phone']) or '—'}",
        f"Кнопка: {interest_label(row['interest'])}",
        f"Язык страницы: {row['language']}",
        f"Страница: {row['source_page'] or '—'}",
        "UTM: " + (", ".join(f"{key}={value}" for key, value in sorted(utm.items())) or "—"),
        f"Согласие: версия {row['consent_version']} от {row['consent_at']}",
    ]
    # A repeat from the same contact is appended to the row with its date.
    history = _clean(row["message"])
    if history:
        lines += ["", "Повторные обращения:", history]
    lines += [
        "",
        f"Заявка: {row['lead_id']}",
        "Ответ на это письмо уйдёт заявителю (Reply-To).",
    ]
    return OutgoingEmail(
        to=settings.leads_notify_email.strip() or settings.admin_email,
        subject=NOTIFICATION_SUBJECT_MERGED if merged else NOTIFICATION_SUBJECT,
        body="\n".join(lines),
        reply_to=str(row["email"]),
    )


def serialize_lead(row) -> dict[str, object]:
    return {
        "lead_id": row["lead_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "status": row["status"],
        "closed_reason": row["closed_reason"],
        "admin_note": row["admin_note"],
        "name": row["name"],
        "email": row["email"],
        "company": row["company"],
        "phone": row["phone"],
        "interest": row["interest"],
        "message": row["message"],
        "language": row["language"],
        "source_page": row["source_page"],
        "utm": utm_of(row),
        "consent_version": row["consent_version"],
        "consent_at": row["consent_at"],
        "ip": row["ip"],
        "status_changed_at": row["status_changed_at"],
        "status_changed_by": row["status_changed_by"],
        "notified_at": row["notified_at"],
    }
