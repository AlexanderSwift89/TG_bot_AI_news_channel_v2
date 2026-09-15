from __future__ import annotations

import logging
import threading
import time

from app.service import AINewsService

logger = logging.getLogger(__name__)


class SchedulerRuntime:
    def __init__(self, service: AINewsService, interval_seconds: int) -> None:
        self.service = service
        self.interval_seconds = interval_seconds
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="ai-news-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=3)

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                # Deliberately before the tick and outside it. `run_scheduler_tick`
                # is `@synchronized`, so anything called from inside it holds
                # `db.lock` for its whole duration -- and a surface dispatch is a
                # round trip to Telegram. Driving it from here keeps every
                # outbound call out of the lock, which is the property
                # `tests/test_lock_contention.py` exists to defend.
                self.service.surfaces.dispatch_due()
            except Exception:  # pragma: no cover - defensive runtime logging
                logger.exception("surface dispatch failed")
            try:
                # Same discipline as the dispatch above: a price page fetch is a
                # network round trip and must not run under the tick's lock.
                self.service.sync_usage_rates_if_due()
            except Exception:  # pragma: no cover - defensive runtime logging
                logger.exception("price list check failed")
            try:
                self.service.run_scheduler_tick()
            except Exception:  # pragma: no cover - defensive runtime logging
                # `print` used to send this to stdout with no level, no timestamp
                # and no traceback, in the one long-running loop the service has.
                # `main` configures logging precisely so failures here are
                # filterable in the container log; `exception` keeps the traceback.
                logger.exception("scheduler tick failed")
            self._stop_event.wait(timeout=self.interval_seconds)
