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
