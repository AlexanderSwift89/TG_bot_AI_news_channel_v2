"""Why a surface failure has to reach the console as a message, not as silence.

The console is served from a different origin than the API in production, so
every answer it reads has to carry CORS headers. Two paths did not:

- an unhandled exception became a 500 from Starlette's `ServerErrorMiddleware`,
  which sits *outside* the CORS middleware and therefore adds none of its
  headers;
- `PATCH` and `DELETE` -- introduced by the surface credential routes and used
  nowhere else in the service -- were missing from `allow_methods`, so their
  preflight was refused before the request was ever made.

Both surface in a browser as `TypeError: Failed to fetch`: no status, no body,
nothing in the server log. That is what an administrator saw after typing a bot
token into the credentials form on an install whose `SURFACE_SECRET_KEY` was
never set.
"""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.email_sender import LocalEmailSender
from app.moderation_api import build_app
from app.service import AINewsService
from app.surface_secrets import generate_key

ORIGIN = "https://ainewsdesk.example"
CORS_HEADER = "access-control-allow-origin"


def _build(settings: Settings, monkeypatch) -> tuple[TestClient, AINewsService]:
    service = AINewsService(
        settings, Database(":memory:"), ContentGenerator(settings=settings)
    )
    outbox = LocalEmailSender()
    monkeypatch.setattr("app.moderation_api.resolve_email_sender", lambda _s: outbox)
    app = build_app(settings=settings, service=service)
    # `raise_server_exceptions=False` so an unhandled error is observed as the
    # response a browser would get, which is the whole subject here.
    client = TestClient(app, raise_server_exceptions=False)

    started = client.post(
        "/api/auth/login",
        json={"login": settings.moderator_login, "password": settings.moderator_password},
    )
    if started.status_code == 202:
        code = re.search(r"\b(\d{6})\b", outbox.sent[-1].body).group(1)
        client.post(
            "/api/auth/login/verify",
            json={"challenge_id": started.json()["challenge_id"], "code": code},
        )
    return client, service


@pytest.fixture()
def cors_settings(settings: Settings) -> Settings:
    """Surfaces on, console on another origin -- the production shape."""

    return settings.model_copy(
        update={
            "surfaces_enabled": True,
            "surface_secret_key": generate_key(),
            "cors_allow_origins": [ORIGIN],
            "public_api_base_url": "https://api.test",
        }
    )


@pytest.fixture()
def keyless_settings(cors_settings: Settings) -> Settings:
    """The reported configuration: surfaces on, no key.

    Nothing refuses this at startup outside production, so the install serves
    happily until the first credential is saved.
    """

    return cors_settings.model_copy(update={"surface_secret_key": ""})


def test_saving_without_a_key_answers_with_the_reason(keyless_settings, monkeypatch) -> None:
    client, _ = _build(keyless_settings, monkeypatch)

    response = client.post(
        "/api/surfaces",
        headers={"Origin": ORIGIN},
        json={
            "kind": "telegram", "title": "@ai_news_desk",
            "config": {"chat_id": "@ai_news_desk"},
            "secrets": {"bot_token": "123456789:ABC"},
        },
    )

    assert response.status_code == 400, "an unset key is a configuration refusal, not a crash"
    assert "SURFACE_SECRET_KEY" in response.json()["detail"]
    # Without this header the browser refuses to expose the body, and the
    # message above never reaches the person who needs it.
    assert response.headers.get(CORS_HEADER) == ORIGIN


def test_the_console_is_told_before_a_token_is_typed(keyless_settings, monkeypatch) -> None:
    """The form is useless without storage; saying so first is the actual fix.

    Reporting the failure only on save means the administrator has already
    pasted a bot token into a field that cannot keep it.
    """

    client, _ = _build(keyless_settings, monkeypatch)

    payload = client.get("/api/surfaces", headers={"Origin": ORIGIN}).json()

    assert payload["storage_ready"] is False
    assert "SURFACE_SECRET_KEY" in payload["storage_problem"]


def test_a_configured_service_reports_storage_as_ready(cors_settings, monkeypatch) -> None:
    client, _ = _build(cors_settings, monkeypatch)

    payload = client.get("/api/surfaces", headers={"Origin": ORIGIN}).json()

    assert payload["storage_ready"] is True
    assert payload["storage_problem"] == ""


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/surfaces"),
        ("PATCH", "/api/surfaces/abc"),
        ("DELETE", "/api/surfaces/abc"),
        # Saving a per-surface version is the console's only PUT. It was
        # missing from `allow_methods` and "Править версию" silently did
        # nothing in production -- the request never left the browser.
        ("PUT", "/api/moderation/draft-1/surfaces/abc/content"),
    ],
)
def test_every_method_the_surface_routes_use_survives_preflight(
    cors_settings, monkeypatch, method: str, path: str
) -> None:
    """Every method the surface routes use, on the path that uses it.

    A method absent from `allow_methods` fails its preflight, and the request is
    never sent -- so the server log stays empty and the console shows only
    `Failed to fetch`.
    """

    client, _ = _build(cors_settings, monkeypatch)

    response = client.options(
        path,
        headers={
            "Origin": ORIGIN,
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": "content-type",
        },
    )

    assert response.status_code == 200, f"{method} preflight refused: {response.text}"
    assert method in response.headers.get("access-control-allow-methods", "")


def test_an_unhandled_error_still_reaches_the_browser_readable(
    cors_settings, monkeypatch
) -> None:
    """The general fix: a 500 must not be invisible to a cross-origin console.

    Any future bug in any route would otherwise present as `Failed to fetch`,
    naming neither the route nor the reason.
    """

    client, service = _build(cors_settings, monkeypatch)
    monkeypatch.setattr(
        service.surfaces,
        "list_accounts",
        lambda: (_ for _ in ()).throw(RuntimeError("something nobody predicted")),
    )

    response = client.get("/api/surfaces", headers={"Origin": ORIGIN})

    assert response.status_code == 500
    assert response.headers.get(CORS_HEADER) == ORIGIN
    # The message itself stays generic: the traceback belongs in the log, not in
    # an HTTP body a browser will display.
    assert response.json()["detail"] == "internal server error"


def test_a_broken_key_does_not_take_the_surface_list_down(
    cors_settings, monkeypatch
) -> None:
    """Listing has to degrade, not fail: it is how an operator sees the problem.

    `feed_url` and the Dzen feed both read a stored secret and both meant to
    fall back quietly. They caught `SurfaceError`, which `SurfaceSecretError` is
    not, so a rotated key turned the console's own diagnostic page into a 500.
    """

    client, service = _build(cors_settings, monkeypatch)
    client.post(
        "/api/surfaces",
        headers={"Origin": ORIGIN},
        json={
            "kind": "dzen", "title": "Дзен", "config": {},
            "secrets": {"feed_token": "s3cret"},
        },
    )

    # The key rotates; every stored credential becomes unreadable.
    service.settings = service.settings.model_copy(
        update={"surface_secret_key": generate_key()}
    )
    service.surfaces.settings = service.settings

    response = client.get("/api/surfaces", headers={"Origin": ORIGIN})

    assert response.status_code == 200
    assert response.json()["surfaces"][0]["kind"] == "dzen"


def test_the_dzen_feed_survives_an_unreadable_key(cors_settings, monkeypatch) -> None:
    client, service = _build(cors_settings, monkeypatch)
    client.post(
        "/api/surfaces",
        headers={"Origin": ORIGIN},
        json={
            "kind": "dzen", "title": "Дзен", "config": {},
            "secrets": {"feed_token": "s3cret"},
        },
    )
    service.settings = service.settings.model_copy(
        update={"surface_secret_key": generate_key()}
    )
    service.surfaces.settings = service.settings

    # No surface matches the requested token any more, so this is a 404 -- the
    # documented answer for "not this feed's address" -- and not a crash.
    assert client.get("/feeds/dzen/s3cret.xml").status_code == 404
