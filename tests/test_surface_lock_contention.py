"""A slow surface must not stop the rest of the service.

The sibling of `tests/test_lock_contention.py`, for the same reason and by the
same method. Publishing to a surface is a round trip to somebody else's API, and
there are now several of them per material. If any of it ran under `db.lock`,
one unreachable Telegram would queue every authenticated request behind a
30-second timeout -- and the scheduler runs this loop every 30 seconds.

`TestClient` is single-threaded and never contends the lock, so this uses
threads directly. It is the only thing standing between a future refactor that
moves the dispatch back inside `run_scheduler_tick` -- which is `@synchronized` --
and a service that stops answering while it talks to Telegram.
"""

from __future__ import annotations

import threading
from datetime import timedelta


from app.service import AINewsService
from app.surfaces.base import PublicationReceipt, RenderedPost
from app.time_utils import utc_now_naive


class _BlockingPublisher:
    kind = "telegram"

    def __init__(self, started: threading.Event, release: threading.Event) -> None:
        self.started = started
        self.release = release

    def check(self):  # pragma: no cover - not the subject here
        raise NotImplementedError

    def render(self, payload):
        return RenderedPost(text=payload.body, visible_length=len(payload.body), limit=100_000)

    def publish(self, rendered, *, idempotency_key):
        self.started.set()
        assert self.release.wait(timeout=10), "the test never released the publisher"
        return PublicationReceipt(external_id="1", detail="ok")

    def retract(self, receipt):  # pragma: no cover - not the subject here
        raise NotImplementedError


def test_a_hanging_surface_does_not_hold_the_database_lock(
    surface_service: AINewsService, telegram_surface: str, approved_draft, monkeypatch
) -> None:
    started = threading.Event()
    release = threading.Event()
    monkeypatch.setattr(
        "app.surface_service.build_publisher",
        lambda kind, *, secrets, config: _BlockingPublisher(started, release),
    )

    surface_service.surfaces.schedule(
        surface_id=telegram_surface, entity_kind="post",
        entity_key=approved_draft.draft_id,
        publish_at=utc_now_naive() - timedelta(seconds=1),
    )

    worker = threading.Thread(target=surface_service.surfaces.dispatch_due, daemon=True)
    worker.start()
    try:
        assert started.wait(timeout=10), "the dispatch never reached the publisher"

        # The publisher is parked mid-send. Any other caller must still get through.
        acquired = surface_service.db.lock.acquire(timeout=5)
        assert acquired, "the surface dispatch held db.lock across an outbound call"
        surface_service.db.lock.release()
    finally:
        release.set()
        worker.join(timeout=10)


# The order and lock discipline of the loop itself are asserted behaviourally in
# `tests/test_runtime_scheduler.py`; the source-text check that stood here passed
# or failed on how the line was spelled, not on what it did.
