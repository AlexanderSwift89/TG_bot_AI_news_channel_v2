"""`robots.txt` by RFC 9309, the publisher's `noai` and paywall, and the robot's page (step DS-2.3b).

Decision R-D7, variant (б): the rules for our agent -- or for `*` when no group
names it -- decide whether a page is fetched at all; `noai` in the page's meta
or in `X-Robots-Tag`, and `isAccessibleForFree: false`, leave only the title
and the snippet, which the caller is told. The robot introduces itself as
`AINewsDeskBot/1.0 (+https://ainewsdesk.ru/bot)`, and that page says who it is
and how to refuse it.

The parser is checked against the RFC's rules where `urllib.robotparser` breaks
them (the first match instead of the longest, no `*` and `$`); the fetcher's
part runs on the made-up network of `tests/discovery/_fetch.py`.
"""

from __future__ import annotations

import json
import re
import time
import urllib.robotparser
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.discovery.fetcher import AGENT, USER_AGENT, FetchError
from app.discovery.robots import (
    AI_CRAWLERS,
    ROBOTS_BYTES,
    RobotsTxt,
    decode_robots,
    header_restrictions,
    normalize_path,
    page_restrictions,
    robots_verdict,
)
from tests.discovery import _fetch as fake
from tests.discovery._fetch import PUBLIC_V4, SCOPE, Clock, Net, allow, redirect, response

ROOT = Path(__file__).resolve().parents[2]
BOT_PAGE = ROOT / "app" / "static" / "bot" / "index.html"
CYRILLIC = re.compile(r"[А-Яа-яЁё]")
HTML = [("Content-Type", "text/html; charset=utf-8")]
PAGE = b"<html><head><title>News</title></head><body><p>Text</p></body></html>"


def _robots(text: str, status: int = 200) -> bytes:
    return response(status, text.encode("utf-8"), headers=[("Content-Type", "text/plain")])


NOT_FOUND = response(404, b"", reason="Not Found", headers=[])


def _allowed(text: str, path: str, agent: str = AGENT) -> bool:
    return RobotsTxt.parse(text).allowed(path, agent)


# --- RFC 9309: groups, rules, matching ---------------------------------------------------------


def test_the_longest_rule_wins_where_robotparser_takes_the_first() -> None:
    """§2.2.2: the most specific match decides. `urllib.robotparser` takes the
    first rule in the order of the file and closes what the site opened."""

    text = "User-agent: *\nDisallow: /news\nAllow: /news/today\n"

    assert _allowed(text, "/news/today/story") is True
    assert _allowed(text, "/news/yesterday") is False
    stdlib = urllib.robotparser.RobotFileParser()
    stdlib.parse(text.splitlines())
    assert stdlib.can_fetch(AGENT, "https://news.example/news/today/story") is False


@pytest.mark.parametrize(
    ("rules", "path", "allowed"),
    [
        ("Disallow: /page\nAllow: /page", "/page", True),  # a tie: allow
        ("Allow: /\nDisallow: /", "/x", True),
        ("Disallow: /*.pdf$", "/files/report.pdf", False),
        ("Disallow: /*.pdf$", "/files/report.pdf?download=1", True),
        ("Disallow: /*?", "/news?page=2", False),
        ("Disallow: /*?", "/news", True),
        ("Disallow: /private*/", "/private-area/x", False),
        ("Disallow: /exact$", "/exact", False),
        ("Disallow: /exact$", "/exact/more", True),
        ("Disallow: /a*b*c", "/axxbyyc", False),
        ("Disallow: /a*b*c", "/axxcyyb", True),
        ("Disallow: /fish\nAllow: /fish*.html", "/fish/salmon.html", True),
        ("Disallow: private", "/private/1", False),  # a path without its slash
        ("Disallow:", "/anything", True),  # an empty disallow forbids nothing
        ("Disallow: /", "/robots.txt", True),  # robots.txt itself is always allowed
    ],
)
def test_rules_match_by_rfc_9309(rules: str, path: str, allowed: bool) -> None:
    assert _allowed(f"User-agent: *\n{rules}\n", path) is allowed


@pytest.mark.parametrize(
    ("rule", "path", "allowed"),
    [
        ("/путь", "/%D0%BF%D1%83%D1%82%D1%8C/1", False),  # an octet outside ASCII is compared encoded
        ("/%D0%BF%D1%83%D1%82%D1%8C", "/путь/1", False),
        ("/%7Ejoe", "/~joe/page", False),  # an encoded unreserved character is the character
        ("/~joe", "/%7ejoe/page", False),
        ("/a%2fb", "/a/b", True),  # an encoded reserved one is not the reserved character
        ("/a%2fb", "/a%2Fb", False),
    ],
)
def test_paths_are_compared_in_one_percent_encoding(rule: str, path: str, allowed: bool) -> None:
    assert _allowed(f"User-agent: *\nDisallow: {rule}\n", path) is allowed
    assert normalize_path("/%7e%2f") == "/~%2F"


def test_our_group_is_found_by_its_product_token_whatever_its_case() -> None:
    for line in ("AINewsDeskBot", "ainewsdeskbot", "AINEWSDESKBOT/2.0", "AINewsDeskBot (+https://example)"):
        text = f"User-agent: *\nAllow: /\n\nUser-agent: {line}\nDisallow: /\n"
        assert _allowed(text, "/news") is False, line
    # A longer token is somebody else's.
    assert _allowed("User-agent: AINewsDeskBotX\nDisallow: /\n", "/news") is True


def test_the_groups_that_name_us_are_merged_and_star_is_read_only_without_them() -> None:
    text = (
        "User-agent: *\nDisallow: /\n\n"
        "User-agent: AINewsDeskBot\nDisallow: /private/\n\n"
        "User-agent: otherbot\nDisallow: /news/\n\n"
        "User-agent: ainewsdeskbot\nDisallow: /drafts/\n"
    )
    assert _allowed(text, "/news/1") is True  # `*` does not apply: a group names us
    assert _allowed(text, "/private/1") is False
    assert _allowed(text, "/drafts/1") is False
    assert _allowed(text, "/news/1", agent="otherbot") is False
    assert _allowed(text, "/x", agent="unknownbot") is False  # `*`


def test_several_agents_share_one_group_until_a_rule_ends_the_list() -> None:
    text = "User-agent: a\nUser-agent: AINewsDeskBot\nUser-agent: b\nDisallow: /shared/\nUser-agent: c\nDisallow: /c/\n"

    assert _allowed(text, "/shared/1") is False
    assert _allowed(text, "/c/1") is True
    assert _allowed(text, "/c/1", agent="c") is False


def test_the_file_is_read_as_the_rfc_reads_it() -> None:
    text = (
        "\ufeffDisallow: /before-any-group\n"  # a rule outside a group belongs to none
        "# a comment\r\n"
        "User-agent: AINewsDeskBot # our group\r"
        "Crawl-delay: 5\r\n"  # a key the RFC does not name is ignored, the group goes on
        "Sitemap: https://news.example/sitemap.xml\n"
        "this line has no colon\n"
        "DISALLOW : /upper # case of the key\n"
    )
    parsed = RobotsTxt.parse(text)
    assert parsed.allowed("/before-any-group", AGENT) is True
    assert parsed.allowed("/upper/1", AGENT) is False
    assert len(parsed.groups) == 1


def test_no_group_at_all_allows_everything() -> None:
    assert _allowed("", "/x") is True
    assert _allowed("Sitemap: https://news.example/s.xml\n", "/x") is True


@pytest.mark.parametrize(
    ("status", "allowed", "reason"),
    [
        (200, False, "disallowed"),
        (401, True, "unavailable"),
        (403, True, "unavailable"),
        (404, True, "unavailable"),
        (410, True, "unavailable"),
        (429, False, "unreachable"),
        (500, False, "unreachable"),
        (503, False, "unreachable"),
        (None, False, "unreachable"),
        (302, False, "unreachable"),
    ],
)
def test_a_status_decides_as_rfc_9309_section_2_3_1_says(status: int | None, allowed: bool, reason: str) -> None:
    verdict = robots_verdict(status, "User-agent: *\nDisallow: /\n", "/news", AGENT)

    assert (verdict.allowed, verdict.reason) == (allowed, reason)


def test_refusals_of_other_ai_crawlers_are_recorded_and_bind_nobody_else() -> None:
    text = "User-agent: GPTBot\nUser-agent: CCBot\nDisallow: /\n\nUser-agent: ClaudeBot\nDisallow: /private/\n\nUser-agent: *\nAllow: /\n"

    verdict = robots_verdict(200, text, "/news/1", AGENT)

    assert (verdict.allowed, verdict.reason) == (True, "allowed")
    assert verdict.ai_refused == ("GPTBot", "CCBot")
    assert "GPTBot" in AI_CRAWLERS and AGENT not in AI_CRAWLERS


def test_a_file_cut_at_the_parsing_limit_loses_its_cut_line() -> None:
    assert decode_robots(b"User-agent: *\nDisallow: /a\nDisallow: /priv", truncated=True) == "User-agent: *\nDisallow: /a\n"
    assert decode_robots(b"User-agent: *\nDisallow: /a", truncated=False).endswith("/a")
    assert ROBOTS_BYTES >= 500 * 1024


# --- the fetcher obeys -------------------------------------------------------------------------


@pytest.fixture()
def net() -> Net:
    made = Net(Clock())
    made.name("news.example", PUBLIC_V4)
    return made


def _fetcher(net: Net, **options):
    return fake.fetcher(net, robots=None, **options)


def _fetch(fetcher, url: str = "http://news.example/news/1", kind: str = "page"):
    return fetcher.fetch(url, kind=kind, scope=SCOPE, permit=allow)


def _refused(fetcher, url: str = "http://news.example/news/1", kind: str = "page") -> FetchError:
    with pytest.raises(FetchError) as caught:
        _fetch(fetcher, url, kind)
    return caught.value


def test_a_page_closed_by_robots_txt_is_not_requested(net: Net) -> None:
    net.serve(PUBLIC_V4, _robots("User-agent: AINewsDeskBot\nDisallow: /news/\n"))
    db, search_file = fake.database(), fake.store()

    error = _refused(_fetcher(net, db=db, search_file=search_file))

    assert (error.reason, error.gate) == ("robots_disallowed", "robots")
    assert len(net.connections) == 1
    assert net.connections[0].request.startswith("GET /robots.txt HTTP/1.1\r\nHost: news.example\r\n")
    assert f"User-Agent: {USER_AGENT}\r\n" in net.connections[0].request
    row = db.conn.execute("SELECT outcome, robots, error FROM discovery_queries").fetchone()
    assert tuple(row) == ("refused", "disallowed", "robots_disallowed")
    kinds = [tuple(row) for row in search_file.conn.execute("SELECT kind, outcome, http_status FROM fetch_log ORDER BY id")]
    assert kinds == [("robots", "fetched", 200), ("page", "refused", None)]


def test_a_page_robots_txt_allows_is_requested_a_second_after_it(net: Net) -> None:
    net.serve(PUBLIC_V4, _robots("User-agent: *\nDisallow: /private/\n"), response(body=PAGE, headers=HTML))
    db = fake.database()

    result = _fetch(_fetcher(net, db=db))

    assert result.ok and result.robots == "allowed"
    assert [connection.request.split(" ", 2)[1] for connection in net.connections] == ["/robots.txt", "/news/1"]
    assert net.clock.sleeps == [pytest.approx(1.0)]
    assert db.conn.execute("SELECT robots FROM discovery_queries").fetchone()[0] == "allowed"


@pytest.mark.parametrize(
    ("answer", "allowed", "reason"),
    [
        (NOT_FOUND, True, "unavailable"),
        (response(403, b"", reason="Forbidden", headers=[]), True, "unavailable"),
        (response(503, b"", reason="Unavailable", headers=[]), False, "robots_unreachable"),
        (response(429, b"", reason="Too Many", headers=[]), False, "robots_unreachable"),
        # Cut by our own deadline: no answer of the site, kept for nobody (`test_robots_deadline.py`).
        ([(11.0, b"HTTP/1.1 200 OK\r\n")], False, "timeout"),
        (b"", False, "robots_unreachable"),
    ],
)
def test_what_the_answer_for_robots_txt_means(net: Net, answer, allowed: bool, reason: str) -> None:
    net.serve(PUBLIC_V4, answer, response(body=PAGE, headers=HTML))
    fetcher = _fetcher(net)

    if allowed:
        assert _fetch(fetcher).robots == reason
    else:
        assert _refused(fetcher).reason == reason
        assert len(net.connections) == 1


def test_robots_txt_is_read_once_a_day_per_origin(net: Net) -> None:
    now = [datetime(2026, 10, 12, 6, 0)]
    net.serve(
        PUBLIC_V4,
        _robots("User-agent: *\nDisallow: /private/\n"),
        response(body=PAGE, headers=HTML),
        response(body=PAGE, headers=HTML),
        _robots("User-agent: *\nDisallow: /\n"),
    )
    search_file = fake.store()
    fetcher = _fetcher(net, search_file=search_file, now=lambda: now[0])

    _fetch(fetcher, "http://news.example/news/1")
    _fetch(fetcher, "http://news.example/news/2")
    # A new fetcher -- a new pass of the job -- reads the cache of the search file.
    later = _fetcher(net, search_file=search_file, now=lambda: now[0])
    now[0] += timedelta(hours=25)
    error = _refused(later, "http://news.example/news/3")

    requests = [connection.request.split(" ", 2)[1] for connection in net.connections]
    assert requests == ["/robots.txt", "/news/1", "/news/2", "/robots.txt"]
    assert error.reason == "robots_disallowed"


def test_an_unreachable_robots_txt_is_asked_again_after_an_hour(net: Net) -> None:
    now = [datetime(2026, 10, 12, 6, 0)]
    net.serve(PUBLIC_V4, response(503, b"", reason="Unavailable", headers=[]), _robots("User-agent: *\nAllow: /\n"))
    net.serve(PUBLIC_V4, response(body=PAGE, headers=HTML))
    search_file = fake.store()

    assert _refused(_fetcher(net, search_file=search_file, now=lambda: now[0])).reason == "robots_unreachable"
    assert _refused(_fetcher(net, search_file=search_file, now=lambda: now[0])).reason == "robots_unreachable"
    now[0] += timedelta(minutes=61)
    assert _fetch(_fetcher(net, search_file=search_file, now=lambda: now[0])).ok
    assert len(net.connections) == 3


def test_without_the_search_file_robots_txt_is_kept_by_the_fetcher(net: Net) -> None:
    net.serve(PUBLIC_V4, _robots("User-agent: *\nAllow: /\n"), response(body=PAGE, headers=HTML), response(body=PAGE, headers=HTML))
    fetcher = _fetcher(net)

    _fetch(fetcher, "http://news.example/a")
    _fetch(fetcher, "http://news.example/b")

    assert [connection.request.split(" ", 2)[1] for connection in net.connections] == ["/robots.txt", "/a", "/b"]


def test_every_origin_of_a_redirect_is_asked_its_own_robots_txt(net: Net) -> None:
    net.name("mirror.example", "93.184.216.35")
    net.serve(PUBLIC_V4, NOT_FOUND, redirect("https://mirror.example/news/1"))
    net.serve("93.184.216.35", _robots("User-agent: AINewsDeskBot\nDisallow: /news/\n"), port=443)

    error = _refused(_fetcher(net))

    assert error.reason == "robots_disallowed"
    assert net.connected == [(PUBLIC_V4, 80), (PUBLIC_V4, 80), ("93.184.216.35", 443)]


def test_robots_txt_comes_through_every_gate_of_the_fetcher(net: Net) -> None:
    """A redirect of `robots.txt` inward is no answer: the site is unreachable, nothing of it is fetched."""

    net.serve(PUBLIC_V4, redirect("http://169.254.169.254/latest/meta-data/"))

    assert _refused(_fetcher(net)).reason == "robots_unreachable"
    assert len(net.connections) == 1


def test_a_robots_txt_past_the_parsing_limit_is_read_to_it(net: Net) -> None:
    text = "User-agent: *\nDisallow: /news/\n" + "# filler\n" * (ROBOTS_BYTES // 9 + 10) + "Allow: /news/\n"
    net.serve(PUBLIC_V4, _robots(text))

    assert _refused(_fetcher(net)).reason == "robots_disallowed"


def test_a_feed_obeys_robots_txt_too(net: Net) -> None:
    net.serve(PUBLIC_V4, _robots("User-agent: *\nDisallow: /rss\n"))

    assert _refused(_fetcher(net), "http://news.example/rss", kind="feed").reason == "robots_disallowed"


def test_a_topic_that_may_not_be_fetched_for_asks_no_robots_txt_either(net: Net) -> None:
    with pytest.raises(FetchError) as caught:
        _fetcher(net).fetch("http://news.example/news/1", kind="page", scope=SCOPE, permit=lambda: "suspended")

    assert caught.value.reason == "topic_not_allowed"
    assert net.connected == [] and net.resolved == []


# --- noai and the paywall: the caller is told ---------------------------------------------------


@pytest.mark.parametrize(
    ("values", "restricted"),
    [
        (["noai"], True),
        (["noindex, noai, noimageai"], True),
        (["AINewsDeskBot: noai"], True),
        (["ainewsdeskbot: noindex, noai"], True),
        (["otherbot: noai"], False),
        (["unavailable_after: 25 Jun 2030 15:00:00 PST"], False),
        (["max-snippet: 20, noai"], True),
        (["noindex", "otherbot: noai"], False),
        (["noindex", "noai"], True),
        ([], False),
        (None, False),
    ],
)
def test_x_robots_tag_noai_for_every_robot_or_for_ours(values, restricted: bool) -> None:
    assert bool(header_restrictions(values, AGENT)) is restricted


@pytest.mark.parametrize(
    ("markup", "found"),
    [
        ('<meta name="robots" content="noai, noimageai">', {"noai"}),
        ("<META NAME='Robots' CONTENT='NOAI'>", {"noai"}),
        ('<meta name="AINewsDeskBot" content="noai">', {"noai"}),
        ('<meta name="googlebot" content="noai">', set()),
        ('<meta name="robots" content="noindex">', set()),
        ('<script type="application/ld+json">{"@type": "NewsArticle", "isAccessibleForFree": false}</script>', {"paywalled"}),
        ('<script type="application/ld+json">{"@type": "NewsArticle", "isAccessibleForFree": "False"}</script>', {"paywalled"}),
        (
            '<script type="application/ld+json">{"@graph": [{"@type": "WebPage"}, {"@type": "NewsArticle", '
            '"hasPart": {"@type": "WebPageElement", "isAccessibleForFree": false, "cssSelector": ".paid"}}]}</script>',
            {"paywalled"},
        ),
        ('<script type="application/ld+json">{"isAccessibleForFree": true}</script>', set()),
        ('<script type="application/ld+json">[{"isAccessibleForFree": "True"}]</script>', set()),
        ('<script type="application/ld+json">{not json</script>', set()),
        ('<meta itemprop="isAccessibleForFree" content="false">', {"paywalled"}),
        ('<link itemprop="isAccessibleForFree" href="https://schema.org/False">', {"paywalled"}),
        # Markup inside a script or a comment is not the page's own.
        ('<script>var tag = \'<meta name="robots" content="noai">\';</script>', set()),
        ('<!-- <meta name="robots" content="noai"> -->', set()),
    ],
)
def test_the_page_says_noai_or_paywall_in_its_markup(markup: str, found: set[str]) -> None:
    page = f"<html><head><title>x</title>{markup}</head><body><p>Text</p></body></html>".encode()

    assert page_restrictions(page, AGENT) == frozenset(found)


@pytest.mark.parametrize(
    "page",
    [
        b'<script type="application/ld+json">' * 60_000,
        b"<" * (2 * 2**20),
        b"<meta " * 300_000,
        b"<!--" * 500_000,
        b'<script type="application/ld+json">' + b"[" * 100_000 + b"</script>",
    ],
    ids=["unclosed-json-ld", "only-brackets", "unclosed-meta", "unclosed-comments", "deep-json"],
)
def test_reading_the_markup_stays_linear_on_hostile_pages(page: bytes) -> None:
    started = time.monotonic()

    page_restrictions(page, AGENT)

    assert time.monotonic() - started < 3.0


def test_a_page_with_x_robots_tag_noai_is_answered_without_its_body(net: Net) -> None:
    net.serve(PUBLIC_V4, NOT_FOUND, response(body=PAGE, headers=[*HTML, ("X-Robots-Tag", "noai")]))
    db = fake.database()

    result = _fetch(_fetcher(net, db=db))

    assert result.ok and result.body == b""
    assert result.restrictions == frozenset({"noai"}) and not result.text_allowed
    gates = json.loads(db.conn.execute("SELECT gates_json FROM discovery_queries").fetchone()[0])
    assert gates["publisher"] == {"outcome": "title_only", "refs": ["noai"]}


def test_a_paywalled_page_is_read_and_marked(net: Net) -> None:
    body = PAGE.replace(b"</head>", b'<script type="application/ld+json">{"isAccessibleForFree": false}</script></head>')
    net.serve(PUBLIC_V4, NOT_FOUND, response(body=body, headers=HTML))

    result = _fetch(_fetcher(net))

    assert result.body == body and result.restrictions == frozenset({"paywalled"}) and not result.text_allowed


def test_an_open_page_carries_no_restriction(net: Net) -> None:
    net.serve(PUBLIC_V4, NOT_FOUND, response(body=PAGE, headers=HTML))

    result = _fetch(_fetcher(net))

    assert result.restrictions == frozenset() and result.text_allowed


# --- the robot's page ---------------------------------------------------------------------------


def test_the_robots_page_names_the_agent_as_the_requests_do() -> None:
    page = BOT_PAGE.read_text(encoding="utf-8")

    assert USER_AGENT == "AINewsDeskBot/1.0 (+https://ainewsdesk.ru/bot)"
    assert f"<code>{USER_AGENT}</code>" in page
    assert f"<code>User-agent: {AGENT}\nDisallow: /</code>" in page
    assert 'href="mailto:ainewsdesk4u@gmail.com"' in page
    assert '<link rel="canonical" href="https://ainewsdesk.ru/bot/" />' in page


def test_the_comments_of_the_robots_page_carry_no_cyrillic() -> None:
    """The English edition copies the comments of the source (`/en/bot/` must be English)."""

    page = BOT_PAGE.read_text(encoding="utf-8")
    for comment in re.findall(r"<!--(.*?)-->", page, re.S):
        assert not CYRILLIC.search(comment), comment
