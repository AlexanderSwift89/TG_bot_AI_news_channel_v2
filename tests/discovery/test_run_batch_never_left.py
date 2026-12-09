"""A batch of a run nothing of which left is not counted sent: it is due again, and its run is not cut `ready` (G-S2 F-3, A-8).

`DayRuns._send` marked the batch `sending` before the plan and counted it
`sent` on any exception it did not name -- «what left may have been paid for»
(I-D9) -- though before `submit_deferred` nothing had left; and
`_partial_reasons` read a `sent` batch without one operation as a batch that
went, so the run was cut `ready` as if its search had gone. Now the batch is
marked right before its queries go to the client; what fails before that --
the plan's model refused by `require_billing` (the trigger here, a real one:
another thread holds `db.lock` past the price list's wait), a defect of the
planner -- leaves the batch due again five minutes later while U-1 leaves
room, and the run partial at its cutoff if it never went. A batch a restart
found `sending` is settled by its operations: sent with those it left, due
again with none (A-8); a defect once requests left counts as sent (I-D9).

Red team G-S2, role 9, finding F-3 (the test was `tests/test_rt_f_batch_never_left.py`)
and role 3, finding A-8. No network.
"""

from __future__ import annotations

import threading
from collections import Counter
from datetime import timedelta

import pytest

from app.config import Settings
from app.discovery import paid
from app.discovery import runs as rn
from tests.discovery import test_runs as rt
from tests.discovery.test_planner import GOOD, answering


def _busy_db_lock(world: rt.World) -> None:
    """Another thread holds `db.lock` a second, past the guard's wait (10 s in production, 0.2 s here)."""

    taken, let_go = threading.Event(), threading.Event()

    def hold() -> None:
        with world.service.db.lock:
            taken.set()
            let_go.wait(5)

    threading.Thread(target=hold, daemon=True).start()
    taken.wait(5)
    threading.Timer(1.0, let_go.set).start()


def test_a_search_batch_that_never_left_does_not_leave_its_run_ready(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    world = rt._world(settings, deepseek_api_key="test-deepseek-key-0000", planner_transport=answering(GOOD))
    world.turn()  # 00:05 MSK: claimed
    monkeypatch.setattr(paid, "PRICE_LIST_WAIT_SECONDS", 0.2)
    real_ask = world.planner._ask

    def ask_while_db_lock_is_busy(*args, **kwargs):
        _busy_db_lock(world)
        return real_ask(*args, **kwargs)

    monkeypatch.setattr(world.planner, "_ask", ask_while_db_lock_is_busy)
    for moment in (rt.SITE_AT, rt.S):
        world.at(moment)
        with pytest.raises(RuntimeError, match="failed to claim or send"):
            world.runs.submissions(world.clock.monotonic() + 60)
    assert world.api.sent("async") == []  # neither batch sent a single query
    run = world.run()
    # Nothing left: due again, five minutes on -- never `sent`.
    assert (run.batch("search"), run.counters["batch_codes"]["search"]) == ("due", "search_defect")
    assert run.counters["batch_retry"]["search"] == (rt.S + rn.BATCH_RETRY).isoformat()
    assert run.batch("site") == "due"

    world.at(rt.CUTOFF)
    world.turn()

    run = world.run()
    assert (run.state, run.reason) == ("partial", "search_defect"), (run.state, run.reason, run.codes())


def _search_sent(world: rt.World) -> list:
    """The plan's requests the provider got -- the `site:` batch's apart."""

    return [call for call in world.api.sent("async") if not call.body["query"]["queryText"].startswith("site:")]


def test_a_batch_whose_plan_was_refused_goes_once_it_may(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    world = rt._world(settings, deepseek_api_key="test-deepseek-key-0000", planner_transport=answering(GOOD))
    world.at(rt.SITE_AT)
    world.turn()  # claimed, and the `site:` batch sent
    monkeypatch.setattr(paid, "PRICE_LIST_WAIT_SECONDS", 0.2)
    real_ask = world.planner._ask
    busy = {"on": True}

    def ask(*args, **kwargs):
        if busy["on"]:
            _busy_db_lock(world)
        return real_ask(*args, **kwargs)

    monkeypatch.setattr(world.planner, "_ask", ask)
    world.planner._cache.clear()  # the plan of the version is asked of the model again
    world.at(rt.S)
    with pytest.raises(RuntimeError):
        world.runs.submissions(world.clock.monotonic() + 60)
    assert world.run().batch("search") == "due" and _search_sent(world) == []

    busy["on"] = False
    world.at(rt.S + timedelta(minutes=2))
    world.turn()
    assert _search_sent(world) == [], "not before its retry"
    world.at(rt.S + rn.BATCH_RETRY)
    world.turn()

    run = world.run()
    assert run.batch("search") == "sent" and _search_sent(world)
    assert run.counters["batch_ops"]["search"] == len(_search_sent(world))


def test_a_defect_once_requests_left_counts_the_batch_sent(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """I-D9: what left may have been paid for, and nothing of the batch is sent again."""

    world = rt._world(settings)
    world.at(rt.SITE_AT)
    world.turn()
    real = world.client._submit_one
    tried = {"count": 0}

    def submit_one(*args, **kwargs):
        tried["count"] += 1
        if tried["count"] == 2:
            raise RuntimeError("a defect half-way through the batch")
        return real(*args, **kwargs)

    monkeypatch.setattr(world.client, "_submit_one", submit_one)
    world.at(rt.S)
    with pytest.raises(RuntimeError, match="failed to claim or send"):
        world.runs.submissions(world.clock.monotonic() + 60)

    run = world.run()
    assert (run.batch("search"), run.counters["batch_codes"]["search"]) == ("sent", "search_defect")
    assert run.counters["batch_ops"]["search"] == 1 == len(_search_sent(world))
    world.at(rt.S + rn.BATCH_RETRY)
    world.turn()
    assert len(_search_sent(world)) == 1


def test_a_batch_a_restart_found_sending_without_a_request_is_due_again(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """A-8: the process stopped between the mark and the first request -- nothing left, and the batch goes."""

    world = rt._world(settings)
    world.at(rt.SITE_AT)
    world.turn()
    world.at(rt.S)

    def stops(run, name, now, report):
        world.runs._mark_sending(run, name, now)
        raise SystemExit("the process is gone")

    monkeypatch.setattr(world.runs, "_send", stops)
    with pytest.raises(SystemExit):
        world.turn()
    monkeypatch.undo()
    assert world.run().state == "submitting"

    rt._restart(world)
    world.at(rt.S + rn.LEASE + timedelta(seconds=1))
    world.turn()  # the fetches take the run over: the batch is settled by its operations -- none

    run = world.run()
    assert rn.CODE_RECOVERED in run.codes()
    assert (run.state, run.batch("search"), _search_sent(world)) == ("collecting", "due", [])
    world.turn()  # the next turn sends it

    run = world.run()
    assert run.batch("search") == "sent" and len(_search_sent(world)) == run.counters["batch_ops"]["search"] > 0


def test_a_batch_counted_sent_without_a_request_makes_its_run_partial(settings: Settings) -> None:
    """A-8: the cutoff does not read a `sent` batch with no request as one that went."""

    world = rt._world(settings)
    world.turn()
    run = world.run()
    counters = {**run.counters, "batches": {"search": "sent", "site": "none"}, "batch_ops": {"search": 0}}
    world.runs._write(run, world.clock(), counters=counters)
    world.at(rt.CUTOFF)
    world.turn()

    run = world.run()
    assert (run.state, run.reason) == ("partial", "search_not_sent")
    assert Counter(run.counters["batches"].values()) == {"sent": 1, "none": 1}
