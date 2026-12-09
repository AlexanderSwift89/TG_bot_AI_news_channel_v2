"""`rss_v1`: the feeds of today's pipeline, parsed exactly as `app/sources.py` does.

The parser reuses the product's own feed reader (`SourceClient._parse_rss_like`,
the feed-URL filter and the eight-newest cut per feed), so the v1 baseline sees
what production would have seen in the same bytes. Those are private helpers:
if `app/sources.py` changes them, this parser follows, and
`tests/discovery/test_lab_v1_adapter.py` says so.

The live side -- the production feed list (`RSS_URLS` on the VM, verified by
role 11) and the fetch -- belongs to the search optimization stage (decision
Р-Д9). Its plan records a topic's own feeds when the topic lists them
(`Topic.v1_feeds`, a v1.5 day of step DS-0b.1), `RSS_URLS` otherwise; the v1
adapter reads only those of a v1.5 topic in any case.
A record of this channel holds one feed: `request.url` is the feed URL and the
response body is the feed as downloaded.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from xml.etree import ElementTree as ET

from scripts.discovery_lab import ensure_repo_app
from scripts.discovery_lab.contract import parse_iso_utc, recording_moment
from scripts.discovery_lab.product import frozen_clock, keyless_settings
from scripts.discovery_lab.retrieval import Document, PendingChannel, documents_from_raw_items
from scripts.discovery_lab.storage import response_bytes


class RssV1Channel(PendingChannel):
    """Parser implemented; plan, price and fetch pending (optimization stage)."""

    def __init__(self) -> None:
        super().__init__("rss_v1")

    def parse(self, record: Mapping[str, Any], path: str) -> list[Document]:
        if record.get("error") or (record.get("response") or {}).get("status") != 200:
            return []
        ensure_repo_app()
        from app.sources import _MAX_ITEMS_PER_FEED, SourceClient, _looks_like_feed_url, _newest_items

        feed_url = str((record.get("request") or {}).get("url") or "")
        fetched_at = parse_iso_utc(record.get("started_at")) or recording_moment(str(record["day"]))
        with frozen_clock(fetched_at):
            # The same call production makes on the downloaded bytes.
            root = ET.fromstring(response_bytes(record))
            parsed = [
                item
                for item in SourceClient(keyless_settings())._parse_rss_like(root, feed_url)
                if not _looks_like_feed_url(item.url)
            ]
            items = _newest_items(parsed, _MAX_ITEMS_PER_FEED)
        return documents_from_raw_items(items, channel=self.name, path=path, fetched_at=fetched_at)
