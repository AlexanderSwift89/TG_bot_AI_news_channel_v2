from __future__ import annotations

import http.client
import io
import ipaddress
import json
import logging
import re
import ssl
import time
import zlib
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPHandler, HTTPSHandler, ProxyHandler, Request, build_opener, urlopen

logger = logging.getLogger(__name__)

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_SECRET_QUERY_KEYS = {"apikey", "api_key", "token", "key", "access_token"}
# Telegram's Bot API carries the token in the *path* (`/bot<token>/<method>`),
# not in the query, so a query-only redaction wrote the token into the warning
# `_urlopen` logs when a certificate check fails -- exactly the situation in
# which the URL is least trustworthy.
_BOT_TOKEN_PATH = re.compile(r"/bot[^/]+(?=/|$)")


def redact_url(url: str) -> str:
    parsed = urlsplit(url)
    query = parse_qs(parsed.query, keep_blank_values=True)
    redacted = False
    for key in list(query):
        if key.lower() in _SECRET_QUERY_KEYS:
            query[key] = ["***"]
            redacted = True
    path = parsed.path
    if _BOT_TOKEN_PATH.search(path):
        path = _BOT_TOKEN_PATH.sub("/bot***", path)
        redacted = True
    # `user:password@` is a credential as surely as `?token=`, and `urlsplit`
    # keeps it in `netloc` as written. Everything before the last `@` goes --
    # where `urlsplit` itself splits -- the username too: a token passed as
    # one (`https://<token>@host`) is a token all the same.
    netloc = parsed.netloc
    _userinfo, at, host = netloc.rpartition("@")
    if at:
        netloc = f"***@{host}"
        redacted = True
    if not redacted:
        return url
    return urlunsplit(
        (
            parsed.scheme,
            netloc,
            path,
            urlencode(query, doseq=True, safe="*"),
            parsed.fragment,
        )
    )


def short_error(exc: BaseException) -> str:
    if isinstance(exc, HTTPError):
        snippet = ""
        try:
            # An error's body is the other side's choice as much as any other
            # answer's, so it is read and inflated under the same limit.
            raw = _read_body(exc, MAX_RESPONSE_BYTES)
            snippet = decode_payload(raw, exc.headers).decode("utf-8", errors="replace")[:180]
            snippet = " ".join(snippet.split())
        except Exception:
            snippet = ""
        suffix = f" | {snippet}" if snippet else ""
        return f"HTTP {exc.code} {exc.reason}{suffix}"
    if isinstance(exc, URLError):
        return f"URLError: {exc.reason}"
    return f"{type(exc).__name__}: {exc}"


# HTTP renderings that are worth one more attempt. A 400 or a 401 will not
# improve on a retry; a rate limit, a gateway error or a dropped connection may.
#
# Lives here rather than next to either caller because both the image provider
# and the surface publishers have to answer the same question about the same
# `short_error` strings. Two copies of a list of status codes is two lists that
# drift.
TRANSIENT_ERROR_MARKERS = (
    "HTTP 408",
    "HTTP 425",
    "HTTP 429",
    "HTTP 500",
    "HTTP 502",
    "HTTP 503",
    "HTTP 504",
)


def is_transient_error(message: str) -> bool:
    """Whether a `short_error` string describes a failure worth retrying.

    Provider and surface errors reach their callers as text, not as exceptions --
    the call sites swallow the exception and keep only its `short_error`
    rendering -- so the decision has to be made on that rendering.
    """

    if any(marker in message for marker in TRANSIENT_ERROR_MARKERS):
        return True
    return message.startswith(("URLError", "TimeoutError", "timeout", "socket.timeout"))


# The most a response body may weigh, both as it arrives and once inflated.
# The largest bodies this client legitimately receives are an Images API
# answer, which carries the cover as base64 inside JSON (a 1024x1024 PNG cover
# runs to 1.7 MB, 2.3 MB encoded), and a feed: the busiest in `.env.example`,
# arXiv cs.AI, is about 1 MB, and Dzen gives up on a whole feed past 10 MB
# (`surfaces/dzen.py`). Past 32 MiB a body is a mistake or a decompression
# bomb -- 8 KiB of gzip inflates to 8 MiB of zeros, and a body that starts
# like gzip is inflated even when no `Content-Encoding` says so -- and reading
# on would only spend the memory every other request needs.
MAX_RESPONSE_BYTES = 32 * 1024 * 1024

# How many gzip members one body may hold. HTTP bodies hold one; the format
# allows a series, and `gzip.decompress` read any number of them. Each member
# costs a copy of the rest of the body, so a body of empty 20-byte members is
# a bomb of its own: 1 MiB of them takes `gzip.decompress` seconds, 32 MiB hours.
_MAX_GZIP_MEMBERS = 16
_GZIP_WBITS = 16 + zlib.MAX_WBITS


class ResponseTooLarge(ValueError):
    """A response body past its limit, as it arrived or once inflated."""


class MalformedBody(ValueError):
    """A chunked body whose framing is not HTTP/1.1: a chunk size that is no hexadecimal number."""


# A chunked body is framed by size lines the other side writes, and
# `http.client` reads them with `int(line, 16)`, which also takes a sign, a
# `0x` prefix and underscores. A size of `-1` turns its next read into "read
# until the connection closes" whatever amount was asked for, so a feed server
# that streams without end would fill the process's memory past any limit.
# Chunked bodies are therefore unframed here: each size line must be plain
# hexadecimal, and each chunk is checked against the limit before its bytes
# are read. The line and trailer bounds are `http.client`'s own.
_CHUNK_SIZE = re.compile(rb"[0-9A-Fa-f]{1,16}")
_MAX_CHUNK_LINE = 65536
_MAX_TRAILER_LINES = 100


def _read_chunked(response: http.client.HTTPResponse, limit: int) -> bytes:
    """The body of a chunked `response` not yet read from, refused past `limit` bytes."""

    fp = response.fp
    parts: list[bytes] = []
    size = 0
    try:
        while True:
            line = fp.readline(_MAX_CHUNK_LINE + 1)
            if not line:
                raise http.client.IncompleteRead(b"".join(parts))
            if len(line) > _MAX_CHUNK_LINE:
                raise MalformedBody("chunk size line too long")
            digits = line.split(b";", 1)[0].strip()
            if not _CHUNK_SIZE.fullmatch(digits):
                raise MalformedBody(f"invalid chunk size {line[:32]!r}")
            chunk = int(digits, 16)
            if chunk == 0:
                break
            if size + chunk > limit:
                raise ResponseTooLarge(f"response body exceeds {limit} bytes")
            data = fp.read(chunk)
            if len(data) < chunk:
                raise http.client.IncompleteRead(b"".join(parts) + data, chunk - len(data))
            parts.append(data)
            size += chunk
            fp.read(2)  # the CRLF that closes a chunk
        for _ in range(_MAX_TRAILER_LINES):
            if fp.readline(_MAX_CHUNK_LINE + 1) in (b"\r\n", b"\n", b""):
                break
        else:
            raise MalformedBody("chunked body trailer too long")
    finally:
        response.close()
    return b"".join(parts)


def _read_body(resp, limit: int) -> bytes:
    """The body of `resp`, refused as soon as it would pass `limit` bytes.

    A declared length -- `http.client` parses `Content-Length` into `length` --
    is checked before anything is read, and within the limit it bounds the
    read on its own, so a body cut short still raises `IncompleteRead`. A
    chunked body is unframed by `_read_chunked`. A close-delimited body
    declares nothing and is read one byte past the limit, which tells "exactly
    at it" from "over it".
    """

    declared = getattr(resp, "length", None)
    if isinstance(declared, int):
        if declared > limit:
            raise ResponseTooLarge(f"declared body of {declared} bytes exceeds {limit} bytes")
        return resp.read()
    # An `HTTPError` carries its answer as `fp`.
    response = resp if isinstance(resp, http.client.HTTPResponse) else getattr(resp, "fp", None)
    if (
        isinstance(response, http.client.HTTPResponse)
        and response.chunked
        and response.chunk_left is None
        and response.fp is not None
    ):
        return _read_chunked(response, limit)
    body = resp.read(limit + 1)
    if len(body) > limit:
        raise ResponseTooLarge(f"response body exceeds {limit} bytes")
    return body


def _inflate(raw: bytes, wbits: int, limit: int) -> bytes:
    """Decompress `raw` without ever producing more than `limit` bytes.

    `gzip.decompress` and `zlib.decompress` hand back whatever a body inflates
    to; `max_length` stops the decompressor one byte past the limit instead.
    As with `gzip.decompress`, a gzip body is read member after member, zero
    padding between them skipped; as with `zlib.decompress`, a zlib or raw
    deflate stream ends at its end-of-stream marker.
    """

    parts: list[bytes] = []
    size = 0
    while raw:
        if len(parts) == _MAX_GZIP_MEMBERS:
            raise ResponseTooLarge(f"gzip body holds more than {_MAX_GZIP_MEMBERS} members")
        decompressor = zlib.decompressobj(wbits)
        part = decompressor.decompress(raw, limit - size + 1)
        size += len(part)
        if size > limit:
            raise ResponseTooLarge(f"decompressed body exceeds {limit} bytes")
        if not decompressor.eof:
            raise EOFError("compressed body ended before the end-of-stream marker")
        parts.append(part)
        if wbits != _GZIP_WBITS:
            break
        raw = decompressor.unused_data.lstrip(b"\x00")
    return b"".join(parts)


def decode_payload(raw: bytes, headers: object | None = None, max_bytes: int = MAX_RESPONSE_BYTES) -> bytes:
    encoding = ""
    if headers is not None:
        getter = getattr(headers, "get", None)
        if callable(getter):
            encoding = str(getter("Content-Encoding") or getter("content-encoding") or "").lower()
    if encoding == "gzip" or raw.startswith(b"\x1f\x8b"):
        return _inflate(raw, _GZIP_WBITS, max_bytes)
    if encoding == "deflate":
        try:
            return _inflate(raw, zlib.MAX_WBITS, max_bytes)
        except (zlib.error, EOFError):
            # `deflate` names the zlib wrapper, yet some servers send raw
            # deflate. A stream that ended early came here too, as the
            # `zlib.error` of `zlib.decompress`.
            return _inflate(raw, -zlib.MAX_WBITS, max_bytes)
    return raw


def _is_tls_verify_error(exc: BaseException) -> bool:
    parts = [str(exc), type(exc).__name__]
    reason = getattr(exc, "reason", None)
    if reason is not None:
        parts.append(str(reason))
        parts.append(type(reason).__name__)
    text = " ".join(parts)
    return "CERTIFICATE_VERIFY_FAILED" in text or "SSLCertVerificationError" in text


# Process-wide TLS policy, set once from `Settings` by `configure_tls`. Module
# state rather than a parameter because the callers are adapters and provider
# clients that have no `Settings` of their own, and threading a bundle path
# through every one of them for a value that never changes is the wrong trade.
_TLS_POLICY: dict[str, object] = {"ca_bundle": "", "credential_insecure_retry": True}


def configure_tls(*, ca_bundle: str = "", credential_insecure_retry: bool = True) -> None:
    """Install the TLS policy for every call this module makes.

    `ca_bundle` is an *additional* PEM file loaded next to the system store --
    the root of Минцифры's НУЦ that `platform-api2.max.ru` and Sber's endpoints
    chain to -- so the public CAs keep working. `credential_insecure_retry`
    is the switch the credential-bearing opt-ins (MAX, GigaChat) consult: with
    the root in the image or in `ca_bundle` it is turned off and those calls
    fail closed like everything else.
    """

    _TLS_POLICY["ca_bundle"] = (ca_bundle or "").strip()
    _TLS_POLICY["credential_insecure_retry"] = bool(credential_insecure_retry)


def credential_insecure_retry_allowed() -> bool:
    """Whether a call that carries a credential may retry without verification."""

    return bool(_TLS_POLICY["credential_insecure_retry"])


def _default_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    bundle = str(_TLS_POLICY["ca_bundle"] or "")
    if bundle:
        context.load_verify_locations(cafile=bundle)
    return context


def tls_context() -> ssl.SSLContext:
    """The verified context of this process: the system store plus `TLS_CA_BUNDLE` (`configure_tls`).

    For the fetcher of Discovery v2, which opens its own sockets to connect to
    the very address it checked (`app/discovery/fetcher.py`) and must trust
    what every call here trusts -- the root of НУЦ Минцифры included, nothing
    unverified.
    """

    return _default_context()


# --- a deadline for the whole call ------------------------------------------------------------
#
# `timeout` bounds each operation of a socket, so a server that keeps sending a
# little -- DeepSeek holds a busy request open up to ten minutes with empty
# lines, each of which starts the timeout again -- keeps a call alive for as
# long as it likes. A deadline bounds the call: every send and every read of
# the connection is given what is left of it (`_DeadlineSocket`), the way the
# fetcher of Discovery v2 reads a page (`app/discovery/fetcher.py`, `_Wire`).
# It is asked for by the clients of `app/discovery/*` (`DirectTransport`); a
# call that names none is opened exactly as before.


class _DeadlineSocket:
    """A connected socket every send and read of which is given what is left of a deadline (monotonic seconds).

    `http.client` sends through `sendall` and reads through the file
    `makefile` gives it; the rest of the socket is the socket's own. The
    connection closes its socket as soon as the answer's head is read
    (`AbstractHTTPHandler.do_open`), while its body is still to be read
    through that file: as `socket.makefile` does, the socket stays open
    until the file is closed too.
    """

    def __init__(self, sock: Any, deadline: float) -> None:
        self._sock = sock
        self._deadline = deadline
        self._readers = 0
        self._closing = False

    def _arm(self) -> None:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("the deadline of the call has passed")
        self._sock.settimeout(remaining)

    def sendall(self, data: Any, *args: Any) -> Any:
        self._arm()
        return self._sock.sendall(data, *args)

    def recv_into(self, buffer: Any, *args: Any) -> int:
        self._arm()
        return self._sock.recv_into(buffer, *args)

    def makefile(self, mode: str = "r", *args: Any, **kwargs: Any) -> io.BufferedReader:
        if mode != "rb":
            raise ValueError(f"a connection with a deadline is read as bytes, not {mode!r}")
        self._readers += 1
        return io.BufferedReader(_DeadlineReader(self))

    def close(self) -> None:
        self._closing = True
        if not self._readers:
            self._sock.close()

    def _reader_closed(self) -> None:
        self._readers -= 1
        if self._closing and not self._readers:
            self._sock.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._sock, name)


class _DeadlineReader(io.RawIOBase):
    """The file `_DeadlineSocket.makefile` gives: each read through the deadline."""

    def __init__(self, owner: _DeadlineSocket) -> None:
        super().__init__()
        self._owner = owner

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        return self._owner.recv_into(buffer)

    def close(self) -> None:
        if not self.closed:
            super().close()
            self._owner._reader_closed()


def _deadline_connection(base: type[http.client.HTTPConnection], deadline: float) -> type[http.client.HTTPConnection]:
    """`base` whose socket, once connected -- and wrapped in TLS -- is a `_DeadlineSocket`."""

    class _Connection(base):  # type: ignore[valid-type, misc]
        def connect(self) -> None:
            super().connect()
            self.sock = _DeadlineSocket(self.sock, deadline)

    return _Connection


class _DeadlineHTTPHandler(HTTPHandler):
    def __init__(self, deadline: float) -> None:
        super().__init__()
        self._deadline = deadline

    def http_open(self, req: Request) -> Any:
        return self.do_open(_deadline_connection(http.client.HTTPConnection, self._deadline), req)


class _DeadlineHTTPSHandler(HTTPSHandler):
    def __init__(self, deadline: float) -> None:
        super().__init__()
        self._deadline = deadline

    def https_open(self, req: Request) -> Any:
        return self.do_open(
            _deadline_connection(http.client.HTTPSConnection, self._deadline), req, context=self._context
        )


def _opener(proxy: str, direct: bool = False, deadline: float | None = None):
    """An opener that reaches the destination through `proxy`, directly, or the default one.

    Scoped to a single call rather than set through `HTTP_PROXY`/`HTTPS_PROXY`,
    which `urlopen`'s default opener would otherwise pick up for *every* request
    this module makes. That distinction is the whole point: only Telegram is
    blocked from the networks this service runs on, and routing the rest through
    a foreign hop would send the DeepSeek, GigaChat, Yandex ART and Yandex OAuth
    credentials through somebody else's machine to reach services that were
    reachable all along.

    An `http://` proxy is not a downgrade for an `https://` destination: urllib
    issues a `CONNECT` and the TLS session is negotiated end to end with the
    destination, so the bot token stays encrypted across the proxy hop. The
    proxy sees the hostname, never the request.

    `direct` is the other half of the same point: the default opener still
    reads `HTTP_PROXY`/`HTTPS_PROXY`, and a call that must never leave through
    a proxy -- every client of `app/discovery/*`, gate Q5 of the topic policy
    (`app/discovery/transport.py`) -- gets `ProxyHandler({})` in its place.

    `deadline` -- the monotonic moment the whole call ends at -- gives the
    connections of the opener a `_DeadlineSocket`; without one the opener is
    what it always was.
    """

    handlers: list[Any] = []
    if proxy:
        handlers.append(ProxyHandler({"http": proxy, "https": proxy}))
    elif direct:
        handlers.append(ProxyHandler({}))
    if deadline is not None:
        handlers += [_DeadlineHTTPHandler(deadline), _DeadlineHTTPSHandler(deadline)]
    return build_opener(*handlers) if handlers else None


def _urlopen(
    req: Request,
    timeout: int,
    allow_insecure_retry: bool = False,
    proxy: str = "",
    direct: bool = False,
    deadline: float | None = None,
):
    """Open `req`, optionally retrying an untrusted certificate without verification.

    The retry exists because some news feeds serve broken chains, and losing a
    feed is cheaper than losing the run. It used to be the default for every
    call, which meant an active man-in-the-middle against an API key, an OAuth
    code exchange or a client secret would have succeeded silently -- warning
    through a logger that had no handler configured anywhere.

    So it is opt-in now. Ingestion opts in (a broken feed is cheaper than
    losing the run). GigaChat OAuth and chat opt in because Sber's chain is
    signed by Минцифры НУЦ, which Python's default CA store often lacks.
    Everything else carrying a credential fails closed.

    `deadline` -- seconds the whole call may take, the body's read included:
    every operation of its socket waits what is left of it, never `timeout`
    past it. `None` opens the call as every v1 caller always has.
    """

    if deadline is not None:
        timeout = min(timeout, deadline)  # type: ignore[assignment]
        deadline = time.monotonic() + deadline
    opener = _opener(proxy, direct, deadline)

    def _open(context: ssl.SSLContext):
        if opener is None:
            return urlopen(req, timeout=timeout, context=context)
        # `build_opener` has already installed an HTTPSHandler; adding a second
        # one to carry the context would shadow it, so the context is attached
        # to the handler that is there.
        for handler in opener.handlers:
            if isinstance(handler, HTTPSHandler):
                handler._context = context
        return opener.open(req, timeout=timeout)

    try:
        return _open(_default_context())
    except (URLError, ssl.SSLError) as exc:
        if not _is_tls_verify_error(exc):
            raise
        if not allow_insecure_retry:
            logger.warning(
                "TLS certificate verify failed for %s; refusing the insecure retry",
                redact_url(req.full_url),
            )
            raise
        logger.warning(
            "TLS certificate verify failed for %s; retrying without verification",
            redact_url(req.full_url),
        )
        return _open(ssl._create_unverified_context())


def _merge_headers(headers: dict[str, str] | None) -> dict[str, str]:
    merged = {
        "User-Agent": BROWSER_USER_AGENT,
        "Accept-Encoding": "gzip, deflate",
        "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
    }
    if headers:
        merged.update(headers)
    return merged


def _open_request(req: Request, timeout: int, allow_insecure_retry: bool, proxy: str, direct: bool, deadline: float | None):
    """`_urlopen` as every caller without a deadline has always called it, and with one when it is named."""

    if deadline is None:
        return _urlopen(req, timeout, allow_insecure_retry, proxy, direct)
    return _urlopen(req, timeout, allow_insecure_retry, proxy, direct, deadline=deadline)


def get_bytes(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: int = 20,
    allow_insecure_retry: bool = False,
    proxy: str = "",
    max_bytes: int = MAX_RESPONSE_BYTES,
    direct: bool = False,
    deadline: float | None = None,
) -> bytes:
    req = Request(url, headers=_merge_headers(headers))
    with _open_request(req, timeout, allow_insecure_retry, proxy, direct, deadline) as resp:
        return decode_payload(_read_body(resp, max_bytes), getattr(resp, "headers", None), max_bytes)


def post_bytes(
    url: str,
    data: bytes,
    headers: dict[str, str] | None = None,
    timeout: int = 30,
    allow_insecure_retry: bool = False,
    proxy: str = "",
    max_bytes: int = MAX_RESPONSE_BYTES,
    direct: bool = False,
    deadline: float | None = None,
) -> bytes:
    req = Request(url, data=data, method="POST", headers=_merge_headers(headers))
    with _open_request(req, timeout, allow_insecure_retry, proxy, direct, deadline) as resp:
        return decode_payload(_read_body(resp, max_bytes), getattr(resp, "headers", None), max_bytes)


def delete_bytes(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: int = 30,
    allow_insecure_retry: bool = False,
    proxy: str = "",
    max_bytes: int = MAX_RESPONSE_BYTES,
) -> bytes:
    req = Request(url, method="DELETE", headers=_merge_headers(headers))
    with _urlopen(req, timeout, allow_insecure_retry, proxy) as resp:
        return decode_payload(_read_body(resp, max_bytes), getattr(resp, "headers", None), max_bytes)


def get_json(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: int = 20,
    allow_insecure_retry: bool = False,
    proxy: str = "",
) -> dict[str, object]:
    payload = get_bytes(
        url, headers=headers, timeout=timeout,
        allow_insecure_retry=allow_insecure_retry, proxy=proxy,
    )
    parsed = json.loads(payload.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("JSON object expected")
    return parsed


def post_json(
    url: str,
    payload: dict[str, object],
    headers: dict[str, str] | None = None,
    timeout: int = 30,
    allow_insecure_retry: bool = False,
    proxy: str = "",
) -> dict[str, object]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    raw = post_bytes(
        url,
        data,
        headers=req_headers,
        timeout=timeout,
        allow_insecure_retry=allow_insecure_retry,
        proxy=proxy,
    )
    parsed = json.loads(raw.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("JSON object expected")
    return parsed


def delete_json(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: int = 30,
    allow_insecure_retry: bool = False,
    proxy: str = "",
) -> dict[str, object]:
    raw = delete_bytes(
        url,
        headers=headers,
        timeout=timeout,
        allow_insecure_retry=allow_insecure_retry,
        proxy=proxy,
    )
    if not raw.strip():
        return {}
    parsed = json.loads(raw.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("JSON object expected")
    return parsed


# --- The network of app/discovery: gate Q5 of the topic policy ------------------------------


class InsecureAddress(ValueError):
    """An address the clients of `app/discovery/*` do not open: not https, or no host at all."""


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class DirectTransport:
    """How every client of `app/discovery/*` reaches the network: `direct.get_bytes`, `direct.post_bytes`.

    The registers now (step DS-1.3b), the task model and the Search API next --
    and none of them can forget one of the three rules, because they live here:

    - **No proxy, whatever the environment says** (`_opener(direct=True)`). A
      query or a page that left through somebody's proxy, VPN or "mirror" is
      the aggravated form of article 13.53 of the Code of Administrative
      Offences (`docs/discovery/07-topic-policy.md` §5.2, gate Q5 of §5.3).
    - **A verified certificate, and no second try.** The system store plus
      `TLS_CA_BUNDLE`, the root of НУЦ Минцифры (`configure_tls`); a host that
      cannot prove who it is is not read another way (gate Q7) -- unlike the
      RSS ingestion of v1, which retries without verification.
    - **Limits the caller names.** `max_bytes`, checked as the body arrives
      and once inflated, and `timeout` are required: a client says how much it
      expects. A call may also name a `deadline` -- the seconds the whole of
      it may take, the body's read included --, and a transport made with
      `whole_call=True` takes its `timeout` for one: the model of a task waits
      for its answer that long and no longer, whatever the server sends to
      keep the connection up (G-S2 F-1). The module's `direct` has none: each
      operation of a socket waits `timeout`, as it always has.

    Plain `http` is refused, except on loopback, where only a test's own server
    listens. The methods keep the names of the transports, so the inventory of
    the paid modules sees a call through them (`tests/test_owner_billing.py`).
    """

    def __init__(self, *, whole_call: bool = False) -> None:
        self.whole_call = whole_call

    def _deadline(self, timeout: float, deadline: float | None) -> dict[str, float]:
        if deadline is None and self.whole_call:
            deadline = timeout
        return {} if deadline is None else {"deadline": deadline}

    @staticmethod
    def check_address(url: str) -> str:
        """`url`, if a client of app/discovery may open it: https, or http on loopback."""

        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if not host:
            raise InsecureAddress("no host in the address")
        if parts.scheme == "https" or (parts.scheme == "http" and _loopback(host)):
            return url
        raise InsecureAddress(f"{parts.scheme or 'no'} scheme: only https leaves the service")

    def get_bytes(
        self,
        url: str,
        *,
        max_bytes: int,
        timeout: float,
        headers: dict[str, str] | None = None,
        deadline: float | None = None,
    ) -> bytes:
        """The body of a GET: no proxy, verified TLS without a second try, `max_bytes` at most."""

        return get_bytes(
            self.check_address(url),
            headers=headers,
            timeout=timeout,  # type: ignore[arg-type]
            allow_insecure_retry=False,
            max_bytes=max_bytes,
            direct=True,
            **self._deadline(timeout, deadline),
        )

    def post_bytes(
        self,
        url: str,
        data: bytes,
        *,
        max_bytes: int,
        timeout: float,
        headers: dict[str, str] | None = None,
        deadline: float | None = None,
    ) -> bytes:
        """The body of a POST, under the same three rules."""

        return post_bytes(
            self.check_address(url),
            data,
            headers=headers,
            timeout=timeout,  # type: ignore[arg-type]
            allow_insecure_retry=False,
            max_bytes=max_bytes,
            direct=True,
            **self._deadline(timeout, deadline),
        )


direct = DirectTransport()
