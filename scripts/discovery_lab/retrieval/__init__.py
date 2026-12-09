"""Channels: where candidates come from, recorded once and parsed on every replay.

A channel is three functions over one contract name (`contract.CHANNELS`):

* `plan(topic, day)` -- the requests a topic-day needs (queries, feed URLs);
* `fetch(request, env)` -- one live exchange; the only code that touches the
  network, run by `record.Recorder` with the budget guard and the cost journal;
* `parse(record, path)` -- the documents inside one stored exchange, offline.

Recording keeps the raw response; parsing happens at replay time, so a parser
fixed later re-reads the same bytes instead of asking for a new recording.

Stage 1 ships the offline `fixture` channel (dry run) and the parsers of the v1
baseline (`rss_v1`, `gnews`), which reuse `app/sources.py`. The live recorders
of the contract channels belong to the search optimization stage (decision
Р-Д9): until then `get_channel()` returns a `PendingChannel` that refuses with
that message. How to add one -- `docs/discovery/10-lab.md`, «Как добавить канал».
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol

from scripts.discovery_lab.contract import CHANNELS, LAB_CHANNELS
from scripts.discovery_lab.errors import ChannelNotImplemented, LabConfigError

if TYPE_CHECKING:  # pragma: no cover - typing only
    from scripts.discovery_lab.contract import Topic
    from scripts.discovery_lab.env import LabEnv

# Spend categories of the price metric (brief §6.4: search, embeddings, LLM, other).
COST_CATEGORIES: tuple[str, ...] = ("search", "embeddings", "llm", "other")


@dataclass(frozen=True)
class ChannelRequest:
    """One exchange to record. Credentials go in `headers` only (redacted on disk)."""

    channel: str
    url: str
    method: str = "GET"
    params: Mapping[str, Any] = field(default_factory=dict)
    headers: Mapping[str, str] = field(default_factory=dict)
    body: Any = None
    meta: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RawExchange:
    """What `fetch` got back, plus what it cost (rows for the cost journal)."""

    status: int | None
    body: bytes
    content_type: str = ""
    headers: Mapping[str, str] = field(default_factory=dict)
    # Each row: provider, model, unit, quantity, rub (`contract.COST_FIELDS`).
    cost_entries: tuple[Mapping[str, Any], ...] = ()
    meta: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Document:
    """A candidate as a channel saw it; pipelines rank these."""

    channel: str
    url: str
    title: str
    lang: str | None = None
    published_at: datetime | None = None  # aware UTC; None when the source gave no date
    summary: str = ""
    source_name: str = ""  # feed URL, "gnews", query id: v1's `RawNewsItem.source_name`
    rank: int | None = None  # position in the channel's response, from 1
    text_chars: int | None = None  # extracted main text, when the channel extracted it
    record: str = ""  # raw record path inside the day directory
    fetched_at: datetime | None = None


class Channel(Protocol):
    name: str
    paid: bool
    cost_category: str
    required_env: tuple[str, ...]

    def plan(self, topic: Topic, day: str) -> list[ChannelRequest]: ...

    def estimate_rub(self, request: ChannelRequest) -> float: ...

    def fetch(self, request: ChannelRequest, env: LabEnv) -> RawExchange: ...

    def parse(self, record: Mapping[str, Any], path: str) -> list[Document]: ...


# Live access each contract channel will need, and whether it is billed. The
# Search API modes, its generative answer and the AI Studio `web_search` tool all
# go through the lab service account (brief §3); GNews is the free tier of the
# v1 baseline (decision Р-Д8).
_PENDING_SPECS: dict[str, tuple[tuple[str, ...], bool, str]] = {
    "search_sync": (("YC_LAB_FOLDER_ID", "YC_LAB_API_KEY"), True, "search"),
    "search_deferred": (("YC_LAB_FOLDER_ID", "YC_LAB_API_KEY"), True, "search"),
    "gen_search": (("YC_LAB_FOLDER_ID", "YC_LAB_API_KEY"), True, "search"),
    "web_search": (("YC_LAB_FOLDER_ID", "YC_LAB_API_KEY"), True, "search"),
    "site_query": (("YC_LAB_FOLDER_ID", "YC_LAB_API_KEY"), True, "search"),
    "feed": ((), False, "other"),
    "sitemap": ((), False, "other"),
    "gnews": (("GNEWS_LAB_API_KEY",), False, "search"),
    "rss_v1": ((), False, "other"),
}


class PendingChannel:
    """A contract channel without a live recorder yet: refuses, naming who writes it."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.required_env, self.paid, self.cost_category = _PENDING_SPECS[name]

    def _refuse(self, what: str) -> ChannelNotImplemented:
        return ChannelNotImplemented(
            f"channel {self.name!r}: {what} is not written: live recording belongs to the "
            "search optimization stage (decision Р-Д9); "
            "docs/discovery/10-lab.md, «Как добавить канал»"
        )

    def plan(self, topic: Topic, day: str) -> list[ChannelRequest]:
        raise self._refuse("the recording plan")

    def estimate_rub(self, request: ChannelRequest) -> float:
        raise self._refuse("the price estimate")

    def fetch(self, request: ChannelRequest, env: LabEnv) -> RawExchange:
        raise self._refuse("the live fetch")

    def parse(self, record: Mapping[str, Any], path: str) -> list[Document]:
        raise self._refuse("the parser")


def documents_from_raw_items(
    items: list[Any],
    *,
    channel: str,
    path: str,
    fetched_at: datetime | None,
) -> list[Document]:
    """Documents from the product's `RawNewsItem`s parsed out of one record.

    The product dates an undated entry with the parse moment; under the frozen
    clock that moment is `fetched_at`, which is how such an entry is told apart
    and given `published_at = None` here (the v1 adapter dates it back).
    """
    from scripts.discovery_lab.contract import to_utc

    fetched_naive = to_utc(fetched_at).replace(tzinfo=None) if fetched_at else None
    documents: list[Document] = []
    for rank, item in enumerate(items, start=1):
        published = item.published_at
        undated = fetched_naive is not None and to_utc(published).replace(tzinfo=None) == fetched_naive
        documents.append(
            Document(
                channel=channel,
                url=item.url,
                title=item.title,
                lang=item.language,
                published_at=None if undated else to_utc(published),
                summary=item.summary,
                source_name=item.source_name,
                rank=rank,
                record=path,
                fetched_at=fetched_at,
            )
        )
    return documents


def get_channel(name: str) -> Channel:
    if name not in LAB_CHANNELS:
        raise LabConfigError(f"unknown channel {name!r}; contract channels: {', '.join(CHANNELS)}, and fixture")
    if name == "fixture":
        from scripts.discovery_lab.retrieval.fixture import FixtureChannel

        return FixtureChannel()
    if name == "rss_v1":
        from scripts.discovery_lab.retrieval.rss_v1 import RssV1Channel

        return RssV1Channel()
    if name == "gnews":
        from scripts.discovery_lab.retrieval.gnews import GNewsChannel

        return GNewsChannel()
    return PendingChannel(name)
