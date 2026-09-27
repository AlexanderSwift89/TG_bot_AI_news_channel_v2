"""Password recovery (`openspec/changes/moderator-password-recovery-v1`).

Who a request for a reset link names, who may receive one, how the link goes
out, and what a new password closes behind it. Nothing here is HTTP: the router
(`app/api/accounts.py`) gates and answers, this decides -- and the operator
CLI (`app/manage_moderator.py`) applies a new password the same way.

The request is answered before any of this runs to completion: minting the
secret, hashing it and mailing it happen in a background task after the
response, so the time a request takes does not say whether the account exists.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from app.auth_accounts import (
    ROLE_ADMIN,
    STATUS_ACTIVE,
    AccountError,
    is_admin_email,
    normalize_email,
    normalize_login,
)
from app.auth_challenges import PURPOSE_PASSWORD_RESET, ChallengeError, issue_challenge
from app.auth_passwords import hash_password
from app.config import Settings
from app.db import Database
from app.email_sender import EmailDeliveryError, EmailSender
from app.security_audit import (
    EVENT_EMAIL_SEND_FAILED,
    EVENT_IDENTITY_UNLINKED,
    OUTCOME_DENIED,
    OUTCOME_FAILURE,
    OUTCOME_SUCCESS,
    record_event,
)
from app.time_utils import utc_now_naive

logger = logging.getLogger(__name__)

# An address is not unique across accounts; one request mails at most this
# many of them, each its own link naming its own login. The cap counts only
# accounts a link may serve (`eligible_accounts`): applied to every holder, a
# few older ones no link serves -- stuck registrations, disabled accounts --
# would crowd out the one that may.
MAX_ACCOUNTS_PER_EMAIL = 3

# Why a request did or did not queue a mail -- the journal's vocabulary. The
# requester always gets the same answer; only the administrator reads these.
REASON_QUEUED = "queued"
REASON_NOT_ELIGIBLE = "not_eligible"
REASON_ADMIN_EXCLUDED = "admin_excluded"
REASON_UNKNOWN_IDENTIFIER = "unknown_identifier"


@dataclass(slots=True)
class ResetTargets:
    """The accounts an identifier names, and what the journal may keep of it.

    `login_key` is the folded login when the identifier was a login and `None`
    when it was an address: an address typed into the form may be a stranger's,
    and the journal is not the place to collect it.
    """

    accounts: list
    login_key: str | None


@dataclass(slots=True)
class AppliedPassword:
    revoked_sessions: int
    unlinked_providers: list[str]


def resolve_targets(db: Database, identifier: str) -> ResetTargets:
    value = (identifier or "").strip()
    if "@" in value:
        try:
            email = normalize_email(value)
        except AccountError:
            return ResetTargets([], None)
        return ResetTargets(list(db.list_accounts_by_email(email)), None)
    login_key = value.lower()[:64]
    try:
        login = normalize_login(value)
    except AccountError:
        return ResetTargets([], login_key or None)
    account = db.find_account_by_login(login)
    return ResetTargets([account] if account is not None else [], login)


def is_administrator(account, settings: Settings) -> bool:
    return account["role"] == ROLE_ADMIN or is_admin_email(account["email"], settings)


def is_eligible(account, settings: Settings) -> bool:
    """Whether a link may be mailed to this account.

    Active, with an address that has been proven, and not the administrator:
    the administrator's second factor is a code mailed to the same box, so a
    reset by mail would leave them one factor. Their path is the operator CLI.
    """

    return (
        account["status"] == STATUS_ACTIVE
        and bool(account["email"])
        and account["email_verified_at"] is not None
        and not is_administrator(account, settings)
    )


def eligible_accounts(accounts: list, settings: Settings) -> list:
    """The accounts of a request a link may be mailed to, oldest first, uncapped.

    The caller mails at most `MAX_ACCOUNTS_PER_EMAIL` of them; the journal
    keeps the full count next to the number of accounts matched.
    """

    return [account for account in accounts if is_eligible(account, settings)]


def request_outcome(accounts: list, eligible: list, settings: Settings) -> tuple[str, str]:
    """The journal's outcome and reason for one request."""

    if eligible:
        return OUTCOME_SUCCESS, REASON_QUEUED
    if not accounts:
        return OUTCOME_FAILURE, REASON_UNKNOWN_IDENTIFIER
    if any(is_administrator(account, settings) for account in accounts):
        return OUTCOME_DENIED, REASON_ADMIN_EXCLUDED
    return OUTCOME_DENIED, REASON_NOT_ELIGIBLE


def send_link(
    db: Database,
    settings: Settings,
    sender: EmailSender,
    *,
    account_id: str,
    email: str,
    login: str,
    ip: str | None,
    link_base: str,
) -> None:
    """Mint and mail one reset link; runs after the response.

    Nothing can be reported to the requester any more, so the refusals are
    recorded instead: the account's send limits (a link a minute, five an
    hour) end as a log line -- the requester was told the same either way --
    and an undeliverable mail as `email_send_failed`, the link already retired
    by `issue_challenge`.
    """

    try:
        issue_challenge(
            db,
            settings,
            sender,
            account_id=account_id,
            purpose=PURPOSE_PASSWORD_RESET,
            destination=email,
            payload={"login": login},
            ip=ip,
            link_base=link_base,
        )
    except ChallengeError as exc:
        logger.info("password reset link not issued for account %s: %s", account_id, exc)
    except EmailDeliveryError as exc:
        record_event(
            db,
            EVENT_EMAIL_SEND_FAILED,
            OUTCOME_FAILURE,
            account_id=account_id,
            ip=ip,
            reason=str(exc),
            payload={"purpose": PURPOSE_PASSWORD_RESET},
        )


def apply_new_password(
    db: Database,
    account,
    password: str,
    *,
    actor: str,
    reason: str,
    ip: str | None = None,
    user_agent: str | None = None,
) -> AppliedPassword:
    """Store a new password and close every door the old state left open.

    Every session ends -- with no exception, unlike the credential change,
    because whoever holds one may be the reason for the reset. Every live code
    of any purpose is retired, so a link or a code mailed earlier cannot be used
    afterwards. Linked external identities are removed: a Yandex ID sign-in
    needs neither the password nor the second factor, so an intruder who linked
    one would walk straight back in. The owner re-links in one click. For the
    same reason every Yandex handshake the account has in flight is dropped: a
    link started under the old password would otherwise complete after the
    reset and recreate the identity just removed.
    """

    account_id = str(account["account_id"])
    password_hash = hash_password(password)
    db.update_account(
        account_id,
        password_hash=password_hash,
        password_changed_at=utc_now_naive().isoformat(),
    )
    revoked = db.revoke_account_sessions(account_id, actor, reason)
    db.supersede_account_challenges(account_id, reason)
    db.delete_account_oauth_states(account_id)
    providers = sorted({str(row["provider"]) for row in db.list_identities(account_id)})
    for provider in providers:
        db.delete_identity(account_id, provider)
        record_event(
            db,
            EVENT_IDENTITY_UNLINKED,
            OUTCOME_SUCCESS,
            account_id=account_id,
            ip=ip,
            user_agent=user_agent,
            reason=reason,
            payload={"provider": provider},
        )
    return AppliedPassword(revoked_sessions=revoked, unlinked_providers=providers)
