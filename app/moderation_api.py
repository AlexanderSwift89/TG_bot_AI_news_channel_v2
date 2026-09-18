from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from time import time_ns
from zoneinfo import ZoneInfo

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
from pydantic import BaseModel, Field

from app.api import auth as auth_module
from app.api.accounts import accounts_router
from app.api.auth import AuthContext
from app.api.errors import moderation_error_status
from app.api.feeds import router as feeds_router
from app.api.settings import router as settings_router
from app.api.surfaces import router as surfaces_router
from app.api.usage import router as usage_router
from app.api.web import router as web_router
from app.calendar_logic import (
    digest_window_dates,
    draft_generation_time,
    week_key_for_date,
)
from app.config import Settings
from app.content_generation import (
    digest_headline,
    generated_by_label,
)
from app.dedup import source_link_language
from app.email_sender import resolve_email_sender
from app.material import parse_editorial_review, parse_metadata, parse_prompt_logs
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
from app.surfaces.base import SurfaceError
from app.time_utils import (
    format_local_datetime,
    local_date_from_utc,
    utc_now_naive,
)

logger = logging.getLogger(__name__)

# No ledger row can predate the feature; an anchor before this is a typo, not a
# request for history, and a bound keeps a period query from spanning decades.

# What a surface route may raise and still be answering a caller rather than
# failing. `SurfaceSecretError` is in the list because it is *not* a
# `SurfaceError` -- it extends `RuntimeError` directly, since `surface_secrets`
# is a lower-level module than the surfaces package and does not import it. That
# gap is exactly how a missing SURFACE_SECRET_KEY escaped as an unhandled 500.
SURFACE_ERRORS = (ValueError, SurfaceError, SurfaceSecretError)


class ModerationActionRequest(BaseModel):
    request_id: str | None = None
    comment_text: str | None = None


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
    app.include_router(usage_router)
    app.include_router(settings_router)
    app.include_router(surfaces_router)
    app.include_router(accounts_router(settings, service, email_sender))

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
