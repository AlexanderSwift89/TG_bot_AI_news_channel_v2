"""Publication surfaces: accounts, per-surface versions, publications, the dispatch pass.

Extracted from `build_app()` as written. `settings` and `service` arrive through
`Depends` from `app.state`; the gates come from `app.api.auth` and stay on the
routes (the auth matrix inventory cannot see a gate passed to `include_router`).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from time import time_ns
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.auth import moderator_auth, verify_browser_origin
from app.api.deps import get_service, get_settings
from app.api.errors import moderation_error
from app.api.owner_scope import MODERATOR_SCOPE, SIGNED_SCOPE, OwnerScope
from app.api.requests import MAX_PUBLISH_AT_CHARS, MAX_REQUEST_ID_CHARS
from app.config import Settings
from app.service import (
    MAX_MANUAL_BODY_CHARS,
    MAX_MANUAL_REVIEW_ROUNDS,
    MAX_MANUAL_SCHEDULE_DAYS,
    AINewsService,
)
from app.surface_secrets import SurfaceSecretError
from app.surfaces.base import SURFACE_KINDS, SurfaceError
from app.surfaces.dzen import MAX_TITLE_CHARS
from app.time_utils import parse_local_datetime, utc_now_naive

SURFACE_ERRORS = (ValueError, SurfaceError, SurfaceSecretError)

# Bounds of what the channel forms send (form-input-contracts-v1). A channel
# kind has at most three fields today; 32 leaves room for new kinds and none
# for a megabyte of keys written under the database lock. Values carry only an
# upper bound: the credentials form sends every non-secret field, and Dzen's
# optional channel URL and author name arrive as "".
SURFACE_FIELDS_MAX = 32
SURFACE_FIELD_KEY_MAX = 64
SURFACE_CONFIG_VALUE_MAX = 2048
SURFACE_SECRET_VALUE_MAX = 4096
SURFACE_IMAGE_URL_MAX = 2048
# A surface id is a uuid4 hex (32); one request names at most every channel.
SURFACE_ID_MAX = 64
SURFACE_IDS_MAX = 64
# The slug of a showcase is at most 40 characters; the field takes a little
# more so that a slug slightly too long gets the desk's own refusal.
CHANNEL_SHOWCASE_SLUG_FIELD_MAX = 64

_FieldKey = Annotated[str, Field(min_length=1, max_length=SURFACE_FIELD_KEY_MAX)]
_ConfigValue = Annotated[str, Field(max_length=SURFACE_CONFIG_VALUE_MAX)]
_SecretValue = Annotated[str, Field(max_length=SURFACE_SECRET_VALUE_MAX)]
_SurfaceId = Annotated[str, Field(max_length=SURFACE_ID_MAX)]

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
    config: dict[_FieldKey, _ConfigValue] = Field(default_factory=dict, max_length=SURFACE_FIELDS_MAX)
    secrets: dict[_FieldKey, _SecretValue] | None = Field(default=None, max_length=SURFACE_FIELDS_MAX)


class SurfaceContentRequest(BaseModel):
    """A per-surface version of a material. Empty strings clear an override.

    The title is bounded by the longest headline a channel takes (Dzen's), the
    body like the desk's own edit form.
    """

    entity_kind: str = Field(default="post", pattern="^(post|digest)$")
    title: str | None = Field(default=None, max_length=MAX_TITLE_CHARS)
    body: str | None = Field(default=None, max_length=MAX_MANUAL_BODY_CHARS)
    image_url: str | None = Field(default=None, max_length=SURFACE_IMAGE_URL_MAX)


class SurfaceReviewRequest(BaseModel):
    """Extra messenger editorial cycles on a saved Telegram/MAX version."""

    entity_kind: str = Field(default="post", pattern="^(post|digest)$")
    rounds: int = Field(default=1, ge=1, le=MAX_MANUAL_REVIEW_ROUNDS)
    request_id: str | None = Field(default=None, max_length=MAX_REQUEST_ID_CHARS)


class ChannelShowcaseRequest(BaseModel):
    """A change to a channel's showcase; an absent field keeps its value.

    The slug is bounded loosely here and validated by the desk
    (`app/channel_showcase.py`), so a malformed one is refused with
    `showcase_slug_invalid` rather than a generic validation error.
    """

    slug: str | None = Field(default=None, max_length=CHANNEL_SHOWCASE_SLUG_FIELD_MAX)
    enabled: bool | None = None


class SurfacePublishRequest(BaseModel):
    """Publish or schedule on one or more surfaces.

    `surface_ids` empty means every enabled surface -- the "опубликовать везде"
    case. `publish_at` absent means now; present, it is a local wall-clock value
    in the service `TIMEZONE`, like `SchedulePublicationRequest`, and it is held
    to the same window: after now, within `MAX_MANUAL_SCHEDULE_DAYS`.
    """

    entity_kind: str = Field(default="post", pattern="^(post|digest)$")
    surface_ids: list[_SurfaceId] = Field(default_factory=list, max_length=SURFACE_IDS_MAX)
    publish_at: str | None = Field(default=None, max_length=MAX_PUBLISH_AT_CHARS)
    request_id: str | None = Field(default=None, max_length=MAX_REQUEST_ID_CHARS)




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


def _publication_moment(publish_at: str, timezone: str) -> datetime:
    """The naive-UTC moment a surface publication is scheduled for.

    The desk's window (`SitePublisher.schedule_publication`): after now and
    within `MAX_MANUAL_SCHEDULE_DAYS`, refused as `publish_time_invalid` and
    checked before anything is scheduled. A year the zone cannot shift into UTC
    (`0001-01-01`) raises `OverflowError`, not `ValueError`, and would
    otherwise be a 500.
    """

    try:
        moment = parse_local_datetime(publish_at, timezone)
    except (ValueError, OverflowError) as exc:
        raise moderation_error(
            "publish time must be a local moment in YYYY-MM-DDTHH:MM format"
        ) from exc
    now = utc_now_naive()
    if moment <= now:
        raise moderation_error("publish time must be in the future")
    if moment > now + timedelta(days=MAX_MANUAL_SCHEDULE_DAYS):
        raise moderation_error(
            f"publish time must be within {MAX_MANUAL_SCHEDULE_DAYS} days from now"
        )
    return moment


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
    owner = _owner(scope)
    surfaces = service.surfaces.list_accounts(owner)
    # Whether the console offers «Витрина» on a row (channel-showcase-v1).
    # Computed here rather than in `serialize_account`, which the surface
    # service's credential paths share: this list is readable by the shared
    # operations token, so it says only *whether* -- the address itself is
    # behind the named-person gate of `/showcase`.
    listed_owner = owner or service.admin_account_id
    for entry in surfaces:
        entry["showcase_eligible"] = service.channel_showcases.eligible(str(entry["kind"]), listed_owner)
    return {
        "surfaces": surfaces,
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

# --- The showcase of a channel (channel-showcase-v1) ---------------------
#
# The answer carries the capability URL, so all three are `SIGNED_SCOPE`: the
# channel's owner, or the administrator through `?owner=`, never the shared
# operations token. Somebody else's channel is a 404 through `_own_surface`,
# before the desk is asked; a channel that cannot have a showcase (the
# administrator's own, Dzen) is the desk's `showcase not available`, a 404 too.
# The desk reads the channel row itself, under its own lock. Reading creates
# the showcase, enabled, the first time (design D5).

@router.get("/api/surfaces/{surface_id}/showcase")
def read_channel_showcase(
    surface_id: str,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    _own_surface(service, scope, surface_id)
    try:
        return service.channel_showcases.describe(surface_id, scope.auth.audit_actor)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc

@router.patch("/api/surfaces/{surface_id}/showcase")
def update_channel_showcase(
    surface_id: str,
    payload: ChannelShowcaseRequest,
    request: Request,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    verify_browser_origin(request)
    _own_surface(service, scope, surface_id)
    try:
        return service.channel_showcases.update(
            surface_id, slug=payload.slug, enabled=payload.enabled, actor=scope.auth.audit_actor,
        )
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc

@router.post("/api/surfaces/{surface_id}/showcase/rotate")
def rotate_channel_showcase(
    surface_id: str,
    request: Request,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """A new link for the showcase; every link sent so far stops opening at once."""

    verify_browser_origin(request)
    _own_surface(service, scope, surface_id)
    try:
        return service.channel_showcases.rotate(surface_id, scope.auth.audit_actor)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc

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
        moment = _publication_moment(payload.publish_at, settings.timezone)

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

