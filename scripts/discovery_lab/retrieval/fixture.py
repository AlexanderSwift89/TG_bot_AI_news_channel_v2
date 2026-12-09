"""The offline channel of the dry run: canned articles, no network, no keys.

It exercises the whole loop -- plan, fetch, raw record, parse, replay -- the
way a live channel will, so a broken recorder shows up on any machine before a
paid call is made. The articles are synthetic (`.example` hosts) and dated
relative to the issue moment of the recorded day, so any day works.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from scripts.discovery_lab import FIXTURES_DIR
from scripts.discovery_lab.contract import iso_utc, issue_moment, parse_iso_utc
from scripts.discovery_lab.retrieval import ChannelRequest, Document, RawExchange
from scripts.discovery_lab.storage import response_bytes

if TYPE_CHECKING:  # pragma: no cover - typing only
    from scripts.discovery_lab.contract import Topic
    from scripts.discovery_lab.env import LabEnv

FIXTURE_CHANNEL_FILE = FIXTURES_DIR / "fixture_channel.json"


def load_fixture(path: Path = FIXTURE_CHANNEL_FILE) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


class FixtureChannel:
    name = "fixture"
    paid = False
    cost_category = "other"
    required_env: tuple[str, ...] = ()

    def __init__(self, path: Path = FIXTURE_CHANNEL_FILE) -> None:
        self.path = Path(path)

    def plan(self, topic: Topic, day: str) -> list[ChannelRequest]:
        return [
            ChannelRequest(
                channel=self.name,
                url=f"fixture://{topic.topic_id}",
                params={"topic_id": topic.topic_id, "day": day},
                meta={"formulation": "normal", "query": topic.formulations["normal"]},
            )
        ]

    def estimate_rub(self, request: ChannelRequest) -> float:
        return 0.0

    def fetch(self, request: ChannelRequest, env: LabEnv) -> RawExchange:
        topic_id = str(request.params["topic_id"])
        issue = issue_moment(str(request.params["day"]))
        articles = load_fixture(self.path)["topics"].get(topic_id)
        if articles is None:
            return RawExchange(status=404, body=b'{"articles": []}', content_type="application/json")
        payload = {
            "articles": [
                {
                    "url": article["url"],
                    "title": article["title"],
                    "lang": article.get("lang"),
                    "published_at": (
                        iso_utc(issue + timedelta(hours=article["published_offset_hours"]))
                        if article.get("published_offset_hours") is not None
                        else None
                    ),
                    "summary": article.get("summary", ""),
                    "text_chars": article.get("text_chars"),
                }
                for article in articles
            ]
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return RawExchange(status=200, body=body, content_type="application/json")

    def parse(self, record: Mapping[str, Any], path: str) -> list[Document]:
        if record.get("error") or (record.get("response") or {}).get("status") != 200:
            return []
        payload = json.loads(response_bytes(record).decode("utf-8"))
        fetched_at = parse_iso_utc(record.get("started_at"))
        return [
            Document(
                channel=self.name,
                url=str(article["url"]),
                title=str(article["title"]),
                lang=article.get("lang"),
                published_at=parse_iso_utc(article.get("published_at")),
                summary=str(article.get("summary") or ""),
                source_name="fixture",
                rank=rank,
                text_chars=article.get("text_chars"),
                record=path,
                fetched_at=fetched_at,
            )
            for rank, article in enumerate(payload.get("articles", []), start=1)
        ]
