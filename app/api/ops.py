"""The operational contract (`/ops/*`) and the three legacy moderation routes.

Extracted from `build_app()` as written. `/ops/*` is what the scheduler host
and the runbooks call; the legacy routes predate `/api/...` and stay hidden
from OpenAPI until their retirement.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.auth import AuthContext, moderator_auth
from app.api.deps import get_serializers, get_service
from app.api.drafts import moderation_events_api
from app.api.errors import moderation_error
from app.api.requests import ModerationRequest, PublishRequest
from app.api.serializers import Serializers
from app.service import AINewsService

router = APIRouter()


# Legacy API compatibility (with `/feed` in `app.api.public`). Kept alive for
# callers predating `/api/...`, but hidden from OpenAPI so they stop reading
# as part of the current contract. The frontend uses `/api/...` exclusively;
# these have no in-repo consumer beyond two tests. Retirement plan:
# deprecation headers next release, then removal. `/ops/*` below is NOT
# legacy -- it is the operational contract.
@router.get(
    "/moderation/drafts",
    dependencies=[Depends(moderator_auth)],
    include_in_schema=False,
)
def moderation_drafts(
    state: str | None = Query(default=None),
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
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
                "image_url": serializers.public_cover_url(row["image_url"]),
                "source_links": serializers.parse_source_links(row["source_links_json"]),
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


@router.get(
    "/moderation/events/{draft_id}",
    dependencies=[Depends(moderator_auth)],
    include_in_schema=False,
)
def moderation_events_legacy(
    draft_id: str,
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    # The body was a byte-for-byte copy of the `/api/...` route, down to the
    # LIMIT and the key order. Delegating keeps the URL alive for anything
    # still calling it while leaving one place to change.
    return moderation_events_api(draft_id, service)


@router.post("/moderation/decision", include_in_schema=False)
def moderation_decision(
    payload: ModerationRequest,
    auth: AuthContext = Depends(moderator_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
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
        raise moderation_error(detail) from exc
    return {
        "draft_id": payload.draft_id,
        "state": result["state"],
        "effective_draft_id": result["effective_draft_id"],
    }


@router.post("/ops/ingest")
def ops_ingest(
    auth: AuthContext = Depends(moderator_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, str]:
    try:
        draft = service.ingest_from_sources(actor=auth.audit_actor)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    return {"draft_id": draft.draft_id, "state": draft.state}


@router.post("/ops/publish-approved")
def ops_publish_approved(
    payload: PublishRequest, auth: AuthContext = Depends(moderator_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, str]:
    post_date = payload.post_date or date.today().isoformat()
    try:
        state = service.publish_if_approved(payload.draft_id, post_date, actor=auth.audit_actor)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"draft_id": payload.draft_id, "state": state, "post_date": post_date}


@router.post("/ops/scheduler/tick", dependencies=[Depends(moderator_auth)])
def ops_scheduler_tick(
    service: AINewsService = Depends(get_service),
) -> dict[str, str]:
    return service.run_scheduler_tick()
