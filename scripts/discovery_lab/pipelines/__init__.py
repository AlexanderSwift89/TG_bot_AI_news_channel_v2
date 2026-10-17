"""The candidate interface: recorded inputs of a day + a brief -> ranked list, trace, cost.

Every candidate of the study (v1 and A-D of brief §5.2, and variants) is a
`Pipeline`. It gets the same `DayInputs` -- documents parsed from the recorded
channels and the recorded model answers of one topic-day -- and a `Brief`, and
returns a `PipelineResult`:

* `ranked` -- the issue (`selected=True`, at most `items_per_post`), then any
  deeper ranks the candidate wants pooled for labelling (`selected=False`);
* `trace` -- JSON-serialisable steps, counts and reasons, for error analysis;
* `cost` -- rubles per spend category of the inputs the candidate consumed.

A pipeline must not touch the network: everything it may read is in
`DayInputs`, and model calls go through `inputs.model_answers`, which is the
live recorder at recording time and the recorded answers at replay time. How
to add a candidate -- `docs/discovery/10-lab.md`, «Как добавить кандидата».
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from scripts.discovery_lab.contract import (
    ITEMS_PER_POST,
    Topic,
    canonical_url,
    iso_utc,
    issue_moment,
    source_domain,
)
from scripts.discovery_lab.errors import LabConfigError, PipelineNotAssembled
from scripts.discovery_lab.model_answers import ModelAnswer, ModelAnswers
from scripts.discovery_lab.retrieval import COST_CATEGORIES, Document

# The candidates of brief §5.2. Stage 1 compares them without experiments
# (decision Р-Д9); they are assembled here at the search optimization stage.
# Named so that `replay --pipeline a` says that, rather than "unknown pipeline".
PLANNED_CANDIDATES: dict[str, str] = {
    "a": "search every day: brief -> query plan -> deferred Search API -> fetch -> embeddings, stories -> formula -> LLM rerank",
    "b": "agent with search: AI Studio web_search (or the generative answer) returns the selected news with links",
    "c": "topic source catalogue: 20-60 sources found when the topic is created, their feeds read daily, ranked as in A",
    "d": "hybrid: C as the base, A as the daily top-up, thin-day policy and feedback",
}


@dataclass(frozen=True)
class RecordInfo:
    """One stored exchange of the topic-day, as a pipeline may account for it."""

    path: str
    channel: str
    status: int | None
    error: str | None
    started_at: datetime | None
    elapsed_ms: int | None
    cost_rub: float
    cost_category: str
    # What the exchange asked: a feed of `rss_v1` is one record per feed URL,
    # which is how a v1.5 day leaves the feeds that are not its own.
    url: str = ""


@dataclass
class DayInputs:
    day: str
    topic_id: str
    documents: list[Document]
    records: list[RecordInfo]
    model_answers: ModelAnswers
    # When recording began (earliest channel exchange); None if nothing was recorded.
    as_of: datetime | None
    # Exchanges that failed or could not be parsed: a pipeline reports them, it
    # does not hide them.
    failures: list[str] = field(default_factory=list)
    # The v2 adapter's: what a run of `app/discovery/*` asked of the outside
    # (`<topic>/v2/`, `exchanges.py`), as `(path, record)`; and, while a case
    # is being recorded, the transports that ask the outside and keep what
    # it answers -- `None` on a replay, which answers from the records.
    exchanges: list[tuple[str, Mapping[str, Any]]] = field(default_factory=list)
    transports: Any = None


@dataclass(frozen=True)
class Brief:
    """What a pipeline is asked: a topic in one formulation, for one issue.

    `structured` is the topic brief of role 6 (L1), for a candidate that records
    one; v1 has no brief and reads its rubric from the topic.
    """

    topic: Topic
    day: str
    formulation: str = "normal"
    items_per_post: int = ITEMS_PER_POST
    structured: Mapping[str, Any] | None = None

    @property
    def text(self) -> str:
        return self.topic.formulations[self.formulation]

    @property
    def issue_at(self) -> datetime:
        return issue_moment(self.day)

    @property
    def window_hours(self) -> int:
        return self.topic.window_hours

    @property
    def ru_ratio(self) -> float:
        return self.topic.ru_ratio


@dataclass(frozen=True)
class RankedItem:
    document: Document
    rank: int
    score: float | None
    selected: bool
    story_id: str | None = None


@dataclass
class PipelineResult:
    ranked: list[RankedItem]
    trace: dict[str, Any]
    cost: dict[str, float]
    # Sum of the recorded durations of the inputs used: a sequential estimate.
    latency_ms: int | None = None
    failed: bool = False
    error: str | None = None
    # The name the result is recorded under, when it is not the pipeline's
    # own: v1 run for an owner with their own feeds is "v1.5" (step DS-0b.1),
    # and a comparison must not take it for the baseline.
    label: str | None = None


class Pipeline(Protocol):
    name: str

    def run(self, inputs: DayInputs, brief: Brief) -> PipelineResult: ...


def get_pipeline(name: str, **options: Any) -> Pipeline:
    if name == "v1":
        from scripts.discovery_lab.pipelines.v1 import V1Pipeline

        return V1Pipeline(**options)
    if name == "v2":
        from scripts.discovery_lab.pipelines.v2 import V2Pipeline

        return V2Pipeline(**options)
    if name in PLANNED_CANDIDATES:
        raise PipelineNotAssembled(
            f"candidate {name!r} ({PLANNED_CANDIDATES[name]}) is not assembled yet (search optimization stage, decision Р-Д9); "
            "docs/discovery/10-lab.md, «Как добавить кандидата»"
        )
    raise LabConfigError(f"unknown pipeline {name!r}; built: v1, v2; planned: {', '.join(PLANNED_CANDIDATES)}")


def cost_of(records: Iterable[RecordInfo], answers: Iterable[ModelAnswer]) -> dict[str, float]:
    """Rubles per spend category of the exchanges and model answers a pipeline used."""
    totals = dict.fromkeys(COST_CATEGORIES, 0.0)
    for record in records:
        category = record.cost_category if record.cost_category in totals else "other"
        totals[category] += record.cost_rub
    for answer in answers:
        totals["llm"] += answer.cost_rub
    totals = {name: round(value, 6) for name, value in totals.items()}
    totals["total"] = round(sum(totals.values()), 6)
    return totals


def candidate_rows(result: PipelineResult, *, pipeline: str, topic_id: str, day: str) -> list[dict[str, Any]]:
    """Contract rows (`contract.CANDIDATE_FIELDS` + `selected`) of one result."""
    rows = []
    for item in sorted(result.ranked, key=lambda entry: entry.rank):
        document = item.document
        rows.append(
            {
                "topic_id": topic_id,
                "day": day,
                "pipeline": pipeline,
                "rank": item.rank,
                "url": document.url,
                "canonical_url": canonical_url(document.url),
                "title": document.title,
                "lang": document.lang,
                "published_at": iso_utc(document.published_at),
                "source_domain": source_domain(document.url),
                "channel": document.channel,
                "score": None if item.score is None else round(float(item.score), 6),
                "story_id": item.story_id,
                "text_chars": document.text_chars,
                "selected": item.selected,
            }
        )
    return rows
