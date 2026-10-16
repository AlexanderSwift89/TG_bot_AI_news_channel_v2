"""The `discovery` thread keeps fetching while pages of a run wait before its cutoff (G-S2 F-5).

A turn of `discovery` has a budget of 20 s (`TURN_BUDGET_SECONDS`), and the fetches of the runs stop
when less than one whole fetch -- 10 s, the fetcher's deadline -- is left of it (`DayRuns.fetches`,
`_pages`): some 10 s of fetching a turn. `PeriodicJob._loop` then waited the scheduler's interval, 30 s,
*after* the turn: between `S + 5 min` (the first results) and the cutoff the thread fetched about 10 s in
40. Owners who publish at the same time (09:00 is the default) share that: three of them at 3 s a page --
`robots.txt` of a new site 1 s more -- could not all fetch the 80 pages of their search before the cutoff,
and one run was cut `partial` (`pages_pending`). Now the job's interval counts from the start of a turn,
and a turn whose fetches stopped on the budget with pages left asks for the next one at once
(`REPORT_AGAIN`): the thread keeps fetching until the pages are fetched.

On the test clock of `tests/discovery/test_runs.py`: the turns of the real job (`DiscoveryJob`, 20 s of
budget) paced as the scheduler's `discovery` job paces them (`PeriodicJob.pause_after`), a page fetched in
3 s, a site seen for the first time 1 s more. Red team G-S2, role 9, finding F-5 (the test was
`tests/test_rt_f_fetch_capacity.py`). No network.
"""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import urlsplit

from app.config import Settings
from app.discovery.job import DiscoveryJob
from app.runtime_scheduler import SchedulerRuntime
from tests.discovery import test_runs as rt
from tests.discovery.test_planner import GOOD, answering
from tests.discovery.test_search_client import site

PAGE_SECONDS = 3.0
ROBOTS_SECONDS = 1.0
OWNERS = 3
RESULTS = 80


def test_three_owners_of_one_s_fetch_their_search_pages_before_the_cutoff(settings: Settings) -> None:
    world = rt._world(settings, deepseek_api_key="test-deepseek-key-0000", planner_transport=answering(GOOD))
    owners = [world.owner] + [rt._owner(world.service, f"editor.same-{number}") for number in range(1, OWNERS)]
    documents = [site(number) for number in range(1, RESULTS + 1)]
    for document in documents:
        world.web.pages[document["url"]] = rt.page(document["url"])
    world.turn()  # 00:05 MSK: the runs claimed
    world.at(rt.S)
    world.turn()  # the plans, their queries sent
    world.web.seconds = PAGE_SECONDS
    seen: set[str] = set()
    fetch = world.web.fetch

    def with_robots(url: str, **options):
        host = urlsplit(url).hostname or ""
        if host not in seen:  # `robots.txt` of a site first, kept a day for every owner
            seen.add(host)
            world.clock.advance(ROBOTS_SECONDS)
        return fetch(url, **options)

    world.web.fetch = with_robots
    world.finish(*documents)
    world.at(rt.S + timedelta(minutes=5))
    job = DiscoveryJob(world.service, clock=world.clock, monotonic=world.clock.monotonic)
    paced = SchedulerRuntime(world.service, interval_seconds=30).jobs[-1]
    assert paced.name == "discovery"
    turns = again = 0
    while world.clock() < rt.CUTOFF:
        started = world.clock.monotonic()
        report = job.run_turn()
        pause = paced.pause_after(world.clock.monotonic() - started, report)
        again += pause == 0.0
        world.clock.advance(max(pause, 1.0))
        turns += 1
    world.at(max(world.clock(), rt.CUTOFF))
    job.run_turn()

    cut = {owner: world.run(owner) for owner in owners}
    fetched = sorted(run.pages("search") for run in cut.values())
    states = sorted((run.state, run.reason or "") for run in cut.values())
    # Without the pacing: ([68, 80, 80], ['partial pages_pending', 'ready', 'ready']) in 65 turns.
    assert all(count >= RESULTS for count in fetched), (turns, fetched, states)
    assert "pages_pending" not in {reason for _state, reason in states}
    assert again > 0, "the thread never asked for a turn at once"


def test_an_idle_job_waits_its_interval_from_the_start_of_a_turn(settings: Settings) -> None:
    """No page waits: the report asks for nothing, and the next turn starts an interval after this one did."""

    world = rt._world(settings)
    job = DiscoveryJob(world.service, clock=world.clock, monotonic=world.clock.monotonic)
    paced = SchedulerRuntime(world.service, interval_seconds=30).jobs[-1]

    report = job.run_turn()

    assert report["again"] is False
    assert paced.pause_after(4.0, report) == 26.0
