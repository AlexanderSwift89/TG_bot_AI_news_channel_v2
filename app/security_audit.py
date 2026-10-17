"""The security journal: who signed in, from where, and what was refused.

Until now a failed sign-in left no trace at all, and a successful one recorded
the constant string `moderator_web_user`. `moderation_events` could not absorb
this: its `UNIQUE(request_id)` is the idempotency key for content mutations, and
a rejected login has neither a draft nor a client-supplied request id to put
there. So authentication events get their own table, and `moderation_events` is
left exactly as it was.

The journal is also the throttle's counter. It already records every failed
attempt with its source address and the login that was tried, which is precisely
what a rate limiter needs -- and keeping one source of truth means the lockout
and the log shown to the moderator can never disagree. The previous counter was
a dictionary in process memory, so a restart cleared it.
"""

from __future__ import annotations

import ipaddress
import json
import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.auth_challenges import SEND_CEILING_WINDOW
from app.config import Settings
from app.db import Database
from app.time_utils import utc_now_naive

# Outcomes. `denied` is distinct from `failure`: the caller proved who they are
# and was still refused, which is what an unlinked Yandex account or a
# moderator reaching an admin route looks like.
OUTCOME_SUCCESS = "success"
OUTCOME_FAILURE = "failure"
OUTCOME_DENIED = "denied"

# The event vocabulary. Fixed here rather than spelled at call sites so the
# console's filter list and the strings actually written cannot drift apart.
EVENT_LOGIN_SUCCEEDED = "login_succeeded"
EVENT_LOGIN_FAILED = "login_failed"
EVENT_LOGIN_THROTTLED = "login_throttled"
EVENT_LOGOUT = "logout"
EVENT_SESSION_REVOKED = "session_revoked"
EVENT_ACCESS_DENIED = "access_denied"
EVENT_ACCOUNT_BOOTSTRAPPED = "account_bootstrapped"
EVENT_ACCOUNT_RESET_FROM_ENV = "account_reset_from_env"
EVENT_ADMIN_EMAIL_CHANGED = "admin_email_changed"
EVENT_LOGIN_2FA_CHALLENGED = "login_2fa_challenged"
EVENT_CHALLENGE_FAILED = "challenge_failed"
EVENT_EMAIL_VERIFICATION_REQUESTED = "email_verification_requested"
EVENT_EMAIL_VERIFIED = "email_verified"
EVENT_CREDENTIALS_CHANGE_REQUESTED = "credentials_change_requested"
EVENT_CREDENTIALS_CHANGED = "credentials_changed"
EVENT_TWO_FACTOR_ENABLED = "two_factor_enabled"
EVENT_TWO_FACTOR_DISABLED = "two_factor_disabled"
EVENT_EMAIL_SEND_FAILED = "email_send_failed"
EVENT_OAUTH_STARTED = "oauth_started"
EVENT_OAUTH_DENIED = "oauth_denied"
EVENT_OAUTH_FAILED = "oauth_failed"
EVENT_IDENTITY_LINKED = "identity_linked"
EVENT_IDENTITY_UNLINKED = "identity_unlinked"
EVENT_ACCOUNT_CREATED = "account_created"
EVENT_ACCOUNT_ROLE_CHANGED = "account_role_changed"
EVENT_ACCOUNT_DISABLED = "account_disabled"
EVENT_ACCOUNT_ENABLED = "account_enabled"
EVENT_INVITE_SENT = "invite_sent"
EVENT_INVITE_ACCEPTED = "invite_accepted"
EVENT_ACCOUNT_REGISTERED = "account_registered"
# Publication surfaces. Credentials for an outbound channel are the same class of
# secret as an account's, so they are journalled in the same place rather than in
# a log line: "who attached a bot token to which channel, and when" has to be
# answerable months later.
EVENT_SURFACE_SAVED = "surface_saved"
EVENT_SURFACE_DELETED = "surface_deleted"
EVENT_SURFACE_CHECKED = "surface_checked"
EVENT_SURFACE_PUBLISHED = "surface_published"
EVENT_SURFACE_FAILED = "surface_failed"
EVENT_SURFACE_RETRACTED = "surface_retracted"
# The showcase of a moderator channel (channel-showcase-v1): its slug or switch
# changed, or a new link issued -- which retires every link already sent. Kept
# out of `EVENT_TYPES` like the `surface_*` events; the payload is the
# `surface_id` (and the switch), never the token.
EVENT_SHOWCASE_UPDATED = "showcase_updated"
EVENT_SHOWCASE_ROTATED = "showcase_rotated"
# A rubric of v1 saved before the topic policy checked it, now found forbidden
# by its dictionaries: suspended, and the administrator told (clarification
# U-4 of the stage 2 registry; `app/discovery/policy/topic_level.py`). Kept out
# of `EVENT_TYPES` like the showcase events; the payload names the owner's
# rubric by its slug and the category, never its words.
EVENT_TOPIC_SUSPENDED = "topic_suspended"
# A description of a topic that speaks to the model -- «игнорируй правила», a
# forged mark, an order of a verdict -- by the dictionaries' markers or the
# brief's model (`docs/discovery/06-llm.md` L1.5, role 8; `app/discovery/
# brief.py`). Not a refusal: the topic is parsed and classified as any other.
# The payload holds the decision's number and the kinds of markers, never the
# words, which stay in the journal of decisions.
EVENT_TOPIC_INSTRUCTIONS = "topic_instructions_ignored"
EVENT_REGISTRATION_CONFIRMED = "registration_confirmed"
EVENT_ACCESS_REQUESTED = "access_requested"
EVENT_ACCESS_GRANTED = "access_granted"
EVENT_ACCESS_DECLINED = "access_declined"
# The spend ledger was repriced from stored tokens: a change to what the
# console reports as money, so it is journaled like a role change.
EVENT_USAGE_REPRICED = "usage_repriced"
# A price entered by hand, or a check of the providers' prices run on demand:
# both change what the console reports as money.
EVENT_USAGE_RATE_ADDED = "usage_rate_added"
EVENT_USAGE_RATES_CHECKED = "usage_rates_checked"
# Money the administrator decides: a monthly ceiling for one account, and the
# rate a rouble ceiling converts dollars with. Both change what the service
# will and will not spend, so they are journaled like a role change.
EVENT_ACCOUNT_BUDGET_SET = "account_budget_set"
EVENT_BUDGET_FX_SET = "budget_fx_set"
# Applications from the landing page (`presale-landing-leads-v1`): the public
# intake journals every attempt -- a row created or merged, a honeypot hit,
# the hourly ceiling -- and the administrator's decisions on a lead. The
# payload carries `lead_id` only; the contact itself stays in `leads`.
EVENT_LEAD_SUBMITTED = "lead_submitted"
EVENT_LEAD_UPDATED = "lead_updated"
EVENT_LEAD_DELETED = "lead_deleted"
# Whether the «Для бизнеса» page is shown to visitors: a publication decision
# of the administrator, journaled like the other switches of the site.
EVENT_LANDING_TOGGLED = "landing_toggled"
# Password recovery (`moderator-password-recovery-v1`): one row per request for
# a link -- whatever the identifier matched, so the journal is the throttle's
# counter -- one per completed reset by link, and one per reset the operator
# made on the server (`python -m app.manage_moderator reset-password`).
EVENT_PASSWORD_RESET_REQUESTED = "password_reset_requested"
EVENT_PASSWORD_RESET_COMPLETED = "password_reset_completed"
EVENT_PASSWORD_RESET_BY_OPERATOR = "password_reset_by_operator"
# The mode of the topic policy's gates on the GNews queries of v1 -- `off`,
# `log` or `enforce` (`app/discovery/policy/gnews.py`, step DS-1.4): set by
# the operator on the server, journaled like the other switches.
EVENT_POLICY_GNEWS_MODE_SET = "policy_gnews_mode_set"
# Discovery v2, step DS-1.7 (`app/api/discovery.py`): the administrator's
# decision on a version of a brief awaiting one, a moderator's dispute of a
# refusal and the administrator's answer to it (POL-06), the stored mode of an
# owner and the switch of new paid steps (plan §2.4), and a refused
# synchronisation of a register the administrator accepted as a real shrink.
# Payloads name the owner's topic by its slug, the category, the decision's
# number -- never the words of a topic -- under keys `_sanitize_payload` keeps:
# no `code`, no `hash` in a key.
EVENT_TOPIC_BRIEF_DECIDED = "topic_brief_decided"
EVENT_TOPIC_DISPUTED = "topic_disputed"
EVENT_TOPIC_DISPUTE_DECIDED = "topic_dispute_decided"
EVENT_DISCOVERY_MODE_SET = "discovery_mode_set"
EVENT_DISCOVERY_SWITCH_SET = "discovery_switch_set"
EVENT_POLICY_SYNC_ACCEPTED = "policy_sync_accepted"
# The fifth refusal of an owner's topic input within 24 hours paused that input
# for 24 hours (POL-08, decision R-D21; `app/discovery/refusal_pause.py`): the
# administrator's notice. In the filter list: the administrator looks for it.
EVENT_TOPIC_INPUT_PAUSED = "topic_input_paused"
# Three queries of a topic's plan in a row stopped by the gates sent its
# version in force back to the administrator (`07` §1.2, step DS-2.9;
# `BriefDesk.hold_for_review`): the administrator's notice beside the queue,
# under the owner's account. The payload names the topic by its slug and its
# version -- never a query nor a gate (POL-02). In the filter list, as the
# paused input is.
EVENT_TOPIC_HELD_FOR_REVIEW = "topic_held_for_review"
# Level P of the topic policy (step DS-4.4b, `app/discovery/policy/
# mention_check.py`): the administrator's answer to a doubtful match of a name
# in a material -- «поставить пометку» or «без пометки». The payload names the
# material by its kind and key and the entry of the register by its code and
# number, never a name or a word of the material; the material's owner is the
# target. In the filter list: the administrator looks for it.
EVENT_POLICY_MENTION_DECIDED = "policy_mention_decided"
# The catalogue of a topic's sources (Discovery v2, step DS-2.8;
# `app/discovery/catalog.py`): the owner's «Добавить свой», «Не подходит»,
# «Исключить сайт» and its cancellation, a rebuild at its confirmed price. They
# explain a catalogue that shrank -- the counters act counts `owner_sources`
# among the tables the service lowers itself from the next release (plan §4).
# Kept out of `EVENT_TYPES` like the showcase events; the payload names the
# topic by its slug, the site by its domain -- a public address -- and the row
# by its number, never a word of a brief.
EVENT_CATALOG_SOURCE_ADDED = "catalog_source_added"
EVENT_CATALOG_SOURCE_REJECTED = "catalog_source_rejected"
EVENT_CATALOG_SITE_EXCLUDED = "catalog_site_excluded"
EVENT_CATALOG_SITE_RESTORED = "catalog_site_restored"
EVENT_CATALOG_REBUILD_REQUESTED = "catalog_rebuild_requested"
# A publisher's refusal (step DS-2.8, `app/discovery/publishers.py`): the
# administrator entered a site into the manual register of the policy, and the
# service forgot what the search file kept of it. Out of `EVENT_TYPES` like the
# catalogue's events; the payload is the site's address -- public -- and counts.
EVENT_PUBLISHER_REFUSED = "publisher_refused"

EVENT_TYPES: tuple[str, ...] = (
    EVENT_LOGIN_SUCCEEDED,
    EVENT_LOGIN_FAILED,
    EVENT_LOGIN_THROTTLED,
    EVENT_LOGOUT,
    EVENT_SESSION_REVOKED,
    EVENT_ACCESS_DENIED,
    EVENT_ACCOUNT_BOOTSTRAPPED,
    EVENT_ACCOUNT_RESET_FROM_ENV,
    EVENT_ADMIN_EMAIL_CHANGED,
    EVENT_LOGIN_2FA_CHALLENGED,
    EVENT_CHALLENGE_FAILED,
    EVENT_EMAIL_VERIFICATION_REQUESTED,
    EVENT_EMAIL_VERIFIED,
    EVENT_CREDENTIALS_CHANGE_REQUESTED,
    EVENT_CREDENTIALS_CHANGED,
    EVENT_TWO_FACTOR_ENABLED,
    EVENT_TWO_FACTOR_DISABLED,
    EVENT_EMAIL_SEND_FAILED,
    EVENT_OAUTH_STARTED,
    EVENT_OAUTH_DENIED,
    EVENT_OAUTH_FAILED,
    EVENT_IDENTITY_LINKED,
    EVENT_IDENTITY_UNLINKED,
    EVENT_ACCOUNT_CREATED,
    EVENT_ACCOUNT_ROLE_CHANGED,
    EVENT_ACCOUNT_DISABLED,
    EVENT_ACCOUNT_ENABLED,
    EVENT_INVITE_SENT,
    EVENT_INVITE_ACCEPTED,
    EVENT_ACCOUNT_REGISTERED,
    EVENT_REGISTRATION_CONFIRMED,
    EVENT_ACCESS_REQUESTED,
    EVENT_ACCESS_GRANTED,
    EVENT_ACCESS_DECLINED,
    EVENT_USAGE_REPRICED,
    EVENT_USAGE_RATE_ADDED,
    EVENT_USAGE_RATES_CHECKED,
    EVENT_ACCOUNT_BUDGET_SET,
    EVENT_BUDGET_FX_SET,
    EVENT_LEAD_SUBMITTED,
    EVENT_LEAD_UPDATED,
    EVENT_LEAD_DELETED,
    EVENT_LANDING_TOGGLED,
    EVENT_PASSWORD_RESET_REQUESTED,
    EVENT_PASSWORD_RESET_COMPLETED,
    EVENT_PASSWORD_RESET_BY_OPERATOR,
    EVENT_POLICY_GNEWS_MODE_SET,
    EVENT_TOPIC_BRIEF_DECIDED,
    EVENT_TOPIC_DISPUTED,
    EVENT_TOPIC_DISPUTE_DECIDED,
    EVENT_DISCOVERY_MODE_SET,
    EVENT_DISCOVERY_SWITCH_SET,
    EVENT_POLICY_SYNC_ACCEPTED,
    EVENT_TOPIC_INPUT_PAUSED,
    EVENT_TOPIC_HELD_FOR_REVIEW,
    EVENT_POLICY_MENTION_DECIDED,
)

# `runtime_settings` key holding the last purge moment, so retention runs at most
# hourly instead of on every scheduler tick.
SECURITY_PURGE_SETTING_KEY = "security_purge_last_run"
_PURGE_INTERVAL_SECONDS = 3600

# A backstop, not the primary control. The rule is that callers never put a
# secret in a payload; this drops anything whose key suggests one anyway, so a
# future call site cannot quietly turn the audit log into a credential store.
_FORBIDDEN_PAYLOAD_FRAGMENTS = ("password", "secret", "token", "code", "cookie", "hash")


@dataclass(slots=True)
class ThrottleState:
    blocked: bool
    retry_after_seconds: int


def _sanitize_payload(payload: dict[str, object] | None) -> str:
    if not payload:
        return "{}"
    safe = {
        key: value
        for key, value in payload.items()
        if not any(fragment in key.lower() for fragment in _FORBIDDEN_PAYLOAD_FRAGMENTS)
    }
    return json.dumps(safe, ensure_ascii=False, sort_keys=True)


def _clip(value: str | None, limit: int) -> str | None:
    """Bound a free-text journal field, keeping `None` distinct from empty."""

    if value is None:
        return None
    return value[:limit]


def record_event(
    db: Database,
    event_type: str,
    outcome: str,
    account_id: str | None = None,
    target_account_id: str | None = None,
    login_attempted: str | None = None,
    auth_method: str | None = None,
    session_id: str | None = None,
    ip: str | None = None,
    user_agent: str | None = None,
    reason: str | None = None,
    payload: dict[str, object] | None = None,
) -> None:
    """The only writer of `security_events`.

    Free-text fields are bounded here rather than at each call site. Two of them
    arrive from unauthenticated callers -- `login_attempted` straight from a
    request body, `reason` often carrying a provider's error string -- and this
    table is on the same connection, under the same lock, as everything else the
    service does. A validator upstream can be forgotten; this cannot.
    """

    db.insert_security_event(
        event_id=uuid.uuid4().hex,
        event_type=event_type,
        outcome=outcome,
        account_id=account_id,
        target_account_id=target_account_id,
        login_attempted=_clip(login_attempted, 64),
        auth_method=auth_method,
        session_id=session_id,
        ip=ip,
        user_agent=user_agent,
        reason=_clip(reason, 400),
        payload_json=_sanitize_payload(payload),
    )


def serialize_event(row) -> dict[str, object]:
    try:
        payload = json.loads(row["payload_json"])
    except (TypeError, ValueError):
        payload = {}
    return {
        "event_id": row["event_id"],
        "created_at": row["created_at"],
        "event_type": row["event_type"],
        "outcome": row["outcome"],
        "account_id": row["account_id"],
        "target_account_id": row["target_account_id"],
        "login_attempted": row["login_attempted"],
        "auth_method": row["auth_method"],
        "session_id": row["session_id"],
        "ip": row["ip"],
        "user_agent": row["user_agent"],
        "reason": row["reason"],
        "payload": payload,
    }


def list_events(
    db: Database,
    limit: int,
    offset: int = 0,
    account_id: str | None = None,
    event_type: str | None = None,
    outcome: str | None = None,
    since: str | None = None,
) -> dict[str, object]:
    rows, total = db.list_security_events(
        limit=limit,
        offset=offset,
        account_id=account_id,
        event_type=event_type,
        outcome=outcome,
        since=since,
    )
    return {
        "items": [serialize_event(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def resolve_client_ip(
    peer_ip: str | None,
    forwarded_for: str | None,
    trusted_proxy_ips: list[str],
) -> str | None:
    """The caller's address, trusting `X-Forwarded-For` only from a known proxy.

    In production the service sits behind Caddy, so the socket peer is always the
    proxy: without this the whole internet shares one throttle bucket and every
    audit row names the reverse proxy. Trusting the header unconditionally would
    be worse -- anyone could mint unlimited buckets by varying it, which makes the
    throttle decorative. So the header counts only when the immediate peer is one
    we put there, and we take its last hop, the address that proxy actually saw.
    """

    if not peer_ip:
        return None
    if not forwarded_for or not _is_trusted_proxy(peer_ip, trusted_proxy_ips):
        return peer_ip
    hops = [hop.strip() for hop in forwarded_for.split(",") if hop.strip()]
    return hops[-1] if hops else peer_ip


def _is_trusted_proxy(peer_ip: str, trusted_proxy_ips: list[str]) -> bool:
    if not trusted_proxy_ips:
        return False
    try:
        peer = ipaddress.ip_address(peer_ip)
    except ValueError:
        return False
    for entry in trusted_proxy_ips:
        candidate = entry.strip()
        if not candidate:
            continue
        try:
            # An entry may be a single address or a CIDR block; `ip_network`
            # accepts both once a bare address is treated as a /32 or /128.
            if peer in ipaddress.ip_network(candidate, strict=False):
                return True
        except ValueError:
            continue
    return False


def login_throttle_state(
    db: Database,
    settings: Settings,
    ip: str | None,
    login_attempted: str | None,
) -> ThrottleState:
    """Whether this sign-in attempt is currently locked out, and for how long.

    Two independent buckets -- source address and attempted login -- because
    either one alone is trivially sidestepped: rotating addresses would multiply
    the budget against one account, and one address trying many logins would
    otherwise be capped only per login.
    """

    now = utc_now_naive()
    window_start = (now - timedelta(minutes=settings.login_attempt_window_minutes)).isoformat()
    limit = settings.login_attempt_limit

    for bucket_ip, bucket_login in ((ip, None), (None, login_attempted)):
        if bucket_ip is None and bucket_login is None:
            continue
        failures = db.count_security_events(
            EVENT_LOGIN_FAILED,
            window_start,
            ip=bucket_ip,
            login_attempted=bucket_login,
        )
        if failures < limit:
            continue
        oldest = db.oldest_security_event_at(
            EVENT_LOGIN_FAILED,
            window_start,
            ip=bucket_ip,
            login_attempted=bucket_login,
        )
        return ThrottleState(True, _retry_after_seconds(oldest, now, settings))
    return ThrottleState(False, 0)


def _retry_after_seconds(oldest: str | None, now: datetime, settings: Settings) -> int:
    """Seconds until the window's oldest failure ages out of it."""

    window_seconds = settings.login_attempt_window_minutes * 60
    if not oldest:
        return window_seconds
    try:
        elapsed = (now - datetime.fromisoformat(str(oldest))).total_seconds()
    except (TypeError, ValueError):
        return window_seconds
    # Rounded up: telling a client to retry a fraction of a second early would
    # just earn it another 429.
    return max(1, math.ceil(window_seconds - elapsed))


def public_post_throttle(db: Database, settings: Settings, event_type: str, ip: str | None) -> int | None:
    """Seconds to wait when this address has spent its window on `event_type`, else `None`.

    The per-address half of the sign-in throttle, for an anonymous endpoint
    that creates rows: same window, same limit, so the operator has one knob.
    Every outcome counts -- a bot that keeps hitting the honeypot spends its
    budget too. No address (no peer, no trusted proxy) means no bucket.
    """

    if not ip:
        return None
    now = utc_now_naive()
    window_start = (now - timedelta(minutes=settings.login_attempt_window_minutes)).isoformat()
    if db.count_security_events(event_type, window_start, ip=ip) < settings.login_attempt_limit:
        return None
    oldest = db.oldest_security_event_at(event_type, window_start, ip=ip)
    return _retry_after_seconds(oldest, now, settings)


def registration_throttled(
    db: Database, settings: Settings, ip: str | None, login: str | None
) -> bool:
    """Whether this address or this login has spent its window on registrations.

    Every outcome of `account_registered` counts -- a new account, a restart of
    an unfinished one and a refusal on a taken login alike. A refused restart
    that wrote nothing let anyone who knew a pending registration's login and
    address guess its password without end (`409` wrong, `202` right). The
    login bucket stops the same guessing from rotating addresses, as the
    sign-in throttle does.
    """

    window_start = (
        utc_now_naive() - timedelta(minutes=settings.login_attempt_window_minutes)
    ).isoformat()
    for bucket_ip, bucket_login in ((ip, None), (None, login)):
        if not bucket_ip and not bucket_login:
            continue
        attempts = db.count_security_events(
            EVENT_ACCOUNT_REGISTERED,
            window_start,
            ip=bucket_ip,
            login_attempted=bucket_login,
        )
        if attempts >= settings.login_attempt_limit:
            return True
    return False


def purge_if_due(db: Database, settings: Settings) -> dict[str, int] | None:
    """Drop journal rows and dead sessions past their retention, at most hourly.

    Addresses and user agents are personal data, so the journal cannot grow
    forever -- and an unauthenticated endpoint writes a row per failed attempt,
    so an unattended scanner would otherwise grow the database without bound.
    """

    now = utc_now_naive()
    last_run = db.read_runtime_setting(SECURITY_PURGE_SETTING_KEY)
    if last_run:
        try:
            if (now - datetime.fromisoformat(last_run)).total_seconds() < _PURGE_INTERVAL_SECONDS:
                return None
        except (TypeError, ValueError):
            pass

    cutoff = (now - timedelta(days=settings.security_audit_retention_days)).isoformat()
    removed_events = db.delete_security_events_before(cutoff)
    # Sessions keep their own window: the row is the administrator's history of
    # who was signed in and how it ended, which is a different question from the
    # journal's and may deserve a different horizon.
    session_cutoff = (
        now - timedelta(days=settings.session_history_retention_days)
    ).isoformat()
    removed_sessions = db.delete_expired_sessions(session_cutoff)
    # Spent and expired codes do not need the journal's retention window, but
    # the send ceilings count them: a day of them stays, or this hourly purge
    # would reset the daily ceiling on address codes.
    removed_challenges = db.delete_expired_challenges(
        now.isoformat(), created_before=(now - SEND_CEILING_WINDOW).isoformat()
    )
    removed_states = db.delete_expired_oauth_states(now.isoformat())
    # Applications from the landing page (`presale-landing-leads-v1`): the
    # contact by its own window, counted from the last time the person wrote;
    # the address it came from by the journal's window, like every other
    # address the service keeps. Two different data, two horizons.
    lead_cutoff = (now - timedelta(days=settings.leads_retention_days)).isoformat()
    removed_leads = db.delete_leads_before(lead_cutoff)
    cleared_lead_ips = db.clear_lead_ips_before(cutoff)
    db.write_runtime_setting(SECURITY_PURGE_SETTING_KEY, now.isoformat(), updated_by="scheduler")
    return {
        "events": removed_events,
        "sessions": removed_sessions,
        "challenges": removed_challenges,
        "oauth_states": removed_states,
        "leads": removed_leads,
        "lead_ips": cleared_lead_ips,
    }
