"""The top-up of a short day with other AI material: the owner's setting.

Step DS-0b.2 of the Discovery v2 stage 2 plan (decision R-D41;
`openspec/changes/v1-topic-fixes-v1`). When a day has less on-topic material
than the minimum, v1 used to borrow «другими материалами про ИИ»
(`AI_DOMAIN_TERMS`) -- somebody else's news for a niche that is not AI. The
administrator's day still does, exactly as before; every other owner's day
does not until the administrator switches it on for them: a short day is an
honest thin day, and the desk says why where it used to say what was borrowed.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.config import Settings
from app.content_generation import NO_TOP_UP_REASON, ContentGenerator
from app.editorial_settings import AI_TOP_UP_SETTING_KEY
from app.models import NormalizedNewsItem, RawNewsItem
from app.moderation_api import build_app
from app.owner_settings import AccountSettingsStore
from app.service import AINewsService
from app.topic_plan import validate_plan_payload

TOPIC = "mortgage_housing"
POST_DATE = "2026-08-03"
MODERATOR_PASSWORD = "ai-top-up-moderator"
MORTGAGE_PLAN = {
    "topics": [
        {
            "slug": TOPIC,
            "label_ru": "Ипотека и рынок жилья",
            "label_en": "Mortgages and housing",
            "keywords": ["ипотек*"],
        }
    ],
    "schedule": {str(weekday): TOPIC for weekday in range(5)},
}
ON_TOPIC = "Ставки по ипотеке снизились"
AI_ITEMS = ("Нейросеть ускорила поддержку клиентов банка", "ИИ-агенты вышли в продажи", "AI model update ships")


def _raw_feed() -> list[RawNewsItem]:
    # Dated on the day, so a regeneration finds them in the day's corpus.
    published = datetime(2026, 8, 3, 5, 0)
    titles = [ON_TOPIC, *AI_ITEMS, "Новый вид пауков поселился восточнее"]
    return [
        RawNewsItem(
            source_name="https://feed.example/rss",
            title=title,
            url=f"https://feed.example/news/{index}",
            language="en" if title.isascii() else "ru",
            published_at=published,
        )
        for index, title in enumerate(titles, start=1)
    ]


def _moderator(service: AINewsService, login: str = "editor.mortgage") -> str:
    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id,
        login=login,
        role=ROLE_MODERATOR,
        password_hash=hash_password(MODERATOR_PASSWORD),
        email=f"{login}@ainewsdesk.ru",
    )
    service.editorial_for(account_id).update_topic_plan(MORTGAGE_PLAN, actor=f"moderator:{login}")
    return account_id


def _day(service: AINewsService, owner: str | None):
    return service.ingest_and_prepare(
        _raw_feed(), scheduled_post_date=POST_DATE, topic=TOPIC, owner_account_id=owner
    )


def _cited(draft) -> set[str]:
    return {link["title"] for link in draft.source_links}


@pytest.fixture()
def desk(service: AINewsService) -> AINewsService:
    """The administrator writes about mortgages too, so both days ask the same rubric."""
    service.editorial.update_topic_plan(MORTGAGE_PLAN, actor="admin:test")
    return service


# --- whose day borrows -----------------------------------------------------------------


def test_an_owner_who_is_not_the_administrator_gets_no_ai_top_up(desk: AINewsService) -> None:
    owner = _moderator(desk)

    draft = _day(desk, owner)

    assert _cited(draft) == {ON_TOPIC}
    reason = draft.metadata["topic_selection_reason"]
    assert "below the minimum of 3" in reason and NO_TOP_UP_REASON in reason
    assert "topped up with" not in reason.replace(NO_TOP_UP_REASON, "")
    assert desk.editorial_for(owner).ai_top_up is False


def test_the_administrators_day_tops_up_as_before(desk: AINewsService) -> None:
    draft = _day(desk, None)

    assert ON_TOPIC in _cited(draft)
    assert len(_cited(draft) & set(AI_ITEMS)) == 2, "topped up to the minimum of 3, as before"
    assert NO_TOP_UP_REASON not in draft.metadata["topic_selection_reason"]
    assert desk.editorial.ai_top_up is True


def test_the_shared_generator_follows_the_owner_of_each_day(desk: AINewsService) -> None:
    """One generator serves every owner in turn: the switch is applied with
    the rest of the owner's settings at the start of each day."""
    owner = _moderator(desk)

    reasons = [_day(desk, who).metadata["topic_selection_reason"] for who in (owner, None, owner, None)]

    assert [NO_TOP_UP_REASON in reason for reason in reasons] == [True, False, True, False]


def test_the_administrator_switches_it_per_owner(desk: AINewsService) -> None:
    owner = _moderator(desk)
    other = _moderator(desk, "editor.other")

    card = desk.editorial_for(owner).update_ai_top_up(True, actor="admin:alexa")
    desk.editorial.update_ai_top_up(False, actor="admin:alexa")

    assert card["ai_top_up"] is True and card["ai_top_up_is_custom"] is True
    assert _cited(_day(desk, owner)) & set(AI_ITEMS)
    assert _cited(_day(desk, other)) == {ON_TOPIC}
    assert _cited(_day(desk, None)) == {ON_TOPIC}
    assert AccountSettingsStore(desk.db, owner).read(AI_TOP_UP_SETTING_KEY) == "true"


def test_a_regeneration_keeps_the_owners_switch(desk: AINewsService) -> None:
    owner = _moderator(desk)
    first = _day(desk, owner)

    regenerated = desk.drafts._regenerate_from_sources(
        scheduled_post_date=POST_DATE, topic=TOPIC, parent_draft_id=first.draft_id, regenerate_attempts=1
    )

    assert regenerated.owner_account_id == owner
    assert not _cited(regenerated) & set(AI_ITEMS)
    assert NO_TOP_UP_REASON in regenerated.metadata["topic_selection_reason"]


# --- the two places a short day borrowed ------------------------------------------------


def _item(title: str, quality: float = 0.5) -> NormalizedNewsItem:
    return NormalizedNewsItem(
        source_name="rss",
        title=title,
        canonical_url=f"https://example.ru/{abs(hash(title))}",
        dedup_signature=title[:20],
        language="ru",
        quality_score=quality,
        published_at=datetime.now(UTC).replace(tzinfo=None),
        summary="",
    )


def _generator(settings: Settings, keywords: list[str]) -> ContentGenerator:
    generator = ContentGenerator(settings=settings)
    plan = dict(MORTGAGE_PLAN, topics=[dict(MORTGAGE_PLAN["topics"][0], keywords=keywords)])
    generator.set_topic_catalogue(validate_plan_payload(plan))
    return generator


@pytest.mark.parametrize("keywords", [["ипотек*"], []])
def test_expand_topic_pool_borrows_nothing_when_switched_off(settings: Settings, keywords: list[str]) -> None:
    """With a vocabulary the floor is not topped up; without one, the AI
    material that stood in for the vocabulary is not taken either."""
    cut = [_item(ON_TOPIC)]
    feed = cut + [_item(title) for title in AI_ITEMS]
    generator = _generator(settings, keywords)

    on, _ = generator.expand_topic_pool(cut, feed, TOPIC, target_size=30, ru_ratio=0.7, minimum=3)
    generator.set_ai_top_up(False)
    off, reason = generator.expand_topic_pool(cut, feed, TOPIC, target_size=30, ru_ratio=0.7, minimum=3)

    assert len(on) > 1 and {item.title for item in on} - {ON_TOPIC} <= set(AI_ITEMS)
    assert off == cut
    assert reason == f"topic '{TOPIC}': 1 on-topic of 4 fetched, below the minimum of 3; {NO_TOP_UP_REASON}"


def test_the_keyword_fallback_borrows_nothing_when_switched_off(settings: Settings) -> None:
    items = [_item(ON_TOPIC)] + [_item(title) for title in AI_ITEMS]
    generator = _generator(settings, ["ипотек*"])
    generator.set_ai_top_up(False)

    pool, reason = generator.select_topic_pool(items, TOPIC, minimum=3)

    assert [item.title for item in pool] == [ON_TOPIC]
    assert reason == f"topic '{TOPIC}': 1 on-topic of 4 fetched, below the minimum of 3; {NO_TOP_UP_REASON}"


def test_a_bare_generator_speaks_for_the_administrator(settings: Settings) -> None:
    """Scripts, the lab and the tests build one: it tops up, as it always did."""
    assert ContentGenerator(settings=settings).ai_top_up is True


# --- the administrator's switch ----------------------------------------------------------


@pytest.fixture()
def clients(settings: Settings, desk: AINewsService, sign_in, email_outbox):
    from types import SimpleNamespace

    app = build_app(settings=settings, service=desk)
    owner = _moderator(desk)
    moderator = TestClient(app)
    sign_in(moderator, "editor.mortgage", MODERATOR_PASSWORD)
    admin = TestClient(app)
    sign_in(admin, settings.moderator_login, settings.moderator_password)
    return SimpleNamespace(owner=owner, moderator=moderator, admin=admin)


def test_the_card_says_whose_day_borrows(clients) -> None:
    theirs = clients.admin.get("/api/moderation/source-feeds", params={"owner": clients.owner}).json()
    own = clients.admin.get("/api/moderation/source-feeds").json()

    assert (theirs["ai_top_up"], theirs["ai_top_up_is_custom"]) == (False, False)
    assert (own["ai_top_up"], own["ai_top_up_is_custom"]) == (True, False)


def test_the_administrator_switches_an_owners_top_up_through_the_selector(clients, desk) -> None:
    switched = clients.admin.post(
        "/api/moderation/source-feeds/ai-top-up", json={"enabled": True}, params={"owner": clients.owner}
    )

    assert switched.status_code == 200, switched.text
    assert switched.json()["ai_top_up"] is True and switched.json()["message"] == "ai top-up updated"
    assert desk.editorial_for(clients.owner).ai_top_up is True
    assert desk.editorial.ai_top_up is True


def test_a_moderator_cannot_switch_it_on_for_themselves(clients, desk) -> None:
    refused = clients.moderator.post("/api/moderation/source-feeds/ai-top-up", json={"enabled": True})

    assert refused.status_code == 403
    assert desk.editorial_for(clients.owner).ai_top_up is False


def test_the_overview_and_a_missing_owner_switch_nothing(clients) -> None:
    overview = clients.admin.post(
        "/api/moderation/source-feeds/ai-top-up", json={"enabled": True}, params={"owner": "all"}
    )
    missing = clients.admin.post(
        "/api/moderation/source-feeds/ai-top-up", json={"enabled": True}, params={"owner": "acc-nobody"}
    )

    assert (overview.status_code, overview.json()["code"]) == (422, "owner_required")
    assert (missing.status_code, missing.json()["code"]) == (404, "not_found")


def test_the_thin_day_says_why_on_the_owners_desk(clients, desk) -> None:
    """Where the reason of the top-up used to be: the sources line of the day's summary."""
    _day(desk, clients.owner)

    summary = clients.moderator.get("/api/pipeline/status/latest").json()["summary"]

    assert NO_TOP_UP_REASON in summary["sources"]
