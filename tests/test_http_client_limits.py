"""Every body `app.http_client` reads is bounded, as it arrives and once inflated.

The module reads every outbound answer in the service -- feeds, GNews, the
price page, the providers, MAX, Telegram and Yandex OAuth -- and used to read
it whole and inflate any gzip or deflate body without a ceiling: 8 MiB of zeros
travel as 8 KiB of gzip. The network is never touched here. `urlopen` is
replaced at the module level and answers with a real `http.client.HTTPResponse`
parsed from bytes, so Content-Length, chunked and close-delimited bodies behave
as they do on the wire.
"""

from __future__ import annotations

import functools
import gzip
import http.client
import io
import tracemalloc
import zlib
from urllib.error import HTTPError

import pytest

from app import http_client
from app.surfaces.base import SurfaceError, TransientSurfaceError
from app.surfaces.dzen import MAX_FEED_BYTES
from app.surfaces.messenger import api_error

MiB = 1024 * 1024
URL = "https://feeds.example.test/rss"
_PAYLOAD = b'{"articles": [' + b'{"title": "AI news"},' * 500 + b"{}]}"


class _Wire(io.BytesIO):
    """An answer's bytes as the socket delivers them: the socket and the file at once.

    `close` keeps the buffer, so `body_read()` still says how far the client
    read after it closed the answer.
    """

    def __init__(self, body: bytes, *headers: str) -> None:
        head = "\r\n".join(["HTTP/1.1 200 OK", *headers, "", ""]).encode("latin-1")
        super().__init__(head + body)
        self._head = len(head)

    def makefile(self, *_args, **_kwargs) -> _Wire:
        return self

    def close(self) -> None:
        pass

    def body_read(self) -> int:
        return self.tell() - self._head


def _answer(wire: _Wire) -> http.client.HTTPResponse:
    response = http.client.HTTPResponse(wire, method="GET")
    response.begin()
    return response


@pytest.fixture()
def serve(monkeypatch):
    """Answer the next request with `wire` instead of the network."""

    def install(wire: _Wire) -> _Wire:
        monkeypatch.setattr(http_client, "urlopen", lambda req, timeout=None, context=None: _answer(wire))
        return wire

    return install


def _chunked(body: bytes, size: int = 64 * 1024) -> bytes:
    chunks = (body[at : at + size] for at in range(0, len(body), size))
    return b"".join(b"%x\r\n%s\r\n" % (len(chunk), chunk) for chunk in chunks) + b"0\r\n\r\n"


@functools.cache
def _zeros(size: int, wbits: int = 16 + zlib.MAX_WBITS) -> bytes:
    """`size` zero bytes compressed (gzip by default): about a thousandth of that on the wire."""

    compressor = zlib.compressobj(9, zlib.DEFLATED, wbits)
    block = bytes(MiB)
    return b"".join(compressor.compress(block) for _ in range(size // MiB)) + compressor.flush()


def _raw_deflate(data: bytes) -> bytes:
    compressor = zlib.compressobj(6, zlib.DEFLATED, -zlib.MAX_WBITS)
    return compressor.compress(data) + compressor.flush()


def _http_error(status: int, reason: str, body: bytes, encoding: str = "") -> HTTPError:
    headers = http.client.HTTPMessage()
    if encoding:
        headers["Content-Encoding"] = encoding
    return HTTPError(URL, status, reason, headers, io.BytesIO(body))


# -- the body as it arrives ---------------------------------------------------


def test_a_body_within_the_limit_is_read_whole(serve) -> None:
    body = b"<rss>" + b"<item/>" * 1000 + b"</rss>"
    serve(_Wire(body, f"Content-Length: {len(body)}"))

    # The limit is inclusive: a body exactly as large as allowed is an ordinary body.
    assert http_client.get_bytes(URL, max_bytes=len(body)) == body


def test_a_declared_length_past_the_limit_is_refused_before_the_body_is_read(serve) -> None:
    """A `Content-Length` of 10 GiB is refused, not allocated or waited for."""

    wire = serve(_Wire(b"tiny", f"Content-Length: {10 * 1024 * MiB}"))

    with pytest.raises(http_client.ResponseTooLarge):
        http_client.get_bytes(URL)
    assert wire.body_read() == 0


@pytest.mark.parametrize("framing", ["chunked", "close-delimited"])
def test_a_body_that_declares_no_length_is_read_only_up_to_the_limit(serve, framing) -> None:
    limit = 64 * 1024
    body = b"x" * (8 * MiB)
    if framing == "chunked":
        wire = serve(_Wire(_chunked(body), "Transfer-Encoding: chunked"))
    else:
        wire = serve(_Wire(body, "Connection: close"))

    with pytest.raises(http_client.ResponseTooLarge):
        http_client.get_bytes(URL, max_bytes=limit)
    assert wire.body_read() < 2 * limit, "the body was read on past the limit before the refusal"


def test_a_chunked_body_at_the_limit_is_read_whole(serve) -> None:
    body = b"y" * (64 * 1024)
    serve(_Wire(_chunked(body, size=1000), "Transfer-Encoding: chunked"))

    assert http_client.get_bytes(URL, max_bytes=len(body)) == body


def test_a_body_cut_short_of_its_content_length_still_fails(serve) -> None:
    """Within the limit the declared length still governs the read, as it always did."""

    serve(_Wire(b"<rss>", "Content-Length: 1000"))

    with pytest.raises(http.client.IncompleteRead):
        http_client.get_bytes(URL)


@pytest.mark.parametrize("size_line", [b"-1", b"-001", b"-1;ext=1", b"+10", b"0x10", b"1_0", b"", b"zz"])
def test_a_chunk_size_that_is_no_hexadecimal_number_is_refused_unread(serve, size_line) -> None:
    """`http.client` reads a chunk size with `int(line, 16)`: `-1` then reads to the end of
    the stream whatever was asked, so a server streaming without end filled the memory
    past any limit. A size line must be plain hexadecimal, and nothing after it is read."""

    limit = 64 * 1024
    wire = serve(_Wire(size_line + b"\r\n" + b"x" * (8 * MiB), "Transfer-Encoding: chunked"))

    with pytest.raises(http_client.MalformedBody):
        http_client.get_bytes(URL, max_bytes=limit)
    assert wire.body_read() <= len(size_line) + 2, "the body was read past its size line"


def test_a_chunk_larger_than_what_is_left_of_the_limit_is_refused_before_it_is_read(serve) -> None:
    limit = 64 * 1024
    wire = serve(_Wire(b"%x\r\n" % (8 * MiB) + b"x" * (8 * MiB), "Transfer-Encoding: chunked"))

    with pytest.raises(http_client.ResponseTooLarge):
        http_client.get_bytes(URL, max_bytes=limit)
    assert wire.body_read() < 64, "the chunk was read before its size was checked"


def test_a_chunked_body_with_extensions_and_a_trailer_reads_as_before(serve) -> None:
    body = b"<rss>" + b"<item/>" * 100 + b"</rss>"
    wire = b"%x;name=value\r\n%s\r\n0\r\nExpires: never\r\n\r\n" % (len(body), body)
    serve(_Wire(wire, "Transfer-Encoding: chunked"))

    assert http_client.get_bytes(URL, max_bytes=len(body)) == body


def test_a_chunked_body_cut_short_still_fails(serve) -> None:
    serve(_Wire(b"400\r\n" + b"x" * 100, "Transfer-Encoding: chunked"))

    with pytest.raises(http.client.IncompleteRead):
        http_client.get_bytes(URL)


# -- the body once inflated ---------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "headers"),
    [
        pytest.param(_PAYLOAD, {}, id="identity"),
        pytest.param(gzip.compress(_PAYLOAD), {"Content-Encoding": "gzip"}, id="gzip"),
        pytest.param(gzip.compress(_PAYLOAD), {}, id="gzip-without-content-encoding"),
        pytest.param(
            gzip.compress(_PAYLOAD[:100]) + gzip.compress(_PAYLOAD[100:]),
            {"Content-Encoding": "gzip"},
            id="gzip-two-members",
        ),
        pytest.param(gzip.compress(_PAYLOAD) + bytes(16), {"Content-Encoding": "gzip"}, id="gzip-zero-padding"),
        pytest.param(zlib.compress(_PAYLOAD), {"Content-Encoding": "deflate"}, id="deflate"),
        pytest.param(_raw_deflate(_PAYLOAD), {"Content-Encoding": "deflate"}, id="raw-deflate"),
    ],
)
def test_ordinary_bodies_decode_as_before(raw, headers) -> None:
    assert http_client.decode_payload(raw, headers) == _PAYLOAD
    # The limit is inclusive: a body that inflates to exactly the limit passes.
    assert http_client.decode_payload(raw, headers, max_bytes=len(_PAYLOAD)) == _PAYLOAD


@pytest.mark.parametrize(
    ("make_bomb", "headers"),
    [
        pytest.param(lambda: _zeros(64 * MiB), {"Content-Encoding": "gzip"}, id="gzip"),
        pytest.param(lambda: _zeros(64 * MiB), {}, id="gzip-without-content-encoding"),
        pytest.param(lambda: _zeros(MiB) * 64, {"Content-Encoding": "gzip"}, id="gzip-64-members"),
        pytest.param(lambda: _zeros(64 * MiB, zlib.MAX_WBITS), {"Content-Encoding": "deflate"}, id="deflate"),
        pytest.param(lambda: _zeros(64 * MiB, -zlib.MAX_WBITS), {"Content-Encoding": "deflate"}, id="raw-deflate"),
    ],
)
def test_a_compression_bomb_is_refused_without_being_inflated(make_bomb, headers) -> None:
    """64 MiB of zeros travel as 64 KiB; the refusal comes at the limit, not after."""

    bomb = make_bomb()
    tracemalloc.start()
    try:
        live = tracemalloc.get_traced_memory()[0]
        tracemalloc.reset_peak()
        with pytest.raises(http_client.ResponseTooLarge):
            http_client.decode_payload(bomb, headers, max_bytes=MiB)
        peak = tracemalloc.get_traced_memory()[1] - live
    finally:
        tracemalloc.stop()
    assert peak < 8 * MiB, f"{peak} bytes allocated to refuse a body over {MiB}"


def test_a_gzip_body_may_hold_a_few_members_but_not_thousands() -> None:
    """Each member costs a copy of the rest of the body: 1 MiB of empty members
    took `gzip.decompress` five seconds, and 32 MiB of them would take hours."""

    members = [gzip.compress(b"member %d;" % index) for index in range(http_client._MAX_GZIP_MEMBERS + 1)]
    allowed = b"".join(members[:-1])
    assert http_client.decode_payload(allowed, {"Content-Encoding": "gzip"}) == gzip.decompress(allowed)

    with pytest.raises(http_client.ResponseTooLarge):
        http_client.decode_payload(b"".join(members), {"Content-Encoding": "gzip"})
    empty = gzip.compress(b"")
    with pytest.raises(http_client.ResponseTooLarge):
        http_client.decode_payload(empty * (4 * MiB // len(empty)), {"Content-Encoding": "gzip"})


@pytest.mark.parametrize(
    ("raw", "headers"),
    [
        pytest.param(gzip.compress(_PAYLOAD)[:-12], {"Content-Encoding": "gzip"}, id="gzip"),
        pytest.param(zlib.compress(_PAYLOAD)[:-12], {"Content-Encoding": "deflate"}, id="deflate"),
    ],
)
def test_a_cut_off_compressed_body_is_an_error_not_a_shorter_body(raw, headers) -> None:
    """Inflating step by step must not turn a truncated body into a quietly shorter one."""

    with pytest.raises((EOFError, zlib.error)):
        http_client.decode_payload(raw, headers)


# -- the default and the callers ----------------------------------------------


@pytest.mark.parametrize(
    "call",
    [
        lambda: http_client.get_bytes(URL),
        lambda: http_client.post_bytes(URL, b"{}"),
        lambda: http_client.delete_bytes(URL),
        lambda: http_client.get_json(URL),
        lambda: http_client.post_json(URL, {"text": "post"}),
        lambda: http_client.delete_json(URL),
    ],
    ids=["get_bytes", "post_bytes", "delete_bytes", "get_json", "post_json", "delete_json"],
)
def test_every_request_is_bounded_by_default(serve, call) -> None:
    """Feeds, providers and the MAX, Telegram and Yandex calls all come through here."""

    bomb = _zeros(http_client.MAX_RESPONSE_BYTES + MiB)
    serve(_Wire(bomb, "Content-Encoding: gzip", f"Content-Length: {len(bomb)}"))

    with pytest.raises(http_client.ResponseTooLarge):
        call()


def test_the_default_limit_reads_a_feed_as_large_as_dzen_accepts(serve) -> None:
    """The largest bodies this client legitimately receives are feeds and covers
    (`MAX_RESPONSE_BYTES`); a whole feed may run to Dzen's 10 MiB ceiling."""

    feed = b"<rss>" + b"<item><title>AI</title></item>" * (MAX_FEED_BYTES // 30 - 1) + b"</rss>"
    assert len(feed) <= MAX_FEED_BYTES

    serve(_Wire(feed, f"Content-Length: {len(feed)}"))
    assert http_client.get_bytes(URL) == feed

    packed = gzip.compress(feed)
    serve(_Wire(packed, "Content-Encoding: gzip", f"Content-Length: {len(packed)}"))
    assert http_client.get_bytes(URL) == feed


def test_the_refusal_reads_clearly_and_is_never_retried(serve) -> None:
    """A body past the limit will be past it on the next attempt too -- and after a
    send to MAX or Telegram a retry could post the same message twice."""

    bomb = _zeros(64 * MiB)
    serve(_Wire(bomb, "Content-Encoding: gzip", f"Content-Length: {len(bomb)}"))
    with pytest.raises(http_client.ResponseTooLarge) as refused:
        http_client.get_bytes(URL, max_bytes=MiB)

    message = http_client.short_error(refused.value)
    assert message == f"ResponseTooLarge: decompressed body exceeds {MiB} bytes"
    assert not http_client.is_transient_error(message)
    for phase in ("query", "send"):
        error = api_error(refused.value, phase=phase)
        assert isinstance(error, SurfaceError)
        assert not isinstance(error, TransientSurfaceError)


def test_an_error_body_is_read_under_the_same_limit() -> None:
    """`short_error` reads an error's body for a 180-character snippet; a bomb there
    costs no more than anywhere else, and the status still reads."""

    exc = _http_error(500, "Internal Server Error", _zeros(http_client.MAX_RESPONSE_BYTES + MiB), "gzip")

    assert http_client.short_error(exc) == "HTTP 500 Internal Server Error"


def test_a_chunked_error_body_with_a_negative_chunk_size_is_not_read_to_its_end() -> None:
    """The error path reads its body as every other answer does: an `HTTPError` carries the
    answer as `fp`, and its chunked body is unframed under the same rules."""

    wire = _Wire(b"-1\r\n" + b"x" * (8 * MiB), "Transfer-Encoding: chunked")
    exc = HTTPError(URL, 500, "Internal Server Error", http.client.HTTPMessage(), _answer(wire))

    assert http_client.short_error(exc) == "HTTP 500 Internal Server Error"
    assert wire.body_read() <= 4


def test_an_error_body_within_the_limit_still_gives_its_snippet() -> None:
    body = b'{"error": {"code": "rate_limited", "message": "slow down"}}'
    exc = _http_error(429, "Too Many Requests", gzip.compress(body), "gzip")

    assert http_client.short_error(exc) == f"HTTP 429 Too Many Requests | {body.decode()}"
