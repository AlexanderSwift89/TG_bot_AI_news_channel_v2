"""Sources of a post must be the material the post actually rests on.

The reported defect: a post about AI in industry listed ten sources, among them a
general-science article about a new species of spider. The day had little on-topic
material, and the pool was widened to the whole fetched feed.
"""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime

import pytest

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.models import NormalizedNewsItem, RawNewsItem
from app.service import AINewsService
from tests import _frontend as fe

TOPIC = "llm_and_agents"


def _generator(settings: Settings) -> ContentGenerator:
    return ContentGenerator(settings=settings)


def _service(settings: Settings) -> AINewsService:
    return AINewsService(
        settings=settings, db=Database(":memory:"), generator=_generator(settings)
    )


def _item(title: str, quality: float = 1.0) -> NormalizedNewsItem:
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


def _raw(title: str, url: str, language: str = "ru") -> RawNewsItem:
    return RawNewsItem(
        source_name="rss",
        title=title,
        url=url,
        language=language,
        published_at=datetime.now(UTC).replace(tzinfo=None),
    )


def test_material_outside_the_subject_is_never_cited(settings: Settings) -> None:
    generator = _generator(settings)
    spider = _item("Новый вид пауков из Скалистых гор поселился восточнее родственников")

    assert generator.is_ai_related(spider) is False
    pool, reason = generator.select_topic_pool([spider], TOPIC, minimum=3)
    assert pool == []
    assert "no related AI material" in (reason or "")


def test_a_thin_day_tops_up_only_to_the_minimum(settings: Settings) -> None:
    """A quiet day may borrow related material -- but only up to the floor.

    "Related" is about AI and outside the rubric's vocabulary. It used to be
    "Нейросети меняют отрасль", which only the whole-word comparison kept off
    the rubric: `нейросет` is one of its keywords (step DS-0.10).
    """
    generator = _generator(settings)
    on_topic = [_item("Новый LLM-agent ускоряет поддержку", quality=0.9)]
    related = [_item(f"Машинное обучение меняет отрасль {idx}", quality=0.5) for idx in range(6)]
    off_subject = [_item("Пауки переселились на 500 километров восточнее", quality=1.0)]

    pool, reason = generator.select_topic_pool(
        on_topic + related + off_subject, TOPIC, minimum=3
    )

    assert len(pool) == 3, "the pool stops at the minimum instead of filling the post"
    assert pool[0] == on_topic[0], "on-topic material is cited first"
    assert all(generator.is_ai_related(item) for item in pool)
    assert "topped up with 2 related AI items" in (reason or "")


def test_a_day_with_enough_on_topic_material_cites_only_that(settings: Settings) -> None:
    generator = _generator(settings)
    on_topic = [_item(f"Agent и prompt меняют практику {idx}") for idx in range(4)]
    related = [_item(f"Машинное обучение меняет отрасль {idx}") for idx in range(5)]

    pool, reason = generator.select_topic_pool(on_topic + related, TOPIC, minimum=3)

    assert len(pool) == 4
    assert reason is None
    assert all(generator.topic_relevance(item, TOPIC) > 0 for item in pool)


def test_the_domain_gate_does_not_fire_on_a_lookalike_word(settings: Settings) -> None:
    """`ai` must not be found inside `Airlines`, or the gate would admit anything."""
    generator = _generator(settings)
    assert generator.is_ai_related(_item("Airlines report record profits")) is False
    assert generator.is_ai_related(_item("AI update in production")) is True


def test_a_generated_post_cites_no_unrelated_article(settings: Settings) -> None:
    """End to end: an off-subject article in the feed never reaches `source_links`."""
    service = _service(settings)
    feed = [
        _raw("Новый LLM-agent ускоряет корпоративную поддержку", "https://example.ru/a"),
        _raw("Prompt-инженерия входит в стандарт разработки", "https://example.ru/b"),
        _raw("Copilot для аналитиков вышел из пилота", "https://example.ru/c"),
        _raw("Новый вид пауков поселился в 500 километрах восточнее", "https://nplus1.ru/s"),
    ]

    draft = service.ingest_and_prepare(feed, scheduled_post_date="2026-01-05", topic=TOPIC)

    cited = {link["url"] for link in draft.source_links}
    assert "https://nplus1.ru/s" not in cited
    assert cited, "the on-topic articles are still cited"
    assert all("пауков" not in link["title"] for link in draft.source_links)


# --- Keywords find their word forms (step DS-0.10) ---------------------------------
#
# The defaults of the AI rubrics are stems (`нейросет`, `внедрен`, `регулирован`)
# and the console told moderators to write stems, but keywords were compared as
# whole words: a stem found nothing (finding of role 6, `docs/discovery/06-llm.md`).
# The `settings` fixture hides that by adding `ai` and `ии` to every rubric, so
# these tests use the vocabulary as it ships.


def _shipped_keywords() -> dict[str, list[str]]:
    factory = Settings.model_fields["topic_keywords"].default_factory
    assert factory is not None
    return factory()


def _generator_with(keywords: dict[str, list[str]], settings: Settings) -> ContentGenerator:
    return ContentGenerator(settings=settings.model_copy(update={"topic_keywords": keywords}))


def _finds(keyword: str, title: str, settings: Settings) -> bool:
    generator = _generator_with({**_shipped_keywords(), TOPIC: [keyword]}, settings)
    return generator.topic_relevance(_item(title), TOPIC) > 0


@pytest.mark.parametrize(
    ("topic", "title"),
    [
        ("llm_and_agents", "Нейросети научились читать рентген"),
        ("llm_and_agents", "Агенты взяли на себя первую линию поддержки"),
        ("ai_in_business", "Банки ускорили внедрение генеративных моделей"),
        ("ai_in_business", "Стартапы привлекли рекордные инвестиции"),
        ("ai_in_development", "Фреймворки для обучения стали быстрее"),
        ("ai_in_development", "The model releases of the week"),
        ("robotics_and_hardware", "Роботы-курьеры вышли на улицы"),
        ("robotics_and_hardware", "Дроны доставили посылки за город"),
        ("ai_regulation_and_security", "Регулирование ИИ ужесточат с весны"),
        ("ai_regulation_and_security", "Конфиденциальность данных в облаке под вопросом"),
    ],
)
def test_the_ai_rubric_defaults_find_their_word_forms(settings: Settings, topic: str, title: str) -> None:
    """Each headline carries a word form of a default keyword and no keyword whole."""
    generator = _generator_with(_shipped_keywords(), settings)
    item = _item(title)

    assert generator.topic_relevance(item, topic) > 0
    assert generator.filter_items_by_topic([item], topic) == [item]


@pytest.mark.parametrize(
    ("keyword", "title", "found"),
    [
        ("ai", "AI update in production", True),
        ("ai", "Airlines report record profits", False),
        ("ии", "ИИ проверит договоры", True),
        ("ии", "Компании урезали бюджеты", False),
        ("чип", "Новый чип для дронов", True),
        ("чип", "Чипсы подорожали", False),
        ("api", "New API for agents", True),
        ("api", "Capital markets rallied", False),
        ("edge ai", "Edge AI accelerators ship", True),
        ("edge ai", "The edge aims to grow", False),
    ],
)
def test_a_word_of_three_letters_or_fewer_finds_only_itself(
    settings: Settings, keyword: str, title: str, found: bool
) -> None:
    """As a prefix `ai` would fire on `airlines` and `чип` on `чипсы`; in a phrase
    the rule holds for its last word. And a keyword never starts inside a word:
    `api` is not found in `capital`."""
    assert _finds(keyword, title, settings) is found


def _lede(language: str) -> str:
    text = fe.i18n()
    start = text.index(f"\n  {language}: {{\n")
    end = text.index("\n  },", start)
    raw = re.search(r'^\s+"topics\.catalogueLede": "((?:[^"\\]|\\.)*)",?$', text[start:end], re.M)
    assert raw is not None, language
    return json.loads(f'"{raw.group(1)}"')


def test_the_console_hint_states_the_rule_the_selection_applies(settings: Settings) -> None:
    """`topics.catalogueLede` told moderators to add stems while a stem found
    nothing. It now gives the rule, and its examples hold, in both languages."""
    for language in ("ru", "en"):
        lede = _lede(language)
        for example in ("нейросет", "нейросети", "нейросетей", "robots", "ии", "ai", "чип", "чипы", "чипов"):
            assert example in lede, (language, example)

    assert _finds("нейросет", "нейросети", settings)
    assert _finds("нейросет", "нейросетей", settings)
    assert _finds("robot", "robots", settings)
    assert not _finds("чип", "чипы", settings)
    assert _finds("чипы", "чипы", settings) and _finds("чипов", "чипов", settings)
