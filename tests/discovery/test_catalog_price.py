"""«до N ₽» of a catalogue build is what it costs at most, and the owner who pays confirms it first (G-S2 F-2, P-8; R-D48).

`CatalogDesk.rebuild_price` priced one call of the plan's model at its bound beside 16 deferred requests
and three of Wordstat, by the rates at 09:00 UTC of the day. But the planner asks the model twice when the
first answer fails its check (`QueryPlanner._ask`, `06` L2), both calls billed; on a weekend 09:00 UTC is
DeepSeek's off-peak while a build that waits may be charged on a weekday's peak; and a rate typed for later
the same day was charged and not priced. The price is now the dearest of the rates in force from now on --
every billing window of each pair, every rate typed for later -- with the model's two calls; a build never
spends past its confirmed price (a rise waits for a new confirmation), and the plan's model is paid for once
a build. Decision R-D48 of 2026-10-14 (the price as transparent as can be): the first build of a topic the
owner pays for (`live`) waits for the owner to confirm its price -- `POST …/rebuild` with `price_rub`,
the same route --, the platform's (the shadow) starts by itself with its price shown; every build that
searches, the first too, is one of the topic's two a day.

On the test clock of `tests/discovery/test_catalog.py`: Tuesday 2026-10-13, 09:00 in Moscow -- the day
window of Search API. No network.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

import pytest

from app import usage_tracking
from app.budget import parse_fx, to_rub
from app.config import Settings
from app.discovery import catalog as cat
from app.discovery import limits, modes
from app.discovery.catalog import CatalogDesk, CatalogError
from app.discovery.planner import QueryPlanner
from app.discovery.search_client import SearchClient
from app.usage_pricing import WINDOW_DAY, Rate
from tests._topic_policy import add_moderator, chat_bytes, discovery_service
from tests.discovery import test_catalog as ct
from tests.discovery.test_planner import GOOD_QUERIES, _source, answering, housing_fields, in_force, plan_answer
from tests.discovery.test_search_client import FakeApi, _fresh, _registers, operation, submitted

# The bound `rebuild_price` assumes for one call of the plan's model.
IN_TOKENS = 8000
OUT_TOKENS = 2000
# 16 deferred requests by day (30.50 RUB a thousand), three of Wordstat (20 RUB a thousand) and two calls
# of the model at DeepSeek's peak (0.30 USD a million in, 1.20 out) at 90 RUB a dollar: 1.412, to the kopeck up.
PRICE = 1_420_000


def _world(settings: Settings, transport=None, *, mode: str = modes.MODE_SHADOW, start: datetime = ct.NOW) -> ct.World:
    """`tests/discovery/test_catalog.py`'s world, with a key for DeepSeek and its transport."""

    service = discovery_service(settings, discovery_live_enabled=True)
    owner = add_moderator(service)
    modes.store_switch(service, True, by="test")
    modes.store_mode(service, owner, mode, by="test")
    _fresh(service)
    _registers(service)
    in_force(service, owner, housing_fields())
    clock = ct.ApiClock(start)
    api = FakeApi(service)
    client = SearchClient(
        service, post_bytes=api.post, get_bytes=api.get, clock=clock, monotonic=clock.monotonic, sleep=clock.sleep, freshness=lambda: ()
    )
    service.search_client = client
    planner = QueryPlanner(service, transport=transport or answering(plan_answer(*GOOD_QUERIES)), freshness=lambda: ())
    fetcher = ct.FakeFetcher(service, clock)
    desk = CatalogDesk(
        service, fetcher_factory=lambda: fetcher, planner=planner, search_client=client, clock=clock, monotonic=clock.monotonic
    )
    service.source_catalog = desk
    world = ct.World(service, owner, str(service.admin_account_id), api, clock, client, fetcher, desk)
    counter = iter(range(1, 10_000))
    api.answer("async", lambda call: submitted(f"spp{next(counter):013d}"))
    api.answer("operation", lambda call: world.ops.get(call.url.rsplit("/", 1)[1], operation(call.url.rsplit("/", 1)[1], done=False)))
    return world


@pytest.fixture()
def keyed(settings: Settings) -> Settings:
    return settings.model_copy(update={"deepseek_api_key": "test-deepseek-key-0000"})


def _spend_since(world: ct.World, after_id: int) -> tuple[int, list[dict[str, Any]]]:
    """Roubles of the ledger rows written after `after_id`, by the administrator's rate."""

    rows = [
        dict(row)
        for row in world.service.db.conn.execute(
            "SELECT id, account_id, provider, model, kind, status, currency, cost_micros, owner_kind FROM generation_usage WHERE id > ?",
            (after_id,),
        ).fetchall()
    ]
    spend: dict[str, int] = defaultdict(int)
    for row in rows:
        if row["currency"] and row["cost_micros"] is not None:
            spend[row["currency"]] += int(row["cost_micros"])
    total, unconverted = to_rub(dict(spend), parse_fx("90"))
    assert not unconverted
    return total, rows


def _last_ledger_id(world: ct.World) -> int:
    return int(world.service.db.conn.execute("SELECT COALESCE(MAX(id), 0) FROM generation_usage").fetchone()[0])


def _rate(world: ct.World, model: str, rubles_a_thousand: str, *, effective_from: datetime) -> None:
    """A price of Search API the administrator types in, by day, for a moment to come."""

    with world.service.db.lock:
        world.service.db.insert_usage_rate(
            Rate("yandexsearch", model, "request", "RUB", int(float(rubles_a_thousand) * 1_000_000), effective_from.isoformat(), WINDOW_DAY),
            source="manual",
            created_by="admin:test",
        )
        world.service.db.conn.commit()


def _deepseek_calls(transport) -> int:
    return len(transport.sent_to("deepseek"))


# --- the price is an upper bound ----------------------------------------------------------------------


def test_a_rebuild_costs_no_more_than_the_price_the_owner_confirmed(keyed: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """The red team's case: the rebuild's first answer fails the check, the retry is billed too."""

    good = chat_bytes(plan_answer(*GOOD_QUERIES), prompt_tokens=IN_TOKENS, completion_tokens=OUT_TOKENS)
    bad = chat_bytes({"plan": []}, prompt_tokens=IN_TOKENS, completion_tokens=OUT_TOKENS)
    world = _world(keyed, answering(good, bad, good))
    # The model's rows stamped 06:30 UTC, DeepSeek's peak.
    monkeypatch.setattr(usage_tracking, "utc_now_naive", lambda: datetime(2026, 10, 13, 6, 30))

    world.turn()  # the first build: one good answer
    ct._ready(world, {})
    world.turn()
    examples = [_source("Застройщик", ct.BUILDER, "primary_company"), _source("Агентство", "agency.example.test", "general_media")]
    in_force(world.service, world.owner, housing_fields(source_examples=examples))
    offer = world.desk.rebuild_offer(world.owner, ct.SLUG)
    assert (offer.available, offer.kind, offer.price_micros) == (True, cat.BUILD_REBUILD, PRICE)
    last = _last_ledger_id(world)
    world.desk.request_rebuild(world.owner, ct.SLUG, confirmed_micros=offer.price_micros, actor="moderator:test")

    world.turn()  # the rebuild's search: the plan asked twice, its queries sent

    spent, rows = _spend_since(world, last)
    calls = [row for row in rows if row["provider"] == "deepseek"]
    searches = [row for row in rows if row["provider"] == "yandexsearch"]
    assert len(calls) == 2 and searches, rows
    assert {row["account_id"] for row in rows} == {world.admin}
    assert spent <= offer.price_micros, (
        f"the rebuild was confirmed at {offer.price_rub} RUB at most and cost {spent / 1_000_000:.4f} RUB: "
        f"{len(calls)} calls of the model, {len(searches)} deferred requests"
    )


@pytest.mark.parametrize(
    "moment",
    [
        datetime(2026, 10, 13, 6, 0),  # Tuesday, 09:00 MSK: the day of Search API, off-peak of DeepSeek
        datetime(2026, 10, 13, 2, 0),  # Tuesday, 05:00 MSK: the night of Search API, DeepSeek's peak
        datetime(2026, 10, 17, 9, 0),  # Saturday: no peak of DeepSeek today, yet the build may wait into Monday's
    ],
)
def test_the_price_is_the_dearest_window_whatever_the_moment(keyed: Settings, moment: datetime) -> None:
    world = _world(keyed, start=moment)

    assert world.desk.rebuild_price() == PRICE


def test_a_rate_typed_for_later_today_is_in_the_price(keyed: Settings) -> None:
    world = _world(keyed)
    _rate(world, "web-async", "40.00", effective_from=ct.NOW + timedelta(hours=2))

    # 16 requests at 40 RUB a thousand instead of 30.50: 0.152 more.
    assert world.desk.rebuild_price() == 1_570_000


# --- the first build: confirmed by the owner who pays, started by the platform --------------------------


def test_the_first_build_in_live_waits_for_its_price_and_goes_once_confirmed(keyed: Settings) -> None:
    world = _world(keyed, mode=modes.MODE_LIVE)
    offer = world.desk.rebuild_offer(world.owner, ct.SLUG)
    assert (offer.available, offer.reason, offer.kind, offer.price_micros) == (True, None, cat.BUILD_INITIAL, PRICE)

    report = world.turn()

    # The brief's examples are seeded and checked -- that is free --, the search waits for the owner.
    record = world.desk.build_record(world.owner, ct.SLUG)
    assert (record.search, record.awaiting_confirmation, record.price_micros, record.confirmed_at) == (
        cat.SEARCH_AWAITING, True, PRICE, None
    )
    assert report["builds_started"] == 1 and {row.host for row in world.rows()} == {ct.BUILDER, ct.CITY, ct.REALTY}
    assert world.api.sent("async") == [] and _last_ledger_id(world) == 0
    assert world.desk.state(world.owner, ct.SLUG) == cat.CATALOG_AWAITING
    world.turn()
    assert world.api.sent("async") == []
    used = limits.used_today(world.service.db, world.owner, timezone=world.service.settings.timezone, now=ct.NOW)
    assert used.get("catalog_rebuild:housing", 0) == 0

    with pytest.raises(CatalogError, match="catalog price changed"):
        world.desk.request_rebuild(world.owner, ct.SLUG, confirmed_micros=PRICE - 10_000, actor="moderator:test")
    confirmed = world.desk.request_rebuild(world.owner, ct.SLUG, confirmed_micros=PRICE, actor="moderator:test")
    assert (confirmed.build, confirmed.search, confirmed.price_micros, confirmed.requested_by) == (
        1, cat.SEARCH_DUE, PRICE, "moderator:test"
    )

    world.turn()

    record = world.desk.build_record(world.owner, ct.SLUG)
    assert record.search == cat.SEARCH_SENT and world.api.sent("async")
    lines = world.service.db.conn.execute("SELECT DISTINCT account_id FROM generation_usage").fetchall()
    assert {row[0] for row in lines} == {world.owner}
    # The first build is one of the topic's two a day.
    offer = world.desk.rebuild_offer(world.owner, ct.SLUG)
    assert (offer.used, offer.limit, offer.reason) == (1, 2, cat.REBUILD_IN_PROGRESS)


def test_the_first_build_in_live_may_be_confirmed_before_the_job_starts_it(keyed: Settings) -> None:
    world = _world(keyed, mode=modes.MODE_LIVE)

    confirmed = world.desk.request_rebuild(world.owner, ct.SLUG, confirmed_micros=PRICE, actor="moderator:test")

    assert (confirmed.build, confirmed.reason, confirmed.search) == (1, cat.BUILD_INITIAL, cat.SEARCH_DUE)
    assert {row.host for row in world.rows()} == {ct.BUILDER, ct.CITY, ct.REALTY}
    world.turn()
    assert world.desk.build_record(world.owner, ct.SLUG).search == cat.SEARCH_SENT


def test_the_first_build_in_the_shadow_starts_by_itself_with_its_price_shown(keyed: Settings) -> None:
    world = _world(keyed)
    offer = world.desk.rebuild_offer(world.owner, ct.SLUG)
    assert (offer.available, offer.reason, offer.kind, offer.price_micros) == (False, cat.REBUILD_FIRST_PENDING, cat.BUILD_INITIAL, PRICE)
    with pytest.raises(CatalogError, match="first_build_pending"):
        world.desk.request_rebuild(world.owner, ct.SLUG, confirmed_micros=PRICE, actor="moderator:test")

    world.turn()

    record = world.desk.build_record(world.owner, ct.SLUG)
    assert (record.search, record.price_micros, record.confirmed_at) == (cat.SEARCH_SENT, PRICE, None)
    lines = world.service.db.conn.execute("SELECT DISTINCT account_id FROM generation_usage").fetchall()
    assert {row[0] for row in lines} == {world.admin}


def test_a_build_waiting_for_its_owner_starts_by_itself_once_the_platform_pays(keyed: Settings) -> None:
    world = _world(keyed, mode=modes.MODE_LIVE)
    world.turn()
    assert world.desk.build_record(world.owner, ct.SLUG).awaiting_confirmation

    modes.store_mode(world.service, world.owner, modes.MODE_SHADOW, by="test")
    world.turn()

    assert world.desk.build_record(world.owner, ct.SLUG).search == cat.SEARCH_SENT


def test_a_confirmed_build_whose_price_rose_waits_for_a_new_confirmation(keyed: Settings) -> None:
    world = _world(keyed, mode=modes.MODE_LIVE)
    world.desk.request_rebuild(world.owner, ct.SLUG, confirmed_micros=PRICE, actor="moderator:test")
    _rate(world, "web-async", "40.00", effective_from=ct.NOW - timedelta(minutes=1))

    world.turn()

    record = world.desk.build_record(world.owner, ct.SLUG)
    assert (record.search, record.note, record.price_micros) == (cat.SEARCH_AWAITING, cat.NOTE_PRICE_CHANGED, PRICE)
    assert world.api.sent("async") == [] and _last_ledger_id(world) == 0
    offer = world.desk.rebuild_offer(world.owner, ct.SLUG)
    assert (offer.available, offer.kind, offer.price_micros) == (True, cat.BUILD_INITIAL, 1_570_000)
    world.desk.request_rebuild(world.owner, ct.SLUG, confirmed_micros=offer.price_micros, actor="moderator:test")
    world.turn()
    assert world.desk.build_record(world.owner, ct.SLUG).search == cat.SEARCH_SENT


# --- the model is paid for once a build -------------------------------------------------------------------


def test_the_plan_of_a_build_is_paid_for_once_across_a_restart(keyed: Settings) -> None:
    transport = answering(plan_answer(*GOOD_QUERIES))
    world = _world(keyed, transport)
    limits.store_limits(world.service.db, {"search": "0"}, by="test")  # the owner's 150 spent: nothing of the plan leaves

    world.turn()

    record = world.desk.build_record(world.owner, ct.SLUG)
    assert (record.search, record.note, record.planned) == (cat.SEARCH_DUE, cat.NOTE_SEARCH_LIMIT, True)
    assert _deepseek_calls(transport) == 1 and world.api.sent("async") == []

    # A new process: the planner's cache of the answer is gone; the day's limit is back.
    limits.store_limits(world.service.db, {"search": "150"}, by="test")
    desk = CatalogDesk(
        world.service, fetcher_factory=lambda: world.fetcher, planner=QueryPlanner(world.service, transport=transport, freshness=lambda: ()),
        search_client=world.client, clock=world.clock, monotonic=world.clock.monotonic,
    )
    world.service.source_catalog = desk
    world.later(hours=7)
    desk.run_due(world.clock.monotonic() + 60)

    assert desk.build_record(world.owner, ct.SLUG).search == cat.SEARCH_SENT and world.api.sent("async")
    assert _deepseek_calls(transport) == 1, "the build's plan was paid for again"


# --- why a build waits, for the window ------------------------------------------------------------------


def test_the_waits_of_the_money_say_which_money(keyed: Settings) -> None:
    world = _world(keyed)
    limits.store_platform_cap(world.service.db, "0", by="test")
    world.turn()
    assert world.desk.build_record(world.owner, ct.SLUG).note == cat.NOTE_PLATFORM_LIMIT

    live = _world(keyed, mode=modes.MODE_LIVE)
    live.service.db.update_account(live.owner, monthly_budget_rub_micros=1)
    live.service.db.conn.execute(
        "INSERT INTO generation_usage(call_id, attempt, created_at, local_day, actor, trigger, owner_kind, owner_id, account_id, kind, "
        "category, round, provider, model, status, units, input_tokens, output_tokens, currency, cost_micros, rate_ids_json, "
        "raw_usage_json) VALUES('spent', 1, ?, ?, 'test', 'test', 'none', '', ?, 'post_summary', 'text', 0, 'gigachat', "
        "'GigaChat-2-Max', 'ok', 0, 10, 10, 'RUB', 2000000, '[]', '{}')",
        (datetime.now().isoformat(), datetime.now().date().isoformat(), live.owner),
    )
    live.service.db.conn.commit()
    live.desk.request_rebuild(live.owner, ct.SLUG, confirmed_micros=PRICE, actor="moderator:test")
    live.turn()
    assert live.desk.build_record(live.owner, ct.SLUG).note == cat.NOTE_MONTH_LIMIT
