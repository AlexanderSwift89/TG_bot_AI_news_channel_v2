"""The extraction of Discovery v2 (step DS-2.4): a string to the extractor, the bounds, the threads, the dates, Q8.

`docs/discovery/08-threat-model.md` T2-HTML and plan step 2.4: trafilatura
and htmldate get a `str` decoded here, never the bytes -- handed bytes,
trafilatura inflates a body by its signature; a page of too many elements is
not parsed; at most four threads, a page past its deadline abandoned and
counted (R-D38); the chain of dates; the leads of R-D29; the publisher's
refusal; gate Q8 drops a material of «З-01»..«З-03» with nothing of it kept
but its hash and category.

Every page here is synthetic, the forbidden ones too (brief §3.2, rule 6).
"""

from __future__ import annotations

import json
import logging
import threading
import time
import tracemalloc
import zlib
from datetime import datetime, timedelta
from types import MappingProxyType

import htmldate
import htmldate.utils
import pytest
import trafilatura

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.db import Database
from app.discovery import extract, paid
from app.discovery.extract import (
    DATE_FEED,
    DATE_HTMLDATE,
    DATE_MARKUP,
    DATE_META,
    DATE_URL,
    FLAG_DATE_CONFLICT,
    MAX_TREE_SIZE,
    STATUS_DEFERRED,
    STATUS_DROPPED,
    STATUS_NO_TEXT,
    STATUS_TEXT,
    STATUS_TITLE_ONLY,
    ExtractionThreads,
    Extractor,
    PageDate,
    PageJob,
    author_lead,
    choose_date,
    decode_page,
    extract_page,
    lead,
    parse_date,
    pool_lead,
    url_date,
)
from app.discovery.fetcher import FetchResult
from app.discovery.policy.catalogue import CATALOGUE
from app.discovery.policy.index import (
    EMPTY_INDEX,
    ENTITY_ORGANISATION,
    ENTITY_TITLE,
    IndexedName,
    PolicyIndex,
    name_key,
)
from app.discovery.policy.material_level import MaterialGate
from app.discovery.store import DiscoveryStore, PoolEntry, url_digest
from tests.discovery import _fetch as fake
from tests.discovery._fetch import PUBLIC_V4, SCOPE, Clock, Net, allow, response

NOW = datetime(2026, 10, 12, 9, 0, 0)
URL = "http://news.example/news/item"
GATE = MaterialGate(EMPTY_INDEX)

# Ten sentences of an article: 1 300 characters or so, every sentence its own.
SENTENCES = [
    f"Компания номер {index} объявила о новой модели для анализа рынка, и аналитики ждут роста спроса в отрасли."
    for index in range(12)
]


def article(*, head: str = "", title: str = "Новость дня", body: str | None = None, charset: str = "utf-8") -> str:
    paragraphs = body if body is not None else "".join(f"<p>{sentence}</p>" for sentence in SENTENCES)
    return (
        f"<!DOCTYPE html><html lang='ru'><head><meta charset='{charset}'><title>{title}</title>{head}</head>"
        f"<body><nav>Главная | Новости | Спорт</nav><article><h1>{title}</h1>{paragraphs}</article>"
        "<footer>© 2003–2026 Издание</footer></body></html>"
    )


def fetched(
    body: bytes,
    *,
    url: str = URL,
    charset: str | None = None,
    status: int = 200,
    restrictions: frozenset[str] = frozenset(),
) -> FetchResult:
    return FetchResult(
        url=url,
        final_url=url,
        status=status,
        headers={"content-type": "text/html"},
        body=body,
        media_type="text/html",
        charset=charset,
        redirects=0,
        elapsed_ms=5,
        restrictions=restrictions,
    )


def job(body: bytes | str, *, url: str = URL, title: str | None = "Заголовок выдачи", **options) -> PageJob:
    data = body.encode("utf-8") if isinstance(body, str) else body
    feed_date = options.pop("feed_date", None)
    snippet = options.pop("snippet", "Сниппет выдачи о новости.")
    return PageJob(result=fetched(data, url=url, **options), scope=SCOPE, title=title, snippet=snippet, feed_date=feed_date)


class Spy:
    """Records the type of the first argument of every call, then calls through."""

    def __init__(self, target) -> None:
        self.target = target
        self.types: list[type] = []

    def __call__(self, *args, **kwargs):
        self.types.append(type(args[0]))
        return self.target(*args, **kwargs)


@pytest.fixture()
def spies(monkeypatch) -> tuple[Spy, Spy]:
    extractor = Spy(trafilatura.extract)
    dater = Spy(htmldate.find_date)
    monkeypatch.setattr(trafilatura, "extract", extractor)
    monkeypatch.setattr(htmldate, "find_date", dater)
    return extractor, dater


# --- a string, never bytes ---------------------------------------------------------------


def test_the_extractor_and_htmldate_get_only_a_str(spies) -> None:
    """Plan step 2.4: trafilatura and htmldate get the string decoded here --
    a page in windows-1251 without a date in its markup asks both."""

    extractor, dater = spies
    page = article(charset="windows-1251").replace("<footer>", "<div class='date'>12.10.2026</div><footer>")

    result = extract_page(job(page.encode("cp1251")), GATE, NOW)

    assert result.status == STATUS_TEXT
    assert "Компания номер 3" in result.text
    assert (result.published_at, result.date_source) == ("2026-10-12", DATE_HTMLDATE)
    assert extractor.types == [str]
    assert dater.types == [str]


def test_through_the_threads_too_only_a_str_goes_in(spies) -> None:
    extractor, dater = spies
    pages = [job(article(), url=f"http://news.example/news/{index}") for index in range(6)]

    results = Extractor(index=EMPTY_INDEX, threads=ExtractionThreads()).extract(pages)

    assert [result.status for result in results] == [STATUS_TEXT] * 6
    assert set(extractor.types) == {str}
    assert set(dater.types) <= {str}


def _bomb(inflated_mib: int = 256) -> bytes:
    compressor = zlib.compressobj(9, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
    chunk = (b"<p>" + b"a" * 1021) * 1024
    stream = b"".join(compressor.compress(chunk) for _ in range(inflated_mib)) + compressor.flush()
    # A page's tail after the stream: the text has its markup, so the bomb goes
    # all the way through the parsers -- and a gzip reader still inflates the
    # stream in front of it.
    return stream + b"<html><body><p>tail</p></body></html>"


def _peak(work) -> int:
    tracemalloc.start()
    try:
        work()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_a_decompression_bomb_is_never_inflated(spies) -> None:
    """`08` T2-HTML and plan step 2.4: the body of a quarter of a gibibyte
    gzipped into half a megabyte. Handed the bytes, trafilatura inflates it
    by its signature -- up to its own ceiling of 20 MB, about 39 MiB of peak
    memory measured; handed the string, nobody inflates anything, and the
    whole extraction of the junk it decodes to peaks near 12 MiB."""

    bomb = _bomb()
    assert len(bomb) < 1024 * 1024 and bomb[:2] == b"\x1f\x8b"
    assert zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(bomb, 1024)[:3] == b"<p>"
    extract_page(job(article()), GATE, NOW)  # trafilatura's first call loads its caches

    peak = _peak(lambda: extract_page(job(bomb), GATE, NOW))

    extractor, _ = spies
    assert extractor.types and set(extractor.types) == {str}
    assert peak < 24 * 1024 * 1024, f"peak {peak / 2**20:.1f} MiB"


def test_a_string_that_reads_as_an_address_is_no_page(monkeypatch, spies) -> None:
    """htmldate downloads a string that begins like an address and has no
    space -- with a client of its own, past every gate of the fetcher."""

    downloads: list[str] = []
    monkeypatch.setattr(htmldate.utils, "fetch_url", lambda url: downloads.append(url))
    extractor, dater = spies

    result = extract_page(job(b"http://169.254.169.254/latest/meta-data/<p>"), GATE, NOW)

    assert (result.status, result.reason) == (STATUS_NO_TEXT, "not_html")
    assert downloads == [] and extractor.types == [] and dater.types == []


# --- decoding --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "charset", "encoding"),
    [
        # A byte order mark beats the header, the header beats the page.
        ("﻿Текст".encode("utf-8"), "windows-1251", "utf-8"),
        ("﻿Текст".encode("utf-16-le"), "utf-8", "utf-16-le"),
        ("<meta charset='utf-8'>Текст".encode("cp1251"), "windows-1251", "cp1251"),
        # The page's own word when the header has none.
        ("<meta charset='koi8-r'>Текст".encode("koi8_r"), None, "koi8-r"),
        ("<meta http-equiv='Content-Type' content='text/html; charset=windows-1251'>Текст".encode("cp1251"), None, "cp1251"),
        ("<?xml version='1.0' encoding='windows-1251'?><html>Текст</html>".encode("cp1251"), None, "cp1251"),
        # Nothing said: UTF-8, else windows-1251.
        ("Текст".encode("utf-8"), None, "utf-8"),
        ("Текст".encode("cp1251"), None, "cp1251"),
        # A label that is no encoding of the web is not obeyed.
        ("Текст".encode("utf-8"), "zlib_codec", "utf-8"),
        ("Текст".encode("utf-8"), "unicode_escape", "utf-8"),
        ("<meta charset='rot13'>Текст".encode("utf-8"), None, "utf-8"),
        # The standard's reading of latin-1.
        ("café".encode("cp1252"), "iso-8859-1", "cp1252"),
    ],
)
def test_the_page_is_decoded_as_the_html_standard_reads_it(body: bytes, charset: str | None, encoding: str) -> None:
    text, used = decode_page(body, charset)
    assert used == encoding
    assert "Текст" in text or "café" in text


def test_a_page_that_declares_its_encoding_is_read_as_text_by_every_parser() -> None:
    page = "<?xml version='1.0' encoding='windows-1251'?>\n" + article(charset="windows-1251")

    result = extract_page(job(page.encode("cp1251")), GATE, NOW)

    assert result.status == STATUS_TEXT
    assert "Компания номер 5" in result.text and result.title == "Новость дня"


# --- bounds ----------------------------------------------------------------------------------


def test_a_page_of_too_many_elements_is_not_parsed(spies) -> None:
    """`08` T2-HTML, «DOM > M узлов»: counted on the text, before any parser."""

    extractor, dater = spies
    page = "<html><body>" + "<a>x</a>" * (MAX_TREE_SIZE + 1) + "</body></html>"

    result = extract_page(job(page), GATE, NOW)

    assert (result.status, result.reason) == (STATUS_NO_TEXT, "tree_too_large")
    assert result.title == "Заголовок выдачи" and result.lead == "Сниппет выдачи о новости."
    assert extractor.types == [] and dater.types == []
    assert extract_page(job("<html><body>" + "<a>x</a>" * 1000 + "</body></html>"), GATE, NOW).reason != "tree_too_large"


@pytest.mark.parametrize(
    "page",
    [
        "<html><body><!--" + "x " * 300_000,
        "<html><body><script>" + "if (a < b) { c(); } " * 30_000,
        "<html><body><p>" + "<b>" * 40_000,
    ],
    ids=["unclosed comment", "unclosed script", "unclosed tags"],
)
def test_an_unfinished_construct_ends_in_no_text_within_the_deadline(page: str) -> None:
    """`08` T2-HTML: a tag, a comment or a script that never closes runs to
    the end of a big page; extraction ends, and well within its deadline."""

    started = time.monotonic()
    result = extract_page(job(page), GATE, NOW)

    assert result.status == STATUS_NO_TEXT
    assert time.monotonic() - started < extract.PAGE_DEADLINE_SECONDS


# --- the threads -----------------------------------------------------------------------------


class Gate:
    """An engine whose pages titled «stuck» wait for a release; it counts the pages at work at once."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.lock = threading.Lock()
        self.running = 0
        self.most = 0
        self.free_running = 0
        self.free_most = 0
        self.calls = 0

    def __call__(self, page: PageJob, gate: MaterialGate, now: datetime):
        stuck = page.title == "stuck"
        with self.lock:
            self.calls += 1
            self.running += 1
            self.most = max(self.most, self.running)
            if not stuck:
                self.free_running += 1
                self.free_most = max(self.free_most, self.free_running)
        try:
            if stuck:
                self.release.wait(timeout=30)
            else:
                time.sleep(0.02)
            return extract.Extraction(url=page.result.url, status=STATUS_TEXT, text="x" * 600, lead="x")
        finally:
            with self.lock:
                self.running -= 1
                if not stuck:
                    self.free_running -= 1


@pytest.fixture()
def engine():
    made = Gate()
    yield made
    made.release.set()


def _wait_for(condition, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "the condition never came"
        time.sleep(0.01)


def test_at_most_four_threads_and_a_page_past_its_deadline_is_abandoned_and_counted(engine, caplog) -> None:
    """R-D38: four threads; a page past its deadline is left to finish on its
    own thread, counted, and its thread counts among the four until it does."""

    threads = ExtractionThreads()
    extractor = Extractor(index=EMPTY_INDEX, threads=threads, engine=engine, deadline=0.3)
    pages = [job("", title="stuck", url="http://news.example/stuck/1"), job("", title="stuck", url="http://news.example/stuck/2")]
    pages += [job("", title=f"page {index}", url=f"http://news.example/page/{index}") for index in range(8)]

    with caplog.at_level(logging.WARNING, logger="app.discovery.extract"):
        results = extractor.extract(pages)

    assert [(result.status, result.reason) for result in results[:2]] == [(STATUS_NO_TEXT, "timeout")] * 2
    assert [result.status for result in results[2:]] == [STATUS_TEXT] * 8
    assert engine.most <= 4
    assert threads.stats() == {"workers": 4, "busy": 2, "abandoned_running": 2, "abandoned_total": 2}
    warnings = [record.getMessage() for record in caplog.records if "abandoned" in record.getMessage()]
    assert len(warnings) == 2 and not any("news.example" in message for message in warnings)

    # Two threads are still taken: the next pages share the other two.
    engine.free_most = 0
    more = [job("", title=f"later {index}", url=f"http://news.example/later/{index}") for index in range(6)]
    assert [result.status for result in extractor.extract(more)] == [STATUS_TEXT] * 6
    assert engine.free_most <= 2 and engine.most <= 4

    engine.release.set()
    _wait_for(lambda: threads.stats()["busy"] == 0)
    assert threads.stats() == {"workers": 4, "busy": 0, "abandoned_running": 0, "abandoned_total": 2}


def test_no_free_thread_defers_the_pages_and_the_turns_end_defers_the_rest(engine) -> None:
    threads = ExtractionThreads(workers=2)
    extractor = Extractor(index=EMPTY_INDEX, threads=threads, engine=engine, deadline=0.2)
    stuck = [job("", title="stuck", url=f"http://news.example/stuck/{index}") for index in range(2)]
    assert [result.reason for result in extractor.extract(stuck)] == ["timeout", "timeout"]
    calls = engine.calls

    waiting = extractor.extract([job("", title="next", url="http://news.example/next")])

    assert [(result.status, result.reason) for result in waiting] == [(STATUS_DEFERRED, "threads_busy")]
    assert waiting[0].title == "next" and engine.calls == calls
    engine.release.set()
    _wait_for(lambda: threads.idle() == 2)

    late = extractor.extract([job("", title="next", url="http://news.example/next")], until=time.monotonic() - 1)
    assert [(result.status, result.reason) for result in late] == [(STATUS_DEFERRED, "out_of_time")]


def test_a_finished_page_frees_its_thread_at_once() -> None:
    """`wait` returns as soon as a future is done, before its callbacks run:
    a thread freed by a callback would still look taken, and the pages after
    it would be deferred for no reason. One thread, many quick pages."""

    def quick(page: PageJob, gate: MaterialGate, now: datetime):
        return extract.Extraction(url=page.result.url, status=STATUS_TEXT, text="x" * 600, lead="x")

    pages = [job("", title=f"quick {index}", url=f"http://news.example/quick/{index}") for index in range(60)]
    results = Extractor(index=EMPTY_INDEX, threads=ExtractionThreads(workers=1), engine=quick).extract(pages)

    assert [result.status for result in results] == [STATUS_TEXT] * 60


def test_a_page_that_breaks_the_parser_is_one_page_without_text(caplog) -> None:
    def engine(page: PageJob, gate: MaterialGate, now: datetime):
        if page.title == "broken":
            raise ValueError("http://news.example/broken is the address")
        return extract_page(page, gate, now)

    pages = [job(article(), title="broken", url="http://news.example/broken"), job(article())]
    with caplog.at_level(logging.WARNING, logger="app.discovery.extract"):
        results = Extractor(index=EMPTY_INDEX, threads=ExtractionThreads(), engine=engine).extract(pages)

    assert [(result.status, result.reason) for result in results] == [(STATUS_NO_TEXT, "extract_failed"), (STATUS_TEXT, None)]
    assert "news.example" not in caplog.text and "ValueError" in caplog.text


def test_a_free_task_runs_with_no_paid_context(service, moderator_id) -> None:
    """The free queue carries no context: a paid call made from a task of it
    by mistake finds none open and is refused before its request."""

    seen: list[object] = []

    def task() -> None:
        seen.append(paid._open.get())
        try:
            paid.require_billing(provider="deepseek", model="deepseek-v4-flash")
        except RuntimeError as refused:
            seen.append(str(refused))

    pool = paid.free_pool(1, name="test-free")
    try:
        with paid.discovery_billing(service, moderator_id):
            paid.submit_free(pool, task).result(timeout=10)
    finally:
        pool.shutdown(wait=True)

    assert seen[0] is None
    assert "no paid context is open" in str(seen[1])


@pytest.mark.parametrize("how", ["db.lock", "the search file's lock", "db.lock by the extractor"])
def test_nothing_is_queued_or_extracted_under_a_lock(service, how: str) -> None:
    """I-D2: the guard of the queue sees a plain `with` of either file's lock,
    with no service known; the extractor refuses to start under one."""

    store = DiscoveryStore.open(":memory:", create=True)
    pool = paid.free_pool(1, name="test-free")
    ran: list[str] = []
    try:
        if how == "db.lock":
            with service.db.lock, pytest.raises(RuntimeError, match="db.lock"):
                paid.submit_free(pool, ran.append, "ran")
        elif how == "the search file's lock":
            with store.lock, pytest.raises(RuntimeError, match="search file"):
                paid.submit_free(pool, ran.append, "ran")
        else:
            extractor = Extractor.for_service(service)
            with service.db.lock, pytest.raises(RuntimeError, match="db.lock"):
                extractor.extract([job(article())])
    finally:
        pool.shutdown(wait=True)
    assert ran == []


@pytest.fixture()
def moderator_id(service) -> str:
    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id, login="editor.extract", role=ROLE_MODERATOR, password_hash=None, email="editor.extract@ainewsdesk.ru"
    )
    return account_id


# --- dates -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "iso", "precise"),
    [
        ("2026-10-12T08:30:00+03:00", "2026-10-12T05:30:00", True),
        ("2026-10-12T05:30:00Z", "2026-10-12T05:30:00", True),
        ("Mon, 12 Oct 2026 08:30:00 +0300", "2026-10-12T05:30:00", True),
        ("Mon, 12 Oct 2026 05:30:00 GMT", "2026-10-12T05:30:00", True),
        # Without its zone a date is the day it names.
        ("2026-10-12T08:30:00", "2026-10-12", False),
        ("2026-10-12", "2026-10-12", False),
        ("Mon, 12 Oct 2026 08:30:00 -0000", "2026-10-12", False),
    ],
)
def test_a_date_with_its_zone_is_a_moment_and_without_it_a_day(value: str, iso: str, precise: bool) -> None:
    date = parse_date(value, DATE_META, now=NOW)
    assert date is not None and (date.iso(), date.precise) == (iso, precise)


@pytest.mark.parametrize("value", ["", "вчера", "2026-13-01", "2027-01-01", "1990-05-05", None, 12])
def test_no_date_a_future_one_or_an_ancient_one_is_none(value) -> None:
    assert parse_date(value, DATE_META, now=NOW) is None


def test_an_address_names_its_day() -> None:
    assert url_date("https://n.example/2026/10/11/story", now=NOW) == PageDate(datetime(2026, 10, 11), False, DATE_URL)
    assert url_date("https://n.example/news/2026-10-11-story", now=NOW).iso() == "2026-10-11"
    assert url_date("https://n.example/2026/02/30/story", now=NOW) is None
    assert url_date("https://n.example/item/20261011", now=NOW) is None
    assert url_date("https://2026-10-11.example/story", now=NOW) is None


def _day(day: int, source: str, *, hour: int | None = None) -> PageDate:
    return PageDate(datetime(2026, 10, day, hour or 0), hour is not None, source)


def test_the_chain_takes_the_first_link_with_a_date() -> None:
    markup, meta, address, feed = _day(10, DATE_MARKUP, hour=8), _day(10, DATE_META, hour=9), _day(10, DATE_URL), _day(10, DATE_FEED, hour=7)
    asked: list[str] = []

    def dater() -> PageDate:
        asked.append("htmldate")
        return _day(10, DATE_HTMLDATE)

    assert choose_date(markup=markup, meta=meta, address=address, htmldate=dater, feed=feed) == (markup, ())
    assert choose_date(meta=meta, address=address, htmldate=dater, feed=feed) == (meta, ())
    assert choose_date(address=address, htmldate=dater, feed=feed) == (address, ())
    assert asked == []
    assert choose_date(htmldate=dater, feed=feed)[0].source == DATE_HTMLDATE
    assert choose_date(htmldate=lambda: None, feed=feed) == (feed, ())
    assert choose_date(htmldate=lambda: None) == (None, ())


def test_a_page_and_a_feed_more_than_a_day_apart_give_the_earlier_date_flagged() -> None:
    """`04` §3.2: an old article the feed shows today is not news of today."""

    page, feed = _day(5, DATE_MARKUP, hour=8), _day(12, DATE_FEED, hour=6)
    assert choose_date(markup=page, feed=feed) == (page, (FLAG_DATE_CONFLICT,))
    assert choose_date(markup=_day(12, DATE_MARKUP, hour=20), feed=_day(11, DATE_FEED, hour=6)) == (
        _day(11, DATE_FEED, hour=6),
        (FLAG_DATE_CONFLICT,),
    )
    # Within a day the chain decides.
    assert choose_date(markup=_day(12, DATE_MARKUP, hour=8), feed=_day(11, DATE_FEED, hour=9)) == (_day(12, DATE_MARKUP, hour=8), ())
    assert choose_date(address=_day(11, DATE_URL), feed=_day(12, DATE_FEED, hour=23)) == (_day(11, DATE_URL), ())


def _ld(payload: dict) -> str:
    return f"<script type='application/ld+json'>{json.dumps(payload)}</script>"


@pytest.mark.parametrize(
    ("head", "url", "expected", "source"),
    [
        (
            _ld({"@type": "WebSite", "datePublished": "2020-01-01"})
            + _ld({"@graph": [{"@type": "NewsArticle", "datePublished": "2026-10-11T10:00:00+03:00", "dateModified": "2026-10-12T10:00:00+03:00"}]})
            + "<meta property='article:published_time' content='2026-10-11T12:00:00+03:00'>",
            URL,
            "2026-10-11T07:00:00",
            DATE_MARKUP,
        ),
        ("<meta itemprop='datePublished' content='2026-10-10'>", URL, "2026-10-10", DATE_MARKUP),
        ("<meta name='date' content='2026-09-01'><meta property='article:published_time' content='2026-10-11T06:00:00Z'>", URL, "2026-10-11T06:00:00", DATE_META),
        ("", "http://news.example/2026/10/09/item", "2026-10-09", DATE_URL),
    ],
    ids=["an article's json-ld before any other node and before meta", "microdata", "meta by trust", "the address"],
)
def test_a_page_dates_itself_by_its_markup_meta_and_address(head: str, url: str, expected: str, source: str, spies) -> None:
    _, dater = spies
    result = extract_page(job(article(head=head), url=url), GATE, NOW)

    assert (result.published_at, result.date_source) == (expected, source)
    assert dater.types == []


def test_htmldate_reads_no_year_of_the_text_as_a_date(spies) -> None:
    """Its extensive mode makes «© 2003–2026» the first of January 2003;
    the fast one finds no date, and a dateless page stays dateless."""

    _, dater = spies
    result = extract_page(job(article()), GATE, NOW)

    assert dater.types == [str]
    assert result.status == STATUS_TEXT and result.published is None
    feed = PageDate(datetime(2026, 10, 12, 6), True, DATE_FEED)
    assert extract_page(job(article(), feed_date=feed), GATE, NOW).published == feed


# --- leads -----------------------------------------------------------------------------------


def test_the_pool_lead_is_whole_sentences_within_600_characters() -> None:
    text = "\n".join(SENTENCES)
    pooled = pool_lead(text)

    assert len(pooled) <= 600 and pooled.endswith("отрасли.")
    assert pooled.count("Компания номер") == pooled.count("отрасли.")
    assert pooled.startswith(SENTENCES[0])
    # The extractor keeps the heading as the text's first line; the lead does not repeat the title.
    extracted = extract_page(job(article()), GATE, NOW)
    assert extracted.text.startswith("Новость дня\n") and extracted.lead.startswith(SENTENCES[0])


def test_the_author_lead_is_600_to_1200_characters_of_whole_sentences() -> None:
    text = "\n".join(SENTENCES)
    authored = author_lead(text)

    assert 600 <= len(authored) <= 1200 and authored.endswith("отрасли.")
    assert len(lead(text, at_least=600, at_most=1200)) == len(authored)


def test_a_sentence_too_long_for_the_lead_is_cut_at_a_word() -> None:
    long = "Слово " * 300
    cut = pool_lead(long)
    assert len(cut) <= 600 and cut.endswith("Слово…")
    assert len(author_lead(long)) <= 1200


def test_less_than_500_characters_is_no_text() -> None:
    short = article(body="<p>Подписка нужна, чтобы прочитать материал.</p>")

    result = extract_page(job(short), GATE, NOW)

    assert (result.status, result.reason) == (STATUS_NO_TEXT, "short")
    assert result.text is None and result.lead == "Сниппет выдачи о новости."
    assert result.title == "Новость дня"


def test_the_json_ld_article_body_is_the_fallback_of_a_short_extraction() -> None:
    body = " ".join(SENTENCES)
    page = article(head=_ld({"@type": "NewsArticle", "articleBody": body}), body="<div id='app'></div>")

    result = extract_page(job(page), GATE, NOW)

    assert result.status == STATUS_TEXT and result.text == body


# --- the publisher's refusal -----------------------------------------------------------------


def test_a_page_its_publisher_refused_is_not_read_and_its_kept_texts_go(spies) -> None:
    """R-D7, variant (б): `noai` or a paywall -- the title and the snippet
    of the search result only, and a text kept earlier of the address goes."""

    extractor, dater = spies
    store = fake.store()
    store.put_text(url_digest(URL), "Текст, сохранённый вчера. " * 40, fetched_at=NOW - timedelta(days=1))
    refused = job(article(), restrictions=frozenset({"noai"}), url=URL)

    [result] = Extractor(index=EMPTY_INDEX, store=store, threads=ExtractionThreads()).extract([refused])

    assert (result.status, result.reason) == (STATUS_TITLE_ONLY, "noai")
    assert result.title == "Заголовок выдачи" and result.lead == "Сниппет выдачи о новости." and result.text is None
    assert extractor.types == [] and dater.types == []
    with store.lock:
        assert store.conn.execute("SELECT COUNT(*) FROM texts").fetchone()[0] == 0


# --- what is kept ----------------------------------------------------------------------------


def _page_load(net: Net, db: Database, store: DiscoveryStore, page: str, url: str = URL) -> FetchResult:
    net.serve(PUBLIC_V4, response(body=page.encode("utf-8")))
    return fake.fetcher(net, db=db, search_file=store).fetch(url, kind="page", scope=SCOPE, permit=allow)


@pytest.fixture()
def net() -> Net:
    made = Net(Clock())
    made.name("news.example", PUBLIC_V4)
    return made


def test_a_text_is_kept_compressed_under_its_address_and_day_and_read_back_checked(net: Net) -> None:
    db, store = fake.database(), fake.store()
    marker = "Уникальная фраза проверки хранения."
    page = article(body="".join(f"<p>{sentence}</p>" for sentence in [*SENTENCES, marker]))
    fetched_page = _page_load(net, db, store, page)

    [result] = Extractor(index=EMPTY_INDEX, db=db, store=store, threads=ExtractionThreads(), now=lambda: NOW).extract(
        [PageJob(fetched_page, SCOPE, title="Заголовок")]
    )

    ref = result.text_ref
    assert ref is not None and (ref.url_sha256, ref.fetched_on) == (url_digest(URL), "2026-10-12")
    assert store.read_text(ref.url_sha256, ref.fetched_on, text_sha256=ref.text_sha256) == result.text
    with store.lock:
        body = store.conn.execute("SELECT body FROM texts").fetchone()[0]
    assert marker.encode("utf-8") not in body and zlib.decompress(body).decode("utf-8") == result.text

    # Another text of the address the same day is kept beside it: each reference reads its own (G-S2 I-6).
    other = store.put_text(ref.url_sha256, "Другая версия статьи. " * 40, fetched_at=NOW)
    assert other.text_sha256 != ref.text_sha256
    assert store.read_text(ref.url_sha256, ref.fetched_on, text_sha256=ref.text_sha256) == result.text
    assert store.read_text(other.url_sha256, other.fetched_on, text_sha256=other.text_sha256) == "Другая версия статьи. " * 40
    # A row that fails its own size or hash is not trusted.
    with store.lock:
        store.conn.execute("UPDATE texts SET chars = chars + 1")
        store.conn.commit()
    assert store.read_text(ref.url_sha256, ref.fetched_on, text_sha256=ref.text_sha256) is None
    assert store.read_text(other.url_sha256, other.fetched_on) is None
    with store.lock:
        assert store.conn.execute("SELECT COUNT(*) FROM texts").fetchone()[0] == 0


def test_no_text_reaches_the_main_database(net: Net) -> None:
    """I-D7: the main database keeps the hash of the address and the
    decision of gate Q8; nothing of the text, not even a sentence."""

    db, store = fake.database(), fake.store()
    marker = "Уникальная фраза проверки основной базы"
    page = article(body="".join(f"<p>{sentence}</p>" for sentence in [*SENTENCES, marker + "."]))
    fetched_page = _page_load(net, db, store, page)

    [result] = Extractor(index=EMPTY_INDEX, db=db, store=store, threads=ExtractionThreads()).extract(
        [PageJob(fetched_page, SCOPE, title="Заголовок")]
    )

    assert marker in result.text
    for (table,) in db.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
        for row in db.conn.execute(f'SELECT * FROM "{table}"').fetchall():
            assert not any(isinstance(value, str) and "Уникальная фраза" in value for value in row), table
    row = db.conn.execute("SELECT gates_json, material FROM discovery_queries").fetchone()
    assert json.loads(row["gates_json"])["Q8"] == {"outcome": "pass"} and row["material"] is None


# --- gate Q8 ---------------------------------------------------------------------------------


def _index(*names: IndexedName) -> PolicyIndex:
    return PolicyIndex(
        domains=MappingProxyType({}),
        prefixes=(),
        names=tuple(name for name in names if name.entity_kind != ENTITY_TITLE),
        titles=tuple(name for name in names if name.entity_kind == ENTITY_TITLE),
        platforms=frozenset(CATALOGUE.excluded_platforms),
    )


def _name(register: str, entry: str, text: str, kind: str = ENTITY_ORGANISATION) -> IndexedName:
    return IndexedName(register, entry, kind, text, name_key(text), "register", None)


# Fictional names and titles, as the registers would hold them.
INDEX = _index(
    _name("extremist_materials", "9001", "Вымышленная книга заговора", ENTITY_TITLE),
    _name("extremist_orgs", "77", "Вымышленный союз"),
    _name("undesirable", "15", "Фонд вымышленных свобод"),
    _name("foreign_agents", "301", "Вымышленное агентство"),
)


@pytest.mark.parametrize(
    ("title", "publisher", "category", "reason"),
    [
        ("Вымышленная книга заговора — читать", None, "З-01", "federal_title"),
        ("Скачать обращение Вымышленного союза", None, "З-01", "material_of_listed"),
        ("Вымышленный союз: манифест полностью, скачать", None, "З-01", "material_of_listed"),
        ("Новости фонда за неделю", "Фонд вымышленных свобод", "З-03", "listed_publisher"),
    ],
)
def test_q8_reads_the_signs_that_name_the_material(title: str, publisher: str | None, category: str, reason: str) -> None:
    decision = MaterialGate(INDEX).q8(titles=("Нейтральный заголовок", title), publisher=publisher)
    assert (decision.outcome, decision.reason, decision.refs) == ("block", reason, (category,))


@pytest.mark.parametrize(
    ("title", "publisher"),
    [
        # A report of a case names the leaflets and the subject next to each
        # other: gate Q3(a) and the dictionaries would both say «З-01». Telling
        # it from the material takes the model's grade -- level M, step 3.4.
        ("Суд признал листовки экстремистскими материалами", None),
        ("Подростка осудили за героизацию теракта", None),
        ("Скачать манифест экстремистов бесплатно", None),
        ("Вымышленный союз признан экстремистским", None),
        # A foreign agent calls for a mark, not for Q8; a name inside a longer publisher is not the publisher.
        ("Скачать доклад Вымышленного агентства", None),
        ("Новости дня", "Газета о фонде вымышленных свобод"),
        ("Новости дня", None),
    ],
)
def test_q8_leaves_the_dictionaries_and_the_reports_of_cases_to_level_m(title: str, publisher: str | None) -> None:
    assert MaterialGate(INDEX).q8(titles=(title,), publisher=publisher).outcome == "pass"


def test_a_material_of_q8_is_dropped_with_only_its_hash_and_category_kept(net: Net) -> None:
    """`07` §5.3: no text, no candidate in any run, no address in the fetch
    log; the page load's row keeps the hash and «З-01»."""

    db, store = fake.database(), fake.store()
    digest = url_digest(URL)
    store.put_text(digest, "Текст прошлого дня. " * 40, fetched_at=NOW - timedelta(days=1))
    store.put_candidates("run-0", "owner-b", [PoolEntry(candidate_id="c-1", url=URL, host="news.example", channel="feed")])
    page = article(title="Вымышленная книга заговора")
    fetched_page = _page_load(net, db, store, page)

    [result] = Extractor(index=INDEX, db=db, store=store, threads=ExtractionThreads()).extract(
        [PageJob(fetched_page, SCOPE, title="Нейтральный заголовок выдачи")]
    )

    assert (result.status, result.reason, result.text, result.lead, result.title) == (STATUS_DROPPED, "q8", None, None, None)
    with store.lock:
        assert store.conn.execute("SELECT COUNT(*) FROM texts").fetchone()[0] == 0
        assert store.conn.execute("SELECT COUNT(*) FROM candidates").fetchone()[0] == 0
        logged = store.conn.execute("SELECT url_sha256, url FROM fetch_log WHERE kind = 'page'").fetchall()
    assert [(row["url_sha256"], row["url"]) for row in logged] == [(digest, None)]
    row = db.conn.execute("SELECT url_sha256, gates_json, material FROM discovery_queries").fetchone()
    assert (row["url_sha256"], row["material"]) == (digest, "З-01")
    assert json.loads(row["gates_json"])["Q8"] == {"outcome": "block", "reason": "federal_title", "refs": ["З-01"]}
    assert "news.example" not in row["gates_json"]


def test_q8_reads_the_title_the_page_came_with_when_the_page_gives_none() -> None:
    restricted = job(article(), title="Скачать обращение Вымышленного союза", restrictions=frozenset({"paywalled"}))
    timed_out = job("", title="Скачать обращение Вымышленного союза")

    assert extract_page(restricted, MaterialGate(INDEX), NOW).status == STATUS_DROPPED
    assert extract.without_text(timed_out, STATUS_NO_TEXT, "timeout", MaterialGate(INDEX), now=NOW).status == STATUS_DROPPED


def test_the_news_about_a_case_keeps_its_text() -> None:
    """The boundary of Q8 here: signs in the text are level M's, with the
    model's grade (step 3.4); a court report is not the material it names."""

    body = "".join(
        f"<p>{sentence}</p>"
        for sentence in [
            "Суд признал экстремистскими листовки Вымышленного союза и назначил штраф распространителю.",
            *SENTENCES,
        ]
    )
    result = extract_page(job(article(title="Суд вынес решение по делу", body=body)), MaterialGate(INDEX), NOW)

    assert result.status == STATUS_TEXT and "листовки" in result.text
