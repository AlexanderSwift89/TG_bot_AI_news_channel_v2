from __future__ import annotations

import json
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from time import time_ns
from zoneinfo import ZoneInfo

from fastapi import (
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from app import usage_rate_sync, usage_reports
from app.api.feeds import router as feeds_router
from app.api.web import router as web_router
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
    mask_email,
    new_account_id,
    normalize_email,
    normalize_login,
    serialize_account,
    validate_new_password,
)
from app.auth_challenges import (
    PURPOSE_CREDENTIALS_CHANGE,
    PURPOSE_EMAIL_VERIFY,
    PURPOSE_INVITE,
    PURPOSE_LOGIN_2FA,
    ChallengeError,
    issue_challenge,
    send_credentials_changed_notice,
    verify_challenge,
)
from app.auth_passwords import burn_password_comparison, hash_password, verify_password
from app.auth_sessions import (
    issue_session,
    resolve_session,
    serialize_session,
    serialize_session_admin,
)
from app.calendar_logic import (
    digest_window_dates,
    draft_generation_time,
    week_key_for_date,
)
from app.config import Settings
from app.content_generation import (
    digest_headline,
    generated_by_label,
    provider_label,
)
from app.dedup import MAX_RU_PERCENT, MIN_RU_PERCENT, source_link_language
from app.email_sender import EmailDeliveryError, resolve_email_sender
from app.generation_models import merged_catalogue
from app.security_audit import (
    EVENT_ACCESS_DECLINED,
    EVENT_ACCESS_DENIED,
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
    EVENT_REGISTRATION_CONFIRMED,
    EVENT_SESSION_REVOKED,
    EVENT_TWO_FACTOR_DISABLED,
    EVENT_TWO_FACTOR_ENABLED,
    EVENT_TYPES,
    EVENT_USAGE_RATE_ADDED,
    EVENT_USAGE_RATES_CHECKED,
    EVENT_USAGE_REPRICED,
    OUTCOME_DENIED,
    OUTCOME_FAILURE,
    OUTCOME_SUCCESS,
    list_events,
    login_throttle_state,
    record_event,
    resolve_client_ip,
)
from app.service import (
    DESK_DATE_SQL,
    DESK_STATES,
    IMAGE_OWNER_DIGEST,
    IMAGE_OWNER_DRAFT,
    MAX_MANUAL_BODY_CHARS,
    MAX_MANUAL_REVIEW_ROUNDS,
    MAX_MODERATOR_NOTE_CHARS,
    AINewsService,
)
from app.surface_secrets import SurfaceSecretError
from app.surfaces.base import SURFACE_KINDS, SurfaceError
from app.time_utils import (
    as_utc_naive,
    format_local_datetime,
    local_date_from_utc,
    parse_local_datetime,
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

logger = logging.getLogger(__name__)

# No ledger row can predate the feature; an anchor before this is a typo, not a
# request for history, and a bound keeps a period query from spanning decades.
USAGE_EARLIEST_DAY = date(2024, 1, 1)

# What a surface route may raise and still be answering a caller rather than
# failing. `SurfaceSecretError` is in the list because it is *not* a
# `SurfaceError` -- it extends `RuntimeError` directly, since `surface_secrets`
# is a lower-level module than the surfaces package and does not import it. That
# gap is exactly how a missing SURFACE_SECRET_KEY escaped as an unhandled 500.
SURFACE_ERRORS = (ValueError, SurfaceError, SurfaceSecretError)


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


class ModerationActionRequest(BaseModel):
    request_id: str | None = None
    comment_text: str | None = None


class UsageRateRequest(BaseModel):
    """A price entered by hand for one provider, model, unit and billing window."""

    provider: str = Field(min_length=1, max_length=32)
    model: str = Field(min_length=1, max_length=128)
    unit: str = Field(min_length=1, max_length=16)
    window: str = Field(default="any", max_length=16)
    currency: str = Field(min_length=3, max_length=3)
    price: str = Field(min_length=1, max_length=32)
    effective_from: str = Field(min_length=10, max_length=25)
    note: str = Field(default="", max_length=200)


class UsageRepriceRequest(BaseModel):
    """Day range to recompute spend for, after a late price-list change."""

    from_day: str = Field(alias="from", min_length=10, max_length=10)
    to_day: str = Field(alias="to", min_length=10, max_length=10)


class GenerateDraftRequest(BaseModel):
    allow_skipped_day: bool = False


class ModerationRequest(BaseModel):
    draft_id: str = Field(min_length=1)
    request_id: str = Field(min_length=1)
    action: str = Field(pattern="^(approve|reject|regenerate|reopen)$")
    comment_text: str | None = None


class PublishRequest(BaseModel):
    draft_id: str = Field(min_length=1)
    post_date: str | None = None


class PublishNowRequest(BaseModel):
    post_date: str | None = None


class UnpublishRequest(BaseModel):
    request_id: str | None = None
    comment_text: str | None = None


class SchedulePublicationRequest(BaseModel):
    """Moderator-chosen publication moment for an approved post.

    `publish_at` is a local wall-clock value in the service `TIMEZONE`, exactly as the
    `datetime-local` control in the console produces it (`YYYY-MM-DDTHH:MM`). Sending an
    explicit UTC offset is also accepted.
    """

    publish_at: str = Field(min_length=10, max_length=40)
    request_id: str | None = None
    comment_text: str | None = None


class SurfaceAccountRequest(BaseModel):
    """A publication surface as the credential form sends it.

    `secrets` absent means "keep what is stored". The form cannot display a
    secret, so it cannot send one back unchanged, and reading an empty field as
    a deletion would wipe a working bot token every time someone corrected the
    channel name next to it.
    """

    kind: str = Field(min_length=2, max_length=32)
    title: str = Field(min_length=1, max_length=120)
    enabled: bool = True
    config: dict[str, str] = Field(default_factory=dict)
    secrets: dict[str, str] | None = None


class SurfaceContentRequest(BaseModel):
    """A per-surface version of a material. Empty strings clear an override."""

    entity_kind: str = Field(default="post", pattern="^(post|digest)$")
    title: str | None = None
    body: str | None = None
    image_url: str | None = None


class SurfaceReviewRequest(BaseModel):
    """Extra messenger editorial cycles on a saved Telegram/MAX version."""

    entity_kind: str = Field(default="post", pattern="^(post|digest)$")
    rounds: int = Field(default=1, ge=1, le=MAX_MANUAL_REVIEW_ROUNDS)
    request_id: str | None = None


class SurfacePublishRequest(BaseModel):
    """Publish or schedule on one or more surfaces.

    `surface_ids` empty means every enabled surface -- the "опубликовать везде"
    case. `publish_at` absent means now; present, it is a local wall-clock value
    in the service `TIMEZONE`, like `SchedulePublicationRequest`.
    """

    entity_kind: str = Field(default="post", pattern="^(post|digest)$")
    surface_ids: list[str] = Field(default_factory=list)
    publish_at: str | None = None
    request_id: str | None = None


class ReviewAgainRequest(ModerationActionRequest):
    """Extra editorial cycles a moderator orders for a finished post.

    One `rounds` is one author/editor pass, with the fact-checker joining when the
    editor doubts the sourcing -- the same loop that runs during generation.
    """

    rounds: int = Field(default=1, ge=1, le=MAX_MANUAL_REVIEW_ROUNDS)


class SelectCoverRequest(ModerationActionRequest):
    """Which of the post's existing covers to put back in force.

    `image_id` comes from that post's own cover history. It is checked against
    the history rather than trusted, so this field cannot pin an arbitrary image
    to a post -- see `Database.image_link_for_owner`.
    """

    image_id: int = Field(ge=1)


class DraftEditRequest(ModerationActionRequest):
    """Moderator corrections to a draft, sent as one save.

    Two different meanings of "empty" live in this payload, and the difference is
    deliberate. A body is never legitimately empty, so a blank `body_ru` or
    `body_en` means "I am not editing this field" -- which is what a form with a
    prefilled textarea sends when the reader did not touch it. A recommendation
    *can* be empty, and blank is the only way to withdraw one; `null` leaves the
    stored instruction alone.

    `run_review` sends the saved text through the author/editor/fact-check loop,
    and `regenerate_image` rebuilds the cover. Both run after the text is stored,
    so both see the corrections and the instructions from this same request.
    """

    body_ru: str | None = Field(default=None, max_length=MAX_MANUAL_BODY_CHARS)
    body_en: str | None = Field(default=None, max_length=MAX_MANUAL_BODY_CHARS)
    text_guidance: str | None = Field(default=None, max_length=MAX_MODERATOR_NOTE_CHARS)
    image_guidance: str | None = Field(default=None, max_length=MAX_MODERATOR_NOTE_CHARS)
    image_prompt: str | None = Field(default=None, max_length=MAX_MODERATOR_NOTE_CHARS)
    run_review: bool = False
    rounds: int = Field(default=1, ge=1, le=MAX_MANUAL_REVIEW_ROUNDS)
    regenerate_image: bool = False


class PublicationScheduleRequest(BaseModel):
    """The time of day every scheduled publication goes out, in the service timezone."""

    publish_time: str = Field(min_length=5, max_length=5)


class LanguageQuotaRequest(BaseModel):
    """Share of Russian material in a post, as a whole percent.

    Only the Russian half travels: the English share is its complement, and two
    numbers that must sum to 100 could be sent in a state where they do not.
    """

    ru_percent: int = Field(ge=MIN_RU_PERCENT, le=MAX_RU_PERCENT)


class ProviderSettingsRequest(BaseModel):
    """Moderator's choice of the networks used for the next generation run."""

    content_provider: str | None = Field(default=None, min_length=1)
    image_provider: str | None = Field(default=None, min_length=1)


class GenerationPresetRequest(BaseModel):
    """One tuning preset, as the console submits it.

    Deliberately loose about parameter values: bounds live in one table in
    `app.generation_profile`, and `validate_profile_payload()` is what enforces
    them, because its refusal is written in Russian for the moderator to read.
    Duplicating the ranges here would give the same field two ceilings and one
    English error message nobody asked for.
    """

    id: str = Field(min_length=2, max_length=40)
    name: str = Field(min_length=1, max_length=40)
    content_provider: str = Field(default="", max_length=32)
    content_model: str = Field(default="", max_length=64)
    image_provider: str = Field(default="", max_length=32)
    image_model: str = Field(default="", max_length=64)
    text_params: dict[str, object] = Field(default_factory=dict)
    image_params: dict[str, object] = Field(default_factory=dict)
    apply_text: bool = True
    apply_image: bool = True
    created_at: str = Field(default="", max_length=32)
    updated_at: str = Field(default="", max_length=32)


class GenerationProfileRequest(BaseModel):
    """The whole preset document, submitted at once.

    Replaced wholesale rather than patched, for the reason `TopicPlanRequest` is:
    `active_preset_id` and the list have to stay consistent, and a partial write
    could leave the active preset pointing at something the same request removed.
    """

    active_preset_id: str = Field(default="default", min_length=1, max_length=40)
    presets: list[GenerationPresetRequest] = Field(default_factory=list)


class ActivatePresetRequest(BaseModel):
    """Switching presets, without resending the list."""

    preset_id: str = Field(min_length=1, max_length=40)


class TopicDefinitionRequest(BaseModel):
    """One rubric in the moderator's catalogue."""

    slug: str = Field(min_length=1, max_length=40)
    label_ru: str = Field(min_length=1, max_length=80)
    label_en: str = Field(default="", max_length=80)
    keywords: list[str] = Field(default_factory=list)


class TopicPlanRequest(BaseModel):
    """The whole plan, submitted as one document.

    The plan is replaced wholesale rather than patched field by field: the weekday
    schedule and the catalogue have to stay consistent, and a partial update could
    leave a day pointing at a topic the same request deleted. `schedule` maps a
    `date.weekday()` index (0-4, Monday-Friday) to a slug present in `topics`.
    """

    topics: list[TopicDefinitionRequest] = Field(min_length=1)
    schedule: dict[str, str]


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
    new_password: str | None = Field(default=None, max_length=256)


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
    password: str = Field(min_length=1, max_length=256)


class AccessRequest(BaseModel):
    note: str = Field(default="", max_length=500)


class AccountRoleRequest(BaseModel):
    role: str


class AccountStatusRequest(BaseModel):
    active: bool


class InviteAcceptRequest(BaseModel):
    challenge_id: str = Field(min_length=1, max_length=64)
    code: str = Field(min_length=1, max_length=16)
    password: str = Field(min_length=1, max_length=256)


class UnlinkIdentityRequest(BaseModel):
    """Detaching an identity is a credential change, so it re-asks for one."""

    current_password: str = Field(min_length=1, max_length=256)


@dataclass(slots=True)
class AuthContext:
    """Who is making the request.

    `actor` keeps the two constants it has always held, so a caller can still ask
    *how* a request authenticated. What gets written to a trail is `audit_actor`,
    which names the person: `admin:alexa` rather than `moderator_web_user`. Rows
    written before accounts existed keep their old value, and the events endpoint
    renders whatever is stored.
    """

    actor: str
    account_id: str | None = None
    login: str | None = None
    role: str = ROLE_MODERATOR
    session_id: str | None = None
    auth_method: str = "session"

    @property
    def audit_actor(self) -> str:
        if self.login:
            return f"{self.role}:{self.login}"
        return self.actor


def digest_window_bounds(week_key: str) -> tuple[str | None, str | None]:
    """Monday-Saturday window a digest covers, as ISO dates.

    A `week_key` written before the Sunday rule, or otherwise unparsable, yields
    `(None, None)` instead of an exception: a card without a readable week still
    has to render its headline.
    """

    try:
        sunday = date.fromisoformat(str(week_key))
        window = digest_window_dates(sunday)
    except (TypeError, ValueError):
        return None, None
    return window[0].isoformat(), sunday.isoformat()


def build_app(settings: Settings, service: AINewsService) -> FastAPI:
    production = settings.app_env == "production"
    app = FastAPI(
        title="ai-news-web-service",
        docs_url=None if production else "/docs",
        redoc_url=None if production else "/redoc",
        openapi_url=None if production else "/openapi.json",
    )
    web_ui_path = Path(__file__).resolve().parent / "static" / "index.html"
    static_dir = web_ui_path.parent
    email_sender = resolve_email_sender(settings)

    # Registered before the CORS middleware on purpose, which makes it the inner
    # of the two: its response passes back out through CORS and picks up the
    # `Access-Control-Allow-Origin` header.
    #
    # Without it an unhandled exception is turned into a 500 by Starlette's
    # ServerErrorMiddleware, which sits *outside* CORS. That 500 carries no CORS
    # headers, so a browser on the console's origin refuses to expose it and
    # `fetch` rejects with `TypeError: Failed to fetch` -- a message that names
    # neither the route nor the reason. The console is served from a different
    # origin than the API in production, so this applied to every unhandled
    # error in the service, and it is what made a missing SURFACE_SECRET_KEY
    # look like a network fault.
    @app.middleware("http")
    async def report_unhandled_errors(request: Request, call_next) -> Response:
        try:
            return await call_next(request)
        except Exception:
            # Logged with its traceback here because this is now the only place
            # it is seen: the exception no longer reaches ServerErrorMiddleware.
            logger.exception("unhandled error while serving %s %s", request.method, request.url.path)
            return JSONResponse(status_code=500, content={"detail": "internal server error"})

    if settings.cors_allow_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_allow_origins,
            allow_credentials=True,
            # PATCH and DELETE are here because the surface credential routes
            # are the first in the service to use them, and PUT because saving
            # a per-surface version of a post is the console's only PUT. A
            # method missing from this list fails its CORS preflight, and a
            # failed preflight reaches the console as `TypeError: Failed to
            # fetch` -- no status, no body, nothing in the server log, because
            # the request never arrives. That is exactly how "the version does
            # not save" looked in production before PUT was listed here.
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Content-Type", "X-Moderator-Token"],
        )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        return response

    def _client_ip(request: Request) -> str | None:
        return resolve_client_ip(
            request.client.host if request.client else None,
            request.headers.get("x-forwarded-for"),
            settings.trusted_proxy_ips,
        )

    def _user_agent(request: Request) -> str | None:
        agent = request.headers.get("user-agent")
        # Long enough to identify a browser, short enough that a crafted header
        # cannot be used to bulk up the journal.
        return agent[:400] if agent else None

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

    def _authorize_via_session(request: Request) -> AuthContext | None:
        token = request.cookies.get(settings.session_cookie_name)
        if not token:
            return None
        row = resolve_session(service.db, settings, token)
        if row is None:
            return None
        return AuthContext(
            actor="moderator_web_user",
            account_id=str(row["account_id"]),
            login=str(row["login"]),
            role=str(row["role"]),
            session_id=str(row["session_id"]),
            auth_method=str(row["auth_method"]),
        )

    def _verify_browser_origin(request: Request) -> None:
        """Reject a cross-site request that rides the session cookie.

        An absent `Origin` used to pass. That was the hole: a form posted from
        another site can be crafted without one, and the cookie would still be
        attached. Browsers always send `Origin` on a cross-origin POST and
        `Sec-Fetch-Site` on every fetch, so requiring one of them costs a real
        browser nothing.

        Enforced only in production because `TestClient` sends neither, and a
        local `curl` against a dev instance should stay convenient. The
        production posture is what matters, and it is covered by its own test.
        """

        origin = request.headers.get("origin")
        if not origin:
            fetch_site = request.headers.get("sec-fetch-site")
            if production and fetch_site not in {"same-origin", "same-site", "none"}:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="origin is not allowed",
                )
            return
        request_origin = f"{request.url.scheme}://{request.url.netloc}"
        if origin == request_origin or origin in settings.cors_allow_origins:
            return
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="origin is not allowed")

    def _deny(request: Request, auth: AuthContext | None, reason: str, detail: str):
        record_event(
            service.db,
            EVENT_ACCESS_DENIED,
            OUTCOME_DENIED,
            account_id=auth.account_id if auth else None,
            auth_method=auth.auth_method if auth else None,
            session_id=auth.session_id if auth else None,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
            reason=reason,
            payload={"path": request.url.path, "role": auth.role if auth else None},
        )
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)

    def account_auth(
        request: Request, x_moderator_token: str = Header(default="")
    ) -> AuthContext:
        """Any signed-in account, whatever its role.

        This is the widest gate, and the only one a `guest` account passes: a
        registered person with no rights yet still needs their own sessions,
        password and access request. The shared operations token is refused here
        -- it has no owner, so none of those actions could be attributed.
        """

        session_auth = _authorize_via_session(request)
        if session_auth is None:
            if x_moderator_token and secrets.compare_digest(
                x_moderator_token, settings.moderator_token
            ):
                raise _deny(request, None, "account_session_required", "a signed-in account is required")
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            _verify_browser_origin(request)
        return session_auth

    def moderator_auth(request: Request, x_moderator_token: str = Header(default="")) -> AuthContext:
        """Editorial rights: the gate on every content route.

        A `guest` account is signed in but holds no permissions, so it is refused
        here and sees exactly what an anonymous visitor sees.
        """

        session_auth = _authorize_via_session(request)
        if session_auth is not None:
            if request.method not in {"GET", "HEAD", "OPTIONS"}:
                _verify_browser_origin(request)
            if not has_permission(session_auth.role, ROLE_MODERATOR):
                raise _deny(
                    request, session_auth, "moderator_role_required", "moderator rights are required"
                )
            return session_auth
        if x_moderator_token and secrets.compare_digest(x_moderator_token, settings.moderator_token):
            # The operations token is held by whoever can already reach the
            # database file over SSH, so it carries admin rights -- and it stays
            # the break-glass path when nobody can sign in.
            return AuthContext(actor="moderator_api_user", role=ROLE_ADMIN, auth_method="api_token")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")

    def moderator_account_auth(
        request: Request,
        auth: AuthContext = Depends(account_auth),
    ) -> AuthContext:
        """A named human with editorial rights."""

        if not has_permission(auth.role, ROLE_MODERATOR):
            raise _deny(request, auth, "moderator_role_required", "moderator rights are required")
        return auth

    def admin_auth(
        request: Request,
        auth: AuthContext = Depends(account_auth),
    ) -> AuthContext:
        """An administrator, and a named one.

        Built on `moderator_account_auth` rather than `moderator_auth`, so the
        shared operations token cannot reach these routes even though it carries
        admin rights elsewhere. Granting console access, changing someone's role,
        and reading the addresses in the journal all have to be attributable to a
        person; a static secret with no owner cannot be.
        """

        if not has_permission(auth.role, ROLE_ADMIN):
            raise _deny(request, auth, "admin_role_required", "administrator role is required")
        return auth

    def public_cover_url(value: str | None) -> str | None:
        """Absolute URL for a stored cover, relative reference for anything else.

        Covers are kept in the database as `/api/images/<id>` so the rows stay
        portable -- no hostname baked into data that gets backed up and restored.
        The browser cannot use that as-is: in production the console is served
        from the static host while the API answers on another origin, and the
        frontend assigns `image_url` straight to `img.src` without the prefix it
        puts on `fetch`. Left relative, every cover would 404 in production and
        nowhere else, because a single-origin local run resolves it correctly.

        Anything that is not a stored reference -- an external provider URL, a
        legacy `data:` URI, `None` -- passes through untouched.
        """

        if not value or not value.startswith("/api/images/"):
            return value
        return f"{settings.public_api_base_url.rstrip('/')}{value}"

    def parse_source_links(value: str | None) -> list[dict[str, str]]:
        """Public shape of a source link.

        `title` stays the original headline, `title_en` is its English rendering
        when the original is not English, and `language` lets the page mark a
        Russian-language source for the reader of the English edition.
        """
        links: list[dict[str, str]] = []
        for item in service.resolve_source_links_json(value):
            link = {
                "title": item["title"],
                "url": item["url"],
                "language": source_link_language(item),
            }
            title_en = item.get("title_en")
            if title_en:
                link["title_en"] = title_en
            links.append(link)
        return links

    def parse_metadata(value: str | None) -> dict[str, str]:
        if not value:
            return {}
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        if not isinstance(parsed, dict):
            return {}
        return {str(key): str(item) for key, item in parsed.items()}

    def parse_prompt_logs(metadata: dict[str, str]) -> list[dict[str, str]]:
        raw = metadata.get("prompt_logs_json")
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return []
        if not isinstance(parsed, list):
            return []
        logs: list[dict[str, str]] = []
        for item in parsed:
            if not isinstance(item, dict):
                continue
            logs.append(
                {
                    "kind": str(item.get("kind") or "unknown"),
                    "provider": str(item.get("provider") or "unknown"),
                    "system_prompt": str(item.get("system_prompt") or ""),
                    "user_prompt": str(item.get("user_prompt") or ""),
                    # Present since the editorial review: an agent dialogue is
                    # unreadable without the answers. Older drafts have neither.
                    "response": str(item.get("response") or ""),
                    "round": str(item.get("round") or ""),
                    "created_at": str(item.get("created_at") or ""),
                }
            )
        return logs

    def parse_editorial_review(metadata: dict[str, str]) -> dict[str, object] | None:
        """Review protocol of a draft, or `None` when no review ever ran."""
        raw = metadata.get("editorial_review_json")
        if not raw:
            return None
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None

    def moderation_label(state: str) -> str:
        labels = {
            "awaiting_moderation": "Awaiting decision",
            "approved": "Approved — ready to publish",
            "published": "Published — unpublish available",
            "rejected": "Rejected — reopen available",
            "expired_sla": "SLA expired — reopen available",
            "skipped": "Skipped — reopen available",
            "superseded": "Superseded by regeneration",
        }
        return labels.get(state, state)

    def build_day_summary(row: object | None) -> dict[str, str] | None:
        if row is None:
            return None
        metadata = parse_metadata(row["metadata_json"])
        links = parse_source_links(row["source_links_json"])
        topic = metadata.get("topic_label") or metadata.get("topic") or "n/a"
        rss_count = metadata.get("rss_count", "n/a")
        gnews_count = metadata.get("gnews_count", "n/a")
        # The share was hard-coded here, so a service running any other ratio -- and
        # every service once the moderator can set one -- reported a quota it was not
        # using. It is read from the setting in force instead, and a fallback names
        # what was actually available rather than only that it happened.
        quota_reason = metadata.get("quota_fallback_reason", "")
        # The quota this material was built under, not the one in force now: the two
        # differ as soon as the moderator changes the setting, and the stored fallback
        # reason belongs to the former. Material generated before the snapshot existed
        # falls back to the current setting.
        try:
            quota_ru = int(str(metadata.get("quota_ru_percent") or service.ru_percent))
        except ValueError:
            quota_ru = service.ru_percent
        quota_label = f"RU {quota_ru}% / EN {100 - quota_ru}%"
        quota = f"{quota_label} (met)" if not quota_reason else f"{quota_label} (fallback)"
        if quota_reason:
            quota = f"{quota} · {quota_reason[:200]}"
        selected = metadata.get("selected_count") or str(len(links))
        selected_ru = metadata.get("selected_ru")
        if selected_ru is not None:
            quota = (
                f"{quota} · selected RU {selected_ru} / EN {metadata.get('selected_en', '?')}"
                f" · pool RU {metadata.get('pool_ru', '?')} / EN {metadata.get('pool_en', '?')}"
                f" · feed RU {metadata.get('feed_ru', '?')} / EN {metadata.get('feed_en', '?')}"
            )
        sources = f"RSS: {rss_count} · GNews: {gnews_count} · Selected: {selected}"
        warnings = (metadata.get("source_warnings") or "").strip()
        if warnings:
            sources = f"{sources} · {warnings[:240]}"
        # A post now carries only sources relevant to its topic, so a thin day
        # shows fewer than `items_per_post`. Without the reason next to the count
        # that looks like a silent failure, and the moderator cannot tell a quiet
        # day apart from a topic vocabulary that needs widening.
        selection_reason = (metadata.get("topic_selection_reason") or "").strip()
        if selection_reason:
            sources = f"{sources} · {selection_reason[:240]}"
        return {
            "topic": topic,
            "topic_label_en": metadata.get("topic_label_en") or topic,
            "sources": sources,
            "quota": quota,
            # `moderation` keeps the ready-made English label for compatibility;
            # `moderation_state` is the raw key the console localises itself.
            "moderation": moderation_label(row["state"]),
            "moderation_state": row["state"],
        }

    def build_title(text: str | None, language: str = "ru") -> str:
        fallback = "Общий пост дня" if language == "ru" else "Daily story"
        stripped = (text or "").strip()
        line = stripped.splitlines()[0] if stripped else fallback
        line = line.replace("**", "").replace("__", "").replace("`", "").lstrip("# ")
        return line[:140]

    def moderation_error_status(detail: str) -> int:
        if detail.startswith("publication is already in status"):
            return status.HTTP_409_CONFLICT
        if detail.startswith("publication is already in visibility"):
            return status.HTTP_409_CONFLICT
        if detail.startswith("action ") and " is unavailable for status " in detail:
            return status.HTTP_409_CONFLICT
        if detail.startswith("daily post is not scheduled"):
            return status.HTTP_409_CONFLICT
        if detail.startswith("material is not approved") or detail.startswith(
            "surface publication is claimed"
        ):
            return status.HTTP_409_CONFLICT
        if detail.startswith("week_key must"):
            return status.HTTP_422_UNPROCESSABLE_CONTENT
        if detail.startswith("publish time must"):
            return status.HTTP_422_UNPROCESSABLE_CONTENT
        if detail == "publication has no scheduled publish time":
            return status.HTTP_409_CONFLICT
        if detail.startswith("unsupported content provider") or detail.startswith(
            "unsupported image provider"
        ):
            return status.HTTP_422_UNPROCESSABLE_CONTENT
        if detail.endswith("has no API key configured"):
            return status.HTTP_409_CONFLICT
        if detail.startswith("review rounds must be"):
            return status.HTTP_422_UNPROCESSABLE_CONTENT
        # Oversized field of the edit form. Pydantic rejects one that arrives over
        # the wire, so this is the same limit reached from an internal caller --
        # and it is a malformed request either way, not a state conflict.
        if " must be at most " in detail and detail.endswith(" characters"):
            return status.HTTP_422_UNPROCESSABLE_CONTENT
        if detail.startswith("publish time must") or detail.startswith("publish time has"):
            return status.HTTP_422_UNPROCESSABLE_CONTENT
        if detail.startswith("language quota must"):
            return status.HTTP_422_UNPROCESSABLE_CONTENT
        if detail.startswith("editorial review is disabled") or detail.startswith(
            "editorial review needs a"
        ):
            return status.HTTP_409_CONFLICT
        if detail in {
            "draft has no Russian text to review",
            "digest has no Russian text to review",
            "surface version has no text to review",
        }:
            return status.HTTP_409_CONFLICT
        if detail.endswith("no public posts to build a digest from"):
            return status.HTTP_409_CONFLICT
        if detail in {"draft not found", "digest not found", "publication not found"}:
            return status.HTTP_404_NOT_FOUND
        # The post exists and the image may exist too, but this post has no claim
        # on it. 404 is the honest answer *and* the discreet one: a 403 would
        # confirm that the id belongs to somebody else's material.
        if detail in {
            "image is not in this post's cover history",
            "image is not in this digest's cover history",
        }:
            return status.HTTP_404_NOT_FOUND
        return status.HTTP_400_BAD_REQUEST

    def serialize_post(row: object) -> dict[str, object]:
        post_id = row["id"]
        post_date = row["post_date"]
        row_keys = set(row.keys())  # type: ignore[attr-defined]
        body_en = row["body_en"] if "body_en" in row_keys else None
        # Public queries join the source draft so the subtitle can credit the networks.
        metadata = parse_metadata(
            row["draft_metadata_json"] if "draft_metadata_json" in row_keys else None
        )
        content_provider = metadata.get("content_provider")
        image_provider = metadata.get("image_provider")
        return {
            "id": post_id,
            "draft_id": row["draft_id"],
            "title": build_title(row["body_ru"]),
            "title_ru": build_title(row["body_ru"]),
            "title_en": build_title(body_en, "en") if body_en else None,
            "body_ru": row["body_ru"],
            "body_en": body_en,
            "image_url": public_cover_url(row["image_url"]),
            "source_links": parse_source_links(row["source_links_json"]),
            "post_date": post_date,
            "published_at": row["created_at"],
            "public_url": f"/news/{post_id}",
            "visibility": row["visibility"],
            "content_provider": content_provider,
            "image_provider": image_provider,
            "generated_by": generated_by_label(content_provider, image_provider),
        }

    def serialize_draft(row: object) -> dict[str, object]:
        row_keys = set(row.keys())  # type: ignore[attr-defined]
        metadata = parse_metadata(row["metadata_json"] if "metadata_json" in row_keys else None)
        visibility = row["publication_visibility"] if "publication_visibility" in row_keys else None
        draft_body_en = row["body_en"] if "body_en" in row_keys else None
        scheduled_publish_at = (
            row["scheduled_publish_at"] if "scheduled_publish_at" in row_keys else None
        )
        actions = service.actions_for_publication(
            row["state"], visibility, scheduled=bool(scheduled_publish_at)
        )
        return {
            "draft_id": row["draft_id"],
            "state": row["state"],
            "title": build_title(row["body_ru"]),
            "title_en": build_title(draft_body_en, "en") if draft_body_en else None,
            "topic": metadata.get("topic"),
            "topic_label": metadata.get("topic_label"),
            "topic_label_en": metadata.get("topic_label_en"),
            "body_ru": row["body_ru"],
            "body_en": draft_body_en,
            "body_length": len(row["body_ru"]),
            "body_en_length": len(draft_body_en or ""),
            "image_url": public_cover_url(row["image_url"]),
            "content_provider": metadata.get("content_provider"),
            "image_provider": metadata.get("image_provider"),
            "generated_by": generated_by_label(
                metadata.get("content_provider"), metadata.get("image_provider")
            ),
            "translation_provider": metadata.get("translation_provider"),
            "translation_error": metadata.get("translation_error"),
            "translation_fallback": metadata.get("translation_fallback"),
            "translation_inherited_from": metadata.get("translation_inherited_from"),
            "image_generation_error": metadata.get("image_generation_error"),
            "content_generation_error": metadata.get("content_generation_error"),
            "image_fallback": metadata.get("image_fallback"),
            "image_inherited_from": metadata.get("image_inherited_from"),
            # The prompt behind the cover in force, and who wrote it. The console
            # prefills the edit form from these, so a moderator adjusting a prompt
            # starts from the one that produced what they are looking at.
            "image_prompt": metadata.get("image_prompt"),
            "image_prompt_source": metadata.get("image_prompt_source"),
            # Standing moderator instructions. They survive the action that set
            # them and steer every later review or cover regeneration.
            "text_guidance": metadata.get("moderator_text_guidance"),
            "image_guidance": metadata.get("moderator_image_guidance"),
            "image_prompt_override": metadata.get("moderator_image_prompt"),
            "manual_edit_at": metadata.get("manual_edit_at"),
            "manual_edit_by": metadata.get("manual_edit_by"),
            "manual_edit_count": metadata.get("manual_edit_count"),
            "manual_day_post": metadata.get("manual_day_post") == "true",
            "source_links": parse_source_links(row["source_links_json"]),
            "allowed_actions": list(actions),
            "created_at": row["created_at"],
            "moderation_deadline_at": row["moderation_deadline_at"],
            "regenerate_attempts": row["regenerate_attempts"],
            "skip_reason": row["skip_reason"],
            "parent_draft_id": row["parent_draft_id"],
            "scheduled_post_date": row["scheduled_post_date"] if "scheduled_post_date" in row_keys else None,
            # The console renders the moment in service local time and posts it back in
            # the same form, so the browser timezone never enters the round trip.
            "scheduled_publish_at": scheduled_publish_at,
            "scheduled_publish_at_local": format_local_datetime(
                datetime.fromisoformat(str(scheduled_publish_at)) if scheduled_publish_at else None,
                settings.timezone,
            ),
            "timezone": settings.timezone,
            "prompt_logs": parse_prompt_logs(metadata),
            "editorial_review": parse_editorial_review(metadata),
            "publication_id": row["publication_id"] if "publication_id" in row_keys else None,
            "publication_visibility": visibility,
            "publication_post_date": row["publication_post_date"] if "publication_post_date" in row_keys else None,
        }

    def _load_pipeline_status(run_id: str) -> dict[str, object]:
        row = service.db.conn.execute(
            """
            SELECT draft_id, state, image_url, created_at, moderation_deadline_at, scheduled_post_date,
                   scheduled_publish_at, metadata_json, source_links_json
            FROM post_drafts
            ORDER BY created_at DESC
            LIMIT 1
            """
        ).fetchone()
        last_error = service.last_pipeline_error
        if row is None:
            window_opens_at = draft_generation_time(
                service.publish_time, settings.draft_lead_time_hours
            ).strftime("%H:%M")
            waiting_result = (
                f"waiting for the draft window that opens at {window_opens_at} "
                f"({settings.timezone}); publication at {service.publish_time}"
            )
            return {
                "run_id": run_id,
                "summary": None,
                "prompt_logs": [],
                "last_error": last_error,
                "stages": [
                    {"name": "scheduler", "status": "failed", "result": f"last generation failed: {last_error}"}
                    if last_error
                    else {"name": "scheduler", "status": "pending", "result": waiting_result},
                    {"name": "ingestion", "status": "pending", "result": "no data yet"},
                    {"name": "dedup", "status": "pending", "result": "no data yet"},
                    {"name": "LLM", "status": "pending", "result": "no data yet"},
                    {"name": "image", "status": "pending", "result": "no data yet"},
                    {"name": "moderation", "status": "pending", "result": "no draft queued"},
                    {"name": "publish", "status": "pending", "result": "no approved draft"},
                ],
            }

        publish_row = service.db.conn.execute(
            "SELECT created_at FROM published_posts WHERE draft_id = ?",
            (row["draft_id"],),
        ).fetchone()
        moderation_status = "running"
        moderation_result = "awaiting moderator decision"
        if row["state"] == "approved":
            moderation_status = "done"
            moderation_result = "approved before SLA"
        elif row["state"] in {"rejected", "expired_sla", "skipped"}:
            moderation_status = "failed"
            moderation_result = f"{row['state']} -> skipped"
        elif row["state"] == "published":
            moderation_status = "done"
            moderation_result = "approved and published"
        elif row["state"] == "superseded":
            moderation_status = "degraded"
            moderation_result = "superseded by regenerate"

        publish_status = "pending"
        publish_result = "planned for publish_time after approve"
        if row["scheduled_publish_at"]:
            # A manual moment replaces PUBLISH_TIME for this draft, so the release
            # control must show the time the moderator actually chose.
            local_moment = format_local_datetime(
                datetime.fromisoformat(str(row["scheduled_publish_at"])), settings.timezone
            )
            publish_result = f"scheduled by moderator for {local_moment} ({settings.timezone})"
        if publish_row is not None:
            publish_status = "done"
            publish_result = f"published at {publish_row['created_at']}"
        elif row["state"] in {"rejected", "expired_sla", "skipped"}:
            publish_status = "skipped"
            publish_result = "publication skipped by moderation outcome"

        metadata = parse_metadata(row["metadata_json"])
        return {
            "run_id": run_id,
            "draft_id": row["draft_id"],
            "scheduled_post_date": row["scheduled_post_date"],
            "scheduled_publish_at": row["scheduled_publish_at"],
            "summary": build_day_summary(row),
            "prompt_logs": parse_prompt_logs(metadata),
            "editorial_review": parse_editorial_review(metadata),
            "last_error": last_error,
            "stages": [
                {
                    "name": "scheduler",
                    "status": "failed" if last_error else "done",
                    "result": (
                        f"last generation failed: {last_error}"
                        if last_error
                        else f"run planned for {row['scheduled_post_date'] or date.today().isoformat()}"
                    ),
                },
                {"name": "ingestion", "status": "done", "result": "rss/gnews collected"},
                {"name": "dedup", "status": "done", "result": "strict URL + signature check complete"},
                {"name": "LLM", "status": "done", "result": "draft generated"},
                {
                    "name": "image",
                    "status": "done" if row["image_url"] else "failed",
                    "result": "cover generated" if row["image_url"] else "image is missing",
                },
                {
                    "name": "moderation",
                    "status": moderation_status,
                    "result": moderation_result,
                    "deadline_at": row["moderation_deadline_at"],
                },
                {"name": "publish", "status": publish_status, "result": publish_result},
            ],
        }

    def _apply_moderation_decision(
        draft_id: str,
        action: str,
        payload: ModerationActionRequest,
        auth: AuthContext,
    ) -> dict[str, object]:
        request_id = payload.request_id or f"web-{action}-{time_ns()}"
        try:
            result = service.moderate_with_result(
                draft_id=draft_id,
                request_id=request_id,
                action=action,
                actor=auth.audit_actor,
                comment_text=payload.comment_text,
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {
            "draft_id": draft_id,
            "request_id": request_id,
            "action": action,
            "state": result["state"],
            "effective_draft_id": result["effective_draft_id"],
            "message": f"action '{action}' completed",
        }

    # The document, brand assets, runtime config and both health probes now
    # live in `app.api.web`. They depend on nothing but `app.state`, which is
    # what made them the first group safe to move out of this function.
    app.state.settings = settings
    app.state.service = service
    app.state.static_dir = static_dir
    app.state.web_ui_path = web_ui_path
    app.include_router(web_router)
    # The Dzen feed and the publication pages it links to. Unauthenticated by
    # necessity -- Dzen crawls anonymously -- so they qualify for the same
    # treatment as the document routes above rather than joining the closures
    # below, which exist only because they need `moderator_auth`.
    app.include_router(feeds_router)

    @app.post("/api/auth/login")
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

    @app.get("/api/auth/session")
    def auth_session(request: Request) -> dict[str, object]:
        auth = _authorize_via_session(request)
        if auth is None:
            return {"authenticated": False, "role": "guest"}
        account = service.db.find_account(auth.account_id or "")
        payload: dict[str, object] = {
            "authenticated": True,
            "role": auth.role,
            "auth_method": auth.auth_method,
        }
        if account is not None:
            payload["account"] = serialize_account(account)
        return payload

    @app.post("/api/auth/logout")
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

    def _consume_code(challenge_id: str, code: str, purpose: str, request: Request, account_id=None):
        try:
            return verify_challenge(service.db, settings, challenge_id, code, purpose)
        except ChallengeError as exc:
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
                raise HTTPException(status_code=410, detail=detail) from exc
            if "too many" in detail:
                raise HTTPException(status_code=429, detail=detail) from exc
            raise HTTPException(status_code=401, detail=detail) from exc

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

    @app.post("/api/auth/login/verify")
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

    @app.get("/api/security/account")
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

    @app.get("/api/security/sessions")
    def security_sessions(auth: AuthContext = Depends(account_auth)) -> dict[str, object]:
        rows = service.db.list_account_sessions(auth.account_id or "", utc_now_naive().isoformat())
        return {"items": [serialize_session(row, auth.session_id) for row in rows]}

    @app.post("/api/security/sessions/{session_id}/revoke")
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

    @app.post("/api/security/sessions/revoke-others")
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

    @app.get("/api/security/events")
    def security_events(
        auth: AuthContext = Depends(account_auth),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        event_type: str | None = Query(default=None),
        outcome: str | None = Query(default=None),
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

    @app.post("/api/security/email/start")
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

    @app.post("/api/security/email/verify")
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

    @app.post("/api/security/2fa")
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

    @app.post("/api/security/credentials/start")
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
        if payload.new_login:
            try:
                new_login = normalize_login(payload.new_login)
            except AccountError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            existing = service.db.find_account_by_login(new_login)
            if existing is not None and str(existing["account_id"]) != auth.account_id:
                raise HTTPException(status_code=409, detail="login is already taken")
            if new_login != str(account["login"]):
                pending["new_login"] = new_login
                changed_fields.append("login")
        if payload.new_password:
            try:
                validate_new_password(payload.new_password)
            except AccountError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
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

    @app.post("/api/security/credentials/verify")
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

    @app.get("/api/auth/yandex/start")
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

    @app.get("/api/auth/yandex/callback")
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

    def _link_yandex_identity(handshake, identity, target, ip, user_agent) -> RedirectResponse:
        account_id = str(handshake["account_id"] or "")
        account = service.db.find_account(account_id)
        if account is None or account["status"] != "active":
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

    @app.post("/api/security/yandex/unlink")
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

    @app.get("/api/admin/accounts")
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

    @app.post("/api/admin/accounts")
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

    @app.post("/api/admin/accounts/{account_id}/invite")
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
        return _send_invite(account, request, auth)

    @app.post("/api/admin/accounts/{account_id}/role")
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

    @app.post("/api/admin/accounts/{account_id}/status")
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

        # An account is never deleted, only disabled -- the same rule the
        # moderator specification applies to publications.
        next_status = STATUS_ACTIVE if payload.active else STATUS_DISABLED
        service.db.update_account(account_id, status=next_status)
        revoked = 0
        if not payload.active:
            # A live session must not outlive the access it was granted under.
            revoked = service.db.revoke_account_sessions(
                account_id, auth.audit_actor, "account_disabled"
            )
        record_event(
            service.db,
            EVENT_ACCOUNT_ENABLED if payload.active else EVENT_ACCOUNT_DISABLED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            target_account_id=account_id,
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
            payload={"revoked_sessions": revoked},
        )
        return {
            "account": serialize_account(service.db.find_account(account_id), True),
            "revoked_sessions": revoked,
        }

    @app.post("/api/admin/accounts/{account_id}/revoke-sessions")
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

    @app.post("/api/auth/register")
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
        window_start = (
            utc_now_naive() - timedelta(minutes=settings.login_attempt_window_minutes)
        ).isoformat()
        if (
            ip
            and service.db.count_security_events(EVENT_ACCOUNT_REGISTERED, window_start, ip=ip)
            >= settings.login_attempt_limit
        ):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="too many registrations; try again later",
            )

        try:
            login = normalize_login(payload.login)
            email = normalize_email(payload.email)
            validate_new_password(payload.password)
            # Адрес администратора зарезервирован: занять его регистрацией
            # значило бы получить право на роль, которая за ним закреплена.
            assert_email_not_reserved(email, settings, ROLE_GUEST)
        except AccountError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        if service.db.find_account_by_login(login) is not None:
            raise HTTPException(status_code=409, detail="login is already taken")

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
        )
        record_event(
            service.db,
            EVENT_ACCOUNT_REGISTERED,
            OUTCOME_SUCCESS,
            account_id=account_id,
            login_attempted=login,
            ip=ip,
            user_agent=user_agent,
        )
        issued = _issue_code(
            account_id, PURPOSE_EMAIL_VERIFY, email, {"email": email, "register": True}, request
        )
        response.status_code = status.HTTP_202_ACCEPTED
        return {
            "status": "verification_required",
            "challenge_id": issued.challenge_id,
            "destination_masked": mask_email(email),
            "expires_at": issued.expires_at,
            "resend_after_seconds": issued.resend_after_seconds,
        }

    @app.post("/api/auth/register/verify")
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

    @app.post("/api/security/access-request")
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

    @app.post("/api/admin/accounts/{account_id}/access-request/decline")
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

    @app.post("/api/auth/invite/accept")
    def auth_invite_accept(
        payload: InviteAcceptRequest, request: Request, response: Response
    ) -> dict[str, object]:
        """Accept an invitation by setting a first password.

        Public, because the invited person has no session yet. The emailed code
        is the authorisation, and the link alone is not enough -- both halves of
        the message are needed.
        """

        _verify_browser_origin(request)
        try:
            validate_new_password(payload.password)
        except AccountError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        verified = _consume_code(payload.challenge_id, payload.code, PURPOSE_INVITE, request)
        account = service.db.find_account(verified.account_id)
        if account is None or account["status"] == STATUS_DISABLED:
            raise HTTPException(status_code=401, detail="invalid credentials")

        service.db.update_account(
            verified.account_id,
            password_hash=hash_password(payload.password),
            password_changed_at=utc_now_naive().isoformat(),
            status=STATUS_ACTIVE,
            # Accepting the invitation proves the address receives mail, which is
            # exactly what verifying it means.
            email_verified_at=utc_now_naive().isoformat(),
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
        )
        _set_session_cookie(response, cookie_value)
        refreshed = service.db.find_account(verified.account_id)
        return {"ok": True, "role": str(refreshed["role"]), "account": serialize_account(refreshed)}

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

    @app.get("/api/admin/security/sessions")
    def admin_sessions(
        auth: AuthContext = Depends(admin_auth),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        session_status: str = Query(
            default="active", alias="status", pattern="^(all|active|revoked|expired)$"
        ),
        account_id: str | None = Query(default=None),
        date_from: str | None = Query(default=None),
        date_to: str | None = Query(default=None),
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

    @app.post("/api/admin/security/sessions/{session_id}/revoke")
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

    @app.api_route("/api/images/{image_id}", methods=["GET", "HEAD"])
    def public_image(request: Request, image_id: int) -> Response:
        """Cover bytes, addressed by id.

        Public and unauthenticated on purpose: the cover is already part of every
        published post. Cached hard because the id addresses immutable content --
        a regenerated cover is different bytes and therefore a different id, so
        nothing under a given URL ever changes.

        HEAD is listed explicitly. `@app.get` on this stack answers HEAD with
        405, and Telegram's `sendPhoto` by URL has been seen to probe HEAD
        before GET -- that 405 surfaces in the cabinet as
        `failed to get HTTP URL content` even when GET of the same id is 200.
        """

        row = service.db.load_image(image_id)
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="image not found")
        payload = row["bytes"]
        headers = {
            "Cache-Control": "public, max-age=31536000, immutable",
            "ETag": f'"{row["sha256"]}"',
            "Content-Length": str(len(payload)),
        }
        body = b"" if request.method == "HEAD" else payload
        return Response(
            content=body,
            media_type=row["media_type"],
            headers=headers,
        )

    @app.get("/api/public/posts/latest")
    def public_post_latest() -> dict[str, object]:
        row = service.db.conn.execute(
            """
            SELECT p.id, p.draft_id, p.post_date, p.body_ru, p.body_en, p.image_url,
                   p.source_links_json,
                   p.created_at, p.visibility, d.metadata_json AS draft_metadata_json
            FROM published_posts p
            LEFT JOIN post_drafts d ON d.draft_id = p.draft_id
            WHERE p.visibility = 'public'
            ORDER BY p.post_date DESC, p.id DESC
            LIMIT 1
            """
        ).fetchone()
        if row is None:
            return {"item": None}
        return {"item": serialize_post(row)}

    @app.get("/api/public/posts/{post_id}")
    def public_post_by_id(post_id: int) -> dict[str, object]:
        row = service.db.conn.execute(
            """
            SELECT p.id, p.draft_id, p.post_date, p.body_ru, p.body_en, p.image_url,
                   p.source_links_json,
                   p.created_at, p.visibility, d.metadata_json AS draft_metadata_json
            FROM published_posts p
            LEFT JOIN post_drafts d ON d.draft_id = p.draft_id
            WHERE p.id = ? AND p.visibility = 'public'
            """,
            (post_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="post not found")
        return {"item": serialize_post(row)}

    def serialize_digest(row: object) -> dict[str, object]:
        row_keys = set(row.keys())  # type: ignore[attr-defined]
        metadata = parse_metadata(
            row["metadata_json"] if "metadata_json" in row_keys else None
        )
        content_provider = metadata.get("content_provider")
        image_provider = metadata.get("image_provider")
        body_en = row["body_en"] if "body_en" in row_keys else None
        # The covered week travels with the digest so a card can render it as a
        # subtitle without reloading the week it belongs to.
        window_start, window_end = digest_window_bounds(row["week_key"])
        return {
            "week_key": row["week_key"],
            "window_start": window_start,
            "window_end": window_end,
            "body_ru": row["body_ru"],
            "body_en": body_en,
            "image_url": public_cover_url(row["image_url"]),
            "source_links": parse_source_links(row["source_links_json"]),
            "published_at": row["created_at"],
            "title": digest_headline(row["body_ru"]),
            "title_ru": digest_headline(row["body_ru"]),
            "title_en": digest_headline(body_en, "en") if body_en else None,
            "public_url": f"/news/digest/{row['week_key']}",
            "content_provider": content_provider,
            "image_provider": image_provider,
            "generated_by": generated_by_label(content_provider, image_provider),
        }

    @app.get("/api/public/digest/latest")
    def public_digest_latest() -> dict[str, object]:
        row = service.db.conn.execute(
            """
            SELECT week_key, body_ru, body_en, image_url, source_links_json, created_at,
                   metadata_json
            FROM weekly_summaries
            WHERE visibility = 'public'
            ORDER BY week_key DESC
            LIMIT 1
            """
        ).fetchone()
        if row is None:
            return {"item": None}
        return {"item": serialize_digest(row)}

    @app.get("/api/public/digest/{week_key}")
    def public_digest_by_key(week_key: str) -> dict[str, object]:
        row = service.db.conn.execute(
            """
            SELECT week_key, body_ru, body_en, image_url, source_links_json, created_at,
                   metadata_json
            FROM weekly_summaries
            WHERE week_key = ? AND visibility = 'public'
            """,
            (week_key,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="digest not found")
        return {"item": serialize_digest(row)}

    def public_week_keys() -> list[str]:
        keys: set[str] = set()
        post_rows = service.db.conn.execute(
            """
            SELECT DISTINCT post_date
            FROM published_posts
            WHERE visibility = 'public'
            """
        ).fetchall()
        for row in post_rows:
            try:
                post_date = date.fromisoformat(row["post_date"])
            except (TypeError, ValueError):
                continue
            # Monday-Saturday: Saturday only ever holds a manually created post.
            if post_date.weekday() <= 5:
                keys.add(week_key_for_date(post_date).isoformat())
        digest_rows = service.db.conn.execute(
            """
            SELECT week_key
            FROM weekly_summaries
            WHERE visibility = 'public'
            """
        ).fetchall()
        for row in digest_rows:
            try:
                digest_key = date.fromisoformat(row["week_key"])
            except (TypeError, ValueError):
                continue
            if digest_key.weekday() == 6:
                keys.add(digest_key.isoformat())
        return sorted(keys)

    def load_public_week(week_key: str, *, allow_empty: bool = False) -> dict[str, object]:
        try:
            sunday = date.fromisoformat(week_key)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="week_key must use YYYY-MM-DD") from exc
        if sunday.weekday() != 6:
            raise HTTPException(status_code=422, detail="week_key must be a Sunday")
        post_dates = [item.isoformat() for item in digest_window_dates(sunday)]
        placeholders = ",".join("?" for _ in post_dates)
        rows = service.db.conn.execute(
            f"""
            SELECT p.id, p.draft_id, p.post_date, p.body_ru, p.body_en, p.image_url,
                   p.source_links_json,
                   p.created_at, p.visibility, d.metadata_json AS draft_metadata_json
            FROM published_posts p
            LEFT JOIN post_drafts d ON d.draft_id = p.draft_id
            WHERE p.post_date IN ({placeholders}) AND p.visibility = 'public'
            ORDER BY p.post_date DESC, p.id DESC
            """,
            tuple(post_dates),
        ).fetchall()
        digest = service.db.conn.execute(
            """
            SELECT week_key, body_ru, body_en, image_url, source_links_json, created_at,
                   metadata_json
            FROM weekly_summaries
            WHERE week_key = ? AND visibility = 'public'
            """,
            (week_key,),
        ).fetchone()
        is_empty = not rows and digest is None
        if is_empty and not allow_empty:
            raise HTTPException(status_code=404, detail="week has no public publications")
        available_keys = public_week_keys()
        previous_keys = [item for item in available_keys if item < week_key]
        next_keys = [item for item in available_keys if item > week_key]
        local_today = datetime.now(tz=ZoneInfo(settings.timezone)).date()
        return {
            "week_key": week_key,
            "window_start": post_dates[0],
            "window_end": week_key,
            "posts": [serialize_post(row) for row in rows],
            "digest": serialize_digest(digest) if digest is not None else None,
            "previous_week_key": previous_keys[-1] if previous_keys else None,
            "next_week_key": next_keys[0] if next_keys else None,
            "is_empty": is_empty,
            "is_current": sunday == week_key_for_date(local_today),
        }

    @app.get("/api/public/weeks/current")
    def public_week_current() -> dict[str, object]:
        local_today = datetime.now(tz=ZoneInfo(settings.timezone)).date()
        current_key = week_key_for_date(local_today).isoformat()
        available_keys = public_week_keys()
        if current_key in available_keys:
            return load_public_week(current_key)
        previous_keys = [item for item in available_keys if item < current_key]
        if previous_keys:
            return load_public_week(previous_keys[-1])
        if available_keys:
            return load_public_week(available_keys[0])
        return load_public_week(current_key, allow_empty=True)

    @app.get("/api/public/weeks/{week_key}")
    def public_week_by_key(week_key: str) -> dict[str, object]:
        return load_public_week(week_key)

    DESK_COLUMNS = """
            SELECT d.draft_id, d.state, d.body_ru, d.body_en, d.image_url, d.source_links_json,
                   d.created_at,
                   d.moderation_deadline_at, d.regenerate_attempts, d.skip_reason, d.parent_draft_id,
                   d.metadata_json, d.scheduled_post_date, d.scheduled_publish_at, p.id AS publication_id,
                   p.visibility AS publication_visibility, p.post_date AS publication_post_date
    """
    DESK_STATE_FILTER = "d.state IN ({})".format(", ".join("?" for _ in DESK_STATES))

    def parse_desk_date(value: str | None) -> str | None:
        """Validate the `date` query parameter of a desk listing.

        `None` keeps the historical whole-list behaviour; anything else must be a
        calendar day, because that is the unit the desk pages by.
        """

        if value is None:
            return None
        text = value.strip()
        if not text:
            return None
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="date must be in YYYY-MM-DD format",
            ) from exc

    def desk_today() -> str:
        """The current calendar day in the service timezone, never the browser's."""

        return local_date_from_utc(utc_now_naive().isoformat(), settings.timezone) or ""

    @app.get("/api/moderation/dates", dependencies=[Depends(moderator_auth)])
    def moderation_dates() -> dict[str, object]:
        """The desk's date index: one row per calendar day that carries material.

        It reads only state and date columns, so the sidebar can be refreshed after
        every moderation action without pulling a single post body.
        """

        rows = service.db.conn.execute(
            f"""
            SELECT {DESK_DATE_SQL} AS desk_date,
                   COUNT(*) AS total,
                   SUM(CASE WHEN d.state = 'awaiting_moderation' THEN 1 ELSE 0 END) AS awaiting,
                   SUM(CASE WHEN d.state = 'approved' THEN 1 ELSE 0 END) AS approved,
                   SUM(CASE WHEN d.state = 'published' THEN 1 ELSE 0 END) AS published,
                   SUM(CASE WHEN d.state = 'rejected' THEN 1 ELSE 0 END) AS rejected
            FROM post_drafts d
            LEFT JOIN published_posts p ON p.draft_id = d.draft_id
            WHERE {DESK_STATE_FILTER} AND {DESK_DATE_SQL} IS NOT NULL
            GROUP BY desk_date
            ORDER BY desk_date DESC
            LIMIT 730
            """,
            DESK_STATES,
        ).fetchall()
        items = []
        for row in rows:
            total = int(row["total"])
            named = (
                int(row["awaiting"]) + int(row["approved"]) + int(row["published"]) + int(row["rejected"])
            )
            items.append(
                {
                    "date": row["desk_date"],
                    "total": total,
                    "awaiting_moderation": int(row["awaiting"]),
                    "approved": int(row["approved"]),
                    "published": int(row["published"]),
                    "rejected": int(row["rejected"]),
                    "other": total - named,
                }
            )
        return {"timezone": settings.timezone, "today": desk_today(), "items": items}

    @app.get("/api/moderation/pending", dependencies=[Depends(moderator_auth)])
    def moderation_pending(
        date_filter: str | None = Query(default=None, alias="date"),
    ) -> dict[str, object]:
        desk_date = parse_desk_date(date_filter)
        # Without `date` the endpoint keeps its original contract: the newest 200 rows
        # across every day. With it the desk loads exactly one day, which also puts
        # material older than that cap back within reach.
        if desk_date is None:
            rows = service.db.conn.execute(
                f"""
                {DESK_COLUMNS}
                FROM post_drafts d
                LEFT JOIN published_posts p ON p.draft_id = d.draft_id
                WHERE {DESK_STATE_FILTER}
                ORDER BY d.created_at DESC
                LIMIT 200
                """,
                DESK_STATES,
            ).fetchall()
        else:
            rows = service.db.conn.execute(
                f"""
                {DESK_COLUMNS}
                FROM post_drafts d
                LEFT JOIN published_posts p ON p.draft_id = d.draft_id
                WHERE {DESK_STATE_FILTER} AND {DESK_DATE_SQL} = ?
                ORDER BY d.created_at DESC
                """,
                (*DESK_STATES, desk_date),
            ).fetchall()
        return {
            "date": desk_date,
            "timezone": settings.timezone,
            "items": [serialize_draft(row) for row in rows],
        }

    @app.get("/api/moderation/publications", dependencies=[Depends(moderator_auth)])
    def moderation_publications(
        date_filter: str | None = Query(default=None, alias="date"),
    ) -> dict[str, object]:
        desk_date = parse_desk_date(date_filter)
        clause = "" if desk_date is None else f"WHERE {DESK_DATE_SQL} = ?"
        params: tuple[str, ...] = () if desk_date is None else (desk_date,)
        rows = service.db.conn.execute(
            f"""
            {DESK_COLUMNS}
            FROM published_posts p
            JOIN post_drafts d ON d.draft_id = p.draft_id
            {clause}
            ORDER BY p.post_date DESC, p.id DESC
            """,
            params,
        ).fetchall()
        return {
            "date": desk_date,
            "timezone": settings.timezone,
            "items": [serialize_draft(row) for row in rows],
        }

    @app.get("/api/moderation/{draft_id}/events", dependencies=[Depends(moderator_auth)])
    def moderation_events_api(draft_id: str) -> dict[str, object]:
        rows = service.db.conn.execute(
            """
            SELECT request_id, action, actor, comment_text, created_at
            FROM moderation_events
            WHERE draft_id = ?
            ORDER BY id DESC
            LIMIT 20
            """,
            (draft_id,),
        ).fetchall()
        return {
            "items": [
                {
                    "request_id": row["request_id"],
                    "action": row["action"],
                    "actor": row["actor"],
                    "comment_text": row["comment_text"],
                    "created_at": row["created_at"],
                }
                for row in rows
            ]
        }

    @app.get("/api/moderation/{draft_id}/prompts", dependencies=[Depends(moderator_auth)])
    def moderation_prompts_api(draft_id: str) -> dict[str, object]:
        row = service.db.conn.execute(
            "SELECT draft_id, metadata_json FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="draft not found")
        return {
            "draft_id": row["draft_id"],
            "items": parse_prompt_logs(parse_metadata(row["metadata_json"])),
        }

    @app.post("/api/moderation/generate")
    def moderation_generate_now(
        payload: GenerateDraftRequest | None = None,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        request = payload or GenerateDraftRequest()
        try:
            result = service.generate_daily_draft_now(
                allow_skipped_day=request.allow_skipped_day, actor=auth.audit_actor
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        previous_draft_id = result.get("previous_draft_id") or None
        manual_day_post = result.get("manual_day_post") == "true"
        kind = "manual off-schedule draft" if manual_day_post else "daily draft"
        message = f"{kind} for {result['post_date']} is queued for moderation"
        if previous_draft_id:
            message = (
                f"new {kind} for {result['post_date']} is queued for moderation; "
                f"previous version {previous_draft_id} is superseded"
            )
        return {
            "draft_id": result["draft_id"],
            "state": result["state"],
            "post_date": result["post_date"],
            "previous_draft_id": previous_draft_id,
            "manual_day_post": manual_day_post,
            "message": message,
        }

    # Same shape as the digest state actions above, and registered the same way:
    # concrete paths in a loop, through a factory so the closure captures each
    # action rather than the last one.
    DRAFT_DECISION_ACTIONS = ("approve", "reject", "regenerate")

    def _register_draft_decision(action: str) -> None:
        @app.post(f"/api/moderation/{{draft_id}}/{action}")
        def _draft_decision_route(
            draft_id: str,
            payload: ModerationActionRequest,
            auth: AuthContext = Depends(moderator_auth),
        ) -> dict[str, object]:
            return _apply_moderation_decision(
                draft_id=draft_id, action=action, payload=payload, auth=auth
            )

        _draft_decision_route.__name__ = f"moderation_{action}"

    for _draft_action in DRAFT_DECISION_ACTIONS:
        _register_draft_decision(_draft_action)

    @app.post("/api/moderation/{draft_id}/regenerate-image")
    def moderation_regenerate_image(
        draft_id: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        request_id = payload.request_id or (
            f"web-regenerate-image-{time_ns()}"
        )
        try:
            result = service.regenerate_draft_image(
                draft_id=draft_id,
                request_id=request_id,
                actor=auth.audit_actor,
                comment_text=payload.comment_text,
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {
            "draft_id": draft_id,
            "request_id": request_id,
            "action": "regenerate_image",
            "state": result["state"],
            "image_url": public_cover_url(result["image_url"]),
            "effective_draft_id": draft_id,
            "message": "cover regenerated; the moderated text is unchanged",
        }

    @app.post("/api/moderation/{draft_id}/regenerate-translation")
    def moderation_regenerate_translation(
        draft_id: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        request_id = payload.request_id or (
            f"web-regenerate-translation-{time_ns()}"
        )
        try:
            result = service.regenerate_draft_translation(
                draft_id=draft_id,
                request_id=request_id,
                actor=auth.audit_actor,
                comment_text=payload.comment_text,
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {
            "draft_id": draft_id,
            "request_id": request_id,
            "action": "regenerate_translation",
            "state": result["state"],
            "body_en": result["body_en"],
            "effective_draft_id": draft_id,
            "message": "English edition regenerated; the Russian text is unchanged",
        }

    def cover_history_payload(owner_kind: str, owner_id: str) -> dict[str, object]:
        """Every cover generated for one material, with the prompt behind each.

        `image_url` is made absolute the same way a post's cover is: the console
        assigns it straight to `img.src`, and in production it is served from a
        different origin than the API.
        """

        items = []
        for entry in service.cover_history(owner_kind, owner_id):
            items.append({**entry, "image_url": public_cover_url(str(entry["image_url"]))})
        return {"owner_kind": owner_kind, "owner_id": owner_id, "items": items}

    @app.get("/api/moderation/{draft_id}/images", dependencies=[Depends(moderator_auth)])
    def moderation_draft_images(draft_id: str) -> dict[str, object]:
        row = service.db.conn.execute(
            "SELECT draft_id FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="draft not found")
        return cover_history_payload(IMAGE_OWNER_DRAFT, draft_id)

    @app.get(
        "/api/moderation/digests/{week_key}/images",
        dependencies=[Depends(moderator_auth)],
    )
    def moderation_digest_images(week_key: str) -> dict[str, object]:
        row = service.db.conn.execute(
            "SELECT week_key FROM weekly_summaries WHERE week_key = ?",
            (week_key,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="digest not found")
        return cover_history_payload(IMAGE_OWNER_DIGEST, week_key)

    @app.post("/api/moderation/{draft_id}/select-image")
    def moderation_select_image(
        draft_id: str,
        payload: SelectCoverRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        """Switch the post to a cover it already has.

        The cheap counterpart of `regenerate-image`: no provider is called, the
        text is untouched, and the cover being replaced stays in the history, so
        the switch is reversible in the same click it was made.
        """

        request_id = payload.request_id or f"web-select-image-{time_ns()}"
        try:
            result = service.select_draft_cover(
                draft_id=draft_id,
                image_id=payload.image_id,
                request_id=request_id,
                actor=auth.audit_actor,
                comment_text=payload.comment_text,
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {
            "draft_id": draft_id,
            "request_id": request_id,
            "action": "select_image",
            "state": result["state"],
            "image_id": payload.image_id,
            "image_url": public_cover_url(result["image_url"]),
            "effective_draft_id": draft_id,
            "message": "cover switched to an existing one; nothing was generated",
        }

    @app.post("/api/moderation/{draft_id}/edit")
    def moderation_edit_draft(
        draft_id: str,
        payload: DraftEditRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        """Save a moderator's corrections, then optionally act on them.

        Answers 200 with `review_error` / `image_error` filled in when the text was
        saved but a generation step that followed it failed. A 4xx here would say
        the whole save failed, which would be untrue and would invite the moderator
        to retype what is already stored.
        """

        request_id = payload.request_id or f"web-edit-{time_ns()}"
        try:
            result = service.edit_draft(
                draft_id=draft_id,
                request_id=request_id,
                actor=auth.audit_actor,
                body_ru=payload.body_ru,
                body_en=payload.body_en,
                text_guidance=payload.text_guidance,
                image_guidance=payload.image_guidance,
                image_prompt=payload.image_prompt,
                run_review=payload.run_review,
                rounds=payload.rounds,
                regenerate_image=payload.regenerate_image,
                comment_text=payload.comment_text,
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc

        parts: list[str] = []
        if result["body_changed"]:
            parts.append("the text was updated")
        else:
            parts.append("the text is unchanged")
        review = result.get("review")
        if isinstance(review, dict):
            parts.append(
                f"editorial review ran {review.get('rounds')} round(s), "
                f"verdict {review.get('verdict') or 'n/a'}"
            )
        if result["review_error"]:
            parts.append(f"the review did not run: {result['review_error']}")
        if result["translation_error"]:
            parts.append(f"the English edition is behind: {result['translation_error']}")
        if result["image_error"]:
            parts.append(f"the cover was not regenerated: {result['image_error']}")
        failed = bool(
            result["review_error"] or result["translation_error"] or result["image_error"]
        )
        return {
            **result,
            "request_id": request_id,
            "action": "edit",
            "image_url": public_cover_url(str(result["image_url"])) or "",
            "effective_draft_id": draft_id,
            "ok": not failed,
            "message": "; ".join(parts),
        }

    @app.post("/api/moderation/{draft_id}/review")
    def moderation_review_again(
        draft_id: str,
        payload: ReviewAgainRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        request_id = payload.request_id or f"web-review-{time_ns()}"
        try:
            result = service.review_draft_again(
                draft_id=draft_id,
                request_id=request_id,
                actor=auth.audit_actor,
                rounds=payload.rounds,
                comment_text=payload.comment_text,
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        if result["body_changed"]:
            message = (
                f"editorial review ran {result['rounds']} round(s); the Russian text was revised"
            )
        else:
            message = (
                f"editorial review ran {result['rounds']} round(s); the editor left the text as it was"
            )
        if result["translation_error"]:
            message = f"{message}. The English edition is now behind: {result['translation_error']}"
        return {
            "draft_id": draft_id,
            "request_id": request_id,
            "action": "review",
            "state": result["state"],
            "rounds": result["rounds"],
            "verdict": result["verdict"],
            "ready": result["ready"],
            "fact_check_ran": result["fact_check_ran"],
            "revisions_applied": result["revisions_applied"],
            "body_changed": result["body_changed"],
            "translation_error": result["translation_error"],
            "body_ru": result["body_ru"],
            "effective_draft_id": draft_id,
            "message": message,
        }

    @app.post("/api/moderation/{draft_id}/reopen")
    def moderation_reopen(
        draft_id: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        return _apply_moderation_decision(draft_id=draft_id, action="reopen", payload=payload, auth=auth)

    @app.post("/api/moderation/{draft_id}/publish")
    def moderation_publish_now(
        draft_id: str,
        payload: PublishNowRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        current = service.db.conn.execute(
            "SELECT state, scheduled_post_date FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if current is None:
            raise HTTPException(status_code=404, detail="draft not found")
        current_state = service.normalize_state(current["state"])
        if current_state == "published":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="publication is already in status 'published'",
            )
        post_date = payload.post_date or current["scheduled_post_date"] or date.today().isoformat()
        try:
            # A publication may still have to buy a cover or a translation; the
            # spend ledger names the person who pressed the button, not "unknown".
            state = service.publish_if_approved(draft_id, post_date, actor=auth.audit_actor)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if state != "published":
            raise HTTPException(
                status_code=400,
                detail=f"cannot publish from state '{state}'; approve the draft first",
            )
        return {"draft_id": draft_id, "state": state, "post_date": post_date}

    @app.post("/api/moderation/{draft_id}/schedule")
    def moderation_schedule(
        draft_id: str,
        payload: SchedulePublicationRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        """Arm a manual publication moment instead of waiting for `PUBLISH_TIME`."""
        request_id = payload.request_id or f"web-schedule-{time_ns()}"
        try:
            result = service.schedule_publication(
                draft_id=draft_id,
                publish_at=payload.publish_at,
                request_id=request_id,
                actor=auth.audit_actor,
                comment_text=payload.comment_text,
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {
            "draft_id": draft_id,
            "request_id": request_id,
            "action": "schedule",
            "effective_draft_id": draft_id,
            **result,
            "message": (
                f"publication scheduled for {result['scheduled_publish_at_local']} "
                f"({result['timezone']})"
            ),
        }

    @app.post("/api/moderation/{draft_id}/unschedule")
    def moderation_unschedule(
        draft_id: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        """Disarm the manual publication moment; the post stays approved."""
        request_id = payload.request_id or f"web-unschedule-{time_ns()}"
        try:
            result = service.cancel_scheduled_publication(
                draft_id=draft_id,
                request_id=request_id,
                actor=auth.audit_actor,
                comment_text=payload.comment_text,
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {
            "draft_id": draft_id,
            "request_id": request_id,
            "action": "unschedule",
            "effective_draft_id": draft_id,
            **result,
            "message": "scheduled publication cancelled; the post stays approved",
        }

    @app.post("/api/moderation/{draft_id}/unpublish")
    def moderation_unpublish(
        draft_id: str,
        payload: UnpublishRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        request_id = payload.request_id or f"web-unpublish-{time_ns()}"
        try:
            state = service.unpublish(draft_id=draft_id, request_id=request_id, actor=auth.audit_actor)
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(
                status_code=moderation_error_status(detail),
                detail=detail,
            ) from exc
        return {
            "draft_id": draft_id,
            "request_id": request_id,
            "action": "unpublish",
            "state": state,
            "effective_draft_id": draft_id,
        }

    @app.post("/api/moderation/{draft_id}/hide")
    def moderation_hide(
        draft_id: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        request_id = payload.request_id or f"web-hide-{time_ns()}"
        try:
            visibility = service.hide(draft_id=draft_id, request_id=request_id, actor=auth.audit_actor)
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {"draft_id": draft_id, "request_id": request_id, "action": "hide", "visibility": visibility}

    @app.post("/api/moderation/{draft_id}/restore")
    def moderation_restore(
        draft_id: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        request_id = payload.request_id or f"web-restore-{time_ns()}"
        try:
            visibility = service.restore(draft_id=draft_id, request_id=request_id, actor=auth.audit_actor)
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {"draft_id": draft_id, "request_id": request_id, "action": "restore", "visibility": visibility}

    def moderation_week_keys(limit: int = 20) -> list[str]:
        """Weeks a moderator can work with: any public post week plus stored digests."""
        keys: set[str] = set()
        for row in service.db.conn.execute(
            "SELECT DISTINCT post_date FROM published_posts WHERE visibility = 'public'"
        ).fetchall():
            try:
                post_date = date.fromisoformat(row["post_date"])
            except (TypeError, ValueError):
                continue
            if post_date.weekday() <= 5:
                keys.add(week_key_for_date(post_date).isoformat())
        for row in service.db.conn.execute("SELECT week_key FROM weekly_summaries").fetchall():
            try:
                digest_key = date.fromisoformat(row["week_key"])
            except (TypeError, ValueError):
                continue
            if digest_key.weekday() == 6:
                keys.add(digest_key.isoformat())
        return sorted(keys, reverse=True)[:limit]

    def serialize_moderation_digest(week_key: str) -> dict[str, object]:
        sunday = date.fromisoformat(week_key)
        window = [item.isoformat() for item in digest_window_dates(sunday)]
        placeholders = ",".join("?" for _ in window)
        post_rows = service.db.conn.execute(
            f"""
            SELECT post_date
            FROM published_posts
            WHERE post_date IN ({placeholders}) AND visibility = 'public'
            ORDER BY post_date
            """,
            tuple(window),
        ).fetchall()
        digest = service.db.conn.execute(
            """
            SELECT week_key, state, body_ru, body_en, image_url, source_links_json, created_at,
                   visibility, metadata_json
            FROM weekly_summaries
            WHERE week_key = ?
            """,
            (week_key,),
        ).fetchone()
        metadata = parse_metadata(digest["metadata_json"]) if digest is not None else {}
        digest_body_ru = digest["body_ru"] if digest is not None else None
        digest_body_en = digest["body_en"] if digest is not None else None
        actions: list[str] = []
        if post_rows:
            actions.append("regenerate")
        if digest is not None:
            actions = list(
                service.actions_for_publication(
                    digest["state"],
                    digest["visibility"],
                )
            )
        return {
            "week_key": week_key,
            "window_start": window[0],
            "window_end": week_key,
            "title": digest_headline(digest_body_ru),
            "title_ru": digest_headline(digest_body_ru),
            "title_en": digest_headline(digest_body_en, "en") if digest_body_en else None,
            "body_ru": digest_body_ru,
            "body_en": digest_body_en,
            "image_url": public_cover_url(digest["image_url"]) if digest is not None else None,
            "content_provider": metadata.get("content_provider"),
            "image_provider": metadata.get("image_provider"),
            "translation_provider": metadata.get("translation_provider"),
            "generated_by": generated_by_label(
                metadata.get("content_provider"), metadata.get("image_provider")
            ),
            "image_prompt": metadata.get("image_prompt"),
            "image_prompt_source": metadata.get("image_prompt_source"),
            "text_guidance": metadata.get("moderator_text_guidance"),
            "image_guidance": metadata.get("moderator_image_guidance"),
            "image_prompt_override": metadata.get("moderator_image_prompt"),
            "manual_edit_at": metadata.get("manual_edit_at"),
            "manual_edit_by": metadata.get("manual_edit_by"),
            "manual_edit_count": metadata.get("manual_edit_count"),
            "image_generation_error": metadata.get("image_generation_error"),
            # Set when the cover was borrowed from a post of the week because
            # the image provider failed during the build; the console says so
            # and offers the cover regeneration.
            "image_fallback": metadata.get("image_fallback"),
            "image_inherited_from": metadata.get("image_inherited_from"),
            "content_generation_error": metadata.get("content_generation_error"),
            "translation_error": metadata.get("translation_error"),
            "source_links": parse_source_links(
                digest["source_links_json"] if digest is not None else None
            ),
            "prompt_logs": parse_prompt_logs(metadata),
            "editorial_review": parse_editorial_review(metadata),
            "state": digest["state"] if digest is not None else None,
            "visibility": digest["visibility"] if digest is not None else None,
            "created_at": digest["created_at"] if digest is not None else None,
            "post_dates": [row["post_date"] for row in post_rows],
            "post_count": len(post_rows),
            "allowed_actions": actions,
        }

    @app.get("/api/moderation/digests", dependencies=[Depends(moderator_auth)])
    def moderation_digests() -> dict[str, object]:
        return {"items": [serialize_moderation_digest(key) for key in moderation_week_keys()]}

    def _digest_action_response(
        week_key: str,
        action: str,
        payload: ModerationActionRequest,
        auth: AuthContext,
    ) -> dict[str, object]:
        request_id = payload.request_id or f"web-digest-{action}-{time_ns()}"
        try:
            if action in {"approve", "reject", "reopen"}:
                service.moderate_weekly_digest(
                    week_key=week_key,
                    request_id=request_id,
                    action=action,
                    actor=auth.audit_actor,
                    comment_text=payload.comment_text,
                )
            elif action == "publish":
                service.publish_weekly_digest(week_key, request_id, auth.audit_actor)
            elif action == "unpublish":
                service.unpublish_weekly_digest(week_key, request_id, auth.audit_actor)
            elif action == "hide":
                service.hide_weekly_digest(week_key, request_id, auth.audit_actor)
            elif action == "restore":
                service.restore_weekly_digest(week_key, request_id, auth.audit_actor)
            else:
                raise ValueError("unsupported action")
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {
            "request_id": request_id,
            "action": action,
            "message": f"digest action '{action}' completed",
            "item": serialize_moderation_digest(week_key),
        }

    # Seven routes that differ only by the action they name. Registering concrete
    # paths in a loop keeps the URL set and the OpenAPI schema byte-identical --
    # a single `{action}` path parameter would have turned an unknown action from
    # a 404 into a 400, and would sit next to the literal siblings under
    # `/api/moderation/` where shadowing is a real hazard.
    DIGEST_STATE_ACTIONS = ("approve", "publish", "reject", "unpublish", "hide", "restore", "reopen")

    def _register_digest_state_action(action: str) -> None:
        # A factory, not a bare loop body: Python binds a closed-over loop
        # variable late, so every route would otherwise answer for the last action.
        @app.post(f"/api/moderation/digests/{{week_key}}/{action}")
        def _digest_state_route(
            week_key: str,
            payload: ModerationActionRequest,
            auth: AuthContext = Depends(moderator_auth),
        ) -> dict[str, object]:
            return _digest_action_response(week_key, action, payload, auth)

        _digest_state_route.__name__ = f"moderation_digest_{action.replace('-', '_')}"

    for _digest_action in DIGEST_STATE_ACTIONS:
        _register_digest_state_action(_digest_action)

    # Three rebuild routes with one shape. Only the service call, the audit action
    # and the message ever differed; the request-id prefix follows the URL suffix.
    # `message` stays a callable so the plain rebuild can name the week.
    DIGEST_REBUILDS: tuple[tuple[str, str, str, Callable[[str], str]], ...] = (
        (
            "regenerate",
            "regenerate_weekly_digest",
            "regenerate_digest",
            lambda week: f"digest for week {week} was rebuilt from the week's public posts",
        ),
        (
            "regenerate-image",
            "regenerate_weekly_digest_image",
            "regenerate_digest_image",
            lambda _week: "digest cover regenerated; the digest text is unchanged",
        ),
        (
            "regenerate-translation",
            "regenerate_weekly_digest_translation",
            "regenerate_digest_translation",
            lambda _week: "English digest edition regenerated; the Russian text is unchanged",
        ),
    )

    def _register_digest_rebuild(
        suffix: str, method: str, action: str, message: Callable[[str], str]
    ) -> None:
        @app.post(f"/api/moderation/digests/{{week_key}}/{suffix}")
        def _digest_rebuild_route(
            week_key: str,
            payload: ModerationActionRequest,
            auth: AuthContext = Depends(moderator_auth),
        ) -> dict[str, object]:
            request_id = payload.request_id or f"web-digest-{suffix}-{time_ns()}"
            try:
                result = getattr(service, method)(
                    week_key=week_key,
                    request_id=request_id,
                    actor=auth.audit_actor,
                    comment_text=payload.comment_text,
                )
            except ValueError as exc:
                detail = str(exc)
                raise HTTPException(
                    status_code=moderation_error_status(detail), detail=detail
                ) from exc
            return {
                "request_id": request_id,
                "action": action,
                "message": message(week_key),
                "item": serialize_moderation_digest(result["week_key"]),
            }

        _digest_rebuild_route.__name__ = f"moderation_digest_{suffix.replace('-', '_')}"

    for _suffix, _method, _action, _message in DIGEST_REBUILDS:
        _register_digest_rebuild(_suffix, _method, _action, _message)

    def serialize_provider_settings(payload: dict[str, object]) -> dict[str, object]:
        """Add display labels so the console can render the choices as they appear in posts."""
        content_provider = str(payload["effective_content_provider"])
        image_provider = str(payload["effective_image_provider"])

        def option_model(value: str, effective: str) -> str:
            # The model id the next call to this network will name under the
            # active preset. `auto` resolves to the network the configuration
            # picks, so its row names that network's model; `local` has none.
            target = effective if value == "auto" else value
            return service.generator.active_model(target) if target != "local" else ""

        def with_labels(options: object, effective: str) -> list[dict[str, object]]:
            items = options if isinstance(options, list) else []
            return [
                {
                    "value": item["value"],
                    "label": provider_label(item["value"]),
                    "available": item["available"],
                    "model": option_model(str(item["value"]), effective),
                }
                for item in items
                if isinstance(item, dict)
            ]

        active = service.generator.active_preset()
        return {
            **payload,
            "content_options": with_labels(payload.get("content_options"), content_provider),
            "image_options": with_labels(payload.get("image_options"), image_provider),
            "generated_by": generated_by_label(content_provider, image_provider),
            # Additive: the request contract of this endpoint is unchanged, and
            # the desk card uses this only to name the preset in its hint.
            "active_preset": {"id": active.id, "name": active.name},
            "active_content_model": service.generator.active_model(content_provider),
            "active_image_model": service.generator.active_model(image_provider),
        }

    @app.get("/api/moderation/schedule", dependencies=[Depends(moderator_auth)])
    def moderation_publication_schedule() -> dict[str, object]:
        return service.publication_schedule()

    @app.post("/api/moderation/schedule")
    def moderation_schedule_update(
        payload: PublicationScheduleRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        try:
            result = service.update_publish_time(payload.publish_time, actor=auth.audit_actor)
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {"message": "publication time updated", **result}

    @app.post("/api/moderation/schedule/reset")
    def moderation_schedule_reset(
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        result = service.reset_publish_time(actor=auth.audit_actor)
        return {"message": "publication time restored from the configuration", **result}

    @app.get("/api/moderation/quota", dependencies=[Depends(moderator_auth)])
    def moderation_quota() -> dict[str, object]:
        return service.language_quota()

    @app.post("/api/moderation/quota")
    def moderation_quota_update(
        payload: LanguageQuotaRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        try:
            result = service.update_language_quota(payload.ru_percent, actor=auth.audit_actor)
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {"message": "language quota updated", **result}

    @app.post("/api/moderation/quota/reset")
    def moderation_quota_reset(
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        result = service.reset_language_quota(actor=auth.audit_actor)
        return {"message": "language quota restored from the configuration", **result}

    @app.get("/api/moderation/providers", dependencies=[Depends(moderator_auth)])
    def moderation_providers() -> dict[str, object]:
        return serialize_provider_settings(service.provider_settings())

    @app.post("/api/moderation/providers")
    def moderation_providers_update(
        payload: ProviderSettingsRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        if payload.content_provider is None and payload.image_provider is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="content_provider or image_provider must be provided",
            )
        try:
            result = service.update_provider_settings(
                content_provider=payload.content_provider,
                image_provider=payload.image_provider,
                actor=auth.audit_actor,
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {
            "message": "generation providers updated",
            **serialize_provider_settings(result),
        }

    @app.get("/api/moderation/generation/profile", dependencies=[Depends(moderator_auth)])
    def moderation_generation_profile() -> dict[str, object]:
        return service.generation_profile()

    @app.post("/api/moderation/generation/profile")
    def moderation_generation_profile_update(
        payload: GenerationProfileRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        try:
            result = service.update_generation_profile(
                payload.model_dump(),
                actor=auth.audit_actor,
            )
        except ValueError as exc:
            # Every rejection from `validate_profile_payload()` is a fault in the
            # submitted document, and its message is written to be shown as-is.
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc
        return {"message": "generation profile updated", **result}

    @app.post("/api/moderation/generation/profile/activate")
    def moderation_generation_profile_activate(
        payload: ActivatePresetRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        try:
            result = service.activate_generation_preset(
                payload.preset_id,
                actor=auth.audit_actor,
            )
        except ValueError as exc:
            detail = str(exc)
            # A missing key is a state conflict the moderator can fix elsewhere;
            # anything else from here is a fault in the submitted preset id.
            status_code = (
                moderation_error_status(detail)
                if detail.endswith("has no API key configured")
                else status.HTTP_422_UNPROCESSABLE_CONTENT
            )
            raise HTTPException(status_code=status_code, detail=detail) from exc
        return {"message": "generation preset activated", **result}

    @app.post("/api/moderation/generation/profile/reset")
    def moderation_generation_profile_reset(
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        return {
            "message": "generation profile reset to configuration defaults",
            **service.reset_generation_profile(actor=auth.audit_actor),
        }

    @app.post("/api/moderation/generation/models/refresh", dependencies=[Depends(moderator_auth)])
    def moderation_generation_models_refresh() -> dict[str, object]:
        """Ask each provider what it serves right now. Persists nothing.

        Answers 200 even when a provider fails: a per-provider error map is more
        use than an all-or-nothing status, because one unreachable network is no
        reason to hide the other's models.
        """
        catalogue, errors = merged_catalogue(settings, service.generator)
        return {
            "message": "model catalogue refreshed",
            "model_options": catalogue,
            "errors": errors,
        }

    # --- Spend ---------------------------------------------------------------
    #
    # Money is the owner's data. Both gates below are named-account gates: the
    # shared operations token, which passes `moderator_auth` everywhere else,
    # cannot read a budget or trigger a repricing. A moderator sees only the
    # calls they started by hand; the filter comes from the session, and the
    # `actor` query parameter is honoured for administrators alone.

    def _usage_actor_filter(auth: AuthContext, requested: str | None) -> str | None:
        if has_permission(auth.role, ROLE_ADMIN):
            return (requested or "").strip() or None
        return auth.audit_actor

    def _usage_anchor(value: str | None) -> date:
        text = (value or "").strip()
        if not text:
            return date.fromisoformat(desk_today())
        try:
            anchor = date.fromisoformat(text)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="anchor must be in YYYY-MM-DD format",
            ) from exc
        today = date.fromisoformat(desk_today())
        if anchor < USAGE_EARLIEST_DAY or anchor > today + timedelta(days=1):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"anchor must be between {USAGE_EARLIEST_DAY.isoformat()} and tomorrow",
            )
        return anchor

    @app.get("/api/moderation/usage/overview")
    def moderation_usage_overview(
        auth: AuthContext = Depends(moderator_account_auth),
    ) -> dict[str, object]:
        with service.db.lock:
            return usage_reports.overview(
                service.db,
                date.fromisoformat(desk_today()),
                _usage_actor_filter(auth, None),
            )

    def _usage_range_bounds(from_at: str, to_at: str) -> tuple[datetime, datetime]:
        """Local `from` / `to` fields as naive-UTC bounds; the defaults are the last 30 days."""

        now_utc = utc_now_naive()
        try:
            end = parse_local_datetime(to_at, settings.timezone) if to_at.strip() else now_utc + timedelta(minutes=1)
            start = (
                parse_local_datetime(from_at, settings.timezone)
                if from_at.strip()
                else end - timedelta(days=30)
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="from and to must be local moments in YYYY-MM-DDTHH:MM format",
            ) from exc
        if to_at.strip() and len(to_at.strip()) == 10:
            # A bare date means the whole of that day.
            end = end + timedelta(days=1)
        earliest = datetime.combine(USAGE_EARLIEST_DAY, datetime.min.time())
        if start < earliest or end > now_utc + timedelta(days=1) or end <= start:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"the range must run forward, from {USAGE_EARLIEST_DAY.isoformat()} at the earliest to tomorrow",
            )
        return start, end

    def _usage_bucket(bucket: str) -> str:
        if bucket and bucket not in usage_reports.SERIES_BUCKETS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="bucket must be one of hour, day, month, year",
            )
        return bucket

    def _usage_points_within_limit(start: datetime, end: datetime, bucket: str) -> None:
        if usage_reports.series_points(start, end, bucket, settings.timezone) > usage_reports.SERIES_MAX_POINTS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"too many points: at most {usage_reports.SERIES_MAX_POINTS} buckets per chart",
            )

    @app.get("/api/moderation/usage/summary")
    def moderation_usage_summary(
        granularity: str = Query(default=""),
        anchor: str | None = Query(default=None, max_length=10),
        from_at: str = Query(default="", alias="from", max_length=19),
        to_at: str = Query(default="", alias="to", max_length=19),
        bucket: str = Query(default=""),
        actor: str | None = Query(default=None, max_length=128),
        auth: AuthContext = Depends(moderator_account_auth),
    ) -> dict[str, object]:
        """The tab's summary for one range: totals, chart buckets, breakdowns, unpriced reasons.

        The range is either a calendar period (`granularity` + `anchor`: a tile
        or an arrow; the current period ends now) or the chart's own `from` /
        `to` fields (local moments, `YYYY-MM-DDTHH:MM` or dates). `bucket`
        picks the breakdown -- hour, day, month or year -- and defaults per
        period: a day by the hour, a week or a month by the day, a year by the
        month. The response names the resolved range, so the fields can show it.
        """

        bucket = _usage_bucket(bucket)
        now_utc = utc_now_naive()
        today = date.fromisoformat(desk_today())
        if from_at.strip() or to_at.strip():
            if granularity:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="pass either granularity and anchor or from and to, not both",
                )
            start, end = _usage_range_bounds(from_at, to_at)
            spend_range = usage_reports.range_between(
                start, end, bucket=bucket or "day", timezone=settings.timezone, now_utc=now_utc,
            )
        else:
            granularity = granularity or "month"
            if granularity not in usage_reports.GRANULARITIES:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="granularity must be one of day, week, month, year",
                )
            period = usage_reports.period_for(granularity, _usage_anchor(anchor))
            with service.db.lock:
                since = service.db.usage_tracking_since()
            spend_range = usage_reports.range_for_period(
                period, bucket=bucket or None, timezone=settings.timezone,
                now_utc=now_utc, today=today, since=since,
            )
        _usage_points_within_limit(spend_range.from_utc, spend_range.to_utc, spend_range.bucket)
        is_admin = has_permission(auth.role, ROLE_ADMIN)
        with service.db.lock:
            return usage_reports.summary(
                service.db,
                spend_range,
                actor=_usage_actor_filter(auth, actor),
                timezone=settings.timezone,
                include_actors=is_admin and not (actor or "").strip(),
            )

    @app.get("/api/moderation/usage/series")
    def moderation_usage_series(
        bucket: str = Query(default="day"),
        from_at: str = Query(default="", alias="from", max_length=19),
        to_at: str = Query(default="", alias="to", max_length=19),
        actor: str | None = Query(default=None, max_length=128),
        auth: AuthContext = Depends(moderator_account_auth),
    ) -> dict[str, object]:
        """Spend over time alone, in local hours, days, months or years.

        The same buckets the summary carries in `by_period`, for a caller that
        wants only the chart. `from`/`to` are local wall-clock moments
        (`YYYY-MM-DDTHH:MM`) or dates; the defaults are the last 30 days. The
        number of buckets is capped before any query runs, so an hourly year is
        a 422, not a stall.
        """

        bucket = _usage_bucket(bucket) or "day"
        start, end = _usage_range_bounds(from_at, to_at)
        _usage_points_within_limit(start, end, bucket)
        with service.db.lock:
            return usage_reports.series(
                service.db, start, end, bucket,
                actor=_usage_actor_filter(auth, actor),
                timezone=settings.timezone,
            )

    @app.get("/api/moderation/usage/rates", dependencies=[Depends(moderator_account_auth)])
    def moderation_usage_rates() -> dict[str, object]:
        configured = {
            "deepseek": settings.deepseek_model,
            "gigachat": settings.gigachat_model,
            "yandexart": settings.yandex_art_model,
        }
        with service.db.lock:
            rates = service.db.list_usage_rates()
            return {
                "rates": usage_reports.rates_payload(rates),
                "models": usage_reports.model_choices(service.db, rates, configured),
                "checks": usage_rate_sync.freshness(service.db, settings),
                "sync_hours": settings.usage_rates_sync_hours,
                "stale_hours": settings.usage_rates_stale_hours,
            }

    @app.post("/api/moderation/usage/rates")
    def moderation_usage_rate_add(
        payload: UsageRateRequest,
        request: Request,
        auth: AuthContext = Depends(admin_auth),
    ) -> dict[str, object]:
        try:
            result = service.add_usage_rate(payload.model_dump(), actor=auth.audit_actor)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
        rate = result["rate"]
        record_event(
            service.db,
            EVENT_USAGE_RATE_ADDED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
            payload={
                "provider": rate.provider, "model": rate.model, "unit": rate.unit, "window": rate.window,
                "currency": rate.currency, "price_micros": rate.price_micros,
                "effective_from": rate.effective_from, "repriced": result["repriced"],
            },
        )
        return {
            "message": "rate added",
            "rate_id": result["rate_id"],
            "repriced": result["repriced"],
            "superseded_from": result["superseded_from"],
        }

    @app.post("/api/moderation/usage/rates/sync")
    def moderation_usage_rates_sync(
        request: Request,
        auth: AuthContext = Depends(admin_auth),
    ) -> dict[str, object]:
        checks = service.sync_usage_rates(actor=auth.audit_actor)
        record_event(
            service.db,
            EVENT_USAGE_RATES_CHECKED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
            payload={check.provider: check.status for check in checks},
        )
        with service.db.lock:
            freshness = usage_rate_sync.freshness(service.db, settings)
        return {
            "message": "price list checked",
            "checks": [
                {"provider": c.provider, "status": c.status, "detail": c.detail,
                 "rates_found": c.rates_found, "rates_added": c.rates_added}
                for c in checks
            ],
            "freshness": freshness,
        }

    @app.post("/api/moderation/usage/reprice")
    def moderation_usage_reprice(
        payload: UsageRepriceRequest,
        request: Request,
        auth: AuthContext = Depends(admin_auth),
    ) -> dict[str, object]:
        from_day = _usage_anchor(payload.from_day)
        to_day = _usage_anchor(payload.to_day)
        if to_day < from_day or (to_day - from_day).days > 366:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="the range must run forward and cover at most a year",
            )
        with service.db.lock:
            changed = service.db.reprice_usage(from_day.isoformat(), to_day.isoformat())
        record_event(
            service.db,
            EVENT_USAGE_REPRICED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            session_id=auth.session_id,
            ip=_client_ip(request),
            user_agent=_user_agent(request),
            payload={"from": from_day.isoformat(), "to": to_day.isoformat(), "changed": changed},
        )
        return {"message": "usage repriced", "changed": changed}

    @app.get("/api/moderation/topics", dependencies=[Depends(moderator_auth)])
    def moderation_topics() -> dict[str, object]:
        return service.topic_plan()

    @app.post("/api/moderation/topics")
    def moderation_topics_update(
        payload: TopicPlanRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        try:
            result = service.update_topic_plan(
                payload.model_dump(),
                actor=auth.audit_actor,
            )
        except ValueError as exc:
            # Every rejection from `validate_plan_payload()` is a fault in the
            # submitted plan, and its message is written to be shown as-is.
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc
        return {"message": "topic plan updated", **result}

    @app.post("/api/moderation/topics/reset", dependencies=[Depends(moderator_auth)])
    def moderation_topics_reset(
    ) -> dict[str, object]:
        return {
            "message": "topic plan reset to configuration defaults",
            **service.reset_topic_plan(),
        }

    @app.post("/api/moderation/digests/{week_key}/select-image")
    def moderation_digest_select_image(
        week_key: str,
        payload: SelectCoverRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        """Switch the digest to a cover it already has."""

        request_id = payload.request_id or f"web-digest-select-image-{time_ns()}"
        try:
            result = service.select_digest_cover(
                week_key=week_key,
                image_id=payload.image_id,
                request_id=request_id,
                actor=auth.audit_actor,
                comment_text=payload.comment_text,
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {
            "week_key": week_key,
            "request_id": request_id,
            "action": "select_image",
            "state": result["state"],
            "image_id": payload.image_id,
            "image_url": public_cover_url(result["image_url"]),
            "message": "cover switched to an existing one; nothing was generated",
            "item": serialize_moderation_digest(week_key),
        }

    @app.post("/api/moderation/digests/{week_key}/edit")
    def moderation_digest_edit(
        week_key: str,
        payload: DraftEditRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        """Save a moderator's corrections to the Sunday digest."""

        request_id = payload.request_id or f"web-digest-edit-{time_ns()}"
        try:
            result = service.edit_weekly_digest(
                week_key=week_key,
                request_id=request_id,
                actor=auth.audit_actor,
                body_ru=payload.body_ru,
                body_en=payload.body_en,
                text_guidance=payload.text_guidance,
                image_guidance=payload.image_guidance,
                image_prompt=payload.image_prompt,
                run_review=payload.run_review,
                rounds=payload.rounds,
                regenerate_image=payload.regenerate_image,
                comment_text=payload.comment_text,
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc

        parts: list[str] = []
        if result["body_changed"]:
            parts.append("the text was updated")
        else:
            parts.append("the text is unchanged")
        review = result.get("review")
        if isinstance(review, dict):
            parts.append(
                f"editorial review ran {review.get('rounds')} round(s), "
                f"verdict {review.get('verdict') or 'n/a'}"
            )
        if result["review_error"]:
            parts.append(f"the review did not run: {result['review_error']}")
        if result["translation_error"]:
            parts.append(f"the English edition is behind: {result['translation_error']}")
        if result["image_error"]:
            parts.append(f"the cover was not regenerated: {result['image_error']}")
        failed = bool(
            result["review_error"] or result["translation_error"] or result["image_error"]
        )
        return {
            **result,
            "request_id": request_id,
            "action": "edit",
            "image_url": public_cover_url(str(result["image_url"])) or "",
            "ok": not failed,
            "message": "; ".join(parts),
            "item": serialize_moderation_digest(week_key),
        }

    @app.post("/api/moderation/digests/{week_key}/review")
    def moderation_digest_review_again(
        week_key: str,
        payload: ReviewAgainRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        request_id = payload.request_id or f"web-digest-review-{time_ns()}"
        try:
            result = service.review_weekly_digest_again(
                week_key=week_key,
                request_id=request_id,
                actor=auth.audit_actor,
                rounds=payload.rounds,
                comment_text=payload.comment_text,
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        translation_error = result.get("translation_error", "")
        message = f"editorial review ran {payload.rounds} round(s) over the digest"
        if translation_error:
            message = f"{message}. The English edition is now behind: {translation_error}"
        return {
            "week_key": week_key,
            "request_id": request_id,
            "action": "review_digest",
            "rounds": payload.rounds,
            "translation_error": translation_error,
            "message": message,
            "item": serialize_moderation_digest(week_key),
        }

    @app.get("/api/pipeline/status/latest", dependencies=[Depends(moderator_auth)])
    def pipeline_status_latest() -> dict[str, object]:
        return _load_pipeline_status(run_id="latest")

    @app.get("/api/pipeline/status/{run_id}", dependencies=[Depends(moderator_auth)])
    def pipeline_status(run_id: str) -> dict[str, object]:
        # `run_id` is echoed, never used for lookup: Stage 1 keeps no persistent
        # pipeline runs, so both routes build an estimated status from the newest
        # `post_drafts` row. This is the documented contract, not an oversight --
        # see openspec/specs/stage_1/service-architecture/
        # 04-external-scenarios-and-api-contracts.md:690. Persisting runs and
        # correlation IDs is tracked as target architecture, not Stage 1 scope.
        return _load_pipeline_status(run_id=run_id)

    # Legacy API compatibility. Kept alive for callers predating `/api/...`, but
    # hidden from OpenAPI so they stop reading as part of the current contract.
    # The frontend uses `/api/...` exclusively; these have no in-repo consumer
    # beyond two tests. Retirement plan: deprecation headers next release, then
    # removal. `/ops/*` below is NOT legacy -- it is the operational contract.
    @app.get("/feed", include_in_schema=False)
    def public_feed() -> dict[str, list[dict[str, object]]]:
        rows = service.db.conn.execute(
            """
            SELECT p.id, p.draft_id, p.post_date, p.body_ru, p.body_en, p.image_url,
                   p.source_links_json,
                   p.created_at, p.visibility, d.metadata_json AS draft_metadata_json
            FROM published_posts p
            LEFT JOIN post_drafts d ON d.draft_id = p.draft_id
            WHERE p.visibility = 'public'
            ORDER BY p.post_date DESC, p.id DESC
            LIMIT 20
            """
        ).fetchall()
        return {"items": [serialize_post(row) for row in rows]}

    @app.get(
        "/moderation/drafts",
        dependencies=[Depends(moderator_auth)],
        include_in_schema=False,
    )
    def moderation_drafts(
        state: str | None = Query(default=None),
    ) -> dict[str, list[dict[str, object]]]:
        where_sql = "WHERE state = ?" if state else ""
        params: tuple[object, ...] = (state,) if state else tuple()
        rows = service.db.conn.execute(
            f"""
            SELECT draft_id, state, body_ru, body_en, image_url, source_links_json, created_at,
                   moderation_deadline_at, regenerate_attempts, skip_reason, scheduled_post_date, parent_draft_id
            FROM post_drafts
            {where_sql}
            ORDER BY created_at DESC
            LIMIT 30
            """,
            params,
        ).fetchall()
        return {
            "items": [
                {
                    "draft_id": row["draft_id"],
                    "state": row["state"],
                    "body_ru": row["body_ru"],
                    "image_url": public_cover_url(row["image_url"]),
                    "source_links": parse_source_links(row["source_links_json"]),
                    "created_at": row["created_at"],
                    "moderation_deadline_at": row["moderation_deadline_at"],
                    "regenerate_attempts": row["regenerate_attempts"],
                    "skip_reason": row["skip_reason"],
                    "scheduled_post_date": row["scheduled_post_date"],
                    "parent_draft_id": row["parent_draft_id"],
                }
                for row in rows
            ]
        }

    @app.get(
        "/moderation/events/{draft_id}",
        dependencies=[Depends(moderator_auth)],
        include_in_schema=False,
    )
    def moderation_events_legacy(draft_id: str) -> dict[str, object]:
        # The body was a byte-for-byte copy of the `/api/...` route, down to the
        # LIMIT and the key order. Delegating keeps the URL alive for anything
        # still calling it while leaving one place to change.
        return moderation_events_api(draft_id)

    @app.post("/moderation/decision", include_in_schema=False)
    def moderation_decision(payload: ModerationRequest, auth: AuthContext = Depends(moderator_auth)) -> dict[str, object]:
        try:
            result = service.moderate_with_result(
                draft_id=payload.draft_id,
                request_id=payload.request_id,
                action=payload.action,
                actor=auth.audit_actor,
                comment_text=payload.comment_text,
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {
            "draft_id": payload.draft_id,
            "state": result["state"],
            "effective_draft_id": result["effective_draft_id"],
        }

    # --- Publication surfaces ---------------------------------------------
    #
    # Two gates, on purpose. Credentials are `admin_auth`: an outbound bot token
    # is a service-wide secret whose blast radius is the channel itself, the same
    # class as an account role. Publishing to a surface is `moderator_auth`,
    # exactly like the Publish button that already exists -- deciding what goes
    # out is editorial work, holding the key to the channel is not.
    #
    # Everything that changes what a channel shows -- a version, an adaptation,
    # a publication, its cancellation or retraction -- is `moderator_account_auth`:
    # a named person, never the shared operations token. `/ops/surfaces/dispatch`
    # stays on the token: it runs the pass, it decides nothing.

    def _surface_error(exc: Exception) -> HTTPException:
        detail = str(exc)
        return HTTPException(status_code=moderation_error_status(detail), detail=detail)

    @app.get("/api/surfaces")
    def list_surfaces(auth: AuthContext = Depends(moderator_auth)) -> dict[str, object]:
        return {
            "surfaces": service.surfaces.list_accounts(),
            "kinds": [
                {
                    "kind": spec.kind,
                    "title_ru": spec.title_ru,
                    "title_en": spec.title_en,
                    "delivery": spec.delivery,
                    "body_limit": spec.body_limit,
                    "adapt_budget": spec.adapt_budget,
                    "secret_fields": [
                        {
                            "name": f.name, "label_ru": f.label_ru, "label_en": f.label_en,
                            "secret": True, "required": f.required, "placeholder": f.placeholder,
                        }
                        for f in spec.secret_fields
                    ],
                    "config_fields": [
                        {
                            "name": f.name, "label_ru": f.label_ru, "label_en": f.label_en,
                            "secret": False, "required": f.required, "placeholder": f.placeholder,
                        }
                        for f in spec.config_fields
                    ],
                }
                for spec in SURFACE_KINDS.values()
            ],
            "enabled": settings.surfaces_enabled,
            # Whether a credential can be stored at all. The form is useless
            # without it, so the console reads this instead of discovering the
            # problem when a save fails with the token already typed in.
            "storage_ready": not service.surfaces.storage_problem(),
            "storage_problem": service.surfaces.storage_problem(),
        }

    @app.post("/api/surfaces")
    def create_surface(
        payload: SurfaceAccountRequest,
        request: Request,
        auth: AuthContext = Depends(admin_auth),
    ) -> dict[str, object]:
        _verify_browser_origin(request)
        try:
            return service.surfaces.save_account(
                surface_id=None, kind=payload.kind, title=payload.title,
                enabled=payload.enabled, config=payload.config,
                secrets=payload.secrets, actor=auth.audit_actor,
            )
        except SURFACE_ERRORS as exc:
            raise _surface_error(exc) from exc

    @app.patch("/api/surfaces/{surface_id}")
    def update_surface(
        surface_id: str,
        payload: SurfaceAccountRequest,
        request: Request,
        auth: AuthContext = Depends(admin_auth),
    ) -> dict[str, object]:
        _verify_browser_origin(request)
        if service.surfaces.account(surface_id) is None:
            raise HTTPException(status_code=404, detail="surface not found")
        try:
            return service.surfaces.save_account(
                surface_id=surface_id, kind=payload.kind, title=payload.title,
                enabled=payload.enabled, config=payload.config,
                secrets=payload.secrets, actor=auth.audit_actor,
            )
        except SURFACE_ERRORS as exc:
            raise _surface_error(exc) from exc

    @app.delete("/api/surfaces/{surface_id}")
    def delete_surface(
        surface_id: str,
        request: Request,
        auth: AuthContext = Depends(admin_auth),
    ) -> dict[str, str]:
        _verify_browser_origin(request)
        try:
            service.surfaces.delete_account(surface_id, auth.audit_actor)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"surface_id": surface_id, "state": "deleted"}

    @app.post("/api/surfaces/{surface_id}/check")
    def check_surface(
        surface_id: str,
        request: Request,
        auth: AuthContext = Depends(admin_auth),
    ) -> dict[str, object]:
        _verify_browser_origin(request)
        try:
            return service.surfaces.check_account(surface_id, auth.audit_actor)
        except SURFACE_ERRORS as exc:
            raise _surface_error(exc) from exc

    @app.get("/api/moderation/{entity_key}/surfaces")
    def entity_surfaces(
        entity_key: str,
        entity_kind: str = "post",
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        try:
            return {
                "entity_kind": entity_kind,
                "entity_key": entity_key,
                "surfaces": service.surfaces.describe_all(entity_kind, entity_key),
                # The automatic adaptation of this material, if one was queued
                # since the process started: the console draws its progress
                # from `done`/`total` and polls while `status` is pending or
                # running.
                "adaptation": service.surfaces.adaptation_status(entity_kind, entity_key),
            }
        except SURFACE_ERRORS as exc:
            raise _surface_error(exc) from exc

    @app.put("/api/moderation/{entity_key}/surfaces/{surface_id}/content")
    def save_surface_content(
        entity_key: str,
        surface_id: str,
        payload: SurfaceContentRequest,
        request: Request,
        auth: AuthContext = Depends(moderator_account_auth),
    ) -> dict[str, object]:
        _verify_browser_origin(request)
        try:
            service.surfaces.ensure_own_version(surface_id)
            # An empty body is a request to inherit again, not a request to
            # publish nothing -- which is why it clears the row instead of
            # storing "".
            if not (payload.body or "").strip() and not (payload.title or "").strip():
                return service.surfaces.clear_override(
                    surface_id=surface_id, entity_kind=payload.entity_kind,
                    entity_key=entity_key,
                )
            return service.surfaces.save_override(
                surface_id=surface_id, entity_kind=payload.entity_kind, entity_key=entity_key,
                title=payload.title or None, body=payload.body or None,
                image_url=payload.image_url or None,
                adapted_by="manual", actor=auth.audit_actor,
            )
        except SURFACE_ERRORS as exc:
            raise _surface_error(exc) from exc

    @app.post("/api/moderation/{entity_key}/surfaces/{surface_id}/adapt")
    def adapt_surface_content(
        entity_key: str,
        surface_id: str,
        payload: SurfaceContentRequest,
        request: Request,
        auth: AuthContext = Depends(moderator_account_auth),
    ) -> dict[str, object]:
        _verify_browser_origin(request)
        try:
            return service.surfaces.adapt(
                surface_id=surface_id, entity_kind=payload.entity_kind,
                entity_key=entity_key, actor=auth.audit_actor,
            )
        except SURFACE_ERRORS as exc:
            raise _surface_error(exc) from exc

    @app.post("/api/moderation/{entity_key}/surfaces/{surface_id}/review")
    def review_surface_content(
        entity_key: str,
        surface_id: str,
        payload: SurfaceReviewRequest,
        request: Request,
        auth: AuthContext = Depends(moderator_account_auth),
    ) -> dict[str, object]:
        _verify_browser_origin(request)
        request_id = payload.request_id or f"web-surface-review-{time_ns()}"
        try:
            result = service.surfaces.review(
                surface_id=surface_id,
                entity_kind=payload.entity_kind,
                entity_key=entity_key,
                actor=auth.audit_actor,
                rounds=payload.rounds,
                request_id=request_id,
            )
        except SURFACE_ERRORS as exc:
            raise _surface_error(exc) from exc
        if result.get("body_changed"):
            message = (
                f"editorial review ran {result['rounds']} round(s); the version was revised"
            )
        else:
            message = (
                f"editorial review ran {result['rounds']} round(s); the editor left the text as it was"
            )
        return {
            **result,
            "request_id": request_id,
            "action": "review",
            "message": message,
        }

    @app.post("/api/moderation/{entity_key}/surfaces/publish")
    def publish_to_surfaces(
        entity_key: str,
        payload: SurfacePublishRequest,
        request: Request,
        auth: AuthContext = Depends(moderator_account_auth),
    ) -> dict[str, object]:
        """Publish or schedule on one, several, or every enabled surface.

        The single-surface button and "опубликовать везде" are the same route
        with a different `surface_ids`: one list, one moment, one transaction.
        Delivery stays per surface -- a Telegram failure must not stop a Dzen
        publication of the same post -- so the response reports each separately.
        """

        _verify_browser_origin(request)
        # A retried click is the same click: the answer already given to this
        # request id is returned instead of a second delivery.
        request_key = f"{entity_key}:{payload.request_id}" if payload.request_id else ""
        remembered = service.surfaces.recall_request(request_key)
        if remembered is not None:
            return remembered
        targets = payload.surface_ids or [
            entry["surface_id"]
            for entry in service.surfaces.describe_all(payload.entity_kind, entity_key)
        ]
        if not targets:
            raise HTTPException(status_code=400, detail="no enabled surfaces to publish to")

        moment = None
        if payload.publish_at:
            try:
                moment = parse_local_datetime(payload.publish_at, settings.timezone)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if moment <= utc_now_naive():
                raise HTTPException(status_code=400, detail="publish time must be in the future")

        try:
            if moment is not None:
                results = service.surfaces.schedule_many(
                    surface_ids=targets, entity_kind=payload.entity_kind,
                    entity_key=entity_key, publish_at=moment,
                )
            else:
                results = [
                    service.surfaces.publish_now(
                        surface_id=surface_id, entity_kind=payload.entity_kind,
                        entity_key=entity_key, actor=auth.audit_actor,
                    )
                    for surface_id in targets
                ]
        except SURFACE_ERRORS as exc:
            raise _surface_error(exc) from exc
        answer = {"entity_key": entity_key, "surfaces": results}
        service.surfaces.remember_request(request_key, answer)
        return answer

    @app.post("/api/moderation/{entity_key}/surfaces/{surface_id}/unschedule")
    def unschedule_surface(
        entity_key: str,
        surface_id: str,
        payload: SurfaceContentRequest,
        request: Request,
        auth: AuthContext = Depends(moderator_account_auth),
    ) -> dict[str, object]:
        _verify_browser_origin(request)
        try:
            return service.surfaces.unschedule(
                surface_id=surface_id, entity_kind=payload.entity_kind, entity_key=entity_key
            )
        except SURFACE_ERRORS as exc:
            raise _surface_error(exc) from exc

    @app.post("/api/moderation/{entity_key}/surfaces/{surface_id}/retract")
    def retract_surface(
        entity_key: str,
        surface_id: str,
        payload: SurfaceContentRequest,
        request: Request,
        auth: AuthContext = Depends(moderator_account_auth),
    ) -> dict[str, object]:
        _verify_browser_origin(request)
        try:
            return service.surfaces.retract(
                surface_id=surface_id, entity_kind=payload.entity_kind,
                entity_key=entity_key, actor=auth.audit_actor,
            )
        except SURFACE_ERRORS as exc:
            raise _surface_error(exc) from exc

    @app.post("/ops/surfaces/dispatch", dependencies=[Depends(moderator_auth)])
    def ops_surfaces_dispatch() -> dict[str, object]:
        """The operational counterpart of `/ops/scheduler/tick` for surfaces.

        Separate from that route because the tick is `@synchronized` and this is
        deliberately not: driving surface delivery from inside it would hold
        `db.lock` across every outbound call.
        """

        return {"dispatched": service.surfaces.dispatch_due()}

    @app.post("/ops/ingest")
    def ops_ingest(auth: AuthContext = Depends(moderator_auth)) -> dict[str, str]:
        draft = service.ingest_from_sources(actor=auth.audit_actor)
        return {"draft_id": draft.draft_id, "state": draft.state}

    @app.post("/ops/publish-approved")
    def ops_publish_approved(
        payload: PublishRequest, auth: AuthContext = Depends(moderator_auth)
    ) -> dict[str, str]:
        post_date = payload.post_date or date.today().isoformat()
        try:
            state = service.publish_if_approved(payload.draft_id, post_date, actor=auth.audit_actor)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"draft_id": payload.draft_id, "state": state, "post_date": post_date}

    @app.post("/ops/scheduler/tick", dependencies=[Depends(moderator_auth)])
    def ops_scheduler_tick() -> dict[str, str]:
        return service.run_scheduler_tick()

    return app
