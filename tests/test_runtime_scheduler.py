"""The scheduler loop, observed rather than read.

`SchedulerRuntime._loop` has three duties per turn and one rule: the two
network-bound ones (surface dispatch, price check) run *before* and *outside*
the `@synchronized` tick, so `db.lock` is never held across an outbound call.
The old guard asserted this on the function's source text, which a refactor
that moves the same line into a helper would pass or fail for the wrong
reason. This one runs the real loop against a stub service and looks at what
it did and in what order.
"""

from __future__ import annotations

import threading
import time

from app.runtime_scheduler import SchedulerRuntime


class _Surfaces:
    def __init__(self, journal: list[str], lock: threading.RLock) -> None:
        self.journal = journal
        self.lock = lock
        self.lock_held_during_dispatch: list[bool] = []

    def dispatch_due(self) -> list:
        # `acquire(blocking=False)` on an RLock held by *this* thread would
        # succeed; the loop runs everything on one thread, so what is
        # observable is whether the tick's critical section is open now.
        self.lock_held_during_dispatch.append(self.lock._is_owned())
        self.journal.append("dispatch")
        return []


class _Service:
    """Just enough of `AINewsService` for the loop: three duties and a lock."""

    def __init__(self, fail_dispatch: bool = False) -> None:
        self.journal: list[str] = []
        self.lock = threading.RLock()
        self.surfaces = _Surfaces(self.journal, self.lock)
        self.turns = threading.Event()
        self.fail_dispatch = fail_dispatch
        if fail_dispatch:
            self.surfaces.dispatch_due = self._failing_dispatch  # type: ignore[method-assign]

    def _failing_dispatch(self) -> list:
        self.journal.append("dispatch-raised")
        raise RuntimeError("Telegram is down")

    def sync_usage_rates_if_due(self) -> None:
        self.journal.append("prices")

    def run_scheduler_tick(self) -> dict:
        with self.lock:
            self.journal.append("tick")
        if self.journal.count("tick") >= 2:
            self.turns.set()
        return {}


def _run_two_turns(service: _Service) -> None:
    runtime = SchedulerRuntime(service=service, interval_seconds=0.01)  # type: ignore[arg-type]
    runtime.start()
    try:
        assert service.turns.wait(timeout=5), "the loop did not complete two turns"
    finally:
        runtime.stop()


def test_each_turn_runs_dispatch_then_prices_then_the_tick() -> None:
    service = _Service()
    _run_two_turns(service)
    first_turn = service.journal[:3]
    assert first_turn == ["dispatch", "prices", "tick"], service.journal
    # The dispatch ran with the tick's critical section closed every time.
    assert service.surfaces.lock_held_during_dispatch
    assert not any(service.surfaces.lock_held_during_dispatch)


def test_a_failing_dispatch_does_not_stop_the_tick() -> None:
    """One unreachable surface must not take publication down with it."""

    service = _Service(fail_dispatch=True)
    _run_two_turns(service)
    assert "dispatch-raised" in service.journal
    assert service.journal.count("tick") >= 2


def test_stop_ends_the_loop_promptly() -> None:
    service = _Service()
    runtime = SchedulerRuntime(service=service, interval_seconds=30)  # type: ignore[arg-type]
    runtime.start()
    time.sleep(0.05)
    started = time.monotonic()
    runtime.stop()
    assert time.monotonic() - started < 5, "stop() waited for the whole interval"
    assert runtime._thread is not None and not runtime._thread.is_alive()
