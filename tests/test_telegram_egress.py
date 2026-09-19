"""Reaching Telegram from a network that blocks it.

Telegram is unreachable from some of the networks this service runs on --
`URLError: [Errno 101] Network is unreachable` on every Bot API call, while
everything else the service talks to answers normally. Two settings exist for
that, and the property that matters most is what they do *not* touch.

`app/http_client.py` is shared by every outbound call in the service: the
content models, the image provider, Yandex OAuth, the RSS and GNews ingestion.
Setting `HTTPS_PROXY` in the environment would reroute all of them, sending
credentials for services that were never blocked through a third party. So the
route is scoped to Telegram, and that scoping is asserted here rather than
trusted.
"""

from __future__ import annotations

import pytest

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.service import AINewsService
from app.surfaces.telegram import API_BASE_URL, TelegramPublisher

PROXY = "http://10.0.0.5:3128"
MIRROR = "https://tg.example.ru"


def _publisher(**config) -> TelegramPublisher:
    return TelegramPublisher(
        secrets={"bot_token": "123456789:TESTTOKEN"},
        config={"chat_id": "@channel", **config},
    )


def test_by_default_nothing_changes(monkeypatch) -> None:
    """An installation that configured neither must behave exactly as before."""

    seen: list[dict] = []
    monkeypatch.setattr(
        "app.surfaces.telegram.get_json",
        lambda url, **kwargs: seen.append({"url": url, **kwargs}) or {"ok": True, "result": {}},
    )

    _publisher().check()

    assert seen[0]["url"].startswith(API_BASE_URL)
    assert seen[0]["proxy"] == ""


def test_calls_go_through_the_proxy_when_one_is_configured(monkeypatch) -> None:
    seen: list[dict] = []
    monkeypatch.setattr(
        "app.surfaces.telegram.post_json",
        lambda url, payload, **kwargs: seen.append(kwargs) or {
            "ok": True, "result": {"message_id": 1},
        },
    )
    from app.surfaces.base import RenderedPost

    _publisher(proxy_url=PROXY).publish(
        RenderedPost(text="x", visible_length=1, limit=1024), idempotency_key="k"
    )

    assert seen[0]["proxy"] == PROXY


def test_a_mirror_replaces_the_api_host(monkeypatch) -> None:
    """Pointing at a host of your own that forwards to the Bot API."""

    seen: list[str] = []
    monkeypatch.setattr(
        "app.surfaces.telegram.get_json",
        lambda url, **kwargs: seen.append(url) or {"ok": True, "result": {}},
    )

    _publisher(api_base_url=MIRROR + "/").check()

    assert seen[0].startswith(MIRROR + "/bot")
    assert "api.telegram.org" not in seen[0]


def test_the_route_is_taken_from_settings_not_from_the_credential_form(
    surface_settings: Settings,
) -> None:
    """It is one decision for the installation, not one per channel.

    A proxy URL can also carry credentials of its own, and those belong in
    `.env` with the other secrets rather than in the database.
    """

    settings = surface_settings.model_copy(
        update={"telegram_proxy_url": PROXY, "telegram_api_base_url": MIRROR}
    )
    service = AINewsService(
        settings, Database(":memory:"), ContentGenerator(settings=settings)
    )
    surface_id = service.surfaces.save_account(
        surface_id=None, kind="telegram", title="@c", enabled=True,
        config={"chat_id": "@c"}, secrets={"bot_token": "1:AA"}, actor="admin",
    )["surface_id"]

    row = service.surfaces.account(surface_id)
    publisher = service.surfaces._publisher(row)

    assert publisher._proxy == PROXY
    assert publisher._api_base_url == MIRROR
    # And none of it was written into the stored surface.
    assert "proxy" not in str(dict(row))


def test_the_proxy_is_not_applied_to_anything_but_telegram(
    surface_settings: Settings, monkeypatch
) -> None:
    """The property the whole design exists for.

    Only Telegram is blocked. Routing the content model, the image provider or
    Yandex OAuth through a foreign hop would hand their credentials to it for no
    reason at all.
    """

    settings = surface_settings.model_copy(update={"telegram_proxy_url": PROXY})
    seen: list[dict] = []
    monkeypatch.setattr(
        "app.content_generation.post_json",
        lambda url, payload, **kwargs: seen.append(kwargs) or {"choices": []},
    )
    generator = ContentGenerator(settings=settings)
    generator._post_json("https://api.deepseek.com/v1/chat/completions", {}, headers={})

    assert seen, "the provider call did not go through the patched seam"
    assert "proxy" not in seen[0], "a provider call must not carry the Telegram proxy"


@pytest.mark.parametrize("value", ["http://tg.example.ru", "tg.example.ru"])
def test_production_refuses_a_plaintext_api_host(value: str) -> None:
    """TLS terminates at that host, so the bot token reaches it in clear.

    The proxy setting is deliberately not held to the same rule: there urllib
    issues a CONNECT and the TLS session runs end to end with Telegram.
    """

    from pydantic import ValidationError
    from test_production_config import production_settings

    from app.surface_secrets import generate_key

    with pytest.raises(ValidationError, match="telegram_api_base_url"):
        production_settings(
            surfaces_enabled=True,
            surface_secret_key=generate_key(),
            public_api_base_url="https://api.example",
            telegram_api_base_url=value,
        )


def test_a_plaintext_proxy_is_accepted_in_production() -> None:
    """`http://` to the proxy is not a downgrade for an `https://` destination."""

    from test_production_config import production_settings

    from app.surface_secrets import generate_key

    settings = production_settings(
        surfaces_enabled=True,
        surface_secret_key=generate_key(),
        public_api_base_url="https://api.example",
        telegram_proxy_url=PROXY,
    )

    assert settings.telegram_proxy_url == PROXY
