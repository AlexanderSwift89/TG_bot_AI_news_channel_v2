from __future__ import annotations

from app.ingestion import canonicalize_url, dedup_signature


def test_canonical_url_removes_utm() -> None:
    raw = "https://news.site/path?utm_source=x&a=1&utm_medium=y"
    assert canonicalize_url(raw) == "https://news.site/path?a=1"


def test_dedup_signature_is_stable() -> None:
    url = "https://news.site/path?a=1"
    a = dedup_signature("Title", url, "ru")
    b = dedup_signature("Title", url, "ru")
    assert a == b
