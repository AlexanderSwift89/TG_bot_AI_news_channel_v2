"""Gate Q5 of the topic policy: the network of `app/discovery/*` goes direct, verified and bounded.

`app.http_client.direct` is how every client of the package reaches the
network (step DS-1.3b, `docs/discovery/07-topic-policy.md` §5.3): no proxy
whatever the environment says, no retry without verification, a body limit the
caller names. Two servers on loopback -- the only network a test may open
(`tests/conftest.py`) -- play the destination and a proxy that should never be
asked.
"""

from __future__ import annotations

import http.server
import threading
from collections.abc import Iterator

import pytest

from app import http_client
from app.http_client import InsecureAddress, ResponseTooLarge, direct


class _Server:
    def __init__(self, status: int, body: bytes) -> None:
        self.requests: list[tuple[str, str, bytes]] = []
        recorded = self.requests

        class Handler(http.server.BaseHTTPRequestHandler):
            def _answer(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                recorded.append((self.command, self.path, self.rfile.read(length) if length else b""))
                self.send_response(status)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = _answer
            do_POST = _answer

            def log_message(self, *args) -> None:
                pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture()
def destination() -> Iterator[_Server]:
    server = _Server(200, b"direct")
    yield server
    server.close()


@pytest.fixture()
def trap(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Server]:
    """A proxy in the environment, as a shell or a container might carry one."""

    server = _Server(502, b"proxy")
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.setenv(name, f"http://127.0.0.1:{server.port}")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    yield server
    server.close()


def test_a_proxy_in_the_environment_is_not_used(destination: _Server, trap: _Server) -> None:
    """Q5: a request of app/discovery never leaves through a proxy, VPN or
    mirror (article 13.53 of the Code of Administrative Offences, 07 §5.2)."""

    url = f"http://127.0.0.1:{destination.port}/register"

    assert direct.get_bytes(url, max_bytes=1024, timeout=5) == b"direct"
    assert direct.post_bytes(url, b"{}", max_bytes=1024, timeout=5) == b"direct"

    assert [(method, path) for method, path, _ in destination.requests] == [("GET", "/register"), ("POST", "/register")]
    assert trap.requests == []


def test_the_default_opener_does_use_that_proxy(destination: _Server, trap: _Server) -> None:
    """The control: the same environment sends v1's ordinary call to the trap,
    so the test above would see a proxy if one were taken."""

    url = f"http://127.0.0.1:{destination.port}/register"

    with pytest.raises(http_client.HTTPError):
        http_client.get_bytes(url, timeout=5)

    assert [path for _, path, _ in trap.requests] == [url]
    assert destination.requests == []


def test_the_body_limit_is_the_callers(trap: _Server) -> None:
    big = _Server(200, b"x" * 4096)
    try:
        with pytest.raises(ResponseTooLarge):
            direct.get_bytes(f"http://127.0.0.1:{big.port}/big", max_bytes=1024, timeout=5)
    finally:
        big.close()
    assert trap.requests == []


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("https://reestrs.minjust.gov.ru/rest/registry/x/info", True),
        ("https://127.0.0.1/x", True),
        ("http://127.0.0.1:8080/x", True),
        ("http://localhost/x", True),
        ("http://minjust.gov.ru/ru/documents/7822/", False),
        ("http://10.0.0.1/x", False),
        ("ftp://minjust.gov.ru/list.csv", False),
        ("file:///etc/passwd", False),
        ("https:///no-host", False),
        ("minjust.gov.ru/ru/documents/7822/", False),
    ],
)
def test_only_https_leaves_the_service(url: str, allowed: bool) -> None:
    if allowed:
        assert direct.check_address(url) == url
    else:
        with pytest.raises(InsecureAddress):
            direct.check_address(url)


def test_an_insecure_address_is_refused_before_any_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    def never(*args, **kwargs):
        raise AssertionError("a request was made")

    monkeypatch.setattr(http_client, "_urlopen", never)
    with pytest.raises(InsecureAddress):
        direct.get_bytes("http://minjust.gov.ru/", max_bytes=1024, timeout=5)
    with pytest.raises(InsecureAddress):
        direct.post_bytes("http://minjust.gov.ru/", b"", max_bytes=1024, timeout=5)


def test_a_call_never_retries_without_verification_and_never_takes_a_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Q7: what cannot prove who it is is not read another way. The flags the
    helper sends down are the whole of the rule."""

    seen: list[tuple[int, bool, str, bool]] = []

    def fake(req, timeout, allow_insecure_retry=False, proxy="", direct=False):
        seen.append((timeout, allow_insecure_retry, proxy, direct))
        raise http_client.URLError("stop")

    monkeypatch.setattr(http_client, "_urlopen", fake)
    for call in (
        lambda: direct.get_bytes("https://example.test/", max_bytes=10, timeout=7),
        lambda: direct.post_bytes("https://example.test/", b"", max_bytes=10, timeout=7),
    ):
        with pytest.raises(http_client.URLError):
            call()
    assert seen == [(7, False, "", True), (7, False, "", True)]


def test_the_limits_are_required() -> None:
    with pytest.raises(TypeError):
        direct.get_bytes("https://example.test/")  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        direct.post_bytes("https://example.test/", b"", timeout=5)  # type: ignore[call-arg]
