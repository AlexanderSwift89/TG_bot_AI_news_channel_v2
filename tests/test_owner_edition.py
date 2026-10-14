"""Each owner's prompts speak for their own edition (step DS-0.7b, finding 03-1.1-08).

The administrator's niche is AI -- their topic plan is the AI configuration
(clarification У-5 of the stage 2 registry) -- and their prompts stay byte for
byte what they were. A moderator has no niche of their own before the brief of
wave 1: every prompt names the rubric of the material, «новостей на тему «…»»,
and nothing in the persona, the rubric of quality or the skeleton calls their
channel an AI publication.

The edition reaches the shared generator the way the rest of an owner's
settings does -- `EditorialSettings.apply_to`, at the start of every
generation for that owner -- so the tests here configure the generator through
an owner's settings and never by hand: a run for one owner must not leave its
edition to the next.
"""

from __future__ import annotations

import json
import re

import pytest

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.content_generation import ContentGenerator
from app.db import Database
from app.service import AINewsService
from tests._prompt_trail import (
    AI_FIXTURE,
    SCENARIOS,
    TrailFixture,
    news_item,
    run_trail,
    trail_settings,
)
from tests.test_prompt_snapshots import assert_trail

MORTGAGE_TOPIC = "mortgage_housing"
MORTGAGE_LABEL = "Ипотека и жильё"
MORTGAGE_LABEL_EN = "Mortgages and housing"
MORTGAGE_PLAN = {
    "topics": [
        {
            "slug": MORTGAGE_TOPIC,
            "label_ru": MORTGAGE_LABEL,
            "label_en": MORTGAGE_LABEL_EN,
            "keywords": ["ипотек", "жиль", "mortgage"],
        }
    ],
    "schedule": {str(weekday): MORTGAGE_TOPIC for weekday in range(5)},
}

# What the AI niche sounds like in a prompt: the publication, the channel, the
# closing block, the empty claim of the rubric -- in both languages. The
# mortgage material below carries none of it, so any hit is the prompt's own.
AI_NICHE = re.compile(r"\bAI\b|\bИИ\b|искусственн|нейросет|индустри|industry", re.IGNORECASE)

MORTGAGE_FIXTURE = TrailFixture(
    name="mortgage",
    topic=MORTGAGE_TOPIC,
    label_ru=MORTGAGE_LABEL,
    label_en=MORTGAGE_LABEL_EN,
    items=(
        news_item(
            "Банк «Северный» снизил ставку по семейной ипотеке до 5,5%",
            "Снижение действует для новых договоров с 1 ноября; банк ждёт роста заявок на 20%.",
            "ru",
            "severny-rate",
        ),
        news_item(
            "Застройщик «Кварта» запустил рассрочку на квартиры в трёх районах",
            "Первый взнос — 10%, остаток — равными платежами до сдачи дома.",
            "ru",
            "kvarta-instalments",
        ),
        news_item(
            "Acme Realty: mortgage demand in regional cities up 12% in September",
            "Applications rose fastest in cities with new family-mortgage limits.",
            "en",
            "acme-demand",
        ),
        news_item(
            "Survey: renters delay buying as rates stay high",
            "Acme Research polled 2,000 renters; most plan to wait at least a year.",
            "en",
            "acme-renters",
        ),
    ),
    post=(
        "Ипотека и жильё: Банки снижают ставки по семейной ипотеке\n\n"
        "Банк «Северный» снизил ставку по семейной ипотеке до 5,5% — снижение действует "
        "для новых договоров с 1 ноября.\n\n"
        "Что меняется для заёмщиков:\n\n"
        "Банк ждёт роста заявок на 20%, а застройщик «Кварта» предлагает рассрочку с первым "
        "взносом 10%.\n\n"
        "Что сдерживает спрос:\n\n"
        "По опросу Acme Research, большинство арендаторов готовы ждать покупки не меньше года.\n\n"
        "Что это значит:\n\n"
        "Снижение ставки поддержит спрос там, где лимиты семейной ипотеки уже выросли."
    ),
    post_revised=(
        "Ипотека и жильё: Банки снижают ставки по семейной ипотеке\n\n"
        "Банк «Северный» снизил ставку по семейной ипотеке до 5,5% — снижение действует "
        "для новых договоров с 1 ноября.\n\n"
        "Что меняется для заёмщиков:\n\n"
        "По данным банка, заявок станет больше на 20%, а застройщик «Кварта» предлагает "
        "рассрочку с первым взносом 10%.\n\n"
        "Что сдерживает спрос:\n\n"
        "В опросе Acme Research большинство из 2 000 арендаторов готовы ждать покупки не меньше года.\n\n"
        "Что это значит:\n\n"
        "Снижение ставки поддержит спрос в городах, где лимиты семейной ипотеки уже выросли."
    ),
    english=(
        "Banks cut family mortgage rates\n\n"
        "Severny Bank cut its family mortgage rate to 5.5% for new contracts from 1 November.\n\n"
        "What changes for borrowers:\n\n"
        "The bank expects 20% more applications, and the developer Kvarta offers instalments "
        "with a 10% down payment.\n\n"
        "What holds demand back:\n\n"
        "In an Acme Research survey, most of 2,000 renters are ready to wait at least a year.\n\n"
        "What this means:\n\n"
        "The lower rate will support demand in cities where family mortgage limits have grown."
    ),
    titles_json=json.dumps(
        {
            "titles": {
                "1": "Severny Bank cuts its family mortgage rate to 5.5%",
                "2": "Developer Kvarta launches instalments in three districts",
            }
        },
        ensure_ascii=False,
    ),
    cover="Светлая гостиная новой квартиры, на столе ключи и договор, тёплые тона, без людей.",
    digest_posts=(
        "Ипотека и жильё: Банки снижают ставки по семейной ипотеке\n\n"
        "Банк «Северный» снизил ставку по семейной ипотеке до 5,5%.",
        "Ипотека и жильё: Застройщики переходят на рассрочку\n\n"
        "Застройщик «Кварта» предлагает рассрочку с первым взносом 10%.",
        "Ипотека и жильё: Спрос в регионах растёт\n\n"
        "Acme Realty насчитала в сентябре на 12% больше заявок в регионах.",
    ),
    digest=(
        "Недельный дайджест: Ставки снижаются, покупатели выжидают\n\n"
        "На неделе рынок жилья получил ипотеку дешевле, но покупатели не торопятся.\n\n"
        "Ставки и рассрочка:\n\n"
        "Банк «Северный» снизил ставку по семейной ипотеке до 5,5%, а «Кварта» предлагает "
        "рассрочку с первым взносом 10%.\n\n"
        "Спрос в регионах:\n\n"
        "Acme Realty насчитала на 12% больше заявок в регионах, но арендаторы готовы ждать.\n\n"
        "Что это значит:\n\n"
        "Дешёвая ипотека поддерживает спрос там, где выросли лимиты, а не везде."
    ),
    digest_revised=(
        "Недельный дайджест: Ставки снижаются, покупатели выжидают\n\n"
        "Неделя показала, что дешёвая ипотека сама по себе не разгоняет покупки.\n\n"
        "Ставки и рассрочка:\n\n"
        "Банк «Северный» снизил ставку по семейной ипотеке до 5,5%, а «Кварта» предлагает "
        "рассрочку с первым взносом 10%.\n\n"
        "Спрос в регионах:\n\n"
        "Acme Realty насчитала на 12% больше заявок в регионах, но арендаторы готовы ждать.\n\n"
        "Что это значит:\n\n"
        "Дешёвая ипотека поддерживает спрос там, где выросли лимиты, а не по всей стране."
    ),
    digest_english=(
        "Rates fall, buyers wait\n\n"
        "The week showed that a cheaper mortgage alone does not speed up buying.\n\n"
        "Rates and instalments:\n\n"
        "Severny Bank cut its family mortgage rate to 5.5%, and Kvarta offers instalments "
        "with a 10% down payment.\n\n"
        "Demand in the regions:\n\n"
        "Acme Realty counted 12% more applications in the regions, while renters are ready to wait.\n\n"
        "What this means:\n\n"
        "A cheaper mortgage supports demand where the limits grew, not across the country."
    ),
    digest_cover="Карта города с отмеченными новостройками и ключ на переднем плане, спокойные тона.",
    messenger_long=(
        "Ипотека и жильё: Банки снижают ставки по семейной ипотеке\n\n"
        "🏦 Банк «Северный» снизил ставку по семейной ипотеке до 5,5%, и снижение действует "
        "для всех новых договоров с 1 ноября этого года.\n\n"
        "📈 По данным банка, заявок на ипотеку станет больше примерно на 20% уже в первые "
        "месяцы после снижения.\n\n"
        "🏠 Застройщик «Кварта» предлагает рассрочку с первым взносом 10% в трёх районах города.\n\n"
        "✅ Снижение поддержит спрос там, где лимиты семейной ипотеки уже выросли."
    ),
    messenger=(
        "Ипотека и жильё: Банки снижают ставки по семейной ипотеке\n\n"
        "🏦 Банк «Северный» снизил ставку по семейной ипотеке до 5,5%.\n\n"
        "📈 Банк ждёт роста заявок на 20%.\n\n"
        "🏠 «Кварта» предлагает рассрочку с взносом 10%.\n\n"
        "✅ Снижение поддержит спрос там, где выросли лимиты."
    ),
    messenger_revised=(
        "Ипотека и жильё: Банки снижают ставки по семейной ипотеке\n\n"
        "🏦 Банк «Северный» снизил ставку по семейной ипотеке до 5,5% с 1 ноября.\n\n"
        "📈 По данным банка, заявок станет больше на 20%.\n\n"
        "🏠 «Кварта» предлагает рассрочку с первым взносом 10%.\n\n"
        "✅ Снижение поддержит спрос там, где выросли лимиты."
    ),
    dzen="Версия для Дзена: ставки по семейной ипотеке снижаются.",
)


def _register_moderator(service: AINewsService, login: str = "editor.mortgage") -> str:
    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id,
        login=login,
        role=ROLE_MODERATOR,
        password_hash=hash_password("owner-edition-pass"),
        email=f"{login}@ainewsdesk.ru",
    )
    service.editorial_for(account_id).update_topic_plan(MORTGAGE_PLAN, actor=f"moderator:{login}")
    return account_id


@pytest.fixture()
def desk() -> AINewsService:
    """A service on the trail's settings: the administrator's plan is the trail's configuration."""
    settings = trail_settings()
    return AINewsService(settings=settings, db=Database(":memory:"), generator=ContentGenerator(settings))


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_the_administrators_prompts_are_the_recorded_ones(desk: AINewsService, scenario: str) -> None:
    """The administrator's settings tell the generator the AI edition: not one byte moves."""

    logs = run_trail(scenario, AI_FIXTURE, configure=desk.editorial.apply_to)
    assert_trail(f"{AI_FIXTURE.name}_{scenario}", logs)


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_a_moderators_prompts_name_the_rubric_and_not_the_ai_niche(desk: AINewsService, scenario: str) -> None:
    """Persona, rubric of quality, skeleton, cover: the moderator's rubric, never an AI publication."""

    moderator = _register_moderator(desk)
    logs = run_trail(scenario, MORTGAGE_FIXTURE, configure=desk.editorial_for(moderator).apply_to)

    hits = [
        (entry["kind"], part, sorted(set(AI_NICHE.findall(entry[part]))))
        for entry in logs
        for part in ("system_prompt", "user_prompt")
        if AI_NICHE.search(entry[part])
    ]
    assert hits == []
    assert_trail(f"{MORTGAGE_FIXTURE.name}_{scenario}", logs)


def _prompt_log(service: AINewsService, draft_id: str) -> dict[str, dict[str, str]]:
    row = service.db.conn.execute(
        "SELECT metadata_json FROM post_drafts WHERE draft_id = ?", (draft_id,)
    ).fetchone()
    entries = json.loads(json.loads(row["metadata_json"])["prompt_logs_json"])
    return {entry["kind"]: entry for entry in entries}


def test_two_owners_in_a_row_each_write_under_their_own_edition(service: AINewsService, sample_raw_items) -> None:
    """The shared generator carries whichever owner's edition was applied last.

    A moderator generates, then the administrator, then the moderator again --
    the pattern of `tests/test_owner_settings.py`: the administrator's draft
    proves the moderator's edition did not follow the process into the next
    run, and the moderator's second draft proves the administrator's did not
    either. Offline profile: the prompts are logged all the same.
    """

    moderator = _register_moderator(service)

    theirs = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date="2026-09-14", owner_account_id=moderator
    )
    mine = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-09-15")
    theirs_again = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date="2026-09-16", owner_account_id=moderator
    )

    for draft in (theirs, theirs_again):
        log = _prompt_log(service, draft.draft_id)
        assert log["post_summary"]["system_prompt"].startswith(
            f"Ты аналитический редактор издания новостей на тему «{MORTGAGE_LABEL}». "
        )
        assert log["post_translation"]["system_prompt"].startswith(
            f'You are the English-language editor of a news publication on "{MORTGAGE_LABEL_EN}". '
        )
        assert log["image_generation"]["user_prompt"].startswith(
            f"Обложка для новостей. Тема: {MORTGAGE_LABEL}. "
        )
        systems = " ".join(entry["system_prompt"] for entry in log.values())
        assert AI_NICHE.findall(systems) == []

    log = _prompt_log(service, mine.draft_id)
    assert log["post_summary"]["system_prompt"].startswith("Ты аналитический редактор AI-издания. ")
    assert log["post_translation"]["system_prompt"].startswith(
        "You are the English-language editor of an AI publication. "
    )
    assert log["image_generation"]["user_prompt"].startswith("Обложка для AI-новостей. ")
