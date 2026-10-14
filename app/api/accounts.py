"""Accounts: sign-in, the second factor, the self-service security console, administration, Yandex ID.

Thirty-two routes -- thirty moved out of `build_app()`, plus the password reset
(`moderator-password-recovery-v1`) -- as a *factory*: the body below is the
original closure over `settings`, `service` and `email_sender`.
A factory rather than module-level routes with `Depends`, because the block
carries eleven helpers (`_issue_code`, `_send_invite`, the OAuth return path)
that close over the same three objects and are called from dozens of places;
rewriting every call to pass them is a separate, riskier step than moving the
block. The gates are the module-level ones from `app.api.auth` and stay
declared on each route, so the inventory in `tests/test_auth_matrix.py` sees
them as before.
"""

from __future__ import annotations

from datetime import (
    datetime,
    timedelta,
)
from typing import Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import RedirectResponse
from pydantic import (
    BaseModel,
    Field,
)

from app.api import auth as auth_module
from app.api.auth import AuthContext
from app.api.errors import moderation_error
from app.auth_accounts import (
    ASSIGNABLE_ROLES,
    ROLE_ADMIN,
    ROLE_GUEST,
    ROLE_MODERATOR,
    STATUS_ACTIVE,
    STATUS_DISABLED,
    STATUS_INVITED,
    STATUS_PENDING,
    AccountError,
    assert_email_not_reserved,
    has_permission,
    is_admin_email,
    is_unverified_self_registration,
    mask_email,
    new_account_id,
    normalize_email,
    normalize_login,
    serialize_account,
    validate_new_password,
)
from app.auth_challenges import (
    NOTICE_PASSWORD_RESET,
    PURPOSE_CREDENTIALS_CHANGE,
    PURPOSE_EMAIL_VERIFY,
    PURPOSE_INVITE,
    PURPOSE_LOGIN_2FA,
    PURPOSE_PASSWORD_RESET,
    ChallengeError,
    authenticate_challenge,
    issue_challenge,
    send_credentials_changed_notice,
    spend_challenge,
    verify_challenge,
)
from app.auth_passwords import (
    burn_password_comparison,
    hash_password,
    verify_password,
)
from app.auth_sessions import (
    issue_session,
    serialize_session,
    serialize_session_admin,
)
from app.config import Settings
from app.email_sender import EmailDeliveryError
from app.password_reset import (
    MAX_ACCOUNTS_PER_EMAIL,
    apply_new_password,
    eligible_accounts,
    is_eligible,
    request_outcome,
    resolve_targets,
    send_link,
)
from app.security_audit import (
    EVENT_ACCESS_DECLINED,
    EVENT_ACCESS_GRANTED,
    EVENT_ACCESS_REQUESTED,
    EVENT_ACCOUNT_CREATED,
    EVENT_ACCOUNT_DISABLED,
    EVENT_ACCOUNT_ENABLED,
    EVENT_ACCOUNT_REGISTERED,
    EVENT_ACCOUNT_ROLE_CHANGED,
    EVENT_CHALLENGE_FAILED,
    EVENT_CREDENTIALS_CHANGE_REQUESTED,
    EVENT_CREDENTIALS_CHANGED,
    EVENT_EMAIL_SEND_FAILED,
    EVENT_EMAIL_VERIFICATION_REQUESTED,
    EVENT_EMAIL_VERIFIED,
    EVENT_IDENTITY_LINKED,
    EVENT_IDENTITY_UNLINKED,
    EVENT_INVITE_ACCEPTED,
    EVENT_INVITE_SENT,
    EVENT_LOGIN_2FA_CHALLENGED,
    EVENT_LOGIN_FAILED,
    EVENT_LOGIN_SUCCEEDED,
    EVENT_LOGIN_THROTTLED,
    EVENT_LOGOUT,
    EVENT_OAUTH_DENIED,
    EVENT_OAUTH_FAILED,
    EVENT_OAUTH_STARTED,
    EVENT_PASSWORD_RESET_COMPLETED,
    EVENT_PASSWORD_RESET_REQUESTED,
    EVENT_REGISTRATION_CONFIRMED,
    EVENT_SESSION_REVOKED,
    EVENT_TWO_FACTOR_DISABLED,
    EVENT_TWO_FACTOR_ENABLED,
    EVENT_TYPES,
    OUTCOME_DENIED,
    OUTCOME_FAILURE,
    OUTCOME_SUCCESS,
    list_events,
    login_throttle_state,
    public_post_throttle,
    record_event,
    registration_throttled,
)
from app.service import AINewsService
from app.time_utils import (
    as_utc_naive,
    utc_now_naive,
)
from app.yandex_oauth import (
    MODE_LINK,
    MODE_LOGIN,
    MODES,
    PROVIDER_YANDEX,
    YandexOAuthError,
    authorize_url,
    challenge_from,
    exchange_code,
    fetch_identity,
    new_state,
    new_verifier,
)

# The form bound of every field that carries a new password. Above the rule's
# 256 on purpose: 257-1024 characters reach `validate_new_password` and get the
# coded `password_too_long` instead of a nameless form refusal. The bound stays,
# because PBKDF2 is CPU to burn on whatever arrives.
NEW_PASSWORD_FIELD_LIMIT = 1024

# The edition of `/privacy/` a consent was given to: the date the page carries
# (`data-consent-version` of the console's box, `data-policy-version` of the
# policy), as the application form on `/business/` sends it.
CONSENT_VERSION_PATTERN = r"^\d{4}-\d{2}-\d{2}$"


class LoginRequest(BaseModel):
    # `max_length` matters here more than on the other models: this endpoint is
    # unauthenticated and writes `login` verbatim into the security journal, so
    # without a bound one caller can append megabyte rows to SQLite at will --
    # under the same `db.lock` the rest of the service needs. `RegisterRequest`
    # has carried a 64-character bound all along; this one was simply missed.
    login: str = Field(min_length=1, max_length=64)
    # Generously above any real passphrase, but bounded: PBKDF2 runs 240k
    # iterations over whatever arrives, so an unbounded field is CPU to burn.
    password: str = Field(min_length=1, max_length=1024)


class LoginVerifyRequest(BaseModel):
    challenge_id: str = Field(min_length=1, max_length=64)
    code: str = Field(min_length=1, max_length=16)


class EmailChallengeRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)


class CredentialsChangeRequest(BaseModel):
    """A requested change, held until a mailed code confirms it.

    The current password is required even inside a live session: a session left
    open on an unattended screen must not be enough to take the account over.
    """

    current_password: str = Field(min_length=1, max_length=256)
    new_login: str | None = Field(default=None, max_length=64)
    new_password: str | None = Field(default=None, max_length=NEW_PASSWORD_FIELD_LIMIT)


class TwoFactorRequest(BaseModel):
    enabled: bool


class CreateAccountRequest(BaseModel):
    """An invitation, not a provisioned password.

    An administrator grants access; they never choose someone else's password,
    so the account is created without one and the invited person sets it from the
    emailed code.
    """

    login: str = Field(min_length=3, max_length=64)
    email: str = Field(min_length=3, max_length=320)
    role: str = Field(default=ROLE_MODERATOR)
    display_name: str = Field(default="", max_length=120)


class RegisterRequest(BaseModel):
    """Самостоятельная регистрация.

    Роль здесь не указывается: любой зарегистрировавшийся получает `guest` и
    остаётся функционально гостем, пока администратор не выдаст права.
    """

    login: str = Field(min_length=3, max_length=64)
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=NEW_PASSWORD_FIELD_LIMIT)
    # Section 4 of the privacy policy: consent to processing an account's data
    # is given when registering (`registration-consent-v1`). Literally true --
    # an unticked box is a refused registration, not a default -- and refused
    # by the model, before the throttle, the row and the mail.
    consent: Literal[True]
    consent_version: str = Field(pattern=CONSENT_VERSION_PATTERN)


class AccessRequest(BaseModel):
    note: str = Field(default="", max_length=500)


class AccountRoleRequest(BaseModel):
    role: str


class AccountStatusRequest(BaseModel):
    active: bool


class InviteAcceptRequest(BaseModel):
    challenge_id: str = Field(min_length=1, max_length=64)
    code: str = Field(min_length=1, max_length=16)
    password: str = Field(min_length=1, max_length=NEW_PASSWORD_FIELD_LIMIT)
    # The administrator typed the invitee's login and address; the invitee
    # consents on accepting, as a self-registration does. Refused by the
    # model, so a missing consent spends no attempt of the code.
    consent: Literal[True]
    consent_version: str = Field(pattern=CONSENT_VERSION_PATTERN)


class UnlinkIdentityRequest(BaseModel):
    """Detaching an identity is a credential change, so it re-asks for one."""

    current_password: str = Field(min_length=1, max_length=256)


class PasswordForgotRequest(BaseModel):
    """A login or an address; bounded because it reaches the journal as a login."""

    identifier: str = Field(min_length=1, max_length=320)


class PasswordResetRequest(BaseModel):
    challenge_id: str = Field(min_length=1, max_length=64)
    token: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=NEW_PASSWORD_FIELD_LIMIT)




def accounts_router(settings: Settings, service: AINewsService, email_sender) -> APIRouter:
    router = APIRouter()
    _client_ip = auth_module.client_ip
    _user_agent = auth_module.user_agent
    _authorize_via_session = auth_module.authorize_via_session
    _verify_browser_origin = auth_module.verify_browser_origin
    _deny = auth_module.deny
    account_auth = auth_module.account_auth
    admin_auth = auth_module.admin_auth

    def _set_session_cookie(response: Response, cookie_value: str) -> None:
        response.set_cookie(
            key=settings.session_cookie_name,
            value=cookie_value,
            max_age=settings.session_ttl_minutes * 60,
            httponly=True,
            secure=settings.session_cookie_secure,
            samesite=settings.session_cookie_samesite,
            domain=settings.session_cookie_domain,
            path="/",
        )

    @router.post("/api/auth/login")
    def auth_login(payload: LoginRequest, request: Request, response: Response) -> dict[str, object]:
        _verify_browser_origin(request)
        ip = _client_ip(request)
        user_agent = _user_agent(request)
        # A malformed login can never match an account, but it still has to count
        # against the throttle, so it is folded rather than rejected.
        attempted_login = (payload.login or "").strip().lower()

        throttle = login_throttle_state(service.db, settings, ip, attempted_login)
        if throttle.blocked:
            record_event(
                service.db,
                EVENT_LOGIN_THROTTLED,
                OUTCOME_DENIED,
                login_attempted=attempted_login,
                ip=ip,
                user_agent=user_agent,
                reason="attempt_limit_reached",
                payload={"retry_after_seconds": throttle.retry_after_seconds},
            )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="too many login attempts; try again later",
                headers={"Retry-After": str(throttle.retry_after_seconds)},
            )

        account = service.db.find_account_by_login(attempted_login)
        if account is None or not account["password_hash"]:
            # Spend a verification's worth of time anyway: answering "no such
            # account" faster than "wrong password" enumerates valid logins.
            burn_password_comparison()
            password_valid = False
        else:
            password_valid = verify_password(payload.password, str(account["password_hash"]))

        if account is None or not password_valid or account["status"] != "active":
            reason = "unknown_login"
            if account is not None:
                reason = "invalid_password" if account["status"] == "active" else "account_disabled"
            record_event(
                service.db,
                EVENT_LOGIN_FAILED,
                OUTCOME_FAILURE,
                account_id=str(account["account_id"]) if account is not None else None,
                login_attempted=attempted_login,
                auth_method="password",
                ip=ip,
                user_agent=user_agent,
                reason=reason,
            )
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid credentials")

        account_id = str(account["account_id"])

        if _two_factor_applies(account):
            # The password was right, but it is not enough on its own. No cookie
            # is issued here: the session begins only after the code.
            try:
                issued = issue_challenge(
                    service.db,
                    settings,
                    email_sender,
                    account_id=account_id,
                    purpose=PURPOSE_LOGIN_2FA,
                    destination=str(account["email"]),
                    payload={"ip": ip or ""},
                    ip=ip,
                )
            except ChallengeError as exc:
                raise HTTPException(status_code=429, detail=str(exc)) from exc
            except EmailDeliveryError as exc:
                record_event(
                    service.db,
                    EVENT_EMAIL_SEND_FAILED,
                    OUTCOME_FAILURE,
                    account_id=account_id,
                    auth_method="password_2fa",
                    ip=ip,
                    user_agent=user_agent,
                    reason=str(exc),
                )
                raise HTTPException(
                    status_code=503, detail="verification code could not be sent"
                ) from exc
            record_event(
                service.db,
                EVENT_LOGIN_2FA_CHALLENGED,
                OUTCOME_SUCCESS,
                account_id=account_id,
                login_attempted=attempted_login,
                auth_method="password_2fa",
                ip=ip,
                user_agent=user_agent,
            )
            response.status_code = status.HTTP_202_ACCEPTED
            return {
                "status": "2fa_required",
                "challenge_id": issued.challenge_id,
                "destination_masked": mask_email(str(account["email"])),
                "expires_at": issued.expires_at,
                "resend_after_seconds": issued.resend_after_seconds,
            }

        session_id, cookie_value = issue_session(
            service.db,
            settings,
            account_id=account_id,
            auth_method="password",
            ip=ip,
            user_agent=user_agent,
        )
        service.db.update_account(account_id, last_login_at=utc_now_naive().isoformat())
        record_event(
            service.db,
            EVENT_LOGIN_SUCCEEDED,
            OUTCOME_SUCCESS,
            account_id=account_id,
            login_attempted=attempted_login,
            auth_method="password",
            session_id=session_id,
            ip=ip,
            user_agent=user_agent,
        )
        _set_session_cookie(response, cookie_value)
        return {
            "ok": True,
            "role": str(account["role"]),
            "account": serialize_account(account),
        }

    @router.get("/api/auth/session")
    def auth_session(request: Request) -> dict[str, object]:
        # `password_reset` tells the sign-in dialog whether «Забыли пароль?»
        # exists. Read from here, not from the static host's runtime config, so
        # the console and the routes cannot disagree about the switch.
        auth = _authorize_via_session(request)
        if auth is None:
            return {
                "authenticated": False,
                "role": "guest",
                "password_reset": settings.password_reset_enabled,
            }
        account = service.db.find_account(auth.account_id or "")
        payload: dict[str, object] = {
            "authenticated": True,
            "role": auth.role,
            "auth_method": auth.auth_method,
            "password_reset": settings.password_reset_enabled,
        }
        if account is not None:
            payload["account"] = serialize_account(account)
        return payload

    @router.post("/api/auth/logout")
    def auth_logout(request: Request, response: Response) -> dict[str, object]:
        _verify_browser_origin(request)
        auth = _authorize_via_session(request)
        if auth is not None and auth.session_id:
            # Revoke the row before clearing the cookie: a browser that ignores
            # the deletion must still lose the session.
            service.db.revoke_session(auth.session_id, auth.audit_actor, "logout")
            record_event(
                service.db,
                EVENT_LOGOUT,
                OUTCOME_SUCCESS,
                account_id=auth.account_id,
                auth_method=auth.auth_method,
                session_id=auth.session_id,
                ip=_client_ip(request),
                user_agent=_user_agent(request),
            )
        response.delete_cookie(
            key=settings.session_cookie_name,
            path="/",
            domain=settings.session_cookie_domain,
            secure=settings.session_cookie_secure,
            httponly=True,
            samesite=settings.session_cookie_samesite,
        )
        return {"ok": True}

    def _two_factor_applies(account) -> bool:
        """Whether this account must present a code after its password.

        A verified address is a hard precondition in both directions, including
        for the service-wide switch: forcing a factor onto an account that cannot
        receive it would lock the person out rather than protect them.
        """

        if account["email_verified_at"] is None or not account["email"]:
            return False
        # Для администратора код с почты обязателен и выключить его нельзя: роль
        # закреплена за одним адресом, и владение этим ящиком — вторая половина
        # доказательства, что входит именно он.
        if account["role"] == ROLE_ADMIN:
            return True
        return bool(account["login_2fa_enabled"]) or settings.login_2fa_required

    def _refuse_challenge(exc: ChallengeError, purpose: str, request: Request, account_id=None):
        """Journal a refused code and turn it into its HTTP answer.

        One mapping for every route that takes a code, whether it proves and
        spends in one step or validates something in between.
        """

        record_event(
            service.db,
            EVENT_CHALLENGE_FAILED,
            OUTCOME_FAILURE,
            account_id=account_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
            reason=str(exc),
            payload={"purpose": purpose},
        )
        detail = str(exc)
        if "expired" in detail:
            return HTTPException(status_code=410, detail=detail)
        if "too many" in detail:
            return HTTPException(status_code=429, detail=detail)
        return HTTPException(status_code=401, detail=detail)

    def _consume_code(challenge_id: str, code: str, purpose: str, request: Request, account_id=None):
        try:
            return verify_challenge(service.db, settings, challenge_id, code, purpose)
        except ChallengeError as exc:
            raise _refuse_challenge(exc, purpose, request, account_id) from exc

    def _check_code(challenge_id: str, code: str, purpose: str, request: Request, account_id=None):
        """Prove a code and leave it live, for a route that validates before spending."""

        try:
            return authenticate_challenge(service.db, settings, challenge_id, code, purpose)
        except ChallengeError as exc:
            raise _refuse_challenge(exc, purpose, request, account_id) from exc

    def _spend_code(challenge_id: str, purpose: str, request: Request, account_id=None) -> None:
        try:
            spend_challenge(service.db, challenge_id)
        except ChallengeError as exc:
            raise _refuse_challenge(exc, purpose, request, account_id) from exc

    def _issue_code(
        account_id: str,
        purpose: str,
        destination: str,
        payload,
        request: Request,
        link_base: str = "",
    ):
        try:
            return issue_challenge(
                service.db,
                settings,
                email_sender,
                account_id=account_id,
                purpose=purpose,
                destination=destination,
                payload=payload,
                ip=_client_ip(request),
                link_base=link_base,
            )
        except ChallengeError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except EmailDeliveryError as exc:
            record_event(
                service.db,
                EVENT_EMAIL_SEND_FAILED,
                OUTCOME_FAILURE,
                account_id=account_id,
                ip=_client_ip(request),
                user_agent=_user_agent(request),
                reason=str(exc),
                payload={"purpose": purpose},
            )
            raise HTTPException(
                status_code=503, detail="verification code could not be sent"
            ) from exc

    @router.post("/api/auth/login/verify")
    def auth_login_verify(
        payload: LoginVerifyRequest, request: Request, response: Response
    ) -> dict[str, object]:
        _verify_browser_origin(request)
        ip = _client_ip(request)
        user_agent = _user_agent(request)
        verified = _consume_code(payload.challenge_id, payload.code, PURPOSE_LOGIN_2FA, request)

        account = service.db.find_account(verified.account_id)
        if account is None or account["status"] != "active":
            raise HTTPException(status_code=401, detail="invalid credentials")

        session_id, cookie_value = issue_session(
            service.db,
            settings,
            account_id=verified.account_id,
            auth_method="password_2fa",
            ip=ip,
            user_agent=user_agent,
        )
        service.db.update_account(verified.account_id, last_login_at=utc_now_naive().isoformat())
        record_event(
            service.db,
            EVENT_LOGIN_SUCCEEDED,
            OUTCOME_SUCCESS,
            account_id=verified.account_id,
            login_attempted=str(account["login"]),
            auth_method="password_2fa",
            session_id=session_id,
            ip=ip,
            user_agent=user_agent,
        )
        _set_session_cookie(response, cookie_value)
        return {"ok": True, "role": str(account["role"]), "account": serialize_account(account)}

    # --- Security console --------------------------------------------------
    #
    # Every route here needs a named human, so they take `moderator_account_auth`
    # rather than `moderator_auth`. An administrator sees the whole service; a
    # moderator sees only their own sessions and their own journal entries.

    @router.get("/api/security/account")
    def security_account(auth: AuthContext = Depends(account_auth)) -> dict[str, object]:
        account = service.db.find_account(auth.account_id or "")
        if account is None:
            raise HTTPException(status_code=404, detail="account is not available")
        payload = serialize_account(account, include_admin_fields=True)
        payload["is_admin"] = has_permission(auth.role, ROLE_ADMIN)
        payload["identities"] = [
            {
                "provider": row["provider"],
                "login_hint": row["login_hint"],
                "linked_at": row["linked_at"],
                "last_login_at": row["last_login_at"],
            }
            for row in service.db.list_identities(auth.account_id or "")
        ]
        return payload

    @router.get("/api/security/sessions")
    def security_sessions(auth: AuthContext = Depends(account_auth)) -> dict[str, object]:
        rows = service.db.list_account_sessions(auth.account_id or "", utc_now_naive().isoformat())
        return {"items": [serialize_session(row, auth.session_id) for row in rows]}

    @router.post("/api/security/sessions/{session_id}/revoke")
    def security_revoke_session(
        session_id: str,
        request: Request,
        response: Response,
        auth: AuthContext = Depends(account_auth),
    ) -> dict[str, object]:
        owned = {
            str(row["session_id"])
            for row in service.db.list_account_sessions(
                auth.account_id or "", utc_now_naive().isoformat()
            )
        }
        # Scoped to the caller's own sessions: ending someone else's is an
        # administrative act and lives under /api/admin.
        if session_id not in owned:
            raise HTTPException(status_code=404, detail="session is not available")
        if not service.db.revoke_session(session_id, auth.audit_actor, "manual"):
            raise HTTPException(status_code=409, detail="session is already revoked")
        record_event(
            service.db,
            EVENT_SESSION_REVOKED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
            reason="manual",
            payload={"revoked_session_id": session_id, "self": session_id == auth.session_id},
        )
        if session_id == auth.session_id:
            response.delete_cookie(
                key=settings.session_cookie_name,
                path="/",
                domain=settings.session_cookie_domain,
                secure=settings.session_cookie_secure,
                httponly=True,
                samesite=settings.session_cookie_samesite,
            )
        return {"ok": True, "self": session_id == auth.session_id}

    @router.post("/api/security/sessions/revoke-others")
    def security_revoke_other_sessions(
        request: Request,
        auth: AuthContext = Depends(account_auth),
    ) -> dict[str, object]:
        revoked = service.db.revoke_account_sessions(
            auth.account_id or "",
            auth.audit_actor,
            "revoke_others",
            except_session_id=auth.session_id,
        )
        record_event(
            service.db,
            EVENT_SESSION_REVOKED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
            reason="revoke_others",
            payload={"count": revoked},
        )
        return {"ok": True, "revoked": revoked}

    @router.get("/api/security/events")
    def security_events(
        auth: AuthContext = Depends(account_auth),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        # Bounded like the session history filters, before the handler runs:
        # an event type is at most 28 characters and an outcome 7. The type
        # is then checked against `EVENT_TYPES`; the outcome went to the
        # query as typed, at any length.
        event_type: str | None = Query(default=None, max_length=64),
        outcome: str | None = Query(default=None, max_length=16),
        scope: str = Query(default="self", pattern="^(self|all)$"),
    ) -> dict[str, object]:
        if event_type is not None and event_type not in EVENT_TYPES:
            raise HTTPException(status_code=422, detail="unknown event type")
        # `scope=all` is the administrator's service-wide view; everyone else
        # sees their own history regardless of what they ask for.
        account_filter: str | None = auth.account_id
        if scope == "all":
            if not has_permission(auth.role, ROLE_ADMIN):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="administrator role is required",
                )
            account_filter = None
        result = list_events(
            service.db,
            limit=limit,
            offset=offset,
            account_id=account_filter,
            event_type=event_type,
            outcome=outcome,
        )
        result["scope"] = scope
        return result

    @router.post("/api/security/email/start")
    def security_email_start(
        payload: EmailChallengeRequest,
        request: Request,
        response: Response,
        auth: AuthContext = Depends(account_auth),
    ) -> dict[str, object]:
        try:
            email = normalize_email(payload.email)
        except AccountError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        account = service.db.find_account(auth.account_id or "")
        if account is None:
            raise HTTPException(status_code=404, detail="account is not available")
        try:
            # Ни одна посторонняя учётная запись не может занять адрес
            # администратора, иначе правило «этот адрес = администратор»
            # перестало бы что-либо значить.
            assert_email_not_reserved(email, settings, str(account["role"]))
        except AccountError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        # И сам администратор не может увести роль на другой ящик: она
        # закреплена за адресом, а не за учётной записью.
        if account["role"] == ROLE_ADMIN and not is_admin_email(email, settings):
            raise HTTPException(
                status_code=409,
                detail="the administrator address is fixed by configuration",
            )

        issued = _issue_code(
            auth.account_id or "", PURPOSE_EMAIL_VERIFY, email, {"email": email}, request
        )
        record_event(
            service.db,
            EVENT_EMAIL_VERIFICATION_REQUESTED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
        )
        response.status_code = status.HTTP_202_ACCEPTED
        return {
            "challenge_id": issued.challenge_id,
            "destination_masked": mask_email(email),
            "expires_at": issued.expires_at,
            "resend_after_seconds": issued.resend_after_seconds,
        }

    @router.post("/api/security/email/verify")
    def security_email_verify(
        payload: LoginVerifyRequest,
        request: Request,
        auth: AuthContext = Depends(account_auth),
    ) -> dict[str, object]:
        verified = _consume_code(
            payload.challenge_id, payload.code, PURPOSE_EMAIL_VERIFY, request, auth.account_id
        )
        if verified.account_id != auth.account_id:
            raise HTTPException(status_code=401, detail="verification code is not valid")
        email = str(verified.payload.get("email") or verified.destination)
        service.db.update_account(
            auth.account_id or "",
            email=email,
            email_verified_at=utc_now_naive().isoformat(),
        )
        record_event(
            service.db,
            EVENT_EMAIL_VERIFIED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
        )
        return {"ok": True, "email_masked": mask_email(email)}

    @router.post("/api/security/2fa")
    def security_two_factor(
        payload: TwoFactorRequest,
        request: Request,
        auth: AuthContext = Depends(account_auth),
    ) -> dict[str, object]:
        account = service.db.find_account(auth.account_id or "")
        if account is None:
            raise HTTPException(status_code=404, detail="account is not available")
        # Turning the factor on without a proven address would lock the account
        # behind a mailbox nobody has shown they can read.
        if payload.enabled and account["email_verified_at"] is None:
            raise HTTPException(status_code=409, detail="email is not verified")
        if not payload.enabled and account["role"] == ROLE_ADMIN:
            raise HTTPException(
                status_code=409,
                detail="the administrator cannot switch off the sign-in code",
            )
        service.db.update_account(auth.account_id or "", login_2fa_enabled=1 if payload.enabled else 0)
        record_event(
            service.db,
            EVENT_TWO_FACTOR_ENABLED if payload.enabled else EVENT_TWO_FACTOR_DISABLED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
        )
        return {"two_factor_enabled": payload.enabled}

    @router.post("/api/security/credentials/start")
    def security_credentials_start(
        payload: CredentialsChangeRequest,
        request: Request,
        response: Response,
        auth: AuthContext = Depends(account_auth),
    ) -> dict[str, object]:
        account = service.db.find_account(auth.account_id or "")
        if account is None:
            raise HTTPException(status_code=404, detail="account is not available")
        if not account["password_hash"] or not verify_password(
            payload.current_password, str(account["password_hash"])
        ):
            record_event(
                service.db,
                EVENT_CREDENTIALS_CHANGE_REQUESTED,
                OUTCOME_FAILURE,
                account_id=auth.account_id,
                session_id=auth.session_id,
                ip=_client_ip(request),
                user_agent=_user_agent(request),
                reason="invalid_current_password",
            )
            raise HTTPException(status_code=401, detail="invalid credentials")
        if account["email_verified_at"] is None or not account["email"]:
            raise HTTPException(status_code=409, detail="email is not verified")

        pending: dict[str, object] = {}
        changed_fields: list[str] = []
        # The password must not hold the login it will be used with -- the
        # current one or the one the same request moves to -- nor the mailbox.
        identity: list[str | None] = [str(account["login"]), account["email"]]
        if payload.new_login:
            try:
                new_login = normalize_login(payload.new_login)
            except AccountError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            existing = service.db.find_account_by_login(new_login)
            if existing is not None and str(existing["account_id"]) != auth.account_id:
                raise HTTPException(status_code=409, detail="login is already taken")
            identity.append(new_login)
            if new_login != str(account["login"]):
                pending["new_login"] = new_login
                changed_fields.append("login")
        if payload.new_password:
            try:
                validate_new_password(payload.new_password, identity=identity)
            except AccountError as exc:
                raise moderation_error(str(exc)) from exc
            # Hashed before it is stored, so the pending row never holds a usable
            # secret even though it is written before the code is confirmed.
            pending["new_password_hash"] = hash_password(payload.new_password)
            changed_fields.append("password")
        if not changed_fields:
            raise HTTPException(status_code=422, detail="nothing to change")

        issued = _issue_code(
            auth.account_id or "",
            PURPOSE_CREDENTIALS_CHANGE,
            str(account["email"]),
            pending,
            request,
        )
        record_event(
            service.db,
            EVENT_CREDENTIALS_CHANGE_REQUESTED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
            payload={"changed_fields": changed_fields},
        )
        response.status_code = status.HTTP_202_ACCEPTED
        return {
            "challenge_id": issued.challenge_id,
            "destination_masked": mask_email(str(account["email"])),
            "expires_at": issued.expires_at,
            "resend_after_seconds": issued.resend_after_seconds,
            "changed_fields": changed_fields,
        }

    @router.post("/api/security/credentials/verify")
    def security_credentials_verify(
        payload: LoginVerifyRequest,
        request: Request,
        auth: AuthContext = Depends(account_auth),
    ) -> dict[str, object]:
        verified = _consume_code(
            payload.challenge_id,
            payload.code,
            PURPOSE_CREDENTIALS_CHANGE,
            request,
            auth.account_id,
        )
        if verified.account_id != auth.account_id:
            raise HTTPException(status_code=401, detail="verification code is not valid")
        account = service.db.find_account(auth.account_id or "")
        if account is None:
            raise HTTPException(status_code=404, detail="account is not available")

        previous_email = str(account["email"] or "")
        updates: dict[str, object] = {}
        changed_fields: list[str] = []
        new_login = verified.payload.get("new_login")
        if isinstance(new_login, str) and new_login:
            # Re-checked at apply time: another account may have taken the login
            # during the ten minutes the code was outstanding.
            clash = service.db.find_account_by_login(new_login)
            if clash is not None and str(clash["account_id"]) != auth.account_id:
                raise HTTPException(status_code=409, detail="login is already taken")
            updates["login"] = new_login
            changed_fields.append("login")
        new_password_hash = verified.payload.get("new_password_hash")
        if isinstance(new_password_hash, str) and new_password_hash:
            updates["password_hash"] = new_password_hash
            updates["password_changed_at"] = utc_now_naive().isoformat()
            changed_fields.append("password")
        if not updates:
            raise HTTPException(status_code=422, detail="nothing to change")

        service.db.update_account(auth.account_id or "", **updates)
        # Every other session goes: if the change was made by someone who should
        # not have, their session must not outlive it.
        revoked = service.db.revoke_account_sessions(
            auth.account_id or "",
            auth.audit_actor,
            "credentials_changed",
            except_session_id=auth.session_id,
        )
        record_event(
            service.db,
            EVENT_CREDENTIALS_CHANGED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
            payload={"changed_fields": changed_fields, "revoked_sessions": revoked},
        )
        # Sent to the address on record before the change, so a takeover cannot
        # be silent.
        send_credentials_changed_notice(email_sender, previous_email)
        return {
            "ok": True,
            "changed_fields": changed_fields,
            "revoked_sessions": revoked,
            "login": str(updates.get("login", account["login"])),
        }

    def _frontend_origin() -> str:
        return (settings.frontend_base_url or "").rstrip("/")

    def _allowed_redirect(candidate: str, request: Request) -> str:
        """Resolve where to send the browser after the handshake.

        Checked when the handshake *starts* and then carried in the state row, so
        the callback never reads a destination from its own query string. That is
        what makes an open redirect impossible rather than merely unlikely.
        """

        service_origin = f"{request.url.scheme}://{request.url.netloc}"
        allowed = [origin for origin in settings.cors_allow_origins if origin]
        if _frontend_origin():
            allowed.append(_frontend_origin())
        allowed.append(service_origin)
        if not candidate:
            return _frontend_origin() or service_origin
        if candidate.rstrip("/") in {origin.rstrip("/") for origin in allowed}:
            return candidate.rstrip("/")
        raise HTTPException(status_code=422, detail="redirect target is not allowed")

    @router.get("/api/auth/yandex/start")
    def yandex_start(
        request: Request,
        mode: str = Query(default=MODE_LOGIN),
        redirect_to: str = Query(default=""),
    ) -> dict[str, object]:
        """Begin the handshake and hand the console a URL to navigate to.

        Deliberately not a 302: the console calls this with `fetch`, which
        follows a redirect transparently and yields an opaque response the page
        cannot navigate from. Returning the URL lets it drive the top-level
        window itself.
        """

        if not settings.yandex_oauth_enabled:
            raise HTTPException(status_code=503, detail="yandex id sign-in is not configured")
        if mode not in MODES:
            raise HTTPException(status_code=422, detail="unknown mode")

        account_id: str | None = None
        if mode == MODE_LINK:
            auth = _authorize_via_session(request)
            if auth is None or auth.account_id is None:
                raise HTTPException(status_code=401, detail="unauthorized")
            account_id = auth.account_id

        target = _allowed_redirect(redirect_to, request)
        state = new_state()
        verifier = new_verifier()
        expires_at = utc_now_naive() + timedelta(minutes=settings.yandex_oauth_state_ttl_minutes)
        service.db.insert_oauth_state(
            state=state,
            provider=PROVIDER_YANDEX,
            mode=mode,
            code_verifier=verifier,
            redirect_to=target,
            expires_at=expires_at.isoformat(),
            account_id=account_id,
            ip=_client_ip(request),
        )
        record_event(
            service.db,
            EVENT_OAUTH_STARTED,
            OUTCOME_SUCCESS,
            account_id=account_id,
            auth_method="yandex",
            ip=_client_ip(request),
            user_agent=_user_agent(request),
            payload={"mode": mode},
        )
        return {"authorize_url": authorize_url(settings, state, challenge_from(verifier))}

    def _oauth_return(target: str, outcome: str) -> RedirectResponse:
        # The result travels in the fragment: a fragment is never sent to a
        # server, so it stays out of Caddy's access log and out of any referrer.
        return RedirectResponse(url=f"{target}#auth={outcome}", status_code=303)

    @router.get("/api/auth/yandex/callback")
    def yandex_callback(
        request: Request,
        code: str = Query(default=""),
        state: str = Query(default=""),
        error: str = Query(default=""),
    ) -> RedirectResponse:
        if not settings.yandex_oauth_enabled:
            raise HTTPException(status_code=503, detail="yandex id sign-in is not configured")

        ip = _client_ip(request)
        user_agent = _user_agent(request)
        # Single-use: the row is read and deleted together, so a replayed
        # callback finds nothing. A missing state leaves no trusted destination
        # to bounce to, which is why this is a plain 400.
        handshake = service.db.take_oauth_state(state, utc_now_naive().isoformat())
        if handshake is None:
            record_event(
                service.db,
                EVENT_OAUTH_FAILED,
                OUTCOME_FAILURE,
                auth_method="yandex",
                ip=ip,
                user_agent=user_agent,
                reason="unknown_or_expired_state",
            )
            raise HTTPException(status_code=400, detail="the sign-in request has expired")

        target = str(handshake["redirect_to"])
        mode = str(handshake["mode"])

        if error or not code:
            record_event(
                service.db,
                EVENT_OAUTH_DENIED,
                OUTCOME_DENIED,
                account_id=handshake["account_id"],
                auth_method="yandex",
                ip=ip,
                user_agent=user_agent,
                reason=error or "no_code",
            )
            return _oauth_return(target, "denied")

        try:
            token = exchange_code(settings, code, str(handshake["code_verifier"]))
            identity = fetch_identity(settings, token)
        except YandexOAuthError as exc:
            record_event(
                service.db,
                EVENT_OAUTH_FAILED,
                OUTCOME_FAILURE,
                account_id=handshake["account_id"],
                auth_method="yandex",
                ip=ip,
                user_agent=user_agent,
                reason=str(exc),
            )
            return _oauth_return(target, "error")

        if mode == MODE_LINK:
            return _link_yandex_identity(handshake, identity, target, ip, user_agent)
        return _sign_in_with_yandex(identity, target, ip, user_agent)

    def _handshake_predates_password(handshake, account) -> bool:
        """Whether the account's password changed after this handshake began.

        The callback carries no session, so the handshake row is the only
        evidence of who started it -- possibly whoever held the old password.
        A reset deletes the account's handshakes; this refuses any that
        outlived a change anyway. An unreadable stamp counts as "before".
        """

        changed = account["password_changed_at"]
        if not changed:
            return False
        try:
            started = datetime.fromisoformat(str(handshake["created_at"]))
            return started < datetime.fromisoformat(str(changed))
        except ValueError:
            return True

    def _link_yandex_identity(handshake, identity, target, ip, user_agent) -> RedirectResponse:
        account_id = str(handshake["account_id"] or "")
        account = service.db.find_account(account_id)
        if account is None or account["status"] != "active":
            return _oauth_return(target, "error")
        if _handshake_predates_password(handshake, account):
            record_event(
                service.db,
                EVENT_OAUTH_DENIED,
                OUTCOME_DENIED,
                account_id=account_id,
                auth_method="yandex",
                ip=ip,
                user_agent=user_agent,
                reason="state_predates_password_change",
            )
            return _oauth_return(target, "error")

        existing = service.db.find_identity(PROVIDER_YANDEX, identity.subject)
        if existing is not None:
            # One Yandex account cannot stand for two moderators; the database
            # would refuse it anyway, this reports it properly.
            outcome = "ok" if str(existing["account_id"]) == account_id else "yandex_taken"
            if outcome == "yandex_taken":
                record_event(
                    service.db,
                    EVENT_OAUTH_DENIED,
                    OUTCOME_DENIED,
                    account_id=account_id,
                    auth_method="yandex",
                    ip=ip,
                    user_agent=user_agent,
                    reason="subject_already_linked",
                    payload={"yandex_login": identity.login},
                )
            return _oauth_return(target, outcome)

        service.db.insert_identity(
            account_id=account_id,
            provider=PROVIDER_YANDEX,
            subject=identity.subject,
            login_hint=identity.login,
            email_hint=identity.email,
            linked_by=f"{account['role']}:{account['login']}",
        )
        record_event(
            service.db,
            EVENT_IDENTITY_LINKED,
            OUTCOME_SUCCESS,
            account_id=account_id,
            auth_method="yandex",
            ip=ip,
            user_agent=user_agent,
            payload={"yandex_login": identity.login},
        )
        return _oauth_return(target, "linked")

    def _sign_in_with_yandex(identity, target, ip, user_agent) -> RedirectResponse:
        row = service.db.find_identity(PROVIDER_YANDEX, identity.subject)
        account = service.db.find_account(str(row["account_id"])) if row is not None else None
        if row is None or account is None or account["status"] != "active":
            # Allowlist only. An unknown Yandex account is never provisioned into
            # a moderator; otherwise anyone with a Yandex login could sign in.
            record_event(
                service.db,
                EVENT_OAUTH_DENIED,
                OUTCOME_DENIED,
                account_id=str(row["account_id"]) if row is not None else None,
                auth_method="yandex",
                login_attempted=identity.login or None,
                ip=ip,
                user_agent=user_agent,
                reason="identity_not_linked",
                payload={"yandex_subject": identity.subject, "yandex_login": identity.login},
            )
            return _oauth_return(target, "yandex_not_linked")

        account_id = str(account["account_id"])
        session_id, cookie_value = issue_session(
            service.db,
            settings,
            account_id=account_id,
            auth_method="yandex",
            ip=ip,
            user_agent=user_agent,
        )
        service.db.touch_identity_login(int(row["id"]))
        service.db.update_account(account_id, last_login_at=utc_now_naive().isoformat())
        record_event(
            service.db,
            EVENT_LOGIN_SUCCEEDED,
            OUTCOME_SUCCESS,
            account_id=account_id,
            login_attempted=str(account["login"]),
            auth_method="yandex",
            session_id=session_id,
            ip=ip,
            user_agent=user_agent,
        )
        response = _oauth_return(target, "ok")
        _set_session_cookie(response, cookie_value)
        return response

    @router.post("/api/security/yandex/unlink")
    def security_yandex_unlink(
        payload: UnlinkIdentityRequest,
        request: Request,
        auth: AuthContext = Depends(account_auth),
    ) -> dict[str, object]:
        account = service.db.find_account(auth.account_id or "")
        if account is None:
            raise HTTPException(status_code=404, detail="account is not available")
        if not account["password_hash"] or not verify_password(
            payload.current_password, str(account["password_hash"])
        ):
            raise HTTPException(status_code=401, detail="invalid credentials")

        removed = service.db.delete_identity(auth.account_id or "", PROVIDER_YANDEX)
        if not removed:
            raise HTTPException(status_code=404, detail="no linked yandex id")
        # Sessions opened through the identity go with it; the password session
        # that made the change is untouched.
        service.db.revoke_account_sessions(
            auth.account_id or "", auth.audit_actor, "identity_unlinked"
        )
        record_event(
            service.db,
            EVENT_IDENTITY_UNLINKED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
        )
        return {"ok": True}

    @router.get("/api/admin/accounts")
    def admin_accounts(auth: AuthContext = Depends(admin_auth)) -> dict[str, object]:
        rows = service.db.list_accounts()
        return {
            "items": [serialize_account(row, include_admin_fields=True) for row in rows],
            "roles": list(ASSIGNABLE_ROLES),
        }

    def _invite_base(request: Request) -> str:
        return f"{_frontend_origin() or f'{request.url.scheme}://{request.url.netloc}'}/"

    def _send_invite(account, request: Request, auth: AuthContext) -> dict[str, object]:
        base = _invite_base(request)
        issued = _issue_code(
            str(account["account_id"]),
            PURPOSE_INVITE,
            str(account["email"]),
            {"login": str(account["login"])},
            request,
            link_base=base,
        )
        record_event(
            service.db,
            EVENT_INVITE_SENT,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            target_account_id=str(account["account_id"]),
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
        )
        return {
            "challenge_id": issued.challenge_id,
            "expires_at": issued.expires_at,
            "invite_link": f"{base}?invite={issued.challenge_id}",
            "destination_masked": mask_email(str(account["email"])),
        }

    @router.post("/api/admin/accounts")
    def admin_create_account(
        payload: CreateAccountRequest,
        request: Request,
        response: Response,
        auth: AuthContext = Depends(admin_auth),
    ) -> dict[str, object]:
        try:
            login = normalize_login(payload.login)
            email = normalize_email(payload.email)
        except AccountError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        # `admin` отсутствует в списке назначаемых ролей намеренно: её держит
        # ровно один настроенный адрес, и выдать её приглашением нельзя.
        if payload.role not in ASSIGNABLE_ROLES:
            raise HTTPException(status_code=422, detail="unknown role")
        try:
            assert_email_not_reserved(email, settings, payload.role)
        except AccountError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if service.db.find_account_by_login(login) is not None:
            raise HTTPException(status_code=409, detail="login is already taken")

        account_id = new_account_id()
        service.db.insert_account(
            account_id=account_id,
            login=login,
            role=payload.role,
            # No password: the invited person chooses their own, so nobody else
            # ever knows it. The account cannot sign in until they do.
            password_hash=None,
            email=email,
            display_name=payload.display_name or None,
            status=STATUS_INVITED,
            created_by=auth.audit_actor,
        )
        record_event(
            service.db,
            EVENT_ACCOUNT_CREATED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            target_account_id=account_id,
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
            payload={"login": login, "role": payload.role},
        )
        invite = _send_invite(service.db.find_account(account_id), request, auth)
        response.status_code = status.HTTP_201_CREATED
        return {"account": serialize_account(service.db.find_account(account_id), True), **invite}

    @router.post("/api/admin/accounts/{account_id}/invite")
    def admin_resend_invite(
        account_id: str,
        request: Request,
        auth: AuthContext = Depends(admin_auth),
    ) -> dict[str, object]:
        account = service.db.find_account(account_id)
        if account is None:
            raise HTTPException(status_code=404, detail="account is not available")
        if not account["email"]:
            raise HTTPException(status_code=409, detail="the account has no email address")
        # An invitation sets a first password. Resent to an account that has
        # one, it would be a second way to replace it -- one that skips the
        # self-service reset's rules (the administrator is excluded there, and
        # every session ends) -- so it is refused (`moderator-password-recovery-v1`).
        if account["password_hash"]:
            raise HTTPException(status_code=409, detail="the account already has a password")
        return _send_invite(account, request, auth)

    @router.post("/api/admin/accounts/{account_id}/role")
    def admin_set_role(
        account_id: str,
        payload: AccountRoleRequest,
        request: Request,
        auth: AuthContext = Depends(admin_auth),
    ) -> dict[str, object]:
        account = service.db.find_account(account_id)
        if account is None:
            raise HTTPException(status_code=404, detail="account is not available")
        if payload.role not in ASSIGNABLE_ROLES:
            raise HTTPException(status_code=422, detail="unknown role")
        # Роль администратора не назначается и не снимается через управление
        # доступом: она следует за настроенным адресом. Иначе одного скомпро-
        # метированного администратора хватило бы, чтобы завести второго.
        if account["role"] == ROLE_ADMIN or is_admin_email(account["email"], settings):
            raise HTTPException(
                status_code=409,
                detail="the administrator role follows the configured address",
            )
        # A self-registration proves its address with the emailed code, and the
        # verification keeps whatever role it finds: rights granted before it
        # would travel through it, to a person who has proven nothing and who
        # signs in without a second factor meanwhile. Keyed on origin and
        # confirmation, not on status (`is_unverified_self_registration`).
        if has_permission(payload.role, ROLE_MODERATOR) and is_unverified_self_registration(account):
            raise moderation_error("the email address is not confirmed yet")

        service.db.update_account(
            account_id,
            role=payload.role,
            # Выдача прав закрывает заявку: она уже рассмотрена.
            access_requested_at=None,
            access_request_note=None,
        )
        granted = account["access_requested_at"] is not None and has_permission(
            payload.role, ROLE_MODERATOR
        )
        record_event(
            service.db,
            EVENT_ACCESS_GRANTED if granted else EVENT_ACCOUNT_ROLE_CHANGED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            target_account_id=account_id,
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
            payload={"from": str(account["role"]), "to": payload.role},
        )
        return {"account": serialize_account(service.db.find_account(account_id), True)}

    @router.post("/api/admin/accounts/{account_id}/status")
    def admin_set_status(
        account_id: str,
        payload: AccountStatusRequest,
        request: Request,
        auth: AuthContext = Depends(admin_auth),
    ) -> dict[str, object]:
        account = service.db.find_account(account_id)
        if account is None:
            raise HTTPException(status_code=404, detail="account is not available")
        if not payload.active and account["role"] == ROLE_ADMIN:
            # Администратор один по построению, поэтому его отключение всегда
            # оставило бы сервис без единственного человека, способного выдать
            # доступ.
            raise HTTPException(status_code=409, detail="the administrator cannot be disabled")
        # Enabling is not a way to confirm an address either: a self-
        # registration nobody confirmed goes back to `pending`, not `active`,
        # and only the code takes it further -- a live one, or a new one from
        # registering again with the same login, address and password. A
        # refusal here (R1) left a registration disabled before its code stuck
        # for good: the code, the restart and the sign-in all refuse
        # `disabled`, and accounts are never deleted.
        awaiting_code = payload.active and is_unverified_self_registration(account)

        # An account is never deleted, only disabled -- the same rule the
        # moderator specification applies to publications.
        if not payload.active:
            next_status = STATUS_DISABLED
        elif awaiting_code:
            next_status = STATUS_PENDING
        else:
            next_status = STATUS_ACTIVE
        service.db.update_account(account_id, status=next_status)
        revoked = 0
        if next_status != STATUS_ACTIVE:
            # A live session must not outlive the access it was granted under.
            revoked = service.db.revoke_account_sessions(
                account_id,
                auth.audit_actor,
                "email_unverified" if awaiting_code else "account_disabled",
            )
        event_payload: dict[str, object] = {"revoked_sessions": revoked}
        if awaiting_code:
            event_payload["status"] = STATUS_PENDING
        record_event(
            service.db,
            EVENT_ACCOUNT_ENABLED if payload.active else EVENT_ACCOUNT_DISABLED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            target_account_id=account_id,
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
            reason="email_unverified" if awaiting_code else None,
            payload=event_payload,
        )
        return {
            "account": serialize_account(service.db.find_account(account_id), True),
            "revoked_sessions": revoked,
        }

    @router.post("/api/admin/accounts/{account_id}/revoke-sessions")
    def admin_revoke_sessions(
        account_id: str,
        request: Request,
        auth: AuthContext = Depends(admin_auth),
    ) -> dict[str, object]:
        if service.db.find_account(account_id) is None:
            raise HTTPException(status_code=404, detail="account is not available")
        revoked = service.db.revoke_account_sessions(
            account_id, auth.audit_actor, "admin_revoked"
        )
        record_event(
            service.db,
            EVENT_SESSION_REVOKED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            target_account_id=account_id,
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
            reason="admin_revoked",
            payload={"count": revoked},
        )
        return {"ok": True, "revoked": revoked}

    @router.post("/api/auth/register")
    def auth_register(
        payload: RegisterRequest, request: Request, response: Response
    ) -> dict[str, object]:
        """Открытая регистрация. Прав она не даёт.

        Учётная запись создаётся с ролью `guest`: человек в системе есть, но
        видит ровно то же, что неаутентифицированный посетитель. Права выдаёт
        администратор по отдельной заявке.
        """

        _verify_browser_origin(request)
        ip = _client_ip(request)
        user_agent = _user_agent(request)

        # Публичный эндпойнт, создающий строки, нуждается в ограничителе. Окно
        # и счётчик те же, что у входа, и считаются по тому же журналу.
        too_many = HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="too many registrations; try again later",
        )
        if registration_throttled(service.db, settings, ip, None):
            raise too_many

        try:
            login = normalize_login(payload.login)
            email = normalize_email(payload.email)
            # Адрес администратора зарезервирован: занять его регистрацией
            # значило бы получить право на роль, которая за ним закреплена.
            assert_email_not_reserved(email, settings, ROLE_GUEST)
        except AccountError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        try:
            validate_new_password(payload.password, identity=(login, email))
        except AccountError as exc:
            raise moderation_error(str(exc)) from exc
        # The login's own bucket, checked before any password comparison: a
        # request past the ceiling learns nothing and costs no PBKDF2.
        if registration_throttled(service.db, settings, None, login):
            raise too_many

        existing = service.db.find_account_by_login(login)
        if existing is not None:
            # An unfinished registration can be started again with the same
            # login, the same address and the password it was registered with
            # (`moderator-password-recovery-v1`). Without this an expired code
            # left it stuck for good: the login taken, signing in refused, and
            # the password reset serves no pending account. Anything less gets
            # exactly the answer of a taken login: a restart on the login and
            # the address alone told a stranger the pair was right, retired the
            # owner's live code and handed the stranger fresh codes to guess.
            # Every refusal here costs one password comparison, so the time
            # taken does not tell a pending pair from any other taken login.
            pending_pair = existing["status"] == STATUS_PENDING and str(
                existing["email"] or ""
            ).casefold() == email.casefold()
            stored_hash = existing["password_hash"] if pending_pair else None
            if stored_hash:
                restartable = verify_password(payload.password, str(stored_hash))
            else:
                burn_password_comparison()
                restartable = False
            if not restartable:
                # One row for every refusal, whatever the reason: it spends the
                # address's and the login's registration budget, so guessing
                # the password of a pending account runs into the ceiling. The
                # row names the attempted login only -- nothing in it tells a
                # wrong password on a pending pair from any other taken login,
                # and it stays out of the account holder's own history.
                record_event(
                    service.db,
                    EVENT_ACCOUNT_REGISTERED,
                    OUTCOME_DENIED,
                    login_attempted=login,
                    ip=ip,
                    user_agent=user_agent,
                    reason="login_taken",
                )
                raise HTTPException(status_code=409, detail="login is already taken")

            # A new code goes out: the previous one is retired, and the send
            # limits apply -- the pause, the hourly and the daily ceiling.
            account_id = str(existing["account_id"])
            code_payload: dict[str, object] = {"email": email, "register": True}
            registered_reason: str | None = "restarted"
            # The restart carries a consent of its own, perhaps to a newer
            # edition of the policy: the account keeps the latest.
            service.db.update_account(
                account_id,
                privacy_consent_version=payload.consent_version,
                privacy_consent_at=utc_now_naive().isoformat(),
            )
        else:
            account_id = new_account_id()
            service.db.insert_account(
                account_id=account_id,
                login=login,
                role=ROLE_GUEST,
                password_hash=hash_password(payload.password),
                email=email,
                display_name=None,
                # Войти нельзя, пока адрес не подтверждён: иначе публичный эндпойнт
                # позволял бы занимать логины и рассылать письма от имени сервиса.
                status=STATUS_PENDING,
                created_by="self-registration",
                privacy_consent_version=payload.consent_version,
                privacy_consent_at=utc_now_naive().isoformat(),
            )
            code_payload = {"email": email, "register": True}
            registered_reason = None
        # A restart is journaled as a registration too, so it counts toward the
        # per-address and per-login ceilings above. The edition consented to
        # rides along: the journal keeps the history, the account the latest.
        record_event(
            service.db,
            EVENT_ACCOUNT_REGISTERED,
            OUTCOME_SUCCESS,
            account_id=account_id,
            login_attempted=login,
            ip=ip,
            user_agent=user_agent,
            reason=registered_reason,
            payload={"consent_version": payload.consent_version},
        )
        issued = _issue_code(account_id, PURPOSE_EMAIL_VERIFY, email, code_payload, request)
        response.status_code = status.HTTP_202_ACCEPTED
        return {
            "status": "verification_required",
            "challenge_id": issued.challenge_id,
            "destination_masked": mask_email(email),
            "expires_at": issued.expires_at,
            "resend_after_seconds": issued.resend_after_seconds,
        }

    @router.post("/api/auth/register/verify")
    def auth_register_verify(
        payload: LoginVerifyRequest, request: Request, response: Response
    ) -> dict[str, object]:
        _verify_browser_origin(request)
        verified = _consume_code(payload.challenge_id, payload.code, PURPOSE_EMAIL_VERIFY, request)
        account = service.db.find_account(verified.account_id)
        if account is None or account["status"] != STATUS_PENDING:
            raise HTTPException(status_code=401, detail="verification code is not valid")

        now = utc_now_naive().isoformat()
        service.db.update_account(
            verified.account_id,
            status=STATUS_ACTIVE,
            email_verified_at=now,
            last_login_at=now,
        )
        ip = _client_ip(request)
        user_agent = _user_agent(request)
        session_id, cookie_value = issue_session(
            service.db,
            settings,
            account_id=verified.account_id,
            auth_method="password",
            ip=ip,
            user_agent=user_agent,
        )
        record_event(
            service.db,
            EVENT_REGISTRATION_CONFIRMED,
            OUTCOME_SUCCESS,
            account_id=verified.account_id,
            login_attempted=str(account["login"]),
            session_id=session_id,
            ip=ip,
            user_agent=user_agent,
        )
        _set_session_cookie(response, cookie_value)
        refreshed = service.db.find_account(verified.account_id)
        return {"ok": True, "role": str(refreshed["role"]), "account": serialize_account(refreshed)}

    @router.post("/api/security/access-request")
    def security_access_request(
        payload: AccessRequest,
        request: Request,
        auth: AuthContext = Depends(account_auth),
    ) -> dict[str, object]:
        """Заявка на права модератора.

        Отдельный шаг, а не следствие регистрации: он даёт человеку место, где
        объяснить, зачем ему доступ, а администратору — что рассматривать.
        """

        account = service.db.find_account(auth.account_id or "")
        if account is None:
            raise HTTPException(status_code=404, detail="account is not available")
        if has_permission(str(account["role"]), ROLE_MODERATOR):
            raise HTTPException(status_code=409, detail="the account already has these rights")
        if account["access_requested_at"] is not None:
            raise HTTPException(status_code=409, detail="a request is already pending")

        service.db.update_account(
            auth.account_id or "",
            access_requested_at=utc_now_naive().isoformat(),
            access_request_note=payload.note.strip() or None,
        )
        record_event(
            service.db,
            EVENT_ACCESS_REQUESTED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
        )
        return {"ok": True}

    @router.post("/api/admin/accounts/{account_id}/access-request/decline")
    def admin_decline_access(
        account_id: str,
        request: Request,
        auth: AuthContext = Depends(admin_auth),
    ) -> dict[str, object]:
        account = service.db.find_account(account_id)
        if account is None:
            raise HTTPException(status_code=404, detail="account is not available")
        if account["access_requested_at"] is None:
            raise HTTPException(status_code=409, detail="no pending request")

        service.db.update_account(
            account_id, access_requested_at=None, access_request_note=None
        )
        record_event(
            service.db,
            EVENT_ACCESS_DECLINED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            target_account_id=account_id,
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
        )
        return {"ok": True}

    @router.post("/api/auth/invite/accept")
    def auth_invite_accept(
        payload: InviteAcceptRequest, request: Request, response: Response
    ) -> dict[str, object]:
        """Accept an invitation by setting a first password.

        Public, because the invited person has no session yet. The emailed code
        is the authorisation, and the link alone is not enough -- both halves of
        the message are needed.
        """

        _verify_browser_origin(request)
        # The rule in two halves around the code. What needs no account is
        # checked first and spends no attempt; the login and the mailbox are
        # checked only once the code is proven -- earlier, a bare challenge id
        # would answer "whose invitation is this" -- and a refusal there leaves
        # the invitation live for a better password.
        try:
            validate_new_password(payload.password)
        except AccountError as exc:
            raise moderation_error(str(exc)) from exc

        verified = _check_code(payload.challenge_id, payload.code, PURPOSE_INVITE, request)
        account = service.db.find_account(verified.account_id)
        # An account that already has a password is not invited any more: the
        # code must not overwrite that password and open a session beside the
        # live ones. Keyed on the password rather than the status, so an account
        # an administrator enabled before it was ever accepted still accepts.
        if account is None or account["status"] == STATUS_DISABLED or account["password_hash"]:
            try:
                spend_challenge(service.db, payload.challenge_id)
            except ChallengeError:
                pass
            raise HTTPException(status_code=401, detail="invalid credentials")
        try:
            validate_new_password(payload.password, identity=(str(account["login"]), account["email"]))
        except AccountError as exc:
            raise moderation_error(str(exc)) from exc
        _spend_code(payload.challenge_id, PURPOSE_INVITE, request)

        service.db.update_account(
            verified.account_id,
            password_hash=hash_password(payload.password),
            password_changed_at=utc_now_naive().isoformat(),
            status=STATUS_ACTIVE,
            # Accepting the invitation proves the address receives mail, which is
            # exactly what verifying it means.
            email_verified_at=utc_now_naive().isoformat(),
            # And it is where the invitee consents: the same update, so the
            # account never becomes active without the consent it rests on.
            privacy_consent_version=payload.consent_version,
            privacy_consent_at=utc_now_naive().isoformat(),
        )
        ip = _client_ip(request)
        user_agent = _user_agent(request)
        session_id, cookie_value = issue_session(
            service.db,
            settings,
            account_id=verified.account_id,
            auth_method="password",
            ip=ip,
            user_agent=user_agent,
        )
        service.db.update_account(verified.account_id, last_login_at=utc_now_naive().isoformat())
        record_event(
            service.db,
            EVENT_INVITE_ACCEPTED,
            OUTCOME_SUCCESS,
            account_id=verified.account_id,
            login_attempted=str(account["login"]),
            session_id=session_id,
            ip=ip,
            user_agent=user_agent,
            payload={"consent_version": payload.consent_version},
        )
        _set_session_cookie(response, cookie_value)
        refreshed = service.db.find_account(verified.account_id)
        return {"ok": True, "role": str(refreshed["role"]), "account": serialize_account(refreshed)}

    # --- Password reset (`moderator-password-recovery-v1`) ---------------------
    #
    # Two public routes behind PASSWORD_RESET_ENABLED. The request answers the
    # same for every identifier and mails after the response; the reset proves
    # the link, checks it still points at the account's address, applies the
    # password rule and only then spends the link. No session is issued: the
    # next sign-in passes the second factor as before.

    def password_reset_available() -> None:
        """404 while the reset is switched off, before the body is read.

        A dependency rather than a check in the handler, so an empty probe
        learns nothing about the form (the `leads_intake_enabled` pattern). No
        `_auth` suffix: a switch, not a gate of `tests/test_auth_matrix.py`.
        """

        if not settings.password_reset_enabled:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="not found")

    @router.post(
        "/api/auth/password/forgot",
        dependencies=[Depends(password_reset_available), Depends(_verify_browser_origin)],
    )
    def auth_password_forgot(
        payload: PasswordForgotRequest,
        request: Request,
        response: Response,
        background: BackgroundTasks,
    ) -> dict[str, object]:
        ip = _client_ip(request)
        retry_after = public_post_throttle(service.db, settings, EVENT_PASSWORD_RESET_REQUESTED, ip)
        if retry_after is not None:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="too many requests; try again later",
                headers={"Retry-After": str(retry_after)},
            )

        targets = resolve_targets(service.db, payload.identifier)
        eligible = eligible_accounts(targets.accounts, settings)
        outcome, reason = request_outcome(targets.accounts, eligible, settings)
        # One row per request whatever it matched: the journal is the throttle's
        # counter, and a row per account would make the count of rows say how
        # many accounts share an address.
        record_event(
            service.db,
            EVENT_PASSWORD_RESET_REQUESTED,
            outcome,
            account_id=str(targets.accounts[0]["account_id"]) if len(targets.accounts) == 1 else None,
            login_attempted=targets.login_key,
            ip=ip,
            user_agent=_user_agent(request),
            reason=reason,
            payload={"matched": len(targets.accounts), "eligible": len(eligible)},
        )
        for account in eligible[:MAX_ACCOUNTS_PER_EMAIL]:
            # After the response: minting, PBKDF2 and SMTP would otherwise make
            # an existing account measurably slower to answer than a missing one.
            background.add_task(
                send_link,
                service.db,
                settings,
                email_sender,
                account_id=str(account["account_id"]),
                email=str(account["email"]),
                login=str(account["login"]),
                ip=ip,
                link_base=_invite_base(request),
            )
        response.status_code = status.HTTP_202_ACCEPTED
        return {"status": "accepted", "expires_in_minutes": settings.password_reset_ttl_minutes}

    @router.post(
        "/api/auth/password/reset",
        dependencies=[Depends(password_reset_available), Depends(_verify_browser_origin)],
    )
    def auth_password_reset(payload: PasswordResetRequest, request: Request) -> dict[str, object]:
        ip = _client_ip(request)
        user_agent = _user_agent(request)
        # The half of the rule that needs no account: before the secret, so a
        # refused password spends no attempt.
        try:
            validate_new_password(payload.new_password)
        except AccountError as exc:
            raise moderation_error(str(exc)) from exc

        verified = _check_code(payload.challenge_id, payload.token, PURPOSE_PASSWORD_RESET, request)
        account = service.db.find_account(verified.account_id)
        # The link must still point at the account's current, proven address:
        # one mailed to an address the owner has since moved away from must not
        # outlive the move. And the account must still be one a link may serve
        # -- the administrator never is.
        if (
            account is None
            or not is_eligible(account, settings)
            or str(account["email"] or "").casefold() != verified.destination.casefold()
        ):
            try:
                spend_challenge(service.db, payload.challenge_id)
            except ChallengeError:
                pass
            raise HTTPException(status_code=401, detail="verification code is not valid")
        try:
            validate_new_password(
                payload.new_password, identity=(str(account["login"]), account["email"])
            )
        except AccountError as exc:
            # The link stays live: the person picks another password.
            raise moderation_error(str(exc)) from exc
        _spend_code(payload.challenge_id, PURPOSE_PASSWORD_RESET, request, verified.account_id)

        applied = apply_new_password(
            service.db,
            account,
            payload.new_password,
            actor="password_reset",
            reason="password_reset",
            ip=ip,
            user_agent=user_agent,
        )
        record_event(
            service.db,
            EVENT_PASSWORD_RESET_COMPLETED,
            OUTCOME_SUCCESS,
            account_id=verified.account_id,
            login_attempted=str(account["login"]),
            ip=ip,
            user_agent=user_agent,
            payload={
                "revoked_sessions": applied.revoked_sessions,
                "unlinked_identities": len(applied.unlinked_providers),
            },
        )
        # No lock is held here: the SMTP round trip happens outside `db.lock`.
        send_credentials_changed_notice(email_sender, str(account["email"]), NOTICE_PASSWORD_RESET)
        return {"ok": True, "login": str(account["login"])}

    def _session_created_bound(value: str | None, end: bool = False) -> str | None:
        """A period bound from the console, as the naive UTC the schema stores.

        The console sends a moment it has already converted out of the reader's
        own timezone, because that is the zone it renders every stamp in. This is
        deliberately unlike `publish_at`, which is service local time by contract
        and is converted here rather than in the browser.
        """

        if not value:
            return None
        try:
            parsed = as_utc_naive(datetime.fromisoformat(value))
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=422, detail="date filter must be an ISO moment"
            ) from exc
        if end:
            # `created_at` is written with microseconds while the picker offers
            # minutes, and SQLite compares the two as strings. An inclusive bound
            # would therefore drop every session opened inside the chosen minute,
            # so the bound is rounded up and the comparison is strict.
            parsed = parsed.replace(second=0, microsecond=0) + timedelta(minutes=1)
        return parsed.isoformat()

    @router.get("/api/admin/security/sessions")
    def admin_sessions(
        auth: AuthContext = Depends(admin_auth),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        session_status: str = Query(
            default="active", alias="status", pattern="^(all|active|revoked|expired)$"
        ),
        # Bounded like every field the console sends (form-input-contracts-v1):
        # the console's own values are an account uuid and a `toISOString()`.
        account_id: str | None = Query(default=None, max_length=64),
        date_from: str | None = Query(default=None, max_length=32),
        date_to: str | None = Query(default=None, max_length=32),
    ) -> dict[str, object]:
        """Every account's sessions, live and ended.

        Administrative by the route rather than by a `scope` flag: a person's own
        sessions live at `/api/security/sessions`, where they are filtered by
        account, so no query string can widen a moderator's view into this one.

        The parameter is `session_status` with a `status` alias because the name
        `status` would shadow `fastapi.status`, which this module raises through
        everywhere. The wire contract is still `?status=`.
        """

        now = utc_now_naive()
        rows, total = service.db.list_sessions(
            now=now.isoformat(),
            limit=limit,
            offset=offset,
            account_id=account_id or None,
            status=None if session_status == "all" else session_status,
            created_from=_session_created_bound(date_from),
            created_to=_session_created_bound(date_to, end=True),
        )
        return {
            "items": [serialize_session_admin(row, auth.session_id, now) for row in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
            "status": session_status,
        }

    @router.post("/api/admin/security/sessions/{session_id}/revoke")
    def admin_revoke_one_session(
        session_id: str,
        request: Request,
        response: Response,
        auth: AuthContext = Depends(admin_auth),
    ) -> dict[str, object]:
        """End one session of any account.

        The per-account bulk revoke closes every door at once, which is the wrong
        tool when only one of them is suspect and the person is still working.
        """

        row = service.db.find_session(session_id)
        if row is None:
            raise HTTPException(status_code=404, detail="session is not available")
        if not service.db.revoke_session(session_id, auth.audit_actor, "admin_revoked"):
            raise HTTPException(status_code=409, detail="session is already revoked")
        record_event(
            service.db,
            EVENT_SESSION_REVOKED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            target_account_id=str(row["account_id"]),
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
            reason="admin_revoked",
            payload={"revoked_session_id": session_id, "self": session_id == auth.session_id},
        )
        # An administrator may well end their own session from this list; the
        # cookie has to go with it, exactly as on the self-service route.
        if session_id == auth.session_id:
            response.delete_cookie(
                key=settings.session_cookie_name,
                path="/",
                domain=settings.session_cookie_domain,
                secure=settings.session_cookie_secure,
                httponly=True,
                samesite=settings.session_cookie_samesite,
            )
        return {"ok": True, "self": session_id == auth.session_id}


    return router
