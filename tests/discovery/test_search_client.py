"""The Search API client of Discovery v2 (step DS-2.6): deferred and synchronous web search, Wordstat.

What the plan asks of it (`docs/discovery/stage2/plan.md`, step 2.6): the row
of an operation in `submitting` before the request leaves, a restart without
an `id` -- `unknown` and never sent again (I-D9); the day's 150 and 30 and a
spent month -- not one request; with the switches of v2 off, what was paid for
is polled and nothing new leaves; the operation of a topic that may no longer
go out is closed with its results unread (I-D4); a register older than 72
hours -- not one search (I-D11); a ledger row with its price, its window and
the run's payer (I-D8). And what the client promises beside: the request as
the proto has it, the gates, the limiters and the breaker, the canary of
`period`, XML read safely.

The provider is a fake that answers from memory and records every call and
the locks held at it; no socket is opened (`tests/conftest.py`). Sites, names
and registers are invented; a forbidden formulation is built from the
synthetic register, never written out.
"""

from __future__ import annotations

import base64
import json
import logging
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.error import HTTPError, URLError
from zoneinfo import ZoneInfo

import pytest

from app.budget import BudgetExhausted
from app.config import Settings
from app.db import lock_state
from app.discovery import limits, modes
from app.discovery import registries as reg
from app.discovery import search_client as sc
from app.discovery.paid import discovery_billing
from app.discovery.policy import CATALOGUE
from app.discovery.policy import registers as register_store
from app.discovery.policy.freshness import RegisterFreshness
from app.http_client import ResponseTooLarge
from app.service import AINewsService
from app.time_utils import utc_now_naive
from app.usage_pricing import MICRO
from tests._topic_policy import add_moderator, discovery_service

# 05:00 and 09:00 in Moscow on a working day: the night and the day of the price list.
NIGHT = datetime(2026, 10, 13, 2, 0, 0)
DAY = datetime(2026, 10, 13, 6, 0, 0)
RUN = "6f1c2b0e-5d3a-4c1f-9a7e-0b2d4c6e8f10"
SLUG = "housing"
KEY = "test-yandex-key-0000"
FOLDER = "b1gtestfolder000"
# A query of the synthetic register's organisation next to a word of getting a
# material (gate Q3(a)), as `tests/test_gnews_gate.py` builds it.
BLOCKED = "скачать книгу вымышленного союза"
EXCLUDED_SITE = "union.example.invalid"


# --- the provider, from memory ------------------------------------------------------------------


def submitted(operation_id: str = "spp0000000000001") -> bytes:
    """The answer to a deferred submission: an operation, not done."""

    return json.dumps(
        {"done": False, "id": operation_id, "description": "WEB search async", "createdAt": "2026-10-13T02:00:01Z"}
    ).encode()


def results_xml(*documents: dict[str, str], date: str = "20261013T020500", error: int | None = None) -> bytes:
    """An answer of the search in the XML the documentation describes; every site invented."""

    groups = []
    for document in documents:
        groups.append(
            "<group><categ attr=\"d\" name=\"{domain}\"/><doccount>1</doccount><doc id=\"Z1\">"
            "<url>{url}</url><domain>{domain}</domain><title>{title}</title>"
            "<headline>Описание страницы</headline><modtime>{modtime}</modtime><size>20480</size>"
            "<charset>utf-8</charset><passages><passage>Пассаж о <hlword>ипотеке</hlword> в Казани</passage>"
            "<passage>Второй пассаж</passage></passages>"
            "<properties><_PassagesType>0</_PassagesType><lang>ru</lang></properties>"
            "<mime-type>text/html</mime-type>"
            "<saved-copy-url>https://hghltd.yandex.net/yandbtm?fmode=inject&amp;url=copy</saved-copy-url>"
            "</doc></group>".format(
                url=document["url"],
                domain=document["domain"] if "domain" in document else document["url"].split("/")[2],
                title=document.get("title", "Новость о <hlword>ипотеке</hlword>"),
                modtime=document.get("modtime", "20261012T230000"),
            )
        )
    failure = f'<error code="{error}">описание</error>' if error is not None else ""
    return (
        '<?xml version="1.0" encoding="utf-8"?><yandexsearch version="1.0"><request><query>q</query></request>'
        f'<response date="{date}">{failure}<reqid>1-2-3</reqid><found priority="all">{len(documents)}</found>'
        '<results><grouping attr="d" mode="deep" groups-on-page="50" docs-in-group="2">'
        f'<page first="1" last="{len(documents)}">0</page>{"".join(groups)}</grouping></results></response></yandexsearch>'
    ).encode("utf-8")


def site(number: int, **changes: str) -> dict[str, str]:
    return {"url": f"https://news-{number}.example.ru/articles/{number}", **changes}


def operation(
    operation_id: str = "spp0000000000001",
    *,
    done: bool = True,
    xml: bytes | None = None,
    error: int | None = None,
    modified: str = "2026-10-13T02:04:50Z",
) -> bytes:
    """A polled operation: running, done with its `rawData`, or done with an error."""

    body: dict[str, Any] = {"id": operation_id, "done": done, "description": "WEB search async", "modifiedAt": modified}
    if error is not None:
        body["error"] = {"code": error, "message": "internal", "details": []}
    elif done:
        body["response"] = {
            "@type": "type.googleapis.com/yandex.cloud.searchapi.v2.WebSearchResponse",
            "rawData": base64.b64encode(xml or results_xml(site(1))).decode("ascii"),
        }
    return json.dumps(body).encode()


def sync_answer(xml: bytes) -> bytes:
    return json.dumps({"rawData": base64.b64encode(xml).decode("ascii")}).encode()


@dataclass(frozen=True)
class Call:
    kind: str
    url: str
    body: dict[str, Any] | None
    headers: dict[str, str]
    max_bytes: int
    timeout: float
    locks: tuple[bool, bool, bool]


Answer = bytes | BaseException | Callable[[Call], bytes]


class FakeApi:
    """Search API and the operations of Yandex Cloud: answers queued by kind, every call recorded with the locks held."""

    def __init__(self, service: AINewsService) -> None:
        self.service = service
        self.calls: list[Call] = []
        self._queues: dict[str, list[Answer]] = {}

    def answer(self, kind: str, *answers: Answer) -> None:
        self._queues.setdefault(kind, []).extend(answers)

    @staticmethod
    def kind_of(url: str) -> str:
        if url.endswith("/v2/web/searchAsync"):
            return "async"
        if url.endswith("/v2/web/search"):
            return "sync"
        if url.endswith("/v2/wordstat/topRequests"):
            return "wordstat"
        if "/operations/" in url:
            return "operation"
        raise AssertionError(f"an address the client should not open: {url}")

    def _locks(self) -> tuple[bool, bool, bool]:
        return (
            self.service.db.lock._is_owned(),
            self.service.generation_lock._is_owned(),
            getattr(lock_state, "store_holds", 0) > 0,
        )

    def _call(self, call: Call) -> bytes:
        self.calls.append(call)
        queue = self._queues.get(call.kind)
        if not queue:
            raise AssertionError(f"no answer prepared for {call.kind}")
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, BaseException):
            raise answer
        if callable(answer):
            return answer(call)
        return answer

    def post(self, url: str, data: bytes, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes:
        call = Call(self.kind_of(url), url, json.loads(data.decode("utf-8")), dict(headers), max_bytes, timeout, self._locks())
        return self._call(call)

    def get(self, url: str, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes:
        return self._call(Call(self.kind_of(url), url, None, dict(headers), max_bytes, timeout, self._locks()))

    def sent(self, kind: str | None = None) -> list[Call]:
        return [call for call in self.calls if kind is None or call.kind == kind]


class Clock:
    """The wall clock of the rows and the ledger, and the monotonic one of the limiters, moved together."""

    def __init__(self, start: datetime) -> None:
        self.now = start
        self.mono = 10_000.0
        self.slept: list[float] = []

    def __call__(self) -> datetime:
        return self.now

    def monotonic(self) -> float:
        return self.mono

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.advance(seconds)

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)
        self.mono += seconds


# --- the world: an owner in the shadow, a topic allowed, a run claimed ---------------------------


@dataclass
class World:
    service: AINewsService
    owner: str
    admin: str
    api: FakeApi
    clock: Clock
    client: sc.SearchClient

    def scope(self, **changes: Any) -> sc.SearchScope:
        values = {
            "account_id": self.owner,
            "topic_slug": SLUG,
            "brief_version": 1,
            "policy_version": CATALOGUE.version,
            "purpose": sc.PURPOSE_RUN,
            "run_id": RUN,
        }
        values.update(changes)
        return sc.SearchScope(**values)

    def billing(self, *, payer: str | None = None, budget: bool = False):
        """The paid context of a step of the run: the platform pays for the shadow (plan §2.6)."""

        return discovery_billing(self.service, self.owner, payer=payer or self.admin, budget=budget)

    def rebuild(self, **options: Any) -> sc.SearchClient:
        """The client of a new process over the same database: a restart."""

        self.client = sc.SearchClient(
            self.service,
            post_bytes=self.api.post,
            get_bytes=self.api.get,
            clock=self.clock,
            monotonic=self.clock.monotonic,
            sleep=self.clock.sleep,
            **options,
        )
        self.service.search_client = self.client
        return self.client


def _fresh(service: AINewsService) -> None:
    for register in CATALOGUE.mandatory_registers:
        service.register_freshness.record(register, utc_now_naive().isoformat())


def _registers(service: AINewsService) -> None:
    """A synthetic organisation of the extremist list on its own domain (as `tests/test_gnews_gate.py`)."""

    moment = datetime(2026, 10, 12, 3, 0)
    entry = reg.RegisterEntry(
        entry_ref="1",
        names=("Объединение «Вымышленный союз»", "Вымышленный союз"),
        addresses=(reg.to_address(EXCLUDED_SITE),),
        mark_kind="extremist",
    )
    snapshot = reg.RegisterSnapshot("extremist_orgs", "https://source.example/orgs", (entry,), 1, "0" * 64)
    register_store.apply_snapshot(service.db, snapshot, started_at=moment, finished_at=moment)


def _brief(
    service: AINewsService,
    owner: str,
    version: int = 1,
    *,
    slug: str = SLUG,
    state: str = "active",
    verdict: str = "allowed",
    tier: str = "allowed",
    conditions: tuple[str, ...] = (),
) -> None:
    stamp = "2026-10-12T00:00:00"
    service.db.conn.execute(
        "INSERT INTO topic_briefs(account_id, topic_slug, version, level, state, tier, verdict, policy_version, "
        "conditions_json, brief_json, origin, created_at, created_by, updated_at) "
        "VALUES(?, ?, ?, 'topic', ?, ?, ?, ?, ?, '{}', 'parse', ?, 'test', ?)",
        (owner, slug, version, state, tier, verdict, CATALOGUE.version, json.dumps(list(conditions)), stamp, stamp),
    )
    service.db.conn.commit()


def _run(service: AINewsService, owner: str, payer: str, run_id: str = RUN) -> None:
    stamp = NIGHT.isoformat()
    service.db.conn.execute(
        "INSERT INTO discovery_runs(run_id, account_id, payer_account_id, mode, post_date, topic_slug, brief_version, "
        "policy_version, state, created_at, updated_at) VALUES(?, ?, ?, 'shadow', '2026-10-13', ?, 1, ?, 'collecting', ?, ?)",
        (run_id, owner, payer, SLUG, CATALOGUE.version, stamp, stamp),
    )
    service.db.conn.commit()


def _world(settings: Settings, *, start: datetime = NIGHT, **overrides: Any) -> World:
    service = discovery_service(settings, **overrides)
    owner = add_moderator(service)
    admin = str(service.admin_account_id)
    modes.store_switch(service, True, by="test")
    modes.store_mode(service, owner, modes.MODE_SHADOW, by="test")
    _fresh(service)
    _registers(service)
    _brief(service, owner)
    _run(service, owner, admin)
    clock = Clock(start)
    world = World(service, owner, admin, FakeApi(service), clock, client=None)  # type: ignore[arg-type]
    world.rebuild()
    return world


@pytest.fixture()
def world(settings: Settings) -> World:
    return _world(settings)


def _operations(service: AINewsService) -> list[dict[str, Any]]:
    with service.db.lock:
        rows = service.db.conn.execute("SELECT * FROM discovery_operations ORDER BY id").fetchall()
    return [dict(row) for row in rows]


def _journal(service: AINewsService) -> list[dict[str, Any]]:
    with service.db.lock:
        rows = service.db.conn.execute("SELECT * FROM discovery_queries ORDER BY id").fetchall()
    return [dict(row) for row in rows]


def _ledger(service: AINewsService) -> list[dict[str, Any]]:
    with service.db.lock:
        rows = service.db.conn.execute("SELECT * FROM generation_usage ORDER BY id").fetchall()
    return [dict(row) for row in rows]


def _used(service: AINewsService, owner: str, kind: str = "search", mode: str = "all") -> tuple[int, int] | None:
    with service.db.lock:
        row = service.db.conn.execute(
            "SELECT used, returned FROM discovery_quota_days WHERE account_id = ? AND kind = ? AND mode = ?",
            (owner, kind, mode),
        ).fetchone()
    return (int(row["used"]), int(row["returned"])) if row is not None else None


def _query(text: str = "ипотека Казань новостройки", **changes: Any) -> sc.SearchQuery:
    return sc.SearchQuery(text, **changes)


def _submit(world: World, *queries: sc.SearchQuery, **scope: Any) -> list[sc.Submission]:
    with world.billing():
        return world.client.submit_deferred(list(queries) or [_query()], world.scope(**scope))


# --- I-D9: the row before the request, the id from the answer, a restart ----------------------


def test_the_row_is_submitting_before_the_request_leaves_and_takes_the_id_from_the_answer(world: World) -> None:
    """I-D9: the operation is in `submitting`, with its query in the journal,
    at the moment the request is on the wire; the `id` is written the moment
    the answer comes, the first poll five minutes later. The request is the
    proto's, with `period` and no `resultsWithin`, and no lock is held."""

    seen: list[list[dict[str, Any]]] = []

    def answer(call: Call) -> bytes:
        seen.append([{key: row[key] for key in ("state", "operation_id", "query_id")} for row in _operations(world.service)])
        return submitted()

    world.api.answer("async", answer)

    [outcome] = _submit(world)

    assert seen == [[{"state": "submitting", "operation_id": None, "query_id": outcome.query_id}]]
    assert outcome.outcome == sc.SUBMITTED and outcome.operation_id == "spp0000000000001"
    [row] = _operations(world.service)
    assert row["state"] == "submitted" and row["operation_id"] == "spp0000000000001"
    assert row["submitted_at"] == NIGHT.isoformat()
    assert row["next_poll_at"] == (NIGHT + timedelta(minutes=5)).isoformat()
    assert (row["account_id"], row["payer_account_id"], row["run_id"], row["purpose"]) == (world.owner, world.admin, RUN, "run")
    [query] = _journal(world.service)
    assert (query["channel"], query["outcome"], query["gate_mode"], query["operation_id"]) == (
        "search_deferred", "sent", "enforce", "spp0000000000001",
    )
    assert query["query_text"] == "ипотека Казань новостройки"

    [call] = world.api.sent()
    assert call.url == "https://searchapi.api.cloud.yandex.net/v2/web/searchAsync"
    assert call.headers["Authorization"] == f"Api-Key {KEY}"
    assert (call.max_bytes, call.timeout) == (64 * 1024, 10)
    assert call.locks == (False, False, False)
    assert call.body == {
        "query": {
            "searchType": "SEARCH_TYPE_RU",
            "queryText": "ипотека Казань новостройки",
            "familyMode": "FAMILY_MODE_STRICT",
            "page": "0",
        },
        "sortSpec": {"sortMode": "SORT_MODE_BY_RELEVANCE"},
        "groupSpec": {"groupMode": "GROUP_MODE_DEEP", "groupsOnPage": "50", "docsInGroup": "2"},
        "maxPassages": "4",
        "folderId": FOLDER,
        "responseFormat": "FORMAT_XML",
        "period": "PERIOD_DAY",
    }
    assert "resultsWithin" not in json.dumps(call.body)


def test_a_restart_without_an_id_leaves_the_operation_unknown_and_never_sends_it_again(world: World) -> None:
    """I-D9: a row a previous process left in `submitting` -- the request may
    have been paid for. The next process marks it `unknown`, sends nothing,
    and the unit of the day stays spent (I-D6)."""

    limits.reserve(world.service.db, world.owner, [limits.Spend(limits.KIND_SEARCH)], timezone="Europe/Moscow", now=NIGHT)
    stamp = (NIGHT - timedelta(minutes=10)).isoformat()
    world.service.db.conn.execute(
        "INSERT INTO discovery_operations(purpose, run_id, account_id, payer_account_id, topic_slug, brief_version, "
        "policy_version, state, created_at, updated_at) VALUES('run', ?, ?, ?, ?, 1, ?, 'submitting', ?, ?)",
        (RUN, world.owner, world.admin, SLUG, CATALOGUE.version, stamp, stamp),
    )
    world.service.db.conn.commit()

    client = world.rebuild()
    report = client.poll_due()
    client.wake()
    client.poll_due()

    assert report == {"unknown": 1}
    [row] = _operations(world.service)
    assert (row["state"], row["reason"], row["operation_id"]) == ("unknown", "restart_without_id", None)
    assert world.api.sent() == []
    assert _used(world.service, world.owner) == (1, 0)


def test_no_answer_after_the_request_left_is_unknown_and_never_sent_again(world: World) -> None:
    """A request that timed out after it was written may have been taken and
    paid for: `unknown`, its unit kept, a failed ledger row without a price."""

    world.api.answer("async", TimeoutError("timed out"))

    [outcome] = _submit(world)

    assert (outcome.outcome, outcome.code) == (sc.UNKNOWN, "no_answer")
    [row] = _operations(world.service)
    assert (row["state"], row["reason"]) == ("unknown", "no_answer")
    assert _used(world.service, world.owner) == (1, 0)
    [line] = _ledger(world.service)
    assert (line["status"], line["cost_micros"], line["error"]) == ("failed", None, "TimeoutError")
    world.client.wake()
    world.clock.advance(3600)
    assert world.client.poll_due() == {}
    assert len(world.api.sent()) == 1


def test_an_answer_without_an_id_is_unknown(world: World) -> None:
    world.api.answer("async", b'{"done": false}')

    [outcome] = _submit(world)

    assert (outcome.outcome, outcome.code) == (sc.UNKNOWN, "no_operation_id")
    assert _operations(world.service)[0]["state"] == "unknown"
    assert _used(world.service, world.owner) == (1, 0)


def test_a_request_that_never_left_gives_its_unit_back(world: World) -> None:
    """The only case a unit of the day goes back (I-D6): the connection never opened."""

    world.api.answer("async", URLError(ConnectionRefusedError(111, "refused")))

    [outcome] = _submit(world)

    assert (outcome.outcome, outcome.code) == (sc.NOT_SENT, "not_sent")
    [row] = _operations(world.service)
    assert (row["state"], row["reason"]) == ("failed", "not_sent")
    assert _used(world.service, world.owner) == (0, 1)
    [line] = _ledger(world.service)
    assert (line["status"], line["cost_micros"]) == ("failed", None)
    # The journal says so too: the row written before the request is the evidence of one that never left.
    [query] = _journal(world.service)
    assert (query["outcome"], query["error"], query["http_status"]) == ("not_sent", "URLError", None)


def test_a_synchronous_request_that_never_left_gives_its_unit_back(world: World) -> None:
    world.api.answer("sync", URLError(ConnectionRefusedError(111, "refused")))

    with world.billing(), pytest.raises(sc.SearchFailed, match="not_sent"):
        world.client.search_sync(_query(), world.scope())

    [query] = _journal(world.service)
    assert (query["channel"], query["outcome"], query["error"]) == ("search_sync", "not_sent", "URLError")
    assert (_used(world.service, world.owner), _used(world.service, world.owner, mode="sync")) == ((0, 1), (0, 1))


def test_a_refusal_of_the_provider_keeps_the_unit_and_is_not_billed(world: World) -> None:
    world.api.answer("async", HTTPError("https://searchapi.invalid", 500, "Internal", {}, None))  # type: ignore[arg-type]

    [outcome] = _submit(world)

    assert (outcome.outcome, outcome.code) == (sc.FAILED, "http_500")
    [row] = _operations(world.service)
    assert (row["state"], row["reason"]) == ("failed", "http_500")
    assert _journal(world.service)[0]["http_status"] == 500
    assert _used(world.service, world.owner) == (1, 0)
    assert [(line["status"], line["cost_micros"], line["error"]) for line in _ledger(world.service)] == [("failed", None, "HTTP 500")]


# --- limits and money: not one request -----------------------------------------------------------


def test_the_days_150_and_its_30_synchronous_stop_the_request_before_the_network(world: World) -> None:
    """I-D6 and R-D21: the owner's day is reserved before the request; past it,
    `search_limit_reached` and nothing sent, no row of an operation."""

    db = world.service.db
    limits.reserve(db, world.owner, [limits.Spend(limits.KIND_SEARCH, n=30, sync=True)], timezone="Europe/Moscow", now=NIGHT)
    with world.billing(), pytest.raises(limits.SearchLimitReached, match="synchronous"):
        world.client.search_sync(_query(), world.scope())
    assert world.api.sent() == []

    limits.reserve(db, world.owner, [limits.Spend(limits.KIND_SEARCH, n=119)], timezone="Europe/Moscow", now=NIGHT)
    world.api.answer("async", submitted())
    assert [outcome.outcome for outcome in _submit(world)] == [sc.SUBMITTED]
    assert _used(world.service, world.owner) == (150, 0)
    with pytest.raises(limits.SearchLimitReached):
        _submit(world, _query(), _query("ипотека Казань ставки"))

    assert len(world.api.sent()) == 1
    assert len(_operations(world.service)) == 1
    assert [row["outcome"] for row in _journal(world.service)] == ["sent"]


def test_a_spent_month_or_no_paid_context_sends_nothing(settings: Settings) -> None:
    """I-D3: the month of the payer is checked when the run is claimed, before
    any request (`discovery_billing(budget=True)`); and the client asks for an
    open paid context before it writes or sends anything."""

    world = _world(settings, discovery_live_enabled=True)
    modes.store_mode(world.service, world.owner, modes.MODE_LIVE, by="test")
    world.service.db.update_account(world.owner, monthly_budget_rub_micros=10 * MICRO)
    today = datetime.now(tz=ZoneInfo("Europe/Moscow")).date().isoformat()
    world.service.db.conn.execute(
        "INSERT INTO generation_usage(call_id, attempt, created_at, local_day, actor, trigger, owner_kind, owner_id, "
        "account_id, kind, category, round, provider, model, status, units, input_tokens, output_tokens, currency, "
        "cost_micros, rate_ids_json, raw_usage_json) VALUES('spent', 1, ?, ?, 'scheduler', 'scheduled', 'none', '', ?, "
        "'post_summary', 'text', 0, 'gigachat', 'GigaChat-2-Max', 'ok', 0, 1000, 100, 'RUB', ?, '[]', '{}')",
        (f"{today}T09:00:00", today, world.owner, 12 * MICRO),
    )
    world.service.db.conn.commit()
    world.api.answer("async", submitted())

    with pytest.raises(BudgetExhausted):
        with discovery_billing(world.service, world.owner, budget=True):
            world.client.submit_deferred([_query()], world.scope(purpose=sc.PURPOSE_CATALOG, run_id=None))
    with pytest.raises(RuntimeError, match="no paid context"):
        world.client.submit_deferred([_query()], world.scope(purpose=sc.PURPOSE_CATALOG, run_id=None))

    assert world.api.sent() == []
    assert _operations(world.service) == [] and _journal(world.service) == []
    assert _used(world.service, world.owner) is None


def test_a_runs_request_is_billed_to_the_runs_payer_or_not_at_all(world: World) -> None:
    """I-D8: the run was claimed with the platform paying; a context that
    bills the owner instead is refused before anything is written."""

    world.api.answer("async", submitted())
    with pytest.raises(RuntimeError, match="run's payer"):
        with world.billing(payer=world.owner):
            world.client.submit_deferred([_query()], world.scope())
    with pytest.raises(LookupError, match="run not found"):
        _submit(world, run_id="0" * 36)

    assert world.api.sent() == [] and _operations(world.service) == []


def test_the_ledger_row_carries_the_price_the_window_and_the_runs_payer(world: World) -> None:
    """ADR-D04 item 5, I-D8: the row is written when the id comes, billed in
    the window of that moment by the Moscow clock -- 25.41 ₽ a thousand at
    night, 30.50 by day -- to the payer of the run, under the run, with ids
    and numbers in `raw_usage_json` and never the query."""

    world.api.answer("async", submitted("spp0000000000001"), submitted("spp0000000000002"))
    _submit(world)
    world.clock.now = DAY
    _submit(world, _query("ипотека Казань ставки"))

    night, day = _ledger(world.service)
    for line in (night, day):
        assert (line["provider"], line["model"], line["kind"], line["category"]) == ("yandexsearch", "web-async", "search_submit", "search")
        assert (line["status"], line["units"], line["currency"]) == ("ok", 1, "RUB")
        assert (line["account_id"], line["owner_kind"], line["owner_id"]) == (world.admin, "discovery_run", RUN)
        assert "ипотека" not in line["raw_usage_json"]
    assert (night["cost_micros"], day["cost_micros"]) == (25_410, 30_500)
    assert json.loads(night["raw_usage_json"]) == {"mode": "async", "operation_id": "spp0000000000001", "requests": 1}
    payers = {row["payer_account_id"] for row in _operations(world.service)}
    with world.service.db.lock:
        run_payer = world.service.db.conn.execute("SELECT payer_account_id FROM discovery_runs WHERE run_id = ?", (RUN,)).fetchone()[0]
    assert payers == {run_payer} == {night["account_id"]}
    # The run's ceiling sums its rows (`check_run_caps`, I-D3).
    assert limits.run_spend(world.service.db, RUN) == {"RUB": 55_910}


# --- the switches: what was paid for is polled, nothing new leaves -----------------------------


def test_with_the_switches_off_what_was_paid_for_is_polled_and_nothing_new_leaves(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """ADR-D01 item 3, U-9: the poll is a duty of the job on every rung of the
    rollback; new paid steps of v2 stop with the switch."""

    world.api.answer("async", submitted())
    world.api.answer("operation", operation(xml=results_xml(site(1), site(2))))
    _submit(world)
    modes.store_switch(world.service, False, by="test")
    world.service.settings = world.service.settings.model_copy(update={"discovery_enabled": False})

    with pytest.raises(modes.DiscoveryOff):
        _submit(world)
    world.clock.advance(5 * 60)
    report = world.service.run_discovery_turn()

    assert report["paid_poll"] == {"polled": 1, "ready": 1}
    assert [call.kind for call in world.api.sent()] == ["async", "operation"]
    [row] = _operations(world.service)
    assert (row["state"], row["results"], row["polls"]) == ("ready", 2, 1)
    assert row["ready_at"] == "2026-10-13T02:04:50"
    # The poll runs in the payer's context and bills nothing.
    assert len(_ledger(world.service)) == 1


def test_the_platforms_ceiling_stops_no_poll(world: World) -> None:
    """R-D26: the ceiling stops new steps the platform pays for, never the poll of what was paid."""

    world.api.answer("async", submitted())
    world.api.answer("operation", operation())
    _submit(world)
    limits.store_platform_cap(world.service.db, "0.01", by="test")

    world.clock.advance(5 * 60)
    assert world.client.poll_due() == {"polled": 1, "ready": 1}


# --- I-D4: a topic that may no longer go out ------------------------------------------------------


def test_an_operation_of_a_topic_no_longer_allowed_is_closed_with_its_results_unread(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """I-D4: a new version of the brief after the submission -- the operation
    is polled only to be closed: the provider's state and the number of
    results go to the journal, and not one document is read or kept."""

    world.api.answer("async", submitted())
    world.api.answer("operation", operation(xml=results_xml(site(1), site(2), site(3))))
    _submit(world)
    world.service.db.conn.execute("UPDATE topic_briefs SET state = 'superseded' WHERE topic_slug = ?", (SLUG,))
    world.service.db.conn.commit()
    _brief(world.service, world.owner, 2)

    def unread(_raw: bytes) -> sc.SearchResults:
        raise AssertionError("the results of a topic no longer allowed were read")

    monkeypatch.setattr(sc, "parse_results", unread)
    world.clock.advance(5 * 60)
    with caplog.at_level(logging.WARNING, logger="app.discovery.search_client"):
        assert world.client.poll_due() == {"polled": 1, "closed_unread": 1}

    [row] = _operations(world.service)
    assert (row["state"], row["reason"], row["results"]) == ("closed", "topic_not_allowed", 3)
    assert _journal(world.service)[0]["results"] == 3
    assert "provider state done, 3 results" in caplog.text
    assert "news-1.example.ru" not in caplog.text


def test_a_ready_operation_of_a_topic_no_longer_allowed_is_closed_without_a_request(world: World) -> None:
    world.api.answer("async", submitted())
    world.api.answer("operation", operation())
    [outcome] = _submit(world)
    world.clock.advance(5 * 60)
    world.client.poll_due()
    world.service.db.conn.execute("UPDATE topic_briefs SET state = 'stopped' WHERE topic_slug = ?", (SLUG,))
    world.service.db.conn.commit()

    with pytest.raises(sc.SearchRefused, match="topic_not_allowed"):
        world.client.read_results(outcome.operation)

    assert [call.kind for call in world.api.sent()] == ["async", "operation"]
    assert _operations(world.service)[0]["state"] == "closed"


@pytest.mark.parametrize("change", ["brief_version", "policy_version"])
def test_a_query_of_another_version_of_the_brief_or_the_policy_never_leaves(world: World, change: str) -> None:
    """Gate Q1 and I-D4: the work is built from exactly the version in force."""

    world.api.answer("async", submitted())
    with pytest.raises(sc.SearchRefused, match="topic_not_allowed"):
        _submit(world, purpose=sc.PURPOSE_CATALOG, run_id=None, **{change: 2})

    assert world.api.sent() == []
    [row] = _journal(world.service)
    assert row["outcome"] == "blocked"
    assert json.loads(row["gates_json"])["Q1"] == {"outcome": "block", "reason": "stale_verdict", "refs": [f"{change.split('_')[0]}_changed"]}


# --- I-D11 and the gates ------------------------------------------------------------------------


def test_a_register_older_than_72_hours_stops_every_search(settings: Settings) -> None:
    """I-D11: a mandatory register without a success for 72 hours -- no search,
    no synchronous one, no Wordstat; each query journaled as held back."""

    world = _world(settings)
    # 73 hours on, and not one synchronisation since.
    world.service.register_freshness = RegisterFreshness(world.service.db, clock=lambda: utc_now_naive() + timedelta(hours=73))
    for register in CATALOGUE.mandatory_registers:
        world.service.register_freshness.record(register, utc_now_naive().isoformat())
    world.api.answer("async", submitted())
    world.api.answer("sync", sync_answer(results_xml(site(1))))
    world.api.answer("wordstat", b'{"results": []}')

    with pytest.raises(sc.SearchRefused, match="registers_stale"):
        _submit(world, _query(), _query("ипотека Казань ставки"))
    with world.billing(), pytest.raises(sc.SearchRefused, match="registers_stale"):
        world.client.search_sync(_query(), world.scope())
    with world.billing(), pytest.raises(sc.SearchRefused, match="registers_stale"):
        world.client.wordstat_top("ипотека казань", world.scope(purpose=sc.PURPOSE_PLAN, run_id=None))

    assert world.api.sent() == []
    journal = _journal(world.service)
    assert [row["outcome"] for row in journal] == ["blocked"] * 4
    assert set(json.loads(journal[0]["gates_json"])["registers"]["stale"]) == set(CATALOGUE.mandatory_registers)
    assert _used(world.service, world.owner) is None


def test_a_query_a_gate_stops_is_journaled_and_the_others_leave(world: World) -> None:
    """Gates Q3(a), Q3(e) and Q4, and the condition `ru_only` of an approved
    restricted topic: the query stopped is journaled `blocked` with its gate,
    never sent and never reserved; the rest of the plan goes."""

    world.service.db.conn.execute("UPDATE topic_briefs SET conditions_json = '[\"ru_only\"]'")
    world.service.db.conn.commit()
    world.api.answer("async", submitted())
    queries = [
        _query(BLOCKED),
        _query("ипотека Казань", period=None),
        _query("ипотека Казань", family_mode="FAMILY_MODE_MODERATE"),
        _query("mortgage Kazan", search_type="SEARCH_TYPE_COM"),
        _query(),
    ]

    outcomes = _submit(world, *queries)

    assert [(outcome.outcome, outcome.code) for outcome in outcomes] == [
        (sc.BLOCKED, "query_blocked"),
        (sc.BLOCKED, "query_blocked"),
        (sc.BLOCKED, "query_blocked"),
        (sc.BLOCKED, "query_blocked"),
        (sc.SUBMITTED, None),
    ]
    journal = _journal(world.service)
    gates = [json.loads(row["gates_json"]) for row in journal[:4]]
    assert gates[0]["Q3a"]["outcome"] == "block"
    assert gates[1]["Q3e"] == {"outcome": "block", "reason": "no_window"}
    assert gates[2]["Q4"]["outcome"] == "block"
    assert gates[3]["ru_only"] == {"outcome": "block", "reason": "not_ru_search"}
    assert [row["outcome"] for row in journal] == ["blocked"] * 4 + ["sent"]
    assert [call.body["query"]["queryText"] for call in world.api.sent()] == ["ипотека Казань новостройки"]
    assert _used(world.service, world.owner) == (1, 0)


def test_without_the_key_or_the_folder_nothing_is_built(settings: Settings) -> None:
    """No key or no folder: refused with a code before the network and before
    any paid context is asked for; the job's poll waits and says why."""

    for missing in ({"discovery_yandex_api_key": ""}, {"discovery_yandex_folder_id": ""}):
        world = _world(settings, **missing)
        with pytest.raises(sc.SearchRefused, match="not_configured") as refused:
            world.client.submit_deferred([_query()], world.scope())
        assert refused.value.code == "not_configured"
        with pytest.raises(sc.SearchRefused, match="not_configured"):
            world.client.search_sync(_query(), world.scope())
        with pytest.raises(sc.SearchRefused, match="not_configured"):
            world.client.wordstat_top("ипотека", world.scope(purpose=sc.PURPOSE_PLAN, run_id=None))
        assert world.api.sent() == [] and _operations(world.service) == [] and _journal(world.service) == []


# --- the polls ----------------------------------------------------------------------------------


def test_the_polls_come_five_minutes_after_then_every_minute_growing_to_two(world: World) -> None:
    """`11` O4.1: a deferred request takes five minutes at least; then a step
    of 60 seconds growing by 15 to 120. The results of a done operation are
    counted, gate Q6 drops the one on an excluded address, the moment of
    readiness is the provider's."""

    world.api.answer("async", submitted())
    world.api.answer(
        "operation",
        operation(done=False),
        operation(done=False),
        operation(xml=results_xml(site(1), site(2), {"url": f"https://{EXCLUDED_SITE}/page"}), modified="2026-10-13T02:07:00Z"),
    )
    _submit(world)

    world.clock.advance(4 * 60)
    assert world.client.poll_due() == {}
    world.clock.advance(60)
    assert world.client.poll_due() == {"polled": 1, "pending": 1}
    row = _operations(world.service)[0]
    assert (row["polls"], row["next_poll_at"]) == (1, (NIGHT + timedelta(minutes=6)).isoformat())
    world.clock.advance(59)
    assert world.client.poll_due() == {}
    world.clock.advance(1)
    assert world.client.poll_due() == {"polled": 1, "pending": 1}
    assert _operations(world.service)[0]["next_poll_at"] == (NIGHT + timedelta(minutes=7, seconds=15)).isoformat()
    world.clock.advance(75)
    assert world.client.poll_due() == {"polled": 1, "ready": 1}

    row = _operations(world.service)[0]
    assert (row["state"], row["results"], row["ready_at"], row["polls"]) == ("ready", 3, "2026-10-13T02:07:00", 3)
    query = _journal(world.service)[0]
    assert (query["results"], query["dropped"]) == (3, 1)
    gets = world.api.sent("operation")
    assert {call.url for call in gets} == {"https://operation.api.cloud.yandex.net/operations/spp0000000000001"}
    assert {(call.max_bytes, call.timeout, call.locks) for call in gets} == {(4 * 1024 * 1024, 10, (False, False, False))}
    assert [sc.poll_step_seconds(polls) for polls in range(1, 7)] == [60, 75, 90, 105, 120, 120]


def test_the_results_of_a_ready_operation_are_read_with_gate_q6_and_then_closed(world: World) -> None:
    """Step 2.9 reads the results of a ready operation and closes it: the
    documents with their passages, no `saved-copy-url`, nothing on an
    excluded address."""

    xml = results_xml(site(1), {"url": f"https://{EXCLUDED_SITE}/p"}, site(2, modtime="20261012T220000"))
    world.api.answer("async", submitted())
    world.api.answer("operation", operation(xml=xml))
    [outcome] = _submit(world)
    world.clock.advance(5 * 60)
    world.client.poll_due()

    results = world.client.read_results(outcome.operation)

    assert [document.url for document in results.documents] == [site(1)["url"], site(2)["url"]]
    assert (results.total, results.dropped, results.found) == (2, 1, 3)
    first = results.documents[0]
    assert first.title == "Новость о ипотеке"
    assert first.passages == ("Пассаж о ипотеке в Казани", "Второй пассаж")
    assert (first.modtime, first.language, first.size, first.mime_type) == ("2026-10-12T23:00:00", "ru", 20480, "text/html")
    assert "hghltd" not in repr(results)
    assert world.client.close(outcome.operation) is True
    assert world.client.close(outcome.operation) is False
    assert _operations(world.service)[0]["state"] == "closed"


def test_an_operation_error_a_late_one_and_an_expired_one(world: World) -> None:
    world.api.answer("async", submitted("spp0000000000001"), submitted("spp0000000000002"), submitted("spp0000000000003"))
    world.api.answer(
        "operation",
        lambda call: operation("spp0000000000001", error=13) if call.url.endswith("01") else operation(call.url.rsplit("/", 1)[1]),
    )
    _submit(world, _query("ипотека 1"), _query("ипотека 2"))
    assert world.client.mark_late(RUN) == 2
    world.clock.advance(5 * 60)

    assert world.client.poll_due() == {"polled": 2, "operation_error": 1, "ready": 1}
    first, second = _operations(world.service)
    assert (first["state"], first["reason"]) == ("failed", "operation_error:13")
    assert (second["state"], second["reason"], second["results"]) == ("closed", "late", 1)

    _submit(world, _query("ипотека 3"))
    world.clock.advance(13 * 3600)
    sent = len(world.api.sent())
    assert world.client.poll_due() == {"polled": 1, "expired": 1}
    assert len(world.api.sent()) == sent
    assert (_operations(world.service)[2]["state"], _operations(world.service)[2]["reason"]) == ("failed", "expired")


def test_an_answer_past_its_limit_fails_the_operation_rather_than_being_polled_for_twelve_hours(world: World) -> None:
    world.api.answer("async", submitted())
    world.api.answer("operation", ResponseTooLarge("response body exceeds 4194304 bytes"))
    _submit(world)
    world.clock.advance(5 * 60)

    assert world.client.poll_due() == {"polled": 1, "results_unreadable": 1}
    assert (_operations(world.service)[0]["state"], _operations(world.service)[0]["reason"]) == ("failed", "results_unreadable")
    world.clock.advance(3600)
    assert world.client.poll_due() == {}


def test_results_with_a_dtd_are_refused_unread(world: World) -> None:
    """`rawData` is parsed by `defusedxml` with every DTD refused: a billion
    laughs is a refusal, never a parse."""

    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;">]>'
        b"<yandexsearch><response><results>&lol2;</results></response></yandexsearch>"
    )
    world.api.answer("async", submitted())
    world.api.answer("operation", operation(xml=bomb))
    _submit(world)
    world.clock.advance(5 * 60)

    assert world.client.poll_due() == {"polled": 1, "results_unreadable": 1}
    assert (_operations(world.service)[0]["state"], _operations(world.service)[0]["reason"]) == ("failed", "results_unreadable")
    with pytest.raises(sc.ResultsUnreadable):
        sc.parse_results(bomb)
    assert sc.count_documents(bomb) is None


def test_a_turn_with_nothing_due_reads_no_database(world: World) -> None:
    """The job's poll decides from memory: a writer that holds `db.lock` for
    minutes (a cover being drawn) does not stop it."""

    holding, release = threading.Event(), threading.Event()

    def hold() -> None:
        with world.service.db.lock:
            holding.set()
            release.wait(timeout=10)

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    assert holding.wait(timeout=5)
    try:
        done = threading.Event()
        result: list[dict[str, int]] = []
        worker = threading.Thread(target=lambda: (result.append(world.client.poll_due()), done.set()), daemon=True)
        worker.start()
        assert done.wait(timeout=5), "the poll waited for db.lock with nothing to poll"
        assert result == [{}]
    finally:
        release.set()
        holder.join(timeout=5)


def test_the_poll_stops_with_the_turn_but_polls_one_at_least(world: World) -> None:
    world.api.answer("async", *(submitted(f"spp00000000000{number:02d}") for number in range(1, 4)))
    world.api.answer("operation", operation(done=False))
    _submit(world, *(_query(f"ипотека {number}") for number in range(3)))
    world.clock.advance(5 * 60)

    assert world.client.poll_due(until=lambda: True) == {"polled": 1, "pending": 1}
    assert world.client.poll_due() == {"polled": 2, "pending": 2}


def test_a_defect_half_way_through_a_plan_gives_back_the_units_not_tried(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The day's units of a plan are reserved together; a defect at the second
    query gives back its unit and those of the queries after it."""

    world.api.answer("async", submitted())
    insert = world.client._insert_submitting  # noqa: SLF001
    calls: list[int] = []

    def failing(*args: Any, **kwargs: Any) -> tuple[int, int]:
        calls.append(1)
        if len(calls) == 2:
            raise sqlite3.OperationalError("disk I/O error")
        return insert(*args, **kwargs)

    monkeypatch.setattr(world.client, "_insert_submitting", failing)
    with pytest.raises(sqlite3.OperationalError):
        _submit(world, _query("ипотека 1"), _query("ипотека 2"), _query("ипотека 3"))

    assert _used(world.service, world.owner) == (1, 2)
    assert len(world.api.sent()) == 1
    assert world.client.hourly["async"].used() == 1


def test_a_search_under_a_service_lock_is_refused_before_anything(world: World) -> None:
    """I-D2: the guard of the paid calls stands before every request of the client."""

    world.api.answer("async", submitted())
    with world.billing(), world.service.db.lock, pytest.raises(RuntimeError, match="db.lock"):
        world.client.submit_deferred([_query()], world.scope())
    assert world.api.sent() == [] and _operations(world.service) == []


def test_without_a_key_paid_operations_wait_and_nothing_is_sent(world: World, caplog: pytest.LogCaptureFixture) -> None:
    world.api.answer("async", submitted())
    _submit(world)
    world.service.settings = world.service.settings.model_copy(update={"discovery_yandex_api_key": ""})
    world.clock.advance(5 * 60)

    with caplog.at_level(logging.WARNING, logger="app.discovery.search_client"):
        assert world.client.poll_due() == {}
        assert world.client.poll_due() == {}

    assert [call.kind for call in world.api.sent()] == ["async"]
    assert caplog.text.count("not_configured") == 1
    assert _operations(world.service)[0]["state"] == "submitted"


# --- the limiters and the breaker ---------------------------------------------------------------


def test_no_more_than_eight_requests_a_second(world: World) -> None:
    world.api.answer("async", *(submitted(f"spp00000000000{number:02d}") for number in range(1, 11)))

    outcomes = _submit(world, *(_query(f"ипотека {number}") for number in range(10)))

    assert [outcome.outcome for outcome in outcomes] == [sc.SUBMITTED] * 10
    # Eight leave at once, the ninth a second after the first; the tenth finds the second's window free.
    assert world.clock.slept == [pytest.approx(1.0)]


def test_the_hours_quota_stops_the_rest_and_gives_their_units_back(world: World) -> None:
    world.client.hourly["async"] = sc.HourlyBudget(3, monotonic=world.clock.monotonic)
    world.api.answer("async", *(submitted(f"spp00000000000{number:02d}") for number in range(1, 6)))

    outcomes = _submit(world, *(_query(f"ипотека {number}") for number in range(5)))

    assert [(outcome.outcome, outcome.code) for outcome in outcomes] == [(sc.SUBMITTED, None)] * 3 + [(sc.NOT_SENT, "hourly_limit")] * 2
    assert _used(world.service, world.owner) == (3, 2)
    assert len(_operations(world.service)) == 3
    world.clock.advance(3600)
    assert world.client.hourly["async"].used() == 0


def test_the_breaker_opens_after_five_failures_and_lets_one_try_after_fifteen_minutes(world: World, caplog: pytest.LogCaptureFixture) -> None:
    """`11` O4.5: five failures in a row -- no request for 15 minutes; then one
    tries, and a success closes it."""

    failure = HTTPError("https://searchapi.invalid", 503, "Unavailable", {}, None)  # type: ignore[arg-type]
    world.api.answer("async", failure)

    outcomes = _submit(world, *(_query(f"ипотека {number}") for number in range(7)))

    assert [outcome.code for outcome in outcomes] == ["http_503"] * 5 + ["breaker_open"] * 2
    assert len(world.api.sent()) == 5
    assert world.client.report()["breakers"]["web"] == "open"
    assert _used(world.service, world.owner) == (5, 2)

    world.clock.advance(15 * 60)
    world.api._queues["async"] = [submitted("spp0000000000098"), submitted("spp0000000000099")]  # noqa: SLF001
    assert world.client.breakers["web"].state() == "half_open"
    outcomes = _submit(world, _query("ипотека 8"), _query("ипотека 9"))
    assert [outcome.outcome for outcome in outcomes] == [sc.SUBMITTED, sc.SUBMITTED]
    assert world.client.breakers["web"].state() == "closed"


def test_half_the_requests_of_ten_minutes_failed_opens_the_breaker() -> None:
    clock = Clock(NIGHT)
    breaker = sc.CircuitBreaker(monotonic=clock.monotonic)
    for number in range(10):
        breaker.record(number % 2 == 0)
        clock.advance(10)
    assert breaker.state() == "open"
    clock.advance(15 * 60)
    assert breaker.allow() is True
    assert breaker.allow() is False
    breaker.record(False)
    assert breaker.state() == "open"


def test_a_breaker_whose_probes_keep_failing_counts_from_when_it_left_closed() -> None:
    """Step DS-3.9: `/readyz` shows, and `ops_check` holds against 30 minutes, how long
    the breaker has not been closed. A failed probe opens it again for a quarter of
    an hour, and counted from that last opening it never looked older than one."""

    clock = Clock(NIGHT)
    breaker = sc.CircuitBreaker(monotonic=clock.monotonic)
    assert breaker.opened_for() is None
    for _ in range(sc.BREAKER_CONSECUTIVE):
        breaker.record(False)
    assert breaker.state() == "open"
    for _ in range(3):
        clock.advance(sc.BREAKER_OPEN_SECONDS)
        assert breaker.allow() is True
        breaker.record(False)
        assert breaker.state() == "open"
    assert breaker.opened_for() == 3 * sc.BREAKER_OPEN_SECONDS
    clock.advance(sc.BREAKER_OPEN_SECONDS)
    assert breaker.allow() is True
    breaker.record(True)
    assert breaker.state() == "closed"
    assert breaker.opened_for() is None


def test_a_poll_does_not_trip_the_breaker(world: World) -> None:
    world.api.answer("async", submitted())
    world.api.answer("operation", URLError("reset"))
    _submit(world)
    for _ in range(6):
        world.clock.advance(150)
        world.client.poll_due()
    assert world.client.breakers["web"].state() == "closed"
    assert _operations(world.service)[0]["state"] == "submitted"


# --- the synchronous search and Wordstat -------------------------------------------------------


def test_a_synchronous_search_is_billed_and_its_results_pass_gate_q6(world: World) -> None:
    xml = results_xml(site(1), {"url": f"https://{EXCLUDED_SITE}/x"}, site(2))
    world.api.answer("sync", sync_answer(xml))

    with world.billing():
        results = world.client.search_sync(_query(), world.scope())

    assert [document.url for document in results.documents] == [site(1)["url"], site(2)["url"]]
    [call] = world.api.sent()
    assert call.url == "https://searchapi.api.cloud.yandex.net/v2/web/search"
    assert (call.max_bytes, call.timeout, call.locks) == (4 * 1024 * 1024, 15, (False, False, False))
    [line] = _ledger(world.service)
    assert (line["model"], line["kind"], line["status"], line["cost_micros"], line["account_id"]) == (
        "web-sync", "search_sync", "ok", 366_000, world.admin,
    )
    assert (_used(world.service, world.owner), _used(world.service, world.owner, mode="sync")) == ((1, 0), (1, 0))
    [query] = _journal(world.service)
    assert (query["channel"], query["outcome"], query["http_status"], query["results"], query["dropped"]) == (
        "search_sync", "sent", 200, 3, 1,
    )


def test_a_synchronous_429_is_failed_without_a_price_and_keeps_its_unit(world: World) -> None:
    world.api.answer("sync", HTTPError("https://searchapi.invalid", 429, "Too Many", {}, None))  # type: ignore[arg-type]

    with world.billing(), pytest.raises(sc.SearchFailed, match="HTTP 429"):
        world.client.search_sync(_query(), world.scope())

    assert [(line["status"], line["cost_micros"]) for line in _ledger(world.service)] == [("failed", None)]
    assert _used(world.service, world.owner, mode="sync") == (1, 0)


def test_nothing_found_is_an_answer_and_another_search_error_is_not(world: World) -> None:
    world.api.answer("sync", sync_answer(results_xml(error=15)), sync_answer(results_xml(error=18)))
    with world.billing():
        assert world.client.search_sync(_query(), world.scope()).documents == ()
        with pytest.raises(sc.SearchFailed, match="search_error:18"):
            world.client.search_sync(_query(), world.scope())


def test_wordstat_top_for_the_plan_of_a_brief_version(world: World) -> None:
    """`GetTop` for step 2.7: the proto's body, the ledger's `wordstat-top` at
    20 ₽ a thousand, three a version of the brief at most."""

    answer = json.dumps(
        {
            "totalCount": "12000",
            "results": [{"phrase": "ипотека казань", "count": "9000"}, {"phrase": "ипотека казань ставки", "count": "800"}],
            "associations": [{"phrase": "ипотечный калькулятор", "count": 300}],
        }
    ).encode()
    world.api.answer("wordstat", answer)
    scope = world.scope(purpose=sc.PURPOSE_PLAN, run_id=None)

    with world.billing():
        top = world.client.wordstat_top("ипотека казань", scope, regions=("43",))
        world.client.wordstat_top("ипотека казань", scope)
        world.client.wordstat_top("ипотека казань", scope)
        with pytest.raises(sc.SearchRefused, match="wordstat_per_brief"):
            world.client.wordstat_top("ипотека казань", scope)

    assert top == sc.WordstatTop(
        12000,
        (sc.WordstatPhrase("ипотека казань", 9000), sc.WordstatPhrase("ипотека казань ставки", 800)),
        (sc.WordstatPhrase("ипотечный калькулятор", 300),),
    )
    first = world.api.sent()[0]
    assert first.url == "https://searchapi.api.cloud.yandex.net/v2/wordstat/topRequests"
    assert first.body == {"phrase": "ипотека казань", "numPhrases": "50", "folderId": FOLDER, "regions": ["43"]}
    assert len(world.api.sent()) == 3
    assert {(line["model"], line["kind"], line["cost_micros"]) for line in _ledger(world.service)} == {("wordstat-top", "wordstat", 20_000)}
    assert _used(world.service, world.owner, kind="wordstat") == (3, 0)
    assert {row["channel"] for row in _journal(world.service)} == {"wordstat"}


def test_wordstat_stops_at_the_owners_ten_a_day(world: World) -> None:
    limits.reserve(world.service.db, world.owner, [limits.Spend(limits.KIND_WORDSTAT, n=10)], timezone="Europe/Moscow", now=NIGHT)
    world.api.answer("wordstat", b'{"results": []}')
    with world.billing(), pytest.raises(limits.SearchLimitReached):
        world.client.wordstat_top("ипотека", world.scope(purpose=sc.PURPOSE_PLAN, run_id=None))
    assert world.api.sent() == []


def test_a_wordstat_request_that_never_left_is_not_sent_and_not_among_the_three(world: World) -> None:
    """I-D6: the connection never opened -- its unit goes back, its row is `not_sent`, and the version
    keeps its three requests."""

    world.api.answer("wordstat", URLError(ConnectionRefusedError(111, "refused")), b'{"results": []}')
    scope = world.scope(purpose=sc.PURPOSE_PLAN, run_id=None)

    with world.billing():
        with pytest.raises(sc.SearchFailed, match="not_sent"):
            world.client.wordstat_top("ипотека казань", scope)
        for _ in range(3):
            world.client.wordstat_top("ипотека казань", scope)
        with pytest.raises(sc.SearchRefused, match="wordstat_per_brief"):
            world.client.wordstat_top("ипотека казань", scope)

    assert [(row["outcome"], row["error"]) for row in _journal(world.service)] == [("not_sent", "URLError")] + [("sent", None)] * 3
    assert len(world.api.sent("wordstat")) == 4
    assert _used(world.service, world.owner, kind="wordstat") == (3, 1)
    assert [(line["status"], line["cost_micros"]) for line in _ledger(world.service)] == [("failed", None)] + [("ok", 20_000)] * 3


def test_a_wordstat_request_that_may_have_left_counts_among_the_three(world: World) -> None:
    """No answer after the request was written: it may have been taken and paid for -- its unit and its
    place among the three stay spent, and the fourth is refused before the network."""

    world.api.answer("wordstat", TimeoutError("timed out"))
    scope = world.scope(purpose=sc.PURPOSE_PLAN, run_id=None)

    with world.billing():
        for _ in range(3):
            with pytest.raises(sc.SearchFailed, match="TimeoutError"):
                world.client.wordstat_top("ипотека казань", scope)
        with pytest.raises(sc.SearchRefused, match="wordstat_per_brief"):
            world.client.wordstat_top("ипотека казань", scope)

    assert [(row["outcome"], row["error"]) for row in _journal(world.service)] == [("sent", "TimeoutError")] * 3
    assert len(world.api.sent("wordstat")) == 3
    assert _used(world.service, world.owner, kind="wordstat") == (3, 0)


def test_the_row_of_a_wordstat_request_decides_the_third(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two threads past the count at once, or a process before a restart: the row is written by one
    conditional `INSERT`, so a fourth is never sent; the loser gives back its unit, its hour and its try."""

    world.api.answer("wordstat", b'{"results": []}')
    scope = world.scope(purpose=sc.PURPOSE_PLAN, run_id=None)
    with world.billing():
        for _ in range(3):
            world.client.wordstat_top("ипотека казань", scope)
        # The count that comes first, before any reservation, saw room.
        monkeypatch.setattr(world.client, "_wordstat_asked", lambda _scope: 0)
        with pytest.raises(sc.SearchRefused, match="wordstat_per_brief"):
            world.client.wordstat_top("ипотека казань", scope)

    assert len(world.api.sent("wordstat")) == 3 and len(_journal(world.service)) == 3
    assert _used(world.service, world.owner, kind="wordstat") == (3, 1)
    assert world.client.hourly["wordstat"].used() == 3
    assert world.client.breakers["wordstat"].state() == "closed"


# --- the canary of period, the parsers -----------------------------------------------------------


def test_the_canary_of_period_trips_when_the_window_does_not_act(world: World, caplog: pytest.LogCaptureFixture) -> None:
    """`04` §1.1: with `PERIOD_DAY`, more than 5 % of the dated documents older
    than a day (and three hours) say the window did not act."""

    fresh = [site(number, modtime="20261012T230000") for number in range(1, 9)]
    old = [site(number, modtime="20261009T120000") for number in range(9, 13)]
    world.api.answer("sync", sync_answer(results_xml(*fresh, *old)), sync_answer(results_xml(*fresh, *fresh[:4])))

    with caplog.at_level(logging.WARNING, logger="app.discovery.search_client"), world.billing():
        world.client.search_sync(_query(), world.scope())
        world.client.search_sync(_query(), world.scope())

    assert "the canary of period tripped: 4 of 12 dated results" in caplog.text
    assert world.client.report()["canary"] == {"checked": 2, "tripped": 1, "last": "ok"}


def test_the_canary_needs_ten_dated_documents_and_a_window() -> None:
    few = sc.parse_results(results_xml(site(1, modtime="20200101T000000")))
    assert sc.period_canary(few, "PERIOD_DAY", asked_at=NIGHT).status == "too_few"
    assert sc.period_canary(few, "PERIOD_ALL_TIME", asked_at=NIGHT).status == "not_applicable"


def test_the_parser_keeps_bounded_strings_and_web_addresses_only() -> None:
    xml = results_xml(
        site(1, title="З" * 900),
        {"url": "javascript:alert(1)", "domain": "x"},
        {"url": "https://news-3.example.ru/a b"},
        site(4, modtime="garbage"),
    )
    results = sc.parse_results(xml)
    assert [document.position for document in results.documents] == [1, 2]
    assert len(results.documents[0].title) == sc.TITLE_MAX_CHARS
    assert results.documents[1].modtime is None
    assert results.response_date == "2026-10-13T02:05:00"
    with pytest.raises(sc.ResultsUnreadable):
        sc.parse_results(b"<html>not a search</html>")
    with pytest.raises(sc.ResultsUnreadable):
        sc.decode_raw_data("not base64 at all!")


def test_a_query_is_what_the_proto_allows() -> None:
    with pytest.raises(ValueError, match="1 to 400"):
        sc.SearchQuery("x" * 401)
    with pytest.raises(ValueError, match="groups_on_page"):
        sc.SearchQuery("ипотека", groups_on_page=101)
    with pytest.raises(ValueError, match="search_type"):
        sc.SearchQuery("ипотека", search_type="SEARCH_TYPE_XX")
    with pytest.raises(ValueError, match="period"):
        sc.SearchQuery("ипотека", period="WITHIN_1_DAY")
    with pytest.raises(ValueError, match="run"):
        sc.SearchScope("acct", SLUG, 1, CATALOGUE.version, sc.PURPOSE_RUN)
    query = sc.SearchQuery("  ипотека   site:news-1.example.ru  ", group_mode="GROUP_MODE_FLAT", region="43", fix_typo_mode="FIX_TYPO_MODE_OFF")
    body = query.body(FOLDER)
    assert body["query"] == {
        "searchType": "SEARCH_TYPE_RU",
        "queryText": "ипотека site:news-1.example.ru",
        "familyMode": "FAMILY_MODE_STRICT",
        "fixTypoMode": "FIX_TYPO_MODE_OFF",
        "page": "0",
    }
    assert (body["region"], body["groupSpec"]["groupMode"]) == ("43", "GROUP_MODE_FLAT")
    with pytest.raises(ValueError, match="plan"):
        sc.SearchQuery("ипотека", plan={"origin": "the brief of the topic, word for word"})
    planned = sc.SearchQuery("ипотека", plan={"origin": "model", "kind": "aspect"})
    assert planned.plan == {"origin": "model", "kind": "aspect"} and "plan" not in json.dumps(planned.body(FOLDER))


def test_the_values_of_a_request_are_the_protos() -> None:
    """The enums of `yandex/cloud/searchapi/v2` as checked against `yandex-cloud/cloudapi` (master
    `5978476`, 2026-10-12): `search_query.proto` (`d93b73f`) and `search_service.proto` (`7b03fe9`).
    The policy's rules and the query plan name them the same way."""

    assert set(sc.SEARCH_TYPES) == {"SEARCH_TYPE_RU", "SEARCH_TYPE_TR", "SEARCH_TYPE_COM", "SEARCH_TYPE_KK", "SEARCH_TYPE_BE", "SEARCH_TYPE_UZ"}
    assert set(sc.FAMILY_MODES) == {"FAMILY_MODE_NONE", "FAMILY_MODE_MODERATE", "FAMILY_MODE_STRICT"}
    assert set(sc.FIX_TYPO_MODES) == {"FIX_TYPO_MODE_ON", "FIX_TYPO_MODE_OFF"}
    assert set(sc.SORT_MODES) == {"SORT_MODE_BY_RELEVANCE", "SORT_MODE_BY_TIME"}
    assert set(sc.GROUP_MODES) == {"GROUP_MODE_FLAT", "GROUP_MODE_DEEP"}
    assert set(sc.PERIODS) == {"PERIOD_ALL_TIME", "PERIOD_DAY", "PERIOD_2_WEEKS", "PERIOD_MONTH"}
    assert set(sc.LOCALIZATIONS) == {f"LOCALIZATION_{code}" for code in ("RU", "UK", "BE", "KK", "TR", "EN")}
    rules = CATALOGUE.search
    assert rules.ru_search_type in sc.SEARCH_TYPES and rules.family_mode in sc.FAMILY_MODES
    assert set(rules.windows) <= set(sc.PERIODS)


def test_a_rate_limiter_gives_each_request_its_slot() -> None:
    clock = Clock(NIGHT)
    limiter = sc.RateLimiter(2, monotonic=clock.monotonic, sleep=clock.sleep)
    waits = [limiter.wait() for _ in range(5)]
    assert waits == [0.0, 0.0, pytest.approx(1.0), 0.0, pytest.approx(1.0)]
