"""`gnews`: GNews search results of the v1 baseline, parsed by the product's code.

`SourceClient._fetch_gnews_real` reads the articles out of the JSON it gets
from `_gnews_payload`; overriding that one method with the recorded payload
runs the rest of the product's parsing unchanged -- the URL filters, the dates,
the language guess -- on the bytes production would have received.

The live side belongs to the search optimization stage (decision Р-Д9) and
depends on decision Р-Д8. The query is today's `" OR ".join(keywords)` of the
v1 rubric (`app/service.py`, `_build_gnews_query_for_topic`); the API key
travels in the URL there, so the recorder must store the URL through
`storage.sanitize_url`.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from scripts.discovery_lab import ensure_repo_app
from scripts.discovery_lab.contract import parse_iso_utc, recording_moment
from scripts.discovery_lab.product import frozen_clock, keyless_settings
from scripts.discovery_lab.retrieval import Document, PendingChannel, documents_from_raw_items
from scripts.discovery_lab.storage import response_bytes


class GNewsChannel(PendingChannel):
    """Parser implemented; plan, price and fetch pending (optimization stage, Р-Д8)."""

    def __init__(self) -> None:
        super().__init__("gnews")

    def parse(self, record: Mapping[str, Any], path: str) -> list[Document]:
        if record.get("error") or (record.get("response") or {}).get("status") != 200:
            return []
        ensure_repo_app()
        from app.sources import SourceClient

        payload = json.loads(response_bytes(record).decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("GNews JSON object expected")

        class _RecordedGNews(SourceClient):
            def _gnews_payload(self, api_key: str, query: str | None = None) -> dict[str, object]:
                return payload

        fetched_at = parse_iso_utc(record.get("started_at")) or recording_moment(str(record["day"]))
        with frozen_clock(fetched_at):
            # Any non-empty string passes the key check; the payload is the recorded one.
            items = _RecordedGNews(keyless_settings())._fetch_gnews_real("recorded-payload")
        return documents_from_raw_items(items, channel=self.name, path=path, fetched_at=fetched_at)
