"""The moderator's actions over a day of `live` (step DS-3.7): regeneration, «Собрать черновик дня», «Искать заново», «Собрать всё равно».

`docs/discovery/stage2/plan.md` §2.6, §3 (step 3.7), §5; ADR-D01 item 8;
decisions R-D13, R-D21; clarification U-3; COST-02, COST-08 of `02-product.md`;
`12-topic-intake-ux.md` Д3; change `discovery-selection-v1`;
`app/discovery/desk.py`, `DayRuns.search_again` and `DayRuns.top_up`. What
step 3.7 is held to:

- a draft of a pool regenerates from the same pool, its owner checked, with no
  new search; in the shadow and in `off` -- as v1, nothing of v2 paid for; a
  pool gone -- the owner's fallback (U-3); another owner's pool is never read;
- «Собрать черновик дня» without a pool tops up at most five synchronous
  queries before the generation's lock -- the network under no lock -- and
  writes the draft from the pool they make; with a pool, no search at all; a
  thin day, a run going, no pool under `thin_day` -- refused with the reason;
- «Искать заново» is a later attempt of the day's run the job sends, the tick
  waits for; «Собрать всё равно» writes the thin issue as it is; each in the
  day's limits (R-D21), each refused on another owner's run with 404.

Nothing reaches a network (`tests/conftest.py`): the Search API, DeepSeek and
AI Studio are the fakes of the run's tests; every site and name is invented.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, time, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.discovery import desk as dk
from app.discovery import limits, modes
from app.discovery import ranking as rk
from app.discovery import runs as rn
from app.moderation_api import build_app
from app.owner_settings import AccountSettingsStore
from app.service import AINewsService
from tests._topic_policy import discovery_service, ledger_rows
from tests.discovery import test_runs as rt
from tests.discovery.test_scoring import day, mixed, results
from tests.discovery.test_search_client import sync_answer
from tests.discovery.test_thin_day import judge, stories
from tests.discovery.test_tick_seam import (
    DAY,
    PLAN,
    _admin,
    _admin_day_done,
    _at,
    _drafts,
    _entries,
    _moderator,
    _news_counts,
    _pool,
    _raw_items,
    _run,
    _service,
    _topic,
)

ZONE = ZoneInfo("Europe/Moscow")
TUESDAY = "2026-10-13"
# 05:00 in Moscow, Tuesday: `S` of the run world's day (`tests/discovery/test_runs.py`).
MORNING = datetime(2026, 10, 13, 5, 0, tzinfo=ZONE)
V2_PROVIDERS = ("yandexsearch", "yandexai")


def _row(service: AINewsService, draft_id: str) -> dict[str, Any]:
    row = service.db.conn.execute(
        "SELECT state, metadata_json, source_links_json FROM post_drafts WHERE draft_id = ?", (draft_id,)
    ).fetchone()
    return {
        "state": row["state"],
        "metadata": json.loads(row["metadata_json"] or "{}"),
        "urls": [str(link["url"]) for link in json.loads(row["source_links_json"] or "[]")],
    }


def _spy_search(service: AINewsService, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every request of v2's search the code makes from here on."""

    asked: list[str] = []
    for name in ("search_sync", "submit_deferred"):
        original = getattr(service.search_client, name)

        def spy(*args: Any, _name: str = name, _original: Any = original, **kwargs: Any) -> Any:
            asked.append(_name)
            return _original(*args, **kwargs)

        monkeypatch.setattr(service.search_client, name, spy)
    return asked


def _paid_v2(service: AINewsService) -> list[dict[str, Any]]:
    return [row for row in ledger_rows(service) if row["provider"] in V2_PROVIDERS]


def _pool_draft(service: AINewsService, owner: str) -> tuple[str, str, set[str]]:
    """A draft the tick wrote from the owner's pool: its id, its run and the pool's addresses."""

    entries = _entries(service)
    run_id = _pool(service, owner, _topic(service, owner), entries)
    service.run_scheduler_tick(now=_at(6, 30))
    [draft] = [found for found in _drafts(service, owner) if found["metadata"].get(dk.META_RUN) == run_id]
    return str(draft["draft_id"]), run_id, {entry.url for entry in entries}


def _corpus(service: AINewsService) -> set[str]:
    """The day's shared corpus of v1, which a regeneration of v1 reads: another desk's day stored it."""

    other = _moderator(service, "editor.corpus", daily=False)
    items = _raw_items("corpus")
    service.ingest_and_prepare(items, scheduled_post_date=DAY, owner_account_id=other)
    return {item.url for item in items}


# --- a regeneration ------------------------------------------------------------------------------


def test_a_draft_of_a_pool_regenerates_from_the_same_pool_with_no_search(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service(settings)
    admin = _admin(service)
    draft_id, run_id, pool = _pool_draft(service, admin)
    asked = _spy_search(service, monkeypatch)
    runs = service.db.conn.execute("SELECT COUNT(*) FROM discovery_runs").fetchone()[0]
    before = _news_counts(service)

    result = service.moderate_with_result(draft_id, "regen-pool", "regenerate", "moderator:admin")

    new = _row(service, str(result["effective_draft_id"]))
    assert new["metadata"][dk.META_RUN] == run_id and new["metadata"]["regenerated_from"] == draft_id
    assert new["urls"] and set(new["urls"]) <= pool
    assert _row(service, draft_id)["state"] == "superseded"
    # No new search, no new run, nothing in the shared corpus (COST-02, I-D1).
    assert asked == [] and _paid_v2(service) == []
    assert service.db.conn.execute("SELECT COUNT(*) FROM discovery_runs").fetchone()[0] == runs
    assert _news_counts(service) == before


@pytest.mark.parametrize("mode", [modes.MODE_SHADOW, modes.MODE_OFF])
def test_in_the_shadow_or_off_a_draft_of_a_pool_regenerates_as_v1(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """I-D5: nothing of v2 is written while the owner's mode is not `live` -- the regeneration is v1's, unpaid by v2."""

    service = _service(settings)
    admin = _admin(service)
    draft_id, _run_id, pool = _pool_draft(service, admin)
    corpus = _corpus(service)
    modes.store_mode(service, admin, mode, by="test")
    asked = _spy_search(service, monkeypatch)

    result = service.moderate_with_result(draft_id, f"regen-{mode}", "regenerate", "moderator:admin")

    new = _row(service, str(result["effective_draft_id"]))
    assert dk.META_RUN not in new["metadata"]
    assert new["urls"] and set(new["urls"]) <= corpus and not set(new["urls"]) & pool
    assert asked == [] and _paid_v2(service) == []


def test_a_pool_gone_regenerates_by_the_owners_fallback(settings: Settings) -> None:
    """U-3: the pool expired or its file was lost -- `thin_day` refuses, `v1` regenerates as v1."""

    service = _service(settings, discovery_live_enabled=True)
    _admin_day_done(service)
    editor = _moderator(service, "editor.gone", live=True)
    entries = _entries(service)
    run_id = _pool(service, editor, _topic(service, editor), entries)
    service.run_scheduler_tick(now=_at(6, 30))
    [draft] = _drafts(service, editor)
    store = service.discovery_store
    assert store is not None
    store.drop_candidates(run_id, [entry.candidate_id for entry in entries])

    with pytest.raises(ValueError, match=dk.POOL_GONE_DETAIL):
        service.moderate_with_result(draft["draft_id"], "regen-gone", "regenerate", "moderator:editor.gone")

    _corpus(service)
    AccountSettingsStore(service.db, editor).write("discovery_profile", json.dumps({"fallback": "v1"}), "test")
    result = service.moderate_with_result(draft["draft_id"], "regen-gone-v1", "regenerate", "moderator:editor.gone")

    # The regeneration of v1: the day's shared corpus, never the pool.
    new = _row(service, str(result["effective_draft_id"]))
    assert dk.META_RUN not in new["metadata"]
    assert new["urls"] and not set(new["urls"]) & {entry.url for entry in entries}


def test_a_draft_naming_another_owners_run_never_reads_that_pool(settings: Settings) -> None:
    """I-D1: a run of another owner is no pool of this draft -- whatever its metadata says."""

    service = _service(settings, discovery_live_enabled=True)
    admin = _admin(service)
    _draft_id, admin_run, _pool_urls = _pool_draft(service, admin)
    editor = _moderator(service, "editor.forged", live=True, daily=False)
    forged = service.ingest_and_prepare(_raw_items("forged"), scheduled_post_date=DAY, owner_account_id=editor)
    service.db.conn.execute(
        "UPDATE post_drafts SET metadata_json = ? WHERE draft_id = ?",
        (json.dumps({**forged.metadata, dk.META_RUN: admin_run}), forged.draft_id),
    )
    service.db.conn.commit()

    with pytest.raises(ValueError, match=dk.POOL_GONE_DETAIL):
        service.moderate_with_result(forged.draft_id, "regen-forged", "regenerate", "moderator:editor.forged")


# --- «Собрать черновик дня» ----------------------------------------------------------------------


@pytest.fixture()
def live_world(settings: Settings) -> rt.World:
    """The run world of `tests/discovery/test_runs.py` with its owner in `live`, which pays for its day."""

    world = rt._world(settings, discovery_live_enabled=True)
    modes.store_mode(world.service, world.owner, modes.MODE_LIVE, by="test")
    return world


def test_generate_now_without_a_pool_tops_up_five_queries_before_the_lock_and_writes_from_them(live_world: rt.World) -> None:
    """R-D13: at most five synchronous queries, none under a lock of the service, then the draft from the pool they make."""

    world = live_world
    service = world.service
    world.at(rt.S)
    docs = mixed(16)
    world.api.answer("sync", sync_answer(results(*docs)))

    topped = service.prepare_day_generation(owner_account_id=world.owner, now=MORNING)
    result = service.generate_daily_draft_now(now=MORNING, owner_account_id=world.owner)

    sync = world.api.sent("sync")
    assert len(sync) == rn.TOP_UP_QUERIES and world.api.sent("async") == []
    # The synchronous search and the grades of its ranking hold no lock of the service (I-D2).
    assert all(call.locks == (False, False, False) for call in sync)
    assert world.grader.grades() and all(asked.locks == (False, False, False) for asked in world.grader.asked)
    [run] = world.runs.runs_of(world.owner)
    assert (run.trigger, run.attempt, run.mode, run.payer) == (rn.TRIGGER_TOP_UP, 1, modes.MODE_LIVE, world.owner)
    assert topped == run.state and run.state in ("ready", "partial")
    draft = _row(service, result["draft_id"])
    assert draft["metadata"][dk.META_RUN] == run.run_id
    assert draft["urls"] and set(draft["urls"]) <= {doc["url"] for doc in docs}
    # Billed to the owner in `live`, every request of the day's synchronous thirty.
    searches = [row for row in ledger_rows(service) if row["kind"] == "search_sync"]
    assert len(searches) == rn.TOP_UP_QUERIES and {row["account_id"] for row in searches} == {world.owner}
    assert limits.used_today(service.db, world.owner, timezone=service.settings.timezone, now=world.clock())["search_sync"] == 5
    assert _news_counts(service) == (0, 0)


def test_a_topic_set_to_the_feeds_alone_gets_no_quick_search(live_world: rt.World) -> None:
    """R-D20: an explicit `feeds` -- the client's choice -- is never searched, not even by «Собрать черновик дня»."""

    world = live_world
    service = world.service
    basis = service.briefs.query_basis(world.owner, rt.SLUG)
    assert basis is not None
    service.db.conn.execute(
        "UPDATE topic_briefs SET brief_json = ? WHERE account_id = ? AND topic_slug = ? AND version = ?",
        (json.dumps({**basis.brief, "channel_mix": "feeds"}), world.owner, rt.SLUG, basis.version),
    )
    service.db.conn.commit()
    world.at(rt.S)

    assert service.prepare_day_generation(owner_account_id=world.owner, now=MORNING) == "feeds_only"
    with pytest.raises(ValueError, match=dk.NO_POOL_DETAIL):
        service.generate_daily_draft_now(now=MORNING, owner_account_id=world.owner)
    assert world.api.sent() == [] and world.runs.runs_of(world.owner) == []


def test_a_defect_of_the_quick_search_leaves_the_day_to_what_it_has(live_world: rt.World, monkeypatch: pytest.MonkeyPatch) -> None:
    world = live_world
    service = world.service
    world.at(rt.S)

    def broken(*args: Any, **kwargs: Any) -> None:
        raise KeyError("a defect")

    monkeypatch.setattr(world.runs, "top_up", broken)

    assert service.prepare_day_generation(owner_account_id=world.owner, now=MORNING) == "top_up_failed"
    with pytest.raises(ValueError, match=dk.NO_POOL_DETAIL):
        service.generate_daily_draft_now(now=MORNING, owner_account_id=world.owner)


def test_generate_now_with_a_pool_searches_nothing(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service(settings)
    admin = _admin(service)
    entries = _entries(service)
    run_id = _pool(service, admin, _topic(service, admin), entries)
    asked = _spy_search(service, monkeypatch)

    assert service.prepare_day_generation(now=_at(5, 0)) == "pool"
    result = service.generate_daily_draft_now(now=_at(5, 0))

    draft = _row(service, result["draft_id"])
    assert draft["metadata"][dk.META_RUN] == run_id and set(draft["urls"]) <= {entry.url for entry in entries}
    assert asked == [] and _paid_v2(service) == []


def test_generate_now_refuses_a_thin_day_and_a_run_still_going(settings: Settings) -> None:
    service = _service(settings)
    admin = _admin(service)
    topic = _topic(service, admin)
    run_id = _pool(service, admin, topic, _entries(service))
    service.db.conn.execute(
        "UPDATE discovery_runs SET counters_json = ? WHERE run_id = ?",
        (json.dumps({"ladder": {"outcome": "thin", "found": 2, "k": 10, "need": 3}}), run_id),
    )
    service.db.conn.commit()

    service.prepare_day_generation(now=_at(5, 0))
    with pytest.raises(ValueError, match=dk.THIN_DAY_DETAIL):
        service.generate_daily_draft_now(now=_at(5, 0))

    going = _run(service, admin, "other-topic")
    service.db.conn.execute("UPDATE discovery_runs SET topic_slug = ?, attempt = 2 WHERE run_id = ?", (topic, going))
    service.db.conn.commit()
    assert service.prepare_day_generation(now=_at(5, 0)) == "run_going"
    with pytest.raises(ValueError, match=dk.RUN_GOING_DETAIL):
        service.generate_daily_draft_now(now=_at(5, 0))
    assert _drafts(service, admin) == []


def test_generate_now_without_a_pool_or_a_brief_takes_the_owners_fallback(settings: Settings) -> None:
    """No brief in force -- no top-up: the niche of AI writes v1 and says why; another niche is refused."""

    service = _service(settings, discovery_live_enabled=True)
    admin = _admin(service)
    editor = _moderator(service, "editor.nobrief", live=True)

    assert service.prepare_day_generation(now=_at(5, 0)) == "no_brief"
    result = service.generate_daily_draft_now(now=_at(5, 0))
    assert _row(service, result["draft_id"])["metadata"][dk.META_FALLBACK] == dk.REASON_NO_RUN
    assert _drafts(service, admin)

    with pytest.raises(ValueError, match=dk.NO_POOL_DETAIL):
        service.generate_daily_draft_now(now=_at(5, 0), owner_account_id=editor)
    assert _drafts(service, editor) == []


@pytest.mark.parametrize("mode", [modes.MODE_SHADOW, modes.MODE_OFF])
def test_generate_now_in_the_shadow_or_off_is_v1_with_nothing_of_v2(live_world: rt.World, mode: str) -> None:
    world = live_world
    service = world.service
    modes.store_mode(service, world.owner, mode, by="test")
    world.at(rt.S)

    assert service.prepare_day_generation(owner_account_id=world.owner, now=MORNING) is None
    result = service.generate_daily_draft_now(now=MORNING, owner_account_id=world.owner)

    assert world.api.sent() == [] and world.runs.runs_of(world.owner) == []
    assert _paid_v2(service) == []
    assert not [key for key in _row(service, result["draft_id"])["metadata"] if key.startswith("discovery")]


# --- «Искать заново» and «Собрать всё равно» on a thin day -------------------------------------------


def _thin_day(world: rt.World) -> rn.DayRun:
    """The owner's day of `live`, run to its cutoff: two suitable stories, a thin day."""

    world.grader.judge = judge
    rk.store_profile(world.service.db, world.owner, {"sources": 5}, by="test")
    day(world, stories(2))
    run = world.run()
    assert run.thin_day and run.mode == modes.MODE_LIVE
    return run


def test_search_again_claims_a_later_attempt_the_job_sends_and_the_tick_waits_for(live_world: rt.World) -> None:
    world = live_world
    service = world.service
    first = _thin_day(world)
    now = world.clock()

    claimed = service.search_day_again(first.run_id, owner_account_id=world.owner)

    assert (claimed.attempt, claimed.trigger, claimed.state, claimed.payer) == (2, rn.TRIGGER_SEARCH_AGAIN, "collecting", world.owner)
    assert (claimed.submit_at, claimed.cutoff_at, claimed.generate_at) == (now, now + timedelta(minutes=50), now + timedelta(minutes=60))
    # The day's `site:` went with the first attempt (`99` C4).
    assert claimed.batch("site") == "none" and rn.CODE_SITE_DONE in claimed.codes()
    sent = len(world.api.sent("async"))
    world.turn()
    assert len(world.api.sent("async")) > sent
    # The tick waits for the second attempt's own window, not for the day's `G`.
    local = (now + timedelta(minutes=5)).replace(tzinfo=ZoneInfo("UTC")).astimezone(ZONE)
    decision = service.discovery_desk.tick_decision(world.owner, TUESDAY, rt.SLUG, local, time(6, 0))
    assert decision is not None and decision.kind == dk.KIND_WAIT and decision.run.run_id == claimed.run_id


def test_search_again_is_refused_while_a_run_goes_past_its_limit_and_out_of_live(live_world: rt.World) -> None:
    world = live_world
    service = world.service
    first = _thin_day(world)
    limits.store_limits(service.db, {"search_again": 1}, by="test")

    claimed = service.search_day_again(first.run_id, owner_account_id=world.owner)
    with pytest.raises(ValueError, match=dk.RUN_GOING_DETAIL):
        service.search_day_again(first.run_id, owner_account_id=world.owner)
    service.db.conn.execute("UPDATE discovery_runs SET state = 'failed' WHERE run_id = ?", (claimed.run_id,))
    service.db.conn.commit()
    with pytest.raises(ValueError, match="search limit reached"):
        service.search_day_again(first.run_id, owner_account_id=world.owner)
    modes.store_mode(service, world.owner, modes.MODE_SHADOW, by="test")
    with pytest.raises(ValueError, match=dk.NOT_LIVE_DETAIL):
        service.search_day_again(first.run_id, owner_account_id=world.owner)
    with pytest.raises(ValueError, match=dk.RUN_NOT_FOUND_DETAIL):
        service.search_day_again(first.run_id, owner_account_id=world.admin)


def test_build_anyway_writes_the_thin_issue_as_it_is_once_a_day(live_world: rt.World) -> None:
    world = live_world
    service = world.service
    run = _thin_day(world)
    pooled = service.discovery_desk.pool_of(run)
    assert pooled is not None
    issue = {entry.url for entry in pooled.issue}

    result = service.build_day_anyway(run.run_id, owner_account_id=world.owner, actor="moderator:editor.runs")

    draft = _row(service, result["draft_id"])
    assert draft["metadata"][dk.META_BUILT_ANYWAY] == "true" and draft["metadata"][dk.META_RUN] == run.run_id
    assert set(draft["urls"]) == issue and len(issue) == 2
    with pytest.raises(ValueError, match="search limit reached"):
        service.build_day_anyway(run.run_id, owner_account_id=world.owner, actor="moderator:editor.runs")
    with pytest.raises(ValueError, match=dk.RUN_NOT_FOUND_DETAIL):
        service.build_day_anyway(run.run_id, owner_account_id=world.admin, actor="moderator:admin")


def test_build_anyway_never_writes_a_post_without_a_source(settings: Settings) -> None:
    """`02` §3.3: an issue without one source -- refused, the day's unit kept."""

    service = _service(settings)
    admin = _admin(service)
    entries = [replace(entry, features={"pool": "story"}) for entry in _entries(service)]
    run_id = _pool(service, admin, _topic(service, admin), entries)

    with pytest.raises(ValueError, match=dk.ISSUE_EMPTY_DETAIL):
        service.build_day_anyway(run_id, owner_account_id=admin, actor="moderator:admin")
    assert limits.used_today(service.db, admin, timezone=service.settings.timezone).get("build_anyway", 0) == 0


# --- the review against the leads ----------------------------------------------------------------


def test_another_review_of_a_draft_of_a_pool_reads_its_leads_again(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service(settings)
    admin = _admin(service)
    draft_id, _run_id, pool = _pool_draft(service, admin)
    seen: list[dict[str, Any]] = []

    def review(*args: Any, **kwargs: Any) -> dict[str, Any]:
        seen.append(kwargs)
        return {}

    monkeypatch.setattr(service.drafts, "review_draft_again", review)

    service.review_draft_again(draft_id, "review-leads", "moderator:admin", 1)

    leads = seen[0]["source_leads"]
    assert set(leads) <= pool and len(leads) == 4
    assert all(len(lead) >= 600 for lead in leads.values())
    lines = ContentGenerator.source_digest_from_links(
        [{"title": "Застройщик", "url": next(iter(leads)), "language": "ru"}], leads=leads, limit=1200
    )
    assert lines[0].startswith("[ru] Застройщик. Кратко: ") and len(lines[0]) > 600
    # A draft of v1 is reviewed as it always was: headlines alone.
    modes.store_mode(service, admin, modes.MODE_OFF, by="test")
    service.review_draft_again(draft_id, "review-v1", "moderator:admin", 1)
    assert "source_leads" not in seen[1]


# --- on the wire ---------------------------------------------------------------------------------

PASSWORD = "live-actions-pass-01"


@pytest.fixture()
def desk(settings: Settings, sign_in) -> SimpleNamespace:
    service = discovery_service(settings, discovery_live_enabled=True)
    modes.store_switch(service, True, by="test")
    accounts = {}
    for login in ("editor.one", "editor.two"):
        account_id = new_account_id()
        service.db.insert_account(
            account_id=account_id, login=login, role=ROLE_MODERATOR, password_hash=hash_password(PASSWORD),
            email=f"{login}@ainewsdesk.ru",
        )
        service.editorial_for(account_id).update_topic_plan(PLAN, actor="test")
        modes.store_mode(service, account_id, modes.MODE_LIVE, by="test")
        accounts[login] = account_id
    app = build_app(settings=service.settings, service=service)

    def client(login: str) -> TestClient:
        made = TestClient(app, raise_server_exceptions=False)
        sign_in(made, login, PASSWORD)
        return made

    return SimpleNamespace(
        service=service, one_id=accounts["editor.one"], two_id=accounts["editor.two"],
        one=client("editor.one"), two=client("editor.two"),
    )


def _thin_pool(service: AINewsService, owner: str) -> str:
    run_id = _pool(service, owner, "housing", _entries(service))
    service.db.conn.execute(
        "UPDATE discovery_runs SET counters_json = ? WHERE run_id = ?",
        (json.dumps({"ladder": {"outcome": "thin", "found": 2, "k": 10, "need": 3}}), run_id),
    )
    service.db.conn.commit()
    return run_id


def test_the_desk_reads_a_thin_day_and_builds_it_anyway(desk: SimpleNamespace) -> None:
    run_id = _thin_pool(desk.service, desk.one_id)

    view = desk.one.get("/api/moderation/discovery/day", params={"date": DAY})

    assert view.status_code == 200, view.text
    body = view.json()
    assert (body["mode"], body["state"], body["reason"], body["run_id"]) == ("live", "thin", "thin_day", run_id)
    assert (body["found"], body["need"], body["topic"], body["topic_label"], body["has_draft"]) == (2, 3, "housing", "Рынок жилья", False)
    assert body["can_build_anyway"] is True and body["limits"]["build_anyway"] == {"used": 0, "cap": 1}
    built = desk.one.post(f"/api/moderation/discovery/runs/{run_id}/build-anyway")
    assert built.status_code == 200, built.text
    assert _row(desk.service, built.json()["draft_id"])["metadata"][dk.META_BUILT_ANYWAY] == "true"
    again = desk.one.post(f"/api/moderation/discovery/runs/{run_id}/build-anyway")
    assert (again.status_code, again.json()["code"]) == (409, "search_limit_reached")


def test_another_owners_run_and_day_do_not_exist_for_the_asker(desk: SimpleNamespace) -> None:
    run_id = _thin_pool(desk.service, desk.one_id)

    for action in ("build-anyway", "search-again"):
        refused = desk.two.post(f"/api/moderation/discovery/runs/{run_id}/{action}")
        assert (refused.status_code, refused.json()["code"]) == (404, "not_found"), action
    foreign = desk.two.get("/api/moderation/discovery/day", params={"date": DAY, "owner": desk.one_id})
    assert foreign.status_code == 404
    assert desk.two.get("/api/moderation/discovery/day", params={"date": DAY}).json()["state"] == "none"
    assert _drafts(desk.service, desk.one_id) == []


def test_out_of_live_the_buttons_refuse_and_the_day_says_nothing(desk: SimpleNamespace) -> None:
    run_id = _thin_pool(desk.service, desk.one_id)
    modes.store_mode(desk.service, desk.one_id, modes.MODE_SHADOW, by="test")

    view = desk.one.get("/api/moderation/discovery/day", params={"date": DAY}).json()
    refused = desk.one.post(f"/api/moderation/discovery/runs/{run_id}/build-anyway")

    assert (view["mode"], view["state"]) == ("shadow", "none")
    assert (refused.status_code, refused.json()["code"]) == (409, "discovery_not_live")


def test_the_routes_of_the_day_answer_disabled_while_v2_is_off(settings: Settings, sign_in) -> None:
    service = AINewsService(settings=settings, db=Database(settings.sqlite_path), generator=ContentGenerator(settings=settings))
    app = build_app(settings=settings, service=service)
    client = TestClient(app, raise_server_exceptions=False)
    sign_in(client, settings.moderator_login, settings.moderator_password)

    assert client.get("/api/moderation/discovery/day", params={"date": DAY}).json()["code"] == "discovery_disabled"
    assert client.post("/api/moderation/discovery/runs/x/search-again").json()["code"] == "discovery_disabled"


def test_a_top_up_its_request_left_behind_is_cut_by_the_job(live_world: rt.World) -> None:
    """A top-up whose request stopped half-way: the job leaves it alone until its cutoff, then cuts it."""

    world = live_world
    service = world.service
    world.at(rt.S)
    basis = service.briefs.query_basis(world.owner, rt.SLUG)
    assert basis is not None
    store = service.discovery_store
    assert store is not None
    day_moments = rn.DayMoments(datetime(2026, 10, 13).date(), world.clock(), world.clock(), world.clock(),
                                world.clock() + rn.TOP_UP_CUTOFF, world.clock() + rn.TOP_UP_CUTOFF)
    left = world.runs._claim_manual(
        world.owner, rt.SLUG, basis, day_moments, world.clock(), trigger=rn.TRIGGER_TOP_UP,
        params={"channel_mix": "both", "feeds": False}, batches={"search": "none", "site": "none"}, notes=[rn.CODE_TOP_UP],
    )
    assert left is not None
    world.runs._held.clear()  # its process is gone

    world.turn()
    assert world.runs.run(left.run_id).state == "collecting" and world.api.sent() == []
    world.at(world.clock() + rn.TOP_UP_CUTOFF + timedelta(minutes=6))
    world.turn()
    assert world.runs.run(left.run_id).state in ("ready", "partial", "failed")
