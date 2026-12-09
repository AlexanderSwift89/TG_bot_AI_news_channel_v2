"""What the moderator sets for the whole desk: schedule, quota, providers, presets, topics.

Extracted from `build_app()` as written. `settings` and `service` arrive through
`Depends` from `app.state`; the gates come from `app.api.auth` and stay on the
routes. Every setting here is stored in `runtime_settings` and survives a
restart; the `.env` value is only the seed a reset returns to.

The sources of an owner's day are here too -- their feeds (step DS-0b.1) and
the top-up of a short day with AI material (step DS-0b.2) -- but they are the
administrator's to set, not the owner's: those routes are `ADMIN_SCOPE`, a
named administrator reaching the owner through `?owner=`.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.api.auth import moderator_auth
from app.api.deps import get_service, get_settings
from app.api.errors import moderation_error
from app.api.owner_scope import ADMIN_SCOPE, MODERATOR_SCOPE, SIGNED_SCOPE, OwnerScope
from app.api.requests import BodyLengthRequest
from app.config import Settings
from app.content_generation import generated_by_label, provider_label
from app.dedup import MAX_RU_PERCENT, MIN_RU_PERCENT
from app.discovery.policy.catalogue import CATALOGUE
from app.discovery.policy.topic_level import TopicRefused
from app.generation_models import merged_catalogue
from app.service import AINewsService

# A rubric the topic policy refuses (step DS-1.5, clarification U-4): the plan
# is not saved. The code is the contract; `detail` is the moderator's sentence
# in Russian, as every other refusal of a plan is, and `refusal` carries the
# category, its reason in both languages and the number of the decision for the
# console of step 1.8 -- never the words of the rubric (POL-02).
CODE_TOPIC_REFUSED = "topic_refused"

# Tier 2 of narrowing the operations token (registry N-12): an editorial
# decision that changes what the site shows -- and the desk's own settings --
# is taken by a named person. `moderator_account_auth` refuses the shared
# `X-Moderator-Token`; the break-glass path stays `/ops/publish-approved`,
# which publishes only what a person has already approved.

router = APIRouter()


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


class GenerationPresetRequest(BaseModel):
    """One tuning preset, as the console submits it.

    Deliberately loose about parameter values: bounds live in one table in
    `app.generation_profile`, and `validate_profile_payload()` is what enforces
    them, because its refusal is written in Russian for the moderator to read.
    Duplicating the ranges here would give the same field two ceilings and one
    English error message nobody asked for.
    """

    id: str = Field(min_length=2, max_length=40)
    name: str = Field(min_length=1, max_length=40)
    content_provider: str = Field(default="", max_length=32)
    content_model: str = Field(default="", max_length=64)
    image_provider: str = Field(default="", max_length=32)
    image_model: str = Field(default="", max_length=64)
    text_params: dict[str, object] = Field(default_factory=dict)
    image_params: dict[str, object] = Field(default_factory=dict)
    apply_text: bool = True
    apply_image: bool = True
    created_at: str = Field(default="", max_length=32)
    updated_at: str = Field(default="", max_length=32)


class GenerationProfileRequest(BaseModel):
    """The whole preset document, submitted at once.

    Replaced wholesale rather than patched, for the reason `TopicPlanRequest` is:
    `active_preset_id` and the list have to stay consistent, and a partial write
    could leave the active preset pointing at something the same request removed.
    """

    active_preset_id: str = Field(default="default", min_length=1, max_length=40)
    presets: list[GenerationPresetRequest] = Field(default_factory=list)


class ActivatePresetRequest(BaseModel):
    """Switching presets, without resending the list."""

    preset_id: str = Field(min_length=1, max_length=40)


class TopicDefinitionRequest(BaseModel):
    """One rubric in the moderator's catalogue."""

    slug: str = Field(min_length=1, max_length=40)
    label_ru: str = Field(min_length=1, max_length=80)
    label_en: str = Field(default="", max_length=80)
    keywords: list[str] = Field(default_factory=list)


class ScheduleAutomationRequest(BaseModel):
    """Whether the scheduler works this owner's desk by itself."""

    enabled: bool


class TopicPlanRequest(BaseModel):
    """The whole plan, submitted as one document.

    The plan is replaced wholesale rather than patched field by field: the weekday
    schedule and the catalogue have to stay consistent, and a partial update could
    leave a day pointing at a topic the same request deleted. `schedule` maps a
    `date.weekday()` index (0-4, Monday-Friday) to a slug present in `topics`.
    """

    topics: list[TopicDefinitionRequest] = Field(min_length=1)
    schedule: dict[str, str]


class SourceFeedsRequest(BaseModel):
    """An owner's own feeds, the whole list at once; an empty list -- back to `RSS_URLS`.

    Required, so a body that forgot the key is a 422 rather than a reset. The
    bounds only cap the request: what a feed address may be, and how many an
    owner may have, is `validate_source_feeds`'s, whose refusal names the line
    (`source_feeds_invalid`).
    """

    feeds: list[Annotated[str, Field(max_length=4096)]] = Field(max_length=200)


class AiTopUpRequest(BaseModel):
    """Whether a short day of the owner is topped up with other AI material."""

    enabled: bool



def owner_of(scope: OwnerScope) -> str | None:
    """The one owner this settings request is about.

    A card and a save each belong to somebody: there is no union of two
    publication times, and `?owner=all` under a save would have to pick one
    owner silently. The console disables the forms while the selector says
    "all"; this is what happens if it asks anyway.
    """

    if scope.all:
        raise moderation_error("settings are read and saved for one owner")
    return scope.viewing


def serialize_provider_settings(payload: dict[str, object]) -> dict[str, object]:
    """Add display labels so the console can render the choices as they appear in posts."""
    content_provider = str(payload["effective_content_provider"])
    image_provider = str(payload["effective_image_provider"])

    def with_labels(options: object) -> list[dict[str, object]]:
        items = options if isinstance(options, list) else []
        return [
            {
                "value": item["value"],
                "label": provider_label(item["value"]),
                "available": item["available"],
                # The model id is computed by the owner's settings, which know
                # whose preset it is: the generator carries whoever generated
                # last (`docs/platform/adr/ADR-002-single-generator-owner-settings.md`).
                "model": item.get("model", ""),
            }
            for item in items
            if isinstance(item, dict)
        ]

    return {
        **payload,
        "content_options": with_labels(payload.get("content_options")),
        "image_options": with_labels(payload.get("image_options")),
        "generated_by": generated_by_label(content_provider, image_provider),
    }

@router.get("/api/moderation/schedule")
def moderation_publication_schedule(
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    return service.editorial_for(owner_of(scope)).publication_schedule()

@router.post("/api/moderation/schedule")
def moderation_schedule_update(
    payload: PublicationScheduleRequest,
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    try:
        result = service.editorial_for(owner_of(scope)).update_publish_time(
            payload.publish_time, actor=scope.auth.audit_actor
        )
    except ValueError as exc:
        detail = str(exc)
        raise moderation_error(detail) from exc
    return {"message": "publication time updated", **result}

@router.post("/api/moderation/schedule/reset")
def moderation_schedule_reset(
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    result = service.editorial_for(owner_of(scope)).reset_publish_time(actor=scope.auth.audit_actor)
    return {"message": "publication time restored from the configuration", **result}

@router.post("/api/moderation/schedule/automation")
def moderation_schedule_automation(
    payload: ScheduleAutomationRequest,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """Turn automatic publication of this owner's day on or off.

    A named person, not the shared token: this decides whether a desk starts
    spending on its own every morning. Switching on over an empty topic plan
    is a `409 topic_plan_empty`; switching off always goes through.
    """
    try:
        result = service.editorial_for(owner_of(scope)).update_daily_schedule(
            payload.enabled, actor=scope.auth.audit_actor
        )
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    return {"message": "daily schedule automation updated", **result}

@router.get("/api/moderation/quota")
def moderation_quota(
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    return service.editorial_for(owner_of(scope)).language_quota()

@router.post("/api/moderation/quota")
def moderation_quota_update(
    payload: LanguageQuotaRequest,
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    try:
        result = service.editorial_for(owner_of(scope)).update_language_quota(
            payload.ru_percent, actor=scope.auth.audit_actor
        )
    except ValueError as exc:
        detail = str(exc)
        raise moderation_error(detail) from exc
    return {"message": "language quota updated", **result}

@router.post("/api/moderation/quota/reset")
def moderation_quota_reset(
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    result = service.editorial_for(owner_of(scope)).reset_language_quota(actor=scope.auth.audit_actor)
    return {"message": "language quota restored from the configuration", **result}

@router.get("/api/moderation/body-length")
def moderation_body_length(
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    return service.editorial_for(owner_of(scope)).body_length_card()

@router.post("/api/moderation/body-length")
def moderation_body_length_update(
    payload: BodyLengthRequest,
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    try:
        result = service.editorial_for(owner_of(scope)).update_body_length(
            payload.min_chars, payload.max_chars, actor=scope.auth.audit_actor
        )
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    return {"message": "body length range updated", **result}

@router.post("/api/moderation/body-length/reset")
def moderation_body_length_reset(
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    result = service.editorial_for(owner_of(scope)).reset_body_length(actor=scope.auth.audit_actor)
    return {"message": "body length range restored from the configuration", **result}

@router.get("/api/moderation/providers")
def moderation_providers(
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    return serialize_provider_settings(service.editorial_for(owner_of(scope)).provider_settings())

@router.post("/api/moderation/providers")
def moderation_providers_update(
    payload: ProviderSettingsRequest,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    if payload.content_provider is None and payload.image_provider is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="content_provider or image_provider must be provided",
        )
    try:
        result = service.editorial_for(owner_of(scope)).update_provider_settings(
            content_provider=payload.content_provider,
            image_provider=payload.image_provider,
            actor=scope.auth.audit_actor,
        )
    except ValueError as exc:
        detail = str(exc)
        raise moderation_error(detail) from exc
    return {
        "message": "generation providers updated",
        **serialize_provider_settings(result),
    }

@router.get("/api/moderation/generation/profile")
def moderation_generation_profile(
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    return service.editorial_for(owner_of(scope)).generation_profile()

@router.post("/api/moderation/generation/profile")
def moderation_generation_profile_update(
    payload: GenerationProfileRequest,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    try:
        result = service.editorial_for(owner_of(scope)).update_generation_profile(
            payload.model_dump(),
            actor=scope.auth.audit_actor,
        )
    except ValueError as exc:
        # Every rejection from `validate_profile_payload()` is a fault in the
        # submitted document, and its message is written to be shown as-is.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    return {"message": "generation profile updated", **result}

@router.post("/api/moderation/generation/profile/activate")
def moderation_generation_profile_activate(
    payload: ActivatePresetRequest,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    try:
        result = service.editorial_for(owner_of(scope)).activate_generation_preset(
            payload.preset_id,
            actor=scope.auth.audit_actor,
        )
    except ValueError as exc:
        detail = str(exc)
        # A missing key is a state conflict the moderator can fix elsewhere;
        # anything else from here is a fault in the submitted preset id.
        error = moderation_error(detail)
        if not detail.endswith("has no API key configured"):
            error.status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
        raise error from exc
    return {"message": "generation preset activated", **result}

@router.post("/api/moderation/generation/profile/reset")
def moderation_generation_profile_reset(
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    return {
        "message": "generation profile reset to configuration defaults",
        **service.editorial_for(owner_of(scope)).reset_generation_profile(actor=scope.auth.audit_actor),
    }

@router.post("/api/moderation/generation/models/refresh", dependencies=[Depends(moderator_auth)])
def moderation_generation_models_refresh(
    settings: Settings = Depends(get_settings),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """Ask each provider what it serves right now. Persists nothing.

    Answers 200 even when a provider fails: a per-provider error map is more
    use than an all-or-nothing status, because one unreachable network is no
    reason to hide the other's models.
    """
    catalogue, errors = merged_catalogue(settings, service.generator)
    return {
        "message": "model catalogue refreshed",
        "model_options": catalogue,
        "errors": errors,
    }

def with_suspensions(service: AINewsService, owner: str | None, plan: dict[str, object]) -> dict[str, object]:
    """The plan and the rubrics of it the topic policy suspends, for the cabinet's «Тематики» (step DS-1.7).

    Suspended is the dictionaries' answer about a rubric as it stands (U-4,
    `TopicLevel.suspension`): the category and its reason in both languages,
    never the words that matched.
    """

    suspended = []
    for topic in plan.get("topics") or []:  # type: ignore[union-attr]
        found = service.topic_level.suspension(owner, str(topic["slug"]))
        category = CATALOGUE.category(found.primary) if found is not None and found.primary else None
        if category is not None:
            suspended.append(
                {
                    "slug": topic["slug"],
                    "category": category.code,
                    "label_ru": category.label_ru,
                    "label_en": category.label_en,
                    "reason_ru": category.reason_ru,
                    "reason_en": category.reason_en,
                }
            )
    return {**plan, "suspended": suspended}


@router.get("/api/moderation/topics")
def moderation_topics(
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    owner = owner_of(scope)
    return with_suspensions(service, owner, service.editorial_for(owner).topic_plan())

@router.post("/api/moderation/topics", response_model=None)
def moderation_topics_update(
    payload: TopicPlanRequest,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object] | JSONResponse:
    owner = owner_of(scope)
    try:
        result = service.editorial_for(owner).update_topic_plan(
            payload.model_dump(),
            actor=scope.auth.audit_actor,
        )
    except TopicRefused as exc:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": str(exc), "code": CODE_TOPIC_REFUSED, "refusal": exc.public()},
        )
    except ValueError as exc:
        # Every rejection from `validate_plan_payload()` is a fault in the
        # submitted plan, and its message is written to be shown as-is.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    return {"message": "topic plan updated", **with_suspensions(service, owner, result)}

@router.post("/api/moderation/topics/reset")
def moderation_topics_reset(
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    owner = owner_of(scope)
    result = with_suspensions(service, owner, service.editorial_for(owner).reset_topic_plan())
    # Without a saved plan the administrator follows the configuration and a
    # moderator has no topics (`moderator-empty-topic-plan-v1`); the message
    # says which of the two the reset left.
    message = (
        "topic plan reset: the plan is empty"
        if result.get("default_source") == "empty"
        else "topic plan reset to configuration defaults"
    )
    return {"message": message, **result}


# The sources of an owner's day (steps DS-0b.1 and DS-0b.2, decision R-D41).
# The administrator picks them for a client: a named one, never the operations
# token, and never the owner -- `admin_auth` refuses a moderator with 403 before
# `?owner=` is read, and an owner that does not exist is a 404 like any other.


@router.get("/api/moderation/source-feeds")
def moderation_source_feeds(
    scope: OwnerScope = Depends(ADMIN_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    return service.editorial_for(owner_of(scope)).source_feeds_card()


@router.post("/api/moderation/source-feeds")
def moderation_source_feeds_update(
    payload: SourceFeedsRequest,
    scope: OwnerScope = Depends(ADMIN_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    editorial = service.editorial_for(owner_of(scope))
    try:
        result = editorial.update_source_feeds(payload.feeds, actor=scope.auth.audit_actor)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    return {"message": "source feeds updated", **result}


@router.post("/api/moderation/source-feeds/ai-top-up")
def moderation_ai_top_up(
    payload: AiTopUpRequest,
    scope: OwnerScope = Depends(ADMIN_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """Whether a short day of the owner borrows other AI material (step DS-0b.2).

    On for the administrator and off for everybody else until switched: a
    niche that is not AI got somebody else's news from it. The answer is the
    card of the owner's sources, which carries the switch.
    """
    result = service.editorial_for(owner_of(scope)).update_ai_top_up(
        payload.enabled, actor=scope.auth.audit_actor
    )
    return {"message": "ai top-up updated", **result}

