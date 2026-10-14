"""A `robots.txt` our own clock cut is no answer of the site (step DS-2.3b; red team G-S2, N-2).

A fetch has one deadline for all its hops, and the `robots.txt` of every origin
a redirect leads to is read inside it. A read that failed for any reason but
the topic and the registers used to be kept as «unreachable» for an hour, in
the search file every pass and every owner reads. So a site that answered its
redirect just before the deadline made the `robots.txt` of the site it pointed
to time out -- and closed that site to the whole service for an hour, although
it never failed to answer; and the run's question, which reads the owner's
mode under `db.lock`, did the same to a site's own `robots.txt` whenever it
waited for the lock inside the deadline.

Now the deadline starts once the first question is answered; a `robots.txt`
is asked only while three of the ten seconds are left; and a read our
deadline, our pacer or our resolver ended keeps nothing -- the page ends with
that reason, and the next fetch asks again. What the site itself did -- a
5xx, a 429, a connection it refused or broke -- is still kept for an hour.

The made-up network of `tests/discovery/_fetch.py`: no socket, a clock that
moves only when a connection says so.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.discovery.fetcher import ROBOTS_MIN_SHARE, FetchError, HostPacer
from tests.discovery import _fetch as fake
from tests.discovery._fetch import SCOPE, Clock, Net, allow, redirect, response

EVIL = "93.184.216.34"
VICTIM = "93.184.216.35"
HTML = [("Content-Type", "text/html; charset=utf-8")]
PAGE = b"<html><head><title>News</title></head><body><p>Text</p></body></html>"
NOW = datetime(2026, 10, 14, 6, 0)
OPEN = "User-agent: *\nAllow: /\n"


def _robots(text: str = OPEN) -> bytes:
    return response(200, text.encode("utf-8"), headers=[("Content-Type", "text/plain")])


def _victim_page(net: Net, search_file, *, minutes: int = 1) -> str:
    """The next pass of the job, a little later: another owner's page on the victim's site. How it ended."""

    later = fake.fetcher(net, robots=None, search_file=search_file, now=lambda: NOW + timedelta(minutes=minutes))
    try:
        result = later.fetch("https://victim.example/news/2", kind="page", scope=SCOPE, permit=allow)
    except FetchError as error:
        return f"refused: {error.reason}"
    return f"fetched, status {result.status}, robots {result.robots}"


@pytest.fixture()
def net() -> Net:
    made = Net(Clock())
    made.name("evil.example", EVIL)
    made.name("victim.example", VICTIM)
    return made


# --- a redirect at the deadline --------------------------------------------------------------------


def test_a_redirect_at_the_deadline_does_not_close_the_site_it_points_to(net: Net) -> None:
    # The attacker's site: its robots.txt at once, its page's redirect 8.95 s later (after the pacer's second).
    net.serve(EVIL, _robots(), [(8.95, redirect("https://victim.example/news/1"))])
    # A healthy victim: its robots.txt in 0.2 s, then its page -- what the next pass reads.
    net.serve(VICTIM, [(0.2, _robots())], response(body=PAGE, headers=HTML), port=443)
    search_file = fake.store()

    with pytest.raises(FetchError) as first:
        fake.fetcher(net, robots=None, search_file=search_file, now=lambda: NOW).fetch(
            "http://evil.example/a", kind="page", scope=SCOPE, permit=allow
        )

    assert (first.value.reason, first.value.gate) == ("timeout", "network")
    # Too little time left to read it: the victim was not even asked, and nothing of it is kept.
    assert ("93.184.216.35", 443) not in net.connected
    assert search_file.robots_entry("https://victim.example", NOW) is None
    assert _victim_page(net, search_file) == "fetched, status 200, robots allowed"


def test_a_robots_txt_the_deadline_cuts_midway_is_kept_for_nobody(net: Net) -> None:
    """Five seconds left, a victim slow to answer: the read is cut by our clock, the site asked again next time."""

    net.serve(EVIL, _robots(), [(4.0, redirect("https://victim.example/news/1"))])
    net.serve(VICTIM, [(6.0, _robots())], [(0.2, _robots())], response(body=PAGE, headers=HTML), port=443)
    search_file = fake.store()

    with pytest.raises(FetchError) as first:
        fake.fetcher(net, robots=None, search_file=search_file, now=lambda: NOW).fetch(
            "http://evil.example/a", kind="page", scope=SCOPE, permit=allow
        )

    assert first.value.reason == "timeout"
    assert ("93.184.216.35", 443) in net.connected  # asked: five seconds were left
    assert search_file.robots_entry("https://victim.example", NOW) is None
    logged = [tuple(row) for row in search_file.conn.execute("SELECT kind, outcome, reason FROM fetch_log ORDER BY id")]
    assert ("robots", "failed", "timeout") in logged
    assert _victim_page(net, search_file) == "fetched, status 200, robots allowed"


def test_a_robots_txt_is_asked_only_while_its_share_of_the_deadline_is_left(net: Net) -> None:
    left = 10.0 * ROBOTS_MIN_SHARE
    # The redirect leaves a little more than the share (after the pacer's second): the victim is asked.
    net.serve(EVIL, _robots(), [(10.0 - 1.0 - left - 0.05, redirect("https://victim.example/news/1"))])
    net.serve(VICTIM, [(0.2, _robots())], response(body=PAGE, headers=HTML), port=443)
    search_file = fake.store()

    result = fake.fetcher(net, robots=None, search_file=search_file, now=lambda: NOW).fetch(
        "http://evil.example/a", kind="page", scope=SCOPE, permit=allow
    )

    assert result.ok and result.final_url == "https://victim.example/news/1"
    assert search_file.robots_entry("https://victim.example", NOW) is not None


# --- our own waits: the lock, the pacer, the resolver ----------------------------------------------


def test_a_wait_for_the_database_before_the_first_request_is_not_the_sites_time(net: Net) -> None:
    net.serve(EVIL, [(0.2, _robots())], response(body=PAGE, headers=HTML))
    net.name("news.example", EVIL)
    search_file = fake.store()
    waited: list[bool] = []

    def permit_after_a_wait() -> None:
        # The run's question reads the owner's mode under db.lock: the first time, another writer holds it 9.9 s.
        if not waited:
            waited.append(True)
            net.clock.advance(9.9)
        return None

    result = fake.fetcher(net, robots=None, search_file=search_file, now=lambda: NOW).fetch(
        "http://news.example/a", kind="page", scope=SCOPE, permit=permit_after_a_wait
    )

    assert result.ok and result.robots == "allowed"
    kept = search_file.robots_entry("http://news.example", NOW)
    assert kept is not None and kept.http_status == 200


def test_a_wait_for_the_database_between_two_hops_keeps_nothing(net: Net) -> None:
    """A later question that waits spends the deadline: the read it cuts is ours, not the victim's."""

    net.serve(EVIL, _robots(), redirect("https://victim.example/news/1"))
    net.serve(VICTIM, [(0.2, _robots())], response(body=PAGE, headers=HTML), port=443)
    search_file = fake.store()
    asked: list[int] = []

    def permit() -> None:
        asked.append(1)
        if len(asked) == 3:  # the question before the victim's hop
            net.clock.advance(8.5)
        return None

    with pytest.raises(FetchError) as first:
        fake.fetcher(net, robots=None, search_file=search_file, now=lambda: NOW).fetch(
            "http://evil.example/a", kind="page", scope=SCOPE, permit=permit
        )

    assert first.value.reason == "timeout"
    assert search_file.robots_entry("https://victim.example", NOW) is None
    assert _victim_page(net, search_file) == "fetched, status 200, robots allowed"


def test_a_robots_txt_our_pacer_cannot_fit_in_is_kept_for_nobody(net: Net) -> None:
    pacer = HostPacer()
    for _ in range(12):  # other fetches took the victim's next twelve seconds
        pacer.reserve("victim.example", now=net.clock(), deadline=net.clock() + 60.0)
    net.serve(EVIL, _robots(), redirect("https://victim.example/news/1"))
    search_file = fake.store()

    with pytest.raises(FetchError) as first:
        fake.fetcher(net, robots=None, search_file=search_file, pacer=pacer, now=lambda: NOW).fetch(
            "http://evil.example/a", kind="page", scope=SCOPE, permit=allow
        )

    assert first.value.reason == "rate_limited"
    assert ("93.184.216.35", 443) not in net.connected
    assert search_file.robots_entry("https://victim.example", NOW) is None


def test_a_robots_txt_our_resolver_could_not_answer_in_time_is_kept_for_nobody(net: Net) -> None:
    """The second lookup of the name -- the robots read's -- hangs past the deadline (the resolver's own timeout)."""

    net.serve(EVIL, _robots())
    lookups: list[str] = []

    def slow_resolver(host: str, port: int):
        lookups.append(host)
        if len(lookups) == 2:
            net.clock.advance(11.0)
        return Net.resolve(net, host, port)

    net.resolve = slow_resolver  # type: ignore[method-assign]
    search_file = fake.store()

    with pytest.raises(FetchError) as first:
        fake.fetcher(net, robots=None, search_file=search_file, now=lambda: NOW).fetch(
            "http://evil.example/a", kind="page", scope=SCOPE, permit=allow
        )

    assert first.value.reason == "timeout"
    assert search_file.robots_entry("http://evil.example", NOW) is None


# --- what the site did is still its answer ------------------------------------------------------


@pytest.mark.parametrize(
    "answer",
    [
        response(503, b"", reason="Unavailable", headers=[]),
        response(429, b"", reason="Too Many", headers=[]),
        b"",  # a connection it closed without a word
        b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nTransfer-Encoding: chunked\r\n\r\n-1\r\n",
    ],
)
def test_what_the_site_answered_closes_it_for_an_hour(net: Net, answer: bytes) -> None:
    net.name("news.example", EVIL)
    net.serve(EVIL, answer)
    search_file = fake.store()

    with pytest.raises(FetchError) as first:
        fake.fetcher(net, robots=None, search_file=search_file, now=lambda: NOW).fetch(
            "http://news.example/a", kind="page", scope=SCOPE, permit=allow
        )
    kept = search_file.robots_entry("http://news.example", NOW)

    assert first.value.reason == "robots_unreachable"
    assert kept is not None and kept.expires_at == NOW + timedelta(hours=1)


def test_a_connection_the_site_refused_closes_it_for_an_hour(net: Net) -> None:
    net.name("news.example", EVIL)
    net.refused.add(EVIL)
    search_file = fake.store()

    with pytest.raises(FetchError) as first:
        fake.fetcher(net, robots=None, search_file=search_file, now=lambda: NOW).fetch(
            "http://news.example/a", kind="page", scope=SCOPE, permit=allow
        )

    assert first.value.reason == "robots_unreachable"
    assert search_file.robots_entry("http://news.example", NOW) is not None
