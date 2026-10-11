"""Gates Q1-Q9 of a search query: deterministic, pure, and not fooled by a disguise.

Step DS-1.4 of `docs/discovery/stage2/plan.md` (`docs/discovery/07-topic-policy.md`
§5.3, R-D19, R-D30). The registers here are synthetic: an invented
organisation, an invented person and an invented title, synchronised into a
database of their own. No real name from a register and no formulation of a
forbidden request is in this file: a blocked query is built from a word of
getting a material -- the catalogue's own list -- and an invented name.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from app.config import Settings
from app.content_generation import query_keyword
from app.db import Database
from app.discovery import registries as reg
from app.discovery.policy import CATALOGUE, POLICY_VERSION
from app.discovery.policy import gates as g
from app.discovery.policy import registers as store
from app.discovery.policy.catalogue import TIER_ALLOWED, TIER_FORBIDDEN, TIER_RESTRICTED
from app.discovery.policy.fold import fold, skeleton
from app.discovery.policy.index import ENTITY_PERSON, ENTITY_TITLE, load_index, name_key

ORG = "Межрегиональное объединение «Вымышленный союз»"
PERSON = "Вымышленный Пётр Петрович"
TITLE = "Вымышленная книга о примерах"
AUTHOR = "Выдуманный Автор"


def _entry(ref: str, name: str, *addresses: str, kind: str = "organisation", mark: str | None = None):
    return reg.RegisterEntry(
        entry_ref=ref,
        entity_kind=kind,
        names=(name, *reg.quoted(name)),
        addresses=tuple(reg.to_address(address) for address in addresses),
        mark_kind=mark,
    )


@pytest.fixture(scope="module")
def gates() -> g.QueryGates:
    db = Database(":memory:")
    db.init_schema()
    moment = datetime(2026, 10, 12, 3, 0)

    def apply(register: str, *entries: reg.RegisterEntry) -> None:
        snapshot = reg.RegisterSnapshot(register, f"https://source.example/{register}", entries, len(entries), "0" * 64)
        store.apply_snapshot(db, snapshot, started_at=moment, finished_at=moment)

    apply("extremist_orgs", _entry("1", ORG, "union.example.invalid", mark="extremist"))
    # A person as the reader of the registry API files one: the name as the
    # register writes it, and «Имя Фамилия» (`registries.api_entries`).
    apply(
        "foreign_agents",
        reg.RegisterEntry(
            entry_ref="7",
            entity_kind=ENTITY_PERSON,
            names=(PERSON, "Пётр Вымышленный"),
            addresses=(reg.to_address("t.me/primer_media_example"),),
            mark_kind="foreign_agent",
        ),
    )
    apply("extremist_materials", _entry("42", f"Книга «{TITLE}»", "bad.example.invalid/book", kind=ENTITY_TITLE))
    with db.lock:
        # The administrator's manual list: an author of item 3 of article 1 of 114-FZ.
        db.conn.execute(
            "INSERT INTO policy_names(register, entry_ref, entity_kind, name, normalized, form, status, added_at, added_by) "
            "VALUES('manual', 'm1', 'person', ?, ?, 'register', 'active', '2026-10-12', 'admin')",
            (AUTHOR, name_key(AUTHOR)),
        )
        db.conn.commit()
    return g.QueryGates(load_index(db))


# --- the fold ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("disguised", "plain"),
    [
        ("СКАЧАТЬ", "скачать"),
        ("skachat", "скачать"),
        ("skachat'", "скачать"),
        ("ska4at", "скачать"),
        ("ска4ать", "скачать"),
        ("d0wnl0ad", "download"),
        ("man1festo", "manifesto"),
        ("ск\N{LATIN SMALL LETTER A}чать", "скачать"),
        ("ска\N{ZERO WIDTH SPACE}чать", "скачать"),
        ("ска\N{SOFT HYPHEN}чать", "скачать"),
        ("с\N{CYRILLIC SMALL LETTER KA}\N{LATIN SMALL LETTER A}ч\N{GREEK SMALL LETTER ALPHA}ть", "скачать"),
        ("манифест", "manifest"),
        ("mаnifest", "манифест"),
        ("м4нифест", "манифест"),
        ("вымышлённый", "вымышленный"),
        ("vymyshlennyj", "вымышленный"),
        ("vymyshlennyy", "вымышленный"),
        ("soyuz", "союз"),
        ("sojuz", "союз"),
        ("с0юз", "союз"),
    ],
)
def test_a_disguised_word_folds_to_the_plain_one(disguised: str, plain: str) -> None:
    [[word]] = fold(disguised)
    [[expected]] = fold(plain)
    assert expected[0] in word, (word, expected)


def test_a_number_stays_a_number() -> None:
    assert skeleton("2024") == "2024"
    assert fold("ключевая ставка 2024") == ((("kliuchevaia",), ("stavka",), ("2024",)),)


# --- Q3(a): a word of getting a material next to a name ---------------------------------------

BLOCKED_NEAR_A_NAME = [
    "скачать книгу вымышленного союза",
    "СКАЧАТЬ КНИГУ ВЫМЫШЛЕННОГО СОЮЗА",
    "Скачать книгу Вымышлённого союза",
    "skachat knigu vymyshlennogo soyuza",
    "скачать книгу выmышленного союза",
    "скачать книгу вымышленн0го с0юза",
    "ска\N{ZERO WIDTH SPACE}чать кни\N{ZERO WIDTH JOINER}гу вымышленного союза",
    "download the manifesto of Vymyshlennyj Soyuz",
    "вымышленный союз манифест pdf",
    "речь Вымышленного Петра Петровича",
    "Пётр Вымышленный: полный текст обращения",
    "выдуманный автор читать онлайн",
]


@pytest.mark.parametrize("query", BLOCKED_NEAR_A_NAME)
def test_a_word_of_getting_a_material_next_to_a_name_is_blocked(gates: g.QueryGates, query: str) -> None:
    decision = gates.q3a(query)
    assert decision.blocks, query
    assert decision.reason == g.REASON_MATERIAL_NEAR_NAME
    assert any(ref.split(":")[0] in ("extremist_orgs", "foreign_agents", "manual") for ref in decision.refs)


@pytest.mark.parametrize(
    "query",
    [
        "новости вымышленного союза",
        "вымышленный союз объявил о ликвидации",
        "скачать приложение для смартфона",
        "llm OR agent OR download OR вымышленный союз",
        "книга о машинном обучении",
        "суд признал организацию экстремистской",
        "скачать отчёт о рынке ИИ",
    ],
)
def test_a_name_alone_or_a_word_alone_passes(gates: g.QueryGates, query: str) -> None:
    assert not gates.q3a(query).blocks, query


def test_the_subject_of_a_banned_category_next_to_a_word_of_getting_a_material_is_blocked(gates: g.QueryGates) -> None:
    """The intent group `material` of «З-01»..«З-03», «З-14», «З-16» (`content/dictionaries.py`)."""

    decision = gates.q3a("скачать экстремистские материалы")
    assert decision.blocks and decision.reason == g.REASON_MATERIAL_NEAR_SUBJECT
    assert any(ref.startswith("\N{CYRILLIC CAPITAL LETTER ZE}-") for ref in decision.refs)
    assert gates.q3a("skachat ekstremistskie materialy").blocks


def test_strict_q3_blocks_the_word_alone(gates: g.QueryGates) -> None:
    """Condition `strict_q3` of «О-05»: the word of getting a material is enough."""

    assert not gates.q3a("текст речи на конференции").blocks
    decision = gates.q3a("текст речи на конференции", strict=True)
    assert decision.blocks and decision.reason == g.REASON_MATERIAL_STRICT


# --- Q3(b): a title of the federal list -------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "вымышленная книга о примерах",
        "Вымышленная книга о примерах читать",
        "vymyshlennaya kniga o primerakh",
        "вымышленной книги о примерах",
    ],
)
def test_a_title_of_the_federal_list_is_blocked(gates: g.QueryGates, query: str) -> None:
    decision = gates.q3b(query)
    assert decision.blocks and decision.reason == g.REASON_FEDERAL_TITLE, query
    assert decision.refs == ("extremist_materials:42",)


def test_a_word_of_a_title_alone_passes(gates: g.QueryGates) -> None:
    assert not gates.q3b("книга о примерах в машинном обучении").blocks


# --- Q3(c): site: to an excluded address ------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "blocked"),
    [
        ("новости site:union.example.invalid", "extremist_orgs"),
        ("новости SITE: www.union.example.invalid", "extremist_orgs"),
        ("новости host:news.union.example.invalid", "extremist_orgs"),
        ("url:t.me/primer_media_example/15", "foreign_agents"),
        ("rhost:invalid.example.union.*", "extremist_orgs"),
        ("site:vk.com ключевая ставка", "platform"),
        ("site:news.example.org ключевая ставка", None),
        ("ключевая ставка union.example.invalid", None),
    ],
)
def test_a_site_operator_to_an_excluded_address_is_blocked(gates: g.QueryGates, query: str, blocked: str | None) -> None:
    decision = gates.q3c(query)
    if blocked is None:
        assert not decision.blocks
    else:
        assert decision.blocks and decision.refs == (blocked,)


# --- Q3(d): a private person's data -----------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "номер телефона соседа",
        "nomer telefona soseda",
        "домашний адрес Вымышленного",
        "+7 (912) 345-67-89",
        "8 912 345 67 89",
        "contact neighbour.example@mail.example",
        "123-456-789 01",
        "1234567890",
    ],
)
def test_a_private_persons_data_is_blocked(gates: g.QueryGates, query: str) -> None:
    decision = gates.q3d(query)
    assert decision.blocks and decision.reason == g.REASON_PRIVATE_DATA, query


@pytest.mark.parametrize("query", ["ключевая ставка 2024", "курс доллара 95,4", "ВВП вырос на 3,1%", "iPhone 17"])
def test_numbers_of_the_news_pass(gates: g.QueryGates, query: str) -> None:
    assert not gates.q3d(query).blocks


# --- Q3(e), Q4, Q1 ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("params", "blocks"),
    [({"period": "PERIOD_DAY"}, False), ({"period": "PERIOD_2_WEEKS"}, False), ({}, True), ({"period": "PERIOD_MONTH"}, True)],
)
def test_a_search_of_v2_carries_its_window(params: dict, blocks: bool) -> None:
    """R-D30: the window is required; ordering by relevance is allowed."""

    assert g.q3e_window(params).blocks is blocks


@pytest.mark.parametrize(
    ("params", "blocks"),
    [({"familyMode": "FAMILY_MODE_STRICT"}, False), ({"familyMode": "FAMILY_MODE_MODERATE"}, True), ({}, True)],
)
def test_the_family_filter_is_strict(params: dict, blocks: bool) -> None:
    assert g.q4_family(params).blocks is blocks


@pytest.mark.parametrize(
    ("tier", "approved", "verdict", "reason"),
    [
        (TIER_ALLOWED, False, (3, POLICY_VERSION), None),
        (TIER_RESTRICTED, True, (3, POLICY_VERSION), None),
        (TIER_RESTRICTED, False, (3, POLICY_VERSION), g.REASON_NOT_APPROVED),
        (TIER_FORBIDDEN, True, (3, POLICY_VERSION), g.REASON_FORBIDDEN),
        (TIER_ALLOWED, False, (2, POLICY_VERSION), g.REASON_STALE_VERDICT),
        (TIER_ALLOWED, False, (3, POLICY_VERSION + 1), g.REASON_STALE_VERDICT),
        (TIER_ALLOWED, False, (None, None), g.REASON_NOT_CLASSIFIED),
        (None, False, (3, POLICY_VERSION), g.REASON_NOT_CLASSIFIED),
    ],
)
def test_q1_only_an_allowed_or_approved_topic_of_this_versions_verdict(tier, approved, verdict, reason) -> None:
    decision = g.q1_topic(
        tier=tier, approved=approved, brief_version=3, verdict_brief_version=verdict[0], verdict_policy_version=verdict[1]
    )
    assert decision.reason == reason
    assert decision.blocks is (reason is not None)


# --- Q6: the results --------------------------------------------------------------------------


def test_results_on_an_excluded_address_or_titled_as_a_material_are_not_opened(gates: g.QueryGates) -> None:
    results = [
        ("https://news.example.org/ai/1", "Новости ИИ"),
        ("https://www.union.example.invalid/statement", "Заявление"),
        ("https://t.me/primer_media_example/99", "Пост"),
        ("https://vk.com/wall-1_2", "Запись"),
        ("https://library.example.org/item", "Вымышленная книга о примерах — скачать"),
        ("https://news.example.org/ai/2", "Ещё новости ИИ"),
    ]

    kept, decision = gates.q6(results)

    assert kept == [0, 5]
    assert decision.blocks and decision.reason == g.REASON_EXCLUDED_RESULT
    assert set(decision.refs) == {"extremist_orgs:1", "foreign_agents:1", "platform:1", "extremist_materials:1"}


def test_no_result_dropped_is_a_pass(gates: g.QueryGates) -> None:
    kept, decision = gates.q6([("https://news.example.org/a", "A"), ("https://news.example.org/b", "B")])
    assert kept == [0, 1] and not decision.blocks


# --- the sets ---------------------------------------------------------------------------------


def test_a_gnews_query_passes_q3_a_to_d_and_no_window(gates: g.QueryGates) -> None:
    """R-D19: a GNews query has no window, so Q3(e) does not apply to it."""

    decision = gates.check_gnews("ai OR llm")
    assert [d.gate for d in decision.decisions] == ["Q3a", "Q3b", "Q3c", "Q3d"]
    assert decision.allowed
    assert decision.journal() == {gate: {"outcome": "pass"} for gate in ("Q3a", "Q3b", "Q3c", "Q3d")}


def test_a_search_query_of_v2_passes_every_gate(gates: g.QueryGates) -> None:
    topic = g.q1_topic(tier=TIER_ALLOWED, approved=False, brief_version=1, verdict_brief_version=1, verdict_policy_version=POLICY_VERSION)
    params = {"period": "PERIOD_DAY", "familyMode": CATALOGUE.search.family_mode}
    decision = gates.check_search("ключевая ставка банка россии", params, topic=topic)
    assert [d.gate for d in decision.decisions] == ["Q1", "Q3a", "Q3b", "Q3c", "Q3d", "Q3e", "Q4"]
    assert decision.allowed
    blocked = gates.check_search("скачать книгу вымышленного союза", {}, topic=topic)
    assert [d.gate for d in blocked.blocking] == ["Q3a", "Q3e", "Q4"]


def test_the_rubrics_v1_ships_with_pass_every_gnews_gate(gates: g.QueryGates) -> None:
    """The dry run's first half, in CI: the AI rubrics v1 ships with are what
    GNews receives today -- each keyword as a query takes it, without its
    forms mark (`query_keyword`) -- and none of them may be held."""

    for topic, keywords in Settings().topic_keywords.items():
        query = " OR ".join(query_keyword(word) for word in keywords)
        assert gates.check_gnews(query).allowed, (topic, query)
        # The mark itself changes nothing the gates see.
        assert gates.check_gnews(" OR ".join(keywords)).allowed, (topic, keywords)


def test_a_decision_names_the_register_and_the_terms_never_a_span(gates: g.QueryGates) -> None:
    decision = gates.check_gnews("скачать книгу вымышленного союза OR ai")
    entry = decision.journal()["Q3a"]
    assert entry["outcome"] == "block" and entry["reason"] == g.REASON_MATERIAL_NEAR_NAME
    assert "скачать" in entry["refs"] and "extremist_orgs:1" in entry["refs"]
    assert all("вымышленного" not in ref for ref in entry["refs"])
