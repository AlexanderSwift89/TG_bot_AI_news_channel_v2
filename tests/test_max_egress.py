"""Reaching MAX: host from settings, https in production, TLS retry on the adapter.

Unlike Telegram, MAX is not blocked from the networks this service runs on, so
there is no proxy setting. The host still comes from `.env`, not from the
credential form: TLS terminates there and the bot token is sent to it.
"""

from __future__ import annotations

import pytest

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.service import AINewsService
from app.surfaces.max import API_BASE_URL, MaxPublisher


MIRROR = "https://max.example.ru"


def _publisher(**config) -> MaxPublisher:
    return MaxPublisher(
        secrets={"bot_token": "max-secret-token"},
        config={"chat_id": "-70123456789012", **config},
    )


def test_by_default_nothing_changes(monkeypatch) -> None:
    seen: list[dict] = []

    def _get(url, **kwargs):
        seen.append({"url": url, **kwargs})
        if url.endswith("/me"):
            return {"username": "bot", "is_bot": True}
        return {"type": "channel", "status": "active", "title": "C"}

    monkeypatch.setattr("app.surfaces.max.get_json", _get)
    _publisher().check()

    assert seen[0]["url"].startswith(API_BASE_URL)
    assert seen[0]["allow_insecure_retry"] is True


def test_a_mirror_replaces_the_api_host(monkeypatch) -> None:
    seen: list[str] = []

    def _get(url, **kwargs):
        seen.append(url)
        if url.endswith("/me"):
            return {"username": "bot", "is_bot": True}
        return {"type": "channel", "status": "active", "title": "C"}

    monkeypatch.setattr("app.surfaces.max.get_json", _get)
    _publisher(api_base_url=MIRROR + "/").check()

    assert seen[0].startswith(MIRROR + "/me")
    assert "platform-api2.max.ru" not in seen[0]


def test_the_route_is_taken_from_settings_not_from_the_credential_form(
    surface_settings: Settings,
) -> None:
    settings = surface_settings.model_copy(update={"max_api_base_url": MIRROR})
    service = AINewsService(
        settings, Database(":memory:"), ContentGenerator(settings=settings)
    )
    surface_id = service.surfaces.save_account(
        surface_id=None, kind="max", title="MAX", enabled=True,
        config={"chat_id": "-70123456789012"}, secrets={"bot_token": "tok"}, actor="admin",
    )["surface_id"]

    row = service.surfaces.account(surface_id)
    publisher = service.surfaces._publisher(row)

    assert publisher._api_base_url == MIRROR
    assert publisher._timeout == settings.surface_request_timeout_seconds
    assert "api_base_url" not in str(dict(row))
    assert "max.example" not in str(row["config_json"] or "")
    assert "request_timeout" not in str(row["config_json"] or "")


def test_request_timeout_is_taken_from_settings(surface_settings: Settings) -> None:
    settings = surface_settings.model_copy(update={"surface_request_timeout_seconds": 45})
    service = AINewsService(
        settings, Database(":memory:"), ContentGenerator(settings=settings)
    )
    surface_id = service.surfaces.save_account(
        surface_id=None, kind="max", title="MAX", enabled=True,
        config={"chat_id": "-70123456789012"}, secrets={"bot_token": "tok"}, actor="admin",
    )["surface_id"]

    publisher = service.surfaces._publisher(service.surfaces.account(surface_id))
    assert publisher._timeout == 45


def test_the_adapter_follows_the_process_tls_policy() -> None:
    """The Минцифры retry is opt-in on this adapter and governed by the policy:
    on while the root is missing from the image, off once it is there."""

    from app import http_client

    try:
        http_client.configure_tls(credential_insecure_retry=True)
        assert _publisher()._allow_insecure_retry is True
        http_client.configure_tls(credential_insecure_retry=False)
        assert _publisher()._allow_insecure_retry is False
    finally:
        http_client.configure_tls(credential_insecure_retry=True)


@pytest.mark.parametrize("value", ["http://max.example.ru", "max.example.ru"])
def test_production_refuses_a_plaintext_api_host(value: str) -> None:
    from pydantic import ValidationError

    from app.surface_secrets import generate_key
    from test_production_config import production_settings

    with pytest.raises(ValidationError, match="max_api_base_url"):
        production_settings(
            surfaces_enabled=True,
            surface_secret_key=generate_key(),
            public_api_base_url="https://api.example",
            max_api_base_url=value,
        )
