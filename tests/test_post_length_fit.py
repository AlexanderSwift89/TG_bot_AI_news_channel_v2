"""Length is measured by Python, the published version is the one nearest the range, a trim keeps the structure.

`openspec/changes/post-length-fit-v1`. The GigaChat-2-Max draft of 2026-10-19:
round 1 of 1765 characters was published over round 2 of 1493 under a range of
900--1400, because the length was counted twice -- the editor's `format`
blocker and Python's measured `major` -- and never by how far a version was
from the range; then the tail trim cut 1793 to 1228 at the last full stop and
took the closing block with it. These tests were written against that code
and failed on it.
"""

from __future__ import annotations

import json

from app.body_length import BodyLength, block_budget
from app.config import Settings
from app.editorial_review import (
    QUALITY_CRITERIA,
    analyze_structure,
    fit_to_max,
    length_gap,
)
from app.models import NormalizedNewsItem
from tests._prompt_trail import PUBLISHED_AT
from tests.test_editorial_review import _approval, _reviewing_generator

SENTENCE = "Команда сверяет журнал действий агента с регламентом и фиксирует расхождения."


def _body(chars: int, *, headline: str = "LLM и агенты: Кто отвечает за действия агента") -> str:
    """A body of the skeleton -- headline, lead, three blocks, conclusion -- about `chars` long."""

    def paragraph(sentences: int) -> str:
        return " ".join([SENTENCE] * sentences)

    blocks = [headline, paragraph(2)]
    for heading in ("Кто отвечает:", "Что меняется:", "Где пределы:"):
        blocks += [heading, paragraph(2)]
    blocks += ["Что это значит для индустрии:", "Ответственность назначают до запуска агента, а не после сбоя."]
    text = "\n\n".join(blocks)
    while len(text) < chars:
        # Grow the middle blocks, never the conclusion, sentence by sentence.
        parts = text.split("\n\n")
        index = min(range(3, 8, 2), key=lambda i: len(parts[i]))
        parts[index] = f"{parts[index]} {SENTENCE}"
        text = "\n\n".join(parts)
    return text


def _revise_for_length(chars: int) -> str:
    return json.dumps(
        {
            "verdict": "revise",
            "scores": {"grounding": 5, "structure": 5, "format": 1},
            "issues": [
                {
                    "criterion": "format",
                    "severity": "blocker",
                    "problem": f"длина {chars} знаков превышает лимит 1400",
                    "fix": "сократить текст",
                }
            ],
            "summary": "длинно",
        },
        ensure_ascii=False,
    )


ITEMS = [
    NormalizedNewsItem(
        source_name="rss",
        title="Агенты берут на себя действия",
        canonical_url="https://example.ru/agents",
        dedup_signature="agents-1",
        language="ru",
        quality_score=0.8,
        published_at=PUBLISHED_AT,
        summary="Команды сверяют журнал действий агента с регламентом.",
    )
]


def test_the_version_nearest_the_range_wins_when_only_length_is_wrong(settings: Settings) -> None:
    first, second = _body(1765), _body(1493)
    generator, _calls = _reviewing_generator(
        settings,
        {
            "post_summary": first,
            ("editorial_review", 1): _revise_for_length(len(first)),
            ("editorial_review", 2): _revise_for_length(len(second)),
            "editorial_revision": second,
        },
    )

    body, _links = generator.generate_post(ITEMS, "llm_and_agents")

    review = generator.last_editorial_review
    assert review["published_round"] == 2
    assert analyze_structure(body).has_conclusion


def test_length_is_counted_once_and_by_python(settings: Settings) -> None:
    long = _body(1765)
    generator, _calls = _reviewing_generator(
        settings, {"post_summary": long, "editorial_review": _revise_for_length(len(long))}, editorial_review_max_rounds=1
    )

    generator.generate_post(ITEMS, "llm_and_agents")

    issues = generator.last_editorial_review["unresolved_issues"]
    blocking = [issue for issue in issues if not issue["advisory"] and issue["criterion"] == "format"]
    assert len(blocking) == 1 and blocking[0]["origin"] == "python"
    editor = [issue for issue in issues if issue.get("origin") == "editor"]
    assert editor and all(issue["advisory"] for issue in editor)


def test_the_editor_is_not_asked_to_judge_the_length(settings: Settings) -> None:
    format_rule = next(c for c in QUALITY_CRITERIA if c.key == "format")
    generator, calls = _reviewing_generator(settings, {"post_summary": _body(1100), "editorial_review": _approval()})

    generator.generate_post(ITEMS, "llm_and_agents")

    assert "длина" not in format_rule.rule and "автоматическими проверками" not in format_rule.blocker
    editor_prompt = next(str(c["user_prompt"]) for c in calls if c["kind"] == "editorial_review")
    assert "Длину текста меряет программа" in editor_prompt


def test_the_rubric_is_in_the_headline_before_the_editor_reads(settings: Settings) -> None:
    unprefixed = _body(1100, headline="Кто отвечает за действия агента")
    generator, calls = _reviewing_generator(settings, {"post_summary": unprefixed, "editorial_review": _approval()})

    generator.generate_post(ITEMS, "llm_and_agents")

    editor_prompt = next(str(c["user_prompt"]) for c in calls if c["kind"] == "editorial_review")
    assert "LLM и агенты: Кто отвечает за действия агента" in editor_prompt


def test_a_trim_keeps_the_headline_and_the_conclusion() -> None:
    text = _body(1793)

    fitted, method = fit_to_max(text, 1400, min_chars=900)

    assert len(fitted) <= 1400
    report = analyze_structure(fitted)
    assert report.headline == "LLM и агенты: Кто отвечает за действия агента"
    assert report.has_conclusion and report.conclusion_index < len(report.blocks) - 1
    assert len(report.subheadings) >= 3  # two meaning blocks and the closing heading
    assert method in {"sentences", "block"}
    assert fitted.endswith("Ответственность назначают до запуска агента, а не после сбоя.")


def test_a_dropped_block_never_leaves_a_heading_without_text() -> None:
    # The offline writer groups two items under one heading.
    text = "\n\n".join(
        [
            "LLM и агенты: Банк перевёл агентов в работу",
            "Банк сообщил, что агенты закрывают 40% обращений. Это сигнал рынка.",
            "Северный банк перевёл агентов поддержки в работу:",
            "Агенты закрывают типовые обращения без оператора.",
            "Что уже видно на практике:",
            "Платформа открыла агентам поиск:",
            "Агенты получили доступ к каталогу, ответы проверяет сотрудник.",
            "Acme ships an agent SDK:",
            "Every tool call an agent makes is logged for an audit before production.",
            "Что это значит для индустрии:",
            "Команды собирают сигналы в систему решений.",
        ]
    )

    fitted, method = fit_to_max(text, len(text) - 60, min_chars=100)

    blocks = fitted.split("\n\n")
    closing = blocks.index("Что это значит для индустрии:")
    assert method == "block"
    # The block before the conclusion is text: no heading was left empty.
    assert not blocks[closing - 1].endswith(":")
    assert blocks[closing - 2:closing] == ["Платформа открыла агентам поиск:", blocks[closing - 1]]
    assert blocks[closing:] == ["Что это значит для индустрии:", "Команды собирают сигналы в систему решений."]


def test_a_text_inside_the_range_is_not_touched() -> None:
    text = _body(1200)

    assert fit_to_max(text, 1400, min_chars=900) == (text, "none")


def test_the_trim_and_its_method_are_recorded(settings: Settings) -> None:
    generator, _calls = _reviewing_generator(
        settings, {"post_summary": _body(1793), "editorial_review": _approval()}, editorial_review_max_rounds=1
    )

    body, _links = generator.generate_post(ITEMS, "llm_and_agents")

    step = next(s for s in generator.last_editorial_review["post_loop"] if s["step"] == "length")
    assert step["action"] == "trimmed"
    assert step["method"] in {"sentences", "block"}
    assert analyze_structure(body).has_conclusion


def test_length_gap_is_the_distance_to_the_range() -> None:
    assert (length_gap(500, 900, 1400), length_gap(1000, 900, 1400), length_gap(1765, 900, 1400)) == (400, 0, 365)


def test_the_block_budget_adds_up_to_the_middle_of_the_range() -> None:
    budget = block_budget(BodyLength(2500, 3500))

    total = budget.lead + budget.block * budget.blocks + budget.conclusion
    assert 2500 <= total <= 3500
    assert budget.lead < budget.block and budget.conclusion < budget.block


def test_the_author_is_given_the_block_budget(settings: Settings) -> None:
    generator, calls = _reviewing_generator(settings, {"post_summary": _body(1100), "editorial_review": _approval()})

    generator.generate_post(ITEMS, "llm_and_agents")

    author = next(str(c["user_prompt"]) for c in calls if c["kind"] == "post_summary")
    budget = block_budget(generator.body_length)
    assert f"вводный абзац ≈ {budget.lead}" in author
