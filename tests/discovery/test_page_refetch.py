"""A page whose extraction would have to wait is not downloaded: it is fetched once a thread is free (G-S2 F-6).

`DayRuns._pages` fetched up to four pages a slice and handed them to the extraction threads. When the
four threads were busy -- abandoned pages of decision R-D38 keep their place until they finish -- the
extractor answered `deferred` (`threads_busy`), `_pages` took the page back off the run's budget and left
the candidate `pending`, the body thrown away: the next slice of the next turn fetched the same page again,
and every load left its row in `discovery_queries` of the main database (12 months, every backup). Now a
page is fetched only for a free thread: none free -- no fetch, and the run waits.

Red team G-S2, role 9, finding F-6 (the test was `tests/test_rt_f_refetch.py`). No network.
"""

from __future__ import annotations

from collections import Counter
from datetime import timedelta

from app.config import Settings
from app.discovery.extract import ExtractionThreads, Extractor
from app.discovery.policy.index import load_index
from tests.discovery import test_runs as rt
from tests.discovery.test_search_client import site


class _Threads:
    """The process's four extraction threads, each taken by an abandoned page until `free` says otherwise."""

    workers = 4

    def __init__(self) -> None:
        self.free = False
        self._real = ExtractionThreads(1, name="test-extract")

    def idle(self) -> int:
        return self._real.idle() if self.free else 0

    def start(self, fn, *args):
        return self._real.start(fn, *args) if self.free else None

    def abandon(self, future, deadline):
        return self._real.abandon(future, deadline)


def test_a_page_waiting_for_its_extraction_is_not_fetched_again(settings: Settings) -> None:
    world = rt._world(settings)
    service = world.service
    threads = _Threads()
    world.runs._extractor_factory = lambda: Extractor(
        index=load_index(service.db), db=service.db, store=service.discovery_store, threads=threads,
        clock=world.clock.monotonic, now=world.clock,
    )
    documents = [site(number) for number in (1, 2, 3)]
    for document in documents:
        world.web.pages[document["url"]] = rt.page(document["url"])
    world.turn()
    world.at(rt.S)
    world.turn()
    world.finish(*documents)
    world.at(rt.S + timedelta(minutes=6))
    for _ in range(5):  # five turns of the job, some 40 s apart, every thread busy
        report = world.turn()
        world.clock.advance(40)

    pages = Counter(url for url, kind, _run in world.web.calls if kind == "page")
    assert pages == Counter(), "a page was downloaded for a thread that was not free"
    assert report["fetch"].get("extraction_busy")

    threads.free = True
    for _ in range(4):
        world.turn()
        world.clock.advance(40)

    pages = Counter(url for url, kind, _run in world.web.calls if kind == "page")
    assert set(pages) == {document["url"] for document in documents}
    assert max(pages.values()) == 1, dict(pages)
