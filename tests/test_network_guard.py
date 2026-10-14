"""No test reaches past loopback: the socket guard of the whole suite.

The suite keeps the network out by injecting transports and resolvers at their
seams (`app.http_client`, the channels, the mailer). The guard in
`tests/conftest.py` is what turns a forgotten seam into a failure instead of a
request: installed before collection, it refuses every connection and every
lookup that would leave the machine, and it remembers each refusal, because a
source or a channel turns any error into a warning and carries on -- the test
fails afterwards all the same (`no_network`).

The hosts below are reserved names and documentation addresses (RFC 2606,
RFC 5737, RFC 3849): even with the guard broken they reach nobody.
"""

from __future__ import annotations

import socket
import threading
import urllib.request
from pathlib import Path

import pytest

EXTERNAL_HOSTS = ["feeds.example.invalid", "192.0.2.10", "2001:db8::10", "::ffff:192.0.2.10"]
ENTRY_POINTS = [
    "socket.getaddrinfo",
    "socket.gethostbyname",
    "socket.gethostbyname_ex",
    "socket.gethostbyaddr",
    "socket.getnameinfo",
    "socket.socket.connect",
    "socket.socket.connect_ex",
]


@pytest.mark.parametrize("entry_point", ENTRY_POINTS)
def test_the_guard_is_installed_for_the_whole_suite(entry_point: str) -> None:
    """By `pytest_configure` of `tests/conftest.py`, not by one directory's
    fixture: a test module anywhere, and a module that reaches out at import,
    meet the same guard. Without it these are `socket.py` and the C module."""

    target = socket
    for name in entry_point.split(".")[1:]:
        target = getattr(target, name)
    code = getattr(target, "__code__", None)

    assert code is not None, f"{entry_point} is not guarded"
    assert Path(code.co_filename).resolve() == Path(__file__).with_name("conftest.py").resolve()


@pytest.mark.parametrize("host", EXTERNAL_HOSTS)
def test_an_external_host_is_not_resolved(no_network, host: str) -> None:
    with pytest.raises(RuntimeError, match="network access"):
        socket.getaddrinfo(host, 443)
    with pytest.raises(RuntimeError, match="network access"):
        socket.gethostbyname(host)

    assert no_network.take() == [f"getaddrinfo({host!r}, 443)", f"gethostbyname({host!r})"]


@pytest.mark.parametrize("address", [("192.0.2.10", 443), ("feeds.example.invalid", 443), ("2001:db8::10", 443, 0, 0)])
def test_a_connection_past_loopback_is_refused(no_network, address: tuple) -> None:
    """Checked on the socket itself: `connect` resolves a name on its own,
    past `getaddrinfo`, so guarding the resolver alone would not be enough."""

    with socket.socket() as sock:
        with pytest.raises(RuntimeError, match="network access"):
            sock.connect(address)
        with pytest.raises(RuntimeError, match="network access"):
            sock.connect_ex(address)

    assert no_network.take() == [f"connect({address!r})", f"connect_ex({address!r})"]


def test_the_refusal_is_not_an_os_error(no_network) -> None:
    """The transports read an `OSError` as the network failing -- a warning, a
    retry, "the message never left" (`app/surfaces/messenger.py`). A refusal
    must not be mistaken for one."""

    with pytest.raises(RuntimeError) as refused:
        socket.getaddrinfo("feeds.example.invalid", 443)

    assert not isinstance(refused.value, OSError)
    assert no_network.take() == ["getaddrinfo('feeds.example.invalid', 443)"]


def test_loopback_stays_open(no_network) -> None:
    """A test may still run a server of its own (`tests/test_ops_check.py`)."""

    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
            peer, _ = server.accept()
            with peer:
                client.sendall(b"ping")
                assert peer.recv(4) == b"ping"
        with socket.socket() as by_name:
            by_name.settimeout(5)
            by_name.connect(("localhost", port))
            server.accept()[0].close()
    assert socket.getaddrinfo("localhost", port)
    assert socket.getaddrinfo(None, port, flags=socket.AI_PASSIVE)

    assert no_network.take() == []


def test_no_proxy_carries_a_request_past_the_guard() -> None:
    """A proxy on loopback passes the guard and forwards the request to the
    internet, so a developer's run would pass where CI fails. The suite drops
    the proxy variables, and urllib must not find one in the registry instead
    (Windows) either."""

    proxies = urllib.request.getproxies()
    assert not {"http", "https", "all"} & set(proxies), proxies


@pytest.mark.parametrize("host", ["127.0.0.1", "127.8.9.10", "::1", "::ffff:127.0.0.1"])
def test_a_loopback_literal_is_resolved(no_network, host: str) -> None:
    assert socket.getaddrinfo(host, 80, flags=socket.AI_NUMERICHOST)
    assert no_network.take() == []


def test_a_resolver_the_test_injects_still_answers(no_network, monkeypatch: pytest.MonkeyPatch) -> None:
    """A test that brings its own resolver keeps it; the connection to what it
    answered is still the guard's to refuse."""

    asked: list[str] = []

    def resolver(host, port, *args, **kwargs):
        asked.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.10", port))]

    monkeypatch.setattr(socket, "getaddrinfo", resolver)
    address = socket.getaddrinfo("feeds.example.invalid", 443)[0][4]

    assert asked == ["feeds.example.invalid"]
    with socket.socket() as sock, pytest.raises(RuntimeError, match="network access"):
        sock.connect(address)
    assert no_network.take() == ["connect(('192.0.2.10', 443))"]


def test_a_refusal_swallowed_by_the_code_fails_the_test(no_network) -> None:
    """What a source does with a feed that would not load: log and go on. The
    refusal is on record anyway, and the teardown of every test checks it."""

    try:
        socket.getaddrinfo("feeds.example.invalid", 443)
    except Exception:
        pass

    with pytest.raises(pytest.fail.Exception, match=r"getaddrinfo\('feeds\.example\.invalid', 443\)"):
        no_network.check()
    assert no_network.take() == []


def test_a_refusal_in_another_thread_is_on_record(no_network) -> None:
    """`TestClient` serves a request on a thread of its own."""

    def fetch() -> None:
        try:
            socket.getaddrinfo("feeds.example.invalid", 443)
        except RuntimeError:
            pass

    worker = threading.Thread(target=fetch)
    worker.start()
    worker.join()

    assert no_network.take() == ["getaddrinfo('feeds.example.invalid', 443)"]
