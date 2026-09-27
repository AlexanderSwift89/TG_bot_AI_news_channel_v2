"""Secrets sent by email, for the five moments that need one.

`login_2fa` is a second factor at sign-in, `email_verify` proves an address
belongs to the person claiming it, `credentials_change` guards the most
dangerous operation in the console -- taking over the account -- `invite`
lets an administrator hand out access without ever choosing someone's password,
and `password_reset` lets a person who forgot theirs choose a new one.

A six-digit code has a keyspace of one million, so nothing about the code itself
makes it strong. Its strength is entirely the attempt ceiling, the ten-minute
expiry, and the rule that issuing a new code retires the old one. Those three
limits are the security control; treat them as load-bearing.

`password_reset` is the exception, because anybody who knows a login can ask
for one: five attempts times five sends an hour would make six digits
guessable. Its secret is `token_urlsafe(32)` -- 256 bits -- stored as the same
PBKDF2 hash, and it travels in the *fragment* of a link (`#reset=<id>.<secret>`):
a fragment is never sent to a server, so it stays out of access logs and the
Referer (`openspec/changes/moderator-password-recovery-v1`). A new reset link
does not retire the previous one: with 256 bits there is nothing to guess, and
retiring would let a stranger kill each link the owner receives.

The pending change travels in `payload_json` as a *hash*, never as a usable
secret: a `credentials_change` row can therefore be written before the code is
confirmed without the database ever holding the new password.
"""

from __future__ import annotations

import json
import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.auth_passwords import generate_code, hash_code, verify_code
from app.config import Settings
from app.db import Database
from app.email_sender import EmailDeliveryError, EmailSender, OutgoingEmail
from app.time_utils import utc_now_naive

PURPOSE_LOGIN_2FA = "login_2fa"
PURPOSE_EMAIL_VERIFY = "email_verify"
PURPOSE_CREDENTIALS_CHANGE = "credentials_change"
PURPOSE_INVITE = "invite"
PURPOSE_PASSWORD_RESET = "password_reset"
PURPOSES: tuple[str, ...] = (
    PURPOSE_LOGIN_2FA,
    PURPOSE_EMAIL_VERIFY,
    PURPOSE_CREDENTIALS_CHANGE,
    PURPOSE_INVITE,
    PURPOSE_PASSWORD_RESET,
)

# The purposes whose secret is long enough not to need "one live code at a
# time"; see the module docstring.
_PURPOSES_KEEPING_EARLIER_LINKS = frozenset({PURPOSE_PASSWORD_RESET})

# A day's ceiling on top of the hourly one, for the purpose a stranger can come
# closest to: an address code confirms a pending registration. Five sends an
# hour at five attempts a code leave some six hundred guesses a day at six
# digits; ten sends a day leave fifty. Not a setting: it is a security bound,
# and a person who needs more than ten codes in a day has a delivery problem.
EMAIL_VERIFY_MAX_SENDS_PER_DAY = 10
_DAILY_SEND_CEILINGS: dict[str, int] = {PURPOSE_EMAIL_VERIFY: EMAIL_VERIFY_MAX_SENDS_PER_DAY}

# The longest window a send ceiling counts over. The ceilings count rows of
# `auth_challenges`, so the retention purge keeps even expired rows this long
# (`app.security_audit.purge_if_due`); otherwise the hourly purge would reset
# the day's count.
SEND_CEILING_WINDOW = timedelta(days=1)

_SECRET_FACTORIES: dict[str, Callable[[], str]] = {
    PURPOSE_PASSWORD_RESET: lambda: secrets.token_urlsafe(32),
}

_SUBJECTS = {
    PURPOSE_LOGIN_2FA: "AI News Desk — код для входа",
    PURPOSE_EMAIL_VERIFY: "AI News Desk — подтверждение адреса",
    PURPOSE_CREDENTIALS_CHANGE: "AI News Desk — смена учётных данных",
    PURPOSE_INVITE: "AI News Desk — доступ к кабинету редакции",
    PURPOSE_PASSWORD_RESET: "AI News Desk — восстановление доступа",
}

_BODIES = {
    PURPOSE_LOGIN_2FA: (
        "Код для входа в кабинет: {code}\n\n"
        "Он действует {minutes} мин. Если вход выполняли не вы — смените пароль."
    ),
    PURPOSE_EMAIL_VERIFY: (
        "Код подтверждения адреса: {code}\n\n"
        "Он действует {minutes} мин. Если вы не добавляли этот адрес, просто игнорируйте письмо."
    ),
    PURPOSE_CREDENTIALS_CHANGE: (
        "Код для смены логина или пароля: {code}\n\n"
        "Он действует {minutes} мин. Если смену запрашивали не вы — немедленно смените пароль "
        "и завершите чужие сессии во вкладке «Доступ»."
    ),
    PURPOSE_INVITE: (
        "Вам открыт доступ к кабинету AI News Desk.\n\n"
        "Логин: {login}\n"
        "Код приглашения: {code}\n\n"
        "Откройте {link} и задайте пароль. Код действует {minutes} мин.\n"
        "Ссылки без кода недостаточно — оба значения нужны вместе."
    ),
    PURPOSE_PASSWORD_RESET: (
        "Вы запросили восстановление доступа к кабинету AI News Desk.\n\n"
        "Логин: {login}\n\n"
        "Чтобы задать новый пароль, откройте ссылку:\n{link}\n\n"
        "Ссылка действует {minutes} мин и сработает один раз. После смены пароля "
        "все сеансы будут завершены.\n"
        "Если вы не запрашивали восстановление, ничего не делайте: пароль останется прежним."
    ),
}

NOTICE_SUBJECT = "AI News Desk — учётные данные изменены"
NOTICE_BODY = (
    "Логин или пароль вашей учётной записи только что изменены, все остальные сессии завершены.\n\n"
    "Если это были не вы, обратитесь к администратору сервиса: доступ нужно восстановить вручную."
)

# Which change the notice reports. A reset ends *every* session and removes a
# linked Yandex ID, and its owner can act on it alone, so it gets its own text
# rather than the credential change's "other sessions" and "ask the admin".
NOTICE_CREDENTIALS_CHANGED = "credentials_changed"
NOTICE_PASSWORD_RESET = "password_reset"
NOTICE_PASSWORD_RESET_BY_OPERATOR = "password_reset_by_operator"
_NOTICES = {
    NOTICE_PASSWORD_RESET_BY_OPERATOR: (
        "AI News Desk — пароль изменён оператором",
        "Пароль вашей учётной записи AI News Desk изменён оператором сервиса на сервере. "
        "Все сеансы завершены; привязка Yandex ID, если она была, снята — войдите с новым "
        "паролем и при желании привяжите Yandex ID заново во вкладке «Доступ».\n\n"
        "Если вы не просили восстановить доступ, свяжитесь с оператором сервиса.",
    ),
    NOTICE_CREDENTIALS_CHANGED: (NOTICE_SUBJECT, NOTICE_BODY),
    NOTICE_PASSWORD_RESET: (
        "AI News Desk — пароль изменён по ссылке восстановления",
        "Пароль вашей учётной записи AI News Desk только что изменён по ссылке восстановления, "
        "отправленной на этот адрес. Все сеансы завершены; привязка Yandex ID, если она была, "
        "снята — войдите с новым паролем и при желании привяжите Yandex ID заново во вкладке "
        "«Доступ».\n\n"
        "Если восстановление запускали не вы, кто-то читает вашу почту: смените пароль почтового "
        "ящика, затем снова воспользуйтесь «Забыли пароль?» в окне входа.",
    ),
}


class ChallengeError(ValueError):
    """A refused challenge operation, mapped to a 4xx by the caller."""


@dataclass(slots=True)
class IssuedChallenge:
    challenge_id: str
    expires_at: str
    resend_after_seconds: int


@dataclass(slots=True)
class VerifiedChallenge:
    account_id: str
    purpose: str
    destination: str
    payload: dict[str, object]


def issue_challenge(
    db: Database,
    settings: Settings,
    sender: EmailSender,
    account_id: str,
    purpose: str,
    destination: str,
    payload: dict[str, object] | None = None,
    ip: str | None = None,
    link_base: str = "",
) -> IssuedChallenge:
    """Mint a code, retire any previous one, and deliver it.

    `link_base` exists because an invitation has to name a URL containing the
    challenge id, which does not exist until the row is written -- so the link is
    composed here rather than by the caller.

    Raises `ChallengeError` when the caller is asking too often, and
    `EmailDeliveryError` when the message could not be handed to the provider --
    the two are distinct because only the first is the caller's fault.
    """

    if purpose not in PURPOSES:
        raise ChallengeError("unknown challenge purpose")
    if not destination:
        raise ChallengeError("no verified email address is available")

    now = utc_now_naive()
    _enforce_send_limits(db, settings, account_id, purpose, now)

    # Retire the account's other live codes for this purpose first: several
    # valid codes at once would multiply the guessing surface.
    if purpose not in _PURPOSES_KEEPING_EARLIER_LINKS:
        db.supersede_challenges(account_id, purpose)

    code = _SECRET_FACTORIES.get(purpose, generate_code)()
    challenge_id = uuid.uuid4().hex
    ttl_minutes = _ttl_minutes(settings, purpose)
    expires_at = now + timedelta(minutes=ttl_minutes)
    db.insert_challenge(
        challenge_id=challenge_id,
        purpose=purpose,
        account_id=account_id,
        destination=destination,
        code_hash=hash_code(code),
        expires_at=expires_at.isoformat(),
        max_attempts=settings.auth_challenge_max_attempts,
        ip=ip,
        payload_json=json.dumps(payload or {}, ensure_ascii=False),
    )

    try:
        sender.send(
            OutgoingEmail(
                to=destination,
                subject=_SUBJECTS[purpose],
                body=_BODIES[purpose].format(
                    code=code,
                    minutes=ttl_minutes,
                    # Only the invite and reset bodies use these; the others
                    # ignore them.
                    login=(payload or {}).get("login", ""),
                    link=_link(purpose, link_base, challenge_id, code),
                ),
            )
        )
    except EmailDeliveryError:
        # An undeliverable code is worse than none: it would sit there consuming
        # the account's send budget and inviting guesses.
        db.consume_challenge(challenge_id, "delivery_failed")
        raise

    return IssuedChallenge(
        challenge_id=challenge_id,
        expires_at=expires_at.isoformat(),
        resend_after_seconds=settings.auth_challenge_resend_seconds,
    )


def _ttl_minutes(settings: Settings, purpose: str) -> int:
    # A reset mail is read later than a sign-in code is typed: it has its own,
    # longer lifetime (`PASSWORD_RESET_TTL_MINUTES`).
    if purpose == PURPOSE_PASSWORD_RESET:
        return settings.password_reset_ttl_minutes
    return settings.auth_challenge_ttl_minutes


def _link(purpose: str, link_base: str, challenge_id: str, secret: str) -> str:
    if purpose == PURPOSE_INVITE:
        # The code travels separately in the same mail; the link alone is not
        # enough, so it may sit in the query string.
        return f"{link_base}?invite={challenge_id}" if link_base else ""
    if purpose == PURPOSE_PASSWORD_RESET:
        # The whole capability is in the link, so it rides in the fragment.
        return f"{link_base}#reset={challenge_id}.{secret}"
    return ""


def _enforce_send_limits(
    db: Database,
    settings: Settings,
    account_id: str,
    purpose: str,
    now: datetime,
) -> None:
    live = db.latest_live_challenge(account_id, purpose, now.isoformat())
    if live is not None:
        elapsed = _seconds_between(live["last_sent_at"], now)
        if elapsed < settings.auth_challenge_resend_seconds:
            wait = int(settings.auth_challenge_resend_seconds - elapsed)
            raise ChallengeError(f"a code was already sent; try again in {max(1, wait)} seconds")

    window_start = (now - timedelta(hours=1)).isoformat()
    if (
        db.count_challenges_since(account_id, purpose, window_start)
        >= settings.auth_challenge_max_sends_per_hour
    ):
        raise ChallengeError("too many codes requested; try again later")

    daily = _DAILY_SEND_CEILINGS.get(purpose)
    if (
        daily is not None
        and db.count_challenges_since(account_id, purpose, (now - SEND_CEILING_WINDOW).isoformat())
        >= daily
    ):
        raise ChallengeError("too many codes requested today; try again tomorrow")


def verify_challenge(
    db: Database,
    settings: Settings,
    challenge_id: str,
    code: str,
    expected_purpose: str,
) -> VerifiedChallenge:
    """Spend a code, or explain why it cannot be spent.

    `expected_purpose` is checked rather than trusted from the row: without it a
    code mailed for signing in could be replayed to authorise a password change,
    which is a strictly more dangerous operation.
    """

    verified = authenticate_challenge(db, settings, challenge_id, code, expected_purpose)
    spend_challenge(db, challenge_id)
    return verified


def authenticate_challenge(
    db: Database,
    settings: Settings,
    challenge_id: str,
    code: str,
    expected_purpose: str,
) -> VerifiedChallenge:
    """Prove a code without spending it; `spend_challenge` spends it.

    Two steps rather than one because some callers must validate input tied to
    the account the code belongs to -- a new password that must not contain the
    login -- and can only do so once the secret is proven: checked earlier, a
    bare challenge id would answer "which login is this for". A refusal at that
    point must leave the code live, or a weak password would burn an
    invitation. The attempt is still counted here, before the comparison, so
    the split hands nobody a second budget of guesses.
    """

    row = db.find_challenge(challenge_id)
    if row is None or row["purpose"] != expected_purpose:
        raise ChallengeError("verification code is not valid")
    if row["consumed_at"] is not None:
        raise ChallengeError("verification code is not valid")
    if _is_expired(row["expires_at"]):
        db.consume_challenge(challenge_id, "expired")
        raise ChallengeError("verification code has expired")

    # Counted and committed before the comparison, so a dropped connection
    # cannot hand the caller a fresh budget of guesses.
    attempts = db.register_challenge_attempt(challenge_id)
    if attempts > int(row["max_attempts"]):
        db.consume_challenge(challenge_id, "too_many_attempts")
        raise ChallengeError("too many attempts for this code")

    if not verify_code(code, str(row["code_hash"])):
        if attempts >= int(row["max_attempts"]):
            db.consume_challenge(challenge_id, "too_many_attempts")
        raise ChallengeError("verification code is not valid")

    try:
        payload = json.loads(row["payload_json"])
    except (TypeError, ValueError):
        payload = {}
    return VerifiedChallenge(
        account_id=str(row["account_id"]),
        purpose=str(row["purpose"]),
        destination=str(row["destination"]),
        payload=payload if isinstance(payload, dict) else {},
    )


def spend_challenge(db: Database, challenge_id: str) -> None:
    """Consume a proven code exactly once.

    The guard is inside the UPDATE, so of two requests that proved the same
    code concurrently only one spends it; the other is told it is not valid.
    """

    if not db.consume_challenge(challenge_id, "verified"):
        # Lost a race with a concurrent verification of the same code.
        raise ChallengeError("verification code is not valid")


def send_credentials_changed_notice(
    sender: EmailSender, destination: str, kind: str = NOTICE_CREDENTIALS_CHANGED
) -> None:
    """Tell the previous address that the credentials moved.

    Sent to the address on record *before* the change, so a takeover cannot be
    silent. Failure is swallowed: the change has already been applied, and
    reporting an error here would suggest otherwise.
    """

    if not destination:
        return
    subject, body = _NOTICES[kind]
    try:
        sender.send(OutgoingEmail(to=destination, subject=subject, body=body))
    except EmailDeliveryError:
        pass


def _is_expired(expires_at: str) -> bool:
    try:
        return datetime.fromisoformat(str(expires_at)) <= utc_now_naive()
    except (TypeError, ValueError):
        return True


def _seconds_between(stamp: str | None, now: datetime) -> float:
    if not stamp:
        return float("inf")
    try:
        return (now - datetime.fromisoformat(str(stamp))).total_seconds()
    except (TypeError, ValueError):
        return float("inf")
