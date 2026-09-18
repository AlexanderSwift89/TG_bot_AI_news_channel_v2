"""Who is making the request: the four gates and the helpers behind them.

Lifted out of `build_app()` unchanged in behaviour. The closures used to read
`settings` and `service` from the enclosing scope; here they read the same
objects from `request.app.state`, which `build_app` fills before any route is
registered (`app/api/deps.py`). Every route keeps declaring its gate with
`Depends(...)` on the route itself -- never through
`include_router(dependencies=...)`, which the gate inventory in
`tests/test_auth_matrix.py` cannot see.

The four gates, widest to narrowest:

* `account_auth` -- any signed-in account, including `guest`; refuses the
  shared operations token, which has no owner.
* `moderator_auth` -- editorial rights; accepts the operations token as an
  ownerless administrator (the break-glass path when nobody can sign in).
* `moderator_account_auth` -- editorial rights *and* a named person.
* `admin_auth` -- a named administrator.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, Request, Response, status

from app.auth_accounts import ROLE_ADMIN, ROLE_MODERATOR, has_permission
from app.auth_sessions import resolve_session
from app.config import Settings
from app.security_audit import EVENT_ACCESS_DENIED, OUTCOME_DENIED, record_event, resolve_client_ip
from app.service import AINewsService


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


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _service(request: Request) -> AINewsService:
    return request.app.state.service


def client_ip(request: Request) -> str | None:
    settings = _settings(request)
    return resolve_client_ip(
        request.client.host if request.client else None,
        request.headers.get("x-forwarded-for"),
        settings.trusted_proxy_ips,
    )


def user_agent(request: Request) -> str | None:
    agent = request.headers.get("user-agent")
    # Long enough to identify a browser, short enough that a crafted header
    # cannot be used to bulk up the journal.
    return agent[:400] if agent else None


def set_session_cookie(request: Request, response: Response, cookie_value: str) -> None:
    settings = _settings(request)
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


def authorize_via_session(request: Request) -> AuthContext | None:
    settings = _settings(request)
    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        return None
    row = resolve_session(_service(request).db, settings, token)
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


def verify_browser_origin(request: Request) -> None:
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

    settings = _settings(request)
    origin = request.headers.get("origin")
    if not origin:
        fetch_site = request.headers.get("sec-fetch-site")
        if settings.app_env == "production" and fetch_site not in {"same-origin", "same-site", "none"}:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="origin is not allowed")
        return
    request_origin = f"{request.url.scheme}://{request.url.netloc}"
    if origin == request_origin or origin in settings.cors_allow_origins:
        return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="origin is not allowed")


def deny(request: Request, auth: AuthContext | None, reason: str, detail: str) -> HTTPException:
    record_event(
        _service(request).db,
        EVENT_ACCESS_DENIED,
        OUTCOME_DENIED,
        account_id=auth.account_id if auth else None,
        auth_method=auth.auth_method if auth else None,
        session_id=auth.session_id if auth else None,
        ip=client_ip(request),
        user_agent=user_agent(request),
        reason=reason,
        payload={"path": request.url.path, "role": auth.role if auth else None},
    )
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def account_auth(request: Request, x_moderator_token: str = Header(default="")) -> AuthContext:
    """Any signed-in account, whatever its role.

    This is the widest gate, and the only one a `guest` account passes: a
    registered person with no rights yet still needs their own sessions,
    password and access request. The shared operations token is refused here
    -- it has no owner, so none of those actions could be attributed.
    """

    settings = _settings(request)
    session_auth = authorize_via_session(request)
    if session_auth is None:
        if x_moderator_token and secrets.compare_digest(x_moderator_token, settings.moderator_token):
            raise deny(request, None, "account_session_required", "a signed-in account is required")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        verify_browser_origin(request)
    return session_auth


def moderator_auth(request: Request, x_moderator_token: str = Header(default="")) -> AuthContext:
    """Editorial rights: the gate on every content route.

    A `guest` account is signed in but holds no permissions, so it is refused
    here and sees exactly what an anonymous visitor sees.
    """

    settings = _settings(request)
    session_auth = authorize_via_session(request)
    if session_auth is not None:
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            verify_browser_origin(request)
        if not has_permission(session_auth.role, ROLE_MODERATOR):
            raise deny(request, session_auth, "moderator_role_required", "moderator rights are required")
        return session_auth
    if x_moderator_token and secrets.compare_digest(x_moderator_token, settings.moderator_token):
        # The operations token is held by whoever can already reach the
        # database file over SSH, so it carries admin rights -- and it stays
        # the break-glass path when nobody can sign in.
        return AuthContext(actor="moderator_api_user", role=ROLE_ADMIN, auth_method="api_token")
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")


def moderator_account_auth(request: Request, auth: AuthContext = Depends(account_auth)) -> AuthContext:
    """A named human with editorial rights."""

    if not has_permission(auth.role, ROLE_MODERATOR):
        raise deny(request, auth, "moderator_role_required", "moderator rights are required")
    return auth


def admin_auth(request: Request, auth: AuthContext = Depends(account_auth)) -> AuthContext:
    """An administrator, and a named one.

    Built on `account_auth` rather than `moderator_auth`, so the shared
    operations token cannot reach these routes even though it carries admin
    rights elsewhere. Granting console access, changing someone's role, and
    reading the addresses in the journal all have to be attributable to a
    person; a static secret with no owner cannot be.
    """

    if not has_permission(auth.role, ROLE_ADMIN):
        raise deny(request, auth, "admin_role_required", "administrator role is required")
    return auth
