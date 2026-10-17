"""The thin day (step DS-3.5): the ladder of `99` C8, rung by rung, and the mark a day's run leaves for the tick.

`docs/discovery/99-conclusion.md` C8 and `05-ranking.md` §3.6, change
`discovery-selection-v1`. A run's day climbs when its issue is short of k:
the pool it accumulated (the feeds of the day, the plan's search in `both`,
`site:`) -> the shortfall round of `search_on_shortfall` -> `site:` -> the
window of 72 hours -> an honest shortfall; fewer than three suitable at the
cutoff -- the day waits for the moderator. What is tested here:
- every rung leaves its code in `counters_json.ladder`;
- the round of `search_on_shortfall` goes only when the graded pool is short,
  within the run's ceilings, never later than U-1 allows, billed to the run's
  payer, with a packet of grades of its own; what it brings counts only with a
  date of its page within the window;
- the outcome -- `full`, `short`, `thin` -- is the run's mark: its state stays
  `ready` or `partial` by its work, and `DayRuns.pooled` hands out the pool and
  its run together, for the tick of step 3.6b and the buttons of step 3.7.

Nothing reaches a network (`tests/conftest.py`); every site and text is invented.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from app.config import Settings
from app.discovery import limits
from app.discovery import ranking as rk
from app.discovery import runs as rn
from app.discovery import scoring as sc
from app.discovery.search_client import PERIOD_2_WEEKS, PERIOD_DAY
from app.discovery.store import PoolEntry
from tests._topic_policy import ledger_rows
from tests.discovery import test_runs as rt
from tests.discovery.test_planner import housing_fields, in_force
from tests.discovery.test_scoring import day, finish, pool

# Words of nothing in particular, so that every story is a story of its own.
WORDS = (
    "аэропорт", "библиотека", "велотрек", "гавань", "дирижабль", "ельник", "жираф", "зоопарк", "игрушка", "каток",
    "лодка", "маяк", "ночлежка", "оранжерея", "парусник", "ракушка", "самовар", "трамвай", "улей", "фонтан",
)
GOOD = "Отличная"


def story(number: int, *, good: bool, day_path: str = "2026/10/13", dated: bool = True) -> dict[str, str]:
    """A search result of a story of its own: the model grades it 2 when `good`, 0 otherwise."""

    word, other = WORDS[number % len(WORDS)], WORDS[(number * 7 + 3) % len(WORDS)]
    title = f"{GOOD if good else 'Обычная'} новость {number}: {word} и {other}"
    path = f"{day_path}/n{number}" if dated else f"n{number}"
    return {
        "url": f"https://story-{number}.example.ru/{path}",
        "domain": f"story-{number}.example.ru",
        "title": title,
        "text": f"{title}. Подробно о том, как {word} встретил {other} в номере {number * 13 + 5}.",
        "lang": "ru",
    }


def judge(text: str) -> dict[str, Any]:
    return {"relevance": 2 if GOOD in text else 0}


def stories(good: int, bad: int = 4, *, start: int = 0, **options: Any) -> list[dict[str, str]]:
    return [story(start + number, good=number < good, **options) for number in range(good + bad)]


@pytest.fixture()
def world(settings: Settings) -> rt.World:
    made = rt._world(settings)
    made.grader.judge = judge
    rk.store_profile(made.service.db, made.owner, {"sources": 5}, by="test")
    return made


def issue(world: rt.World) -> list[Any]:
    return [entry for entry in pool(world) if entry.features["pool"] == "issue"]


# --- the outcome ---------------------------------------------------------------------------------------


def test_a_full_day_climbs_no_rung(world: rt.World) -> None:
    day(world, stories(6))

    run = world.run()
    ladder = run.ladder
    assert (ladder["outcome"], ladder["found"], ladder["k"], ladder["need"]) == (rk.OUTCOME_FULL, 5, 5, rk.THIN_FLOOR)
    assert (ladder["pool"], ladder["round"], ladder["window"]) == (rk.POOL_ENOUGH, rk.ROUND_NOT_IN_MIX, rk.WINDOW_NOT_NEEDED)
    # The day's `site:` is the third rung, as it went.
    assert ladder["site"] == run.batch("site") == "sent"
    assert not run.thin_day and rn.CODE_THIN_DAY not in run.codes() and len(issue(world)) == 5


def test_three_to_k_minus_one_is_an_honest_shortfall(world: rt.World) -> None:
    """`05` §3.6 item 3: the issue of what there is, with the banner's numbers -- found and k."""

    day(world, stories(4))

    run = world.run()
    ladder = run.ladder
    assert (ladder["outcome"], ladder["found"], ladder["k"], ladder["pool"]) == (rk.OUTCOME_SHORT, 4, 5, rk.POOL_SHORT)
    # Nothing older to widen to: the window of 72 hours was tried and gave nothing.
    assert ladder["window"] == rk.WINDOW_NO_GAIN and ladder["window_hours"] == 48
    assert len(issue(world)) == 4 and run.counters["selection"]["shortfall"] == 1
    assert run.state == "ready" and not run.thin_day


def test_fewer_than_three_is_a_thin_day_and_the_pool_is_handed_out_with_its_run(world: rt.World) -> None:
    """C8: the day waits for the moderator -- the run says so; its state is its work's, and its pool is kept."""

    day(world, stories(2))

    run = world.run()
    assert (run.ladder["outcome"], run.ladder["found"]) == (rk.OUTCOME_THIN, 2)
    assert run.thin_day and rn.CODE_THIN_DAY in run.codes()
    # Thin is no failure of the run: `ready`, no reason -- nothing of its work fell short.
    assert (run.state, run.reason) == ("ready", None)
    pooled = world.runs.pooled(world.owner, "2026-10-13", rt.SLUG)
    assert pooled is not None and pooled.run.run_id == run.run_id and pooled.thin_day
    assert [entry.candidate_id for entry in pooled.issue] == [entry.candidate_id for entry in issue(world)]
    assert len(pooled.issue) == 2
    assert world.runs.pool_for(world.owner, "2026-10-13", rt.SLUG) == pooled.entries


def test_the_window_of_72_hours_is_the_runs_alone_and_marks_what_it_brought(world: rt.World) -> None:
    """`05` §3.6 item 2: the profile's 24 hours give two; 72 give five -- graded, the older three with their dates marked."""

    rk.store_profile(world.service.db, world.owner, {"sources": 5, "window_hours": 24}, by="test")
    today = stories(2, bad=0)
    older = stories(3, bad=0, start=10, day_path="2026/10/11")

    day(world, [*today, *older])

    run = world.run()
    ladder = run.ladder
    assert (ladder["window"], ladder["window_hours"], ladder["outcome"], ladder["found"]) == (rk.WINDOW_EXTENDED, 72, rk.OUTCOME_FULL, 5)
    assert (ladder["pool"], ladder["pool_found"]) == (rk.POOL_SHORT, 2) and rn.CODE_WINDOW_EXTENDED in run.codes()
    assert run.counters["selection"]["window_hours"] == 72
    # The older ones were graded within the day, not let in by the embeddings' gate.
    assert all(entry.features["why"]["grade"] == "main" for entry in issue(world))
    marked = {entry.url for entry in issue(world) if entry.features["why"].get("window_extended")}
    assert marked == {item["url"] for item in older}
    # The owner's profile is untouched: the next run starts at 24 hours again.
    assert rk.load_profile(world.service.db, world.owner).window_hours == 24


def test_at_72_hours_already_there_is_no_rung_left(world: rt.World) -> None:
    rk.store_profile(world.service.db, world.owner, {"sources": 5, "window_hours": 72}, by="test")

    day(world, stories(1))

    ladder = world.run().ladder
    assert (ladder["window"], ladder["outcome"]) == (rk.WINDOW_WIDEST, rk.OUTCOME_THIN)


# --- the shortfall round (`search_on_shortfall`) ---------------------------------------------------


def _shortfall(world: rt.World) -> None:
    """The topic's brief is broad and national: rule P-1 gives `search_on_shortfall`."""

    in_force(world.service, world.owner, housing_fields(expected_breadth="broad", geography=[]))


def _to_the_round(world: rt.World, site_docs: list[dict[str, str]]) -> rn.DayRun:
    """The day up to `S` and two minutes past it: claimed, `site:` sent and done, the graded pool judged."""

    world.turn()
    world.at(rt.SITE_AT)
    world.turn()
    finish(world, site_docs)
    for minute in (0, 1, 2):
        world.at(rt.S + timedelta(minutes=minute))
        world.turn()
    return world.run()


def _round_queries(world: rt.World) -> list[Any]:
    return [call for call in world.api.sent("async") if call.body.get("period") == PERIOD_2_WEEKS]


def test_the_round_goes_when_the_graded_pool_is_short_and_counts_what_it_brings(world: rt.World) -> None:
    _shortfall(world)

    run = _to_the_round(world, stories(2, start=40))

    assert run.params["channel_mix"] == "search_on_shortfall"
    assert (run.ladder["pool"], run.ladder["round_found"], run.ladder["round"]) == (rk.POOL_SHORT, 2, rk.ROUND_DUE)
    assert rn.CODE_ROUND_DUE in run.codes() and run.batch("search") == "sent"
    # The plan's queries, each of two weeks; the day's `site:` searched a day.
    assert _round_queries(world)
    assert {call.body["period"] for call in world.api.sent("async")} == {PERIOD_DAY, PERIOD_2_WEEKS}

    brought = [*stories(4, bad=0, start=60), story(70, good=True, dated=False), story(71, good=True, day_path="2026/10/08")]
    finish(world, brought)
    for minute in (6, 8, 12, 20, 30, 40):
        world.at(rt.S + timedelta(minutes=minute))
        world.turn()
    world.at(rt.CUTOFF)
    world.turn()

    run = world.run()
    assert (run.ladder["round"], run.ladder["outcome"], run.ladder["found"]) == (rk.ROUND_SENT, rk.OUTCOME_FULL, 5)
    outs = {entry.url: entry.features.get("out") for entry in pool(world)}
    # What the round brought without a date, or older than the window, is out of the issue whatever its grade.
    assert outs[story(70, good=True, dated=False)["url"]] == sc.OUT_UNDATED
    assert outs[story(71, good=True, day_path="2026/10/08")["url"]] == sc.OUT_OLD
    # Every request of the run, the round's among them, is billed to its payer -- the platform, for the shadow.
    rows = [line for line in ledger_rows(world.service) if line["owner_kind"] == "discovery_run" and line["owner_id"] == run.run_id]
    assert {line["kind"] for line in rows} >= {"search_submit", "candidate_grades", "embedding"}
    assert {line["account_id"] for line in rows} == {run.payer} == {world.admin}
    assert all(line["cost_micros"] is not None for line in rows)


def test_a_graded_pool_that_is_enough_sends_no_round(world: rt.World) -> None:
    _shortfall(world)

    run = _to_the_round(world, stories(6, start=40))

    assert (run.ladder["pool"], run.ladder["round"]) == (rk.POOL_ENOUGH, rk.ROUND_NOT_NEEDED)
    assert rn.CODE_ROUND_NOT_NEEDED in run.codes() and run.batch("search") == "none" and _round_queries(world) == []
    world.at(rt.CUTOFF)
    world.turn()
    assert world.run().ladder["round"] == rk.ROUND_NOT_NEEDED


def test_the_round_never_goes_later_than_u1_allows(world: rt.World) -> None:
    """U-1: less than 30 minutes before the cutoff the round is not sent -- the run says it came too late."""

    _shortfall(world)
    world.turn()
    world.at(rt.CUTOFF - rn.MIN_SEARCH_WINDOW + timedelta(minutes=1))
    world.turn()

    run = world.run()
    assert run.ladder["round"] == rk.ROUND_LATE and rn.CODE_ROUND_LATE in run.codes()
    assert _round_queries(world) == []
    world.at(rt.CUTOFF)
    world.turn()
    assert world.run().ladder["round"] == rk.ROUND_LATE


def test_the_round_waits_for_the_grades_until_its_last_call(world: rt.World) -> None:
    """Grades that do not come -- the day's `site:` not read, the grading closed -- hold the round to its last call."""

    _shortfall(world)
    rt._catalogue(world)
    world.turn()
    world.at(rt.SITE_AT)
    world.turn()
    world.at(rt.S)
    world.turn()
    assert world.grader.asked == [] and "round" not in world.run().ladder

    world.at(rt.CUTOFF - rn.MIN_SEARCH_WINDOW - rn.ROUND_LAST_CALL)
    world.turn()

    run = world.run()
    assert run.ladder["round"] == rk.ROUND_DUE and run.batch("search") == "sent" and _round_queries(world)


def test_the_round_is_within_the_runs_ceiling(world: rt.World) -> None:
    """I-D3: a ceiling of nothing -- the round is judged due and skipped, not one request of it sent."""

    _shortfall(world)
    limits.store_limits(world.service.db, {"run_cap_rub": "0"}, by="test")
    world.turn()
    world.at(rt.S)
    world.turn()
    world.at(rt.CUTOFF)
    world.turn()

    run = world.run()
    assert (run.ladder["round"], run.ladder["round_code"]) == (rk.ROUND_SKIPPED, limits.CAP_RUN)
    assert _round_queries(world) == [] and run.state == "partial"


def _entry(number: int, *, asked: int, graded: bool) -> PoolEntry:
    features: dict[str, Any] = {"asked": asked}
    if graded:
        features["grade"] = {"g": 2}
    return PoolEntry(
        candidate_id=f"c{number:02d}", url=f"https://n{number}.example.ru/1", host=f"n{number}.example.ru", channel="search",
        features=features,
    )


def _run(counters: dict[str, Any]) -> rn.DayRun:
    return rn.DayRun(
        id=1, run_id="run-round", account_id="owner", payer="owner", mode="shadow", post_date="2026-10-13", topic_slug=rt.SLUG,
        brief_version=1, policy_version=1, attempt=1, state="collecting", submit_at=None, cutoff_at=None, generate_at=None,
        lease_until=None, params={"channel_mix": "search_on_shortfall"}, counters=counters, trace=(), reason=None,
    )


def test_the_round_has_a_packet_of_grades_of_its_own() -> None:
    """K and its slack spent, the stories the round brought are graded still: one more packet."""

    entries = [_entry(number, asked=1 if number < 30 else 0, graded=number < 30) for number in range(35)]
    cards = [rk.Card(candidate_id=entry.candidate_id, story_id=entry.candidate_id, host=entry.host, language="ru") for entry in entries]
    state = sc._State(
        entries=entries, by_id={entry.candidate_id: entry for entry in entries}, stories=[], story_of={},
        cards={card.candidate_id: card for card in cards}, reps=cards, grades={}, prelim={}, top=cards[25:], grey=[], vectored=0,
    )
    selection = rk.Selection(k=5, ru_share_percent=100, window_hours=48, grade_count=20)
    params = rk.params_from({"reverse_share": 0})
    scoring = sc.RunScoring(SimpleNamespace())  # type: ignore[arg-type]

    before = scoring._next(_run({}), state, params, selection)
    after = scoring._next(_run({"ladder": {"round": rk.ROUND_DUE}, "batches": {"search": "sent"}}), state, params, selection)

    assert before is None
    assert after is not None and after[0] == 1
    assert {card.candidate_id for card in after[1]} == {f"c{number:02d}" for number in range(30, 35)}


def test_a_card_out_of_the_window_but_within_72_hours_keeps_its_place_in_the_preliminary_order() -> None:
    """The pages and the K to grade reach the window the ladder may climb to; past 72 hours, a card is last."""

    card = rk.Card(candidate_id="c1", story_id="s1", host="a.example", language="ru", relevance=0.9, freshness=0.2, in_window=False)
    assert rk.preliminary(card) > 0 and rk.score(card, rk.Grade(relevance=2)) == 0
    assert rk.preliminary(replace(card, reachable=False)) == 0
