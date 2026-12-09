from __future__ import annotations

import ipaddress
import os
import socket
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any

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
    # The search file of Discovery v2 (ADR-D03) likewise: a test that enables
    # v2 makes it in memory, never as `data/discovery.sqlite3` of the checkout.
    os.environ.setdefault("DISCOVERY_SQLITE_PATH", ":memory:")
    os.environ.setdefault("SCHEDULER_ENABLED", "false")
    # And from the network, for the same reason: a module that reached out at
    # import would do it during collection, before any fixture exists.
    NETWORK_GUARD.install()
    # A developer's proxy listens on loopback, which the guard lets through, and
    # the proxy carries the request on to the internet: a test that reaches a
    # provider passed locally and failed in CI, which has no proxy (2026-10-14,
    # the MAX check in `test_owner_surfaces.py`). `NO_PROXY` stays set because
    # urllib reads the environment only while some `*_proxy` variable is in it,
    # and on Windows falls back to the system proxy in the registry otherwise.
    for name in list(os.environ):
        if name.lower() in ("http_proxy", "https_proxy", "all_proxy"):
            del os.environ[name]
    os.environ.setdefault("NO_PROXY", "localhost,127.0.0.1,::1")


# --- No network -------------------------------------------------------------------


class NetworkAccessInTest(RuntimeError):
    """A test reached for a host past loopback.

    Not an `OSError`, on purpose: the transports read one as the network
    failing -- a warning, a retry, "the message never left"
    (`app/surfaces/messenger.py`) -- and a refusal must not be tested as that.
    """


def _loopback_host(host: object) -> bool:
    """`localhost` or a literal in 127.0.0.0/8 or ::1, IPv4-mapped included.

    `None` and `""` pass as well: the wildcard a server binds to, which no
    lookup leaves the machine for.
    """

    if host is None or host in ("", b""):
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if not isinstance(host, str):
        return False
    if host.lower() == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return address.is_loopback or (mapped is not None and mapped.is_loopback)


def _loopback_address(address: object) -> bool:
    """A socket address that stays on this machine: loopback, or an AF_UNIX path."""

    if isinstance(address, (str, bytes)):
        return True
    return isinstance(address, tuple) and bool(address) and _loopback_host(address[0])


class NetworkGuard:
    """Refuses every connection and lookup past loopback, and remembers each one.

    The suite keeps the network out by injecting transports at their seams
    (`app.http_client`, the channels, the mailer); this makes a forgotten seam
    fail instead of reaching the internet. The resolvers refuse a host that is
    not loopback, and `connect` checks the address on the socket itself,
    because it resolves a name on its own, past `getaddrinfo`. A test that
    injects its own resolver patches over this one and keeps it.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._refused: list[str] = []
        self._installed = False

    def install(self) -> None:
        """Replace the entry points of `socket` for the rest of the process. Once."""

        if self._installed:
            return
        self._installed = True
        resolve = socket.getaddrinfo

        def getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
            if not _loopback_host(host):
                raise self.refuse(f"getaddrinfo({host!r}, {port!r})")
            return resolve(host, port, *args, **kwargs)

        socket.getaddrinfo = getaddrinfo
        for name in ("gethostbyname", "gethostbyname_ex", "gethostbyaddr"):
            setattr(socket, name, self._guarded(name, getattr(socket, name), _loopback_host))
        socket.getnameinfo = self._guarded("getnameinfo", socket.getnameinfo, _loopback_address)
        for name in ("connect", "connect_ex"):
            # The address is argument 1; argument 0 is the socket.
            setattr(socket.socket, name, self._guarded(name, getattr(socket.socket, name), _loopback_address, at=1))

    def _guarded(
        self, name: str, original: Callable[..., Any], allowed: Callable[[object], bool], *, at: int = 0
    ) -> Callable[..., Any]:
        def guarded(*args: Any) -> Any:
            if not allowed(args[at]):
                raise self.refuse(f"{name}({args[at]!r})")
            return original(*args)

        return guarded

    def refuse(self, call: str) -> NetworkAccessInTest:
        with self._lock:
            self._refused.append(call)
        return NetworkAccessInTest(f"network access from a test: {call}")

    def take(self) -> list[str]:
        """The refusals on record, forgotten: how a test that provokes one says so."""

        with self._lock:
            taken, self._refused = self._refused, []
        return taken

    def check(self, when: str = "") -> None:
        """Fail the test if anything was refused, whether or not the refusal reached it."""

        refused = self.take()
        if refused:
            pytest.fail(f"network access from a test{when}, refused: {'; '.join(refused)}", pytrace=False)


NETWORK_GUARD = NetworkGuard()


@pytest.fixture(autouse=True)
def no_network() -> Iterator[NetworkGuard]:
    """Every test runs with the network refused, and fails if it was refused anything.

    Failing afterwards is the point: a source, a channel or the mailer turns
    any error into a warning and carries on, so a refusal may never reach the
    test itself. A test that provokes one on purpose takes it and asserts on
    it (`no_network.take()`, `tests/test_network_guard.py`).
    """

    NETWORK_GUARD.check(" before it started (a thread of an earlier test, or an import)")
    yield NETWORK_GUARD
    NETWORK_GUARD.check()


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
