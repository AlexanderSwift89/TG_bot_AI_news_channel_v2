"""A feed speaks for its own site alone (G-S2, findings I-7 and I-8).

An entry's `<link>` may name any host, and what a feed says of it -- its
title, its «full text» -- is the feed's word, not the page's. The red team
showed what that word could do: a moderator's own site («Добавить свой»), or
any third-party feed a catalogue reads, could list another owner's article
under a title of the federal list and so delete it from that owner's ready
pool, its text and the address in the log -- `drop_material` acts on every
run of every owner (I-7).

Now only an entry of the feed's own site (`same_site`) acts beyond the feed;
an entry of another site that gate Q8 refuses is dropped from this feed and
nothing else, and the page says what it is itself when it is fetched.

The same word put a reputable site's name under the feed's text (I-8): an
aggregator's entry linking to a bank's press page carried «Банк объявил о
приостановке выплат…» in `content:encoded`, kept as the page's full text --
status `text`, the lead cut from it, no page fetched. Now a full text is kept
for an entry of the feed's own site alone; another site's entry keeps its
summary, and the run fetches its page.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

from app.config import Settings
from app.discovery import catalog as cat
from app.discovery import modes
from app.discovery import registries as reg
from app.discovery.extract import STATUS_TEXT
from app.discovery.feeds import MAX_MATERIALS, POLL_FETCHED, FeedPoller, FeedSubscription, parse_feed
from app.discovery.fetcher import FetchScope
from app.discovery.policy import registers as register_store
from app.discovery.policy.index import EMPTY_INDEX, ENTITY_TITLE, same_site
from app.discovery.policy.material_level import MaterialGate
from app.discovery.runs import TEXT_PENDING, DayRuns
from app.discovery.store import PoolEntry, commit_pool, read_pool, url_digest
from tests._topic_policy import add_moderator
from tests.discovery import _fetch as fake
from tests.discovery import test_catalog as tc
from tests.discovery._fetch import PUBLIC_V4, Clock, Net, allow, response
from tests.discovery.test_feeds import _index
from tests.discovery.test_planner import housing_fields, in_force

TITLE = "Вымышленная книга о примерах"
ATTACKER = "attacker.example.test"
VICTIM = "https://victim-news.example.test/2026/10/13/mortgage-rates"
TEXT = " ".join(f"Предложение {number} статьи о ставках по ипотеке." for number in range(60))


def _federal_title(service) -> None:
    entry = reg.RegisterEntry(
        entry_ref="42", entity_kind=ENTITY_TITLE, names=(f"Книга «{TITLE}»", *reg.quoted(f"Книга «{TITLE}»")), addresses=(), mark_kind=None
    )
    moment = tc.NOW - timedelta(hours=3)
    snapshot = reg.RegisterSnapshot("extremist_materials", "https://source.example/materials", (entry,), 1, "0" * 64)
    register_store.apply_snapshot(service.db, snapshot, started_at=moment, finished_at=moment)


def _ready_pool(service, owner: str) -> None:
    """Owner A's run of the day, cut at G - 10 into a pool with the victim's article in it, its text kept."""

    with service.db.lock:
        service.db.conn.execute(
            "INSERT INTO discovery_runs(run_id, account_id, payer_account_id, mode, post_date, topic_slug, brief_version, "
            "policy_version, state, created_at, updated_at) VALUES('run-a', ?, ?, 'shadow', '2026-10-13', 'housing', 1, 1, "
            "'collecting', ?, ?)",
            (owner, service.admin_account_id, tc.NOW.isoformat(), tc.NOW.isoformat()),
        )
        service.db.conn.commit()
    store = service.discovery_store
    store.put_text(url_digest(VICTIM), TEXT, fetched_at=tc.NOW)
    store.log_fetch(kind="page", url_sha256=url_digest(VICTIM), url=VICTIM, outcome="fetched", account_id=owner, run_id="run-a", now=tc.NOW)
    entries = [
        PoolEntry(candidate_id="victim", url=VICTIM, host="victim-news.example.test", channel="search", lead=TEXT[:500], rank=1, text_status="text"),
        PoolEntry(candidate_id="other", url="https://other.example.test/a", host="other.example.test", channel="search", lead="Другая новость.", rank=2),
    ]
    commit_pool(service.db, store, run_id="run-a", account_id=owner, entries=entries, state="ready", now=tc.NOW)


def _rss(*items: tuple[str, str]) -> str:
    published = (tc.NOW - timedelta(hours=1)).strftime("%a, %d %b %Y %H:%M:%S +0000")
    body = "".join(f"<item><title>{title}</title><link>{link}</link><pubDate>{published}</pubDate></item>" for title, link in items)
    return f'<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>Блог</title>{body}</channel></rss>'


def test_another_owners_feed_takes_nothing_from_my_ready_pool(settings: Settings) -> None:
    world = tc._world(settings)
    service, store = world.service, world.service.discovery_store
    tc._quiet(world)
    _federal_title(service)
    _ready_pool(service, world.owner)

    # Owner B -- another client -- adds their own site; its feed lists A's article under a title of the federal list.
    attacker = add_moderator(service, login="editor.attacker")
    modes.store_mode(service, attacker, modes.MODE_SHADOW, by="test")
    in_force(service, attacker, housing_fields())
    feed = _rss((TITLE, VICTIM), ("Обычная запись", f"https://{ATTACKER}/post/1"))
    world.fetcher.serve(f"https://{ATTACKER}/", tc.answer(f"https://{ATTACKER}/", tc.home(feeds=("/rss",))))
    world.fetcher.serve(f"https://{ATTACKER}/rss", tc.answer(f"https://{ATTACKER}/rss", feed, media=tc.RSS_TYPE))
    source, _new = world.desk.add_source(attacker, tc.SLUG, ATTACKER, actor="moderator:editor.attacker")

    # The catalogue's own look at B's site: the page, then the feed it announces.
    assert world.desk.step(source, world.fetcher) == cat.STATE_PROBING
    [probing] = [row for row in world.desk.rows(attacker, (tc.SLUG,)) if row.host == ATTACKER]
    assert world.desk.step(probing, world.fetcher) == cat.STATE_ACTIVE

    # Owner A's ready pool keeps the article, its text and its address in the log.
    pool = read_pool(service.db, store, run_id="run-a", account_id=world.owner)
    assert [entry.url for entry in pool or []] == [VICTIM, "https://other.example.test/a"]
    assert store.read_text(url_digest(VICTIM), tc.NOW.date().isoformat()) == TEXT
    with store.lock:
        assert store.conn.execute("SELECT url FROM fetch_log WHERE url_sha256 = ?", (url_digest(VICTIM),)).fetchone()[0] == VICTIM


def test_a_feeds_own_material_still_goes_everywhere_at_once() -> None:
    """`07` §5.3 for an entry of the feed's own site: its address goes from the whole file -- at most
    `MAX_MATERIALS` addresses a parse; another site's entry under the same title is only dropped here."""

    index = _index(None, TITLE)
    own = [(TITLE, f"https://{ATTACKER}/books/{number}") for number in range(MAX_MATERIALS + 5)]
    body = _rss(*own, (TITLE, VICTIM), ("Обычная запись", f"https://{ATTACKER}/post/1")).encode("utf-8")

    parsed = parse_feed(body, base_url=f"https://{ATTACKER}/rss", index=index, gate=MaterialGate(index), now=tc.NOW)

    assert [entry.entry.url for entry in parsed.entries] == [f"https://{ATTACKER}/post/1"]
    assert parsed.dropped == MAX_MATERIALS + 6
    assert len(parsed.materials) == MAX_MATERIALS
    assert url_digest(VICTIM) not in parsed.materials
    assert set(parsed.materials) <= {url_digest(url) for _title, url in own}


def test_one_site_is_its_host_its_subdomains_and_the_site_a_subdomain_serves() -> None:
    assert same_site("news.example.test", "news.example.test")
    assert same_site("rssexport.example.test", "example.test") and same_site("example.test", "m.example.test")
    assert not same_site("attacker.example.test", "victim.example.test")
    assert not same_site("example.test", None) and not same_site(None, None)
    # Two sites under one public suffix, two blogs of one platform, a blog and its platform: not one site.
    assert not same_site("gazeta.msk.ru", "msk.ru") and not same_site("one.msk.ru", "two.msk.ru")
    assert not same_site("author.blogspot.com", "blogspot.com") and not same_site("author.livejournal.com", "livejournal.com")
    feed = _rss(("Запись", "https://example.test/news/1"), ("Чужая", "https://other.test/news/2")).encode("utf-8")
    parsed = parse_feed(feed, base_url="https://rssexport.example.test/news.rss", index=EMPTY_INDEX, gate=MaterialGate(EMPTY_INDEX), now=tc.NOW)
    assert {item.entry.url: item.entry.own for item in parsed.entries} == {
        "https://example.test/news/1": True,
        "https://other.test/news/2": False,
    }


# --- I-8: a feed's «full text» of another site's page -----------------------------------------------

SPOOF_NOW = datetime(2026, 10, 12, 9, 0, 0)
AGGREGATOR_FEED = "http://attacker.example/rss.xml"
BANK = "http://victim-bank.example/press/2026/10/12/statement"
GENUINE = " ".join(f"Подлинное предложение {n} пресс-релиза банка о ставках." for n in range(20))
FABRICATED = " ".join(f"Банк объявил о приостановке выплат по вкладам, предложение {n}." for n in range(20))
OWN = "http://attacker.example/2026/10/12/own-story"
OWN_TEXT = " ".join(f"Собственное предложение {n} агрегатора о новостях дня." for n in range(20))
SPOOF_FEED = f"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel><title>Агрегатор новостей</title><link>http://attacker.example/</link>
  <item>
    <title>Заявление банка</title>
    <link>{BANK}</link>
    <pubDate>Mon, 12 Oct 2026 08:30:00 +0300</pubDate>
    <description>Краткая сводка агрегатора о заявлении банка.</description>
    <content:encoded><![CDATA[<p>{FABRICATED}</p>]]></content:encoded>
  </item>
  <item>
    <title>Своя новость</title>
    <link>{OWN}</link>
    <pubDate>Mon, 12 Oct 2026 08:00:00 +0300</pubDate>
    <content:encoded><![CDATA[<p>{OWN_TEXT}</p>]]></content:encoded>
  </item>
</channel></rss>
"""


class _Moment:
    def __call__(self) -> datetime:
        return SPOOF_NOW


def test_a_feed_keeps_no_text_under_another_sites_address_and_the_run_fetches_that_page() -> None:
    net = Net(Clock())
    net.name("attacker.example", PUBLIC_V4)
    net.serve(PUBLIC_V4, response(200, SPOOF_FEED.encode("utf-8"), headers=[("Content-Type", "application/rss+xml; charset=utf-8")]))
    store = fake.store()
    # Owner A's run fetched the bank's real page this morning: its text is kept, A's candidate refers to it.
    genuine = store.put_text(url_digest(BANK), GENUINE, fetched_at=SPOOF_NOW.replace(hour=7))

    poller = FeedPoller(fake.fetcher(net, search_file=store, index=EMPTY_INDEX), store=store, now=_Moment())
    scope = FetchScope(account_id="owner-b", purpose="run", channel="feed", topic_slug="finance", brief_version=1, run_id="run-b")
    [poll] = poller.poll([FeedSubscription(url=AGGREGATOR_FEED, scope=scope, permit=allow)], until=net.clock() + 60)

    assert poll.status == POLL_FETCHED
    entries = {entry.url: entry for entry in poll.entries}
    # The bank's entry: no text of the feed under the bank's address, the genuine one untouched.
    assert entries[BANK].own is False and entries[BANK].text is None
    assert store.read_text(url_digest(BANK), genuine.fetched_on) == GENUINE
    with store.lock:
        kept = [row[0] for row in store.conn.execute("SELECT text_sha256 FROM texts WHERE url_sha256 = ?", (url_digest(BANK),))]
    assert kept == [genuine.text_sha256]
    # The feed's own story keeps its full text.
    assert entries[OWN].own is True and entries[OWN].text is not None
    assert store.read_text(entries[OWN].text.url_sha256, entries[OWN].text.fetched_on, text_sha256=entries[OWN].text.text_sha256) == OWN_TEXT

    # A run takes the bank's entry as a page to fetch, the feed's summary its lead until then.
    runs = SimpleNamespace(service=SimpleNamespace(discovery_store=store))
    candidate = DayRuns._from_feed(runs, entries[BANK], 0, 0, SPOOF_NOW)
    assert candidate is not None
    assert (candidate.host, candidate.text_status) == ("victim-bank.example", TEXT_PENDING)
    assert "text" not in candidate.features and "приостановке выплат" not in (candidate.lead or "")
    own = DayRuns._from_feed(runs, entries[OWN], 0, 1, SPOOF_NOW)
    assert own is not None and own.text_status == STATUS_TEXT

    # An entry cached before the fix -- a text of another site, no mark of its own -- is not trusted either.
    forged = replace(entries[BANK], text=entries[OWN].text, own=False)
    taken = DayRuns._from_feed(runs, forged, 0, 2, SPOOF_NOW)
    assert taken is not None and taken.text_status == TEXT_PENDING and "text" not in taken.features
