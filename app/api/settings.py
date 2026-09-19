"""What the moderator sets for the whole desk: schedule, quota, providers, presets, topics.

Extracted from `build_app()` as written. `settings` and `service` arrive through
`Depends` from `app.state`; the gates come from `app.api.auth` and stay on the
routes. Every setting here is stored in `runtime_settings` and survives a
restart; the `.env` value is only the seed a reset returns to.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.api.auth import AuthContext, moderator_account_auth, moderator_auth
from app.api.deps import get_service, get_settings
from app.api.errors import moderation_error_status
from app.config import Settings
from app.content_generation import generated_by_label, provider_label
from app.dedup import MAX_RU_PERCENT, MIN_RU_PERCENT
from app.generation_models import merged_catalogue
from app.service import AINewsService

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


class TopicPlanRequest(BaseModel):
    """The whole plan, submitted as one document.

    The plan is replaced wholesale rather than patched field by field: the weekday
    schedule and the catalogue have to stay consistent, and a partial update could
    leave a day pointing at a topic the same request deleted. `schedule` maps a
    `date.weekday()` index (0-4, Monday-Friday) to a slug present in `topics`.
    """

    topics: list[TopicDefinitionRequest] = Field(min_length=1)
    schedule: dict[str, str]




def serialize_provider_settings(payload: dict[str, object], service: AINewsService) -> dict[str, object]:
    """Add display labels so the console can render the choices as they appear in posts."""
    content_provider = str(payload["effective_content_provider"])
    image_provider = str(payload["effective_image_provider"])

    def option_model(value: str, effective: str) -> str:
        # The model id the next call to this network will name under the
        # active preset. `auto` resolves to the network the configuration
        # picks, so its row names that network's model; `local` has none.
        target = effective if value == "auto" else value
        return service.generator.active_model(target) if target != "local" else ""

    def with_labels(options: object, effective: str) -> list[dict[str, object]]:
        items = options if isinstance(options, list) else []
        return [
            {
                "value": item["value"],
                "label": provider_label(item["value"]),
                "available": item["available"],
                "model": option_model(str(item["value"]), effective),
            }
            for item in items
            if isinstance(item, dict)
        ]

    active = service.generator.active_preset()
    return {
        **payload,
        "content_options": with_labels(payload.get("content_options"), content_provider),
        "image_options": with_labels(payload.get("image_options"), image_provider),
        "generated_by": generated_by_label(content_provider, image_provider),
        # Additive: the request contract of this endpoint is unchanged, and
        # the desk card uses this only to name the preset in its hint.
        "active_preset": {"id": active.id, "name": active.name},
        "active_content_model": service.generator.active_model(content_provider),
        "active_image_model": service.generator.active_model(image_provider),
    }

@router.get("/api/moderation/schedule", dependencies=[Depends(moderator_auth)])
def moderation_publication_schedule(
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    return service.publication_schedule()

@router.post("/api/moderation/schedule")
def moderation_schedule_update(
    payload: PublicationScheduleRequest,
    auth: AuthContext = Depends(moderator_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    try:
        result = service.update_publish_time(payload.publish_time, actor=auth.audit_actor)
    except ValueError as exc:
        detail = str(exc)
        raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
    return {"message": "publication time updated", **result}

@router.post("/api/moderation/schedule/reset")
def moderation_schedule_reset(
    auth: AuthContext = Depends(moderator_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    result = service.reset_publish_time(actor=auth.audit_actor)
    return {"message": "publication time restored from the configuration", **result}

@router.get("/api/moderation/quota", dependencies=[Depends(moderator_auth)])
def moderation_quota(
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    return service.language_quota()

@router.post("/api/moderation/quota")
def moderation_quota_update(
    payload: LanguageQuotaRequest,
    auth: AuthContext = Depends(moderator_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    try:
        result = service.update_language_quota(payload.ru_percent, actor=auth.audit_actor)
    except ValueError as exc:
        detail = str(exc)
        raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
    return {"message": "language quota updated", **result}

@router.post("/api/moderation/quota/reset")
def moderation_quota_reset(
    auth: AuthContext = Depends(moderator_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    result = service.reset_language_quota(actor=auth.audit_actor)
    return {"message": "language quota restored from the configuration", **result}

@router.get("/api/moderation/providers", dependencies=[Depends(moderator_auth)])
def moderation_providers(
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    return serialize_provider_settings(service.provider_settings(), service)

@router.post("/api/moderation/providers")
def moderation_providers_update(
    payload: ProviderSettingsRequest,
    auth: AuthContext = Depends(moderator_account_auth),
    service: AINewsService = Depends(get_service),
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
            actor=auth.audit_actor,
        )
    except ValueError as exc:
        detail = str(exc)
        raise HTTPException(status_code=moderation_error_status(detail), detail=detail) from exc
    return {
        "message": "generation providers updated",
        **serialize_provider_settings(result, service),
    }

@router.get("/api/moderation/generation/profile", dependencies=[Depends(moderator_auth)])
def moderation_generation_profile(
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    return service.generation_profile()

@router.post("/api/moderation/generation/profile")
def moderation_generation_profile_update(
    payload: GenerationProfileRequest,
    auth: AuthContext = Depends(moderator_account_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    try:
        result = service.update_generation_profile(
            payload.model_dump(),
            actor=auth.audit_actor,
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
    auth: AuthContext = Depends(moderator_account_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    try:
        result = service.activate_generation_preset(
            payload.preset_id,
            actor=auth.audit_actor,
        )
    except ValueError as exc:
        detail = str(exc)
        # A missing key is a state conflict the moderator can fix elsewhere;
        # anything else from here is a fault in the submitted preset id.
        status_code = (
            moderation_error_status(detail)
            if detail.endswith("has no API key configured")
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        raise HTTPException(status_code=status_code, detail=detail) from exc
    return {"message": "generation preset activated", **result}

@router.post("/api/moderation/generation/profile/reset")
def moderation_generation_profile_reset(
    auth: AuthContext = Depends(moderator_account_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    return {
        "message": "generation profile reset to configuration defaults",
        **service.reset_generation_profile(actor=auth.audit_actor),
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

@router.get("/api/moderation/topics", dependencies=[Depends(moderator_auth)])
def moderation_topics(
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    return service.topic_plan()

@router.post("/api/moderation/topics")
def moderation_topics_update(
    payload: TopicPlanRequest,
    auth: AuthContext = Depends(moderator_account_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    try:
        result = service.update_topic_plan(
            payload.model_dump(),
            actor=auth.audit_actor,
        )
    except ValueError as exc:
        # Every rejection from `validate_plan_payload()` is a fault in the
        # submitted plan, and its message is written to be shown as-is.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    return {"message": "topic plan updated", **result}

@router.post("/api/moderation/topics/reset", dependencies=[Depends(moderator_account_auth)])
def moderation_topics_reset(
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    return {
        "message": "topic plan reset to configuration defaults",
        **service.reset_topic_plan(),
    }

