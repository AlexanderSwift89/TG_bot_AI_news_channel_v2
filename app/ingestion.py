from __future__ import annotations

import hashlib
from datetime import datetime
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from app.models import NormalizedNewsItem, RawNewsItem
from app.time_utils import as_utc_naive, utc_now_naive


def canonicalize_url(url: str) -> str:
    """Normalise a source URL; anything that is not http(s) canonicalises to "".

    Feeds and GNews are untrusted input, and a source link ends up as an
    `href` on the public site and inside messenger posts. `html.escape` on the
    attribute does nothing against `javascript:` or `data:` -- the scheme is the
    only thing that decides whether the link is a link. An empty canonical URL
    makes `normalize_items` drop the item, which is the intended fate.
    """

    parsed = urlsplit(url.strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return ""
    query = parse_qs(parsed.query)
    cleaned = {k: v for k, v in query.items() if not k.lower().startswith("utm_")}
    new_query = urlencode(cleaned, doseq=True)
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"), new_query, ""))


def dedup_signature(title: str, canonical_url: str, language: str) -> str:
    data = f"{title.strip().lower()}|{canonical_url}|{language}"
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def normalize_items(raw_items: list[RawNewsItem]) -> list[NormalizedNewsItem]:
    result: list[NormalizedNewsItem] = []
    seen_urls: set[str] = set()
    for item in raw_items:
        canonical_url = canonicalize_url(item.url)
        if not canonical_url or canonical_url in seen_urls:
            continue
        seen_urls.add(canonical_url)
        signature = dedup_signature(item.title, canonical_url, item.language)
        normalized = NormalizedNewsItem(
            source_name=item.source_name,
            title=item.title.strip(),
            canonical_url=canonical_url,
            dedup_signature=signature,
            language=item.language,
            quality_score=quality_score(item.title, item.published_at),
            published_at=item.published_at,
            summary=" ".join((item.summary or "").split()),
        )
        result.append(normalized)
    return result


def quality_score(title: str, published_at: datetime) -> float:
    base = 0.4 + min(len(title) / 100.0, 0.4)
    freshness_hours = max(
        (utc_now_naive() - as_utc_naive(published_at)).total_seconds() / 3600.0,
        0.0,
    )
    freshness_bonus = max(0.2 - freshness_hours / 240.0, 0.0)
    return round(min(base + freshness_bonus, 1.0), 4)
