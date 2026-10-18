"""Transparency of the day (step DS-4.3): what the service tells the console of the search and its money.

`docs/discovery/12-topic-intake-ux.md` U2 (д), Д1-Д3; `02-product.md` FB-05 and COST-04; decision
R-D48; change `discovery-feedback-v1`; `app/discovery/desk.py` (`run_stages`, `issue_view`,
`day_view`), `app/discovery/prices.py`, `app/api/serializers.py`, `app/usage_reports.py`. What the
step is held to:

- the stages of a run, the issue of a draft and the day's line are codes and numbers -- never a
  query, a brief or an address (I-D12);
- «Собрать черновик дня» of a day of `live` without a pool says what its quick search costs at
  most, before the click, and who pays (R-D48) -- and the top-up never spends more than that;
- the release card carries the day of `live` its scheduler's line names, with its buttons;
- the owner's day limits are there in the shadow too (I-D6); the spend of the search comes in
  lines of its steps, the owner's own bill.

Nothing reaches a network: the Search API and the models are the fakes of the run's tests.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from app import usage_reports
from app.api.serializers import STAGE_DISCOVERY_DAY, Serializers, live_day_view
from app.budget import BUDGET_FX_SETTING_KEY, to_rub
from app.config import Settings
from app.discovery import desk as dk
from app.discovery import limits, modes
from app.discovery import runs as rn
from app.discovery.catalog import rub_micros
from app.discovery.prices import top_up_price
from app.time_utils import utc_now_naive
from app.usage_tracking import STATUS_OK, UsageRecord, stamp_scope, usage_account
from tests._topic_policy import add_moderator, discovery_service
from tests.discovery import test_runs as rt
from tests.discovery.test_scoring import mixed, results
from tests.discovery.test_search_client import sync_answer
from tests.discovery.test_tick_seam import DAY, _entries, _moderator, _pool

TUESDAY = rt.TUESDAY.isoformat()
# 05:00 in Moscow on the run world's Tuesday: `S` of its day.
MORNING = datetime(2026, 10, 13, 5, 0, tzinfo=ZoneInfo("Europe/Moscow"))


@pytest.fixture()
def live(settings: Settings) -> rt.World:
    """The run world with its owner in `live`, who pays for their day (`tests/discovery/test_live_actions.py`)."""

    world = rt._world(settings, discovery_live_enabled=True)
    modes.store_mode(world.service, world.owner, modes.MODE_LIVE, by="test")
    return world


def _run_row(**changes) -> rn.DayRun:
    run = rn.DayRun(
        id=1, run_id="run-1", account_id="acct-1", payer="acct-1", mode="live", post_date=TUESDAY, topic_slug="housing",
        brief_version=1, policy_version=1, attempt=1, state=rn.STATE_COLLECTING, submit_at=rt.S, cutoff_at=rt.CUTOFF,
        generate_at=rt.G, lease_until=None, params={}, counters={"batches": {"search": "due", "site": "due"}},
        trace=({"at": rt.START.isoformat(), "code": "claimed"},), reason=None,
    )
    return replace(run, **changes)


# --- the stages of a run, the issue of a draft: codes and numbers ---------------------------------------


def test_the_stages_of_a_run_are_codes_numbers_and_moments() -> None:
    due = dk.run_stages(_run_row())
    assert due == [
        {"code": "claim", "status": "schedule", "attempt": 1, "at": rt.START.isoformat()},
        {"code": "search", "status": "due", "at": rt.S.isoformat()},
        {"code": "cutoff", "status": "due", "at": rt.CUTOFF.isoformat()},
    ]
    held = dk.run_stages(
        _run_row(
            counters={"batches": {"search": "none", "site": "none"}},
            trace=({"at": rt.START.isoformat(), "code": "claimed"}, {"at": rt.START.isoformat(), "code": "feeds_only"}),
        )
    )
    assert held[1] == {"code": "search", "status": "none", "reason": "feeds_only"}
    skipped = dk.run_stages(_run_row(counters={"batches": {"search": "skipped"}, "batch_codes": {"search": "search_limit"}}))
    assert skipped[1] == {"code": "search", "status": "skipped", "reason": "search_limit"}

    ladder = {"outcome": "short", "found": 4, "k": 10, "need": 3, "window": "extended", "window_hours": 72, "round": "sent",
              "pool": "short", "pool_found": 2}
    cut = dk.run_stages(_run_row(state="partial", reason="late_operations", counters={"batches": {"search": "sent"}, "ladder": ladder}))
    assert cut[1:] == [
        {"code": "search", "status": "sent"},
        {"code": "cutoff", "status": "partial", "reason": "late_operations"},
        {"code": "issue", "status": "short", "outcome": "short", "found": 4, "k": 10, "need": 3, "window": "extended",
         "window_hours": 72, "round": "sent"},
    ]
    failed = dk.run_stages(_run_row(state="failed", reason="brief_changed"))
    assert failed[-1] == {"code": "cutoff", "status": "failed", "reason": "brief_changed"}

    top_up = dk.run_stages(_run_row(trigger=rn.TRIGGER_TOP_UP, state="ready", counters={"top_up_sent": 5, "ladder": ladder}))
    assert top_up[:2] == [
        {"code": "claim", "status": "top_up", "attempt": 1, "at": rt.START.isoformat()},
        {"code": "search", "status": "top_up", "count": 5},
    ]
    nothing = dk.run_stages(_run_row(trigger=rn.TRIGGER_TOP_UP, state="failed", reason="no_results", counters={}))
    assert nothing[1] == {"code": "search", "status": "not_sent", "count": 0}
    # Codes, numbers and moments: nothing a person wrote, nothing of the open web.
    text = json.dumps([due, held, skipped, cut, failed, top_up, nothing])
    assert "http" not in text and "query" not in text


def test_a_draft_says_what_the_search_did_and_a_draft_without_it_says_nothing() -> None:
    ladder = json.dumps({"outcome": "thin", "found": 2, "k": 10, "need": 3, "window": "no_gain", "window_hours": 72, "round": "skipped"})
    built = dk.issue_view(
        {dk.META_RUN: "run-1", dk.META_STATE: "partial", dk.META_LADDER: ladder, dk.META_REASON: "grades_partial",
         dk.META_BUILT_ANYWAY: "true", "topic": "housing"}
    )
    assert built == {
        "source": "pool", "fallback": None, "run_state": "partial", "reason": "grades_partial", "built_anyway": True,
        "outcome": "thin", "found": 2, "k": 10, "need": 3, "window": "no_gain", "window_hours": 72, "round": "skipped",
    }
    fallback = dk.issue_view({dk.META_FALLBACK: "thin_day"})
    assert fallback is not None and (fallback["source"], fallback["fallback"], fallback["found"]) == ("fallback", "thin_day", None)
    assert dk.issue_view({"topic": "housing"}) is None
    # A ladder that is not one reads as no numbers, never as an error.
    spoiled = dk.issue_view({dk.META_RUN: "run-1", dk.META_LADDER: "[1, 2", dk.META_STATE: "ready"})
    assert spoiled is not None and (spoiled["found"], spoiled["k"], spoiled["need"]) == (None, None, 3)


def test_the_line_of_a_day_waiting_for_the_moderator_names_its_date() -> None:
    decision = dk.DayDecision(dk.KIND_NO_DRAFT, reason=dk.REASON_THIN)
    assert dk.detail_date(decision.detail("2026-10-13")) == "2026-10-13"
    assert dk.detail_date("discovery day waits for the moderator: soon, thin_day") is None
    assert dk.detail_date("topic plan is empty") is None and dk.detail_date(None) is None


# --- the price of «Собрать черновик дня» (R-D48) --------------------------------------------------------


def test_the_price_shown_before_the_click_bounds_what_the_top_up_spends(live: rt.World) -> None:
    world = live
    service = world.service
    world.at(rt.S)
    world.api.answer("sync", sync_answer(results(*mixed(16))))

    before = live_day_view(service, world.owner, TUESDAY)
    offer = before["top_up"]
    assert offer is not None and (offer["queries"], offer["payer"]) == (rn.TOP_UP_QUERIES, "owner")
    shown = rub_micros(offer["price_rub"])
    # At least the five quick queries at the day's rate of the Search API, 0.488 ₽ each.
    assert shown >= rn.TOP_UP_QUERIES * 488_000

    service.prepare_day_generation(owner_account_id=world.owner, now=MORNING)
    [run] = world.runs.runs_of(world.owner)
    spent, unconverted = to_rub(limits.run_spend(service.db, run.run_id), Decimal("90"))
    assert not unconverted and 0 < spent <= shown

    # The day has its pool now: «Собрать черновик дня» searches nothing more and names no price;
    # the stages tell of the top-up.
    after = live_day_view(service, world.owner, TUESDAY)
    assert after["top_up"] is None and after["state"] in (dk.DAY_POOL, dk.DAY_THIN)
    assert [stage["code"] for stage in after["stages"]] == ["claim", "search", "cutoff", "issue"]
    assert after["stages"][0]["status"] == rn.TRIGGER_TOP_UP
    assert after["stages"][1] == {"code": "search", "status": "top_up", "count": 5, "at_local": None}
    # Every moment also in the service's wall clock, as the desk shows it.
    assert after["stages"][0]["at_local"].startswith(TUESDAY)


def test_the_price_is_offered_for_todays_day_of_live_without_a_pool_alone(live: rt.World) -> None:
    world = live
    service = world.service
    world.at(rt.S)
    assert live_day_view(service, world.owner, TUESDAY)["top_up"] is not None
    # Another day: the button writes today's draft.
    assert live_day_view(service, world.owner, "2026-10-14")["top_up"] is None
    # Without the dollar rate the bound cannot be said; the payer still is.
    service.db.write_runtime_setting(BUDGET_FX_SETTING_KEY, "", "test")
    unknown = live_day_view(service, world.owner, TUESDAY)["top_up"]
    assert unknown == {"queries": rn.TOP_UP_QUERIES, "price_rub": None, "payer": "owner"}
    service.db.write_runtime_setting(BUDGET_FX_SETTING_KEY, "90", "test")
    # A topic the administrator set to the feeds alone is never searched (R-D20): no price.
    basis = service.briefs.query_basis(world.owner, rt.SLUG)
    assert basis is not None
    service.db.conn.execute(
        "UPDATE topic_briefs SET brief_json = ? WHERE account_id = ? AND topic_slug = ? AND version = ?",
        (json.dumps({**basis.brief, "channel_mix": "feeds"}), world.owner, rt.SLUG, basis.version),
    )
    service.db.conn.commit()
    assert live_day_view(service, world.owner, TUESDAY)["top_up"] is None
    # In the shadow nothing of the day is offered: «Собрать черновик дня» is the ordinary day's.
    modes.store_mode(service, world.owner, modes.MODE_SHADOW, by="test")
    assert live_day_view(service, world.owner, TUESDAY)["top_up"] is None


def test_the_bound_grows_with_the_rates_and_the_owners_k(live: rt.World) -> None:
    world = live
    service = world.service
    world.at(rt.S)
    basis = service.briefs.query_basis(world.owner, rt.SLUG)
    assert basis is not None
    base = top_up_price(service, world.owner, rt.SLUG, basis, TUESDAY, now=world.clock())
    assert base is not None and base % 10_000 == 0  # to the kopeck, up
    service.db.write_runtime_setting(BUDGET_FX_SETTING_KEY, "180", "test")
    dearer = top_up_price(service, world.owner, rt.SLUG, basis, TUESDAY, now=world.clock())
    assert dearer is not None and dearer > base


# --- the day limits, the release card ----------------------------------------------------------------


def test_the_day_limits_are_the_owners_in_the_shadow_too(live: rt.World) -> None:
    world = live
    service = world.service
    world.at(rt.S)
    modes.store_mode(service, world.owner, modes.MODE_SHADOW, by="test")
    limits.reserve(
        service.db, world.owner, [limits.Spend(limits.KIND_SEARCH, n=12), limits.Spend(limits.KIND_CATALOG_REBUILD, topic=rt.SLUG)],
        timezone=service.settings.timezone, now=world.clock(),
    )

    view = live_day_view(service, world.owner, TUESDAY)

    assert (view["mode"], view["state"], view["limits_day"]) == ("shadow", "none", TUESDAY)
    assert set(view["limits"]) == set(limits.DAILY_LIMITS) - {"catalog_rebuild", "catalog_add"}
    assert view["limits"]["search"] == {"used": 12, "cap": 150} and view["limits"]["search_sync"] == {"used": 0, "cap": 30}
    assert view["topic_limits"] == [
        {"name": "catalog_rebuild", "topic": rt.SLUG, "used": 1, "cap": 2, "topic_label": "Рынок жилья", "topic_label_en": "Housing"},
    ]
    # In `off` the day says nothing of v2 at all.
    modes.store_mode(service, world.owner, modes.MODE_OFF, by="test")
    assert live_day_view(service, world.owner, TUESDAY)["limits"] == {}


def test_the_release_card_carries_the_day_its_scheduler_line_names(settings: Settings) -> None:
    service = discovery_service(settings, discovery_live_enabled=True)
    modes.store_switch(service, True, by="test")
    owner = _moderator(service, "editor.card", live=True)
    run_id = _pool(service, owner, "housing", _entries(service))
    service.db.conn.execute(
        "UPDATE discovery_runs SET counters_json = ? WHERE run_id = ?",
        (json.dumps({"ladder": {"outcome": "thin", "found": 2, "k": 10, "need": 3}}), run_id),
    )
    service.db.conn.commit()
    service._pipeline_errors[owner] = dk.DayDecision(dk.KIND_NO_DRAFT, reason=dk.REASON_THIN).detail(DAY)
    serializers = Serializers(service.settings, service)

    status = serializers.load_pipeline_status("latest", owner)

    assert status["stages"][0]["code"] == STAGE_DISCOVERY_DAY and status["stages"][0]["status"] == "pending"
    day = status["discovery_day"]
    assert (day["date"], day["state"], day["run_id"], day["can_build_anyway"]) == (DAY, dk.DAY_THIN, run_id, True)
    assert [stage["code"] for stage in day["stages"]] == ["claim", "search", "cutoff", "issue"]
    # A day that has its draft, or an owner out of `live`, is not on the card.
    modes.store_mode(service, owner, modes.MODE_SHADOW, by="test")
    assert serializers.load_pipeline_status("latest", owner)["discovery_day"] is None
    other = add_moderator(service, "editor.other")
    assert serializers.load_pipeline_status("latest", other)["discovery_day"] is None


# --- «Расходы»: the lines of the search (COST-04) --------------------------------------------------------


def _paid(account: str, kind: str, provider: str, model: str, **counts: int) -> UsageRecord:
    with usage_account(account):
        return stamp_scope(UsageRecord(call_id=uuid.uuid4().hex, kind=kind, provider=provider, model=model, status=STATUS_OK, **counts))


def test_the_spend_of_the_search_comes_in_lines_of_its_steps(settings: Settings) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service)
    other = add_moderator(service, "editor.other")
    chat = service.settings.discovery_llm_model
    for record in (
        _paid(owner, "search_submit", "yandexsearch", "web-async", units=12),
        _paid(owner, "search_sync", "yandexsearch", "web-sync", units=5),
        _paid(owner, "wordstat", "yandexsearch", "wordstat-top", units=3),
        _paid(owner, "embedding", "yandexai", "text-embeddings-v2-doc", input_tokens=4000),
        _paid(owner, "candidate_grades", "deepseek", chat, input_tokens=4700, output_tokens=500),
        _paid(owner, "story_pairs", "deepseek", chat, input_tokens=3000, output_tokens=100),
        _paid(owner, "query_plan", "deepseek", chat, input_tokens=2000, output_tokens=900),
        # A call of the ordinary day is not a line of the search; another owner's is not this bill.
        _paid(owner, "post_summary", "deepseek", chat, input_tokens=9000, output_tokens=900),
        _paid(other, "search_submit", "yandexsearch", "web-async", units=40),
    ):
        service.db.insert_usage(record)
    now = utc_now_naive().replace(microsecond=0)
    spend_range = usage_reports.range_between(
        now - timedelta(days=2), now + timedelta(days=1), bucket="day", timezone=service.settings.timezone, now_utc=now
    )

    report = usage_reports.summary(
        service.db, spend_range, actor=None, timezone=service.settings.timezone, include_actors=False, account_id=owner
    )

    lines = report["by_discovery"]
    assert [line["line"] for line in lines] == ["search", "search_sync", "wordstat", "embedding", "grades", "topic"]
    by_line = {line["line"]: line for line in lines}
    assert (by_line["search"]["requests"], by_line["search_sync"]["requests"], by_line["wordstat"]["requests"]) == (12, 5, 3)
    assert by_line["grades"]["calls"] == 2 and by_line["grades"]["input_tokens"] == 7700
    assert by_line["embedding"]["input_tokens"] == 4000 and by_line["topic"]["calls"] == 1
    assert all(line["totals"] and not line["unpriced"] for line in lines)
    # The administrator's view of everybody's spend has the other owner's search too.
    everybody = usage_reports.summary(service.db, spend_range, actor=None, timezone=service.settings.timezone, include_actors=False)
    assert {line["line"]: line["requests"] for line in everybody["by_discovery"]}["search"] == 52
