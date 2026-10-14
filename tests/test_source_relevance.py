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
from app.content_generation import MIN_FORMS_STEM_LETTERS, ContentGenerator, query_keyword
from app.db import Database
from app.dedup import select_items_with_ratio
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
    "Нейросети меняют отрасль", which the rubric takes for its own since
    `нейросет*` is one of its keywords (step DS-0.10).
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


# --- Keywords: a whole word, every form by a star (step DS-0.10) -------------------
#
# The defaults of the AI rubrics were stems (`нейросет`, `внедрен`) and the console
# told moderators to write stems, but keywords were compared as whole words: a stem
# found nothing (finding of role 6, `docs/discovery/06-llm.md`). Taking every keyword
# as a prefix found the forms -- and words of other families with them: the review
# of part 3 of wave 0 saw «…сообщает агентство Moody's» under «LLM и агенты» and a
# new species of spider first under «ИИ в разработке». A keyword is a whole word
# again, a Latin one with its plural, and `*` at the end of a word asks for every
# form. The `settings` fixture adds `ai` and `ии` to every rubric, so these tests
# use the vocabulary as it ships.


def _shipped_keywords() -> dict[str, list[str]]:
    factory = Settings.model_fields["topic_keywords"].default_factory
    assert factory is not None
    return factory()


def _generator_with(keywords: dict[str, list[str]], settings: Settings) -> ContentGenerator:
    return ContentGenerator(settings=settings.model_copy(update={"topic_keywords": keywords}))


def _finds(keyword: str, title: str, settings: Settings) -> bool:
    generator = _generator_with({**_shipped_keywords(), TOPIC: [keyword]}, settings)
    return generator.topic_relevance(_item(title), TOPIC) > 0


def _news(title: str, summary: str, language: str, quality: float) -> NormalizedNewsItem:
    return NormalizedNewsItem(
        source_name="rss" if language == "ru" else "gnews",
        title=title,
        canonical_url=f"https://example.{language}/{abs(hash(title))}",
        dedup_signature=title[:20],
        language=language,
        quality_score=quality,
        published_at=datetime.now(UTC).replace(tzinfo=None),
        summary=summary,
    )


@pytest.mark.parametrize(
    ("topic", "title"),
    [
        ("llm_and_agents", "Нейросети научились читать рентген"),
        ("llm_and_agents", "Агенты взяли на себя первую линию поддержки"),
        ("llm_and_agents", "Сбер показал ИИ-агента для поддержки клиентов"),
        ("llm_and_agents", "Большие языковые модели подешевели вдвое"),
        ("llm_and_agents", "OpenAI ships agents for teams"),
        ("ai_in_business", "Банки ускорили внедрение генеративных моделей"),
        ("ai_in_business", "Стартапы привлекли рекордные инвестиции"),
        ("ai_in_business", "Корпоративные клиенты переходят на собственные модели"),
        ("ai_in_development", "Фреймворки для обучения стали быстрее"),
        ("ai_in_development", "The model releases of the week"),
        ("ai_in_development", "Сбер выложил модель с открытым кодом"),
        ("ai_in_development", "Разработчики получили доступ к новым инструментам"),
        ("robotics_and_hardware", "Роботы-курьеры вышли на улицы"),
        ("robotics_and_hardware", "Дроны доставили посылки за город"),
        ("robotics_and_hardware", "Robotics startup raises a round"),
        ("ai_regulation_and_security", "Регулирование ИИ ужесточат с весны"),
        ("ai_regulation_and_security", "Конфиденциальность данных в облаке под вопросом"),
        ("ai_regulation_and_security", "Кодекс этики в сфере ИИ подписали ещё десять компаний"),
    ],
)
def test_the_ai_rubric_defaults_find_their_word_forms(settings: Settings, topic: str, title: str) -> None:
    """Each headline carries a word form of a default keyword and no keyword whole."""
    generator = _generator_with(_shipped_keywords(), settings)
    item = _item(title)

    assert generator.topic_relevance(item, topic) > 0
    assert generator.filter_items_by_topic([item], topic) == [item]


# The headlines of the review, and their kin: a word of another family that a
# prefix took for the rubric's -- the stem it ran on from is in the comment.
OTHER_FAMILIES = [
    "Биологи сообщили об открытии нового вида пауков",  # открыт
    "Рейтинг девелопера понижен, сообщает агентство Moody's",  # агент
    "Европейское космическое агентство запустило зонд",  # агент
    "Началась разработка нового месторождения",  # разработк
    "Company promptly recalled its cars",  # prompt
    "Chipotle raises prices",  # chip
    "Новые правила этикета в офисе",  # этик
    "Компания устроила корпоратив",  # корпоратив, the party
    "Изучение иностранных языков в школах",  # языков
    "Бизнесмен купил футбольный клуб",  # бизнес
    "Дронт вымер триста лет назад",  # дрон
]


@pytest.mark.parametrize("title", OTHER_FAMILIES)
def test_no_default_rubric_takes_a_word_of_another_family(settings: Settings, title: str) -> None:
    generator = _generator_with(_shipped_keywords(), settings)
    item = _item(title)

    assert {topic: generator.topic_relevance(item, topic) for topic in _shipped_keywords()} == dict.fromkeys(
        _shipped_keywords(), 0
    )


def test_the_agency_does_not_reach_the_post_of_the_agents_rubric(settings: Settings) -> None:
    """The review's probe: the model's cut, widened by keywords, then the quota.

    The quota ranks by quality alone, so an item a keyword let in competes with
    the model's picks: «агентство Moody's» at 0.9 used to push them out.
    """
    generator = _generator_with(_shipped_keywords(), settings)
    cut = [
        _news("Сбер показал ИИ-агента для поддержки", "Агенты на базе LLM закрывают обращения.", "ru", 0.55),
        _news("Яндекс открыл API агентов", "Разработчики получили доступ к агентам.", "ru", 0.55),
        _news("OpenAI ships agent toolkit", "Agents can call tools.", "en", 0.55),
        _news("Anthropic updates Claude agents", "Claude agents get memory.", "en", 0.55),
    ]
    feed = cut + [
        _news("Рейтинг девелопера понижен", "Об этом сообщает агентство Moody's.", "ru", 0.9),
        _news("Курс рубля снизился", "Данные приводит агентство «Интерфакс».", "ru", 0.85),
        _news("Европейское космическое агентство запустило зонд", "", "ru", 0.8),
    ]

    pool, reason = generator.expand_topic_pool(
        cut, feed, "llm_and_agents", target_size=30, ru_ratio=0.7, minimum=3
    )
    selected, _ = select_items_with_ratio(pool, items_per_post=6, ru_ratio=0.7)

    assert reason is None
    assert pool == cut
    assert sorted(item.title for item in selected) == sorted(item.title for item in cut)


def test_the_spider_and_the_oil_field_stay_out_of_the_development_rubric(settings: Settings) -> None:
    """The review's second probe: `открыт` and `разработк` as prefixes put a new
    species of spider first under «ИИ в разработке», in the model's path and in
    the keyword fallback alike."""
    generator = _generator_with(_shipped_keywords(), settings)
    cut = [
        _news("Сбер выложил открытый фреймворк для агентов", "Фреймворк доступен на GitHub.", "ru", 0.5),
        _news("Anthropic releases SDK update", "The SDK adds tool use.", "en", 0.5),
        _news("A new benchmark for coding agents", "Agents are scored on real repositories.", "en", 0.5),
    ]
    off_family = [
        _news("Биологи сообщили об открытии нового вида пауков", "Пауки найдены в Перу.", "ru", 0.95),
        _news("Началась разработка нового месторождения", "Нефтяники приступили к бурению.", "ru", 0.9),
    ]

    pool, _ = generator.expand_topic_pool(
        cut, cut + off_family, "ai_in_development", target_size=30, ru_ratio=0.7, minimum=3
    )
    fallback, _ = generator.select_topic_pool(cut + off_family, "ai_in_development", 3)

    for chosen in (pool, fallback):
        assert {item.title for item in chosen} == {item.title for item in cut}


@pytest.mark.parametrize(
    ("keyword", "title", "found"),
    [
        ("авто", "Авто подорожали на десять процентов", True),
        ("авто", "Автор колонки ушёл из редакции", False),
        ("рост", "Рост ставок замедлился", True),
        ("рост", "В Ростове открыли новый мост", False),
        ("банк", "Банк снизил ставку по вкладам", True),
        ("банк", "Банкротство застройщика затянулось", False),
    ],
)
def test_a_keyword_without_a_star_is_a_whole_word(settings: Settings, keyword: str, title: str, found: bool) -> None:
    """A moderator's plan written by the old hint is full of such words."""
    assert _finds(keyword, title, settings) is found


@pytest.mark.parametrize(
    ("keyword", "title", "found"),
    [
        ("ипотек*", "Ставки по ипотеке снова выросли", True),
        ("ипотек*", "Ипотека подешевела", True),
        ("ипотек", "Ставки по ипотеке снова выросли", False),
        ("нейросет*", "Нейросетевые модели дешевеют", True),
        ("robot*", "Robotics startup raises a round", True),
        ("языков* модел*", "Большие языковые модели подешевели", True),
        ("языков* модел*", "Языковых моделей стало больше", True),
        ("языков* модел*", "Изучение иностранных языков", False),
        # The star is the moderator's word: it finds what it asks for.
        ("авто*", "Автор колонки ушёл из редакции", True),
    ],
)
def test_a_star_at_the_end_of_a_word_finds_the_words_that_begin_with_it(
    settings: Settings, keyword: str, title: str, found: bool
) -> None:
    assert _finds(keyword, title, settings) is found


@pytest.mark.parametrize(
    ("keyword", "title", "found"),
    [
        ("чип*", "Новый чип для дронов", True),
        ("чип*", "Чипы подорожали", False),
        ("чип*", "Чипсы подорожали", False),
        ("ai*", "AI update in production", True),
        ("ai*", "Airlines report record profits", False),
        ("рос*", "Россия запустила спутник", False),
    ],
)
def test_a_star_after_fewer_than_four_letters_is_ignored(
    settings: Settings, keyword: str, title: str, found: bool
) -> None:
    """`MIN_FORMS_STEM_LETTERS`: a stem that short runs on into other families."""
    assert MIN_FORMS_STEM_LETTERS == 4
    assert _finds(keyword, title, settings) is found


@pytest.mark.parametrize(
    ("keyword", "title", "found"),
    [
        ("ипо*тека", "Ипотека подешевела", False),
        ("ипо*тека", "Акция «ипо*тека» стартовала", True),
        ("*", "Нейросети научились читать рентген", False),
        ("***", "Нейросети научились читать рентген", False),
    ],
)
def test_a_star_inside_a_word_is_the_character_itself(
    settings: Settings, keyword: str, title: str, found: bool
) -> None:
    """Only the end of a word asks for forms; a plan with a star elsewhere is
    saved as written and finds the text as written."""
    assert _finds(keyword, title, settings) is found


@pytest.mark.parametrize(
    ("keyword", "title", "found"),
    [
        ("api", "New API for agents", True),
        ("api", "Capital markets rallied", False),
        ("нейросет*", "Сверхнейросети будущего", False),
        ("edge ai", "Edge AI accelerators ship", True),
        ("edge ai", "The edge aims to grow", False),
        ("open source", "Open source tools win", True),
    ],
)
def test_a_keyword_starts_at_the_start_of_a_word(settings: Settings, keyword: str, title: str, found: bool) -> None:
    """`api` is not found in `capital`, and a star does not change that; the
    words of a phrase may stand apart by any whitespace."""
    assert _finds(keyword, title, settings) is found


@pytest.mark.parametrize(
    ("keyword", "title", "found"),
    [
        ("agent", "Agents take over first-line support", True),
        ("agent", "The agency raised its outlook", False),
        ("prompt", "Prompts leak through plugins", True),
        ("prompt", "Company promptly recalled its cars", False),
        ("chip", "Chips are scarce again", True),
        ("chip", "Chipotle raises prices", False),
        ("box", "Boxes shipped on time", True),
        ("model release", "The model releases of the week", True),
        # A Cyrillic word has no such rule: its forms are listed or starred.
        ("агент", "Агенты взяли на себя поддержку", False),
    ],
)
def test_a_latin_word_finds_its_plural_and_nothing_longer(
    settings: Settings, keyword: str, title: str, found: bool
) -> None:
    """The plural rule of the domain gate (`_domain_term_pattern`)."""
    assert _finds(keyword, title, settings) is found


def test_every_star_of_the_defaults_counts() -> None:
    for keywords in _shipped_keywords().values():
        for keyword in keywords:
            for word in keyword.split():
                if word.endswith("*"):
                    assert sum(char.isalpha() for char in word.rstrip("*")) >= MIN_FORMS_STEM_LETTERS, word


def test_the_gnews_query_carries_no_star_and_fits_its_limit(settings: Settings) -> None:
    """GNews takes special characters only inside quotes and `q` up to 200
    characters (`docs/discovery/04-retrieval.md` §2): the star is the selection's
    syntax, and the query is the keyword without it."""
    service = _service(settings.model_copy(update={"topic_keywords": _shipped_keywords()}))

    for topic in _shipped_keywords():
        query = service._build_gnews_query_for_topic(topic)
        assert "*" not in query and len(query) <= 200, (topic, len(query))
    assert service._build_gnews_query_for_topic("llm_and_agents").endswith("OR нейросет OR языков модел")
    assert query_keyword("нейросет*") == "нейросет"
    assert query_keyword("языков* модел*") == "языков модел"
    assert query_keyword("open source") == "open source"
    assert query_keyword("ипо*тека") == "ипо*тека"


def _lede(language: str) -> str:
    text = fe.i18n()
    start = text.index(f"\n  {language}: {{\n")
    end = text.index("\n  },", start)
    raw = re.search(r'^\s+"topics\.catalogueLede": "((?:[^"\\]|\\.)*)",?$', text[start:end], re.M)
    assert raw is not None, language
    return json.loads(f'"{raw.group(1)}"')


def test_the_console_hint_states_the_rule_the_selection_applies(settings: Settings) -> None:
    """`topics.catalogueLede` gives the rule, and its examples hold, in both languages."""
    for language in ("ru", "en"):
        lede = _lede(language)
        for example in (
            "агент", "агентство", "agent", "agents", "нейросет*", "нейросети", "нейросетей",
            "чип*", "чипы", "чипов", "робот*",
        ):
            assert example in lede, (language, example)
    assert "четырёх" in _lede("ru") and "four" in _lede("en")
    assert MIN_FORMS_STEM_LETTERS == 4

    assert not _finds("агент", "агентство", settings)
    assert _finds("agent", "agents", settings)
    assert _finds("нейросет*", "нейросети", settings)
    assert _finds("нейросет*", "нейросетей", settings)
    assert _finds("чип*", "чип", settings) and not _finds("чип*", "чипы", settings)
    assert _finds("чипы", "чипы", settings) and _finds("чипов", "чипов", settings)
    assert _finds("робот*", "роботы", settings)
