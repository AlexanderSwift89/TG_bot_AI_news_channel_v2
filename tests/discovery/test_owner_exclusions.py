"""«Исключить сайт» holds for every spelling of the site's address (G-S2, finding N-3).

The owner's exclusion is kept in level S's form of the host (`site_address` ->
`host_key`: ASCII, no `www.`, no final dot). A run compared it with the host of
a candidate's address as `urlsplit` gave it (`runs._host`): Unicode for an
internationalised name, the final dot kept. The fetcher then opened the same
site either way (`Fetcher._parse` -> `_ascii_name`), and level S read the two
spellings as one site (`address_key`) -- only the owner's exclusion did not.
A candidate's host is level S's form now, and `host_matches` reads both sides
so.
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest

from app.discovery.catalog import KIND_EXCLUDED, STATE_EXCLUDED, host_matches, site_address
from app.discovery.feeds import FeedEntry
from app.discovery.policy.index import address_key
from app.discovery.runs import _host
from tests.discovery import _fetch as fake

OWNER = "owner-a"
SLUG = "cars"
NOW = datetime(2026, 10, 14, 6, 0)


def _exclude(service, typed: str) -> str:
    _url, host = site_address(typed)
    stamp = NOW.isoformat()
    with service.db.lock:
        service.db.conn.execute(
            "INSERT INTO owner_sources(account_id, topic_slug, url, host, kind, state, origin, why, added_at, added_by, "
            "updated_at, updated_by) VALUES(?, ?, ?, ?, ?, ?, 'owner', '{}', ?, 'owner', ?, 'owner')",
            (OWNER, SLUG, host, host, KIND_EXCLUDED, STATE_EXCLUDED, stamp, stamp),
        )
        service.db.conn.commit()
    return host


@pytest.mark.parametrize(
    ("typed", "entry_url"),
    [
        ("пример.рф", "https://пример.рф/news/1"),  # the feed writes the name as it reads
        ("excluded.example", "https://excluded.example./news/1"),  # a final dot: the same name in DNS
        ("excluded.example", "https://EXCLUDED.example./news/1"),
        ("excluded.example", "https://www.excluded.example/news/1"),
        ("https://www.пример.рф/", "https://xn--e1afmkfd.xn--p1ai/news/2"),
    ],
)
def test_an_excluded_site_stays_out_whatever_the_spelling(service, typed: str, entry_url: str) -> None:
    host = _exclude(service, typed)
    candidate = service.runs._from_feed(FeedEntry(url=entry_url, title="Новость"), 0, 0, NOW)

    admitted = service.runs._admitted(SimpleNamespace(account_id=OWNER, topic_slug=SLUG), [candidate])

    # Level S reads the address as the excluded site itself, and the fetcher would open it.
    assert address_key(entry_url)[0] == host
    assert host_matches(fake.fetcher(fake.Net(fake.Clock()))._parse(entry_url).host, (host,))
    assert candidate.host == host
    assert admitted == [], f"the owner excluded {host!r}; the run kept {candidate.url!r} (host {candidate.host!r})"


def test_a_host_is_level_s_form_and_the_match_reads_both_sides_so() -> None:
    assert _host("https://Пример.РФ./a") == "xn--e1afmkfd.xn--p1ai"
    assert _host("https://WWW.News.Example.TEST/a") == "news.example.test"
    # No domain, no host: level S refuses an address by number anyway.
    assert _host("https://93.184.216.34/a") == "" and _host("not a url") == ""
    assert host_matches("news.пример.рф.", ("xn--e1afmkfd.xn--p1ai",))
    assert host_matches("xn--e1afmkfd.xn--p1ai", ("пример.рф",))
    assert host_matches("www.excluded.example", ("excluded.example.",))
    assert not host_matches("notexcluded.example", ("excluded.example",))
    assert not host_matches("excluded.example", ())
