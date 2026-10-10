"""The cost journal: contract lines, summaries, and the budget stop at 80 %."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.discovery_lab.contract import COST_FIELDS, read_jsonl
from scripts.discovery_lab.costs import CostJournal, render_summary, summarize
from scripts.discovery_lab.errors import BudgetStop, ContractError
from scripts.discovery_lab.run import main


def entry(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "ts": "2026-10-06T03:00:00Z",
        "role": "4",
        "experiment": "S1",
        "provider": "yandex",
        "model": "search-api-deferred",
        "unit": "request",
        "quantity": 30,
        "rub": 0.92,
        "note": "",
    }
    row.update(overrides)
    return row


def test_lines_are_written_in_contract_order_with_defaults(tmp_path: Path) -> None:
    journal = CostJournal(tmp_path / "costs.jsonl")
    written = journal.append({key: value for key, value in entry(role=6).items() if key not in {"ts", "note"}})
    (stored,) = read_jsonl(tmp_path / "costs.jsonl")
    assert list(stored) == list(COST_FIELDS)
    assert stored == written
    assert stored["role"] == "6" and stored["note"] == "" and stored["ts"].endswith("Z")


def test_an_invalid_line_is_refused_with_every_problem(tmp_path: Path) -> None:
    journal = CostJournal(tmp_path / "costs.jsonl")
    with pytest.raises(ContractError) as error:
        journal.append(entry(role="14", unit="minutes", rub=-1))
    problems = " ".join(error.value.problems)
    assert "role" in problems and "unit" in problems and "rub" in problems
    assert not (tmp_path / "costs.jsonl").exists()


def test_a_corrupt_journal_names_its_line(tmp_path: Path) -> None:
    path = tmp_path / "costs.jsonl"
    journal = CostJournal(path)
    journal.append(entry())
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write('{"ts": "2026-10-06T03:00:00Z", "role": "4"}\n')
    with pytest.raises(ContractError, match="line 2"):
        journal.rows()


def test_summaries_by_role_experiment_and_unit(tmp_path: Path) -> None:
    rows = [
        entry(),
        entry(rub=1.08, quantity=30),
        entry(role="6", experiment="L1", provider="deepseek", model="deepseek-flash", unit="input_tokens", quantity=12000, rub=0.15),
        entry(role="6", experiment="L1", provider="deepseek", model="deepseek-flash", unit="output_tokens", quantity=800, rub=0.04),
    ]
    by_role = summarize(rows, ["role"])
    assert [(group["role"], group["rub"], group["lines"]) for group in by_role] == [("4", 2.0, 2), ("6", 0.19, 2)]
    assert by_role[1]["quantity"] == {"input_tokens": 12000.0, "output_tokens": 800.0}
    by_experiment = summarize(rows, ["role", "experiment"])
    assert [(group["role"], group["experiment"]) for group in by_experiment] == [("4", "S1"), ("6", "L1")]
    with pytest.raises(ContractError):
        summarize(rows, ["colour"])


def test_no_budget_means_no_paid_call(tmp_path: Path) -> None:
    journal = CostJournal(tmp_path / "costs.jsonl")
    assert journal.status().stopped
    with pytest.raises(BudgetStop, match="Р-Д5"):
        journal.guard(0.01)


def test_the_guard_stops_at_eighty_percent_before_the_call(tmp_path: Path) -> None:
    journal = CostJournal(tmp_path / "costs.jsonl", budget_rub=100.0)
    journal.append(entry(rub=70.0))
    journal.guard(5.0)  # 75 of the 80 allowed
    with pytest.raises(BudgetStop, match="role 1"):
        journal.guard(15.0)
    assert not journal.status().stopped
    journal.append(entry(rub=10.0))
    assert journal.status().stopped
    assert "STOPPED" in render_summary(journal.rows(), ["role"], journal.status())


def test_cli_add_summary_and_check(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("DISCOVERY_LAB_BUDGET_RUB", "DISCOVERY_LAB_DATA_ROOT"):
        monkeypatch.delenv(name, raising=False)
    journal = str(tmp_path / "costs.jsonl")
    base = ["--env-file", str(tmp_path / ".env.lab"), "costs", "--journal", journal]
    assert main([*base, "add", "--role", "4", "--experiment", "S1", "--provider", "yandex", "--unit", "request", "--quantity", "30", "--rub", "0.92"]) == 0
    assert main([*base, "summary", "--by", "role,provider"]) == 0
    out = capsys.readouterr().out
    assert "| 4 | yandex | 0.92 | 1 | request 30 |" in out
    assert main([*base, "check"]) == 3  # no budget: paid calls are stopped
    assert main(["--env-file", str(tmp_path / ".env.lab"), "costs", "--journal", journal, "--budget-rub", "100", "check"]) == 0
