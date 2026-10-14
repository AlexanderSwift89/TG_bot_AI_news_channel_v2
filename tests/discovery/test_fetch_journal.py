"""What the fetcher's journals say of a refused address (step DS-2.3a; red team G-S2, N-7 and N-8).

N-8. A name that resolves inward is refused by the address gate -- and it was
refused as a site whose `robots.txt` could not be read: the `robots.txt` of its
origin was asked first, that read was refused inward, and its failure read as
an unreachable site. The page's journal said `robots_unreachable`, the origin
was kept as unreachable for an hour, and a catalogue's source on that name was
tried again an hour and six hours later instead of being refused. The hop's
own name is resolved and checked before its `robots.txt` now.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.config import Settings
from app.discovery import catalog as cat
from app.discovery.fetcher import FetchError
from app.discovery.policy.index import load_index
from tests.discovery import _fetch as fake
from tests.discovery._fetch import SCOPE, Clock, Net, allow
from tests.discovery.test_catalog import BUILDER, NOW, World, _quiet, _world


@pytest.fixture()
def world(settings: Settings) -> World:
    return _world(settings)


# --- N-8: a name that resolves inward --------------------------------------------------------------


def test_a_name_that_resolves_inward_is_journaled_as_inward() -> None:
    net = Net(Clock())
    net.name("intranet.example", "10.0.0.5")
    db, search_file = fake.database(), fake.store()

    with pytest.raises(FetchError) as caught:
        fake.fetcher(net, robots=None, db=db, search_file=search_file, now=lambda: NOW).fetch(
            "https://intranet.example/admin", kind="page", scope=SCOPE, permit=allow
        )
    page_row = db.conn.execute("SELECT error, robots FROM discovery_queries").fetchone()
    logged = [tuple(row) for row in search_file.conn.execute("SELECT kind, reason FROM fetch_log ORDER BY id")]

    assert net.connected == []  # no SSRF: nothing was connected to
    assert (caught.value.reason, caught.value.gate) == ("private", "address")
    assert tuple(page_row) == ("private", None)
    # One lookup, no request for robots.txt, and nothing kept of the origin.
    assert net.resolved == ["intranet.example"]
    assert logged == [("page", "private")]
    assert search_file.robots_entry("https://intranet.example", NOW) is None


def test_a_name_without_an_address_fails_as_one_not_as_its_robots_txt() -> None:
    net = Net(Clock())
    search_file = fake.store()

    with pytest.raises(FetchError) as caught:
        fake.fetcher(net, robots=None, search_file=search_file, now=lambda: NOW).fetch(
            "https://gone.example/news/1", kind="page", scope=SCOPE, permit=allow
        )

    assert caught.value.reason == "dns_failed"
    assert search_file.robots_entry("https://gone.example", NOW) is None


def test_a_catalogue_source_whose_name_resolves_inward_is_refused_not_tried_again(world: World) -> None:
    _quiet(world)
    net = fake.Net(fake.Clock())
    net.name(BUILDER, "10.0.0.5")
    fetcher = fake.fetcher(
        net, db=world.service.db, search_file=world.service.discovery_store, index=load_index(world.service.db), robots=None
    )
    source = world.add(BUILDER)

    assert world.desk.step(source, fetcher) == cat.STATE_REFUSED
    refused = world.by_host(BUILDER)
    assert (refused.state, refused.error, refused.failures) == (cat.STATE_REFUSED, "private", 0)
    assert refused.next_check_at == (NOW + cat.RECHECK).isoformat()
    assert net.connected == []


def test_a_robots_txt_that_redirects_inward_still_closes_its_site_for_an_hour() -> None:
    """The site's own answer for its `robots.txt`, not the page's address: unreachable, kept an hour."""

    net = Net(Clock())
    net.name("news.example", fake.PUBLIC_V4)
    net.serve(fake.PUBLIC_V4, fake.redirect("http://169.254.169.254/latest/meta-data/"))
    search_file = fake.store()

    with pytest.raises(FetchError) as caught:
        fake.fetcher(net, robots=None, search_file=search_file, now=lambda: NOW).fetch(
            "http://news.example/news/1", kind="page", scope=SCOPE, permit=allow
        )
    kept = search_file.robots_entry("http://news.example", NOW)

    assert caught.value.reason == "robots_unreachable"
    assert kept is not None and kept.http_status is None and kept.expires_at == NOW + timedelta(hours=1)
    assert net.connected == [(fake.PUBLIC_V4, 80)]
