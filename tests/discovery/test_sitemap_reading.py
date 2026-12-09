"""A news sitemap is read in time linear in its body, whatever its shape (step DS-2.8; red team G-S2, N-1).

`app.discovery.catalog.read_sitemap` reads what the catalogue fetched as a
sitemap (at most 2 MiB and 250 000 elements) on the single thread of the
`discovery` job, where a minute of CPU holds every owner's cut, sends, polls
and fetches. Two of its steps used to scan what was read before for every new
element: a look up the stack for a `<news>` around each publication date, and
the removal of an `<url>` by a search through the children never removed.
Each timing reads hostile bodies in a child process that is killed when it
does not finish, so the suite never waits for a quadratic loop.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.discovery.catalog import SitemapError, read_sitemap

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 10, 14, 6, 0)
SITEMAP_LIMIT = 2 * 1024 * 1024
SECONDS = 1.0

NEWS = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:news="http://www.google.com/schemas/sitemap-news/0.9"'


def _url(number: int, at: datetime) -> str:
    return (
        f"<url><loc>https://news.example/n/{number}</loc><news:news><news:publication><news:name>N</news:name>"
        f"<news:language>ru</news:language></news:publication>"
        f"<news:publication_date>{at.strftime('%Y-%m-%dT%H:%M:%S+00:00')}</news:publication_date>"
        f"<news:title>T {number}</news:title></news:news></url>"
    )


# --- what is read ---------------------------------------------------------------------------------


def test_a_news_sitemap_counts_its_dated_articles_and_the_newest() -> None:
    body = f"<urlset {NEWS}>" + "".join(_url(number, NOW - timedelta(hours=number)) for number in range(1, 1001)) + "</urlset>"

    view = read_sitemap(body.encode(), now=NOW)

    assert (view.index, view.articles, view.newest, view.children) == (False, 1000, NOW - timedelta(hours=1), ())


def test_a_date_outside_a_news_element_is_no_article() -> None:
    body = f"<urlset {NEWS}><url><loc>https://news.example/1</loc><publication_date>2026-10-14</publication_date></url></urlset>"

    assert read_sitemap(body.encode(), now=NOW).articles == 0


def test_an_index_names_its_news_sitemaps_five_at_most() -> None:
    entries = "".join(
        f"<sitemap><loc>https://site.example/{kind}-{number}.xml</loc><lastmod>2026-10-14</lastmod></sitemap>"
        for number in range(8)
        for kind in ("pages", "news")
    )
    body = f'<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{entries}</sitemapindex>'

    view = read_sitemap(body.encode(), now=NOW)

    assert view.index and view.children == tuple(f"https://site.example/news-{number}.xml" for number in range(5))


@pytest.mark.parametrize("depth", [31, 32, 200])
def test_a_body_nested_deeper_than_a_sitemap_is_refused(depth: int) -> None:
    body = b"<urlset>" + b"<a>" * depth + b"</a>" * depth + b"</urlset>"

    if depth + 1 <= 32:
        assert read_sitemap(body, now=NOW).articles == 0
    else:
        with pytest.raises(SitemapError) as caught:
            read_sitemap(body, now=NOW)
        assert caught.value.reason == "xml_malformed"


# --- how long it takes ------------------------------------------------------------------------------


def _fill(head: str, unit: str, tail: str = "") -> str:
    """`head`, `unit` as many times as fits in the sitemap's limit, `tail` -- as Python source of the bytes."""

    return f"_fill({head!r}, {unit!r}, {tail!r})"


HOSTILE = {
    # The red team's: 8 000 nested elements and 8 000 news dates (17 s measured), 40 000 children that are
    # not `url` before 40 000 that are (9.6 s).
    "deep_then_dates": 'b"<urlset>" + b"<a>" * 8000 + b"<publication_date/>" * 8000',
    "unremoved_then_urls": 'b"<urlset>" + b"<x/>" * 40000 + b"<url/>" * 40000 + b"</urlset>"',
    # Two mebibytes each, read to the element limit or to the end.
    "empty_children": _fill("<urlset>", "<x/>", "</urlset>"),
    "wide_url": _fill("<urlset><url>", "<x/>", "</url></urlset>"),
    "nested_31_repeated": _fill("<urlset>", "<a>" * 30 + "</a>" * 30, "</urlset>"),
    "dates_in_news": _fill("<urlset><url><news>", "<publication_date>2026-10-14T05:00:00+00:00</publication_date>", "</news></url></urlset>"),
    "index_of_news": _fill("<sitemapindex>", "<sitemap><loc>https://a.example/news/1.xml</loc></sitemap>", "</sitemapindex>"),
}


def _times_in_child(cases: dict[str, str]) -> dict[str, float] | None:
    """Each body read in one child process, apart: seconds by case, or `None` when the child had to be killed."""

    code = textwrap.dedent(
        f"""
        import gc
        import time
        from datetime import datetime
        from app.discovery.catalog import SitemapError, read_sitemap

        def _fill(head, unit, tail=""):
            head, unit, tail = head.encode(), unit.encode(), tail.encode()
            return head + unit * (({SITEMAP_LIMIT} - len(head) - len(tail)) // len(unit)) + tail

        for name, make in {cases!r}.items():
            body = eval(make)
            assert len(body) <= {SITEMAP_LIMIT}
            gc.collect()
            started = time.perf_counter()
            try:
                read_sitemap(body, now=datetime(2026, 10, 14, 6, 0))
            except SitemapError:
                pass
            print(name, time.perf_counter() - started, flush=True)
        """
    )
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    try:
        done = subprocess.run(
            [sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30.0
        )
    except subprocess.TimeoutExpired:
        return None
    assert done.returncode == 0, done.stderr
    return {name: float(seconds) for name, seconds in (line.split() for line in done.stdout.splitlines())}


def test_hostile_sitemaps_within_the_limit_are_read_in_linear_time() -> None:
    times = _times_in_child(HOSTILE)

    assert times is not None, "reading the hostile sitemaps took more than 30 s: a step is quadratic again"
    slow = {name: round(seconds, 2) for name, seconds in times.items() if seconds > SECONDS}
    assert not slow, f"read_sitemap took more than {SECONDS} s on a body of at most 2 MiB: {slow}"
