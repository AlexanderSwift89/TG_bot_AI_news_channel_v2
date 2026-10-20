"""A deadline for the whole of a call is an option of the transport of `app/discovery`, and v1 opens its requests as before (G-S2 F-1).

`timeout` bounds each operation of a socket: a server that keeps sending a
little -- DeepSeek holds a busy request open up to ten minutes with empty
lines -- keeps a call alive as long as it likes. A call may now name a
`deadline`, the seconds the whole of it may take, the body's read included, and
`DirectTransport(whole_call=True)` takes its `timeout` for one. Nothing changes
for a call that names none: v1's `get_bytes`/`post_bytes` and the module's
`direct` open their requests exactly as before, and a read restarts its
timeout with every byte, as it always has.

A server on loopback -- the only network a test may open (`tests/conftest.py`)
-- sends the status and the head at once, then an empty line every 0.1 s for
a second, then the body.
"""

from __future__ import annotations

import http.server
import threading
import time
from collections.abc import Iterator

import pytest

from app import http_client
from app.http_client import DirectTransport, direct

GAP_SECONDS = 0.1
LINES = 10
BODY = b'{"ok": true}'


class _KeepAlive(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"  # the body ends when the connection does, as a stream of lines would

    def _answer(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        try:
            for _ in range(LINES):
                self.wfile.write(b"\n")
                self.wfile.flush()
                time.sleep(GAP_SECONDS)
            self.wfile.write(BODY)
            self.wfile.flush()
        except OSError:
            pass  # the client hung up at its deadline

    do_GET = _answer
    do_POST = _answer

    def log_message(self, *args: object) -> None:
        return


@pytest.fixture()
def url() -> Iterator[str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _KeepAlive)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1/chat/completions"
    finally:
        server.shutdown()
        server.server_close()


def _timed(call) -> tuple[float, object]:
    started = time.monotonic()
    try:
        result: object = call()
    except Exception as exc:  # noqa: BLE001 - the outcome is what the test reads
        result = exc
    return time.monotonic() - started, result


def test_a_call_with_a_deadline_ends_at_it_whatever_the_server_keeps_sending(url: str) -> None:
    for call in (
        lambda: http_client.post_bytes(url, b"{}", timeout=0.4, max_bytes=1024, deadline=0.4),
        lambda: http_client.get_bytes(url, timeout=0.4, max_bytes=1024, deadline=0.4),
        lambda: direct.post_bytes(url, b"{}", max_bytes=1024, timeout=0.4, deadline=0.4),
        lambda: DirectTransport(whole_call=True).post_bytes(url, b"{}", max_bytes=1024, timeout=0.4, headers={}),
        lambda: DirectTransport(whole_call=True).get_bytes(url, max_bytes=1024, timeout=0.4),
    ):
        elapsed, result = _timed(call)
        assert isinstance(result, TimeoutError), result
        assert elapsed < 0.4 + 0.5, f"a call with a deadline of 0.4 s took {elapsed:.2f} s"


def test_without_a_deadline_each_read_waits_its_timeout_as_before(url: str) -> None:
    """v1: every empty line starts the timeout again, and the call returns the body after the server's second."""

    for call in (
        lambda: http_client.post_bytes(url, b"{}", timeout=0.4, max_bytes=1024),
        lambda: http_client.get_bytes(url, timeout=0.4, max_bytes=1024),
        lambda: direct.post_bytes(url, b"{}", max_bytes=1024, timeout=0.4),
        lambda: direct.get_bytes(url, max_bytes=1024, timeout=0.4),
    ):
        elapsed, result = _timed(call)
        assert result == b"\n" * LINES + BODY, result
        assert elapsed >= LINES * GAP_SECONDS * 0.8


def test_v1_and_direct_open_their_requests_exactly_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    """A call that names no deadline reaches `_urlopen` with the same arguments it always did."""

    seen: list[tuple] = []

    def fake(req, timeout, allow_insecure_retry=False, proxy="", direct=False):
        seen.append((timeout, allow_insecure_retry, proxy, direct))
        raise http_client.URLError("stop")

    monkeypatch.setattr(http_client, "_urlopen", fake)
    for call in (
        lambda: http_client.get_bytes("https://example.test/", timeout=7),
        lambda: http_client.post_bytes("https://example.test/", b"", timeout=9, allow_insecure_retry=True, proxy="http://p:1"),
        lambda: direct.get_bytes("https://example.test/", max_bytes=10, timeout=5),
    ):
        with pytest.raises(http_client.URLError):
            call()
    assert seen == [(7, False, "", False), (9, True, "http://p:1", False), (5, False, "", True)]
    assert direct.whole_call is False
    assert http_client._opener("", False) is None
