"""The plan of L2 handed to the Search API client: the way from step DS-2.7 into step DS-2.6, no network.

A brief in force; its plan -- the model's queries with one a gate of the plan
stops, Wordstat through the client --; the plan sent to the deferred search as
a run sends it, the plain queries and then the `site:` ones. What this holds:

- every request leaves with its operation written in `submitting` and no id,
  and the operation is `submitted` with the provider's id from the answer;
- the request is the plan's: the words with the code's operators, the window,
  the type of the search, the family filter, the grouping, the typo mode --
  and nothing the plan did not set is put in by default;
- the journal has one row a query: the one the plan's gates stopped (the
  plan's row), each one sent (the client's row, with the gates' answer and the
  plan's origin and kind), each Wordstat request (the client's) -- and every
  word of it is the journal's vocabulary (`app/discovery/journal.py`);
- the owner's day holds a unit for each request sent;
- the ledger bills the run's payer: the run's searches and its model call under
  the run, Wordstat under the plan of the version.

The doubles are the two steps' own: DeepSeek of `test_planner.py`, the Search
API of `test_search_client.py`. The register entry is the invented one of
`test_planner.py`.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any

import pytest

from app.config import Settings
from app.discovery import journal, limits, modes
from app.discovery.paid import discovery_billing
from app.discovery.planner import QueryPlanner
from app.discovery.policy.catalogue import CATALOGUE
from app.discovery.search_client import BLOCKED, CODE_QUERY_BLOCKED, SUBMITTED, SearchClient
from app.service import AINewsService
from tests._topic_policy import add_moderator, discovery_service, ledger_rows
from tests.discovery.test_planner import GOOD_QUERIES, SLUG, _registered, answering, demand_of, in_force, plan_answer, query
from tests.discovery.test_search_client import NIGHT, Call, Clock, FakeApi, submitted

RUN = "3c9a1f2e-7b4d-4e6a-8f0c-1d2b3a4c5e6f"
STOPPED = "скачать книгу вымышленного союза"


@dataclass
class Wired:
    service: AINewsService
    owner: str
    admin: str
    api: FakeApi

    def planner(self, answer: Any) -> QueryPlanner:
        """The service's own way to Wordstat, with the stand-in of DeepSeek."""

        return QueryPlanner(self.service, wordstat=self.service.query_planner.wordstat, transport=answering(answer), freshness=lambda: ())

    def billing(self):
        """A step of the run: the platform pays for the shadow, its month checked at the claim (plan §5)."""

        return discovery_billing(self.service, self.owner, payer=self.admin, budget=False)


@pytest.fixture()
def wired(settings: Settings) -> Wired:
    service = discovery_service(settings)
    owner = add_moderator(service, "editor.wire")
    admin = str(service.admin_account_id)
    modes.store_switch(service, True, by="test")
    modes.store_mode(service, owner, modes.MODE_SHADOW, by="test")
    _registered(service)
    in_force(service, owner)
    # The run, claimed with the platform paying for the shadow (plan §2.6, I-D8).
    stamp = NIGHT.isoformat()
    service.db.conn.execute(
        "INSERT INTO discovery_runs(run_id, account_id, payer_account_id, mode, post_date, topic_slug, brief_version, "
        "policy_version, state, created_at, updated_at) VALUES(?, ?, ?, 'shadow', '2026-10-13', ?, 1, ?, 'collecting', ?, ?)",
        (RUN, owner, admin, SLUG, CATALOGUE.version, stamp, stamp),
    )
    service.db.conn.commit()
    clock = Clock(NIGHT)
    api = FakeApi(service)
    service.search_client = SearchClient(
        service, post_bytes=api.post, get_bytes=api.get, clock=clock, monotonic=clock.monotonic, sleep=clock.sleep,
        freshness=lambda: (),
    )
    api.answer("wordstat", _wordstat)
    return Wired(service, owner, admin, api)


def _rows(service: AINewsService, table: str) -> list[dict[str, Any]]:
    with service.db.lock:
        rows = service.db.conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
    return [dict(row) for row in rows]


def _wordstat(call: Call) -> bytes:
    results = [{"phrase": phrase, "count": "100"} for phrase in demand_of(call.body["phrase"])]
    return json.dumps({"totalCount": "400", "results": results}, ensure_ascii=False).encode("utf-8")


def test_a_plan_goes_to_the_deferred_search_with_one_row_a_query(wired: Wired) -> None:
    service, owner, admin, api = wired.service, wired.owner, wired.admin, wired.api
    seen: list[tuple[str, str | None, str | None]] = []

    def accepted(call: Call) -> bytes:
        # What the database says at the moment the request is on the wire.
        operation = _rows(service, "discovery_operations")[-1]
        row = next(row for row in _rows(service, "discovery_queries") if row["id"] == operation["query_id"])
        seen.append((operation["state"], operation["operation_id"], row["query_text"]))
        return submitted(f"spp{len(seen):013d}")

    api.answer("async", accepted)

    plan = wired.planner(plan_answer(*GOOD_QUERIES[:11], query(STOPPED), GOOD_QUERIES[11])).plan(
        owner, SLUG, actor="scheduler", payer=admin, budget=False, run_id=RUN
    )
    with wired.billing():
        plain = service.search_client.submit_deferred(plan.search_queries(), plan.search_scope())
        sites = service.search_client.submit_deferred(plan.search_queries(site=True), plan.search_scope())

    planned = [*plan.queries, *plan.site_queries]
    assert plan.path == "model" and plan.blocked == ("Q3a:material_near_name",) and plan.wordstat_calls == 3
    assert len(plan.queries) == 12 and len(plan.site_queries) == 2
    # The row before the request, the id from the answer (I-D9).
    assert seen == [("submitting", None, item.query_text) for item in planned]
    assert [outcome.outcome for outcome in (*plain, *sites)] == [SUBMITTED] * len(planned)
    operations = _rows(service, "discovery_operations")
    assert [row["state"] for row in operations] == ["submitted"] * len(planned)
    assert len({row["operation_id"] for row in operations}) == len(planned)
    assert {(row["account_id"], row["payer_account_id"], row["run_id"], row["purpose"]) for row in operations} == {
        (owner, admin, RUN, "run"),
    }

    # The request is the plan's.
    bodies = [call.body for call in api.sent("async")]
    assert [body["query"]["queryText"] for body in bodies] == [item.query_text for item in planned]
    for body, item in zip(bodies, planned, strict=True):
        assert body["period"] == item.params["period"] == "PERIOD_DAY"
        assert body["query"]["searchType"] == item.params["searchType"]
        assert body["query"]["familyMode"] == item.params["familyMode"] == "FAMILY_MODE_STRICT"
        assert body["query"]["fixTypoMode"] == item.params["fixTypoMode"]
        assert body["groupSpec"]["groupMode"] == item.params["groupMode"]
    assert all(body["query"]["queryText"].startswith("site:") for body in bodies[len(plan.queries):])

    # One row of the journal a query, with nothing of the plan's gates lost.
    rows = _rows(service, "discovery_queries")
    searches = [row for row in rows if row["channel"] == journal.CHANNEL_SEARCH_DEFERRED]
    assert [(row["query_text"], row["outcome"]) for row in searches] == [(STOPPED, "blocked")] + [
        (item.query_text, "sent") for item in planned
    ]
    for row, item in zip(searches[1:], planned, strict=True):
        gates = json.loads(row["gates_json"])
        assert {gate: entry for gate, entry in gates.items() if gate in item.gates} == dict(item.gates)
        assert gates["plan"] == {"origin": item.origin, "kind": item.kind} and gates["registers"] == {"stale": []}
        assert (row["run_id"], row["purpose"], row["http_status"]) == (RUN, "run", 200) and row["operation_id"]
    stopped = json.loads(searches[0]["gates_json"])
    assert stopped["Q3a"]["outcome"] == "block" and stopped["plan"] == {"origin": "model", "kind": "aspect"}
    demand = [row for row in rows if row["channel"] == journal.CHANNEL_WORDSTAT]
    assert [(row["outcome"], row["purpose"], row["run_id"]) for row in demand] == [("sent", "plan", RUN)] * 3
    assert len(rows) == len(searches) + len(demand)
    assert {row["kind"] for row in rows} == {journal.KIND_QUERY}
    assert {row["gate_mode"] for row in rows} == {journal.GATE_MODE_ENFORCE}

    # The owner's day: a unit for each request sent.
    used = limits.used_today(service.db, owner, timezone=service.settings.timezone, now=NIGHT)
    assert (used["search"], used["wordstat"]) == (len(planned), 3)

    # The ledger: the run's payer on every row, every row priced.
    lines = ledger_rows(service)
    assert {line["account_id"] for line in lines} == {admin}
    assert all(line["cost_micros"] is not None for line in lines)
    assert Counter((line["kind"], line["owner_kind"], line["owner_id"]) for line in lines) == {
        ("search_submit", "discovery_run", RUN): len(planned),
        ("query_plan", "discovery_run", RUN): 1,
        ("wordstat", "query_plan", f"{owner}:{SLUG}:1"): 3,
    }


def test_a_planned_query_without_its_window_is_stopped_at_the_client(wired: Wired) -> None:
    """No default stands in for what the plan did not set: the client's gates Q3(e) and Q4 stop the query,
    one row of the journal says so, and nothing leaves or is reserved."""

    service = wired.service
    plan = wired.planner(plan_answer(*GOOD_QUERIES)).plan(
        wired.owner, SLUG, actor="scheduler", payer=wired.admin, budget=False, run_id=RUN, use_model=False
    )
    bare = replace(plan.queries[0], params={"searchType": "SEARCH_TYPE_RU"})

    with wired.billing():
        [outcome] = service.search_client.submit_deferred([bare.search_query()], plan.search_scope())

    assert (outcome.outcome, outcome.code) == (BLOCKED, CODE_QUERY_BLOCKED)
    assert wired.api.sent() == [] and _rows(service, "discovery_operations") == []
    [row] = _rows(service, "discovery_queries")
    gates = json.loads(row["gates_json"])
    assert (row["channel"], row["outcome"], row["query_text"]) == ("search_deferred", "blocked", bare.query_text)
    assert gates["Q3e"] == {"outcome": "block", "reason": "no_window"} and gates["Q4"]["outcome"] == "block"
    assert limits.used_today(service.db, wired.owner, timezone=service.settings.timezone, now=NIGHT).get("search", 0) == 0
