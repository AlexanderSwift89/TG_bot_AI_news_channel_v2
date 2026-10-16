"""«Исключить сайт» holds for every spelling of the site's address (G-S2, finding N-3).

The owner's exclusion is kept in level S's form of the host (`site_address` ->
`host_key`: ASCII, no `www.`, no final dot). A run compared it with the host of
a candidate's address as `urlsplit` gave it (`runs._host`): Unicode for an
internationalised name, the final dot kept. The fetcher then opened the same
site either way (`Fetcher._parse` -> `_ascii_name`), and level S read the two
spellings as one site (`address_key`) -- only the owner's exclusion did not.
A candidate's host is level S's form now, and `host_matches` reads both sides
so.

And an exclusion reaches what a run already has (finding A-4): the run applied
it only to what it was about to add, so the candidates it had kept their pages
fetched and went into the pool at the cutoff. Now «Исключить сайт» takes the
site's candidates out of the owner's runs under way at once, and a run asks
again before a page is fetched and at its cutoff.

And the same question is asked of where a fetch ends (finding N-10): the
fetcher follows a redirect to any host level S admits -- it knows the
registers, not the owner's exclusions or the approval condition -- so a feed
entry that 302s to an excluded site, or an official page that moves to an
unofficial one under `official_sources_only`, kept that page's text. A page a
redirect took off the owner's admitted sites is refused as level S refuses one
now, and a feed that lives on such a site -- or whose request ends there -- is
not read.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.config import Settings
from app.discovery import catalog as cat
from app.discovery import runs as rn
from app.discovery.catalog import KIND_EXCLUDED, STATE_EXCLUDED, host_matches, site_address
from app.discovery.feeds import FeedEntry
from app.discovery.journal import CHANNEL_FEED, CHANNEL_SEARCH
from app.discovery.policy.index import address_key
from app.discovery.runs import _host
from app.discovery.store import PoolEntry
from tests.discovery import _fetch as fake
from tests.discovery import test_catalog as tc
from tests.discovery._fetch import SCOPE, Clock, Net, allow, redirect, response
from tests.discovery.test_planner import _source, housing_fields, in_force
from tests.discovery.test_runs import CUTOFF, FEED_SITE, FEED_URL, QUIET_SITE, S, _catalogue, _owner, _world, answer, page, rss
from tests.discovery.test_runs import SLUG as RUN_SLUG
from tests.discovery.test_search_client import operation, results_xml, site

OWNER = "owner-a"
SLUG = "cars"
NOW = datetime(2026, 10, 14, 6, 0)


def _exclude(service, typed: str) -> str:
    _url, host = site_address(typed)
    stamp = NOW.isoformat()
    with service.db.lock:
        service.db.conn.execute(
            "INSERT INTO owner_sources(account_id, topic_slug, url, host, kind, state, origin, why, added_at, added_by, "
            "updated_at, updated_by) VALUES(?, ?, ?, ?, ?, ?, 'owner', '{}', ?, 'owner', ?, 'owner')",
            (OWNER, SLUG, host, host, KIND_EXCLUDED, STATE_EXCLUDED, stamp, stamp),
        )
        service.db.conn.commit()
    return host


@pytest.mark.parametrize(
    ("typed", "entry_url"),
    [
        ("пример.рф", "https://пример.рф/news/1"),  # the feed writes the name as it reads
        ("excluded.example", "https://excluded.example./news/1"),  # a final dot: the same name in DNS
        ("excluded.example", "https://EXCLUDED.example./news/1"),
        ("excluded.example", "https://www.excluded.example/news/1"),
        ("https://www.пример.рф/", "https://xn--e1afmkfd.xn--p1ai/news/2"),
    ],
)
def test_an_excluded_site_stays_out_whatever_the_spelling(service, typed: str, entry_url: str) -> None:
    host = _exclude(service, typed)
    candidate = service.runs._from_feed(FeedEntry(url=entry_url, title="Новость"), 0, 0, NOW)

    admitted = service.runs._admitted(SimpleNamespace(account_id=OWNER, topic_slug=SLUG), [candidate])

    # Level S reads the address as the excluded site itself, and the fetcher would open it.
    assert address_key(entry_url)[0] == host
    assert host_matches(fake.fetcher(fake.Net(fake.Clock()))._parse(entry_url).host, (host,))
    assert candidate.host == host
    assert admitted == [], f"the owner excluded {host!r}; the run kept {candidate.url!r} (host {candidate.host!r})"


def test_a_host_is_level_s_form_and_the_match_reads_both_sides_so() -> None:
    assert _host("https://Пример.РФ./a") == "xn--e1afmkfd.xn--p1ai"
    assert _host("https://WWW.News.Example.TEST/a") == "news.example.test"
    # No domain, no host: level S refuses an address by number anyway.
    assert _host("https://93.184.216.34/a") == "" and _host("not a url") == ""
    assert host_matches("news.пример.рф.", ("xn--e1afmkfd.xn--p1ai",))
    assert host_matches("xn--e1afmkfd.xn--p1ai", ("пример.рф",))
    assert host_matches("www.excluded.example", ("excluded.example.",))
    assert not host_matches("notexcluded.example", ("excluded.example",))
    assert not host_matches("excluded.example", ())


# --- A-4: an exclusion reaches the runs under way -------------------------------------------------------

EXCLUDED = "news-2.example.ru"


def _two_candidates(world, monkeypatch: pytest.MonkeyPatch):
    """The run of the day with the results of its first operation read: two candidates, their pages not fetched yet."""

    for number in (1, 2):
        world.web.pages[site(number)["url"]] = page(site(number)["url"])
    world.at(S)
    world.turn()
    first = world.operations()[0]["operation_id"]
    world.ops[first] = operation(first, xml=results_xml(site(1), site(2)))
    monkeypatch.setattr(rn, "PAGE_BUDGET", {CHANNEL_SEARCH: 0, CHANNEL_FEED: 0})
    world.at(S + timedelta(minutes=6))
    world.turn()
    run = world.run()
    assert {entry.url for entry in world.candidates(run)} == {site(1)["url"], site(2)["url"]}
    return run


def test_a_site_excluded_mid_run_is_neither_fetched_nor_pooled(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    world = _world(settings)
    run = _two_candidates(world, monkeypatch)

    # The owner excludes the site from the topic in the window «Каталог источников»: its candidate leaves at once.
    world.catalog.exclude_site(world.owner, RUN_SLUG, EXCLUDED, niche=False, actor="moderator:test")
    assert [entry.url for entry in world.candidates(run)] == [site(1)["url"]]

    monkeypatch.setattr(rn, "PAGE_BUDGET", {CHANNEL_SEARCH: 80, CHANNEL_FEED: 40})
    world.at(S + timedelta(minutes=7))
    world.turn()
    world.at(CUTOFF)
    world.turn()

    fetched = [url for url, _kind, _run in world.web.calls]
    pool = world.runs.pool_for(world.owner, "2026-10-13", RUN_SLUG) or []
    assert site(1)["url"] in fetched
    assert site(2)["url"] not in fetched, "the run fetched a page of the site the owner had excluded"
    assert EXCLUDED not in {entry.host for entry in pool}, "the excluded site is in the run's pool"


def test_an_exclusion_reaches_only_the_owners_runs_under_way(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """The topic's exclusion -- its own runs; the niche's -- every topic's; another owner's runs and a cut pool keep theirs."""

    world = _world(settings)
    run = _two_candidates(world, monkeypatch)
    other = _owner(world.service, "editor.other")
    store = world.service.discovery_store
    entry = PoolEntry(candidate_id="c-other", url=site(2)["url"], host=EXCLUDED, channel=CHANNEL_SEARCH)
    with world.service.db.lock:
        for run_id, owner, topic, state in (
            ("run-other-owner", other, RUN_SLUG, "collecting"),
            ("run-other-topic", world.owner, "credit", "collecting"),
            ("run-cut", world.owner, RUN_SLUG, "ready"),
        ):
            world.service.db.conn.execute(
                "INSERT INTO discovery_runs(run_id, account_id, payer_account_id, mode, post_date, topic_slug, brief_version, "
                "policy_version, attempt, state, created_at, updated_at) VALUES(?, ?, ?, 'shadow', '2026-10-13', ?, 1, 1, 9, ?, ?, ?)",
                (run_id, owner, world.admin, topic, state, S.isoformat(), S.isoformat()),
            )
        world.service.db.conn.commit()
    for run_id, owner in (("run-other-owner", other), ("run-other-topic", world.owner), ("run-cut", world.owner)):
        store.put_candidates(run_id, owner, [entry])

    assert world.runs.drop_excluded_site(world.owner, RUN_SLUG, EXCLUDED) == 1
    assert {candidate.host for candidate in world.candidates(run)} == {"news-1.example.ru"}
    assert len(store.candidates("run-other-topic", world.owner)) == 1
    # The niche's exclusion reaches every topic of the owner -- and still no other owner, no pool already cut.
    world.catalog.exclude_site(world.owner, "credit", EXCLUDED, niche=True, actor="moderator:test")
    assert store.candidates("run-other-topic", world.owner) == []
    assert len(store.candidates("run-other-owner", other)) == 1
    assert len(store.candidates("run-cut", world.owner)) == 1


def test_a_run_asks_again_before_a_page_and_at_its_cutoff(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """An exclusion that reached the run another way than the window's action -- a row of the database -- is
    still asked of every candidate before its page is fetched and at the cutoff."""

    world = _world(settings)
    run = _two_candidates(world, monkeypatch)
    stamp = S.isoformat()
    with world.service.db.lock:
        world.service.db.conn.execute(
            "INSERT INTO owner_sources(account_id, topic_slug, url, host, kind, state, origin, why, added_at, added_by, "
            "updated_at, updated_by) VALUES(?, ?, ?, ?, 'excluded', 'excluded', 'owner', '{}', ?, 'owner', ?, 'owner')",
            (world.owner, RUN_SLUG, EXCLUDED, EXCLUDED, stamp, stamp),
        )
        world.service.db.conn.commit()
    assert len(world.candidates(run)) == 2

    monkeypatch.setattr(rn, "PAGE_BUDGET", {CHANNEL_SEARCH: 80, CHANNEL_FEED: 40})
    world.at(S + timedelta(minutes=7))
    world.turn()

    assert site(2)["url"] not in [url for url, _kind, _run in world.web.calls]
    assert [entry.url for entry in world.candidates(run)] == [site(1)["url"]]

    # The cutoff asks once more: a row slipped in after the last slice does not reach the pool.
    world.service.discovery_store.put_candidates(
        run.run_id, run.account_id, [PoolEntry(candidate_id="late", url=f"https://{EXCLUDED}/late/1", host=EXCLUDED, channel=CHANNEL_SEARCH)]
    )
    world.at(CUTOFF)
    world.turn()
    pool = world.runs.pool_for(world.owner, "2026-10-13", RUN_SLUG) or []
    assert [entry.host for entry in pool] == ["news-1.example.ru"]


# --- N-10: the page a redirect reached, and the site a feed lives on --------------------------------------

REDIRECTED = "excluded.example.test"


def test_the_fetcher_ends_on_the_host_a_redirect_names() -> None:
    """What the run has to check: the fetcher follows a redirect to any host level S admits."""

    net = Net(Clock())
    net.name(FEED_SITE, "93.184.216.34")
    net.name(REDIRECTED, "93.184.216.35")
    net.serve("93.184.216.34", redirect(f"https://{REDIRECTED}/story/1"))
    net.serve("93.184.216.35", response(), port=443)

    result = fake.fetcher(net).fetch(f"http://{FEED_SITE}/news/1", kind="page", scope=SCOPE, permit=allow)

    assert result.ok and result.final_url == f"https://{REDIRECTED}/story/1"


def _texts(world) -> int:
    store = world.service.discovery_store
    with store.lock:
        return int(store.conn.execute("SELECT COUNT(*) FROM texts").fetchone()[0])


def test_a_site_the_owner_excluded_gives_no_text_through_a_redirect(settings: Settings) -> None:
    world = _world(settings)
    _catalogue(world)
    world.catalog.exclude_site(world.owner, RUN_SLUG, REDIRECTED, niche=False, actor="test")
    entry_url = f"https://{FEED_SITE}/news/1"
    world.web.pages[entry_url] = replace(page(entry_url), final_url=f"https://{REDIRECTED}/story/1")
    world.web.pages[f"https://{FEED_SITE}/news/2"] = page(f"https://{FEED_SITE}/news/2")

    world.turn()

    candidates = {entry.url: entry for entry in world.candidates(world.run())}
    # Refused as level S refuses a page: no candidate, no text of the excluded site's page.
    assert entry_url not in candidates
    assert candidates[f"https://{FEED_SITE}/news/2"].text_status == "text"
    assert _texts(world) == 1


def test_official_sources_only_holds_for_the_page_a_redirect_reaches(settings: Settings) -> None:
    world = _world(settings)
    fields = housing_fields(
        source_examples=[
            _source("Министерство", "ministry.example.test", "primary_official"),
            _source("Застройщик", FEED_SITE, "primary_company"),
        ]
    )
    in_force(world.service, world.owner, fields, verdict="pending_approval", tier="restricted", conditions=("official_sources_only",), approved=True)
    official = "https://www.ministry.example.test/news/7"
    world.web.pages[official] = replace(page(official), final_url="https://unofficial.example.test/story/7")
    world.at(S)
    world.turn()
    world.finish(site(1), {"url": official})
    world.at(S + timedelta(minutes=6))
    world.turn()

    assert official not in {entry.url for entry in world.candidates(world.run())}
    assert official in [url for url, _kind, _run in world.web.calls]
    assert _texts(world) == 0


def test_a_feed_on_a_site_the_owner_excluded_is_not_read_and_its_source_is_searched(settings: Settings) -> None:
    """A source of the catalogue whose feed lives on another host (`feed_url`): that host excluded -- the feed is
    never asked, and the source goes to `site:` like a source without a feed."""

    world = _world(settings)
    elsewhere = f"https://feeds.{REDIRECTED}/builder.xml"
    world.source(world.owner, FEED_SITE, state="active", feed_url=elsewhere)
    world.source(world.owner, QUIET_SITE, state="no_feed")
    world.web.pages[elsewhere] = answer(elsewhere, rss(timedelta(hours=1)), media="application/rss+xml")
    run_admits = world.runs._admits
    world.catalog.exclude_site(world.owner, RUN_SLUG, REDIRECTED, niche=False, actor="test")

    world.turn()
    run = world.run()

    assert elsewhere not in [url for url, _kind, _run in world.web.calls]
    assert world.candidates(run) == []
    assert set(world.runs._site_domains(run) or []) == {FEED_SITE, QUIET_SITE}
    assert not run_admits(run)(REDIRECTED) and run_admits(run)(FEED_SITE)


def test_a_feed_whose_request_ends_on_an_excluded_site_gives_this_owner_nothing(settings: Settings) -> None:
    world = _world(settings)
    _catalogue(world)
    world.web.pages[FEED_URL] = replace(
        answer(FEED_URL, rss(timedelta(hours=1), timedelta(hours=5)), media="application/rss+xml"),
        final_url=f"https://{REDIRECTED}/rss.xml",
    )
    world.catalog.exclude_site(world.owner, RUN_SLUG, REDIRECTED, niche=False, actor="test")

    world.turn()

    assert FEED_URL in [url for url, _kind, _run in world.web.calls]
    assert world.candidates(world.run()) == []


def test_the_catalogue_never_asks_a_feed_on_an_excluded_site(settings: Settings) -> None:
    world = tc._world(settings)
    tc._quiet(world)
    elsewhere = f"https://feeds.{REDIRECTED}/builder.xml"
    stamp = tc.NOW.isoformat()
    with world.service.db.lock:
        world.service.db.conn.execute(
            "INSERT INTO owner_sources(account_id, topic_slug, url, host, kind, state, origin, feed_url, feed_kind, feed_status, "
            "next_check_at, added_at, added_by, updated_at) VALUES(?, ?, ?, ?, 'catalog', 'active', 'owner', ?, 'alternate', 'ok', ?, ?, 'test', ?)",
            (world.owner, tc.SLUG, f"https://{tc.BUILDER}/", tc.BUILDER, elsewhere, stamp, stamp, stamp),
        )
        world.service.db.conn.commit()
    world.desk.exclude_site(world.owner, tc.SLUG, REDIRECTED, niche=False, actor="moderator:test")

    assert world.step(world.by_host(tc.BUILDER)) == cat.STATE_PROBING

    assert elsewhere not in world.fetcher.urls()
    # Its own site is looked at for another feed: the typical paths.
    assert world.by_host(tc.BUILDER).feed_url == f"https://{tc.BUILDER}/rss"
