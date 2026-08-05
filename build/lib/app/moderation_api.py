from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel, Field

from app.config import Settings
from app.service import AINewsService


class ModerationRequest(BaseModel):
    draft_id: str = Field(min_length=1)
    request_id: str = Field(min_length=1)
    action: str = Field(pattern="^(approve|reject|regenerate)$")


@dataclass(slots=True)
class AuthContext:
    actor: str


def build_app(settings: Settings, service: AINewsService) -> FastAPI:
    app = FastAPI(title="ai-news-web-service")

    def moderator_auth(x_moderator_token: str = Header(default="")) -> AuthContext:
        if x_moderator_token != settings.moderator_token:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")
        return AuthContext(actor="moderator")

    @app.get("/feed")
    def public_feed() -> dict[str, list[dict[str, str]]]:
        rows = service.db.conn.execute(
            "SELECT post_date, body_ru, image_url FROM published_posts ORDER BY id DESC LIMIT 20"
        ).fetchall()
        return {
            "items": [
                {"post_date": row["post_date"], "body_ru": row["body_ru"], "image_url": row["image_url"]}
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

    return app
