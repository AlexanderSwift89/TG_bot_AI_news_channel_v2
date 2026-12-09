"""Recording: one pass over channels (and the models pipelines ask) for a topic-day.

The recorder is the only place a live exchange happens, and it is common to
every channel: plan the requests, refuse early when `.env.lab` lacks what the
channel needs, run the budget guard before a paid call, fetch, store the
exchange without secrets, journal what it cost. A failed exchange is stored too
(with its error) and written to the day's `errors.jsonl`, and the next request
goes on: one dead feed must not cost the rest of the day's recording.

`--dry-run` records the `fixture` channel and the fixture model with the clock
pinned to the nominal draft moment of the day (`contract.recording_moment`),
so a dry run produces the same records -- and the same hashes -- every time.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime
from typing import Any

from scripts.discovery_lab import ensure_repo_app
from scripts.discovery_lab.contract import MODEL_DIR, Topic, iso_utc, recording_moment
from scripts.discovery_lab.costs import CostJournal
from scripts.discovery_lab.env import LabEnv
from scripts.discovery_lab.errors import BudgetStop, LabError
from scripts.discovery_lab.model_answers import LiveModel, ModelAnswer, prompt_sha256
from scripts.discovery_lab.retrieval import Channel, ChannelRequest, RawExchange
from scripts.discovery_lab.storage import LabStore, RecordRef, encode_body, redact_secrets, sanitize_headers, sanitize_url

logger = logging.getLogger("discovery_lab.record")

# The lab VM writes as role 10 unless an experiment of another role records.
DEFAULT_ROLE = "10"


def _short_error(exc: BaseException, secrets: Sequence[str]) -> str:
    """The product's one-line rendering of a network error, secrets taken out."""
    ensure_repo_app()
    from app.http_client import short_error

    return redact_secrets(short_error(exc), secrets)


class Recorder:
    def __init__(
        self,
        store: LabStore,
        env: LabEnv,
        *,
        journal: CostJournal | None = None,
        role: str = DEFAULT_ROLE,
        experiment: str = "record",
        pin_clock: bool = False,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.store = store
        self.env = env
        self.journal = journal
        self.role = role
        self.experiment = experiment
        self.pin_clock = pin_clock
        self._clock = clock or (lambda: datetime.now(UTC))
        self.errors: list[str] = []

    # --- time ---------------------------------------------------------------

    def _now(self, day: str) -> datetime:
        return recording_moment(day) if self.pin_clock else self._clock()

    def _timed(self, day: str, call: Callable[[], Any]) -> tuple[Any, BaseException | None, datetime, datetime, int]:
        started = self._now(day)
        began = time.perf_counter()
        try:
            result, error = call(), None
        except LabError:
            raise
        except Exception as exc:  # noqa: BLE001 - a failed exchange is data, not a crash
            result, error = None, exc
        elapsed = 0 if self.pin_clock else int((time.perf_counter() - began) * 1000)
        finished = started if self.pin_clock else self._now(day)
        return result, error, started, finished, elapsed

    # --- cost ---------------------------------------------------------------

    def _guard(self, paid: bool, estimate: float, what: str) -> None:
        if not paid:
            return
        if self.journal is None:
            raise BudgetStop(f"{what}: a paid call needs the cost journal; none is configured")
        self.journal.guard(estimate, what=what)

    def _journal(self, entries: Iterable[Any], note: str) -> float:
        rows = [dict(entry) for entry in entries]
        if rows and self.journal is not None:
            self.journal.append_many(rows, role=self.role, experiment=self.experiment, note=note)
        return round(sum((float(row.get("rub") or 0.0) for row in rows), 0.0), 6)

    # --- channels -----------------------------------------------------------

    def record_channel(self, day: str, topic: Topic, channel: Channel) -> list[RecordRef]:
        """Every request the channel plans for the topic-day."""
        requests = channel.plan(topic, day)  # a pending channel refuses here, before any check
        self.env.require(channel.required_env, f"channel {channel.name}")
        return [self.record_request(day, topic.topic_id, channel, request) for request in requests]

    def record_request(self, day: str, topic_id: str, channel: Channel, request: ChannelRequest) -> RecordRef:
        what = f"{day}/{topic_id}/{channel.name}"
        self._guard(channel.paid, channel.estimate_rub(request), what)
        exchange, error, started, finished, elapsed = self._timed(day, lambda: channel.fetch(request, self.env))
        response: dict[str, Any] = {"status": None, "headers": {}, "content_type": "", **encode_body(b"")}
        cost_rub = 0.0
        if isinstance(exchange, RawExchange):
            response = {
                "status": exchange.status,
                "headers": sanitize_headers(exchange.headers),
                "content_type": exchange.content_type,
                **encode_body(exchange.body),
            }
            cost_rub = self._journal(exchange.cost_entries, note=what)
        error_text = _short_error(error, self.env.secret_values()) if error is not None else None
        record = {
            "day": day,
            "topic_id": topic_id,
            "channel": channel.name,
            "request": {
                "method": request.method,
                "url": sanitize_url(request.url),
                "params": dict(request.params),
                "headers": sanitize_headers(request.headers),
                "body": request.body,
            },
            "response": response,
            "error": error_text,
            "started_at": iso_utc(started),
            "finished_at": iso_utc(finished),
            "elapsed_ms": elapsed,
            "cost": {"rub": cost_rub, "category": channel.cost_category},
            "meta": {**dict(request.meta), **(dict(exchange.meta) if isinstance(exchange, RawExchange) else {})},
        }
        ref = self.store.write_record(record, secrets=self.env.secret_values())
        if error_text is not None:
            self.errors.append(f"{ref.path}: {error_text}")
            self.store.append_error(day, {"ts": iso_utc(finished), "path": ref.path, "channel": channel.name, "error": error_text})
            logger.warning("%s: %s", ref.path, error_text)
        return ref

    # --- models -------------------------------------------------------------

    def call_model(
        self,
        *,
        day: str,
        topic_id: str,
        live: LiveModel,
        pipeline: str,
        task: str,
        provider: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
    ) -> ModelAnswer:
        what = f"{day}/{topic_id}/{MODEL_DIR}/{pipeline}:{task}"
        self._guard(live.paid, live.estimate_rub(task=task, system_prompt=system_prompt, user_prompt=user_prompt), what)
        reply, error, started, finished, elapsed = self._timed(
            day,
            lambda: live(
                topic_id=topic_id,
                task=task,
                provider=provider,
                model=model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
            ),
        )
        text = getattr(reply, "text", None)
        answered_by = getattr(reply, "model", "") or model
        error_text = (
            _short_error(error, self.env.secret_values())
            if error is not None
            else redact_secrets(getattr(reply, "error", None), self.env.secret_values())
        )
        cost_rub = self._journal(getattr(reply, "cost_entries", ()), note=what)
        digest = prompt_sha256(system_prompt, user_prompt)
        record = {
            "day": day,
            "topic_id": topic_id,
            "channel": MODEL_DIR,
            "request": {
                "pipeline": pipeline,
                "task": task,
                "provider": provider,
                "model": answered_by,
                "client": live.name,
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                "prompt_sha256": digest,
            },
            "response": {"text": text, "usage": dict(getattr(reply, "usage", {}) or {})},
            "error": error_text,
            "started_at": iso_utc(started),
            "finished_at": iso_utc(finished),
            "elapsed_ms": elapsed,
            "cost": {"rub": cost_rub, "category": "llm"},
            "meta": {},
        }
        ref = self.store.write_record(record, secrets=self.env.secret_values())
        if error_text is not None:
            self.errors.append(f"{ref.path}: {error_text}")
            self.store.append_error(day, {"ts": iso_utc(finished), "path": ref.path, "channel": MODEL_DIR, "error": error_text})
        return ModelAnswer(
            text=text,
            provider=provider,
            model=answered_by,
            prompt_sha256=digest,
            record=ref.path,
            error=error_text,
            cost_rub=cost_rub,
            elapsed_ms=elapsed,
        )


def record_topic_day(recorder: Recorder, day: str, topic: Topic, channels: Sequence[Channel]) -> list[RecordRef]:
    refs: list[RecordRef] = []
    for channel in channels:
        refs.extend(recorder.record_channel(day, topic, channel))
    return refs
