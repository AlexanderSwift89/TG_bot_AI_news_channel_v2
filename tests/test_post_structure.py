"""The structure contract: one layout asked of the model, measured, and repaired.

The prompts describe the layout, the editor is handed measurements of it, and
`normalize_structure()` repairs what a weaker model returns anyway. These tests
cover all three, and the fixture at the top is the real GigaChat answer that
motivated the contract: no headline line, a subheading swallowed by the intro,
a bulleted list, and the closing heading glued to the previous sentence.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.config import Settings
from app.content_generation import ContentGenerator
from app.editorial_review import (
    CONCLUSION_HEADING,
    CONCLUSION_HEADING_EN,
    MAX_SEMANTIC_BLOCKS,
    PARAGRAPH_MAX_CHARS,
    QUALITY_CRITERIA,
    ReviewIssue,
    analyze_structure,
    deterministic_checks,
    normalize_structure,
    structure_checks,
)
from app.ingestion import normalize_items
from app.models import RawNewsItem
from app.prompts.author import DIGEST_SYSTEM_PROMPT, POST_SYSTEM_PROMPT
from app.prompts.layout import render_structure_template
from app.prompts.review import build_editor_prompt, build_revision_prompt
from app.prompts.translation import TRANSLATION_SYSTEM_PROMPT
from app.sources import SourceClient
from tests import _frontend as fe

GIGACHAT_ANSWER = (
    "Использование ИИ-агентов ускоряет разработку программного обеспечения, "
    "однако требует тщательной координации действий между ними.\n"
    "Практики применения ИИ в разных сферах бизнеса\n"
    "- Проверка сложных математических доказательств автоматическими системами ИИ.\n"
    "- Использование ИИ для поиска информации в больших объемах видео данных.\n"
    "Что это значит для индустрии? Применение ИИ-агентов открывает новые "
    "возможности для автоматизации процессов разработки."
)

WELL_FORMED = "\n\n".join(
    [
        "Оркестраторы агентов выходят из лабораторий",
        "Команды переносят мультиагентные схемы в продакшен.",
        "Что уже работает:",
        "Компании собирают оркестраторы поверх собственных очередей задач.",
        "Где ломается:",
        "Агенты дублируют работу и захватывают общие ресурсы.",
        CONCLUSION_HEADING,
        "Побеждают те, кто строит наблюдаемость раньше масштабирования.",
    ]
)


def _blocks(text: str) -> list[str]:
    return [block for block in text.split("\n\n") if block]


# --------------------------------------------------------------------------
# normalize_structure
# --------------------------------------------------------------------------


def test_a_body_that_already_follows_the_skeleton_passes_through_untouched() -> None:
    assert normalize_structure(WELL_FORMED) == WELL_FORMED


def test_normalisation_never_changes_the_characters_only_where_the_breaks_are() -> None:
    normalized = normalize_structure(GIGACHAT_ANSWER)

    assert normalize_structure(normalized) == normalized
    assert "ИИ-агентов ускоряет разработку" in normalized
    assert "открывает новые возможности" in normalized


def test_the_closing_heading_swallowed_by_the_previous_sentence_becomes_its_own_block() -> None:
    normalized = normalize_structure(
        "Оркестраторы масштабируются. Что это значит для индустрии? "
        "Побеждают те, кто строит наблюдаемость."
    )

    assert _blocks(normalized) == [
        "Оркестраторы масштабируются.",
        CONCLUSION_HEADING,
        "Побеждают те, кто строит наблюдаемость.",
    ]


def test_a_closing_heading_alone_on_its_line_only_gains_its_colon() -> None:
    normalized = normalize_structure(
        "Оркестраторы масштабируются.\nЧто это значит\nПобеждают внимательные."
    )

    assert _blocks(normalized) == [
        "Оркестраторы масштабируются.",
        "Что это значит:",
        "Побеждают внимательные.",
    ]


def test_the_same_words_inside_an_ordinary_clause_are_left_alone() -> None:
    sentence = "Что это значит на практике, показывает отчёт команды."

    assert normalize_structure(sentence) == sentence


def test_list_items_become_blocks_instead_of_invisible_lines() -> None:
    normalized = normalize_structure(
        "Что уже работает:\n"
        "- первый сигнал рынка\n"
        "* второй сигнал рынка\n"
        "1. третий сигнал рынка"
    )

    assert _blocks(normalized) == [
        "Что уже работает:",
        "— первый сигнал рынка",
        "— второй сигнал рынка",
        "— третий сигнал рынка",
    ]


def test_a_subheading_glued_to_its_own_paragraph_is_split_off() -> None:
    normalized = normalize_structure(
        "Что уже работает: команды собирают оркестраторы поверх собственных "
        "очередей задач и меряют стоимость сопровождения."
    )

    assert _blocks(normalized) == [
        "Что уже работает:",
        "команды собирают оркестраторы поверх собственных очередей задач и "
        "меряют стоимость сопровождения.",
    ]


def test_a_short_clause_after_a_colon_stays_one_sentence() -> None:
    sentence = "По данным отчёта: рынок вырос на 12%."

    assert normalize_structure(sentence) == sentence


def test_lines_wrapped_inside_one_paragraph_are_joined_back_into_it() -> None:
    normalized = normalize_structure("Первая строка абзаца\nи её продолжение.")

    assert normalized == "Первая строка абзаца и её продолжение."


def test_an_empty_body_normalises_to_an_empty_string() -> None:
    assert normalize_structure("") == ""
    assert normalize_structure("   \n\n  ") == ""


# --------------------------------------------------------------------------
# analyze_structure / structure_checks
# --------------------------------------------------------------------------


def test_a_well_formed_body_reports_a_headline_subheadings_and_a_conclusion() -> None:
    report = analyze_structure(WELL_FORMED)

    assert report.headline == "Оркестраторы агентов выходят из лабораторий"
    assert report.subheadings == ("Что уже работает:", "Где ломается:", CONCLUSION_HEADING)
    assert report.has_conclusion is True
    assert report.conclusion_index < len(report.blocks) - 1


def test_the_checks_name_a_missing_headline_and_a_missing_conclusion() -> None:
    checks = structure_checks(
        "Использование ИИ-агентов ускоряет разработку программного обеспечения, "
        "однако требует тщательной координации действий между ними, и это видно "
        "по стоимости сопровождения таких систем в продуктовых командах."
    )

    assert any("ЗАГОЛОВКА НЕТ" in check for check in checks)
    assert any(f"«{CONCLUSION_HEADING}» НЕТ" in check for check in checks)
    assert any("подзаголовков-строк: 0" in check for check in checks)


def test_the_checks_call_out_a_paragraph_that_is_a_wall_of_text() -> None:
    wall = "Заголовок дня\n\n" + "Предложение о рынке агентов. " * 40
    checks = structure_checks(wall)

    assert any("ПОЛОТНО" in check for check in checks)
    assert any(str(PARAGRAPH_MAX_CHARS) in check for check in checks)


def test_a_dangling_closing_heading_is_reported_as_missing_its_conclusion() -> None:
    checks = structure_checks(f"Заголовок дня\n\nВводный абзац.\n\n{CONCLUSION_HEADING}")

    assert any("НЕТ абзаца с выводом" in check for check in checks)


def test_the_editor_checks_carry_the_layout_next_to_the_length() -> None:
    checks = deterministic_checks(WELL_FORMED, min_chars=900, max_chars=1400)

    assert any("НЕДОБОР" in check for check in checks)
    assert any("блоков (разделённых пустой строкой): 8" in check for check in checks)
    assert any("заголовок: отдельная строка" in check for check in checks)


# --------------------------------------------------------------------------
# The contract reaches every agent
# --------------------------------------------------------------------------


def test_the_author_the_editor_and_the_reviser_receive_the_same_skeleton(
    settings: Settings,
) -> None:
    generator = ContentGenerator(settings=settings)
    items = normalize_items(
        [
            RawNewsItem(
                source_name="rss",
                title="Оркестратор агентов вышел в открытый доступ",
                url="https://example.com/a",
                language="ru",
                published_at=datetime.now(UTC).replace(tzinfo=None),
                summary="Планировщик задач для мультиагентных систем.",
            )
        ]
    )
    skeleton = "\n".join(render_structure_template())

    author_prompt = generator._build_summary_prompt(items=items, topic="llm_and_agents")
    editor_prompt = build_editor_prompt(
        WELL_FORMED,
        topic_label="LLM и агенты",
        sources=["[ru] Источник."],
        checks=deterministic_checks(WELL_FORMED, min_chars=900, max_chars=1400),
        criteria=QUALITY_CRITERIA,
        min_chars=900,
        max_chars=1400,
        min_score=4,
    )
    revision_prompt = build_revision_prompt(
        WELL_FORMED,
        topic_label="LLM и агенты",
        sources=["[ru] Источник."],
        issues=[ReviewIssue(criterion="structure", severity="blocker", problem="полотно")],
        criteria=QUALITY_CRITERIA,
        min_chars=900,
        max_chars=1400,
    )

    for prompt in (author_prompt, editor_prompt, revision_prompt):
        assert skeleton in prompt


def test_the_digest_skeleton_asks_for_week_wide_blocks_and_the_same_closing_line(
    settings: Settings,
) -> None:
    generator = ContentGenerator(settings=settings)
    digest_prompt = generator._build_digest_prompt(bodies=["Пост недели."], week_key="2026-08-30")

    assert "\n".join(render_structure_template(digest=True)) in digest_prompt
    assert "Недельный дайджест: <название, выведенное из текстов постов недели>" in digest_prompt
    assert "<Заголовок одной строкой>" not in digest_prompt
    assert "повторяющийся сюжет недели" in digest_prompt
    assert CONCLUSION_HEADING in digest_prompt


def test_the_system_prompts_state_the_layout_the_template_repeats() -> None:
    for prompt in (POST_SYSTEM_PROMPT, DIGEST_SYSTEM_PROMPT):
        assert CONCLUSION_HEADING in prompt
        assert "ОТДЕЛЬНОЙ строкой" in prompt
        assert "пустая строка" in prompt
    assert CONCLUSION_HEADING_EN in TRANSLATION_SYSTEM_PROMPT
    assert str(MAX_SEMANTIC_BLOCKS) in POST_SYSTEM_PROMPT


def test_the_translation_prompt_asks_for_the_layout_to_survive(
    settings: Settings,
) -> None:
    generator = ContentGenerator(settings=settings)
    prompt = generator._build_translation_prompt(WELL_FORMED)

    assert CONCLUSION_HEADING_EN in prompt
    assert "own line ending with a colon" in prompt


# --------------------------------------------------------------------------
# The pipeline ends up structured
# --------------------------------------------------------------------------


def test_cleaning_a_wall_of_text_answer_restores_the_blocks(settings: Settings) -> None:
    generator = ContentGenerator(settings=settings)
    cleaned = generator.clean_editorial_text(GIGACHAT_ANSWER)
    report = analyze_structure(cleaned)

    assert report.has_conclusion is True
    assert report.conclusion_index < len(report.blocks) - 1
    assert "— Проверка сложных математических доказательств" in cleaned


def test_the_offline_writer_produces_a_body_that_satisfies_the_contract(
    settings: Settings,
) -> None:
    offline = settings.model_copy(update={"source_provider": "local"})
    client = SourceClient(offline)
    items = normalize_items(
        client.fetch_rss(offline.rss_urls) + client.fetch_gnews(offline.gnews_api_key)
    )
    generator = ContentGenerator(settings=offline)

    body, _ = generator.generate_post(items[:6], "llm_and_agents")
    report = analyze_structure(body)

    assert report.has_headline
    assert body.splitlines()[0].startswith("LLM и агенты:")
    assert len(report.subheadings) >= 2
    assert report.has_conclusion
    # The conclusion heading is a block of its own, with the verdict after it.
    assert report.blocks[report.conclusion_index] == CONCLUSION_HEADING
    assert report.conclusion_index < len(report.blocks) - 1


def test_the_console_repairs_the_same_layout_for_bodies_stored_before_the_contract() -> None:
    page = fe.document()

    assert "function normalizeDisplayStructure" in page
    assert "return normalizeDisplayStructure(stripped);" in page
    assert "const DIGEST_LEAD_LINES = 1;" in page
    assert "keepHeadline" in page


def test_a_topic_prefixed_headline_is_not_split_off_as_a_subheading() -> None:
    headline = "LLM и агенты: Оркестраторы выходят из лабораторий в продакшен"
    intro = "Команды переносят мультиагентные схемы в рабочие контуры."
    body = f"{headline}\n\n{intro}"

    assert normalize_structure(body) == body
    assert analyze_structure(body).headline == headline


# The first line of a GigaChat-2-Max draft of 2026-10-19: the title after the
# rubric opens in lowercase, so the capital-only exception cut it off as a
# subheading, the headline became the rubric alone and the title an orphan
# paragraph (`headline-title-case-v1`).
LOWERCASE_HEADLINE = "LLM и агенты: контроль и ответственность в эпоху автономного ИИ"


def test_a_lowercase_title_after_the_rubric_stays_in_the_headline() -> None:
    intro = "Агенты берут на себя действия, а не только ответы. Кто отвечает за их ошибки?"
    body = f"{LOWERCASE_HEADLINE}\n\n{intro}"

    assert normalize_structure(body) == body
    report = analyze_structure(body)
    assert report.headline == LOWERCASE_HEADLINE
    assert "ЗАГОЛОВКА НЕТ" not in " ".join(structure_checks(body))


def test_a_glued_paragraph_in_the_first_block_is_still_split() -> None:
    # A sentence with its full stop is a paragraph, not a headline, whatever its case.
    first = "Рост агентов в банках: банки переводят поддержку на агентов, и это меняет экономику."

    assert normalize_structure(f"{first}\n\nДальше.").split("\n\n")[:2] == [
        "Рост агентов в банках:",
        "банки переводят поддержку на агентов, и это меняет экономику.",
    ]


def test_the_site_and_the_showcase_keep_a_lowercase_headline_whole() -> None:
    import json

    body = (
        f"{LOWERCASE_HEADLINE}\n\nВводный абзац.\n\n"
        "Кто отвечает за действие: команда, которая выпустила агента, и владелец процесса"
    )
    expected = normalize_structure(body)
    site = fe.function_body(fe.app_js(), "const DISPLAY_SUBHEADING_MAX", "function cleanDisplayText(")
    showcase = fe.function_body(
        (fe.STATIC_DIR / "channel-showcase.js").read_text(encoding="utf-8"),
        "  var SUBHEADING_MAX",
        "  function cleanText(",
    )
    call = f"console.log(JSON.stringify(%s({json.dumps(body, ensure_ascii=False)})));"

    assert json.loads(fe.run_node(site + "\n" + call % "normalizeDisplayStructure")) == expected
    assert json.loads(fe.run_node(showcase + "\n" + call % "normalizeStructure")) == expected


def test_a_lowercase_glued_subheading_after_the_first_block_is_still_split() -> None:
    body = (
        f"{LOWERCASE_HEADLINE}\n\nВводный абзац.\n\n"
        "Кто отвечает за действие: команда, которая выпустила агента, и владелец процесса"
    )

    blocks = normalize_structure(body).split("\n\n")
    assert blocks[0] == LOWERCASE_HEADLINE
    assert blocks[2] == "Кто отвечает за действие:"


def test_the_author_prompt_asks_for_the_rubric_prefix(settings: Settings) -> None:
    generator = ContentGenerator(settings=settings)
    items = normalize_items(
        [
            RawNewsItem(
                source_name="rss",
                title="Оркестратор агентов вышел в открытый доступ",
                url="https://example.com/a",
                language="ru",
                published_at=datetime.now(UTC).replace(tzinfo=None),
                summary="Планировщик задач для мультиагентных систем.",
            )
        ]
    )
    prompt = generator._build_summary_prompt(items=items, topic="llm_and_agents")

    assert "LLM и агенты:" in prompt
    assert "<Заголовок одной строкой>" not in prompt
    assert "не пиши «Тема дня»" in prompt
