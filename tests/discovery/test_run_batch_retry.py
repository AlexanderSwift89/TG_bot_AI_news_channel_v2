"""A moment of trouble at `S` does not cost the day's search: a batch the breaker, the hour or a 5xx stopped goes later (G-S2 F-4).

The breaker of web search opens after five failures in a row and lets nothing through for 15 minutes
(`11` O4.5). `DayRuns._send` settled a batch none of whose requests went `skipped` -- for good:
`_batches` sends only a batch that is `due`, and nothing put a skipped one back, though U-1 leaves 50
minutes between `S` and the cutoff. Owners share a publish time (09:00 by default, `S` = 05:00 MSK for
all of them), so five 503s of one owner's batch ended the search of the day for every owner whose `S`
fell in the next quarter of an hour; the same for the cloud's hour (`hourly_limit`) and a batch whose
requests all came back 429 or 5xx.

Now such a batch is due again five minutes later while the cutoff is 30 minutes away or more (U-1),
and only its rest goes then: what left before is never sent again (I-D9), a request the provider turned
away with 429/5xx -- which bills nothing -- is tried once more. A batch the window closes on is `skipped`
with the code of why, and its run `partial`.

Red team G-S2, role 9, finding F-4 (the test was `tests/test_rt_f_breaker_day.py`). No network.
"""

from __future__ import annotations

from collections import Counter
from datetime import timedelta
from urllib.error import HTTPError

from app.config import Settings
from app.discovery import runs as rn
from app.discovery import search_client as sc
from tests.discovery import test_runs as rt
from tests.discovery.test_search_client import submitted


def _search_sent(world: rt.World, owner: str | None = None) -> list:
    """The plan's requests the provider took, the `site:` batch's apart -- of one owner's run, or all."""

    runs = {run.run_id for run in world.runs.runs_of(owner)} if owner else None
    texts = {
        row["query_text"]
        for row in world.service.db.conn.execute(
            "SELECT query_text, run_id FROM discovery_queries WHERE kind = 'query' AND outcome = 'sent'"
        ).fetchall()
        if runs is None or row["run_id"] in runs
    }
    return [
        call for call in world.api.sent("async")
        if not call.body["query"]["queryText"].startswith("site:") and (runs is None or call.body["query"]["queryText"] in texts)
    ]


def test_a_batch_the_breaker_stopped_goes_once_it_lets_it_through(settings: Settings) -> None:
    world = rt._world(settings)
    other = rt._owner(world.service, "editor.same-time")  # the same publish time, the same S
    failures = {"left": 5}
    counter = iter(range(1, 100_000))

    def search_api(call):
        # Five 503s at S, then the service answers again.
        if rt.S <= world.clock() < rt.S + timedelta(minutes=1) and failures["left"] > 0:
            failures["left"] -= 1
            raise HTTPError(call.url, 503, "Service Unavailable", {}, None)
        return submitted(f"spp{next(counter):013d}")

    world.api._queues["async"] = [search_api]
    world.turn()  # claimed
    world.at(rt.SITE_AT)
    world.turn()  # the `site:` batches of both, sent
    world.at(rt.S)
    world.turn()  # one batch meets the 503s, the other the open breaker

    runs = {owner: world.run(owner) for owner in (world.owner, other)}
    assert {run.batch("search") for run in runs.values()} == {"due"}
    assert Counter(run.counters["batch_codes"]["search"] for run in runs.values()) == {"http_503": 1, "breaker_open": 1}
    stopped = [run for run in runs.values() if run.counters["batch_codes"]["search"] == "breaker_open"]
    victim = stopped[0].account_id
    assert stopped[0].counters["batch_retry"]["search"] == (rt.S + rn.BATCH_RETRY).isoformat()
    first = len(_search_sent(world))

    world.at(rt.S + timedelta(minutes=16))  # the breaker half-open: the next request may try; 34 min to the cutoff
    world.turn()
    world.at(rt.S + timedelta(minutes=17))
    world.turn()

    run = world.run(victim)
    assert run.batch("search") == "sent", (run.batch("search"), run.counters.get("batch_codes"))
    assert {world.run(owner).batch("search") for owner in (world.owner, other)} == {"sent"}
    # The breaker's victim sent its whole plan now; the owner of the 503s sent them once more and the rest.
    assert len(_search_sent(world)) - first == 12 + 12
    assert world.run(victim).counters["batch_ops"]["search"] == 12


def _spend_the_hour_but(world: rt.World, left: int) -> None:
    """The cloud's hour of deferred requests taken -- by the laboratory, say -- but `left` of it."""

    hourly = world.client.hourly["async"]
    for _ in range(hourly.per_hour - hourly.used() - left):
        assert hourly.take()


def test_the_hour_of_the_cloud_spent_keeps_the_rest_until_the_window_closes(settings: Settings) -> None:
    world = rt._world(settings)
    world.at(rt.SITE_AT)
    world.turn()
    world.at(rt.S)
    _spend_the_hour_but(world, 4)  # four requests of the batch go, the rest meet the hour's end
    world.turn()

    run = world.run()
    assert (run.batch("search"), run.counters["batch_codes"]["search"]) == ("due", sc.CODE_HOURLY_LIMIT)
    assert run.counters["batch_ops"]["search"] == 4 == len(_search_sent(world))

    # The hour stays spent: tried every five minutes while 30 minutes are left before the cutoff.
    for minutes in (5, 10, 15, 20):
        world.at(rt.S + timedelta(minutes=minutes))
        world.turn()
        assert len(_search_sent(world)) == 4

    run = world.run()
    assert (run.batch("search"), run.counters["batch_codes"]["search"]) == ("skipped", sc.CODE_HOURLY_LIMIT)
    world.at(rt.CUTOFF)
    world.turn()
    run = world.run()
    assert run.state == "partial" and run.counters["batch_codes"]["search"] == sc.CODE_HOURLY_LIMIT


def test_the_rest_goes_on_the_next_attempt_and_nothing_twice(settings: Settings) -> None:
    world = rt._world(settings)
    world.at(rt.SITE_AT)
    world.turn()
    world.at(rt.S)
    _spend_the_hour_but(world, 4)
    hourly = world.client.hourly["async"]
    world.turn()
    sent_first = [call.body["query"]["queryText"] for call in _search_sent(world)]
    assert len(sent_first) == 4
    hourly._minutes.clear()  # the hour of the cloud is free again

    world.at(rt.S + rn.BATCH_RETRY)
    world.turn()

    texts = [call.body["query"]["queryText"] for call in _search_sent(world)]
    assert len(texts) == 12 and len(set(texts)) == 12, "every query of the plan once"
    run = world.run()
    assert (run.batch("search"), run.counters["batch_ops"]["search"]) == ("sent", 12)
