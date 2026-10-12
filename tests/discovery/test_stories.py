"""The stories of a run (step DS-3.2): the address, SimHash-64, the cosine -- and the grey zone handed out, not decided.

What the plan asks (`docs/discovery/stage2/plan.md`, step 3.2): the same text
at two addresses is one story; a reprint that names the original by
`rel=canonical` is glued to it, and its link stays its own address; the grey
zone goes out to the grading of step 3.3 undecided; `canonicalize_url` -- the
laboratory's key -- is not touched. Candidates, texts and vectors are
synthetic: a vector is built to the cosine a case needs. No network, no model.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta

import pytest

from app.discovery import stories as st
from app.discovery.store import DiscoveryStore, PoolEntry
from app.discovery.stories import StoryCandidate, StoryParams, build_stories, hamming, save_stories, simhash64, url_key
from app.ingestion import canonicalize_url

T0 = datetime(2026, 10, 13, 3, 0, 0)
DIMS = 256
SERIES = ("yandexai", "text-embeddings-v2-doc", 256, "30.09.2026")
# The floors alone, no quantile: the cases below are about the layers, not about the run's background.
FLOORS = StoryParams(dup_quantile=None, story_quantile=None)

# An article of some 2 000 characters, invented: the text fingerprint is for texts this long.
ARTICLE = " ".join(
    [
        "Центральный банк в пятницу повысил ключевую ставку на два процентных пункта, до восемнадцати процентов годовых, "
        "сообщила пресс-служба регулятора.",
        "Решение совет директоров принял на внеочередном заседании после резкого ослабления рубля на валютных торгах в начале недели.",
        "Аналитики крупных банков ожидали повышения, однако его масштаб оказался больше консенсус-прогноза, который собирало "
        "информационное агентство.",
        "По словам председателя, регулятор будет следить за инфляционными ожиданиями населения и бизнеса и готов к дальнейшим "
        "шагам, если цены продолжат расти.",
        "Ставки по ипотеке и потребительским кредитам вырастут уже в ближайшие недели, считают эксперты рынка недвижимости и "
        "розничного кредитования.",
        "Застройщики опасаются падения спроса на новостройки, особенно в регионах, где доля льготной ипотеки в продажах превышает "
        "две трети.",
        "Министерство финансов заявило, что параметры бюджета на следующий год пересматривать не планирует, а дефицит останется "
        "в пределах прогноза.",
        "Доходность облигаций федерального займа после объявления решения поднялась на сорок базисных пунктов по всей длине кривой.",
        "Индекс Московской биржи к вечеру снизился почти на три процента, сильнее других дешевели акции девелоперов и "
        "потребительского сектора.",
        "Курс доллара на бирже опустился после решения, однако участники торгов называют реакцию сдержанной и временной.",
        "Вкладчики могут выиграть от решения: банки уже начали поднимать ставки по депозитам на срок от трёх месяцев до года.",
        "Следующее заседание по ключевой ставке запланировано на декабрь, и регулятор обещает опубликовать резюме дискуссии "
        "через две недели.",
        "Экономисты напоминают, что прошлый цикл ужесточения длился почти год, а снижение ставки началось только после "
        "замедления инфляции.",
        "Представители малого бизнеса просят сохранить программы субсидирования кредитов, без которых обслуживание займов "
        "станет непосильным.",
        "Региональные власти обсуждают меры поддержки ипотечных заёмщиков, включая компенсацию части процентов для молодых семей.",
    ]
)
MATCH_REPORT = " ".join(
    [
        "Футбольный клуб из Казани одержал победу в гостевом матче чемпионата со счётом три один, забив два мяча во втором тайме.",
        "Главный тренер команды поблагодарил болельщиков за поддержку и отметил игру молодых защитников.",
        "Следующий матч команда проведёт дома в субботу, билеты уже поступили в продажу на сайте клуба и в кассах стадиона.",
        "Капитан команды получил лёгкую травму голеностопа, однако врачи рассчитывают, что он восстановится к игре.",
    ]
)


def axis(index: int, weight: float = 1.0) -> list[float]:
    vector = [0.0] * DIMS
    vector[index] = weight
    return vector


def blend(*parts: tuple[int, float]) -> list[float]:
    """A vector of weights on axes: unit length when the squares add up to one."""

    vector = [0.0] * DIMS
    for index, weight in parts:
        vector[index] = weight
    return vector


def at_cosine(base: int, spare: int, cosine: float) -> list[float]:
    """A unit vector at `cosine` to the axis `base`, the rest on an axis of its own."""

    return blend((base, cosine), (spare, math.sqrt(1 - cosine * cosine)))


def candidate(
    candidate_id: str,
    *,
    vector: list[float] | None = None,
    language: str | None = "ru",
    hours: float | None = 0.0,
    url: str | None = None,
    canonical: str | None = None,
    title: str | None = None,
    lead: str | None = None,
    text: str | None = None,
    series: tuple[str, str, int, str] | None = SERIES,
) -> StoryCandidate:
    return StoryCandidate(
        candidate_id=candidate_id,
        url=url or f"https://site-{candidate_id}.example.ru/news/{candidate_id}",
        canonical=canonical,
        title=title or f"Заголовок {candidate_id}",
        lead=lead,
        text=text,
        language=language,
        published_at=None if hours is None else T0 + timedelta(hours=hours),
        vector=vector,
        series=series if vector is not None else None,
    )


def grouped(result: st.StoryResult) -> list[tuple[str, ...]]:
    return [story.members for story in result.stories]


# --- layer 0: the address, rel=canonical ---------------------------------------------------------


def test_the_same_material_at_its_mirrors_has_one_key_and_the_laboratorys_key_is_untouched() -> None:
    same = [
        "https://agency.example.ru/news/2026/10/13/rate",
        "http://www.agency.example.ru/news/2026/10/13/rate/",
        "https://m.agency.example.ru/news/2026/10/13/rate?utm_source=rss&utm_medium=feed",
        "https://amp.agency.example.ru/news/2026/10/13/rate/amp/#comments",
        "https://agency.example.ru/news/2026/10/13/rate?yclid=1&fbclid=2&from=main&gclid=3",
    ]
    assert {url_key(url) for url in same} == {"agency.example.ru/news/2026/10/13/rate"}
    assert url_key("https://agency.example.ru/news?id=2&page=1") == url_key("https://agency.example.ru/news?page=1&id=2")
    assert url_key("https://agency.example.ru/news?id=2") != url_key("https://agency.example.ru/news?id=3")
    assert url_key("https://agency.example.ru:8443/a") == "agency.example.ru:8443/a"
    assert url_key("https://m.ru/a") == "m.ru/a", "a host that is only a mirror's prefix keeps it"
    assert [url_key(url) for url in ("ftp://agency.example.ru/a", "javascript:alert(1)", "", None, "https://[::1")] == [None] * 5
    # `canonicalize_url` (`app/ingestion.py`) stays the key of the laboratory's protocol: no mirror,
    # no tracker but `utm_*` leaves it, and the stories never call it.
    assert canonicalize_url(same[1]) == "http://www.agency.example.ru/news/2026/10/13/rate"
    assert canonicalize_url(same[4]) == "https://agency.example.ru/news/2026/10/13/rate?yclid=1&fbclid=2&from=main&gclid=3"
    assert "canonicalize_url" not in st.__dict__


def test_the_same_text_at_two_addresses_is_one_story_without_any_vector() -> None:
    title, lead = "Банк повысил ставку", ARTICLE[:600]
    result = build_stories(
        [
            candidate("a", title=title, lead=lead, url="https://agency.example.ru/news/1"),
            candidate("b", title=title, lead=lead, url="https://portal.example.com/economy/77"),
            candidate("c", title="Другая новость дня", lead="Совсем о другом: погода на выходные будет солнечной и тёплой, без осадков."),
        ],
        FLOORS,
    )
    assert grouped(result) == [("a", "b"), ("c",)]
    assert result.stories[0].materials == (("a", "b"),)
    assert result.thresholds.story is None and result.without_vector == ("a", "b", "c")


def test_a_reprint_naming_the_original_by_canonical_is_glued_and_keeps_its_own_link() -> None:
    original = "https://www.agency.example.ru/news/123?utm_source=rss"
    reprint = "https://reprint.example.com/item/9"
    result = build_stories(
        [
            candidate("orig", url=original, title="Оригинал агентства"),
            candidate("copy", url=reprint, canonical="https://agency.example.ru/news/123/", title="Перепечатка с правкой"),
            candidate("other", url="https://other.example.ru/x", canonical="https://other.example.ru/x"),
        ],
        FLOORS,
    )
    [story, alone] = result.stories
    assert story.members == ("orig", "copy") and alone.members == ("other",)
    # The canonical address glued them; the post links to the pages that were fetched.
    assert story.links == (original, reprint)
    assert "https://agency.example.ru/news/123/" not in story.links


# --- layer 1: SimHash-64 -----------------------------------------------------------------------------


def test_simhash_holds_a_reprint_with_an_edit_and_parts_different_texts() -> None:
    edited = ARTICLE.replace("крупных банков", "ведущих банков")
    signed = ARTICLE + " Редакция продолжит следить за развитием событий."
    original = simhash64(ARTICLE)
    assert original is not None
    assert hamming(original, simhash64(edited) or 0) <= st.SIMHASH_DISTANCE
    assert hamming(original, simhash64(signed) or 0) <= st.SIMHASH_DISTANCE
    assert hamming(original, simhash64(MATCH_REPORT) or 0) > st.SIMHASH_DISTANCE
    assert simhash64("Слишком мало слов для отпечатка") is None
    # Case and «ё» do not change a word.
    assert simhash64(ARTICLE.upper().replace("Е", "Ё")) == original

    result = build_stories(
        [
            candidate("a", title="Ставка", lead="Короткий лид первого издания.", text=ARTICLE),
            candidate("b", title="Ставка выросла", lead="Другой короткий лид второго.", text=edited),
            candidate("c", title="Матч", lead="Короткий лид о матче.", text=MATCH_REPORT * 2),
            candidate("d", title="Подпись", text=signed),
        ],
        FLOORS,
    )
    assert grouped(result) == [("a", "b", "d"), ("c",)]
    assert result.stories[0].materials == (("a", "b", "d"),)


# --- layer 2: the cosine ---------------------------------------------------------------------------------


def background(count: int, first_axis: int = 100) -> list[StoryCandidate]:
    return [candidate(f"z{index}", vector=axis(first_axis + index)) for index in range(count)]


def test_a_pair_above_the_threshold_is_one_story_and_a_near_identical_one_one_material() -> None:
    result = build_stories(
        [
            candidate("a", vector=axis(0)),
            candidate("b", vector=at_cosine(0, 1, 0.85)),
            candidate("c", vector=axis(2)),
            candidate("d", vector=at_cosine(2, 3, 0.95)),
            *background(3),
        ],
        FLOORS,
    )
    assert grouped(result)[:2] == [("a", "b"), ("c", "d")]
    assert result.stories[0].materials == (("a",), ("b",))
    assert result.stories[1].materials == (("c", "d"),), "0.95 is past t_dup 0.92: one material"
    assert (result.thresholds.story, result.thresholds.duplicate) == (0.80, 0.92)
    assert result.grey == ()


def test_the_grey_zone_is_handed_out_and_not_decided() -> None:
    result = build_stories(
        [candidate("a", vector=axis(0)), candidate("b", vector=at_cosine(0, 1, 0.78)), *background(3)],
        FLOORS,
    )
    assert grouped(result)[:2] == [("a",), ("b",)], "below the threshold the two stay apart"
    [pair] = result.grey
    assert (pair.story_a, pair.story_b, pair.candidate_a, pair.candidate_b) == ("s001", "s002", "a", "b")
    assert pair.similarity == pytest.approx(0.78) and pair.cosine == pytest.approx(0.78)
    assert pair.threshold == pytest.approx(0.80)
    # Further below than the width of the zone: not grey either.
    far_below = build_stories([candidate("a", vector=axis(0)), candidate("b", vector=at_cosine(0, 1, 0.74))], FLOORS)
    assert far_below.grey == () and len(far_below.stories) == 2


def test_two_languages_take_a_lower_threshold() -> None:
    result = build_stories(
        [
            candidate("ru", vector=axis(0), language="ru"),
            candidate("en", vector=at_cosine(0, 1, 0.77), language="en"),
            candidate("ru2", vector=axis(2), language="ru"),
            candidate("ru3", vector=at_cosine(2, 3, 0.77), language="ru"),
        ],
        FLOORS,
    )
    assert grouped(result) == [("ru", "en"), ("ru2",), ("ru3",)]
    assert result.thresholds.story_cross_language == pytest.approx(0.75)
    [pair] = result.grey
    assert (pair.candidate_a, pair.candidate_b) == ("ru2", "ru3")


def test_no_pair_further_apart_than_72_hours_joins() -> None:
    result = build_stories(
        [
            candidate("old", vector=axis(0), hours=0),
            candidate("new", vector=at_cosine(0, 1, 0.97), hours=100),
            candidate("undated", vector=at_cosine(0, 2, 0.90), hours=None),
        ],
        FLOORS,
    )
    # A candidate without a date is near both; the two dated ones are 100 hours apart, so the
    # story of the first and the undated one never takes the last -- and is no grey pair with it.
    assert grouped(result) == [("old", "undated"), ("new",)]
    assert result.grey == ()


def test_average_linkage_makes_no_chains() -> None:
    a = axis(0)
    b = blend((0, 0.86), (1, math.sqrt(1 - 0.86**2)))
    y = (0.85 - 0.86 * 0.5) / math.sqrt(1 - 0.86**2)
    c = blend((0, 0.5), (1, y), (2, math.sqrt(1 - 0.25 - y * y)))
    result = build_stories([candidate("a", vector=a), candidate("b", vector=b), candidate("c", vector=c)], FLOORS)
    # a-b (0.86) and b-c (0.85) are close, a-c (0.5) is not: average linkage stops where single
    # linkage would chain the three, and the mean below the zone is no grey pair either.
    assert grouped(result) == [("a", "b"), ("c",)]
    assert result.grey == ()


def test_a_narrow_topic_raises_the_threshold_by_its_quantile() -> None:
    s = math.sqrt(0.84)
    pair = [blend((0, s), (1, 0.3), (2, math.sqrt(0.07))), blend((0, s), (1, 0.3), (3, math.sqrt(0.07)))]
    others = [blend((0, s), (4 + index, 0.4)) for index in range(3)]
    candidates = [candidate("a", vector=pair[0]), candidate("b", vector=pair[1])] + [
        candidate(f"o{index}", vector=vector) for index, vector in enumerate(others)
    ]

    by_floors = build_stories(candidates, FLOORS)
    by_quantile = build_stories(candidates)

    assert grouped(by_floors) == [("a", "b", "o0", "o1", "o2")]
    # Everything resembles everything at 0.84: the quantile of the run lifts both thresholds.
    assert by_quantile.thresholds.story == pytest.approx(0.84 + 0.91 * 0.09)
    assert by_quantile.thresholds.duplicate == pytest.approx(0.84 + 0.955 * 0.09)
    assert grouped(by_quantile) == [("a", "b"), ("o0",), ("o1",), ("o2",)]
    assert by_quantile.thresholds.pairs == 10


def test_a_vector_of_another_series_is_not_compared() -> None:
    result = build_stories(
        [
            candidate("a", vector=axis(0)),
            candidate("b", vector=at_cosine(0, 1, 0.9)),
            candidate("c", vector=axis(0), series=("yandexai", "text-embeddings-v2-doc", 256, "01.01.2027")),
            candidate("d"),
        ],
        FLOORS,
    )
    assert grouped(result) == [("a", "b"), ("c",), ("d",)]
    assert result.without_vector == ("c", "d")
    assert result.thresholds.series == SERIES


def test_thirty_stories_of_four_come_out_as_thirty_and_twice_the_same() -> None:
    candidates = []
    spare = 30
    for story in range(30):
        for member in range(4):
            candidates.append(candidate(f"c{story:02d}{member}", vector=blend((story, math.sqrt(0.9)), (spare, math.sqrt(0.1)))))
            spare += 1
    result = build_stories(candidates, FLOORS)
    assert len(result.stories) == 30
    assert all(story.members == tuple(f"c{index:02d}{member}" for member in range(4)) for index, story in enumerate(result.stories))
    assert [story.story_id for story in result.stories[:3]] == ["s001", "s002", "s003"]
    assert build_stories(candidates, FLOORS) == result
    assert result.story_of("c071").story_id == "s008" and result.assignment["c290"] == "s030"


def test_one_id_is_one_candidate() -> None:
    with pytest.raises(ValueError, match="id of its own"):
        build_stories([candidate("a"), candidate("a")])


# --- the search file ------------------------------------------------------------------------------------------


def test_the_stories_of_a_run_are_kept_in_the_search_file_and_replaced_by_the_next_cut() -> None:
    store = DiscoveryStore.open(":memory:", create=True)
    assert store is not None
    store.put_candidates(
        "run-1", "acct-1", [PoolEntry(candidate_id=name, url=f"https://n.example.ru/{name}", host="n.example.ru", channel="search") for name in "abc"]
    )
    first = build_stories([candidate("a", vector=axis(0)), candidate("b", vector=at_cosine(0, 1, 0.9)), candidate("c", vector=axis(2))], FLOORS)

    assert save_stories(store, "run-1", first, now=T0) == 2
    assert [(row.story_id, row.head_candidate_id, row.size) for row in store.stories("run-1")] == [("s001", "a", 2), ("s002", "c", 1)]
    with store.lock:
        kept = dict(store.conn.execute("SELECT candidate_id, story_id FROM candidates WHERE run_id = 'run-1'").fetchall())
    assert kept == {"a": "s001", "b": "s001", "c": "s002"}

    apart = build_stories([candidate("a", vector=axis(0)), candidate("b", vector=axis(1)), candidate("c", vector=axis(2))], FLOORS)
    assert save_stories(store, "run-1", apart, now=T0) == 3
    assert [row.story_id for row in store.stories("run-1")] == ["s001", "s002", "s003"]
    assert store.stories("run-2") == [] and save_stories(None, "run-1", apart) == 0
    # Fourteen days, by the job's retention (plan §2.3).
    assert store.purge(T0 + timedelta(days=15))["stories"] == 3
