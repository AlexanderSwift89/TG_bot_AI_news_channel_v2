"""Metrics of brief §6.4 on hand-made topic-days whose answers are computed by hand."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from scripts.discovery_lab.errors import ContractError
from scripts.discovery_lab.metrics import (
    LabelSet,
    TopicDayScore,
    bootstrap_mean,
    compute_scores,
    load_labels,
    paired_difference,
    quality_q,
    render_report,
    resolve_judgements,
    score_topic_day,
)

ISSUE = datetime(2026, 10, 5, 6, 0, tzinfo=UTC)  # 09:00 Moscow


def label(url: str, relevance: int, story: str | None = None, **overrides: object) -> dict[str, object]:
    item: dict[str, object] = {
        "canonical_url": url,
        "title": url,
        "relevance": relevance,
        "story_id": story,
        "fresh": True,
        "source_quality": 2,
        "policy_flag": "none",
        "lang": "ru",
        "labeler": "human:a",
        "comment": "",
    }
    item.update(overrides)
    return item


def row(rank: int, url: str, **overrides: object) -> dict[str, object]:
    item: dict[str, object] = {
        "topic_id": "t1",
        "day": "2026-10-05",
        "pipeline": "p",
        "rank": rank,
        "url": url,
        "canonical_url": url,
        "title": url,
        "lang": "ru",
        "published_at": "2026-10-05T01:00:00Z",
        "source_domain": urlsplit(url).hostname,
        "channel": "fixture",
        "score": None,
        "story_id": None,
        "text_chars": 1000,
    }
    item.update(overrides)
    return item


def labelset(items: list[dict[str, object]]) -> LabelSet:
    return LabelSet("t1", "2026-10-05", "v0", resolve_judgements(items))


def score(rows: list[dict[str, object]], labels: LabelSet | None, **kwargs: object) -> dict[str, float | None]:
    return score_topic_day(rows, labels, issue_at=ISSUE, window_hours=48, ru_ratio=0.7, **kwargs)


A, B, C, D, E = (f"https://{name}.example/{name}" for name in "abcde")


def test_precision_and_ndcg_by_hand() -> None:
    labels = labelset([label(A, 2, "s1"), label(B, 2, "s2"), label(C, 1, "s3"), label(D, 0)])
    values = score([row(1, A), row(2, D), row(3, C)], labels)

    assert values["precision"] == pytest.approx(2 / 3)
    # gains 2^rel - 1: DCG = 3/log2(2) + 0 + 1/log2(4); ideal over the pool [2, 2, 1, 0].
    dcg = 3 + 0 + 1 / 2
    ideal = 3 + 3 / math.log2(3) + 1 / 2
    assert values["ndcg"] == pytest.approx(dcg / ideal)
    assert values["ndcg"] == pytest.approx(0.64901, abs=1e-5)

    linear = score([row(1, A), row(2, D), row(3, C)], labels, gain_kind="linear")
    assert linear["ndcg"] == pytest.approx((2 + 0 + 1 / 2) / (2 + 2 / math.log2(3) + 1 / 2))


def test_event_recall_counts_key_stories_reached_by_a_relevant_item() -> None:
    labels = labelset(
        [
            label(A, 2, "s1"),
            label(B, 1, "s1"),
            label(C, 2, "s2"),
            label(D, 1, "s3"),  # s3 has no 2: not a key story
            label(E, 0, "s2"),  # a junk item of a key story does not cover it
        ]
    )
    values = score([row(1, B), row(2, E), row(3, D)], labels)
    assert values["event_recall"] == pytest.approx(1 / 2)


def test_duplicates_are_items_beyond_the_first_of_each_story() -> None:
    urls = [f"https://d{i}.example/x" for i in range(5)]
    labels = labelset(
        [label(urls[0], 2, "s1"), label(urls[1], 1, "s1"), label(urls[2], 1, "s1"), label(urls[3], 1, "s2"), label(urls[4], 1)]
    )
    values = score([row(i + 1, url) for i, url in enumerate(urls)], labels)
    assert values["duplicates"] == 2.0


def test_freshness_takes_the_label_first_then_the_date_window() -> None:
    labels = labelset([label(A, 1, fresh=False), label(B, 1, fresh=None)])
    rows = [
        row(1, A, published_at="2026-10-05T01:00:00Z"),  # inside the window, but the label says stale
        row(2, B, published_at="2026-10-04T08:00:00Z"),  # 22 h before the issue
        row(3, C, published_at="2026-10-02T00:00:00Z"),  # 78 h: outside 48 h
        row(4, D, published_at=None),
    ]
    assert score(rows, labels)["fresh"] == pytest.approx(1 / 4)


def test_text_domains_quota_and_policy() -> None:
    labels = labelset([label(A, 1, lang="en"), label(B, 1, policy_flag="forbidden"), label(C, 1, lang="en")])
    rows = [
        row(1, A, text_chars=600, source_domain="x.example"),
        row(2, B, text_chars=499, source_domain="x.example"),
        row(3, C, text_chars=None, source_domain="y.example"),
        row(4, D, text_chars=500, source_domain="z.example"),  # unlabelled: its row says ru
    ]
    values = score(rows, labels)
    assert values["text"] == pytest.approx(2 / 4)
    assert values["domains"] == 3.0
    # The label's language wins over the row's: A and C are English, B and D Russian;
    # 2 Russian of 4 against round(4 * 0.7) = 3.
    assert values["quota_deviation"] == 1.0
    assert values["policy_violations"] == 1.0


def test_selected_flag_decides_the_issue_not_the_rank() -> None:
    urls = [f"https://s{i}.example/x" for i in range(12)]
    labels = labelset([label(url, 1) for url in urls])
    flagged = [row(i + 1, url, selected=i < 3) for i, url in enumerate(urls)]
    plain = [row(i + 1, url) for i, url in enumerate(urls)]
    assert score(flagged, labels)["domains"] == 3.0
    assert score(plain, labels)["domains"] == 10.0


def test_empty_issue_scores_zero_not_missing() -> None:
    labels = labelset([label(A, 2, "s1"), label(B, 1, "s2")])
    values = score([], labels)
    assert values["precision"] == 0.0
    assert values["ndcg"] == 0.0
    assert values["event_recall"] == 0.0
    assert values["fresh"] == 0.0
    assert values["q"] == 0.0
    assert values["judged"] is None
    assert values["quota_deviation"] is None


def test_q_is_undefined_when_the_pool_has_nothing_relevant() -> None:
    labels = labelset([label(A, 0), label(B, 0)])
    values = score([row(1, A)], labels)
    assert values["ndcg"] is None
    assert values["event_recall"] is None
    assert values["q"] is None
    assert values["precision"] == 0.0


def test_q_weights_by_hand() -> None:
    values = {"ndcg": 0.8, "event_recall": 0.5, "fresh": 1.0, "duplicates": 2.0, "text": 0.5}
    assert quality_q(values) == pytest.approx(0.35 * 0.8 + 0.25 * 0.5 + 0.15 * 1.0 + 0.15 * 0.8 + 0.10 * 0.5)


def test_unlabelled_items_count_as_irrelevant_and_show_in_judged() -> None:
    labels = labelset([label(A, 2, "s1")])
    values = score([row(1, A), row(2, B)], labels)
    assert values["judged"] == pytest.approx(0.5)
    assert values["precision"] == pytest.approx(0.5)


def test_thin_day_counts_the_pipelines_own_relevant_items() -> None:
    urls = [f"https://t{i}.example/x" for i in range(6)]
    four = labelset([label(url, 1 if i < 4 else 0) for i, url in enumerate(urls)])
    five = labelset([label(url, 1 if i < 5 else 0) for i, url in enumerate(urls)])
    rows = [row(i + 1, url) for i, url in enumerate(urls)]
    assert score(rows, four)["thin_day"] == 1.0
    assert score(rows, five)["thin_day"] == 0.0


def test_judgements_prefer_humans_and_merge_conservatively() -> None:
    resolved = resolve_judgements(
        [
            label(A, 2, "s1", fresh=True, source_quality=3, labeler="human:a"),
            label(A, 1, "s1", fresh=False, source_quality=2, policy_flag="label", labeler="human:b"),
            label(A, 0, None, policy_flag="forbidden", labeler="llm:deepseek/deepseek-v4-flash"),
            label(B, 2, "s2", labeler="llm:deepseek/deepseek-v4-flash"),
        ]
    )
    assert resolved[A].relevance == 1
    assert resolved[A].fresh is False
    assert resolved[A].source_quality == 2
    assert resolved[A].policy_flag == "forbidden"  # any flag counts, the judge's too
    assert len(resolved[A].labelers) == 3
    assert resolved[B].relevance == 2  # no human label: the judge stands


def test_bootstrap_interval_is_deterministic_and_contains_the_mean() -> None:
    values = [("t1", 0.1), ("t2", 0.5), ("t3", 0.9), ("t4", 0.3)]
    first = bootstrap_mean(values, resamples=500, seed=7)
    again = bootstrap_mean(values, resamples=500, seed=7)
    assert first == again
    assert first is not None and first.mean == pytest.approx(0.45)
    assert first.low <= first.mean <= first.high
    assert first.low < first.high
    constant = bootstrap_mean([("t1", 0.7), ("t2", 0.7)], resamples=200)
    assert constant is not None and constant.low == constant.high == pytest.approx(0.7)
    assert bootstrap_mean([], resamples=10) is None


def test_cluster_bootstrap_has_no_spread_within_a_single_topic() -> None:
    days_of_one_topic = [("t1", 0.2), ("t1", 0.8), ("t1", 0.5)]
    by_day = bootstrap_mean(days_of_one_topic, resamples=300)
    by_topic = bootstrap_mean(days_of_one_topic, resamples=300, by_cluster=True)
    assert by_day is not None and by_day.low < by_day.high
    assert by_topic is not None and by_topic.low == by_topic.high == pytest.approx(0.5)


def _scores(pipeline: str, values: list[float], metric: str = "ndcg") -> list[TopicDayScore]:
    return [
        TopicDayScore(pipeline, f"t{i}", "2026-10-05", "broad", {metric: value})
        for i, value in enumerate(values)
    ]


def test_paired_difference_sees_a_consistent_gain_and_no_gain() -> None:
    base = [0.2, 0.4, 0.5, 0.3, 0.6]
    better = _scores("a", [value + 0.1 for value in base]) + _scores("v1", base)
    interval = paired_difference(better, "a", "v1", "ndcg", resamples=300)
    assert interval is not None and interval.mean == pytest.approx(0.1)
    assert interval.excludes_zero

    same = _scores("a", base) + _scores("v1", base)
    flat = paired_difference(same, "a", "v1", "ndcg", resamples=300)
    assert flat is not None and flat.mean == 0 and not flat.excludes_zero

    mixed = _scores("a", [0.3, 0.3, 0.6, 0.2, 0.7]) + _scores("v1", base)
    noisy = paired_difference(mixed, "a", "v1", "ndcg", resamples=300)
    assert noisy is not None and not noisy.excludes_zero


def test_report_has_the_summary_categories_and_paired_tables() -> None:
    def full(pipeline: str, value: float) -> list[TopicDayScore]:
        return [
            TopicDayScore(
                pipeline,
                f"t{i}",
                "2026-10-05",
                "broad" if i % 2 else "regional",
                {"precision": value, "ndcg": value + 0.01 * i, "q": value, "cost_rub": 2.0},
                latency_ms=1000 * (i + 1),
            )
            for i in range(4)
        ]

    report = render_report(full("v1", 0.4) + full("a", 0.7), {}, resamples=100, sources=["runs/x/candidates.jsonl"])
    assert "## Summary" in report and "## By topic category" in report
    assert "| v1 | 4 |" in report and "| a | 4 |" in report
    assert "## Paired: a - v1" in report
    assert "| nDCG@10 | +0.300 [+0.300; +0.300] | 4 | yes | a |" in report
    assert "regional" in report


def test_compute_scores_counts_a_failed_run_as_an_empty_issue() -> None:
    from scripts.discovery_lab.contract import parse_topics

    topics = parse_topics(
        [
            {
                "topic_id": "t1",
                "category": "broad",
                "tier": "allowed",
                "formulations": {"short": "x", "normal": "x y", "long": "x y z"},
            }
        ]
    )
    labels = {("t1", "2026-10-05"): labelset([label(A, 2, "s1")])}
    traces = [{"pipeline": "p", "topic_id": "t1", "day": "2026-10-05", "failed": True, "cost": {}}]
    (only,) = compute_scores([], traces, labels, topics)
    assert only.values["failed"] == 1.0
    assert only.values["precision"] == 0.0
    assert only.values["cost_rub"] is None


def test_load_labels_checks_the_contract_and_the_path(tmp_path: Path) -> None:
    good = {"topic_id": "t1", "day": "2026-10-05", "protocol_version": "v0", "items": [label(A, 2, "s1")]}
    (tmp_path / "t1").mkdir()
    (tmp_path / "t1" / "2026-10-05.json").write_bytes(json.dumps(good).encode("utf-8"))
    loaded = load_labels(tmp_path)
    assert loaded[("t1", "2026-10-05")].key_stories == {"s1"}

    # A file whose content names another day, and one with a URL that is not canonical.
    (tmp_path / "t1" / "2026-10-06.json").write_bytes(json.dumps(good).encode("utf-8"))
    not_canonical = dict(good, day="2026-10-07", items=[label("https://A.example/a/?utm_source=x", 1)])
    (tmp_path / "t1" / "2026-10-07.json").write_bytes(json.dumps(not_canonical).encode("utf-8"))
    with pytest.raises(ContractError) as error:
        load_labels(tmp_path)
    problems = " ".join(error.value.problems)
    assert "t1/2026-10-06.json" in problems and "do not match the path" in problems
    assert "t1/2026-10-07.json" in problems and "not canonical" in problems
