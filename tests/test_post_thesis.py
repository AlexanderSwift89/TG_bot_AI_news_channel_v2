"""The article is written around one thesis, not as a retelling of every source.

`openspec/changes/post-thesis-analysis-v1`. The author used to be told to
lean on «all N sources» in about 1150 characters, in a skeleton where a block
was an event, and the editor's rubric had no word for analysis: the article
of 2026-10-19 retold ten news items one per block and scored 4-5. These
tests were written against that brief and failed on it.
"""

from __future__ import annotations

from app.edition import AI_EDITION, rubric_edition
from app.prompts.author import build_post_summary_prompt
from app.prompts.layout import render_structure_template
from app.prompts.voice import analysis_frame_for
from tests._prompt_trail import AI_FIXTURE

MORTGAGE = rubric_edition("Ипотека и жильё", "Mortgage and housing")


def _author(edition=AI_EDITION) -> str:
    return build_post_summary_prompt(
        items=list(AI_FIXTURE.items), topic_label="LLM и агенты", min_chars=2500, max_chars=3500, edition=edition
    )


def test_the_author_is_not_told_to_lean_on_every_source() -> None:
    prompt = _author()

    assert "опирайся на все" not in prompt
    assert "один главный тезис" in prompt
    assert "2–3 сюжета" in prompt
    assert "не по теме не упоминай" in prompt


def test_the_headline_states_the_thesis_or_a_question() -> None:
    assert "заголовок формулирует тезис или вопрос" in _author()


def test_the_skeleton_makes_every_block_an_argument_of_the_thesis() -> None:
    skeleton = "\n".join(render_structure_template())

    assert "тезис, который докажут блоки" in skeleton
    assert "аргумент главного тезиса" in skeleton
    assert "что из этого следует и что делать" in skeleton
    # The digest keeps its own skeleton: the threads of the week.
    digest = "\n".join(render_structure_template(digest=True))
    assert "аргумент главного тезиса" not in digest


def test_the_daily_rubric_judges_analysis_and_the_digest_and_channel_ones_do_not() -> None:
    from app.editorial_review import (
        DIGEST_QUALITY_CRITERIA,
        MESSENGER_QUALITY_CRITERIA,
        QUALITY_CRITERIA,
        criteria_for,
    )

    keys = lambda criteria: [criterion.key for criterion in criteria]  # noqa: E731

    assert "analysis" in keys(QUALITY_CRITERIA)
    assert "analysis" in keys(criteria_for(digest=False, edition=MORTGAGE))
    assert "analysis" not in keys(DIGEST_QUALITY_CRITERIA)
    assert "analysis" not in keys(MESSENGER_QUALITY_CRITERIA)
    analysis = next(criterion for criterion in QUALITY_CRITERIA if criterion.key == "analysis")
    assert "пересказ" in analysis.blocker


def test_the_editor_scores_analysis_and_a_retelling_is_a_blocker() -> None:
    import json

    from app.editorial_review import QUALITY_CRITERIA, is_ready, parse_review
    from app.prompts.review import build_editor_prompt

    prompt = build_editor_prompt(
        "текст", topic_label="LLM и агенты", sources=[], checks=[], criteria=QUALITY_CRITERIA,
        min_chars=2500, max_chars=3500, min_score=4,
    )
    answer = json.dumps(
        {"verdict": "revise", "scores": {"Анализ": 2, "grounding": 5},
         "issues": [{"criterion": "analysis", "severity": "blocker", "problem": "пересказ по одной новости"}]},
        ensure_ascii=False,
    )
    verdict = parse_review(answer)

    assert '"analysis": 1-5' in prompt and "analysis (Анализ)" in prompt
    assert verdict is not None and verdict.scores["analysis"] == 2
    assert verdict.issues[0].criterion == "analysis" and not is_ready(verdict, min_score=4)


# --- the knowledge sheet keeps its thesis -------------------------------------


def _sources():
    from app.models import NormalizedNewsItem
    from tests._prompt_trail import PUBLISHED_AT

    def item(title: str, summary: str) -> NormalizedNewsItem:
        return NormalizedNewsItem(
            source_name="rss", title=title, canonical_url=f"https://example.ru/{len(title)}",
            dedup_signature=title, language="ru", quality_score=0.8, published_at=PUBLISHED_AT, summary=summary,
        )

    return [
        item("Сбер перевёл поддержку на агентов GigaChat", "Агенты закрывают 50 000 обращений в месяц."),
        item("OpenAI raised $1.5 billion for agents", "The company plans 70B models."),
    ]


def _sheet(**payload):
    import json

    from app.knowledge import parse_knowledge

    base = {"facts": [{"source": 1, "fact": "Сбер перевёл поддержку на агентов"}], "context": ["агент сам выбирает шаг"]}
    return parse_knowledge(json.dumps({**base, **payload}, ensure_ascii=False), _sources())


def test_a_thesis_naming_what_the_sources_name_survives() -> None:
    sheet = _sheet(angle="Сбер и OpenAI переводят агентов из пилотов в работу")

    assert sheet is not None and sheet.angle == "Сбер и OpenAI переводят агентов из пилотов в работу"


def test_a_thesis_naming_what_no_source_names_is_dropped() -> None:
    for angle in ("Агенты Яндекса уже приносят деньги", "Microsoft вложила в агентов 3 млрд долларов"):
        sheet = _sheet(angle=angle)
        assert sheet is not None and sheet.angle == "", angle
        assert sheet.dropped.get("angle") == 1


def test_numbers_are_compared_by_value() -> None:
    facts = [
        {"source": 1, "fact": "Агенты закрывают 50 тыс. обращений в месяц"},
        {"source": 2, "fact": "OpenAI привлекла 1,5 млрд долларов"},
        {"source": 2, "fact": "OpenAI готовит модели на 70 млрд параметров"},
    ]
    sheet = _sheet(facts=facts)

    assert sheet is not None and len(sheet.facts) == 3


def test_explanations_still_carry_no_names_or_figures() -> None:
    sheet = _sheet(context=["Первым поддержку на агентов перевёл Сбер", "агент сам выбирает шаг"])

    assert sheet is not None and sheet.context == ["агент сам выбирает шаг"]


def test_the_researcher_may_name_sources_in_the_thesis() -> None:
    from app.prompts.knowledge import build_knowledge_prompt, knowledge_system

    prompt = build_knowledge_prompt(items=_sources(), topic_label="LLM и агенты", min_chars=2500, max_chars=3500)

    assert "компании и цифры — только из источников" in prompt
    assert "Главный тезис может назвать компании и цифры" in knowledge_system()


def test_the_ai_edition_explains_like_a_tech_blog_and_others_stay_neutral() -> None:
    assert "как это устроено" in analysis_frame_for(AI_EDITION)
    assert "как это устроено" not in analysis_frame_for(MORTGAGE)
    assert analysis_frame_for(AI_EDITION) in _author()
    assert analysis_frame_for(MORTGAGE) in _author(MORTGAGE)
