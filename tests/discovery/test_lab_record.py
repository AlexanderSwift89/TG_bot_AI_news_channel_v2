"""The recorder and the CLI: the dry run end to end, failures, refusals, no secrets, no network."""

from __future__ import annotations

import gzip
import os
import socket
import subprocess
import sys
from pathlib import Path
from urllib.error import URLError

import pytest

from scripts.discovery_lab import FIXTURE_DAY, FIXTURE_TOPICS_FILE, REPO_ROOT
from scripts.discovery_lab.contract import load_topics, read_jsonl, validate_candidate_rows
from scripts.discovery_lab.costs import CostJournal
from scripts.discovery_lab.env import load_lab_env
from scripts.discovery_lab.errors import BudgetStop, ChannelNotImplemented, MissingLabCredentials
from scripts.discovery_lab.record import Recorder
from scripts.discovery_lab.retrieval import ChannelRequest, RawExchange, get_channel
from scripts.discovery_lab.run import main
from scripts.discovery_lab.storage import LabStore

TOPIC = load_topics(FIXTURE_TOPICS_FILE)[0]
SECRET = "AQVN-lab-key-0123456789abcdef"


class FakeChannel:
    """A live-looking channel whose fetch is scripted: no network."""

    name = "search_deferred"
    cost_category = "search"

    def __init__(self, outcomes, *, paid: bool = False, required_env: tuple[str, ...] = ()) -> None:
        self.outcomes = list(outcomes)
        self.paid = paid
        self.required_env = required_env
        self.fetched = 0

    def plan(self, topic, day):
        return [
            ChannelRequest(
                channel=self.name,
                url=f"https://search.example/v2/web/search?query=q{index}&apikey={SECRET}",
                method="POST",
                headers={"Authorization": f"Api-Key {SECRET}", "Content-Type": "application/json"},
                body={"query": f"q{index}"},
                meta={"query": f"q{index}"},
            )
            for index in range(len(self.outcomes))
        ]

    def estimate_rub(self, request):
        return 0.03

    def fetch(self, request, env):
        self.fetched += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def parse(self, record, path):
        return []


@pytest.fixture()
def secret_env(tmp_path: Path):
    path = tmp_path / ".env.lab"
    path.write_bytes(f"YC_LAB_FOLDER_ID=b1g-lab\nYC_LAB_API_KEY={SECRET}\n".encode())
    return load_lab_env(path, environ={})


def test_the_network_is_closed_in_lab_tests(no_network) -> None:
    with pytest.raises(RuntimeError, match="network access"):
        socket.create_connection(("example.com", 443), timeout=1)
    with pytest.raises(RuntimeError, match="network access"):
        socket.getaddrinfo("example.com", 443)
    assert no_network.take() == ["getaddrinfo('example.com', 443)"] * 2


def test_dry_run_records_replays_and_measures_offline(lab_root: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    common = ["--data-root", str(lab_root), "--env-file", str(tmp_path / ".env.lab")]
    assert main([*common, "record", "--dry-run"]) == 0
    day_dir = lab_root / "dry-run" / FIXTURE_DAY
    assert (day_dir / "llm_and_agents" / "fixture" / "001.json.gz").is_file()
    assert (day_dir / "llm_and_agents" / "model" / "001.json.gz").is_file()
    assert len(read_jsonl(day_dir / "index.jsonl")) == 2

    assert main([*common, "record", "--dry-run"]) == 0  # same records: kept, not duplicated
    assert len(read_jsonl(day_dir / "index.jsonl")) == 2
    assert "kept  2026-10-05/llm_and_agents/fixture/001.json.gz" in capsys.readouterr().out

    assert main([*common, "replay", "--dry-run", "--run-id", "one"]) == 0
    assert main([*common, "replay", "--dry-run", "--run-id", "two"]) == 0
    runs = lab_root / "dry-run" / "runs"
    for name in ("candidates.jsonl", "traces.jsonl"):
        assert (runs / "one" / name).read_bytes() == (runs / "two" / name).read_bytes()
    rows = read_jsonl(runs / "one" / "candidates.jsonl")
    validate_candidate_rows(rows, source="dry run")
    assert {row["pipeline"] for row in rows} == {"v1"} and len(rows) == 9
    assert b"\r\n" not in (runs / "one" / "candidates.jsonl").read_bytes()

    capsys.readouterr()
    assert main([*common, "metrics", "--dry-run", "--run", "one", "--bootstrap", "200"]) == 0
    report = capsys.readouterr().out
    # nDCG@10 0.91 -> 0.96: the product's quota keeps the relevance order
    # (`source-relevance-order-v1`), which is what the v1 baseline replays.
    assert "| v1 | 1 | 1.00 | 1.00 | 0.96 | 1.00 | 0.89 |" in report
    assert "| control | v1 | 1 |" in report


def test_a_failed_exchange_is_stored_and_the_day_goes_on(lab_root: Path, secret_env) -> None:
    channel = FakeChannel([URLError("connection refused"), RawExchange(status=200, body=b"<ok/>", content_type="text/xml")])
    recorder = Recorder(LabStore(lab_root), secret_env, pin_clock=True)
    refs = recorder.record_channel(FIXTURE_DAY, TOPIC, channel)
    assert [ref.path for ref in refs] == ["llm_and_agents/search_deferred/001.json.gz", "llm_and_agents/search_deferred/002.json.gz"]
    failed, succeeded = (LabStore(lab_root).read_record(FIXTURE_DAY, ref.path) for ref in refs)
    assert failed["error"] == "URLError: connection refused" and failed["response"]["status"] is None
    assert succeeded["error"] is None and succeeded["response"]["body"] == "<ok/>"
    (logged,) = read_jsonl(lab_root / FIXTURE_DAY / "errors.jsonl")
    assert logged["path"] == refs[0].path
    assert recorder.errors == [f"{refs[0].path}: URLError: connection refused"]


def test_credentials_never_reach_the_disk(lab_root: Path, secret_env) -> None:
    channel = FakeChannel([RawExchange(status=200, body=b"<results/>", headers={"Set-Cookie": "s=1"})])
    (ref,) = Recorder(LabStore(lab_root), secret_env, pin_clock=True).record_channel(FIXTURE_DAY, TOPIC, channel)
    stored = LabStore(lab_root).read_record(FIXTURE_DAY, ref.path)
    assert stored["request"]["headers"]["Authorization"] == "***"
    assert "apikey=***" in stored["request"]["url"]
    assert stored["response"]["headers"] == {"Set-Cookie": "***"}
    for path in lab_root.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            assert SECRET.encode() not in (gzip.decompress(data) if path.suffix == ".gz" else data)


def test_a_paid_call_is_refused_before_it_happens_without_a_budget(lab_root: Path, secret_env) -> None:
    channel = FakeChannel([RawExchange(status=200, body=b"x")], paid=True)
    journal = CostJournal(lab_root / "costs.jsonl")
    with pytest.raises(BudgetStop):
        Recorder(LabStore(lab_root), secret_env, journal=journal).record_channel(FIXTURE_DAY, TOPIC, channel)
    assert channel.fetched == 0
    assert not (lab_root / FIXTURE_DAY).exists()


def test_a_paid_call_is_journaled_under_the_role_and_experiment(lab_root: Path, secret_env) -> None:
    exchange = RawExchange(
        status=200,
        body=b"x",
        cost_entries=({"provider": "yandex", "model": "search-api-deferred", "unit": "request", "quantity": 1, "rub": 0.0305},),
    )
    journal = CostJournal(lab_root / "costs.jsonl", budget_rub=100.0)
    recorder = Recorder(LabStore(lab_root), secret_env, journal=journal, role="4", experiment="S1")
    (ref,) = recorder.record_channel(FIXTURE_DAY, TOPIC, FakeChannel([exchange], paid=True))
    (line,) = journal.rows()
    assert (line["role"], line["experiment"], line["rub"]) == ("4", "S1", 0.0305)
    assert LabStore(lab_root).read_record(FIXTURE_DAY, ref.path)["cost"] == {"rub": 0.0305, "category": "search"}


def test_missing_credentials_are_named_before_any_fetch(lab_root: Path, empty_env) -> None:
    channel = FakeChannel([RawExchange(status=200, body=b"x")], required_env=("YC_LAB_FOLDER_ID", "YC_LAB_API_KEY"))
    with pytest.raises(MissingLabCredentials) as error:
        Recorder(LabStore(lab_root), empty_env).record_channel(FIXTURE_DAY, TOPIC, channel)
    assert error.value.names == ["YC_LAB_API_KEY", "YC_LAB_FOLDER_ID"]
    assert channel.fetched == 0


def test_channels_without_a_live_recorder_refuse(lab_root: Path, empty_env, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(ChannelNotImplemented, match="optimization stage"):
        Recorder(LabStore(lab_root), empty_env).record_channel(FIXTURE_DAY, TOPIC, get_channel("search_deferred"))
    common = ["--data-root", str(lab_root), "--env-file", str(tmp_path / ".env.lab")]
    assert main([*common, "record", "--topics", str(FIXTURE_TOPICS_FILE), "--day", FIXTURE_DAY]) == 2
    assert "optimization stage" in capsys.readouterr().err
    assert main([*common, "record", "--topics", str(FIXTURE_TOPICS_FILE), "--channel", "fixture", "--with-models", "v1"]) == 2


def test_the_lab_imports_outside_pytest_with_the_repository_on_the_path(tmp_path: Path) -> None:
    """`PYTHONPATH=<repo>` is enough from any directory, and `app` is the repository's own."""
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
    code = "import app, scripts.discovery_lab.run as run; print(app.__file__); print(run.__file__)"
    completed = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    assert completed.returncode == 0, completed.stderr
    app_file, run_file = completed.stdout.splitlines()  # the repository path may hold spaces
    assert Path(app_file).resolve().parent == (REPO_ROOT / "app").resolve()
    assert Path(run_file).resolve() == (REPO_ROOT / "scripts" / "discovery_lab" / "run.py").resolve()
    usage = subprocess.run(
        [sys.executable, "-m", "scripts.discovery_lab.run", "--help"], cwd=REPO_ROOT, capture_output=True, text=True, timeout=120
    )
    assert usage.returncode == 0 and "record" in usage.stdout
