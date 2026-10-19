"""The quality lab: the report over a read-only copy of the database, and its metrics.

`scripts/quality_lab/`, `docs/quality_lab.md`. The draft below is the
GigaChat-2-Max draft of 2026-10-19 the plan of fixes started from, as its
protocol stored it: round 1 of 1765 characters published over round 2 of
1493, the tail trim from 1793 to 1228 that took the conclusion, the fallback
headline with the real title below it, a sheet without its thesis.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from scripts.quality_lab import measure, report

SCREENSHOT_BODY = (
    "LLM и агенты: Что меняется в теме сегодня\n\n"
    "контроль и ответственность в эпоху автономного ИИ\n\n"
    "Агенты OpenAI и Сбера берут на себя действия, а не только ответы.\n\n"
    "Кто отвечает за действие:\n\n"
    "OpenAI выпустила Operator для 30 компаний.\n\n"
    "Банки и агенты:\n\n"
    "Сбер перевёл поддержку на агентов GigaChat."
)
SOURCES = [
    "[en] OpenAI ships Operator to 30 companies. Кратко: agents act in the browser.",
    "[ru] Сбер перевёл поддержку на агентов GigaChat.",
]
REVIEW = {
    "enabled": True,
    "rounds": 2,
    "ready": False,
    "published_round": 1,
    "body_length": {"min_chars": 900, "max_chars": 1400, "origin": "env"},
    "chain": [{"round": 1, "chars": 1765}, {"round": 2, "chars": 1493}],
    "post_loop": [
        {"step": "headline_prefix", "changed": True},
        {"step": "length", "action": "trimmed", "before": 1793, "after": 1228},
    ],
}
KNOWLEDGE = {
    "enabled": True,
    "sheet": {"facts": [{"source": 1, "fact": "Operator"}], "angle": "", "dropped": {"angle": 1, "facts": 4}},
    "error": "",
}
LOGS = [
    {
        "kind": "editorial_review",
        "call_id": "c-review",
        "response": json.dumps(
            {"verdict": "revise", "scores": {"format": 1}, "issues": [
                {"criterion": "format", "severity": "блокер", "problem": "длина 1765"}
            ]},
            ensure_ascii=False,
        ),
    },
    {
        "kind": "editorial_fact_check",
        "call_id": "c-check",
        "response": json.dumps({"claims": [{"claim": "30 компаний", "status": "подтверждено"}]}, ensure_ascii=False),
    },
    {"kind": "post_knowledge", "call_id": "c-sheet", "response": "Вот лист знаний: {facts: [1, 2,]}"},
    {"kind": "post_summary", "call_id": "c-author", "response": "текст"},
    {"kind": "editorial_review", "call_id": "c-dead", "response": "(no answer: timeout)"},
]


def _metadata() -> dict[str, str]:
    return {
        "topic": "llm_and_agents",
        "editorial_review_json": json.dumps(REVIEW, ensure_ascii=False),
        "knowledge_json": json.dumps(KNOWLEDGE, ensure_ascii=False),
        "source_digest_json": json.dumps(SOURCES, ensure_ascii=False),
        "prompt_logs_json": json.dumps(LOGS, ensure_ascii=False),
    }


@pytest.fixture()
def database_copy(tmp_path: Path) -> Path:
    path = tmp_path / "copy.sqlite3"
    database = Database(str(path))
    database.init_schema()
    database.conn.execute(
        "INSERT INTO post_drafts (draft_id, state, body_ru, source_links_json, created_at, "
        "moderation_deadline_at, metadata_json) VALUES (?, ?, ?, '[]', ?, ?, ?)",
        ("d-1019", "awaiting_moderation", SCREENSHOT_BODY, "2026-10-19T06:00:00", "2026-10-19T06:30:00",
         json.dumps(_metadata(), ensure_ascii=False)),
    )
    database.conn.execute(
        "INSERT INTO post_drafts (draft_id, state, body_ru, source_links_json, created_at, "
        "moderation_deadline_at, metadata_json) VALUES ('d-old', 'published', 'Старый пост', '[]', "
        "'2026-10-01T06:00:00', '2026-10-01T06:30:00', '{}')"
    )
    for call_id, micros in (("c-review", 4_500_000), ("c-check", 3_000_000), ("c-author", 5_250_000)):
        database.conn.execute(
            "INSERT INTO generation_usage (call_id, created_at, local_day, actor, kind, category, provider, "
            "status, currency, cost_micros) VALUES (?, '2026-10-19T06:00:00', '2026-10-19', 'scheduler', "
            "'x', 'text', 'gigachat', 'ok', 'RUB', ?)",
            (call_id, micros),
        )
    database.conn.commit()
    database.conn.close()
    return path


def test_the_fallback_title_is_the_services(settings: Settings) -> None:
    assert ContentGenerator(settings=settings).fallback_post_title("llm_and_agents") == measure.FALLBACK_TITLE


def test_the_screenshot_draft_shows_every_defect_the_plan_names() -> None:
    m = measure.measure_post(draft_id="d-1019", body=SCREENSHOT_BODY, metadata=_metadata(), costs={"c-review": 4.5})

    assert (m.fallback_headline, m.orphan_title) == (True, True)
    assert m.has_conclusion is False
    assert (m.published_round, m.closest_round, m.picked_farther) == (1, 2, True)
    assert m.length_action == "trimmed" and m.trimmed_share == pytest.approx(0.315, abs=0.001)
    assert (m.knowledge_state, m.thesis_kept) == ("ok", False)
    assert m.parsed == {"editorial_review": [1, 0], "editorial_fact_check": [1, 0], "post_knowledge": [1, 1]}
    assert (m.unknown_severities, m.unknown_statuses) == (1, 1)
    assert m.cost_rub == 4.5


def test_blocks_that_retell_one_source_are_counted() -> None:
    single, covered = measure.source_coverage(SCREENSHOT_BODY, SOURCES)

    assert (single, covered) == (2, 2)


def test_the_report_reads_a_copy_read_only_and_writes_numbers(database_copy: Path, tmp_path: Path) -> None:
    out = tmp_path / "report.md"
    numbers = tmp_path / "report.json"

    assert report.main(["--db", str(database_copy), "--since", "2026-10-19", "--out", str(out), "--json", str(numbers)]) == 0

    payload = json.loads(numbers.read_text(encoding="utf-8"))
    summary = payload["summary"]
    assert summary["posts"] == 1
    assert summary["headline_defect"] == 1.0
    assert summary["conclusion_present"] == 0.0
    assert summary["trim_over_5pct"] == 1.0
    assert summary["picked_farther"] == 1.0
    assert summary["sheet_with_thesis"] == 0.0
    assert summary["unreadable_answers"] == pytest.approx(1 / 3, abs=0.001)
    assert summary["cost_rub_mean"] == 12.75
    text = out.read_text(encoding="utf-8")
    assert "| Заголовок-заглушка или строка-сирота | 100 % ✗ | ≤ 0 % |" in text
    assert "d-1019" in text and "d-old" not in text
    # Numbers and the first line only: no prompt, answer or source text.
    assert "Operator для 30 компаний" not in text and "подтверждено" not in text


def test_the_copy_cannot_be_written(database_copy: Path) -> None:
    connection = report.connect_read_only(database_copy)
    try:
        with pytest.raises(sqlite3.OperationalError):
            connection.execute("DELETE FROM post_drafts")
    finally:
        connection.close()


def test_a_missing_copy_is_an_error_not_a_new_database(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        report.connect_read_only(tmp_path / "absent.sqlite3")
    assert not (tmp_path / "absent.sqlite3").exists()
