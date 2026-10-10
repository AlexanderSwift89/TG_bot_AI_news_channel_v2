"""The in-memory record of a long job: stages, an honest percent, a result.

The console draws a bar from this; what it must never do is reach the end
before the answer, go backwards, or lose the result of a request a proxy cut.
"""

from __future__ import annotations

import threading

import pytest

from app import job_progress as jp


def _registry() -> jp.JobRegistry:
    return jp.JobRegistry()


def test_stages_advance_in_order_and_skipped_ones_count_as_done() -> None:
    registry = _registry()
    job = registry.start("generate", "2026-09-19", jp.STAGES_GENERATE, provider="deepseek")
    assert job.status == "running"
    assert job.stage == ""
    registry.advance(job, jp.STAGE_SOURCES)
    registry.advance(job, jp.STAGE_WRITE)  # `select` never reported: a local stub skipped it
    assert job.stage == jp.STAGE_WRITE
    assert job.stage_index == 2
    assert jp.STAGE_SELECT in job.durations
    # An earlier stage reported again (the editor sends the writer back) does not rewind.
    registry.advance(job, jp.STAGE_SOURCES)
    assert job.stage == jp.STAGE_WRITE


def test_percent_is_capped_below_the_stage_end_and_never_decreases() -> None:
    registry = _registry()
    job = registry.start("generate", "k", jp.STAGES_GENERATE, provider="deepseek")
    registry.advance(job, jp.STAGE_WRITE)
    start = job.stage_started_at
    total = sum(job.expected.values())
    done = job.expected[jp.STAGE_SOURCES] + job.expected[jp.STAGE_SELECT]
    ceiling = 100 * (done + job.expected[jp.STAGE_WRITE] * jp.CURRENT_STAGE_CAP) / total
    last = -1
    for seconds in (0, 10, 45, 100, 1000):
        percent = job.percent(now=start + seconds)
        assert percent >= last
        assert percent <= round(ceiling)
        last = percent
    assert job.percent(now=start + 1000) == round(ceiling)
    assert job.eta_seconds(now=start + 1000) > 0


def test_a_finished_job_is_complete_and_keeps_its_result() -> None:
    registry = _registry()
    job = registry.start("generate", "k", jp.STAGES_GENERATE)
    registry.advance(job, jp.STAGE_SAVE)
    registry.finish(job, result={"draft_id": "d-1"})
    snapshot = registry.get("generate", "k")
    assert snapshot is not None
    assert snapshot["status"] == "done"
    assert snapshot["percent"] == 100
    assert snapshot["eta_seconds"] == 0
    assert snapshot["result"] == {"draft_id": "d-1"}
    assert registry.active() == []


def test_an_exception_marks_the_job_failed_with_its_text() -> None:
    registry = _registry()
    with pytest.raises(ValueError):
        with jp.job_progress(registry, "regenerate", "d-2", jp.STAGES_GENERATE) as job:
            jp.report_stage(jp.STAGE_SOURCES)
            assert job is jp.current_job()
            raise ValueError("feed is down")
    snapshot = registry.get("regenerate", "d-2")
    assert snapshot["status"] == "failed"
    assert snapshot["error"] == "feed is down"
    assert snapshot["stage"] == jp.STAGE_SOURCES
    assert jp.current_job() is None


def test_prompt_kinds_map_onto_stages_and_rounds() -> None:
    registry = _registry()
    with jp.job_progress(registry, "generate", "k", jp.STAGES_GENERATE, rounds=3) as job:
        jp.report_prompt("topic_selection")
        assert job.stage == jp.STAGE_SELECT
        jp.report_prompt("post_summary")
        jp.report_prompt("editorial_review", round=1)
        jp.report_prompt("editorial_revision", round=1)
        jp.report_prompt("editorial_review", round=2)
        assert (job.stage, job.round, job.rounds) == (jp.STAGE_REVIEW, 2, 3)
        jp.report_prompt("unknown_kind")  # nothing the console names: ignored
        assert job.stage == jp.STAGE_REVIEW
        jp.report_prompt("image_generation")
        assert job.stage == jp.STAGE_COVER
        assert job.round == 0
        jp.set_result(draft_id="d-3")
    assert registry.get("generate", "k")["result"] == {"draft_id": "d-3"}


def test_reports_outside_a_job_are_no_ops() -> None:
    jp.report_stage(jp.STAGE_WRITE)
    jp.report_prompt("post_summary")
    jp.set_result(draft_id="x")
    assert jp.current_job() is None


def test_the_median_of_past_runs_replaces_the_default() -> None:
    registry = _registry()
    assert registry.expected_seconds("deepseek", jp.STAGE_WRITE) == jp.DEFAULT_STAGE_SECONDS[jp.STAGE_WRITE]
    assert registry.expected_seconds("local", jp.STAGE_WRITE) < 2
    for seconds in (10.0, 30.0, 20.0):
        registry._record_duration("deepseek", jp.STAGE_WRITE, seconds)
    assert registry.expected_seconds("deepseek", jp.STAGE_WRITE) == 20.0
    # Only the last five count.
    for seconds in (100.0,) * 5:
        registry._record_duration("deepseek", jp.STAGE_WRITE, seconds)
    assert registry.expected_seconds("deepseek", jp.STAGE_WRITE) == 100.0


def test_finished_jobs_leave_after_the_ttl(monkeypatch) -> None:
    registry = _registry()
    job = registry.start("generate", "old", jp.STAGES_GENERATE)
    registry.finish(job)
    assert registry.get("generate", "old") is not None
    monkeypatch.setattr(jp, "FINISHED_TTL_SECONDS", -1.0)
    assert registry.get("generate", "old") is None


def test_a_status_read_does_not_wait_for_the_job() -> None:
    """The registry's lock is its own: a job blocked inside a model call holds
    nothing the reader needs."""

    registry = _registry()
    entered = threading.Event()
    release = threading.Event()

    def run() -> None:
        with jp.job_progress(registry, "generate", "k", jp.STAGES_GENERATE):
            jp.report_stage(jp.STAGE_WRITE)
            entered.set()
            release.wait(timeout=10)

    worker = threading.Thread(target=run)
    worker.start()
    assert entered.wait(timeout=5)
    snapshot = registry.get("generate", "k")
    release.set()
    worker.join(timeout=5)
    assert snapshot["status"] == "running"
    assert snapshot["stage"] == jp.STAGE_WRITE
    assert registry.get("generate", "k")["status"] == "done"


def test_two_owners_jobs_of_one_day_do_not_overwrite_each_other() -> None:
    """A day's generation is keyed by its date, and two owners generate the
    same day. Each record is filed under its owner, so the second does not
    replace the first, and a read names whose records it may see."""

    registry = _registry()
    one = registry.start("generate", "2026-10-12", jp.STAGES_GENERATE, owner="acc-one")
    registry.start("generate", "2026-10-12", jp.STAGES_GENERATE, owner="acc-two")
    registry.finish(one, result={"draft_id": "d-one"})

    assert registry.get("generate", "2026-10-12", owners={"acc-one"})["result"] == {"draft_id": "d-one"}
    assert registry.get("generate", "2026-10-12", owners={"acc-two"})["status"] == "running"
    assert registry.get("generate", "2026-10-12", owners={"acc-three"}) is None
    assert [job["status"] for job in registry.active(owners={"acc-two"})] == ["running"]
    assert registry.active(owners={"acc-one"}) == []
    # No filter is everybody's records (the administrator's `?owner=all`).
    assert len(registry.active()) == 1


def test_a_job_is_filed_under_the_account_that_pays_for_it() -> None:
    """Every desk opens its job inside the owner's bill (`owner_generation`),
    so the job takes its owner from there and no desk has to pass one."""

    from app.usage_tracking import usage_account

    registry = _registry()
    with usage_account("acc-one"), jp.job_progress(registry, "review", "d-9", jp.STAGES_REVIEW) as job:
        assert job.owner_account_id == "acc-one"
    assert registry.get("review", "d-9", owners={"acc-one"})["status"] == "done"
    assert registry.get("review", "d-9", owners={"acc-two"}) is None


def test_a_manual_adaptation_is_a_job_keyed_by_surface_and_material(
    surface_service, max_surface: str, approved_draft,
) -> None:
    """The version editor's bar was indeterminate: a manual "Adapt" is one
    model round trip with editorial rounds inside, and now it is a job of
    kind `surface_adapt` under `<entity_kind>/<entity_key>/<surface_id>`."""

    surface_service.surfaces.adapt(
        surface_id=max_surface, entity_kind="post",
        entity_key=approved_draft.draft_id, actor="moderator",
    )
    key = f"post/{approved_draft.draft_id}/{max_surface}"
    snapshot = surface_service.jobs.get("surface_adapt", key)
    assert snapshot is not None
    assert snapshot["status"] == "done"
    assert snapshot["stages"] == list(jp.STAGES_SURFACE_ADAPT)
