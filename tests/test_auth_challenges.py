from __future__ import annotations

import re
from datetime import datetime, timedelta

import pytest

from app.auth_challenges import (
    EMAIL_VERIFY_MAX_SENDS_PER_DAY,
    PURPOSE_CREDENTIALS_CHANGE,
    PURPOSE_EMAIL_VERIFY,
    PURPOSE_INVITE,
    PURPOSE_LOGIN_2FA,
    PURPOSE_PASSWORD_RESET,
    ChallengeError,
    issue_challenge,
    verify_challenge,
)
from app.email_sender import EmailDeliveryError, LocalEmailSender
from app.time_utils import utc_now_naive

ACCOUNT = "account-under-test"
ADDRESS = "editor@ainewsdesk.ru"


@pytest.fixture()
def sender() -> LocalEmailSender:
    return LocalEmailSender()


def _issue(service, settings, sender, purpose=PURPOSE_EMAIL_VERIFY, payload=None):
    return issue_challenge(
        service.db,
        settings,
        sender,
        account_id=ACCOUNT,
        purpose=purpose,
        destination=ADDRESS,
        payload=payload,
    )


def _code(sender: LocalEmailSender) -> str:
    return re.search(r"\b(\d{6})\b", sender.sent[-1].body).group(1)


def _age_challenge(service, challenge_id: str, **shift) -> None:
    moment = (utc_now_naive() - timedelta(**shift)).isoformat()
    service.db.conn.execute(
        "UPDATE auth_challenges SET last_sent_at = ?, created_at = ? WHERE challenge_id = ?",
        (moment, moment, challenge_id),
    )
    service.db.conn.commit()


def test_a_code_round_trips(service, settings, sender) -> None:
    issued = _issue(service, settings, sender, payload={"email": ADDRESS})

    verified = verify_challenge(
        service.db, settings, issued.challenge_id, _code(sender), PURPOSE_EMAIL_VERIFY
    )

    assert verified.account_id == ACCOUNT
    assert verified.payload == {"email": ADDRESS}
    # The message carries the code; the database keeps only its hash.
    row = service.db.find_challenge(issued.challenge_id)
    assert _code(sender) not in row["code_hash"]


def test_a_code_is_single_use(service, settings, sender) -> None:
    issued = _issue(service, settings, sender)
    code = _code(sender)
    verify_challenge(service.db, settings, issued.challenge_id, code, PURPOSE_EMAIL_VERIFY)

    with pytest.raises(ChallengeError):
        verify_challenge(service.db, settings, issued.challenge_id, code, PURPOSE_EMAIL_VERIFY)


def test_purposes_are_isolated(service, settings, sender) -> None:
    issued = _issue(service, settings, sender, purpose=PURPOSE_LOGIN_2FA)

    # A code mailed to sign in must not be spendable on the strictly more
    # dangerous operation of changing the password.
    with pytest.raises(ChallengeError):
        verify_challenge(
            service.db, settings, issued.challenge_id, _code(sender), PURPOSE_CREDENTIALS_CHANGE
        )


def test_issuing_a_new_code_retires_the_previous_one(service, settings, sender) -> None:
    first = _issue(service, settings, sender)
    first_code = _code(sender)
    _age_challenge(service, first.challenge_id, seconds=settings.auth_challenge_resend_seconds + 1)

    second = _issue(service, settings, sender)

    # Several live codes at once would multiply the guessing surface.
    with pytest.raises(ChallengeError):
        verify_challenge(service.db, settings, first.challenge_id, first_code, PURPOSE_EMAIL_VERIFY)
    assert verify_challenge(
        service.db, settings, second.challenge_id, _code(sender), PURPOSE_EMAIL_VERIFY
    )


def test_the_resend_cooldown_holds(service, settings, sender) -> None:
    _issue(service, settings, sender)

    with pytest.raises(ChallengeError, match="already sent"):
        _issue(service, settings, sender)


def test_the_hourly_send_budget_holds(service, settings, sender) -> None:
    for _ in range(settings.auth_challenge_max_sends_per_hour):
        issued = _issue(service, settings, sender)
        _age_challenge(service, issued.challenge_id, seconds=settings.auth_challenge_resend_seconds + 1)

    with pytest.raises(ChallengeError, match="too many codes"):
        _issue(service, settings, sender)


def test_the_daily_ceiling_of_address_codes_holds(service, settings, sender) -> None:
    # Six digits and five attempts a code: the hourly budget alone left a
    # pending registration open to some six hundred guesses a day.
    for _ in range(EMAIL_VERIFY_MAX_SENDS_PER_DAY):
        issued = _issue(service, settings, sender)
        _age_challenge(service, issued.challenge_id, hours=2)

    with pytest.raises(ChallengeError, match="too many codes"):
        _issue(service, settings, sender)
    assert _issue(service, settings, sender, purpose=PURPOSE_LOGIN_2FA), "other purposes keep their budget"


def test_the_purge_keeps_a_days_codes_for_the_ceiling(service, settings, sender) -> None:
    from app.security_audit import purge_if_due

    issued = _issue(service, settings, sender)
    _age_challenge(service, issued.challenge_id, hours=2)
    service.db.conn.execute(
        "UPDATE auth_challenges SET expires_at = ? WHERE challenge_id = ?",
        ((utc_now_naive() - timedelta(hours=1)).isoformat(), issued.challenge_id),
    )
    service.db.conn.commit()

    result = purge_if_due(service.db, settings)

    assert result is not None
    assert result["challenges"] == 0, "an expired code still counts toward the day"
    assert service.db.find_challenge(issued.challenge_id) is not None


def test_an_expired_code_is_refused(service, settings, sender) -> None:
    issued = _issue(service, settings, sender)
    service.db.conn.execute(
        "UPDATE auth_challenges SET expires_at = ? WHERE challenge_id = ?",
        ((utc_now_naive() - timedelta(minutes=1)).isoformat(), issued.challenge_id),
    )
    service.db.conn.commit()

    with pytest.raises(ChallengeError, match="expired"):
        verify_challenge(
            service.db, settings, issued.challenge_id, _code(sender), PURPOSE_EMAIL_VERIFY
        )


def test_the_attempt_budget_is_spent_even_on_wrong_guesses(service, settings, sender) -> None:
    issued = _issue(service, settings, sender)

    for _ in range(settings.auth_challenge_max_attempts):
        with pytest.raises(ChallengeError):
            verify_challenge(
                service.db, settings, issued.challenge_id, "000000", PURPOSE_EMAIL_VERIFY
            )

    # The real code no longer helps: the budget, not the secrecy of six digits,
    # is what protects it.
    with pytest.raises(ChallengeError):
        verify_challenge(
            service.db, settings, issued.challenge_id, _code(sender), PURPOSE_EMAIL_VERIFY
        )


def test_an_attempt_is_counted_before_it_is_judged(service, settings, sender) -> None:
    issued = _issue(service, settings, sender)

    with pytest.raises(ChallengeError):
        verify_challenge(service.db, settings, issued.challenge_id, "000000", PURPOSE_EMAIL_VERIFY)

    # Committed before the comparison, so a dropped connection cannot hand the
    # caller a fresh budget of guesses.
    assert service.db.find_challenge(issued.challenge_id)["attempts"] == 1


def test_authenticating_leaves_the_code_live_until_spent(service, settings, sender) -> None:
    """Proving the secret and spending it are two steps.

    A caller that has to validate input tied to the account (a new password
    that must not contain the login) does it between them, so a refusal there
    does not burn the invitation or the reset link.
    """

    from app.auth_challenges import authenticate_challenge, spend_challenge

    issued = _issue(service, settings, sender, payload={"email": ADDRESS})

    verified = authenticate_challenge(
        service.db, settings, issued.challenge_id, _code(sender), PURPOSE_EMAIL_VERIFY
    )

    assert verified.account_id == ACCOUNT
    assert verified.payload == {"email": ADDRESS}
    row = service.db.find_challenge(issued.challenge_id)
    assert row["consumed_at"] is None, "authenticating does not spend"
    assert row["attempts"] == 1, "but the attempt is counted"

    spend_challenge(service.db, issued.challenge_id)
    assert service.db.find_challenge(issued.challenge_id)["consumed_reason"] == "verified"
    with pytest.raises(ChallengeError):
        spend_challenge(service.db, issued.challenge_id)


def test_an_undeliverable_code_is_retired_immediately(service, settings, sender) -> None:
    def explode(_message):
        raise EmailDeliveryError("SMTPDataError")

    sender.send = explode

    with pytest.raises(EmailDeliveryError):
        _issue(service, settings, sender)

    # A code nobody can read would otherwise sit there consuming the account's
    # send budget and inviting guesses.
    row = service.db.conn.execute(
        "SELECT consumed_reason FROM auth_challenges ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    assert row["consumed_reason"] == "delivery_failed"


def test_a_challenge_without_a_destination_is_refused(service, settings, sender) -> None:
    with pytest.raises(ChallengeError):
        issue_challenge(
            service.db,
            settings,
            sender,
            account_id=ACCOUNT,
            purpose=PURPOSE_EMAIL_VERIFY,
            destination="",
        )


def test_an_unknown_purpose_is_refused(service, settings, sender) -> None:
    with pytest.raises(ChallengeError):
        _issue(service, settings, sender, purpose="make-me-an-admin")


# --- password_reset: a link, not a code (`moderator-password-recovery-v1`) ----

RESET_LINK = re.compile(r"https://site\.test/#reset=([0-9a-f]{32})\.([A-Za-z0-9_-]{43})(?![A-Za-z0-9_-])")


def _issue_reset(service, settings, sender):
    return issue_challenge(
        service.db,
        settings,
        sender,
        account_id=ACCOUNT,
        purpose=PURPOSE_PASSWORD_RESET,
        destination=ADDRESS,
        payload={"login": "editor.one"},
        link_base="https://site.test/",
    )


def test_a_reset_mail_carries_a_long_secret_in_the_fragment(service, settings, sender) -> None:
    issued = _issue_reset(service, settings, sender)
    body = sender.sent[-1].body

    match = RESET_LINK.search(body)
    assert match, body
    assert match.group(1) == issued.challenge_id
    assert "editor.one" in body
    assert f"{settings.password_reset_ttl_minutes} мин" in body
    # Only the link: the six-digit code of the other purposes would be
    # guessable with nothing but a login.
    assert not re.search(r"\b\d{6}\b", body.replace(match.group(0), ""))


def test_a_reset_link_lives_its_own_lifetime(service, settings, sender) -> None:
    issued = _issue_reset(service, settings, sender)

    lifetime = datetime.fromisoformat(issued.expires_at) - utc_now_naive()
    assert settings.password_reset_ttl_minutes == 30
    assert timedelta(minutes=29) < lifetime <= timedelta(minutes=30)


def test_a_reset_link_verifies_for_its_purpose_only(service, settings, sender) -> None:
    issued = _issue_reset(service, settings, sender)
    token = RESET_LINK.search(sender.sent[-1].body).group(2)

    for other in (PURPOSE_LOGIN_2FA, PURPOSE_INVITE, PURPOSE_EMAIL_VERIFY):
        with pytest.raises(ChallengeError):
            verify_challenge(service.db, settings, issued.challenge_id, token, other)
    verified = verify_challenge(service.db, settings, issued.challenge_id, token, PURPOSE_PASSWORD_RESET)

    assert verified.account_id == ACCOUNT
    assert verified.payload == {"login": "editor.one"}


def test_a_code_of_another_purpose_is_not_a_reset_link(service, settings, sender) -> None:
    issued = _issue(service, settings, sender, purpose=PURPOSE_LOGIN_2FA)

    with pytest.raises(ChallengeError):
        verify_challenge(service.db, settings, issued.challenge_id, _code(sender), PURPOSE_PASSWORD_RESET)


def test_the_reset_link_keeps_the_resend_pause(service, settings, sender) -> None:
    _issue_reset(service, settings, sender)

    with pytest.raises(ChallengeError, match="already sent"):
        _issue_reset(service, settings, sender)


def test_a_new_reset_link_does_not_retire_the_previous_one(service, settings, sender) -> None:
    """Anybody who knows a login can ask for a link once a minute.

    Were each request to retire the last link, a stranger could keep killing
    the one the owner just received. A 256-bit secret does not need the "one
    live code" rule the six-digit codes rely on; the hourly budget bounds the
    number of links, and a completed reset retires them all.
    """

    first = _issue_reset(service, settings, sender)
    first_token = RESET_LINK.search(sender.sent[-1].body).group(2)
    _age_challenge(service, first.challenge_id, seconds=settings.auth_challenge_resend_seconds + 1)
    second = _issue_reset(service, settings, sender)
    second_token = RESET_LINK.search(sender.sent[-1].body).group(2)

    assert verify_challenge(service.db, settings, first.challenge_id, first_token, PURPOSE_PASSWORD_RESET)
    assert verify_challenge(service.db, settings, second.challenge_id, second_token, PURPOSE_PASSWORD_RESET)


def test_the_reset_secret_is_stored_only_as_a_hash(service, settings, sender) -> None:
    issued = _issue_reset(service, settings, sender)
    token = RESET_LINK.search(sender.sent[-1].body).group(2)

    row = service.db.find_challenge(issued.challenge_id)
    assert all(token not in str(row[column]) for column in row.keys())


def test_spent_codes_are_cleared_by_retention(service, settings, sender) -> None:
    from app.security_audit import purge_if_due

    issued = _issue(service, settings, sender)
    # Older than the day the send ceilings count over.
    _age_challenge(service, issued.challenge_id, days=2)
    service.db.conn.execute(
        "UPDATE auth_challenges SET expires_at = ? WHERE challenge_id = ?",
        ((utc_now_naive() - timedelta(days=1)).isoformat(), issued.challenge_id),
    )
    service.db.conn.commit()

    result = purge_if_due(service.db, settings)

    assert result is not None
    assert result["challenges"] == 1
