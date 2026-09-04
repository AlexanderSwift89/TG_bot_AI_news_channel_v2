"""Signed session cookies backed by a revocable database row.

The cookie keeps the HMAC envelope it always had, but its payload changes from a
self-contained grant to a reference:

    v1  b64url("moderator:{expiry}:{nonce}") + "." + hmac
    v2  b64url("m2:{session_id}:{expiry}")   + "." + hmac

The difference is what makes a session revocable. A v1 cookie *was* the
authority -- nothing on the server recorded that it had been issued, so signing
out could only ask the browser to forget it, and a stolen cookie stayed valid
for the rest of its eight-hour life. A v2 cookie only names a row, and the row
can be revoked by a sign-out, by a credential change, or by an administrator.

The row still holds no secret: forging a cookie needs `SESSION_SECRET`, which is
not in the database. So a leaked database file grants nothing on its own.

v1 cookies are rejected rather than honoured. Continuing to accept
un-revocable grants for eight hours after shipping revocation would defeat the
change; the cost is that everyone signs in once more after the deploy.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta

from app.config import Settings
from app.db import Database
from app.time_utils import utc_now_naive

SESSION_VERSION = "m2"
_SIGNATURE_SEPARATOR = "."
_FIELD_SEPARATOR = ":"


def _sign(secret: str, encoded: str) -> str:
    return hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).hexdigest()


def encode_session_cookie(secret: str, session_id: str, expires_at_epoch: int) -> str:
    payload = f"{SESSION_VERSION}{_FIELD_SEPARATOR}{session_id}{_FIELD_SEPARATOR}{expires_at_epoch}"
    encoded = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii").rstrip("=")
    return f"{encoded}{_SIGNATURE_SEPARATOR}{_sign(secret, encoded)}"


def decode_session_cookie(secret: str, token: str) -> tuple[str, int] | None:
    """Return `(session_id, expiry_epoch)` for an authentic, unexpired cookie.

    Checks run cheapest first: signature, then shape, then the expiry carried in
    the cookie itself. That last one means an expired cookie never reaches the
    database, which matters because this runs on every authenticated request.
    """

    if not token:
        return None
    try:
        encoded, supplied_signature = token.rsplit(_SIGNATURE_SEPARATOR, 1)
    except ValueError:
        return None
    if not secrets.compare_digest(supplied_signature, _sign(secret, encoded)):
        return None
    try:
        padded = encoded + "=" * (-len(encoded) % 4)
        version, session_id, expires_raw = (
            base64.urlsafe_b64decode(padded).decode("utf-8").split(_FIELD_SEPARATOR, 2)
        )
        expires_at_epoch = int(expires_raw)
    except (ValueError, UnicodeDecodeError):
        return None
    # A v1 cookie is authentically signed but names no row, so a replayed one
    # cannot be told apart from the original. It is not honoured.
    if version != SESSION_VERSION or not session_id:
        return None
    if expires_at_epoch <= int(utc_now_naive().timestamp()):
        return None
    return session_id, expires_at_epoch


def new_session_id() -> str:
    return uuid.uuid4().hex


def issue_session(
    db: Database,
    settings: Settings,
    account_id: str,
    auth_method: str,
    ip: str | None = None,
    user_agent: str | None = None,
) -> tuple[str, str]:
    """Record a session and return `(session_id, cookie_value)`."""

    session_id = new_session_id()
    expires_at = utc_now_naive() + timedelta(minutes=settings.session_ttl_minutes)
    db.insert_session(
        session_id=session_id,
        account_id=account_id,
        expires_at=expires_at.isoformat(),
        auth_method=auth_method,
        ip=ip,
        user_agent=user_agent,
    )
    cookie = encode_session_cookie(
        settings.session_secret, session_id, int(expires_at.timestamp())
    )
    return session_id, cookie


def resolve_session(db: Database, settings: Settings, token: str):
    """Validate a cookie and return the live session row, or `None`.

    Also refreshes `last_seen_at`, but at most once per
    `SESSION_TOUCH_INTERVAL_SECONDS`. Writing on every request would put a SQLite
    write under the shared connection lock on the hot path of every authenticated
    route, which would be a real regression for a value used only to render "last
    seen" in the sessions list.
    """

    decoded = decode_session_cookie(settings.session_secret, token)
    if decoded is None:
        return None
    session_id, _expires_at_epoch = decoded

    now = utc_now_naive()
    row = db.load_active_session(session_id, now.isoformat())
    if row is None:
        return None

    interval = settings.session_touch_interval_seconds
    if interval >= 0 and _seconds_since(row["last_seen_at"], now) >= interval:
        db.touch_session(session_id, now.isoformat())
    return row


def _seconds_since(stamp: str | None, now: datetime) -> float:
    if not stamp:
        return float("inf")
    try:
        return (now - datetime.fromisoformat(str(stamp))).total_seconds()
    except (TypeError, ValueError):
        # A hand-edited timestamp should cause a refresh, not an exception on the
        # authentication path.
        return float("inf")


def serialize_session(row, current_session_id: str | None = None) -> dict[str, object]:
    return {
        "session_id": row["session_id"],
        "created_at": row["created_at"],
        "last_seen_at": row["last_seen_at"],
        "expires_at": row["expires_at"],
        "auth_method": row["auth_method"],
        "ip": row["ip"],
        "user_agent": row["user_agent"],
        "current": row["session_id"] == current_session_id,
    }


def session_status(row, now: datetime) -> str:
    """`active`, `revoked` or `expired` for one history row.

    Derived rather than stored: `revoked_at` and `expires_at` already say it, and
    a stored copy would need a writer on the expiry path, which does not exist --
    nothing runs at the moment a session lapses.
    """

    if row["revoked_at"]:
        return "revoked"
    try:
        expires_at = datetime.fromisoformat(str(row["expires_at"]))
    except (TypeError, ValueError):
        # An unreadable expiry is not a live session.
        return "expired"
    return "active" if expires_at > now else "expired"


def serialize_session_admin(
    row, current_session_id: str | None, now: datetime
) -> dict[str, object]:
    """The administrator's shape: the same session, plus whose it is and how it ended.

    A separate function rather than an argument to `serialize_session`, because
    that one is fed by `list_account_sessions`, whose projection has no
    `revoked_at`. A status computed there would raise on every own-sessions
    request -- the hot path of everyone who is signed in, guests included.
    """

    payload = serialize_session(row, current_session_id)
    payload.update(
        {
            "account_id": row["account_id"],
            "login": row["login"],
            "role": row["role"],
            "status": session_status(row, now),
            "revoked_at": row["revoked_at"],
            "revoked_by": row["revoked_by"],
            "revoke_reason": row["revoke_reason"],
        }
    )
    return payload
