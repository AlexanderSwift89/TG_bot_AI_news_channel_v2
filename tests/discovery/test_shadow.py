"""The shadow's blind comparison of a day (step DS-3.8b; change `discovery-modes-v1`).

`docs/discovery/stage2/plan.md` §2.5 (I-D1, I-D5, I-D7), §3 (3.8b, gate G-S3);
decisions R-D17, R-D18 and R-D48. What holds:

- **built once a day is decided** -- the day's run of the shadow ended with a
  pool and v1 wrote the day's draft -- from the issue of the pool and the
  draft's sources; a failed day is a row without lists (a loss of G-S3), a day
  without a draft waits, then its list of v2 is marked alone;
- **blind**: the side of v1 is drawn at random and written; until the owner
  rates the day nothing the desk reads names a list -- no origin, no excerpt,
  no price, no run or draft -- and the rows are written in the order shown;
- **marked, then rated**: both lists are marked (2, 1, 0), a source in both
  lists once; the rating needs every mark and two lists, is given once, and
  fixes the marks; with it come the names and the run's price (R-D48);
- **another owner's is `404`** (I-D1); the administrator reads and rates a
  service account's through `?owner=` and reads gate G-S3 with the comparisons,
  the sides of an unrated one hidden from them too;
- **read only** (I-D5): no draft, publication or surface is written or touched.

Synthetic rows only: the pool as a run commits it, a draft as v1 stores one;
nothing reaches a network (`tests/conftest.py`).
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.config import Settings
from app.discovery import modes
from app.discovery import runs as rn
from app.discovery import shadow as sh
from app.discovery.job import DiscoveryJob
from app.discovery.journal import CHANNEL_SEARCH
from app.discovery.store import PoolEntry, commit_pool
from app.moderation_api import build_app
from tests._topic_policy import discovery_service

PASSWORD = "shadow-routes-pass-01"
DAY = "2026-10-19"  # a Monday
SLUG = "housing"
BASE = "/api/moderation/discovery/shadow"
# The day's draft window `G` in UTC (06:00 in Moscow), and a moment past the wait for a draft.
WINDOW = "2026-10-19T03:00:00"
AFTER_WAIT = datetime(2026, 10, 19, 6, 30)
BEFORE_WAIT = datetime(2026, 10, 19, 4, 0)


class _Sides:
    """An `rng` whose draws of a side are given in advance."""

    def __init__(self, *sides: str) -> None:
        self._sides = list(sides)

    def choice(self, options):
        side = self._sides.pop(0)
        assert side in options
        return side


class _Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now
        self.ticks = 0.0

    def __call__(self) -> datetime:
        return self.now

    def monotonic(self) -> float:
        return self.ticks


def _client(app, sign_in, login: str, password: str) -> TestClient:
    client = TestClient(app, raise_server_exceptions=False)
    sign_in(client, login, password)
    return client


@pytest.fixture()
def world(settings: Settings, sign_in) -> SimpleNamespace:
    service = discovery_service(settings)
    modes.store_switch(service, True, by="test")
    accounts = {}
    for login in ("editor.one", "editor.two"):
        account_id = new_account_id()
        service.db.insert_account(
            account_id=account_id, login=login, role=ROLE_MODERATOR, password_hash=hash_password(PASSWORD),
            email=f"{login}@ainewsdesk.ru",
        )
        modes.store_mode(service, account_id, modes.MODE_SHADOW, by="test")
        accounts[login] = account_id
    app = build_app(settings=service.settings, service=service)
    return SimpleNamespace(
        service=service,
        app=app,
        one_id=accounts["editor.one"],
        two_id=accounts["editor.two"],
        one=_client(app, sign_in, "editor.one", PASSWORD),
        two=_client(app, sign_in, "editor.two", PASSWORD),
        admin=_client(app, sign_in, service.settings.moderator_login, service.settings.moderator_password),
        token={"X-Moderator-Token": service.settings.moderator_token},
    )


# --- the day, as a run and v1 leave it ---------------------------------------------------------------


def _entry(number: int, *, pool: str | None = None, slot: int | None = None, lead: str | None = None, host: str | None = None) -> PoolEntry:
    site = host or f"omega-{number}.example.test"
    url = f"https://{site}/news/{number}"
    features: dict[str, Any] = {}
    if pool is not None:
        features["pool"] = pool
    if slot is not None:
        features["slot"] = slot
    return PoolEntry(
        candidate_id=rn.candidate_id(url), url=url, host=site, channel=CHANNEL_SEARCH,
        title=f"Подбор: новость номер {number}", lead=lead or f"Начало текста новости номер {number}. Вторая фраза.",
        language="ru", published_at="2026-10-19T01:00:00", rank=number, text_status="text", features=features,
    )


def _run(
    service, owner: str, *, day: str = DAY, state: str = "collecting", k: int | None = None, reason: str | None = None,
    mode: str = modes.MODE_SHADOW,
) -> str:
    run_id = str(uuid.uuid4())
    params = {"selection": {"k": k, "ru_share_percent": 100, "window_hours": 48, "grade_count": 20}} if k else {}
    with service.db.lock:
        attempt = service.db.conn.execute(
            "SELECT COUNT(*) FROM discovery_runs WHERE account_id = ? AND post_date = ?", (owner, day)
        ).fetchone()[0] + 1
        service.db.conn.execute(
            "INSERT INTO discovery_runs(run_id, account_id, payer_account_id, mode, post_date, topic_slug, brief_version, "
            "policy_version, attempt, state, submit_at, cutoff_at, generate_at, claimed_at, params_json, counters_json, "
            "trace_json, reason, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, 1, 1, ?, ?, ?, ?, ?, ?, ?, '{}', '[]', ?, ?, ?)",
            (
                run_id, owner, str(service.admin_account_id), mode, day, SLUG, attempt, state,
                f"{day}T02:00:00", f"{day}T02:50:00", f"{day}T03:00:00", f"{day}T00:05:00", json.dumps(params), reason,
                f"{day}T00:05:00", f"{day}T00:05:00",
            ),
        )
        service.db.conn.commit()
    return run_id


def _pool(service, owner: str, entries: list[PoolEntry], *, day: str = DAY, state: str = "ready", k: int | None = None) -> str:
    run_id = _run(service, owner, day=day, k=k)
    commit_pool(service.db, service.discovery_store, run_id=run_id, account_id=owner, entries=entries, state=state, now=datetime(2026, 10, 19, 2, 50))
    return run_id


def _draft(service, owner: str, urls: list[str], *, day: str = DAY, parent: str | None = None, created: str = "2026-10-19T03:05:00") -> str:
    draft_id = f"draft-{uuid.uuid4().hex[:10]}"
    links = [{"title": f"Черновик: новость {index}", "url": url, "language": "ru"} for index, url in enumerate(urls, start=1)]
    with service.db.lock:
        service.db.conn.execute(
            "INSERT INTO post_drafts(draft_id, state, body_ru, source_links_json, created_at, moderation_deadline_at, "
            "metadata_json, scheduled_post_date, owner_account_id, parent_draft_id) "
            "VALUES(?, 'awaiting_moderation', 'Текст поста', ?, ?, ?, '{}', ?, ?, ?)",
            (draft_id, json.dumps(links, ensure_ascii=False), created, created, day, owner, parent),
        )
        service.db.conn.commit()
    return draft_id


def _draft_urls(count: int, prefix: str = "alpha") -> list[str]:
    return [f"https://{prefix}-{number}.example.test/news/{number}" for number in range(1, count + 1)]


def _day(world: SimpleNamespace, owner: str, *, side: str = sh.SIDE_A, issue: int = 3, draft: int = 3) -> sh.Comparison:
    """A decided day of the owner's shadow: a ranked pool with its issue, the draft of v1, built with `side`."""

    entries = [_entry(number, pool="issue", slot=number) for number in range(1, issue + 1)]
    entries += [_entry(number, pool="reserve") for number in range(issue + 1, issue + 4)]
    _pool(world.service, owner, entries, k=issue)
    _draft(world.service, owner, _draft_urls(draft))
    desk = sh.ShadowDesk(world.service, rng=_Sides(side), clock=lambda: AFTER_WAIT)
    assert desk.build_day(owner, DAY) == sh.BUILT
    return desk.comparison(owner, desk._comparison_row(owner=owner, post_date=DAY).id)


def _comparison_id(world: SimpleNamespace, owner: str) -> int:
    return int(world.service.db.conn.execute(
        "SELECT id FROM discovery_shadow_comparisons WHERE account_id = ? AND post_date = ?", (owner, DAY)
    ).fetchone()[0])


def _code(response) -> tuple[int, str | None]:
    try:
        return response.status_code, response.json().get("code")
    except ValueError:
        return response.status_code, None


def _mark_all(client: TestClient, view: dict[str, Any], label: int = 1, *, owner: str | None = None) -> dict[str, Any]:
    comparison = view["comparison"]
    params = {"owner": owner} if owner else None
    for entry in comparison["lists"]:
        for source in entry["sources"]:
            response = client.put(f"{BASE}/{comparison['id']}/sources/{source['id']}", json={"label": label}, params=params)
            assert response.status_code == 200, response.text
            view = response.json()
    return view


# --- built once the day is decided ------------------------------------------------------------------


@pytest.mark.parametrize("side", [sh.SIDE_A, sh.SIDE_B])
def test_a_decided_day_is_compared_with_the_side_drawn_and_written_in_the_order_shown(world, side: str) -> None:
    comparison = _day(world, world.one_id, side=side)

    assert comparison.v1_side == side and comparison.k == 3 and comparison.state == sh.DAY_OPEN
    first = _draft_urls(3)
    second = [f"https://omega-{number}.example.test/news/{number}" for number in range(1, 4)]
    assert [source.url for source in comparison.sources_of(sh.LIST_V1)] == first
    # The issue of the pool, in its slots -- not the reserve under it.
    assert [source.url for source in comparison.sources_of(sh.LIST_V2)] == second
    # The ids follow the order shown: «А» first, whichever list it is.
    shown = [source.id for list_side in ((sh.LIST_V1, sh.LIST_V2) if side == sh.SIDE_A else (sh.LIST_V2, sh.LIST_V1))
             for source in comparison.sources_of(list_side)]
    assert shown == sorted(shown)
    # I-D7: titles and excerpts within 300 characters, and only v2 has an excerpt.
    assert all(source.excerpt == "" for source in comparison.sources_of(sh.LIST_V1))
    assert all(0 < len(source.excerpt) <= 300 for source in comparison.sources_of(sh.LIST_V2))


def test_the_side_is_drawn_at_random(world) -> None:
    """The default draw: forty days of one owner, both sides come out, each as written."""

    service = world.service
    sides = set()
    start = datetime(2026, 8, 3)
    for offset in range(40):
        day = (start + timedelta(days=offset)).date().isoformat()
        run_id = _run(service, world.one_id, day=day)
        commit_pool(service.db, service.discovery_store, run_id=run_id, account_id=world.one_id,
                    entries=[_entry(1), _entry(2)], state="ready", now=start)
        _draft(service, world.one_id, _draft_urls(2), day=day, created=f"{day}T03:05:00")
        desk = sh.ShadowDesk(service, clock=lambda: start + timedelta(days=60))
        assert desk.build_day(world.one_id, day) == sh.BUILT
        built = desk._comparison_row(owner=world.one_id, post_date=day)
        lists = built.lists()
        assert dict(lists)[built.v1_side] == sh.LIST_V1
        sides.add(built.v1_side)
    assert sides == {sh.SIDE_A, sh.SIDE_B}


def test_a_failed_day_is_kept_without_lists_and_a_running_one_waits(world) -> None:
    service = world.service
    desk = sh.ShadowDesk(service, clock=lambda: AFTER_WAIT)
    running = _run(service, world.one_id, state="collecting")
    assert desk.build_day(world.one_id, DAY) == sh.RUNNING
    with service.db.lock:
        service.db.conn.execute(
            "UPDATE discovery_runs SET state = 'failed', reason = 'brief_changed' WHERE run_id = ?", (running,)
        )
        service.db.conn.commit()

    assert desk.build_day(world.one_id, DAY) == sh.BUILT_FAILED
    day = desk.day(world.one_id, DAY)
    assert (day.state, day.reason, day.comparison.sources) == (sh.DAY_FAILED, "brief_changed", ())
    assert desk.build_day(world.one_id, DAY) == sh.EXISTS
    body = world.one.get(BASE, params={"date": DAY}).json()
    assert body == {"date": DAY, "state": "failed", "reason": "brief_changed"}


def test_a_day_without_a_draft_waits_for_it_then_is_marked_alone(world) -> None:
    service = world.service
    _pool(service, world.one_id, [_entry(1), _entry(2)])

    assert sh.ShadowDesk(service, clock=lambda: BEFORE_WAIT).build_day(world.one_id, DAY) == sh.WAITING_DRAFT
    assert sh.ShadowDesk(service, clock=lambda: AFTER_WAIT).build_day(world.one_id, DAY) == sh.BUILT_SINGLE

    body = world.one.get(BASE, params={"date": DAY}).json()
    assert body["state"] == "single"
    lists = body["comparison"]["lists"]
    # One list, nothing to hide: named, with its excerpts; nothing to rate; the price once it is marked.
    assert len(lists) == 1 and lists[0]["side"] is None and lists[0]["origin"] == "v2"
    assert body["comparison"]["rateable"] is False and "price" not in body
    marked = _mark_all(world.one, body, 2)
    assert marked["price"] == {"rub": "0.00", "measured": True, "payer": "platform"}
    assert _code(world.one.post(f"{BASE}/{body['comparison']['id']}/rating", json={"choice": "A"})) == (409, "shadow_not_rateable")


def test_the_issue_is_the_ranked_issue_or_the_first_k(world) -> None:
    ranked = [_entry(4, pool="issue", slot=2), _entry(1, pool="reserve"), _entry(7, pool="issue", slot=1), _entry(2, pool="story")]
    assert [entry.url for entry in sh.issue_of(ranked, 10)] == [ranked[2].url, ranked[0].url]
    plain = [_entry(number) for number in (3, 1, 2)]
    assert [entry.rank for entry in sh.issue_of(plain, 2)] == [1, 2]
    assert sh.selection_k({"selection": {"k": 7}}) == 7
    for params in ({}, {"selection": {"k": 0}}, {"selection": {"k": True}}, {"selection": "x"}):
        assert sh.selection_k(params) == sh.DEFAULT_K


def test_a_pool_the_search_file_lost_is_an_empty_list_of_v2(world) -> None:
    service = world.service
    run_id = _run(service, world.one_id, state="ready")
    _draft(service, world.one_id, _draft_urls(2))

    assert sh.ShadowDesk(service, rng=_Sides(sh.SIDE_B), clock=lambda: AFTER_WAIT).build_day(world.one_id, DAY) == sh.BUILT
    comparison = sh.ShadowDesk(service).comparison(world.one_id, _comparison_id(world, world.one_id))
    assert (comparison.run_id, comparison.run_reason, comparison.sources_of(sh.LIST_V2)) == (run_id, sh.CODE_POOL_MISSING, [])


def test_the_first_draft_of_v1_is_compared_not_a_regeneration(world) -> None:
    service = world.service
    _pool(service, world.one_id, [_entry(1)])
    first = _draft(service, world.one_id, _draft_urls(2, "first"))
    _draft(service, world.one_id, _draft_urls(2, "regenerated"), parent=first, created="2026-10-19T03:01:00")

    sh.ShadowDesk(service, rng=_Sides(sh.SIDE_A), clock=lambda: AFTER_WAIT).build_day(world.one_id, DAY)
    comparison = sh.ShadowDesk(service).comparison(world.one_id, _comparison_id(world, world.one_id))
    assert comparison.draft_id == first
    assert [source.url for source in comparison.sources_of(sh.LIST_V1)] == _draft_urls(2, "first")


def test_a_live_run_is_not_compared(world) -> None:
    """The shadow alone is compared: a run claimed in `live` writes the day's draft itself."""

    service = world.service
    run_id = _run(service, world.one_id, mode=modes.MODE_LIVE)
    commit_pool(service.db, service.discovery_store, run_id=run_id, account_id=world.one_id, entries=[_entry(1)], state="ready")
    _draft(service, world.one_id, _draft_urls(1))

    assert sh.ShadowDesk(service, clock=lambda: AFTER_WAIT).build_day(world.one_id, DAY) == sh.NO_RUN
    assert world.one.get(BASE, params={"date": DAY}).json() == {"date": DAY, "state": "none"}


# --- blind until rated ------------------------------------------------------------------------------

BLIND_COMPARISON_KEYS = {"id", "post_date", "lists", "marks", "rateable", "can_rate", "rated"}
BLIND_SOURCE_KEYS = {"id", "position", "url", "host", "title", "label"}


@pytest.mark.parametrize("side", [sh.SIDE_A, sh.SIDE_B])
def test_before_the_rating_nothing_names_a_list_or_a_price(world, side: str) -> None:
    _day(world, world.one_id, side=side)
    view = world.one.get(BASE, params={"date": DAY})

    assert view.status_code == 200
    body = view.json()
    assert set(body) == {"date", "state", "comparison"} and body["state"] == "open"
    comparison = body["comparison"]
    assert set(comparison) == BLIND_COMPARISON_KEYS
    assert [entry["side"] for entry in comparison["lists"]] == ["A", "B"]
    for entry in comparison["lists"]:
        assert set(entry) == {"side", "sources"}
        for source in entry["sources"]:
            assert set(source) == BLIND_SOURCE_KEYS
    for word in ("v1", "v2", "origin", "excerpt", "price", "rub", "cost", "run_id", "draft", "verdict", "rating"):
        assert word not in view.text, word
    # The lists are what was drawn: the side named «А» holds v1 exactly when v1 was drawn «А».
    first = {source["url"] for source in comparison["lists"][0]["sources"]}
    assert (first == set(_draft_urls(3))) == (side == sh.SIDE_A)


def test_the_marks_are_shared_by_a_source_in_both_lists_and_open_the_rating(world) -> None:
    service = world.service
    shared = "https://shared.example.test/news/1"
    entries = [_entry(1, pool="issue", slot=1, host="shared.example.test"), _entry(2, pool="issue", slot=2)]
    _pool(service, world.one_id, entries)
    _draft(service, world.one_id, [shared, *_draft_urls(1)])
    sh.ShadowDesk(service, rng=_Sides(sh.SIDE_A), clock=lambda: AFTER_WAIT).build_day(world.one_id, DAY)
    body = world.one.get(BASE, params={"date": DAY}).json()
    comparison = body["comparison"]
    first = comparison["lists"][0]["sources"][0]
    assert first["url"] == shared

    marked = world.one.put(f"{BASE}/{comparison['id']}/sources/{first['id']}", json={"label": 2}).json()

    both = [source for entry in marked["comparison"]["lists"] for source in entry["sources"] if source["url"] == shared]
    assert [source["label"] for source in both] == [2, 2]
    assert marked["comparison"]["marks"] == {"done": 2, "total": 4}
    assert marked["comparison"]["can_rate"] is False
    assert _code(world.one.post(f"{BASE}/{comparison['id']}/rating", json={"choice": "B"})) == (409, "shadow_unmarked")
    cleared = world.one.put(f"{BASE}/{comparison['id']}/sources/{first['id']}", json={"label": None}).json()
    assert cleared["comparison"]["marks"]["done"] == 0
    assert _mark_all(world.one, cleared, 0)["comparison"]["can_rate"] is True


@pytest.mark.parametrize(("side", "choice", "verdict"), [("A", "B", "better"), ("B", "B", "worse"), ("A", "same", "same")])
def test_the_rating_names_the_lists_with_the_price_and_fixes_the_marks(world, side: str, choice: str, verdict: str) -> None:
    service = world.service
    comparison = _day(world, world.one_id, side=side)
    # The run's ledger: a rouble row and a dollar row, at the administrator's rate of 90 (`discovery_service`).
    with service.db.lock:
        for currency, micros in (("RUB", 1_500_000), ("USD", 10_000), ("RUB", 7)):
            service.db.conn.execute(
                "INSERT INTO generation_usage(call_id, created_at, local_day, actor, owner_kind, owner_id, kind, category, "
                "provider, status, currency, cost_micros, account_id) VALUES(?, '2026-10-19T02:10:00', '2026-10-19', "
                "'system:discovery-run', 'discovery_run', ?, 'search', 'search', 'yandex', 'ok', ?, ?, ?)",
                (uuid.uuid4().hex, comparison.run_id, currency, micros, str(service.admin_account_id)),
            )
        service.db.conn.commit()
    view = _mark_all(world.one, world.one.get(BASE, params={"date": DAY}).json(), 1)

    rated = world.one.post(f"{BASE}/{comparison.id}/rating", json={"choice": choice})

    assert rated.status_code == 200, rated.text
    body = rated.json()
    assert body["state"] == "rated"
    result = body["comparison"]
    assert result["rating"]["choice"] == choice and result["rating"]["verdict"] == verdict
    assert result["rating"]["by"] == "moderator:editor.one"
    origins = {entry["side"]: entry["origin"] for entry in result["lists"]}
    assert origins == ({"A": "v1", "B": "v2"} if side == "A" else {"A": "v2", "B": "v1"})
    v2 = next(entry for entry in result["lists"] if entry["origin"] == "v2")
    assert all(source["excerpt"] for source in v2["sources"])
    # R-D48: 1.5 + 0.01 × 90 roubles and seven micros, rounded to the kopeck on the wire, the platform paying.
    assert body["price"] == {"rub": "2.40", "measured": True, "payer": "platform"}
    stored = service.db.conn.execute(
        "SELECT rating, rated_by, cost_rub_micros FROM discovery_shadow_comparisons WHERE id = ?", (comparison.id,)
    ).fetchone()
    assert tuple(stored) == (verdict, "moderator:editor.one", 2_400_007)
    # Rated once; the marks are fixed with it.
    source = view["comparison"]["lists"][0]["sources"][0]
    assert _code(world.one.post(f"{BASE}/{comparison.id}/rating", json={"choice": "A"})) == (409, "shadow_rated")
    assert _code(world.one.put(f"{BASE}/{comparison.id}/sources/{source['id']}", json={"label": 0})) == (409, "shadow_rated")


def test_a_price_in_a_currency_without_a_rate_is_said_unmeasured(world) -> None:
    service = world.service
    comparison = _day(world, world.one_id)
    with service.db.lock:
        service.db.conn.execute(
            "INSERT INTO generation_usage(call_id, created_at, local_day, actor, owner_kind, owner_id, kind, category, provider, "
            "status, currency, cost_micros) VALUES('c-1', '2026-10-19T02:10:00', '2026-10-19', 'x', 'discovery_run', ?, 'llm', "
            "'llm', 'deepseek', 'ok', 'USD', 5000)",
            (comparison.run_id,),
        )
        service.db.conn.execute("DELETE FROM runtime_settings WHERE key = 'budget_fx_usd_rub'")
        service.db.conn.commit()
    _mark_all(world.one, world.one.get(BASE, params={"date": DAY}).json(), 2)

    body = world.one.post(f"{BASE}/{comparison.id}/rating", json={"choice": "A"}).json()

    assert body["price"] == {"rub": None, "measured": False, "payer": "platform"}


def test_the_requests_are_bounded(world) -> None:
    comparison = _day(world, world.one_id)
    source = comparison.sources[0].id
    for payload in ({"label": 3}, {"label": -1}, {"label": "2"}, {"label": True}, {}):
        assert world.one.put(f"{BASE}/{comparison.id}/sources/{source}", json=payload).status_code == 422, payload
    for payload in ({"choice": "a"}, {"choice": "better"}, {}):
        assert world.one.post(f"{BASE}/{comparison.id}/rating", json=payload).status_code == 422, payload
    for number in ("0", "-1", str(2**63)):
        assert world.one.put(f"{BASE}/{number}/sources/{source}", json={"label": 1}).status_code == 422
        assert world.one.post(f"{BASE}/{number}/rating", json={"choice": "A"}).status_code == 422
    assert world.one.get(BASE, params={"date": "19.10.2026"}).status_code == 422


# --- another owner's is not there (I-D1) --------------------------------------------------------------


def test_another_owners_comparison_is_404_from_every_door(world) -> None:
    mine = _day(world, world.one_id)
    source = mine.sources[0].id
    two = world.two

    for response in (
        two.put(f"{BASE}/{mine.id}/sources/{source}", json={"label": 1}),
        two.post(f"{BASE}/{mine.id}/rating", json={"choice": "A"}),
        two.get(BASE, params={"date": DAY, "owner": world.one_id}),
        two.put(f"{BASE}/{mine.id}/sources/{source}", json={"label": 1}, params={"owner": world.one_id}),
        # The administrator's own scope holds no such comparison.
        world.admin.put(f"{BASE}/{mine.id}/sources/{source}", json={"label": 1}),
    ):
        assert _code(response) == (404, "not_found"), response.request.url
    assert two.get(BASE, params={"date": DAY}).json() == {"date": DAY, "state": "none"}
    # A source of another comparison is not one of this comparison's.
    theirs = _other_day(world)
    assert _code(world.one.put(f"{BASE}/{mine.id}/sources/{theirs.sources[0].id}", json={"label": 1})) == (404, "not_found")
    assert world.service.db.conn.execute("SELECT COUNT(*) FROM discovery_shadow_ratings WHERE label IS NOT NULL").fetchone()[0] == 0
    # `?owner=all` names nobody.
    assert _code(world.admin.get(BASE, params={"date": DAY, "owner": "all"})) == (422, "owner_required")


def _other_day(world) -> sh.Comparison:
    service = world.service
    _pool(service, world.two_id, [_entry(9, host="other.example.test")])
    _draft(service, world.two_id, _draft_urls(1, "other"))
    desk = sh.ShadowDesk(service, rng=_Sides(sh.SIDE_A), clock=lambda: AFTER_WAIT)
    desk.build_day(world.two_id, DAY)
    return desk.comparison(world.two_id, _comparison_id(world, world.two_id))


def test_the_administrator_marks_and_rates_a_service_accounts_day_blind_by_owner(world) -> None:
    """R-D44: the shadow of a client's niche runs on a service account; the administrator rates it through `?owner=`."""

    comparison = _day(world, world.one_id, side=sh.SIDE_B)
    owner = {"owner": world.one_id}
    view = world.admin.get(BASE, params={"date": DAY, **owner})
    assert view.status_code == 200
    for word in ("v1", "v2", "origin", "price"):
        assert word not in view.text, word

    _mark_all(world.admin, view.json(), 2, owner=world.one_id)
    rated = world.admin.post(f"{BASE}/{comparison.id}/rating", json={"choice": "A"}, params=owner)

    assert rated.status_code == 200
    assert rated.json()["comparison"]["rating"]["verdict"] == "better"
    assert rated.json()["comparison"]["rating"]["by"].endswith(world.service.settings.moderator_login)


def test_a_cross_site_request_and_the_token_never_mark_or_rate(world) -> None:
    comparison = _day(world, world.one_id)
    evil = {"Origin": "https://evil.example"}
    source = comparison.sources[0].id
    for response in (
        world.one.put(f"{BASE}/{comparison.id}/sources/{source}", json={"label": 1}, headers=evil),
        world.one.post(f"{BASE}/{comparison.id}/rating", json={"choice": "A"}, headers=evil),
    ):
        assert response.status_code == 403
    anonymous = TestClient(world.app)
    for response in (
        anonymous.put(f"{BASE}/{comparison.id}/sources/{source}?owner={world.one_id}", json={"label": 1}, headers=world.token),
        anonymous.post(f"{BASE}/{comparison.id}/rating?owner={world.one_id}", json={"choice": "A"}, headers=world.token),
        anonymous.get("/api/admin/discovery/shadow", headers=world.token),
    ):
        assert response.status_code in (401, 403), response.request.url
    assert world.one.get("/api/admin/discovery/shadow").status_code == 403


def test_the_routes_of_the_shadow_answer_disabled_while_v2_is_off(world) -> None:
    world.service.settings.discovery_enabled = False
    for response in (
        world.one.get(BASE, params={"date": DAY}),
        world.one.put(f"{BASE}/1/sources/1", json={"label": 1}),
        world.one.post(f"{BASE}/1/rating", json={"choice": "A"}),
        world.admin.get("/api/admin/discovery/shadow"),
    ):
        assert _code(response) == (409, "discovery_disabled")


# --- the administrator's gate G-S3 ------------------------------------------------------------------


def test_the_administrator_reads_gate_g_s3_and_the_sides_only_of_rated_days(world) -> None:
    rated = _day(world, world.one_id, side=sh.SIDE_A)
    _mark_all(world.one, world.one.get(BASE, params={"date": DAY}).json(), 1)
    assert world.one.post(f"{BASE}/{rated.id}/rating", json={"choice": "B"}).status_code == 200
    unrated = _other_day(world)

    response = world.admin.get("/api/admin/discovery/shadow", params={"from": "2026-10-19", "to": "2026-10-23"})

    assert response.status_code == 200
    body = response.json()
    assert (body["from"], body["to"], body["owner"]) == ("2026-10-19", "2026-10-23", None)
    overall = body["metrics"]["overall"]
    assert overall["days"] == 2
    assert overall["precision"]["mean"] == 1.0 and overall["precision"]["days"] == 1
    assert overall["coverage"] == {"labeled": 3, "shown": 4, "value": 0.75, "wilson95": overall["coverage"]["wilson95"]}
    assert overall["comparison"]["better"] == 1 and overall["comparison"]["sign_test_p"] == 1.0
    assert {entry["owner"]["login"] for entry in body["metrics"]["by_topic"]} == {"editor.one", "editor.two"}
    rows = {row["id"]: row for row in body["comparisons"]}
    assert rows[rated.id]["rating"]["verdict"] == "better" and rows[rated.id]["v2"] == {"shown": 3, "marked": 3, "relevant": 3}
    assert rows[rated.id]["price"]["payer"] == "platform"
    for key in ("rating", "price", "v2"):
        assert key not in rows[unrated.id], key
    one = world.admin.get("/api/admin/discovery/shadow", params={"owner": world.two_id, "from": "2026-10-19", "to": "2026-10-19"}).json()
    assert [row["id"] for row in one["comparisons"]] == [unrated.id] and one["metrics"]["overall"]["days"] == 1
    assert _code(world.admin.get("/api/admin/discovery/shadow", params={"owner": "nobody"})) == (404, "not_found")
    assert _code(world.admin.get("/api/admin/discovery/shadow", params={"from": "2026-10-23", "to": "2026-10-19"})) == (422, "shadow_window_invalid")


def test_the_gate_reads_wilson_and_the_sign_test() -> None:
    assert sh.wilson(0, 0) is None
    low, high = sh.wilson(17, 20)
    assert low == pytest.approx(0.6396, abs=1e-4) and high == pytest.approx(0.9476, abs=1e-4)
    assert sh.sign_test_p(0, 0) is None
    assert sh.sign_test_p(9, 1) == pytest.approx(22 / 1024)
    assert sh.sign_test_p(1, 9) == pytest.approx(22 / 1024)
    assert sh.sign_test_p(5, 5) == 1.0


# --- the job ------------------------------------------------------------------------------------------


def test_the_job_builds_the_due_days_once_a_minute(world) -> None:
    service = world.service
    _pool(service, world.one_id, [_entry(1)])
    _draft(service, world.one_id, _draft_urls(1))
    failed = _run(service, world.two_id, state="failed", reason="discovery_off")
    clock = _Clock(AFTER_WAIT)
    job = DiscoveryJob(service, sources=(), clock=clock, monotonic=clock.monotonic)

    report = job.run_turn()

    assert report["shadow"] == {sh.BUILT: 1, sh.BUILT_FAILED: 1}
    assert {
        row[0] for row in service.db.conn.execute("SELECT run_id FROM discovery_shadow_comparisons").fetchall()
    } >= {failed}
    clock.ticks += job_seconds() - 1
    assert job.run_turn()["shadow"] is None
    clock.ticks += 1
    assert job.run_turn()["shadow"] == {}


def job_seconds() -> float:
    from app.discovery.job import SHADOW_SECONDS

    return SHADOW_SECONDS


def test_the_jobs_look_never_waits_for_a_held_database(world) -> None:
    """A writer holding `db.lock` for minutes (a cover being drawn) makes the look the next turn's: the
    registers and the cutoffs of the turn never wait behind it (I-D2, `tests/test_discovery_job.py`)."""

    import threading

    service = world.service
    _pool(service, world.one_id, [_entry(1)])
    _draft(service, world.one_id, _draft_urls(1))
    clock = _Clock(AFTER_WAIT)
    job = DiscoveryJob(service, sources=(), clock=clock, monotonic=clock.monotonic)
    holding, release = threading.Event(), threading.Event()

    def hold() -> None:
        with service.db.lock:
            holding.set()
            release.wait(timeout=10)

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    assert holding.wait(timeout=5)
    try:
        assert job.run_shadow(clock.monotonic() + 20) is None
    finally:
        release.set()
        holder.join(timeout=5)
    assert job.run_shadow(clock.monotonic() + 20) == {sh.BUILT: 1}


# --- read only (I-D5) -----------------------------------------------------------------------------


def _material(service) -> tuple[Any, ...]:
    with service.db.lock:
        return (
            [tuple(row) for row in service.db.conn.execute("SELECT * FROM post_drafts ORDER BY draft_id").fetchall()],
            *(
                service.db.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("published_posts", "surface_publications", "surface_content", "moderation_events", "news_raw", "news_normalized")
            ),
        )


def test_the_shadow_writes_no_draft_and_touches_no_surface(world, monkeypatch: pytest.MonkeyPatch) -> None:
    service = world.service
    touched: list[str] = []
    for name in ("request_auto_adaptation", "schedule_many", "dispatch_due"):
        original = getattr(service.surfaces, name)

        def spy(*args: Any, _name: str = name, _original: Any = original, **kwargs: Any) -> Any:
            touched.append(_name)
            return _original(*args, **kwargs)

        monkeypatch.setattr(service.surfaces, name, spy)
    _pool(service, world.one_id, [_entry(1, pool="issue", slot=1)])
    _draft(service, world.one_id, _draft_urls(2))
    _run(service, world.two_id, state="failed")
    before = _material(service)

    clock = _Clock(AFTER_WAIT)
    DiscoveryJob(service, sources=(), clock=clock, monotonic=clock.monotonic).run_turn()
    view = world.one.get(BASE, params={"date": DAY}).json()
    _mark_all(world.one, view, 2)
    assert world.one.post(f"{BASE}/{view['comparison']['id']}/rating", json={"choice": "A"}).status_code == 200
    world.admin.get("/api/admin/discovery/shadow")

    assert _material(service) == before
    assert touched == []
