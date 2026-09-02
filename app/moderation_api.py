from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from time import time, time_ns
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.config import Settings
from app.calendar_logic import digest_window_dates, draft_generation_time, week_key_for_date
from app.content_generation import (
    digest_headline,
    generated_by_label,
    provider_label,
)
from app.dedup import MAX_RU_PERCENT, MIN_RU_PERCENT, source_link_language
from app.service import (
    DESK_DATE_SQL,
    DESK_STATES,
    MAX_MANUAL_REVIEW_ROUNDS,
    AINewsService,
)
from app.time_utils import format_local_datetime, local_date_from_utc, utc_now_naive


class LoginRequest(BaseModel):
    login: str = Field(min_length=1)
    password: str = Field(min_length=1)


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


@dataclass(slots=True)
class AuthContext:
    actor: str


def verify_password(password: str, encoded_hash: str) -> bool:
    try:
        algorithm, iterations_raw, salt, expected = encoded_hash.split("$", 3)
        iterations = int(iterations_raw)
    except (TypeError, ValueError):
        return False
    if algorithm != "pbkdf2_sha256" or iterations < 100_000:
        return False
    derived = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        iterations,
    ).hex()
    return secrets.compare_digest(derived, expected)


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
    failed_logins: dict[str, list[float]] = {}
    login_window_seconds = 15 * 60
    login_attempt_limit = 5
    if settings.cors_allow_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_allow_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "OPTIONS"],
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

    def _create_session() -> str:
        expires_at = int(time()) + settings.session_ttl_minutes * 60
        payload = f"moderator:{expires_at}:{secrets.token_urlsafe(12)}".encode("utf-8")
        encoded = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
        signature = hmac.new(
            settings.session_secret.encode("utf-8"),
            encoded.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        return f"{encoded}.{signature}"

    def _authorize_via_session(request: Request) -> AuthContext | None:
        token = request.cookies.get(settings.session_cookie_name)
        if not token:
            return None
        try:
            encoded, supplied_signature = token.rsplit(".", 1)
            expected_signature = hmac.new(
                settings.session_secret.encode("utf-8"),
                encoded.encode("ascii"),
                hashlib.sha256,
            ).hexdigest()
            if not secrets.compare_digest(supplied_signature, expected_signature):
                return None
            padded = encoded + "=" * (-len(encoded) % 4)
            actor, expires_at, _nonce = base64.urlsafe_b64decode(padded).decode("utf-8").split(":", 2)
        except (ValueError, UnicodeDecodeError):
            return None
        if actor != "moderator" or int(expires_at) <= int(time()):
            return None
        return AuthContext(actor="moderator_web_user")

    def _verify_browser_origin(request: Request) -> None:
        origin = request.headers.get("origin")
        if not origin:
            return
        request_origin = f"{request.url.scheme}://{request.url.netloc}"
        if origin == request_origin or origin in settings.cors_allow_origins:
            return
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="origin is not allowed")

    def moderator_auth(request: Request, x_moderator_token: str = Header(default="")) -> AuthContext:
        session_auth = _authorize_via_session(request)
        if session_auth is not None:
            if request.method not in {"GET", "HEAD", "OPTIONS"}:
                _verify_browser_origin(request)
            return session_auth
        if x_moderator_token and secrets.compare_digest(x_moderator_token, settings.moderator_token):
            return AuthContext(actor="moderator_api_user")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")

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
        return line[:110]

    def moderation_error_status(detail: str) -> int:
        if detail.startswith("publication is already in status"):
            return status.HTTP_409_CONFLICT
        if detail.startswith("publication is already in visibility"):
            return status.HTTP_409_CONFLICT
        if detail.startswith("action ") and " is unavailable for status " in detail:
            return status.HTTP_409_CONFLICT
        if detail.startswith("daily post is not scheduled"):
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
        }:
            return status.HTTP_409_CONFLICT
        if detail.endswith("no public posts to build a digest from"):
            return status.HTTP_409_CONFLICT
        if detail in {"draft not found", "digest not found", "publication not found"}:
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
            "image_url": row["image_url"],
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
            "image_url": row["image_url"],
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
            "image_fallback": metadata.get("image_fallback"),
            "image_inherited_from": metadata.get("image_inherited_from"),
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
                actor=auth.actor,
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

    @app.get("/en", include_in_schema=False)
    @app.get("/en/", include_in_schema=False)
    def web_ui_en() -> FileResponse:
        """English entry point, mirroring the `/en/` directory of the static build.

        The page is the same single-page app; it reads its language from the path,
        so a local run behaves like the deployed REG.RU artifact.
        """
        return web_ui()

    @app.get("/")
    def web_ui() -> FileResponse:
        if not web_ui_path.exists():
            raise HTTPException(status_code=404, detail="web ui is not available")
        return FileResponse(web_ui_path, headers={"Cache-Control": "no-store"})

    def _static_asset(filename: str, media_type: str) -> FileResponse:
        path = static_dir / filename
        if not path.exists():
            raise HTTPException(status_code=404, detail="asset is not available")
        return FileResponse(
            path,
            media_type=media_type,
            headers={"Cache-Control": "public, max-age=86400"},
        )

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon_ico() -> FileResponse:
        return _static_asset("favicon.ico", "image/x-icon")

    @app.get("/apple-touch-icon.png", include_in_schema=False)
    def apple_touch_icon() -> FileResponse:
        return _static_asset("apple-touch-icon.png", "image/png")

    @app.get("/icon-192.png", include_in_schema=False)
    def icon_192() -> FileResponse:
        return _static_asset("icon-192.png", "image/png")

    @app.get("/icon-512.png", include_in_schema=False)
    def icon_512() -> FileResponse:
        return _static_asset("icon-512.png", "image/png")

    @app.get("/site.webmanifest", include_in_schema=False)
    def web_manifest() -> FileResponse:
        return _static_asset("site.webmanifest", "application/manifest+json")

    @app.get("/runtime-config.js", include_in_schema=False)
    def runtime_config() -> Response:
        payload = {
            "apiBaseUrl": settings.public_api_base_url.rstrip("/"),
            "demoLoginEnabled": settings.demo_login_enabled,
        }
        return Response(
            content=f"window.SIGNAL_DESK_CONFIG = Object.freeze({json.dumps(payload)});",
            media_type="application/javascript",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/healthz")
    def healthcheck() -> dict[str, str]:
        service.db.conn.execute("SELECT 1").fetchone()
        return {"status": "ok"}

    @app.post("/api/auth/login")
    def auth_login(payload: LoginRequest, request: Request, response: Response) -> dict[str, object]:
        _verify_browser_origin(request)
        now = time()
        client_key = request.client.host if request.client else "unknown"
        recent_failures = [
            attempted_at
            for attempted_at in failed_logins.get(client_key, [])
            if now - attempted_at < login_window_seconds
        ]
        failed_logins[client_key] = recent_failures
        if len(recent_failures) >= login_attempt_limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="too many login attempts; try again later",
                headers={"Retry-After": str(login_window_seconds)},
            )
        login_valid = secrets.compare_digest(payload.login, settings.moderator_login)
        password_valid = (
            verify_password(payload.password, settings.moderator_password_hash)
            if settings.moderator_password_hash
            else secrets.compare_digest(payload.password, settings.moderator_password)
        )
        if not (login_valid and password_valid):
            recent_failures.append(now)
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid credentials")
        failed_logins.pop(client_key, None)
        session_token = _create_session()
        response.set_cookie(
            key=settings.session_cookie_name,
            value=session_token,
            max_age=settings.session_ttl_minutes * 60,
            httponly=True,
            secure=settings.session_cookie_secure,
            samesite=settings.session_cookie_samesite,
            domain=settings.session_cookie_domain,
            path="/",
        )
        return {"ok": True, "role": "moderator"}

    @app.get("/api/auth/session")
    def auth_session(request: Request) -> dict[str, object]:
        authenticated = _authorize_via_session(request) is not None
        return {
            "authenticated": authenticated,
            "role": "moderator" if authenticated else "guest",
        }

    @app.post("/api/auth/logout")
    def auth_logout(request: Request, response: Response) -> dict[str, object]:
        _verify_browser_origin(request)
        response.delete_cookie(
            key=settings.session_cookie_name,
            path="/",
            domain=settings.session_cookie_domain,
            secure=settings.session_cookie_secure,
            httponly=True,
            samesite=settings.session_cookie_samesite,
        )
        return {"ok": True}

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
            "image_url": row["image_url"],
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

    @app.get("/api/moderation/dates")
    def moderation_dates(auth: AuthContext = Depends(moderator_auth)) -> dict[str, object]:
        """The desk's date index: one row per calendar day that carries material.

        It reads only state and date columns, so the sidebar can be refreshed after
        every moderation action without pulling a single post body.
        """

        _ = auth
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

    @app.get("/api/moderation/pending")
    def moderation_pending(
        date_filter: str | None = Query(default=None, alias="date"),
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        _ = auth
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

    @app.get("/api/moderation/publications")
    def moderation_publications(
        date_filter: str | None = Query(default=None, alias="date"),
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        _ = auth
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

    @app.get("/api/moderation/{draft_id}/events")
    def moderation_events_api(draft_id: str, auth: AuthContext = Depends(moderator_auth)) -> dict[str, object]:
        _ = auth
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

    @app.get("/api/moderation/{draft_id}/prompts")
    def moderation_prompts_api(draft_id: str, auth: AuthContext = Depends(moderator_auth)) -> dict[str, object]:
        _ = auth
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
        _ = auth
        request = payload or GenerateDraftRequest()
        try:
            result = service.generate_daily_draft_now(allow_skipped_day=request.allow_skipped_day)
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

    @app.post("/api/moderation/{draft_id}/approve")
    def moderation_approve(
        draft_id: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        return _apply_moderation_decision(draft_id=draft_id, action="approve", payload=payload, auth=auth)

    @app.post("/api/moderation/{draft_id}/reject")
    def moderation_reject(
        draft_id: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        return _apply_moderation_decision(draft_id=draft_id, action="reject", payload=payload, auth=auth)

    @app.post("/api/moderation/{draft_id}/regenerate")
    def moderation_regenerate(
        draft_id: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        return _apply_moderation_decision(draft_id=draft_id, action="regenerate", payload=payload, auth=auth)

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
                actor=auth.actor,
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
            "image_url": result["image_url"],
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
                actor=auth.actor,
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
                actor=auth.actor,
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
        _ = auth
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
            state = service.publish_if_approved(draft_id, post_date)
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
                actor=auth.actor,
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
                actor=auth.actor,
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
            state = service.unpublish(draft_id=draft_id, request_id=request_id, actor=auth.actor)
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
            visibility = service.hide(draft_id=draft_id, request_id=request_id, actor=auth.actor)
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
            visibility = service.restore(draft_id=draft_id, request_id=request_id, actor=auth.actor)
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
            "image_url": digest["image_url"] if digest is not None else None,
            "content_provider": metadata.get("content_provider"),
            "image_provider": metadata.get("image_provider"),
            "translation_provider": metadata.get("translation_provider"),
            "generated_by": generated_by_label(
                metadata.get("content_provider"), metadata.get("image_provider")
            ),
            "image_generation_error": metadata.get("image_generation_error"),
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

    @app.get("/api/moderation/digests")
    def moderation_digests(auth: AuthContext = Depends(moderator_auth)) -> dict[str, object]:
        _ = auth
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
                    actor=auth.actor,
                    comment_text=payload.comment_text,
                )
            elif action == "publish":
                service.publish_weekly_digest(week_key, request_id, auth.actor)
            elif action == "unpublish":
                service.unpublish_weekly_digest(week_key, request_id, auth.actor)
            elif action == "hide":
                service.hide_weekly_digest(week_key, request_id, auth.actor)
            elif action == "restore":
                service.restore_weekly_digest(week_key, request_id, auth.actor)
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

    @app.post("/api/moderation/digests/{week_key}/approve")
    def moderation_digest_approve(
        week_key: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        return _digest_action_response(week_key, "approve", payload, auth)

    @app.post("/api/moderation/digests/{week_key}/publish")
    def moderation_digest_publish(
        week_key: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        return _digest_action_response(week_key, "publish", payload, auth)

    @app.post("/api/moderation/digests/{week_key}/reject")
    def moderation_digest_reject(
        week_key: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        return _digest_action_response(week_key, "reject", payload, auth)

    @app.post("/api/moderation/digests/{week_key}/unpublish")
    def moderation_digest_unpublish(
        week_key: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        return _digest_action_response(week_key, "unpublish", payload, auth)

    @app.post("/api/moderation/digests/{week_key}/hide")
    def moderation_digest_hide(
        week_key: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        return _digest_action_response(week_key, "hide", payload, auth)

    @app.post("/api/moderation/digests/{week_key}/restore")
    def moderation_digest_restore(
        week_key: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        return _digest_action_response(week_key, "restore", payload, auth)

    @app.post("/api/moderation/digests/{week_key}/reopen")
    def moderation_digest_reopen(
        week_key: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        return _digest_action_response(week_key, "reopen", payload, auth)

    @app.post("/api/moderation/digests/{week_key}/regenerate")
    def moderation_digest_regenerate(
        week_key: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        request_id = payload.request_id or (
            f"web-digest-regenerate-{time_ns()}"
        )
        try:
            result = service.regenerate_weekly_digest(
                week_key=week_key,
                request_id=request_id,
                actor=auth.actor,
                comment_text=payload.comment_text,
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {
            "request_id": request_id,
            "action": "regenerate_digest",
            "message": f"digest for week {week_key} was rebuilt from the week's public posts",
            "item": serialize_moderation_digest(result["week_key"]),
        }

    @app.post("/api/moderation/digests/{week_key}/regenerate-image")
    def moderation_digest_regenerate_image(
        week_key: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        request_id = payload.request_id or (
            f"web-digest-regenerate-image-{time_ns()}"
        )
        try:
            result = service.regenerate_weekly_digest_image(
                week_key=week_key,
                request_id=request_id,
                actor=auth.actor,
                comment_text=payload.comment_text,
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {
            "request_id": request_id,
            "action": "regenerate_digest_image",
            "message": "digest cover regenerated; the digest text is unchanged",
            "item": serialize_moderation_digest(result["week_key"]),
        }

    @app.post("/api/moderation/digests/{week_key}/regenerate-translation")
    def moderation_digest_regenerate_translation(
        week_key: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        request_id = payload.request_id or (
            f"web-digest-regenerate-translation-{time_ns()}"
        )
        try:
            result = service.regenerate_weekly_digest_translation(
                week_key=week_key,
                request_id=request_id,
                actor=auth.actor,
                comment_text=payload.comment_text,
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {
            "request_id": request_id,
            "action": "regenerate_digest_translation",
            "message": "English digest edition regenerated; the Russian text is unchanged",
            "item": serialize_moderation_digest(result["week_key"]),
        }

    def serialize_provider_settings(payload: dict[str, object]) -> dict[str, object]:
        """Add display labels so the console can render the choices as they appear in posts."""
        def with_labels(options: object) -> list[dict[str, object]]:
            items = options if isinstance(options, list) else []
            return [
                {
                    "value": item["value"],
                    "label": provider_label(item["value"]),
                    "available": item["available"],
                }
                for item in items
                if isinstance(item, dict)
            ]

        content_provider = str(payload["effective_content_provider"])
        image_provider = str(payload["effective_image_provider"])
        return {
            **payload,
            "content_options": with_labels(payload.get("content_options")),
            "image_options": with_labels(payload.get("image_options")),
            "generated_by": generated_by_label(content_provider, image_provider),
        }

    @app.get("/api/moderation/schedule")
    def moderation_schedule(auth: AuthContext = Depends(moderator_auth)) -> dict[str, object]:
        _ = auth
        return service.publication_schedule()

    @app.post("/api/moderation/schedule")
    def moderation_schedule_update(
        payload: PublicationScheduleRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        try:
            result = service.update_publish_time(payload.publish_time, actor=auth.actor)
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {"message": "publication time updated", **result}

    @app.post("/api/moderation/schedule/reset")
    def moderation_schedule_reset(
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        result = service.reset_publish_time(actor=auth.actor)
        return {"message": "publication time restored from the configuration", **result}

    @app.get("/api/moderation/quota")
    def moderation_quota(auth: AuthContext = Depends(moderator_auth)) -> dict[str, object]:
        _ = auth
        return service.language_quota()

    @app.post("/api/moderation/quota")
    def moderation_quota_update(
        payload: LanguageQuotaRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        try:
            result = service.update_language_quota(payload.ru_percent, actor=auth.actor)
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {"message": "language quota updated", **result}

    @app.post("/api/moderation/quota/reset")
    def moderation_quota_reset(
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        result = service.reset_language_quota(actor=auth.actor)
        return {"message": "language quota restored from the configuration", **result}

    @app.get("/api/moderation/providers")
    def moderation_providers(auth: AuthContext = Depends(moderator_auth)) -> dict[str, object]:
        _ = auth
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
                actor=auth.actor,
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {
            "message": "generation providers updated",
            **serialize_provider_settings(result),
        }

    @app.get("/api/moderation/topics")
    def moderation_topics(auth: AuthContext = Depends(moderator_auth)) -> dict[str, object]:
        _ = auth
        return service.topic_plan()

    @app.post("/api/moderation/topics")
    def moderation_topics_update(
        payload: TopicPlanRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        try:
            result = service.update_topic_plan(
                payload.model_dump(),
                actor=auth.actor,
            )
        except ValueError as exc:
            # Every rejection from `validate_plan_payload()` is a fault in the
            # submitted plan, and its message is written to be shown as-is.
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc
        return {"message": "topic plan updated", **result}

    @app.post("/api/moderation/topics/reset")
    def moderation_topics_reset(
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        _ = auth
        return {
            "message": "topic plan reset to configuration defaults",
            **service.reset_topic_plan(),
        }

    @app.post("/api/moderation/digests/{week_key}/review")
    def moderation_digest_review_again(
        week_key: str,
        payload: ReviewAgainRequest,
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, object]:
        request_id = payload.request_id or f"web-digest-review-{time_ns()}"
        try:
            service.review_weekly_digest_again(
                week_key=week_key,
                request_id=request_id,
                actor=auth.actor,
                rounds=payload.rounds,
                comment_text=payload.comment_text,
            )
        except ValueError as exc:
            detail = str(exc)
            raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
        return {
            "week_key": week_key,
            "request_id": request_id,
            "action": "review_digest",
            "rounds": payload.rounds,
            "message": f"editorial review ran {payload.rounds} round(s) over the digest",
            "item": serialize_moderation_digest(week_key),
        }

    @app.get("/api/pipeline/status/latest")
    def pipeline_status_latest(auth: AuthContext = Depends(moderator_auth)) -> dict[str, object]:
        _ = auth
        return _load_pipeline_status(run_id="latest")

    @app.get("/api/pipeline/status/{run_id}")
    def pipeline_status(run_id: str, auth: AuthContext = Depends(moderator_auth)) -> dict[str, object]:
        _ = auth
        return _load_pipeline_status(run_id=run_id)

    # Legacy API compatibility
    @app.get("/feed")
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

    @app.get("/moderation/drafts")
    def moderation_drafts(
        state: str | None = Query(default=None),
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, list[dict[str, object]]]:
        _ = auth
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
                    "image_url": row["image_url"],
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

    @app.get("/moderation/events/{draft_id}")
    def moderation_events_legacy(draft_id: str, auth: AuthContext = Depends(moderator_auth)) -> dict[str, list[dict[str, str | None]]]:
        _ = auth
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

    @app.post("/moderation/decision")
    def moderation_decision(payload: ModerationRequest, auth: AuthContext = Depends(moderator_auth)) -> dict[str, object]:
        try:
            result = service.moderate_with_result(
                draft_id=payload.draft_id,
                request_id=payload.request_id,
                action=payload.action,
                actor=auth.actor,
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
        _ = auth
        draft = service.ingest_from_sources()
        return {"draft_id": draft.draft_id, "state": draft.state}

    @app.post("/ops/publish-approved")
    def ops_publish_approved(payload: PublishRequest, auth: AuthContext = Depends(moderator_auth)) -> dict[str, str]:
        _ = auth
        post_date = payload.post_date or date.today().isoformat()
        try:
            state = service.publish_if_approved(payload.draft_id, post_date)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"draft_id": payload.draft_id, "state": state, "post_date": post_date}

    @app.post("/ops/scheduler/tick")
    def ops_scheduler_tick(auth: AuthContext = Depends(moderator_auth)) -> dict[str, str]:
        _ = auth
        return service.run_scheduler_tick()

    return app
