"""What `/readyz` says of Discovery v2: aggregates and codes, from memory (I-D12, step DS-3.9).

`/readyz` is public. It shows the breakers of the Search API and how long each
has not been closed, the hour's requests, the canary, the abandoned extraction
threads, the freshness of the registers -- and the runs: how many are active
and how many ended `ready`, `partial` or `failed` in the last day, as the
`discovery` job last counted them. Never an owner, a topic, a brief, a query or
an address. The job counts after a turn's steps, at most once a minute, and
never waits for `db.lock`: the probe reads the count from memory.
"""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from app.config import Settings
from app.discovery.job import RUN_MARKS_SECONDS, DiscoveryJob
from app.discovery.store import PoolEntry, commit_pool
from app.moderation_api import build_app
from app.time_utils import utc_now_naive
from tests._topic_policy import add_moderator, discovery_service

SLUG = "housing-secret-topic"
SITE = "pool-site.example.test"


def _run(service, owner: str, state: str, *, finished: datetime | None = None, post_date: str = "2026-10-13") -> str:
    run_id = str(uuid.uuid4())
    stamp = utc_now_naive().isoformat()
    service.db.conn.execute(
        "INSERT INTO discovery_runs(run_id, account_id, payer_account_id, mode, post_date, topic_slug, brief_version, "
        "policy_version, attempt, state, params_json, counters_json, trace_json, created_at, updated_at, finished_at) "
        "VALUES(?, ?, ?, 'shadow', ?, ?, 1, 1, ?, ?, '{}', '{}', '[]', ?, ?, ?)",
        (
            run_id, owner, str(service.admin_account_id), post_date, SLUG,
            service.db.conn.execute("SELECT COUNT(*) FROM discovery_runs").fetchone()[0] + 1,
            state, stamp, stamp, finished.isoformat() if finished else None,
        ),
    )
    service.db.conn.commit()
    return run_id


class _Clock:
    def __init__(self) -> None:
        self.now = utc_now_naive()
        self.ticks = 0.0

    def __call__(self) -> datetime:
        return self.now

    def monotonic(self) -> float:
        return self.ticks


def test_readyz_counts_the_runs_and_names_nobody(settings: Settings) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service, "editor.marks")
    now = utc_now_naive()
    _run(service, owner, "collecting")
    _run(service, owner, "submitting")
    ready = _run(service, owner, "collecting")
    entry = PoolEntry(candidate_id="c1", url=f"https://{SITE}/news/1", host=SITE, channel="search", title="Заголовок", rank=1)
    commit_pool(service.db, service.discovery_store, run_id=ready, account_id=owner, entries=[entry], state="ready", now=now)
    _run(service, owner, "partial", finished=now - timedelta(hours=2))
    _run(service, owner, "failed", finished=now - timedelta(hours=23))
    _run(service, owner, "ready", finished=now - timedelta(hours=30))  # older than a day: not counted

    assert service.discovery_job.count_runs() is True
    response = TestClient(build_app(settings=service.settings, service=service)).get("/readyz")

    assert response.status_code == 200
    discovery = response.json()["discovery"]
    assert set(discovery) == {"search", "extraction", "runs"}
    runs = discovery["runs"]
    assert runs["active"] == 2
    assert runs["day"] == {"ready": 1, "partial": 1, "failed": 1}
    assert isinstance(runs["counted_at"], str)
    for fragment in (owner, ready, SLUG, SITE, "editor.marks", str(service.admin_account_id), "Заголовок"):
        assert fragment not in response.text


def test_before_the_first_count_the_runs_are_said_to_be_uncounted(settings: Settings) -> None:
    service = discovery_service(settings)

    response = TestClient(build_app(settings=service.settings, service=service)).get("/readyz")

    assert response.json()["discovery"]["runs"] == {"active": None, "day": None, "counted_at": None}


def test_a_turn_counts_after_its_steps_at_most_once_a_minute(settings: Settings) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service, "editor.turns")
    clock = _Clock()
    job = DiscoveryJob(service, sources=(), clock=clock, monotonic=clock.monotonic)

    job.run_turn()
    assert job.run_marks()["active"] == 0
    _run(service, owner, "collecting")

    clock.ticks += RUN_MARKS_SECONDS - 1
    job.run_turn()
    assert job.run_marks()["active"] == 0

    clock.ticks += 1
    job.run_turn()
    assert job.run_marks()["active"] == 1


def test_a_count_never_waits_for_db_lock(settings: Settings) -> None:
    """A writer holding `db.lock` for minutes (a cover being drawn) leaves the last count in place."""

    service = discovery_service(settings)
    owner = add_moderator(service, "editor.locked")
    clock = _Clock()
    job = DiscoveryJob(service, sources=(), clock=clock, monotonic=clock.monotonic)
    assert job.count_runs() is True
    _run(service, owner, "collecting")
    clock.ticks += RUN_MARKS_SECONDS
    holding, release = threading.Event(), threading.Event()

    def hold() -> None:
        with service.db.lock:
            holding.set()
            release.wait(timeout=10)

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    try:
        assert holding.wait(timeout=5)
        assert job.count_runs() is False
        assert job.run_marks()["active"] == 0
    finally:
        release.set()
        holder.join(timeout=5)
    assert job.count_runs() is True
    assert job.run_marks()["active"] == 1
