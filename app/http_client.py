from __future__ import annotations

import re

import gzip
import json
import logging
import ssl
import zlib
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener, urlopen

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
    if not redacted:
        return url
    return urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            path,
            urlencode(query, doseq=True, safe="*"),
            parsed.fragment,
        )
    )


def short_error(exc: BaseException) -> str:
    if isinstance(exc, HTTPError):
        snippet = ""
        try:
            snippet = decode_payload(exc.read(), exc.headers).decode("utf-8", errors="replace")[:180]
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


def decode_payload(raw: bytes, headers: object | None = None) -> bytes:
    encoding = ""
    if headers is not None:
        getter = getattr(headers, "get", None)
        if callable(getter):
            encoding = str(getter("Content-Encoding") or getter("content-encoding") or "").lower()
    if encoding == "gzip" or raw.startswith(b"\x1f\x8b"):
        return gzip.decompress(raw)
    if encoding == "deflate":
        try:
            return zlib.decompress(raw)
        except zlib.error:
            return zlib.decompress(raw, -zlib.MAX_WBITS)
    return raw


def _is_tls_verify_error(exc: BaseException) -> bool:
    parts = [str(exc), type(exc).__name__]
    reason = getattr(exc, "reason", None)
    if reason is not None:
        parts.append(str(reason))
        parts.append(type(reason).__name__)
    text = " ".join(parts)
    return "CERTIFICATE_VERIFY_FAILED" in text or "SSLCertVerificationError" in text


def _opener(proxy: str):
    """An opener that reaches the destination through `proxy`, or the default one.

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
    """

    if not proxy:
        return None
    return build_opener(ProxyHandler({"http": proxy, "https": proxy}))


def _urlopen(req: Request, timeout: int, allow_insecure_retry: bool = False, proxy: str = ""):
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
    """

    opener = _opener(proxy)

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
        return _open(ssl.create_default_context())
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


def get_bytes(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: int = 20,
    allow_insecure_retry: bool = False,
    proxy: str = "",
) -> bytes:
    req = Request(url, headers=_merge_headers(headers))
    with _urlopen(req, timeout, allow_insecure_retry, proxy) as resp:
        return decode_payload(resp.read(), getattr(resp, "headers", None))


def post_bytes(
    url: str,
    data: bytes,
    headers: dict[str, str] | None = None,
    timeout: int = 30,
    allow_insecure_retry: bool = False,
    proxy: str = "",
) -> bytes:
    req = Request(url, data=data, method="POST", headers=_merge_headers(headers))
    with _urlopen(req, timeout, allow_insecure_retry, proxy) as resp:
        return decode_payload(resp.read(), getattr(resp, "headers", None))


def delete_bytes(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: int = 30,
    allow_insecure_retry: bool = False,
    proxy: str = "",
) -> bytes:
    req = Request(url, method="DELETE", headers=_merge_headers(headers))
    with _urlopen(req, timeout, allow_insecure_retry, proxy) as resp:
        return decode_payload(resp.read(), getattr(resp, "headers", None))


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
