"""A chunked body is held to its limit whatever its chunk sizes say (step DS-2.3a, item 8; red team G-S2, N-5).

`http.client` reads a chunk's size with `int(line, 16)`: `-1` is a size to it,
and a chunk of `-1` bytes is `fp.read(-1)` -- everything up to the end of the
stream, in memory, in one call, before the fetcher counts a byte of it. The
stream ends at the server's will or at the deadline, so what a page server
pushed in ten seconds sat in the memory of the one process the site, the
console and the publishing share.

Two guards, each tested alone: a size is read as RFC 9112 writes it -- hex
digits, or the answer is broken (`protocol`) -- and once the head is read the
socket itself is counted against the body's limit, so whatever `http.client`
reads on its own ends there (`too_large`). The second is tested with the first
taken out, as an older or a newer `http.client` might leave it.

The trailer is counted by its lines, as `http.client` counts it since
gh-150743 (2026): past 100 lines the answer is broken (`protocol`) on every
release, not read on to the wire's budget where an older one would.

The made-up network of `tests/discovery/_fetch.py`, and a real socket on
loopback with the real `http.client` for the memory.
"""

from __future__ import annotations

import http.client
import inspect
import socket
import threading
import tracemalloc

import pytest

from app.discovery import fetcher as fetcher_module
from app.discovery.fetcher import PAGE_BYTES, Fetcher, FetchError, FetchLimits, HostPacer
from app.discovery.policy.index import EMPTY_INDEX
from tests.discovery import _fetch as fake
from tests.discovery._fetch import PUBLIC_V4, SCOPE, Clock, Net, allow

MIB = 1024 * 1024
HEAD = b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nTransfer-Encoding: chunked\r\n\r\n"


@pytest.fixture()
def net() -> Net:
    made = Net(Clock())
    made.name("news.example", PUBLIC_V4)
    return made


@pytest.fixture()
def lax_sizes(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fetcher's reading of a chunk's size taken out: `http.client`'s own, `int(line, 16)`, is back."""

    monkeypatch.delattr(fetcher_module._Response, "_read_next_chunk_size")


def _stream(net: Net, first: bytes, megabytes: int = 12) -> None:
    """`first`, then `megabytes` of `x` a mebibyte at a time -- the server sends while it is read."""

    stream = b"x" * (megabytes * MIB)
    net.serve(PUBLIC_V4, [(0.0, HEAD + first)] + [(0.0, stream[start : start + MIB]) for start in range(0, len(stream), MIB)])


def _refused(net: Net) -> FetchError:
    with pytest.raises(FetchError) as caught:
        fake.fetcher(net).fetch("http://news.example/a", kind="page", scope=SCOPE, permit=allow)
    return caught.value


# --- the size of a chunk ------------------------------------------------------------------------


@pytest.mark.parametrize("size", [b"-1", b"-001", b"-1;ext=1", b"+10", b"0x10", b"1_0", b"", b"zz", b"1 0"])
def test_a_chunk_size_that_is_not_hex_digits_is_a_broken_answer(net: Net, size: bytes) -> None:
    net.serve(PUBLIC_V4, HEAD + size + b"\r\n<p>0123456789abcdef</p>\r\n0\r\n\r\n")

    error = _refused(net)

    assert (error.reason, error.gate) == ("protocol", "answer")


def test_a_negative_chunk_size_reads_nothing_after_it(net: Net) -> None:
    _stream(net, b"-1\r\n<p>")

    error = _refused(net)

    assert error.reason == "protocol"
    assert net.connections[0].received < 64 * 1024, f"{net.connections[0].received} bytes read after a size of -1"


def test_a_chunked_body_as_rfc_9112_writes_it_still_reads(net: Net) -> None:
    """Hex in either case, leading zeros, extensions after `;` with spaces around them, a trailer."""

    body = b"0005 ;name=value\r\n<p>Hi\r\n" + b"00a\r\n0123456789\r\n" + b"1;a;b=c\r\n!\r\n" + b"0\r\nX-Trailer: 1\r\n\r\n"
    net.serve(PUBLIC_V4, HEAD + body)

    result = fake.fetcher(net).fetch("http://news.example/a", kind="page", scope=SCOPE, permit=allow)

    assert result.ok and result.body == b"<p>Hi0123456789!"


def test_the_strict_size_is_read_where_http_client_reads_one() -> None:
    """The method the fetcher's answer overrides is the one `http.client` calls for every chunk.

    Should a release of Python rename it, the size is read loosely again and
    only the wire's budget holds -- this test is how that is noticed.
    """

    assert callable(getattr(http.client.HTTPResponse, "_read_next_chunk_size", None))
    assert callable(getattr(http.client.HTTPResponse, "_close_conn", None))
    assert "self._read_next_chunk_size()" in inspect.getsource(http.client.HTTPResponse._get_chunk_left)


def test_the_trailer_is_counted_where_http_client_reads_it() -> None:
    """The fetcher's answer counts the trailer's lines in the method `http.client` calls after the last chunk.

    Should a release of Python rename it, an older `http.client` reads an
    endless trailer on to the wire's budget again -- this test is how that is noticed.
    """

    assert callable(getattr(http.client.HTTPResponse, "_read_and_discard_trailer", None))
    assert "self._read_and_discard_trailer()" in inspect.getsource(http.client.HTTPResponse._get_chunk_left)


@pytest.mark.parametrize(("lines", "refused"), [(100, False), (101, True)])
def test_a_trailer_holds_at_most_a_hundred_lines(net: Net, lines: int, refused: bool) -> None:
    trailer = b"".join(b"X-T%d: 1\r\n" % index for index in range(lines))
    net.serve(PUBLIC_V4, HEAD + b"4\r\n<p>x\r\n0\r\n" + trailer + b"\r\n")

    if refused:
        error = _refused(net)
        assert (error.reason, error.gate) == ("protocol", "answer")
    else:
        result = fake.fetcher(net).fetch("http://news.example/a", kind="page", scope=SCOPE, permit=allow)
        assert result.ok and result.body == b"<p>x"


# --- the socket counted: whatever http.client reads on its own ----------------------------------


@pytest.mark.usefixtures("lax_sizes")
def test_without_the_strict_size_a_negative_chunk_ends_at_the_limit(net: Net) -> None:
    _stream(net, b"-1\r\n<p>")

    error = _refused(net)

    assert (error.reason, error.gate) == ("too_large", "answer")
    assert net.connections[0].received <= PAGE_BYTES + 512 * 1024, (
        f"{net.connections[0].received / MIB:.1f} MiB read for a page of at most {PAGE_BYTES / MIB:.0f} MiB"
    )


def test_an_endless_trailer_ends_at_its_line_count_not_at_the_deadline(net: Net) -> None:
    trailer = b"X-Pad: " + b"y" * 1000 + b"\r\n"
    net.serve(PUBLIC_V4, [(0.0, HEAD + b"4\r\n<p>x\r\n0\r\n")] + [(0.0, trailer * 1000) for _ in range(12)])

    error = _refused(net)

    assert (error.reason, error.gate) == ("protocol", "answer")
    assert net.clock.now - 1000.0 < 1.0
    assert net.connections[0].received < 256 * 1024, f"{net.connections[0].received} bytes read for 101 trailer lines"


def test_a_body_within_its_limit_in_small_chunks_still_reads(net: Net) -> None:
    """The framing of 128-byte chunks costs a sixteenth of the body: the wire's slack is made for it."""

    page = b"<p>" + b"y" * (PAGE_BYTES - 64 * 1024)
    chunks = b"".join(b"%x\r\n" % len(page[start : start + 128]) + page[start : start + 128] + b"\r\n" for start in range(0, len(page), 128))
    net.serve(PUBLIC_V4, HEAD + chunks + b"0\r\n\r\n")

    result = fake.fetcher(net).fetch("http://news.example/a", kind="page", scope=SCOPE, permit=allow)

    assert result.ok and result.body == page


# --- over a real socket: the memory of the fetch ------------------------------------------------


def _peak_of_a_fetch(first: bytes, megabytes: int = 48) -> tuple[int, FetchError]:
    """A loopback server that sends the head, `first` and `megabytes` of a stream; the fetch's peak and error."""

    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    stop = threading.Event()

    def serve() -> None:
        try:
            conn, _ = listener.accept()
        except OSError:
            return
        with conn:
            conn.recv(65536)
            try:
                conn.sendall(HEAD + first)
                block = b"x" * MIB
                for _ in range(megabytes):
                    if stop.is_set():
                        return
                    conn.sendall(block)
            except OSError:
                return

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    loopback = fake.address("127.0.0.1")
    fetcher = Fetcher(
        index=EMPTY_INDEX,
        freshness=fake.Fresh(),
        db=fake.database(),
        resolver=lambda host, _port: ["127.0.0.1"],
        address_gate=lambda address: None if address == loopback else "loopback",
        ports=frozenset({port}),
        pacer=HostPacer(),
        limits=FetchLimits(),
        robots=fake.open_robots,
    )
    tracemalloc.start()
    try:
        with pytest.raises(FetchError) as caught:
            fetcher.fetch(f"http://news.example:{port}/", kind="page", scope=SCOPE, permit=allow)
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
        stop.set()
        listener.close()
        thread.join(10)
    return peak, caught.value


def test_over_a_socket_a_negative_chunk_holds_no_stream_in_memory() -> None:
    peak, error = _peak_of_a_fetch(b"-1\r\n<p>")

    assert error.reason == "protocol"
    assert peak <= 8 * MIB, f"the fetch of a 2 MiB page held {peak / MIB:.0f} MiB at its peak"


@pytest.mark.usefixtures("lax_sizes")
def test_over_a_socket_without_the_strict_size_the_stream_ends_at_the_limit() -> None:
    peak, error = _peak_of_a_fetch(b"-1\r\n<p>")

    assert error.reason == "too_large"
    assert peak <= 8 * MIB, f"the fetch of a 2 MiB page held {peak / MIB:.0f} MiB at its peak"
