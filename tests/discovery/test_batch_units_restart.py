"""A process stopped in the middle of a batch leaves the units of the requests it never tried for the next one to give back (G-S2 A-7).

`SearchClient.submit_deferred` reserves the owner's day for every query of a
plan that passed its gates at once (I-D6), then sends them one by one. A
process stopped half-way -- a deploy's stop does not wait for the job's thread
-- left the units of the requests it never tried spent for the rest of the day.
The reservation is now kept with the batch's mark before its first request (a
run's `batch_units`, a build's `search_units`), and the next process gives back
what has no row: every request that may leave has its row of
`discovery_operations` first, so a unit without a row is one whose request
never left -- giving it back pays for nothing twice. A run whose batch a
restart cut short is `partial` at its cutoff.

Red team G-S2, role 3, finding A-7. No network: the fakes of
`tests/discovery/test_runs.py` and `tests/discovery/test_catalog.py`.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.config import Settings
from app.discovery import limits
from app.discovery import runs as rn
from tests.discovery import test_catalog as ct
from tests.discovery import test_runs as rt
from tests.discovery.test_catalog_build_restart import ProcessStopped
from tests.discovery.test_catalog_build_restart import _restart as restart_catalog
from tests.discovery.test_search_client import submitted


def _search_used(service, owner: str, now) -> int:
    return int(limits.used_today(service.db, owner, timezone=service.settings.timezone, now=now).get("search", 0))


def test_the_units_of_a_runs_requests_never_tried_go_back(settings: Settings) -> None:
    world = rt._world(settings)
    world.at(rt.SITE_AT)
    world.turn()
    before = _search_used(world.service, world.owner, world.clock())
    numbers = iter(range(1, 10_000))
    tried = {"count": 0}

    def provider(call) -> bytes:
        tried["count"] += 1
        if tried["count"] == 3:
            # The third request of the plan is on the wire when the process is stopped.
            raise ProcessStopped()
        return submitted(f"spp{next(numbers):013d}")

    world.api._queues["async"] = [provider]
    world.at(rt.S)
    with pytest.raises(ProcessStopped):
        world.turn()
    run = world.run()
    reserved = run.counters["batch_units"]["search"]["n"]
    assert reserved > 3 and _search_used(world.service, world.owner, world.clock()) == before + reserved

    rt._restart(world)
    world.api._queues["async"] = [lambda call: submitted(f"spp{next(numbers):013d}")]
    world.at(rt.S + rn.LEASE + timedelta(seconds=1))
    world.turn()

    # Three requests were tried -- two answered, one in flight: their units stay; the rest came back.
    assert _search_used(world.service, world.owner, world.clock()) == before + 3
    run = world.run()
    assert (run.batch("search"), run.counters["batch_unsent"]["search"]) == ("sent", reserved - 3)
    assert "search" not in run.counters["batch_units"]
    assert tried["count"] == 3, "nothing of the batch left again"
    world.at(rt.CUTOFF)
    world.turn()
    assert world.run().state == "partial"


def test_the_units_of_a_builds_requests_never_tried_go_back(settings: Settings) -> None:
    world = ct._world(settings)
    numbers = iter(range(1, 10_000))
    tried = {"count": 0}

    def provider(call) -> bytes:
        tried["count"] += 1
        if tried["count"] == 2:
            raise ProcessStopped()
        return submitted(f"spp{next(numbers):013d}")

    world.api._queues["async"] = [provider]
    with pytest.raises(ProcessStopped):
        world.turn()
    record = world.desk.build_record(world.owner, ct.SLUG)
    assert record.search_units and record.search_units > 2
    assert _search_used(world.service, world.owner, ct.NOW) == record.search_units

    world.later(minutes=3)
    desk = restart_catalog(world)
    world.client.poll_due()
    desk.run_due(world.clock.monotonic() + 60)

    assert _search_used(world.service, world.owner, ct.NOW) == 2
    assert tried["count"] == 2
    record = desk.build_record(world.owner, ct.SLUG)
    assert (record.search_units, record.search_day) == (None, None)
