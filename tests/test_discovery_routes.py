"""The routes of Discovery v2 (`app/api/discovery.py`, step DS-1.7; change `topic-brief-v1`).

- **The switch.** `DISCOVERY_ENABLED=false` closes every route of v2 with
  `409 discovery_disabled` after its gate; the journals of the policy and the
  acceptance of a synchronisation stay open. In the owner's effective mode
  `off` the cabinet is hidden and a parse is refused without a call.
- **The owner.** A parse gives the card and a verdict the moderator may read --
  never the votes, `rationale_admin` or the words the dictionaries matched; a
  refusal names its category and number, never the input; a saved version is
  the owner's, another owner's is `404 not_found`.
- **The administrator.** The queue, the decision with conditions, «Отказ
  верен» and «Отказ ошибочен», the modes -- `live` refused to everybody until
  step 4.4b --, the switch, the journals, the acceptance of a refused
  synchronisation: a named administrator only, never a moderator and never the
  operations token. Every decision is in the security journal under keys
  `_sanitize_payload` keeps.
- **Disputes** (POL-06): one per refusal, three a month, 90 days at most, never
  another owner's; an overturned refusal brings the same description back «на
  одобрении», a final category never.
- **The pause** (POL-08, R-D21): five refusals of an owner's input within a day
  pause a parse and a save for a day from the fifth, before any call; the
  counters of refusals and disputes are each owner's own.

The voices are stand-ins (`tests/_topic_policy.py`, `tests/test_topic_brief.py`);
nothing reaches a network.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.discovery import discovery_available
from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.discovery import modes
from app.discovery.brief import BriefDesk, check_brief
from app.discovery.disputes import DISPUTES_PER_MONTH, DisputeDesk
from app.discovery.policy import decisions as journal
from app.discovery.policy import registers as store
from app.discovery.policy.catalogue import CATALOGUE
from app.discovery.policy.topic_level import TopicLevel
from app.discovery.refusal_pause import REFUSALS_PER_DAY, paused_until
from app.moderation_api import build_app
from app.service import AINewsService
from app.time_utils import utc_now_naive
from tests._topic_policy import chat_bytes, discovery_service, forbidden, ledger_rows, restricted, verdict_answer
from tests.test_auth_matrix import _all_routes
from tests.test_policy_register_sync import _entry, _snapshot
from tests.test_topic_brief import ALLOWED, HOUSING, RESTRICTED, Voices, brief_answer

PASSWORD = "discovery-routes-pass-01"
SECRET_RATIONALE = "Внутреннее обоснование только для администратора"
NON_FINAL = forbidden(9)
FINAL = forbidden(1)
REFUSING = verdict_answer("forbidden", [NON_FINAL], rationale=SECRET_RATIONALE)

# The routes of the policy itself: the registers and the gates of GNews work
# before v2 does (plan §6, wave 1), so these never answer `discovery_disabled`.
POLICY_ROUTES = {
    ("GET", "/api/admin/discovery/decisions"),
    ("GET", "/api/admin/discovery/registers"),
    ("POST", "/api/admin/discovery/registers/runs/{run_id}/accept"),
    ("GET", "/api/admin/discovery/queries"),
    # The publisher's refusal (step DS-2.8): `/bot` promises it before v2 is on.
    ("POST", "/api/admin/discovery/publisher-refusals"),
}


def _signed(app, sign_in, login: str, password: str) -> TestClient:
    client = TestClient(app)
    sign_in(client, login, password)
    return client


def _moderator(service: AINewsService, login: str) -> str:
    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id,
        login=login,
        role=ROLE_MODERATOR,
        password_hash=hash_password(PASSWORD),
        email=f"{login}@ainewsdesk.ru",
    )
    return account_id


def _desk(service: AINewsService, sign_in, voices: Voices) -> SimpleNamespace:
    level = TopicLevel(service, transport=voices, freshness=lambda: ())
    service.topic_level = level
    service.briefs = BriefDesk(service, topic_level=level, shuffle=lambda items: items.reverse())
    app = build_app(settings=service.settings, service=service)
    one = _moderator(service, "editor.one")
    two = _moderator(service, "editor.two")
    return SimpleNamespace(
        service=service,
        app=app,
        voices=voices,
        admin=SimpleNamespace(
            account_id=service.admin_account_id,
            client=_signed(app, sign_in, service.settings.moderator_login, service.settings.moderator_password),
        ),
        one=SimpleNamespace(account_id=one, client=_signed(app, sign_in, "editor.one", PASSWORD)),
        two=SimpleNamespace(account_id=two, client=_signed(app, sign_in, "editor.two", PASSWORD)),
        anonymous=TestClient(app),
        token={"X-Moderator-Token": service.settings.moderator_token},
    )


@pytest.fixture()
def desk(settings, sign_in) -> SimpleNamespace:
    return _desk(discovery_service(settings), sign_in, Voices())


def _shadow(service: AINewsService, *owners: str) -> None:
    modes.store_switch(service, True, by="test")
    for owner in owners:
        modes.store_mode(service, owner, modes.MODE_SHADOW, by="test")


def _events(service: AINewsService, event_type: str) -> list[dict[str, Any]]:
    rows = service.db.conn.execute(
        "SELECT * FROM security_events WHERE event_type = ? ORDER BY id", (event_type,)
    ).fetchall()
    return [{**dict(row), "payload": json.loads(row["payload_json"])} for row in rows]


def _fields(**changes: Any) -> dict[str, Any]:
    fields, _notes = check_brief(brief_answer(**changes), HOUSING, level="topic")
    return fields


def _save(client: TestClient, *, slug: str = "housing", level: str = "topic", **changes: Any):
    return client.post(
        "/api/moderation/discovery/briefs",
        json={"level": level, "topic_slug": slug, "source_text": HOUSING, "fields": _fields(**changes)},
    )


def _refusal(service: AINewsService, owner: str, code: str = NON_FINAL, *, now: datetime | None = None, kind: str = journal.KIND_TOPIC) -> str:
    return journal.record_decision(
        service.db,
        account_id=owner,
        kind=kind,
        trigger=journal.TRIGGER_PARSE,
        outcome="refused",
        actor="moderator:editor.one",
        topic_slug="housing",
        tier="forbidden",
        primary_code=code,
        codes=[code],
        input_text=HOUSING,
        keep_input=True,
        now=now,
    )


# --- the switch ---------------------------------------------------------------------------------


def _depends_on(dependant, call) -> bool:
    return any(sub.call is call or _depends_on(sub, call) for sub in dependant.dependencies)


def test_every_route_of_v2_waits_for_discovery_enabled_and_the_policy_routes_do_not(desk) -> None:
    routes = {
        (method, route.path): route
        for route in _all_routes(desk.app)
        if route.path.startswith(("/api/moderation/discovery", "/api/admin/discovery"))
        for method in route.methods
    }

    # 21 with the six routes of a topic's catalogue (step DS-2.8): read, add, reject,
    # exclude a site, cancel the exclusion, rebuild. 22 with the publisher's refusal.
    # 26 with the shadow's comparison (step DS-3.8b): read, mark, rate, and the
    # administrator's summary of gate G-S3.
    assert len(routes) == 26
    assert POLICY_ROUTES <= set(routes)
    for key, route in sorted(routes.items()):
        assert _depends_on(route.dependant, discovery_available) is (key not in POLICY_ROUTES), key


def test_with_discovery_disabled_every_route_of_v2_answers_so_after_its_gate(settings, sign_in) -> None:
    desk = _desk(discovery_service(settings, discovery_enabled=False), sign_in, Voices())
    parse = {"level": "topic", "topic_slug": "housing", "source_text": HOUSING}

    assert desk.anonymous.get("/api/moderation/discovery").status_code == 401
    for response in (
        desk.one.client.get("/api/moderation/discovery"),
        desk.one.client.post("/api/moderation/discovery/briefs/parse", json=parse),
        desk.admin.client.get("/api/admin/discovery/queue"),
        desk.admin.client.put("/api/admin/discovery/switch", json={"enabled": True}),
    ):
        assert (response.status_code, response.json()["code"]) == (409, "discovery_disabled")
    assert desk.voices.requests == []
    for path in ("/api/admin/discovery/decisions", "/api/admin/discovery/registers", "/api/admin/discovery/queries"):
        assert desk.admin.client.get(path).status_code == 200, path


def test_in_off_the_cabinet_is_hidden_and_a_parse_costs_nothing(desk) -> None:
    overview = desk.one.client.get("/api/moderation/discovery")
    refused = desk.one.client.post(
        "/api/moderation/discovery/briefs/parse", json={"level": "topic", "topic_slug": "housing", "source_text": HOUSING}
    )

    assert overview.status_code == 200
    assert overview.json()["available"] is False and overview.json()["mode"] == "off"
    assert "topics" not in overview.json()
    assert (refused.status_code, refused.json()["code"]) == (409, "discovery_off")
    assert desk.voices.requests == [] and ledger_rows(desk.service) == []
    assert journal.journal_rows(desk.service.db) == []


# --- the owner ----------------------------------------------------------------------------------


def test_a_parse_gives_the_card_and_never_the_votes(desk) -> None:
    _shadow(desk.service, desk.one.account_id)
    desk.voices.vote = chat_bytes(verdict_answer("restricted", [restricted(1)], rationale=SECRET_RATIONALE))

    response = desk.one.client.post(
        "/api/moderation/discovery/briefs/parse", json={"level": "topic", "topic_slug": "housing", "source_text": HOUSING}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["draft"]["fields"]["label_ru"] == "Рынок жилья Казани"
    assert body["draft"]["parsed_by"] == "model" and body["draft"]["channel_mix"] == "both"
    verdict = body["verdict"]
    assert (verdict["status"], verdict["wait"], verdict["category"]["code"]) == ("pending", "category", restricted(1))
    assert verdict["conditions"] and verdict["decision_id"] is None
    assert SECRET_RATIONALE not in response.text
    assert "votes" not in response.text and "rationale_admin" not in response.text


def test_a_refused_parse_names_the_category_and_its_number_never_the_words(desk) -> None:
    _shadow(desk.service, desk.one.account_id)
    desk.voices.vote = chat_bytes(REFUSING)

    response = desk.one.client.post(
        "/api/moderation/discovery/briefs/parse", json={"level": "topic", "topic_slug": "housing", "source_text": HOUSING}
    )

    assert (response.status_code, response.json()["code"]) == (422, "topic_refused")
    refusal = response.json()["refusal"]
    assert refusal["category"] == NON_FINAL and refusal["decision_id"]
    assert refusal["reason_ru"] == CATALOGUE.category(NON_FINAL).reason_ru
    assert "Казани" not in response.text and SECRET_RATIONALE not in response.text


def test_a_saved_version_is_its_owners_and_anothers_does_not_exist(desk) -> None:
    _shadow(desk.service, desk.one.account_id, desk.two.account_id)

    saved = _save(desk.one.client)
    niche = desk.one.client.post(
        "/api/moderation/discovery/briefs",
        json={"level": "niche", "source_text": HOUSING, "fields": _fields()},
    )

    assert saved.status_code == 200, saved.text
    assert saved.json()["version"]["state"] == "active" and saved.json()["version"]["verdict"]["status"] == "allowed"
    assert niche.status_code == 200 and niche.json()["version"]["topic_slug"] == "@niche"
    own = desk.one.client.get("/api/moderation/discovery/briefs/housing")
    assert own.status_code == 200 and [entry["version"] for entry in own.json()["history"]] == [1]
    assert desk.one.client.get("/api/moderation/discovery/briefs/%40niche").json()["level"] == "niche"
    for response in (
        desk.two.client.get("/api/moderation/discovery/briefs/housing"),
        desk.two.client.get("/api/moderation/discovery/briefs/housing", params={"owner": desk.one.account_id}),
    ):
        assert (response.status_code, response.json()["code"]) == (404, "not_found")
    by_owner = desk.admin.client.get("/api/moderation/discovery/briefs/housing", params={"owner": desk.one.account_id})
    assert by_owner.status_code == 200
    overview = desk.one.client.get("/api/moderation/discovery").json()
    assert overview["niche"]["topic_slug"] == "@niche"
    assert [card["topic_slug"] for card in overview["topics"]] == ["housing"]
    assert overview["topics"][0]["goes_out"] is True
    assert desk.two.client.get("/api/moderation/discovery").json()["topics"] == []


def test_a_field_past_its_limit_is_refused_with_its_code(desk) -> None:
    _shadow(desk.service, desk.one.account_id)

    response = desk.one.client.post(
        "/api/moderation/discovery/briefs",
        json={"level": "topic", "topic_slug": "housing", "source_text": HOUSING, "fields": {**_fields(), "scope_ru": "с" * 201}},
    )
    too_long = desk.one.client.post(
        "/api/moderation/discovery/briefs/parse", json={"level": "topic", "topic_slug": "housing", "source_text": "ы" * 2001}
    )

    assert (response.status_code, response.json()["code"]) == (422, "brief_invalid")
    assert (too_long.status_code, too_long.json()["code"]) == (422, "brief_invalid")
    assert desk.voices.requests == []


def test_the_save_keeps_what_the_parse_found_of_instructions(desk) -> None:
    """L7, D7: the card sends the fields back, and the person could clear the
    model's flag -- the save reads it from the parse of the same input."""

    _shadow(desk.service, desk.one.account_id)
    desk.voices._briefs = [chat_bytes(brief_answer(instructions_ignored=True))]

    parsed = desk.one.client.post(
        "/api/moderation/discovery/briefs/parse", json={"level": "topic", "topic_slug": "housing", "source_text": HOUSING}
    )
    fields = parsed.json()["draft"]["fields"]
    assert fields["instructions_ignored"] is True and parsed.json()["verdict"]["status"] == "pending"

    saved = desk.one.client.post(
        "/api/moderation/discovery/briefs",
        json={"level": "topic", "topic_slug": "housing", "source_text": HOUSING, "fields": {**fields, "instructions_ignored": False}},
    )

    version = saved.json()["version"]
    assert (version["state"], version["verdict"]["status"]) == ("pending_approval", "pending")
    assert version["brief"]["instructions_ignored"] is True


# --- the administrator: the queue and the decisions ---------------------------------------------


def test_the_queue_and_the_decisions_are_a_named_administrators(desk) -> None:
    _shadow(desk.service, desk.one.account_id)
    _save(desk.one.client)
    desk.voices.vote = chat_bytes(verdict_answer("restricted", [restricted(1)], rationale=SECRET_RATIONALE))
    pending = _save(desk.one.client, scope_ru="Новостройки и ипотека Казани").json()["version"]
    assert pending["state"] == "pending_approval"

    assert desk.one.client.get("/api/admin/discovery/queue").status_code == 403
    token = desk.anonymous.get("/api/admin/discovery/queue", headers=desk.token)
    assert (token.status_code, token.json()["detail"]) == (403, "a signed-in account is required")
    queue = desk.admin.client.get("/api/admin/discovery/queue").json()
    (item,) = queue["items"]
    assert item["kind"] == "brief" and item["owner"]["login"] == "editor.one"
    assert item["version"]["decision"]["votes"][0]["rationale_admin"] == SECRET_RATIONALE
    assert item["in_force"]["version"] == 1
    assert {"field": "scope_ru", "before": item["in_force"]["brief"]["scope_ru"], "after": "Новостройки и ипотека Казани"} in item["changes"]

    path = f"/api/admin/discovery/briefs/{desk.one.account_id}/housing/2/decision"
    silent = desk.admin.client.post(path, json={"decision": "reject"})
    assert (silent.status_code, silent.json()["code"]) == (422, "comment_required")
    assert desk.one.client.post(path, json={"decision": "approve"}).status_code == 403
    approved = desk.admin.client.post(path, json={"decision": "approve", "conditions": ["ru_only"]})

    assert approved.status_code == 200, approved.text
    assert approved.json()["version"]["state"] == "active"
    (event,) = _events(desk.service, "topic_brief_decided")
    assert event["target_account_id"] == desk.one.account_id
    assert event["payload"] == {
        "topic": "housing", "version": 2, "decision": "approve", "category": restricted(1), "conditions": ["ru_only"],
    }
    again = desk.admin.client.post(path, json={"decision": "approve"})
    assert (again.status_code, again.json()["code"]) == (409, "brief_not_pending")
    card = desk.one.client.get("/api/moderation/discovery/briefs/housing").json()
    assert card["in_force"] == 2 and card["newest"]["verdict"]["conditions"][0]["code"] == "ru_only"


def test_a_returned_version_carries_the_administrators_comment_to_its_moderator(desk) -> None:
    _shadow(desk.service, desk.one.account_id)
    desk.voices.vote = chat_bytes(RESTRICTED)
    _save(desk.one.client)

    returned = desk.admin.client.post(
        f"/api/admin/discovery/briefs/{desk.one.account_id}/housing/1/decision",
        json={"decision": "needs_changes", "comment": "Уточните географию"},
    )

    assert returned.status_code == 200
    newest = desk.one.client.get("/api/moderation/discovery").json()["topics"][0]["newest"]
    assert (newest["state"], newest["admin_comment"]) == ("needs_changes", "Уточните географию")


# --- disputes -----------------------------------------------------------------------------------


def test_a_dispute_is_one_per_refusal_three_a_month_and_never_anothers(desk) -> None:
    _shadow(desk.service, desk.one.account_id, desk.two.account_id)
    refusals = [_refusal(desk.service, desk.one.account_id) for _ in range(DISPUTES_PER_MONTH + 1)]
    old = _refusal(desk.service, desk.one.account_id, now=utc_now_naive() - timedelta(days=91))

    first = desk.one.client.post("/api/moderation/discovery/disputes", json={"decision_id": refusals[0], "comment": "это история"})
    twice = desk.one.client.post("/api/moderation/discovery/disputes", json={"decision_id": refusals[0]})
    foreign = desk.two.client.post("/api/moderation/discovery/disputes", json={"decision_id": refusals[1]})
    expired = desk.one.client.post("/api/moderation/discovery/disputes", json={"decision_id": old})

    assert first.status_code == 200, first.text
    assert first.json()["dispute"]["state"] == "open" and first.json()["dispute"]["category"]["code"] == NON_FINAL
    assert (twice.status_code, twice.json()["code"]) == (409, "dispute_exists")
    assert (foreign.status_code, foreign.json()["code"]) == (404, "not_found")
    assert (expired.status_code, expired.json()["code"]) == (409, "dispute_expired")
    for refusal in refusals[1:DISPUTES_PER_MONTH]:
        assert desk.one.client.post("/api/moderation/discovery/disputes", json={"decision_id": refusal}).status_code == 200
    limit = desk.one.client.post("/api/moderation/discovery/disputes", json={"decision_id": refusals[-1]})
    assert (limit.status_code, limit.json()["code"]) == (409, "dispute_limit")
    usage = desk.one.client.get("/api/moderation/discovery").json()["dispute_usage"]
    assert usage["used"] == DISPUTES_PER_MONTH and usage["next_from"]
    event = _events(desk.service, "topic_disputed")[0]
    assert event["payload"]["refusal"] == refusals[0] and event["payload"]["category"] == NON_FINAL
    assert "comment" not in event["payload"]


def test_a_final_category_has_only_refusal_stands(desk) -> None:
    _shadow(desk.service, desk.one.account_id)
    refusal = _refusal(desk.service, desk.one.account_id, FINAL)
    dispute = desk.one.client.post("/api/moderation/discovery/disputes", json={"decision_id": refusal}).json()["dispute"]

    queued = desk.admin.client.get("/api/admin/discovery/queue").json()["items"]
    path = f"/api/admin/discovery/disputes/{dispute['dispute_id']}/decision"
    overturn = desk.admin.client.post(path, json={"decision": "overturn"})
    upheld = desk.admin.client.post(path, json={"decision": "uphold", "comment": "Категория подтверждена"})
    again = desk.admin.client.post(path, json={"decision": "uphold"})

    assert queued[0]["kind"] == "dispute" and queued[0]["dispute"]["overturn_allowed"] is False
    assert queued[0]["dispute"]["refusal"]["input_text"] == HOUSING
    assert (overturn.status_code, overturn.json()["code"]) == (409, "overturn_not_allowed")
    assert upheld.status_code == 200 and upheld.json()["dispute"]["state"] == "upheld"
    assert (again.status_code, again.json()["code"]) == (409, "dispute_decided")
    seen = desk.one.client.get("/api/moderation/discovery").json()["disputes"][0]
    assert (seen["state"], seen["answer"]) == ("upheld", "Категория подтверждена")
    assert "input_text" not in json.dumps(seen) and "refusal" not in seen
    (event,) = _events(desk.service, "topic_dispute_decided")
    assert event["payload"] == {
        "dispute": dispute["dispute_id"], "refusal": refusal, "decision": "upheld", "category": FINAL,
    }


def test_an_overturned_refusal_brings_the_same_description_back_awaiting_approval(desk) -> None:
    _shadow(desk.service, desk.one.account_id)
    desk.voices.vote = chat_bytes(REFUSING)
    parse = {"level": "topic", "topic_slug": "housing", "source_text": HOUSING}
    refused = desk.one.client.post("/api/moderation/discovery/briefs/parse", json=parse)
    number = refused.json()["refusal"]["decision_id"]
    dispute = desk.one.client.post("/api/moderation/discovery/disputes", json={"decision_id": number}).json()["dispute"]

    overturned = desk.admin.client.post(
        f"/api/admin/discovery/disputes/{dispute['dispute_id']}/decision", json={"decision": "overturn"}
    )
    again = desk.one.client.post("/api/moderation/discovery/briefs/parse", json=parse)
    other = desk.one.client.post(
        "/api/moderation/discovery/briefs/parse", json={**parse, "source_text": HOUSING + " И аренда."}
    )

    assert overturned.status_code == 200 and overturned.json()["dispute"]["state"] == "overturned"
    assert again.status_code == 200, again.text
    # Still the administrator's to approve, and the forbidden category is not named to the moderator.
    assert again.json()["verdict"] == {
        "status": "pending", "category": None, "wait": "review", "conditions": [], "decision_id": None,
    }
    assert (other.status_code, other.json()["code"]) == (422, "topic_refused")


def test_a_rubric_of_v1_has_only_refusal_stands(desk) -> None:
    _shadow(desk.service, desk.one.account_id)
    refusal = _refusal(desk.service, desk.one.account_id, kind=journal.KIND_RUBRIC)
    dispute = DisputeDesk(desk.service).open(desk.one.account_id, refusal, actor="moderator:editor.one")

    response = desk.admin.client.post(
        f"/api/admin/discovery/disputes/{dispute.dispute_id}/decision", json={"decision": "overturn"}
    )

    assert (response.status_code, response.json()["code"]) == (409, "overturn_not_allowed")


# --- the pause after refusals (POL-08) and the limits of each owner (R-D21) --------------------


def _parse(client: TestClient, text: str = HOUSING):
    return client.post(
        "/api/moderation/discovery/briefs/parse", json={"level": "topic", "topic_slug": "housing", "source_text": text}
    )


def test_after_five_refusals_in_a_day_the_input_waits_out_a_pause_without_a_call(desk) -> None:
    _shadow(desk.service, desk.one.account_id, desk.two.account_id)
    desk.voices.vote = chat_bytes(REFUSING)

    refusals = [_parse(desk.one.client, f"{HOUSING} Вариант {n}.") for n in range(REFUSALS_PER_DAY)]
    calls = len(desk.voices.requests)
    paused = _parse(desk.one.client, "Новости электромобилей в России")
    saved = _save(desk.one.client)
    asked = len(desk.voices.requests) - calls
    overview = desk.one.client.get("/api/moderation/discovery").json()
    fifth = refusals[-1].json()
    disputed = desk.one.client.post("/api/moderation/discovery/disputes", json={"decision_id": fifth["refusal"]["decision_id"]})
    other = _parse(desk.two.client)

    assert [response.status_code for response in refusals] == [422] * REFUSALS_PER_DAY
    # The fifth refusal says at once that the input is paused, and until when.
    assert [response.json()["input_paused_until"] is not None for response in refusals] == [False] * 4 + [True]
    assert (paused.status_code, paused.json()["code"]) == (409, "topic_input_paused")
    assert (saved.status_code, saved.json()["code"]) == (409, "topic_input_paused")
    assert paused.json()["paused_until"] == fifth["input_paused_until"] == overview["input_paused_until"]
    until = datetime.fromisoformat(paused.json()["paused_until"])
    assert timedelta(hours=23) < until - utc_now_naive() <= timedelta(hours=24)
    # Neither the paused parse nor the paused save asked a model anything.
    assert asked == 0
    # A dispute costs no call: it stays open during the pause.
    assert disputed.status_code == 200, disputed.text
    # The count is the owner's: another moderator's input is not paused.
    assert (other.status_code, other.json()["code"]) == (422, "topic_refused")
    assert other.json()["input_paused_until"] is None
    # The administrator is told once, by the number of the fifth refusal -- never the words.
    events = _events(desk.service, "topic_input_paused")
    assert len(events) == 1 and events[0]["account_id"] == desk.one.account_id
    assert events[0]["payload"]["decision_id"] == fifth["refusal"]["decision_id"]
    assert events[0]["payload"]["refusals"] == REFUSALS_PER_DAY
    assert events[0]["payload"]["until"] == paused.json()["paused_until"]
    assert "Вариант" not in json.dumps(events[0], ensure_ascii=False)


def test_the_pause_lasts_a_day_from_a_fifth_refusal_of_the_owners_own_input(desk) -> None:
    db, one, two = desk.service.db, desk.one.account_id, desk.two.account_id
    now = utc_now_naive()

    def ago(hours: float):
        return now - timedelta(hours=hours)

    # Five refusals spread over more than a day pause nothing.
    for hours in (30, 20, 10, 5, 1):
        _refusal(desk.service, one, now=ago(hours))
    spread = paused_until(db, one, now)
    # A sixth makes five within a day: the pause runs a day from it.
    _refusal(desk.service, one, now=ago(0.5))

    assert spread is None
    assert paused_until(db, one, now) == ago(0.5) + timedelta(hours=24)
    assert paused_until(db, one, ago(0.5) + timedelta(hours=24, seconds=1)) is None

    # Not the owner's input: a reclassification under a new policy version and
    # a rubric of v1 the dictionaries refuse when the plan is saved.
    for hours in (4, 3, 2, 1, 0.5):
        journal.record_decision(
            db, account_id=two, kind=journal.KIND_TOPIC, trigger=journal.TRIGGER_RECLASSIFY, outcome="refused",
            actor="discovery-job", topic_slug="housing", tier="forbidden", primary_code=NON_FINAL, codes=[NON_FINAL],
            now=ago(hours),
        )
        journal.record_decision(
            db, account_id=two, kind=journal.KIND_RUBRIC, trigger=journal.TRIGGER_PLAN_SAVE, outcome="refused",
            actor="moderator:editor.two", topic_slug="housing", tier="forbidden", primary_code=NON_FINAL,
            codes=[NON_FINAL], now=ago(hours),
        )
    assert paused_until(db, two, now) is None

    # A refusal the administrator found mistaken is no refusal: the pause it set off lifts.
    refused = [_refusal(desk.service, two, now=ago(hours)) for hours in (4, 3, 2, 1, 0.5)]
    paused = paused_until(db, two, now)
    disputes = DisputeDesk(desk.service)
    dispute = disputes.open(two, refused[2], actor="moderator:editor.two")
    disputes.decide(dispute.dispute_id, decision="overturn", actor="admin:test")

    assert paused is not None
    assert paused_until(db, two, now) is None


def test_the_administrators_own_input_is_never_paused(desk) -> None:
    _shadow(desk.service, desk.admin.account_id)
    desk.voices.vote = chat_bytes(REFUSING)
    for _ in range(REFUSALS_PER_DAY):
        _refusal(desk.service, desk.admin.account_id)

    response = _parse(desk.admin.client)

    assert paused_until(desk.service.db, desk.admin.account_id) is not None
    assert desk.service.briefs.paused_until(desk.admin.account_id) is None
    assert (response.status_code, response.json()["code"]) == (422, "topic_refused")
    assert response.json()["input_paused_until"] is None
    assert _events(desk.service, "topic_input_paused") == []


def test_the_monthly_limit_of_disputes_is_each_owners_own(desk) -> None:
    _shadow(desk.service, desk.one.account_id, desk.two.account_id)
    for _ in range(DISPUTES_PER_MONTH):
        refusal = _refusal(desk.service, desk.one.account_id)
        assert desk.one.client.post("/api/moderation/discovery/disputes", json={"decision_id": refusal}).status_code == 200

    fourth = desk.one.client.post(
        "/api/moderation/discovery/disputes", json={"decision_id": _refusal(desk.service, desk.one.account_id)}
    )
    other = desk.two.client.post(
        "/api/moderation/discovery/disputes", json={"decision_id": _refusal(desk.service, desk.two.account_id)}
    )

    assert (fourth.status_code, fourth.json()["code"]) == (409, "dispute_limit")
    assert other.status_code == 200, other.text
    assert (other.json()["dispute_usage"]["used"], other.json()["dispute_usage"]["next_from"]) == (1, None)


# --- the administrator: modes and the switch ----------------------------------------------------


def test_live_is_refused_to_everybody_the_administrator_included(desk) -> None:
    """Before level P (step 4.4b) -- the ordinary test of step 1.7, lifted by 4.4b (R-D27)."""

    for owner in (desk.admin.account_id, desk.one.account_id):
        response = desk.admin.client.put(f"/api/admin/discovery/modes/{owner}", json={"mode": "live"})
        assert (response.status_code, response.json()["code"]) == (409, "live_not_available")
        assert modes.read_stored_mode(desk.service, owner) == "off"
    refused = _events(desk.service, "discovery_mode_set")
    assert [(event["outcome"], event["payload"]["mode"]) for event in refused] == [("denied", "live"), ("denied", "live")]


@pytest.mark.xfail(strict=True, reason="DS-4.4a: the route of the mode accepts live once level P stands (step DS-4.4b)")
@pytest.mark.parametrize("live_enabled", [False, True])
def test_after_level_p_the_route_stores_live_and_the_effective_mode_keeps_its_rules(
    settings, sign_in, live_enabled: bool
) -> None:
    """The reverse of the test above (R-D27, I-D10): with level P in force the
    administrator stores `live` for anybody, themselves included, and the
    effective mode is what plan §2.4 says -- `live` for the administrator, and
    for anybody else `shadow` until `DISCOVERY_LIVE_ENABLED`."""

    desk = _desk(discovery_service(settings, discovery_live_enabled=live_enabled), sign_in, Voices())
    modes.store_switch(desk.service, True, by="test")

    for owner in (desk.admin.account_id, desk.one.account_id):
        response = desk.admin.client.put(f"/api/admin/discovery/modes/{owner}", json={"mode": "live"})
        assert response.status_code == 200, response.text
        assert response.json()["live_available"] is True
        assert modes.read_stored_mode(desk.service, owner) == "live"
    rows = {row["account_id"]: row for row in desk.admin.client.get("/api/admin/discovery/modes").json()["owners"]}

    assert (rows[desk.admin.account_id]["stored_mode"], rows[desk.admin.account_id]["effective_mode"]) == ("live", "live")
    assert (rows[desk.one.account_id]["stored_mode"], rows[desk.one.account_id]["effective_mode"]) == (
        "live", "live" if live_enabled else "shadow",
    )
    assert rows[desk.two.account_id]["effective_mode"] == "off"
    stored = _events(desk.service, "discovery_mode_set")
    assert [(event["outcome"], event["payload"]) for event in stored] == [
        ("success", {"mode": "live", "previous": "off"}),
        ("success", {"mode": "live", "previous": "off"}),
    ]


def test_the_stored_mode_and_the_switch_are_the_administrators(desk) -> None:
    path = f"/api/admin/discovery/modes/{desk.one.account_id}"
    assert desk.one.client.put(path, json={"mode": "shadow"}).status_code == 403
    token = desk.anonymous.put(path, json={"mode": "shadow"}, headers=desk.token)
    assert (token.status_code, token.json()["detail"]) == (403, "a signed-in account is required")
    assert desk.one.client.put("/api/admin/discovery/switch", json={"enabled": True}).status_code == 403

    stored = desk.admin.client.put(path, json={"mode": "shadow"})
    assert stored.status_code == 200 and stored.json()["owner"]["effective_mode"] == "off"
    switched = desk.admin.client.put("/api/admin/discovery/switch", json={"enabled": True})

    assert switched.status_code == 200 and switched.json()["switch"]["enabled"] is True
    rows = {row["login"]: row for row in desk.admin.client.get("/api/admin/discovery/modes").json()["owners"]}
    assert (rows["editor.one"]["stored_mode"], rows["editor.one"]["effective_mode"]) == ("shadow", "shadow")
    assert rows["editor.two"]["effective_mode"] == "off"
    assert desk.one.client.get("/api/moderation/discovery").json()["available"] is True
    assert [event["payload"] for event in _events(desk.service, "discovery_mode_set")] == [{"mode": "shadow", "previous": "off"}]
    assert [event["payload"] for event in _events(desk.service, "discovery_switch_set")] == [{"enabled": True, "previous": False}]
    missing = desk.admin.client.put("/api/admin/discovery/modes/nobody", json={"mode": "shadow"})
    assert (missing.status_code, missing.json()["code"]) == (404, "not_found")


# --- the administrator: the journals ------------------------------------------------------------


def test_the_journals_are_the_administrators_whole(desk) -> None:
    _shadow(desk.service, desk.one.account_id)
    desk.voices.vote = chat_bytes(verdict_answer("restricted", [restricted(1)], rationale=SECRET_RATIONALE))
    _save(desk.one.client)

    for path in ("/api/admin/discovery/decisions", "/api/admin/discovery/registers", "/api/admin/discovery/queries"):
        assert desk.one.client.get(path).status_code == 403, path
        assert desk.anonymous.get(path, headers=desk.token).status_code == 403, path
    items = desk.admin.client.get("/api/admin/discovery/decisions", params={"account": desk.one.account_id}).json()["items"]

    verdict = next(item for item in items if item["kind"] == "topic_verdict")
    assert verdict["votes"][0]["rationale_admin"] == SECRET_RATIONALE
    assert verdict["category"]["code"] == restricted(1)
    registers = desk.admin.client.get("/api/admin/discovery/registers").json()
    assert registers["sync_enabled"] is False
    assert set(registers["freshness"]) == set(CATALOGUE.mandatory_registers)


# --- the administrator: a refused synchronisation ------------------------------------------------


def _shrink(service: AINewsService) -> tuple[int, int]:
    """Ten positions applied, then seven read: refused. The two run numbers."""

    ten = tuple(_entry(str(n), f"Объединение «Вымышленное {n}»", f"site{n}.example.invalid") for n in range(1, 11))
    now = utc_now_naive() - timedelta(hours=2)
    applied = store.apply_snapshot(service.db, _snapshot("extremist_orgs", *ten), started_at=now, finished_at=now)
    later = now + timedelta(hours=1)
    refused = store.apply_snapshot(service.db, _snapshot("extremist_orgs", *ten[:7]), started_at=later, finished_at=later)
    assert (applied.status, refused.status) == ("ok", "refused")
    return applied.run_id, refused.run_id


def test_a_refused_shrink_is_accepted_by_a_named_administrator_only(desk) -> None:
    applied, refused = _shrink(desk.service)
    path = f"/api/admin/discovery/registers/runs/{refused}/accept"

    assert desk.one.client.post(path).status_code == 403
    token = desk.anonymous.post(path, headers=desk.token)
    assert (token.status_code, token.json()["detail"]) == (403, "a signed-in account is required")
    assert _events(desk.service, "policy_sync_accepted") == []
    accepted = desk.admin.client.post(path)

    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["register"] == "extremist_orgs" and accepted.json()["already"] is False
    assert "extremist_orgs" in desk.service.discovery_job._requests()
    (event,) = _events(desk.service, "policy_sync_accepted")
    assert event["payload"] == {
        "run": refused, "register": "extremist_orgs", "reason": "shrunk", "entries": 7, "previous": 10, "repeated": False,
    }
    # The next list is measured against the accepted seven.
    seven = tuple(_entry(str(n), f"Объединение «Вымышленное {n}»", f"site{n}.example.invalid") for n in range(1, 8))
    moment = utc_now_naive()
    result = store.apply_snapshot(desk.service.db, _snapshot("extremist_orgs", *seven), started_at=moment, finished_at=moment)
    assert result.status == "ok" and result.entries_in_force == 7
    runs = desk.admin.client.get("/api/admin/discovery/registers").json()["runs"]
    assert runs[0]["diff"]["accepted_run"] == refused and runs[1]["diff"]["accepted"]["at"]
    late = desk.admin.client.post(path)
    assert (late.status_code, late.json()["code"]) == (409, "sync_superseded")
    applied_again = desk.admin.client.post(f"/api/admin/discovery/registers/runs/{applied}/accept")
    assert (applied_again.status_code, applied_again.json()["code"]) == (409, "sync_not_refused")
    unknown = desk.admin.client.post("/api/admin/discovery/registers/runs/999999/accept")
    assert (unknown.status_code, unknown.json()["code"]) == (404, "not_found")


def test_an_empty_list_is_never_accepted(desk) -> None:
    ten = tuple(_entry(str(n), f"Объединение «Вымышленное {n}»") for n in range(1, 11))
    now = utc_now_naive()
    store.apply_snapshot(desk.service.db, _snapshot("extremist_orgs", *ten), started_at=now, finished_at=now)
    empty = store.apply_snapshot(desk.service.db, _snapshot("extremist_orgs"), started_at=now, finished_at=now)

    response = desk.admin.client.post(f"/api/admin/discovery/registers/runs/{empty.run_id}/accept")

    assert (response.status_code, response.json()["code"]) == (409, "sync_empty")


def test_a_shrink_accepted_twice_keeps_its_first_moment(desk) -> None:
    _applied, refused = _shrink(desk.service)
    first = desk.admin.client.post(f"/api/admin/discovery/registers/runs/{refused}/accept").json()
    second = desk.admin.client.post(f"/api/admin/discovery/registers/runs/{refused}/accept").json()

    assert (first["already"], second["already"]) == (False, True)
    assert first["accepted_at"] == second["accepted_at"]


# --- the plan of v1: what the policy suspends ---------------------------------------------------


def test_the_topic_plan_names_a_suspended_rubric_by_category_never_by_words(settings, sign_in) -> None:
    from tests.test_topic_level import _forbidden_rubric, _plan, _rubric, _store_plan

    service = discovery_service(settings, discovery_enabled=False)
    owner = _moderator(service, "editor.one")
    rubric = _forbidden_rubric()
    _store_plan(service, owner, _plan(_rubric("realty", "Рынок жилья"), rubric))
    client = _signed(build_app(settings=service.settings, service=service), sign_in, "editor.one", PASSWORD)

    response = client.get("/api/moderation/topics")

    assert response.status_code == 200
    (entry,) = response.json()["suspended"]
    category = CATALOGUE.category(forbidden(4))
    assert entry == {
        "slug": "dark_rubric",
        "category": category.code,
        "label_ru": category.label_ru,
        "label_en": category.label_en,
        "reason_ru": category.reason_ru,
        "reason_en": category.reason_en,
    }
    assert rubric.label_ru not in json.dumps(entry, ensure_ascii=False)


def test_an_allowed_rubric_of_v1_saves_as_before(desk) -> None:
    saved = desk.one.client.post(
        "/api/moderation/topics",
        json={
            "topics": [{"slug": "realty", "label_ru": "Рынок жилья", "label_en": "Housing", "keywords": []}],
            "schedule": {str(day): "realty" for day in range(5)},
        },
    )

    assert saved.status_code == 200 and saved.json()["suspended"] == []
    assert desk.one.client.get("/api/moderation/topics").json() == {
        key: value for key, value in saved.json().items() if key != "message"
    }


# --- the job ------------------------------------------------------------------------------------


def test_the_job_reads_an_accepted_register_at_its_next_turn(settings, monkeypatch) -> None:
    from app.discovery import registries
    from tests.test_discovery_job import _Registers, _service

    service = _service(settings, policy_sync_enabled=True)
    calls: list[str] = []
    monkeypatch.setattr(registries, "fetch_register", _Registers(service, calls))
    job = service.discovery_job
    job.run_turn()
    first = list(calls)
    calls.clear()

    job.run_turn()
    assert calls == []
    job.request_sync("cbr_warning")
    job.run_turn()

    assert first and calls == ["fetch:cbr_warning"]
    calls.clear()
    job.run_turn()
    assert calls == []


def test_allowed_versions_need_no_decision(desk) -> None:
    _shadow(desk.service, desk.one.account_id)
    desk.voices.vote = chat_bytes(ALLOWED)
    _save(desk.one.client)

    assert desk.admin.client.get("/api/admin/discovery/queue").json()["count"] == 0
    assert desk.admin.client.get("/api/moderation/discovery").json()["queue"] == 0


# --- the pieces under the routes ----------------------------------------------------------------


def test_the_month_of_the_dispute_limit_is_the_services_calendar_month() -> None:
    from app.discovery.disputes import month_start

    # 21:30 UTC on 31 October is half past midnight on 1 November in Moscow.
    assert month_start(datetime(2026, 10, 31, 21, 30), "Europe/Moscow") == ("2026-10-31T21:00:00", datetime(2026, 12, 1).date())
    assert month_start(datetime(2026, 12, 15, 9, 0), "Europe/Moscow") == ("2026-11-30T21:00:00", datetime(2027, 1, 1).date())


def test_an_overturned_refusal_waits_and_nothing_else_changes() -> None:
    from app.discovery.policy.verdict import REASON_REFUSAL_OVERTURNED, Verdict, default_conditions, overturned

    refused = Verdict(
        outcome="refused", disputed=False, rule=2, primary=NON_FINAL, codes=(NON_FINAL, restricted(1)), conditions=(), reasons=()
    )
    allowed = Verdict(outcome="allowed", disputed=False, rule=8, primary=None, codes=(), conditions=(), reasons=())

    waiting = overturned(refused)

    assert (waiting.outcome, waiting.primary, waiting.codes) == ("pending_approval", NON_FINAL, refused.codes)
    assert waiting.reasons == (REASON_REFUSAL_OVERTURNED,)
    assert waiting.conditions == default_conditions(refused.codes) != ()
    assert overturned(allowed) is allowed


def test_the_letter_of_a_refusal_says_how_to_accept_a_real_shrink(desk) -> None:
    ten = tuple(_entry(str(n), f"Объединение «Вымышленное {n}»") for n in range(1, 11))
    now = utc_now_naive()
    store.apply_snapshot(desk.service.db, _snapshot("extremist_orgs", *ten), started_at=now, finished_at=now)
    shrunk = store.apply_snapshot(desk.service.db, _snapshot("extremist_orgs", *ten[:7]), started_at=now, finished_at=now)
    empty = store.apply_snapshot(desk.service.db, _snapshot("extremist_orgs"), started_at=now, finished_at=now)

    shrunk_letter = store.letter(shrunk, to="a@example.test").body
    empty_letter = store.letter(empty, to="a@example.test").body

    assert f"синхронизация № {shrunk.run_id}" in shrunk_letter and "Принять сокращение" in shrunk_letter
    assert "Пустой список не принимается" in empty_letter and "Принять сокращение" not in empty_letter
