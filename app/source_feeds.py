"""The feeds an owner's day reads, as the administrator lists them.

Step DS-0b.1 of the Discovery v2 stage 2 plan (decision R-D41, the quick path
to a first client on "v1.5"; `openspec/changes/v1-topic-fixes-v1`). Every day
of v1 used to read one list of feeds per instance, `RSS_URLS`
(`app/config.py`), so a client whose niche is not AI was given the
administrator's AI feeds. The administrator now lists an owner's own feeds --
`account_settings.source_feeds` -- and that owner's day reads them instead of
`RSS_URLS` (`EditorialSettings.day_feeds`); an owner without a list reads
`RSS_URLS`, as every owner did before.

A list is checked as text when it is saved and the network is not asked: a
feed that does not answer is a warning of the day it fails on, as a shared
feed's is (`SourceClient.fetch_rss`), never a refusal at the save.
"""

from __future__ import annotations

import ipaddress
import json
import socket
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

# `account_settings` key holding an owner's own feeds: a JSON array of
# addresses. No row -- the owner has no list of their own and their day reads
# `RSS_URLS`. An empty list is never stored: saving one removes the row.
SOURCE_FEEDS_SETTING_KEY = "source_feeds"

# How many feeds one owner may list. A day reads its feeds one after another,
# each with a timeout of twenty seconds, under the generation lock
# (`SourceClient._fetch_rss_real` in `AINewsService.ingest_from_sources`), and
# keeps eight entries of each for the model's selection prompt. Twenty is twice
# the shared list of `.env.example`: room for a niche's publishers, while a list
# that has gone dead costs the pass minutes rather than an hour, and the
# selection prompt grows to about twice the shared day's rather than without
# bound.
MAX_SOURCE_FEEDS = 20

# The longest address accepted. A feed is a host and a path -- the longest of
# the shared list is under a hundred characters; the bound is on a row that
# every start reads and every card sends back, not on any real address.
MAX_FEED_URL_CHARS = 500

# Every refusal starts with this, which is how the transport knows it
# (`source_feeds_invalid`, `app/api/errors.py`); the rest names the line.
REFUSAL_PREFIX = "source feeds:"

_WEB_SCHEMES = frozenset({"http", "https"})


@dataclass(frozen=True, slots=True)
class StoredSourceFeeds:
    """What a stored list yielded: the feeds in force, and why they are not the stored ones.

    `error` is `None` when the row was taken as it is or there was none. A row
    that cannot be read is no list -- the day reads `RSS_URLS` -- and the
    reason comes back with it, for the log and the card, as an unreadable
    topic plan's does (`app.topic_plan.read_stored_plan`).
    """

    feeds: tuple[str, ...] = ()
    error: str | None = None


def _refusal(detail: str) -> ValueError:
    return ValueError(f"{REFUSAL_PREFIX} {detail}")


def _literal_address(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """`host` as the IP address it spells, or `None` for a name.

    Read the way the resolver will read it, without asking it: `inet_aton`
    takes the legacy spellings of IPv4 too -- `2130706433`, `0x7f000001`,
    `0177.0.0.1`, `127.1` -- which `ipaddress` refuses and the fetch would
    still reach.
    """
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    try:
        return ipaddress.IPv4Address(socket.inet_aton(host))
    except (OSError, ValueError):
        return None


def _inward(host: str) -> bool:
    """Whether `host`, as written, points inside the service rather than to the web.

    Only what the text says: `localhost` and a literal address that is not
    global (loopback, private, link-local -- the cloud's metadata at
    169.254.169.254 -- and the like). A name that resolves inward is not seen
    here, since a save does not touch the network; that is the second barrier
    on the VM, and the fetcher of Discovery v2 pins the address it checked
    (`docs/discovery/stage2/plan.md`, step 2.3a).
    """
    name = host.rstrip(".")
    if name == "localhost" or name.endswith(".localhost"):
        return True
    address = _literal_address(name)
    return address is not None and not address.is_global


def validate_source_feeds(value: object) -> list[str]:
    """An owner's feed list as it may be stored, or a `ValueError` naming the line.

    Each address is stripped and a blank one is dropped: the list comes from a
    text field, one address a line. What is left must be an `http` or `https`
    address with a host, without a login or a password in it (they would be
    sent to the feed and written into the day's warnings), not pointing inside
    the service, without whitespace, at most `MAX_FEED_URL_CHARS` long, listed
    once, and there may be at most `MAX_SOURCE_FEEDS` of them. Nothing is
    trimmed to fit: a list that breaks a rule is refused whole, and the line
    that broke it is named. An empty result is a valid list -- the owner goes
    back to `RSS_URLS`.
    """
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise _refusal("expected a list of addresses")
    feeds: list[str] = []
    seen: set[str] = set()
    for line, entry in enumerate(value, start=1):
        if not isinstance(entry, str):
            raise _refusal(f"line {line} is not an address")
        url = entry.strip()
        if not url:
            continue
        if len(url) > MAX_FEED_URL_CHARS:
            raise _refusal(f"line {line} is longer than {MAX_FEED_URL_CHARS} characters")
        if any(char.isspace() or not char.isprintable() for char in url):
            raise _refusal(f"line {line} has a space or a control character in the address")
        try:
            parts = urlsplit(url)
            host = parts.hostname or ""
        except ValueError as exc:
            raise _refusal(f"line {line} is not an address: {exc}") from exc
        if parts.scheme.lower() not in _WEB_SCHEMES:
            raise _refusal(f"line {line} is not an http or https address")
        if "@" in parts.netloc:
            raise _refusal(f"line {line} carries a login or a password before the host")
        if not host:
            raise _refusal(f"line {line} has no host")
        if _inward(host):
            raise _refusal(f"line {line} points inside the service, not to the web: {host}")
        if url in seen:
            raise _refusal(f"line {line} repeats an address listed above")
        seen.add(url)
        feeds.append(url)
    if len(feeds) > MAX_SOURCE_FEEDS:
        raise _refusal(f"{len(feeds)} addresses, at most {MAX_SOURCE_FEEDS} may be listed")
    return feeds


def serialize_source_feeds(feeds: Sequence[str]) -> str:
    """The stored form of a list `validate_source_feeds` accepted."""
    return json.dumps(list(feeds), ensure_ascii=False)


def read_stored_source_feeds(raw: str | None) -> StoredSourceFeeds:
    """Read an owner's stored list: no row is no list, an unreadable row is no list and a reason.

    The row goes through the rules of a save again, so a row written by hand,
    or before a rule existed, cannot have a day ask what a save would refuse.
    """
    if raw is None:
        return StoredSourceFeeds()
    try:
        payload = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        return StoredSourceFeeds(error=f"the stored list is not JSON: {exc}")
    try:
        return StoredSourceFeeds(tuple(validate_source_feeds(payload)))
    except ValueError as exc:
        return StoredSourceFeeds(error=str(exc))
