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

import threading
import time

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
    """Just enough of `AINewsService` for the runtime: three duties and a lock."""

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
        self.dispatch_seen_tick_locked: list[bool] = []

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
    the failure must be readable afterwards, not only in a log line."""

    service = _Service(fail_dispatch=True)
    runtime = _runtime(service)
    runtime.start()
    try:
        assert service.ticked_twice.wait(timeout=5), "the tick did not complete two turns"
    finally:
        runtime.stop()
    assert "dispatch-raised" in service.journal
    marks = runtime.marks()
    assert marks["surface_dispatch"]["last_error"] == "RuntimeError: Telegram is down"
    assert marks["editorial_tick"]["last_error"] is None
    assert marks["editorial_tick"]["runs"] >= 2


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
