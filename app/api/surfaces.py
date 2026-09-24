"""Publication surfaces: accounts, per-surface versions, publications, the dispatch pass.

Extracted from `build_app()` as written. `settings` and `service` arrive through
`Depends` from `app.state`; the gates come from `app.api.auth` and stay on the
routes (the auth matrix inventory cannot see a gate passed to `include_router`).
"""

from __future__ import annotations

from time import time_ns

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.auth import moderator_auth, verify_browser_origin
from app.api.deps import get_service, get_settings
from app.api.errors import moderation_error
from app.api.owner_scope import MODERATOR_SCOPE, SIGNED_SCOPE, OwnerScope
from app.config import Settings
from app.service import MAX_MANUAL_REVIEW_ROUNDS, AINewsService
from app.surface_secrets import SurfaceSecretError
from app.surfaces.base import SURFACE_KINDS, SurfaceError
from app.time_utils import parse_local_datetime, utc_now_naive

SURFACE_ERRORS = (ValueError, SurfaceError, SurfaceSecretError)

router = APIRouter()


class SurfaceAccountRequest(BaseModel):
    """A publication surface as the credential form sends it.

    `secrets` absent means "keep what is stored". The form cannot display a
    secret, so it cannot send one back unchanged, and reading an empty field as
    a deletion would wipe a working bot token every time someone corrected the
    channel name next to it.
    """

    kind: str = Field(min_length=2, max_length=32)
    title: str = Field(min_length=1, max_length=120)
    enabled: bool = True
    config: dict[str, str] = Field(default_factory=dict)
    secrets: dict[str, str] | None = None


class SurfaceContentRequest(BaseModel):
    """A per-surface version of a material. Empty strings clear an override."""

    entity_kind: str = Field(default="post", pattern="^(post|digest)$")
    title: str | None = None
    body: str | None = None
    image_url: str | None = None


class SurfaceReviewRequest(BaseModel):
    """Extra messenger editorial cycles on a saved Telegram/MAX version."""

    entity_kind: str = Field(default="post", pattern="^(post|digest)$")
    rounds: int = Field(default=1, ge=1, le=MAX_MANUAL_REVIEW_ROUNDS)
    request_id: str | None = None


class SurfacePublishRequest(BaseModel):
    """Publish or schedule on one or more surfaces.

    `surface_ids` empty means every enabled surface -- the "опубликовать везде"
    case. `publish_at` absent means now; present, it is a local wall-clock value
    in the service `TIMEZONE`, like `SchedulePublicationRequest`.
    """

    entity_kind: str = Field(default="post", pattern="^(post|digest)$")
    surface_ids: list[str] = Field(default_factory=list)
    publish_at: str | None = None
    request_id: str | None = None




# --- Publication surfaces ---------------------------------------------
#
# Two gates, on purpose. Credentials are `admin_auth`: an outbound bot token
# is a service-wide secret whose blast radius is the channel itself, the same
# class as an account role. Publishing to a surface is `moderator_auth`,
# exactly like the Publish button that already exists -- deciding what goes
# out is editorial work, holding the key to the channel is not.
#
# Everything that changes what a channel shows -- a version, an adaptation,
# a publication, its cancellation or retraction -- is `moderator_account_auth`:
# a named person, never the shared operations token. `/ops/surfaces/dispatch`
# stays on the token: it runs the pass, it decides nothing.

def _surface_error(exc: Exception) -> HTTPException:
    return moderation_error(str(exc))


def _owner(scope: OwnerScope) -> str | None:
    """The one owner this request is about.

    A channel belongs to somebody, so `?owner=all` names nobody to attach it to
    or to bill for it.
    """

    if scope.all:
        raise moderation_error("a surface belongs to one owner")
    return scope.viewing


def _own_surface(service: AINewsService, scope: OwnerScope, surface_id: str) -> None:
    """Refuse a channel that is not this owner's, as if it did not exist.

    Somebody else's channel is not a forbidden channel: answering 403 would
    confirm that the identifier belongs to someone.
    """

    if service.surfaces.account_of_owner(surface_id, _owner(scope)) is None:
        raise moderation_error("surface not found")


def _own_material(
    service: AINewsService, scope: OwnerScope, entity_kind: str, entity_key: str
) -> None:
    """Refuse material that is not this owner's, by the same rule.

    Without this a moderator could name the administrator's draft and be shown
    the administrator's channels through it.
    """

    if scope.all:
        return
    if service.surfaces.owner_of_material(entity_kind, entity_key) != _owner(scope):
        raise moderation_error("material not found")

@router.get("/api/surfaces")
def list_surfaces(
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    settings: Settings = Depends(get_settings),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    return {
        "surfaces": service.surfaces.list_accounts(_owner(scope)),
        "kinds": [
            {
                "kind": spec.kind,
                "title_ru": spec.title_ru,
                "title_en": spec.title_en,
                "delivery": spec.delivery,
                "body_limit": spec.body_limit,
                "adapt_budget": spec.adapt_budget,
                "secret_fields": [
                    {
                        "name": f.name, "label_ru": f.label_ru, "label_en": f.label_en,
                        "secret": True, "required": f.required, "placeholder": f.placeholder,
                    }
                    for f in spec.secret_fields
                ],
                "config_fields": [
                    {
                        "name": f.name, "label_ru": f.label_ru, "label_en": f.label_en,
                        "secret": False, "required": f.required, "placeholder": f.placeholder,
                    }
                    for f in spec.config_fields
                ],
            }
            for spec in SURFACE_KINDS.values()
        ],
        "enabled": settings.surfaces_enabled,
        # Whether a credential can be stored at all. The form is useless
        # without it, so the console reads this instead of discovering the
        # problem when a save fails with the token already typed in.
        "storage_ready": not service.surfaces.storage_problem(),
        "storage_problem": service.surfaces.storage_problem(),
    }

@router.post("/api/surfaces")
def create_surface(
    payload: SurfaceAccountRequest,
    request: Request,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """Attach a channel. It belongs to whoever attached it.

    A named person, never the shared operations token: a channel carries a
    credential, and what goes out through it is that owner's material.
    """

    verify_browser_origin(request)
    try:
        return service.surfaces.save_account(
            surface_id=None, kind=payload.kind, title=payload.title,
            enabled=payload.enabled, config=payload.config,
            secrets=payload.secrets, actor=scope.auth.audit_actor,
            owner_account_id=_owner(scope),
        )
    except SURFACE_ERRORS as exc:
        raise _surface_error(exc) from exc

@router.patch("/api/surfaces/{surface_id}")
def update_surface(
    surface_id: str,
    payload: SurfaceAccountRequest,
    request: Request,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    verify_browser_origin(request)
    _own_surface(service, scope, surface_id)
    try:
        return service.surfaces.save_account(
            surface_id=surface_id, kind=payload.kind, title=payload.title,
            enabled=payload.enabled, config=payload.config,
            secrets=payload.secrets, actor=scope.auth.audit_actor,
            owner_account_id=_owner(scope),
        )
    except SURFACE_ERRORS as exc:
        raise _surface_error(exc) from exc

@router.delete("/api/surfaces/{surface_id}")
def delete_surface(
    surface_id: str,
    request: Request,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, str]:
    verify_browser_origin(request)
    _own_surface(service, scope, surface_id)
    try:
        service.surfaces.delete_account(surface_id, scope.auth.audit_actor)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"surface_id": surface_id, "state": "deleted"}

@router.post("/api/surfaces/{surface_id}/check")
def check_surface(
    surface_id: str,
    request: Request,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    verify_browser_origin(request)
    _own_surface(service, scope, surface_id)
    try:
        return service.surfaces.check_account(surface_id, scope.auth.audit_actor)
    except SURFACE_ERRORS as exc:
        raise _surface_error(exc) from exc

@router.get("/api/moderation/{entity_key}/surfaces")
def entity_surfaces(
    entity_key: str,
    entity_kind: str = "post",
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    _own_material(service, scope, entity_kind, entity_key)
    try:
        return {
            "entity_kind": entity_kind,
            "entity_key": entity_key,
            "surfaces": service.surfaces.describe_all(entity_kind, entity_key),
            # The automatic adaptation of this material, if one was queued
            # since the process started: the console draws its progress
            # from `done`/`total` and polls while `status` is pending or
            # running.
            "adaptation": service.surfaces.adaptation_status(entity_kind, entity_key),
        }
    except SURFACE_ERRORS as exc:
        raise _surface_error(exc) from exc

@router.put("/api/moderation/{entity_key}/surfaces/{surface_id}/content")
def save_surface_content(
    entity_key: str,
    surface_id: str,
    payload: SurfaceContentRequest,
    request: Request,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    verify_browser_origin(request)
    _own_material(service, scope, payload.entity_kind, entity_key)
    _own_surface(service, scope, surface_id)
    try:
        service.surfaces.ensure_own_version(surface_id)
        # An empty body is a request to inherit again, not a request to
        # publish nothing -- which is why it clears the row instead of
        # storing "".
        if not (payload.body or "").strip() and not (payload.title or "").strip():
            return service.surfaces.clear_override(
                surface_id=surface_id, entity_kind=payload.entity_kind,
                entity_key=entity_key,
            )
        return service.surfaces.save_override(
            surface_id=surface_id, entity_kind=payload.entity_kind, entity_key=entity_key,
            title=payload.title or None, body=payload.body or None,
            image_url=payload.image_url or None,
            adapted_by="manual", actor=scope.auth.audit_actor,
        )
    except SURFACE_ERRORS as exc:
        raise _surface_error(exc) from exc

@router.post("/api/moderation/{entity_key}/surfaces/{surface_id}/adapt")
def adapt_surface_content(
    entity_key: str,
    surface_id: str,
    payload: SurfaceContentRequest,
    request: Request,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    verify_browser_origin(request)
    _own_material(service, scope, payload.entity_kind, entity_key)
    _own_surface(service, scope, surface_id)
    try:
        return service.surfaces.adapt(
            surface_id=surface_id, entity_kind=payload.entity_kind,
            entity_key=entity_key, actor=scope.auth.audit_actor,
        )
    except SURFACE_ERRORS as exc:
        raise _surface_error(exc) from exc

@router.post("/api/moderation/{entity_key}/surfaces/{surface_id}/review")
def review_surface_content(
    entity_key: str,
    surface_id: str,
    payload: SurfaceReviewRequest,
    request: Request,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    verify_browser_origin(request)
    _own_material(service, scope, payload.entity_kind, entity_key)
    _own_surface(service, scope, surface_id)
    request_id = payload.request_id or f"web-surface-review-{time_ns()}"
    try:
        result = service.surfaces.review(
            surface_id=surface_id,
            entity_kind=payload.entity_kind,
            entity_key=entity_key,
            actor=scope.auth.audit_actor,
            rounds=payload.rounds,
            request_id=request_id,
        )
    except SURFACE_ERRORS as exc:
        raise _surface_error(exc) from exc
    if result.get("body_changed"):
        message = (
            f"editorial review ran {result['rounds']} round(s); the version was revised"
        )
    else:
        message = (
            f"editorial review ran {result['rounds']} round(s); the editor left the text as it was"
        )
    return {
        **result,
        "request_id": request_id,
        "action": "review",
        "message": message,
    }

@router.post("/api/moderation/{entity_key}/surfaces/publish")
def publish_to_surfaces(
    entity_key: str,
    payload: SurfacePublishRequest,
    request: Request,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Publish or schedule on one, several, or every enabled surface.

    The single-surface button and "опубликовать везде" are the same route
    with a different `surface_ids`: one list, one moment, one transaction.
    Delivery stays per surface -- a Telegram failure must not stop a Dzen
    publication of the same post -- so the response reports each separately.
    """

    verify_browser_origin(request)
    _own_material(service, scope, payload.entity_kind, entity_key)
    # A retried click is the same click: the answer already given to this
    # request id is returned instead of a second delivery.
    request_key = f"{entity_key}:{payload.request_id}" if payload.request_id else ""
    remembered = service.surfaces.recall_request(request_key)
    if remembered is not None:
        return remembered
    # An explicit list is checked one by one: the fan-out defaults to this
    # material's own surfaces, but a named channel of somebody else's must not
    # become a delivery (invariant I-3; the service refuses it again).
    for surface_id in payload.surface_ids or []:
        _own_surface(service, scope, surface_id)
    targets = payload.surface_ids or [
        entry["surface_id"]
        for entry in service.surfaces.describe_all(payload.entity_kind, entity_key)
    ]
    if not targets:
        raise HTTPException(status_code=400, detail="no enabled surfaces to publish to")

    moment = None
    if payload.publish_at:
        try:
            moment = parse_local_datetime(payload.publish_at, settings.timezone)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if moment <= utc_now_naive():
            raise HTTPException(status_code=400, detail="publish time must be in the future")

    try:
        if moment is not None:
            results = service.surfaces.schedule_many(
                surface_ids=targets, entity_kind=payload.entity_kind,
                entity_key=entity_key, publish_at=moment,
            )
        else:
            results = [
                service.surfaces.publish_now(
                    surface_id=surface_id, entity_kind=payload.entity_kind,
                    entity_key=entity_key, actor=scope.auth.audit_actor,
                )
                for surface_id in targets
            ]
    except SURFACE_ERRORS as exc:
        raise _surface_error(exc) from exc
    answer = {"entity_key": entity_key, "surfaces": results}
    service.surfaces.remember_request(request_key, answer)
    return answer

@router.post("/api/moderation/{entity_key}/surfaces/{surface_id}/unschedule")
def unschedule_surface(
    entity_key: str,
    surface_id: str,
    payload: SurfaceContentRequest,
    request: Request,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    verify_browser_origin(request)
    _own_material(service, scope, payload.entity_kind, entity_key)
    _own_surface(service, scope, surface_id)
    try:
        return service.surfaces.unschedule(
            surface_id=surface_id, entity_kind=payload.entity_kind, entity_key=entity_key
        )
    except SURFACE_ERRORS as exc:
        raise _surface_error(exc) from exc

@router.post("/api/moderation/{entity_key}/surfaces/{surface_id}/retract")
def retract_surface(
    entity_key: str,
    surface_id: str,
    payload: SurfaceContentRequest,
    request: Request,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    verify_browser_origin(request)
    _own_material(service, scope, payload.entity_kind, entity_key)
    _own_surface(service, scope, surface_id)
    try:
        return service.surfaces.retract(
            surface_id=surface_id, entity_kind=payload.entity_kind,
            entity_key=entity_key, actor=scope.auth.audit_actor,
        )
    except SURFACE_ERRORS as exc:
        raise _surface_error(exc) from exc

@router.post("/ops/surfaces/dispatch", dependencies=[Depends(moderator_auth)])
def ops_surfaces_dispatch(
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """The operational counterpart of `/ops/scheduler/tick` for surfaces.

    Separate from that route because the tick is `@synchronized` and this is
    deliberately not: driving surface delivery from inside it would hold
    `db.lock` across every outbound call.
    """

    return {"dispatched": service.surfaces.dispatch_due()}

