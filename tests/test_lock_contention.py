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
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.service import AINewsService, synchronized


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

    `db.lock` is an `RLock`, and several service methods rely on that -- a
    locked publication calls the locked state helpers. Swapping it for a plain
    `Lock` during a refactor would deadlock instead of failing a test, so the
    property is pinned here.
    """

    assert isinstance(service.db.lock, type(threading.RLock()))
    with service.db.lock:
        with service.db.lock:
            assert service.db.conn.execute("SELECT 1").fetchone()[0] == 1


def _elapsed(fn) -> float:
    start = time.monotonic()
    fn()
    return time.monotonic() - start


# --- The digest rebuild ----------------------------------------------------
#
# Hiding a post of a week that already has a digest rebuilds that digest: up to
# nineteen model calls and a cover. Until now the whole rebuild ran inside the
# `@synchronized` action, so a moderator pressing "hide" stopped every reader
# of SQLite -- `/readyz`, the public feed, sign-in -- for minutes.


def _slow_digest_text(service: AINewsService, monkeypatch, started: threading.Event, release: threading.Event):
    def generate(*_args, **_kwargs):
        started.set()
        assert release.wait(timeout=10), "the test never released the provider"
        return "Итоги недели\n\nМедленно, но написано."

    monkeypatch.setattr(service.generator, "generate_weekly_digest", generate)


def _week_with_a_digest(service: AINewsService, sample_raw_items) -> str:
    """Two public posts (Monday and Tuesday of 2026-09-07) and the digest of their week.

    Two, because hiding the only post of a week leaves nothing to write a
    digest from: the rebuild under test needs a post to remain.
    """

    monday = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-09-07")
    service.moderate(monday.draft_id, "lock-week-approve-1", "approve", "tester")
    service.publish_if_approved(monday.draft_id, "2026-09-07")
    other_items = [
        replace(item, url=item.url.replace("/news/", "/other/"), title=f"{item.title} bis")
        for item in sample_raw_items
    ]
    tuesday = service.ingest_and_prepare(other_items, scheduled_post_date="2026-09-08")
    service.moderate(tuesday.draft_id, "lock-week-approve-2", "approve", "tester")
    service.publish_if_approved(tuesday.draft_id, "2026-09-08")
    assert service.build_weekly_digest("2026-09-13", ["2026-09-07", "2026-09-08"])
    return monday.draft_id


def test_the_digest_rebuild_after_hide_does_not_hold_the_database_lock(
    service: AINewsService, sample_raw_items, monkeypatch
) -> None:
    draft_id = _week_with_a_digest(service, sample_raw_items)
    started, release = threading.Event(), threading.Event()
    _slow_digest_text(service, monkeypatch, started, release)
    failure: list[BaseException] = []

    def hide() -> None:
        try:
            service.hide(draft_id, "lock-hide", "moderator")
        except BaseException as exc:  # noqa: BLE001 - re-raised in the main thread
            failure.append(exc)

    worker = threading.Thread(target=hide, daemon=True)
    worker.start()
    assert started.wait(timeout=10), "hiding the post never reached the digest model"

    acquired = service.db.lock.acquire(timeout=5)
    if acquired:
        service.db.lock.release()

    release.set()
    worker.join(timeout=15)

    assert acquired, "db.lock was held across the digest rebuild"
    assert not failure, failure
    row = service.db.conn.execute(
        "SELECT state, visibility, body_ru FROM weekly_summaries WHERE week_key = ?", ("2026-09-13",)
    ).fetchone()
    assert row["state"] == "awaiting_moderation" and row["visibility"] == "unpublished"
    assert "Медленно" in row["body_ru"]


def test_two_generations_never_interleave(service: AINewsService, sample_raw_items, monkeypatch) -> None:
    """The generator keeps per-call state (prompt logs, the last review), so
    model calls are serialised by the generator lock even though `db.lock` no
    longer does it for them."""

    draft_id = _week_with_a_digest(service, sample_raw_items)
    started, release = threading.Event(), threading.Event()
    _slow_digest_text(service, monkeypatch, started, release)

    worker = threading.Thread(target=lambda: service.hide(draft_id, "lock-hide-2", "moderator"), daemon=True)
    worker.start()
    assert started.wait(timeout=10)

    # A second generation must wait for the first one to finish...
    assert not service.generation_lock.acquire(timeout=0.3), "a second generation could start mid-call"
    # ...while a plain database reader gets through.
    assert service.db.lock.acquire(timeout=5)
    service.db.lock.release()

    release.set()
    worker.join(timeout=15)
    assert service.generation_lock.acquire(timeout=5)
    service.generation_lock.release()


def test_generation_never_starts_under_the_database_lock(service: AINewsService) -> None:
    """The lock order is generator -> database, never the other way round.

    A `@synchronized` method that reaches the generator would take the locks in
    the wrong order and could deadlock against a rebuild that is about to write
    its result; the service refuses it outright instead."""

    @synchronized
    def rebuild_under_db_lock(self: AINewsService) -> str:
        return self.build_weekly_digest("2026-09-13", ["2026-09-07"])

    with pytest.raises(RuntimeError, match="db.lock"):
        rebuild_under_db_lock(service)


# --- Day generation and the scheduler tick ---------------------------------
#
# The tick was `@synchronized` as a whole, so the daily draft (5-13 text calls
# and a cover) and the Sunday digest were written with `db.lock` held: the
# service answered nothing for the length of a generation, twice a day.


def _slow_post_text(service: AINewsService, monkeypatch, started: threading.Event, release: threading.Event):
    original = service.generator.generate_post

    def generate(*args, **kwargs):
        started.set()
        assert release.wait(timeout=10), "the test never released the provider"
        return original(*args, **kwargs)

    monkeypatch.setattr(service.generator, "generate_post", generate)


def _lock_is_free_while(service: AINewsService, work, started: threading.Event, release: threading.Event) -> None:
    failure: list[BaseException] = []

    def run() -> None:
        try:
            work()
        except BaseException as exc:  # noqa: BLE001 - re-raised in the main thread
            failure.append(exc)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    assert started.wait(timeout=10), "the work never reached the model"
    acquired = service.db.lock.acquire(timeout=5)
    if acquired:
        service.db.lock.release()
    release.set()
    worker.join(timeout=15)
    assert acquired, "db.lock was held across the model call"
    assert not failure, failure


def test_the_daily_tick_generates_outside_the_database_lock(service: AINewsService, monkeypatch) -> None:
    started, release = threading.Event(), threading.Event()
    _slow_post_text(service, monkeypatch, started, release)
    friday_morning = datetime(2026, 9, 11, 7, 0, tzinfo=ZoneInfo(service.settings.timezone))
    outcome: dict[str, str] = {}

    _lock_is_free_while(service, lambda: outcome.update(service.run_scheduler_tick(now=friday_morning)), started, release)

    assert outcome["action"] == "daily_draft_prepared"


def test_the_sunday_tick_builds_the_digest_outside_the_database_lock(
    service: AINewsService, sample_raw_items, monkeypatch
) -> None:
    _week_with_a_digest(service, sample_raw_items)
    service.db.conn.execute("DELETE FROM weekly_summaries")
    service.db.conn.commit()
    started, release = threading.Event(), threading.Event()
    _slow_digest_text(service, monkeypatch, started, release)
    sunday = datetime(2026, 9, 13, 10, 0, tzinfo=ZoneInfo(service.settings.timezone))
    outcome: dict[str, str] = {}

    _lock_is_free_while(service, lambda: outcome.update(service.run_scheduler_tick(now=sunday)), started, release)

    assert outcome["action"] == "digest_built"


def test_generate_now_runs_outside_the_database_lock(service: AINewsService, monkeypatch) -> None:
    started, release = threading.Event(), threading.Event()
    _slow_post_text(service, monkeypatch, started, release)
    friday_morning = datetime(2026, 9, 11, 7, 0, tzinfo=ZoneInfo(service.settings.timezone))

    _lock_is_free_while(service, lambda: service.generate_daily_draft_now(now=friday_morning), started, release)


def test_regenerate_from_the_desk_runs_outside_the_database_lock(
    service: AINewsService, sample_raw_items, monkeypatch
) -> None:
    # The regeneration corpus is the day's news, and the sample items are dated now.
    today = datetime.now(ZoneInfo(service.settings.timezone)).date().isoformat()
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date=today)
    started, release = threading.Event(), threading.Event()
    _slow_post_text(service, monkeypatch, started, release)
    outcome: dict[str, object] = {}

    _lock_is_free_while(
        service,
        lambda: outcome.update(service.moderate_with_result(draft.draft_id, "lock-regen", "regenerate", "moderator")),
        started,
        release,
    )

    assert outcome["effective_draft_id"] != draft.draft_id
    assert service._draft_state(draft.draft_id) == "superseded"


def test_a_job_status_read_answers_while_the_generation_holds_its_lock(
    settings, service: AINewsService, monkeypatch
) -> None:
    """The console polls `/api/moderation/jobs/*` next to the request it is
    waiting for. The registry has a lock of its own, so the read answers while
    `generate_daily_draft_now` sits inside a model call under
    `generation_lock` -- and reports the stage that call belongs to."""

    from fastapi.testclient import TestClient

    from app.moderation_api import build_app

    started, release = threading.Event(), threading.Event()
    _slow_post_text(service, monkeypatch, started, release)
    friday_morning = datetime(2026, 9, 11, 7, 0, tzinfo=ZoneInfo(service.settings.timezone))
    worker = threading.Thread(
        target=lambda: service.generate_daily_draft_now(now=friday_morning), daemon=True
    )
    worker.start()
    assert started.wait(timeout=10)
    assert not service.generation_lock.acquire(timeout=0.2), "the generation should hold its lock"

    client = TestClient(build_app(settings=settings, service=service))
    headers = {"X-Moderator-Token": settings.moderator_token}
    active = client.get("/api/moderation/jobs/active", headers=headers)
    assert active.status_code == 200, active.text
    jobs = active.json()["jobs"]
    assert [job["kind"] for job in jobs] == ["generate"]
    job = jobs[0]
    assert job["status"] == "running"
    assert job["stage"] in {"select", "write"}
    assert 0 <= job["percent"] < 100
    assert job["eta_seconds"] > 0
    assert set(job) >= {"stage_index", "stage_total", "round", "rounds", "result"}
    # Nothing of the material travels with the status.
    assert "prompt" not in active.text and "body" not in active.text

    single = client.get(f"/api/moderation/jobs/generate/{job['entity_key']}", headers=headers)
    assert single.status_code == 200
    assert single.json()["entity_key"] == job["entity_key"]

    release.set()
    worker.join(timeout=20)
    finished = client.get(f"/api/moderation/jobs/generate/{job['entity_key']}", headers=headers).json()
    assert finished["status"] == "done"
    assert finished["percent"] == 100
    assert finished["result"]["draft_id"]
    missing = client.get("/api/moderation/jobs/generate/never", headers=headers)
    assert (missing.status_code, missing.json()["code"]) == (404, "not_found")
    assert client.get("/api/moderation/jobs/active").status_code == 401
