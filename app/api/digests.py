"""The Sunday digest desk: one route per moderator action over a week's digest.

Extracted from `build_app()` as written. `service` and the serializers arrive
through `Depends` from `app.state`; the loop-registered routes keep their
factory shape (a bare loop body would bind the action late).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from time import time_ns

from fastapi import APIRouter, Depends

from app.api.auth import AuthContext, admin_auth, moderator_account_auth, moderator_auth
from app.api.deps import get_serializers, get_service
from app.api.errors import moderation_error
from app.api.requests import DraftEditRequest, ModerationActionRequest, ReviewAgainRequest, SelectCoverRequest
from app.api.serializers import Serializers
from app.calendar_logic import week_key_for_date
from app.material import digest_material_key
from app.service import IMAGE_OWNER_DIGEST, AINewsService

router = APIRouter()


def moderation_week_keys(service: AINewsService, limit: int = 20) -> list[str]:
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

@router.get("/api/moderation/digests", dependencies=[Depends(moderator_auth)])
def moderation_digests(
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, object]:
    return {"items": [serializers.serialize_moderation_digest(key) for key in moderation_week_keys(service)]}

def _digest_action_response(
    week_key: str,
    action: str,
    payload: ModerationActionRequest,
    auth: AuthContext,
    service: AINewsService,
    serializers: Serializers,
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
        raise moderation_error(detail) from exc
    return {
        "request_id": request_id,
        "action": action,
        "message": f"digest action '{action}' completed",
        "item": serializers.serialize_moderation_digest(week_key),
    }

# Seven routes that differ only by the action they name. Registering concrete
# paths in a loop keeps the URL set and the OpenAPI schema byte-identical --
# a single `{action}` path parameter would have turned an unknown action from
# a 404 into a 400, and would sit next to the literal siblings under
# `/api/moderation/` where shadowing is a real hazard.
# Tier 2 of narrowing the operations token (registry N-12): an editorial
# decision that changes what the site shows -- and the desk's own settings --
# is taken by a named person. `moderator_account_auth` refuses the shared
# `X-Moderator-Token`; the break-glass path stays `/ops/publish-approved`,
# which publishes only what a person has already approved.
SIGNED_DECISIONS = frozenset({"approve"})

# What puts a digest on the public site or takes it off. The site is the
# administrator's showcase, so these four are theirs -- the decision that the
# text is good (`approve`, `reject`, `reopen`) stays with whoever owns the
# material (`openspec/specs/product-decisions.md`, decision 7).
SITE_DECISIONS = frozenset({"publish", "unpublish", "hide", "restore"})

DIGEST_STATE_ACTIONS = ("approve", "publish", "reject", "unpublish", "hide", "restore", "reopen")


def _register_digest_state_action(action: str) -> None:
    # A factory, not a bare loop body: Python binds a closed-over loop
    # variable late, so every route would otherwise answer for the last action.
    if action in SITE_DECISIONS:
        gate = admin_auth
    elif action in SIGNED_DECISIONS:
        gate = moderator_account_auth
    else:
        gate = moderator_auth

    @router.post(f"/api/moderation/digests/{{week_key}}/{action}")
    def _digest_state_route(
        week_key: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(gate),
        service: AINewsService = Depends(get_service),
        serializers: Serializers = Depends(get_serializers),
    ) -> dict[str, object]:
        return _digest_action_response(week_key, action, payload, auth, service, serializers)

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
    @router.post(f"/api/moderation/digests/{{week_key}}/{suffix}")
    def _digest_rebuild_route(
        week_key: str,
        payload: ModerationActionRequest,
        auth: AuthContext = Depends(moderator_auth),
        service: AINewsService = Depends(get_service),
        serializers: Serializers = Depends(get_serializers),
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
            raise moderation_error(detail) from exc
        return {
            "request_id": request_id,
            "action": action,
            "message": message(week_key),
            "item": serializers.serialize_moderation_digest(result["week_key"]),
        }

    _digest_rebuild_route.__name__ = f"moderation_digest_{suffix.replace('-', '_')}"


for _suffix, _method, _action, _message in DIGEST_REBUILDS:
    _register_digest_rebuild(_suffix, _method, _action, _message)

@router.post("/api/moderation/digests/{week_key}/select-image")
def moderation_digest_select_image(
    week_key: str,
    payload: SelectCoverRequest,
    auth: AuthContext = Depends(moderator_auth),
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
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
        raise moderation_error(detail) from exc
    return {
        "week_key": week_key,
        "request_id": request_id,
        "action": "select_image",
        "state": result["state"],
        "image_id": payload.image_id,
        "image_url": serializers.public_cover_url(result["image_url"]),
        "message": "cover switched to an existing one; nothing was generated",
        "item": serializers.serialize_moderation_digest(week_key),
    }

@router.post("/api/moderation/digests/{week_key}/edit")
def moderation_digest_edit(
    week_key: str,
    payload: DraftEditRequest,
    auth: AuthContext = Depends(moderator_account_auth),
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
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
        "ok": not failed,
        "message": "; ".join(parts),
        "item": serializers.serialize_moderation_digest(week_key),
    }

@router.post("/api/moderation/digests/{week_key}/review")
def moderation_digest_review_again(
    week_key: str,
    payload: ReviewAgainRequest,
    auth: AuthContext = Depends(moderator_auth),
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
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
        raise moderation_error(detail) from exc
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
        "item": serializers.serialize_moderation_digest(week_key),
    }

@router.get(
    "/api/moderation/digests/{week_key}/images",
    dependencies=[Depends(moderator_auth)],
)
def moderation_digest_images(
    week_key: str,
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, object]:
    row = service.db.conn.execute(
        "SELECT week_key FROM weekly_summaries WHERE week_key = ?",
        (week_key,),
    ).fetchone()
    if row is None:
        raise moderation_error("digest not found")
    return serializers.cover_history(IMAGE_OWNER_DIGEST, digest_material_key(week_key))
