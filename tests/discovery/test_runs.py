"""The run of a day (step DS-2.9): claimed with its payer, its queries sent before the draft's window, cut into a pool.

What `docs/discovery/stage2/plan.md` asks of step 2.9: a restart in the middle
of a run -- the lease runs out, the run is taken over, nothing is paid for
twice; the cutoff, `ready` or `partial`; a run `ready` without its pool falls
back; one owner's failure leaves the others; the registers, the retention, a
catalogue's build and one owner's fetches do not move another owner's cutoff;
the run's ceiling makes a run of the shadow `partial`, and only of the shadow
(U-14); registers older than 72 hours -- not one fetch (I-D11); the ledger's
payer is the run's (I-D8). Beside them: the topic asked before every step
(I-D4), `site:` out of the draft's window, the short window (U-1), the
weekend, the candidates as the pool keeps them, a claim the money refuses, and
three queries of a plan in a row stopped (`07` §1.2).

Nothing here reaches a network (`tests/conftest.py`): the Search API is the
fake of `tests/discovery/test_search_client.py`, the open web a fetcher from
memory, DeepSeek -- where a test asks it -- the transport of
`tests/discovery/test_planner.py`. Every site and name is invented.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from app.config import Settings
from app.discovery import limits, modes
from app.discovery import runs as rn
from app.discovery.brief import NICHE_SLUG, STATE_ACTIVE, STATE_PENDING
from app.discovery.catalog import CatalogDesk
from app.discovery.extract import Extractor
from app.discovery.fetcher import (
    GATE_TOPIC,
    KIND_FEED,
    KIND_PAGE,
    REASON_REGISTERS_STALE,
    REASON_TOPIC,
    FetchError,
    FetchLimits,
    FetchResult,
    FetchScope,
)
from app.discovery.journal import CHANNEL_FEED, CHANNEL_SEARCH
from app.discovery.planner import QueryPlanner
from app.discovery.policy import decisions as policy_journal
from app.discovery.policy.index import load_index
from app.discovery.policy.source_level import admit_url
from app.discovery.ranking import store_params
from app.discovery.runs import DayRuns
from app.discovery.search_client import SearchClient
from app.discovery.store import LEAD_MAX_CHARS
from app.service import AINewsService
from tests._topic_policy import add_moderator, discovery_service, ledger_rows
from tests.discovery._ranking import Grader, Vectors
from tests.discovery.test_extract import article
from tests.discovery.test_planner import (
    GOOD_QUERIES,
    _registered,
    _source,
    answering,
    housing_fields,
    in_force,
    plan_answer,
    query,
)
from tests.discovery.test_search_client import Clock, FakeApi, _fresh, _registers, operation, results_xml, site, submitted

# Tuesday 2026-10-13 in Moscow (UTC+3); publication at 09:00, the draft three hours before.
TUESDAY = date(2026, 10, 13)
START = datetime(2026, 10, 12, 21, 5)  # 00:05: the claim; the feeds from now on
SITE_AT = datetime(2026, 10, 13, 0, 0)  # 03:00: G - 3 h, the `site:` queries
S = datetime(2026, 10, 13, 2, 0)  # 05:00: G - 60 min, the plan's search
CUTOFF = datetime(2026, 10, 13, 2, 50)  # 05:50: G - 10 min
G = datetime(2026, 10, 13, 3, 0)  # 06:00: the draft's window
SLUG = "housing"
FEED_SITE = "builder.example.test"
FEED_URL = f"https://{FEED_SITE}/rss.xml"
QUIET_SITE = "city-news.example.test"
DOCS = (site(1), site(2), site(3))


# --- the open web, from memory ---------------------------------------------------------------------


def answer(url: str, body: bytes | str = b"", *, status: int = 200, media: str = "text/html") -> FetchResult:
    data = body.encode("utf-8") if isinstance(body, str) else body
    return FetchResult(
        url=url, final_url=url, status=status, headers={}, body=data if 200 <= status < 300 else b"",
        media_type=media, charset="utf-8", redirects=0, elapsed_ms=3,
    )


def page(url: str, *, published: str = "2026-10-13T01:00:00+00:00", title: str = "Новость о рынке жилья") -> FetchResult:
    head = f'<script type="application/ld+json">{{"@type": "NewsArticle", "datePublished": "{published}"}}</script>'
    return answer(url, article(head=head, title=title))


def rss(*ages: timedelta, base: str = f"https://{FEED_SITE}/news/") -> str:
    items = "".join(
        f"<item><title>Застройщик сдал дом {number}</title><link>{base}{number}</link>"
        f"<description>Краткая новость номер {number} о новом доме.</description>"
        f"<pubDate>{(START - age).strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate></item>"
        for number, age in enumerate(ages, start=1)
    )
    return f'<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>Лента</title>{items}</channel></rss>'


class Web:
    """The fetcher of a run from memory: the run's question, the registers and level S first, every request recorded."""

    def __init__(self, service: AINewsService, clock: Clock) -> None:
        self.service = service
        self._clock = clock
        self.limits = FetchLimits()
        self.pages: dict[str, FetchResult | BaseException] = {}
        self.calls: list[tuple[str, str, str | None]] = []
        # How long a fetch takes on the test's clock.
        self.seconds = 0.0

    @property
    def index(self):
        return load_index(self.service.db)

    @property
    def freshness(self):
        return self.service.register_freshness

    def clock(self) -> float:
        return self._clock.monotonic()

    def fetch(self, url: str, *, kind: str, scope: FetchScope, permit, validators=None) -> FetchResult:
        reason = permit()
        if reason:
            raise FetchError(REASON_TOPIC, gate=GATE_TOPIC, refs=(reason,))
        if self.freshness.stale():
            raise FetchError(REASON_REGISTERS_STALE, gate="I-D11")
        decision = admit_url(url, self.index)
        if decision.blocks:
            raise FetchError(decision.reason or "excluded_address", gate="S")
        self.calls.append((url, kind, scope.run_id))
        if self.seconds:
            self._clock.advance(self.seconds)
        served = self.pages.get(url)
        if served is None:
            return answer(url, status=404)
        if isinstance(served, BaseException):
            raise served
        return served


# --- the world: owners in the shadow, a topic allowed, a catalogue ------------------------------


@dataclass
class World:
    service: AINewsService
    owner: str
    admin: str
    api: FakeApi
    clock: Clock
    client: SearchClient
    web: Web
    runs: DayRuns
    planner: QueryPlanner
    catalog: CatalogDesk
    ops: dict[str, bytes] = field(default_factory=dict)
    # The ranking's two models (step DS-3.3): the vectors and the grades, from memory.
    grader: Grader | None = None
    vectors: Vectors | None = None

    def at(self, moment: datetime) -> None:
        assert moment >= self.clock(), "the clock goes forward only"
        self.clock.advance((moment - self.clock()).total_seconds())

    def turn(self, seconds: float = 60.0) -> dict[str, Any]:
        """The run's three steps of a turn, with the poll of what was paid for between them, as the job runs them."""

        deadline = self.clock.monotonic() + seconds
        self.runs.wake()
        report: dict[str, Any] = {"cutoff": self.runs.cutoffs(deadline), "submit": self.runs.submissions(deadline)}
        self.client.wake()
        report["poll"] = self.client.poll_due()
        report["fetch"] = self.runs.fetches(deadline)
        return report

    def run(self, owner: str | None = None) -> rn.DayRun:
        [found] = self.runs.runs_of(owner or self.owner)
        return found

    def operations(self, **where: Any) -> list[dict[str, Any]]:
        rows = [dict(row) for row in self.service.db.conn.execute("SELECT * FROM discovery_operations ORDER BY id").fetchall()]
        return [row for row in rows if all(row[key] == value for key, value in where.items())]

    def finish(self, *documents: dict[str, str]) -> None:
        """Every operation sent so far is done, with these documents."""

        for row in self.operations():
            if row["operation_id"]:
                self.ops[row["operation_id"]] = operation(row["operation_id"], xml=results_xml(*documents))

    def candidates(self, run: rn.DayRun):
        return self.service.discovery_store.candidates(run.run_id, run.account_id)

    def source(self, owner: str, host: str, *, state: str, feed_url: str | None = None) -> None:
        """A source of the topic's catalogue, as its machine leaves it (step 2.8)."""

        stamp = "2026-10-12T00:00:00"
        self.service.db.conn.execute(
            "INSERT INTO owner_sources(account_id, topic_slug, url, host, kind, state, origin, feed_url, feed_kind, "
            "feed_status, added_at, added_by, updated_at) VALUES(?, ?, ?, ?, 'catalog', ?, 'brief', ?, ?, ?, ?, 'test', ?)",
            (owner, SLUG, f"https://{host}/", host, state, feed_url, "path" if feed_url else None, "ok" if feed_url else None, stamp, stamp),
        )
        self.service.db.conn.commit()


def _plan(service: AINewsService, owner: str, *, publish_time: str = "09:00") -> None:
    """The owner's own plan -- the topic every weekday -- and their publication time."""

    editorial = service.editorial_for(owner)
    editorial.update_topic_plan(
        {
            "topics": [{"slug": SLUG, "label_ru": "Рынок жилья", "label_en": "Housing", "keywords": ["ипотека"]}],
            "schedule": {str(weekday): SLUG for weekday in range(5)},
        },
        actor="test",
    )
    editorial.update_publish_time(publish_time, actor="test")


def _owner(service: AINewsService, login: str, *, mode: str = modes.MODE_SHADOW, publish_time: str = "09:00") -> str:
    owner = add_moderator(service, login)
    modes.store_mode(service, owner, mode, by="test")
    _plan(service, owner, publish_time=publish_time)
    in_force(service, owner, housing_fields())
    return owner


def _world(settings: Settings, *, start: datetime = START, planner_transport=None, **overrides: Any) -> World:
    overrides.setdefault("deepseek_api_key", "")
    service = discovery_service(settings, **overrides)
    modes.store_switch(service, True, by="test")
    _fresh(service)
    _registers(service)
    # One run in ten is graded twice by its random id (step DS-3.3): never in these days, unless a test says so.
    store_params(service.db, {"reverse_share": 0}, by="test")
    owner = _owner(service, "editor.runs")
    clock = Clock(start)
    api = FakeApi(service)
    client = SearchClient(
        service, post_bytes=api.post, get_bytes=api.get, clock=clock, monotonic=clock.monotonic, sleep=clock.sleep, freshness=lambda: ()
    )
    service.search_client = client
    planner = QueryPlanner(service, transport=planner_transport, freshness=lambda: ())
    service.query_planner = planner
    web = Web(service, clock)
    catalog = CatalogDesk(
        service, fetcher_factory=lambda: web, planner=planner, search_client=client, clock=clock, monotonic=clock.monotonic
    )
    service.source_catalog = catalog

    def extractor() -> Extractor:
        return Extractor(index=load_index(service.db), db=service.db, store=service.discovery_store, clock=clock.monotonic, now=clock)

    grader = Grader(service)
    vectors = Vectors(service)
    runs = DayRuns(
        service, planner=planner, search_client=client, catalog=catalog, fetcher_factory=lambda: web,
        extractor_factory=extractor, chat=grader.chat(), embeddings=vectors.client(clock), clock=clock,
        monotonic=clock.monotonic,
    )
    service.runs = runs
    world = World(
        service, owner, str(service.admin_account_id), api, clock, client, web, runs, planner, catalog, grader=grader, vectors=vectors
    )
    counter = iter(range(1, 100_000))
    api.answer("async", lambda call: submitted(f"spp{next(counter):013d}"))
    api.answer("operation", lambda call: world.ops.get(call.url.rsplit("/", 1)[1], operation(call.url.rsplit("/", 1)[1], done=False)))
    return world


@pytest.fixture()
def world(settings: Settings) -> World:
    return _world(settings)


def _catalogue(world: World, owner: str | None = None) -> None:
    """A catalogue: a site with a feed the run reads, and a site without one it searches with `site:`."""

    owner = owner or world.owner
    world.source(owner, FEED_SITE, state="active", feed_url=FEED_URL)
    world.source(owner, QUIET_SITE, state="no_feed")
    world.web.pages[FEED_URL] = answer(FEED_URL, rss(timedelta(hours=1), timedelta(hours=5), timedelta(days=4)), media="application/rss+xml")


def _main_db_text(service: AINewsService) -> str:
    rows = service.db.conn.execute("SELECT * FROM discovery_runs").fetchall()
    return json.dumps([dict(row) for row in rows], ensure_ascii=False)


# --- the day ------------------------------------------------------------------------------------------


def test_the_moments_of_a_day_by_the_draft_window() -> None:
    """R-D40, `99` C4 and U-1: claim at 00:05, `site:` at G - 3 h, `S` at G - 60 min (never before 00:05), the cutoff at G - 10."""

    day = rn.day_moments(TUESDAY, time(6, 0), "Europe/Moscow")
    assert day == rn.DayMoments(TUESDAY, START, SITE_AT, S, CUTOFF, G)
    early = rn.day_moments(TUESDAY, time(0, 40), "Europe/Moscow")
    assert early is not None
    # 00:40: `S` is held at 00:05, the cutoff at 00:30 -- 25 minutes, the short window of U-1.
    assert (early.submit_at, early.cutoff_at, early.site_at) == (START, datetime(2026, 10, 12, 21, 30), START)
    # A cutoff at 00:05 or before leaves no run at all.
    assert rn.day_moments(TUESDAY, time(0, 15), "Europe/Moscow") is None


@pytest.mark.parametrize(
    ("mix", "batches", "notes", "feeds"),
    [
        ("both", {"search": "due", "site": "due"}, [], True),
        ("search_on_shortfall", {"search": "none", "site": "due"}, [rn.CODE_SHORTFALL_ROUND], True),
        ("feeds", {"search": "none", "site": "none"}, [rn.CODE_FEEDS_ONLY], True),
        ("search", {"search": "due", "site": "due"}, [], False),
    ],
)
def test_the_mix_of_the_brief_chooses_the_channels(world: World, mix: str, batches: dict, notes: list, feeds: bool) -> None:
    """R-D20, `99` §1: `feeds` -- no search; `search` -- no feed; `both` -- everything; `search_on_shortfall` --
    the feeds and `site:`, the plan's search being the shortfall round of a graded pool (wave 3)."""

    basis = SimpleNamespace(brief={"channel_mix": mix, "freshness_hours": 48})
    params, planned, noted = world.runs._plan_of_day(basis, rn.day_moments(TUESDAY, time(6, 0), "Europe/Moscow"))
    assert (planned, noted, params["feeds"], params["freshness_hours"]) == (batches, notes, feeds, 48)


def test_a_day_of_a_run_from_its_claim_to_its_pool(world: World) -> None:
    """The run on the fixtures, no network (gate G-S2): claimed with the platform paying for the shadow, its feeds read,
    `site:` at G - 3 h, the plan at `S`, the results and pages collected, the pool cut at G - 10 and handed out."""

    _catalogue(world)
    for number in (1, 2, 3):
        world.web.pages[site(number)["url"]] = page(site(number)["url"])

    world.turn()
    run = world.run()
    assert (run.state, run.mode, run.payer, run.post_date, run.topic_slug, run.brief_version) == (
        "collecting", "shadow", world.admin, "2026-10-13", SLUG, 1,
    )
    assert (run.submit_at, run.cutoff_at, run.generate_at, run.site_at) == (S, CUTOFF, G, SITE_AT)
    assert (run.batch("search"), run.batch("site")) == ("due", "due")
    # The feed, read from the claim on: its entries of the last 72 hours, the older one left out, their pages fetched.
    assert world.web.calls[0] == (FEED_URL, KIND_FEED, run.run_id)
    feed = [entry for entry in world.candidates(run) if entry.channel == CHANNEL_FEED]
    assert sorted(entry.url for entry in feed) == [f"https://{FEED_SITE}/news/1", f"https://{FEED_SITE}/news/2"]
    assert sorted(world.web.calls[1:]) == [(entry.url, KIND_PAGE, run.run_id) for entry in sorted(feed, key=lambda entry: entry.url)]
    assert world.api.sent("async") == []

    world.at(SITE_AT)
    world.turn()
    sites = [call.body["query"]["queryText"] for call in world.api.sent("async")]
    assert sites and all(text.startswith(f"site:{QUIET_SITE}") for text in sites)
    assert world.run().batch("site") == "sent"

    world.at(S)
    world.turn()
    plain = [call.body["query"]["queryText"] for call in world.api.sent("async")][len(sites):]
    assert len(plain) == 12 and not any(text.startswith("site:") for text in plain)
    assert world.run().batch("search") == "sent"

    world.finish(*DOCS)
    world.at(S + timedelta(minutes=6))
    world.turn()
    world.turn()
    assert {row["state"] for row in world.operations()} == {"closed"}

    world.at(CUTOFF)
    report = world.turn()
    assert report["cutoff"] == {"ready": 1}
    run = world.run()
    assert run.state == "ready" and run.reason is None
    pool = world.runs.pool_for(world.owner, "2026-10-13", SLUG)
    assert pool is not None and [entry.rank for entry in pool] == list(range(1, len(pool) + 1))
    assert {entry.url for entry in pool} >= {document["url"] for document in DOCS}
    # Ranked (step DS-3.3): the issue first, in its slots, then what ranks under it; every row has its story and score.
    issue = [entry for entry in pool if entry.features["pool"] == "issue"]
    assert issue and pool[: len(issue)] == issue
    assert [entry.features["slot"] for entry in issue] == list(range(1, len(issue) + 1))
    assert all(entry.story_id and entry.score is not None for entry in pool)
    assert {entry.channel for entry in pool if entry.text_status == "text"} == {CHANNEL_SEARCH}
    # I-D5: the shadow's run made no draft and touched no surface; the tick does not read the pool yet (step 3.6b).
    for table in ("post_drafts", "surface_publications", "news_raw", "news_normalized"):
        assert world.service.db.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table


def test_the_candidates_keep_a_lead_a_date_and_a_text_and_the_main_database_none_of_it(world: World) -> None:
    """R-D29 and I-D7: a lead of 600 characters at most, the date and its source, the channel in the journal's words,
    the kept text by its reference; the story and the score of the cutoff's ranking. The run's row keeps codes and numbers."""

    _catalogue(world)
    world.web.pages[site(1)["url"]] = page(site(1)["url"])
    world.at(S)
    world.turn()
    world.finish(site(1), site(2))
    world.at(S + timedelta(minutes=6))
    world.turn()
    world.turn()
    world.at(CUTOFF)
    world.turn()

    run = world.run()
    entries = {entry.url: entry for entry in world.candidates(run)}
    fetched = entries[site(1)["url"]]
    assert (fetched.channel, fetched.text_status, fetched.date_source, fetched.published_at) == (
        CHANNEL_SEARCH, "text", "markup", "2026-10-13T01:00:00",
    )
    assert fetched.lead and len(fetched.lead) <= LEAD_MAX_CHARS
    reference = rn.text_ref_of(fetched)
    assert reference is not None
    kept = world.service.discovery_store.read_text(reference.url_sha256, reference.fetched_on, text_sha256=reference.text_sha256)
    assert kept and len(kept) >= 500
    # The story and the score are the cutoff's ranking's (step DS-3.3).
    assert fetched.story_id and fetched.score is not None
    # The page of the second result answered 404: its title and snippet stay.
    missing = entries[site(2)["url"]]
    assert (missing.text_status, missing.lead) == ("no_text", "Пассаж о ипотеке в Казани Второй пассаж")
    feed = [entry for entry in entries.values() if entry.channel == CHANNEL_FEED]
    assert feed and {entry.date_source for entry in feed} == {"feed"}
    assert all(entry.lead is None or len(entry.lead) <= LEAD_MAX_CHARS for entry in entries.values())
    # Nothing of a page, a query or the brief in the main database (I-D7, I-D12).
    stored = _main_db_text(world.service)
    for text in (site(1)["url"], "news-1.example.ru", FEED_SITE, QUIET_SITE, "ипотек", "Казан"):
        assert text not in stored


def test_the_search_mix_reads_no_feed_and_searches_every_site_of_its_catalogue(world: World) -> None:
    """R-D20: `search` -- the administrator's explicit mix -- polls no feed; a site the run does not read by its feed
    is one a `site:` query names, the catalogue's with a feed among them."""

    world.service.db.conn.execute("UPDATE topic_briefs SET brief_json = json_set(brief_json, '$.channel_mix', 'search')")
    world.service.db.conn.commit()
    _catalogue(world)

    world.turn()
    assert world.web.calls == [] and world.run().params["feeds"] is False
    world.at(SITE_AT)
    world.turn()

    sent = sorted(call.body["query"]["queryText"].split()[0] for call in world.api.sent("async"))
    assert sent == [f"site:{FEED_SITE}", f"site:{QUIET_SITE}"]
    assert world.web.calls == []


def test_site_queries_go_out_of_the_drafts_window_and_the_plan_at_s(world: World) -> None:
    _catalogue(world)
    world.at(SITE_AT - timedelta(minutes=1))
    world.turn()
    assert world.api.sent("async") == []
    world.at(SITE_AT)
    world.turn()
    sent = len(world.api.sent("async"))
    assert sent and world.run().batch("search") == "due"
    world.at(S - timedelta(minutes=1))
    world.turn()
    assert len(world.api.sent("async")) == sent
    world.at(S)
    world.turn()
    assert len(world.api.sent("async")) == sent + 12


# --- the cutoff ----------------------------------------------------------------------------------------


def test_the_cutoff_cuts_what_is_ready_and_leaves_the_rest_late(world: World) -> None:
    """Plan §2.1: at G - 10 the pool is made of what is there; the operations not done are `late`, polled until
    done and closed unread; the run is `partial`, the reason in its row."""

    world.at(S)
    world.turn()
    [first, *rest] = [row["operation_id"] for row in world.operations()]
    world.ops[first] = operation(first, xml=results_xml(site(1)))
    world.at(S + timedelta(minutes=6))
    world.turn()

    world.at(CUTOFF)
    report = world.turn()

    assert report["cutoff"] == {"partial": 1}
    run = world.run()
    assert (run.state, run.reason) == ("partial", rn.CODE_LATE_OPERATIONS)
    assert run.counters["late"] == len(rest)
    assert {row["state"] for row in world.operations() if row["operation_id"] in rest} == {"late"}
    # Done later: closed, never read into the pool.
    for operation_id in rest:
        world.ops[operation_id] = operation(operation_id, xml=results_xml(site(9)))
    world.at(CUTOFF + timedelta(minutes=5))
    world.turn()
    assert {row["state"] for row in world.operations() if row["operation_id"] in rest} == {"closed"}
    assert site(9)["url"] not in {entry.url for entry in world.candidates(run)}
    pool = world.runs.pool_for(world.owner, "2026-10-13", SLUG)
    assert pool is not None and site(1)["url"] in {entry.url for entry in pool}


def test_a_ready_run_without_its_pool_falls_back(world: World) -> None:
    """ADR-D03 items 4-5: the main database says `ready`, the search file lost the pool -- the day goes by its fallback."""

    world.at(S)
    world.turn()
    world.finish(site(1))
    world.at(S + timedelta(minutes=6))
    world.turn()
    world.turn()
    world.at(CUTOFF)
    world.turn()
    run = world.run()
    assert run.state == "ready" and world.runs.pool_for(world.owner, "2026-10-13", SLUG)

    store = world.service.discovery_store
    with store.lock:
        store.conn.execute("DELETE FROM candidates")
        store.conn.commit()

    assert world.runs.run(run.run_id).state == "ready"
    assert world.runs.pool_for(world.owner, "2026-10-13", SLUG) is None
    # No run of the day at all is no pool either.
    assert world.runs.pool_for(world.owner, "2026-10-14", SLUG) is None


def test_off_pauses_a_run_and_its_return_resumes_it(world: World) -> None:
    """Plan §2.4: an owner whose effective mode is `off` gets no new paid step and no fetch; back before the cutoff,
    the run goes on."""

    _catalogue(world)
    world.turn()
    fetched = len(world.web.calls)
    modes.store_mode(world.service, world.owner, modes.MODE_OFF, by="test")
    world.at(SITE_AT)
    world.turn()
    assert world.api.sent("async") == [] and len(world.web.calls) == fetched
    assert world.run().batch("site") == "due"

    modes.store_mode(world.service, world.owner, modes.MODE_SHADOW, by="test")
    world.at(SITE_AT + timedelta(minutes=1))
    world.turn()
    assert world.run().batch("site") == "sent" and world.api.sent("async")


def test_the_payer_of_a_run_is_the_one_of_its_claim(settings: Settings) -> None:
    """ADR-D02 item 4: a mode changed in the middle of a run does not move its bill -- the next run's payer changes."""

    world = _world(settings, discovery_live_enabled=True)
    world.turn()
    modes.store_mode(world.service, world.owner, modes.MODE_LIVE, by="test")
    world.at(S)

    world.turn()

    run = world.run()
    assert (run.mode, run.payer) == ("shadow", world.admin)
    lines = [line for line in ledger_rows(world.service) if line["owner_kind"] == "discovery_run"]
    assert lines and {line["account_id"] for line in lines} == {world.admin}


def test_a_run_whose_owner_is_off_at_its_cutoff_fails(world: World) -> None:
    world.turn()
    modes.store_mode(world.service, world.owner, modes.MODE_OFF, by="test")
    world.at(CUTOFF)

    world.turn()

    run = world.run()
    assert (run.state, run.reason) == ("failed", rn.CODE_DISCOVERY_OFF)
    assert world.runs.pool_for(world.owner, "2026-10-13", SLUG) is None


# --- a restart ----------------------------------------------------------------------------------------


def _restart(world: World) -> DayRuns:
    """A new process over the same databases: a client and runs that hold nothing in memory."""

    world.client = SearchClient(
        world.service, post_bytes=world.api.post, get_bytes=world.api.get, clock=world.clock,
        monotonic=world.clock.monotonic, sleep=world.clock.sleep, freshness=lambda: (),
    )
    world.service.search_client = world.client
    runs = DayRuns(
        world.service, planner=world.planner, search_client=world.client, catalog=world.catalog,
        fetcher_factory=lambda: world.web, extractor_factory=world.runs._extractor_factory,
        chat=world.grader.chat() if world.grader else None,
        embeddings=world.vectors.client(world.clock) if world.vectors else None,
        clock=world.clock, monotonic=world.clock.monotonic,
    )
    world.runs = runs
    world.service.runs = runs
    return runs


def test_a_restart_in_the_middle_of_a_run_waits_for_its_lease_and_pays_for_nothing_twice(world: World) -> None:
    """The process stopped while the plan's batch was on its way out: the run is `submitting`, its batch `sending`,
    three requests left -- one with its id, two without. The next process waits for the lease, takes the batch as
    sent -- nothing of it leaves again (I-D9) --, polls the operation it has and cuts the run."""

    world.at(SITE_AT)
    world.turn()
    sent = len(world.api.sent("async"))
    assert sent and world.run().batch("site") == "sent"
    world.at(S)
    original = world.runs._send

    def stops(run, name, now, report):
        # The batch is marked; the requests leave; the process dies before the batch's end.
        world.runs._set_batch(run, name, rn.BATCH_SENDING, now, state=rn.STATE_SUBMITTING)
        world.runs._sending.add(run.run_id)
        stamp = now.isoformat()
        for operation_id in ("spp0000000000777", None, None):
            world.service.db.conn.execute(
                "INSERT INTO discovery_operations(operation_id, purpose, run_id, account_id, payer_account_id, topic_slug, "
                "brief_version, policy_version, state, created_at, submitted_at, next_poll_at, updated_at) "
                "VALUES(?, 'run', ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)",
                (
                    operation_id, run.run_id, run.account_id, run.payer, SLUG, run.policy_version,
                    "submitted" if operation_id else "submitting", stamp, stamp if operation_id else None,
                    (now + timedelta(minutes=5)).isoformat() if operation_id else None, stamp,
                ),
            )
        world.service.db.conn.commit()
        raise SystemExit("the process is gone")

    world.runs._send = stops
    with pytest.raises(SystemExit):
        world.turn()
    world.runs._send = original
    assert world.run().state == "submitting"

    runs = _restart(world)
    world.turn()
    # The lease of the process that stopped still holds: nothing of the run is touched.
    assert world.run().state == "submitting" and len(world.api.sent("async")) == sent

    world.at(S + rn.LEASE + timedelta(seconds=1))
    world.finish(site(1))
    world.turn()
    world.turn()
    run = world.run()
    assert (run.state, run.batch("search")) == ("collecting", "sent")
    assert rn.CODE_RECOVERED in run.codes()
    # Not one request of the batch was sent again; the two without an id are unknown.
    assert len(world.api.sent("async")) == sent
    assert Counter(row["state"] for row in world.operations()) == {"closed": sent + 1, "unknown": 2}
    assert site(1)["url"] in {entry.url for entry in world.candidates(run)}

    world.at(CUTOFF)
    world.turn()
    run = runs.run(run.run_id)
    assert (run.state, run.reason) == ("partial", rn.CODE_LOST_OPERATIONS)


def test_a_lease_held_by_this_process_is_renewed_and_another_is_waited_for(world: World) -> None:
    world.turn()
    run = world.run()
    assert run.lease_until == (START + rn.LEASE).isoformat()
    world.at(START + timedelta(minutes=2))
    world.turn()
    assert world.run().lease_until == (START + timedelta(minutes=2) + rn.LEASE).isoformat()

    # Another process took it over meanwhile: the row names its lease, not ours.
    theirs = (world.clock() + rn.LEASE + timedelta(seconds=30)).isoformat()
    world.service.db.conn.execute("UPDATE discovery_runs SET lease_until = ? WHERE run_id = ?", (theirs, run.run_id))
    world.service.db.conn.commit()
    world.at(world.clock() + timedelta(minutes=1))
    world.turn()
    assert world.runs._held == {} and world.run().lease_until == theirs


# --- isolation and the turn ---------------------------------------------------------------------------


def test_one_owners_failure_does_not_stop_the_others(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    other = _owner(world.service, "editor.other")
    world.turn()
    real = world.planner.plan

    def plan(owner, *args, **kwargs):
        if owner == world.owner:
            raise RuntimeError(f"a defect with an address in it: https://{FEED_SITE}/secret")
        return real(owner, *args, **kwargs)

    monkeypatch.setattr(world.planner, "plan", plan)
    world.at(S)
    with pytest.raises(RuntimeError) as failed:
        world.runs.submissions(world.clock.monotonic() + 60)

    assert str(failed.value) == "runs: 1 owner(s) failed to claim or send"
    assert world.run(other).batch("search") == "sent"
    # The defect came before a request of the batch: nothing left, so the batch is due again
    # (G-S2 F-3) -- five minutes later, while U-1 leaves room.
    assert world.run().batch("search") == "due"
    assert world.run().counters["batch_codes"]["search"] == "search_defect"
    assert {row["account_id"] for row in world.operations()} == {other}

    def cut(run, now):
        if run.account_id == world.owner:
            raise RuntimeError("a defect")
        return real_cut(run, now)

    real_cut = world.runs._cut
    monkeypatch.setattr(world.runs, "_cut", cut)
    world.at(CUTOFF)
    with pytest.raises(RuntimeError, match=r"^runs: 1 cutoff\(s\) failed$"):
        world.runs.cutoffs(world.clock.monotonic() + 60)
    assert world.run(other).state == "partial" and world.run().state == "collecting"


def test_other_work_does_not_move_another_owners_cutoff(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """Risk R15, ADR-D01: in the turn where owner B's cutoff comes, owner A's fetches, A's catalogue being built,
    the registers and the retention -- each slow -- come after it; B is cut at its moment."""

    from app.discovery import registries
    from app.discovery import retention as retention_module
    from app.discovery.job import DiscoveryJob
    from tests.test_discovery_job import _Registers

    world = _world(settings, policy_sync_enabled=True)
    service = world.service
    late = _owner(service, "editor.late", publish_time="08:00")
    _catalogue(world)
    for number in range(1, 30):
        world.web.pages[f"https://{FEED_SITE}/news/{number}"] = page(f"https://{FEED_SITE}/news/{number}")
    world.web.pages[FEED_URL] = answer(FEED_URL, rss(*(timedelta(minutes=number) for number in range(1, 30))), media="application/rss+xml")
    world.turn()
    cutoff_b = CUTOFF - timedelta(hours=1)
    assert world.run(late).cutoff_at == cutoff_b
    events: list[str] = []

    def slow(name: str, seconds: float, call):
        def wrapped(*args, **kwargs):
            events.append(name)
            world.clock.advance(seconds)
            return call(*args, **kwargs)

        return wrapped

    real_cut = world.runs._cut

    def cut(run, now):
        events.append(f"cut:{'B' if run.account_id == late else 'A'}")
        return real_cut(run, now)

    monkeypatch.setattr(world.runs, "_cut", cut)
    monkeypatch.setattr(world.web, "fetch", slow("fetch:A", 4.0, world.web.fetch))
    monkeypatch.setattr(world.catalog, "run_due", slow("catalog", 6.0, world.catalog.run_due))
    monkeypatch.setattr(registries, "fetch_register", slow("register", 6.0, _Registers(service, [])))
    monkeypatch.setattr(retention_module, "run_retention", slow("retention", 6.0, retention_module.run_retention))
    job = DiscoveryJob(service, sources=registries.SOURCES, clock=world.clock, monotonic=world.clock.monotonic)

    world.at(cutoff_b - timedelta(seconds=40))
    job.run_turn()
    assert "cut:B" not in events and "fetch:A" in events
    world.at(cutoff_b)
    events.clear()
    job.run_turn()

    assert events[0] == "cut:B"
    run = world.run(late)
    assert run.state in ("ready", "partial")
    with service.db.lock:
        finished = service.db.conn.execute("SELECT finished_at FROM discovery_runs WHERE run_id = ?", (run.run_id,)).fetchone()[0]
    assert finished == cutoff_b.isoformat()
    assert world.run().state == "collecting"


def test_an_idle_turn_reads_no_database(world: World) -> None:
    """With no run active and nobody in v2, a turn of the runs does not wait for `db.lock` (`app/discovery/job.py`)."""

    modes.store_mode(world.service, world.owner, modes.MODE_OFF, by="test")
    runs = DayRuns(world.service, clock=world.clock, monotonic=world.clock.monotonic)
    assert not runs._open()
    deadline = world.clock.monotonic() + 30
    assert (runs.cutoffs(deadline), runs.submissions(deadline), runs.fetches(deadline)) == ({}, {}, {})


def test_no_runs_on_saturday_and_sunday(world: World) -> None:
    saturday = START + timedelta(days=4)
    world.at(saturday)
    world.turn()
    world.at(saturday + timedelta(days=1))
    world.turn()
    assert world.runs.runs_of(world.owner) == []
    assert world.runs.day_of(world.owner, saturday + timedelta(hours=5)) is None


def test_a_short_window_goes_by_the_feeds_alone(settings: Settings) -> None:
    """U-1: from the plan's submission to the cutoff less than 30 minutes -- no deferred search; the trace says why."""

    world = _world(settings)
    world.service.editorial_for(world.owner).update_publish_time("03:40", actor="test")
    _catalogue(world)

    world.turn()

    run = world.run()
    assert (run.batch("search"), run.batch("site")) == ("none", "none")
    assert rn.CODE_EARLY_WINDOW in run.codes()
    world.at(run.cutoff_at - timedelta(minutes=1))
    world.turn()
    assert world.api.sent("async") == []
    world.at(run.cutoff_at)
    world.turn()
    assert world.run().state == "ready"


def test_a_claim_the_money_refuses_writes_no_row_and_waits(world: World) -> None:
    """U-2: without a dollar rate the platform pays for nothing -- the claim of a shadow run is refused and asked again later."""

    world.service.db.conn.execute("DELETE FROM runtime_settings WHERE key = 'budget_fx_usd_rub'")
    world.service.db.conn.commit()

    report = world.turn()

    assert report["submit"] == {"claim_refused": 1}
    assert world.runs.runs_of(world.owner) == []
    world.service.db.write_runtime_setting("budget_fx_usd_rub", "90", updated_by="test")
    world.at(START + timedelta(minutes=5))
    world.turn()
    assert world.runs.runs_of(world.owner) == []
    world.at(START + rn.CLAIM_RETRY)
    world.turn()
    assert [run.state for run in world.runs.runs_of(world.owner)] == ["collecting"]


# --- I-D4 and I-D11 ------------------------------------------------------------------------------------


def test_a_topic_no_longer_allowed_ends_its_run_and_asks_nothing_more(world: World) -> None:
    """I-D4: a new version of the brief in force -- the run of the old one fails at its next step, its operations
    not done are closed unread when done, nothing more is fetched or sent for it; the new version has a run of its own."""

    _catalogue(world)
    world.at(S)
    world.turn()
    first = world.run()
    fetched = len(world.web.calls)
    in_force(world.service, world.owner, housing_fields())

    world.at(S + timedelta(minutes=1))
    world.turn()

    old, new = world.runs.runs_of(world.owner)
    assert (old.run_id, old.state, old.reason) == (first.run_id, "failed", rn.CODE_BRIEF_CHANGED)
    assert (new.brief_version, new.state) == (2, "collecting")
    assert {row["state"] for row in world.operations(run_id=first.run_id)} == {"late"}
    assert [call for call in world.web.calls[fetched:] if call[2] == first.run_id] == []
    world.finish(site(1))
    world.at(S + timedelta(minutes=8))
    world.turn()
    rows = world.operations(run_id=first.run_id)
    assert {(row["state"], row["reason"]) for row in rows} == {("closed", "topic_not_allowed")}
    assert site(1)["url"] not in {entry.url for entry in world.candidates(first)}


NICHE_FEED_SITE = "region-gov.example.test"
NICHE_QUIET_SITE = "region-news.example.test"


def test_a_niche_that_may_not_go_out_feeds_no_topic_of_its_owner(world: World) -> None:
    """I-D4 for the niche's sources (G-S2, finding P-4): a topic's run reads its catalogue and the niche's, and
    asked only of its topic; a niche stopped by POL-07 or held for the administrator kept feeding every topic.
    Its feed is not polled, its sites are not named in `site:`, and a niche stopped mid-pass gets no request."""

    in_force(world.service, world.owner, housing_fields(), slug=NICHE_SLUG, level="niche")
    niche_feed = f"https://{NICHE_FEED_SITE}/rss"
    stamp = "2026-10-12T00:00:00"
    for host, state, feed in ((NICHE_FEED_SITE, "active", niche_feed), (NICHE_QUIET_SITE, "no_feed", None)):
        world.service.db.conn.execute(
            "INSERT INTO owner_sources(account_id, topic_slug, url, host, kind, state, origin, feed_url, feed_kind, "
            "feed_status, added_at, added_by, updated_at) VALUES(?, ?, ?, ?, 'catalog', ?, 'brief', ?, ?, ?, ?, 'test', ?)",
            (world.owner, NICHE_SLUG, f"https://{host}/", host, state, feed, "path" if feed else None, "ok" if feed else None, stamp, stamp),
        )
    world.service.db.conn.commit()
    world.web.pages[niche_feed] = answer(niche_feed, rss(timedelta(hours=1), base=f"https://{NICHE_FEED_SITE}/news/"), media="application/rss+xml")

    # Allowed: the run reads the niche's feed and would name its quiet site.
    world.turn()
    run = world.run()
    assert niche_feed in [url for url, _kind, _run in world.web.calls]
    assert NICHE_QUIET_SITE in (world.runs._site_domains(run) or [])
    assert world.runs._niche_permit(run)() is None

    for state in ("stopped", "pending_approval"):
        with world.service.db.lock:
            world.service.db.conn.execute(
                "UPDATE topic_briefs SET state = ? WHERE account_id = ? AND topic_slug = ?", (state, world.owner, NICHE_SLUG)
            )
            world.service.db.conn.commit()
        assert world.service.briefs.query_basis(world.owner, NICHE_SLUG) is None
        hosts = {source.host for source in world.catalog.members(world.owner, SLUG)}
        assert NICHE_FEED_SITE not in hosts and NICHE_QUIET_SITE not in hosts
        assert NICHE_QUIET_SITE not in (world.runs._site_domains(run) or [])
        # Asked before every request: a niche stopped while its feed is read gets none.
        assert world.runs._niche_permit(run)() == "topic_not_allowed"
    # The topic's own work goes on: its run is not failed by the niche.
    world.at(START + rn.FEED_POLL_EVERY + timedelta(minutes=1))
    polled = [url for url, _kind, _run in world.web.calls].count(niche_feed)
    world.turn()
    assert [url for url, _kind, _run in world.web.calls].count(niche_feed) == polled
    assert world.run().state == "collecting"


def test_official_sources_only_leaves_the_officials_pages_alone(world: World) -> None:
    """`07` §1.4, condition `official_sources_only` of level S: what the search finds elsewhere is dropped before its
    page is loaded; a site of the brief's official sources, its subdomains included, stays."""

    fields = housing_fields(
        source_examples=[
            _source("Министерство", "ministry.example.test", "primary_official"),
            _source("Застройщик", FEED_SITE, "primary_company"),
        ]
    )
    in_force(world.service, world.owner, fields, verdict="pending_approval", tier="restricted", conditions=("official_sources_only",), approved=True)
    official = {"url": "https://www.ministry.example.test/news/7"}
    world.web.pages[official["url"]] = page(official["url"])
    world.at(S)
    world.turn()
    sent = [call.body["query"]["queryText"] for call in world.api.sent("async")]
    assert [text for text in sent if text.startswith("site:")] == ["site:ministry.example.test"]

    world.finish(site(1), official)
    world.at(S + timedelta(minutes=6))
    world.turn()

    run = world.run()
    assert [entry.url for entry in world.candidates(run)] == [official["url"]]
    assert {url for url, _kind, _run in world.web.calls} == {official["url"]}


def test_registers_older_than_72_hours_mean_no_fetch_and_no_search(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """I-D11: not a page, not a feed, not a search -- the run waits, and is `partial` at its cutoff."""

    _catalogue(world)
    world.web.pages[site(1)["url"]] = page(site(1)["url"])
    monkeypatch.setattr(world.service.register_freshness, "stale", lambda now=None: ("extremist_orgs",))

    world.turn()
    world.at(S)
    world.turn()

    assert world.web.calls == [] and world.api.sent() == []
    run = world.run()
    assert run.batch("search") == "skipped" and rn.CODE_REGISTERS_STALE in run.codes()
    world.at(CUTOFF)
    world.turn()
    run = world.run()
    assert (run.state, run.reason) == ("partial", rn.CODE_REGISTERS_STALE)


# --- money -------------------------------------------------------------------------------------------


def test_the_runs_ceiling_makes_a_shadow_run_partial_and_not_a_live_one(settings: Settings) -> None:
    """U-14 and R-D26: with a ceiling of nothing, the shadow's batch does not leave and its run is `partial`;
    a run in `live` is bounded by its owner's month alone, and sends its batch."""

    world = _world(settings, discovery_live_enabled=True)
    limits.store_limits(world.service.db, {"run_cap_rub": "0"}, by="test")
    live = _owner(world.service, "editor.live", mode=modes.MODE_LIVE)
    world.at(S)

    world.turn()

    shadow, alive = world.run(), world.run(live)
    assert (shadow.mode, shadow.payer, alive.mode, alive.payer) == ("shadow", world.admin, "live", live)
    assert (shadow.batch("search"), shadow.counters["batch_codes"]["search"]) == ("skipped", limits.CAP_RUN)
    assert alive.batch("search") == "sent"
    assert {row["account_id"] for row in world.operations()} == {live}
    world.at(CUTOFF)
    world.turn()
    assert (world.run().state, world.run().reason) == ("partial", limits.CAP_RUN)


def test_every_ledger_row_of_a_run_bills_its_payer(settings: Settings) -> None:
    """I-D8: the plan's model call and the run's searches bill the payer the run was claimed with -- the platform
    in the shadow, the owner in `live` -- under the run. Every row priced."""

    world = _world(settings, deepseek_api_key="test-deepseek-key-0000", discovery_live_enabled=True, planner_transport=answering(plan_answer(*GOOD_QUERIES)))
    live = _owner(world.service, "editor.live", mode=modes.MODE_LIVE)
    world.at(S)

    world.turn()

    by_run = {run.run_id: run.payer for owner in (world.owner, live) for run in world.runs.runs_of(owner)}
    lines = [line for line in ledger_rows(world.service) if line["owner_kind"] == "discovery_run"]
    assert {line["kind"] for line in lines} == {"query_plan", "search_submit"}
    assert lines and all(line["account_id"] == by_run[line["owner_id"]] for line in lines)
    assert {line["account_id"] for line in lines} == {world.admin, live}
    assert all(line["cost_micros"] is not None for line in ledger_rows(world.service))


# --- `07` §1.2: three queries of a plan in a row stopped -----------------------------------------------

STOPPED = ("скачать книгу вымышленного союза", "скачать статьи вымышленного союза", "скачать обращение вымышленного союза")


def test_three_queries_in_a_row_stopped_send_the_topic_to_the_administrator(settings: Settings) -> None:
    """The plan's gates stop three queries one after another: the version goes back to «на одобрении», the run
    fails without a request, the journal and the administrator's queue have it; their approval stands."""

    answer_ = plan_answer(*(query(text) for text in STOPPED), *GOOD_QUERIES)
    world = _world(settings, deepseek_api_key="test-deepseek-key-0000", planner_transport=answering(answer_))
    _registered(world.service)
    world.at(S)

    world.turn()

    run = world.run()
    assert (run.state, run.reason) == ("failed", "held_for_review")
    assert world.api.sent("async") == []
    version = world.service.briefs.version(world.owner, SLUG, 1)
    assert version.state == STATE_PENDING
    assert [row.version for row in world.service.briefs.awaiting_decision()] == [1]
    [held] = [row for row in policy_journal.journal_rows(world.service.db, account_id=world.owner) if row["kind"] == "query_review"]
    assert (held["outcome"], held["trigger"], held["brief_version"]) == ("held_for_review", "query_gates", 1)
    blocked = world.service.db.conn.execute("SELECT query_text FROM discovery_queries WHERE outcome = 'blocked'").fetchall()
    assert [row[0] for row in blocked][:3] == list(STOPPED)

    world.service.briefs.decide(world.owner, SLUG, 1, decision="approve", actor="admin:test")
    assert world.service.briefs.version(world.owner, SLUG, 1).state == STATE_ACTIVE
    plan = world.planner.plan(world.owner, SLUG, actor="test", payer=world.admin, budget=False)
    assert plan.blocked_in_a_row == 3 and len(plan.queries) == 12
