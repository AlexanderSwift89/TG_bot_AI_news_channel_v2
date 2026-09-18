from __future__ import annotations

from fastapi import FastAPI

from app.main import attach_scheduler


class _RuntimeSpy:
    """Stands in for `SchedulerRuntime` -- only `start`/`stop` matter here."""

    def __init__(self) -> None:
        self.started = 0
        self.stopped = 0

    def start(self) -> None:
        self.started += 1

    def stop(self) -> None:
        self.stopped += 1


def test_scheduler_is_wired_to_the_application_lifecycle() -> None:
    """The wiring had no test, and the API it depends on has already moved once.

    Starlette 1.4 removed `add_event_handler`, which the previous implementation
    tried first; the failure was invisible because nothing exercised this path.
    Assert against the lifecycle rather than against a particular registration
    call, so the test survives the eventual move to `lifespan`.
    """

    app = FastAPI()
    runtime = _RuntimeSpy()

    attach_scheduler(app, runtime)

    assert runtime.started == 0, "attaching must not start the thread by itself"

    for handler in app.router.on_startup:
        handler()
    assert runtime.started == 1

    for handler in app.router.on_shutdown:
        handler()
    assert runtime.stopped == 1


def test_readiness_reports_the_scheduler_marks() -> None:
    """`/readyz` stays a 200 -- it must never be wired to a restart policy --
    but its body now says when each job last ran, so an external probe can
    tell a hung scheduler inside a live process from a quiet one."""

    from fastapi.testclient import TestClient

    from app.content_generation import ContentGenerator
    from app.db import Database
    from app.moderation_api import build_app
    from app.runtime_scheduler import SchedulerRuntime
    from app.service import AINewsService
    from tests.conftest import settings as make_settings

    settings = make_settings.__wrapped__()
    service = AINewsService(settings=settings, db=Database(settings.sqlite_path), generator=ContentGenerator(settings=settings))
    app = build_app(settings=settings, service=service)
    runtime = SchedulerRuntime(service=service, interval_seconds=30)
    attach_scheduler(app, runtime)

    payload = TestClient(app).get("/readyz").json()

    assert payload["status"] == "ok"
    assert set(payload["jobs"]) == {"surface_dispatch", "price_check", "editorial_tick"}
    assert payload["jobs"]["editorial_tick"]["last_finished_at"] is None
    assert payload["jobs"]["editorial_tick"]["interval_seconds"] == 30


def test_importing_main_does_not_touch_the_developer_database() -> None:
    """`app.main` builds the real application at import time.

    The suite imports it (this module does), so the import must see the
    isolated configuration from `conftest.pytest_configure`: an in-memory
    database and no scheduler thread. Before the hook existed the import ran
    with the developer's `.env` and opened `data/service.sqlite3`.
    """

    from app import main

    assert main.settings.sqlite_path == ":memory:"
    assert main.scheduler_runtime is None
