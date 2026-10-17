"""The v2 adapter of the lab (step DS-3.10): a case through the product's own `app/discovery/*`, recorded and replayed.

A case of the fixture world (`scripts/discovery_lab/v2_fixture.py`, synthetic
articles on `.example` hosts) is recorded by `record-v2 --dry-run` through the
same recording transports a live case uses, and replayed from its records:
no network (`tests/conftest.py` refuses it and fails the test that tried), no
key, no money. What is held here: the case runs the product's run of a day
and its ranking (`DayRuns`, `RunScoring`) rather than any logic of its own;
its prompts hash the same on every replay, in any process, and their answers
are found by that hash; a missing answer fails a strict replay; the
recorded pool can be re-ranked by other parameters without a new answer; v1
and v2 are measured by the same functions; a live recording needs its flag,
the lab's keys, its budget and a confirmation; no key and no folder reaches
the disk.
"""

from __future__ import annotations

import ast
import gzip
import inspect
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from scripts.discovery_lab import FIXTURE_DAY, FIXTURE_LABELS_DIR, FIXTURE_TOPICS_FILE, REPO_ROOT
from scripts.discovery_lab.contract import ISSUE_TIMEZONE, load_topics, read_jsonl, validate_candidate_rows
from scripts.discovery_lab.env import LAB_SETTINGS, LAB_VARIABLES
from scripts.discovery_lab.errors import LabConfigError, ReplayMiss
from scripts.discovery_lab.exchanges import (
    EXCHANGE_FETCH,
    EXCHANGE_POLL,
    EXCHANGE_SEARCH,
    MODE_LIVE,
    ExchangeIndex,
    Outside,
    ReplaySearch,
    poll_key,
    request_key,
    search_request,
)
from scripts.discovery_lab.metrics import compute_scores, load_labels
from scripts.discovery_lab.model_answers import prompt_sha256
from scripts.discovery_lab.pipelines import Brief, candidate_rows, get_pipeline
from scripts.discovery_lab.pipelines import v2 as v2_module
from scripts.discovery_lab.pipelines.v2 import V2Pipeline, case_run_id, record_case
from scripts.discovery_lab.replay import load_day_inputs
from scripts.discovery_lab.run import main
from scripts.discovery_lab.storage import LabStore
from scripts.discovery_lab.v2_fixture import FixtureWorld

TOPICS = {topic.topic_id: topic for topic in load_topics(FIXTURE_TOPICS_FILE)}
TOPIC = "llm_and_agents"
BOTH = ("llm_and_agents", "mortgage_housing")


@pytest.fixture(scope="module")
def recording(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The fixture day of both topics, recorded once for the module: v1's dry run and v2's beside it."""

    root = tmp_path_factory.mktemp("lab-v2")
    common = ["--data-root", str(root), "--env-file", str(root / ".env.lab")]
    assert main([*common, "record", "--dry-run", "--topic", BOTH[0], "--topic", BOTH[1]]) == 0
    assert main([*common, "record-v2", "--dry-run", "--topic", BOTH[0], "--topic", BOTH[1]]) == 0
    return root


@pytest.fixture()
def root(recording: Path, tmp_path: Path) -> Path:
    """A copy of the recording a test may change."""

    copy = tmp_path / "lab"
    shutil.copytree(recording, copy)
    return copy


def store_of(root: Path) -> LabStore:
    return LabStore(root / "dry-run")


def replay(store: LabStore, topic_id: str = TOPIC, *, strict: bool = True, **options):
    inputs = load_day_inputs(store, FIXTURE_DAY, topic_id, strict_models=strict)
    return V2Pipeline(**options).run(inputs, Brief(topic=TOPICS[topic_id], day=FIXTURE_DAY))


def v2_model_records(store: LabStore, topic_id: str = TOPIC) -> list[tuple[str, dict]]:
    return [
        (path, record)
        for path, record in store.iter_records(FIXTURE_DAY, topic_id, channels=["model"])
        if record["request"]["pipeline"] == "v2"
    ]


# --- a case, offline --------------------------------------------------------------------------------


def test_a_case_of_a_synthetic_record_runs_through_the_products_day_offline(root: Path) -> None:
    store = store_of(root)
    exchanges = list(store.iter_records(FIXTURE_DAY, TOPIC, channels=["v2"]))
    assert {record["request"]["exchange"] for _path, record in exchanges} == {"search", "operation", "vector", "fetch"}

    result = replay(store)

    trace = result.trace
    assert (trace["state"], trace["mode"], result.failed) == ("ready", "replay", False)
    assert trace["codes"][:1] == ["claimed"] and "cutoff" in trace["codes"]
    selected = [item for item in result.ranked if item.selected]
    assert 0 < len(selected) <= 10 and result.ranked[: len(selected)] == selected
    rows = candidate_rows(result, pipeline="v2", topic_id=TOPIC, day=FIXTURE_DAY)
    validate_candidate_rows(rows, source="v2 replay")
    # The feed of the catalogue, the plan's search and `site:` to the site without a feed.
    assert {row["channel"] for row in rows} == {"feed", "search_deferred", "site_query"}
    assert any(row["text_chars"] and row["text_chars"] >= 500 for row in rows if row["selected"])
    assert [call["task"] for call in trace["model_calls"]][:2] == ["query_plan", "candidate_grades"]
    assert all(call["answered"] and call["record"] for call in trace["model_calls"])
    # The price is the product's ledger's, by the code's rates on the usage the answers carry.
    assert result.cost["search"] > 0 and result.cost["embeddings"] > 0 and result.cost["llm"] > 0
    assert trace["exchanges"]["misses"] == [] and trace["exchanges"]["used"] == len(exchanges)


def test_the_prompts_hash_the_same_and_their_answers_are_found_by_the_hash(root: Path) -> None:
    store = store_of(root)
    recorded = v2_model_records(store)
    for _path, record in recorded:
        request = record["request"]
        assert request["prompt_sha256"] == prompt_sha256(request["system_prompt"], request["user_prompt"])

    first, second = replay(store), replay(store)

    asked = [(call["task"], call["prompt_sha256"], call["record"]) for call in first.trace["model_calls"]]
    assert asked == [(record["request"]["task"], record["request"]["prompt_sha256"], path) for path, record in recorded]
    assert second.trace["model_calls"] == first.trace["model_calls"]
    assert candidate_rows(second, pipeline="v2", topic_id=TOPIC, day=FIXTURE_DAY) == candidate_rows(
        first, pipeline="v2", topic_id=TOPIC, day=FIXTURE_DAY
    )
    # The run's id is the case's: the grades are seeded by it (`run_id:pass:packet`).
    assert first.trace["run_id"] == case_run_id(TOPIC, FIXTURE_DAY)


def test_a_replay_in_another_process_asks_the_same_questions(root: Path) -> None:
    """Another process hashes its strings with another seed: a prompt that leaned on a set's order would miss."""

    common = ["--data-root", str(root), "--env-file", str(root / ".env.lab")]
    assert main([*common, "replay", "--dry-run", "--pipeline", "v2", "--run-id", "here"]) == 0
    env = {**os.environ, "PYTHONHASHSEED": "1729", "PYTHONIOENCODING": "utf-8"}
    completed = subprocess.run(
        [sys.executable, "-m", "scripts.discovery_lab.run", *common, "replay", "--dry-run", "--pipeline", "v2", "--run-id", "there"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    runs = root / "dry-run" / "runs"
    assert (runs / "there" / "candidates.jsonl").read_bytes() == (runs / "here" / "candidates.jsonl").read_bytes()


def test_a_missing_answer_fails_the_case_unless_the_replay_is_lenient(root: Path) -> None:
    store = store_of(root)
    grades = [path for path, record in v2_model_records(store) if record["request"]["task"] == "candidate_grades"]
    for path in grades:
        (store.day_dir(FIXTURE_DAY) / path).unlink()

    with pytest.raises(ReplayMiss, match="not recorded"):
        replay(store)

    lenient = replay(store, strict=False)
    assert lenient.trace["exchanges"]["misses"] and lenient.trace["exchanges"]["misses"][0].startswith("chat candidate_grades")
    # The product's own degradation: the ranking goes without the model's grades.
    assert "grades_unavailable" in lenient.trace["reasons"]


def test_a_fetch_not_recorded_is_a_miss_as_well(root: Path) -> None:
    store = store_of(root)
    pages = [
        path
        for path, record in store.iter_records(FIXTURE_DAY, TOPIC, channels=["v2"])
        if record["request"]["exchange"] == EXCHANGE_FETCH and record["request"]["kind"] == "page"
    ]
    (store.day_dir(FIXTURE_DAY) / pages[0]).unlink()
    with pytest.raises(ReplayMiss, match="exchanges not recorded"):
        replay(store)


# --- the selection is the product's --------------------------------------------------------------------


def test_the_selection_is_the_products_own(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.discovery.runs import DayRuns
    from app.discovery.scoring import RunScoring

    ranked_by_product: list = []
    cut: list[int] = []
    original_rank, original_cutoffs = RunScoring.rank, DayRuns.cutoffs

    def rank(self, run, store, entries, now):
        found = original_rank(self, run, store, entries, now)
        ranked_by_product.append(found)
        return found

    def cutoffs(self, deadline):
        report = original_cutoffs(self, deadline)
        cut.append(sum(report.values()))
        return report

    monkeypatch.setattr(RunScoring, "rank", rank)
    monkeypatch.setattr(DayRuns, "cutoffs", cutoffs)

    result = replay(store_of(root))

    (ranked,) = ranked_by_product
    assert sum(cut) == 1
    assert [item.document.url for item in result.ranked if item.selected] == [entry.url for entry in ranked.selected]
    assert result.trace["selection"] == ranked.counters


def test_the_adapter_holds_no_arithmetic_of_the_selection() -> None:
    """`pipelines/v2.py` reads the ranking's parameters and profile, never its formula, MMR or stories."""

    tree = ast.parse(Path(v2_module.__file__).read_text(encoding="utf-8"))
    imported = {
        (node.module, alias.name) for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) for alias in node.names
    }
    used = {
        node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "ranking"
    }
    allowed = {"params_from", "store_params", "store_profile", "DEFAULT_SOURCES", "seeded_mark"}
    assert {name for module, name in imported if module == "app.discovery.ranking"} <= allowed
    assert used <= allowed
    assert not any(module in ("app.discovery.stories", "app.discovery.scoring") for module, _name in imported)
    assert ("app.discovery.runs", "DayRuns") in imported


def test_the_lab_seams_are_still_the_products() -> None:
    """If this fails, the product changed how a run is named or a plan's prompt is fenced: follow it in `pipelines/v2.py`."""

    from app.discovery import planner, runs

    assert inspect.ismodule(runs.uuid) and "uuid.uuid4()" in inspect.getsource(runs.DayRuns._claim)
    assert callable(planner.new_mark) and "new_mark()" in inspect.getsource(planner.QueryPlanner._ask)
    parameters = set(inspect.signature(runs.DayRuns.__init__).parameters)
    assert {"planner", "search_client", "fetcher_factory", "extractor_factory", "chat", "embeddings", "clock", "monotonic"} <= parameters


def test_the_recorded_pool_is_reranked_by_other_parameters_without_a_new_answer(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.discovery.scoring import RunScoring

    seen: list[float] = []
    original = RunScoring.rank

    def rank(self, run, store, entries, now):
        seen.append(self.params().mmr_lambda)
        return original(self, run, store, entries, now)

    monkeypatch.setattr(RunScoring, "rank", rank)
    store = store_of(root)

    default = replay(store)
    reranked = replay(store, rank_params={"mmr_lambda": "0.5", "weight_r": "0.6", "weight_c": "0.0"}, label="v2-r60")

    assert seen == [0.7, 0.5]
    assert reranked.label == "v2-r60" and reranked.trace["exchanges"]["misses"] == []
    assert reranked.trace["model_calls"] == default.trace["model_calls"]
    with pytest.raises(LabConfigError, match="label"):
        V2Pipeline(rank_params={"mmr_lambda": "0.5"})
    with pytest.raises(LabConfigError, match="mmr_lambda"):
        V2Pipeline(rank_params={"mmr_lambda": "2"}, label="v2-bad")
    assert get_pipeline("v2", depth=5).depth == 5


def test_v1_and_v2_are_measured_by_the_same_functions(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    common = ["--data-root", str(root), "--env-file", str(root / ".env.lab")]
    assert main([*common, "replay", "--dry-run", "--pipeline", "v1", "--pipeline", "v2", "--run-id", "both"]) == 0
    run_dir = root / "dry-run" / "runs" / "both"
    rows = read_jsonl(run_dir / "candidates.jsonl")
    assert {row["pipeline"] for row in rows} == {"v1", "v2"}
    scores = compute_scores(rows, read_jsonl(run_dir / "traces.jsonl"), load_labels(FIXTURE_LABELS_DIR), list(TOPICS.values()))
    v2_scores = [score for score in scores if score.pipeline == "v2"]
    assert len(v2_scores) == 2 and all(score.values["precision"] is not None and score.values["cost_rub"] > 0 for score in v2_scores)

    capsys.readouterr()
    assert main([*common, "metrics", "--dry-run", "--run", "both", "--bootstrap", "50"]) == 0
    report = capsys.readouterr().out
    assert "| v2 | 2 |" in report and "## Paired: v2 - v1" in report


# --- recording ----------------------------------------------------------------------------------------


def test_a_dry_run_records_the_same_bytes_again(recording: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    common = ["--data-root", str(recording), "--env-file", str(tmp_path / ".env.lab")]
    capsys.readouterr()
    assert main([*common, "record-v2", "--dry-run", "--topic", TOPIC]) == 0
    assert f"{FIXTURE_DAY}/{TOPIC}: 0 records written; run ready" in capsys.readouterr().out


def test_a_recording_keeps_no_key_and_no_folder(tmp_path: Path) -> None:
    """The keys travel in headers and the folder in bodies and model URIs: neither is in a record, and a replay
    with other keys -- the lab's words that open nothing -- finds every answer."""

    deepseek, yandex, folder = "sk-lab-0123456789abcdef", "AQVNlab0123456789abcdefghij", "b1glabfolder00042"
    topic = TOPICS[TOPIC]
    world = FixtureWorld(topic, FIXTURE_DAY)
    fixture = world.outside()
    outside = Outside(
        chat=fixture.chat,
        search_post=fixture.search_post,
        search_get=fixture.search_get,
        vectors=fixture.vectors,
        web=fixture.web,
        keys=(deepseek, yandex, folder),
    )
    store = LabStore(tmp_path / "lab")
    recorded, sink = record_case(
        store, Brief(topic=topic, day=FIXTURE_DAY), outside, mode=MODE_LIVE, session="20261017T120000Z", secrets=(deepseek, yandex)
    )
    assert sink.errors == [] and sink.written > 0 and not recorded.failed
    for path in (tmp_path / "lab").rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            text = gzip.decompress(data) if path.suffix == ".gz" else data
            for value in (deepseek, yandex, folder):
                assert value.encode() not in text, path.name

    replayed = replay(store)
    assert candidate_rows(replayed, pipeline="v2", topic_id=TOPIC, day=FIXTURE_DAY) == candidate_rows(
        recorded, pipeline="v2", topic_id=TOPIC, day=FIXTURE_DAY
    )


def test_a_live_recording_needs_its_flag_the_keys_the_budget_and_a_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.discovery_lab import run as run_module

    data = tmp_path / "lab"
    env_file = tmp_path / ".env.lab"
    common = ["--data-root", str(data), "--env-file", str(env_file)]
    topics = ["--topics", str(FIXTURE_TOPICS_FILE), "--topic", TOPIC, "--day", FIXTURE_DAY]
    for name in (*LAB_VARIABLES, *LAB_SETTINGS):
        monkeypatch.delenv(name, raising=False)  # whatever the lab machine has set
    monkeypatch.setattr(run_module, "_moscow_now", lambda: datetime(2026, 10, 17, 12, 0, tzinfo=ISSUE_TIMEZONE))

    assert main([*common, "record-v2", *topics]) == 2
    assert main([*common, "record-v2", "--dry-run", "--live", *topics]) == 2
    assert main([*common, "record-v2", "--live", *topics]) == 2
    assert "DEEPSEEK_LAB_API_KEY" in capsys.readouterr().err

    env_file.write_bytes(b"DEEPSEEK_LAB_API_KEY=sk-lab-0123456789abcdef\nYC_LAB_API_KEY=AQVNlab0123456789abcdef\nYC_LAB_FOLDER_ID=b1glab\n")
    assert main([*common, "record-v2", "--live", *topics]) == 3  # no budget: no paid call at all
    assert main([*common, "record-v2", "--live", "--budget-rub", "100", *topics]) == 2
    assert "nothing was sent" in capsys.readouterr().out

    monkeypatch.setattr(run_module, "_moscow_now", lambda: datetime(2026, 10, 17, 6, 30, tzinfo=ISSUE_TIMEZONE))
    assert main([*common, "record-v2", "--live", "--budget-rub", "100", "--yes", *topics]) == 2
    assert "production's window" in capsys.readouterr().err
    assert not (data / FIXTURE_DAY).exists()


# --- the transports -------------------------------------------------------------------------------------


def _record(exchange: str, key: str, occurrence: int, body: bytes, *, session: str = "s2", **request) -> tuple[str, dict]:
    record = {
        "channel": "v2",
        "request": {"exchange": exchange, "key": key, "occurrence": occurrence, "session": session, **request},
        "response": {"status": 200, "body_encoding": "utf-8", "body": body.decode("utf-8")},
        "meta": {},
    }
    return f"t/v2/{occurrence:03d}-{session}.json.gz", record


def test_the_same_request_again_is_its_next_recording() -> None:
    url = "https://searchapi.example/v2/web/searchAsync"
    body = {"query": {"queryText": "ипотека"}, "folderId": "b1g-anything"}
    submit = request_key(EXCHANGE_SEARCH, search_request(url, body))
    polls = poll_key(submit, 1)
    records = [
        _record(EXCHANGE_SEARCH, submit, 1, b'{"id": "op-old", "done": false}', session="s1"),
        _record(EXCHANGE_SEARCH, submit, 1, b'{"id": "op-1", "done": false}'),
        _record(EXCHANGE_POLL, polls, 1, b'{"done": false}'),
        _record(EXCHANGE_POLL, polls, 2, b'{"done": true}'),
    ]
    index = ExchangeIndex(records)
    search = ReplaySearch(index)
    # Another folder asks the same: the folder is no part of the question.
    other = {"query": {"queryText": "ипотека"}, "folderId": "b1g-other"}
    assert json.loads(search.post(url, json.dumps(other).encode(), max_bytes=1, timeout=1, headers={}))["id"] == "op-1"
    operation = "https://operation.example/operations/op-1"
    assert search.get(operation, max_bytes=1, timeout=1, headers={}) == b'{"done": false}'
    assert search.get(operation, max_bytes=1, timeout=1, headers={}) == b'{"done": true}'
    with pytest.raises(ReplayMiss):
        search.get(operation, max_bytes=1, timeout=1, headers={})
    assert index.session == "s2" and len(index.misses) == 1


def test_a_live_case_goes_on_the_journal_by_the_products_ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """The live path of `record-v2` with the outside replaced by the fixture world: no network, the journal as live."""

    from scripts.discovery_lab import run as run_module
    from scripts.discovery_lab.costs import CostJournal

    for name in (*LAB_VARIABLES, *LAB_SETTINGS):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(run_module, "_moscow_now", lambda: datetime(2026, 10, 17, 12, 0, tzinfo=ISSUE_TIMEZONE))
    asked: list[str] = []

    def outside(env):
        asked.append(env.secret("DEEPSEEK_LAB_API_KEY").reveal())
        return FixtureWorld(TOPICS[TOPIC], FIXTURE_DAY).outside()

    monkeypatch.setattr(v2_module, "live_outside", outside)
    env_file = tmp_path / ".env.lab"
    env_file.write_bytes(b"DEEPSEEK_LAB_API_KEY=sk-lab-0123456789abcdef\nYC_LAB_API_KEY=AQVNlab0123456789abcdef\nYC_LAB_FOLDER_ID=b1glab\n")
    data = tmp_path / "lab"
    common = ["--data-root", str(data), "--env-file", str(env_file)]
    topics = ["--topics", str(FIXTURE_TOPICS_FILE), "--topic", TOPIC, "--day", FIXTURE_DAY]

    assert main([*common, "record-v2", "--live", "--yes", "--budget-rub", "100", *topics]) == 0

    assert asked == ["sk-lab-0123456789abcdef"]
    rows = CostJournal(data / "costs.jsonl").rows()
    assert rows and {(row["role"], row["experiment"]) for row in rows} == {("11", "v2")}
    assert {row["provider"] for row in rows} == {"yandexsearch", "yandexai", "deepseek"}
    replayed = replay(LabStore(data))
    assert round(sum(row["rub"] for row in rows), 4) == round(replayed.cost["total"], 4)
    (session,) = {record["request"]["session"] for _path, record in LabStore(data).iter_records(FIXTURE_DAY, TOPIC, channels=["v2"])}
    assert session != "dry-run"


def test_a_day_with_no_run_is_a_failed_case(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """No run on a Saturday (`day_decision`): the case says so and produces nothing."""

    common = ["--data-root", str(tmp_path / "lab"), "--env-file", str(tmp_path / ".env.lab")]
    assert main([*common, "record-v2", "--dry-run", "--topic", TOPIC, "--day", "2026-10-10"]) == 1
    assert "run no_run_day" in capsys.readouterr().out
