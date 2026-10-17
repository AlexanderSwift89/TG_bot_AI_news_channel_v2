"""The day limits of Discovery v2 and the money ceilings of a run and of the platform (step DS-2.2).

I-D6: a limit is the owner's -- the owner of the material, never the payer --
reserved under `db.lock` before a request leaves, by one conditional UPDATE,
so of two threads at the last unit exactly one passes; it goes back only for
a request that certainly never reached the provider. I-D3 and R-D26: a run
may cost 15 ₽, the platform may spend 300 ₽ a day on v2, and without a dollar
rate no step the platform pays for starts (U-2).
"""

from __future__ import annotations

import ast
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.api.errors import moderation_error_code, moderation_error_status
from app.budget import BUDGET_FX_SETTING_KEY, BudgetExhausted
from app.db import Database
from app.discovery import limits, modes, paid
from app.discovery.brief import BriefDesk
from app.discovery.limits import DEFAULT_DAILY, PlatformLimitReached, RunCapReached, SearchLimitReached, Spend
from app.discovery.policy.topic_level import TopicLevel
from app.service import AINewsService
from app.usage_tracking import STATUS_OK, UsageRecord, stamp_scope, usage_account, usage_owner
from tests._topic_policy import add_moderator, discovery_service
from tests.test_topic_brief import HOUSING, Voices, _fields

ROOT = Path(__file__).resolve().parents[1]
TZ = "Europe/Moscow"
# 06:00 in Moscow on a working day.
NOW = datetime(2026, 10, 13, 3, 0, 0)


def _db() -> Database:
    db = Database(":memory:")
    db.init_schema()
    return db


def _used(db: Database, owner: str, kind: str = "search", mode: str = "all", topic: str = "") -> int | None:
    row = db.conn.execute(
        "SELECT used FROM discovery_quota_days WHERE account_id = ? AND kind = ? AND mode = ? AND topic_slug = ?",
        (owner, kind, mode, topic),
    ).fetchone()
    return int(row["used"]) if row is not None else None


def _reserve(db: Database, owner: str, *spends: Spend, now: datetime = NOW) -> limits.Reservation:
    return limits.reserve(db, owner, spends or (Spend(limits.KIND_SEARCH),), timezone=TZ, now=now)


def test_the_defaults_are_the_decisions_r_d21_and_r_d26() -> None:
    assert DEFAULT_DAILY == {
        "search": 150,
        "search_sync": 30,
        "wordstat": 10,
        "preview": 3,
        "preview_sync": 2,
        "brief_parse": 20,
        "brief_save": 10,
        "catalog_rebuild": 2,
        "catalog_add": 10,
        "search_again": 2,
        "build_anyway": 1,
    }
    assert limits.DEFAULT_RUN_CAP_RUB_MICROS == 15_000_000
    assert limits.DEFAULT_PLATFORM_CAP_RUB_MICROS == 300_000_000
    db = _db()
    assert limits.load_limits(db) == limits.DEFAULT_LIMITS
    assert limits.platform_cap_micros(db) == 300_000_000


# --- the day limits -------------------------------------------------------------------------


def test_a_limit_is_reserved_up_to_its_cap_and_refused_past_it() -> None:
    db = _db()
    for _ in range(10):
        _reserve(db, "acct-1", Spend(limits.KIND_WORDSTAT))
    with pytest.raises(SearchLimitReached) as refused:
        _reserve(db, "acct-1", Spend(limits.KIND_WORDSTAT))
    assert _used(db, "acct-1", "wordstat") == 10
    # The console reads a code, in both languages (`app/static/i18n.js`): 409, `search_limit_reached`.
    assert (moderation_error_status(str(refused.value)), moderation_error_code(str(refused.value))) == (
        409,
        "search_limit_reached",
    )
    # The service's local day: 00:30 in Moscow is the 14th, a new counter.
    _reserve(db, "acct-1", Spend(limits.KIND_WORDSTAT), now=NOW + timedelta(hours=18, minutes=30))
    assert limits.used_today(db, "acct-1", timezone=TZ, now=NOW + timedelta(hours=19)) == {"wordstat": 1}


def test_a_synchronous_request_takes_one_of_the_150_and_one_of_the_30_or_neither() -> None:
    db = _db()
    reservation = _reserve(db, "acct-1", Spend(limits.KIND_SEARCH, n=29, sync=True))
    assert reservation.items == (("search", "all", "", 29), ("search", "sync", "", 29))
    _reserve(db, "acct-1", Spend(limits.KIND_SEARCH, sync=True))

    with pytest.raises(SearchLimitReached, match="synchronous"):
        _reserve(db, "acct-1", Spend(limits.KIND_SEARCH, sync=True))
    # The refusal at the 30 gave back the unit of the 150 it had taken.
    assert (_used(db, "acct-1"), _used(db, "acct-1", mode="sync")) == (30, 30)
    # Deferred requests go on up to the 150.
    _reserve(db, "acct-1", Spend(limits.KIND_SEARCH, n=120))
    with pytest.raises(SearchLimitReached):
        _reserve(db, "acct-1")


def test_the_spends_of_one_step_are_taken_together_or_not_at_all() -> None:
    """A preview of six deferred requests is one of three previews a day and
    six of the 150 requests; refused on either, it takes neither."""

    db = _db()
    _reserve(db, "acct-1", Spend(limits.KIND_SEARCH, n=148))
    with pytest.raises(SearchLimitReached):
        _reserve(db, "acct-1", Spend(limits.KIND_PREVIEW), Spend(limits.KIND_SEARCH, n=6))
    assert (_used(db, "acct-1", "preview"), _used(db, "acct-1")) == (0, 148)
    _reserve(db, "acct-1", Spend(limits.KIND_PREVIEW), Spend(limits.KIND_SEARCH, n=2))
    assert (_used(db, "acct-1", "preview"), _used(db, "acct-1")) == (1, 150)


def test_a_catalogue_is_limited_per_topic() -> None:
    db = _db()
    with pytest.raises(ValueError, match="per topic"):
        _reserve(db, "acct-1", Spend(limits.KIND_CATALOG_REBUILD))
    for _ in range(2):
        _reserve(db, "acct-1", Spend(limits.KIND_CATALOG_REBUILD, topic="mortgage"))
    with pytest.raises(SearchLimitReached, match="mortgage"):
        _reserve(db, "acct-1", Spend(limits.KIND_CATALOG_REBUILD, topic="mortgage"))
    _reserve(db, "acct-1", Spend(limits.KIND_CATALOG_REBUILD, topic="key_rate"))
    assert limits.used_today(db, "acct-1", timezone=TZ, now=NOW) == {
        "catalog_rebuild:mortgage": 2,
        "catalog_rebuild:key_rate": 1,
    }


def test_a_reservation_goes_back_once_and_is_counted_as_returned() -> None:
    """Only for a request that certainly never reached the provider: the
    caller says so by releasing; an `unknown` operation never is."""

    db = _db()
    reservation = _reserve(db, "acct-1", Spend(limits.KIND_SEARCH, n=2, sync=True))
    limits.release(db, reservation, now=NOW)
    limits.release(db, reservation, now=NOW)
    rows = db.conn.execute("SELECT mode, used, returned FROM discovery_quota_days ORDER BY mode").fetchall()
    assert [(row["mode"], row["used"], row["returned"]) for row in rows] == [("all", 0, 2), ("sync", 0, 2)]


def test_an_unknown_kind_an_empty_spend_and_no_owner_are_refused() -> None:
    db = _db()
    with pytest.raises(ValueError, match="no day limit"):
        _reserve(db, "acct-1", Spend("gen_search"))
    with pytest.raises(ValueError, match="one unit"):
        _reserve(db, "acct-1", Spend(limits.KIND_SEARCH, n=0))
    with pytest.raises(ValueError, match="owner"):
        limits.reserve(db, "", [Spend(limits.KIND_SEARCH)], timezone=TZ, now=NOW)
    assert db.conn.execute("SELECT COUNT(*) FROM discovery_quota_days").fetchone()[0] == 0


def test_at_cap_minus_one_of_two_racing_threads_exactly_one_passes(tmp_path: Path) -> None:
    """I-D6: a click in the console and the job reserve the last unit at once.

    A file database, as in production: one connection every thread shares
    (`tests/test_session_concurrency.py`). Each round starts at `cap - 1` for
    a fresh owner, and a barrier lets both threads go together.
    """

    db = Database(str(tmp_path / "service.sqlite3"))
    db.init_schema()
    cap = DEFAULT_DAILY["search"]
    outcomes: list[list[str]] = []
    for _round in range(40):
        owner = f"acct-{uuid.uuid4().hex[:8]}"
        _reserve(db, owner, Spend(limits.KIND_SEARCH, n=cap - 1))
        start = threading.Barrier(2)
        results: list[str] = []
        guard = threading.Lock()

        def attempt() -> None:
            start.wait()
            try:
                _reserve(db, owner)
                outcome = "passed"
            except SearchLimitReached:
                outcome = "refused"
            with guard:
                results.append(outcome)

        threads = [threading.Thread(target=attempt) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        outcomes.append(sorted(results))
        assert _used(db, owner) == cap
    assert outcomes == [["passed", "refused"]] * 40


def _rate(service: AINewsService, rate: str = "90") -> None:
    service.db.write_runtime_setting(BUDGET_FX_SETTING_KEY, rate, "test")


def test_the_shadow_spends_its_owners_limit_not_the_payers(service: AINewsService) -> None:
    """Plan §2.6: the platform pays for a moderator's shadow step, and the
    moderator's day is what it spends (I-D6)."""

    _rate(service)
    admin = service.admin_account_id
    moderator = f"acct-{uuid.uuid4().hex[:8]}"
    with paid.discovery_billing(service, moderator, payer=admin) as payer:
        assert payer == admin
        limits.reserve(service.db, moderator, [Spend(limits.KIND_SEARCH, n=12)], timezone=TZ, now=NOW)
    assert _used(service.db, moderator) == 12
    assert _used(service.db, admin) is None


def test_the_administrator_sets_the_limits_and_a_wrong_value_is_refused() -> None:
    db = _db()
    in_force = limits.store_limits(db, {"search": "200", "catalog_add": 5, "run_cap_rub": "12,50"}, by="operator")
    assert (in_force.daily["search"], in_force.daily["catalog_add"]) == (200, 5)
    assert in_force.run_cap_rub_micros == 12_500_000
    for wrong in ({"search": "-1"}, {"search": "1e3"}, {"search": True}, {"searches": 10}, {"run_cap_rub": "abc"}):
        with pytest.raises(ValueError):
            limits.store_limits(db, wrong, by="operator")
    assert limits.load_limits(db) == in_force
    # A value spoiled in the database is skipped, not obeyed.
    db.write_runtime_setting(limits.LIMITS_SETTING_KEY, '{"search": "lots", "wordstat": 4}', "sql")
    spoiled = limits.load_limits(db)
    assert (spoiled.daily["search"], spoiled.daily["wordstat"]) == (150, 4)
    db.write_runtime_setting(limits.LIMITS_SETTING_KEY, "[1, 2]", "sql")
    assert limits.load_limits(db) == limits.DEFAULT_LIMITS


def test_the_operator_shows_and_sets_the_limits_from_the_command_line(tmp_path: Path, capsys) -> None:
    path = tmp_path / "service.sqlite3"
    Database(str(path)).init_schema()
    assert limits.main(["--database", str(path), "set", "search=180", "platform_cap_rub=250"]) == 0
    shown = capsys.readouterr().out
    assert "search: 180" in shown and "platform_cap_rub: 250.000000" in shown
    # Refused before anything is written.
    with pytest.raises(SystemExit, match="whole number"):
        limits.main(["--database", str(path), "set", "wordstat=3", "search=many"])
    assert limits.load_limits(Database(str(path))).daily["wordstat"] == 10
    with pytest.raises(SystemExit, match="never creates"):
        limits.main(["--database", str(tmp_path / "absent.sqlite3"), "show"])


# --- the brief of a topic: its parses and saves are steps of the owner's day --------------


def test_the_parses_and_saves_of_a_brief_stop_at_the_owners_day(settings) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service)
    modes.store_switch(service, True, by="test")
    modes.store_mode(service, owner, modes.MODE_SHADOW, by="test")
    limits.store_limits(service.db, {"brief_parse": 1, "brief_save": 1}, by="test")
    voices = Voices()
    desk = BriefDesk(service, topic_level=TopicLevel(service, transport=voices, freshness=lambda: ()))

    desk.parse(owner, level="topic", source_text=HOUSING, actor="moderator:x")
    sent = len(voices.requests)
    with pytest.raises(SearchLimitReached, match="brief_parse"):
        desk.parse(owner, level="topic", source_text=HOUSING, actor="moderator:x")
    # Refused before any call: nothing went to a model.
    assert len(voices.requests) == sent

    desk.save(owner, level="topic", topic_slug="housing", source_text=HOUSING, fields=_fields(), actor="moderator:x")
    with pytest.raises(SearchLimitReached, match="brief_save"):
        desk.save(owner, level="topic", topic_slug="housing", source_text=HOUSING, fields=_fields(), actor="moderator:x")
    assert len(voices.requests) == sent + 2
    # The platform's brief of an existing topic (R-D23) is not a step of the owner's day.
    desk.save(
        owner, level="topic", topic_slug="credit", source_text=HOUSING, fields=_fields(), actor="system:backfill",
        origin="backfill",
    )
    assert limits.used_today(service.db, owner, timezone=service.settings.timezone) == {"brief_parse": 1, "brief_save": 1}


# --- the money ceilings ---------------------------------------------------------------------


def _ledger(service: AINewsService, *, account: str, owner_kind: str, owner_id: str, units: int) -> None:
    """A priced row as the search client writes one: `units` deferred requests, now.

    25.41 ₽ a thousand by night in Moscow, 30.50 by day: the sums below hold
    in either window.
    """

    with usage_account(account), usage_owner(owner_kind, owner_id):
        record = stamp_scope(
            UsageRecord(
                call_id=uuid.uuid4().hex,
                kind="search_submit",
                provider="yandexsearch",
                model="web-async",
                status=STATUS_OK,
                units=units,
            )
        )
    service.db.insert_usage(record)


def _cost(service: AINewsService, owner_kind: str, owner_id: str) -> int:
    row = service.db.conn.execute(
        "SELECT SUM(cost_micros) FROM generation_usage WHERE owner_kind = ? AND owner_id = ?", (owner_kind, owner_id)
    ).fetchone()
    return int(row[0])


def test_without_a_dollar_rate_no_step_the_platform_pays_for_starts(service: AINewsService) -> None:
    """U-2: DeepSeek bills in dollars and the ceiling is in roubles; unmeasured is reached."""

    admin = service.admin_account_id
    with pytest.raises(PlatformLimitReached, match="no USD -> RUB rate") as refused:
        with paid.discovery_billing(service, "acct-moderator", payer=admin):
            pass
    assert (moderation_error_status(str(refused.value)), moderation_error_code(str(refused.value))) == (
        409,
        "platform_limit_reached",
    )
    # Whoever stops on a spent month stops on it as well.
    assert isinstance(refused.value, BudgetExhausted)
    # A step of a run already claimed (`budget=False`) -- the poll of what was paid
    # for among them -- and a step the owner pays for are not the platform's to stop.
    with paid.discovery_billing(service, "acct-moderator", payer=admin, budget=False):
        pass
    moderator = f"acct-{uuid.uuid4().hex[:8]}"
    with paid.discovery_billing(service, moderator, payer=moderator):
        pass


def test_the_platforms_day_stops_at_its_ceiling(service: AINewsService) -> None:
    _rate(service)
    admin = service.admin_account_id
    limits.store_platform_cap(service.db, "1", by="test")
    # 30 deferred requests: 0.76-0.92 ₽, under the 1 ₽ of this ceiling.
    _ledger(service, account=admin, owner_kind="discovery_run", owner_id="run-1", units=30)
    with paid.discovery_billing(service, "acct-moderator", payer=admin):
        pass
    # The administrator's spend on v1 is not the platform's spend on search.
    _ledger(service, account=admin, owner_kind="draft", owner_id="draft-1", units=1000)
    with paid.discovery_billing(service, "acct-moderator", payer=admin):
        pass
    _ledger(service, account=admin, owner_kind="topic_policy", owner_id="acct-moderator:mortgage", units=10)
    # A moderator's step is told the ceiling, not the platform's sums (G-S2 I-3); the administrator is told them.
    with pytest.raises(PlatformLimitReached, match="^platform limit reached: the platform's day of search is spent$"):
        with paid.discovery_billing(service, "acct-moderator", payer=admin):
            pass
    with pytest.raises(PlatformLimitReached, match="of 1.000000 RUB"):
        with paid.discovery_billing(service, admin, payer=admin):
            pass


def _run(service: AINewsService, run_id: str, owner: str, payer: str, mode: str = "shadow") -> None:
    """A run as its claim writes it: the mode and the payer of the owner's effective mode then (ADR-D02 item 4)."""

    service.db.conn.execute(
        "INSERT INTO discovery_runs(run_id, account_id, payer_account_id, mode, post_date, topic_slug, "
        "brief_version, policy_version, state, created_at, updated_at) "
        "VALUES(?, ?, ?, ?, '2026-10-13', ?, 1, 1, 'collecting', ?, ?)",
        (run_id, owner, payer, mode, run_id, NOW.isoformat(), NOW.isoformat()),
    )
    service.db.conn.commit()


def test_a_shadow_run_stops_at_its_ceiling_and_its_catalogue_is_counted_apart(service: AINewsService) -> None:
    _rate(service)
    admin = service.admin_account_id
    _run(service, "run-1", "acct-moderator", admin)
    ceiling = limits.Limits(daily=dict(DEFAULT_DAILY), run_cap_rub_micros=1_000_000)

    _ledger(service, account=admin, owner_kind="discovery_run", owner_id="run-1", units=30)
    # A catalogue built the same day bills its own owner kind: not the run's cost (R-D26).
    _ledger(service, account=admin, owner_kind="discovery_catalog", owner_id="mortgage", units=500)
    spent = _cost(service, "discovery_run", "run-1")
    assert spent < 1_000_000
    assert limits.check_run_caps(service, run_id="run-1", limits=ceiling) == spent
    snapshot = service.db.conn.execute("SELECT cost_rub_micros FROM discovery_runs WHERE run_id = 'run-1'")
    assert snapshot.fetchone()[0] == spent

    # Ten more: past 1 ₽ in either window.
    _ledger(service, account=admin, owner_kind="discovery_run", owner_id="run-1", units=10)
    with pytest.raises(RunCapReached) as reached:
        limits.check_run_caps(service, run_id="run-1", limits=ceiling)
    assert reached.value.code == limits.CAP_RUN


def test_a_live_run_has_no_ceiling_of_its_own_but_its_owners_month(service: AINewsService) -> None:
    """Clarification U-14: the 15 ₽ of R-D26 bound the shadow, which the
    platform pays for without a monthly limit; a run in `live` is bounded by
    its owner's month, checked at its claim -- past the shadow's ceiling it
    goes on, and its cost is still the run's snapshot."""

    _rate(service)
    moderator = f"acct-{uuid.uuid4().hex[:8]}"
    _run(service, "run-live", moderator, moderator, mode="live")
    ceiling = limits.Limits(daily=dict(DEFAULT_DAILY), run_cap_rub_micros=1_000_000)

    _ledger(service, account=moderator, owner_kind="discovery_run", owner_id="run-live", units=200)
    spent = _cost(service, "discovery_run", "run-live")
    assert spent > 1_000_000

    assert limits.check_run_caps(service, run_id="run-live", limits=ceiling) == spent
    snapshot = service.db.conn.execute("SELECT cost_rub_micros FROM discovery_runs WHERE run_id = 'run-live'")
    assert snapshot.fetchone()[0] == spent
    # The same cost stops the same run in the shadow.
    _run(service, "run-twin", moderator, service.admin_account_id)
    _ledger(service, account=service.admin_account_id, owner_kind="discovery_run", owner_id="run-twin", units=200)
    with pytest.raises(RunCapReached) as reached:
        limits.check_run_caps(service, run_id="run-twin", limits=ceiling)
    assert reached.value.code == limits.CAP_RUN
    with pytest.raises(LookupError):
        limits.check_run_caps(service, run_id="run-unknown")


def test_a_shadow_run_also_stops_at_the_platforms_ceiling(service: AINewsService) -> None:
    admin = service.admin_account_id
    _run(service, "run-shadow", "acct-moderator", admin)
    with pytest.raises(RunCapReached) as reached:
        limits.check_run_caps(service, run_id="run-shadow")
    assert reached.value.code == limits.CAP_FX_MISSING

    _rate(service)
    limits.store_platform_cap(service.db, "0.5", by="test")
    _ledger(service, account=admin, owner_kind="discovery_run", owner_id="run-other", units=30)
    with pytest.raises(RunCapReached) as reached:
        limits.check_run_caps(service, run_id="run-shadow")
    assert reached.value.code == limits.CAP_PLATFORM


# --- the administrator's own `live` and the platform's ceiling (clarification U-15) ----------------


def _platform_day(service: AINewsService, *, own_live: bool) -> int:
    """What the ceiling counts today, in micro-roubles at the test's rate of 90."""

    spent = limits.platform_spend(
        service.db, service.admin_account_id, limits.local_day(service.settings.timezone), own_live=own_live
    )
    return int(spent.get("RUB", 0))


def _owner_in(service: AINewsService, owner: str, mode: str) -> None:
    modes.store_switch(service, True, by="test")
    modes.store_mode(service, owner, mode, by="test")


def test_the_administrators_own_live_is_neither_stopped_nor_counted_by_the_platforms_ceiling(settings) -> None:
    """U-15: the administrator's own `live` is billed to the platform's account,
    but the administrator has no limit (R-D26) -- the ceiling of the day bounds
    what the platform pays for somebody. Past the ceiling the administrator's
    own steps still start, and what they cost leaves the ceiling to the shadow."""

    service = discovery_service(settings)
    admin = service.admin_account_id
    moderator = add_moderator(service)
    _owner_in(service, admin, modes.MODE_LIVE)
    _owner_in(service, moderator, modes.MODE_SHADOW)
    limits.store_platform_cap(service.db, "1", by="test")

    # The administrator's own live, each far past 1 ₽: a run in `live`, the
    # catalogue of a topic and the brief, both named `<owner>:<topic>`.
    _run(service, "run-admin-live", admin, admin, mode="live")
    _ledger(service, account=admin, owner_kind="discovery_run", owner_id="run-admin-live", units=200)
    _ledger(service, account=admin, owner_kind="discovery_catalog", owner_id=f"{admin}:ai_news", units=200)
    _ledger(service, account=admin, owner_kind="topic_brief", owner_id=f"{admin}:ai_news", units=200)
    assert _platform_day(service, own_live=True) == 0
    # None of it is the platform's: a moderator's shadow step still starts.
    with paid.discovery_billing(service, moderator, payer=admin) as payer:
        assert payer == admin

    # The shadow of the moderator spends the platform's day past its ceiling.
    _run(service, "run-shadow", moderator, admin)
    _ledger(service, account=admin, owner_kind="discovery_run", owner_id="run-shadow", units=200)
    assert _platform_day(service, own_live=True) == _cost(service, "discovery_run", "run-shadow")
    with pytest.raises(PlatformLimitReached):
        with paid.discovery_billing(service, moderator, payer=admin):
            pass
    with pytest.raises(RunCapReached) as reached:
        limits.check_run_caps(service, run_id="run-shadow")
    assert reached.value.code == limits.CAP_PLATFORM
    # The administrator's own live goes on: the steps of the material, the run's steps.
    for owner in (admin, None):
        with paid.discovery_billing(service, owner, payer=admin) as payer:
            assert payer == admin
    with paid.discovery_billing(service, admin) as payer:
        assert payer == admin
    assert limits.check_run_caps(service, run_id="run-admin-live") == _cost(service, "discovery_run", "run-admin-live")
    # Without the dollar rate the platform pays for nobody (U-2), and the administrator's own live still starts.
    service.db.write_runtime_setting(BUDGET_FX_SETTING_KEY, "", "test")
    with pytest.raises(PlatformLimitReached, match="no USD -> RUB rate"):
        with paid.discovery_billing(service, moderator, payer=admin):
            pass
    with paid.discovery_billing(service, admin, payer=admin):
        pass


def test_the_shadow_and_the_platforms_briefs_stay_counted_and_stopped_by_its_ceiling(settings) -> None:
    """U-15, the other side: the ceiling still counts and stops what the platform
    pays for somebody -- the shadow, the administrator's own among it, and a
    brief of an existing topic (R-D23) -- whatever the administrator's mode is."""

    service = discovery_service(settings)
    admin = service.admin_account_id
    moderator = add_moderator(service)
    _owner_in(service, admin, modes.MODE_SHADOW)
    _owner_in(service, moderator, modes.MODE_SHADOW)
    limits.store_platform_cap(service.db, "1", by="test")

    # The administrator's own shadow is the platform's: its run, its catalogue --
    # 20 deferred requests, 0.51-0.61 ₽ in either window of the day.
    _run(service, "run-admin-shadow", admin, admin)
    _ledger(service, account=admin, owner_kind="discovery_run", owner_id="run-admin-shadow", units=10)
    _ledger(service, account=admin, owner_kind="discovery_catalog", owner_id=f"{admin}:ai_news", units=10)
    shadow_run = _cost(service, "discovery_run", "run-admin-shadow")
    own_shadow = shadow_run + _cost(service, "discovery_catalog", f"{admin}:ai_news")
    assert _platform_day(service, own_live=False) == own_shadow < 1_000_000
    # A moderator's brief of an existing topic the platform pays for (R-D23): past 1 ₽ together.
    _ledger(service, account=admin, owner_kind="topic_brief", owner_id=f"{moderator}:housing", units=40)
    brief = _cost(service, "topic_brief", f"{moderator}:housing")
    assert _platform_day(service, own_live=False) == own_shadow + brief > 1_000_000
    with pytest.raises(PlatformLimitReached, match="of 1.000000 RUB"):
        with paid.discovery_billing(service, admin, payer=admin):
            pass
    with pytest.raises(RunCapReached) as reached:
        limits.check_run_caps(service, run_id="run-admin-shadow")
    assert reached.value.code == limits.CAP_PLATFORM

    # The administrator goes `live`: the shadow already spent -- a run carries the
    # mode it was claimed in -- and the moderator's brief stay the platform's, and
    # stop the moderator's shadow; the catalogue outside a run follows the mode now.
    _owner_in(service, admin, modes.MODE_LIVE)
    assert _platform_day(service, own_live=True) == shadow_run + brief > 1_000_000
    with pytest.raises(PlatformLimitReached, match="^platform limit reached: the platform's day of search is spent$"):
        with paid.discovery_billing(service, moderator, payer=admin):
            pass
    # A step the moderator pays for themselves is never the platform's to stop.
    with paid.discovery_billing(service, moderator) as payer:
        assert payer == moderator


def test_every_owner_kind_v2_bills_under_is_counted_by_the_platforms_ceiling() -> None:
    """A paid step of `app/discovery` names its material with `usage_owner`;
    the platform's ceiling sums the spend of those kinds, so a step billed
    under a kind the list does not name would spend past it unseen."""

    found: dict[str, str] = {}
    for path in sorted((ROOT / "app" / "discovery").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
            if name != "usage_owner":
                continue
            first = node.args[0] if node.args else None
            where = f"{path.relative_to(ROOT)}:{node.lineno}"
            assert isinstance(first, ast.Constant) and isinstance(first.value, str), (
                f"{where}: name the owner kind as a literal listed in V2_OWNER_KINDS"
            )
            found[first.value] = where
    assert found, "no paid step of app/discovery names its material"
    assert set(found) <= set(limits.V2_OWNER_KINDS), found
