from __future__ import annotations

import json
from datetime import date
from dataclasses import dataclass
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.config import Settings
from app.service import AINewsService


class ModerationRequest(BaseModel):
    draft_id: str = Field(min_length=1)
    request_id: str = Field(min_length=1)
    action: str = Field(pattern="^(approve|reject|regenerate)$")


class PublishRequest(BaseModel):
    draft_id: str = Field(min_length=1)
    post_date: str | None = None


@dataclass(slots=True)
class AuthContext:
    actor: str


def build_app(settings: Settings, service: AINewsService) -> FastAPI:
    app = FastAPI(title="ai-news-web-service")
    web_ui_path = Path(__file__).resolve().parent / "static" / "index.html"

    def moderator_auth(x_moderator_token: str = Header(default="")) -> AuthContext:
        if x_moderator_token != settings.moderator_token:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")
        return AuthContext(actor="moderator")

    def parse_json_array(value: str) -> list[str]:
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return []
        if isinstance(parsed, list):
            return [str(item) for item in parsed]
        return []

    @app.get("/")
    def web_ui() -> FileResponse:
        if not web_ui_path.exists():
            raise HTTPException(status_code=404, detail="web ui is not available")
        return FileResponse(web_ui_path)

    @app.get("/feed")
    def public_feed() -> dict[str, list[dict[str, str | list[str]]]]:
        rows = service.db.conn.execute(
            "SELECT draft_id, post_date, body_ru, image_url, source_links_json FROM published_posts ORDER BY id DESC LIMIT 20"
        ).fetchall()
        return {
            "items": [
                {
                    "draft_id": row["draft_id"],
                    "post_date": row["post_date"],
                    "body_ru": row["body_ru"],
                    "image_url": row["image_url"],
                    "source_links": parse_json_array(row["source_links_json"]),
                }
                for row in rows
            ]
        }

    @app.get("/moderation/drafts")
    def moderation_drafts(
        state: str | None = Query(default=None),
        auth: AuthContext = Depends(moderator_auth),
    ) -> dict[str, list[dict[str, str | int | list[str] | None]]]:
        _ = auth
        if state:
            rows = service.db.conn.execute(
                """
                SELECT draft_id, state, body_ru, image_url, source_links_json, created_at,
                       moderation_deadline_at, regenerate_attempts, skip_reason, scheduled_post_date
                FROM post_drafts
                WHERE state = ?
                ORDER BY created_at DESC
                LIMIT 30
                """,
                (state,),
            ).fetchall()
        else:
            rows = service.db.conn.execute(
                """
                SELECT draft_id, state, body_ru, image_url, source_links_json, created_at,
                       moderation_deadline_at, regenerate_attempts, skip_reason, scheduled_post_date
                FROM post_drafts
                ORDER BY created_at DESC
                LIMIT 30
                """
            ).fetchall()
        return {
            "items": [
                {
                    "draft_id": row["draft_id"],
                    "state": row["state"],
                    "body_ru": row["body_ru"],
                    "image_url": row["image_url"],
                    "source_links": parse_json_array(row["source_links_json"]),
                    "created_at": row["created_at"],
                    "moderation_deadline_at": row["moderation_deadline_at"],
                    "regenerate_attempts": row["regenerate_attempts"],
                    "skip_reason": row["skip_reason"],
                    "scheduled_post_date": row["scheduled_post_date"],
                }
                for row in rows
            ]
        }

    @app.get("/moderation/events/{draft_id}")
    def moderation_events(draft_id: str, auth: AuthContext = Depends(moderator_auth)) -> dict[str, list[dict[str, str]]]:
        _ = auth
        rows = service.db.conn.execute(
            """
            SELECT request_id, action, actor, created_at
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
                    "created_at": row["created_at"],
                }
                for row in rows
            ]
        }

    @app.post("/moderation/decision")
    def moderation_decision(payload: ModerationRequest, auth: AuthContext = Depends(moderator_auth)) -> dict[str, str]:
        try:
            state = service.moderate(
                draft_id=payload.draft_id,
                request_id=payload.request_id,
                action=payload.action,
                actor=auth.actor,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"draft_id": payload.draft_id, "state": state}

    @app.post("/ops/ingest")
    def ops_ingest(auth: AuthContext = Depends(moderator_auth)) -> dict[str, str]:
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
        return service.run_scheduler_tick()

    return app
