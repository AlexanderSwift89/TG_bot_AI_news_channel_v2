"""A publisher refused in the middle of a run never comes back into its pool (G-S2, finding A-3).

`refuse_publisher` writes the site into the manual register, drops it from the
search file, and asks the job to drop it once more at its next turn. But the
search client kept the gates it compiled for `GATES_TTL_SECONDS` (300 s), and
nothing invalidated them: for up to five minutes gate Q6 let the refused site's
results through `read_results`, well after the second drop, and the run added
them as candidates -- the address, the title and a lead of up to 600
characters of the publisher's words. `_cut` re-checked nothing, so whatever
was not fetched before the cutoff went into the pool `ready`, kept 14 days.
The same window let in a site a register synchronisation had just added.

Now a change of the rows in force -- a refusal, an applied register -- makes
the search client read its gates again at once (`index_epoch`), and the cutoff
asks level S of every candidate by the registers read then, of its address
and of where its fetch ended.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.config import Settings
from app.discovery import publishers
from app.discovery import registries as reg
from app.discovery import runs as rn
from app.discovery.journal import CHANNEL_FEED, CHANNEL_SEARCH
from app.discovery.policy import registers as register_store
from app.discovery.store import PoolEntry
from tests.discovery.test_runs import CUTOFF, SLUG, S, _world
from tests.discovery.test_search_client import EXCLUDED_SITE, operation, results_xml, site

REFUSED = "news-9.example.ru"
LETTER = "Письмо издателя от 13.10.2026"


def test_a_publisher_refused_mid_run_is_not_in_the_pool(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    # The run's budget of pages went to other candidates: what comes now is not fetched before the cutoff.
    monkeypatch.setattr(rn, "PAGE_BUDGET", {CHANNEL_SEARCH: 0, CHANNEL_FEED: 0})
    world = _world(settings)
    world.at(S)
    world.turn()
    first, second, *_rest = [row["operation_id"] for row in world.operations()]

    # S + 6: the first results come and are read; the client compiles its gates for five minutes.
    world.ops[first] = operation(first, xml=results_xml(site(1)))
    world.at(S + timedelta(minutes=6))
    world.turn()

    # S + 7: the administrator enters the publisher's refusal; the job's next turn drops the site again.
    publishers.refuse_publisher(world.service, REFUSED, actor="admin:test", note=LETTER)
    assert world.service.discovery_job._drop_refused_sites() >= 0
    assert not world.service.discovery_job._sites_to_drop

    # S + 8: another operation of the run is done, with a page of the refused site among its results.
    world.ops[second] = operation(second, xml=results_xml(site(2), site(9)))
    world.at(S + timedelta(minutes=8))
    world.turn()

    world.at(CUTOFF)
    world.turn()
    run = world.run()
    pool = world.runs.pool_for(world.owner, "2026-10-13", SLUG) or []
    kept = [entry for entry in world.candidates(run) if REFUSED in entry.url]
    assert run.state in ("ready", "partial")
    assert not [entry.url for entry in pool if REFUSED in entry.url], "the refused publisher is in the pool"
    assert kept == [], f"the search file keeps {len(kept)} candidate(s) of the refused site"


def test_a_register_applied_is_read_by_the_search_clients_gates_at_once(settings: Settings) -> None:
    world = _world(settings)
    client = world.client
    url = f"https://{REFUSED}/2026/10/13/story"
    assert client._query_gates().q6([(url, "Новость")])[0] == [0]

    # The register's next list: the organisation it had, and one more on the site.
    entries = (
        reg.RegisterEntry(
            entry_ref="1", names=("Объединение «Вымышленный союз»", "Вымышленный союз"), addresses=(reg.to_address(EXCLUDED_SITE),),
            mark_kind="extremist",
        ),
        reg.RegisterEntry(entry_ref="7", names=("Вымышленное издание",), addresses=(reg.to_address(REFUSED),), mark_kind="extremist"),
    )
    moment = datetime(2026, 10, 13, 2, 30)
    snapshot = reg.RegisterSnapshot("extremist_orgs", "https://source.example/orgs", entries, len(entries), "1" * 64)
    result = register_store.apply_snapshot(world.service.db, snapshot, started_at=moment, finished_at=moment)
    assert result.succeeded

    # Within the five minutes of the kept gates, and still the new list holds.
    assert client._query_gates().q6([(url, "Новость")])[0] == []


def test_the_cutoff_asks_level_s_of_every_candidate_and_of_where_its_fetch_ended(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """A candidate a pass kept with the index it started with -- the refusal came after -- is not cut into the pool,
    nor one whose page a redirect took to the refused site."""

    monkeypatch.setattr(rn, "PAGE_BUDGET", {CHANNEL_SEARCH: 0, CHANNEL_FEED: 0})
    world = _world(settings)
    world.at(S)
    world.turn()
    first = world.operations()[0]["operation_id"]
    world.ops[first] = operation(first, xml=results_xml(site(1)))
    world.at(S + timedelta(minutes=6))
    world.turn()
    run = world.run()
    publishers.refuse_publisher(world.service, REFUSED, actor="admin:test", note=LETTER)
    world.service.discovery_store.put_candidates(
        run.run_id,
        run.account_id,
        [
            PoolEntry(candidate_id="late", url=f"https://{REFUSED}/late/1", host=REFUSED, channel=CHANNEL_SEARCH),
            PoolEntry(
                candidate_id="moved", url="https://go.tracker.example/r/1", host="go.tracker.example", channel=CHANNEL_FEED,
                features={"final_url": f"https://{REFUSED}/news/2"},
            ),
        ],
    )

    world.at(CUTOFF)
    world.turn()

    pool = world.runs.pool_for(world.owner, "2026-10-13", SLUG) or []
    assert [entry.url for entry in pool] == [site(1)["url"]]
    assert {entry.candidate_id for entry in world.candidates(world.run())} == {pool[0].candidate_id}
