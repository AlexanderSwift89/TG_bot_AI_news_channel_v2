"""Outgoing mail, on `smtplib` from the standard library.

The service has never sent an email; SLA reminders go to stdout and nothing
else. A verification code has to reach a person, so this adds the smallest
transport that can do it.

No dependency is added. The rest of the project hand-rolled its HTTP client on
`urllib` rather than take `httpx`, and SMTP with implicit TLS is about fifteen
lines of `smtplib` -- a mail library would be a much larger surface than the
problem.

The default host is Yandex Cloud Postbox, which sits in the same cloud as the
VM and the image provider and authenticates with a static access key rather than
a mailbox password. Nothing here is specific to it: the same code talks to
Yandex 360 (`smtp.yandex.ru:465`) or any other provider by changing `.env`.

Resolution mirrors `resolve_content_provider()` in `app.content_generation`:
`auto` picks SMTP when it is configured and otherwise falls back to a local
implementation, which is what keeps the test suite offline.
"""

from __future__ import annotations

import smtplib
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Protocol

from app.config import Settings

# How many sent messages the local sender keeps. Enough for a test to read the
# code it just triggered, bounded so a long-running dev process cannot grow.
_LOCAL_OUTBOX_LIMIT = 50


class EmailDeliveryError(RuntimeError):
    """Delivery failed. Carries no provider text -- see `send` for why."""


@dataclass(slots=True)
class OutgoingEmail:
    to: str
    subject: str
    body: str
    # Set on a notification the recipient answers by replying: the
    # administrator's reply to a lead goes to the visitor, not to `From`.
    reply_to: str | None = None


class EmailSender(Protocol):
    name: str

    def send(self, message: OutgoingEmail) -> None: ...


@dataclass
class LocalEmailSender:
    """Keeps messages in memory instead of sending them.

    The offline default, and the seam the tests read. It prints the body during
    development so a code can be copied out of the terminal -- but never in
    production, where printing a live second factor into the container log would
    undo the point of having one.
    """

    production: bool = False
    name: str = "local"
    sent: list[OutgoingEmail] = field(default_factory=list)

    def send(self, message: OutgoingEmail) -> None:
        self.sent.append(message)
        del self.sent[:-_LOCAL_OUTBOX_LIMIT]
        if self.production:
            print(f"[email] suppressed message to {message.to}")
            return
        print(f"[email] to={message.to} subject={message.subject}\n{message.body}")


@dataclass(slots=True)
class SmtpEmailSender:
    settings: Settings
    name: str = "smtp"

    def send(self, message: OutgoingEmail) -> None:
        payload = EmailMessage()
        payload["From"] = self._from_header()
        payload["To"] = message.to
        payload["Subject"] = message.subject
        if message.reply_to:
            payload["Reply-To"] = message.reply_to
        payload.set_content(message.body)
        try:
            with self._connect() as client:
                if self.settings.smtp_username:
                    client.login(self.settings.smtp_username, self.settings.smtp_password)
                client.send_message(payload)
        except (smtplib.SMTPException, OSError) as exc:
            # The provider's own text is deliberately dropped rather than
            # forwarded: it can quote the recipient address or the credential
            # that failed, and this error is written to the security journal.
            raise EmailDeliveryError(type(exc).__name__) from exc

    def _connect(self) -> smtplib.SMTP:
        if self.settings.smtp_use_ssl:
            return smtplib.SMTP_SSL(
                self.settings.smtp_host,
                self.settings.smtp_port,
                timeout=self.settings.smtp_timeout_seconds,
            )
        client = smtplib.SMTP(
            self.settings.smtp_host,
            self.settings.smtp_port,
            timeout=self.settings.smtp_timeout_seconds,
        )
        client.starttls()
        return client

    def _from_header(self) -> str:
        if self.settings.smtp_from_name:
            return f"{self.settings.smtp_from_name} <{self.settings.smtp_from}>"
        return self.settings.smtp_from


def smtp_is_configured(settings: Settings) -> bool:
    return bool(settings.smtp_host and settings.smtp_from)


def resolve_email_sender(settings: Settings) -> EmailSender:
    production = settings.app_env == "production"
    if settings.email_provider == "local":
        return LocalEmailSender(production=production)
    if settings.email_provider == "smtp":
        return SmtpEmailSender(settings=settings)
    if smtp_is_configured(settings):
        return SmtpEmailSender(settings=settings)
    return LocalEmailSender(production=production)
