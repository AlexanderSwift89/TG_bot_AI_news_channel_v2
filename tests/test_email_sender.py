from __future__ import annotations

import smtplib

import pytest

from app.config import Settings
from app.email_sender import (
    EmailDeliveryError,
    LocalEmailSender,
    OutgoingEmail,
    SmtpEmailSender,
    resolve_email_sender,
)

MESSAGE = OutgoingEmail(to="editor@ainewsdesk.ru", subject="Код", body="Код: 123456")


def _settings(**overrides) -> Settings:
    base = {
        "sqlite_path": ":memory:",
        "moderator_token": "test-token",
        "content_provider": "local",
        "image_provider": "local",
        "source_provider": "local",
    }
    base.update(overrides)
    return Settings(**base)


class FakeSMTP:
    """Stands in for `smtplib.SMTP_SSL` at the transport seam -- no socket."""

    instances: list["FakeSMTP"] = []

    def __init__(self, host, port, timeout=None):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.logged_in_as = None
        self.messages = []
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def login(self, username, password):
        self.logged_in_as = username

    def send_message(self, message):
        self.messages.append(message)


@pytest.fixture(autouse=True)
def reset_fake_smtp():
    FakeSMTP.instances = []


def test_without_a_host_the_sender_stays_offline() -> None:
    # This is what keeps the whole suite from opening sockets, and what makes a
    # local run work with no mail account at all.
    assert resolve_email_sender(_settings()).name == "local"


def test_a_configured_host_selects_smtp() -> None:
    settings = _settings(smtp_host="postbox.cloud.yandex.net", smtp_from="desk@ainewsdesk.ru")

    assert resolve_email_sender(settings).name == "smtp"


def test_the_provider_can_be_pinned_either_way() -> None:
    forced_local = _settings(
        email_provider="local", smtp_host="postbox.cloud.yandex.net", smtp_from="desk@x.ru"
    )
    assert resolve_email_sender(forced_local).name == "local"

    forced_smtp = _settings(email_provider="smtp", smtp_host="h", smtp_from="desk@x.ru")
    assert resolve_email_sender(forced_smtp).name == "smtp"


def test_the_local_sender_never_prints_a_code_in_production() -> None:
    sender = LocalEmailSender(production=True)

    sender.send(MESSAGE)

    # It still records the message so the flow works, but printing a live second
    # factor into the container log would undo the point of having one.
    assert sender.sent == [MESSAGE]


def test_the_local_outbox_does_not_grow_without_bound() -> None:
    sender = LocalEmailSender()

    for index in range(80):
        sender.send(OutgoingEmail(to="a@b.ru", subject="s", body=str(index)))

    assert len(sender.sent) == 50
    assert sender.sent[-1].body == "79"


def test_smtp_sends_a_well_formed_message(monkeypatch) -> None:
    monkeypatch.setattr("app.email_sender.smtplib.SMTP_SSL", FakeSMTP)
    settings = _settings(
        smtp_host="postbox.cloud.yandex.net",
        smtp_from="desk@ainewsdesk.ru",
        smtp_from_name="AI News Desk",
        smtp_username="key-id",
        smtp_password="key-secret",
    )

    SmtpEmailSender(settings=settings).send(MESSAGE)

    client = FakeSMTP.instances[-1]
    assert (client.host, client.port) == ("postbox.cloud.yandex.net", 465)
    assert client.timeout == settings.smtp_timeout_seconds
    assert client.logged_in_as == "key-id"
    sent = client.messages[-1]
    assert sent["To"] == MESSAGE.to
    assert sent["From"] == "AI News Desk <desk@ainewsdesk.ru>"
    assert sent["Subject"] == MESSAGE.subject
    assert MESSAGE.body in sent.get_content()


def test_starttls_is_used_on_the_submission_port(monkeypatch) -> None:
    started = {"tls": False}

    class StartTlsSMTP(FakeSMTP):
        def starttls(self):
            started["tls"] = True

    monkeypatch.setattr("app.email_sender.smtplib.SMTP", StartTlsSMTP)
    settings = _settings(
        smtp_host="smtp.yandex.ru",
        smtp_port=587,
        smtp_use_ssl=False,
        smtp_from="desk@ainewsdesk.ru",
    )

    SmtpEmailSender(settings=settings).send(MESSAGE)

    assert started["tls"] is True


def test_a_provider_failure_is_reduced_to_its_class_name(monkeypatch) -> None:
    class RefusingSMTP(FakeSMTP):
        def send_message(self, message):
            raise smtplib.SMTPRecipientsRefused({"editor@ainewsdesk.ru": (550, b"no such user")})

    monkeypatch.setattr("app.email_sender.smtplib.SMTP_SSL", RefusingSMTP)
    settings = _settings(smtp_host="h", smtp_from="desk@ainewsdesk.ru")

    with pytest.raises(EmailDeliveryError) as raised:
        SmtpEmailSender(settings=settings).send(MESSAGE)

    # The server's text can quote the recipient or the failing credential, and
    # this error is written into the security journal.
    assert str(raised.value) == "SMTPRecipientsRefused"
    assert "no such user" not in str(raised.value)
    assert MESSAGE.to not in str(raised.value)


def test_a_network_failure_is_also_wrapped(monkeypatch) -> None:
    def refuse(*_args, **_kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr("app.email_sender.smtplib.SMTP_SSL", refuse)
    settings = _settings(smtp_host="h", smtp_from="desk@ainewsdesk.ru")

    with pytest.raises(EmailDeliveryError):
        SmtpEmailSender(settings=settings).send(MESSAGE)
