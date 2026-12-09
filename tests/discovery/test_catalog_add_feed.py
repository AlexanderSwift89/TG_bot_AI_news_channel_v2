"""«Добавить свой» and the address a moderator knows: a feed, a section, an article (step DS-2.8; G-S2 P-7).

Finding P-7 of the red team of gate G-S2 (role 2). A moderator who knows a
site's feed pastes its address into «Добавить свой источник» -- the most natural
thing to do, and what the administrator's list of wave 0b (`source_feeds`)
taught them. `site_address` made every path a section and appended a slash:
`…/export/news.rss` became the section `…/export/news.rss/`. The machine probed
that «page», then the typical paths of the origin and the news sitemaps -- never
the address the moderator gave; a feed off those paths ended «Без ленты», and
the runs searched a section that does not exist with `site:`. An article's link
became a section of one page the same way.

Now (`owner_address`): a file -- `news.rss`, `rss.xml`, `export.php` -- is its
site's source with the address as its first guess of a feed; an article is its
site's; a section stays a section, and given without its closing slash it is
tried as a feed first. A first guess that is no feed sends the source to its
page, as any source starts.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.discovery import catalog as cat
from tests.discovery.test_catalog import RSS_TYPE, _quiet, answer, home, rss, world  # noqa: F401

PORTAL = "portal.example.test"
FEED = f"https://{PORTAL}/export/news.rss"


def _settle(world, host: str) -> cat.CatalogSource:  # noqa: F811 - the fixture's name
    for _ in range(12):
        row = world.by_host(host)
        if row.state not in cat.PENDING_STATES:
            return row
        world.step(row)
    return world.by_host(host)


@pytest.mark.parametrize(
    ("typed", "url", "feed_url"),
    [
        ("portal.example.test", "https://portal.example.test/", None),
        ("https://portal.example.test/", "https://portal.example.test/", None),
        ("portal.example.test/auto/", "https://portal.example.test/auto/", None),
        # A section given without its slash: tried as a feed first, a section still.
        ("portal.example.test/auto", "https://portal.example.test/auto/", "https://portal.example.test/auto"),
        ("portal.example.test/rss", "https://portal.example.test/rss/", "https://portal.example.test/rss"),
        # A file: the site's, the address as given its first guess, the query kept.
        (FEED, "https://portal.example.test/", FEED),
        ("http://www.portal.example.test/feed/rss.xml", "http://portal.example.test/", "http://portal.example.test/feed/rss.xml"),
        (
            "portal.example.test/index.php?format=feed&type=rss",
            "https://portal.example.test/",
            "https://portal.example.test/index.php?format=feed&type=rss",
        ),
        # An article: the site's, and no guess.
        ("portal.example.test/news/12345-novaya-ipoteka.html", "https://portal.example.test/", None),
        ("portal.example.test/news/2026/10/14/ipoteka", "https://portal.example.test/", None),
        ("portal.example.test/realty/kak-vybrat-novostroyku-v-kazani", "https://portal.example.test/", None),
        ("portal.example.test/news/1234567", "https://portal.example.test/", None),
    ],
)
def test_the_owners_address_is_read_as_a_site_a_section_a_feed_or_an_article(typed: str, url: str, feed_url: str | None) -> None:
    found = cat.owner_address(typed)
    assert found is not None
    assert (found.url, found.host, found.feed_url) == (url, PORTAL, feed_url)


def test_an_address_that_is_no_sites_is_still_refused() -> None:
    for typed in ("", "not an address", "ftp://portal.example.test/rss.xml", "https://user:pass@portal.example.test/rss.xml", "10.0.0.1/rss"):
        assert cat.owner_address(typed) is None, typed


def test_a_feed_address_the_moderator_adds_is_read_as_their_feed(world) -> None:  # noqa: F811
    _quiet(world)
    world.fetcher.serve(FEED, answer(FEED, rss(timedelta(hours=3), link=f"https://{PORTAL}/news/"), media=RSS_TYPE))

    added = world.add(FEED)
    assert (added.url, added.state, added.feed_url, added.feed_kind) == (f"https://{PORTAL}/", cat.STATE_PROBING, FEED, cat.FEED_KIND_OWNER)

    settled = _settle(world, PORTAL)
    assert (settled.state, settled.feed_url) == (cat.STATE_ACTIVE, FEED), world.fetcher.urls()
    # One fetch: the feed the moderator gave, before any page or typical path.
    assert world.fetcher.urls() == [FEED]


def test_an_address_that_is_no_feed_sends_the_source_to_its_page_as_any_source(world) -> None:  # noqa: F811
    _quiet(world)
    page = f"https://{PORTAL}/"
    announced = f"https://{PORTAL}/announced.xml"
    world.fetcher.serve(page, answer(page, home(feeds=(announced,))))
    world.fetcher.serve(announced, answer(announced, rss(timedelta(hours=2)), media=RSS_TYPE))

    world.add(f"{PORTAL}/export/news.rss")

    settled = _settle(world, PORTAL)
    assert (settled.state, settled.feed_url, settled.feed_kind) == (cat.STATE_ACTIVE, announced, cat.FEED_KIND_ALTERNATE)
    assert world.fetcher.urls() == [FEED, page, announced]


def test_a_section_given_without_its_slash_stays_a_section(world) -> None:  # noqa: F811
    _quiet(world)

    world.add(f"{PORTAL}/auto")

    settled = _settle(world, PORTAL)
    # Neither the address nor the page answered: the section stays, searched with `site:`.
    assert (settled.url, settled.state) == (f"https://{PORTAL}/auto/", cat.STATE_NO_FEED)
    assert world.fetcher.urls()[:2] == [f"https://{PORTAL}/auto", f"https://{PORTAL}/auto/"]


def test_an_articles_link_adds_its_site(world) -> None:  # noqa: F811
    _quiet(world)

    added = world.add(f"https://{PORTAL}/news/12345-novaya-ipoteka.html")

    assert (added.url, added.state, added.feed_url) == (f"https://{PORTAL}/", cat.STATE_CANDIDATE, None)


def test_the_feed_of_a_site_already_in_the_catalogue_is_no_second_source(world) -> None:  # noqa: F811
    _quiet(world)
    world.add(PORTAL)

    again, new = world.desk.add_source(world.owner, "housing", FEED, actor="moderator:test")

    assert new is False and again.url == f"https://{PORTAL}/"
    assert len([row for row in world.rows() if row.host == PORTAL]) == 1
