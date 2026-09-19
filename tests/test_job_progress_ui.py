"""The console's side of job progress: the words, the poll, the recovery.

`createJobTracker` runs under node with `fetch` and the DOM replaced: a
progress block is three fake elements, the service is a list of snapshots
handed out in order.
"""

from __future__ import annotations

import json

import pytest

from tests import _frontend as fe

pytestmark = pytest.mark.usefixtures("_node")


@pytest.fixture(scope="module")
def _node() -> None:
    fe.require_node()


def _slice() -> str:
    script = fe.script()
    body = fe.function_body(script, "function createSurfaceProgress(", "function createSurfacePanel(")
    return body.replace("const JOB_POLL_MS = 2000;", "const JOB_POLL_MS = 5;")


def _harness(snapshots: list[dict | None]) -> str:
    return (
        "const I18N = { ru: {} };\n"
        "function t(key, vars) { return vars ? key + ':' + JSON.stringify(vars) : key; }\n"
        "class ApiError extends Error { constructor(status, detail) { super(detail); this.status = status; } }\n"
        "const elements = {};\n"
        "function fakeElement(id) { return { id, textContent: '', hidden: true, max: 1, value: 0,"
        " attrs: {}, classes: new Set(),"
        " classList: { toggle(name, on) { on ? this.owner.classes.add(name) : this.owner.classes.delete(name); },"
        " remove(...names) { names.forEach((n) => this.owner.classes.delete(n)); },"
        " contains(name) { return this.owner.classes.has(name); } },"
        " removeAttribute(name) { delete this.attrs[name]; this.value = null; } }; }\n"
        "globalThis.document = { hidden: false, listeners: {},"
        " getElementById(id) { if (!elements[id]) { elements[id] = fakeElement(id); elements[id].classList.owner = elements[id]; } return elements[id]; },"
        " addEventListener(name, fn) { this.listeners[name] = fn; } };\n"
        f"const snapshots = {json.dumps(snapshots)};\n"
        "const calls = [];\n"
        "async function apiFetch(url) { calls.push(url); const next = snapshots.shift();"
        " if (next === null) throw new ApiError(404, 'job not found');"
        " if (next === undefined) throw new ApiError(404, 'job not found');"
        " return url.includes('/active') ? { jobs: next ? [next] : [] } : next; }\n"
        + _slice()
        + "\nconst view = createProgressBlock({ block: 'b', label: 'l', bar: 'p', meta: 'm' });\n"
        "const tracker = createJobTracker(view);\n"
        "const el = (id) => elements[id];\n"
    )


def _job(**overrides: object) -> dict:
    base = {
        "kind": "generate", "entity_key": "2026-09-19", "status": "running", "stage": "review",
        "stage_index": 3, "stage_total": 8, "round": 2, "rounds": 3, "percent": 41,
        "eta_seconds": 130, "elapsed_seconds": 95, "error": "", "result": {},
    }
    base.update(overrides)
    return base


def test_the_words_name_the_stage_the_round_the_step_and_an_estimated_percent() -> None:
    script = _harness([]) + """
console.log(JSON.stringify([
  describeJob(null),
  describeJob(%s),
  describeJob(%s),
  describeJob(%s),
]));
""" % (
        json.dumps(_job()),
        json.dumps(_job(status="done", elapsed_seconds="200")),
        json.dumps(_job(status="failed", error="feed is down")),
    )
    starting, running, done, failed = json.loads(fe.run_node(script))
    assert starting == {"text": "jobs.starting", "meta": ""}
    assert running["text"] == (
        'jobs.stage.review · jobs.round:{"round":2,"rounds":3} · jobs.step:{"index":4,"total":8}'
    )
    assert running["meta"] == 'jobs.percent:{"percent":41} · jobs.etaMinutes:{"minutes":2}'
    assert done == {"text": "jobs.done", "meta": 'jobs.elapsedMinutes:{"minutes":3}'}
    assert failed == {"text": 'jobs.failed:{"error":"feed is down"}', "meta": ""}


def test_a_generation_is_found_by_kind_then_followed_by_key_to_the_end() -> None:
    script = _harness([
        _job(stage="sources", stage_index=0, percent=3),
        _job(stage="write", stage_index=2, percent=30),
        _job(status="done", percent=100, result={"draft_id": "d-9"}),
    ]) + """
tracker.watch("generate", "");
const request = new Promise((resolve) => setTimeout(resolve, 40));
request.then(async () => {
  const job = await tracker.finish(false);
  console.log(JSON.stringify({
    calls, job: job && job.status, result: job && job.result,
    label: el('l').textContent, meta: el('m').textContent, value: el('p').value,
    done: el('b').classes.has('is-done'), hidden: el('b').hidden,
  }));
});
"""
    out = json.loads(fe.run_node(script))
    assert out["calls"][0] == "/api/moderation/jobs/active?kind=generate"
    assert out["calls"][1] == "/api/moderation/jobs/generate/2026-09-19"
    assert out["job"] == "done"
    assert out["result"] == {"draft_id": "d-9"}
    assert out["label"] == "jobs.done"
    assert out["value"] == 100
    assert out["done"] is True
    assert out["hidden"] is False


def test_a_request_lost_on_the_wire_is_followed_until_the_job_ends() -> None:
    script = _harness([
        _job(stage="write", stage_index=2, percent=30),
        _job(stage="cover", stage_index=6, percent=80),
        _job(status="done", percent=100, result={"draft_id": "d-9"}),
    ]) + """
tracker.watch("regenerate", "d-1");
(async () => {
  await new Promise((resolve) => setTimeout(resolve, 8));
  const job = await tracker.finish(true);
  console.log(JSON.stringify({ status: job.status, calls: calls.length, label: el('l').textContent }));
})();
"""
    out = json.loads(fe.run_node(script))
    assert out["status"] == "done"
    assert out["calls"] == 3
    assert out["label"] == "jobs.done"


def test_no_record_means_the_request_is_the_truth_and_the_block_clears() -> None:
    script = _harness([None]) + """
tracker.watch("review", "d-1");
(async () => {
  const job = await tracker.finish(false);
  console.log(JSON.stringify({ job, hidden: el('b').hidden }));
})();
"""
    assert json.loads(fe.run_node(script)) == {"job": None, "hidden": True}


def test_polling_pauses_while_the_tab_is_hidden_and_resumes_after() -> None:
    script = _harness([
        _job(stage="write", stage_index=2, percent=30),
        _job(stage="cover", stage_index=6, percent=80),
        _job(status="done", percent=100),
    ]) + """
document.hidden = true;
tracker.watch("regenerate", "d-1");
(async () => {
  await new Promise((resolve) => setTimeout(resolve, 30));
  const whileHidden = calls.length;
  document.hidden = false;
  document.listeners.visibilitychange();
  await new Promise((resolve) => setTimeout(resolve, 40));
  console.log(JSON.stringify({ whileHidden, after: calls.length, label: el('l').textContent }));
})();
"""
    out = json.loads(fe.run_node(script))
    assert out["whileHidden"] == 0
    assert out["after"] == 3
    assert out["label"] == "jobs.done"


def test_the_desk_actions_open_their_jobs(document: str = "") -> None:
    script = fe.script()
    desk = fe.function_body(script, "async function submitModeration(", "async function submitPublishNow(")
    assert "trackJob(deskJobs, jobKind, selectedDraftId, send" in desk
    generate = fe.function_body(script, "async function generateDraftNow(", "async function submitPublishNow(")
    assert 'generateJobs, "generate", ""' in generate
    digest = fe.function_body(script, "async function submitDigestAction(", "// --- Spend")
    assert 'trackJob(digestJobs, "digest_" + jobKind, selectedDigestKey, send)' in digest
    assert 'jobKind: "edit_apply"' in script and 'jobKind: "digest_edit_apply"' in script
    assert 'surfaceEditJobs, "surface_adapt", jobKey' in script
    html = fe.index()
    for prefix in ("desk", "digest", "generate"):
        assert f'id="{prefix}Progress" hidden' in html
        assert f'id="{prefix}ProgressBar"' in html
        assert f'id="{prefix}ProgressMeta"' in html


def test_a_keyless_job_learns_its_key_from_the_response() -> None:
    """The day's generation opens under its `post_date`, which the console
    learns only from the response; a job that finished before the first
    poll is no longer in the active list, so `finish` reads it by key."""

    script = _harness([
        _job(status="done", percent=100, result={"draft_id": "d-9"}),
    ]) + """
tracker.watch("generate", "");
(async () => {
  tracker.setKey("2026-09-19");
  const job = await tracker.finish(false);
  console.log(JSON.stringify({ calls, status: job && job.status, label: el('l').textContent }));
})();
"""
    out = json.loads(fe.run_node(script))
    assert out["calls"] == ["/api/moderation/jobs/generate/2026-09-19"]
    assert out["status"] == "done"
    assert out["label"] == "jobs.done"
