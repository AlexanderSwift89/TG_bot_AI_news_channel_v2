"""The fetcher of Discovery v2: the one way an address of the open web is opened (step DS-2.3a).

Until now the service read addresses it chose itself -- the feeds of `.env`,
the GNews endpoint. A run of v2 opens what a search engine, a feed or an
owner names, so the address is the other side's choice, and so is every byte
that comes back (`docs/discovery/08-threat-model.md` T1). `app.http_client`
was not made for that: it follows a redirect wherever it leads, resolves a
name again on its own, reads a body until the server stops. This module opens
every page, feed and sitemap of v2 instead, and refuses before a byte leaves
whatever the gates of `08` T2 and plan step 2.3a refuse:

1. **Only http and https** -- `file:`, `ftp:`, `data:`, `javascript:` and an
   address without a scheme are refused (`scheme_not_allowed`).
2. **Level S before the name is resolved, and at every redirect**
   (`app.discovery.policy.source_level.admit_url`): a register's site, a
   platform of the catalogue, a host that is not a domain.
3. **Every address of the name is global.** An address the host spells --
   decimal, octal, hex, short (`127.1`), IPv4-mapped, NAT64, 6to4, Teredo --
   is read as the address it is, and a name is resolved once and refused if
   *any* of its addresses is loopback, private (CGNAT included), link-local
   (the cloud's metadata, 169.254.169.254), unspecified, multicast or reserved
   (`address_class`). The table is ours, not `ipaddress.is_global`: that one
   changed between the patch releases CI and the image run, and reads
   `64:ff9b::7f00:1` -- loopback behind NAT64 -- as global.
4. **The checked address is the one connected to.** The resolver is
   injected and asked once per hop; the socket connects to the address that
   passed (3), never to the name, and TLS is negotiated for the name itself
   (SNI and the certificate's host): a name that answers a public address to
   the check and a private one to the connection (DNS rebinding) never gets
   the second question.
5. **At most five redirects**, followed by hand: each hop is a new address,
   checked from (1) again.
6. **No `user:pass@`** in an address (`credentials_in_url`).
7. **One deadline of at most ten seconds for the whole fetch** -- the
   redirects, the connection, the TLS handshake, the headers and the body.
   It starts once the run's first question (below) is answered: that
   question may wait for `db.lock`, and a wait of ours is not the other
   side's time. Every read of the socket is given what is left of it
   (`settimeout`), so a server that sends its headers a byte at a time is
   cut at the deadline, not at the tenth byte of a ten-second timeout per
   read.
8. **Limits**: a page or a sitemap 2 MiB, a feed 10 MiB, counted as the body
   arrives and once inflated, and on the socket itself -- what `http.client`
   reads on its own, a chunk whose size it takes for `-1` among it, ends at
   the limit too; the head 64 KiB. A chunk's size is hex digits (RFC 9112),
   anything else is a broken answer. A body is inflated only by its
   `Content-Encoding` -- gzip or deflate, by `zlib` with a ceiling on the
   output -- and a body that starts with the signature of a compressed
   stream without one is refused, as are `br` and `zstd`: the extractor of
   step 2.4 inflates whatever starts like gzip or zstd without a limit of
   ours (`docs/discovery/04-retrieval.md` §3.4, decision R-D38).
9. **No proxy, no second try**: the module opens sockets itself, so no
   variable of the environment routes it anywhere (gate Q5); a certificate
   that does not verify ends the fetch (gate Q7) -- nothing is read another
   way, unlike the RSS of v1.
10. **One request a second to a host**, across the process (`HostPacer`).

**Before each request** the fetcher also asks the run whether the topic may
still be fetched for (`permit`, I-D4: a topic forbidden, not approved,
suspended or with a stale verdict gets no request) and whether the policy's
registers are fresh (I-D11: a mandatory register without a synchronisation
for 72 hours closes every load of v2). The run checks the same before it
starts a step (plan §5); the fetcher asks again before every request,
redirects included, so a topic stopped mid-step stops the step.

**`robots.txt` and the publisher's answer** (step 2.3b, `app/discovery/robots.py`).
Before a page, a feed, a sitemap or a probe is requested, the `robots.txt` of
its origin must allow its path -- asked once the hop's own name is resolved
and every address of it checked, so a name that resolves inward is refused
as such; read through these same gates within the same deadline, and only
while three of its ten seconds are left; kept a day in the search file and
in the fetcher, an answer of an unreachable site an hour, a read our own
clock cut not at all -- and every origin a redirect leads to is asked its
own. A page whose `X-Robots-Tag` says `noai` is answered without its body;
one whose markup says `noai` or `isAccessibleForFree: false` with it. Either
way `FetchResult.restrictions` names what the publisher said, and the caller
keeps the title and the snippet of the search result alone (decision R-D7,
variant (б)). A feed's `X-Robots-Tag` is read the same way, its body kept:
its titles and summaries are the caller's, its full texts are not (step 2.5).

**Locks and threads.** A free module (`app.discovery.paid.FREE_MODULES`): no
paid client, no thread of its own (the rule of the pools). It refuses to
start under `db.lock`, the search file's lock or the generator's (I-D2), and
writes its journals after the network, one lock at a time.

**What is written** (plan §2.3, ADR-D03 item 8): every fetch leaves a row of
`fetch_log` in the search file -- the hash of the address and, unless a gate
of the policy refused it (Q6) or it is no web address, the address without its
`user:pass@` (`redact_url`), how it ended and why, the status, the bytes, the
time. A page load leaves one row of `discovery_queries` in
the main database as well, the evidence of `docs/discovery/07-topic-policy.md`
§5.4: its owner and versions, the gates it passed or failed, the status --
the hash of the address, never the address (R-D42).

What the module never puts into an exception, a log line or a job's error is
an address, a brief or a query: `FetchError` carries a code (I-D12).
"""

from __future__ import annotations

import http.client
import io
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
import zlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import quote, urljoin, urlsplit

from app.db import lock_state
from app.discovery import journal
from app.discovery.policy.catalogue import POLICY_VERSION
from app.discovery.policy.gates import BLOCK, PASS
from app.discovery.policy.index import PolicyIndex, load_index
from app.discovery.policy.source_level import S, admit_url
from app.discovery.robots import (
    ROBOTS_BYTES,
    UNREACHABLE,
    RobotsTxt,
    RobotsVerdict,
    decode_robots,
    header_restrictions,
    page_restrictions,
    robots_reachable,
    robots_verdict,
)
from app.discovery.store import RobotsEntry, url_digest
from app.http_client import redact_url, tls_context
from app.time_utils import utc_now_naive

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.db import Database
    from app.discovery.store import DiscoveryStore
    from app.service import AINewsService

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

# --- who knocks ------------------------------------------------------------------------------

# An honest robot with a page that says who it is, what it takes and how to
# refuse it (decision R-D7, `07` §2.2 item 7) -- never the browser's name v1
# borrows for its feeds (`app.http_client.BROWSER_USER_AGENT`).
AGENT = "AINewsDeskBot"
AGENT_VERSION = "1.0"
AGENT_PAGE = "https://ainewsdesk.ru/bot"
USER_AGENT = f"{AGENT}/{AGENT_VERSION} (+{AGENT_PAGE})"

# --- what is fetched, and how much of it -----------------------------------------------------

KIND_PAGE = journal.KIND_PAGE  # an article: the journal of page loads, then the extractor (step 2.4)
KIND_FEED = "feed"  # a feed of the catalogue (step 2.5)
KIND_SITEMAP = "sitemap"  # a news sitemap of a site (step 2.8)
KIND_PROBE = "probe"  # a page of a site the catalogue looks for a feed on (step 2.8)
KIND_ROBOTS = "robots"  # an origin's robots.txt, asked before any of the above (step 2.3b)
KINDS = (KIND_PAGE, KIND_FEED, KIND_SITEMAP, KIND_PROBE, KIND_ROBOTS)

MIB = 1024 * 1024

# The gates of `08` T2 and plan step 2.3a, as numbers. A limit may be set lower
# -- a test does, so that a deadline takes a fraction of a second -- never
# higher: `FetchLimits` refuses it. They are not settings of `.env` or of the
# console: a gate of safety is not a knob (`04-retrieval.md`, «Параметры»).
DEADLINE_SECONDS = 10.0
# A name lookup has no timeout a caller can set: `getaddrinfo` waits for the
# resolver, and glibc's default -- five seconds, two tries -- lets one lookup
# outlast the ten-second deadline the fetcher checks only when the lookup
# returns (G-S2 N-9). The wait is this module's, and only this module's: two
# seconds, or what is left of the deadline, whichever is less. The container's
# resolver is not touched, so MAX and the feeds of v1 keep their own.
DNS_LOOKUP_SECONDS = 2.0
# A lookup that outlives the wait cannot be cancelled; it still holds a slot
# until the resolver returns. Past this many, another name is a timeout
# rather than one more thread.
DNS_LOOKUP_IN_FLIGHT = 8
_DNS_SLOTS = threading.BoundedSemaphore(DNS_LOOKUP_IN_FLIGHT)
MAX_REDIRECTS = 5
PAGE_BYTES = 2 * MIB
FEED_BYTES = 10 * MIB
# The status line and the headers. `http.client` takes a line of 64 KiB and a
# hundred of them; a head of 6 MiB is a body in disguise.
HEAD_BYTES = 64 * 1024
HOST_INTERVAL_SECONDS = 1.0
# An address longer than this is not a news page.
MAX_URL_CHARS = 4096

# The ports a news site answers on. Another port on a global address is
# another service of somebody else's -- mail, a database -- that a GET has no
# business knocking on (`08` T1, the OWASP case of an SSRF to a third party).
WEB_PORTS = frozenset({80, 443, 8080, 8443})

# What each kind may be: `08` T2, a type outside the list is refused.
# `robots.txt` has no list: RFC 9309 reads whatever text comes as rules, and a
# page that is not rules -- a soft 404 in HTML -- reads as none.
MEDIA_TYPES: Mapping[str, tuple[str, ...]] = {
    KIND_PAGE: ("text/html", "application/xhtml+xml"),
    KIND_PROBE: ("text/html", "application/xhtml+xml"),
    KIND_FEED: ("application/rss+xml", "application/atom+xml", "application/rdf+xml", "application/xml", "text/xml"),
    KIND_SITEMAP: ("application/xml", "text/xml"),
}
ACCEPT: Mapping[str, str] = {
    KIND_PAGE: "text/html,application/xhtml+xml;q=0.9",
    KIND_PROBE: "text/html,application/xhtml+xml;q=0.9",
    KIND_FEED: "application/rss+xml,application/atom+xml,application/rdf+xml;q=0.9,application/xml;q=0.8,text/xml;q=0.8",
    KIND_SITEMAP: "application/xml,text/xml;q=0.9",
    KIND_ROBOTS: "text/plain",
}
# How long an answer for `robots.txt` holds: a day (RFC 9309 §2.4); a 5xx, a
# 429, a connection the site refused or broke, an hour -- the site is closed
# until it is asked again, and an hour is how long that lasts. A read our own
# clock cut is no answer, and is kept for nobody (`Fetcher._read_robots`).
ROBOTS_HOLDS = timedelta(hours=24)
ROBOTS_RETRY = timedelta(hours=1)
# A `robots.txt` not yet kept is asked only while this share of a fetch's
# deadline is left -- three seconds of ten: what could not be read in time
# is not asked at all, and the page waits for a fetch of its own.
ROBOTS_MIN_SHARE = 0.3

# What the journal says of the fetch -- the column `outcome` of both journals.
OUTCOME_FETCHED = "fetched"
OUTCOME_NOT_MODIFIED = "not_modified"
OUTCOME_HTTP_ERROR = "http_error"
OUTCOME_REFUSED = "refused"
OUTCOME_FAILED = "failed"

# Why a fetch was refused (a gate said no) or failed (the way there broke).
# Codes, never an address (I-D12).
REASON_SCHEME = "scheme_not_allowed"
REASON_BAD_URL = "bad_url"
REASON_CREDENTIALS = "credentials_in_url"
REASON_PORT = "port_not_allowed"
REASON_LOOPBACK = "loopback"
REASON_PRIVATE = "private"
REASON_LINK_LOCAL = "link_local"
REASON_UNSPECIFIED = "unspecified"
REASON_MULTICAST = "multicast"
REASON_RESERVED = "reserved"
REASON_TOPIC = "topic_not_allowed"
REASON_REGISTERS_STALE = "registers_stale"
REASON_RATE = "rate_limited"
REASON_REDIRECTS = "too_many_redirects"
REASON_TOO_LARGE = "too_large"
REASON_MEDIA_TYPE = "unsupported_media_type"
REASON_ENCODING = "unsupported_encoding"
REASON_COMPRESSED = "compressed_without_encoding"
REASON_TIMEOUT = "timeout"
REASON_DNS = "dns_failed"
REASON_CONNECT = "connect_failed"
REASON_TLS = "tls"
REASON_PROTOCOL = "protocol"
REASON_CONNECTION_LOST = "connection_lost"
REASON_ROBOTS_DISALLOWED = "robots_disallowed"
REASON_ROBOTS_UNREACHABLE = "robots_unreachable"

ADDRESS_REASONS = frozenset(
    {REASON_LOOPBACK, REASON_PRIVATE, REASON_LINK_LOCAL, REASON_UNSPECIFIED, REASON_MULTICAST, REASON_RESERVED}
)
# Why a read ended that says nothing of the site: our deadline -- the page's,
# which the hops and the waits before the read spent part of -- the pacer of
# a host, our resolver. A `robots.txt` read that ends so is no answer.
_OUR_REASONS = frozenset({REASON_TIMEOUT, REASON_RATE, REASON_DNS})
# Refused by a gate of the topic policy: of such an address only its hash and
# the reason are kept (gate Q6) -- level S, a topic that may not be fetched
# for (I-D4), stale registers (I-D11).
POLICY_REASONS = frozenset(
    {"not_web", "not_a_domain", "excluded_address", REASON_TOPIC, REASON_REGISTERS_STALE}
)
# A failure of the way, not a decision: everything else is a refusal.
FAILURES = frozenset(
    {REASON_TIMEOUT, REASON_DNS, REASON_CONNECT, REASON_TLS, REASON_PROTOCOL, REASON_CONNECTION_LOST}
)

GATE_TOPIC = "I-D4"
GATE_REGISTERS = "I-D11"
GATE_ADDRESS = "address"
GATE_NETWORK = "network"
GATE_ANSWER = "answer"
GATE_ROBOTS = "robots"
GATE_PUBLISHER = "publisher"
# The publisher's answer is not a gate: the page is fetched, and only its title
# and snippet may be used.
TITLE_ONLY = "title_only"

REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_CHUNK = 64 * 1024
_BUFFER = 16 * 1024
# What the body of an answer may take on the wire beyond its limit -- a
# sixteenth of the limit and this: the framing of a chunked body (a size line
# and a CRLF a chunk, under a sixteenth of the body while its chunks are 128
# bytes or more) and what `http.client` reads ahead of the fetcher. The body
# is counted as it is handed over (`Fetcher._body`); this counts the socket
# (`_Wire.body_budget`).
_WIRE_SLACK = 128 * 1024
# The longest line `http.client` reads (its `_MAXLINE`), a chunk's size line among them.
_MAX_LINE = 64 * 1024
# A chunk's size as RFC 9112 §7.1 writes it: hex digits and nothing else.
_CHUNK_SIZE = re.compile(rb"[0-9A-Fa-f]+")
# How many gzip members a body may hold: an HTTP body holds one, and each
# member costs a decompressor of its own (`app.http_client`, the same ceiling).
_MAX_GZIP_MEMBERS = 16
_GZIP_WBITS = 16 + zlib.MAX_WBITS


class FetchError(Exception):
    """A fetch that ended without an answer: a gate refused it, or the way there broke.

    `reason` is a code and the whole message: no address, brief or query
    reaches a log line or a job's error through it (I-D12). `gate` -- which
    check said so; `refs` -- what it matched (a register, a topic's state),
    for the administrator's journal; `status` -- the HTTP status, when there
    was one.
    """

    def __init__(
        self, reason: str, *, gate: str | None = None, refs: Sequence[str] = (), status: int | None = None
    ) -> None:
        super().__init__(reason)
        self.reason = reason
        self.gate = gate
        self.refs = tuple(refs)
        self.status = status

    @property
    def refused(self) -> bool:
        return self.reason not in FAILURES

    @property
    def outcome(self) -> str:
        return OUTCOME_FAILED if self.reason in FAILURES else OUTCOME_REFUSED


# --- addresses -------------------------------------------------------------------------------

_net = ipaddress.ip_network

# IPv4 that is not the open internet (the IANA special-purpose registry). The
# reason names the class a journal can tell apart.
_V4_CLASSES: tuple[tuple[ipaddress.IPv4Network, str], ...] = (
    (_net("0.0.0.0/8"), REASON_UNSPECIFIED),
    (_net("10.0.0.0/8"), REASON_PRIVATE),
    (_net("100.64.0.0/10"), REASON_PRIVATE),  # CGNAT, the shared address space of RFC 6598
    (_net("127.0.0.0/8"), REASON_LOOPBACK),
    (_net("169.254.0.0/16"), REASON_LINK_LOCAL),  # the cloud's metadata, 169.254.169.254
    (_net("172.16.0.0/12"), REASON_PRIVATE),
    (_net("192.0.0.0/24"), REASON_RESERVED),
    (_net("192.0.2.0/24"), REASON_RESERVED),
    (_net("192.88.99.0/24"), REASON_RESERVED),  # the anycast relays of 6to4
    (_net("192.168.0.0/16"), REASON_PRIVATE),
    (_net("198.18.0.0/15"), REASON_RESERVED),
    (_net("198.51.100.0/24"), REASON_RESERVED),
    (_net("203.0.113.0/24"), REASON_RESERVED),
    (_net("224.0.0.0/4"), REASON_MULTICAST),
    (_net("240.0.0.0/4"), REASON_RESERVED),  # with the broadcast 255.255.255.255
)
# IPv6: the global unicast space is 2000::/3, and inside it a few blocks that
# are not; everything outside it is refused. Two prefixes carry an IPv4
# address and are judged by it: IPv4-mapped `::ffff:0:0/96` and the NAT64 of
# RFC 6052, `64:ff9b::/96` -- `64:ff9b::7f00:1` is 127.0.0.1 behind a gateway.
_V6_GLOBAL = _net("2000::/3")
_V6_NAT64 = _net("64:ff9b::/96")
_V6_CLASSES: tuple[tuple[ipaddress.IPv6Network, str], ...] = (
    (_net("::/128"), REASON_UNSPECIFIED),
    (_net("::1/128"), REASON_LOOPBACK),
    (_net("fe80::/10"), REASON_LINK_LOCAL),
    (_net("fc00::/7"), REASON_PRIVATE),  # unique local addresses
    (_net("ff00::/8"), REASON_MULTICAST),
    (_net("2001::/23"), REASON_RESERVED),  # the IETF's blocks, Teredo's 2001::/32 among them
    (_net("2001:db8::/32"), REASON_RESERVED),
    (_net("2002::/16"), REASON_RESERVED),  # 6to4: an IPv4 address behind a relay
    (_net("3fff::/20"), REASON_RESERVED),
)


def address_class(address: IPAddress) -> str | None:
    """Why a connection to `address` is refused -- the class it belongs to -- or `None` for a global one."""

    if isinstance(address, ipaddress.IPv4Address):
        for network, reason in _V4_CLASSES:
            if address in network:
                return reason
        return None
    if address.ipv4_mapped is not None:
        return address_class(address.ipv4_mapped)
    if address in _V6_NAT64:
        return address_class(ipaddress.IPv4Address(int(address) & 0xFFFF_FFFF))
    for network, reason in _V6_CLASSES:
        if address in network:
            return reason
    if address not in _V6_GLOBAL:
        return REASON_RESERVED
    return None


# The way a URL may spell an IPv4 address beside the dotted quad: what
# `inet_aton` -- and so `getaddrinfo` -- reads, and what the URL standard
# reads a host ending in a number as. `http://2130706433/`,
# `http://0177.0.0.1/`, `http://0x7f000001/` and `http://127.1/` are all
# 127.0.0.1, and a check that compares text would let each of them through.
_NUMBER_LABEL = re.compile(r"(?:0[xX][0-9a-fA-F]*|[0-9]+)")


def _number(label: str) -> int:
    if label[:2] in ("0x", "0X"):
        return int(label[2:] or "0", 16)
    if len(label) > 1 and label.startswith("0"):
        if set(label) - set("01234567"):
            raise FetchError(REASON_BAD_URL, gate=GATE_ADDRESS)
        return int(label, 8)
    return int(label)


def spelled_address(host: str) -> IPAddress | None:
    """The address `host` spells, in any of its forms, or `None` for a name.

    A host whose last label is a number is an address or nothing: the URL
    standard reads it so, and `example.123` or `1.2.3.4.5` are refused
    (`FetchError`) rather than resolved as names.
    """

    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    labels = host.split(".")
    if labels and labels[-1] == "":
        labels = labels[:-1]
    if not labels or not _NUMBER_LABEL.fullmatch(labels[-1]):
        return None
    if len(labels) > 4 or not all(_NUMBER_LABEL.fullmatch(label) for label in labels):
        raise FetchError(REASON_BAD_URL, gate=GATE_ADDRESS)
    *front, last = (_number(label) for label in labels)
    if any(part > 255 for part in front) or last >= 256 ** (4 - len(front)):
        raise FetchError(REASON_BAD_URL, gate=GATE_ADDRESS)
    value = last
    for position, part in enumerate(front):
        value += part << (8 * (3 - position))
    return ipaddress.IPv4Address(value)


# A domain name as the request names it: ASCII labels, at least two, a top
# label that is not a number.
_LABEL = "[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_NAME = re.compile(f"(?:{_LABEL}\\.)+(?!\\d+$){_LABEL}")
# Names that never lead to the open internet: loopback by definition (RFC
# 6761), the mDNS of a local network, the private-use top-level domain,
# home networks (RFC 8375) and Tor (RFC 7686).
_LOOPBACK_NAMES = ("localhost",)
_INWARD_SUFFIXES = ("local", "internal", "home.arpa", "onion")
# A character that never belongs in an address: the controls, CR and LF among
# them -- a request line split in two is a request of the attacker's.
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_PATH_SAFE = "/%:@!$&'()*+,;=-._~"
_QUERY_SAFE = _PATH_SAFE + "?"


@dataclass(frozen=True, slots=True)
class _Target:
    """One hop: the address as given and what a request to it is made of."""

    url: str
    scheme: str
    host: str
    port: int
    path: str

    @property
    def default_port(self) -> bool:
        return self.port == (443 if self.scheme == "https" else 80)

    @property
    def authority(self) -> str:
        return self.host if self.default_port else f"{self.host}:{self.port}"

    @property
    def origin(self) -> str:
        return f"{self.scheme}://{self.authority}"


def _ascii_name(host: str) -> str:
    name = host.rstrip(".")
    try:
        name = name.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise FetchError(REASON_BAD_URL, gate=GATE_ADDRESS) from None
    if name in _LOOPBACK_NAMES or name.endswith(tuple(f".{suffix}" for suffix in _LOOPBACK_NAMES)):
        raise FetchError(REASON_LOOPBACK, gate=GATE_ADDRESS)
    if name in _INWARD_SUFFIXES or name.endswith(tuple(f".{suffix}" for suffix in _INWARD_SUFFIXES)):
        raise FetchError(REASON_RESERVED, gate=GATE_ADDRESS)
    if not _NAME.fullmatch(name):
        raise FetchError(REASON_BAD_URL, gate=GATE_ADDRESS)
    return name


# A segment of a path that is `.` or `..` however it is written: `%2e` is a
# dot to a browser (the URL standard) and to a server that decodes before it
# resolves (RFC 3986 §5.2.4).
_DOT_SEGMENTS = frozenset({".", "%2e"})
_DOUBLE_DOT_SEGMENTS = frozenset({"..", ".%2e", "%2e.", "%2e%2e"})


def _without_dot_segments(path: str) -> str:
    """`path` with its dot segments resolved, as a browser sends it -- the path level S and `robots.txt` judged.

    `/x/../news/1` is `/news/1` to the server that answers it: sent as
    written, the page behind a refused prefix or a `Disallow` was served
    while the gates read another path (red team G-S2, N-4). Empty segments
    stay: a browser keeps them, and level S reads them its own way.
    """

    if "." not in path and "%2e" not in path.lower():
        return path
    segments = path.split("/")
    resolved: list[str] = []
    for position, segment in enumerate(segments):
        last = position == len(segments) - 1
        word = segment.lower()
        if word in _DOT_SEGMENTS or word in _DOUBLE_DOT_SEGMENTS:
            if word in _DOUBLE_DOT_SEGMENTS and len(resolved) > 1:
                resolved.pop()
            if last:
                resolved.append("")
            continue
        resolved.append(segment)
    return "/".join(resolved)


def _request_target(path: str, query: str) -> str:
    target = quote(_without_dot_segments(path) or "/", safe=_PATH_SAFE)
    if not target.startswith("/"):
        target = "/" + target
    if query:
        target += "?" + quote(query, safe=_QUERY_SAFE)
    return target


# --- the seams: how a name is resolved, how an address is reached -----------------------------


class Resolver(Protocol):
    def __call__(self, host: str, port: int) -> Sequence[IPAddress | str]: ...


class Connector(Protocol):
    def __call__(self, address: IPAddress, port: int, timeout: float) -> Any: ...


def resolve_host(host: str, port: int) -> list[IPAddress]:
    """The addresses of `host` from the system's resolver, each once, in its order.

    `AI_ADDRCONFIG`: only the families this machine has an address of, so an
    IPv4-only VM is not handed an IPv6 address first. The lookup itself has
    the resolver's timeout; the fetcher stops waiting after `DNS_LOOKUP_SECONDS`
    or what is left of its deadline (G-S2 N-9). The container's `resolv.conf`
    is not changed.
    """

    found: list[IPAddress] = []
    for family, _type, _proto, _name, sockaddr in socket.getaddrinfo(
        host, port, 0, socket.SOCK_STREAM, 0, socket.AI_ADDRCONFIG
    ):
        if family not in (socket.AF_INET, socket.AF_INET6):
            continue
        address = ipaddress.ip_address(sockaddr[0])
        if address not in found:
            found.append(address)
    return found


def connect_tcp(address: IPAddress, port: int, timeout: float) -> socket.socket:
    """A TCP connection to exactly `address`: an address, never a name, so nothing is resolved again."""

    family = socket.AF_INET6 if isinstance(address, ipaddress.IPv6Address) else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        sock.connect((str(address), port))
    except BaseException:
        sock.close()
        raise
    return sock


AddressGate = Callable[[IPAddress], "str | None"]


class Freshness(Protocol):
    """What `app.discovery.policy.freshness.RegisterFreshness` answers: the mandatory registers that are stale."""

    def stale(self) -> Sequence[str]: ...


# The run's answer before every request (I-D4): `None` while the topic may be
# fetched for, a code of why not -- forbidden, not approved, suspended, a
# verdict of another version -- otherwise.
Permit = Callable[[], "str | None"]


class HostPacer:
    """At most one request a second to each host, across the process (plan step 2.3a, item 10).

    A slot is reserved under a lock and waited for outside it: two threads
    asking for the same host get slots a second apart, and neither holds the
    lock while it sleeps. A host is its name as the request names it -- a
    politeness rule per server, not per registrable domain. The clock is the
    fetcher's, so one pacer serves fetchers of one clock: the process's,
    `time.monotonic`, everywhere outside a test.
    """

    # Entries past their slot are dropped once the table is this large.
    MAX_HOSTS = 10_000

    def __init__(self, interval: float = HOST_INTERVAL_SECONDS) -> None:
        if interval < HOST_INTERVAL_SECONDS:
            raise ValueError(f"a host is asked at most once in {HOST_INTERVAL_SECONDS:g} s")
        self.interval = interval
        self._lock = threading.Lock()
        self._next: dict[str, float] = {}

    def reserve(self, host: str, *, now: float, deadline: float) -> float:
        """The moment a request to `host` may start, reserved; refused when it is past `deadline`."""

        with self._lock:
            slot = max(now, self._next.get(host, now))
            if slot > deadline:
                raise FetchError(REASON_RATE, gate=GATE_NETWORK)
            self._next[host] = slot + self.interval
            if len(self._next) > self.MAX_HOSTS:
                self._next = {name: moment for name, moment in self._next.items() if moment > now}
            return slot


PACER = HostPacer()


@dataclass(frozen=True, slots=True)
class FetchLimits:
    """The numbers of the gates: the defaults are the gates, a lower value is a test's."""

    deadline: float = DEADLINE_SECONDS
    redirects: int = MAX_REDIRECTS
    page_bytes: int = PAGE_BYTES
    feed_bytes: int = FEED_BYTES
    head_bytes: int = HEAD_BYTES

    def __post_init__(self) -> None:
        for name, value, ceiling in (
            ("deadline", self.deadline, DEADLINE_SECONDS),
            ("page_bytes", self.page_bytes, PAGE_BYTES),
            ("feed_bytes", self.feed_bytes, FEED_BYTES),
            ("head_bytes", self.head_bytes, HEAD_BYTES),
        ):
            if not 0 < value <= ceiling:
                raise ValueError(f"{name} is above 0 and at most {ceiling}, got {value}")
        if not 0 <= self.redirects <= MAX_REDIRECTS:
            raise ValueError(f"redirects is 0..{MAX_REDIRECTS}, got {self.redirects}")

    def body_bytes(self, kind: str) -> int:
        if kind == KIND_ROBOTS:
            return ROBOTS_BYTES
        return self.feed_bytes if kind == KIND_FEED else self.page_bytes


DEFAULT_LIMITS = FetchLimits()


@dataclass(frozen=True, slots=True)
class FetchScope:
    """Whose fetch it is and why: the columns of the journals, never a gate.

    `purpose` -- a day's run (`run`), a catalogue being built (`catalog`), a
    preview (`preview`); `channel` -- where the address came from: the
    search (`search`), a feed (`feed`), a catalogue's probe (`catalog`), the
    owner (`owner`).
    """

    account_id: str
    purpose: str
    channel: str
    topic_slug: str | None = None
    brief_version: int | None = None
    run_id: str | None = None


# The words of the journal (`app/discovery/journal.py`, one vocabulary for all
# its writers), named here for `FetchScope`'s callers.
PURPOSE_RUN = journal.PURPOSE_RUN
PURPOSE_CATALOG = journal.PURPOSE_CATALOG
PURPOSE_PREVIEW = journal.PURPOSE_PREVIEW
CHANNEL_SEARCH = journal.CHANNEL_SEARCH
CHANNEL_FEED = journal.CHANNEL_FEED
CHANNEL_CATALOG = journal.CHANNEL_CATALOG
CHANNEL_OWNER = journal.CHANNEL_OWNER


@dataclass(frozen=True, slots=True)
class Validators:
    """What a conditional GET sends: the feed's `ETag` and `Last-Modified` from its cache (step 2.5)."""

    etag: str | None = None
    last_modified: str | None = None


@dataclass(frozen=True, slots=True)
class FetchResult:
    """An answer: the final status, its headers and -- for a success -- the body, inflated and within its limit.

    `body` is bytes as they came, decoded by nobody: the charset of the
    headers is given, and the extractor decodes it itself (step 2.4). A
    status other than 2xx carries no body: it is not read.

    `robots` -- what the `robots.txt` of the last hop said (`allowed`, or
    `unavailable` for a file that is not there). `restrictions` -- what the
    publisher said of the page: `noai`, `paywalled`; while there is any, the
    text is not the caller's to use, only the title and the snippet of the
    search result (decision R-D7). A page refused by `X-Robots-Tag` comes
    without its body; a feed refused so comes with it, for its titles and
    summaries. `truncated` -- a `robots.txt` cut at the parsing limit.
    """

    url: str
    final_url: str
    status: int
    headers: Mapping[str, str]
    body: bytes
    media_type: str | None
    charset: str | None
    redirects: int
    elapsed_ms: int
    robots: str | None = None
    restrictions: frozenset[str] = frozenset()
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    @property
    def not_modified(self) -> bool:
        return self.status == 304

    @property
    def text_allowed(self) -> bool:
        """Whether the page's text may be extracted and used, rather than the search result's title and snippet."""

        return not self.restrictions


@dataclass
class _Trace:
    """What a fetch decided, gate by gate, for its journal row."""

    gates: dict[str, dict[str, object]] = field(default_factory=dict)
    redirects: int = 0
    robots: str | None = None

    def passed(self, gate: str) -> None:
        self.gates[gate] = {"outcome": PASS}

    def blocked(self, gate: str, reason: str, refs: Sequence[str] = ()) -> None:
        entry: dict[str, object] = {"outcome": BLOCK, "reason": reason}
        if refs:
            entry["refs"] = list(refs)
        self.gates[gate] = entry


# --- reading under one deadline --------------------------------------------------------------


class _Wire(io.RawIOBase):
    """The socket as `http.client` reads it: each read given what is left of the deadline and of the bytes.

    While the head is read, `head_budget` counts what it may still take; then
    `body_budget` counts what the body may (its limit and `_WIRE_SLACK`). The
    reader is told no more than that, so an answer past it is refused at its
    limit, not after -- whatever `http.client` reads on its own: a chunk of
    `-1` bytes is `fp.read(-1)`, the stream to its end in one call, held in
    memory before the fetcher counts a byte of it (red team G-S2, N-5).
    """

    def __init__(self, sock: Any, clock: Callable[[], float], deadline: float, head_budget: int) -> None:
        super().__init__()
        self._sock = sock
        self._clock = clock
        self._deadline = deadline
        self.head_budget: int | None = head_budget
        self.body_budget: int | None = None

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        remaining = self._deadline - self._clock()
        if remaining <= 0:
            raise FetchError(REASON_TIMEOUT, gate=GATE_NETWORK)
        view = memoryview(buffer).cast("B")
        budget = self.head_budget if self.head_budget is not None else self.body_budget
        if budget is not None:
            if budget <= 0:
                raise FetchError(REASON_TOO_LARGE, gate=GATE_ANSWER)
            view = view[:budget]
        self._sock.settimeout(remaining)
        try:
            count = self._sock.recv_into(view)
        except TimeoutError:
            raise FetchError(REASON_TIMEOUT, gate=GATE_NETWORK) from None
        except ssl.SSLError:
            raise FetchError(REASON_TLS, gate=GATE_NETWORK) from None
        except OSError:
            raise FetchError(REASON_CONNECTION_LOST, gate=GATE_NETWORK) from None
        if self.head_budget is not None:
            self.head_budget -= count
        elif self.body_budget is not None:
            self.body_budget -= count
        return count


class _Response(http.client.HTTPResponse):
    """`http.client`'s answer with a chunk's size read as RFC 9112 §7.1 writes it, or a protocol error.

    `http.client` reads the size with `int(line, 16)`, so `-1`, `-001`,
    `+10`, `0x10` and `1_0` are sizes to it -- and a chunk of `-1` bytes is
    the whole stream (`_Wire`). Here a size is hex digits, its extensions
    after `;` ignored as before. The method is the one `http.client` calls for
    every chunk in CPython 3.11 to 3.14 (`tests/discovery/test_fetcher_chunked.py`
    checks it is still there); without it, the wire's budget still holds.
    """

    def _read_next_chunk_size(self) -> int:
        line = self.fp.readline(_MAX_LINE + 1)
        if len(line) > _MAX_LINE:
            raise http.client.LineTooLong("chunk size")
        size = line.split(b";", 1)[0].rstrip(b"\r\n").strip(b" \t")
        if not _CHUNK_SIZE.fullmatch(size):
            # The framing is lost: nothing after this line is the body.
            self._close_conn()
            raise ValueError("chunk size")
        return int(size, 16)


class _Shim:
    """What `http.client.HTTPResponse` takes for a socket: something that makes a file."""

    def __init__(self, reader: io.BufferedReader) -> None:
        self._reader = reader

    def makefile(self, *_args: object, **_kwargs: object) -> io.BufferedReader:
        return self._reader


class _Inflater:
    """The body as `Content-Encoding` says, never more than `limit` bytes of it.

    `zlib` with `max_length`: the decompressor stops one byte past the limit
    instead of handing back whatever 8 KiB of zeros inflate to.
    """

    def __init__(self, encoding: str, limit: int, *, truncate: bool = False) -> None:
        self.encoding = encoding
        self.limit = limit
        self.truncate = truncate
        self.size = 0
        self.full = False
        self._decompressor: Any = None
        self._members = 0
        self._pending = b""
        self._done = False

    def _take(self, chunk: bytes) -> bytes:
        """`chunk` within the limit: refused past it -- or, for a `robots.txt`, cut at it (RFC 9309 §2.5)."""

        room = self.limit - self.size
        if len(chunk) > room:
            if not self.truncate:
                raise FetchError(REASON_TOO_LARGE, gate=GATE_ANSWER)
            chunk = chunk[:room]
            self.full = True
        self.size += len(chunk)
        return chunk

    def _start(self, data: bytes) -> bytes | None:
        """A decompressor for the next stream; the data it starts with, or `None` to wait for more."""

        if self.encoding == "gzip":
            if self._members:
                data = data.lstrip(b"\x00")
                if not data:
                    return None
            if self._members == _MAX_GZIP_MEMBERS:
                raise FetchError(REASON_TOO_LARGE, gate=GATE_ANSWER)
            self._members += 1
            self._decompressor = zlib.decompressobj(_GZIP_WBITS)
            return data
        # `deflate` names the zlib wrapper, yet some servers send raw deflate:
        # the two bytes of a zlib header tell them apart.
        if len(data) < 2:
            self._pending = data
            return None
        wrapped = data[0] & 0x0F == 8 and (data[0] << 8 | data[1]) % 31 == 0
        self._decompressor = zlib.decompressobj(zlib.MAX_WBITS if wrapped else -zlib.MAX_WBITS)
        self._members += 1
        return data

    def feed(self, data: bytes) -> bytes:
        if self.encoding == "identity":
            return self._take(data)
        data = self._pending + data
        self._pending = b""
        out: list[bytes] = []
        while data and not self._done and not self.full:
            if self._decompressor is None:
                started = self._start(data)
                if started is None:
                    break
                data = started
            try:
                chunk = self._decompressor.decompress(data, self.limit - self.size + 1)
            except zlib.error:
                raise FetchError(REASON_PROTOCOL, gate=GATE_ANSWER) from None
            out.append(self._take(chunk))
            if self.full:
                break
            if self._decompressor.eof:
                data = self._decompressor.unused_data
                self._decompressor = None
                if self.encoding == "deflate":
                    # One stream; what follows it is not the body.
                    self._done = True
            else:
                tail = self._decompressor.unconsumed_tail
                if not chunk and len(tail) >= len(data):
                    # No progress on this input: keep it for the next piece.
                    self._pending = tail
                    break
                data = tail
        return b"".join(out)

    def finish(self) -> None:
        if self.encoding == "identity" or self.full:
            return
        if self._decompressor is not None or self._pending:
            # A stream cut before its end: not the body the server meant.
            raise FetchError(REASON_PROTOCOL, gate=GATE_ANSWER)


def _compressed(head: bytes) -> bool:
    """Whether a body starts like a compressed stream: gzip, zstd, xz, bzip2, zlib."""

    return (
        head.startswith((b"\x1f\x8b", b"\x28\xb5\x2f\xfd", b"\xfd7zXZ\x00"))
        or (head[:3] == b"BZh" and head[3:4].isdigit() and head[3:4] != b"0")
        or (len(head) >= 2 and head[0] == 0x78 and head[1] in (0x01, 0x5E, 0x9C, 0xDA))
    )


def _tokens(values: Sequence[str] | None) -> list[str]:
    return [token.strip().lower() for value in values or () for token in value.split(",") if token.strip()]


def _content_encoding(message: http.client.HTTPMessage) -> str:
    """`identity`, `gzip` or `deflate`; any other coding, or two of them, is refused."""

    codings = [token for token in _tokens(message.get_all("Content-Encoding")) if token != "identity"]
    if not codings:
        return "identity"
    if len(codings) == 1 and codings[0] in ("gzip", "x-gzip"):
        return "gzip"
    if codings == ["deflate"]:
        return "deflate"
    raise FetchError(REASON_ENCODING, gate=GATE_ANSWER)


def _check_transfer_encoding(message: http.client.HTTPMessage) -> None:
    codings = [token for token in _tokens(message.get_all("Transfer-Encoding")) if token != "identity"]
    if codings and codings != ["chunked"]:
        raise FetchError(REASON_ENCODING, gate=GATE_ANSWER)


_CHARSET = re.compile(r"""charset\s*=\s*["']?([A-Za-z0-9._:-]+)""", re.IGNORECASE)


def _media_type(value: str | None) -> tuple[str | None, str | None]:
    if not value:
        return None, None
    media = value.split(";", 1)[0].strip().lower() or None
    charset = _CHARSET.search(value)
    return media, (charset.group(1).lower() if charset else None)


def _headers(message: http.client.HTTPMessage) -> dict[str, str]:
    joined: dict[str, list[str]] = {}
    for name, value in message.items():
        joined.setdefault(name.lower(), []).append(value)
    return {name: ", ".join(values) for name, values in joined.items()}


@dataclass(frozen=True, slots=True)
class _Answer:
    status: int
    headers: Mapping[str, str]
    body: bytes = b""
    location: str | None = None
    media_type: str | None = None
    charset: str | None = None
    restrictions: frozenset[str] = frozenset()
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class _Robots:
    """An origin's answer for `robots.txt`, kept by the fetcher for its own pass: parsed once, read for every page."""

    status: int | None
    rules: RobotsTxt | None
    expires_at: datetime

    @classmethod
    def of(cls, status: int | None, text: str | None, expires_at: datetime) -> _Robots:
        return cls(status, RobotsTxt.parse(text) if text else None, expires_at)


def _held_locks(locks: Sequence[object]) -> list[str]:
    held = []
    if getattr(lock_state, "db_holds", 0) > 0 or getattr(lock_state, "db_depth", 0) > 0:
        held.append("db.lock")
    if getattr(lock_state, "gen_depth", 0) > 0:
        held.append("generation_lock")
    if getattr(lock_state, "store_holds", 0) > 0:
        held.append("the search file's lock")
    for lock in locks:
        is_owned = getattr(lock, "_is_owned", None)
        if callable(is_owned) and is_owned():
            held.append(type(lock).__name__)
    return sorted(set(held))


def _log_address(url: str) -> str | None:
    """The address as `fetch_log` keeps it: never its `user:pass@` or a key of its query (`08` T2-KEY).

    An address refused as `credentials_in_url` was written as it came, the
    credentials with it (red team G-S2, N-7): it is kept as `redact_url`
    writes it, `***@` for the userinfo. What is no web address -- another
    scheme, a control character, an address past `MAX_URL_CHARS`, one that
    does not parse -- keeps its hash alone, as a page level S refused does.
    """

    text = url or ""
    if len(text) > MAX_URL_CHARS or _CONTROL.search(text):
        return None
    try:
        parts = urlsplit(text)
        web = parts.scheme.lower() in ("http", "https") and parts.port != 0
        return redact_url(text) if web else None
    except ValueError:  # an address that does not parse, a port past 65535
        return None


class Fetcher:
    """Opens one address of the open web through every gate, and journals the fetch.

    One fetcher a pass of the job: its index of the registers is the snapshot
    it was made with (`for_service`). The resolver, the connector, the TLS
    context, the address gate and the clock are seams for the tests -- a test
    that serves a page on loopback lets its own address through and no other
    (`tests/discovery/test_fetcher_ssrf.py`). So is `robots`, the check of
    `robots.txt` before a hop: `None`, outside the tests always, is the one
    of RFC 9309 below; a test of the network gates puts one that allows
    everything in its place.
    """

    def __init__(
        self,
        *,
        index: PolicyIndex,
        freshness: Freshness,
        db: Database,
        store: DiscoveryStore | None = None,
        limits: FetchLimits = DEFAULT_LIMITS,
        resolver: Resolver = resolve_host,
        connector: Connector = connect_tcp,
        tls: ssl.SSLContext | Any | None = None,
        address_gate: AddressGate = address_class,
        ports: frozenset[int] = WEB_PORTS,
        pacer: HostPacer = PACER,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = utc_now_naive,
        locks: Sequence[object] = (),
        robots: Callable[..., RobotsVerdict] | None = None,
    ) -> None:
        self.index = index
        self.freshness = freshness
        self.db = db
        self.store = store
        self.limits = limits
        self.resolver = resolver
        self.connector = connector
        self._tls = tls
        self.address_gate = address_gate
        self.ports = ports
        self.pacer = pacer
        self.clock = clock
        self.sleep = sleep
        self.now = now
        self.locks = tuple(locks)
        self._robots = robots if robots is not None else self._robots_verdict
        self._robots_memo: dict[str, _Robots] = {}

    @classmethod
    def for_service(cls, service: AINewsService, **overrides: Any) -> Fetcher:
        """A fetcher over the service's registers, journal and search file, with its index read now."""

        options: dict[str, Any] = {
            "index": load_index(service.db),
            "freshness": service.register_freshness,
            "db": service.db,
            "store": service.discovery_store,
            "locks": (service.db.lock, service.generation_lock),
        }
        options.update(overrides)
        return cls(**options)

    # --- the fetch ----------------------------------------------------------------------

    def fetch(
        self,
        url: str,
        *,
        kind: str,
        scope: FetchScope,
        permit: Permit,
        validators: Validators | None = None,
    ) -> FetchResult:
        """The answer at `url` -- after every gate -- or `FetchError`; journaled either way.

        `permit` is the run's question for the topic, asked before every
        request (I-D4); `validators` make it a conditional GET. The deadline
        starts once the first question is answered: it is the network's, and
        the question reads the owner's mode under `db.lock`, whose wait is
        ours (red team G-S2, N-2).
        """

        if kind not in KINDS or kind == KIND_ROBOTS:
            raise ValueError(f"a fetch is one of {KINDS[:-1]}, got {kind!r}")
        held = _held_locks(self.locks)
        if held:
            raise RuntimeError(
                f"fetch: refused under {' and '.join(held)}; the network of app/discovery goes outside every lock"
            )
        return self._run(url, kind, scope, permit, validators, None)

    def _run(
        self,
        url: str,
        kind: str,
        scope: FetchScope,
        permit: Permit,
        validators: Validators | None,
        deadline: float | None,
    ) -> FetchResult:
        """One fetch with its redirects, within `deadline`, journaled -- a page's, or the `robots.txt` it asks first.

        `None` -- a fetch of its own, whose deadline starts after the first question of the run.
        """

        started = self.clock()
        trace = _Trace()
        try:
            answer, final_url = self._follow(url, kind, scope, permit, validators, deadline, trace)
        except FetchError as error:
            self._record(url, kind, scope, trace, elapsed=self.clock() - started, error=error)
            raise
        result = FetchResult(
            url=url,
            final_url=final_url,
            status=answer.status,
            headers=answer.headers,
            body=answer.body,
            media_type=answer.media_type,
            charset=answer.charset,
            redirects=trace.redirects,
            elapsed_ms=int((self.clock() - started) * 1000),
            robots=trace.robots,
            restrictions=answer.restrictions,
            truncated=answer.truncated,
        )
        self._record(url, kind, scope, trace, elapsed=self.clock() - started, result=result)
        return result

    def _follow(
        self,
        url: str,
        kind: str,
        scope: FetchScope,
        permit: Permit,
        validators: Validators | None,
        deadline: float | None,
        trace: _Trace,
    ) -> tuple[_Answer, str]:
        current = url
        for hop in range(self.limits.redirects + 1):
            self._permitted(permit, trace)
            if deadline is None:
                deadline = self.clock() + self.limits.deadline
            target = self._target(current, trace)
            # The hop's own name first: one that resolves inward is refused as
            # what it is, not as a site whose `robots.txt` could not be read --
            # that read would ask the same name and be refused the same way.
            addresses = self._resolve(target, deadline, trace)
            if kind != KIND_ROBOTS:
                self._obey_robots(target, scope, permit, deadline, trace)
            self._pace(target, deadline)
            answer = self._exchange(target, addresses, kind, validators, deadline)
            if answer.location is None:
                if kind == KIND_PAGE and answer.status < 300:
                    if answer.restrictions:
                        trace.gates[GATE_PUBLISHER] = {"outcome": TITLE_ONLY, "refs": sorted(answer.restrictions)}
                    else:
                        trace.passed(GATE_PUBLISHER)
                return answer, target.url
            if hop == self.limits.redirects:
                trace.blocked(GATE_NETWORK, REASON_REDIRECTS)
                raise FetchError(REASON_REDIRECTS, gate=GATE_NETWORK, status=answer.status)
            trace.redirects += 1
            current = urljoin(target.url, answer.location)
        raise AssertionError("unreachable: the last hop returns or refuses")  # pragma: no cover

    # --- the gates before a request -----------------------------------------------------

    def _permitted(self, permit: Permit, trace: _Trace) -> None:
        """I-D4 and I-D11, before every request."""

        reason = permit()
        if reason:
            trace.blocked(GATE_TOPIC, REASON_TOPIC, (str(reason),))
            raise FetchError(REASON_TOPIC, gate=GATE_TOPIC, refs=(str(reason),))
        trace.passed(GATE_TOPIC)
        stale = tuple(self.freshness.stale())
        if stale:
            trace.blocked(GATE_REGISTERS, REASON_REGISTERS_STALE, stale)
            raise FetchError(REASON_REGISTERS_STALE, gate=GATE_REGISTERS, refs=stale)
        trace.passed(GATE_REGISTERS)

    def _obey_robots(self, target: _Target, scope: FetchScope, permit: Permit, deadline: float, trace: _Trace) -> None:
        """Step 2.3b: the `robots.txt` of the hop's origin allows its path, or nothing of it is requested."""

        try:
            verdict = self._robots(target, scope, permit, deadline)
        except FetchError as error:
            # A topic stopped or registers gone stale while `robots.txt` was
            # asked stop the page for the same reason.
            trace.blocked(error.gate or GATE_ROBOTS, error.reason, error.refs)
            raise
        trace.robots = verdict.reason
        if verdict.allowed:
            entry: dict[str, object] = {"outcome": PASS, "reason": verdict.reason}
        else:
            entry = {"outcome": BLOCK, "reason": verdict.reason}
        if verdict.ai_refused:
            # Variant (б): another AI crawler refused is recorded, never obeyed for ours.
            entry["refs"] = list(verdict.ai_refused)
        trace.gates[GATE_ROBOTS] = entry
        if not verdict.allowed:
            reason = REASON_ROBOTS_UNREACHABLE if verdict.reason == UNREACHABLE else REASON_ROBOTS_DISALLOWED
            raise FetchError(reason, gate=GATE_ROBOTS)

    def _robots_verdict(self, target: _Target, scope: FetchScope, permit: Permit, deadline: float) -> RobotsVerdict:
        """RFC 9309 for one hop: the origin's answer -- kept, or asked now -- read for the hop's path."""

        answer = self._robots_answer(target.origin, scope, permit, deadline)
        return robots_verdict(answer.status, answer.rules, target.path, AGENT)

    def _robots_answer(self, origin: str, scope: FetchScope, permit: Permit, deadline: float) -> _Robots:
        now = self.now()
        kept = self._robots_memo.get(origin)
        if kept is not None and kept.expires_at > now:
            return kept
        stored: RobotsEntry | None = self.store.robots_entry(origin, now) if self.store is not None else None
        if stored is not None:
            kept = _Robots.of(stored.http_status, stored.body, stored.expires_at)
        else:
            if deadline - self.clock() < self.limits.deadline * ROBOTS_MIN_SHARE:
                # Too little of the deadline left to read it: no request, and
                # nothing kept -- the page waits for a fetch of its own.
                raise FetchError(REASON_TIMEOUT, gate=GATE_NETWORK)
            status, text = self._read_robots(origin, scope, permit, deadline)
            kept = _Robots.of(status, text, now + (ROBOTS_HOLDS if robots_reachable(status) else ROBOTS_RETRY))
            if self.store is not None:
                self.store.put_robots(
                    origin, http_status=status, body=text, fetched_at=now, expires_at=kept.expires_at
                )
        self._robots_memo[origin] = kept
        return kept

    def _read_robots(
        self, origin: str, scope: FetchScope, permit: Permit, deadline: float
    ) -> tuple[int | None, str | None]:
        """The status and the text of `<origin>/robots.txt`, through every gate; `(None, None)` when the site gave none.

        A verdict is kept for every owner -- a day, an unreachable one an hour
        -- so it is the site's answer or nothing (red team G-S2, N-2). A read
        cut by our deadline -- the page's, which a redirect a second before it
        or a wait for our own lock spent -- or by our pacer or resolver is no
        answer: the page ends with that reason, and nothing is kept.
        """

        try:
            result = self._run(f"{origin}/robots.txt", KIND_ROBOTS, scope, permit, None, deadline)
        except FetchError as error:
            if error.gate in (GATE_TOPIC, GATE_REGISTERS) or error.reason in _OUR_REASONS:
                raise
            # The site's own: a connection it refused or broke, a broken
            # answer, a redirect where no fetch goes -- an unreachable file
            # (RFC 9309 §2.3.1.4).
            return None, None
        if not result.ok:
            return result.status, None
        return result.status, decode_robots(result.body, truncated=result.truncated)

    def _target(self, url: str, trace: _Trace) -> _Target:
        """The address read and checked before anything is resolved: items 1, 2, 3 for a spelled address, 6."""

        try:
            target = self._parse(url)
        except FetchError as error:
            trace.blocked(GATE_ADDRESS, error.reason, error.refs)
            raise
        decision = admit_url(target.url, self.index)
        if decision.blocks:
            trace.blocked(S, decision.reason or BLOCK, decision.refs)
            raise FetchError(decision.reason or BLOCK, gate=S, refs=decision.refs)
        trace.passed(S)
        return target

    def _parse(self, url: str) -> _Target:
        text = (url or "").strip()
        if not text or len(text) > MAX_URL_CHARS or _CONTROL.search(text):
            raise FetchError(REASON_BAD_URL, gate=GATE_ADDRESS)
        try:
            parts = urlsplit(text)
            port = parts.port
            host = parts.hostname or ""
        except ValueError:
            raise FetchError(REASON_BAD_URL, gate=GATE_ADDRESS) from None
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https"):
            raise FetchError(REASON_SCHEME, gate=GATE_ADDRESS)
        if "@" in parts.netloc:
            raise FetchError(REASON_CREDENTIALS, gate=GATE_ADDRESS)
        if not host:
            raise FetchError(REASON_BAD_URL, gate=GATE_ADDRESS)
        port = port if port is not None else (443 if scheme == "https" else 80)
        if port not in self.ports:
            raise FetchError(REASON_PORT, gate=GATE_ADDRESS)
        spelled = spelled_address(host)
        if spelled is not None:
            reason = self.address_gate(spelled)
            if reason:
                raise FetchError(reason, gate=GATE_ADDRESS)
            name = str(spelled)
        else:
            name = _ascii_name(host)
        return _Target(url=text, scheme=scheme, host=name, port=port, path=_request_target(parts.path, parts.query))

    def _names(self, host: str, port: int, budget: float) -> list[IPAddress | str]:
        """The resolver's answer, or a timeout once `budget` of wall time is gone.

        `getaddrinfo` cannot be cancelled. The thread that outlives `budget`
        keeps its slot of `_DNS_SLOTS` until the resolver returns, and then
        lets it go; the fetch has already stopped.
        """

        if budget <= 0:
            raise FetchError(REASON_TIMEOUT, gate=GATE_NETWORK)
        box: dict[str, object] = {}

        def run() -> None:
            try:
                box["found"] = list(self.resolver(host, port))
            except Exception as exc:  # noqa: BLE001 - re-raised on the caller's thread
                box["error"] = exc

        if not _DNS_SLOTS.acquire(timeout=budget):
            raise FetchError(REASON_TIMEOUT, gate=GATE_NETWORK)
        worker = threading.Thread(target=run, name="discovery-dns", daemon=True)
        worker.start()
        worker.join(budget)
        if worker.is_alive():
            threading.Thread(
                target=lambda: (worker.join(), _DNS_SLOTS.release()),
                name="discovery-dns-release",
                daemon=True,
            ).start()
            raise FetchError(REASON_TIMEOUT, gate=GATE_NETWORK)
        _DNS_SLOTS.release()
        error = box.get("error")
        if isinstance(error, Exception):
            raise error
        found = box.get("found")
        return list(found) if isinstance(found, list) else []

    def _resolve(self, target: _Target, deadline: float, trace: _Trace) -> list[IPAddress]:
        """Item 3: every address of the name is global -- one lookup, and its answer is the one used."""

        remaining = deadline - self.clock()
        if remaining <= 0:
            raise FetchError(REASON_TIMEOUT, gate=GATE_NETWORK)
        try:
            found = [
                address if not isinstance(address, str) else ipaddress.ip_address(address)
                for address in self._names(target.host, target.port, min(remaining, DNS_LOOKUP_SECONDS))
            ]
        except FetchError as error:
            trace.blocked(error.gate or GATE_NETWORK, error.reason)
            raise
        except (OSError, UnicodeError, ValueError):
            trace.blocked(GATE_ADDRESS, REASON_DNS)
            raise FetchError(REASON_DNS, gate=GATE_ADDRESS) from None
        if self.clock() >= deadline:
            raise FetchError(REASON_TIMEOUT, gate=GATE_NETWORK)
        if not found:
            trace.blocked(GATE_ADDRESS, REASON_DNS)
            raise FetchError(REASON_DNS, gate=GATE_ADDRESS)
        for address in found:
            reason = self.address_gate(address)
            if reason:
                trace.blocked(GATE_ADDRESS, reason)
                raise FetchError(reason, gate=GATE_ADDRESS)
        trace.passed(GATE_ADDRESS)
        return found

    def _pace(self, target: _Target, deadline: float) -> None:
        """Item 10: a slot a second apart for the host, waited for -- within the deadline."""

        slot = self.pacer.reserve(target.host, now=self.clock(), deadline=deadline)
        delay = slot - self.clock()
        if delay > 0:
            self.sleep(delay)

    # --- one request --------------------------------------------------------------------

    def _remaining(self, deadline: float) -> float:
        remaining = deadline - self.clock()
        if remaining <= 0:
            raise FetchError(REASON_TIMEOUT, gate=GATE_NETWORK)
        return remaining

    def _context(self) -> Any:
        if self._tls is None:
            self._tls = tls_context()
        return self._tls

    def _open(self, target: _Target, addresses: Sequence[IPAddress], deadline: float) -> Any:
        """Item 4: a connection to an address that passed, and TLS for the name -- one try of it (Q7)."""

        sock = None
        for address in addresses:
            try:
                sock = self.connector(address, target.port, self._remaining(deadline))
                break
            except TimeoutError:
                raise FetchError(REASON_TIMEOUT, gate=GATE_NETWORK) from None
            except OSError:
                # Another address of the same, checked name: a family this
                # machine cannot reach, a host down -- not another way to it.
                continue
        if sock is None:
            raise FetchError(REASON_CONNECT, gate=GATE_NETWORK)
        if target.scheme != "https":
            return sock
        try:
            sock.settimeout(self._remaining(deadline))
            return self._context().wrap_socket(sock, server_hostname=target.host)
        except FetchError:
            sock.close()
            raise
        except TimeoutError:
            sock.close()
            raise FetchError(REASON_TIMEOUT, gate=GATE_NETWORK) from None
        except (ssl.SSLError, ssl.CertificateError, OSError):
            sock.close()
            raise FetchError(REASON_TLS, gate=GATE_NETWORK) from None

    def _request(self, target: _Target, kind: str, validators: Validators | None) -> bytes:
        lines = [
            f"GET {target.path} HTTP/1.1",
            f"Host: {target.authority}",
            f"User-Agent: {USER_AGENT}",
            f"Accept: {ACCEPT[kind]}",
            "Accept-Encoding: gzip, deflate",
            "Connection: close",
        ]
        if validators is not None:
            for name, value in (("If-None-Match", validators.etag), ("If-Modified-Since", validators.last_modified)):
                if value and len(value) <= 256 and value.isprintable() and value.isascii():
                    lines.append(f"{name}: {value}")
        return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")

    def _exchange(
        self, target: _Target, addresses: Sequence[IPAddress], kind: str, validators: Validators | None, deadline: float
    ) -> _Answer:
        sock = self._open(target, addresses, deadline)
        wire = _Wire(sock, self.clock, deadline, self.limits.head_bytes)
        response = _Response(_Shim(io.BufferedReader(wire, _BUFFER)), method="GET")  # type: ignore[arg-type]
        try:
            try:
                sock.settimeout(self._remaining(deadline))
                sock.sendall(self._request(target, kind, validators))
            except TimeoutError:
                raise FetchError(REASON_TIMEOUT, gate=GATE_NETWORK) from None
            except OSError:
                raise FetchError(REASON_CONNECTION_LOST, gate=GATE_NETWORK) from None
            try:
                response.begin()
            except http.client.HTTPException:
                raise FetchError(REASON_PROTOCOL, gate=GATE_ANSWER) from None
            wire.head_budget = None
            limit = self.limits.body_bytes(kind)
            wire.body_budget = limit + limit // 16 + _WIRE_SLACK
            return self._answer(response, kind)
        finally:
            # The answer first: it owns the reader over the socket, and one
            # left to the collector would flush a reader already closed.
            response.close()
            sock.close()

    def _answer(self, response: http.client.HTTPResponse, kind: str) -> _Answer:
        status = response.status
        headers = _headers(response.msg)
        if status in REDIRECT_STATUSES and headers.get("location"):
            return _Answer(status, headers, location=headers["location"])
        if not 200 <= status < 300 or status in (204, 205):
            # An error or nothing: what the status says is the answer, and
            # its body is the other side's prose -- not read.
            return _Answer(status, headers)
        _check_transfer_encoding(response.msg)
        encoding = _content_encoding(response.msg)
        media_type, charset = _media_type(headers.get("content-type"))
        if kind in MEDIA_TYPES and media_type not in MEDIA_TYPES[kind]:
            raise FetchError(REASON_MEDIA_TYPE, gate=GATE_ANSWER, status=status)
        restrictions: frozenset[str] = frozenset()
        if kind in (KIND_PAGE, KIND_FEED):
            restrictions = header_restrictions(response.msg.get_all("X-Robots-Tag"), AGENT)
            if restrictions and kind == KIND_PAGE:
                # Refused in the header: the text is not ours to use, so it is not read.
                return _Answer(status, headers, media_type=media_type, charset=charset, restrictions=restrictions)
            # A feed refused so is still read for its titles and summaries;
            # none of its full texts is kept (step 2.5).
        truncate = kind == KIND_ROBOTS
        limit = self.limits.body_bytes(kind)
        declared = response.length
        if not truncate and isinstance(declared, int) and declared > limit:
            raise FetchError(REASON_TOO_LARGE, gate=GATE_ANSWER, status=status)
        body, truncated = self._body(response, encoding, limit, truncate=truncate)
        if kind == KIND_PAGE:
            restrictions = page_restrictions(body, AGENT)
        return _Answer(
            status, headers, body, media_type=media_type, charset=charset, restrictions=restrictions, truncated=truncated
        )

    def _body(
        self, response: http.client.HTTPResponse, encoding: str, limit: int, *, truncate: bool = False
    ) -> tuple[bytes, bool]:
        """Item 8: the body as it arrives, counted raw and inflated, its start checked for a hidden stream.

        `truncate` -- a `robots.txt`: read to the limit and no further, the
        rest unread (RFC 9309 §2.5), instead of refused. Whether it was cut.
        """

        inflater = _Inflater(encoding, limit, truncate=truncate)
        parts: list[bytes] = []
        received = 0
        head = b""
        checked = False
        cut = False
        while True:
            try:
                chunk = response.read(_CHUNK)
            except http.client.HTTPException:
                raise FetchError(REASON_PROTOCOL, gate=GATE_ANSWER) from None
            except ValueError:
                raise FetchError(REASON_PROTOCOL, gate=GATE_ANSWER) from None
            if not chunk:
                # `http.client` ends a read short of the declared length
                # quietly, by its own admission: the length left says so.
                if isinstance(response.length, int) and response.length > 0:
                    raise FetchError(REASON_PROTOCOL, gate=GATE_ANSWER)
                break
            received += len(chunk)
            if received > limit and not truncate:
                raise FetchError(REASON_TOO_LARGE, gate=GATE_ANSWER)
            data = inflater.feed(chunk)
            parts.append(data)
            if not checked:
                head += data[:8]
                if len(head) >= 8:
                    checked = True
                    if _compressed(head):
                        raise FetchError(REASON_COMPRESSED, gate=GATE_ANSWER)
            if inflater.full or received > limit:
                cut = True
                break
        inflater.finish()
        if not checked and _compressed(head):
            raise FetchError(REASON_COMPRESSED, gate=GATE_ANSWER)
        return b"".join(parts), cut

    # --- the journals -------------------------------------------------------------------

    def _record(
        self,
        url: str,
        kind: str,
        scope: FetchScope,
        trace: _Trace,
        *,
        elapsed: float,
        result: FetchResult | None = None,
        error: FetchError | None = None,
    ) -> None:
        """A row of `fetch_log` for every fetch, and of `discovery_queries` for a page load."""

        digest = url_digest(url)
        moment = self.now()
        if result is not None:
            outcome = (
                OUTCOME_FETCHED if result.ok else OUTCOME_NOT_MODIFIED if result.not_modified else OUTCOME_HTTP_ERROR
            )
            reason, status, size = None, result.status, len(result.body)
        else:
            assert error is not None
            outcome, reason, status, size = error.outcome, error.reason, error.status, None
        hidden = error is not None and error.reason in POLICY_REASONS
        # The evidence first: a page load whose journal row could not be
        # written is not taken quietly.
        if kind == KIND_PAGE:
            self._journal(scope, digest, trace, outcome=outcome, reason=reason, status=status, now=moment)
        if self.store is not None:
            self.store.log_fetch(
                kind=kind,
                url_sha256=digest,
                url=None if hidden else _log_address(url),
                outcome=outcome,
                account_id=scope.account_id,
                run_id=scope.run_id,
                reason=reason,
                http_status=status,
                size=size,
                elapsed_ms=int(elapsed * 1000),
                now=moment,
            )

    def _journal(
        self,
        scope: FetchScope,
        digest: str,
        trace: _Trace,
        *,
        outcome: str,
        reason: str | None,
        status: int | None,
        now: datetime,
    ) -> None:
        """The page load in `discovery_queries`: the evidence of `07` §5.4 -- the hash, never the address."""

        with self.db.lock:
            try:
                self.db.conn.execute(
                    """
                    INSERT INTO discovery_queries(
                      created_at, kind, channel, purpose, account_id, topic_slug, brief_version, policy_version,
                      run_id, url_sha256, params_json, gate_mode, gates_json, outcome, http_status, robots, error
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        now.isoformat(),
                        KIND_PAGE,
                        scope.channel,
                        scope.purpose,
                        scope.account_id,
                        scope.topic_slug,
                        scope.brief_version,
                        POLICY_VERSION,
                        scope.run_id,
                        digest,
                        json.dumps({"redirects": trace.redirects}),
                        journal.GATE_MODE_ENFORCE,
                        json.dumps(trace.gates, ensure_ascii=False, sort_keys=True),
                        outcome,
                        status,
                        trace.robots,
                        reason,
                    ),
                )
                self.db.conn.commit()
            except Exception:
                self.db.conn.rollback()
                raise
