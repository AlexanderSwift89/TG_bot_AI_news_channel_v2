"""Metrics of brief §6.4 per topic-day, bootstrap intervals, paired comparison.

Inputs are files only: a run's `candidates.jsonl` and `traces.jsonl`, the
golden labels (`<labels>/<topic_id>/<day>.json`) and `topics.json` (category,
freshness window, Russian share). Nothing here imports the product or the
network, so the comparison table is reproducible from the files alone.

Decisions this module takes until role 9's protocol says otherwise (each is a
parameter or one function, and `docs/discovery/10-lab.md` lists them):

* the issue is the rows with `selected` true (absent: `rank <= k`), at most k;
* an unlabelled selected item counts as relevance 0 and is reported in
  `judged`, so a low label coverage is visible rather than flattering;
* several labels of one URL: humans over the LLM judge; the lowest relevance,
  "not fresh" over "fresh", the most severe policy flag of anyone;
* nDCG gain is 2^rel - 1 (rel 0/1/2 -> 0/1/3), the ideal is the best k labels
  of the topic-day pool; undefined when the pool has nothing relevant;
* event recall counts a key story (one with a label 2 somewhere in the pool)
  as covered by a selected item of that story with relevance >= 1;
* a pipeline that produced nothing on a topic-day scores 0, not "missing";
* Q needs nDCG and event recall; a topic-day where either is undefined (no
  relevant or no key material in the pool) is left out of Q.
"""

from __future__ import annotations

import math
import random
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from statistics import fmean
from typing import Any

from scripts.discovery_lab.contract import (
    ITEMS_PER_POST,
    Topic,
    issue_moment,
    parse_iso_utc,
    read_json,
    validate_labels_doc,
)
from scripts.discovery_lab.errors import ContractError

TEXT_MIN_CHARS = 500
THIN_DAY_RELEVANT = 5
# Brief §6.5, proposal awaiting decision Р-Д3. Duplicates enter as (1 - dups/10).
DEFAULT_WEIGHTS: dict[str, float] = {
    "ndcg": 0.35,
    "event_recall": 0.25,
    "fresh": 0.15,
    "duplicates": 0.15,
    "text": 0.10,
}
_POLICY_SEVERITY = {"none": 0, "label": 1, "forbidden": 2}


@dataclass(frozen=True)
class MetricSpec:
    key: str
    title: str
    higher_is_better: bool
    total: bool = False  # shown as a sum over topic-days, not a mean


# Order of the columns of the summary table.
METRICS: tuple[MetricSpec, ...] = (
    MetricSpec("judged", "judged", True),
    MetricSpec("precision", "P@k", True),
    MetricSpec("ndcg", "nDCG@k", True),
    MetricSpec("event_recall", "ER@k", True),
    MetricSpec("fresh", "fresh", True),
    MetricSpec("duplicates", "dups", False),
    MetricSpec("text", "text>=500", True),
    MetricSpec("domains", "domains", True),
    MetricSpec("thin_day", "thin", False),
    MetricSpec("quota_deviation", "quota dev", False),
    MetricSpec("policy_violations", "policy", False, total=True),
    MetricSpec("q", "Q", True),
    MetricSpec("cost_rub", "RUB/issue", False),
    MetricSpec("failed", "failed", False),
)
METRIC_KEYS = tuple(spec.key for spec in METRICS)
_BY_KEY = {spec.key: spec for spec in METRICS}
CATEGORY_METRICS: tuple[str, ...] = ("precision", "ndcg", "event_recall", "fresh", "q")
PAIRED_METRICS: tuple[str, ...] = (
    "precision",
    "ndcg",
    "event_recall",
    "fresh",
    "duplicates",
    "text",
    "domains",
    "q",
    "cost_rub",
)


# --- labels -----------------------------------------------------------------


@dataclass(frozen=True)
class Judgement:
    relevance: int
    story_id: str | None
    fresh: bool | None
    source_quality: int | None
    policy_flag: str
    lang: str | None
    labelers: tuple[str, ...]


@dataclass(frozen=True)
class LabelSet:
    topic_id: str
    day: str
    protocol_version: str
    judgements: Mapping[str, Judgement]

    @property
    def key_stories(self) -> frozenset[str]:
        return frozenset(j.story_id for j in self.judgements.values() if j.relevance == 2 and j.story_id)

    @property
    def relevant_count(self) -> int:
        return sum(1 for j in self.judgements.values() if j.relevance >= 1)


def resolve_judgements(items: Iterable[Mapping[str, Any]]) -> dict[str, Judgement]:
    """One judgement per canonical URL from every label it got."""
    by_url: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for item in items:
        by_url[str(item["canonical_url"])].append(item)
    resolved: dict[str, Judgement] = {}
    for url, labels in by_url.items():
        humans = [label for label in labels if str(label["labeler"]).startswith("human:")]
        group = humans or labels
        fresh_values = [label["fresh"] for label in group if label.get("fresh") is not None]
        qualities = [label["source_quality"] for label in group if label.get("source_quality") is not None]
        resolved[url] = Judgement(
            relevance=min(int(label["relevance"]) for label in group),
            story_id=next((label["story_id"] for label in group if label.get("story_id")), None),
            fresh=None if not fresh_values else all(fresh_values),
            source_quality=min(qualities) if qualities else None,
            policy_flag=max((str(label["policy_flag"]) for label in labels), key=_POLICY_SEVERITY.__getitem__),
            lang=group[0].get("lang"),
            labelers=tuple(sorted({str(label["labeler"]) for label in labels})),
        )
    return resolved


def load_labels(labels_dir: Path) -> dict[tuple[str, str], LabelSet]:
    """Every `<topic_id>/<day>.json` under `labels_dir`, validated."""
    labels: dict[tuple[str, str], LabelSet] = {}
    root = Path(labels_dir)
    if not root.is_dir():
        return labels
    problems: list[str] = []
    for path in sorted(root.glob("*/*.json")):
        doc = read_json(path)
        found = validate_labels_doc(doc)
        if not found and (doc["topic_id"] != path.parent.name or doc["day"] != path.stem):
            found = [f"topic_id/day {doc['topic_id']}/{doc['day']} do not match the path"]
        if found:
            problems.extend(f"{path.relative_to(root).as_posix()}: {problem}" for problem in found)
            continue
        labels[(doc["topic_id"], doc["day"])] = LabelSet(
            topic_id=doc["topic_id"],
            day=doc["day"],
            protocol_version=doc["protocol_version"],
            judgements=resolve_judgements(doc["items"]),
        )
    if problems:
        raise ContractError(str(root), problems)
    return labels


# --- one topic-day ----------------------------------------------------------


def gain(relevance: int, kind: str = "exp") -> float:
    if kind == "exp":
        return float(2**relevance - 1)
    if kind == "linear":
        return float(relevance)
    raise ContractError("gain", [f"expected exp|linear, got {kind!r}"])


def dcg(relevances: Sequence[int], kind: str = "exp") -> float:
    return sum(gain(rel, kind) / math.log2(position + 1) for position, rel in enumerate(relevances, start=1))


def selected_rows(rows: Sequence[Mapping[str, Any]], k: int = ITEMS_PER_POST) -> list[Mapping[str, Any]]:
    ordered = sorted(rows, key=lambda row: int(row["rank"]))
    return [row for row in ordered if row.get("selected", int(row["rank"]) <= k)][:k]


def _in_window(published_at: object, issue_at: datetime, window_hours: int) -> bool:
    moment = parse_iso_utc(published_at)
    return moment is not None and issue_at - timedelta(hours=window_hours) <= moment <= issue_at


def score_topic_day(
    rows: Sequence[Mapping[str, Any]],
    labels: LabelSet | None,
    *,
    issue_at: datetime,
    window_hours: int,
    ru_ratio: float,
    k: int = ITEMS_PER_POST,
    gain_kind: str = "exp",
    weights: Mapping[str, float] = DEFAULT_WEIGHTS,
) -> dict[str, float | None]:
    """The §6.4 metrics of one pipeline on one topic-day (`rows`: all its ranks)."""
    chosen = selected_rows(rows, k)
    n = len(chosen)
    judgements = labels.judgements if labels is not None else {}
    judged = [judgements.get(str(row["canonical_url"])) for row in chosen]
    rels = [j.relevance if j is not None else 0 for j in judged]
    values: dict[str, float | None] = dict.fromkeys(METRIC_KEYS)

    values["judged"] = (sum(1 for j in judged if j is not None) / n) if n else None
    fresh = [
        (j.fresh if j is not None and j.fresh is not None else _in_window(row.get("published_at"), issue_at, window_hours))
        for row, j in zip(chosen, judged, strict=True)
    ]
    values["fresh"] = (sum(fresh) / n) if n else 0.0
    values["text"] = (sum(1 for row in chosen if (row.get("text_chars") or 0) >= TEXT_MIN_CHARS) / n) if n else 0.0
    values["domains"] = float(len({row.get("source_domain") for row in chosen}))
    if n:
        langs = [j.lang if j is not None and j.lang else row.get("lang") for row, j in zip(chosen, judged, strict=True)]
        values["quota_deviation"] = float(abs(sum(1 for lang in langs if lang == "ru") - round(n * ru_ratio)))

    if labels is not None:
        values["precision"] = (sum(1 for rel in rels if rel >= 1) / n) if n else 0.0
        ideal = sorted((j.relevance for j in judgements.values()), reverse=True)[:k]
        ideal_dcg = dcg(ideal, gain_kind)
        values["ndcg"] = (dcg(rels, gain_kind) / ideal_dcg) if ideal_dcg > 0 else None
        key_stories = labels.key_stories
        if key_stories:
            covered = {j.story_id for j in judged if j is not None and j.relevance >= 1 and j.story_id in key_stories}
            values["event_recall"] = len(covered) / len(key_stories)
        stories = Counter(j.story_id for j in judged if j is not None and j.story_id)
        values["duplicates"] = float(sum(count - 1 for count in stories.values()))
        own_relevant = sum(
            1
            for row in rows
            if (judgement := judgements.get(str(row["canonical_url"]))) is not None and judgement.relevance >= 1
        )
        values["thin_day"] = 1.0 if own_relevant < THIN_DAY_RELEVANT else 0.0
        values["policy_violations"] = float(sum(1 for j in judged if j is not None and j.policy_flag == "forbidden"))
        q = quality_q(values, weights)
        # An empty issue would still collect the "no duplicates" share of Q.
        values["q"] = 0.0 if q is not None and n == 0 else q
    return values


def quality_q(values: Mapping[str, float | None], weights: Mapping[str, float] = DEFAULT_WEIGHTS) -> float | None:
    """Brief §6.5: weighted quality; None when nDCG or event recall is undefined."""
    components = {
        "ndcg": values.get("ndcg"),
        "event_recall": values.get("event_recall"),
        "fresh": values.get("fresh"),
        "duplicates": None if values.get("duplicates") is None else 1.0 - min(float(values["duplicates"] or 0.0), 10.0) / 10.0,
        "text": values.get("text"),
    }
    if any(components[name] is None for name in weights):
        return None
    return sum(weights[name] * float(components[name] or 0.0) for name in weights)


# --- a run ------------------------------------------------------------------


@dataclass(frozen=True)
class TopicDayScore:
    pipeline: str
    topic_id: str
    day: str
    category: str
    values: Mapping[str, float | None]
    latency_ms: int | None = None


def compute_scores(
    rows: Sequence[Mapping[str, Any]],
    traces: Sequence[Mapping[str, Any]],
    labels: Mapping[tuple[str, str], LabelSet],
    topics: Sequence[Topic],
    *,
    k: int = ITEMS_PER_POST,
    gain_kind: str = "exp",
    weights: Mapping[str, float] = DEFAULT_WEIGHTS,
) -> list[TopicDayScore]:
    """One score per pipeline x topic-day that ran (a trace line) or produced rows."""
    by_topic = {topic.topic_id: topic for topic in topics}
    grouped: dict[tuple[str, str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[(str(row["pipeline"]), str(row["topic_id"]), str(row["day"]))].append(row)
    trace_by_key = {(str(t["pipeline"]), str(t["topic_id"]), str(t["day"])): t for t in traces}
    unknown = sorted({key[1] for key in set(grouped) | set(trace_by_key) if key[1] not in by_topic})
    if unknown:
        raise ContractError("topics", [f"candidates name topics missing from topics.json: {', '.join(unknown)}"])
    scores: list[TopicDayScore] = []
    for key in sorted(set(grouped) | set(trace_by_key)):
        pipeline, topic_id, day = key
        topic = by_topic[topic_id]
        values = dict(
            score_topic_day(
                grouped.get(key, []),
                labels.get((topic_id, day)),
                issue_at=issue_moment(day),
                window_hours=topic.window_hours,
                ru_ratio=topic.ru_ratio,
                k=k,
                gain_kind=gain_kind,
                weights=weights,
            )
        )
        trace = trace_by_key.get(key) or {}
        cost = trace.get("cost") or {}
        values["cost_rub"] = float(cost["total"]) if "total" in cost else None
        values["failed"] = 1.0 if trace.get("failed") else (0.0 if trace else None)
        scores.append(TopicDayScore(pipeline, topic_id, day, topic.category, values, trace.get("latency_ms")))
    return scores


# --- statistics -------------------------------------------------------------


@dataclass(frozen=True)
class Interval:
    mean: float
    low: float
    high: float
    n: int

    @property
    def excludes_zero(self) -> bool:
        return self.low > 0 or self.high < 0


def percentile(sorted_values: Sequence[float], q: float) -> float:
    """Linear interpolation between closest ranks (numpy's default)."""
    if not sorted_values:
        raise ValueError("percentile of nothing")
    position = q * (len(sorted_values) - 1)
    lower = math.floor(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    return sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * (position - lower)


def bootstrap_mean(
    values: Sequence[tuple[str, float]],
    *,
    resamples: int = 2000,
    seed: int = 0,
    alpha: float = 0.05,
    by_cluster: bool = False,
) -> Interval | None:
    """Mean with a percentile bootstrap interval.

    `values` are `(cluster, value)`; the unit resampled is the value (a
    topic-day) or, with `by_cluster`, the cluster (a topic with all its days),
    which is the honest choice when days of one topic are alike.
    """
    if not values:
        return None
    points = [value for _, value in values]
    mean = fmean(points)
    if len(points) == 1 or resamples <= 0:
        return Interval(mean, mean, mean, len(points))
    rng = random.Random(seed)
    stats: list[float] = []
    if by_cluster:
        clusters: dict[str, list[float]] = defaultdict(list)
        for cluster, value in values:
            clusters[cluster].append(value)
        keys = sorted(clusters)
        for _ in range(resamples):
            pooled = [value for key in rng.choices(keys, k=len(keys)) for value in clusters[key]]
            stats.append(fmean(pooled))
    else:
        for _ in range(resamples):
            stats.append(fmean(rng.choices(points, k=len(points))))
    stats.sort()
    return Interval(mean, percentile(stats, alpha / 2), percentile(stats, 1 - alpha / 2), len(points))


def metric_values(scores: Iterable[TopicDayScore], metric: str) -> list[tuple[str, float]]:
    return [(score.topic_id, float(score.values[metric])) for score in scores if score.values.get(metric) is not None]


def paired_difference(
    scores: Sequence[TopicDayScore],
    candidate: str,
    baseline: str,
    metric: str,
    **bootstrap: Any,
) -> Interval | None:
    """Mean of candidate - baseline over the topic-days where both are defined."""
    a = {(s.topic_id, s.day): s.values.get(metric) for s in scores if s.pipeline == candidate}
    b = {(s.topic_id, s.day): s.values.get(metric) for s in scores if s.pipeline == baseline}
    diffs: list[tuple[str, float]] = []
    for key in sorted(set(a) & set(b)):
        left, right = a[key], b[key]
        if left is not None and right is not None:
            diffs.append((key[0], float(left) - float(right)))
    return bootstrap_mean(diffs, **bootstrap)


# --- report -----------------------------------------------------------------


def _fmt(interval: Interval | None, *, total: bool = False) -> str:
    if interval is None:
        return "-"
    if total:
        return f"{interval.mean * interval.n:g}"
    if interval.low == interval.high:
        return f"{interval.mean:.2f}"
    return f"{interval.mean:.2f} [{interval.low:.2f}; {interval.high:.2f}]"


def _latency(scores: Sequence[TopicDayScore]) -> str:
    values = sorted(float(score.latency_ms) for score in scores if score.latency_ms is not None)
    if not values:
        return "-"
    return f"{percentile(values, 0.5) / 1000:.1f} / {percentile(values, 0.95) / 1000:.1f}"


def render_report(
    scores: Sequence[TopicDayScore],
    labels: Mapping[tuple[str, str], LabelSet],
    *,
    baseline: str | None = "v1",
    k: int = ITEMS_PER_POST,
    resamples: int = 2000,
    seed: int = 0,
    by_cluster: bool = False,
    weights: Mapping[str, float] = DEFAULT_WEIGHTS,
    sources: Sequence[str] = (),
) -> str:
    pipelines = sorted({score.pipeline for score in scores}, key=lambda name: (name != baseline, name))
    boot: dict[str, Any] = {"resamples": resamples, "seed": seed, "by_cluster": by_cluster}

    def title(key: str) -> str:
        return _BY_KEY[key].title.replace("@k", f"@{k}")

    topic_days = sorted({(score.topic_id, score.day) for score in scores})
    labelled = [key for key in topic_days if key in labels]
    thin_pool = [labels[key].relevant_count < THIN_DAY_RELEVANT for key in labelled]
    versions = sorted({labels[key].protocol_version for key in labelled})

    lines = ["# Discovery lab: candidate metrics", ""]
    if sources:
        lines.append("Candidates: " + ", ".join(f"`{source}`" for source in sources))
    lines.append(
        f"Topic-days: {len(topic_days)} (labelled: {len(labelled)}; protocol: {', '.join(versions) or '-'}); "
        f"k = {k}; bootstrap: {resamples} resamples by {'topic' if by_cluster else 'topic-day'}, seed {seed}, 95% CI."
    )
    if labelled:
        lines.append(
            f"Pool thin days (< {THIN_DAY_RELEVANT} relevant labelled items): {sum(thin_pool)} of {len(labelled)}."
        )
    lines.append("Q = " + " + ".join(f"{weight:g}*{name}" for name, weight in weights.items()) + " (duplicates as 1 - dups/10).")
    lines += ["", "## Summary (mean [95% CI] over topic-days)", ""]
    header = ["pipeline", "n", *[title(spec.key) for spec in METRICS], "latency p50/p95, s"]
    lines.append("| " + " | ".join(header) + " |")
    lines.append("|" + "---|" * len(header))
    for pipeline in pipelines:
        own = [score for score in scores if score.pipeline == pipeline]
        cells = [pipeline, str(len(own))]
        for spec in METRICS:
            cells.append(_fmt(bootstrap_mean(metric_values(own, spec.key), **boot), total=spec.total))
        cells.append(_latency(own))
        lines.append("| " + " | ".join(cells) + " |")

    categories = sorted({score.category for score in scores})
    lines += ["", "## By topic category", ""]
    header = ["category", "pipeline", "n", *[title(key) for key in CATEGORY_METRICS]]
    lines.append("| " + " | ".join(header) + " |")
    lines.append("|" + "---|" * len(header))
    for category in categories:
        for pipeline in pipelines:
            own = [score for score in scores if score.pipeline == pipeline and score.category == category]
            if not own:
                continue
            cells = [category, pipeline, str(len(own))]
            cells += [_fmt(bootstrap_mean(metric_values(own, key), **boot)) for key in CATEGORY_METRICS]
            lines.append("| " + " | ".join(cells) + " |")

    others = [pipeline for pipeline in pipelines if pipeline != baseline]
    if baseline in pipelines and others:
        for candidate in others:
            lines += ["", f"## Paired: {candidate} - {baseline}", ""]
            lines.append("| metric | difference [95% CI] | n | CI excludes 0 | better |")
            lines.append("|---|---|---|---|---|")
            for key in PAIRED_METRICS:
                interval = paired_difference(scores, candidate, baseline, key, **boot)
                if interval is None:
                    lines.append(f"| {title(key)} | - | 0 | - | - |")
                    continue
                spec = _BY_KEY[key]
                better = "-"
                if interval.excludes_zero:
                    better = candidate if (interval.mean > 0) == spec.higher_is_better else baseline
                lines.append(
                    f"| {title(key)} | {interval.mean:+.3f} [{interval.low:+.3f}; {interval.high:+.3f}] | {interval.n} | "
                    f"{'yes' if interval.excludes_zero else 'no'} | {better} |"
                )
    return "\n".join(lines) + "\n"
