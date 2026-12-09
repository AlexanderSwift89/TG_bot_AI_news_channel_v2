"""The network of the fetcher's tests, made up: a clock, names, connections that answer a script.

No test of the fetcher reaches the network (`tests/conftest.py` refuses it):
the resolver and the connector are the fetcher's seams, and these stand in for
them. A connection plays a script -- chunks of bytes, each with the seconds it
takes to arrive on the fake clock -- so a server that sends its headers a byte
at a time is a list, and a deadline of ten seconds takes no time at all.

A fetcher asks the `robots.txt` of an origin before its first page (step
2.3b). The tests of the network's gates are not about that, so `fetcher()`
gives them a check that allows everything (`open_robots`); the tests of
`robots.txt` pass `robots=None` and get the fetcher's own.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from app.db import Database
from app.discovery.fetcher import Fetcher, FetchLimits, FetchScope, HostPacer
from app.discovery.policy.index import EMPTY_INDEX, PolicyIndex
from app.discovery.robots import ALLOWED, RobotsVerdict
from app.discovery.store import DiscoveryStore

SCOPE = FetchScope(
    account_id="owner-a", purpose="run", channel="search", topic_slug="cars", brief_version=3, run_id="run-1"
)
# Global addresses -- the IANA's example.com -- for names that resolve to the open internet.
PUBLIC_V4 = "93.184.216.34"
PUBLIC_V6 = "2606:2800:220:1:248:1893:25c8:1946"


def allow() -> None:
    """The run's permit for a topic that may be fetched for."""

    return None


def open_robots(*_args, **_kwargs) -> RobotsVerdict:
    """A check of `robots.txt` that allows every path of every origin -- for the tests of other gates."""

    return RobotsVerdict(True, ALLOWED)


class Clock:
    """Monotonic seconds that move only when a test or a fake says so."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def response(
    status: int = 200,
    body: bytes = b"<html><head><title>News</title></head><body><p>Text</p></body></html>",
    *,
    reason: str = "OK",
    headers: Iterable[tuple[str, str]] | None = None,
    length: bool = True,
) -> bytes:
    """An HTTP/1.1 answer as bytes: `Content-Type: text/html` unless `headers` says otherwise."""

    lines = [f"HTTP/1.1 {status} {reason}"]
    given = list(headers) if headers is not None else [("Content-Type", "text/html; charset=utf-8")]
    lines += [f"{name}: {value}" for name, value in given]
    if length:
        lines.append(f"Content-Length: {len(body)}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body


def redirect(location: str, status: int = 302) -> bytes:
    return response(status, b"", reason="Found", headers=[("Location", location)])


Script = list[tuple[float, bytes]]


@dataclass
class Connection:
    """One connection of the fake network: it plays its script against the fake clock."""

    script: Script
    clock: Clock
    timeouts: list[float] = field(default_factory=list)
    sent: bytearray = field(default_factory=bytearray)
    closed: bool = False
    received: int = 0

    def settimeout(self, value: float | None) -> None:
        self.timeouts.append(value if value is not None else -1.0)

    def sendall(self, data: bytes) -> None:
        self.sent += data

    def recv_into(self, buffer, nbytes: int = 0) -> int:
        if not self.script:
            return 0
        delay, data = self.script[0]
        timeout = self.timeouts[-1] if self.timeouts else None
        if timeout is not None and timeout >= 0 and delay > timeout:
            self.clock.advance(timeout)
            raise TimeoutError("timed out")
        self.clock.advance(delay)
        view = memoryview(buffer)
        count = min(len(view), len(data), nbytes or len(view))
        view[:count] = data[:count]
        if count < len(data):
            self.script[0] = (0.0, data[count:])
        else:
            self.script.pop(0)
        self.received += count
        return count

    def close(self) -> None:
        self.closed = True

    @property
    def request(self) -> str:
        return bytes(self.sent).decode("ascii")


def at_once(data: bytes) -> Script:
    return [(0.0, data)]


class Net:
    """Names and the answers of their addresses, with a record of every lookup and connection."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.names: dict[str, list[str]] = {}
        self.scripts: dict[tuple[str, int], list[Script]] = {}
        self.refused: set[str] = set()
        self.resolved: list[str] = []
        self.connected: list[tuple[str, int]] = []
        self.connections: list[Connection] = []

    def name(self, host: str, *addresses: str) -> None:
        self.names[host] = list(addresses)

    def serve(self, address: str, *answers: bytes | Script, port: int = 80) -> None:
        address = str(ipaddress.ip_address(address))
        for answer in answers:
            script = answer if isinstance(answer, list) else at_once(answer)
            self.scripts.setdefault((address, port), []).append(script)

    def resolve(self, host: str, port: int) -> list[str]:
        self.resolved.append(host)
        if host not in self.names:
            raise OSError(f"no such name: {host}")
        return list(self.names[host])

    def connect(self, address, port: int, timeout: float) -> Connection:
        key = (str(address), port)
        self.connected.append(key)
        if key[0] in {str(ipaddress.ip_address(refused)) for refused in self.refused}:
            raise ConnectionRefusedError(f"refused: {key}")
        connection = Connection(self.scripts[key].pop(0), self.clock)
        connection.timeouts.append(timeout)
        self.connections.append(connection)
        return connection


class TLS:
    """A TLS context that records the name a connection was opened for and changes nothing else."""

    def __init__(self) -> None:
        self.names: list[str | None] = []

    def wrap_socket(self, sock, server_hostname: str | None = None):
        self.names.append(server_hostname)
        return sock


class Fresh:
    """`RegisterFreshness` with the answer a test wants."""

    def __init__(self, stale: Sequence[str] = ()) -> None:
        self._stale = tuple(stale)

    def stale(self) -> tuple[str, ...]:
        return self._stale


def database() -> Database:
    db = Database(":memory:")
    db.init_schema()
    return db


def store() -> DiscoveryStore:
    made = DiscoveryStore.open(":memory:", create=True)
    assert made is not None
    return made


def fetcher(
    net: Net,
    *,
    db: Database | None = None,
    search_file: DiscoveryStore | None = None,
    index: PolicyIndex = EMPTY_INDEX,
    stale: Sequence[str] = (),
    limits: FetchLimits | None = None,
    tls: TLS | None = None,
    pacer: HostPacer | None = None,
    robots=open_robots,
    **options,
) -> Fetcher:
    return Fetcher(
        index=index,
        freshness=Fresh(stale),
        db=db or database(),
        store=search_file,
        limits=limits or FetchLimits(),
        resolver=net.resolve,
        connector=net.connect,
        tls=tls or TLS(),
        pacer=pacer or HostPacer(),
        clock=net.clock,
        sleep=net.clock.sleep,
        robots=robots,
        **options,
    )


def address(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    return ipaddress.ip_address(text)
