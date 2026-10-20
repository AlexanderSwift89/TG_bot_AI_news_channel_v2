"""Model answers are read honestly, and a failure to read one is visible.

`openspec/changes/structured-answers-v1`. Nothing asked the providers for JSON,
and the parsers were strict where models are loose: a trailing comma or a
brace in the prose before the object left «no verdict», a Russian «блокер»
became a `minor` that blocked nothing, an unknown claim status was dropped so
the ledger read clean, and the knowledge sheet's reason for being absent never
reached the console. These tests were written against that code and failed on it.
"""

from __future__ import annotations

import json

from app.config import Settings
from app.editorial_chain import parse_fact_check_result
from app.editorial_review import is_ready, parse_json_object, parse_review
from app.knowledge import parse_knowledge
from app.models import NormalizedNewsItem
from tests import _frontend as fe
from tests._prompt_trail import PUBLISHED_AT
from tests.test_editorial_review import _reviewing_generator

ITEM = NormalizedNewsItem(
    source_name="rss",
    title="Банк перевёл агентов поддержки в работу",
    canonical_url="https://example.ru/a",
    dedup_signature="a",
    language="ru",
    quality_score=0.8,
    published_at=PUBLISHED_AT,
    summary="Агенты закрывают 40% обращений без оператора.",
)


# --- the JSON object --------------------------------------------------------


def test_a_fenced_object_with_a_trailing_comma_is_read() -> None:
    answer = 'Вот ответ:\n```json\n{"verdict": "approve", "issues": [],}\n```'

    assert parse_json_object(answer) == {"verdict": "approve", "issues": []}


def test_a_brace_in_the_prose_before_the_object_does_not_hide_it() -> None:
    answer = 'Критерии {grounding, format} проверены. {"verdict": "revise", "summary": "нужна {правка}"}'

    assert parse_json_object(answer) == {"verdict": "revise", "summary": "нужна {правка}"}


def test_of_two_objects_the_last_readable_one_is_the_answer() -> None:
    answer = 'Пример: {"verdict": "approve"} Ответ: {"verdict": "revise", "issues": []} Итог: {нет}'

    assert parse_json_object(answer)["verdict"] == "revise"


# --- the editor -------------------------------------------------------------


def test_an_editor_answer_in_russian_is_a_verdict() -> None:
    answer = json.dumps(
        {
            "вердикт": "доработать",
            "оценки": {"Опора на источники": 4, "structure": 2},
            "замечания": [
                {"критерий": "Структура", "важность": "блокер", "проблема": "нет вывода", "исправление": "дописать"}
            ],
            "итог": "нужна правка",
        },
        ensure_ascii=False,
    )

    verdict = parse_review(answer)

    assert verdict is not None and verdict.verdict == "revise"
    assert verdict.scores == {"grounding": 4, "structure": 2}
    issue = verdict.issues[0]
    assert (issue.criterion, issue.severity, issue.problem, issue.fix) == ("structure", "blocker", "нет вывода", "дописать")
    assert verdict.summary == "нужна правка"


def test_an_unknown_severity_blocks_instead_of_passing_as_minor() -> None:
    answer = json.dumps(
        {"verdict": "approve", "scores": {"grounding": 5}, "issues": [{"criterion": "grounding", "severity": "???", "problem": "x"}]}
    )

    verdict = parse_review(answer)

    assert verdict is not None and verdict.issues[0].severity == "major"
    assert not is_ready(verdict, min_score=4)


def test_russian_severities_are_their_english_levels() -> None:
    levels = {"блокер": "blocker", "критично": "blocker", "серьёзное": "major", "существенно": "major",
              "незначительное": "minor", "мелочь": "minor", "MAJOR": "major"}
    for raw, expected in levels.items():
        answer = json.dumps({"verdict": "revise", "issues": [{"criterion": "format", "severity": raw, "problem": "x"}]})
        verdict = parse_review(answer)
        assert verdict is not None and verdict.issues[0].severity == expected, raw


# --- the fact-checker -------------------------------------------------------


def test_russian_claim_statuses_are_read_and_an_unknown_one_is_shown_not_dropped() -> None:
    answer = json.dumps(
        {
            "утверждения": [
                {"утверждение": "40% обращений", "статус": "подтверждено", "источник": 1},
                {"утверждение": "рынок вырос втрое", "статус": "не подтверждено"},
                {"утверждение": "запуск в 2024", "статус": "противоречит источнику"},
                {"утверждение": "окупаемость за квартал", "статус": "странно"},
            ]
        },
        ensure_ascii=False,
    )

    result = parse_fact_check_result(answer, evidence_count=2)

    assert result.ok
    assert [claim.status for claim in result.claims] == ["supported", "unsupported", "contradicted", "unverifiable"]
    assert result.claims[0].source == 1
    assert "странно" in result.claims[3].note
    assert len(result.blockers) == 2


def test_a_list_of_claims_nobody_can_read_is_not_a_clean_check() -> None:
    result = parse_fact_check_result(json.dumps({"claims": ["40% обращений", {"status": "supported"}]}), evidence_count=1)

    assert not result.ok
    assert result.error


def test_an_empty_list_of_claims_is_still_a_clean_check() -> None:
    assert parse_fact_check_result('{"claims": [], "advisory_notes": []}', evidence_count=1).ok


# --- the knowledge sheet ----------------------------------------------------


def test_a_sheet_with_russian_keys_is_read() -> None:
    answer = json.dumps(
        {
            "факты": [{"источник": 1, "факт": "Агенты закрывают 40% обращений"}],
            "контекст": ["агент сам выбирает следующий шаг"],
            "тезис": "агенты переходят из пилотов в работу",
        },
        ensure_ascii=False,
    )

    sheet = parse_knowledge(answer, [ITEM])

    assert sheet is not None and sheet.facts[0].source == 1
    assert sheet.angle == "агенты переходят из пилотов в работу"


def _sheet_reason(settings: Settings, answer: object) -> dict[str, object]:
    generator, _calls = _reviewing_generator(settings, {"post_knowledge": answer})
    generator._generate_knowledge(items=[ITEM], topic="llm_and_agents", provider="deepseek")
    return generator.last_knowledge


def test_the_sheet_says_why_it_is_missing(settings: Settings) -> None:
    unreadable = _sheet_reason(settings, "Лист знаний: {факты есть}")
    vetoed = _sheet_reason(settings, json.dumps({"facts": [{"source": 1, "fact": "Сбер потратил 5 млрд"}]}, ensure_ascii=False))
    silent = _sheet_reason(settings, None)

    assert (unreadable["reason"], vetoed["reason"], silent["reason"]) == ("unparseable", "veto", "no_answer")
    assert all(record["sheet"] is None and record["error"] for record in (unreadable, vetoed, silent))


# --- the console -------------------------------------------------------------


def test_the_console_shows_the_sheet_and_why_it_is_missing() -> None:
    page = fe.document()

    assert "function renderKnowledgeSheet" in page
    assert "knowledge: draft.knowledge" in page
    for key in ("review.sheet.title", "review.sheet.reason.unparseable", "review.sheet.reason.veto",
                "review.sheet.reason.no_answer", "review.sheet.reason.disabled", "review.failed"):
        assert f'"{key}"' in fe.i18n()


_DOM = (
    "function el(tag) { return { tag, className: '', textContent: '', children: [],"
    " appendChild(c) { this.children.push(c); return c; }, append(...c) { this.children.push(...c); } }; }\n"
    "globalThis.document = { createElement: el };\n"
    # A translation differs from its key, as in the console.
    "function t(key, vars) { return vars ? `[${key}] ${JSON.stringify(vars)}` : `[${key}]`; }\n"
    "function flat(node) { return [node.textContent, ...node.children.flatMap(flat)].filter(Boolean); }\n"
)


def _render_sheet(record: dict[str, object]) -> list[str]:
    script = fe.function_body(fe.app_js(), "function renderKnowledgeSheet(", "function renderReviewChain(")
    run = f"const panel = el('div'); renderKnowledgeSheet(panel, {json.dumps(record, ensure_ascii=False)});" \
          " console.log(JSON.stringify(flat(panel)));"
    return json.loads(fe.run_node(_DOM + script + "\n" + run))


def test_the_panel_draws_the_sheet_with_its_sources_and_what_was_dropped() -> None:
    lines = _render_sheet(
        {"enabled": True, "reason": "", "error": "", "sheet": {
            "angle": "агенты выходят из пилотов", "facts": [{"source": 2, "fact": "40% обращений"}],
            "dropped": {"angle": 1, "facts": 3}}}
    )

    assert any("review.sheet.angle" in line and "агенты выходят из пилотов" in line for line in lines)
    assert any('"source":2' in line and "40% обращений" in line for line in lines)
    assert any("review.sheet.dropped" in line for line in lines)


def test_the_panel_says_why_there_is_no_sheet() -> None:
    lines = _render_sheet({"enabled": True, "sheet": None, "reason": "unparseable", "error": "no JSON"})

    assert lines[0] == "[review.sheet.title]: [review.sheet.reason.unparseable]"
    assert "no JSON" in lines


def test_an_unreadable_verdict_is_a_failure_not_a_skipped_review() -> None:
    body = fe.function_body(fe.app_js(), "function renderEditorialReview(", "// The author → editor → fact-checker chain")

    assert 't("review.failed")' in body
    assert 't("review.skipped")' not in body
