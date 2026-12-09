"""A catalogue build whose process stopped in the middle of its search pays for nothing twice (I-D9; G-S2 A-1).

A run marks its batch `sending` in `discovery_runs` before the first request
leaves, so a process that stops mid-batch leaves a batch the next one takes as
sent (`DayRuns._take`). A catalogue build is marked the same way: its record
says `sending`, with the last operation before the search, before anything
of the search is paid for -- the plan's model, the requests. A deploy's stop
does not wait for the job's thread (`PeriodicJob.stop(timeout=3)`), so the
thread may die between two requests; the next process finds the build
`sending`, takes the operations written after the mark as its search and
sends nothing again. A build stopped before a single request left has
nothing to recover: its unit of the day goes back and it is searched anew.

Red team G-S2, role 3, finding A-1 (the test was
`tests/test_rt_a_catalog_build_restart.py`). Nothing here reaches a network:
the fakes of `tests/discovery/test_catalog.py`.
"""

from __future__ import annotations

import pytest

from app.config import Settings
from app.discovery import catalog as cat
from app.discovery import limits
from app.discovery.catalog import CatalogDesk
from app.discovery.planner import QueryPlanner
from app.discovery.search_client import SearchClient
from tests.discovery.test_catalog import NOW, SLUG, World, _operations, _world
from tests.discovery.test_search_client import submitted


class ProcessStopped(BaseException):
    """The process ends here: no `except Exception` of the service catches it, as no handler runs on a SIGKILL."""


def _restart(world: World) -> CatalogDesk:
    """A new process over the same database: a client, a planner and a desk that hold nothing in memory."""

    client = SearchClient(
        world.service, post_bytes=world.api.post, get_bytes=world.api.get, clock=world.clock,
        monotonic=world.clock.monotonic, sleep=world.clock.sleep, freshness=lambda: (),
    )
    world.service.search_client = client
    world.client = client
    desk = CatalogDesk(
        world.service, fetcher_factory=lambda: world.fetcher, planner=QueryPlanner(world.service, freshness=lambda: ()),
        search_client=client, clock=world.clock, monotonic=world.clock.monotonic,
    )
    world.service.source_catalog = desk
    world.desk = desk
    return desk


def test_a_build_whose_process_stopped_mid_search_is_not_searched_again(settings: Settings) -> None:
    world = _world(settings)
    numbers = iter(range(1, 10_000))
    sent = {"count": 0}

    def provider(call) -> bytes:
        sent["count"] += 1
        if sent["count"] == 2:
            # The second request is on the wire when the process is stopped.
            raise ProcessStopped()
        return submitted(f"spp{next(numbers):013d}")

    world.api._queues["async"] = [provider]

    with pytest.raises(ProcessStopped):
        world.turn()

    first_process = len(world.api.sent("async"))
    assert first_process == 2
    # What the first process left: one operation with its id (paid), one in `submitting` (maybe paid),
    # and a build marked `sending` with the last operation before its search.
    assert [row["state"] for row in _operations(world)] == ["submitted", "submitting"]
    left = world.desk.build_record(world.owner, SLUG)
    assert (left.search, left.sending_from) == (cat.SEARCH_SENDING, 0)
    assert world.desk.state(world.owner, SLUG) == cat.CATALOG_BUILDING

    world.later(minutes=3)
    desk = _restart(world)
    world.api._queues["async"] = [lambda call: submitted(f"spp{next(numbers):013d}")]
    world.client.poll_due()  # the job's duty first: the row left without an id becomes `unknown` (I-D9)

    report = desk.run_due(world.clock.monotonic() + 60)

    second_process = len(world.api.sent("async")) - first_process
    used = limits.used_today(world.service.db, world.owner, timezone=world.service.settings.timezone, now=NOW)
    # I-D9: what may have been paid for is never sent again -- the build counts its search as sent.
    assert second_process == 0, f"the restarted process sent the build's plan again: {second_process} more requests"
    assert used.get("catalog_rebuild:housing") == 1
    assert report["searches_recovered"] == 1
    record = desk.build_record(world.owner, SLUG)
    assert (record.search, record.note, record.sending_from) == (cat.SEARCH_SENT, cat.NOTE_RECOVERED, None)
    assert record.operations == [row["id"] for row in _operations(world)]
    assert [row["state"] for row in _operations(world)] == ["submitted", "unknown"]
    # The next turns send nothing either.
    desk.run_due(world.clock.monotonic() + 60)
    assert len(world.api.sent("async")) == first_process


def test_a_build_stopped_before_a_request_left_gives_its_unit_back_and_is_searched_anew(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(settings)

    def stopped(*args, **kwargs):
        # The process ends while the plan is being made: nothing has reached the Search API.
        raise ProcessStopped()

    monkeypatch.setattr(world.desk.planner, "plan", stopped)
    with pytest.raises(ProcessStopped):
        world.turn()
    assert world.api.sent("async") == [] and _operations(world) == []
    assert world.desk.build_record(world.owner, SLUG).search == cat.SEARCH_SENDING
    used = limits.used_today(world.service.db, world.owner, timezone=world.service.settings.timezone, now=NOW)
    assert used.get("catalog_rebuild:housing") == 1

    world.later(minutes=3)
    desk = _restart(world)
    desk.run_due(world.clock.monotonic() + 60)

    # Nothing had left: the unit went back, and the build searched once, now.
    used = limits.used_today(world.service.db, world.owner, timezone=world.service.settings.timezone, now=NOW)
    assert used.get("catalog_rebuild:housing") == 1
    record = desk.build_record(world.owner, SLUG)
    assert record.search == cat.SEARCH_SENT and record.operations == [row["id"] for row in _operations(world)]
    assert len(world.api.sent("async")) == len(record.operations) > 0
