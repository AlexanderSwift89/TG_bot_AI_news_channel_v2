"""Replay: recorded topic-days -> candidates of each pipeline, without the network.

`load_day_inputs` turns the stored exchanges of one topic-day into the
`DayInputs` every pipeline receives; `run_replay` runs pipelines over topics and
days and writes one run directory:

    <root>/runs/<run_id>/candidates.jsonl   contract rows (+ `selected`)
    <root>/runs/<run_id>/traces.jsonl       one line per pipeline x topic-day
    <root>/runs/<run_id>/manifest.json      what ran, on what, with which code

The same records always give the same `candidates.jsonl` and `traces.jsonl`
(nothing in them depends on when the replay runs); the manifest records when.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import ParseError

from scripts.discovery_lab import LAB_VERSION, REPO_ROOT
from scripts.discovery_lab.contract import (
    EXCHANGE_DIR,
    MODEL_DIR,
    Topic,
    iso_utc,
    parse_iso_utc,
    validate_candidate_rows,
    write_json,
    write_jsonl,
)
from scripts.discovery_lab.errors import LabConfigError, LabError
from scripts.discovery_lab.model_answers import ModelAnswers, RecordedModelAnswers
from scripts.discovery_lab.pipelines import Brief, DayInputs, Pipeline, RecordInfo, candidate_rows
from scripts.discovery_lab.retrieval import Document, get_channel
from scripts.discovery_lab.storage import LabStore


def load_day_inputs(
    store: LabStore,
    day: str,
    topic_id: str,
    *,
    model_answers: ModelAnswers | None = None,
    strict_models: bool = True,
) -> DayInputs:
    documents: list[Document] = []
    records: list[RecordInfo] = []
    failures: list[str] = []
    model_records = []
    exchanges = []
    for path, record in store.iter_records(day, topic_id):
        channel = str(record.get("channel"))
        if channel == MODEL_DIR:
            model_records.append((path, record))
            continue
        if channel == EXCHANGE_DIR:
            # What a run of v2 asked of the outside: no document of a channel,
            # the transports of `pipelines/v2.py` answer from it (`exchanges.py`).
            exchanges.append((path, record))
            continue
        cost = record.get("cost") or {}
        records.append(
            RecordInfo(
                path=path,
                channel=channel,
                status=(record.get("response") or {}).get("status"),
                error=record.get("error"),
                started_at=parse_iso_utc(record.get("started_at")),
                elapsed_ms=record.get("elapsed_ms"),
                cost_rub=float(cost.get("rub") or 0.0),
                cost_category=str(cost.get("category") or "other"),
                url=str((record.get("request") or {}).get("url") or ""),
            )
        )
        if record.get("error"):
            failures.append(f"{path}: {record['error']}")
            continue
        try:
            documents.extend(get_channel(channel).parse(record, path))
        except LabError:
            raise
        except (ValueError, KeyError, ParseError) as exc:
            # Production skips a feed it cannot read and goes on; so does the replay,
            # and the trace says which exchange it skipped.
            failures.append(f"{path}: unreadable response ({type(exc).__name__}: {exc})")
    starts = [record.started_at for record in records if record.started_at is not None]
    return DayInputs(
        day=day,
        topic_id=topic_id,
        documents=documents,
        records=records,
        model_answers=model_answers or RecordedModelAnswers(model_records, strict=strict_models),
        as_of=min(starts) if starts else None,
        failures=failures,
        exchanges=exchanges,
    )


@dataclass
class ReplaySummary:
    run_dir: Path
    topic_days: int = 0
    rows: int = 0
    failed: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def _git_commit() -> str:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return completed.stdout.strip() or "unknown"


def run_replay(
    store: LabStore,
    pipelines: Sequence[Pipeline],
    topics: Sequence[Topic],
    days: Sequence[str],
    *,
    run_id: str,
    formulation: str = "normal",
    strict_models: bool = True,
) -> ReplaySummary:
    run_dir = store.run_dir(run_id)
    if run_dir.exists() and any(run_dir.iterdir()):
        raise LabConfigError(f"run {run_id!r} already exists at {run_dir}; choose another --run-id")
    summary = ReplaySummary(run_dir=run_dir)
    rows: list[dict[str, Any]] = []
    traces: list[dict[str, Any]] = []
    for day in days:
        for topic in topics:
            if not store.recorded_topics(day) or topic.topic_id not in store.recorded_topics(day):
                summary.missing.append(f"{day}/{topic.topic_id}")
                continue
            inputs = load_day_inputs(store, day, topic.topic_id, strict_models=strict_models)
            brief = Brief(topic=topic, day=day, formulation=formulation)
            summary.topic_days += 1
            for pipeline in pipelines:
                trace_line: dict[str, Any] = {"pipeline": pipeline.name, "topic_id": topic.topic_id, "day": day}
                try:
                    result = pipeline.run(inputs, brief)
                except LabError as exc:
                    # A refusal (a missing recorded answer, an invalid rubric) fails this
                    # topic-day of this pipeline, visibly, and the run goes on.
                    summary.failed.append(f"{pipeline.name} {day}/{topic.topic_id}: {exc}")
                    traces.append({**trace_line, "failed": True, "error": str(exc), "cost": {}, "latency_ms": None, "trace": {}})
                    continue
                # Recorded under what it was: v1 of an owner with their own feeds is v1.5.
                label = result.label or pipeline.name
                produced = candidate_rows(result, pipeline=label, topic_id=topic.topic_id, day=day)
                rows.extend(produced)
                traces.append(
                    {
                        **trace_line,
                        "pipeline": label,
                        "failed": result.failed,
                        "error": result.error,
                        "cost": result.cost,
                        "latency_ms": result.latency_ms,
                        "trace": result.trace,
                    }
                )
    validate_candidate_rows(rows, source=f"run {run_id}")
    write_jsonl(run_dir / "candidates.jsonl", rows)
    write_jsonl(run_dir / "traces.jsonl", traces)
    write_json(
        run_dir / "manifest.json",
        {
            "run_id": run_id,
            "created_at": iso_utc(datetime.now(UTC)),
            "lab_version": LAB_VERSION,
            "git_commit": _git_commit(),
            "data_root": str(store.root),
            "pipelines": [
                {"name": pipeline.name, "options": getattr(pipeline, "options", dict)()} for pipeline in pipelines
            ],
            "topics": [topic.topic_id for topic in topics],
            "days": list(days),
            "formulation": formulation,
            "strict_models": strict_models,
            "topic_days": summary.topic_days,
            "rows": len(rows),
            "failed": summary.failed,
            "missing": summary.missing,
        },
    )
    summary.rows = len(rows)
    return summary
