"""Model answers: asked live once at recording time, read back on every replay.

A pipeline asks through `ModelAnswers.answer(...)` and does not know which of
the two it got:

* `RecordingModelAnswers` -- recording: calls a live model (behind the budget
  guard), stores prompt and answer as a raw record under `<topic>/model/`;
* `RecordedModelAnswers` -- replay: finds the answer by task, provider and the
  hash of the exact prompt. A prompt that changed (new inputs, new code) has no
  answer, and a strict replay says so instead of silently asking nobody.

`FixtureModel` is the offline model of the dry run. Live clients for DeepSeek,
GigaChat and AI Studio belong to the search optimization stage (decision
Р-Д9) and are written against `LiveModel`; until then a live recording with
models refuses.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from scripts.discovery_lab.errors import ReplayMiss

if TYPE_CHECKING:  # pragma: no cover - typing only
    from scripts.discovery_lab.record import Recorder

TASK_TOPIC_SELECTION = "topic_selection"
FIXTURE_MODEL_ID = "fixture-model-v1"


def prompt_sha256(system_prompt: str, user_prompt: str) -> str:
    payload = json.dumps({"system": system_prompt, "user": user_prompt}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ModelAnswer:
    text: str | None
    provider: str
    model: str
    prompt_sha256: str
    record: str | None = None  # raw record path inside the day directory
    error: str | None = None
    cost_rub: float = 0.0
    elapsed_ms: int | None = None
    # What the v2 adapter replays to the product's own reader of a completion
    # (`DiscoveryChat`, `extract_chat_completion`, the ledger's
    # `chat_usage_record`): the provider's answer as it came, or its usage and
    # finish reason when only the text was kept (`exchanges.ReplayChat`).
    raw: Mapping[str, Any] | None = None
    usage: Mapping[str, Any] = field(default_factory=dict)
    finish_reason: str = ""


class ModelAnswers(Protocol):
    def answer(
        self,
        *,
        pipeline: str,
        task: str,
        provider: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
    ) -> ModelAnswer: ...


class RecordedModelAnswers:
    """Replay: answers looked up in the model records of a topic-day."""

    def __init__(self, records: Iterable[tuple[str, Mapping[str, Any]]], *, strict: bool = True) -> None:
        self.strict = strict
        self._index: dict[tuple[str, str, str], list[tuple[str, Mapping[str, Any]]]] = {}
        for path, record in records:
            request = record.get("request") or {}
            key = (str(request.get("task")), str(request.get("provider")), str(request.get("prompt_sha256")))
            self._index.setdefault(key, []).append((path, record))

    def answer(
        self,
        *,
        pipeline: str,
        task: str,
        provider: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
    ) -> ModelAnswer:
        digest = prompt_sha256(system_prompt, user_prompt)
        hits = self._index.get((task, provider, digest))
        if not hits:
            if self.strict:
                raise ReplayMiss(
                    f"{pipeline}: no recorded {provider} answer for {task} with prompt {digest[:12]}; "
                    f"record the day with models for {pipeline}, or replay in keyword mode"
                )
            return ModelAnswer(text=None, provider=provider, model=model, prompt_sha256=digest, error="not recorded")
        # The same prompt recorded twice (a re-run): the latest answer stands.
        path, record = hits[-1]
        response = record.get("response") or {}
        cost = record.get("cost") or {}
        raw = response.get("raw")
        usage = response.get("usage")
        return ModelAnswer(
            text=response.get("text"),
            provider=provider,
            model=str((record.get("request") or {}).get("model") or model),
            prompt_sha256=digest,
            record=path,
            error=record.get("error"),
            cost_rub=float(cost.get("rub") or 0.0),
            elapsed_ms=record.get("elapsed_ms"),
            raw=raw if isinstance(raw, Mapping) else None,
            usage=usage if isinstance(usage, Mapping) else {},
            finish_reason=str(response.get("finish_reason") or ""),
        )


@dataclass(frozen=True)
class LiveReply:
    text: str | None
    model: str
    usage: Mapping[str, Any] = field(default_factory=dict)
    # Rows for the cost journal: provider, model, unit, quantity, rub.
    cost_entries: tuple[Mapping[str, Any], ...] = ()
    error: str | None = None


class LiveModel(Protocol):
    """A live model client (search optimization stage); the fixture model is the offline one."""

    name: str
    paid: bool

    def estimate_rub(self, *, task: str, system_prompt: str, user_prompt: str) -> float: ...

    def __call__(
        self,
        *,
        topic_id: str,
        task: str,
        provider: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
    ) -> LiveReply: ...


class RecordingModelAnswers:
    """Recording: every answer is asked live and stored through the recorder."""

    def __init__(self, recorder: Recorder, live: LiveModel, *, day: str, topic_id: str) -> None:
        self.recorder = recorder
        self.live = live
        self.day = day
        self.topic_id = topic_id

    def answer(
        self,
        *,
        pipeline: str,
        task: str,
        provider: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
    ) -> ModelAnswer:
        return self.recorder.call_model(
            day=self.day,
            topic_id=self.topic_id,
            live=self.live,
            pipeline=pipeline,
            task=task,
            provider=provider,
            model=model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
        )


# A candidate line of v1's selection prompt: `3. [en] Some headline`
# (`ContentGenerator._select_indices_via_llm`).
_CANDIDATE_LINE = re.compile(r"^(\d+)\. \[(ru|en)\] (.*)$")


class FixtureModel:
    """Answers v1's topic selection by headline fragments listed in the fixture.

    Deterministic and offline: the answer depends on the prompt only through
    the candidate lines, so it survives any reordering of the inputs.
    """

    name = "fixture"
    paid = False

    def __init__(self, path: Path | None = None) -> None:
        from scripts.discovery_lab.retrieval.fixture import FIXTURE_CHANNEL_FILE, load_fixture

        self._selects: Mapping[str, list[str]] = load_fixture(path or FIXTURE_CHANNEL_FILE).get("model_selects", {})

    def estimate_rub(self, *, task: str, system_prompt: str, user_prompt: str) -> float:
        return 0.0

    def __call__(
        self,
        *,
        topic_id: str,
        task: str,
        provider: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
    ) -> LiveReply:
        if task != TASK_TOPIC_SELECTION:
            return LiveReply(text=None, model=FIXTURE_MODEL_ID, error=f"the fixture model does not answer {task}")
        fragments = [fragment.casefold() for fragment in self._selects.get(topic_id, [])]
        indices: list[int] = []
        for line in user_prompt.splitlines():
            match = _CANDIDATE_LINE.match(line.strip())
            if match and any(fragment in match.group(3).casefold() for fragment in fragments):
                indices.append(int(match.group(1)))
        return LiveReply(text=json.dumps({"selected_indices": indices}), model=FIXTURE_MODEL_ID)
