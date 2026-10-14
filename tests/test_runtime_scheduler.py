"""The scheduler, observed rather than read.

Three duties -- surface dispatch, the price check, the editorial tick -- used
to run one after another on a single thread, and left no trace of when they
last ran or how it went. A tick that hung (on a lock, on a socket) hung the
dispatch with it, and nothing on the outside could tell a hung loop from a
quiet one. Now each duty is a `PeriodicJob` on its own thread, and each keeps
marks (`last_started_at`, `last_finished_at`, `last_duration_s`, `last_error`)
that `/readyz` reports. A fourth joined them with Discovery v2: the turn of
the `discovery` job (step DS-1.3b). These tests run the real jobs against a
stub service and look at what they did.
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
    assert set(marks) == {"surface_dispatch", "price_check", "editorial_tick", "discovery"}
    for name, job in marks.items():
        assert job["last_started_at"] and job["last_finished_at"], name
        assert job["last_finished_at"] >= job["last_started_at"], name
        assert job["last_duration_s"] is not None and job["last_duration_s"] >= 0, name
        assert job["interval_seconds"] == 0.01, name
        assert job["runs"] >= 1, name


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


# --- G-S2 F-5: the turn of `discovery` is paced from its start --------------------------------------
#
# The turn of `discovery` spends up to its budget (20 s) of the scheduler's
# interval (30 s), and its fetches stop while a whole fetch (10 s) no longer
# fits: waited 30 s *after* the turn, the thread fetched some 10 s in 40.
# Three owners publishing at one time could not fetch the pages of their
# search before the cutoff (`tests/discovery/test_fetch_capacity.py`). Its
# interval is counted from the start of a turn, and a turn that left pages of
# a run before its cutoff is followed at once; the three other jobs wait their
# interval after the turn, as they always have.


class _Pausing:
    """The stop event of a job's loop, recording the waits and stopping after `turns` of them."""

    def __init__(self, turns: int) -> None:
        self.turns = turns
        self.waits: list[float] = []

    def is_set(self) -> bool:
        return len(self.waits) >= self.turns

    def wait(self, timeout: float | None = None) -> bool:
        self.waits.append(float(timeout or 0.0))
        return False

    def set(self) -> None:
        return None

    def clear(self) -> None:
        return None


def test_the_discovery_job_counts_its_interval_from_the_start_of_a_turn() -> None:
    discovery = _runtime(_Service(), interval=30).jobs[-1]

    assert discovery.name == "discovery"
    assert discovery.pause_after(12.0, {}) == 18.0
    assert discovery.pause_after(45.0, {}) == 0.0


def test_a_discovery_turn_that_left_pages_before_a_cutoff_is_followed_at_once() -> None:
    discovery = _runtime(_Service(), interval=30).jobs[-1]

    assert discovery.pause_after(12.0, {"again": True}) == 0.0
    assert discovery.pause_after(12.0, {"again": False}) == 18.0
    # A turn that failed returns nothing, and asks for nothing.
    assert discovery.pause_after(3.0, None) == 27.0


def test_the_other_jobs_still_wait_their_whole_interval_after_a_turn() -> None:
    """The surface dispatch, the price check and the editorial tick do not change."""

    for job in _runtime(_Service(), interval=30).jobs[:3]:
        assert job.pause_after(12.0, {"again": True}) == 30.0, job.name
        assert job.pause_after(45.0, None) == 30.0, job.name


def test_the_thread_waits_what_the_job_says() -> None:
    results = iter([{"again": True}, {}, None])
    discovery = _runtime(_Service(), interval=30).jobs[-1]
    discovery.action = lambda: next(results)
    pausing = _Pausing(turns=2)
    discovery._stop_event = pausing  # type: ignore[assignment]

    discovery._loop()

    assert pausing.waits[0] == 0.0
    assert 29.0 < pausing.waits[1] <= 30.0
    dispatch = _runtime(_Service(), interval=30).jobs[0]
    dispatch.action = lambda: {"again": True}
    pausing = _Pausing(turns=1)
    dispatch._stop_event = pausing  # type: ignore[assignment]
    dispatch._loop()
    assert pausing.waits == [30.0]


# --- G-S2 F-8: a turn of `discovery` that failed is one line, not a third traceback ---------------------
#
# A defect of one step of the `discovery` job was logged with its traceback
# where it happened (`app/discovery/runs.py`), again by the job for the step
# (`app/discovery/job.py`), and a third time here for `DiscoveryTurnError`,
# which only names the steps: three ERROR tracebacks every turn, some 6 500 a
# day for one defect that persists, and the rotation of the log losing what is
# worth reading in a day or two.


@pytest.mark.xfail(strict=True, reason="G-S2 F-8: DiscoveryTurnError is logged with a traceback of its own")
def test_a_failed_discovery_turn_is_one_line_without_a_traceback(caplog: pytest.LogCaptureFixture) -> None:
    from app.discovery.job import DiscoveryTurnError

    def fail() -> None:
        raise DiscoveryTurnError("steps failed: fetch")

    job = PeriodicJob("discovery", fail, interval_seconds=30)
    with caplog.at_level(logging.ERROR, logger="app.runtime_scheduler"):
        job.run_once()

    assert job.marks()["last_error"] == "DiscoveryTurnError"
    [record] = [record for record in caplog.records if record.name == "app.runtime_scheduler"]
    assert record.levelno == logging.ERROR and record.exc_info is None
    assert "steps failed: fetch" in record.getMessage()
