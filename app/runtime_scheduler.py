from __future__ import annotations

import threading
import time

from app.service import AINewsService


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
                self.service.run_scheduler_tick()
            except Exception as exc:  # pragma: no cover - defensive runtime logging
                print(f"[scheduler] tick failed: {exc}")
            self._stop_event.wait(timeout=self.interval_seconds)
