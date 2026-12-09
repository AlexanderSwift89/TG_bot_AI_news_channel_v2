"""A topic «three stopped in a row» sent back -- and who is told why (`07` §1.2, step DS-2.9).

Finding P-1 of the red team of gate G-S2 (role 2). `QueryPlanner.plan` sends the
version in force back to «на одобрении» when three queries of a plan in a row
are stopped by the gates (`BriefDesk.hold_for_review`); the why was written to
`policy_decisions` (kind `query_review`, the gates' codes in `comment`) and
read by nobody: the moderator saw the generic «Поиск новостей по описанию —
после одобрения администратора» for a topic they had not touched, the catalogue
window promised «попробуем снова в течение часа», and the administrator decided
on a version showing two votes «allowed» under «Проверка администратора».

Now:
- the moderator is told, neutrally, that the automatic check of the search sent
  the topic to the administrator -- `verdict.wait = "held"`, never a query or a
  gate's code (POL-02): on the card, in the window of the topic, in the
  catalogue window, whose build waits for the decision instead of a retry;
- the administrator's queue carries the hold: `query_review`, the gates' codes
  and when;
- the security journal has the notice `topic_held_for_review` under the owner,
  the topic by its slug.

The hold is made the way the planner makes it (`planner.py`), the gates' code
as the planner writes it.
"""

from __future__ import annotations

import json

from app.discovery import catalog as cat
from app.discovery.brief import held_for_review
from app.discovery.planner import REFUSED_HELD_FOR_REVIEW
from app.security_audit import EVENT_TOPIC_HELD_FOR_REVIEW, EVENT_TYPES
from tests._topic_policy import chat_bytes
from tests.test_catalog_console_ui import OPEN, answer, build, catalogue
from tests.test_catalog_console_ui import _run as run_catalog_window
from tests.test_discovery_console_ui import _run as run_cabinet
from tests.test_discovery_routes import _events, _save, _shadow, desk  # noqa: F401 - the fixture
from tests.test_topic_brief import RESTRICTED

GATE = "Q3a:material_near_name"


def _held(desk) -> None:  # noqa: F811 - the fixture's name
    _shadow(desk.service, desk.one.account_id)
    saved = _save(desk.one.client)
    assert saved.status_code == 200, saved.text
    assert saved.json()["version"]["state"] == "active"
    assert desk.service.briefs.hold_for_review(desk.one.account_id, "housing", 1, actor="system:catalog", reasons=(GATE, GATE))


# --- the service --------------------------------------------------------------------------------


def test_the_moderator_is_told_why_a_topic_they_did_not_touch_awaits_approval(desk) -> None:  # noqa: F811
    _held(desk)

    overview = desk.one.client.get("/api/moderation/discovery").json()
    card = next(card for card in overview["topics"] if card["topic_slug"] == "housing")
    newest = card["newest"]
    assert newest["state"] == "pending_approval" and card["goes_out"] is False
    # Level T's verdict stands; the wait says the search's check sent it back.
    assert newest["verdict"]["status"] == "allowed"
    assert newest["verdict"]["wait"] == "held"
    assert newest["verdict"]["category"] is None
    versions = desk.one.client.get("/api/moderation/discovery/briefs/housing").json()
    assert versions["history"][0]["verdict"]["wait"] == "held"
    # Nothing of the gates reaches the moderator: neither a code nor the journal's row.
    for payload in (overview, versions):
        text = json.dumps(payload, ensure_ascii=False)
        assert GATE not in text and "query_review" not in text and "Q3a" not in text


def test_the_administrator_sees_that_the_query_gates_sent_the_topic_back(desk) -> None:  # noqa: F811
    _held(desk)

    queue = desk.admin.client.get("/api/admin/discovery/queue").json()
    (item,) = [item for item in queue["items"] if item["kind"] == "brief"]
    hold = item["version"]["hold"]
    assert hold["kind"] == "query_review"
    assert hold["gates"] == [GATE]
    assert hold["held_at"] and hold["actor"] == "system:catalog" and hold["decision_id"]
    # The version's own verdict of level T is there too: allowed.
    assert item["version"]["policy"]["verdict"] == "allowed"


def test_a_version_awaiting_its_first_decision_carries_no_hold(desk) -> None:  # noqa: F811
    """The wait of a version level T did not allow is the verdict's, as before: no `held`, no hold."""

    _shadow(desk.service, desk.one.account_id)
    desk.voices.vote = chat_bytes(RESTRICTED)
    saved = _save(desk.one.client)
    assert saved.json()["version"]["state"] == "pending_approval"

    newest = desk.one.client.get("/api/moderation/discovery").json()["topics"][0]["newest"]
    assert newest["verdict"]["status"] == "pending" and newest["verdict"]["wait"] in ("category", "review")
    (item,) = [item for item in desk.admin.client.get("/api/admin/discovery/queue").json()["items"] if item["kind"] == "brief"]
    assert item["version"]["hold"] is None
    assert desk.one.client.get("/api/moderation/discovery/catalog/housing").json()["catalog"]["held"] is False


def test_the_hold_is_a_notice_in_the_security_journal_without_the_gates(desk) -> None:  # noqa: F811
    _held(desk)

    assert EVENT_TOPIC_HELD_FOR_REVIEW in EVENT_TYPES
    (event,) = _events(desk.service, EVENT_TOPIC_HELD_FOR_REVIEW)
    assert event["account_id"] == desk.one.account_id and event["outcome"] == "denied"
    assert event["payload"] == {"topic_slug": "housing", "version": 1, "level": "topic"}


def test_the_catalogue_of_a_held_topic_says_so(desk) -> None:  # noqa: F811
    _held(desk)

    data = desk.one.client.get("/api/moderation/discovery/catalog/housing").json()["catalog"]
    assert (data["allowed"], data["held"]) == (False, True)
    version = desk.service.briefs.version(desk.one.account_id, "housing", 1)
    assert held_for_review(version)


def test_an_approved_topic_is_no_longer_held(desk) -> None:  # noqa: F811
    _held(desk)

    decided = desk.admin.client.post(
        f"/api/admin/discovery/briefs/{desk.one.account_id}/housing/1/decision", json={"decision": "approve"}
    )
    assert decided.status_code == 200, decided.text
    newest = next(card for card in desk.one.client.get("/api/moderation/discovery").json()["topics"])["newest"]
    assert newest["state"] == "active" and newest["verdict"]["wait"] is None
    assert desk.one.client.get("/api/moderation/discovery/catalog/housing").json()["catalog"]["held"] is False


# --- the console ----------------------------------------------------------------------------------


def _version(*, wait: str | None, state: str = "pending_approval", hold: dict | None = None) -> dict:
    return {
        "topic_slug": "housing", "level": "topic", "version": 1, "state": state, "verdict_current": True,
        "created_at": "2026-10-12T03:00:00",
        "verdict": {"status": "allowed", "category": None, "wait": wait, "conditions": [], "decision_id": None},
        "brief": {"label_ru": "Рынок жилья", "label_en": "Housing", "scope_ru": "", "source_text": "Новостройки", "notes": []},
        "admin_comment": None,
        "policy": {"category": None, "conditions": [], "verdict": "allowed"},
        "decision": {"comment": None, "votes": [], "dictionary": []},
        "hold": hold,
    }


def test_the_card_and_the_window_of_a_held_topic_say_why_without_the_gates() -> None:
    state = {
        "available": True, "mode": "shadow", "registers_fresh": True, "disputes": [], "dispute_usage": {}, "niche": None,
        "topics": [{"topic_slug": "housing", "level": "topic", "in_force": None, "goes_out": False, "versions": 1,
                    "newest": _version(wait="held")}],
    }
    out = run_cabinet(
        f"""
answers["/api/moderation/discovery"] = {json.dumps(state)};
await loadDiscovery();
const card = discoveryTopics.children[0];
const lines = card.children.map((node) => node.textContent);
openBriefDialog({{ level: "topic", slug: "housing", existing: true }});
console.log(JSON.stringify({{ lines, dialog: briefStep.textContent }}));
"""
    )
    assert "topics.heldNote" in out["lines"]
    assert "topics.statusPendingNote" not in out["lines"]
    assert "topicIntake.reviewTitle" in out["dialog"] and "topicIntake.heldText" in out["dialog"]


def test_the_administrators_queue_and_review_name_the_gates_and_when() -> None:
    hold = {"kind": "query_review", "decision_id": "AB12CD34EF", "held_at": "2026-10-13T08:00:00", "actor": "system:catalog",
            "gates": [GATE, "Q6:excluded_site"]}
    queue = {
        "count": 1, "conditions": [],
        "items": [{"kind": "brief", "owner": {"account_id": "a1", "login": "editor.one", "display_name": None},
                   "version": _version(wait="held", hold=hold), "in_force": None, "changes": []}],
    }
    out = run_cabinet(
        f"""
answers["/api/moderation/discovery"] = {{ available: false, mode: "off", registers_fresh: true }};
answers["/api/admin/discovery/queue"] = {json.dumps(queue)};
await loadDiscovery();
const row = discoveryQueueList.children[0];
const meta = row.children[1].textContent;
row.children[row.children.length - 1].children[0].click();
console.log(JSON.stringify({{ meta, review: briefReviewBody.textContent }}));
""",
        is_admin=True,
    )
    assert out["meta"] == "adminTopics.whyHeld"
    assert "adminTopics.whyHeld" in out["review"]
    assert 'adminTopics.heldGates {"gates":"Q3a:material_near_name, Q6:excluded_site","date":"stamp(2026-10-13T08:00:00)"}' in out["review"]
    assert "adminTopics.whyReview" not in out["review"]


def test_the_catalogue_window_of_a_held_topic_waits_for_the_administrator_not_for_an_hour() -> None:
    data = catalogue(state=cat.CATALOG_WAITING, allowed=False, record=build(cat.SEARCH_DUE, note=REFUSED_HELD_FOR_REVIEW, found=None))
    data["held"] = True
    out = run_catalog_window(
        OPEN.replace("openCatalogDialog", 'answers["GET " + PATH] = @@ANSWER@@;\nopenCatalogDialog', 1)
        + "console.log(JSON.stringify({ summary: texts(catalogSummary) }));\n",
        ANSWER=answer(data),
    )
    assert out["summary"][:2] == ["sourceCatalog.testMode", "sourceCatalog.held"]
    assert any(line.startswith("sourceCatalog.wait.held") for line in out["summary"]), out["summary"]
    assert not any(line.startswith(("sourceCatalog.notAllowed", "sourceCatalog.wait.other")) for line in out["summary"])
