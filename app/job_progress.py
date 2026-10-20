"""Where a long-running job is, for the console to draw.

A day's generation is minutes of model calls behind one synchronous request,
and until now the console knew only that the button was busy. This module
keeps, in memory, one record per running job: its stages in order, which one
it is on, when each began, and what the outcome was. The console polls it
next to the request it is waiting for.

The percent is an estimate and is presented as one. A stage is a model call
whose duration nobody knows in advance; what is known is the order of stages
and how long each usually takes -- a default per stage, replaced by the
median of the last few runs of that stage with that provider once there are
any. A finished stage counts in full, the current one for `elapsed /
expected` capped at 95 % of its share, so the bar never reaches the end before
the answer does.

Stages are reported from one place: `ContentGenerator._log_prompt`, which every
model call passes through with the `kind` and `round` of the prompt
(`report_prompt`). Explicit `report_stage` calls exist only where no model is
called -- fetching sources, writing the row. The job the report belongs to is
found through a context variable set by `job_progress()`, so the generator
takes no new parameter and a call outside any job is a no-op.

Nothing here touches the database or the generation lock: the registry has a
lock of its own, held for microseconds, and `tests/test_lock_contention.py`
checks that a status read answers while a generation holds its lock. A restart
loses the record, not the work -- the draft is either written or not, and the
queue shows which.

A record belongs to the owner of the material, like the material does. The
owner is not passed in: every desk opens its job inside `owner_generation`,
which names the account that pays (`usage_account`), and `job_progress()`
takes it from there. The key is `(owner, kind, entity_key)` because the key of
a day's generation is its date, and two owners generate the same day; a read
says whose records it may see, so a moderator never learns of another's job
(`tests/test_owner_isolation.py`).
"""

from __future__ import annotations

import contextvars
import statistics
import threading
import time
from collections import deque
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from app.time_utils import utc_now_naive
from app.usage_tracking import current_account

STATUS_PENDING = "pending"
STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_FAILED = "failed"

# Stage names, in the words the console translates (`jobs.stage.<name>`).
STAGE_SOURCES = "sources"
STAGE_SELECT = "select"
STAGE_WRITE = "write"
STAGE_REVIEW = "review"
STAGE_TRANSLATE_SOURCES = "translate_sources"
STAGE_TRANSLATE = "translate"
STAGE_COVER = "cover"
STAGE_SAVE = "save"

# Typical seconds per stage with a cloud text model, the starting point
# before this process has seen a run of its own. `local` is a stub and gets
# the factor below; a stage a provider never runs is simply never reported.
DEFAULT_STAGE_SECONDS: dict[str, float] = {
    STAGE_SOURCES: 8.0,
    STAGE_SELECT: 15.0,
    STAGE_WRITE: 45.0,
    # The fact-checker reads every version since the chain change, one more
    # call per round (`app/editorial_chain.py`).
    STAGE_REVIEW: 90.0,
    STAGE_TRANSLATE_SOURCES: 10.0,
    STAGE_TRANSLATE: 30.0,
    STAGE_COVER: 40.0,
    STAGE_SAVE: 1.0,
}

PROVIDER_SPEED_FACTOR: dict[str, float] = {
    "local": 0.02,
}

# Which stage a prompt of this `kind` belongs to. A kind not listed here is
# not a stage the console names, and is ignored rather than guessed at.
PROMPT_KIND_STAGES: dict[str, str] = {
    "topic_selection": STAGE_SELECT,
    "post_summary": STAGE_WRITE,
    "post_knowledge": STAGE_WRITE,
    "post_dossier": STAGE_WRITE,
    "weekly_digest": STAGE_WRITE,
    "moderator_revision": STAGE_REVIEW,
    "editorial_review": STAGE_REVIEW,
    "editorial_fact_check": STAGE_REVIEW,
    "editorial_revision": STAGE_REVIEW,
    "messenger_editorial_review": STAGE_REVIEW,
    "messenger_editorial_fact_check": STAGE_REVIEW,
    "messenger_editorial_revision": STAGE_REVIEW,
    "source_titles_translation": STAGE_TRANSLATE_SOURCES,
    "post_translation": STAGE_TRANSLATE,
    "image_prompt": STAGE_COVER,
    "image_generation": STAGE_COVER,
}

# The stage lists of the jobs the console starts. A desk passes one of
# these (or builds its own from the flags of an edit) when it opens the job.
STAGES_GENERATE = (
    STAGE_SOURCES, STAGE_SELECT, STAGE_WRITE, STAGE_REVIEW,
    STAGE_TRANSLATE_SOURCES, STAGE_TRANSLATE, STAGE_COVER, STAGE_SAVE,
)
STAGES_REGENERATE_IMAGE = (STAGE_COVER, STAGE_SAVE)
STAGES_REGENERATE_TRANSLATION = (STAGE_TRANSLATE, STAGE_SAVE)
STAGES_REVIEW = (STAGE_REVIEW, STAGE_TRANSLATE, STAGE_SAVE)
STAGES_DIGEST_BUILD = (STAGE_WRITE, STAGE_REVIEW, STAGE_TRANSLATE, STAGE_COVER, STAGE_SAVE)
STAGES_SURFACE_ADAPT = (STAGE_WRITE, STAGE_REVIEW, STAGE_SAVE)

# How long a finished job stays readable: a console whose request was cut
# by a proxy comes back for the result, and ten minutes covers a reload.
FINISHED_TTL_SECONDS = 600.0
MEDIAN_WINDOW = 5
CURRENT_STAGE_CAP = 0.95


def _speed_factor(provider: str) -> float:
    return PROVIDER_SPEED_FACTOR.get(provider, 1.0)


@dataclass(slots=True)
class JobProgress:
    """One job, as the registry holds it and as `as_dict()` reports it."""

    kind: str
    entity_key: str
    provider: str
    stages: tuple[str, ...]
    expected: dict[str, float]
    # The owner of the material. Kept out of `as_dict()`: the asker already
    # knows whose records they asked for, and the shape stays the console's.
    owner_account_id: str | None = None
    status: str = STATUS_PENDING
    stage_index: int = -1
    round: int = 0
    rounds: int = 0
    started_at: float = field(default_factory=time.monotonic)
    stage_started_at: float = 0.0
    finished_at: float = 0.0
    durations: dict[str, float] = field(default_factory=dict)
    error: str = ""
    result: dict[str, Any] = field(default_factory=dict)
    requested_at: str = field(default_factory=lambda: utc_now_naive().isoformat())

    @property
    def active(self) -> bool:
        return self.status in (STATUS_PENDING, STATUS_RUNNING)

    @property
    def stage(self) -> str:
        if 0 <= self.stage_index < len(self.stages):
            return self.stages[self.stage_index]
        return ""

    def _total(self) -> float:
        return sum(self.expected.get(name, 0.0) for name in self.stages) or 1.0

    def _finished_weight(self) -> float:
        return sum(self.expected.get(name, 0.0) for name in self.stages[: max(self.stage_index, 0)])

    def percent(self, now: float | None = None) -> int:
        if self.status == STATUS_DONE:
            return 100
        if self.stage_index < 0:
            return 0
        now = time.monotonic() if now is None else now
        total = self._total()
        done = self._finished_weight()
        current = self.expected.get(self.stage, 0.0)
        elapsed = max(0.0, (self.finished_at or now) - self.stage_started_at)
        share = min(CURRENT_STAGE_CAP, elapsed / current) if current > 0 else 0.0
        return int(round(100 * (done + current * share) / total))

    def eta_seconds(self, now: float | None = None) -> int:
        if not self.active:
            return 0
        if self.stage_index < 0:
            return int(round(self._total()))
        now = time.monotonic() if now is None else now
        remaining = sum(self.expected.get(name, 0.0) for name in self.stages[self.stage_index + 1 :])
        current = self.expected.get(self.stage, 0.0)
        elapsed = max(0.0, now - self.stage_started_at)
        return int(round(remaining + max(current - elapsed, current * (1 - CURRENT_STAGE_CAP))))

    def as_dict(self, now: float | None = None) -> dict[str, Any]:
        now = time.monotonic() if now is None else now
        return {
            "kind": self.kind,
            "entity_key": self.entity_key,
            "status": self.status,
            "stage": self.stage,
            "stage_index": max(self.stage_index, 0),
            "stage_total": len(self.stages),
            "stages": list(self.stages),
            "round": self.round,
            "rounds": self.rounds,
            "percent": self.percent(now),
            "eta_seconds": self.eta_seconds(now),
            "elapsed_seconds": int(round((self.finished_at or now) - self.started_at)),
            "error": self.error,
            "result": dict(self.result),
            "requested_at": self.requested_at,
        }


def _readable(job: JobProgress, owners: Collection[str | None] | None) -> bool:
    """Whether a read limited to `owners` may see `job`; `None` is no limit."""

    return owners is None or job.owner_account_id in owners


class JobRegistry:
    """The jobs of one service, by `(owner, kind, entity_key)`, and what they taught it.

    Reads take `owners`, the owners whose records the asker may see -- one
    owner, the administrator together with records that have none, or `None`
    for everybody's (`app/api/owner_scope.py`, `scope_owners`).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[tuple[str, str, str], JobProgress] = {}
        self._samples: dict[tuple[str, str], deque[float]] = {}

    # -- expectations ------------------------------------------------------

    def expected_seconds(self, provider: str, stage: str) -> float:
        samples = self._samples.get((provider, stage))
        if samples:
            return statistics.median(samples)
        return DEFAULT_STAGE_SECONDS.get(stage, 10.0) * _speed_factor(provider)

    def _record_duration(self, provider: str, stage: str, seconds: float) -> None:
        window = self._samples.setdefault((provider, stage), deque(maxlen=MEDIAN_WINDOW))
        window.append(max(0.0, seconds))

    # -- lifecycle ---------------------------------------------------------

    def start(
        self, kind: str, entity_key: str, stages: tuple[str, ...] | list[str],
        *, provider: str = "", rounds: int = 0, owner: str | None = None,
    ) -> JobProgress:
        names = tuple(stages)
        with self._lock:
            self._sweep_locked()
            job = JobProgress(
                kind=kind,
                entity_key=str(entity_key),
                provider=provider,
                stages=names,
                expected={name: self.expected_seconds(provider, name) for name in names},
                owner_account_id=owner,
                rounds=rounds,
            )
            job.status = STATUS_RUNNING
            job.stage_started_at = job.started_at
            self._jobs[(owner or "", kind, job.entity_key)] = job
        return job

    def advance(self, job: JobProgress, stage: str, *, round: int | None = None) -> None:
        """Move `job` to `stage`; earlier or unknown stages are ignored, and
        every stage skipped on the way counts as finished."""

        if stage not in job.stages:
            return
        target = job.stages.index(stage)
        now = time.monotonic()
        with self._lock:
            if target < job.stage_index:
                if round is not None:
                    job.round = round
                return
            if target > job.stage_index:
                self._close_stage_locked(job, now)
                for index in range(job.stage_index + 1, target):
                    job.durations.setdefault(job.stages[index], 0.0)
                job.stage_index = target
                job.stage_started_at = now
                job.round = 0
            if round is not None:
                job.round = round

    def finish(self, job: JobProgress, *, error: str = "", result: dict[str, Any] | None = None) -> None:
        now = time.monotonic()
        with self._lock:
            if not job.active:
                return
            self._close_stage_locked(job, now)
            if error:
                job.status = STATUS_FAILED
                job.error = error
            else:
                job.status = STATUS_DONE
                job.stage_index = len(job.stages)
            if result:
                job.result.update(result)
            job.finished_at = now

    def _close_stage_locked(self, job: JobProgress, now: float) -> None:
        name = job.stage
        if not name or name in job.durations:
            return
        seconds = now - job.stage_started_at
        job.durations[name] = seconds
        self._record_duration(job.provider, name, seconds)

    # -- reads -------------------------------------------------------------

    def get(
        self, kind: str, entity_key: str, owners: Collection[str | None] | None = None,
    ) -> dict[str, Any] | None:
        """The record of `kind`/`entity_key` among `owners`' records. Without a
        limit two owners can hold the same key (a date); the newest answers."""

        key = str(entity_key)
        with self._lock:
            self._sweep_locked()
            found = [
                job for job in self._jobs.values()
                if job.kind == kind and job.entity_key == key and _readable(job, owners)
            ]
            if not found:
                return None
            return max(found, key=lambda job: job.started_at).as_dict()

    def active(
        self, kind: str | None = None, owners: Collection[str | None] | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            self._sweep_locked()
            return [
                job.as_dict()
                for job in self._jobs.values()
                if job.active and (kind is None or job.kind == kind) and _readable(job, owners)
            ]

    def _sweep_locked(self) -> None:
        cutoff = time.monotonic() - FINISHED_TTL_SECONDS
        stale = [key for key, job in self._jobs.items() if not job.active and job.finished_at < cutoff]
        for key in stale:
            del self._jobs[key]


# -- the current job, for reports from inside the generator -----------------

_current: contextvars.ContextVar[tuple[JobRegistry, JobProgress] | None] = contextvars.ContextVar(
    "job_progress_current", default=None
)


@contextmanager
def job_progress(
    registry: JobRegistry | None, kind: str, entity_key: str,
    stages: tuple[str, ...] | list[str], *, provider: str = "", rounds: int = 0,
) -> Iterator[JobProgress | None]:
    """Run the block as one job. An exception marks it failed with its text;
    a normal exit marks it done. `registry` of None is a service without a
    registry (a bare test), and the block runs unobserved. The job belongs to
    the account the block is billed to -- the owner of the material."""

    if registry is None:
        yield None
        return
    job = registry.start(
        kind, entity_key, stages, provider=provider, rounds=rounds, owner=current_account(),
    )
    token = _current.set((registry, job))
    try:
        yield job
    except BaseException as exc:
        registry.finish(job, error=str(exc) or exc.__class__.__name__)
        raise
    else:
        registry.finish(job)
    finally:
        _current.reset(token)


def current_job() -> JobProgress | None:
    pair = _current.get()
    return pair[1] if pair else None


def report_stage(stage: str, *, round: int | None = None) -> None:
    pair = _current.get()
    if pair is None:
        return
    registry, job = pair
    registry.advance(job, stage, round=round)


def report_prompt(kind: str, round: int = 0) -> None:
    """The hook `_log_prompt` calls: a prompt of `kind` means its stage began."""

    stage = PROMPT_KIND_STAGES.get(kind)
    if stage is None:
        return
    report_stage(stage, round=round if round > 0 else None)


def set_result(**values: Any) -> None:
    pair = _current.get()
    if pair is None:
        return
    _registry, job = pair
    job.result.update(values)


# -- decorator for the desks --------------------------------------------------

def job_tracked(
    kind: str,
    *,
    key: str | Callable[[dict[str, Any]], str],
    stages: tuple[str, ...] | Callable[[dict[str, Any]], tuple[str, ...]],
    rounds: str | Callable[[dict[str, Any]], int] | None = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Run a desk method as a job of `kind`, keyed by its `key` argument.

    Sits on the public entry points next to `usage_scoped`, and like it reads
    what it needs from the call itself: the material's key from the argument
    named `key` -- or from a function of the arguments, for material whose key
    is spelled from more than one of them (a digest, which is a week and an
    owner) -- the stages from a constant or from the arguments (an edit runs
    only the stages its flags ask for), the rounds likewise. The
    registry is the desk's `jobs`; a desk built without one runs unobserved.
    The provider is the generator's content provider, so the estimate is the
    one for the model actually writing.
    """

    import inspect
    from functools import wraps

    def decorate(method: Callable[..., Any]) -> Callable[..., Any]:
        signature = inspect.signature(method)

        @wraps(method)
        def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
            registry = getattr(self, "jobs", None)
            if registry is None:
                return method(self, *args, **kwargs)
            bound = signature.bind_partial(self, *args, **kwargs)
            bound.apply_defaults()
            arguments = dict(bound.arguments)
            names = stages(arguments) if callable(stages) else stages
            if rounds is None:
                count = 0
            elif callable(rounds):
                count = int(rounds(arguments))
            else:
                count = int(arguments.get(rounds) or 0)
            generator = getattr(self, "generator", None)
            provider = ""
            if generator is not None and hasattr(generator, "resolve_content_provider"):
                try:
                    provider = str(generator.resolve_content_provider())
                except Exception:  # pragma: no cover - the estimate degrades, the job runs
                    provider = ""
            entity_key = key(arguments) if callable(key) else str(arguments.get(key, ""))
            with job_progress(
                registry, kind, entity_key, names,
                provider=provider, rounds=count,
            ) as job:
                result = method(self, *args, **kwargs)
                if job is not None and isinstance(result, dict):
                    for name in ("draft_id", "week_key", "state"):
                        if name in result:
                            job.result[name] = result[name]
                return result

        return wrapper

    return decorate
