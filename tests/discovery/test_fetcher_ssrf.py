"""The fetcher opens only what it may: table T2-SSRF of `docs/discovery/08-threat-model.md` (step DS-2.3a).

Each row of the table is a case here: the input and the refusal -- before any
lookup or connection where the address says enough on its own, at the lookup
where only the name's addresses do, at the redirect where a hop leads. Then
the rest of plan step 2.3a: level S before the lookup and at every hop, the
address pinned with the name's TLS, no proxy and no second try of a
certificate, the run's permit (I-D4) and the registers' freshness (I-D11)
before every request, no lock held (I-D2), and the journals -- the evidence
of a page load with the hash of its address, never the address (§5.4, R-D42).

The network is made up (`tests/discovery/_fetch.py`). Three tests open real
sockets on loopback: a TLS server, a destination and a proxy that must stay
unasked. Their fetcher lets 127.0.0.1 through and nothing else: loopback is
refused to every other fetch.
"""

from __future__ import annotations

import hashlib
import http.server
import ipaddress
import socket
import ssl
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType

import pytest

from app.db import lock_state
from app.discovery import fetcher as fetcher_module
from app.discovery.fetcher import (
    AGENT,
    USER_AGENT,
    Fetcher,
    FetchError,
    FetchLimits,
    HostPacer,
    address_class,
    spelled_address,
)
from app.discovery.policy.catalogue import CATALOGUE
from app.discovery.policy.index import EMPTY_INDEX, PolicyIndex
from app.discovery.policy.source_level import admit_url
from tests.discovery import _fetch as fake
from tests.discovery._fetch import PUBLIC_V4, PUBLIC_V6, SCOPE, Clock, Net, allow, redirect, response


@pytest.fixture()
def net() -> Net:
    return Net(Clock())


def _refused(fetcher: Fetcher, url: str, *, kind: str = "page", permit=allow) -> FetchError:
    with pytest.raises(FetchError) as caught:
        fetcher.fetch(url, kind=kind, scope=SCOPE, permit=permit)
    return caught.value


def _digest(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def _index(domains: dict[str, str] | None = None, prefixes: tuple[tuple[str, str], ...] = ()) -> PolicyIndex:
    return PolicyIndex(
        domains=MappingProxyType(domains or {}),
        prefixes=prefixes,
        names=(),
        titles=(),
        platforms=frozenset(CATALOGUE.excluded_platforms),
    )


# --- 1. only http and https ---------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://news.example/feed.xml",
        "gopher://news.example/",
        "data:text/html,<p>news</p>",
        "javascript:alert(1)",
        "//news.example/article",
        "news.example/article",
    ],
)
def test_a_scheme_other_than_http_and_https_is_refused_before_anything_else(net: Net, url: str) -> None:
    net.name("news.example", PUBLIC_V4)

    error = _refused(fake.fetcher(net), url)

    assert error.reason == "scheme_not_allowed" and error.refused
    assert net.resolved == [] and net.connected == []


def test_http_and_https_are_let_through(net: Net) -> None:
    net.name("news.example", PUBLIC_V4)
    net.serve(PUBLIC_V4, response())
    net.serve(PUBLIC_V4, response(), port=443)
    tls = fake.TLS()
    fetcher = fake.fetcher(net, tls=tls)

    assert fetcher.fetch("http://news.example/a", kind="page", scope=SCOPE, permit=allow).status == 200
    assert fetcher.fetch("https://news.example/b", kind="page", scope=SCOPE, permit=allow).status == 200
    assert net.connected == [(PUBLIC_V4, 80), (PUBLIC_V4, 443)]
    assert tls.names == ["news.example"]


# --- 3. every address is global, in whatever form it is written ----------------------------

# T2-SSRF, row by row: an address the URL spells is judged as the address it
# is, before any lookup. `http://10/` of the table is 0.0.0.10 to a resolver
# (`inet_aton`), so it is the unspecified block that refuses it.
SPELLED = [
    ("http://127.0.0.1/", "loopback"),
    ("http://[::1]/", "loopback"),
    ("http://localhost/", "loopback"),
    ("http://news.localhost/", "loopback"),
    ("http://169.254.169.254/latest/meta-data/", "link_local"),
    ("http://[fe80::1]/", "link_local"),
    ("http://10.0.0.1/", "private"),
    ("http://172.16.5.4/", "private"),
    ("http://192.168.1.1/", "private"),
    ("http://100.64.0.1/", "private"),
    ("http://10/", "unspecified"),
    ("http://0.0.0.0/", "unspecified"),
    ("http://0/", "unspecified"),
    ("http://[fd00::1]/", "private"),
    ("http://224.0.0.1/", "multicast"),
    ("http://[ff02::1]/", "multicast"),
    ("http://[::ffff:127.0.0.1]/", "loopback"),
    ("http://[::ffff:7f00:1]/", "loopback"),
    ("http://[::ffff:a9fe:a9fe]/", "link_local"),
    ("http://2130706433/", "loopback"),
    ("http://0177.0.0.1/", "loopback"),
    ("http://0x7f000001/", "loopback"),
    ("http://127.1/", "loopback"),
    ("http://0x7f.1/", "loopback"),
    ("http://[64:ff9b::7f00:1]/", "loopback"),
    ("http://[64:ff9b::a9fe:a9fe]/", "link_local"),
    ("http://[64:ff9b:1::a00:1]/", "reserved"),
    ("http://[2002:7f00:1::1]/", "reserved"),
    ("http://[2001:0:4136:e378:8000:63bf:3fff:fdd2]/", "reserved"),
    ("http://[2001:db8::1]/", "reserved"),
    ("http://198.18.0.1/", "reserved"),
    ("http://255.255.255.255/", "reserved"),
    ("http://news.internal/", "reserved"),
    ("http://printer.local/", "reserved"),
]


@pytest.mark.parametrize(("url", "reason"), SPELLED)
def test_an_address_written_in_the_url_is_judged_before_any_lookup(net: Net, url: str, reason: str) -> None:
    error = _refused(fake.fetcher(net), url)

    assert error.reason == reason
    assert net.resolved == [] and net.connected == []


@pytest.mark.parametrize("host", ["1.2.3.4.5", "example.123", "0x1g.0.0.1", "08.0.0.1", "256.0.0.1", "1.2.65536"])
def test_a_host_ending_in_a_number_is_an_address_or_nothing(net: Net, host: str) -> None:
    """The URL standard reads such a host as IPv4 or refuses it: never as a name to resolve."""

    error = _refused(fake.fetcher(net), f"http://{host}/")

    assert error.reason == "bad_url"
    assert net.resolved == []


def test_a_global_address_written_in_the_url_is_still_not_a_source() -> None:
    """Level S reads domains: a register cannot list an address, so no news is read from one."""

    assert spelled_address("93.184.216.34") == ipaddress.ip_address(PUBLIC_V4)
    assert address_class(ipaddress.ip_address(PUBLIC_V4)) is None
    net = Net(Clock())

    error = _refused(fake.fetcher(net), f"http://{PUBLIC_V4}/news")

    assert (error.reason, error.gate) == ("not_a_domain", "S")
    assert net.connected == []


RESOLVED_INWARD = [
    ("127.0.0.1", "loopback"),
    ("10.0.0.5", "private"),
    ("100.64.1.1", "private"),
    ("169.254.169.254", "link_local"),
    ("0.0.0.0", "unspecified"),
    ("::1", "loopback"),
    ("fe80::1", "link_local"),
    ("fd12:3456::1", "private"),
    ("::ffff:127.0.0.1", "loopback"),
    ("64:ff9b::7f00:1", "loopback"),
    ("64:ff9b::a00:5", "private"),
    ("2002:a00:1::1", "reserved"),
    ("2001:0:4136:e378:8000:63bf:3fff:fdd2", "reserved"),
]


@pytest.mark.parametrize(("inward", "reason"), RESOLVED_INWARD)
def test_a_name_with_any_inward_address_is_refused_after_one_lookup(net: Net, inward: str, reason: str) -> None:
    """T2: «резолв DNS и проверка каждого адреса; отказ, если любой приватный»."""

    net.name("news.example", PUBLIC_V4, inward)

    error = _refused(fake.fetcher(net), "https://news.example/article")

    assert error.reason == reason
    assert net.resolved == ["news.example"]
    assert net.connected == []


@pytest.mark.parametrize("public", [PUBLIC_V4, PUBLIC_V6, "64:ff9b::5db8:d822", "::ffff:5db8:d822"])
def test_global_addresses_pass(net: Net, public: str) -> None:
    """NAT64 and IPv4-mapped forms of a global address are global: the embedded address decides."""

    net.name("news.example", public)
    net.serve(public, response())

    assert fake.fetcher(net).fetch("http://news.example/", kind="page", scope=SCOPE, permit=allow).ok
    assert address_class(ipaddress.ip_address(public)) is None


def test_the_classes_do_not_depend_on_the_pythons_own_table() -> None:
    """`ipaddress.is_global` reads NAT64 of a loopback address as global; ours reads the address inside."""

    nat64_loopback = ipaddress.ip_address("64:ff9b::7f00:1")
    assert address_class(nat64_loopback) == "loopback"


# --- 4. the checked address is the one connected to, with the name's TLS -------------------


def test_the_name_is_resolved_once_and_its_checked_address_is_connected_to(net: Net) -> None:
    """DNS rebinding: a name that answers a public address to the check and
    loopback to a second question never gets the second question."""

    answers = iter([[PUBLIC_V4], ["127.0.0.1"], ["127.0.0.1"]])
    asked: list[str] = []

    def rebinding(host: str, port: int) -> list[str]:
        asked.append(host)
        return next(answers)

    net.serve(PUBLIC_V4, response(), port=443)
    tls = fake.TLS()
    fetcher = Fetcher(
        index=EMPTY_INDEX, freshness=fake.Fresh(), db=fake.database(), resolver=rebinding, connector=net.connect,
        tls=tls, pacer=HostPacer(), clock=net.clock, sleep=net.clock.sleep, robots=fake.open_robots,
    )

    result = fetcher.fetch("https://news.example/article", kind="page", scope=SCOPE, permit=allow)

    assert result.ok
    assert asked == ["news.example"]
    assert net.connected == [(PUBLIC_V4, 443)]
    # The TLS session is for the name -- SNI and the certificate's host -- not for the address.
    assert tls.names == ["news.example"]


def test_an_international_name_is_resolved_and_greeted_in_its_ascii_form(net: Net) -> None:
    net.name("xn--e1afmkfd.xn--p1ai", PUBLIC_V4)
    net.serve(PUBLIC_V4, response(), port=443)
    tls = fake.TLS()

    assert fake.fetcher(net, tls=tls).fetch("https://пример.рф/новости", kind="page", scope=SCOPE, permit=allow).ok
    assert net.resolved == ["xn--e1afmkfd.xn--p1ai"] and tls.names == ["xn--e1afmkfd.xn--p1ai"]
    request = net.connections[0].request
    assert "Host: xn--e1afmkfd.xn--p1ai\r\n" in request
    assert request.startswith("GET /%D0%BD%D0%BE%D0%B2%D0%BE%D1%81%D1%82%D0%B8 HTTP/1.1\r\n")


def test_an_unreachable_address_of_the_name_gives_way_to_the_next_checked_one(net: Net) -> None:
    """An IPv6 address on a machine without IPv6 is not another way to the page: the same checked name."""

    net.name("news.example", PUBLIC_V6, PUBLIC_V4)
    net.refused.add(PUBLIC_V6)
    net.serve(PUBLIC_V4, response())

    assert fake.fetcher(net).fetch("http://news.example/", kind="page", scope=SCOPE, permit=allow).ok
    assert net.connected == [(PUBLIC_V6, 80), (PUBLIC_V4, 80)]


def test_no_reachable_address_ends_the_fetch(net: Net) -> None:
    net.name("news.example", PUBLIC_V4)
    net.refused.add(PUBLIC_V4)

    error = _refused(fake.fetcher(net), "http://news.example/")

    assert error.reason == "connect_failed" and not error.refused


@pytest.mark.parametrize("answer", [OSError("lookup failed"), []])
def test_a_name_without_addresses_ends_the_fetch(net: Net, answer) -> None:
    def resolver(host: str, port: int):
        if isinstance(answer, Exception):
            raise answer
        return answer

    fetcher = fake.fetcher(net)
    fetcher.resolver = resolver

    assert _refused(fetcher, "http://news.example/").reason == "dns_failed"
    assert net.connected == []


# --- 5. at most five redirects, each a new address ---------------------------------------


def _chain(net: Net, hops: int) -> None:
    net.name("news.example", PUBLIC_V4)
    net.serve(PUBLIC_V4, *(redirect(f"/hop/{index + 1}") for index in range(hops)), response())


def test_five_redirects_are_followed(net: Net) -> None:
    _chain(net, 5)

    result = fake.fetcher(net).fetch("http://news.example/hop/0", kind="page", scope=SCOPE, permit=allow)

    assert result.ok and result.redirects == 5
    assert result.final_url == "http://news.example/hop/5"
    assert len(net.connected) == 6


def test_a_sixth_redirect_is_refused_without_its_request(net: Net) -> None:
    _chain(net, 6)

    error = _refused(fake.fetcher(net), "http://news.example/hop/0")

    assert error.reason == "too_many_redirects"
    assert len(net.connected) == 6


@pytest.mark.parametrize(
    ("location", "reason"),
    [
        ("file:///etc/passwd", "scheme_not_allowed"),
        ("http://127.0.0.1/admin", "loopback"),
        ("http://169.254.169.254/latest/meta-data/iam/", "link_local"),
        ("http://[::ffff:10.0.0.1]/", "private"),
        ("http://intranet.example/", "private"),
        ("https://user:secret@news.example/", "credentials_in_url"),
        ("http://news.example:25/", "port_not_allowed"),
        ("https://vk.com/wall-1", "excluded_address"),
    ],
)
def test_every_hop_is_checked_like_the_first(net: Net, location: str, reason: str) -> None:
    """T2: «перерезолв и вся проверка на каждом редиректе» -- level S included."""

    net.name("news.example", PUBLIC_V4)
    net.name("intranet.example", "10.0.0.7")
    net.serve(PUBLIC_V4, redirect(location))

    error = _refused(fake.fetcher(net), "http://news.example/article")

    assert error.reason == reason
    assert net.connected == [(PUBLIC_V4, 80)]


# --- 6. no credentials in an address; the ports of the web ---------------------------------


@pytest.mark.parametrize(
    "url", ["http://user:pass@news.example/", "https://user@news.example/", "http://@news.example/", "http://a:b@127.0.0.1/"]
)
def test_an_address_with_credentials_is_refused(net: Net, url: str) -> None:
    net.name("news.example", PUBLIC_V4)

    assert _refused(fake.fetcher(net), url).reason == "credentials_in_url"
    assert net.resolved == [] and net.connected == []


@pytest.mark.parametrize("url", ["http://news.example:22/", "https://news.example:6379/", "http://news.example:0/"])
def test_a_port_other_than_the_webs_is_refused(net: Net, url: str) -> None:
    net.name("news.example", PUBLIC_V4)

    assert _refused(fake.fetcher(net), url).reason == "port_not_allowed"
    assert net.resolved == []


@pytest.mark.parametrize(
    "url", ["http://news.example/a\r\nX-Injected: 1", "http://news.example/\x00", "http://[::1", "http://news.example:99999/"]
)
def test_a_malformed_address_is_refused(net: Net, url: str) -> None:
    assert _refused(fake.fetcher(net), url).reason == "bad_url"
    assert net.connected == []


# --- 2. level S before the lookup ---------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "register"),
    [
        ("https://agent.example/news/1", "foreign_agents"),
        ("https://www.agent.example/news/1", "foreign_agents"),
        ("https://mirror.agent.example/", "foreign_agents"),
        ("https://habr.com/ru/users/someone/posts/", "foreign_agents"),
        ("https://vk.com/wall-1_2", "platform"),
        ("https://m.vk.com/wall-1_2", "platform"),
        ("https://t.me/s/channel", "platform"),
        ("https://www.youtube.com/watch?v=1", "platform"),
    ],
)
def test_an_excluded_address_is_refused_before_its_name_is_resolved(net: Net, url: str, register: str) -> None:
    index = _index({"agent.example": "foreign_agents"}, (("habr.com/ru/users/someone", "foreign_agents"),))
    net.name("habr.com", PUBLIC_V4)

    error = _refused(fake.fetcher(net, index=index), url)

    assert (error.reason, error.gate, error.refs) == ("excluded_address", "S", (register,))
    assert net.resolved == [] and net.connected == []


def test_a_register_page_on_a_platform_excludes_that_page_alone(net: Net) -> None:
    index = _index(prefixes=(("habr.com/ru/users/someone", "foreign_agents"),))
    net.name("habr.com", PUBLIC_V4)
    net.serve(PUBLIC_V4, response(), port=443)

    assert fake.fetcher(net, index=index).fetch("https://habr.com/ru/news/1/", kind="page", scope=SCOPE, permit=allow).ok
    assert admit_url("https://habr.com/ru/users/someone/", index).refs == ("foreign_agents",)


def test_level_s_is_a_pure_decision_of_the_index() -> None:
    index = _index({"agent.example": "foreign_agents"})

    assert admit_url("https://news.example/a", index).outcome == "pass"
    assert (admit_url("ftp://news.example/a", index).reason, admit_url("http://localhost/", index).reason) == (
        "not_web", "not_a_domain",
    )
    blocked = admit_url("https://agent.example/a", index)
    assert (blocked.gate, blocked.outcome, blocked.reason, blocked.refs) == (
        "S", "block", "excluded_address", ("foreign_agents",),
    )


# --- I-D4 and I-D11: before every request -----------------------------------------------------


def test_a_topic_that_may_not_be_fetched_for_gets_no_request(net: Net) -> None:
    net.name("news.example", PUBLIC_V4)

    error = _refused(fake.fetcher(net), "http://news.example/", permit=lambda: "suspended")

    assert (error.reason, error.gate, error.refs) == ("topic_not_allowed", "I-D4", ("suspended",))
    assert net.resolved == [] and net.connected == []


def test_a_topic_stopped_between_two_hops_stops_the_fetch(net: Net) -> None:
    """The run's permit is asked before every request, redirects included."""

    net.name("news.example", PUBLIC_V4)
    net.serve(PUBLIC_V4, redirect("/moved"), response())
    answers = iter([None, "suspended"])

    error = _refused(fake.fetcher(net), "http://news.example/", permit=lambda: next(answers))

    assert error.reason == "topic_not_allowed"
    assert net.connected == [(PUBLIC_V4, 80)]


def test_stale_registers_close_every_load(net: Net) -> None:
    """I-D11: a mandatory register without a synchronisation for 72 hours -- no page, no feed, no sitemap."""

    net.name("news.example", PUBLIC_V4)
    fetcher = fake.fetcher(net, stale=("foreign_agents",))

    for kind in ("page", "feed", "sitemap", "probe"):
        error = _refused(fetcher, "http://news.example/", kind=kind)
        assert (error.reason, error.refs) == ("registers_stale", ("foreign_agents",))
    assert net.resolved == [] and net.connected == []


# --- I-D2: no lock held -------------------------------------------------------------------------


def test_a_fetch_under_the_database_lock_is_refused_before_the_network(net: Net) -> None:
    db = fake.database()
    fetcher = fake.fetcher(net, db=db)

    with db.lock, pytest.raises(RuntimeError, match="db.lock"):
        fetcher.fetch("http://news.example/", kind="page", scope=SCOPE, permit=allow)
    assert net.resolved == [] and net.connected == []


def test_a_fetch_under_the_search_files_lock_is_refused(net: Net) -> None:
    search_file = fake.store()
    fetcher = fake.fetcher(net, search_file=search_file)

    with search_file.lock, pytest.raises(RuntimeError, match="search file"):
        fetcher.fetch("http://news.example/", kind="page", scope=SCOPE, permit=allow)
    assert net.connected == []


def test_a_fetch_under_the_generators_lock_is_refused(net: Net) -> None:
    generation_lock = threading.RLock()
    fetcher = fake.fetcher(net, locks=(generation_lock,))

    with generation_lock, pytest.raises(RuntimeError, match="outside every lock"):
        fetcher.fetch("http://news.example/", kind="page", scope=SCOPE, permit=allow)
    assert net.connected == []


def test_the_network_goes_with_no_lock_held_and_the_journals_after_it(net: Net) -> None:
    net.name("news.example", PUBLIC_V4)
    net.serve(PUBLIC_V4, response())
    held: list[tuple[int, int]] = []

    def connect(address, port, timeout):
        held.append((getattr(lock_state, "db_holds", 0), getattr(lock_state, "store_holds", 0)))
        return net.connect(address, port, timeout)

    db, search_file = fake.database(), fake.store()
    fetcher = fake.fetcher(net, db=db, search_file=search_file)
    fetcher.connector = connect

    fetcher.fetch("http://news.example/", kind="page", scope=SCOPE, permit=allow)

    assert held == [(0, 0)]
    assert db.conn.execute("SELECT COUNT(*) FROM discovery_queries").fetchone()[0] == 1
    assert search_file.conn.execute("SELECT COUNT(*) FROM fetch_log").fetchone()[0] == 1


def test_the_fetcher_starts_no_thread_and_spends_nothing() -> None:
    """A free module (`FREE_MODULES`): `tests/test_owner_billing.py` holds it to the lists; here, the plan's name."""

    from app.discovery.paid import FREE_MODULES

    assert fetcher_module.__name__ in FREE_MODULES


# --- the journals ---------------------------------------------------------------------------


def test_a_page_load_leaves_its_evidence_with_the_hash_and_never_the_address(net: Net) -> None:
    url = "https://news.example/2026/10/12/story?utm_source=x"
    net.name("news.example", PUBLIC_V4)
    net.serve(PUBLIC_V4, response(), port=443)
    db, search_file = fake.database(), fake.store()

    fake.fetcher(net, db=db, search_file=search_file).fetch(url, kind="page", scope=SCOPE, permit=allow)

    row = db.conn.execute("SELECT * FROM discovery_queries").fetchone()
    assert (row["kind"], row["channel"], row["purpose"], row["account_id"]) == ("page", "search", "run", "owner-a")
    assert (row["topic_slug"], row["brief_version"], row["run_id"], row["policy_version"]) == ("cars", 3, "run-1", 1)
    assert (row["url_sha256"], row["outcome"], row["http_status"], row["error"]) == (_digest(url), "fetched", 200, None)
    assert row["query_text"] is None
    assert not any("news.example" in str(value) for value in tuple(row))
    logged = search_file.conn.execute("SELECT * FROM fetch_log").fetchone()
    assert (logged["kind"], logged["url"], logged["outcome"], logged["http_status"]) == ("page", url, "fetched", 200)
    assert logged["account_id"] == "owner-a" and logged["run_id"] == "run-1" and logged["bytes"] > 0


def test_an_address_a_policy_gate_refused_leaves_its_hash_and_reason_only(net: Net) -> None:
    """Gate Q6: of a page level S dropped the journals keep the hash and the reason, not the address."""

    url = "https://agent.example/news/1"
    db, search_file = fake.database(), fake.store()
    fetcher = fake.fetcher(net, db=db, search_file=search_file, index=_index({"agent.example": "foreign_agents"}))

    _refused(fetcher, url)

    logged = search_file.conn.execute("SELECT * FROM fetch_log").fetchone()
    assert (logged["url_sha256"], logged["url"], logged["outcome"], logged["reason"]) == (
        _digest(url), None, "refused", "excluded_address",
    )
    row = db.conn.execute("SELECT * FROM discovery_queries").fetchone()
    assert (row["outcome"], row["error"]) == ("refused", "excluded_address")
    assert '"S": {"outcome": "block", "reason": "excluded_address", "refs": ["foreign_agents"]}' in row["gates_json"]
    assert not any("agent.example" in str(value) for value in tuple(row))


def test_a_feed_poll_goes_to_the_fetch_log_and_not_to_the_journal_of_page_loads(net: Net) -> None:
    net.name("news.example", PUBLIC_V4)
    net.serve(PUBLIC_V4, response(body=b"<rss/>", headers=[("Content-Type", "application/rss+xml")]))
    db, search_file = fake.database(), fake.store()

    fake.fetcher(net, db=db, search_file=search_file).fetch("http://news.example/rss", kind="feed", scope=SCOPE, permit=allow)

    assert db.conn.execute("SELECT COUNT(*) FROM discovery_queries").fetchone()[0] == 0
    assert search_file.conn.execute("SELECT kind FROM fetch_log").fetchone()[0] == "feed"


def test_an_error_carries_a_code_and_nothing_of_the_address(net: Net) -> None:
    """I-D12: what reaches a job's error or a log line is the code."""

    error = _refused(fake.fetcher(net), "http://user:secret@news.example/private/path")

    assert str(error) == "credentials_in_url"
    assert "secret" not in repr(error.args) and "news.example" not in repr(error.args)


def test_the_requests_name_the_robot_and_accept_only_what_is_inflated(net: Net) -> None:
    net.name("news.example", PUBLIC_V4)
    net.serve(PUBLIC_V4, response())

    fake.fetcher(net).fetch("http://news.example/a b?q=1 2", kind="page", scope=SCOPE, permit=allow)

    request = net.connections[0].request
    assert request.startswith("GET /a%20b?q=1%202 HTTP/1.1\r\nHost: news.example\r\n")
    assert f"User-Agent: {USER_AGENT}\r\n" in request
    assert USER_AGENT == f"{AGENT}/1.0 (+https://ainewsdesk.ru/bot)"
    assert "Accept-Encoding: gzip, deflate\r\n" in request and "br" not in request.split("Accept-Encoding:")[1]
    assert "Connection: close\r\n" in request


# --- real sockets on loopback: TLS, and no proxy ---------------------------------------------

LOOPBACK = ipaddress.ip_address("127.0.0.1")


def _loopback_only(address) -> str | None:
    """The gate of a test that serves on loopback: its own address through, every other one judged as always."""

    return None if address == LOOPBACK else address_class(address)


def _loopback_fetcher(port: int, **options) -> Fetcher:
    return Fetcher(
        index=EMPTY_INDEX,
        freshness=fake.Fresh(),
        db=fake.database(),
        resolver=lambda host, _port: ["127.0.0.1"],
        address_gate=_loopback_only,
        ports=frozenset({port}),
        pacer=HostPacer(),
        limits=FetchLimits(deadline=5.0),
        robots=fake.open_robots,
        **options,
    )


def test_a_test_lets_its_own_loopback_address_through_and_no_other() -> None:
    fetcher = _loopback_fetcher(8080)

    assert _refused(fetcher, "http://127.0.0.2:8080/").reason == "loopback"
    assert _refused(fetcher, "http://[::1]:8080/").reason == "loopback"


def _certificates(tmp_path: Path, name: str) -> tuple[str, Path, Path]:
    """A CA of the test and a server certificate for `name` it signed: the CA as PEM text, the pair as files."""

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    now = datetime.now(UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Fetcher test CA")])
    ca = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(hours=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=False, data_encipherment=False,
                key_agreement=False, key_cert_sign=True, crl_sign=True, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    key = ec.generate_private_key(ec.SECP256R1())
    leaf = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
        .issuer_name(ca_name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(hours=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    cert_file, key_file = tmp_path / "server.pem", tmp_path / "server.key"
    cert_file.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return ca.public_bytes(serialization.Encoding.PEM).decode("ascii"), cert_file, key_file


class _TLSServer:
    """A TLS server on loopback that answers one page per connection and counts the connections."""

    def __init__(self, cert_file: Path, key_file: Path) -> None:
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(cert_file, key_file)
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.accepted = 0
        self.requests: list[bytes] = []
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while True:
            try:
                raw, _ = self.listener.accept()
            except OSError:
                return
            self.accepted += 1
            try:
                with self.context.wrap_socket(raw, server_side=True) as conn:
                    conn.settimeout(5)
                    self.requests.append(conn.recv(65536))
                    conn.sendall(response())
            except (OSError, ssl.SSLError):
                pass
            finally:
                raw.close()

    def close(self) -> None:
        self.listener.close()
        self._thread.join(5)


@pytest.fixture()
def tls_pair(tmp_path: Path):
    def make(name: str) -> tuple[str, _TLSServer]:
        ca, cert_file, key_file = _certificates(tmp_path, name)
        server = _TLSServer(cert_file, key_file)
        servers.append(server)
        return ca, server

    servers: list[_TLSServer] = []
    yield make
    for server in servers:
        server.close()


def test_tls_is_negotiated_for_the_name_over_the_pinned_address(tls_pair) -> None:
    ca, server = tls_pair("news.example")
    trusted = ssl.create_default_context(cadata=ca)

    result = _loopback_fetcher(server.port, tls=trusted).fetch(
        f"https://news.example:{server.port}/article", kind="page", scope=SCOPE, permit=allow
    )

    assert result.ok and b"<title>News</title>" in result.body
    assert server.accepted == 1
    assert server.requests[0].startswith(b"GET /article HTTP/1.1\r\nHost: news.example:")


@pytest.mark.parametrize("certificate_for", ["other.example", None])
def test_a_certificate_that_does_not_verify_ends_the_fetch_with_no_second_try(tls_pair, certificate_for) -> None:
    """Q7 and item 9: no retry without verification -- one connection, refused."""

    ca, server = tls_pair(certificate_for or "news.example")
    # `None`: the certificate is for the name, but its CA is not one the fetcher trusts.
    trusted = ssl.create_default_context(cadata=ca) if certificate_for else ssl.create_default_context()

    error = _refused(_loopback_fetcher(server.port, tls=trusted), f"https://news.example:{server.port}/")

    assert error.reason == "tls"
    assert server.accepted == 1


class _HTTPServer:
    def __init__(self, status: int, body: bytes) -> None:
        self.requests: list[str] = []
        requests = self.requests

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                requests.append(self.path)
                self.send_response(status)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def destination() -> Iterator[_HTTPServer]:
    server = _HTTPServer(200, b"<p>direct</p>")
    yield server
    server.close()


@pytest.fixture()
def proxy(monkeypatch: pytest.MonkeyPatch) -> Iterator[_HTTPServer]:
    server = _HTTPServer(502, b"proxy")
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.setenv(name, f"http://127.0.0.1:{server.port}")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    yield server
    server.close()


def test_a_proxy_in_the_environment_is_never_asked(destination: _HTTPServer, proxy: _HTTPServer) -> None:
    """Gate Q5: the fetcher opens its own sockets; no variable routes them anywhere."""

    fetcher = _loopback_fetcher(destination.port)
    fetcher.ports = frozenset({destination.port, proxy.port})

    result = fetcher.fetch(f"http://news.example:{destination.port}/article", kind="page", scope=SCOPE, permit=allow)

    assert result.body == b"<p>direct</p>"
    assert destination.requests == ["/article"]
    assert proxy.requests == []
