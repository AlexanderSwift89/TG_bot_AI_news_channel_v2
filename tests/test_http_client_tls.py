from __future__ import annotations

import logging
import ssl
from urllib.error import URLError

import pytest

from app import http_client


class _Response:
    headers = None

    def read(self, amt: int | None = None) -> bytes:
        return b"ok"

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


@pytest.fixture()
def urlopen_calls(monkeypatch) -> list:
    """Fail the first call the way a bad certificate does, then record the retry."""

    calls: list[dict] = []

    def fake_urlopen(req, timeout=None, context=None):
        calls.append({"verify": context is not None and context.verify_mode != ssl.CERT_NONE})
        if len(calls) == 1:
            raise URLError(ssl.SSLCertVerificationError("CERTIFICATE_VERIFY_FAILED"))
        return _Response()

    monkeypatch.setattr(http_client, "urlopen", fake_urlopen)
    return calls


def test_a_bad_certificate_fails_by_default(urlopen_calls) -> None:
    # It used to retry without verification on every call, which meant an active
    # man-in-the-middle against an API key or a client secret would have
    # succeeded silently.
    with pytest.raises(URLError):
        http_client.get_bytes("https://example.test/feed")

    assert len(urlopen_calls) == 1
    assert urlopen_calls[0]["verify"] is True


def test_the_certificate_warning_never_prints_credentials_from_the_url(urlopen_calls, caplog) -> None:
    # The URL is logged exactly when it is least trustworthy, and `redact_url`
    # used to keep `user:password@` whenever no query key matched.
    with caplog.at_level(logging.WARNING, logger=http_client.__name__), pytest.raises(URLError):
        http_client.get_bytes("https://reader:s3cret@feeds.example.test/rss")

    assert "s3cret" not in caplog.text
    assert "https://***@feeds.example.test/rss" in caplog.text


def test_ingestion_may_opt_into_the_retry(urlopen_calls) -> None:
    # A news feed with a broken chain costs only that feed, so ingestion keeps
    # the old behaviour deliberately and locally.
    payload = http_client.get_bytes("https://example.test/feed", allow_insecure_retry=True)

    assert payload == b"ok"
    assert len(urlopen_calls) == 2
    assert urlopen_calls[1]["verify"] is False


def test_a_non_certificate_failure_is_never_retried(monkeypatch) -> None:
    attempts: list[int] = []

    def refuse(req, timeout=None, context=None):
        attempts.append(1)
        raise URLError("connection refused")

    monkeypatch.setattr(http_client, "urlopen", refuse)

    with pytest.raises(URLError):
        http_client.get_bytes("https://example.test/feed", allow_insecure_retry=True)

    assert len(attempts) == 1
