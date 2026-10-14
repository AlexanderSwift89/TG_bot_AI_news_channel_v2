"""What the fetcher's journals say of a refused address (step DS-2.3a; red team G-S2, N-7 and N-8).

N-7. `08` T2-KEY: an address with `user:secret@` is refused (`credentials_in_url`)
and its userinfo never reaches a log. `fetch_log.url` kept every address but a
policy gate's, so the refused one was written as it came. It is written as
`redact_url` writes it now, and what is no web address keeps its hash alone.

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


# --- N-7: what the fetch log keeps of an address --------------------------------------------------


def _logged(search_file) -> list[str | None]:
    return [row["url"] for row in search_file.conn.execute("SELECT url FROM fetch_log ORDER BY id")]


def test_the_fetch_log_keeps_no_userinfo_of_a_refused_address() -> None:
    net = Net(Clock())
    net.name("news.example", fake.PUBLIC_V4)
    search_file = fake.store()

    with pytest.raises(FetchError) as caught:
        fake.fetcher(net, search_file=search_file).fetch(
            "https://editor:s3cret-token@news.example/a", kind="page", scope=SCOPE, permit=allow
        )

    assert caught.value.reason == "credentials_in_url"
    assert _logged(search_file) == ["https://***@news.example/a"]
    assert net.resolved == [] and net.connected == []


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("ftp://editor:s3cret-token@news.example/a", "scheme_not_allowed"),
        ("https://editor:s3cret-token@news.example/a\r\nX-Injected: 1", "bad_url"),
        ("https://editor:s3cret-token@news.example:99999/a", "bad_url"),
        ("javascript:alert('s3cret-token')", "scheme_not_allowed"),
    ],
)
def test_what_is_no_web_address_keeps_its_hash_alone(url: str, reason: str) -> None:
    search_file = fake.store()

    with pytest.raises(FetchError) as caught:
        fake.fetcher(Net(Clock()), search_file=search_file).fetch(url, kind="page", scope=SCOPE, permit=allow)
    row = search_file.conn.execute("SELECT url, url_sha256, reason FROM fetch_log").fetchone()

    assert caught.value.reason == reason
    assert (row["url"], row["reason"]) == (None, reason) and len(row["url_sha256"]) == 64


def test_a_key_in_the_query_of_a_fetched_page_is_not_logged() -> None:
    net = Net(Clock())
    net.name("news.example", fake.PUBLIC_V4)
    net.serve(fake.PUBLIC_V4, fake.response(), port=443)
    search_file = fake.store()

    fake.fetcher(net, search_file=search_file).fetch(
        "https://news.example/a?apikey=s3cret-token&id=7", kind="page", scope=SCOPE, permit=allow
    )

    [logged] = _logged(search_file)
    assert logged is not None and "s3cret-token" not in logged and logged.startswith("https://news.example/a?")
    assert "id=7" in logged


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
