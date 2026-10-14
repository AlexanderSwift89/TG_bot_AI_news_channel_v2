"""A URL prefix of level S holds for every path that reaches it (steps DS-1.3b, DS-2.3a; red team G-S2, N-4).

A register's page and a publisher's refused section are URL prefixes
(`registries.to_address`, `publishers.site_matcher`): level S compares
`host + unquote(path)` with them (`index.address_key`, `PolicyIndex.excluded`).
The path was not resolved: `/x/../news/1` and `//news/1` were not `/news/...`
to level S, while the fetcher sent them as written and a web server resolves
the dot segment (RFC 3986 §5.2.4) and merges the slashes (nginx's default) --
the page behind the prefix was loaded. Now level S compares the path a server
serves, and the fetcher sends the path with its dot segments resolved, as a
browser does, so `robots.txt` judges that path too.
"""

from __future__ import annotations

from urllib.parse import unquote, urlsplit

import pytest

from app.discovery.fetcher import FetchError
from app.discovery.policy.catalogue import CATALOGUE
from app.discovery.policy.gates import QueryGates
from app.discovery.policy.index import URL_PREFIX, PolicyIndex, _index, address_key, normal_path
from app.discovery.policy.source_level import admit_url
from app.discovery.publishers import site_matcher
from app.discovery.registries import Address, to_address
from tests.discovery import _fetch as fake
from tests.discovery._fetch import PUBLIC_V4, SCOPE, Clock, Net, allow, response

# A publisher refused its section `/news` (`refuse_publisher(service, "media.example/news")`).
INDEX = PolicyIndex(domains={}, prefixes=(("media.example/news", "manual"),), names=(), titles=(), platforms=frozenset())

INTO_THE_PREFIX = [
    "https://media.example/x/../news/1",
    "https://media.example/x/%2e%2e/news/1",
    "https://media.example/x/%2E%2E/news/1",
    "https://media.example/./news/1",
    "https://media.example//news/1",
    "https://media.example/news//1",
    "https://media.example/news/./1",
    "https://media.example/../news/1",
    "https://media.example/x/..%2fnews/1",
    "https://media.example/x\\..\\news/1",
    "https://media.example/news/1/../2",
    "https://media.example/NEWS/1",
]


def test_the_prefix_itself_is_refused() -> None:
    assert admit_url("https://media.example/news/1", INDEX).blocks
    assert admit_url("https://media.example/news", INDEX).blocks


@pytest.mark.parametrize("url", INTO_THE_PREFIX)
def test_a_path_that_resolves_into_the_prefix_is_refused_and_nothing_is_asked(url: str) -> None:
    net = Net(Clock())
    net.name("media.example", PUBLIC_V4)
    net.serve(PUBLIC_V4, response(), port=443)
    sent = None
    if not admit_url(url, INDEX).blocks:
        fake.fetcher(net, index=INDEX).fetch(url, kind="page", scope=SCOPE, permit=allow)
        sent = net.connections[0].request.split("\r\n", 1)[0]

    assert sent is None, f"level S let {url!r} through, and the fetcher asked the publisher's server: {sent!r}"


@pytest.mark.parametrize(
    "url", ["https://media.example/newsroom/1", "https://media.example/x/../newsroom", "https://media.example/x/news/1"]
)
def test_a_path_that_resolves_beside_the_prefix_is_not_refused(url: str) -> None:
    assert not admit_url(url, INDEX).blocks


def test_a_path_that_climbs_out_of_the_prefix_is_judged_where_it_lands() -> None:
    assert not admit_url("https://media.example/news/../other/1", INDEX).blocks
    assert not admit_url("https://media.example/x/..", INDEX).blocks  # `/x/..` is the root


# --- the key itself: ordinary addresses keep theirs --------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://example.example/%D0%BF%D1%83%D1%82%D1%8C/",
        "example.example/путь",
        "https://www.youtube.com/@Handle/videos",
        "vk.com/club123",
        "https://media.example/news/2026/10/14/story.html?utm_source=x#top",
        "https://media.example/",
        "https://media.example",
        "http://user:pass@media.example:8080/a/b/",
    ],
)
def test_an_ordinary_address_keeps_the_key_it_had(url: str) -> None:
    """The key before the paths were resolved: decoded, without its trailing slash, in lower case."""

    text = url if "://" in url else "https://" + url
    before = unquote(urlsplit(text).path).rstrip("/").lower()

    key = address_key(url)

    assert key is not None and key[1] == before


@pytest.mark.parametrize(
    ("path", "resolved"),
    [
        ("", ""),
        ("/", ""),
        ("/a/b/", "/a/b"),
        ("/a/./b", "/a/b"),
        ("/a/../b", "/b"),
        ("/../../a", "/a"),
        ("//a///b//", "/a/b"),
        ("/a\\b", "/a/b"),
        ("/a/b/..", "/a"),
        ("/a.b/..c/c..", "/a.b/..c/c.."),
    ],
)
def test_a_path_is_resolved_as_a_server_resolves_it(path: str, resolved: str) -> None:
    assert normal_path(path) == resolved
    assert normal_path(resolved) == resolved


def test_a_register_writes_the_resolved_prefix_and_reads_an_old_row_resolved() -> None:
    assert to_address("https://site.example/a/../b/") == Address(URL_PREFIX, "site.example/b")
    assert to_address("site.example/path/") == Address(URL_PREFIX, "site.example/path")
    # A row written before the paths were resolved is read as it is written now.
    index = _index([("media.example/x/../news", URL_PREFIX, "manual"), ("other.example//a", URL_PREFIX, "manual")], [], CATALOGUE)
    assert index.excluded("https://media.example/news/1") == "manual"
    assert index.excluded("https://other.example/a") == "manual"
    assert index.excluded("https://media.example/x/1") is None


def test_a_publishers_refusal_matches_every_path_that_reaches_its_section() -> None:
    value, kind, matches = site_matcher("media.example/news/")

    assert (value, kind) == ("media.example/news", URL_PREFIX)
    assert all(matches(url) for url in INTO_THE_PREFIX)
    assert not matches("https://media.example/newsroom/1")


def test_gate_q6_drops_a_result_that_resolves_into_the_prefix() -> None:
    gates = QueryGates(INDEX)

    kept, decision = gates.q6([("https://media.example/x/../news/1", "Заголовок"), ("https://media.example/other", "Другой")])

    assert kept == [1] and decision.blocks


# --- the fetcher sends the path the gates judged -------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "line"),
    [
        ("https://open.example/a/../b?x=1", "GET /b?x=1 HTTP/1.1"),
        ("https://open.example/a/%2E%2E/b", "GET /b HTTP/1.1"),
        ("https://open.example/a/./b/.", "GET /a/b/ HTTP/1.1"),
        ("https://open.example/../a", "GET /a HTTP/1.1"),
        ("https://open.example/a//b", "GET /a//b HTTP/1.1"),
        ("https://open.example/v1.2/a..b/", "GET /v1.2/a..b/ HTTP/1.1"),
    ],
)
def test_the_fetcher_sends_the_path_with_its_dot_segments_resolved(url: str, line: str) -> None:
    net = Net(Clock())
    net.name("open.example", PUBLIC_V4)
    net.serve(PUBLIC_V4, response(), port=443)

    fake.fetcher(net).fetch(url, kind="page", scope=SCOPE, permit=allow)

    assert net.connections[0].request.split("\r\n", 1)[0] == line


@pytest.mark.parametrize("path", ["/x/../private/a", "/x/%2e%2e/private/a", "/./private/a"])
def test_robots_txt_judges_the_path_the_server_serves(path: str) -> None:
    net = Net(Clock())
    net.name("open.example", PUBLIC_V4)
    net.serve(PUBLIC_V4, response(200, b"User-agent: *\nDisallow: /private\n", headers=[("Content-Type", "text/plain")]))

    with pytest.raises(FetchError) as caught:
        fake.fetcher(net, robots=None).fetch(f"http://open.example{path}", kind="page", scope=SCOPE, permit=allow)

    assert caught.value.reason == "robots_disallowed"
    assert len(net.connections) == 1  # robots.txt alone
