"""Command line of the discovery lab: record, replay, metrics, costs.

Run from the repository root (see the package docstring for why):

    python -m scripts.discovery_lab.run record --dry-run     # trial run of the skeleton, offline
    python -m scripts.discovery_lab.run replay --dry-run
    python -m scripts.discovery_lab.run metrics --dry-run
    python -m scripts.discovery_lab.run costs summary --by role

`--dry-run` is the fixture world: the `fixture` channel, the fixture model,
the fixture topics and labels, the fixed day `FIXTURE_DAY`, under
`<data root>/dry-run`. No keys, no network, no cost journal.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from scripts.discovery_lab import (
    DEFAULT_DATA_ROOT,
    DEFAULT_JOURNAL_NAME,
    DEFAULT_LABELS_DIR,
    DEFAULT_TOPICS_FILE,
    DRY_RUN_SUBDIR,
    FIXTURE_DAY,
    FIXTURE_LABELS_DIR,
    FIXTURE_TOPICS_FILE,
    ensure_repo_app,
)
from scripts.discovery_lab.contract import (
    CHANNELS,
    COST_UNITS,
    FORMULATIONS,
    ISSUE_TIMEZONE,
    load_topics,
    parse_day,
    read_jsonl,
    select_topics,
    validate_candidate_rows,
)
from scripts.discovery_lab.errors import LabConfigError, LabError

logger = logging.getLogger("discovery_lab")


# --- shared -----------------------------------------------------------------


def _env(args: argparse.Namespace):
    from scripts.discovery_lab.env import load_lab_env

    return load_lab_env(Path(args.env_file) if args.env_file else None)


def _data_root(args: argparse.Namespace, env: Any) -> Path:
    root = Path(args.data_root) if args.data_root else Path(env.value("DISCOVERY_LAB_DATA_ROOT") or DEFAULT_DATA_ROOT)
    return root / DRY_RUN_SUBDIR if getattr(args, "dry_run", False) else root


def _budget(args: argparse.Namespace, env: Any) -> float | None:
    raw = args.budget_rub if getattr(args, "budget_rub", None) is not None else env.value("DISCOVERY_LAB_BUDGET_RUB")
    if raw in (None, ""):
        return None
    try:
        return float(raw)
    except ValueError as exc:
        raise LabConfigError(f"budget {raw!r}: expected rubles as a number") from exc


def _topics_file(args: argparse.Namespace) -> Path:
    if args.topics:
        return Path(args.topics)
    return FIXTURE_TOPICS_FILE if args.dry_run else DEFAULT_TOPICS_FILE


def _days(values: Sequence[str] | None, start: str | None, end: str | None) -> list[str]:
    days = list(values or [])
    if start or end:
        if not (start and end):
            raise LabConfigError("--from and --to go together")
        first, last = parse_day(start), parse_day(end)
        days += [(first + timedelta(days=offset)).isoformat() for offset in range((last - first).days + 1)]
    for day in days:
        parse_day(day)
    return sorted(set(days))


def _today_in_moscow() -> str:
    return datetime.now(ISSUE_TIMEZONE).date().isoformat()


def _v1_options(args: argparse.Namespace) -> dict[str, Any]:
    channels = args.v1_channel or (["fixture"] if args.dry_run else None)
    options: dict[str, Any] = {"selection": args.v1_selection, "provider": args.v1_provider}
    if channels:
        options["channels"] = channels
    return options


# --- record -----------------------------------------------------------------


def cmd_record(args: argparse.Namespace) -> int:
    from scripts.discovery_lab.costs import CostJournal
    from scripts.discovery_lab.model_answers import FixtureModel, RecordingModelAnswers
    from scripts.discovery_lab.pipelines import Brief, get_pipeline
    from scripts.discovery_lab.record import Recorder
    from scripts.discovery_lab.replay import load_day_inputs
    from scripts.discovery_lab.retrieval import get_channel
    from scripts.discovery_lab.storage import LabStore

    env = _env(args)
    root = _data_root(args, env)
    day = args.day or (FIXTURE_DAY if args.dry_run else _today_in_moscow())
    parse_day(day)
    topics = load_topics(_topics_file(args))
    chosen = select_topics(topics, args.topic or ([topics[0].topic_id] if args.dry_run else None))
    channel_names = args.channel or (["fixture"] if args.dry_run else list(CHANNELS))
    if args.dry_run and any(name != "fixture" for name in channel_names):
        raise LabConfigError("--dry-run records the fixture channel only")
    with_models = args.with_models if args.with_models is not None else (["v1"] if args.dry_run else [])
    if with_models and not args.dry_run:
        raise LabConfigError(
            "live model clients belong to the search optimization stage (decision Р-Д9); "
            "only --dry-run records model answers now"
        )
    channels = [get_channel(name) for name in channel_names]
    store = LabStore(root)
    journal = None if args.dry_run else CostJournal(root / DEFAULT_JOURNAL_NAME, budget_rub=_budget(args, env))
    recorder = Recorder(
        store, env, journal=journal, role=args.role, experiment=args.experiment, pin_clock=args.dry_run
    )
    written = kept = 0
    for topic in chosen:
        for channel in channels:
            for ref in recorder.record_channel(day, topic, channel):
                written += ref.written
                kept += not ref.written
                print(f"{'wrote' if ref.written else 'kept '} {day}/{ref.path}")
        for name in with_models:
            # The pipeline runs once against the live recorder so that every model
            # answer it needs is asked now and stored for the replays.
            answers = RecordingModelAnswers(recorder, FixtureModel(), day=day, topic_id=topic.topic_id)
            inputs = load_day_inputs(store, day, topic.topic_id, model_answers=answers)
            options = _v1_options(args) if name == "v1" else {}
            get_pipeline(name, **options).run(inputs, Brief(topic=topic, day=day))
            for path, record in store.iter_records(day, topic.topic_id, channels=["model"]):
                print(f"model {day}/{path} ({record['request']['pipeline']}:{record['request']['task']})")
    print(f"records: {written} written, {kept} already present; errors: {len(recorder.errors)}; data root: {root}")
    for error in recorder.errors:
        print(f"  error: {error}")
    if args.dry_run:
        print("next: python -m scripts.discovery_lab.run replay --dry-run")
    return 1 if recorder.errors else 0


# --- replay -----------------------------------------------------------------


def cmd_replay(args: argparse.Namespace) -> int:
    from scripts.discovery_lab.pipelines import get_pipeline
    from scripts.discovery_lab.replay import run_replay
    from scripts.discovery_lab.storage import LabStore

    env = _env(args)
    store = LabStore(_data_root(args, env))
    topics = select_topics(load_topics(_topics_file(args)), args.topic)
    days = _days(args.day, args.date_from, args.date_to) or ([FIXTURE_DAY] if args.dry_run else store.recorded_days())
    if not days:
        raise LabConfigError(f"nothing recorded under {store.root}; record first")
    names = args.pipeline or ["v1"]
    pipelines = [get_pipeline(name, **(_v1_options(args) if name == "v1" else {})) for name in names]
    run_id = args.run_id or f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{'-'.join(names)}"
    summary = run_replay(
        store, pipelines, topics, days, run_id=run_id, formulation=args.formulation, strict_models=not args.lenient_models
    )
    print(f"run {run_id}: {summary.topic_days} topic-days, {summary.rows} candidate rows -> {summary.run_dir}")
    for missing in summary.missing:
        print(f"  not recorded: {missing}")
    for failure in summary.failed:
        print(f"  failed: {failure}")
    hint = " --dry-run" if args.dry_run else ""
    print(f"next: python -m scripts.discovery_lab.run metrics{hint} --run {run_id}")
    return 1 if summary.failed else 0


# --- metrics ----------------------------------------------------------------


def _latest_run(runs_dir: Path) -> Path:
    runs = sorted(path for path in runs_dir.glob("*") if (path / "candidates.jsonl").is_file()) if runs_dir.is_dir() else []
    if not runs:
        raise LabConfigError(f"no runs under {runs_dir}; run replay first")
    return runs[-1]


def cmd_metrics(args: argparse.Namespace) -> int:
    from scripts.discovery_lab import metrics

    env = _env(args)
    root = _data_root(args, env)
    sources: list[Path] = []
    for value in args.run or []:
        path = Path(value)
        sources.append(path if path.is_dir() else root / "runs" / value)
    sources += [Path(value) for value in args.candidates or []]
    if not sources:
        sources = [_latest_run(root / "runs")]
    rows: list[dict[str, Any]] = []
    traces: list[dict[str, Any]] = []
    shown: list[str] = []
    for source in sources:
        candidates = source / "candidates.jsonl" if source.is_dir() else source
        if not candidates.is_file():
            raise LabConfigError(f"no candidates file at {candidates}")
        rows += read_jsonl(candidates)
        trace_file = candidates.with_name("traces.jsonl")
        if trace_file.is_file():
            traces += read_jsonl(trace_file)
        shown.append(str(candidates))
    validate_candidate_rows(rows, source=", ".join(shown))
    labels_dir = Path(args.labels) if args.labels else (FIXTURE_LABELS_DIR if args.dry_run else DEFAULT_LABELS_DIR)
    labels = metrics.load_labels(labels_dir)
    topics = load_topics(_topics_file(args))
    weights = dict(metrics.DEFAULT_WEIGHTS)
    if args.weights:
        try:
            weights = {str(name): float(value) for name, value in json.loads(args.weights).items()}
        except (ValueError, AttributeError) as exc:
            raise LabConfigError(f"--weights: expected a JSON object of numbers ({exc})") from exc
    scores = metrics.compute_scores(rows, traces, labels, topics, k=args.k, gain_kind=args.gain, weights=weights)
    report = metrics.render_report(
        scores,
        labels,
        baseline=args.baseline,
        k=args.k,
        resamples=args.bootstrap,
        seed=args.seed,
        by_cluster=args.by_topic,
        weights=weights,
        sources=shown,
    )
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(report)
        print(f"report -> {out}")
    else:
        sys.stdout.write(report)
    return 0


# --- costs ------------------------------------------------------------------


def _journal(args: argparse.Namespace):
    from scripts.discovery_lab.costs import CostJournal

    env = _env(args)
    path = Path(args.journal) if args.journal else _data_root(args, env) / DEFAULT_JOURNAL_NAME
    return CostJournal(path, budget_rub=_budget(args, env))


def cmd_costs(args: argparse.Namespace) -> int:
    from scripts.discovery_lab.costs import render_summary

    journal = _journal(args)
    if args.costs_command == "add":
        row: dict[str, Any] = {
            "role": args.role,
            "experiment": args.experiment,
            "provider": args.provider,
            "model": args.model,
            "unit": args.unit,
            "quantity": args.quantity,
            "rub": args.rub,
            "note": args.note or "",
        }
        if args.ts:
            row["ts"] = args.ts
        entry = journal.append(row)
        print(f"added to {journal.path}: {entry['provider']}/{entry['model']} {entry['rub']} RUB")
        return 0
    status = journal.status()
    if args.costs_command == "check":
        sys.stdout.write(render_summary([], [], status).splitlines()[0] + "\n")
        return 3 if status.stopped else 0
    by = [name.strip() for name in args.by.split(",") if name.strip()]
    sys.stdout.write(render_summary(journal.rows(), by, status))
    return 0


# --- parser -----------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.discovery_lab.run", description=__doc__.split("\n\n")[0])
    parser.add_argument("--data-root", help=f"data root (default: DISCOVERY_LAB_DATA_ROOT or {DEFAULT_DATA_ROOT})")
    parser.add_argument("--env-file", help="lab environment file (default: .env.lab in the repository root)")
    parser.add_argument("-v", "--verbose", action="store_true")
    commands = parser.add_subparsers(dest="command", required=True)

    record = commands.add_parser("record", help="record channels (and model answers) for topic-days")
    record.add_argument("--dry-run", action="store_true", help="offline: fixture channel, fixture model, one topic")
    record.add_argument("--day", help="issue day YYYY-MM-DD (default: today in Moscow; dry run: the fixture day)")
    record.add_argument("--topics", help="topics.json (default: scripts/discovery_lab/topics.json)")
    record.add_argument("--topic", action="append", help="topic_id to record (repeatable; default: all, dry run: first)")
    record.add_argument("--channel", action="append", help="channel to record (repeatable; default: all contract channels)")
    record.add_argument("--with-models", action="append", help="pipeline whose model answers to record (dry run: v1)")
    record.add_argument("--role", default="10", help="role number for the cost journal")
    record.add_argument("--experiment", default="record", help="experiment id for the cost journal")
    record.add_argument("--budget-rub", type=float, help="stage budget (default: DISCOVERY_LAB_BUDGET_RUB)")
    _add_v1_options(record)
    record.set_defaults(handler=cmd_record)

    replay = commands.add_parser("replay", help="run pipelines on recorded topic-days")
    replay.add_argument("--dry-run", action="store_true", help="replay the dry-run recordings of the fixture day")
    replay.add_argument("--pipeline", action="append", help="pipeline name (repeatable; default: v1)")
    replay.add_argument("--day", action="append", help="day YYYY-MM-DD (repeatable; default: every recorded day)")
    replay.add_argument("--from", dest="date_from", help="first day of a range")
    replay.add_argument("--to", dest="date_to", help="last day of a range")
    replay.add_argument("--topics", help="topics.json")
    replay.add_argument("--topic", action="append", help="topic_id (repeatable; default: all)")
    replay.add_argument("--formulation", choices=FORMULATIONS, default="normal")
    replay.add_argument("--run-id", help="name of the run directory (default: UTC stamp + pipelines)")
    replay.add_argument(
        "--lenient-models", action="store_true", help="a missing recorded answer reads as no answer instead of failing"
    )
    _add_v1_options(replay)
    replay.set_defaults(handler=cmd_replay)

    measure = commands.add_parser("metrics", help="metrics table (Markdown) of one or more runs")
    measure.add_argument("--dry-run", action="store_true", help="fixture labels and topics, latest dry-run run")
    measure.add_argument("--run", action="append", help="run id or run directory (repeatable; default: the latest)")
    measure.add_argument("--candidates", action="append", help="candidates.jsonl file (repeatable)")
    measure.add_argument("--labels", help="labels directory <topic_id>/<day>.json (default: tests/discovery/golden)")
    measure.add_argument("--topics", help="topics.json")
    measure.add_argument("--baseline", default="v1", help="pipeline the others are compared with")
    measure.add_argument("--k", type=int, default=10, help="issue size the @k metrics use")
    measure.add_argument("--gain", choices=("exp", "linear"), default="exp", help="nDCG gain: 2^rel-1 or rel")
    measure.add_argument("--bootstrap", type=int, default=2000, help="bootstrap resamples (0: no intervals)")
    measure.add_argument("--seed", type=int, default=0)
    measure.add_argument("--by-topic", action="store_true", help="resample topics (with all their days), not topic-days")
    measure.add_argument("--weights", help='weights of Q as JSON, e.g. {"ndcg": 0.35, ...}')
    measure.add_argument("--out", help="write the report to this file instead of stdout")
    measure.set_defaults(handler=cmd_metrics)

    costs = commands.add_parser("costs", help="cost journal: summary, add, check")
    costs.add_argument("--journal", help="journal file (default: <data root>/costs.jsonl)")
    costs.add_argument("--budget-rub", type=float, help="stage budget (default: DISCOVERY_LAB_BUDGET_RUB)")
    cost_commands = costs.add_subparsers(dest="costs_command", required=True)
    summary = cost_commands.add_parser("summary", help="totals by role, experiment, provider, model, unit or day")
    summary.add_argument("--by", default="role", help="comma-separated grouping (default: role)")
    add = cost_commands.add_parser("add", help="append one line (a call made outside the recorder, a bill)")
    add.add_argument("--role", required=True)
    add.add_argument("--experiment", required=True)
    add.add_argument("--provider", required=True)
    add.add_argument("--model", default="")
    add.add_argument("--unit", required=True, choices=COST_UNITS)
    add.add_argument("--quantity", required=True, type=float)
    add.add_argument("--rub", required=True, type=float)
    add.add_argument("--note", default="")
    add.add_argument("--ts", help="ISO 8601 moment (default: now)")
    cost_commands.add_parser("check", help="exit 3 when paid calls are stopped (no budget, or 80 % spent)")
    costs.set_defaults(handler=cmd_costs, dry_run=False)
    return parser


def _add_v1_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--v1-selection", choices=("recorded_llm", "keywords"), default="recorded_llm")
    parser.add_argument("--v1-provider", choices=("deepseek", "gigachat"), default="deepseek")
    parser.add_argument("--v1-channel", action="append", help="channels v1 reads (default: rss_v1, gnews; dry run: fixture)")


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(errors="backslashreplace")
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    try:
        ensure_repo_app()
        return int(args.handler(args))
    except LabError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
