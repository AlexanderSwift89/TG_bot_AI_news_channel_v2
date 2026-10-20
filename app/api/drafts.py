"""The draft desk: the date index, the day's material, and every moderator action over a post.

Extracted from `build_app()` as written, with the two pipeline-status routes
that read the same newest draft. `settings`, `service` and the serializers
arrive through `Depends` from `app.state`.
"""

from __future__ import annotations

from datetime import date
from time import time_ns

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.auth import AuthContext, admin_auth, moderator_account_auth, moderator_auth
from app.api.deps import get_serializers, get_service, get_settings
from app.api.errors import moderation_error
from app.api.owner_scope import (
    MODERATOR_SCOPE,
    SIGNED_SCOPE,
    OwnerScope,
    owner_filter,
    require_own_material,
    scope_owners,
)
from app.api.requests import (
    DraftEditRequest,
    GenerateDraftRequest,
    ModerationActionRequest,
    PublishNowRequest,
    ReviewAgainRequest,
    SchedulePublicationRequest,
    SelectCoverRequest,
    UnpublishRequest,
)
from app.api.serializers import Serializers
from app.config import Settings
from app.material import parse_metadata, parse_prompt_logs
from app.service import DESK_DATE_SQL, DESK_STATES, IMAGE_OWNER_DRAFT, AINewsService
from app.time_utils import local_date_from_utc, utc_now_naive

router = APIRouter()


def _apply_moderation_decision(
    service: AINewsService,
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
        raise moderation_error(detail) from exc
    return {
        "draft_id": draft_id,
        "request_id": request_id,
        "action": action,
        "state": result["state"],
        "effective_draft_id": result["effective_draft_id"],
        "message": f"action '{action}' completed",
    }


DESK_COLUMNS = """
        SELECT d.draft_id, d.state, d.body_ru, d.body_en, d.image_url, d.source_links_json,
               d.created_at,
               d.moderation_deadline_at, d.regenerate_attempts, d.skip_reason, d.parent_draft_id,
               d.metadata_json, d.scheduled_post_date, d.scheduled_publish_at, p.id AS publication_id,
               p.visibility AS publication_visibility, p.post_date AS publication_post_date,
               d.owner_account_id, o.login AS owner_login, o.display_name AS owner_display_name
"""
# The owner's name travels with the row rather than being looked up per item: a
# day of the desk is one query, and the console shows whose material it is when
# an administrator looks at more than their own.
DESK_OWNER_JOIN = "LEFT JOIN moderator_accounts o ON o.account_id = d.owner_account_id"


# A route that names a draft refuses one that belongs to somebody else, as if it
# did not exist. Declared as a route dependency rather than a line in every
# body: the check is the same everywhere, and the body should be about the
# action. Two of them, because the guard has to enter through the same gate the
# route carries -- `tests/test_auth_matrix.py` allows exactly one role gate per
# route, and a scope built on another gate would add a second.
def own_draft(
    draft_id: str,
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
) -> None:
    require_own_material(service, scope, service.draft_store.owner_of(draft_id))


def own_draft_signed(
    draft_id: str,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> None:
    require_own_material(service, scope, service.draft_store.owner_of(draft_id))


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


def desk_today(settings: Settings) -> str:
    """The current calendar day in the service timezone, never the browser's."""

    return local_date_from_utc(utc_now_naive().isoformat(), settings.timezone) or ""


@router.get("/api/moderation/dates", dependencies=[Depends(moderator_auth)])


def moderation_dates(
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """The desk's date index: one row per calendar day that carries material.

    It reads only state and date columns, so the sidebar can be refreshed after
    every moderation action without pulling a single post body.
    """

    owned, owner_params = owner_filter(service, scope)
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
        WHERE {DESK_STATE_FILTER} AND {DESK_DATE_SQL} IS NOT NULL{owned}
        GROUP BY desk_date
        ORDER BY desk_date DESC
        LIMIT 730
        """,
        (*DESK_STATES, *owner_params),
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
    return {"timezone": settings.timezone, "today": desk_today(settings), "items": items}


@router.get("/api/moderation/pending", dependencies=[Depends(moderator_auth)])


def moderation_pending(
    date_filter: str | None = Query(default=None, alias="date"),
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
    settings: Settings = Depends(get_settings),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, object]:
    desk_date = parse_desk_date(date_filter)
    owned, owner_params = owner_filter(service, scope)
    # Without `date` the endpoint keeps its original contract: the newest 200 rows
    # across every day. With it the desk loads exactly one day, which also puts
    # material older than that cap back within reach.
    if desk_date is None:
        rows = service.db.conn.execute(
            f"""
            {DESK_COLUMNS}
            FROM post_drafts d
            LEFT JOIN published_posts p ON p.draft_id = d.draft_id
            {DESK_OWNER_JOIN}
            WHERE {DESK_STATE_FILTER}{owned}
            ORDER BY d.created_at DESC
            LIMIT 200
            """,
            (*DESK_STATES, *owner_params),
        ).fetchall()
    else:
        rows = service.db.conn.execute(
            f"""
            {DESK_COLUMNS}
            FROM post_drafts d
            LEFT JOIN published_posts p ON p.draft_id = d.draft_id
            {DESK_OWNER_JOIN}
            WHERE {DESK_STATE_FILTER} AND {DESK_DATE_SQL} = ?{owned}
            ORDER BY d.created_at DESC
            """,
            (*DESK_STATES, desk_date, *owner_params),
        ).fetchall()
    return {
        "date": desk_date,
        "timezone": settings.timezone,
        "items": [serializers.serialize_draft(row) for row in rows],
    }


@router.get("/api/moderation/publications", dependencies=[Depends(moderator_auth)])


def moderation_publications(
    date_filter: str | None = Query(default=None, alias="date"),
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
    settings: Settings = Depends(get_settings),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, object]:
    desk_date = parse_desk_date(date_filter)
    owned, owner_params = owner_filter(service, scope)
    date_clause = "" if desk_date is None else f" AND {DESK_DATE_SQL} = ?"
    date_params: tuple[str, ...] = () if desk_date is None else (desk_date,)
    rows = service.db.conn.execute(
        f"""
        {DESK_COLUMNS}
        FROM published_posts p
        JOIN post_drafts d ON d.draft_id = p.draft_id
        {DESK_OWNER_JOIN}
        WHERE 1 = 1{date_clause}{owned}
        ORDER BY p.post_date DESC, p.id DESC
        """,
        (*date_params, *owner_params),
    ).fetchall()
    return {
        "date": desk_date,
        "timezone": settings.timezone,
        "items": [serializers.serialize_draft(row) for row in rows],
    }


@router.get("/api/moderation/{draft_id}/events", dependencies=[Depends(own_draft), Depends(moderator_auth)])


def moderation_events_api(
    draft_id: str,
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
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


@router.get("/api/moderation/{draft_id}/prompts", dependencies=[Depends(own_draft), Depends(moderator_auth)])


def moderation_prompts_api(
    draft_id: str,
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    row = service.db.conn.execute(
        "SELECT draft_id, metadata_json FROM post_drafts WHERE draft_id = ?",
        (draft_id,),
    ).fetchone()
    if row is None:
        raise moderation_error("draft not found")
    return {
        "draft_id": row["draft_id"],
        "items": parse_prompt_logs(parse_metadata(row["metadata_json"])),
    }


@router.get("/api/moderation/jobs/active", dependencies=[Depends(moderator_auth)])
def moderation_jobs_active(
    kind: str | None = Query(default=None),
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """The long jobs running now -- a generation, a regeneration, a review --
    for the console to attach its progress bar to. The scope's owner's only,
    like their material: a moderator sees their own, the administrator their
    own, `?owner=`'s, or everybody's with `?owner=all`. Read from the in-memory
    registry with its own lock: it answers while the job holds the
    generation lock (`tests/test_lock_contention.py`)."""

    return {"jobs": service.jobs.active(kind, owners=scope_owners(service, scope))}


@router.get("/api/moderation/jobs/{kind}/{entity_key:path}", dependencies=[Depends(moderator_auth)])
def moderation_job_status(
    kind: str,
    entity_key: str,
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """One job: its stage, an estimated percent, the result once it is over.
    Nothing of the material itself -- no prompt, no text -- only the names of
    stages and the ids the console already holds. Another owner's job does
    not exist for the asker: `404`, as their material."""

    snapshot = service.jobs.get(kind, entity_key, owners=scope_owners(service, scope))
    if snapshot is None:
        raise moderation_error("job not found")
    return snapshot


@router.post("/api/moderation/generate")


def moderation_generate_now(
    payload: GenerateDraftRequest | None = None,
    auth: AuthContext = Depends(moderator_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    request = payload or GenerateDraftRequest()
    body_length = (
        (request.body_length.min_chars, request.body_length.max_chars)
        if request.body_length is not None
        else None
    )
    try:
        # Discovery v2 (step DS-3.7, R-D13): a day of `live` without a pool is
        # topped up here, on this thread, before the generation takes its lock.
        service.prepare_day_generation(owner_account_id=auth.account_id, allow_skipped_day=request.allow_skipped_day)
        result = service.generate_daily_draft_now(
            allow_skipped_day=request.allow_skipped_day,
            actor=auth.audit_actor,
            owner_account_id=auth.account_id,
            body_length=body_length,
            remember_body_length=request.remember_body_length,
        )
    except ValueError as exc:
        detail = str(exc)
        raise moderation_error(detail) from exc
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
# Tier 2 of narrowing the operations token (registry N-12): an editorial
# decision that changes what the site shows -- and the desk's own settings --
# is taken by a named person. `moderator_account_auth` refuses the shared
# `X-Moderator-Token`; the break-glass path stays `/ops/publish-approved`,
# which publishes only what a person has already approved.
SIGNED_DECISIONS = frozenset({"approve"})

DRAFT_DECISION_ACTIONS = ("approve", "reject", "regenerate")


def _register_draft_decision(action: str) -> None:
    gate = moderator_account_auth if action in SIGNED_DECISIONS else moderator_auth
    guard = own_draft_signed if action in SIGNED_DECISIONS else own_draft

    @router.post(f"/api/moderation/{{draft_id}}/{action}", dependencies=[Depends(guard)])
    def _draft_decision_route(
        draft_id: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(gate),
        service: AINewsService = Depends(get_service),
    ) -> dict[str, object]:
        return _apply_moderation_decision(service, draft_id=draft_id, action=action, payload=payload, auth=auth)

    _draft_decision_route.__name__ = f"moderation_{action}"


for _draft_action in DRAFT_DECISION_ACTIONS:
    _register_draft_decision(_draft_action)


@router.post("/api/moderation/{draft_id}/regenerate-image", dependencies=[Depends(own_draft)])


def moderation_regenerate_image(
    draft_id: str,
    payload: ModerationActionRequest,
    auth: AuthContext = Depends(moderator_auth),
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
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
        raise moderation_error(detail) from exc
    return {
        "draft_id": draft_id,
        "request_id": request_id,
        "action": "regenerate_image",
        "state": result["state"],
        "image_url": serializers.public_cover_url(result["image_url"]),
        "effective_draft_id": draft_id,
        "message": "cover regenerated; the moderated text is unchanged",
    }


@router.post("/api/moderation/{draft_id}/regenerate-translation", dependencies=[Depends(own_draft)])


def moderation_regenerate_translation(
    draft_id: str,
    payload: ModerationActionRequest,
    auth: AuthContext = Depends(moderator_auth),
    service: AINewsService = Depends(get_service),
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
        raise moderation_error(detail) from exc
    return {
        "draft_id": draft_id,
        "request_id": request_id,
        "action": "regenerate_translation",
        "state": result["state"],
        "body_en": result["body_en"],
        "effective_draft_id": draft_id,
        "message": "English edition regenerated; the Russian text is unchanged",
    }


@router.get("/api/moderation/{draft_id}/images", dependencies=[Depends(own_draft), Depends(moderator_auth)])


def moderation_draft_images(
    draft_id: str,
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, object]:
    row = service.db.conn.execute(
        "SELECT draft_id FROM post_drafts WHERE draft_id = ?",
        (draft_id,),
    ).fetchone()
    if row is None:
        raise moderation_error("draft not found")
    return serializers.cover_history(IMAGE_OWNER_DRAFT, draft_id)


@router.post("/api/moderation/{draft_id}/select-image", dependencies=[Depends(own_draft)])


def moderation_select_image(
    draft_id: str,
    payload: SelectCoverRequest,
    auth: AuthContext = Depends(moderator_auth),
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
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
        raise moderation_error(detail) from exc
    return {
        "draft_id": draft_id,
        "request_id": request_id,
        "action": "select_image",
        "state": result["state"],
        "image_id": payload.image_id,
        "image_url": serializers.public_cover_url(result["image_url"]),
        "effective_draft_id": draft_id,
        "message": "cover switched to an existing one; nothing was generated",
    }


@router.post("/api/moderation/{draft_id}/edit", dependencies=[Depends(own_draft_signed)])


def moderation_edit_draft(
    draft_id: str,
    payload: DraftEditRequest,
    auth: AuthContext = Depends(moderator_account_auth),
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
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
        raise moderation_error(detail) from exc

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
        "image_url": serializers.public_cover_url(str(result["image_url"])) or "",
        "effective_draft_id": draft_id,
        "ok": not failed,
        "message": "; ".join(parts),
    }


@router.post("/api/moderation/{draft_id}/review", dependencies=[Depends(own_draft)])


def moderation_review_again(
    draft_id: str,
    payload: ReviewAgainRequest,
    auth: AuthContext = Depends(moderator_auth),
    service: AINewsService = Depends(get_service),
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
        raise moderation_error(detail) from exc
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


@router.post("/api/moderation/{draft_id}/reopen", dependencies=[Depends(own_draft)])


def moderation_reopen(
    draft_id: str,
    payload: ModerationActionRequest,
    auth: AuthContext = Depends(moderator_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    return _apply_moderation_decision(service, draft_id=draft_id, action="reopen", payload=payload, auth=auth)


@router.post("/api/moderation/{draft_id}/publish", dependencies=[Depends(admin_auth)])


def moderation_publish_now(
    draft_id: str,
    payload: PublishNowRequest,
    auth: AuthContext = Depends(admin_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    current = service.db.conn.execute(
        "SELECT state, scheduled_post_date FROM post_drafts WHERE draft_id = ?",
        (draft_id,),
    ).fetchone()
    if current is None:
        raise moderation_error("draft not found")
    current_state = service.normalize_state(current["state"])
    if current_state == "published":
        raise moderation_error("publication is already in status 'published'")
    post_date = payload.post_date or current["scheduled_post_date"] or date.today().isoformat()
    try:
        # A publication may still have to buy a cover or a translation; the
        # spend ledger names the person who pressed the button, not "unknown".
        state = service.publish_if_approved(draft_id, post_date, actor=auth.audit_actor)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    if state != "published":
        raise moderation_error(f"cannot publish from state '{state}'; approve the draft first")
    return {"draft_id": draft_id, "state": state, "post_date": post_date}


@router.post("/api/moderation/{draft_id}/schedule", dependencies=[Depends(admin_auth)])


def moderation_schedule(
    draft_id: str,
    payload: SchedulePublicationRequest,
    auth: AuthContext = Depends(admin_auth),
    service: AINewsService = Depends(get_service),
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
        raise moderation_error(detail) from exc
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


@router.post("/api/moderation/{draft_id}/unschedule", dependencies=[Depends(admin_auth)])


def moderation_unschedule(
    draft_id: str,
    payload: ModerationActionRequest,
    auth: AuthContext = Depends(admin_auth),
    service: AINewsService = Depends(get_service),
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
        raise moderation_error(detail) from exc
    return {
        "draft_id": draft_id,
        "request_id": request_id,
        "action": "unschedule",
        "effective_draft_id": draft_id,
        **result,
        "message": "scheduled publication cancelled; the post stays approved",
    }


@router.post("/api/moderation/{draft_id}/unpublish", dependencies=[Depends(admin_auth)])


def moderation_unpublish(
    draft_id: str,
    payload: UnpublishRequest,
    auth: AuthContext = Depends(admin_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    request_id = payload.request_id or f"web-unpublish-{time_ns()}"
    try:
        state = service.unpublish(draft_id=draft_id, request_id=request_id, actor=auth.audit_actor)
    except ValueError as exc:
        detail = str(exc)
        raise moderation_error(detail) from exc
    return {
        "draft_id": draft_id,
        "request_id": request_id,
        "action": "unpublish",
        "state": state,
        "effective_draft_id": draft_id,
    }


@router.post("/api/moderation/{draft_id}/hide", dependencies=[Depends(admin_auth)])


def moderation_hide(
    draft_id: str,
    payload: ModerationActionRequest,
    auth: AuthContext = Depends(admin_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    request_id = payload.request_id or f"web-hide-{time_ns()}"
    try:
        visibility = service.hide(draft_id=draft_id, request_id=request_id, actor=auth.audit_actor)
    except ValueError as exc:
        detail = str(exc)
        raise moderation_error(detail) from exc
    return {"draft_id": draft_id, "request_id": request_id, "action": "hide", "visibility": visibility}


@router.post("/api/moderation/{draft_id}/restore", dependencies=[Depends(admin_auth)])


def moderation_restore(
    draft_id: str,
    payload: ModerationActionRequest,
    auth: AuthContext = Depends(admin_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    request_id = payload.request_id or f"web-restore-{time_ns()}"
    try:
        visibility = service.restore(draft_id=draft_id, request_id=request_id, actor=auth.audit_actor)
    except ValueError as exc:
        detail = str(exc)
        raise moderation_error(detail) from exc
    return {"draft_id": draft_id, "request_id": request_id, "action": "restore", "visibility": visibility}


@router.get("/api/pipeline/status/latest")
def pipeline_status_latest(
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, object]:
    return serializers.load_pipeline_status(run_id="latest", owner_account_id=scope.viewing)


@router.get("/api/pipeline/status/{run_id}")
def pipeline_status(
    run_id: str,
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, object]:
    # `run_id` is echoed, never used for lookup: Stage 1 keeps no persistent
    # pipeline runs, so both routes build an estimated status from the newest
    # `post_drafts` row. This is the documented contract, not an oversight --
    # see openspec/specs/stage_1/service-architecture/
    # 04-external-scenarios-and-api-contracts.md:690. Persisting runs and
    # correlation IDs is tracked as target architecture, not Stage 1 scope.
    return serializers.load_pipeline_status(run_id=run_id, owner_account_id=scope.viewing)
