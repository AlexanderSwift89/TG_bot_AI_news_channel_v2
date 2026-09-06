"""What the shared database lock does and does not hold up.

`@synchronized` wraps a service method in `db.lock`, and until now the image
provider was called from inside that lock: `publish_if_approved` could spend up
to two passes of (an LLM call + two 120-second image requests) with the lock
held, and every other authenticated request that touches SQLite waited behind it.

`TestClient` is single-threaded, so the whole suite never contends the lock even
once -- which is why this file uses threads directly. It is the only place that
can tell "the provider runs outside the lock" from "the provider runs inside it",
and therefore the only thing standing between a future refactor and a silent
regression back to a service that stops answering while it draws a picture.
"""

from __future__ import annotations

import threading
import time

from app.service import AINewsService


def _slow_cover(service: AINewsService, monkeypatch, started: threading.Event, release: threading.Event):
    """An image provider that blocks until the test lets it finish.

    Stands in for the real one, whose budget is minutes. The events make the
    timing deterministic: no sleeps, no races, and the test fails by hanging its
    own barrier rather than by being slow on a loaded machine.
    """

    def generate(*_args, **_kwargs):
        started.set()
        assert release.wait(timeout=10), "the test never released the provider"
        return "data:image/png;base64,U0xPVw=="

    monkeypatch.setattr(service.generator, "generate_image", generate)


def test_a_slow_cover_does_not_hold_the_database_lock(
    service: AINewsService, sample_raw_items, monkeypatch
) -> None:
    """Another caller must get through while the provider is still working.

    This is the property the narrowing buys. Before it, the assertion below
    timed out: the reader could not take `db.lock` until the provider returned.
    """

    draft = service.ingest_and_prepare(sample_raw_items)
    service.moderate(
        draft_id=draft.draft_id,
        request_id="lock-approve",
        action="approve",
        actor="moderator",
    )

    started = threading.Event()
    release = threading.Event()
    _slow_cover(service, monkeypatch, started, release)

    # Force the publication down the cover-generation path.
    service.db.conn.execute(
        "UPDATE post_drafts SET image_url = NULL WHERE draft_id = ?", (draft.draft_id,)
    )
    service.db.conn.commit()

    failure: list[BaseException] = []

    def publish() -> None:
        try:
            service.publish_if_approved(draft.draft_id, "2026-09-06")
        except BaseException as exc:  # noqa: BLE001 - re-raised in the main thread
            failure.append(exc)

    worker = threading.Thread(target=publish, daemon=True)
    worker.start()
    assert started.wait(timeout=10), "the publication never reached the image provider"

    # The provider is mid-call. Probe the lock itself rather than some method
    # that happens to be decorated: `db.lock.acquire(timeout=...)` asks exactly
    # the question under test, and stays true no matter which methods carry
    # `@synchronized` after a refactor.
    acquired = service.db.lock.acquire(timeout=5)
    if acquired:
        service.db.lock.release()

    release.set()
    worker.join(timeout=15)

    assert acquired, "db.lock was held across the image provider call"
    assert not failure, failure


def test_the_publication_still_commits_its_cover(
    service: AINewsService, sample_raw_items, monkeypatch
) -> None:
    """Moving the call out of the lock must not lose the result.

    The write still happens under the lock; only the network wait moved out. If
    a refactor drops the second acquisition, this is what notices.
    """

    draft = service.ingest_and_prepare(sample_raw_items)
    service.moderate(
        draft_id=draft.draft_id,
        request_id="lock-approve-2",
        action="approve",
        actor="moderator",
    )
    service.db.conn.execute(
        "UPDATE post_drafts SET image_url = NULL WHERE draft_id = ?", (draft.draft_id,)
    )
    service.db.conn.commit()

    started, release = threading.Event(), threading.Event()
    _slow_cover(service, monkeypatch, started, release)
    release.set()  # no blocking needed here

    assert service.publish_if_approved(draft.draft_id, "2026-09-06") == "published"

    stored = service.db.conn.execute(
        "SELECT image_url FROM published_posts WHERE draft_id = ?", (draft.draft_id,)
    ).fetchone()
    assert stored["image_url"].startswith("/api/images/")
    row = service.db.load_image(int(stored["image_url"].rsplit("/", 1)[1]))
    assert bytes(row["bytes"]) == b"SLOW"


def test_the_lock_is_reentrant_for_nested_service_calls(service: AINewsService) -> None:
    """A `@synchronized` method may call another one.

    `db.lock` is an `RLock`, and several service methods rely on that -- publish
    reaches `_refresh_digest_for_date`, which is synchronized in its own right.
    Swapping it for a plain `Lock` during a refactor would deadlock instead of
    failing a test, so the property is pinned here.
    """

    assert isinstance(service.db.lock, type(threading.RLock()))
    with service.db.lock:
        with service.db.lock:
            assert service.db.conn.execute("SELECT 1").fetchone()[0] == 1


def _elapsed(fn) -> float:
    start = time.monotonic()
    fn()
    return time.monotonic() - start
