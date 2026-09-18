from __future__ import annotations

import logging
from datetime import date
from pathlib import Path
from time import time_ns

from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import auth as auth_module
from app.api.accounts import accounts_router
from app.api.auth import AuthContext
from app.api.digests import router as digests_router
from app.api.errors import moderation_error_status
from app.api.feeds import router as feeds_router
from app.api.public import router as public_router
from app.api.requests import (
    DraftEditRequest,
    GenerateDraftRequest,
    ModerationActionRequest,
    ModerationRequest,
    PublishNowRequest,
    PublishRequest,
    ReviewAgainRequest,
    SchedulePublicationRequest,
    SelectCoverRequest,
    UnpublishRequest,
)
from app.api.serializers import Serializers
from app.api.settings import router as settings_router
from app.api.surfaces import router as surfaces_router
from app.api.usage import router as usage_router
from app.api.web import router as web_router
from app.config import Settings
from app.email_sender import resolve_email_sender
from app.material import parse_metadata, parse_prompt_logs
from app.service import (
    DESK_DATE_SQL,
    DESK_STATES,
    IMAGE_OWNER_DRAFT,
    AINewsService,
)
from app.time_utils import (
    local_date_from_utc,
    utc_now_naive,
)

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
        )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        return response

    # The gates and their helpers live in `app.api.auth` and read `settings`
    # and `service` from `app.state`. The local names stay so the routes below
    # keep reading as they did; `_set_session_cookie` binds the request the
    # module-level helper needs.
    _client_ip = auth_module.client_ip
    _user_agent = auth_module.user_agent
    _authorize_via_session = auth_module.authorize_via_session
    _verify_browser_origin = auth_module.verify_browser_origin
    _deny = auth_module.deny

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

    moderator_auth = auth_module.moderator_auth

    # Response shapes live in `app.api.serializers`; the routers that moved out
    # read the instance from `app.state`, the routes still here use these names.
    serializers = Serializers(settings, service)
    app.state.serializers = serializers
    public_cover_url = serializers.public_cover_url
    parse_source_links = serializers.parse_source_links
    serialize_draft = serializers.serialize_draft
    _load_pipeline_status = serializers.load_pipeline_status
    cover_history_payload = serializers.cover_history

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
    app.include_router(public_router)
    # The Dzen feed and the publication pages it links to. Unauthenticated by
    # necessity -- Dzen crawls anonymously -- so they qualify for the same
    # treatment as the document routes above rather than joining the closures
    # below, which exist only because they need `moderator_auth`.
    app.include_router(feeds_router)
    app.include_router(usage_router)
    app.include_router(settings_router)
    app.include_router(surfaces_router)
    app.include_router(digests_router)
    app.include_router(accounts_router(settings, service, email_sender))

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

    @app.get("/api/moderation/{draft_id}/images", dependencies=[Depends(moderator_auth)])
    def moderation_draft_images(draft_id: str) -> dict[str, object]:
        row = service.db.conn.execute(
            "SELECT draft_id FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="draft not found")
        return cover_history_payload(IMAGE_OWNER_DRAFT, draft_id)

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

    # Legacy API compatibility (with `/feed` in `app.api.public`). Kept alive for
    # callers predating `/api/...`, but hidden from OpenAPI so they stop reading
    # as part of the current contract. The frontend uses `/api/...` exclusively;
    # these have no in-repo consumer beyond two tests. Retirement plan:
    # deprecation headers next release, then removal. `/ops/*` below is NOT
    # legacy -- it is the operational contract.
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
