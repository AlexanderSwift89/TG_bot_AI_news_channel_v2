"""The counters that will decide whether the production migration lost anything.

Exercised against the same fixture the migration test uses, so the command the
operator runs on the VM is the command proved here.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sqlite3
from pathlib import Path

import pytest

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


def _migrated(tmp_path: Path) -> Path:
    """The seeded file at the current schema, as the live database is after a release."""

    path = _seeded(tmp_path)
    database = Database(str(path))
    database.init_schema()
    database.conn.close()
    return path


def _write(path: Path, sql: str, params: tuple = ()) -> None:
    conn = sqlite3.connect(path)
    conn.execute(sql, params)
    conn.commit()
    conn.close()


def _security_event(path: Path, event_id: str) -> None:
    _write(
        path,
        "INSERT INTO security_events(event_id, created_at, event_type, outcome) "
        "VALUES(?, '2026-09-27T21:00:00', 'login_failed', 'failure')",
        (event_id,),
    )


def _backup(live: Path, directory: Path, stamp: str, label: str = "pre-deploy") -> Path:
    """A copy named exactly as `deploy/backup-backend.sh` names one."""

    directory.mkdir(exist_ok=True)
    target = directory / f"service-{stamp}-{label}.sqlite3"
    conn = sqlite3.connect(live)
    conn.execute("VACUUM INTO ?", (str(target),))
    conn.close()
    return target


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
    # The channel showcases (channel-showcase-v1) were an expected change in
    # the release that brought them; from the next one on their tokens are in
    # messages nobody can edit, so the count is preserved like the applications.
    assert "surface_showcases" not in after["changing"]
    assert before["preserved"]["surface_showcases"] is None
    assert after["preserved"]["surface_showcases"] == 0
    # Schema S1 of Discovery v2 is preserved from the release of S2 on: on a
    # file older than its tables the counts are absent, then empty; the
    # sequences of its journals read zero on both sides.
    assert (before["preserved"]["topic_briefs"], after["preserved"]["topic_briefs"]) == (None, 0)
    assert (before["preserved"]["discovery_queries_sequence"], after["preserved"]["discovery_queries_sequence"]) == (0, 0)
    # Schema S2's catalogue and journals are preserved from the release of S3a on
    # (step DS-3.8a), their sequences too.
    assert (before["preserved"]["discovery_runs"], after["preserved"]["discovery_runs"]) == (None, 0)
    assert (before["preserved"]["discovery_runs_sequence"], after["preserved"]["discovery_runs_sequence"]) == (0, 0)
    # Schema S3a's comparisons of the shadow are preserved from the release of
    # S3 on (step DS-4.1); S3's marks are an expected change in their release.
    assert (before["preserved"]["discovery_shadow_ratings"], after["preserved"]["discovery_shadow_ratings"]) == (None, 0)
    assert (before["changing"]["discovery_feedback"], after["changing"]["discovery_feedback"]) == (None, 0)
    assert "discovery_feedback" not in after["preserved"]


def test_a_lost_channel_showcase_is_a_loss(tmp_path: Path) -> None:
    """A showcase row gone is a dead link in every message that printed its
    token: nothing in the application deletes one, so the drop is `shrank`
    and the act takes the loss path, while a new showcase is growth."""
    path = _migrated(tmp_path)
    showcase = (
        "INSERT INTO surface_showcases(surface_id, slug, token, created_at, updated_at) "
        "VALUES (?, 'novosti-ii', ?, '2026-09-29T06:00:00', '2026-09-29T06:00:00')"
    )
    _write(path, showcase, ("surface-a", "A" * 22))
    before = counters(path)

    _write(path, showcase, ("surface-b", "B" * 22))
    grown = counters(path)
    assert compare(before, grown) == []
    assert db_counters.activity(before, grown) == ["surface_showcases: 1 -> 2 (grew)"]

    _write(path, "DELETE FROM surface_showcases")
    lost = counters(path)
    assert compare(before, lost) == ["surface_showcases: 1 -> 0 (shrank)"]
    assert db_counters.lowered(before, lost) == []


def test_a_lost_row_is_reported(tmp_path: Path) -> None:
    path = _seeded(tmp_path)
    before = counters(path)

    _write(path, "DELETE FROM published_posts")

    after = counters(path)
    assert compare(before, after) == [
        "latest_post_date: 2026-09-14 -> None (changed)",
        "latest_publication_at: 2026-09-14T09:00:00 -> None (changed)",
        "published_posts: 1 -> 0 (shrank)",
    ]
    # Hiding a post lowers the public count too, so that line alone is not a loss;
    # the rows themselves are gone, and that is.
    assert db_counters.lowered(before, after) == ["published_posts_public: 1 -> 0 (lowered)"]


def _lead(path: Path, lead_id: str) -> None:
    _write(
        path,
        "INSERT INTO leads(lead_id, created_at, updated_at, name, email, consent_version, consent_at) "
        "VALUES (?, '2026-09-27T10:00:00', '2026-09-27T10:00:00', 'Анна', 'anna@example.test', "
        "'2026-09-25', '2026-09-27T10:00:00')",
        (lead_id,),
    )


def test_a_lead_gone_is_reported_for_the_journal_to_explain(tmp_path: Path) -> None:
    """The administrator deletes spam applications and the retention purge drops
    old ones, so a lower count is not a loss by itself -- but the application
    held personal data, so the act names it for the journal to explain."""

    path = _migrated(tmp_path)
    _lead(path, "lead-1")
    before = counters(path)
    assert before["preserved"]["leads"] == 1

    _write(path, "DELETE FROM leads")

    after = counters(path)
    assert compare(before, after) == []
    assert db_counters.lowered(before, after) == ["leads: 1 -> 0 (lowered)"]


def test_only_an_empty_new_table_is_introduced() -> None:
    """`None -> 0` is a table the release creates. Everything else that moves is
    reported: rows that appear in a table the older side did not have, and a
    counter whose table disappeared."""

    before = {"preserved": {"leads": None, "post_drafts": 2, "usage_rates": 0, "surface_content": None}}
    after = {"preserved": {"leads": 0, "post_drafts": 2, "usage_rates": None, "surface_content": 3}}

    assert compare(before, after) == ["surface_content: None -> 3 (changed)", "usage_rates: 0 -> None (changed)"]
    assert db_counters.introduced(before, after) == ["leads: None -> 0 (introduced)"]


def test_every_move_of_a_preserved_counter_is_labelled() -> None:
    """Growth is what a serving database does between a backup and the act; a
    shrink or any other move is what a lost or rewritten row looks like."""

    assert db_counters.classify("security_events", 473, 485) == "grew"
    assert db_counters.classify("latest_post_date", "2026-09-25", "2026-09-26") == "grew"
    assert db_counters.classify("latest_publication_at", "2026-09-25T09:00:00", "2026-09-26T09:00:00.5") == "grew"
    assert db_counters.classify("post_drafts", 2, 1) == "shrank"
    assert db_counters.classify("latest_post_date", "2026-09-26", "2026-09-25") == "shrank"
    assert db_counters.classify("leads", None, 0) == "introduced"
    assert db_counters.classify("leads", None, 2) == "changed"
    assert db_counters.classify("published_posts", 1, None) == "changed"
    assert db_counters.classify("published_posts", 1, "1") == "changed"
    assert db_counters.classify("latest_post_date", "yesterday", "today") == "changed"
    # Sign-ins and sign-outs move the live sessions either way; neither is a loss.
    assert db_counters.classify("moderator_sessions_live", 16, 14) == "activity"
    assert db_counters.classify("moderator_sessions_live", 14, 16) == "activity"
    # What the service lowers itself -- a hidden post, a deleted lead, a retracted
    # publication, the journal purge -- is "lowered", not "shrank"; a table that
    # disappears is still "changed", whoever can lower its count.
    for name in ("leads", "published_posts_public", "surface_publications_published", "security_events"):
        assert db_counters.classify(name, 5, 4) == "lowered"
        assert db_counters.classify(name, 4, 5) == "grew"
    assert db_counters.classify("leads", 5, None) == "changed"


def test_the_counters_only_a_loss_lowers_are_named() -> None:
    """Every preserved counter is either lowered by something the application
    does, or by nothing in it: the second kind is where a shrink means a loss."""

    names = {name for name, _ in db_counters.PRESERVED}
    assert db_counters.LOWERED_BY_USE <= names
    assert db_counters.ACTIVITY <= names
    assert names - db_counters.LOWERED_BY_USE - db_counters.ACTIVITY == {
        "post_drafts",
        "published_posts",
        "weekly_summaries",
        "weekly_summaries_max_id",
        "post_images",
        "post_image_links",
        "moderation_events",
        "moderator_accounts",
        "generation_usage",
        "usage_rates",
        # A deleted channel leaves its showcase row behind (channel-showcase-v1).
        "surface_showcases",
        "latest_post_date",
        "latest_publication_at",
        # Versions of a brief are never deleted (Discovery v2, schema S1), and
        # no purge lowers the highest id a journal has handed out.
        "topic_briefs",
        "policy_sync_runs_sequence",
        "policy_decisions_sequence",
        "discovery_queries_sequence",
        # Schema S2's catalogue and journals, preserved from S3a on (step
        # DS-3.8a): an owner or the retention lowers the counts, nothing the ids.
        "owner_sources_sequence",
        "discovery_runs_sequence",
        "discovery_operations_sequence",
        # Schema S3a's comparisons of the shadow, preserved from S3 on (step
        # DS-4.1): the acceptance metric of G-S3, deleted by nothing.
        "discovery_shadow_comparisons",
        "discovery_shadow_ratings",
    }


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
    assert "  leads: None -> 0 (introduced)" in report[report.index("introduced:"):]
    assert "LOST OR REWRITTEN" not in report
    assert "every preserved counter matches" in report

    _write(path, "DELETE FROM post_drafts WHERE draft_id = 'draft-two'")
    assert main([str(path), "--compare", str(baseline)]) == 1
    assert "post_drafts: 2 -> 1 (shrank)" in capsys.readouterr().err


def test_growth_alone_is_activity_not_a_loss(tmp_path: Path, capsys) -> None:
    """The act of 2026-09-25 printed a grown journal under LOST OR REWRITTEN with
    exit 1, and exit 1 tells the operator to restore -- which would have erased
    everything written since the backup."""

    path = _migrated(tmp_path)
    baseline = tmp_path / "before.json"
    assert main([str(path)]) == 0
    baseline.write_text(capsys.readouterr().out, encoding="utf-8")

    _security_event(path, "evt-1")
    _write(
        path,
        "INSERT INTO published_posts(draft_id, post_date, body_ru, image_url, source_links_json, created_at) "
        "VALUES('draft-two', '2026-09-15', 'тело', '/api/images/1', '[]', '2026-09-15T09:00:00')",
    )

    assert main([str(path), "--compare", str(baseline)]) == 3
    report = capsys.readouterr().err
    assert "security_events: 0 -> 1 (grew)" in report
    assert "published_posts: 1 -> 2 (grew)" in report
    assert "latest_post_date: 2026-09-14 -> 2026-09-15 (grew)" in report
    assert "not a loss" in report
    assert "LOST OR REWRITTEN" not in report
    assert "every preserved counter matches" not in report


def test_a_shrink_next_to_growth_is_still_a_loss(tmp_path: Path, capsys) -> None:
    path = _migrated(tmp_path)
    baseline = tmp_path / "before.json"
    assert main([str(path)]) == 0
    baseline.write_text(capsys.readouterr().out, encoding="utf-8")

    _security_event(path, "evt-1")
    _write(path, "DELETE FROM post_drafts WHERE draft_id = 'draft-two'")

    assert main([str(path), "--compare", str(baseline)]) == 1
    report = capsys.readouterr().err
    lost = report[report.index("LOST OR REWRITTEN:"):]
    assert "post_drafts: 2 -> 1 (shrank)" in lost
    # The growth is still shown, but not as a loss.
    assert "security_events: 0 -> 1 (grew)" in report
    assert "security_events" not in lost


def test_a_hidden_post_and_a_deleted_lead_are_explained_not_restored(tmp_path: Path, capsys) -> None:
    """Between the backup and the act a moderator hid a post and the
    administrator deleted a spam application. Exit 1 sent that to a restore from
    the pre-deploy backup, which would have erased everything written since the
    deploy; the act now asks for the journal instead, with its own code."""

    path = _migrated(tmp_path)
    for lead_id in ("lead-1", "lead-2"):
        _lead(path, lead_id)
    baseline = tmp_path / "before.json"
    assert main([str(path)]) == 0
    baseline.write_text(capsys.readouterr().out, encoding="utf-8")

    # The application's own statements: SitePublisher._hide_locked and Database.delete_lead.
    _write(path, "UPDATE published_posts SET visibility = 'hidden' WHERE draft_id = ?", ("draft-one",))
    database = Database(str(path))
    assert database.delete_lead("lead-2")
    database.conn.close()
    _security_event(path, "evt-1")

    assert main([str(path), "--compare", str(baseline)]) == 4
    report = capsys.readouterr().err
    assert "LOST OR REWRITTEN" not in report
    lowered = report[report.index("LOWERED"):]
    assert "leads: 2 -> 1 (lowered)" in lowered
    assert "published_posts_public: 1 -> 0 (lowered)" in lowered
    assert "security_events: 0 -> 1 (grew)" in report
    assert "journal" in lowered
    assert "(exit 4)" in lowered
    assert "(exit 3)" not in report
    assert "every preserved counter matches" not in report


def test_a_shrink_next_to_a_lowered_counter_is_still_a_loss(tmp_path: Path, capsys) -> None:
    path = _migrated(tmp_path)
    _lead(path, "lead-1")
    baseline = tmp_path / "before.json"
    assert main([str(path)]) == 0
    baseline.write_text(capsys.readouterr().out, encoding="utf-8")

    _write(path, "DELETE FROM leads")
    _write(path, "DELETE FROM post_drafts WHERE draft_id = 'draft-two'")

    assert main([str(path), "--compare", str(baseline)]) == 1
    report = capsys.readouterr().err
    lost = report[report.index("LOST OR REWRITTEN:"):]
    assert "post_drafts: 2 -> 1 (shrank)" in lost
    assert "leads" not in lost
    assert "leads: 1 -> 0 (lowered)" in report


def test_live_sessions_moving_down_alone_are_activity(tmp_path: Path, capsys) -> None:
    path = _migrated(tmp_path)
    for session_id in ("s-1", "s-2"):
        _write(
            path,
            "INSERT INTO moderator_sessions(session_id, account_id, created_at, expires_at, last_seen_at, "
            "auth_method) VALUES(?, 'acct-admin', '2026-09-27T10:00:00', '2026-10-27T10:00:00', "
            "'2026-09-27T10:00:00', 'password')",
            (session_id,),
        )
    baseline = tmp_path / "before.json"
    assert main([str(path)]) == 0
    baseline.write_text(capsys.readouterr().out, encoding="utf-8")

    _write(path, "UPDATE moderator_sessions SET revoked_at = '2026-09-27T11:00:00' WHERE session_id = 's-1'")

    assert main([str(path), "--compare", str(baseline)]) == 3
    report = capsys.readouterr().err
    assert "moderator_sessions_live: 2 -> 1 (activity)" in report
    assert "LOST OR REWRITTEN" not in report


def test_a_missing_file_is_refused_without_a_traceback(tmp_path: Path, capsys) -> None:
    assert main([str(tmp_path / "nothing.sqlite3")]) == 2
    assert "no such database" in capsys.readouterr().err


def test_an_empty_path_or_file_is_refused_before_sqlite_opens_it(tmp_path: Path, capsys) -> None:
    """`$BEFORE` that pointed nowhere reached the script as an empty argument,
    sqlite "opened" it, and the empty stdout became a baseline file that the
    next command could not parse."""

    assert main([""]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "no such database" in captured.err

    empty = tmp_path / "service.sqlite3"
    empty.write_bytes(b"")
    assert main([str(empty)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "empty" in captured.err

    text = tmp_path / "notes.sqlite3"
    text.write_text("not a database, just text; " * 40, encoding="utf-8")
    assert main([str(text)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "not a readable SQLite database" in captured.err


def test_an_unreadable_baseline_is_refused(tmp_path: Path, capsys) -> None:
    path = _migrated(tmp_path)

    empty = tmp_path / "before.json"
    empty.write_text("", encoding="utf-8")
    assert main([str(path), "--compare", str(empty)]) == 2
    captured = capsys.readouterr()
    assert "not a snapshot" in captured.err
    assert captured.out == ""

    garbage = tmp_path / "garbage.json"
    garbage.write_text("{not json", encoding="utf-8")
    assert main([str(path), "--compare", str(garbage)]) == 2
    assert "not a snapshot" in capsys.readouterr().err

    foreign = tmp_path / "foreign.json"
    foreign.write_text('{"status": "ok"}', encoding="utf-8")
    assert main([str(path), "--compare", str(foreign)]) == 2
    assert "not a snapshot" in capsys.readouterr().err

    assert main([str(path), "--compare", str(tmp_path / "absent.json")]) == 2
    assert "no such baseline" in capsys.readouterr().err


def _release_with_a_redeploy(tmp_path: Path) -> Path:
    """Backups as the VM had them on 2026-09-27: the release, then a hotfix
    deployed right after it, then the nightly copy.

    The live database gained a draft between the two deploys, so the release's
    own backup shows growth and the hotfix's backup shows nothing -- which is
    exactly how the newest backup silently becomes the wrong baseline.
    """

    live = _migrated(tmp_path)
    backups = tmp_path / "backups"
    _backup(live, backups, "20260925T110706Z")
    _backup(live, backups, "20260927T204912Z")
    _write(
        live,
        "INSERT INTO post_drafts(draft_id, state, body_ru, source_links_json, created_at, "
        "moderation_deadline_at) VALUES('draft-three', 'awaiting_moderation', 'тело', '[]', "
        "'2026-09-27T21:00:00', '2026-09-27T23:00:00')",
    )
    _backup(live, backups, "20260927T213005Z")
    _backup(live, backups, "20260928T023000Z", label="nightly")
    return live


def test_against_backup_with_a_prefix_takes_the_release_backup(tmp_path: Path, capsys) -> None:
    live = _release_with_a_redeploy(tmp_path)

    for prefix in ("20260927T20", "20260927T2049", "20260927T204912Z"):
        assert main([str(live), "--against-backup", prefix]) == 3
        captured = capsys.readouterr()
        assert json.loads(captured.out)["preserved"]["post_drafts"] == 3
        assert "service-20260927T204912Z-pre-deploy.sqlite3" in captured.err
        assert "post_drafts: 2 -> 3 (grew)" in captured.err
        assert "not a loss" in captured.err


def _stamps_only_in_the_listing(report: str) -> None:
    for line in report.splitlines():
        if re.search(r"\d{8}T\d{2}", line):
            assert line.startswith("  service-"), line


def _never_opened(monkeypatch) -> None:
    def untouchable(*args, **kwargs):
        raise AssertionError("a database was opened")

    monkeypatch.setattr(db_counters.sqlite3, "connect", untouchable)


@pytest.mark.parametrize("argv", [["--against-backup"], ["--against-backup", ""]], ids=["bare", "empty"])
def test_against_backup_without_a_prefix_lists_the_backups_and_compares_nothing(
    tmp_path: Path, capsys, monkeypatch, argv: list[str]
) -> None:
    """The newest pre-deploy backup is the wrong baseline after a re-deploy, and
    `--against-backup "$PREFIX"` with the variable never set arrives as an empty
    prefix. Either way a verdict against the newest backup looked like a clean
    act (exit 0, "every preserved counter matches"), so there is no verdict."""

    live = _release_with_a_redeploy(tmp_path)
    _never_opened(monkeypatch)

    assert main([str(live), *argv]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    report = captured.err
    assert "baseline: " not in report
    assert "every preserved counter matches" not in report
    assert "nothing was compared" in report
    assert "never set" in report
    assert "re-deploy" in report
    # The listing is what the operator picks the prefix from; the nightly copy
    # is newer, but it is not a pre-deploy backup.
    for stamp in ("2026-09-27 21:30:05 UTC", "2026-09-27 20:49:12 UTC", "2026-09-25 11:07:06 UTC"):
        assert stamp in report
    assert "nightly" not in report
    # The advice carries no real stamp to paste back: a stale one would match a
    # past release's backup. Stamps appear only in the listing.
    assert "YYYYmmddTHH" in report
    _stamps_only_in_the_listing(report)


def test_against_backup_with_a_prefix_that_matches_several_is_refused(tmp_path: Path, capsys, monkeypatch) -> None:
    """2026-09-27 had two deploys: R1 and PR #24 right after it. The date alone
    matches both, and the newer backup -- already after the release -- would
    have hidden a loss behind exit 0."""

    live = _release_with_a_redeploy(tmp_path)
    _never_opened(monkeypatch)

    assert main([str(live), "--against-backup", "20260927"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "2 pre-deploy backups match 20260927" in captured.err
    assert "nothing was compared" in captured.err
    assert "longer prefix" in captured.err
    assert "service-20260927T204912Z-pre-deploy.sqlite3" in captured.err
    assert "service-20260927T213005Z-pre-deploy.sqlite3" in captured.err
    assert "service-20260925T110706Z-pre-deploy.sqlite3" not in captured.err
    assert "every preserved counter matches" not in captured.err


def test_an_ambiguous_prefix_lists_every_match(tmp_path: Path, capsys) -> None:
    """The refusal is where the operator reads the longer prefix off, so no
    match is cut from it, however many deploys the day had."""

    live = _migrated(tmp_path)
    backups = tmp_path / "backups"
    backups.mkdir()
    stamps = [f"20260927T{hour:02d}0000Z" for hour in range(10, 18)]
    for stamp in stamps:
        # The refusal comes before any backup is opened, so the names are enough.
        (backups / f"service-{stamp}-pre-deploy.sqlite3").write_bytes(b"")

    assert main([str(live), "--against-backup", "20260927"]) == 2
    report = capsys.readouterr().err
    assert f"{len(stamps)} pre-deploy backups match 20260927" in report
    for stamp in stamps:
        assert f"service-{stamp}-pre-deploy.sqlite3" in report


def test_against_backup_reads_an_explicit_directory(tmp_path: Path, capsys) -> None:
    live = _release_with_a_redeploy(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    (tmp_path / "backups").rename(elsewhere)

    assert main([str(live), "--against-backup", "20260927T20", "--backups", str(elsewhere)]) == 3
    assert "service-20260927T204912Z-pre-deploy.sqlite3" in capsys.readouterr().err

    assert main([str(live), "--against-backup", "20260927T20"]) == 2
    assert "no pre-deploy backup" in capsys.readouterr().err


def test_against_backup_with_an_unmatched_prefix_lists_what_there_is(tmp_path: Path, capsys) -> None:
    live = _release_with_a_redeploy(tmp_path)

    assert main([str(live), "--against-backup", "20260926"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "no pre-deploy backup" in captured.err
    assert "20260926" in captured.err
    assert "service-20260927T213005Z-pre-deploy.sqlite3" in captured.err


@pytest.mark.parametrize(
    "prefix",
    ["<имя-бэкапа-деплоя-111>", "<тот-самый-pre-deploy>", "2026 09 27", "20260927T20 ", "service-20260927", "2026-09-27"],
)
def test_against_backup_refuses_a_placeholder_before_touching_a_file(
    tmp_path: Path, capsys, monkeypatch, prefix: str
) -> None:
    live = _release_with_a_redeploy(tmp_path)

    def untouchable(*args, **kwargs):
        raise AssertionError("the database was opened")

    monkeypatch.setattr(db_counters.sqlite3, "connect", untouchable)
    assert main([str(live), "--against-backup", prefix]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "UTC prefix" in captured.err
    # The advice describes the form and carries no real stamp to paste back.
    assert re.search(r"\d{8}T\d{2}", captured.err.replace(repr(prefix), "")) is None
    # Refused before the directory was read: nothing from it is listed.
    for stamp in ("20260925T110706Z", "20260927T204912Z", "20260927T213005Z"):
        assert stamp not in captured.err


def test_against_backup_refuses_an_empty_backup(tmp_path: Path, capsys) -> None:
    live = _migrated(tmp_path)
    backups = tmp_path / "backups"
    backups.mkdir()
    (backups / "service-20260927T204912Z-pre-deploy.sqlite3").write_bytes(b"")

    assert main([str(live), "--against-backup", "20260927T20"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "empty" in captured.err


def test_against_backup_and_compare_do_not_mix(tmp_path: Path, capsys) -> None:
    live = _migrated(tmp_path)
    with pytest.raises(SystemExit) as refused:
        main([str(live), "--compare", "before.json", "--against-backup", "20260927T20"])
    assert refused.value.code == 2


def test_the_topic_plan_seed_moves_only_what_it_announces(tmp_path: Path, settings) -> None:
    """The release that gives existing moderators their topic plan writes a mark
    into `runtime_settings`, whose count is preserved. The mark is left out of
    that count; the mark and the seeded rows are reported as expected changes
    (`moderator-empty-topic-plan-v1`)."""

    from app.auth_accounts import ROLE_MODERATOR, new_account_id
    from app.content_generation import ContentGenerator
    from app.editorial_settings import TOPIC_PLAN_SEED_MARKER
    from app.service import AINewsService

    path = tmp_path / "service.sqlite3"
    previous = AINewsService(settings, Database(str(path)), ContentGenerator(settings))
    # What the previous image left: everything a start does, except the seed.
    previous.db.conn.execute("DELETE FROM runtime_settings WHERE key = ?", (TOPIC_PLAN_SEED_MARKER,))
    previous.db.conn.commit()
    previous.db.insert_account(
        account_id=new_account_id(), login="pilot.editor", role=ROLE_MODERATOR,
        password_hash=None, email="pilot.editor@ainewsdesk.ru",
    )
    previous.db.conn.close()
    before = counters(path)

    AINewsService(settings, Database(str(path)), ContentGenerator(settings)).db.conn.close()
    after = counters(path)

    assert compare(before, after) == []
    assert before["changing"]["topic_plan_moderators_seeded"] is None
    assert after["changing"]["topic_plan_moderators_seeded"] == "1"
    assert after["changing"]["account_settings_topic_plan"] == before["changing"]["account_settings_topic_plan"] + 1
    assert after["changing"]["account_settings"] == before["changing"]["account_settings"] + 1
    # The script is standard library only and repeats the key; it must not drift.
    assert db_counters.TOPIC_PLAN_SEED_MARKER == TOPIC_PLAN_SEED_MARKER


# --- Schema S1 of Discovery v2: preserved from the release of schema S2 on --------

# One row of each table, as the code of wave 1 writes one: the columns without
# a default and nothing else, so the case also proves the table takes a row of
# that shape.
S1_ROWS: dict[str, str] = {
    "topic_briefs": (
        "INSERT INTO topic_briefs(account_id, topic_slug, version, state, brief_json, origin, "
        "created_at, created_by, updated_at) VALUES('acct-admin', 'llm_and_agents', 1, 'active', '{}', "
        "'backfill', '2026-10-12T06:00:00', 'system:backfill', '2026-10-12T06:00:00')"
    ),
    "policy_denylist": (
        "INSERT INTO policy_denylist(address, kind, register, added_at, added_by) "
        "VALUES('excluded.example.test', 'domain', 'manual', '2026-10-12T06:00:00', 'admin:alexa')"
    ),
    "policy_names": (
        "INSERT INTO policy_names(register, entry_ref, entity_kind, name, normalized, added_at, added_by) "
        "VALUES('manual', 'manual-1', 'organisation', 'Организация-образец', 'организация образец', "
        "'2026-10-12T06:00:00', 'admin:alexa')"
    ),
    "policy_sync_runs": (
        "INSERT INTO policy_sync_runs(register, started_at, status) "
        "VALUES('extremist_orgs', '2026-10-12T06:00:00', 'running')"
    ),
    "policy_decisions": (
        "INSERT INTO policy_decisions(decision_id, created_at, account_id, kind, policy_version, outcome, actor) "
        "VALUES(lower(hex(randomblob(5))), '2026-10-12T06:00:00', 'acct-admin', 'verdict', 1, 'allowed', 'system')"
    ),
    "discovery_queries": (
        "INSERT INTO discovery_queries(created_at, kind, channel, purpose, account_id, policy_version, outcome) "
        "VALUES('2026-10-12T06:00:00', 'search', 'gnews', 'v1_day', 'acct-admin', 1, 'sent')"
    ),
}

# The journals with a retention (`docs/discovery/stage2/plan.md` §4): their
# purge lowers the count, and nothing lowers the highest id they ever handed out.
S1_JOURNALS = ("policy_sync_runs", "policy_decisions", "discovery_queries")
# Rewritten both ways by every synchronisation: never preserved.
S1_REGISTERS = ("policy_denylist", "policy_names")


def test_schema_s1_is_preserved_from_the_release_after_the_one_that_brought_it() -> None:
    """Plan §4: the release that brought S1 counted its six tables among the
    changing -- rows appear before its act -- and promised the move to the
    schema commit of the next wave. Versions of a brief are never deleted;
    a journal is purged by age, so its count is one the service lowers itself,
    while its growth is read from `sqlite_sequence`, which no purge lowers: the
    `MAX(id)` of an emptied journal would be `None`, and `N -> None` a loss."""

    changing = {name for name, _ in db_counters.CHANGING}
    preserved = {name for name, _ in db_counters.PRESERVED}

    assert "topic_briefs" in preserved
    assert "topic_briefs" not in db_counters.LOWERED_BY_USE
    for journal in S1_JOURNALS:
        assert journal in preserved and journal in db_counters.LOWERED_BY_USE
        assert f"{journal}_sequence" in preserved
        assert f"{journal}_sequence" not in db_counters.LOWERED_BY_USE
    assert set(S1_REGISTERS) <= changing
    assert set(S1_REGISTERS).isdisjoint(preserved)
    assert changing & set(S1_ROWS) == set(S1_REGISTERS)


def _released_s1(tmp_path: Path, rows: dict[str, int]) -> Path:
    """A live database of the release that brought S1, with some rows written since."""

    path = _migrated(tmp_path)
    for table, count in rows.items():
        for _ in range(count):
            _write(path, S1_ROWS[table])
    return path


def _baseline(path: Path, tmp_path: Path, capsys) -> Path:
    baseline = tmp_path / "before.json"
    assert main([str(path)]) == 0
    baseline.write_text(capsys.readouterr().out, encoding="utf-8")
    return baseline


def test_a_lost_version_of_a_brief_is_a_loss(tmp_path: Path, capsys) -> None:
    """A version carries the verdict it was given (POL-05) and is never deleted,
    so fewer rows is `shrank`, and a version saved between the backup and the
    act is growth."""

    path = _released_s1(tmp_path, {"topic_briefs": 1})
    baseline = _baseline(path, tmp_path, capsys)

    _write(
        path,
        "INSERT INTO topic_briefs(account_id, topic_slug, version, state, brief_json, origin, created_at, "
        "created_by, updated_at) VALUES('acct-admin', 'llm_and_agents', 2, 'pending_approval', '{}', 'edit', "
        "'2026-10-13T06:00:00', 'admin:alexa', '2026-10-13T06:00:00')",
    )
    assert main([str(path), "--compare", str(baseline)]) == 3
    assert "topic_briefs: 1 -> 2 (grew)" in capsys.readouterr().err

    _write(path, "DELETE FROM topic_briefs")
    assert main([str(path), "--compare", str(baseline)]) == 1
    lost = capsys.readouterr().err
    assert "topic_briefs: 1 -> 0 (shrank)" in lost[lost.index("LOST OR REWRITTEN:"):]


@pytest.mark.parametrize("journal", S1_JOURNALS)
def test_a_purged_journal_is_lowered_by_the_service_and_never_a_loss(tmp_path: Path, capsys, journal: str) -> None:
    """A case per journal. Its purge between the backup and the act lowers the
    count -- explained from the purge's log line, exit 4 -- and leaves its
    sequence where it was; a new row and a purge at once keep the count and
    grow the sequence. Emptied entirely, it is still exit 4, not 1."""

    path = _released_s1(tmp_path, {journal: 2})
    baseline = _baseline(path, tmp_path, capsys)
    before = json.loads(baseline.read_text(encoding="utf-8"))["preserved"]
    assert (before[journal], before[f"{journal}_sequence"]) == (2, 2)

    _write(path, f"DELETE FROM {journal} WHERE id = (SELECT MIN(id) FROM {journal})")
    _write(path, S1_ROWS[journal])
    assert main([str(path), "--compare", str(baseline)]) == 3
    report = capsys.readouterr().err
    assert f"{journal}_sequence: 2 -> 3 (grew)" in report
    assert f"  {journal}: " not in report

    _write(path, f"DELETE FROM {journal}")
    assert main([str(path), "--compare", str(baseline)]) == 4
    report = capsys.readouterr().err
    assert f"{journal}: 2 -> 0 (lowered)" in report[report.index("LOWERED"):]
    assert "LOST OR REWRITTEN" not in report


@pytest.mark.parametrize("journal", S1_JOURNALS)
def test_a_journal_that_starts_after_the_backup_grows(tmp_path: Path, capsys, journal: str) -> None:
    """A journal that never had a row has no line in `sqlite_sequence`; its
    first row, written between the backup and the act, is growth from zero,
    not `None -> 1`."""

    path = _released_s1(tmp_path, {})
    baseline = _baseline(path, tmp_path, capsys)
    assert json.loads(baseline.read_text(encoding="utf-8"))["preserved"][f"{journal}_sequence"] == 0

    _write(path, S1_ROWS[journal])
    assert main([str(path), "--compare", str(baseline)]) == 3
    report = capsys.readouterr().err
    assert f"{journal}_sequence: 0 -> 1 (grew)" in report
    assert f"{journal}: 0 -> 1 (grew)" in report


@pytest.mark.parametrize("journal", S1_JOURNALS)
def test_a_journal_whose_sequence_went_back_is_a_loss(tmp_path: Path, capsys, journal: str) -> None:
    """Nothing in the application lowers `sqlite_sequence`: an older copy put
    back, or the table rebuilt, does. That is the loss path."""

    path = _released_s1(tmp_path, {journal: 2})
    baseline = _baseline(path, tmp_path, capsys)

    _write(path, f"DELETE FROM {journal} WHERE id = (SELECT MAX(id) FROM {journal})")
    _write(path, "UPDATE sqlite_sequence SET seq = 1 WHERE name = ?", (journal,))
    assert main([str(path), "--compare", str(baseline)]) == 1
    lost = capsys.readouterr().err
    assert f"{journal}_sequence: 2 -> 1 (shrank)" in lost[lost.index("LOST OR REWRITTEN:"):]


@pytest.mark.parametrize("table", S1_REGISTERS)
def test_a_register_table_stays_among_the_changing(tmp_path: Path, capsys, table: str) -> None:
    """A synchronisation rewrites a register both ways, so its rows are an
    expected change in every release, never a verdict."""

    path = _released_s1(tmp_path, {table: 1})
    baseline = _baseline(path, tmp_path, capsys)

    _write(path, f"DELETE FROM {table}")
    assert main([str(path), "--compare", str(baseline)]) == 0
    report = capsys.readouterr().err
    assert f"  {table}: 1 -> 0\n" in report[report.index("changed as expected:"):]
    assert "LOST OR REWRITTEN" not in report


# --- Schema S2 of Discovery v2: four tables, expected to change in their release ---

# One row of each table, as the code of wave 2 writes one: the columns without
# a default and nothing else.
S2_ROWS: dict[str, str] = {
    "owner_sources": (
        "INSERT INTO owner_sources(account_id, topic_slug, url, host, state, origin, added_at, added_by, updated_at) "
        "VALUES('acct-admin', 'llm_and_agents', 'https://news.example.test/', 'news.example.test', 'candidate', "
        "'brief_example', '2026-10-13T06:00:00', 'system:catalog', '2026-10-13T06:00:00')"
    ),
    "discovery_runs": (
        "INSERT INTO discovery_runs(run_id, account_id, payer_account_id, mode, post_date, topic_slug, "
        "brief_version, policy_version, state, created_at, updated_at) VALUES('run-1', 'acct-admin', "
        "'acct-admin', 'shadow', '2026-10-13', 'llm_and_agents', 1, 1, 'planned', '2026-10-13T02:00:00', "
        "'2026-10-13T02:00:00')"
    ),
    "discovery_operations": (
        "INSERT INTO discovery_operations(purpose, account_id, payer_account_id, policy_version, created_at, "
        "updated_at) VALUES('run', 'acct-admin', 'acct-admin', 1, '2026-10-13T02:00:00', '2026-10-13T02:00:00')"
    ),
    "discovery_quota_days": (
        "INSERT INTO discovery_quota_days(account_id, local_day, mode, kind, used, updated_at) "
        "VALUES('acct-admin', '2026-10-13', 'all', 'search', 1, '2026-10-13T02:00:00')"
    ),
}


def test_schema_s2_is_counted_among_the_changing_in_the_release_that_brings_it() -> None:
    """Plan §4. Schema S3a (step DS-3.8a) moved `owner_sources` and the two
    journals to the preserved counters the service may lower, and kept the day
    counters changing. S3a's own tables are counted below."""

    changing = {name for name, _ in db_counters.CHANGING}
    preserved = {name for name, _ in db_counters.PRESERVED}
    assert "discovery_quota_days" in changing
    moved = {"owner_sources", "discovery_runs", "discovery_operations"}
    assert moved <= preserved
    assert moved <= db_counters.LOWERED_BY_USE
    assert moved.isdisjoint(changing)


@pytest.mark.parametrize("table", ["discovery_quota_days"])
def test_a_schema_s2_table_changes_as_expected_and_never_as_a_loss(tmp_path: Path, capsys, table: str) -> None:
    """A case per table. Absent before the release, empty after its first
    start; a row written before the act and the same row dropped again -- a
    purge, a source the owner removed, a new day -- are printed as expected
    changes and never decide the verdict."""

    path = _released_s1(tmp_path, {})
    _write(path, f"DROP TABLE {table}")
    baseline = _baseline(path, tmp_path, capsys)
    assert json.loads(baseline.read_text(encoding="utf-8"))["changing"][table] is None

    Database(str(path)).init_schema()
    after = counters(path)
    assert after["changing"][table] == 0
    assert table not in after["preserved"]

    _write(path, S2_ROWS[table])
    assert main([str(path), "--compare", str(baseline)]) == 0
    report = capsys.readouterr().err
    expected = report[report.index("changed as expected:"):]
    assert f"  {table}: None -> 1\n" in expected
    assert "LOST OR REWRITTEN" not in report
    assert "every preserved counter matches" in report

    _write(path, f"DELETE FROM {table}")
    assert counters(path)["changing"][table] == 0
    assert main([str(path), "--compare", str(baseline)]) == 0
    assert "LOST OR REWRITTEN" not in capsys.readouterr().err


# --- Schema S3a of Discovery v2: the shadow's comparisons, preserved from the release of schema S3 on ---

# A row of each table, as the shadow writes one (step DS-3.8b): the columns
# without a default and nothing else -- a failed day of a run, and a source of
# a list of v2. `{n}` makes each row its own under the tables' keys.
S3A_ROWS: dict[str, str] = {
    "discovery_shadow_comparisons": (
        "INSERT INTO discovery_shadow_comparisons(account_id, post_date, topic_slug, run_id, run_state, k, created_at) "
        "VALUES('acct-admin', '2026-10-1{n}', 'llm_and_agents', 'run-{n}', 'failed', 10, '2026-10-19T03:00:00')"
    ),
    "discovery_shadow_ratings": (
        "INSERT INTO discovery_shadow_ratings(comparison_id, list_side, position, source_url, source_host, title, "
        "excerpt, created_at) VALUES(1, 'v2', {n}, 'https://news.example.test/{n}', 'news.example.test', 'A title', '', "
        "'2026-10-19T03:00:00')"
    ),
}


def test_schema_s3a_is_preserved_from_the_release_after_the_one_that_brought_it() -> None:
    """Plan §4, clarification U-20: the release of S3a counted the comparisons
    and the sources of their lists among the changing -- they arrived with
    what writes them -- and the schema commit after it, S3 (step DS-4.1),
    preserves both counts. Nothing deletes either: they are the acceptance
    metric of G-S3, so a lower count is a loss, never among the lowered."""

    changing = {name for name, _ in db_counters.CHANGING}
    preserved = {name for name, _ in db_counters.PRESERVED}
    assert set(S3A_ROWS) <= preserved
    assert set(S3A_ROWS).isdisjoint(changing)
    assert set(S3A_ROWS).isdisjoint(db_counters.LOWERED_BY_USE)


@pytest.mark.parametrize("table", sorted(S3A_ROWS))
def test_a_lost_comparison_of_the_shadow_is_a_loss(tmp_path: Path, capsys, table: str) -> None:
    """A case per table: a day or a source of the shadow written between the
    backup and the act is growth; one gone is `shrank`, the loss path."""

    path = _released_s1(tmp_path, {})
    _write(path, S3A_ROWS[table].format(n=1))
    baseline = _baseline(path, tmp_path, capsys)
    assert json.loads(baseline.read_text(encoding="utf-8"))["preserved"][table] == 1

    _write(path, S3A_ROWS[table].format(n=2))
    assert main([str(path), "--compare", str(baseline)]) == 3
    assert f"{table}: 1 -> 2 (grew)" in capsys.readouterr().err

    _write(path, f"DELETE FROM {table}")
    assert main([str(path), "--compare", str(baseline)]) == 1
    lost = capsys.readouterr().err
    assert f"{table}: 1 -> 0 (shrank)" in lost[lost.index("LOST OR REWRITTEN:"):]


# --- Schema S3 of Discovery v2: the marks of the sources, expected to change in their release ---

# One row of the table, as the desk writes a mark (step DS-4.2): the columns
# without a default and nothing else -- «Не по теме…» with its reason.
S3_ROWS: dict[str, str] = {
    "discovery_feedback": (
        "INSERT INTO discovery_feedback(account_id, draft_id, run_id, post_date, topic_slug, brief_version, source_url, "
        "source_host, kind, reason, created_by, created_at) VALUES('acct-admin', 'draft-1', 'run-1', '2026-10-19', "
        "'llm_and_agents', 1, 'https://news.example.test/a', 'news.example.test', 'off_topic', 'off_topic', "
        "'moderator:editor', '2026-10-19T07:00:00')"
    ),
}


def test_schema_s3_is_counted_among_the_changing_in_the_release_that_brings_it() -> None:
    """Plan §4: the marks arrive with what writes them, so `None -> N` among the
    preserved would be a loss. No mark is ever deleted -- «Отменить» writes
    `withdrawn_at` -- so the schema commit after them preserves the count
    (step 5.2), never among the lowered."""

    changing = {name for name, _ in db_counters.CHANGING}
    preserved = {name for name, _ in db_counters.PRESERVED}
    assert set(S3_ROWS) <= changing
    assert set(S3_ROWS).isdisjoint(preserved)
    assert set(S3_ROWS).isdisjoint(db_counters.LOWERED_BY_USE)


@pytest.mark.parametrize("table", sorted(S3_ROWS))
def test_a_schema_s3_table_changes_as_expected_and_never_as_a_loss(tmp_path: Path, capsys, table: str) -> None:
    """A case per table: absent before the release, empty after its first
    start, its first rows an expected change that never decides the verdict."""

    path = _released_s1(tmp_path, {})
    _write(path, f"DROP TABLE {table}")
    baseline = _baseline(path, tmp_path, capsys)
    assert json.loads(baseline.read_text(encoding="utf-8"))["changing"][table] is None

    Database(str(path)).init_schema()
    after = counters(path)
    assert after["changing"][table] == 0
    assert table not in after["preserved"]

    _write(path, S3_ROWS[table])
    assert main([str(path), "--compare", str(baseline)]) == 0
    report = capsys.readouterr().err
    expected = report[report.index("changed as expected:"):]
    assert f"  {table}: None -> 1\n" in expected
    assert "LOST OR REWRITTEN" not in report
    assert "every preserved counter matches" in report
