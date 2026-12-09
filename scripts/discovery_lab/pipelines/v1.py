"""v1: today's source selection, run offline on recorded inputs.

The product's own functions, in the order `AINewsService.ingest_and_prepare`
calls them (`app/service.py`):

1. `normalize_items` + `unique_news_items(by_title=True)` -- canonical URL,
   `quality_score`, exact duplicates out;
2. `ContentGenerator.select_items_for_topic` on a pool of
   `max(3 * items_per_post, topic_selection_min_items)` -- the model picks by
   headlines, or the keyword fallback when there is no answer;
3. `ContentGenerator.expand_topic_pool` -- keyword top-up, the AI-domain top-up
   of a thin day (`is_ai_related`);
4. `select_items_with_ratio` -- ten sources, the owner's Russian share.

Only the orchestration (four calls and the pool size) is repeated here; a test
pins it to the source of `ingest_and_prepare` so a change there is noticed.
The generator is the product's class with one seam replaced: `_complete_text`
asks `DayInputs.model_answers` -- a recorded answer on replay, the recorder at
recording time -- and the transport methods refuse, so no request can leave.
The rubric is the topic's v1 rubric (`Topic.v1_*`), validated by the product's
own plan validator; the clock is pinned to the recording moment.

A topic with its own feed list (`Topic.v1_feeds`) is a client's day on v1.5
(step DS-0b.1, decision R-D41): of the `rss_v1` exchanges it reads only its
own feeds, as `EditorialSettings.day_feeds` does in the product, a short day
is not topped up with other AI material, as a client's is not by default
(`ContentGenerator.ai_top_up`, step DS-0b.2), and its result is recorded as
`v1.5` rather than `v1`, so a comparison never takes it for the baseline.
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
from typing import Any

from scripts.discovery_lab import ensure_repo_app
from scripts.discovery_lab.contract import LAB_CHANNELS, LANGS, canonical_url, iso_utc, recording_moment, to_utc
from scripts.discovery_lab.errors import ContractError, LabConfigError, LabError
from scripts.discovery_lab.model_answers import ModelAnswer, ModelAnswers
from scripts.discovery_lab.pipelines import Brief, DayInputs, PipelineResult, RankedItem, cost_of
from scripts.discovery_lab.product import frozen_clock, keyless_settings
from scripts.discovery_lab.retrieval import Document

SELECTION_MODES: tuple[str, ...] = ("recorded_llm", "keywords")
PROVIDERS: tuple[str, ...] = ("deepseek", "gigachat")
# The v1 baseline is today's sources: the instance's feeds and GNews (brief §2.1).
DEFAULT_CHANNELS: tuple[str, ...] = ("rss_v1", "gnews")
# What v1 is called when it runs a day of an owner with their own feeds.
V1_5 = "v1.5"
# The channel whose exchanges are feeds, one feed URL a record.
FEED_CHANNEL = "rss_v1"


@lru_cache(maxsize=1)
def _generator_class() -> type:
    """The product's `ContentGenerator` with recorded answers as its only model."""
    ensure_repo_app()
    from app.content_generation import ContentGenerator

    class ReplayGenerator(ContentGenerator):
        def __init__(self, settings: Any, *, answers: ModelAnswers, pipeline: str) -> None:
            super().__init__(settings)
            self._lab_answers = answers
            self._lab_pipeline = pipeline
            self.lab_answers_used: list[ModelAnswer] = []

        def _complete_text(
            self,
            provider: str,
            system_prompt: str,
            user_prompt: str,
            kind: str = "llm_completion",
            round: int = 0,
            schema: object = None,
        ) -> str | None:
            # Same contract as the product's method: log the call, return the
            # text or None (the caller then takes its keyword fallback). The
            # answer schema only shapes a live request; a recorded answer is
            # replayed as it was.
            entry = self._log_prompt(
                kind=kind, provider=provider, system_prompt=system_prompt, user_prompt=user_prompt, round=round
            )
            self._last_completion_error = None
            answer = self._lab_answers.answer(
                pipeline=self._lab_pipeline,
                task=kind,
                provider=provider,
                model=self.active_model(provider),
                system_prompt=system_prompt,
                user_prompt=user_prompt,
            )
            self.lab_answers_used.append(answer)
            if answer.text:
                entry.response = answer.text
                return answer.text
            detail = answer.error or "empty answer"
            entry.response = f"(no answer: {detail})"
            self._last_completion_error = detail
            return None

        def _post_chat(self, provider: str, payload: dict[str, object], timeout: int) -> dict[str, object] | None:
            raise LabError("the v1 lab adapter reached for a provider; only recorded answers are allowed")

        def _gigachat_access_token(self) -> str | None:
            raise LabError("the v1 lab adapter reached for a GigaChat token; only recorded answers are allowed")

    return ReplayGenerator


def rubric_plan(brief: Brief) -> Any:
    """The topic's v1 rubric as a one-topic plan, through the product's validator."""
    ensure_repo_app()
    from app.topic_plan import SCHEDULED_WEEKDAYS, validate_plan_payload

    topic = brief.topic
    payload = {
        "topics": [
            {
                "slug": topic.topic_id,
                "label_ru": topic.v1_label_ru,
                "label_en": topic.v1_label_en,
                "keywords": list(topic.v1_keywords),
            }
        ],
        "schedule": {str(day): topic.topic_id for day in SCHEDULED_WEEKDAYS},
    }
    try:
        return validate_plan_payload(payload)
    except ValueError as exc:
        raise ContractError(f"topic {topic.topic_id}: v1 rubric", [str(exc)]) from exc


def owner_feeds(brief: Brief) -> tuple[str, ...]:
    """The topic's own feeds, through the product's validator; empty for a v1 topic."""
    ensure_repo_app()
    from app.source_feeds import validate_source_feeds

    topic = brief.topic
    try:
        return tuple(validate_source_feeds(list(topic.v1_feeds)))
    except ValueError as exc:
        raise ContractError(f"topic {topic.topic_id}: v1 feeds", [str(exc)]) from exc


class V1Pipeline:
    name = "v1"

    def __init__(
        self,
        *,
        selection: str = "recorded_llm",
        provider: str = "deepseek",
        channels: Sequence[str] = DEFAULT_CHANNELS,
    ) -> None:
        if selection not in SELECTION_MODES:
            raise LabConfigError(f"v1 selection {selection!r}: expected one of {', '.join(SELECTION_MODES)}")
        if provider not in PROVIDERS:
            raise LabConfigError(f"v1 provider {provider!r}: expected one of {', '.join(PROVIDERS)}")
        unknown = [channel for channel in channels if channel not in LAB_CHANNELS]
        if unknown or not channels:
            raise LabConfigError(f"v1 channels {list(channels)!r}: expected lab channels")
        self.selection = selection
        self.provider = provider
        self.channels = tuple(channels)

    def options(self) -> dict[str, Any]:
        return {"selection": self.selection, "provider": self.provider, "channels": list(self.channels)}

    def run(self, inputs: DayInputs, brief: Brief) -> PipelineResult:
        ensure_repo_app()
        from app.dedup import select_items_with_ratio, unique_news_items
        from app.ingestion import normalize_items
        from app.models import RawNewsItem
        from app.sources import SourceClient

        topic = brief.topic
        slug = topic.topic_id
        as_of = inputs.as_of or recording_moment(inputs.day)
        feeds = owner_feeds(brief)
        label = V1_5 if feeds else self.name
        documents = [
            document
            for document in inputs.documents
            if document.channel in self.channels and _read_by_the_day(document.channel, document.source_name, feeds)
        ]
        records = [
            record
            for record in inputs.records
            if record.channel in self.channels and _read_by_the_day(record.channel, record.url, feeds)
        ]
        # The shared feeds of a v1.5 day were never asked: neither their time
        # nor their failures are the day's.
        unread = {record.path for record in inputs.records if not _read_by_the_day(record.channel, record.url, feeds)}

        raw_items = []
        by_url: dict[str, Document] = {}
        for document in documents:
            language = document.lang
            if language not in LANGS:
                # The product's own guess, as for a feed entry (`SourceClient._guess_language`).
                language = SourceClient._guess_language(f"{document.title} {document.summary}", document.url)
            # An undated entry is dated "now" by the product's parsers: here, the fetch moment.
            published = document.published_at or document.fetched_at or as_of
            raw_items.append(
                RawNewsItem(
                    source_name=document.source_name or document.channel,
                    title=document.title,
                    url=document.url,
                    language=language,
                    published_at=to_utc(published).replace(tzinfo=None),
                    summary=document.summary,
                )
            )
            key = canonical_url(document.url)
            if key:
                by_url.setdefault(key, document)

        settings = keyless_settings(
            content_provider="local" if self.selection == "keywords" else self.provider,
            items_per_post=brief.items_per_post,
            ru_ratio=brief.ru_ratio,
            en_ratio=round(1.0 - brief.ru_ratio, 6),
        )
        generator = _generator_class()(settings, answers=inputs.model_answers, pipeline=label)
        generator.set_topic_catalogue(rubric_plan(brief))
        # A client's default; the bare generator is the administrator's, who tops up.
        generator.set_ai_top_up(not feeds)

        with frozen_clock(as_of):
            # --- the orchestration of `AINewsService.ingest_and_prepare` ---
            normalized = unique_news_items(normalize_items(raw_items), by_title=True)
            pool_limit = max(settings.items_per_post * 3, settings.topic_selection_min_items)
            thematic, thematic_reason = generator.select_items_for_topic(normalized, topic=slug, limit=pool_limit)
            pool, expand_reason = generator.expand_topic_pool(
                thematic,
                normalized,
                slug,
                target_size=pool_limit,
                ru_ratio=settings.ru_ratio,
                minimum=settings.topic_selection_min_items,
            )
            selected, quota_reason = select_items_with_ratio(
                pool, items_per_post=settings.items_per_post, ru_ratio=settings.ru_ratio
            )

        ranked: list[RankedItem] = []
        chosen = {item.canonical_url for item in selected}
        rest = [item for item in pool if item.canonical_url not in chosen]
        for rank, item in enumerate(list(selected) + rest, start=1):
            ranked.append(
                RankedItem(
                    document=by_url[item.canonical_url],
                    rank=rank,
                    score=item.quality_score,
                    selected=rank <= len(selected),
                )
            )

        answers = list(generator.lab_answers_used)
        latency = sum(record.elapsed_ms or 0 for record in records) + sum(answer.elapsed_ms or 0 for answer in answers)
        trace = {
            "pipeline": label,
            "options": self.options(),
            "as_of": iso_utc(as_of),
            "issue_at": iso_utc(brief.issue_at),
            "rubric": {
                "given": topic.v1_rubric_given,
                "label_ru": topic.v1_label_ru,
                "label_en": topic.v1_label_en,
                "keywords": list(topic.v1_keywords),
            },
            "counts": {
                "documents": len(documents),
                "normalized": len(normalized),
                "thematic": len(thematic),
                "pool": len(pool),
                "selected": len(selected),
                "selected_ru": sum(1 for item in selected if item.language == "ru"),
                "selected_en": sum(1 for item in selected if item.language == "en"),
            },
            "reasons": {
                "topic_selection": thematic_reason,
                "expand": expand_reason,
                "quota": quota_reason,
            },
            "model_calls": [
                {
                    "task": "topic_selection",
                    "provider": answer.provider,
                    "model": answer.model,
                    "prompt_sha256": answer.prompt_sha256,
                    "record": answer.record,
                    "answered": bool(answer.text),
                    "error": answer.error,
                }
                for answer in answers
            ],
            "records": [record.path for record in records],
            "failures": [
                failure
                for failure in inputs.failures
                if any(f"/{channel}/" in failure for channel in self.channels)
                and failure.split(": ", 1)[0] not in unread
            ],
        }
        if feeds:
            trace["feeds"] = list(feeds)
        return PipelineResult(
            ranked=ranked,
            trace=trace,
            cost=cost_of(records, answers),
            latency_ms=latency if records or answers else None,
            label=label,
        )


def _read_by_the_day(channel: str, feed: str, feeds: tuple[str, ...]) -> bool:
    """Whether the day reads this exchange: every one, unless the owner has
    their own feeds -- then a feed of `rss_v1` only when it is one of them."""
    return not feeds or channel != FEED_CHANNEL or feed in feeds
