"""A publisher's refusal finds the pages reached through a redirect, and the copies that name it (G-S2, finding I-2).

`/bot` promises: write to us -- we exclude your site and delete the stored
texts of its pages (`bot.contact.text`, R-D7 item 8). `refuse_publisher` finds
what to delete by the addresses the search file knows (`DiscoveryStore.
drop_site`). But a page is kept under the address it was *asked for*: the
fetcher follows a redirect and answers `FetchResult(url=<asked>,
final_url=<landed>)`, the extractor keys the text by the asked address, and the
run keeps the candidate with the entry's own `url`. A page of the refused site
reached from a link of another host -- a tracker or a shortener in a feed, an
aggregator's link -- kept its full text (up to 7 days) and its candidate with
the lead (up to 14 days) after the refusal; the job's second drop found
nothing either.

Now the log keeps, beside the asked address, where the fetch ended and the
canonical address the page names (`note_page`), the candidate keeps them in its
features, and the refusal matches by all of them. The test runs the real
fetcher over the fake network of `tests/discovery/_fetch.py` and the real
extractor, then the real refusal.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

from app.config import Settings
from app.discovery import publishers
from app.discovery.extract import STATUS_TEXT, ExtractionThreads, Extractor, PageJob
from app.discovery.policy.index import EMPTY_INDEX, load_index
from app.discovery.policy.source_level import admit_url
from app.discovery.runs import DayRuns
from app.discovery.store import PoolEntry, url_digest
from tests._topic_policy import discovery_service
from tests.discovery import _fetch as fake
from tests.discovery._fetch import PUBLIC_V4, SCOPE, Clock, Net, allow, redirect, response

NOW = datetime(2026, 10, 13, 6, 0, 0)
REDIRECTOR = "go.tracker.example.test"
REFUSED = "refusing.example.test"
AGGREGATOR = "aggregator.example.test"
ASKED = f"http://{REDIRECTOR}/r/abc123"
LANDED = f"http://{REFUSED}/news/2026/10/13/story"
COPY = f"http://{AGGREGATOR}/copies/story"
LETTER = "Письмо издателя от 13.10.2026, редакция refusing.example.test"
SENTENCES = [f"Издатель сообщил новость номер {n}, и это предложение статьи достаточно длинное для текста." for n in range(14)]


def _page(head: str = "") -> bytes:
    return (
        "<!DOCTYPE html><html lang='ru'><head><meta charset='utf-8'><title>Статья издателя</title>" + head + "</head>"
        "<body><article><h1>Статья издателя</h1>" + "".join(f"<p>{s}</p>" for s in SENTENCES) + "</article></body></html>"
    ).encode("utf-8")


def _kept(service, url: str, net: Net, *, run: str = "run-1"):
    """What a run keeps of a page fetched from `url`: the text, the candidate as `runs.py` writes it, the log."""

    store = service.discovery_store
    scope = replace(SCOPE, run_id=run)
    result = fake.fetcher(net, db=service.db, search_file=store).fetch(url, kind="page", scope=scope, permit=allow)
    [extraction] = Extractor(index=EMPTY_INDEX, db=service.db, store=store, threads=ExtractionThreads(), now=lambda: NOW).extract(
        [PageJob(result, scope, title="Заголовок записи")]
    )
    assert extraction.status == STATUS_TEXT and extraction.text_ref is not None
    entry = PoolEntry(candidate_id=url_digest(url)[:32], url=url, host=url.split("/")[2], channel="feed", lead=extraction.lead, text_status="pending")
    updated = DayRuns._extracted(SimpleNamespace(), entry, extraction, landed=result.final_url)
    store.put_candidates(scope.run_id, scope.account_id, [updated], now=NOW)
    return result, extraction


def test_a_text_reached_through_a_redirect_goes_with_the_refusal_of_its_publisher(settings: Settings) -> None:
    service = discovery_service(settings)
    store = service.discovery_store
    assert store is not None
    net = Net(Clock())
    net.name(REDIRECTOR, PUBLIC_V4)
    net.name(REFUSED, PUBLIC_V4)
    net.serve(PUBLIC_V4, redirect(LANDED), response(body=_page()))

    result, extraction = _kept(service, ASKED, net)
    assert (result.url, result.final_url) == (ASKED, LANDED)
    ref = extraction.text_ref
    # Kept under the address asked for, with where it landed beside it.
    assert ref.url_sha256 == url_digest(ASKED)
    [candidate] = store.candidates(SCOPE.run_id, SCOPE.account_id)
    assert candidate.features["final_url"] == LANDED
    with store.lock:
        logged = store.conn.execute("SELECT url, final_url FROM fetch_log WHERE kind = 'page'").fetchall()
    assert [tuple(row) for row in logged] == [(ASKED, LANDED)]

    refusal = publishers.refuse_publisher(service, REFUSED, actor="admin:test", note=LETTER, now=NOW)

    assert admit_url(LANDED, load_index(service.db)).blocks
    assert refusal.dropped["texts"] == 1 and refusal.dropped["candidates"] == 1 and refusal.dropped["fetch_log"] == 1
    assert store.read_text(ref.url_sha256, ref.fetched_on) is None
    assert store.candidates(SCOPE.run_id, SCOPE.account_id) == []
    with store.lock:
        row = store.conn.execute("SELECT url_sha256, url, final_url, canonical FROM fetch_log WHERE kind = 'page'").fetchone()
    assert tuple(row) == (url_digest(ASKED), None, None, None)


def test_a_copy_that_names_the_refused_site_as_its_own_goes_too(settings: Settings) -> None:
    """An aggregator's copy whose `rel=canonical` is the publisher's article: the publisher's words under another
    address. The refusal finds it by its canonical -- in the log, and in the candidate -- and the job's second drop
    finds a copy kept after it the same way."""

    service = discovery_service(settings)
    store = service.discovery_store
    net = Net(Clock())
    net.name(AGGREGATOR, PUBLIC_V4)
    net.serve(PUBLIC_V4, response(body=_page(f"<link rel='canonical' href='{LANDED}'>")))

    _result, extraction = _kept(service, COPY, net)
    assert extraction.canonical == LANDED
    [candidate] = store.candidates(SCOPE.run_id, SCOPE.account_id)
    assert candidate.features["canonical"] == LANDED

    refusal = publishers.refuse_publisher(service, REFUSED, actor="admin:test", note=LETTER, now=NOW)

    assert refusal.dropped["texts"] == 1 and refusal.dropped["candidates"] == 1
    assert store.candidates(SCOPE.run_id, SCOPE.account_id) == []
    # Another site's own page, not a copy of the refused one, stays.
    net.serve(PUBLIC_V4, response(body=_page()))
    _kept(service, f"http://{AGGREGATOR}/own/story", net, run="run-2")
    assert service.discovery_job._drop_refused_sites() == 0
    assert len(store.candidates("run-2", SCOPE.account_id)) == 1
