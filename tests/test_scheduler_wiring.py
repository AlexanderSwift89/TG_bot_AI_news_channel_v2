from __future__ import annotations

import pytest
from fastapi import FastAPI

from app.main import attach_scheduler
from app.runtime_scheduler import SchedulerRuntime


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


def _readiness_app() -> tuple[FastAPI, SchedulerRuntime]:
    """The real application with a runtime attached but not started: the tests
    call `TestClient(app)` outside a `with` block, so no startup handler runs."""

    from app.content_generation import ContentGenerator
    from app.db import Database
    from app.moderation_api import build_app
    from app.service import AINewsService
    from tests.conftest import settings as make_settings

    settings = make_settings.__wrapped__()
    service = AINewsService(settings=settings, db=Database(settings.sqlite_path), generator=ContentGenerator(settings=settings))
    app = build_app(settings=settings, service=service)
    runtime = SchedulerRuntime(service=service, interval_seconds=30)
    attach_scheduler(app, runtime)
    return app, runtime


def test_readiness_reports_the_scheduler_marks() -> None:
    """`/readyz` stays a 200 -- it must never be wired to a restart policy --
    but its body now says when each job last ran, so an external probe can
    tell a hung scheduler inside a live process from a quiet one."""

    from fastapi.testclient import TestClient

    app, _ = _readiness_app()

    payload = TestClient(app).get("/readyz").json()

    assert payload["status"] == "ok"
    assert set(payload["jobs"]) == {"surface_dispatch", "price_check", "editorial_tick"}
    assert payload["jobs"]["editorial_tick"]["last_finished_at"] is None
    assert payload["jobs"]["editorial_tick"]["interval_seconds"] == 30


def test_readiness_names_a_failure_without_its_message() -> None:
    """`/readyz` is public -- no session, and Caddy passes it through -- so
    whatever a job's exception says is read by any visitor: provider error
    bodies, URLs, file paths, account ids. The probe needs only "failed, and
    of which class"; the text is in the container log."""

    from fastapi.testclient import TestClient

    app, runtime = _readiness_app()
    [dispatch] = [job for job in runtime.jobs if job.name == "surface_dispatch"]

    def fail() -> None:
        raise RuntimeError("secret https://x/y?token=1 acc-123")

    dispatch.action = fail
    dispatch.run_once()

    response = TestClient(app).get("/readyz")

    assert response.status_code == 200
    assert response.json()["jobs"]["surface_dispatch"]["last_error"] == "RuntimeError"
    for fragment in ("secret", "https://x/y", "token=1", "acc-123"):
        assert fragment not in response.text, fragment


FOURTH_JOB = pytest.mark.xfail(
    strict=True,
    reason="DS-1.3a: the fourth job, discovery, arrives with DS-1.3b (docs/discovery/stage2/plan.md §2.4, I-D12)",
)


@FOURTH_JOB
def test_readiness_reports_the_discovery_job() -> None:
    """`/readyz` shows the fourth job's marks beside the other three: an
    operator sees a hung or dead discovery thread the way they see a hung tick."""

    from fastapi.testclient import TestClient

    app, _ = _readiness_app()

    payload = TestClient(app).get("/readyz").json()

    assert set(payload["jobs"]) == {"surface_dispatch", "price_check", "editorial_tick", "discovery"}
    assert payload["jobs"]["discovery"]["last_finished_at"] is None
    assert payload["jobs"]["discovery"]["interval_seconds"] == 30


@FOURTH_JOB
def test_readiness_names_a_discovery_failure_without_its_text() -> None:
    """I-D12: the marks of the discovery job are public like the others, and
    a failure there may carry a brief, a query or a page address -- the probe
    gets the class of the failure and nothing of its text."""

    from fastapi.testclient import TestClient

    app, runtime = _readiness_app()
    [discovery] = [job for job in runtime.jobs if job.name == "discovery"]

    def fail() -> None:
        raise RuntimeError("brief: секретная тема; query: q=private; https://registry.example/x?token=1 acc-123")

    discovery.action = fail
    discovery.run_once()

    response = TestClient(app).get("/readyz")

    assert response.status_code == 200
    assert response.json()["jobs"]["discovery"]["last_error"] == "RuntimeError"
    for fragment in ("brief", "секретная", "query", "q=private", "registry.example", "token=1", "acc-123"):
        assert fragment not in response.text, fragment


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
