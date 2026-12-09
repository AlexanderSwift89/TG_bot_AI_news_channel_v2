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

from app.api.deps import get_serializers, get_service
from app.api.errors import moderation_error
from app.api.owner_scope import ADMIN_SCOPE, MODERATOR_SCOPE, SIGNED_SCOPE, OwnerScope
from app.api.requests import DraftEditRequest, ModerationActionRequest, ReviewAgainRequest, SelectCoverRequest
from app.api.serializers import Serializers
from app.calendar_logic import week_key_for_date
from app.service import IMAGE_OWNER_DIGEST, AINewsService

router = APIRouter()


def moderation_week_keys(
    service: AINewsService, owner_account_id: str | None = None, limit: int = 20
) -> list[str]:
    """Weeks this owner can work with: a week of their material, or a stored digest.

    The administrator's material is the public site, so their weeks come from
    the published posts; a moderator's come from the posts they approved. Either
    way a week that already has their digest is listed even if the material
    behind it has since gone.
    """
    keys: set[str] = set()
    own = owner_account_id or service.admin_account_id
    if own == service.admin_account_id:
        candidates = [
            str(row["post_date"])
            for row in service.db.conn.execute(
                "SELECT DISTINCT post_date FROM published_posts WHERE visibility = 'public'"
            ).fetchall()
        ]
    else:
        candidates = [
            str(row["scheduled_post_date"])
            for row in service.db.conn.execute(
                "SELECT DISTINCT scheduled_post_date FROM post_drafts "
                "WHERE owner_account_id = ? AND state = 'approved' AND scheduled_post_date IS NOT NULL",
                (own,),
            ).fetchall()
        ]
    for value in candidates:
        try:
            post_date = date.fromisoformat(value)
        except (TypeError, ValueError):
            continue
        if post_date.weekday() <= 5:
            keys.add(week_key_for_date(post_date).isoformat())
    # `IS ?` rather than `= ?` so that a database with no administrator at all --
    # a legacy fixture, where `own` is None -- matches the ownerless rows instead
    # of nothing. The second clause gives the administrator the rows that predate
    # the owner model and have not been adopted yet.
    for row in service.db.conn.execute(
        "SELECT week_key FROM weekly_summaries WHERE owner_account_id IS ? "
        "OR (? IS ? AND owner_account_id IS NULL)",
        (own, own, service.admin_account_id),
    ).fetchall():
        try:
            digest_key = date.fromisoformat(row["week_key"])
        except (TypeError, ValueError):
            continue
        if digest_key.weekday() == 6:
            keys.add(digest_key.isoformat())
    return sorted(keys, reverse=True)[:limit]


def moderation_digest_keys(
    service: AINewsService, scope: OwnerScope, limit: int = 20
) -> list[tuple[str, str | None]]:
    """The `(week, owner)` pairs the desk lists for this scope.

    One item per digest, not per week: two owners' digests of one week are two
    rows of the list. `?owner=all` -- the administrator looking at everybody --
    lists every stored digest plus their own buildable weeks.
    """
    if not scope.all:
        return [(week, scope.viewing) for week in moderation_week_keys(service, scope.viewing, limit)]
    pairs: list[tuple[str, str | None]] = []
    seen: set[tuple[str, str | None]] = set()
    for row in service.db.conn.execute(
        "SELECT week_key, owner_account_id FROM weekly_summaries ORDER BY week_key DESC"
    ).fetchall():
        owner = str(row["owner_account_id"]) if row["owner_account_id"] else service.admin_account_id
        pair = (str(row["week_key"]), owner)
        if pair not in seen:
            seen.add(pair)
            pairs.append(pair)
    for week in moderation_week_keys(service, service.admin_account_id, limit):
        pair = (week, service.admin_account_id)
        if pair not in seen:
            seen.add(pair)
            pairs.append(pair)
    return sorted(pairs, key=lambda item: item[0], reverse=True)[:limit]

@router.get("/api/moderation/digests")
def moderation_digests(
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, object]:
    return {
        "items": [
            serializers.serialize_moderation_digest(week, owner)
            for week, owner in moderation_digest_keys(service, scope)
        ]
    }

def _digest_action_response(
    week_key: str,
    action: str,
    payload: ModerationActionRequest,
    scope: OwnerScope,
    service: AINewsService,
    serializers: Serializers,
) -> dict[str, object]:
    request_id = payload.request_id or f"web-digest-{action}-{time_ns()}"
    owner = owner_of(scope)
    actor = scope.auth.audit_actor
    try:
        if action in {"approve", "reject", "reopen"}:
            service.moderate_weekly_digest(
                week_key=week_key,
                request_id=request_id,
                action=action,
                actor=actor,
                comment_text=payload.comment_text,
                owner_account_id=owner,
            )
        elif action == "publish":
            service.publish_weekly_digest(week_key, request_id, actor, owner)
        elif action == "unpublish":
            service.unpublish_weekly_digest(week_key, request_id, actor, owner)
        elif action == "hide":
            service.hide_weekly_digest(week_key, request_id, actor, owner)
        elif action == "restore":
            service.restore_weekly_digest(week_key, request_id, actor, owner)
        else:
            raise ValueError("unsupported action")
    except ValueError as exc:
        detail = str(exc)
        raise moderation_error(detail) from exc
    return {
        "request_id": request_id,
        "action": action,
        "message": f"digest action '{action}' completed",
        "item": serializers.serialize_moderation_digest(week_key, owner),
    }


def owner_of(scope: OwnerScope) -> str | None:
    """The one owner a digest action is about.

    An action changes one digest, and `?owner=all` names none: the console sends
    the owner of the row it is showing, and a request without one acts on the
    asker's own digest.
    """

    if scope.all:
        raise moderation_error("a digest action names one owner")
    return scope.viewing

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
        scope_of = ADMIN_SCOPE
    elif action in SIGNED_DECISIONS:
        scope_of = SIGNED_SCOPE
    else:
        scope_of = MODERATOR_SCOPE

    @router.post(f"/api/moderation/digests/{{week_key}}/{action}")
    def _digest_state_route(
        week_key: str,
        payload: ModerationActionRequest,
        scope: OwnerScope = Depends(scope_of),
        service: AINewsService = Depends(get_service),
        serializers: Serializers = Depends(get_serializers),
    ) -> dict[str, object]:
        return _digest_action_response(week_key, action, payload, scope, service, serializers)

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
        scope: OwnerScope = Depends(MODERATOR_SCOPE),
        service: AINewsService = Depends(get_service),
        serializers: Serializers = Depends(get_serializers),
    ) -> dict[str, object]:
        request_id = payload.request_id or f"web-digest-{suffix}-{time_ns()}"
        owner = owner_of(scope)
        try:
            result = getattr(service, method)(
                week_key=week_key,
                request_id=request_id,
                actor=scope.auth.audit_actor,
                comment_text=payload.comment_text,
                owner_account_id=owner,
            )
        except ValueError as exc:
            detail = str(exc)
            raise moderation_error(detail) from exc
        return {
            "request_id": request_id,
            "action": action,
            "message": message(week_key),
            "item": serializers.serialize_moderation_digest(str(result["week_key"]), owner),
        }

    _digest_rebuild_route.__name__ = f"moderation_digest_{suffix.replace('-', '_')}"


for _suffix, _method, _action, _message in DIGEST_REBUILDS:
    _register_digest_rebuild(_suffix, _method, _action, _message)

@router.post("/api/moderation/digests/{week_key}/select-image")
def moderation_digest_select_image(
    week_key: str,
    payload: SelectCoverRequest,
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, object]:
    """Switch the digest to a cover it already has."""

    request_id = payload.request_id or f"web-digest-select-image-{time_ns()}"
    owner = owner_of(scope)
    try:
        result = service.select_digest_cover(
            week_key=week_key,
            image_id=payload.image_id,
            request_id=request_id,
            actor=scope.auth.audit_actor,
            comment_text=payload.comment_text,
            owner_account_id=owner,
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
        "item": serializers.serialize_moderation_digest(week_key, owner),
    }

@router.post("/api/moderation/digests/{week_key}/edit")
def moderation_digest_edit(
    week_key: str,
    payload: DraftEditRequest,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, object]:
    """Save a moderator's corrections to the Sunday digest."""

    request_id = payload.request_id or f"web-digest-edit-{time_ns()}"
    owner = owner_of(scope)
    try:
        result = service.edit_weekly_digest(
            week_key=week_key,
            request_id=request_id,
            actor=scope.auth.audit_actor,
            owner_account_id=owner,
            body_ru=payload.body_ru,
            body_en=payload.body_en,
            text_guidance=payload.text_guidance,
            image_guidance=payload.image_guidance,
            image_prompt=payload.image_prompt,
            policy_notes=payload.policy_notes_edits(),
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
    if result["policy_notes_changed"]:
        parts.append("the footnotes were updated")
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
        "item": serializers.serialize_moderation_digest(week_key, owner),
    }

@router.post("/api/moderation/digests/{week_key}/review")
def moderation_digest_review_again(
    week_key: str,
    payload: ReviewAgainRequest,
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, object]:
    request_id = payload.request_id or f"web-digest-review-{time_ns()}"
    owner = owner_of(scope)
    try:
        result = service.review_weekly_digest_again(
            week_key=week_key,
            request_id=request_id,
            actor=scope.auth.audit_actor,
            rounds=payload.rounds,
            comment_text=payload.comment_text,
            owner_account_id=owner,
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
        "item": serializers.serialize_moderation_digest(week_key, owner),
    }

@router.get("/api/moderation/digests/{week_key}/images")
def moderation_digest_images(
    week_key: str,
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, object]:
    digest_id = service.digest_key(week_key, owner_of(scope))
    row = service.db.conn.execute(
        "SELECT week_key FROM weekly_summaries WHERE digest_id = ?",
        (digest_id,),
    ).fetchone()
    if row is None:
        raise moderation_error("digest not found")
    return serializers.cover_history(IMAGE_OWNER_DIGEST, digest_id)
