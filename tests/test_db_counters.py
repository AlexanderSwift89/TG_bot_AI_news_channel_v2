"""The counters that will decide whether the production migration lost anything.

Exercised against the same fixture the migration test uses, so the command the
operator runs on the VM is the command proved here.
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

from app.db import Database
from app.migrations import latest_version
from tests.test_migration_v3 import _database_of_form_v2, _fill

# The tool lives in `deploy/`, with the other operations scripts the workflow
# uploads to the VM, and is not part of the package; loaded by path so the test
# runs the file that is actually shipped.
_spec = importlib.util.spec_from_file_location(
    "db_counters", Path(__file__).resolve().parents[1] / "deploy" / "db_counters.py"
)
assert _spec is not None and _spec.loader is not None
db_counters = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(db_counters)
compare, counters, main = db_counters.compare, db_counters.counters, db_counters.main


def _seeded(tmp_path: Path) -> Path:
    path = tmp_path / "service.sqlite3"
    conn = _database_of_form_v2(path)
    _fill(conn)
    conn.close()
    return path


def test_a_migration_moves_nothing_that_is_counted(tmp_path: Path) -> None:
    path = _seeded(tmp_path)
    before = counters(path)

    Database(str(path)).init_schema()
    after = counters(path)

    assert compare(before, after) == []
    assert after["integrity_check"] == "ok"
    assert before["changing"]["user_version"] == 2
    assert after["changing"]["user_version"] == latest_version()
    # The owner columns do not exist before, and hold nobody afterwards.
    assert before["changing"]["post_drafts_ownerless"] is None
    assert after["changing"]["post_drafts_ownerless"] == 0
    assert after["changing"]["account_settings"] == 6
    # v4 drops the constraint that allowed one digest per week whatever its
    # owner, and the rewrite that drops it keeps every row id.
    assert before["changing"]["weekly_summaries_week_autoindex"] == 1
    assert after["changing"]["weekly_summaries_week_autoindex"] == 0
    assert after["preserved"]["weekly_summaries_max_id"] == before["preserved"]["weekly_summaries_max_id"]
    # Applications carry personal data, so their count is preserved. On a file
    # older than the table it is absent, and absent -> empty is the table being
    # introduced -- which is why `compare` above found nothing to report.
    assert "leads" not in after["changing"]
    assert before["preserved"]["leads"] is None
    assert after["preserved"]["leads"] == 0


def test_a_lost_row_is_reported(tmp_path: Path) -> None:
    path = _seeded(tmp_path)
    before = counters(path)

    conn = sqlite3.connect(path)
    conn.execute("DELETE FROM published_posts")
    conn.commit()
    conn.close()

    problems = compare(before, counters(path))
    assert problems == [
        "latest_post_date: 2026-09-14 -> None",
        "latest_publication_at: 2026-09-14T09:00:00 -> None",
        "published_posts: 1 -> 0",
        "published_posts_public: 1 -> 0",
    ]


def test_a_lost_lead_is_reported(tmp_path: Path) -> None:
    path = _seeded(tmp_path)
    Database(str(path)).init_schema()
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO leads(lead_id, created_at, updated_at, name, email, consent_version, consent_at) "
        "VALUES ('lead-1', '2026-09-27T10:00:00', '2026-09-27T10:00:00', 'Анна', 'anna@example.test', "
        "'2026-09-25', '2026-09-27T10:00:00')"
    )
    conn.commit()
    before = counters(path)
    assert before["preserved"]["leads"] == 1

    conn.execute("DELETE FROM leads")
    conn.commit()
    conn.close()

    assert compare(before, counters(path)) == ["leads: 1 -> 0"]


def test_only_an_empty_new_table_is_introduced() -> None:
    """`None -> 0` is a table the release creates. Everything else that moves is
    reported: rows that appear in a table the older side did not have, and a
    counter whose table disappeared."""

    before = {"preserved": {"leads": None, "post_drafts": 2, "usage_rates": 0, "surface_content": None}}
    after = {"preserved": {"leads": 0, "post_drafts": 2, "usage_rates": None, "surface_content": 3}}

    assert compare(before, after) == ["surface_content: None -> 3", "usage_rates: 0 -> None"]


def test_the_command_writes_json_and_refuses_a_mismatch(tmp_path: Path, capsys) -> None:
    path = _seeded(tmp_path)

    assert main([str(path)]) == 0
    baseline = tmp_path / "before.json"
    baseline.write_text(capsys.readouterr().out, encoding="utf-8")
    assert json.loads(baseline.read_text(encoding="utf-8"))["preserved"]["post_drafts"] == 2

    Database(str(path)).init_schema()
    assert main([str(path), "--compare", str(baseline)]) == 0
    # A table the release introduces is named, so the act can quote it, and it
    # is not among the losses.
    report = capsys.readouterr().err
    assert "introduced:\n  leads: None -> 0" in report
    assert "LOST OR REWRITTEN" not in report

    conn = sqlite3.connect(path)
    conn.execute("DELETE FROM post_drafts WHERE draft_id = 'draft-two'")
    conn.commit()
    conn.close()
    assert main([str(path), "--compare", str(baseline)]) == 1
    assert "post_drafts: 2 -> 1" in capsys.readouterr().err


def test_a_missing_file_is_refused_without_a_traceback(tmp_path: Path, capsys) -> None:
    assert main([str(tmp_path / "nothing.sqlite3")]) == 2
    assert "no such database" in capsys.readouterr().err
