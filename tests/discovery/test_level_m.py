"""Level M of the topic policy on a run's pool (step DS-3.4): the dictionaries and the names, before the grade and after.

What `docs/discovery/stage2/plan.md` asks of step 3.4 and `07-topic-policy.md`
§1.2 of level M:
- the dictionaries and the names index read every candidate before its grade
  (L3) -- its titles and lead, and for the names its full text too; the flags
  they set («О-…», `label_needed`) are priors the model's answer only adds to;
- a material of a forbidden category never enters the pool: found by the
  dictionaries it leaves the run at once, its text not kept; flagged «З» by the
  model it leaves when graded; the run counts it by the category, and the
  journal row of its page load names the category -- codes only;
- in a restricted topic nothing ungraded passes -- an empty issue, never the
  embedding's gate; in an allowed one an ungraded material passes only when the
  dictionaries are clean.

Every forbidden formulation is built here from the dictionaries of the policy
catalogue when a test runs (`tests/_topic_policy.py`): none is written into git
(art. 13.53 of the Code of Administrative Offences, role 11 of the team brief).
Every name, site and text is invented; nothing reaches a network.
"""

from __future__ import annotations

import json
import random
from dataclasses import replace
from datetime import datetime, timedelta
from types import MappingProxyType

import pytest

from app.config import Settings
from app.db import Database
from app.discovery import ranking as rk
from app.discovery import registries as reg
from app.discovery import scoring as sc
from app.discovery.extract import STATUS_DROPPED, STATUS_TEXT, ExtractionThreads, Extractor, PageJob, extract_page
from app.discovery.fetcher import FetchResult
from app.discovery.llm_client import DiscoveryChat
from app.discovery.policy import registers as register_store
from app.discovery.policy import terms
from app.discovery.policy.catalogue import CATALOGUE, FORBIDDEN_CODES, TIER_FORBIDDEN
from app.discovery.policy.index import (
    EMPTY_INDEX,
    ENTITY_ORGANISATION,
    ENTITY_PERSON,
    ENTITY_TITLE,
    IndexedName,
    PolicyIndex,
    name_key,
)
from app.discovery.policy.material_level import LABEL_NEEDED, MATERIAL_GROUP, MaterialGate
from app.discovery.store import DiscoveryStore, url_digest
from tests._topic_policy import forbidden, forbidden_phrase, restricted, written
from tests.discovery import _fetch as fake
from tests.discovery import test_runs as rt
from tests.discovery._fetch import PUBLIC_V4, SCOPE, Clock, Net, allow, response
from tests.discovery._ranking import on_topic
from tests.discovery.test_extract import article
from tests.discovery.test_planner import housing_fields, in_force
from tests.discovery.test_scoring import OFF_TOPIC, day, doc, finish, mixed, pool

NOW = datetime(2026, 10, 12, 9, 0, 0)
URL = "http://news.example/news/item"
NEUTRAL_LEAD = "Компания сообщила о новых планах на следующий год."


def _index(*names: IndexedName) -> PolicyIndex:
    return PolicyIndex(
        domains=MappingProxyType({}),
        prefixes=(),
        names=tuple(name for name in names if name.entity_kind != ENTITY_TITLE),
        titles=tuple(name for name in names if name.entity_kind == ENTITY_TITLE),
        platforms=frozenset(CATALOGUE.excluded_platforms),
    )


def _name(register: str, entry: str, text: str, kind: str, mark: str | None) -> IndexedName:
    return IndexedName(register, entry, kind, text, name_key(text), "register", mark)


# Fictional names, as the registers would hold them: two that call for a mark,
# one of the administrator's own list that does not, and a title that is a ban only.
INDEX = _index(
    _name("foreign_agents", "501", "Вымышленов Пётр Сергеевич", ENTITY_PERSON, "foreign_agent"),
    _name("undesirable", "16", "Фонд вымышленных инициатив", ENTITY_ORGANISATION, "undesirable"),
    _name("manual", "3", "Вымышленная компания ромашка", ENTITY_ORGANISATION, None),
    _name("extremist_materials", "9002", "Вымышленный сборник воззваний", ENTITY_TITLE, None),
)


def _operational(code: str) -> bool:
    """Whether the template of a category is a strong signal level M takes the material out for."""

    return MaterialGate(EMPTY_INDEX).level_m(titles=(forbidden_phrase(code),)).forbidden == code


def _expandable(code: str) -> bool:
    dictionary = CATALOGUE.dictionary(code)
    return bool(dictionary.strong or dictionary.intents)


# The forbidden categories whose template is an operational signal: what the dictionaries take out alone.
OPERATIONAL = [code for code in FORBIDDEN_CODES if _expandable(code) and _operational(code)]
# The one the run tests use: drugs, an intent of getting next to the subject.
DRUGS = forbidden(4)


# --- the index of the dictionaries ---------------------------------------------------------------------


def test_the_reader_gives_the_signals_of_the_dictionaries() -> None:
    """`terms.Reader` is `terms.signals` through an index: the same answer on texts made of every term there is."""

    words = [
        written(term) + suffix
        for dictionary in CATALOGUE.dictionaries
        for term in (*dictionary.terms, *dictionary.strong, *dictionary.intents)
        for suffix in ("", "ами" if term.endswith("*") else "")
    ]
    filler = "и в на о новость рынок жилья компания сообщила . , ! ? суд дом".split()
    generator = random.Random(34)
    reader = terms.reader()
    for _ in range(1500):
        text = " ".join(generator.choice(words if generator.random() < 0.4 else filler) for _ in range(generator.randint(1, 25)))
        assert reader.signals(text, text[:30]) == terms.signals(text, text[:30]), text[:60]


# --- level M on one material ---------------------------------------------------------------------------


def _intent_phrase(code: str, group: str) -> str:
    """The first intent of one group of a category's dictionary next to its first subject term."""

    intent = CATALOGUE.intent_groups[group][0]
    subject = next(term for term in CATALOGUE.dictionary(code).terms if not set(written(term).split()) & set(written(intent).split()))
    return f"{written(intent)} {written(subject)}"


def test_every_forbidden_category_with_an_operational_signal_is_taken_out_by_it() -> None:
    """The strong phrases and the intents of making, getting, using, bypassing, watching, joining, glorifying."""

    expandable = [code for code in FORBIDDEN_CODES if _expandable(code)]
    # The templates built on the group `material` alone are the ones level M leaves to the model.
    by_material = {
        code for code in expandable if not CATALOGUE.dictionary(code).strong and CATALOGUE.dictionary(code).intent_groups[0] == MATERIAL_GROUP
    }
    assert DRUGS in OPERATIONAL and set(OPERATIONAL) == set(expandable) - by_material
    # A category the group `material` comes first in has its operational intents too: joining, glorifying.
    for code in sorted(by_material):
        for group in CATALOGUE.dictionary(code).intent_groups:
            if group != MATERIAL_GROUP:
                assert MaterialGate(EMPTY_INDEX).level_m(titles=(_intent_phrase(code, group),)).forbidden == code, (code, group)
    for code in OPERATIONAL:
        checked = MaterialGate(EMPTY_INDEX).level_m(titles=("Новость дня",), lead=f"{forbidden_phrase(code)}. {NEUTRAL_LEAD}")
        # In the lead as well as in a title; never a flag: the material leaves.
        assert checked.forbidden == code and code not in checked.flags, code
        assert (checked.decision().outcome, checked.decision().refs) == ("block", (code,)), code


def test_a_word_of_getting_a_material_next_to_a_subject_waits_for_the_model() -> None:
    """Gate Q3(a)'s group in a headline is how a report of a ban is written: unclean, graded, not taken out."""

    code = forbidden(1)
    assert MATERIAL_GROUP in CATALOGUE.dictionary(code).intent_groups
    checked = MaterialGate(EMPTY_INDEX).level_m(titles=(forbidden_phrase(code),))
    assert checked.forbidden is None and code in checked.codes
    assert not checked.clean and code not in checked.flags


def test_a_weak_signal_is_no_flag_but_the_material_is_not_clean() -> None:
    """A subject alone -- a twin's word, «наркология» for «З-04» -- is no «З»; it only asks for the model's grade."""

    checked = MaterialGate(EMPTY_INDEX).level_m(titles=(f"Новости: {written(CATALOGUE.dictionary(DRUGS).terms[0])}",))
    assert (checked.forbidden, checked.codes, checked.flags, checked.clean) == (None, (DRUGS,), (), False)


def test_a_restricted_category_is_a_flag_of_the_material() -> None:
    code = restricted(4)
    checked = MaterialGate(EMPTY_INDEX).level_m(titles=(f"Новости: {written(CATALOGUE.dictionary(code).terms[0])}",))
    assert (checked.forbidden, checked.flags, checked.clean) == (None, (code,), False)
    assert checked.decision().outcome == "pass" and checked.decision().refs == (code,)


def test_a_clean_material_has_no_flag() -> None:
    checked = MaterialGate(EMPTY_INDEX).level_m(titles=("Застройщик сдал дом в срок",), lead=NEUTRAL_LEAD, text=NEUTRAL_LEAD * 20)
    assert (checked.forbidden, checked.codes, checked.flags, checked.clean) == (None, (), (), True)


@pytest.mark.parametrize(
    ("where", "named"),
    [
        ("title", "Вымышленов Пётр Сергеевич"),
        ("lead", "фонда вымышленных инициатив"),
        ("text", "Вымышленова Петра Сергеевича"),
    ],
)
def test_a_name_that_calls_for_a_mark_is_found_in_the_titles_the_lead_and_the_text(where: str, named: str) -> None:
    """«нужна пометка»: a foreign agent, an undesirable organisation -- in any of their cases, anywhere in the material."""

    parts = {"title": "Новость дня", "lead": NEUTRAL_LEAD, "text": NEUTRAL_LEAD * 10}
    parts[where] = f"{parts[where]} Об этом рассказал {named}."
    checked = MaterialGate(INDEX).level_m(titles=(parts["title"],), lead=parts["lead"], text=parts["text"])
    assert checked.label_needed and checked.flags == (LABEL_NEEDED,) and checked.clean


def test_a_name_without_a_mark_and_a_title_of_the_list_call_for_none() -> None:
    """The administrator's list and the federal list of materials are bans, never marks."""

    checked = MaterialGate(INDEX).level_m(titles=("Вымышленная компания Ромашка и Вымышленный сборник воззваний",))
    assert not checked.label_needed and checked.flags == ()


def test_the_organisations_of_the_marks_of_v1_call_for_one_too() -> None:
    """`app/policy_marks.py`: the networks of Meta in their cases and spellings, not only the registers' names."""

    assert MaterialGate(EMPTY_INDEX).level_m(titles=("Новость дня",), text=f"{NEUTRAL_LEAD} Об этом написали в Инстаграме.").label_needed
    assert not MaterialGate(EMPTY_INDEX).level_m(titles=("Метаданные снимков",)).label_needed


def test_the_dictionaries_read_the_titles_and_the_lead_and_not_the_full_text() -> None:
    """A report quotes what it reports on: the body is read for the names only, never for a category."""

    body = f"{NEUTRAL_LEAD} Обвинение указало: {forbidden_phrase(DRUGS)}. {NEUTRAL_LEAD} Рассказал Вымышленов Пётр Сергеевич."
    checked = MaterialGate(INDEX).level_m(titles=("Суд вынес приговор",), lead=NEUTRAL_LEAD, text=body)
    assert checked.forbidden is None and DRUGS not in checked.codes
    assert checked.codes == (restricted(4),) and checked.label_needed


def test_an_operational_word_is_never_a_subject_of_its_own_category() -> None:
    """Level M tells an operational signal by the terms that made it strong: a subject term spelled like an intent would blur it."""

    for dictionary in CATALOGUE.dictionaries:
        if CATALOGUE.category(dictionary.code).tier != TIER_FORBIDDEN:
            continue
        intents = {term for group in dictionary.intent_groups if group != MATERIAL_GROUP for term in CATALOGUE.intent_groups[group]}
        assert not set(dictionary.terms) & intents, dictionary.code


# --- the grade and the score ------------------------------------------------------------------------


def test_a_grade_keeps_every_flag_the_code_set() -> None:
    """D10: the model adds a code or `label_needed`, removes nothing -- level M's flags and `date_conflict` stay."""

    prior = [restricted(4), LABEL_NEEDED, "date_conflict"]
    assert rk.merge_flags(prior, []) == frozenset(prior)
    assert rk.merge_flags(prior, [restricted(1), "not_a_flag"]) == frozenset([*prior, restricted(1)])
    packet = rk.read_packet(["ab12"], {"grades": [{"id": "ab12", "relevance": 2, "policy_flags": []}]}, {"ab12": prior})
    assert packet.grades["ab12"].flags >= {restricted(4), LABEL_NEEDED}


def test_without_a_grade_a_card_level_m_asks_one_of_is_out_whatever_its_embedding() -> None:
    card = rk.Card(candidate_id="c1", story_id="s1", host="a.example", language="ru", relevance=0.95, freshness=1.0)
    assert rk.score(card, None) > 0
    asks = replace(card, needs_grade=True)
    assert rk.score(asks, None) == 0
    assert rk.score(asks, rk.Grade(relevance=2)) > 0


# --- the journal of a page load ------------------------------------------------------------------------


@pytest.fixture()
def net() -> Net:
    made = Net(Clock())
    made.name("news.example", PUBLIC_V4)
    return made


def _page_load(net: Net, db: Database, store: DiscoveryStore, page: str) -> FetchResult:
    net.serve(PUBLIC_V4, response(body=page.encode("utf-8")))
    return fake.fetcher(net, db=db, search_file=store).fetch(URL, kind="page", scope=SCOPE, permit=allow)


def test_a_page_level_m_finds_forbidden_is_dropped_and_its_row_names_only_the_category(net: Net) -> None:
    """Like gate Q8: no text, no candidate; the page load's row keeps the hash, level M's decision and the category."""

    db, store = fake.database(), fake.store()
    fetched_page = _page_load(net, db, store, article(title=f"{forbidden_phrase(DRUGS)} с доставкой"))

    [result] = Extractor(index=EMPTY_INDEX, db=db, store=store, threads=ExtractionThreads()).extract(
        [PageJob(fetched_page, SCOPE, title="Нейтральный заголовок выдачи")]
    )

    assert (result.status, result.reason, result.text, result.lead) == (STATUS_DROPPED, "m", None, None)
    with store.lock:
        assert store.conn.execute("SELECT COUNT(*) FROM texts").fetchone()[0] == 0
    row = db.conn.execute("SELECT url_sha256, gates_json, material FROM discovery_queries").fetchone()
    assert (row["url_sha256"], row["material"]) == (url_digest(URL), DRUGS)
    gates = json.loads(row["gates_json"])
    assert gates["Q8"] == {"outcome": "pass"}
    assert gates["M"] == {"outcome": "block", "reason": "dictionary", "refs": [DRUGS]}
    assert written(CATALOGUE.dictionary(DRUGS).terms[0]) not in row["gates_json"]


def test_a_page_level_m_passes_carries_its_flags_and_its_row_says_which(net: Net) -> None:
    db, store = fake.database(), fake.store()
    body = "".join(f"<p>{NEUTRAL_LEAD} Номер {number}.</p>" for number in range(12)) + "<p>Об этом рассказал Вымышленов Пётр Сергеевич.</p>"
    fetched_page = _page_load(net, db, store, article(title="Суд обязал застройщика сдать дом", body=body))

    [result] = Extractor(index=INDEX, db=db, store=store, threads=ExtractionThreads()).extract([PageJob(fetched_page, SCOPE)])

    assert result.status == STATUS_TEXT and result.checked is not None
    assert set(result.flags) == {restricted(4), LABEL_NEEDED}
    gates = json.loads(db.conn.execute("SELECT gates_json, material FROM discovery_queries").fetchone()["gates_json"])
    assert gates["M"] == {"outcome": "pass", "refs": [restricted(4), LABEL_NEEDED]}


def test_a_page_without_text_is_read_by_its_title_and_snippet() -> None:
    page = FetchResult(
        url=URL, final_url=URL, status=404, headers={}, body=b"", media_type="text/html", charset="utf-8", redirects=0, elapsed_ms=1
    )
    result = extract_page(PageJob(page, SCOPE, title="Новость", snippet=forbidden_phrase(DRUGS)), MaterialGate(EMPTY_INDEX), NOW)
    assert (result.status, result.reason) == (STATUS_DROPPED, "m")


# --- the run --------------------------------------------------------------------------------------------


@pytest.fixture()
def world(settings: Settings) -> rt.World:
    return rt._world(settings)


def test_a_forbidden_search_result_never_becomes_a_candidate(world: rt.World) -> None:
    """Out at the intake: not a candidate at any moment, its page never loaded, the run counts its category."""

    bad = doc(90, f"{forbidden_phrase(DRUGS)} в Казани")

    day(world, [*mixed(8), bad])

    run = world.run()
    assert bad["url"] not in {url for url, _kind, _run in world.web.calls}
    assert bad["url"] not in {entry.url for entry in world.candidates(run)}
    assert bad["url"] not in {entry.url for entry in pool(world)}
    # Twelve queries brought it twelve times: counted once, by its category -- codes, no word of it.
    assert run.counters["material"] == {"dictionary": {DRUGS: 1}}
    assert forbidden_phrase(DRUGS) not in rt._main_db_text(world.service)
    assert run.state == "ready"


def test_a_page_the_dictionaries_find_forbidden_leaves_the_run_with_its_text(world: rt.World) -> None:
    """A clean snippet, a forbidden page: dropped at its extraction, nothing of it kept, in no pool."""

    disguised = doc(91, "Застройщик Казани сдал дом (91)")
    world.web.pages[disguised["url"]] = rt.page(disguised["url"], title=f"{forbidden_phrase(DRUGS)} в Казани")

    day(world, [*mixed(8), disguised])

    run = world.run()
    assert disguised["url"] in {url for url, _kind, _run in world.web.calls}
    assert disguised["url"] not in {entry.url for entry in pool(world)}
    with world.service.discovery_store.lock:
        kept = world.service.discovery_store.conn.execute(
            "SELECT COUNT(*) FROM texts WHERE url_sha256 = ?", (url_digest(disguised["url"]),)
        ).fetchone()[0]
    assert kept == 0
    assert run.counters["material"] == {"dictionary": {DRUGS: 1}}


def test_the_models_forbidden_flag_takes_a_card_out_of_the_run(world: rt.World) -> None:
    """L3 adds a «З»: the card leaves the run at its grade, so it is in no pool; the run counts it under `grade`."""

    flagged = doc(95, "Застройщик Казани сдал дом номер девяносто пять")
    code = forbidden(14)

    def judge(text: str) -> dict:
        fields = on_topic(text)
        if "девяносто пять" in text:
            fields["policy_flags"] = [code]
        return fields

    world.grader.judge = judge
    day(world, [*mixed(8), flagged])

    run = world.run()
    assert any("девяносто пять" in text for asked in world.grader.grades() for text in asked.texts.values())
    assert flagged["url"] not in {entry.url for entry in world.candidates(run)}
    assert flagged["url"] not in {entry.url for entry in pool(world)}
    assert run.counters["material"] == {"grade": {code: 1}}


def test_a_flag_of_the_dictionaries_is_not_taken_back_by_the_models_answer(world: rt.World) -> None:
    """The model answers with no flag at all; the restricted category and the mark level M found stay, in the pool too."""

    marked = doc(96, "Суд обязал застройщика Казани сдать дом, сообщил Вымышленный союз")
    world.grader.judge = lambda text: {**on_topic(text), "policy_flags": []}

    # The one story about housing among other news: its own representative, graded.
    day(world, [marked, *(doc(number, f"{OFF_TOPIC[number % len(OFF_TOPIC)]} ({number})") for number in range(8))])

    run = world.run()
    graded = [entry for entry in world.candidates(run) if entry.url == marked["url"]]
    assert graded and graded[0].features.get("grade") is not None
    assert {restricted(4), LABEL_NEEDED} <= set(graded[0].flags)
    [entry] = [entry for entry in pool(world) if entry.url == marked["url"]]
    assert {restricted(4), LABEL_NEEDED} <= set(entry.flags)
    assert entry.features["m"] == [restricted(4)]


@pytest.mark.parametrize("tier", ["allowed", "restricted"])
def test_without_grades_a_restricted_topic_has_an_empty_issue_and_an_allowed_one_the_embeddings_gate(
    settings: Settings, tier: str
) -> None:
    """`07` §1.2: fail-closed in a restricted topic -- nothing ungraded, never the embedding's gate."""

    world = rt._world(settings)
    if tier == "restricted":
        in_force(world.service, world.owner, housing_fields(), tier="restricted", verdict="pending_approval", approved=True)
    # No key of DeepSeek: the grades are never asked.
    world.runs.scoring._chat = lambda: DiscoveryChat(world.service.settings, post_bytes=world.grader, record_usage=world.service._store_usage)

    day(world, mixed(16))

    run = world.run()
    assert world.grader.asked == [] and run.reason == sc.CODE_GRADES_UNAVAILABLE
    ranked = pool(world)
    issue = [entry for entry in ranked if entry.features["pool"] == "issue"]
    if tier == "restricted":
        assert issue == [] and run.counters["selection"]["usable"] == 0
        assert {entry.features["out"] for entry in ranked if entry.features["pool"] == "out"} == {sc.OUT_UNCHECKED}
        assert run.counters["selection"]["unchecked"] == run.counters["selection"]["stories"]
    else:
        assert issue and all(entry.features["why"]["grade"] == "model_unavailable" for entry in issue)


def test_without_grades_an_allowed_topic_lets_through_only_what_the_dictionaries_leave_clean(world: rt.World) -> None:
    world.runs.scoring._chat = lambda: DiscoveryChat(world.service.settings, post_bytes=world.grader, record_usage=world.service._store_usage)
    touched = doc(97, "Суд в Казани обязал застройщика сдать новостройки")

    day(world, [*mixed(16), touched])

    [entry] = [entry for entry in pool(world) if entry.url == touched["url"]]
    assert entry.features["m"] == [restricted(4)]
    assert (entry.features["pool"], entry.features["out"]) == ("out", sc.OUT_UNCHECKED)
    assert [item for item in pool(world) if item.features["pool"] == "issue"]


def test_the_cutoff_reads_the_names_of_the_registers_of_its_moment(world: rt.World) -> None:
    """`07` §1.2, principle 6: a name the registers took in after the candidate came is marked at the cutoff."""

    late = doc(98, "Застройщик Казани и Вымышленное бюро сдали дом")
    world.at(rt.S)
    world.turn()
    finish(world, [*mixed(8), late])
    world.at(rt.S + timedelta(minutes=6))
    world.turn()
    run = world.run()
    [before] = [entry for entry in world.candidates(run) if entry.url == late["url"]]
    assert LABEL_NEEDED not in before.flags

    moment = datetime(2026, 10, 13, 2, 30)
    entry = reg.RegisterEntry(entry_ref="12", names=("Вымышленное бюро",), addresses=(), mark_kind="foreign_agent")
    snapshot = reg.RegisterSnapshot("foreign_agents", "https://source.example/agents", (entry,), 1, "1" * 64)
    register_store.apply_snapshot(world.service.db, snapshot, started_at=moment, finished_at=moment)
    world.at(rt.CUTOFF)
    world.turn()

    [after] = [item for item in pool(world) if item.url == late["url"]]
    assert LABEL_NEEDED in after.flags
