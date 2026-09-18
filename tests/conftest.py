from __future__ import annotations

import os
from datetime import UTC, datetime

import pytest

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.email_sender import LocalEmailSender
from app.models import RawNewsItem
from app.service import AINewsService
from app.surface_secrets import generate_key


def pytest_configure(config: pytest.Config) -> None:
    """Isolate the suite from the developer's environment *before* collection.

    This used to be a session-scoped autouse fixture, which runs at the setup of
    the first test -- after every test module has been imported. One module
    imports `app.main`, and `app.main` builds `Settings()` and opens
    `Database(settings.sqlite_path)` at import time; so the suite read the local
    `.env` and wrote into `data/service.sqlite3` on every run, and the isolation
    below never applied to it. A hook runs before collection; that is the whole
    difference.

    Schedule-dependent assertions (publish time, draft lead time, SLA) must not
    change with the developer's own configuration, and no test may touch the
    developer's database.
    """

    Settings.model_config["env_file"] = None
    os.environ.setdefault("SQLITE_PATH", ":memory:")
    os.environ.setdefault("SCHEDULER_ENABLED", "false")


@pytest.fixture()
def settings() -> Settings:
    return Settings(
        sqlite_path=":memory:",
        moderator_token="test-token",
        content_provider="local",
        image_provider="local",
        source_provider="local",
        yandex_art_api_key="",
        deepseek_api_key="",
        gigachat_api_key="",
        gnews_api_key="",
        rss_urls=[],
        publish_time="09:00",
        timezone="Europe/Moscow",
        draft_lead_time_hours=3,
        moderation_sla_minutes=30,
        max_regenerate_attempts=0,
        post_body_min_chars=900,
        post_body_max_chars=1400,
        # A source now has to mention the topic to be used by a post, so the shared
        # synthetic feed ("AI update RU 1") needs a vocabulary that admits it. Tests
        # about dedup, translation or review must not depend on thematic selection;
        # the selection contract itself is covered by `test_source_relevance.py`.
        topic_keywords={
            topic: ["ai", "ии", *keywords]
            for topic, keywords in Settings().topic_keywords.items()
        },
    )


@pytest.fixture()
def email_outbox(monkeypatch) -> LocalEmailSender:
    """Capture what the app would have mailed, without opening a socket.

    `build_app` resolves its sender once at construction, so replacing the
    resolver is the seam that lets a test read the code it just triggered.
    """

    sender = LocalEmailSender()
    monkeypatch.setattr("app.moderation_api.resolve_email_sender", lambda _settings: sender)
    return sender


@pytest.fixture()
def sign_in(email_outbox: LocalEmailSender):
    """Sign a client in, completing the emailed code step when it is demanded.

    The administrator always has to present a code, so almost every test that
    reaches the console needs both halves. Spelling that out at each call site
    would bury what the test is actually about.
    """

    import re

    def _sign_in(client, login: str, password: str, expect_success: bool = True):
        response = client.post(
            "/api/auth/login", json={"login": login, "password": password}
        )
        if response.status_code != 202:
            if expect_success:
                assert response.status_code == 200, response.text
            return response
        code = re.search(r"\b(\d{6})\b", email_outbox.sent[-1].body).group(1)
        completed = client.post(
            "/api/auth/login/verify",
            json={"challenge_id": response.json()["challenge_id"], "code": code},
        )
        if expect_success:
            assert completed.status_code == 200, completed.text
        return completed

    return _sign_in


@pytest.fixture()
def signed_client(sign_in):
    """A `TestClient` signed in as the bootstrap administrator of `service`.

    The editorial routes that reach a channel are `moderator_account_auth`
    now -- a named person, never the shared operations token -- so the tests
    that exercise them need a session rather than a header.
    """

    from fastapi.testclient import TestClient

    def _make(app, service: AINewsService) -> TestClient:
        client = TestClient(app)
        sign_in(client, service.settings.moderator_login, service.settings.moderator_password)
        return client

    return _make


@pytest.fixture()
def service(settings: Settings) -> AINewsService:
    db = Database(settings.sqlite_path)
    generator = ContentGenerator(settings=settings)
    return AINewsService(settings=settings, db=db, generator=generator)


@pytest.fixture()
def surface_settings(settings: Settings) -> Settings:
    """`settings` with publication surfaces switched on and a key to seal with.

    Separate from `settings` so that every existing test keeps running against a
    service where surfaces do not exist -- which is also the configuration most
    installations run.
    """

    return settings.model_copy(
        update={
            "surfaces_enabled": True,
            "surface_secret_key": generate_key(),
            "public_api_base_url": "https://api.test",
            "public_site_base_url": "https://site.test",
            "surface_retry_base_seconds": 60,
            "surface_max_attempts": 3,
        }
    )


@pytest.fixture()
def surface_service(surface_settings: Settings) -> AINewsService:
    db = Database(surface_settings.sqlite_path)
    generator = ContentGenerator(settings=surface_settings)
    return AINewsService(settings=surface_settings, db=db, generator=generator)


@pytest.fixture()
def telegram_surface(surface_service: AINewsService) -> str:
    """An enabled Telegram surface with a stored token. Returns its id."""

    account = surface_service.surfaces.save_account(
        surface_id=None,
        kind="telegram",
        title="@test_channel",
        enabled=True,
        config={"chat_id": "@test_channel"},
        secrets={"bot_token": "123456789:TESTTOKEN"},
        actor="tester",
    )
    return account["surface_id"]


@pytest.fixture()
def max_surface(surface_service: AINewsService) -> str:
    """An enabled MAX surface with a stored token. Returns its id."""

    account = surface_service.surfaces.save_account(
        surface_id=None,
        kind="max",
        title="Канал в MAX",
        enabled=True,
        config={"chat_id": "-70123456789012"},
        secrets={"bot_token": "max-test-token"},
        actor="tester",
    )
    return account["surface_id"]


@pytest.fixture()
def approved_draft(surface_service: AINewsService, sample_raw_items):
    """A draft that has cleared moderation and is ready to go out."""

    draft = surface_service.ingest_and_prepare(sample_raw_items)
    surface_service.moderate(
        draft_id=draft.draft_id,
        request_id="surface-approve",
        action="approve",
        actor="moderator",
    )
    return draft


@pytest.fixture()
def sample_raw_items() -> list[RawNewsItem]:
    now = datetime.now(UTC).replace(tzinfo=None)
    return [
        RawNewsItem(
            source_name="rss",
            title=f"AI update RU {idx}",
            url=f"https://example.ru/news/{idx}?utm_source=x",
            language="ru",
            published_at=now,
        )
        for idx in range(1, 9)
    ] + [
        RawNewsItem(
            source_name="gnews",
            title=f"AI update EN {idx}",
            url=f"https://example.com/news/{idx}?utm_medium=y",
            language="en",
            published_at=now,
        )
        for idx in range(1, 7)
    ]
