"""The background duties of the service, each on its own thread, each leaving marks.

Four duties: delivering due surface publications, checking the price lists,
the editorial tick (SLA, due publications, the day's draft, the Sunday
digest), and the turn of Discovery v2 (`app/discovery/job.py`: the policy's
registers now, the search of a topic from wave 2 on). They used to share one
thread and run in turn, which meant a tick
busy for the minutes a generation takes -- or hung on a socket -- delayed a
Telegram delivery by as much; and the loop kept no record of itself, so a
hung thread inside a live process looked exactly like a quiet one.

`PeriodicJob` is the smallest thing that fixes both: one duty, one daemon
thread, a fixed interval, and marks of the last turn (`last_started_at`,
`last_finished_at`, `last_duration_s`, `last_error`) that `/readyz` reports.
Nothing here restarts anything: a stuck job is for an operator to look at,
and a container restart mid-generation is a paid model call thrown away.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from app.discovery.job import DiscoveryTurnError, turn_wants_another
from app.service import AINewsService
from app.time_utils import utc_now_naive

logger = logging.getLogger(__name__)


class PeriodicJob:
    """One duty on one daemon thread, run every `interval_seconds`.

    An exception in a turn is logged with its traceback, and its class name is
    kept as `last_error` until a turn succeeds; it never ends the thread. Only
    the class: the marks are served by `/readyz`, which is public, and the text
    of an exception here carries provider error bodies, URLs, file paths and
    account ids. Whoever needs the text reads the log. A failed turn of
    `discovery` (`DiscoveryTurnError`) is one line naming its steps, without a
    traceback: each step's failure was logged with its own where it happened
    (G-S2 F-8). Marks are read from other threads (the readiness probe), so
    they are copied out under a lock as one consistent snapshot.
    """

    def __init__(
        self,
        name: str,
        action: Callable[[], object],
        interval_seconds: float,
        *,
        from_start: bool = False,
        again: Callable[[object], bool] | None = None,
    ) -> None:
        self.name = name
        self.action = action
        self.interval_seconds = interval_seconds
        # How the job waits between turns (`pause_after`): its interval after
        # the turn, as the three duties of v1 have always waited; or counted
        # from the turn's start, and not at all while the turn's result says
        # there is work that must not wait (G-S2 F-5).
        self.from_start = from_start
        self._again = again
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._marks_lock = threading.Lock()
        self._last_started_at: str | None = None
        self._last_finished_at: str | None = None
        self._last_duration_s: float | None = None
        self._last_error: str | None = None
        self._runs = 0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name=f"ai-news-{self.name}", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 3) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=timeout)

    def is_alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def run_once(self) -> object:
        """One turn: the action, timed, with its outcome written to the marks. What the action returned; `None` when it failed."""
        started = time.monotonic()
        with self._marks_lock:
            self._last_started_at = utc_now_naive().isoformat()
        error: str | None = None
        result: object = None
        try:
            result = self.action()
        except DiscoveryTurnError as exc:
            # It names the steps, codes only (I-D12); their tracebacks are in the log already.
            error = type(exc).__name__
            logger.error("%s failed: %s", self.name, exc)
        except Exception as exc:  # a failed turn is recorded, never fatal
            error = type(exc).__name__
            logger.exception("%s failed", self.name)
        with self._marks_lock:
            self._last_finished_at = utc_now_naive().isoformat()
            self._last_duration_s = round(time.monotonic() - started, 3)
            self._last_error = error
            self._runs += 1
        return result

    def pause_after(self, duration: float, result: object) -> float:
        """How long the thread waits after a turn that took `duration` seconds and returned `result`.

        The whole interval, after the turn -- the surface dispatch, the price
        check and the editorial tick, as they always have. A job paced
        `from_start` waits what is left of its interval from the turn's start:
        its turns start `interval_seconds` apart, the next at once after a
        longer one. And a job whose `again` reads in the turn's result work
        that must not wait -- the pages of a run before its cutoff -- starts
        the next turn at once (G-S2 F-5).
        """

        if self._again is not None and self._again(result):
            return 0.0
        if self.from_start:
            return max(self.interval_seconds - duration, 0.0)
        return self.interval_seconds

    def marks(self) -> dict[str, object]:
        with self._marks_lock:
            return {
                "interval_seconds": self.interval_seconds,
                "last_started_at": self._last_started_at,
                "last_finished_at": self._last_finished_at,
                "last_duration_s": self._last_duration_s,
                "last_error": self._last_error,
                "runs": self._runs,
            }

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            started = time.monotonic()
            result = self.run_once()
            self._stop_event.wait(timeout=self.pause_after(time.monotonic() - started, result))


class SchedulerRuntime:
    """The four jobs of the service, started and stopped together.

    The surface dispatch and the price check are network round trips; the
    tick holds the generator lock for the length of a generation; the
    `discovery` job reads the registers of the topic policy, and from wave 2
    on runs the search of a topic, outside both locks. On separate threads
    none of them waits for another, and every one of them keeps `db.lock` for
    its reads and writes only (`tests/test_lock_contention.py`,
    `tests/test_surface_lock_contention.py`, `tests/test_discovery_job.py`).

    `discovery` is registered whatever the switches of Discovery v2 say: the
    registers, the retention and the polling of what was paid for are its
    duties at every step of a rollback (ADR-D01 item 3; plan §2.4, §6). Its
    turns start an interval apart, counted from each turn's start, and one
    after another while the pages of a run wait before its cutoff: the
    fetches of a day fit between `S` and the cutoff only so (G-S2 F-5).
    """

    def __init__(self, service: AINewsService, interval_seconds: float) -> None:
        self.service = service
        self.interval_seconds = interval_seconds
        self.jobs: tuple[PeriodicJob, ...] = (
            PeriodicJob("surface_dispatch", service.surfaces.dispatch_due, interval_seconds),
            PeriodicJob("price_check", service.sync_usage_rates_if_due, interval_seconds),
            PeriodicJob("editorial_tick", service.run_scheduler_tick, interval_seconds),
            PeriodicJob(
                "discovery", service.run_discovery_turn, interval_seconds, from_start=True, again=turn_wants_another
            ),
        )

    def start(self) -> None:
        for job in self.jobs:
            job.start()

    def stop(self) -> None:
        for job in self.jobs:
            job.stop()

    def is_alive(self) -> bool:
        return any(job.is_alive() for job in self.jobs)

    def marks(self) -> dict[str, dict[str, object]]:
        return {job.name: job.marks() for job in self.jobs}
