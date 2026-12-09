"""The fetcher's limits: rows G-BOMB and the limits of T2-SSRF in `docs/discovery/08-threat-model.md` (step DS-2.3a).

One deadline of at most ten seconds for the whole fetch, given to every read
of the socket as what is left of it (item 7); a page or a sitemap of 2 MiB, a
feed of 10 MiB, counted as the body arrives and once inflated, inflated only
by its `Content-Encoding` and refused when it starts like a compressed stream
without one (item 8); one request a second to a host (item 10); and the kinds
of answers a fetch may end with.

The clock is made up (`tests/discovery/_fetch.py`): a server that sends a
byte every 0.9 s is a script, and a ten-second deadline takes no time. One
test sends the bytes slowly over a real socket on loopback.
"""

from __future__ import annotations

import gzip
import http.client
import inspect
import socket
import threading
import time
import tracemalloc
import zlib

import pytest

from app.discovery.fetcher import (
    DEADLINE_SECONDS,
    FEED_BYTES,
    HEAD_BYTES,
    MAX_REDIRECTS,
    PAGE_BYTES,
    Fetcher,
    FetchError,
    FetchLimits,
    HostPacer,
    Validators,
)
from app.discovery.policy.index import EMPTY_INDEX
from tests.discovery import _fetch as fake
from tests.discovery._fetch import PUBLIC_V4, SCOPE, Clock, Net, allow, redirect, response

HTML = [("Content-Type", "text/html; charset=utf-8")]
PAGE = b"<html><head><title>News</title></head><body><p>" + b"Text " * 40 + b"</p></body></html>"


@pytest.fixture()
def net() -> Net:
    made = Net(Clock())
    made.name("news.example", PUBLIC_V4)
    return made


def _fetch(fetcher: Fetcher, url: str = "http://news.example/article", *, kind: str = "page", **options):
    return fetcher.fetch(url, kind=kind, scope=SCOPE, permit=allow, **options)


def _refused(fetcher: Fetcher, url: str = "http://news.example/article", *, kind: str = "page") -> FetchError:
    with pytest.raises(FetchError) as caught:
        _fetch(fetcher, url, kind=kind)
    return caught.value


def _raw_deflate(data: bytes) -> bytes:
    compressor = zlib.compressobj(wbits=-zlib.MAX_WBITS)
    return compressor.compress(data) + compressor.flush()


def _chunked(body: bytes, size: int = 4096) -> bytes:
    pieces = [body[start : start + size] for start in range(0, len(body), size)]
    return b"".join(f"{len(piece):x}\r\n".encode() + piece + b"\r\n" for piece in pieces) + b"0\r\n\r\n"


# --- the numbers of the gates ------------------------------------------------------------------


def test_the_defaults_are_the_gates_and_no_limit_goes_above_them() -> None:
    limits = FetchLimits()
    assert (limits.deadline, limits.redirects, limits.page_bytes, limits.feed_bytes) == (10.0, 5, 2 * 2**20, 10 * 2**20)
    assert (DEADLINE_SECONDS, MAX_REDIRECTS, PAGE_BYTES, FEED_BYTES, HEAD_BYTES) == (10.0, 5, 2**21, 10 * 2**20, 2**16)
    for above in (
        {"deadline": 10.5},
        {"redirects": 6},
        {"page_bytes": PAGE_BYTES + 1},
        {"feed_bytes": FEED_BYTES + 1},
        {"head_bytes": HEAD_BYTES + 1},
        {"deadline": 0},
        {"redirects": -1},
    ):
        with pytest.raises(ValueError):
            FetchLimits(**above)
    with pytest.raises(ValueError):
        HostPacer(interval=0.5)


# --- 8. the body: 2 MiB a page, 10 MiB a feed, as it arrives and once inflated --------------------


def test_a_page_of_exactly_two_mebibytes_is_read_and_one_byte_more_is_not(net: Net) -> None:
    body = b"<html>" + b"x" * (PAGE_BYTES - 6)
    net.serve(PUBLIC_V4, response(body=body, headers=HTML), response(body=body + b"!", headers=HTML))
    fetcher = fake.fetcher(net)

    assert len(_fetch(fetcher).body) == PAGE_BYTES
    assert _refused(fetcher).reason == "too_large"
    # Refused by its declared length: the body itself is never read.
    assert net.connections[1].received < 64 * 1024


def test_a_body_without_a_declared_length_is_cut_at_the_limit(net: Net) -> None:
    limits = FetchLimits(page_bytes=8192)
    body = b"<html>" + b"x" * 9000
    chunked = response(body=_chunked(body), headers=[*HTML, ("Transfer-Encoding", "chunked")], length=False)
    closed = response(body=body, headers=HTML, length=False)
    net.serve(PUBLIC_V4, chunked, closed)
    fetcher = fake.fetcher(net, limits=limits)

    assert _refused(fetcher).reason == "too_large"
    assert _refused(fetcher).reason == "too_large"


def test_a_feed_may_be_larger_than_a_page(net: Net) -> None:
    body = b"<rss>" + b"x" * (3 * 2**20) + b"</rss>"
    rss = [("Content-Type", "application/rss+xml; charset=utf-8")]
    xml = [("Content-Type", "application/xml")]
    net.serve(PUBLIC_V4, response(body=body, headers=rss), response(body=body, headers=xml))
    fetcher = fake.fetcher(net)

    assert len(_fetch(fetcher, "http://news.example/rss", kind="feed").body) == len(body)
    assert _refused(fetcher, "http://news.example/rss", kind="sitemap").reason == "too_large"


def test_a_decompression_bomb_is_cut_at_the_limit_without_inflating_it(net: Net) -> None:
    """T2: 8 MiB of zeros gzip into 8 KiB (×1026); the cap is on the inflated size."""

    bomb = gzip.compress(b"\x00" * (64 * 2**20), compresslevel=9)
    assert len(bomb) < 128 * 1024
    net.serve(PUBLIC_V4, response(body=bomb, headers=[*HTML, ("Content-Encoding", "gzip")]))
    fetcher = fake.fetcher(net, limits=FetchLimits(page_bytes=256 * 1024))

    tracemalloc.start()
    try:
        error = _refused(fetcher)
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert error.reason == "too_large"
    assert peak < 8 * 2**20, f"{peak} bytes at the peak: the bomb was inflated past its limit"


def test_the_default_limit_stops_the_threat_models_bomb(net: Net) -> None:
    bomb = gzip.compress(b"\x00" * (8 * 2**20))
    net.serve(PUBLIC_V4, response(body=bomb, headers=[*HTML, ("Content-Encoding", "gzip")]))

    assert _refused(fake.fetcher(net)).reason == "too_large"


@pytest.mark.parametrize(
    ("coding", "encode"),
    [
        ("gzip", gzip.compress),
        ("x-gzip", gzip.compress),
        ("deflate", zlib.compress),
        # `deflate` names the zlib wrapper, and some servers send the raw stream.
        ("deflate", _raw_deflate),
        ("identity", bytes),
    ],
)
def test_a_body_is_inflated_by_its_content_encoding(net: Net, coding: str, encode) -> None:
    net.serve(PUBLIC_V4, response(body=encode(PAGE), headers=[*HTML, ("Content-Encoding", coding)]))

    assert _fetch(fake.fetcher(net)).body == PAGE


def test_gzip_members_are_read_one_after_another_up_to_a_ceiling(net: Net) -> None:
    two = gzip.compress(PAGE[:100]) + gzip.compress(PAGE[100:])
    many = b"".join(gzip.compress(b"<p>") for _ in range(17))
    net.serve(
        PUBLIC_V4,
        response(body=two, headers=[*HTML, ("Content-Encoding", "gzip")]),
        response(body=many, headers=[*HTML, ("Content-Encoding", "gzip")]),
    )
    fetcher = fake.fetcher(net)

    assert _fetch(fetcher).body == PAGE
    assert _refused(fetcher).reason == "too_large"


@pytest.mark.parametrize("body", [gzip.compress(PAGE)[:-12], b"\x1f\x8b\x08\x00" + b"not gzip at all"])
def test_a_broken_compressed_body_is_refused(net: Net, body: bytes) -> None:
    net.serve(PUBLIC_V4, response(body=body, headers=[*HTML, ("Content-Encoding", "gzip")]))

    assert _refused(fake.fetcher(net)).reason == "protocol"


@pytest.mark.parametrize(
    "body",
    [
        gzip.compress(PAGE),
        zlib.compress(PAGE),
        b"\x28\xb5\x2f\xfd" + b"\x00" * 64,
        b"\xfd7zXZ\x00" + b"\x00" * 64,
        b"BZh91AY&SY" + b"\x00" * 64,
    ],
)
def test_a_compressed_stream_without_its_content_encoding_is_refused(net: Net, body: bytes) -> None:
    """The extractor inflates whatever starts like gzip or zstd (step 2.4): such a body never reaches it."""

    net.serve(PUBLIC_V4, response(body=body, headers=HTML))

    assert _refused(fake.fetcher(net)).reason == "compressed_without_encoding"


def test_a_stream_compressed_twice_is_refused_after_the_first_inflation(net: Net) -> None:
    net.serve(PUBLIC_V4, response(body=gzip.compress(gzip.compress(PAGE)), headers=[*HTML, ("Content-Encoding", "gzip")]))

    assert _refused(fake.fetcher(net)).reason == "compressed_without_encoding"


@pytest.mark.parametrize(
    "header",
    [
        ("Content-Encoding", "br"),
        ("Content-Encoding", "zstd"),
        ("Content-Encoding", "compress"),
        ("Content-Encoding", "gzip, gzip"),
        ("Content-Encoding", "gzip, br"),
        ("Transfer-Encoding", "gzip, chunked"),
    ],
)
def test_codings_other_than_gzip_and_deflate_are_refused(net: Net, header: tuple[str, str]) -> None:
    net.serve(PUBLIC_V4, response(body=PAGE, headers=[*HTML, header]))

    assert _refused(fake.fetcher(net)).reason == "unsupported_encoding"


# --- what an answer may be -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "content_type", "allowed"),
    [
        ("page", "text/html; charset=windows-1251", True),
        ("page", "application/xhtml+xml", True),
        ("page", "text/plain", False),
        ("page", "application/pdf", False),
        ("page", "application/rss+xml", False),
        ("page", None, False),
        ("feed", "application/rss+xml", True),
        ("feed", "application/atom+xml", True),
        ("feed", "application/rdf+xml", True),
        ("feed", "application/xml", True),
        ("feed", "text/xml", True),
        ("feed", "text/html", False),
        ("sitemap", "application/xml", True),
        ("sitemap", "text/html", False),
        ("probe", "text/html", True),
    ],
)
def test_a_media_type_outside_the_kinds_list_is_refused(net: Net, kind: str, content_type: str | None, allowed: bool) -> None:
    headers = [("Content-Type", content_type)] if content_type else []
    net.serve(PUBLIC_V4, response(body=b"<x/>", headers=headers))
    fetcher = fake.fetcher(net)

    if allowed:
        result = _fetch(fetcher, kind=kind)
        assert result.media_type == content_type.split(";")[0]
        assert result.charset == ("windows-1251" if "charset" in content_type else None)
    else:
        assert _refused(fetcher, kind=kind).reason == "unsupported_media_type"


def test_an_error_status_is_the_answer_and_its_body_is_not_read(net: Net) -> None:
    net.serve(PUBLIC_V4, response(404, b"<html>" + b"x" * 100_000, reason="Not Found", headers=HTML))
    search_file = fake.store()

    result = _fetch(fake.fetcher(net, search_file=search_file))

    assert (result.status, result.ok, result.body) == (404, False, b"")
    assert net.connections[0].received < 20_000
    assert search_file.conn.execute("SELECT outcome, http_status FROM fetch_log").fetchone()[:] == ("http_error", 404)


def test_a_conditional_get_carries_the_validators_and_a_304_has_no_body(net: Net) -> None:
    net.serve(PUBLIC_V4, response(304, b"", reason="Not Modified", headers=[("ETag", '"v1"')], length=False))
    search_file = fake.store()

    result = _fetch(
        fake.fetcher(net, search_file=search_file),
        "http://news.example/rss",
        kind="feed",
        validators=Validators(etag='"v1"', last_modified="Mon, 12 Oct 2026 06:00:00 GMT"),
    )

    assert result.not_modified and result.body == b""
    request = net.connections[0].request
    assert 'If-None-Match: "v1"\r\n' in request and "If-Modified-Since: Mon, 12 Oct 2026 06:00:00 GMT\r\n" in request
    assert search_file.conn.execute("SELECT outcome FROM fetch_log").fetchone()[0] == "not_modified"


def test_a_validator_that_would_split_the_request_is_not_sent(net: Net) -> None:
    net.serve(PUBLIC_V4, response(304, b"", reason="Not Modified", headers=[], length=False))

    _fetch(fake.fetcher(net), "http://news.example/rss", kind="feed", validators=Validators(etag='"a"\r\nX-Injected: 1'))

    assert "X-Injected" not in net.connections[0].request


def test_a_body_shorter_than_its_declared_length_is_refused(net: Net) -> None:
    whole = response(body=PAGE, headers=HTML)
    net.serve(PUBLIC_V4, whole[: len(whole) - 50])

    assert _refused(fake.fetcher(net)).reason == "protocol"


def test_a_chunked_body_is_read(net: Net) -> None:
    net.serve(PUBLIC_V4, response(body=_chunked(PAGE, 50), headers=[*HTML, ("Transfer-Encoding", "chunked")], length=False))

    assert _fetch(fake.fetcher(net)).body == PAGE


@pytest.mark.parametrize(
    ("head", "reason"),
    [
        ([("X-Filler", "y" * 1000)] * 70, "too_large"),
        ([(f"X-H{index}", "y") for index in range(101)], "protocol"),
        ([("X-Long", "y" * 70_000)], "too_large"),
    ],
)
def test_a_head_past_its_limits_is_refused(net: Net, head, reason: str) -> None:
    net.serve(PUBLIC_V4, response(body=PAGE, headers=[*HTML, *head]))

    assert _refused(fake.fetcher(net)).reason == reason


@pytest.mark.parametrize(("interim", "refused"), [(99, False), (100, True)])
def test_an_answer_opens_with_at_most_99_interim_answers(net: Net, interim: int, refused: bool) -> None:
    """100 status lines at most, the final one among them: `http.client`'s own count since gh-150743 (2026).

    The fetcher keeps the same count, so an older release refuses the same
    answer the same way (`protocol`, like a head of more than 100 lines).
    """

    net.serve(PUBLIC_V4, b"HTTP/1.1 100 Continue\r\n\r\n" * interim + response(body=PAGE, headers=HTML))

    if refused:
        assert _refused(fake.fetcher(net)).reason == "protocol"
    else:
        assert _fetch(fake.fetcher(net)).body == PAGE


def test_endless_interim_answers_end_at_their_count_not_at_the_head_limit(net: Net) -> None:
    net.serve(PUBLIC_V4, b"HTTP/1.1 100 Continue\r\n\r\n" * 5000)

    assert _refused(fake.fetcher(net)).reason == "protocol"
    assert net.connections[0].received < HEAD_BYTES, f"{net.connections[0].received} bytes read for 100 interim answers"


def test_the_status_lines_are_counted_where_http_client_reads_them() -> None:
    """The fetcher's answer counts status lines in the method `http.client`'s `begin` calls for each.

    Should a release of Python rename it, an older `http.client` reads endless
    interim answers on to the head's budget again -- this test is how that is noticed.
    """

    assert callable(getattr(http.client.HTTPResponse, "_read_status", None))
    assert "self._read_status()" in inspect.getsource(http.client.HTTPResponse.begin)


@pytest.mark.parametrize("answer", [b"", b"SSH-2.0-OpenSSH_9.6\r\n", b"HTTP/1.1 abc\r\n\r\n"])
def test_an_answer_that_is_not_http_is_refused(net: Net, answer: bytes) -> None:
    net.serve(PUBLIC_V4, answer)

    assert _refused(fake.fetcher(net)).reason == "protocol"


# --- 7. one deadline for the whole fetch --------------------------------------------------------


def test_headers_sent_a_byte_at_a_time_are_cut_at_the_deadline(net: Net) -> None:
    """Slowloris: each byte comes within a ten-second timeout per read, and the
    fetch still ends at ten seconds, because each read is given what is left."""

    whole = response(body=PAGE, headers=HTML)
    net.serve(PUBLIC_V4, [(0.9, bytes([byte])) for byte in whole])
    started = net.clock()

    error = _refused(fake.fetcher(net))

    assert error.reason == "timeout" and not error.refused
    assert net.clock() - started <= DEADLINE_SECONDS + 0.9
    connection = net.connections[0]
    assert connection.received <= 12
    given = connection.timeouts[1:]
    assert all(0 < value <= DEADLINE_SECONDS for value in given)
    assert given == sorted(given, reverse=True), "each read is given what is left of the deadline"
    assert given[-1] <= 1.0


def test_a_body_that_trickles_is_cut_at_the_deadline(net: Net) -> None:
    head = response(body=b"", headers=[*HTML, ("Content-Length", str(len(PAGE)))], length=False)
    net.serve(PUBLIC_V4, [(0.0, head), *((0.5, PAGE[index : index + 1]) for index in range(len(PAGE)))])

    error = _refused(fake.fetcher(net))

    assert error.reason == "timeout"
    assert net.connections[0].received < len(head) + 25


def test_the_deadline_covers_every_hop(net: Net) -> None:
    net.serve(PUBLIC_V4, [(6.0, redirect("/next"))], [(6.0, response(body=PAGE, headers=HTML))])

    assert _refused(fake.fetcher(net)).reason == "timeout"
    assert len(net.connected) == 2


def test_the_connection_and_the_lookup_get_what_is_left(net: Net) -> None:
    def slow_lookup(host: str, port: int) -> list[str]:
        net.clock.advance(4.0)
        return [PUBLIC_V4]

    net.serve(PUBLIC_V4, response(body=PAGE, headers=HTML))
    fetcher = fake.fetcher(net)
    fetcher.resolver = slow_lookup

    assert _fetch(fetcher).ok
    assert net.connections[0].timeouts[0] == pytest.approx(DEADLINE_SECONDS - 4.0)

    def endless_lookup(host: str, port: int) -> list[str]:
        net.clock.advance(11.0)
        return [PUBLIC_V4]

    fetcher.resolver = endless_lookup
    assert _refused(fetcher).reason == "timeout"
    assert len(net.connected) == 1


def test_a_real_socket_that_trickles_its_headers_is_cut_at_the_deadline() -> None:
    """The same over loopback: a byte every 30 ms, a deadline of half a second."""

    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    stop = threading.Event()

    def trickle() -> None:
        try:
            conn, _ = listener.accept()
        except OSError:
            return
        with conn:
            conn.recv(65536)
            for byte in b"HTTP/1.1 200 OK\r\n" + b"X-Slow: " + b"y" * 1000:
                if stop.is_set():
                    return
                try:
                    conn.sendall(bytes([byte]))
                except OSError:
                    return
                time.sleep(0.03)

    thread = threading.Thread(target=trickle, daemon=True)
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
        limits=FetchLimits(deadline=0.5),
        robots=fake.open_robots,
    )
    started = time.monotonic()
    try:
        with pytest.raises(FetchError) as caught:
            fetcher.fetch(f"http://news.example:{port}/", kind="page", scope=SCOPE, permit=allow)
        elapsed = time.monotonic() - started
    finally:
        stop.set()
        listener.close()
        thread.join(5)

    assert caught.value.reason == "timeout"
    assert elapsed < 2.0


# --- 10. one request a second to a host ---------------------------------------------------------


def test_a_second_request_to_a_host_waits_its_second(net: Net) -> None:
    net.name("other.example", "93.184.216.35")
    net.serve(PUBLIC_V4, response(body=PAGE, headers=HTML), response(body=PAGE, headers=HTML))
    net.serve("93.184.216.35", response(body=PAGE, headers=HTML))
    fetcher = fake.fetcher(net)

    _fetch(fetcher)
    _fetch(fetcher, "http://other.example/a")
    assert net.clock.sleeps == []
    _fetch(fetcher)
    assert net.clock.sleeps == [pytest.approx(1.0)]


def test_a_redirect_to_the_same_host_waits_its_second_too(net: Net) -> None:
    net.serve(PUBLIC_V4, redirect("/moved"), response(body=PAGE, headers=HTML))

    assert _fetch(fake.fetcher(net)).redirects == 1
    assert net.clock.sleeps == [pytest.approx(1.0)]


def test_the_pacer_spaces_concurrent_requests_and_refuses_past_the_deadline() -> None:
    pacer = HostPacer()
    slots: list[float] = []
    lock = threading.Lock()

    def ask() -> None:
        slot = pacer.reserve("news.example", now=100.0, deadline=200.0)
        with lock:
            slots.append(slot)

    threads = [threading.Thread(target=ask) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(slots) == [100.0, 101.0, 102.0, 103.0, 104.0]
    assert pacer.reserve("other.example", now=100.0, deadline=110.0) == 100.0
    with pytest.raises(FetchError) as caught:
        pacer.reserve("news.example", now=100.0, deadline=104.5)
    assert caught.value.reason == "rate_limited"
    # A refused slot is not taken: the next request still gets 105.
    assert pacer.reserve("news.example", now=100.0, deadline=200.0) == 105.0


def test_a_host_busy_past_the_deadline_is_refused_without_a_request(net: Net) -> None:
    net.serve(PUBLIC_V4, response(body=PAGE, headers=HTML))
    pacer = HostPacer()
    for _ in range(12):
        pacer.reserve("news.example", now=net.clock(), deadline=net.clock() + 100)

    error = _refused(fake.fetcher(net, pacer=pacer))

    assert error.reason == "rate_limited" and error.refused
    assert net.connected == []
