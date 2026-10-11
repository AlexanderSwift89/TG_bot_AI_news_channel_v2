"""The scheduler, observed rather than read.

Three duties -- surface dispatch, the price check, the editorial tick -- used
to run one after another on a single thread, and left no trace of when they
last ran or how it went. A tick that hung (on a lock, on a socket) hung the
dispatch with it, and nothing on the outside could tell a hung loop from a
quiet one. Now each duty is a `PeriodicJob` on its own thread, and each keeps
marks (`last_started_at`, `last_finished_at`, `last_duration_s`, `last_error`)
that `/readyz` reports. These tests run the real jobs against a stub service
and look at what they did.
"""

from __future__ import annotations

import json
import logging
import threading
import time

import pytest

from app.runtime_scheduler import PeriodicJob, SchedulerRuntime


class _Surfaces:
    def __init__(self, service: "_Service") -> None:
        self.service = service

    def dispatch_due(self) -> list:
        if self.service.fail_dispatch:
            self.service.journal.append("dispatch-raised")
            raise RuntimeError("Telegram is down")
        # Whether the tick's critical section is open right now, seen from
        # another thread: `_is_owned()` is per thread, so probe the lock itself.
        held_elsewhere = not self.service.lock.acquire(blocking=False)
        if not held_elsewhere:
            self.service.lock.release()
        self.service.dispatch_seen_tick_locked.append(held_elsewhere)
        self.service.journal.append("dispatch")
        self.service.dispatched.set()
        return []


class _Service:
    """Just enough of `AINewsService` for the runtime: its duties and a lock.

    Four duties from step DS-1.3b of the Discovery v2 plan on: the fourth is
    the turn of the `discovery` job (`run_discovery_turn`), which the fake has
    before the runtime asks for it (DS-1.3a).
    """

    def __init__(self, *, fail_dispatch: bool = False, tick_blocks: bool = False) -> None:
        self.journal: list[str] = []
        self.lock = threading.RLock()
        self.surfaces = _Surfaces(self)
        self.fail_dispatch = fail_dispatch
        self.tick_blocks = tick_blocks
        self.tick_started = threading.Event()
        self.tick_release = threading.Event()
        self.dispatched = threading.Event()
        self.ticked_twice = threading.Event()
        self.discovered = threading.Event()
        self.dispatch_seen_tick_locked: list[bool] = []
        self.discovery_seen_tick_locked: list[bool] = []

    def run_discovery_turn(self) -> dict:
        # Seen from another thread, as the dispatch sees it: a turn of the
        # discovery job must not wait for the tick's critical section.
        held_elsewhere = not self.lock.acquire(blocking=False)
        if not held_elsewhere:
            self.lock.release()
        self.discovery_seen_tick_locked.append(held_elsewhere)
        self.journal.append("discovery")
        self.discovered.set()
        return {}

    def sync_usage_rates_if_due(self) -> None:
        self.journal.append("prices")

    def run_scheduler_tick(self) -> dict:
        with self.lock:
            self.tick_started.set()
            if self.tick_blocks:
                assert self.tick_release.wait(timeout=10), "the test never released the tick"
            self.journal.append("tick")
        if self.journal.count("tick") >= 2:
            self.ticked_twice.set()
        return {}


def _runtime(service: _Service, interval: float = 0.01) -> SchedulerRuntime:
    return SchedulerRuntime(service=service, interval_seconds=interval)  # type: ignore[arg-type]


def test_the_dispatch_runs_while_the_tick_holds_its_lock() -> None:
    """The property that made the split worth doing: a tick that is busy for
    minutes -- or hung -- no longer delays a surface delivery."""

    service = _Service(tick_blocks=True)
    runtime = _runtime(service)
    runtime.start()
    try:
        assert service.tick_started.wait(timeout=5), "the tick never started"
        service.dispatched.clear()
        assert service.dispatched.wait(timeout=5), "no dispatch ran while the tick was busy"
        assert any(service.dispatch_seen_tick_locked), "the dispatch never overlapped the tick"
    finally:
        service.tick_release.set()
        runtime.stop()


def test_a_failing_job_keeps_its_error_and_does_not_stop_the_others() -> None:
    """One unreachable surface must not take publication down with it -- and
    that it failed must be visible afterwards, not only in a log line."""

    service = _Service(fail_dispatch=True)
    runtime = _runtime(service)
    runtime.start()
    try:
        assert service.ticked_twice.wait(timeout=5), "the tick did not complete two turns"
    finally:
        runtime.stop()
    assert "dispatch-raised" in service.journal
    marks = runtime.marks()
    assert marks["surface_dispatch"]["last_error"] == "RuntimeError"
    assert marks["editorial_tick"]["last_error"] is None
    assert marks["editorial_tick"]["runs"] >= 2


def test_the_marks_name_the_class_of_a_failure_and_the_log_keeps_its_text(caplog: pytest.LogCaptureFixture) -> None:
    """The marks are what the public `/readyz` shows, and the text of an
    exception is not for every visitor: it carries provider error bodies
    (`app/http_client.short_error`), URLs, file paths, account ids. The marks
    say which class failed; the message and the traceback stay in the log."""

    secret = "secret https://x/y?token=1 acc-123"

    def fail() -> None:
        raise RuntimeError(secret)

    job = PeriodicJob("surface_dispatch", fail, interval_seconds=30)
    with caplog.at_level(logging.ERROR, logger="app.runtime_scheduler"):
        job.run_once()

    marks = job.marks()
    assert marks["last_error"] == "RuntimeError"
    assert marks["runs"] == 1
    shown = json.dumps(marks)
    for fragment in ("secret", "https://x/y", "token=1", "acc-123"):
        assert fragment not in shown, fragment
    [record] = [record for record in caplog.records if record.name == "app.runtime_scheduler"]
    assert record.exc_info is not None and str(record.exc_info[1]) == secret
    assert secret in caplog.text


def test_every_job_leaves_marks_of_its_last_turn() -> None:
    service = _Service()
    runtime = _runtime(service)
    runtime.start()
    try:
        assert service.ticked_twice.wait(timeout=5)
    finally:
        runtime.stop()
    marks = runtime.marks()
    assert set(marks) == {"surface_dispatch", "price_check", "editorial_tick"}
    for name, job in marks.items():
        assert job["last_started_at"] and job["last_finished_at"], name
        assert job["last_finished_at"] >= job["last_started_at"], name
        assert job["last_duration_s"] is not None and job["last_duration_s"] >= 0, name
        assert job["interval_seconds"] == 0.01, name
        assert job["runs"] >= 1, name


FOURTH_JOB = pytest.mark.xfail(
    strict=True,
    reason="DS-1.3a: the fourth job, discovery, arrives with DS-1.3b (docs/discovery/stage2/plan.md §2.4, ADR-D01 item 3)",
)


@FOURTH_JOB
def test_the_discovery_job_is_the_fourth_and_leaves_marks() -> None:
    """ADR-D01 item 3: `discovery` beside the three jobs, on a thread of its
    own, registered whatever the switches of v2 say -- its duties (the
    registers, the retention, the polling of what was paid for) do not wait
    for search to be switched on."""

    service = _Service()
    runtime = _runtime(service)
    assert [job.name for job in runtime.jobs] == ["surface_dispatch", "price_check", "editorial_tick", "discovery"]
    runtime.start()
    try:
        assert service.discovered.wait(timeout=5), "the discovery job never ran"
        assert service.ticked_twice.wait(timeout=5)
    finally:
        runtime.stop()
    marks = runtime.marks()
    assert set(marks) == {"surface_dispatch", "price_check", "editorial_tick", "discovery"}
    discovery = marks["discovery"]
    assert discovery["last_started_at"] and discovery["last_finished_at"]
    assert discovery["last_error"] is None
    assert discovery["runs"] >= 1
    assert discovery["interval_seconds"] == 0.01


@FOURTH_JOB
def test_a_discovery_turn_runs_while_the_tick_holds_its_lock() -> None:
    """Risk R1 of the plan: the network of the discovery job -- the registers
    now, search later -- must never wait for a generation, and a busy tick
    must not delay it."""

    service = _Service(tick_blocks=True)
    runtime = _runtime(service)
    assert "discovery" in [job.name for job in runtime.jobs]
    runtime.start()
    try:
        assert service.tick_started.wait(timeout=5), "the tick never started"
        service.discovered.clear()
        assert service.discovered.wait(timeout=5), "no discovery turn ran while the tick was busy"
        assert any(service.discovery_seen_tick_locked), "the discovery turn never overlapped the tick"
    finally:
        service.tick_release.set()
        runtime.stop()


def test_a_job_that_never_ran_says_so() -> None:
    job = PeriodicJob("idle", lambda: None, interval_seconds=30)
    marks = job.marks()
    assert marks["last_started_at"] is None
    assert marks["last_finished_at"] is None
    assert marks["runs"] == 0


def test_stop_ends_every_thread_promptly() -> None:
    service = _Service()
    runtime = _runtime(service, interval=30)
    runtime.start()
    time.sleep(0.05)
    started = time.monotonic()
    runtime.stop()
    assert time.monotonic() - started < 5, "stop() waited for the whole interval"
    assert not runtime.is_alive()


def test_start_is_idempotent() -> None:
    service = _Service()
    runtime = _runtime(service, interval=30)
    runtime.start()
    threads_before = threading.active_count()
    runtime.start()
    try:
        assert threading.active_count() == threads_before
    finally:
        runtime.stop()
