"""The catalogue of a topic's sources (step DS-2.8): the machine of a source, the builds, the owner's actions, the routes.

`docs/discovery/stage2/plan.md` step 2.8 and decision R-D39: the candidates of
a build -- the brief's examples and the sites frequent in a deferred search of
the topic -- each walked by a machine of one fetch a step (level S,
`robots.txt`, the page's feeds, the typical paths, the news sitemaps, the
check of a feed); the limits of R-D21 -- forty sources, ten additions and two
builds a day; the owner's «Добавить свой», «Не подходит», «Исключить сайт» and
the rebuild at its price; I-D4 -- a topic that may not go out gets no request;
I-D11 -- stale registers, no search and no fetch; another owner's catalogue is
`404` (I-D1).

Nothing here reaches a network (`tests/conftest.py`): the pages, feeds and
sitemaps are answers of a fake fetcher -- and, once, of the real one over the
fake network of `tests/discovery/_fetch.py` --, the Search API is the fake of
`tests/discovery/test_search_client.py`. Every site and name is invented.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.discovery import catalog as cat
from app.discovery import limits, modes
from app.discovery.brief import NICHE_SLUG
from app.discovery.catalog import CatalogDesk, CatalogError, CatalogSource
from app.discovery.fetcher import (
    GATE_TOPIC,
    KIND_FEED,
    KIND_PROBE,
    KIND_SITEMAP,
    REASON_ROBOTS_DISALLOWED,
    REASON_TIMEOUT,
    REASON_TOPIC,
    FetchError,
    FetchLimits,
    FetchResult,
    FetchScope,
)
from app.discovery.planner import QueryPlanner
from app.discovery.policy.index import load_index
from app.discovery.policy.source_level import admit_url
from app.discovery.search_client import SearchClient
from app.moderation_api import build_app
from app.service import AINewsService
from tests._topic_policy import add_moderator, discovery_service
from tests.discovery.test_planner import _source, housing_fields, in_force
from tests.discovery.test_search_client import EXCLUDED_SITE, FakeApi, _fresh, _registers, operation, results_xml, submitted
from tests.discovery.test_search_client import Clock as ApiClock

# 09:00 in Moscow on a Tuesday: the day window of the price list.
NOW = datetime(2026, 10, 13, 6, 0, 0)
SLUG = "housing"
BUILDER = "builder.example.test"
CITY = "city-news.example.test"
REALTY = "realty.example.test"
RSS_TYPE = "application/rss+xml"


# --- the answers of the open web ------------------------------------------------------------------


def answer(url: str, body: bytes | str = b"", *, status: int = 200, media: str = "text/html", final: str | None = None) -> FetchResult:
    data = body.encode("utf-8") if isinstance(body, str) else body
    return FetchResult(
        url=url,
        final_url=final or url,
        status=status,
        headers={},
        body=data if 200 <= status < 300 else b"",
        media_type=media,
        charset="utf-8",
        redirects=0,
        elapsed_ms=3,
    )


def home(title: str = "Новости застройщика", *, feeds: tuple[str, ...] = (), site_name: str | None = None) -> str:
    links = "".join(f'<link rel="alternate" type="application/rss+xml" title="RSS" href="{href}">' for href in feeds)
    meta = f'<meta property="og:site_name" content="{site_name}">' if site_name else ""
    return (
        f'<!doctype html><html lang="ru-RU"><head><meta charset="utf-8"><title>{title}</title>{meta}{links}'
        '<script>var x = "<link rel=alternate type=application/rss+xml href=/fake.xml>";</script></head>'
        '<body><a rel="alternate" type="application/rss+xml" href="/not-in-head.xml">RSS</a></body></html>'
    )


def rss(*ages: timedelta, link: str = "https://builder.example.test/news/") -> str:
    """An RSS feed with one dated entry per age, counted back from `NOW`."""

    items = "".join(
        f"<item><title>Новость {number}</title><link>{link}{number}</link>"
        f"<pubDate>{(NOW - age).strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate></item>"
        for number, age in enumerate(ages, start=1)
    )
    return f'<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>Лента</title>{items}</channel></rss>'


def news_sitemap(*ages: timedelta) -> str:
    urls = "".join(
        "<url><loc>https://builder.example.test/n/{0}</loc><news:news><news:publication>"
        "<news:name>Застройщик</news:name><news:language>ru</news:language></news:publication>"
        "<news:publication_date>{1}</news:publication_date><news:title>Заголовок {0}</news:title>"
        "</news:news></url>".format(number, (NOW - age).strftime("%Y-%m-%dT%H:%M:%S+00:00"))
        for number, age in enumerate(ages, start=1)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
        f'xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">{urls}</urlset>'
    )


Served = FetchResult | BaseException | Callable[[str, str], FetchResult]


class FakeFetcher:
    """The fetcher's answers from memory: the run's question and level S asked first, every request recorded."""

    def __init__(self, service: AINewsService, clock: ApiClock | None = None) -> None:
        self.service = service
        self.clock = clock
        # How long a fetch takes on the test's clock.
        self.seconds = 0.0
        self.limits = FetchLimits()
        self.answers: dict[str, Served] = {}
        self.calls: list[tuple[str, str, str, str]] = []

    @property
    def index(self):
        # Today's registers, as the fetcher of a new pass reads them.
        return load_index(self.service.db)

    def serve(self, url: str, served: Served) -> None:
        self.answers[url] = served

    def fetch(self, url: str, *, kind: str, scope: FetchScope, permit, validators=None) -> FetchResult:
        reason = permit()
        if reason:
            raise FetchError(REASON_TOPIC, gate=GATE_TOPIC, refs=(reason,))
        decision = admit_url(url, self.index)
        if decision.blocks:
            raise FetchError(decision.reason or "excluded_address", gate="S")
        self.calls.append((url, kind, scope.purpose, scope.channel))
        if self.clock is not None and self.seconds:
            self.clock.advance(self.seconds)
        served = self.answers.get(url)
        if served is None:
            return answer(url, status=404)
        if isinstance(served, BaseException):
            raise served
        if callable(served):
            return served(url, kind)
        return served

    def urls(self) -> list[str]:
        return [url for url, _kind, _purpose, _channel in self.calls]


# --- the world: an owner in the shadow with an allowed topic ----------------------------------------


@dataclass
class World:
    service: AINewsService
    owner: str
    admin: str
    api: FakeApi
    clock: ApiClock
    client: SearchClient
    fetcher: FakeFetcher
    desk: CatalogDesk
    ops: dict[str, bytes] = field(default_factory=dict)

    def turn(self, seconds: float = 60.0) -> dict[str, int]:
        return self.desk.run_due(self.clock.monotonic() + seconds)

    def rows(self, slug: str = SLUG, kind: str = cat.KIND_CATALOG) -> list[CatalogSource]:
        return self.desk.rows(self.owner, (slug,), kind=kind)

    def by_host(self, host: str, slug: str = SLUG) -> CatalogSource:
        [found] = [row for row in self.rows(slug) if row.host == host]
        return found

    def step(self, row: CatalogSource) -> str:
        current = next(found for found in self.rows(row.topic_slug) if found.id == row.id)
        return self.desk.step(current, self.fetcher)

    def later(self, **delta: float) -> None:
        self.clock.advance(timedelta(**delta).total_seconds())

    def add(self, address: str, slug: str = SLUG) -> CatalogSource:
        source, _new = self.desk.add_source(self.owner, slug, address, actor="moderator:test")
        return source


def _world(settings: Settings, *, fields: dict[str, Any] | None = None, conditions: tuple[str, ...] = (), **overrides: Any) -> World:
    service = discovery_service(settings, deepseek_api_key="", **overrides)
    owner = add_moderator(service)
    modes.store_switch(service, True, by="test")
    modes.store_mode(service, owner, modes.MODE_SHADOW, by="test")
    _fresh(service)
    _registers(service)
    in_force(service, owner, fields if fields is not None else housing_fields(), conditions=conditions)
    clock = ApiClock(NOW)
    api = FakeApi(service)
    client = SearchClient(
        service, post_bytes=api.post, get_bytes=api.get, clock=clock, monotonic=clock.monotonic, sleep=clock.sleep, freshness=lambda: ()
    )
    service.search_client = client
    planner = QueryPlanner(service, freshness=lambda: ())
    fetcher = FakeFetcher(service, clock)
    desk = CatalogDesk(
        service, fetcher_factory=lambda: fetcher, planner=planner, search_client=client, clock=clock, monotonic=clock.monotonic
    )
    service.source_catalog = desk
    world = World(service, owner, str(service.admin_account_id), api, clock, client, fetcher, desk)
    counter = iter(range(1, 10_000))
    api.answer("async", lambda call: submitted(f"spp{next(counter):013d}"))
    api.answer("operation", lambda call: world.ops.get(call.url.rsplit("/", 1)[1], operation(call.url.rsplit("/", 1)[1], done=False)))
    return world


@pytest.fixture()
def world(settings: Settings) -> World:
    return _world(settings)


def _quiet(world: World) -> None:
    """A world where the first build is done and nothing is due: the machine's tests start from one row."""

    record = cat.BuildRecord(
        build=1, reason=cat.BUILD_INITIAL, brief_version=1, requested_at=NOW.isoformat(), requested_by="test",
        search=cat.SEARCH_DONE, done_at=NOW.isoformat(), found=0,
    )
    assert world.desk._store_record(world.owner, SLUG, record, actor="test", expected=None)


def _due_rows(world: World) -> list[CatalogSource]:
    return [row for row in world.rows() if row.next_check_at is not None and row.next_check_at <= world.clock().isoformat()]


# --- the machine of a source --------------------------------------------------------------------------


def test_a_page_that_announces_its_feed_makes_the_source_active(world: World) -> None:
    _quiet(world)
    source = world.add(f"https://{BUILDER}/")
    world.fetcher.serve(f"https://{BUILDER}/", answer(f"https://{BUILDER}/", home(feeds=("/rss.xml",), site_name="Строй-Новости")))
    world.fetcher.serve(f"https://{BUILDER}/rss.xml", answer(f"https://{BUILDER}/rss.xml", rss(timedelta(hours=2)), media=RSS_TYPE))

    assert world.step(source) == cat.STATE_PROBING
    probing = world.by_host(BUILDER)
    assert (probing.feed_url, probing.feed_kind, probing.title, probing.language) == (
        f"https://{BUILDER}/rss.xml", cat.FEED_KIND_ALTERNATE, "Строй-Новости", "ru",
    )
    assert world.step(probing) == cat.STATE_ACTIVE
    active = world.by_host(BUILDER)
    assert (active.state, active.feed_status, active.member) == (cat.STATE_ACTIVE, cat.FEED_STATUS_OK, True)
    assert active.feed_last_entry_at == (NOW - timedelta(hours=2)).isoformat()
    assert active.next_check_at == (NOW + cat.RECHECK).isoformat()
    # The page, then its feed -- a probe and a feed of the catalogue, never a page load of a run.
    assert world.fetcher.calls == [
        (f"https://{BUILDER}/", KIND_PROBE, "catalog", "owner"),
        (f"https://{BUILDER}/rss.xml", KIND_FEED, "catalog", "owner"),
    ]


def test_the_head_is_read_in_one_pass_and_a_feed_is_only_where_the_head_announces_it() -> None:
    head = cat.read_head(home(feeds=("/a.xml", "https://cdn.example.test/b.xml", "/a.xml")), "https://site.example.test/news/")
    assert head.feeds == ("https://site.example.test/a.xml", "https://cdn.example.test/b.xml")
    assert (head.title, head.language) == ("Новости застройщика", "ru")
    based = cat.read_head('<html><head><base href="https://other.example.test/x/"><link rel="feed alternate" '
                          'type="application/atom+xml; charset=utf-8" href="atom"></head></html>', "https://site.example.test/")
    assert based.feeds == ("https://other.example.test/x/atom",)
    # An unclosed script swallows the rest; a `javascript:` feed is no address.
    assert cat.read_head("<head><script>" + "<link " * 100_000, "https://s.example.test/").feeds == ()
    assert cat.read_head('<head><link rel="alternate" type="application/rss+xml" href="javascript:alert(1)">', "https://s.example.test/").feeds == ()


def test_without_an_announced_feed_the_typical_paths_are_tried_in_their_order(world: World) -> None:
    _quiet(world)
    source = world.add(f"{CITY}/region/")
    world.fetcher.serve(f"https://{CITY}/region/", answer(f"https://{CITY}/region/", home()))
    world.fetcher.serve(f"https://{CITY}/rss.xml", answer(f"https://{CITY}/rss.xml", home(), media="text/html"))
    world.fetcher.serve(f"https://{CITY}/feed", answer(f"https://{CITY}/feed", rss(timedelta(days=1)), media=RSS_TYPE))

    outcomes = [world.step(world.by_host(CITY)) for _ in range(4)]

    assert outcomes == [cat.STATE_PROBING, cat.STATE_PROBING, cat.STATE_PROBING, cat.STATE_ACTIVE]
    active = world.by_host(CITY)
    assert (active.url, active.feed_url, active.feed_kind) == (f"https://{CITY}/region/", f"https://{CITY}/feed", cat.FEED_KIND_PATH)
    assert world.fetcher.urls() == [
        f"https://{CITY}/region/", f"https://{CITY}/rss", f"https://{CITY}/rss.xml", f"https://{CITY}/feed",
    ]
    assert source.id == active.id


def test_a_news_sitemap_named_by_robots_txt_is_the_last_guess(world: World) -> None:
    _quiet(world)
    world.add(BUILDER)
    world.service.discovery_store.put_robots(
        f"https://{BUILDER}",
        http_status=200,
        body=f"User-agent: *\nAllow: /\nSitemap: https://{BUILDER}/sitemap.xml\nSitemap: https://{BUILDER}/sitemap-news.xml\n",
        fetched_at=NOW,
        expires_at=NOW + timedelta(hours=24),
    )
    world.fetcher.serve(f"https://{BUILDER}/", answer(f"https://{BUILDER}/", home()))
    world.fetcher.serve(
        f"https://{BUILDER}/sitemap-news.xml",
        answer(f"https://{BUILDER}/sitemap-news.xml", news_sitemap(timedelta(hours=5)), media="application/xml"),
    )

    outcomes = [world.step(world.by_host(BUILDER)) for _ in range(7)]

    assert outcomes[-1] == cat.STATE_ACTIVE
    active = world.by_host(BUILDER)
    assert (active.feed_url, active.feed_kind) == (f"https://{BUILDER}/sitemap-news.xml", cat.FEED_KIND_SITEMAP)
    # Five typical paths, then the one sitemap of robots.txt that is a news one.
    assert [kind for _url, kind, _purpose, _channel in world.fetcher.calls] == [KIND_PROBE] + [KIND_FEED] * 5 + [KIND_SITEMAP]


def test_no_feed_anywhere_leaves_the_source_in_the_catalogue_for_site_queries(world: World) -> None:
    _quiet(world)
    world.add(BUILDER)
    world.fetcher.serve(f"https://{BUILDER}/", answer(f"https://{BUILDER}/", home(feeds=("/silent.xml",))))
    # A feed that reads and is silent for ten days is no feed of a new source.
    world.fetcher.serve(f"https://{BUILDER}/silent.xml", answer(f"https://{BUILDER}/silent.xml", rss(timedelta(days=10)), media=RSS_TYPE))

    outcomes = [world.step(world.by_host(BUILDER)) for _ in range(7)]

    assert outcomes[-1] == cat.STATE_NO_FEED
    left = world.by_host(BUILDER)
    assert (left.member, left.feed_url, left.next_check_at) == (True, None, (NOW + cat.RECHECK).isoformat())
    assert [source.host for source in world.desk.members(world.owner, SLUG)] == [BUILDER]


def test_level_s_and_the_owners_exclusion_refuse_without_a_request(world: World) -> None:
    _quiet(world)
    builder = world.add(BUILDER)
    # A source the registers named after it was added: refused by level S, not fetched.
    with world.service.db.lock:
        world.service.db.conn.execute("UPDATE owner_sources SET url = ?, host = ? WHERE id = ?", (f"https://{EXCLUDED_SITE}/", EXCLUDED_SITE, builder.id))
        world.service.db.conn.commit()
    assert world.step(builder) == cat.STATE_REFUSED
    assert (world.by_host(EXCLUDED_SITE).error, world.by_host(EXCLUDED_SITE).member) == ("excluded_address", False)

    city = world.add(CITY)
    with world.service.db.lock:
        world.service.db.conn.execute(
            "INSERT INTO owner_sources(account_id, topic_slug, url, host, kind, state, origin, added_at, added_by, updated_at) "
            "VALUES(?, '@niche', ?, ?, 'excluded', 'excluded', 'owner', ?, 'test', ?)",
            (world.owner, CITY, CITY, NOW.isoformat(), NOW.isoformat()),
        )
        world.service.db.conn.commit()
    assert world.step(city) == cat.STATE_REFUSED
    assert world.by_host(CITY).error == cat.ERROR_SITE_EXCLUDED
    assert world.fetcher.calls == []


def test_robots_txt_that_closes_the_site_refuses_the_source(world: World) -> None:
    _quiet(world)
    source = world.add(BUILDER)
    world.fetcher.serve(f"https://{BUILDER}/", FetchError(REASON_ROBOTS_DISALLOWED, gate="robots"))

    assert world.step(source) == cat.STATE_REFUSED
    refused = world.by_host(BUILDER)
    assert (refused.error, refused.member, refused.next_check_at) == (REASON_ROBOTS_DISALLOWED, False, (NOW + cat.RECHECK).isoformat())


def test_a_site_that_never_answers_is_asked_again_in_an_hour_then_six_then_a_week(world: World) -> None:
    _quiet(world)
    world.add(BUILDER)
    world.fetcher.serve(f"https://{BUILDER}/", FetchError(REASON_TIMEOUT, gate="network"))

    schedule = []
    for _ in range(3):
        outcome = world.step(world.by_host(BUILDER))
        row = world.by_host(BUILDER)
        schedule.append((outcome, row.state, row.next_check_at))
    assert schedule == [
        ("retry", cat.STATE_CANDIDATE, (NOW + timedelta(hours=1)).isoformat()),
        ("retry", cat.STATE_CANDIDATE, (NOW + timedelta(hours=6)).isoformat()),
        (cat.STATE_UNREACHABLE, cat.STATE_UNREACHABLE, (NOW + cat.RECHECK).isoformat()),
    ]
    assert world.by_host(BUILDER).error == REASON_TIMEOUT


def test_a_feed_gone_silent_is_failing_and_after_three_looks_its_site_is_looked_at_again(world: World) -> None:
    _quiet(world)
    source = world.add(BUILDER)
    feed = f"https://{BUILDER}/rss"
    with world.service.db.lock:
        world.service.db.conn.execute(
            "UPDATE owner_sources SET state = 'active', feed_url = ?, feed_kind = 'path', feed_status = 'ok' WHERE id = ?",
            (feed, source.id),
        )
        world.service.db.conn.commit()
    world.fetcher.serve(feed, answer(feed, rss(timedelta(days=15)), media=RSS_TYPE))

    outcomes = [world.step(world.by_host(BUILDER)) for _ in range(3)]

    assert outcomes == [cat.STATE_FAILING, cat.STATE_FAILING, "rediscover"]
    again = world.by_host(BUILDER)
    assert (again.state, again.feed_url, again.error) == (cat.STATE_CANDIDATE, None, cat.ERROR_FEED_SILENT)
    # A failing source is still the catalogue's: `site:` covers it meanwhile.
    world.fetcher.serve(feed, answer(feed, rss(timedelta(days=3)), media=RSS_TYPE))
    with world.service.db.lock:
        world.service.db.conn.execute(
            "UPDATE owner_sources SET state = 'failing', feed_url = ?, feed_kind = 'path', failures = 1 WHERE id = ?", (feed, source.id)
        )
        world.service.db.conn.commit()
    assert world.desk.members(world.owner, SLUG)[0].state == cat.STATE_FAILING
    assert world.step(world.by_host(BUILDER)) == cat.STATE_ACTIVE


def test_a_topic_that_may_not_go_out_gets_no_request_i_d4(world: World) -> None:
    _quiet(world)
    world.add(BUILDER)
    with world.service.db.lock:
        world.service.db.conn.execute("UPDATE topic_briefs SET state = 'stopped' WHERE account_id = ?", (world.owner,))
        world.service.db.conn.commit()

    assert world.step(world.by_host(BUILDER)) == "waiting"
    assert world.by_host(BUILDER).next_check_at == (NOW + cat.WAIT_TOPIC).isoformat()
    assert world.fetcher.calls == []

    # Back in force, and the owner switched off: still nothing.
    with world.service.db.lock:
        world.service.db.conn.execute("UPDATE topic_briefs SET state = 'active' WHERE account_id = ?", (world.owner,))
        world.service.db.conn.commit()
    modes.store_mode(world.service, world.owner, modes.MODE_OFF, by="test")
    assert world.step(world.by_host(BUILDER)) == "waiting"
    assert world.turn() == {}
    assert world.fetcher.calls == [] and world.api.calls == []


@pytest.mark.parametrize("state", ["stopped", "pending_approval"])
def test_a_niche_that_may_not_go_out_feeds_no_topic_i_d4(world: World, state: str) -> None:
    """G-S2, finding P-4: a topic's run reads `members` -- the topic's sources and the niche's -- and `members`
    asked nothing of the niche's brief: a niche stopped by POL-07 or waiting for the administrator kept feeding
    every topic with the sites it was built for. Its own machine stopped; the topics' runs did not."""

    _quiet(world)
    niche_site = "region-gov.example.test"
    in_force(world.service, world.owner, housing_fields(), slug=NICHE_SLUG, level="niche")
    stamp = NOW.isoformat()
    with world.service.db.lock:
        world.service.db.conn.execute(
            "INSERT INTO owner_sources(account_id, topic_slug, url, host, kind, state, origin, feed_url, feed_kind, feed_status, "
            "feed_last_entry_at, next_check_at, added_at, added_by, updated_at) "
            "VALUES(?, ?, ?, ?, 'catalog', 'active', 'brief', ?, 'path', 'ok', ?, ?, ?, 'test', ?)",
            (
                world.owner, NICHE_SLUG, f"https://{niche_site}/", niche_site, f"https://{niche_site}/rss", stamp,
                (NOW + timedelta(days=7)).isoformat(), stamp, stamp,
            ),
        )
        world.service.db.conn.commit()
    assert niche_site in {source.host for source in world.desk.members(world.owner, SLUG)}

    with world.service.db.lock:
        world.service.db.conn.execute(
            "UPDATE topic_briefs SET state = ? WHERE account_id = ? AND topic_slug = ?", (state, world.owner, NICHE_SLUG)
        )
        world.service.db.conn.commit()

    assert world.service.briefs.query_basis(world.owner, NICHE_SLUG) is None
    assert niche_site not in {source.host for source in world.desk.members(world.owner, SLUG)}
    # The niche's own window still lists it; and the niche's exclusions hold for the topics whatever its state.
    assert niche_site in {source.host for source in world.desk.members(world.owner, NICHE_SLUG)}
    world.desk.exclude_site(world.owner, SLUG, "junk.example.test", niche=True, actor="moderator:test")
    assert "junk.example.test" in world.desk.excluded_hosts(world.owner, SLUG)


def test_stale_registers_mean_no_search_and_no_fetch_i_d11(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.add(BUILDER)
    monkeypatch.setattr(world.service.register_freshness, "stale", lambda: ("extremist_orgs",))

    assert world.turn() == {"registers_stale": 1}
    assert world.api.calls == [] and world.fetcher.calls == []
    assert world.desk.build_record(world.owner, SLUG) is None


def test_an_owners_action_taken_while_a_fetch_is_out_wins(world: World) -> None:
    _quiet(world)
    source = world.add(BUILDER)

    def page_while_rejected(url: str, kind: str) -> FetchResult:
        world.desk.reject_source(world.owner, SLUG, source.id, actor="moderator:test")
        world.later(seconds=1)
        return answer(url, home(feeds=("/rss",)))

    world.fetcher.serve(f"https://{BUILDER}/", page_while_rejected)

    assert world.step(source) == "changed_meanwhile"
    assert world.by_host(BUILDER).state == cat.STATE_REJECTED


def test_a_rebuild_asked_while_a_check_is_out_keeps_its_check_now(world: World) -> None:
    """G-S2, finding A-6: the rebuild's «check every source now» is an owner's action like the others -- it
    moves the row's moment, so the step that read the row before it does not write its week over it."""

    _quiet(world)
    feed = f"https://{BUILDER}/rss.xml"
    with world.service.db.lock:
        world.service.db.conn.execute(
            "INSERT INTO owner_sources(account_id, topic_slug, url, host, kind, state, origin, feed_url, feed_kind, feed_status, "
            "next_check_at, added_at, added_by, updated_at) VALUES(?, ?, ?, ?, 'catalog', 'active', 'owner', ?, 'path', 'ok', ?, ?, 'test', ?)",
            (world.owner, SLUG, f"https://{BUILDER}/", BUILDER, feed, NOW.isoformat(), NOW.isoformat(), NOW.isoformat()),
        )
        world.service.db.conn.commit()
    source = world.by_host(BUILDER)
    # A new version of the card: its sources changed, so a rebuild is offered.
    in_force(world.service, world.owner, housing_fields(source_examples=[_source("Агентство", "agency.example.test", "general_media")]))
    offer = world.desk.rebuild_offer(world.owner, SLUG)
    assert offer.available

    def feed_while_rebuilt(url: str, kind: str) -> FetchResult:
        world.later(seconds=1)
        world.desk.request_rebuild(world.owner, SLUG, confirmed_micros=offer.price_micros, actor="moderator:test")
        return answer(url, rss(timedelta(hours=2)), media=RSS_TYPE)

    world.fetcher.serve(feed, feed_while_rebuilt)

    assert world.step(source) == "changed_meanwhile"
    row = world.by_host(BUILDER)
    # «Check now» stands: the step's week did not overwrite it.
    assert (row.next_check_at, row.brief_version, row.updated_by) == (world.clock().isoformat(), 2, "moderator:test")


def test_official_sources_only_keeps_the_persons_official_examples_and_searches_nothing(settings: Settings) -> None:
    fields = housing_fields(
        source_examples=[
            _source("Министерство строительства", "minstroy.example.test", "primary_official"),
            _source("Застройщик", BUILDER, "primary_company"),
            _source("Подсказка модели", REALTY, "primary_official", origin="model"),
        ]
    )
    world = _world(settings, fields=fields, conditions=("official_sources_only",))

    report = world.turn()

    assert report["builds_started"] == 1 and "searches_sent" not in report
    assert [row.host for row in world.rows()] == ["minstroy.example.test"]
    record = world.desk.build_record(world.owner, SLUG)
    assert (record.search, record.note) == (cat.SEARCH_SKIPPED, "official_sources_only")
    assert world.api.calls == []
    # Whatever else comes in is refused before a request.
    owners = world.add(CITY)
    assert world.step(owners) == cat.STATE_REFUSED
    assert world.by_host(CITY).error == cat.ERROR_NOT_OFFICIAL
    assert CITY not in world.fetcher.urls()


# --- builds -------------------------------------------------------------------------------------------


def _ledger(world: World) -> list[dict[str, Any]]:
    rows = world.service.db.conn.execute(
        "SELECT account_id, provider, model, owner_kind, owner_id, status FROM generation_usage ORDER BY id"
    ).fetchall()
    return [dict(row) for row in rows]


def _operations(world: World) -> list[dict[str, Any]]:
    rows = world.service.db.conn.execute(
        "SELECT id, operation_id, purpose, account_id, payer_account_id, topic_slug, state FROM discovery_operations ORDER BY id"
    ).fetchall()
    return [dict(row) for row in rows]


def _ready(world: World, results: dict[int, bytes]) -> None:
    """The build's operations done: each answers with the results given by its position, nothing for the rest."""

    world.later(minutes=6)
    for position, row in enumerate(_operations(world)):
        world.ops[row["operation_id"]] = operation(row["operation_id"], xml=results.get(position, results_xml()))
    world.client.poll_due()


def test_the_first_build_seeds_the_brief_and_searches_on_the_platforms_bill(world: World) -> None:
    report = world.turn()

    assert (report["builds_started"], report["searches_sent"]) == (1, 1)
    seeded = {row.host: row for row in world.rows()}
    assert set(seeded) == {BUILDER, CITY, REALTY}
    assert (seeded[BUILDER].origin, seeded[REALTY].origin, seeded[BUILDER].tier, seeded[CITY].tier) == ("brief", "model", 1, 3)
    assert seeded[BUILDER].why["code"] == "brief" and seeded[REALTY].title == "Пример Недвижимость"
    # A deferred plan of the catalogue: the platform pays for the shadow (plan §2.6), the owner's day counts it.
    operations = _operations(world)
    assert operations and {(row["purpose"], row["account_id"], row["payer_account_id"]) for row in operations} == {
        ("catalog", world.owner, world.admin)
    }
    ledger = _ledger(world)
    assert ledger and {(row["account_id"], row["owner_kind"], row["owner_id"]) for row in ledger} == {
        (world.admin, "discovery_catalog", f"{world.owner}:{SLUG}")
    }
    used = limits.used_today(world.service.db, world.owner, timezone=world.service.settings.timezone, now=NOW)
    assert (used["catalog_rebuild:housing"], used["search"]) == (1, len(operations))
    record = world.desk.build_record(world.owner, SLUG)
    assert (record.search, record.operations) == (cat.SEARCH_SENT, [row["id"] for row in operations])
    assert world.desk.state(world.owner, SLUG) == cat.CATALOG_BUILDING
    # Every addition leaves its row in the log of the search file, with the way it came in.
    with world.service.discovery_store.lock:
        added = world.service.discovery_store.conn.execute(
            "SELECT url, account_id, reason FROM fetch_log WHERE kind = 'catalog' AND outcome = 'added' ORDER BY id"
        ).fetchall()
    assert sorted(tuple(row) for row in added) == sorted((f"https://{host}/", world.owner, "catalog") for host in (BUILDER, CITY, REALTY))
    # The next turn sends nothing again.
    world.turn()
    assert len(_operations(world)) == len(operations)


def test_the_results_become_candidates_by_site_and_by_section(world: World) -> None:
    world.turn()
    first = results_xml(
        {"url": "https://rbc.example.test/realty/1"},
        {"url": "https://rbc.example.test/realty/2", "domain": "rbc.example.test"},
        {"url": f"https://{EXCLUDED_SITE}/news/1"},
        {"url": "https://vk.com/wall-1"},
    )
    second = results_xml({"url": "https://rbc.example.test/realty/3"}, {"url": "https://kazan.example.test/2026/10/12/x"})
    _ready(world, {0: first, 1: second})

    report = world.turn()

    assert report["results_read"] == len(_operations(world))
    found = {row.host: row for row in world.rows() if row.origin == "search"}
    assert set(found) == {"rbc.example.test", "kazan.example.test"}
    assert found["rbc.example.test"].url == "https://rbc.example.test/realty/"
    assert found["rbc.example.test"].why == {"code": "search", "queries": 2, "documents": 3}
    assert found["kazan.example.test"].url == "https://kazan.example.test/"
    record = world.desk.build_record(world.owner, SLUG)
    assert (record.search, record.found) == (cat.SEARCH_DONE, 2)
    assert {row["state"] for row in _operations(world)} == {"closed"}


def test_the_catalogue_keeps_forty_sources(world: World) -> None:
    world.turn()
    with world.service.db.lock:
        for number in range(cat.MAX_SOURCES - 4):
            world.service.db.conn.execute(
                "INSERT INTO owner_sources(account_id, topic_slug, url, host, kind, state, origin, added_at, added_by, updated_at) "
                "VALUES(?, ?, ?, ?, 'catalog', 'no_feed', 'owner', ?, 'test', ?)",
                (world.owner, SLUG, f"https://s{number}.example.test/", f"s{number}.example.test", NOW.isoformat(), NOW.isoformat()),
            )
        world.service.db.conn.commit()
    results = results_xml(*({"url": f"https://new{number}.example.test/a/{number}"} for number in range(5)))
    _ready(world, {0: results})

    world.turn()

    counted = [row for row in world.rows() if row.state in cat.COUNTED_STATES]
    assert len(counted) == cat.MAX_SOURCES
    with pytest.raises(CatalogError, match="catalog is full"):
        world.add("one-more.example.test")


def test_a_build_the_payer_cannot_pay_waits_and_gives_its_unit_back(world: World) -> None:
    with world.service.db.lock:
        world.service.db.conn.execute("DELETE FROM runtime_settings WHERE key = 'budget_fx_usd_rub'")
        world.service.db.conn.commit()

    report = world.turn()

    assert report["builds_waiting"] == 1 and world.api.calls == []
    record = world.desk.build_record(world.owner, SLUG)
    # The note says why for the window: no dollar rate (G-S2 F-2; `platform_limit`, `month_limit` beside it).
    assert (record.search, record.note, record.retry_at) == (cat.SEARCH_DUE, cat.NOTE_FX_MISSING, (NOW + cat.BUDGET_RETRY).isoformat())
    used = limits.used_today(world.service.db, world.owner, timezone=world.service.settings.timezone, now=NOW)
    assert used.get("catalog_rebuild:housing", 0) == 0
    # The brief's own examples do not wait for the money.
    assert {row.host for row in world.rows()} == {BUILDER, CITY, REALTY}


def test_two_builds_a_day_a_topic(world: World) -> None:
    """R-D21: two builds of a catalogue a day -- the first counts, it costs the same."""

    world.turn()
    _ready(world, {})
    world.turn()
    in_force(world.service, world.owner, housing_fields(expected_breadth="narrow"))
    offer = world.desk.rebuild_offer(world.owner, SLUG)
    assert (offer.available, offer.used, offer.limit) == (True, 1, 2)
    world.desk.request_rebuild(world.owner, SLUG, confirmed_micros=offer.price_micros, actor="moderator:test")
    world.turn()
    _ready(world, {})
    world.turn()
    in_force(world.service, world.owner, housing_fields(expected_breadth="broad"))

    offer = world.desk.rebuild_offer(world.owner, SLUG)
    assert (offer.available, offer.reason, offer.used) == (False, cat.REBUILD_LIMIT, 2)
    with pytest.raises(limits.SearchLimitReached):
        world.desk.request_rebuild(world.owner, SLUG, confirmed_micros=10**9, actor="moderator:test")


# --- the owner's actions ------------------------------------------------------------------------------


def test_add_your_own_refuses_what_cannot_be_a_source_and_keeps_its_limits(world: World) -> None:
    _quiet(world)
    for address in ("", "not a site", "https://127.0.0.1/", "ftp://files.example.test/", "https://user:pw@site.example.test/"):
        with pytest.raises(CatalogError, match="catalog address must be"):
            world.add(address)
    for address in (EXCLUDED_SITE, "https://vk.com/club1", "m.vk.com"):
        with pytest.raises(CatalogError, match="source is excluded by the topic policy"):
            world.add(address)
    world.desk.exclude_site(world.owner, SLUG, "blocked.example.test", niche=True, actor="moderator:test")
    with pytest.raises(CatalogError, match="site is excluded"):
        world.add("https://news.blocked.example.test/")
    assert world.rows() == []

    first, new = world.desk.add_source(world.owner, SLUG, "WWW.Site0.Example.TEST/Auto?x=1#y", actor="moderator:test")
    assert (new, first.url, first.host, first.origin) == (True, "https://site0.example.test/Auto/", "site0.example.test", "owner")
    # A section given without its closing slash is tried as a feed first, the address as given (G-S2 P-7).
    assert (first.state, first.feed_url, first.feed_kind) == ("probing", "https://site0.example.test/Auto?x=1", cat.FEED_KIND_OWNER)
    again, new = world.desk.add_source(world.owner, SLUG, "http://site0.example.test/Auto/", actor="moderator:test")
    assert (new, again.id) == (False, first.id)
    for number in range(1, 10):
        world.add(f"site{number}.example.test")
    with pytest.raises(limits.SearchLimitReached, match="catalog_add, 10 a day for topic housing"):
        world.add("site10.example.test")
    # The next day the topic takes ten more.
    world.later(days=1)
    world.add("site10.example.test")


def test_not_suitable_keeps_a_source_out_of_the_later_builds(world: World) -> None:
    world.turn()
    _ready(world, {0: results_xml({"url": "https://rbc.example.test/realty/1"}, {"url": "https://rbc.example.test/realty/2"})})
    world.turn()
    found = world.by_host("rbc.example.test")
    rejected = world.desk.reject_source(world.owner, SLUG, found.id, actor="moderator:test")
    assert (rejected.state, rejected.next_check_at, rejected.member) == (cat.STATE_REJECTED, None, False)

    in_force(world.service, world.owner, housing_fields(expected_breadth="narrow"))
    offer = world.desk.rebuild_offer(world.owner, SLUG)
    world.desk.request_rebuild(world.owner, SLUG, confirmed_micros=offer.price_micros, actor="moderator:test")
    world.turn()
    again = results_xml({"url": "https://rbc.example.test/realty/1"}, {"url": "https://rbc.example.test/realty/9"})
    _ready(world, {position: again for position in range(40)})
    world.turn()

    assert world.by_host("rbc.example.test").state == cat.STATE_REJECTED
    # Once rejected, it comes back only as the owner's own.
    revived, new = world.desk.add_source(world.owner, SLUG, "https://rbc.example.test/realty/", actor="moderator:test")
    assert (new, revived.id, revived.state, revived.origin) == (True, found.id, cat.STATE_CANDIDATE, "owner")
    with pytest.raises(CatalogError, match="source not found"):
        world.desk.reject_source(world.owner, SLUG, 10_000, actor="moderator:test")


def test_a_site_excluded_from_the_topic_or_the_niche_leaves_the_catalogue_and_comes_back(world: World) -> None:
    _quiet(world)
    in_force(world.service, world.owner, housing_fields(), slug="auto")
    world.add(f"https://{BUILDER}/")
    world.add(f"https://news.{BUILDER}/", slug="auto")

    excluded, left = world.desk.exclude_site(world.owner, SLUG, f"https://www.{BUILDER}/any/page", niche=False, actor="moderator:test")
    assert (excluded.kind, excluded.url, excluded.host, excluded.topic_slug, left) == ("excluded", BUILDER, BUILDER, SLUG, 1)
    assert (world.by_host(BUILDER).state, world.by_host(BUILDER).error) == (cat.STATE_REFUSED, cat.ERROR_SITE_EXCLUDED)
    assert world.by_host(f"news.{BUILDER}", "auto").state == cat.STATE_CANDIDATE
    assert world.desk.excluded_hosts(world.owner, "auto") == frozenset()

    niche, left = world.desk.exclude_site(world.owner, "auto", BUILDER, niche=True, actor="moderator:test")
    assert (niche.topic_slug, left) == ("@niche", 1)
    assert world.desk.excluded_hosts(world.owner, "auto") == frozenset({BUILDER})
    assert world.by_host(f"news.{BUILDER}", "auto").error == cat.ERROR_SITE_EXCLUDED

    # The niche's exclusion lifted: the other topic's source comes back; the topic's own still holds its own.
    restored, back = world.desk.restore_site(world.owner, "auto", niche.id, actor="moderator:test")
    assert (restored.id, back) == (niche.id, 1)
    assert world.by_host(f"news.{BUILDER}", "auto").state == cat.STATE_CANDIDATE
    assert world.by_host(BUILDER).state == cat.STATE_REFUSED
    _restored, back = world.desk.restore_site(world.owner, SLUG, excluded.id, actor="moderator:test")
    assert back == 1 and world.by_host(BUILDER).state == cat.STATE_CANDIDATE
    with pytest.raises(CatalogError, match="excluded site not found"):
        world.desk.restore_site(world.owner, SLUG, excluded.id, actor="moderator:test")


def test_a_rebuild_needs_a_changed_brief_and_its_price_confirmed(world: World) -> None:
    offer = world.desk.rebuild_offer(world.owner, SLUG)
    assert (offer.available, offer.reason) == (False, cat.REBUILD_FIRST_PENDING)
    world.turn()
    assert world.desk.rebuild_offer(world.owner, SLUG).reason == cat.REBUILD_IN_PROGRESS
    _ready(world, {})
    world.turn()
    assert world.desk.rebuild_offer(world.owner, SLUG).reason == cat.REBUILD_UNCHANGED

    # A new version whose sources changed: the model's suggestion gone, a site of the person's added.
    examples = [_source("Застройщик", BUILDER, "primary_company"), _source("Агентство", "agency.example.test", "general_media")]
    in_force(world.service, world.owner, housing_fields(source_examples=examples))
    offer = world.desk.rebuild_offer(world.owner, SLUG)
    # 16 deferred requests by day (30.50 RUB a thousand) and three of Wordstat (20 RUB): 0.548, to the kopeck up.
    assert (offer.available, offer.price_rub) == (True, "0.55")
    with pytest.raises(CatalogError, match="catalog price changed: 0.55 RUB"):
        world.desk.request_rebuild(world.owner, SLUG, confirmed_micros=540_000, actor="moderator:test")

    record = world.desk.request_rebuild(world.owner, SLUG, confirmed_micros=550_000, actor="moderator:test")

    assert (record.build, record.reason, record.search, record.brief_version, record.price_micros) == (2, "rebuild", "due", 2, 550_000)
    hosts = {row.host: row.state for row in world.rows()}
    assert hosts["agency.example.test"] == cat.STATE_CANDIDATE
    assert (hosts[REALTY], hosts[CITY]) == (cat.STATE_SUPERSEDED, cat.STATE_SUPERSEDED)
    # A source the new brief still names keeps its way, and is looked at again now.
    assert hosts[BUILDER] in cat.COUNTED_STATES
    assert (world.by_host(BUILDER).next_check_at, world.by_host(BUILDER).brief_version) == (world.clock().isoformat(), 2)
    sent = len(_operations(world))
    world.turn()
    assert len(_operations(world)) > sent


def test_the_view_tells_the_window_how_the_catalogue_stands(world: World) -> None:
    _quiet(world)
    world.add(BUILDER)
    world.desk.exclude_site(world.owner, SLUG, CITY, niche=True, actor="moderator:test")

    view = world.desk.view(world.owner, SLUG)

    # The owner's addition to a built catalogue is its row's business, not a build (G-S2 P-6).
    assert (view.state, view.allowed, view.official_only, view.brief_version) == (cat.CATALOG_READY, True, False, 1)
    assert [source.host for source in view.sources] == [BUILDER]
    assert [(source.host, source.topic_slug) for source in view.excluded] == [(CITY, "@niche")]
    assert (view.additions_used, view.additions_limit, view.counted) == (1, 10, 1)
    with pytest.raises(CatalogError, match="catalog not found"):
        world.desk.require_topic(world.owner, "elsewhere")
    with pytest.raises(CatalogError, match="topic slug must be"):
        world.desk.require_topic(world.owner, "../x")


# --- the job --------------------------------------------------------------------------------------------


def test_the_job_runs_the_catalogue_after_what_was_paid_for_and_before_the_registers(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Plan §2.4: the runs' cutoffs, claims and batches, the poll of what was paid for, the runs' fetches
    and POL-07 come first; the catalogue is priority 5, before the registers and the retention."""

    job = world.service.discovery_job
    calls: list[str] = []
    steps = (
        "run_cutoffs", "run_submissions", "poll_paid_operations", "run_fetches", "run_v2", "run_catalog",
        "sync_registers", "run_retention",
    )
    for name in steps:
        monkeypatch.setattr(job, name, lambda deadline, name=name: calls.append(name))

    job.run_turn()

    assert calls == list(steps)


def test_one_owners_failure_does_not_stop_the_others(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    _quiet(world)
    other = add_moderator(world.service, "editor.other")
    modes.store_mode(world.service, other, modes.MODE_SHADOW, by="test")
    in_force(world.service, other, housing_fields())
    world.desk._store_record(other, SLUG, world.desk.build_record(world.owner, SLUG), actor="test", expected=None)
    mine = world.add(BUILDER)
    theirs, _new = world.desk.add_source(other, SLUG, CITY, actor="moderator:test")
    real = world.desk.step

    def step(source: CatalogSource, fetcher) -> str:
        if source.account_id == world.owner:
            raise RuntimeError(f"a defect with an address in it: {source.url}")
        return real(source, fetcher)

    monkeypatch.setattr(world.desk, "step", step)

    with pytest.raises(RuntimeError) as failed:
        world.turn()

    assert str(failed.value) == "catalogue: 1 owner(s) failed"
    assert world.fetcher.urls() == [theirs.url]
    assert world.by_host(BUILDER).id == mine.id and world.by_host(BUILDER).state == cat.STATE_CANDIDATE


def test_a_turn_starts_a_fetch_only_while_a_whole_fetch_fits(world: World) -> None:
    _quiet(world)
    for number in range(3):
        world.add(f"site{number}.example.test")

    world.fetcher.seconds = 1.0
    report = world.turn(seconds=world.fetcher.limits.deadline - 0.5)

    assert world.fetcher.calls == [] and report == {}
    # Room for one fetch, which takes a second: the second does not start.
    world.turn(seconds=world.fetcher.limits.deadline + 0.5)
    assert len(world.fetcher.calls) == 1
    # Fetches that take nothing: as many as the turn holds -- the first source's
    # next guess, due at once, and the two others.
    world.fetcher.seconds = 0.0
    world.turn(seconds=world.fetcher.limits.deadline + 0.5)
    assert world.fetcher.urls()[1:] == ["https://site1.example.test/", "https://site2.example.test/", "https://site0.example.test/rss"]


# --- the routes -----------------------------------------------------------------------------------------

PASSWORD = "catalog-routes-pass-01"


def _client(app, sign_in, login: str, password: str) -> TestClient:
    client = TestClient(app)
    sign_in(client, login, password)
    return client


@pytest.fixture()
def desks(settings: Settings, sign_in) -> SimpleNamespace:
    from app.auth_accounts import ROLE_MODERATOR, new_account_id
    from app.auth_passwords import hash_password

    world = _world(settings)
    service = world.service
    accounts = {}
    for login in ("editor.one", "editor.two"):
        account_id = new_account_id()
        service.db.insert_account(
            account_id=account_id, login=login, role=ROLE_MODERATOR, password_hash=hash_password(PASSWORD), email=f"{login}@ainewsdesk.ru"
        )
        modes.store_mode(service, account_id, modes.MODE_SHADOW, by="test")
        accounts[login] = account_id
    in_force(service, accounts["editor.one"], housing_fields())
    app = build_app(settings=service.settings, service=service)
    return SimpleNamespace(
        world=world,
        service=service,
        app=app,
        one=SimpleNamespace(account_id=accounts["editor.one"], client=_client(app, sign_in, "editor.one", PASSWORD)),
        two=SimpleNamespace(account_id=accounts["editor.two"], client=_client(app, sign_in, "editor.two", PASSWORD)),
        admin=_client(app, sign_in, service.settings.moderator_login, service.settings.moderator_password),
        anonymous=TestClient(app),
        token={"X-Moderator-Token": service.settings.moderator_token},
    )


BASE = "/api/moderation/discovery/catalog"


def _events(service: AINewsService, event_type: str) -> list[dict[str, Any]]:
    rows = service.db.conn.execute("SELECT * FROM security_events WHERE event_type = ? ORDER BY id", (event_type,)).fetchall()
    return [{**dict(row), "payload": json.loads(row["payload_json"])} for row in rows]


def test_the_owner_keeps_their_catalogue_through_the_routes(desks: SimpleNamespace) -> None:
    one = desks.one.client

    added = one.post(f"{BASE}/{SLUG}/sources", json={"address": "https://agency.example.test/realty"})
    assert added.status_code == 200, added.text
    body = added.json()
    source_id = body["source"]["id"]
    assert (body["added"], body["source"]["url"], body["source"]["state"]) == (True, "https://agency.example.test/realty/", "probing")
    # Given without its slash, the section's address is its first guess of a feed (G-S2 P-7).
    assert body["source"]["feed"]["url"] == "https://agency.example.test/realty"
    assert body["catalog"]["limits"]["additions"] == {"used": 1, "limit": 10}

    excluded = one.post(f"{BASE}/{SLUG}/excluded", json={"address": "spam.example.test", "scope": "niche"})
    assert excluded.status_code == 200 and excluded.json()["excluded"]["scope"] == "niche"
    rejected = one.post(f"{BASE}/{SLUG}/sources/{source_id}/reject")
    assert rejected.status_code == 200 and rejected.json()["source"]["state"] == "rejected"
    restored = one.delete(f"{BASE}/{SLUG}/excluded/{excluded.json()['excluded']['id']}")
    assert restored.status_code == 200 and restored.json()["catalog"]["excluded"] == []

    view = one.get(f"{BASE}/{SLUG}").json()
    assert (view["mode"], view["catalog"]["state"], view["catalog"]["rebuild"]["reason"]) == ("shadow", "building", "first_build_pending")
    for event, keys in (
        ("catalog_source_added", {"topic", "source", "site", "address"}),
        ("catalog_site_excluded", {"topic", "scope", "excluded", "site", "sources_left"}),
        ("catalog_source_rejected", {"topic", "source", "site", "origin"}),
        ("catalog_site_restored", {"topic", "scope", "excluded", "site", "sources_back"}),
    ):
        [found] = _events(desks.service, event)
        assert set(found["payload"]) == keys and found["target_account_id"] == desks.one.account_id, event

    refused = one.post(f"{BASE}/{SLUG}/sources", json={"address": "https://vk.com/club1"})
    assert (refused.status_code, refused.json()["code"]) == (409, "source_excluded")
    invalid = one.post(f"{BASE}/{SLUG}/sources", json={"address": "http://10.0.0.1/"})
    assert (invalid.status_code, invalid.json()["code"]) == (422, "catalog_address_invalid")
    early = one.post(f"{BASE}/{SLUG}/rebuild", json={"price_rub": "0.55"})
    assert (early.status_code, early.json()["code"]) == (409, "catalog_rebuild_unavailable")


def test_another_owners_catalogue_does_not_exist(desks: SimpleNamespace) -> None:
    """I-D1: a catalogue, a source and an excluded site of another owner are `404 not_found`, never `403`."""

    one, two = desks.one.client, desks.two.client
    source_id = one.post(f"{BASE}/{SLUG}/sources", json={"address": "agency.example.test"}).json()["source"]["id"]
    excluded_id = one.post(f"{BASE}/{SLUG}/excluded", json={"address": "spam.example.test"}).json()["excluded"]["id"]

    for response in (
        two.get(f"{BASE}/{SLUG}"),
        two.get(f"{BASE}/{SLUG}?owner={desks.one.account_id}"),
        two.post(f"{BASE}/{SLUG}/sources", json={"address": "other.example.test"}),
        two.post(f"{BASE}/{SLUG}/sources/{source_id}/reject"),
        two.post(f"{BASE}/{SLUG}/excluded", json={"address": "other.example.test"}),
        two.delete(f"{BASE}/{SLUG}/excluded/{excluded_id}"),
        two.post(f"{BASE}/{SLUG}/rebuild", json={"price_rub": "1.00"}),
    ):
        assert (response.status_code, response.json()["code"]) == (404, "not_found"), response.request.url

    # The same slug in the second owner's own plan is their own catalogue, and the first owner's row is still not theirs.
    in_force(desks.service, desks.two.account_id, housing_fields())
    assert two.get(f"{BASE}/{SLUG}").json()["catalog"]["sources"] == []
    assert two.post(f"{BASE}/{SLUG}/sources/{source_id}/reject").status_code == 404
    assert two.delete(f"{BASE}/{SLUG}/excluded/{excluded_id}").status_code == 404
    assert desks.world.desk.rows(desks.one.account_id, (SLUG,))[0].state == cat.STATE_CANDIDATE

    # The administrator reads the first owner's through `?owner=`.
    seen = desks.admin.get(f"{BASE}/{SLUG}?owner={desks.one.account_id}")
    assert seen.status_code == 200 and [row["id"] for row in seen.json()["catalog"]["sources"]] == [source_id]


def test_the_routes_are_gated_and_closed_with_discovery_disabled(desks: SimpleNamespace, settings: Settings, sign_in) -> None:
    assert desks.anonymous.get(f"{BASE}/{SLUG}").status_code == 401
    assert desks.anonymous.post(f"{BASE}/{SLUG}/sources", json={"address": "agency.example.test"}).status_code == 401
    # The shared operations token reads -- as the administrator, through `?owner=` --
    # and never changes what the service fetches.
    assert desks.anonymous.get(f"{BASE}/{SLUG}?owner={desks.one.account_id}", headers=desks.token).status_code == 200
    for response in (
        desks.anonymous.post(f"{BASE}/{SLUG}/sources", json={"address": "agency.example.test"}, headers=desks.token),
        desks.anonymous.post(f"{BASE}/{SLUG}/rebuild", json={"price_rub": "1.00"}, headers=desks.token),
    ):
        assert response.status_code in (401, 403)

    closed = _world(settings, discovery_enabled=False)
    app = build_app(settings=closed.service.settings, service=closed.service)
    admin = _client(app, sign_in, closed.service.settings.moderator_login, closed.service.settings.moderator_password)
    response = admin.get(f"{BASE}/{SLUG}")
    assert (response.status_code, response.json()["code"]) == (409, "discovery_disabled")


# --- through the fetcher itself ---------------------------------------------------------------------------


def test_through_the_fetcher_robots_txt_comes_first_and_the_page_names_its_feed(world: World) -> None:
    """The real fetcher over the fake network: `robots.txt` of the origin, the page, the feed it names."""

    from tests.discovery import _fetch as fake

    _quiet(world)
    net = fake.Net(fake.Clock())
    net.name(BUILDER, fake.PUBLIC_V4)
    net.serve(
        fake.PUBLIC_V4,
        fake.response(200, b"User-agent: *\nDisallow: /private/\n", headers=[("Content-Type", "text/plain")]),
        fake.response(200, home(feeds=("/rss.xml",)).encode("utf-8")),
        fake.response(200, rss(timedelta(hours=1)).encode("utf-8"), headers=[("Content-Type", "application/rss+xml")]),
        port=443,
    )
    fetcher = fake.fetcher(net, db=world.service.db, search_file=world.service.discovery_store, index=load_index(world.service.db), robots=None)
    source = world.add(BUILDER)

    assert world.desk.step(source, fetcher) == cat.STATE_PROBING
    assert world.desk.step(world.by_host(BUILDER), fetcher) == cat.STATE_ACTIVE

    requests = [connection.request.split("\r\n", 1)[0] for connection in net.connections]
    assert requests == ["GET /robots.txt HTTP/1.1", "GET / HTTP/1.1", "GET /rss.xml HTTP/1.1"]
    assert all("User-Agent: AINewsDeskBot/1.0 (+https://ainewsdesk.ru/bot)" in connection.request for connection in net.connections)
    with world.service.discovery_store.lock:
        kinds = [row[0] for row in world.service.discovery_store.conn.execute("SELECT kind FROM fetch_log ORDER BY id").fetchall()]
    # The addition, then the probes: `robots.txt`, the page, the feed. No page load of a run is journaled.
    assert kinds == ["catalog", "robots", "probe", "feed"]
    assert world.service.db.conn.execute("SELECT COUNT(*) FROM discovery_queries WHERE kind = 'page'").fetchone()[0] == 0
