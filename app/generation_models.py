"""Live model catalogue, read from the providers' own `/models` endpoints.

This is the only part of the tuning feature that talks to the network, which is
why it is its own module rather than another method on `ContentGenerator` -- the
largest class in the codebase does not need a sixth responsibility.

Nothing here is persisted. A fetched list is a hint for the dropdown that is
true at the moment it is fetched; storing it would create a second catalogue with
no invalidation story, and the built-in seed already answers "what can I pick"
when the network is unreachable. What *is* durable is the model id the moderator
saves, and that is validated by shape, never against a list.

The endpoint exists because the alternative failed in production: `deepseek-chat`
was retired on 2026-07-24 and this service went on sending it for weeks. A
moderator who can ask the provider what it actually serves finds that in one
click instead of in a silent fallback to the offline template.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.generation_profile import MODEL_ID_PATTERN, builtin_models
from app.http_client import credential_insecure_retry_allowed, get_json, short_error

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.config import Settings
    from app.content_generation import ContentGenerator


# Providers whose catalogue can be asked for. Alice AI ART has no documented
# models endpoint, so it is absent rather than represented by a call that would
# always fail -- an error the moderator can do nothing about is noise.
REFRESHABLE_PROVIDERS: tuple[str, ...] = ("deepseek", "gigachat")


def _catalogue_url(settings: "Settings", provider: str) -> str:
    if provider == "deepseek":
        return settings.deepseek_models_url
    if provider == "gigachat":
        return settings.gigachat_models_url
    return ""


def _parse_models(payload: dict[str, object]) -> list[str]:
    """Model ids out of an OpenAI-shaped `{"data": [{"id": ...}]}` answer.

    Ids that do not match `MODEL_ID_PATTERN` are dropped rather than shown: the
    console offers these for one click into a saved preset, and the validator
    would refuse them anyway.
    """
    data = payload.get("data")
    if not isinstance(data, list):
        return []
    found: list[str] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        model_id = str(entry.get("id") or "").strip()
        if model_id and MODEL_ID_PATTERN.match(model_id) and model_id not in found:
            found.append(model_id)
    return found


def fetch_models(
    settings: "Settings",
    provider: str,
    generator: "ContentGenerator",
) -> tuple[list[str], str]:
    """Model ids `provider` currently serves, and why the list is empty if it is.

    Never raises. The caller merges what came back with the built-in seed, so a
    provider that is down costs the moderator a message, not the dialog.
    """
    url = _catalogue_url(settings, provider)
    if not url:
        return [], f"{provider}: нет адреса каталога моделей"

    headers: dict[str, str]
    if provider == "deepseek":
        if not settings.deepseek_api_key:
            return [], "deepseek has no API key configured"
        headers = {"Authorization": f"Bearer {settings.deepseek_api_key}"}
    elif provider == "gigachat":
        token = generator._gigachat_access_token()
        if not token:
            return [], "gigachat has no API key configured"
        headers = {"Authorization": f"Bearer {token}"}
    else:
        return [], f"{provider}: обновление каталога не поддерживается"

    try:
        payload = get_json(
            url,
            headers={**headers, "Accept": "application/json"},
            timeout=20,
            # The same Минцифры НУЦ chain that the chat endpoint needs.
            allow_insecure_retry=provider == "gigachat" and credential_insecure_retry_allowed(),
        )
    except Exception as exc:  # noqa: BLE001 - reported, never raised onward
        return [], short_error(exc)
    return _parse_models(payload), ""


def merged_catalogue(
    settings: "Settings",
    generator: "ContentGenerator",
) -> tuple[dict[str, list[dict[str, str]]], dict[str, str]]:
    """Built-in seed merged with whatever each provider reports right now.

    Returns the catalogue and a per-provider error map. A partial answer is more
    useful than an all-or-nothing failure: one provider being unreachable is no
    reason to hide the other one's models.
    """
    catalogue: dict[str, list[dict[str, str]]] = {}
    errors: dict[str, str] = {}
    for provider in ("deepseek", "gigachat", "yandexart"):
        seeded = [
            {**model, "source": "builtin"} for model in builtin_models(provider)
        ]
        if provider not in REFRESHABLE_PROVIDERS:
            catalogue[provider] = seeded
            continue
        found, error = fetch_models(settings, provider, generator)
        if error:
            errors[provider] = error
        known = {model["id"] for model in seeded}
        catalogue[provider] = seeded + [
            {"id": model_id, "label": model_id, "source": "provider"}
            for model_id in found
            if model_id not in known
        ]
    return catalogue, errors
