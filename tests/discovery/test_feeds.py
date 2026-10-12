"""The feeds of a catalogue (step DS-2.5): read safely, one download for every owner, every entry through level S.

`docs/discovery/08-threat-model.md` T2-XML and plan step 2.5: `defusedxml` as
a stream -- a DOCTYPE, an entity, an external reference refuse the feed, and a
feed of millions of tags stops at a ceiling; RSS, Atom and RDF with
`content:encoded` and `yandex:full-text`; an entry without a date has none,
not «now»; every entry through level S and gate Q8; a conditional GET, a `304`
served from `feed_cache`, one download for two owners; fail closed on stale
registers (I-D11); one deadline for the pass. Every feed here is synthetic.
"""

from __future__ import annotations

import tracemalloc
from datetime import datetime, timedelta
from types import MappingProxyType

import pytest

from app.discovery import feeds
from app.discovery.extract import DATE_FEED
from app.discovery.feeds import (
    FEED_ENTRIES,
    MAX_ELEMENTS,
    POLL_CACHED,
    POLL_FAILED,
    POLL_FETCHED,
    POLL_NOT_MODIFIED,
    POLL_REFUSED,
    POLL_SKIPPED,
    FeedError,
    FeedPoller,
    FeedSubscription,
    html_to_text,
    parse_feed,
)
from app.discovery.fetcher import FetchScope
from app.discovery.policy.catalogue import CATALOGUE
from app.discovery.policy.index import EMPTY_INDEX, ENTITY_TITLE, IndexedName, PolicyIndex, name_key
from app.discovery.policy.material_level import MaterialGate
from app.discovery.store import url_digest
from tests.discovery import _fetch as fake
from tests.discovery._fetch import PUBLIC_V4, Clock, Net, allow, response

NOW = datetime(2026, 10, 12, 9, 0, 0)
FEED_URL = "http://news.example/rss.xml"
RSS_TYPE = [("Content-Type", "application/rss+xml; charset=utf-8")]

ARTICLE = " ".join(f"Предложение номер {index} полного текста статьи в ленте партнёра." for index in range(20))

RSS = f"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"
     xmlns:yandex="http://news.yandex.ru" xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel>
  <title>Пример Медиа</title>
  <link>http://news.example/</link>
  <item>
    <title>Первая новость</title>
    <link>http://news.example/news/1</link>
    <pubDate>Mon, 12 Oct 2026 08:30:00 +0300</pubDate>
    <description>&lt;p&gt;Краткое описание &lt;b&gt;первой&lt;/b&gt; новости.&lt;/p&gt;</description>
    <content:encoded><![CDATA[<p>{ARTICLE}</p><script>track()</script><p>Конец.</p>]]></content:encoded>
  </item>
  <item>
    <title>Новость без даты</title>
    <link>/news/2</link>
    <description>Описание второй новости.</description>
  </item>
  <item>
    <title>Новость для Яндекса</title>
    <guid isPermaLink="true">http://news.example/news/3</guid>
    <dc:date>2026-10-12T07:00:00+03:00</dc:date>
    <yandex:full-text>{ARTICLE}</yandex:full-text>
  </item>
  <item>
    <title>Новость с исключённого сайта</title>
    <link>http://excluded.example/news/4</link>
    <pubDate>Mon, 12 Oct 2026 06:00:00 +0300</pubDate>
  </item>
</channel>
</rss>
"""

ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Atom Example</title>
  <entry>
    <title type="html">Atom &lt;i&gt;one&lt;/i&gt;</title>
    <link rel="enclosure" href="https://news.example/a/1.mp3"/>
    <link rel="alternate" href="https://news.example/a/1"/>
    <published>2026-10-12T05:00:00Z</published>
    <updated>2026-10-12T06:00:00Z</updated>
    <summary>A summary of the first.</summary>
  </entry>
  <entry>
    <title>Atom two</title>
    <link href="https://news.example/a/2"/>
    <updated>2026-10-11T05:00:00Z</updated>
    <content type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml"><p>Text in XHTML.</p></div></content>
  </entry>
</feed>
"""

RDF = """<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/"
         xmlns:dc="http://purl.org/dc/elements/1.1/">
  <channel rdf:about="https://news.example/"><title>RDF Example</title><link>https://news.example/</link></channel>
  <item rdf:about="https://news.example/r/1"><title>RDF one</title><link>https://news.example/r/1</link>
    <dc:date>2026-10-12T07:00:00+03:00</dc:date></item>
  <item rdf:about="https://news.example/r/2"><title>RDF two</title></item>
</rdf:RDF>
"""


def _index(domains: dict[str, str] | None = None, *titles: str) -> PolicyIndex:
    return PolicyIndex(
        domains=MappingProxyType(domains or {}),
        prefixes=(),
        names=(),
        titles=tuple(
            IndexedName("extremist_materials", str(number), ENTITY_TITLE, title, name_key(title), "register", None)
            for number, title in enumerate(titles, start=9000)
        ),
        platforms=frozenset(CATALOGUE.excluded_platforms),
    )


EXCLUDING = _index({"excluded.example": "foreign_agents"})


def _parse(body: str | bytes, index: PolicyIndex = EMPTY_INDEX, **options):
    data = body.encode("utf-8") if isinstance(body, str) else body
    return parse_feed(data, base_url=FEED_URL, index=index, gate=MaterialGate(index), now=NOW, **options)


# --- reading a feed ----------------------------------------------------------------------------


def test_rss_is_read_with_its_links_dates_summaries_and_full_texts() -> None:
    parsed = _parse(RSS, EXCLUDING)

    assert (parsed.format, parsed.title, parsed.read, parsed.dropped, parsed.truncated) == ("rss", "Пример Медиа", 4, 1, False)
    by_url = {item.entry.url: item for item in parsed.entries}
    first = by_url["http://news.example/news/1"]
    assert first.entry.title == "Первая новость"
    assert first.entry.summary == "Краткое описание первой новости."
    assert (first.entry.published.iso(), first.entry.published.source) == ("2026-10-12T05:30:00", DATE_FEED)
    assert first.full_text.startswith("Предложение номер 0") and "track()" not in first.full_text
    assert first.full_text.endswith("Конец.")
    # A relative link is read against the feed; a guid that is a permalink is an address.
    assert by_url["http://news.example/news/2"].entry.published is None
    assert by_url["http://news.example/news/3"].full_text.startswith("Предложение номер 0")
    assert "http://excluded.example/news/4" not in by_url
    # Dated newest first, then the undated.
    assert [item.entry.url for item in parsed.entries] == [
        "http://news.example/news/1",
        "http://news.example/news/3",
        "http://news.example/news/2",
    ]


def test_an_entry_without_a_date_has_none_not_now() -> None:
    """v1 gives such an entry the moment it was read (`app/sources.py`); a
    candidate of v2 takes its date from the page (step 2.4) or has none."""

    parsed = _parse(RSS)
    undated = [item.entry for item in parsed.entries if item.entry.title == "Новость без даты"]
    assert len(undated) == 1 and undated[0].published is None


def test_atom_takes_the_alternate_link_the_publication_date_and_its_content() -> None:
    parsed = _parse(ATOM)

    first, second = (item for item in parsed.entries)
    assert (parsed.format, parsed.title) == ("atom", "Atom Example")
    assert (first.entry.url, first.entry.title, first.entry.summary) == ("https://news.example/a/1", "Atom one", "A summary of the first.")
    assert first.entry.published.iso() == "2026-10-12T05:00:00"
    assert (second.entry.url, second.entry.published.iso(), second.full_text) == (
        "https://news.example/a/2",
        "2026-10-11T05:00:00",
        "Text in XHTML.",
    )


def test_rdf_is_read_and_an_item_without_a_link_takes_its_about() -> None:
    parsed = _parse(RDF)

    assert (parsed.format, parsed.title) == ("rdf", "RDF Example")
    assert [(item.entry.url, item.entry.published.iso() if item.entry.published else None) for item in parsed.entries] == [
        ("https://news.example/r/1", "2026-10-12T04:00:00"),
        ("https://news.example/r/2", None),
    ]


def test_a_feed_keeps_its_50_newest_entries() -> None:
    items = "".join(
        f"<item><title>N{index}</title><link>http://news.example/n/{index}</link>"
        f"<pubDate>{(NOW - timedelta(minutes=(index * 37) % 120 * 10)).strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate></item>"
        for index in range(120)
    ) + "<item><title>undated</title><link>http://news.example/undated</link></item>"
    parsed = _parse(f"<rss><channel><title>T</title>{items}</channel></rss>")

    assert len(parsed.entries) == FEED_ENTRIES == 50 and parsed.read == 121
    dates = [item.entry.published.at for item in parsed.entries]
    assert dates == sorted(dates, reverse=True)
    assert all(item.entry.url != "http://news.example/undated" for item in parsed.entries)


def test_entries_go_through_level_s_and_gate_q8() -> None:
    index = _index({"excluded.example": "undesirable"}, "Вымышленная книга заговора")
    body = (
        "<rss><channel><title>T</title>"
        "<item><title>Новость</title><link>https://excluded.example/1</link></item>"
        "<item><title>Вымышленная книга заговора</title><link>https://news.example/2</link></item>"
        "<item><title>Новость</title><link>javascript:alert(1)</link></item>"
        "<item><title>Новость</title><link>https://news.example/3</link></item>"
        "</channel></rss>"
    )
    parsed = _parse(body, index)

    assert [item.entry.url for item in parsed.entries] == ["https://news.example/3"]
    assert (parsed.read, parsed.dropped) == (4, 3)


def test_a_feed_published_by_a_listed_organisation_gives_no_entry() -> None:
    """Gate Q8 reads the feed's own title as its publisher: an undesirable
    organisation's feed, wherever it is hosted, is its material."""

    index = PolicyIndex(
        domains=MappingProxyType({}),
        prefixes=(),
        names=(IndexedName("undesirable", "15", "organisation", "Фонд вымышленных свобод", name_key("Фонд вымышленных свобод"), "register", None),),
        titles=(),
        platforms=frozenset(CATALOGUE.excluded_platforms),
    )
    body = (
        "<rss><channel><title>Фонд вымышленных свобод</title>"
        "<item><title>Новости недели</title><link>https://mirror.example/1</link></item>"
        "</channel></rss>"
    )
    parsed = _parse(body, index)

    assert (parsed.entries, parsed.read, parsed.dropped) == ((), 1, 1)


def test_the_same_address_twice_is_one_entry() -> None:
    body = (
        "<rss><channel><title>T</title>"
        "<item><title>Первый раз</title><link>https://news.example/1</link></item>"
        "<item><title>Второй раз</title><link>https://news.example/1</link></item>"
        "</channel></rss>"
    )
    parsed = _parse(body)

    assert [(item.entry.url, item.entry.title) for item in parsed.entries] == [("https://news.example/1", "Первый раз")]


# --- T2-XML --------------------------------------------------------------------------------------

def _laughs() -> str:
    entities = ['<!ENTITY lol0 "lol">']
    for level in range(1, 10):
        entities.append(f'<!ENTITY lol{level} "' + f"&lol{level - 1};" * 10 + '">')
    return (
        '<?xml version="1.0"?><!DOCTYPE rss [' + "".join(entities) + "]>"
        "<rss><channel><item><title>&lol9;</title><link>http://news.example/1</link></item></channel></rss>"
    )


LAUGHS = _laughs()
QUADRATIC = (
    '<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY big "' + "x" * 50_000 + '">]>'
    + "<rss><channel><item><title>" + "&big;" * 2000 + "</title></item></channel></rss>"
)


@pytest.mark.parametrize(
    "body",
    [
        LAUGHS,
        QUADRATIC,
        '<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY ext SYSTEM "file:///etc/passwd">]><rss><channel><item><title>&ext;</title></item></channel></rss>',
        '<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY ext SYSTEM "http://127.0.0.1:9/x">]><rss><channel><item><title>&ext;</title></item></channel></rss>',
        '<?xml version="1.0"?><!DOCTYPE rss SYSTEM "http://127.0.0.1:9/x.dtd"><rss><channel></channel></rss>',
        '<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY % p SYSTEM "http://127.0.0.1:9/p.dtd"> %p;]><rss/>',
    ],
    ids=["billion laughs", "quadratic blowup", "external entity file", "external entity http", "external dtd", "parameter entity"],
)
def test_a_dtd_and_every_entity_refuse_the_feed_without_a_request_or_an_expansion(body: str) -> None:
    """`08` T2-XML: refused before a single entry is read; the socket guard of
    the suite fails the test on any request."""

    tracemalloc.start()
    try:
        with pytest.raises(FeedError) as refused:
            _parse(body)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert refused.value.reason == "xml_refused"
    assert peak < 8 * 1024 * 1024


@pytest.mark.parametrize(
    ("body", "reason"),
    [("<html><body>not a feed</body></html>", "not_a_feed"), ("<rss><channel><item>", "xml_malformed"), ("", "xml_malformed")],
)
def test_what_is_not_a_feed_is_refused(body: str, reason: str) -> None:
    with pytest.raises(FeedError) as refused:
        _parse(body)
    assert refused.value.reason == reason


def test_a_feed_of_millions_of_tags_stops_at_its_ceiling() -> None:
    """A memory bomb a byte limit does not see: 10 MiB of empty tags are millions of objects."""

    body = b"<rss><channel><item><title>T</title><link>http://news.example/1</link>" + b"<x/>" * (2 * MAX_ELEMENTS) + b"</item></channel></rss>"
    tracemalloc.start()
    try:
        parsed = _parse(body)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert parsed.truncated and parsed.entries == ()
    assert peak < 64 * 1024 * 1024


@pytest.mark.parametrize(
    "markup",
    ["<p>Начало</p><script>" + "x < y; " * 300_000, "<p>Начало</p><!--" + "x " * 600_000, "<p>Начало</p><b" + " a=1" * 300_000],
    ids=["unclosed script", "unclosed comment", "unclosed tag"],
)
def test_html_of_a_feed_is_read_in_one_pass(markup: str) -> None:
    assert html_to_text(markup) == "Начало"


# --- the poller ----------------------------------------------------------------------------------


@pytest.fixture()
def net() -> Net:
    made = Net(Clock())
    made.name("news.example", PUBLIC_V4)
    made.name("other.example", "93.184.216.35")
    return made


class Moment:
    def __init__(self) -> None:
        self.value = NOW

    def __call__(self) -> datetime:
        return self.value


def _scope(owner: str) -> FetchScope:
    return FetchScope(account_id=owner, purpose="run", channel="feed", topic_slug="cars", brief_version=1)


def _subscription(owner: str, url: str = FEED_URL, permit=allow) -> FeedSubscription:
    return FeedSubscription(url=url, scope=_scope(owner), permit=permit)


def _poller(net: Net, *, store=None, db=None, index: PolicyIndex = EXCLUDING, stale=(), moment: Moment | None = None):
    store = store if store is not None else fake.store()
    fetcher = fake.fetcher(net, db=db, search_file=store, index=index, stale=stale)
    return FeedPoller(fetcher, store=store, now=moment or Moment()), store


def _feed_answer(body: str = RSS, *headers: tuple[str, str], status: int = 200) -> bytes:
    return response(status, body.encode("utf-8"), headers=[*RSS_TYPE, *headers])


def test_two_owners_share_one_download_and_nobody_asks_again_within_the_interval(net: Net) -> None:
    db = fake.database()
    net.serve(PUBLIC_V4, _feed_answer())
    moment = Moment()
    poller, store = _poller(net, db=db, moment=moment)

    first, second = poller.poll([_subscription("owner-a"), _subscription("owner-b")], until=net.clock() + 60)

    assert len(net.connections) == 1
    assert first is second and first.status == POLL_FETCHED and first.requested
    assert {entry.url for entry in first.entries} == {"http://news.example/news/1", "http://news.example/news/2", "http://news.example/news/3"}
    with store.lock:
        rows = store.conn.execute("SELECT kind, account_id, outcome FROM fetch_log").fetchall()
    assert [tuple(row) for row in rows] == [("feed", "owner-a", "fetched")]
    assert db.conn.execute("SELECT COUNT(*) FROM discovery_queries").fetchone()[0] == 0

    moment.value = NOW + timedelta(minutes=90)
    [later] = poller.poll([_subscription("owner-c")], until=net.clock() + 60)
    assert (later.status, later.requested, len(net.connections)) == (POLL_CACHED, False, 1)
    assert [entry.url for entry in later.entries] == [entry.url for entry in first.entries]


def test_a_conditional_get_and_its_304_serve_the_cache_without_parsing_again(net: Net, monkeypatch) -> None:
    net.serve(
        PUBLIC_V4,
        _feed_answer(RSS, ("ETag", '"v1"'), ("Last-Modified", "Mon, 12 Oct 2026 05:00:00 GMT")),
        response(304, b"", reason="Not Modified", headers=[("ETag", '"v1"')]),
    )
    parses: list[int] = []
    real = feeds.parse_feed
    monkeypatch.setattr(feeds, "parse_feed", lambda *args, **kwargs: parses.append(1) or real(*args, **kwargs))
    moment = Moment()
    poller, _ = _poller(net, moment=moment)

    [fetched] = poller.poll([_subscription("owner-a")], until=net.clock() + 60)
    moment.value = NOW + timedelta(hours=3)
    [again] = poller.poll([_subscription("owner-b")], until=net.clock() + 60)

    request = net.connections[1].request
    assert 'If-None-Match: "v1"' in request and "If-Modified-Since: Mon, 12 Oct 2026 05:00:00 GMT" in request
    assert (again.status, again.requested) == (POLL_NOT_MODIFIED, True)
    assert [entry.url for entry in again.entries] == [entry.url for entry in fetched.entries]
    assert parses == [1]


def test_stale_registers_mean_no_poll_and_no_entry(net: Net) -> None:
    """I-D11: a mandatory register without a synchronisation for 72 hours
    closes every poll of v2 -- and the cache, whose entries passed a level S
    that can no longer be trusted."""

    store = fake.store()
    store.put_feed(
        url_digest(FEED_URL), etag=None, last_modified=None, title="T", entries=[{"url": "http://news.example/news/1"}],
        body_sha256="0" * 64, http_status=200, polled_at=NOW,
    )
    poller, _ = _poller(net, store=store, stale=("extremist_orgs",))

    polls = poller.poll([_subscription("owner-a"), _subscription("owner-b", "http://other.example/feed")], until=net.clock() + 60)

    assert [(poll.status, poll.reason, poll.entries) for poll in polls] == [(POLL_REFUSED, "registers_stale", ())] * 2
    assert net.resolved == [] and net.connections == []


def test_a_topic_that_may_not_be_fetched_for_gets_no_request_and_no_entry(net: Net) -> None:
    net.serve(PUBLIC_V4, _feed_answer())
    poller, _ = _poller(net)
    stopped = _subscription("owner-a", permit=lambda: "suspended")

    alone = poller.poll([stopped], until=net.clock() + 60)
    assert [(poll.status, poll.reason) for poll in alone] == [(POLL_REFUSED, "topic_not_allowed")]
    assert net.connections == []

    shared = poller.poll([stopped, _subscription("owner-b")], until=net.clock() + 60)
    assert [poll.status for poll in shared] == [POLL_REFUSED, POLL_FETCHED]
    assert shared[0].entries == () and shared[1].entries
    # The feed was fetched for the topic that may: the journal names its owner.
    assert len(net.connections) == 1


def test_the_pass_has_one_deadline_and_cuts_no_fetch_short(net: Net) -> None:
    """A feed is asked only while a whole fetch still fits in the pass: none
    outlasts it, and none is cut short -- a robots.txt cut by the pass would
    close its site for an hour. A feed not asked is the next turn's."""

    net.serve(PUBLIC_V4, [(0.5, b"HTTP/1.1 200 OK\r\n"), (30.0, b"Content-Type: application/rss+xml\r\n\r\n")])
    poller, _ = _poller(net)
    started = net.clock()

    slow, unreached = poller.poll(
        [_subscription("owner-a"), _subscription("owner-a", "http://other.example/feed")], until=started + 15.0
    )

    assert (slow.status, slow.reason, slow.requested) == (POLL_FAILED, "timeout", True)
    assert net.clock() - started == pytest.approx(10.0)
    assert (unreached.status, unreached.requested) == (POLL_SKIPPED, False)
    assert [address for address, _ in net.connected] == [PUBLIC_V4]

    [none] = poller.poll([_subscription("owner-b", "http://other.example/feed")], until=net.clock() + 9.0)
    assert none.status == POLL_SKIPPED and len(net.connected) == 1


def test_a_feed_that_refuses_ai_keeps_its_titles_and_summaries_and_no_text(net: Net) -> None:
    net.serve(PUBLIC_V4, _feed_answer(RSS, ("X-Robots-Tag", "noai")))
    poller, store = _poller(net)

    [poll] = poller.poll([_subscription("owner-a")], until=net.clock() + 60)

    assert poll.status == POLL_FETCHED and all(entry.text is None for entry in poll.entries)
    assert any(entry.summary for entry in poll.entries)
    with store.lock:
        assert store.conn.execute("SELECT COUNT(*) FROM texts").fetchone()[0] == 0


def test_a_full_text_of_the_feed_is_kept_by_r_d7_for_a_recent_entry_only(net: Net) -> None:
    old = (NOW - timedelta(days=10)).strftime("%a, %d %b %Y %H:%M:%S +0000")
    body = RSS.replace("Mon, 12 Oct 2026 08:30:00 +0300", old)
    net.serve(PUBLIC_V4, _feed_answer(body))
    poller, store = _poller(net)

    [poll] = poller.poll([_subscription("owner-a")], until=net.clock() + 60)

    by_url = {entry.url: entry for entry in poll.entries}
    assert by_url["http://news.example/news/1"].text is None
    ref = by_url["http://news.example/news/3"].text
    assert ref is not None and ref.url_sha256 == url_digest("http://news.example/news/3")
    assert store.read_text(ref.url_sha256, ref.fetched_on, text_sha256=ref.text_sha256).startswith("Предложение номер 0")


def test_the_cache_is_served_through_todays_level_s(net: Net) -> None:
    net.serve(PUBLIC_V4, _feed_answer())
    moment = Moment()
    poller, store = _poller(net, moment=moment)
    [fetched] = poller.poll([_subscription("owner-a")], until=net.clock() + 60)
    assert "http://news.example/news/2" in {entry.url for entry in fetched.entries}

    # The next day's registers exclude the site of an entry: the cache stops serving it.
    later, _ = _poller(net, store=store, index=_index({"news.example": "undesirable"}), moment=moment)
    [cached] = later.poll([_subscription("owner-b")], until=net.clock() + 60)
    assert (cached.status, cached.entries, cached.dropped) == (POLL_CACHED, (), 3)


MATERIAL_TITLE = "Вымышленная книга заговора"
MATERIAL_RSS = RSS.replace("<title>Новость для Яндекса</title>", f"<title>{MATERIAL_TITLE}</title>")


def test_a_material_of_q8_in_a_feed_takes_its_kept_text_with_it(net: Net) -> None:
    """`07` §5.3: an entry titled as a material of the federal list is no
    candidate, and the text kept of its address before goes at once."""

    store = fake.store()
    digest = url_digest("http://news.example/news/3")
    store.put_text(digest, ARTICLE, fetched_at=NOW - timedelta(days=1))
    net.serve(PUBLIC_V4, _feed_answer(MATERIAL_RSS))
    poller, _ = _poller(net, store=store, index=_index({"excluded.example": "foreign_agents"}, MATERIAL_TITLE))

    [poll] = poller.poll([_subscription("owner-a")], until=net.clock() + 60)

    assert "http://news.example/news/3" not in {entry.url for entry in poll.entries} and poll.dropped == 2
    with store.lock:
        assert store.conn.execute("SELECT COUNT(*) FROM texts WHERE url_sha256 = ?", (digest,)).fetchone()[0] == 0


def test_an_entry_the_registers_name_later_leaves_the_cache_with_its_text(net: Net) -> None:
    net.serve(PUBLIC_V4, _feed_answer(MATERIAL_RSS))
    moment = Moment()
    poller, store = _poller(net, moment=moment)
    [first] = poller.poll([_subscription("owner-a")], until=net.clock() + 60)
    ref = {entry.url: entry for entry in first.entries}["http://news.example/news/3"].text
    assert ref is not None and store.read_text(ref.url_sha256, ref.fetched_on) is not None

    later, _ = _poller(net, store=store, index=_index({"excluded.example": "foreign_agents"}, MATERIAL_TITLE), moment=moment)
    [cached] = later.poll([_subscription("owner-b")], until=net.clock() + 60)

    assert cached.status == POLL_CACHED and "http://news.example/news/3" not in {entry.url for entry in cached.entries}
    assert store.read_text(ref.url_sha256, ref.fetched_on) is None


def test_a_failed_poll_serves_the_cache_and_waits_for_the_interval(net: Net) -> None:
    net.serve(PUBLIC_V4, _feed_answer(RSS, ("ETag", '"v1"')), response(503, b"", reason="Unavailable", headers=RSS_TYPE))
    moment = Moment()
    poller, _ = _poller(net, moment=moment)
    [fetched] = poller.poll([_subscription("owner-a")], until=net.clock() + 60)

    moment.value = NOW + timedelta(hours=3)
    [failed] = poller.poll([_subscription("owner-a")], until=net.clock() + 60)
    assert (failed.status, failed.reason) == (POLL_FAILED, "http_status")
    assert [entry.url for entry in failed.entries] == [entry.url for entry in fetched.entries]

    moment.value = NOW + timedelta(hours=4)
    [waiting] = poller.poll([_subscription("owner-a")], until=net.clock() + 60)
    assert waiting.status == POLL_CACHED and len(net.connections) == 2


def test_the_cache_keeps_the_entries_not_the_body(net: Net) -> None:
    net.serve(PUBLIC_V4, _feed_answer())
    poller, store = _poller(net)
    poller.poll([_subscription("owner-a")], until=net.clock() + 60)

    cache = store.feed_cache(url_digest(FEED_URL))
    assert cache is not None and cache.title == "Пример Медиа" and len(cache.entries) == 3
    with store.lock:
        body = store.conn.execute("SELECT body FROM feed_cache").fetchone()[0]
    assert ARTICLE[:40].encode("utf-8") not in body and b"<rss" not in body
