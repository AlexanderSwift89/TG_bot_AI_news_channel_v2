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


def test_the_ai_edition_explains_like_a_tech_blog_and_others_stay_neutral() -> None:
    assert "как это устроено" in analysis_frame_for(AI_EDITION)
    assert "как это устроено" not in analysis_frame_for(MORTGAGE)
    assert analysis_frame_for(AI_EDITION) in _author()
    assert analysis_frame_for(MORTGAGE) in _author(MORTGAGE)
