from __future__ import annotations

import logging
from pathlib import Path

from fastapi import (
    FastAPI,
    Request,
    Response,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.accounts import accounts_router
from app.api.digests import router as digests_router
from app.api.discovery import router as discovery_router
from app.api.drafts import router as drafts_router
from app.api.errors import ModerationError, render_moderation_error
from app.api.feeds import router as feeds_router
from app.api.leads import leads_router
from app.api.ops import router as ops_router
from app.api.public import router as public_router
from app.api.serializers import Serializers
from app.api.settings import router as settings_router
from app.api.surfaces import router as surfaces_router
from app.api.usage import router as usage_router
from app.api.web import router as web_router
from app.config import Settings
from app.email_sender import resolve_email_sender
from app.service import AINewsService

logger = logging.getLogger(__name__)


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
            # The landing page counts down from `Retry-After` on a 429; a header
            # the browser does not expose cross-origin reads as absent, and the
            # page would always fall back to its default wait.
            expose_headers=["Retry-After"],
        )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        return response

    # Everything a router module needs is put on `app.state` and read back
    # through `app.api.deps`; the gates in `app.api.auth` read the same two
    # objects. `build_app()` itself no longer declares a route.
    # A service refusal answers `{"detail", "code"}`: the text for a log, the
    # code for the console's dictionary (`app.api.errors`).
    app.add_exception_handler(ModerationError, render_moderation_error)

    app.state.settings = settings
    app.state.service = service
    app.state.serializers = Serializers(settings, service)
    app.state.static_dir = static_dir
    app.state.web_ui_path = web_ui_path

    # Mount order is match order (Starlette matches in registration order);
    # `tests/test_auth_matrix.py` checks that no literal path is shadowed by a
    # parameterised one mounted before it.
    app.include_router(web_router)  # the document, brand assets, runtime config, health probes
    app.include_router(public_router)  # covers, latest post/digest, week pages, the legacy feed
    app.include_router(feeds_router)  # the Dzen feed and the publication pages it links to
    app.include_router(usage_router)  # the spend ledger
    app.include_router(settings_router)  # schedule, quota, providers, generation profile, topics
    # Discovery v2 (step DS-1.7): the briefs of topics, their disputes, the administrator's
    # decisions, modes and journals -- before `surfaces` and `drafts`, so no route of
    # theirs can shadow one of its literal paths.
    app.include_router(discovery_router)
    app.include_router(surfaces_router)  # publication surfaces
    app.include_router(drafts_router)  # the draft desk and pipeline status
    app.include_router(digests_router)  # the Sunday digest desk
    app.include_router(accounts_router(settings, service, email_sender))  # sign-in, 2FA, security console, admin
    app.include_router(leads_router(settings, service, email_sender))  # applications from the landing page
    app.include_router(ops_router)  # `/ops/*` and the legacy moderation routes

    return app
