"""`Edition`: the niche phrases of the prompts, and who gets which (step DS-0.7b).

The prompts themselves are pinned by the trails (`tests/test_prompt_snapshots.py`,
`tests/test_owner_edition.py`); this file pins the editions and the way an
owner's settings choose one.
"""

from __future__ import annotations

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.content_generation import TOPIC_LABELS_RU, WEEKLY_DIGEST_TOPIC, ContentGenerator
from app.edition import AI_EDITION, NEWS_EDITION, Edition, rubric_edition
from app.editorial_review import (
    CONCLUSION_HEADING,
    CONCLUSION_HEADING_EN,
    DIGEST_QUALITY_CRITERIA,
    MESSENGER_QUALITY_CRITERIA,
    QUALITY_CRITERIA,
    analyze_structure,
    criteria_for,
    deterministic_checks,
    messenger_criteria,
    normalize_structure,
)
from app.prompts.channel import dzen_adapt_system, messenger_adapt_system
from app.service import AINewsService
from tests.test_owner_edition import AI_NICHE, MORTGAGE_LABEL, MORTGAGE_LABEL_EN, MORTGAGE_PLAN

MORTGAGE = rubric_edition(MORTGAGE_LABEL, MORTGAGE_LABEL_EN)


def test_the_ai_edition_holds_the_phrases_the_prompts_always_had() -> None:
    # The structure contract and the label table name the same lines: an
    # administrator's post closes, and their digest is called, as before.
    assert AI_EDITION.conclusion_ru == CONCLUSION_HEADING == "Что это значит для индустрии:"
    assert AI_EDITION.conclusion_en == CONCLUSION_HEADING_EN == "What this means for the industry:"
    assert AI_EDITION.digest_ru == TOPIC_LABELS_RU[WEEKLY_DIGEST_TOPIC]


def test_a_rubric_edition_names_the_rubric_and_no_ai() -> None:
    assert MORTGAGE.outlet_ru == "издания новостей на тему «Ипотека и жильё»"
    assert MORTGAGE.channel_ru == "канала новостей на тему «Ипотека и жильё»"
    assert MORTGAGE.dzen_channel_ru == "канала новостей на тему «Ипотека и жильё» в Дзене"
    assert MORTGAGE.outlet_en == 'a news publication on "Mortgages and housing"'
    # Without an English name the Russian one stands in, as on the site.
    assert rubric_edition(MORTGAGE_LABEL).outlet_en == 'a news publication on "Ипотека и жильё"'
    # What does not name the publication is the news edition's.
    for field in ("digest_ru", "cover_ru", "conclusion_ru", "conclusion_en", "vague_claim_ru", "feed_description_ru"):
        assert getattr(MORTGAGE, field) == getattr(NEWS_EDITION, field)
    for edition in (MORTGAGE, NEWS_EDITION):
        assert AI_NICHE.findall(" ".join(getattr(edition, name) for name in Edition.__slots__)) == []


def test_every_closing_heading_is_one_the_structure_parser_recognises() -> None:
    """The parser, not the prompt, decides what counts as the closing block."""

    for edition in (AI_EDITION, NEWS_EDITION, MORTGAGE):
        body = (
            "Ипотека и жильё: Ставки снижаются\n\nВводный абзац с фактом.\n\nБлок:\n\n"
            f"Абзац блока.\n\n{edition.conclusion_ru}\n\nВывод абзацем."
        )
        assert analyze_structure(body).has_conclusion
        # A model that glues the heading to the previous sentence is repaired
        # into a heading of the same edition.
        glued = body.replace(f"\n\n{edition.conclusion_ru}\n\n", f" {edition.conclusion_ru.rstrip(':')}? ")
        assert f"\n\n{edition.conclusion_ru}\n\n" in normalize_structure(glued)
        checks = deterministic_checks(
            body, min_chars=10, max_chars=1000, conclusion_heading=edition.conclusion_ru
        )
        assert f"финальный блок «{edition.conclusion_ru}» есть" in checks


def test_an_edition_changes_the_words_of_the_rubric_never_its_keys() -> None:
    assert criteria_for(digest=False) is QUALITY_CRITERIA
    assert criteria_for(digest=True, edition=AI_EDITION) is DIGEST_QUALITY_CRITERIA
    assert messenger_criteria() is MESSENGER_QUALITY_CRITERIA
    for edition in (NEWS_EDITION, MORTGAGE):
        for ai, theirs in (
            (QUALITY_CRITERIA, criteria_for(digest=False, edition=edition)),
            (DIGEST_QUALITY_CRITERIA, criteria_for(digest=True, edition=edition)),
            (MESSENGER_QUALITY_CRITERIA, messenger_criteria(edition)),
        ):
            assert [criterion.key for criterion in theirs] == [criterion.key for criterion in ai]
            words = " ".join(f"{c.title} {c.rule} {c.blocker}" for c in theirs)
            assert AI_NICHE.findall(words) == []


def test_a_bare_generator_speaks_for_the_administrator(settings) -> None:
    generator = ContentGenerator(settings)
    assert generator.edition is AI_EDITION
    assert generator.edition_for(MORTGAGE_LABEL, MORTGAGE_LABEL_EN) is AI_EDITION


def test_without_an_edition_the_rubric_speaks(settings) -> None:
    generator = ContentGenerator(settings)
    generator.set_edition(None)
    assert generator.edition_for(MORTGAGE_LABEL, MORTGAGE_LABEL_EN) == MORTGAGE
    # The weekly digest and the source headlines have no rubric.
    assert generator.edition_for() == NEWS_EDITION


def test_the_administrator_has_the_ai_edition_and_a_moderator_none(service: AINewsService) -> None:
    moderator = new_account_id()
    service.db.insert_account(
        account_id=moderator,
        login="editor.edition",
        role=ROLE_MODERATOR,
        password_hash=hash_password("edition-unit-pass"),
        email="editor.edition@ainewsdesk.ru",
    )
    service.editorial_for(moderator).update_topic_plan(MORTGAGE_PLAN, actor="moderator:editor.edition")

    assert service.editorial.edition is AI_EDITION
    assert service.editorial_for(moderator).edition is None
    # `apply_to` is how the shared generator learns it, both ways.
    with service.owner_generation(moderator):
        assert service.generator.edition is None
    with service.owner_generation(None):
        assert service.generator.edition is AI_EDITION


def test_a_rubric_name_reaches_the_prompt_as_written() -> None:
    """A rubric's name is text a moderator typed: braces in it are not a template."""

    edition = rubric_edition("Ставки {2026} и {limit}")
    for prompt in (
        messenger_adapt_system(limit=700, edition=edition),
        dzen_adapt_system(limit=3000, edition=edition),
    ):
        assert "«Ставки {2026} и {limit}»" in prompt
    assert "уместиться в 700 знаков" in messenger_adapt_system(limit=700, edition=edition)
