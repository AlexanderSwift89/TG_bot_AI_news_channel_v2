"""A feed within its 10 MiB costs memory in proportion to it, attributes included (step DS-2.5; red team G-S2, N-6).

`parse_feed` streams a feed and drops each entry once read, so its memory is
meant to be one entry's. An element's attributes are not an entry: expat
collects all of them, and the pure-Python `XMLParser` of `defusedxml` turns
them into a list and a dict -- keeping every name in a cache of its own --
before the element is handed over. Ten mebibytes of ` aN=""` on one element
are about 960 000 attributes and a quarter of a gigabyte. A tag that could
carry `MAX_TAG_ATTRIBUTES` is refused before the parse now (`xml_refused`),
whatever its quoted values hold, and past `MAX_ATTRIBUTES` in the whole body
the feed is read no further; a news sitemap is read under the same two rules.
"""

from __future__ import annotations

import time
import tracemalloc
from datetime import datetime

import pytest

from app.discovery.catalog import SitemapError, read_sitemap
from app.discovery.feeds import MAX_ATTRIBUTES, MAX_TAG_ATTRIBUTES, FeedError, crowded_tag, parse_feed
from app.discovery.fetcher import FEED_BYTES, PAGE_BYTES
from app.discovery.policy.index import EMPTY_INDEX
from app.discovery.policy.material_level import MaterialGate

MIB = 1024 * 1024
NOW = datetime(2026, 10, 14)


def _fill(limit: int, head: bytes, unit, tail: bytes) -> bytes:
    """`head`, `unit(n)` for n = 0, 1, ... while the body stays within `limit`, `tail`."""

    body = bytearray(head)
    number = 0
    while len(body) < limit - len(tail) - 64:
        body += unit(number)
        number += 1
    return bytes(body + tail)


def _parse(body: bytes):
    return parse_feed(body, base_url="https://news.example/rss", index=EMPTY_INDEX, gate=MaterialGate(EMPTY_INDEX), now=NOW)


def _peak(read) -> tuple[int, object]:
    """The peak of Python's memory while `read()` runs, and what it returned or raised."""

    tracemalloc.start()
    try:
        try:
            outcome: object = read()
        except (FeedError, SitemapError) as error:
            outcome = error
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return peak, outcome


def _item(attributes: str = "") -> str:
    return f"<item{attributes}><title>Новость</title><link>https://news.example/1</link></item>"


# --- one tag crowded with attributes -----------------------------------------------------------------


@pytest.mark.parametrize(
    "unit",
    [
        lambda n: b' a%d=""' % n,  # the red team's
        lambda n: b' a%d=">"' % n,  # a `>` in every value: a scan that stops at the first `>` sees short tags
        lambda n: b" a%d = ''" % n,  # single quotes, spaces around `=`
        lambda n: b' x:a%d="1"' % n,  # namespaced
    ],
    ids=["empty_values", "gt_in_values", "single_quotes", "namespaced"],
)
def test_a_feed_of_one_crowded_tag_is_refused_before_it_is_parsed(unit) -> None:
    body = _fill(FEED_BYTES, b"<rss><channel><x", unit, b"/></channel></rss>")
    assert len(body) <= FEED_BYTES

    peak, outcome = _peak(lambda: _parse(body))

    assert isinstance(outcome, FeedError) and outcome.reason == "xml_refused"
    assert peak <= 8 * MIB, f"a {len(body) / MIB:.0f} MiB feed took {peak / MIB:.0f} MiB of Python memory at its peak"


def test_a_tag_just_under_the_ceiling_is_parsed() -> None:
    attributes = "".join(f' a{number}=""' for number in range(MAX_TAG_ATTRIBUTES - 1))
    body = f"<rss><channel>{_item(attributes)}</channel></rss>".encode()

    assert not crowded_tag(body)
    assert _parse(body).read == 1
    assert crowded_tag(body.replace(b"<item a0", b'<item b="" a0'))


# --- attributes spread over the elements of a feed ----------------------------------------------------


def test_crowded_entries_are_read_up_to_the_ceiling_of_the_feed() -> None:
    """Tags of 4 000 attributes each inside one entry, kept until it ends: read to `MAX_ATTRIBUTES`, no further."""

    tag = b"<x " + b" ".join(b'a%d=""' % number for number in range(4000)) + b"/>"
    body = _fill(FEED_BYTES, b"<rss><channel><item>", lambda _n: tag, b"</item></channel></rss>")

    peak, outcome = _peak(lambda: _parse(body))

    assert not isinstance(outcome, FeedError) and outcome.truncated
    assert peak <= 16 * MIB, f"{peak / MIB:.0f} MiB at the peak"


def test_a_new_name_on_every_entry_fills_no_cache_past_the_ceiling() -> None:
    """The parser keeps every attribute name it saw: entries dropped once read still leave theirs."""

    body = _fill(FEED_BYTES, b"<rss><channel>", lambda number: b'<item a%d=""/>' % number, b"</channel></rss>")

    peak, outcome = _peak(lambda: _parse(body))

    assert not isinstance(outcome, FeedError) and outcome.truncated
    assert peak <= 16 * MIB, f"{peak / MIB:.0f} MiB at the peak"


def test_a_feed_with_attributes_on_every_entry_is_read_whole() -> None:
    """The ceiling is ten attributes an entry for the most entries a feed is read for: a real feed stays under it."""

    entry = (
        '<item><title>Новость</title><link>https://news.example/{0}</link><guid isPermaLink="false">id-{0}</guid>'
        '<enclosure url="https://news.example/{0}.jpg" length="1" type="image/jpeg"/>'
        '<category domain="https://news.example/c">Город</category></item>'
    )
    body = ("<rss><channel>" + "".join(entry.format(number) for number in range(2000)) + "</channel></rss>").encode()

    parsed = _parse(body)

    assert (parsed.read, parsed.truncated) == (2000, False)
    assert MAX_ATTRIBUTES >= 10 * 5000


# --- what is not a crowded tag ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        # Escaped HTML in a description: long, with `>` and some `=`, and no raw `<`.
        b"<rss><channel><item><description>"
        + b"&lt;a href=&quot;https://news.example/&quot;&gt;link&lt;/a&gt; text " * 4000
        + b"</description></item></channel></rss>",
        # CDATA full of `=`: no start tag of the feed's.
        b"<rss><channel><item><description><![CDATA[" + b"x=1 " * 6000 + b"]]></description></item></channel></rss>",
        # A long text after an end tag.
        b"<rss><channel><item><title>t</title>" + b"a=b " * 3000 + b"</item></channel></rss>",
    ],
    ids=["escaped_html", "cdata", "text_after_an_end_tag"],
)
def test_long_texts_are_no_crowded_tags(body: bytes) -> None:
    assert not crowded_tag(body)


def test_the_scan_is_linear_on_runs_just_short_of_the_ceiling() -> None:
    run = b"<x" + b" " * (5 * MAX_TAG_ATTRIBUTES - 3)
    body = (run * (FEED_BYTES // len(run)))[:FEED_BYTES]

    started = time.perf_counter()
    assert not crowded_tag(body)
    assert time.perf_counter() - started < 1.0


# --- a news sitemap, under the same rules -----------------------------------------------------------------


def test_a_sitemap_of_one_crowded_tag_is_refused() -> None:
    body = _fill(PAGE_BYTES, b"<urlset><x", lambda n: b' a%d=">"' % n, b"/></urlset>")

    peak, outcome = _peak(lambda: read_sitemap(body, now=NOW))

    assert isinstance(outcome, SitemapError) and outcome.reason == "xml_refused"
    assert peak <= 8 * MIB


def test_a_sitemap_with_a_new_attribute_name_on_every_url_stops_at_the_ceiling() -> None:
    body = _fill(PAGE_BYTES, b"<urlset>", lambda number: b'<url a%d=""/>' % number, b"</urlset>")

    peak, outcome = _peak(lambda: read_sitemap(body, now=NOW))

    assert not isinstance(outcome, SitemapError)
    assert peak <= 16 * MIB, f"{peak / MIB:.0f} MiB at the peak"
