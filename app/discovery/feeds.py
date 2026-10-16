"""The feeds of a catalogue: read safely, polled once for every owner, every entry through level S (step DS-2.5).

`docs/discovery/04-retrieval.md` §1.8 and C4, `08-threat-model.md` T2-XML, plan
step 2.5. A free module (`app.discovery.paid.FREE_MODULES`): the network goes
through the fetcher, nothing is paid for, no thread of its own.

**Read as a stream, never expanded** (T2-XML). `defusedxml`'s `iterparse`
with every DTD refused: a DOCTYPE -- and with it every entity, an external DTD,
a billion laughs, a quadratic blowup -- refuses the feed before anything of it
is read as an entry. Element by element: an entry is read when it ends and is
then taken out of the tree, so a feed of ten megabytes is never ten megabytes
of objects; at most `MAX_ELEMENTS` elements, `MAX_ATTRIBUTES` attributes and
`MAX_ENTRIES_READ` entries are read -- a feed of millions of empty tags is a
memory bomb a byte limit does not see -- a tag crowded with attributes is
refused before the parse (`crowded_tag`), and of the entries read the
`FEED_ENTRIES` (50) newest stay.

**RSS 2.0, Atom 1.0, RDF (RSS 1.0)**, told by the root and read by local
names, whatever the namespace prefixes. The address of an entry is its
`<link>` (Atom: the alternate one), else a `<guid>` that is a permalink, else
RDF's `rdf:about`, resolved against the feed's own address; only http(s). Its
date is `published`, `pubDate`, `dc:date` or `issued`, else Atom's `updated`;
an entry without one has no date -- `None`, never «now», as v1 has it
(`app/sources.py`, `_parse_datetime`): the page gives it (step 2.4). Its full
text, when the feed carries one -- `content:encoded`, `yandex:full-text`,
Atom's `content` -- is made plain text by a scanner that moves only forward.

**Every entry through the policy.** Level S (`admit_url`) and gate Q8 on its
title and the feed's (`app.discovery.policy.material_level`), when it is
parsed and again when it is served from the cache, by the index of the day:
an entry that fails is not a candidate, and nothing of it is kept but a count.

**A feed speaks for its own site alone** (G-S2, findings I-7 and I-8). An
entry's `<link>` may name any host, and what the feed says of it is the
feed's word, not the page's. Only an entry of the feed's own site
(`same_site` of `app.discovery.policy.index`: the feed's host, a subdomain of
it, or the site a feed's subdomain serves) acts beyond the feed: a title gate
Q8 refuses takes with it whatever was kept of that address before, in every
owner's runs (`DiscoveryStore.drop_materials`), at most `MAX_MATERIALS` of
them a parse. An entry of another site that Q8 refuses is dropped from this
feed and nothing else: were it so, the page says it itself when it is fetched.
And only an entry of the feed's own site keeps the full text the feed carried
as its page's text: another site's «full text» would stand in the pool under
that site's address, its page never fetched -- the entry keeps its summary
and the run fetches the page.

**One download for every owner** (`FeedPoller`). The subscriptions of a pass
are grouped by the hash of the feed's address. A feed polled within
`POLL_INTERVAL` is served from `feed_cache` without a request; otherwise a
conditional GET with the cache's `ETag` and `Last-Modified`: `304` -- the
cached entries, not parsed again; `200` -- the body parsed once, and its
entries cached for everyone. The cache keeps the entries (at most 50, their
summaries at most 600 characters), never the body; a full text the feed
carried goes to `texts` under the hash of its address and the day (R-D7),
for an entry of its own site of the last seven days, and the entry keeps a
reference to it -- unless the feed's answer refused AI processing
(`X-Robots-Tag: noai`, R-D7 variant (б)). The feed is fetched for the first
subscriber whose topic may still be fetched for, and the run's question
(I-D4) is asked of all of them before every request: a topic that may not
gets no request and no entry.

**Fail closed.** Mandatory registers without a synchronisation for 72 hours:
no poll and no entry (I-D11) -- not even from the cache, whose entries passed
a level S that can no longer be trusted.

**One deadline for the pass.** Feeds are polled one after another, and a feed
is asked only while the whole deadline of a fetch (ten seconds) still fits
before the end of the pass: no fetch outlasts the pass. A feed not asked is
the next turn's; the cache serves whatever the time.

**What is written.** Every poll is a row of `fetch_log` (the fetcher's); a
feed poll is not a page load and writes no row of `discovery_queries`
(ADR-D03 item 8). No address, title or text goes into a log line or an
exception (I-D12).
"""

from __future__ import annotations

import hashlib
import heapq
import html
import io
import re
import string
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urljoin, urlsplit
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml import ElementTree as SafeElementTree

from app.discovery.extract import DATE_FEED, MIN_TEXT_CHARS, PageDate, clean_text, parse_date, pool_lead
from app.discovery.fetcher import (
    CHANNEL_FEED,
    KIND_FEED,
    MAX_URL_CHARS,
    POLICY_REASONS,
    REASON_REGISTERS_STALE,
    REASON_ROBOTS_DISALLOWED,
    REASON_TOPIC,
    Fetcher,
    FetchError,
    FetchScope,
    Permit,
    Validators,
)
from app.discovery.policy.index import host_key, same_site
from app.discovery.policy.material_level import MaterialGate
from app.discovery.policy.source_level import admit_url
from app.discovery.store import TEXT_MAX_DAYS, TextRef, url_digest
from app.time_utils import utc_now_naive

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.discovery.policy.index import PolicyIndex
    from app.discovery.store import DiscoveryStore, FeedCache
    from app.service import AINewsService

# --- the numbers -----------------------------------------------------------------------------

# Entries kept of one feed: the newest (`99` C4: «предел записей с ленты в
# окне», 50 to start with).
FEED_ENTRIES = 50
# What is read of a feed at all: elements and entries. A feed of 10 MiB holds
# a few thousand entries with their full texts; past these it is something else.
MAX_ELEMENTS = 100_000
MAX_ENTRIES_READ = 5_000
# The attributes of one start tag. expat collects all of them, and the parser
# builds a list and a dict of them -- keeping each name in a cache of its own
# -- before the element is handed over: ten mebibytes of ` aN=""` on one
# element are a quarter of a gigabyte (red team G-S2, N-6). A body with a tag
# that could carry more is refused before it is parsed (`crowded_tag`); no
# feed or sitemap puts a hundredth of that on an element.
MAX_TAG_ATTRIBUTES = 4096
# The attributes of a whole body: an entry's elements are kept until it ends,
# and the parser's cache keeps every name it saw -- past this many it is read
# no further, as past `MAX_ELEMENTS`. Fifty thousand is ten an entry of the
# most entries a feed is read for.
MAX_ATTRIBUTES = 50_000
# How often a feed is asked (`04-retrieval.md`, «Параметры»: `feeds.poll_interval_minutes`).
POLL_INTERVAL = timedelta(minutes=120)
# The addresses of its own site one parse of a feed may have dropped from the
# whole search file by gate Q8: as many as it keeps entries. A feed that names
# more is not a feed of news, and each drop is a transaction of the file.
MAX_MATERIALS = FEED_ENTRIES
_TITLE_CHARS = 400

FORMAT_RSS = "rss"
FORMAT_ATOM = "atom"
FORMAT_RDF = "rdf"

# How a poll ended, per subscription.
POLL_FETCHED = "fetched"  # a 200, parsed now
POLL_NOT_MODIFIED = "not_modified"  # a 304: the cached entries
POLL_CACHED = "cached"  # polled within the interval: no request
POLL_FAILED = "failed"  # the way there broke, or the feed would not read: what the cache holds
POLL_REFUSED = "refused"  # a gate said no: no request, no entry
POLL_SKIPPED = "skipped"  # the pass ran out of time: the next turn's

REASON_XML_REFUSED = "xml_refused"
REASON_XML_MALFORMED = "xml_malformed"
REASON_NOT_A_FEED = "not_a_feed"
REASON_HTTP_STATUS = "http_status"


class FeedError(Exception):
    """A feed that does not read as one. `reason` is a code and the whole message (I-D12)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# --- one feed --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FeedEntry:
    """One entry of a feed as a candidate takes it: its address, title, summary, date and kept text.

    `own` -- the entry is of the feed's own site (`same_site`): only then does
    what the feed says of it act beyond the feed.
    """

    url: str
    title: str | None = None
    summary: str | None = None
    published: PageDate | None = None
    text: TextRef | None = None
    own: bool = False

    def to_json(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "title": self.title,
            "summary": self.summary,
            "published": self.published.at.isoformat() if self.published else None,
            "precise": bool(self.published and self.published.precise),
            "text": [self.text.url_sha256, self.text.fetched_on, self.text.chars, self.text.text_sha256] if self.text else None,
            "own": self.own,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> FeedEntry | None:
        url = data.get("url")
        if not isinstance(url, str) or not url:
            return None
        published = None
        if isinstance(data.get("published"), str):
            try:
                published = PageDate(datetime.fromisoformat(data["published"]), bool(data.get("precise")), DATE_FEED)
            except ValueError:
                published = None
        text = data.get("text")
        ref = None
        if isinstance(text, list) and len(text) == 4:
            try:
                ref = TextRef(str(text[0]), str(text[1]), int(text[2]), str(text[3]))
            except (TypeError, ValueError):
                ref = None
        return cls(
            url=url,
            title=data.get("title") if isinstance(data.get("title"), str) else None,
            summary=data.get("summary") if isinstance(data.get("summary"), str) else None,
            published=published,
            text=ref,
            own=data.get("own") is True,
        )


@dataclass(frozen=True, slots=True)
class ParsedEntry:
    """An entry as the parser read it: a `FeedEntry` and the full text the feed carried, in memory only."""

    entry: FeedEntry
    full_text: str | None = None


@dataclass(frozen=True, slots=True)
class ParsedFeed:
    """What a feed's body gave: its format and title, the entries kept, and the counts of the rest.

    `materials` -- the hashes of the addresses of the feed's own site gate Q8
    dropped, `MAX_MATERIALS` at most: what was kept of them before, a text or
    a candidate, goes at once (`07` §5.3).
    """

    format: str
    title: str | None
    entries: tuple[ParsedEntry, ...]
    read: int
    dropped: int
    truncated: bool
    materials: tuple[str, ...] = ()


_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)
_BLOCK_TAGS = frozenset(
    {
        "p", "br", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "table", "blockquote",
        "section", "article", "figure", "figcaption", "hr", "pre", "header", "footer",
    }
)


def html_to_text(markup: str) -> str:
    """Plain text of an HTML fragment -- a feed's summary or full text -- in one forward pass.

    Each `find` starts where the last one ended, so an unclosed tag, comment
    or script that runs to the end of ten megabytes costs one pass, not one
    per character; it ends the text there. Scripts and styles are dropped,
    block elements become line breaks, entities are decoded once at the end.
    """

    # Only ASCII is folded: `str.lower` may change a string's length («İ»),
    # and the positions found in one are used in the other.
    lower = markup.translate(_ASCII_LOWER)
    parts: list[str] = []
    position = 0
    while True:
        start = markup.find("<", position)
        if start < 0:
            parts.append(markup[position:])
            break
        parts.append(markup[position:start])
        if markup.startswith("<!--", start):
            end = markup.find("-->", start + 4)
            if end < 0:
                break
            position = end + 3
            continue
        end = markup.find(">", start + 1)
        if end < 0:
            break
        words = lower[start + 1 : end].lstrip("/").split(None, 1)
        name = words[0].rstrip("/") if words else ""
        position = end + 1
        if name in ("script", "style"):
            close = lower.find(f"</{name}", position)
            if close < 0:
                break
            end = lower.find(">", close)
            if end < 0:
                break
            position = end + 1
        elif name in _BLOCK_TAGS:
            parts.append("\n")
    return clean_text(html.unescape("".join(parts)))


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _children(element: Element, *names: str) -> Iterator[Element]:
    for child in element:
        if _local(child.tag) in names:
            yield child


def _first_text(element: Element, *names: str) -> str | None:
    """The text of the first child of the names, in their order of preference."""

    for name in names:
        for child in _children(element, name):
            value = "".join(child.itertext()).strip()
            if value:
                return value
    return None


def _clip(value: str | None, limit: int) -> str | None:
    if not value:
        return None
    text = " ".join(value.split())[:limit]
    return text or None


def host_of(url: str | None) -> str | None:
    """The host of an address as level S compares it (`host_key`), or `None`."""

    try:
        return host_key(urlsplit(url or "").hostname or "")
    except ValueError:
        return None


def _address(value: str | None, base_url: str) -> str | None:
    if not value:
        return None
    try:
        address = urljoin(base_url, value.strip())
    except ValueError:
        return None
    if not address.lower().startswith(("http://", "https://")) or len(address) > MAX_URL_CHARS:
        return None
    return address


_RDF_ABOUT = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}about"


def _entry_url(element: Element, kind: str, base_url: str) -> str | None:
    if kind == FORMAT_ATOM:
        links = list(_children(element, "link"))
        for link in links:
            if link.get("rel", "alternate") == "alternate" and link.get("href"):
                return _address(link.get("href"), base_url)
        return _address(links[0].get("href"), base_url) if links else None
    link = _first_text(element, "link")
    if link:
        return _address(link, base_url)
    for guid in _children(element, "guid"):
        if guid.get("isPermaLink", "true").lower() != "false":
            found = _address((guid.text or "").strip(), base_url)
            if found:
                return found
    return _address(element.get(_RDF_ABOUT), base_url)


def _full_text(element: Element) -> str | None:
    for child in element:
        name = _local(child.tag)
        if name not in ("encoded", "full-text", "content"):
            continue
        if name == "content" and child.get("type", "text").lower() == "xhtml":
            text = clean_text("".join(child.itertext()))
        else:
            text = html_to_text(child.text or "")
        if text:
            return text
    return None


def _parse_entry(element: Element, kind: str, base_url: str, *, now: datetime, feed_host: str | None) -> ParsedEntry | None:
    url = _entry_url(element, kind, base_url)
    if url is None:
        return None
    raw_title = _first_text(element, "title")
    raw_date = _first_text(element, "published", "pubdate", "date", "issued", "updated")
    summary = _first_text(element, "description", "summary")
    return ParsedEntry(
        FeedEntry(
            url=url,
            title=_clip(html_to_text(raw_title), _TITLE_CHARS) if raw_title else None,
            summary=pool_lead(html_to_text(summary)) if summary else None,
            published=parse_date(raw_date, DATE_FEED, now=now),
            own=same_site(host_of(url), feed_host),
        ),
        _full_text(element),
    )


def _rank(entry: FeedEntry, sequence: int) -> tuple[int, datetime, int]:
    """The newer the higher: a dated entry by its date, then an undated one in the feed's order."""

    if entry.published is None:
        return (0, datetime.min, -sequence)
    return (1, entry.published.at, -sequence)


def _format(root: Element) -> str:
    name = _local(root.tag)
    if name == "rss":
        return FORMAT_RSS
    if name == "feed":
        return FORMAT_ATOM
    if name == "rdf":
        return FORMAT_RDF
    raise FeedError(REASON_NOT_A_FEED)


# An attribute takes five bytes at least (` a=""`), so a start tag that could
# carry `MAX_TAG_ATTRIBUTES` is a run at least that long from its `<` to the
# next one -- `<!` (a comment, CDATA), `<?` and `</` are no start tags.
_CROWDED_RUN = re.compile(rb"<[^<!?/][^<]{%d,}" % (5 * MAX_TAG_ATTRIBUTES - 1))


def crowded_tag(body: bytes) -> bool:
    """Whether a start tag of `body` could carry `MAX_TAG_ATTRIBUTES` attributes -- one linear scan, before any parse.

    No `<` is ever inside a tag (XML 1.0: a name, an attribute value), so a
    tag lies between its `<` and the next one: only a run long enough to hold
    that many attributes is looked at, and its `=` -- the one character every
    attribute has -- are counted in C. A `>` inside a quoted value, which
    walks around a scan that stops at the first `>`, changes nothing here; a
    long text after a tag counts its own `=`, and no text has thousands.
    """

    return any(body.count(b"=", run.start(), run.end()) >= MAX_TAG_ATTRIBUTES for run in _CROWDED_RUN.finditer(body))


_LEVEL_S = "S"
_GATE_Q8 = "Q8"


def _refusal(entry: FeedEntry, index: PolicyIndex, gate: MaterialGate, publisher: str | None) -> str | None:
    """Which check refuses an entry -- level S or gate Q8 -- or `None` when it is a candidate."""

    if admit_url(entry.url, index).blocks:
        return _LEVEL_S
    if gate.q8(titles=(entry.title,), publisher=publisher).blocks:
        return _GATE_Q8
    return None


def parse_feed(
    body: bytes,
    *,
    base_url: str,
    index: PolicyIndex,
    gate: MaterialGate,
    now: datetime | None = None,
    limit: int = FEED_ENTRIES,
) -> ParsedFeed:
    """The newest entries of a feed's body that level S and gate Q8 admit -- or `FeedError`.

    `defusedxml` with every DTD refused; one entry in memory at a time; a tag
    crowded with attributes refused before the parse, and the attributes of
    the whole body counted as they come (`MAX_TAG_ATTRIBUTES`, `MAX_ATTRIBUTES`).
    """

    if crowded_tag(body):
        raise FeedError(REASON_XML_REFUSED)
    moment = now or utc_now_naive()
    feed_host = host_of(base_url)
    kept: list[tuple[tuple[int, datetime, int], int, ParsedEntry]] = []
    seen: set[str] = set()
    materials: dict[str, None] = {}
    stack: list[Element] = []
    kind: str | None = None
    title: str | None = None
    elements = attributes = read = dropped = 0
    truncated = False
    try:
        for event, element in SafeElementTree.iterparse(io.BytesIO(body), events=("start", "end"), forbid_dtd=True):
            if event == "start":
                elements += 1
                attributes += len(element.attrib)
                if elements > MAX_ELEMENTS or attributes > MAX_ATTRIBUTES:
                    truncated = True
                    break
                if kind is None:
                    kind = _format(element)
                stack.append(element)
                continue
            stack.pop()
            name = _local(element.tag)
            parent = stack[-1] if stack else None
            if name in ("item", "entry") and parent is not None and _local(parent.tag) in ("channel", "rss", "feed", "rdf"):
                read += 1
                parsed = _parse_entry(element, kind or FORMAT_RSS, base_url, now=moment, feed_host=feed_host)
                refusal = _refusal(parsed.entry, index, gate, title) if parsed is not None else _LEVEL_S
                if refusal is not None:
                    dropped += 1
                    if refusal == _GATE_Q8 and parsed is not None and parsed.entry.own and len(materials) < MAX_MATERIALS:
                        materials.setdefault(url_digest(parsed.entry.url))
                elif parsed is not None and parsed.entry.url not in seen:
                    # The same address twice is one entry: the first, as the feed put it.
                    seen.add(parsed.entry.url)
                    heapq.heappush(kept, (_rank(parsed.entry, read), read, parsed))
                    if len(kept) > limit:
                        heapq.heappop(kept)
                if read >= MAX_ENTRIES_READ:
                    truncated = True
                    break
            elif name == "title" and parent is not None and _local(parent.tag) in ("channel", "feed") and title is None:
                title = _clip(html_to_text("".join(element.itertext())), _TITLE_CHARS)
            if parent is not None and _local(parent.tag) in ("channel", "rss", "feed", "rdf"):
                # Read and done with: out of the tree, so a long feed is not a long
                # tree. By identity: the parser builds a chunk ahead of its events,
                # so the element that just ended is not always the last child.
                try:
                    parent.remove(element)
                except ValueError:
                    pass
    except DefusedXmlException:
        raise FeedError(REASON_XML_REFUSED) from None
    except (ParseError, ValueError, UnicodeError):
        raise FeedError(REASON_XML_MALFORMED) from None
    if kind is None:
        raise FeedError(REASON_NOT_A_FEED)
    entries = tuple(parsed for _, _, parsed in sorted(kept, key=lambda item: item[0], reverse=True))
    return ParsedFeed(kind, title, entries, read, dropped, truncated, tuple(materials))


# --- the poller ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FeedSubscription:
    """A feed of a catalogue, for one owner's topic: the address, whose it is, the run's question (I-D4)."""

    url: str
    scope: FetchScope
    permit: Permit


@dataclass(frozen=True, slots=True)
class FeedPoll:
    """What a pass gave a subscription: how the poll ended, why, the entries, the dropped, whether a request went out.

    `final_url` -- where the request of this pass ended, a redirect followed;
    `None` when no answer was read now (the cache served it).
    """

    url: str
    status: str
    reason: str | None = None
    entries: tuple[FeedEntry, ...] = ()
    dropped: int = 0
    requested: bool = False
    final_url: str | None = None


def _shared_permit(subscriptions: Sequence[FeedSubscription]) -> Permit:
    """The run's question for a feed of several topics: `None` while any of them may be fetched for."""

    def permit() -> str | None:
        reasons = [subscription.permit() for subscription in subscriptions]
        return None if any(reason is None for reason in reasons) else reasons[0]

    return permit


def _validator(value: str | None) -> str | None:
    if value and len(value) <= 256 and value.isascii() and value.isprintable():
        return value
    return None


class FeedPoller:
    """Polls the feeds of the catalogues: once for every owner, through the fetcher and `feed_cache`.

    One poller a pass of the job, with the fetcher of that pass: its index of
    the registers is the fetcher's.
    """

    def __init__(
        self,
        fetcher: Fetcher,
        *,
        store: DiscoveryStore | None,
        interval: timedelta = POLL_INTERVAL,
        now: Callable[[], datetime] = utc_now_naive,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.fetcher = fetcher
        self.store = store
        self.interval = interval
        self.now = now
        self.clock = clock or fetcher.clock or time.monotonic
        self.gate = MaterialGate(fetcher.index)

    @classmethod
    def for_service(cls, service: AINewsService, *, fetcher: Fetcher | None = None, **options: Any) -> FeedPoller:
        return cls(fetcher or Fetcher.for_service(service), store=service.discovery_store, **options)

    def poll(self, subscriptions: Sequence[FeedSubscription], *, until: float) -> list[FeedPoll]:
        """One pass over the subscriptions, a poll per feed, ending by `until` of the fetcher's clock. A result per subscription."""

        results: list[FeedPoll | None] = [None] * len(subscriptions)
        if tuple(self.fetcher.freshness.stale()):
            return [FeedPoll(subscription.url, POLL_REFUSED, REASON_REGISTERS_STALE) for subscription in subscriptions]
        groups: dict[str, list[int]] = {}
        for position, subscription in enumerate(subscriptions):
            groups.setdefault(url_digest(subscription.url), []).append(position)
        for positions in groups.values():
            url = subscriptions[positions[0]].url
            allowed = [position for position in positions if subscriptions[position].permit() is None]
            for position in positions:
                if position not in allowed:
                    results[position] = FeedPoll(url, POLL_REFUSED, REASON_TOPIC)
            if not allowed:
                continue
            outcome = self._poll_feed(url, [subscriptions[position] for position in allowed], until)
            for position in allowed:
                results[position] = outcome
        return [result for result in results if result is not None]

    # --- one feed ---------------------------------------------------------------------------

    def _poll_feed(self, url: str, subscriptions: Sequence[FeedSubscription], until: float) -> FeedPoll:
        digest = url_digest(url)
        moment = self.now()
        cache = self.store.feed_cache(digest) if self.store is not None else None
        if cache is not None and cache.polled_at > moment - self.interval:
            # Asked within the interval -- by this owner or another: no request.
            entries, dropped = self._serve(cache)
            return FeedPoll(url, POLL_CACHED, entries=entries, dropped=dropped)
        if until - self.clock() < self.fetcher.limits.deadline:
            # No fetch outlasts the pass: this feed is the next turn's.
            return FeedPoll(url, POLL_SKIPPED)
        validators = Validators(cache.etag, cache.last_modified) if cache is not None and cache.entries is not None else None
        scope = replace(subscriptions[0].scope, channel=CHANNEL_FEED)
        try:
            result = self.fetcher.fetch(url, kind=KIND_FEED, scope=scope, permit=_shared_permit(subscriptions), validators=validators)
        except FetchError as error:
            if error.reason in POLICY_REASONS or error.reason == REASON_ROBOTS_DISALLOWED:
                # A gate, or the site itself, said no: nothing of the feed is served.
                return FeedPoll(url, POLL_REFUSED, error.reason)
            return self._failed(digest, url, cache, error.reason, status=error.status, moment=moment)
        if result.not_modified and validators is not None and cache is not None:
            self._touch(digest, result.status, moment)
            entries, dropped = self._serve(cache)
            return FeedPoll(url, POLL_NOT_MODIFIED, entries=entries, dropped=dropped, requested=True, final_url=result.final_url or url)
        if not result.ok:
            return self._failed(digest, url, cache, REASON_HTTP_STATUS, status=result.status, moment=moment)
        try:
            parsed = parse_feed(result.body, base_url=result.final_url or url, index=self.fetcher.index, gate=self.gate, now=moment)
        except FeedError as error:
            # A feed that turned into something else is not served from what it was.
            self._touch(digest, result.status, moment)
            return FeedPoll(url, POLL_FAILED, error.reason, requested=True)
        self._drop_materials(parsed.materials)
        entries = tuple(self._keep_text(item, allowed=result.text_allowed, moment=moment) for item in parsed.entries)
        if self.store is not None:
            self.store.put_feed(
                digest,
                etag=_validator(result.headers.get("etag")),
                last_modified=_validator(result.headers.get("last-modified")),
                title=parsed.title,
                entries=[entry.to_json() for entry in entries],
                body_sha256=hashlib.sha256(result.body).hexdigest(),
                http_status=result.status,
                polled_at=moment,
            )
        return FeedPoll(url, POLL_FETCHED, entries=entries, dropped=parsed.dropped, requested=True, final_url=result.final_url or url)

    def _keep_text(self, parsed: ParsedEntry, *, allowed: bool, moment: datetime) -> FeedEntry:
        """The entry with its full text kept by R-D7: the feed's own site's article of the last seven days, unrefused.

        A «full text» of another site's page is the feed's word, not that
        site's: kept under the page's address it would stand in the pool as
        the page's own, and no page would be fetched (G-S2, finding I-8). The
        entry keeps its summary as the lead, and the run fetches the page.
        """

        entry = parsed.entry
        text = parsed.full_text
        if self.store is None or not entry.own or not allowed or not text or len(text) < MIN_TEXT_CHARS:
            return entry
        if entry.published is not None and entry.published.at < moment - timedelta(days=TEXT_MAX_DAYS):
            return entry
        return replace(entry, text=self.store.put_text(url_digest(entry.url), text, fetched_at=moment))

    def _serve(self, cache: FeedCache | None) -> tuple[tuple[FeedEntry, ...], int]:
        """The cached entries level S and gate Q8 still admit, by today's index of the registers."""

        entries: list[FeedEntry] = []
        materials: dict[str, None] = {}
        dropped = 0
        for data in (cache.entries or []) if cache is not None else []:
            entry = FeedEntry.from_json(data)
            refusal = _refusal(entry, self.fetcher.index, self.gate, cache.title if cache else None) if entry else _LEVEL_S
            if refusal is None and entry is not None:
                entries.append(entry)
                continue
            dropped += 1
            if refusal == _GATE_Q8 and entry is not None and entry.own and len(materials) < MAX_MATERIALS:
                materials.setdefault(url_digest(entry.url))
        self._drop_materials(tuple(materials))
        return tuple(entries), dropped

    def _drop_materials(self, digests: Sequence[str]) -> None:
        """Gate Q8 at once (`07` §5.3): what was kept of a material of the feed's own site -- its text, a candidate -- goes."""

        if self.store is not None and digests:
            self.store.drop_materials(digests)

    def _touch(self, digest: str, status: int | None, moment: datetime) -> None:
        if self.store is not None:
            self.store.touch_feed(digest, http_status=status, polled_at=moment)

    def _failed(self, digest: str, url: str, cache: FeedCache | None, reason: str, *, status: int | None, moment: datetime) -> FeedPoll:
        """A poll that brought nothing new: asked again after the interval, and what the cache holds still serves."""

        self._touch(digest, status, moment)
        entries, dropped = self._serve(cache)
        return FeedPoll(url, POLL_FAILED, reason, entries=entries, dropped=dropped, requested=True)
