"""The quality stand: cases, the recorded and priced run, the budget stop, the blind judge.

`scripts/quality_lab/{cases,build_cases,run,judge,costs}.py`, `docs/quality_lab.md`.
No test reaches a network: the transport is a stub that answers by the role
the system prompt names, the way the providers would.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.config import Settings
from app.content_generation import ContentGenerator
from app.models import NormalizedNewsItem
from scripts.quality_lab import build_cases, cases, judge, run
from scripts.quality_lab.costs import BudgetStop, CostJournal
from tests.test_post_length_fit import _body

DAY = datetime(2026, 10, 12, 9, 0)


def _item(title: str, day: datetime, *, summary: str = "", language: str = "ru") -> NormalizedNewsItem:
    return NormalizedNewsItem(
        source_name="rss",
        title=title,
        canonical_url=f"https://example.ru/{abs(hash((title, day))) % 10**8}",
        dedup_signature=title,
        language=language,  # type: ignore[arg-type]
        quality_score=0.7,
        published_at=day,
        summary=summary,
    )


def _case() -> cases.Case:
    items = [
        _item("Банк перевёл агентов поддержки в работу", DAY, summary="Агенты LLM закрывают 40% обращений."),
        _item("Acme ships an agent SDK with logs", DAY, language="en", summary="Every agent call is logged."),
    ]
    return cases.Case("llm_and_agents-2026-10-12", "llm_and_agents", "LLM и агенты", "2026-10-12", items)


class StubTransport:
    """Answers like the providers, by the role the system prompt names."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, provider: str, payload: dict[str, object], timeout: int) -> dict[str, object]:
        messages = payload["messages"]
        system = str(messages[0]["content"])  # type: ignore[index]
        user = str(messages[1]["content"])  # type: ignore[index]
        if "исследователь" in system:
            sheet: dict[str, object] = {
                "facts": [{"source": 1, "fact": "Агенты LLM закрывают 40% обращений"}],
                "context": ["агент сам выбирает следующий шаг"],
                "angle": "агенты выходят из пилотов",
            }
            if '"mechanism": "<вопрос>"' in user:  # the research form of the dossier variants
                sheet["questions"] = {
                    "mechanism": "как агенты закрывают обращения?",
                    "proof": "что подтверждает выход из пилотов?",
                    "novelty": "что изменилось?",
                    "limits": "где пределы?",
                    "practice": "что делать тем, кто внедряет?",
                }
            role, text = "knowledge", json.dumps(sheet, ensure_ascii=False)
        # The author's dossier: the only system part with the word «эксперт».
        elif "эксперт" in system:
            role, text = "dossier", json.dumps(
                {
                    "evidence": [
                        {"question": "mechanism", "source": 1, "quote": "Агенты LLM закрывают 40% обращений"},
                        {"question": "proof", "source": 2, "quote": "Every agent call is logged"},
                    ],
                    "answers": [
                        {"question": "mechanism", "status": "answered", "answer": "Агенты закрывают 40% обращений.",
                         "explain": "агент сам выбирает шаг"},
                        {"question": "proof", "status": "partial", "answer": "Every agent call is logged.",
                         "explain": ""},
                    ],
                    "thesis_check": {"verdict": "holds", "thesis": ""},
                },
                ensure_ascii=False,
            )
        # The editor's system part mentions the fact-checker, so the editor is asked first.
        elif "выпускающий редактор" in system:
            role, text = "editor", json.dumps({"verdict": "approve", "scores": {"grounding": 5}, "issues": []})
        elif "фактчекер" in system:
            role, text = "fact_check", '{"claims": [], "advisory_notes": []}'
        elif "главный редактор техноблога" in system:
            role, text = "judge", '{"winner": "2", "criteria": {"thesis": "2", "analysis": "1"}, "reason": "ok"}'
        else:
            role, text = "author", _body(2900)
        self.calls.append(f"{provider}:{role}")
        return {
            "model": str(payload.get("model") or ""),
            "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 2000, "completion_tokens": 800, "total_tokens": 2800},
        }


KEYS = {"deepseek": "lab-key", "gigachat": "lab.bearer-token"}


def _recorder(tmp_path: Path, *, budget: float | None = 500.0, offline: bool = False) -> run.Recorder:
    journal = CostJournal(tmp_path / "costs.jsonl", budget_rub=budget)
    return run.Recorder(tmp_path / "recordings", journal, "test-run", offline=offline)


def test_a_case_is_frozen_and_read_back(tmp_path: Path) -> None:
    case = _case()

    cases.save_case(case, tmp_path)

    loaded = cases.load_cases(tmp_path)
    assert [c.case_id for c in loaded] == [case.case_id]
    assert loaded[0].items == case.items


def test_the_lab_never_reads_the_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text("DEEPSEEK_API_KEY=production-key\nGIGACHAT_API_KEY=production-key\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(Settings.model_config, "env_file", ".env")

    settings = build_cases.lab_settings()

    assert settings.deepseek_api_key == "" and settings.gigachat_api_key == ""


def test_cases_take_the_rubrics_in_turn_and_skip_thin_days() -> None:
    settings = build_cases.lab_settings()
    generator = ContentGenerator(settings=settings)
    agents = [_item(f"Агент LLM номер {n} вышел в продакшен", DAY, summary="агенты и LLM") for n in range(5)]
    thin = [_item("Агент LLM вчера", DAY - timedelta(days=1), summary="агенты")]
    code = [_item(f"Нейросеть пишет код и тесты {n}", DAY, summary="код, тесты, разработка, copilot") for n in range(5)]

    built = build_cases.build_cases(
        agents + thin + code,
        topics=["llm_and_agents", "ai_in_software_development"],
        on_topic=generator.filter_items_by_topic,
        since=(DAY - timedelta(days=14)).date(),
        min_items=4,
    )

    days = {case.day for case in built}
    assert "2026-10-11" not in days
    assert all(len(case.items) >= 4 for case in built)
    assert built[0].topic == "llm_and_agents"


def test_a_case_takes_a_window_of_days_and_windows_never_overlap() -> None:
    items = [_item(f"новость {n}", DAY - timedelta(days=n)) for n in range(5)]

    windows = build_cases.group_by_window(items, since=(DAY - timedelta(days=14)).date(), window_days=2)

    assert {day: len(found) for day, found in windows.items()} == {"2026-10-12": 2, "2026-10-10": 2, "2026-10-08": 1}


def test_a_run_records_prices_and_replays_for_free(tmp_path: Path) -> None:
    transport = StubTransport()
    recorder = _recorder(tmp_path)
    variant = run.VARIANTS["gigachat-deepseek-review"]

    measures = run.run_variant(variant, [_case()], recorder, keys=KEYS, out_dir=tmp_path / "out", transport=transport)

    assert {"gigachat:knowledge", "gigachat:author", "deepseek:editor", "deepseek:fact_check"} <= set(transport.calls)
    rows = recorder.journal.rows()
    assert rows and all(row["run"] == "test-run" for row in rows)
    gigachat = [row for row in rows if row["provider"] == "gigachat"]
    # 2000 input and 800 output tokens at 1380 and 2760 rubles per million.
    assert gigachat[0]["rub"] == pytest.approx(2000 * 1380 / 1e6 + 800 * 2760 / 1e6)
    assert measures[0].cost_rub and measures[0].cost_rub > 0
    stored = json.loads((tmp_path / "out" / "llm_and_agents-2026-10-12.json").read_text(encoding="utf-8"))
    assert stored["body"].startswith("LLM и агенты:")
    assert stored["measure"]["has_conclusion"] is True

    replay = _recorder(tmp_path, offline=True)
    again = run.run_variant(variant, [_case()], replay, keys={}, out_dir=tmp_path / "again", transport=StubTransport())

    assert replay.misses == 0 and replay.spent == 0
    assert len(replay.journal.rows()) == len(rows)
    assert again[0].chars == measures[0].chars
    # The replayed post still knows what it cost.
    assert again[0].cost_rub == measures[0].cost_rub


def test_the_dossier_variant_writes_with_a_dossier_and_counts_it(tmp_path: Path) -> None:
    transport = StubTransport()
    recorder = _recorder(tmp_path)

    measures = run.run_variant(
        run.VARIANTS["deepseek-dossier"], [_case()], recorder, keys=KEYS, out_dir=tmp_path / "out", transport=transport
    )

    assert transport.calls[:3] == ["deepseek:knowledge", "deepseek:dossier", "deepseek:author"]
    stored = json.loads((tmp_path / "out" / "llm_and_agents-2026-10-12.json").read_text(encoding="utf-8"))
    assert json.loads(stored["metadata"]["dossier_json"])["dossier"]["verdict"] == "holds"
    measure = measures[0]
    assert (measure.dossier_state, measure.dossier_answered, measure.dossier_verdict) == ("ok", 2, "holds")
    assert measure.cost_by_kind["post_dossier"] > 0
    assert measure.unsupported_first == 0 and measure.ready_first_round is True
    summary = run.summarize(measures)
    assert summary["dossier_ok"] == 1.0 and summary["unsupported_published_mean"] == 0

    text = run.render_comparison({"deepseek-dossier": measures}, run_id="r", body_range=(2500, 3500),
                                 spent=recorder.spent, usd_rub=85)
    assert "| Досье получено | 100 % |" in text
    assert "| Досье, ₽ на пост (среднее) |" in text


def test_the_production_variant_asks_no_dossier(tmp_path: Path) -> None:
    transport = StubTransport()

    measures = run.run_variant(
        run.VARIANTS["deepseek"], [_case()], _recorder(tmp_path), keys=KEYS, out_dir=tmp_path / "out", transport=transport
    )

    assert "deepseek:dossier" not in transport.calls
    assert measures[0].dossier_state == ""


def test_the_budget_stops_before_the_call(tmp_path: Path) -> None:
    transport = StubTransport()

    with pytest.raises(BudgetStop):
        run.run_variant(run.VARIANTS["gigachat"], [_case()], _recorder(tmp_path, budget=0.01),
                        keys=KEYS, out_dir=tmp_path / "out", transport=transport)
    assert transport.calls == []


def test_no_budget_means_no_paid_call(tmp_path: Path) -> None:
    transport = StubTransport()

    with pytest.raises(BudgetStop):
        run.run_variant(run.VARIANTS["deepseek"], [_case()], _recorder(tmp_path, budget=None),
                        keys=KEYS, out_dir=tmp_path / "out", transport=transport)
    assert transport.calls == []


def test_an_offline_miss_never_reaches_the_network(tmp_path: Path) -> None:
    transport = StubTransport()
    recorder = _recorder(tmp_path, offline=True)

    run.run_variant(run.VARIANTS["deepseek"], [_case()], recorder, keys={}, out_dir=tmp_path / "out", transport=transport)

    assert transport.calls == [] and recorder.misses > 0


def test_the_comparison_names_every_variant() -> None:
    measures = {"gigachat": [], "deepseek": []}

    text = run.render_comparison(measures, run_id="r", body_range=(2500, 3500), spent=1.5, usd_rub=85)

    assert "| Метрика | gigachat | deepseek |" in text and "2500–3500" in text


def test_a_win_counts_only_when_both_orders_agree() -> None:
    both_b = judge.combine("c", ("2", {}), ("1", {}))
    split = judge.combine("c", ("1", {}), ("1", {}))
    both_a = judge.combine("c", ("1", {"thesis": "1"}), ("2", {"thesis": "2"}))

    assert (both_b.score, split.score, both_a.score) == (1.0, 0.5, 0.0)
    assert both_a.criteria["thesis"] == 0.0


def test_the_judge_reads_both_orders_and_measures_agreement(tmp_path: Path) -> None:
    transport = StubTransport()
    case = _case()
    pairs = [(case, _body(2600), _body(3000))]

    verdicts = judge.judge_pairs(pairs, _recorder(tmp_path), judge=run.Variant("judge", "deepseek"),
                                 keys=KEYS, transport=transport)

    assert transport.calls == ["deepseek:judge", "deepseek:judge"]
    # The stub always answers "2": a position preference, so the case is a tie.
    assert verdicts[0].score == 0.5
    assert judge.agreement(verdicts, {case.case_id: "tie"}) == 1.0
    report = judge.render(verdicts, a="gigachat", b="deepseek", judge="deepseek", agreed=1.0)
    assert "Согласие с разметкой владельца: 100 %" in report
