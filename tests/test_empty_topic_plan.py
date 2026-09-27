"""A new moderator starts with an empty topic plan, and an empty plan costs nothing.

Decision 14 (`openspec/specs/product-decisions.md`): a moderator registered
after the release gets no topics from the configuration; the configuration is
a template they take into the form themselves. An empty plan must then refuse
the day before anything is spent -- sources, budget, a job, a model call --
and the scheduler must say so on the moderator's own desk without taking the
pass's one generation (`moderator-empty-topic-plan-v1`).
"""

from __future__ import annotations

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.editorial_settings import DAILY_SCHEDULE_SETTING_KEY, TOPIC_PLAN_SETTING_KEY
from app.moderation_api import build_app
from app.service import AINewsService
from app.topic_plan import EMPTY_PLAN_DETAIL, default_plan

MONDAY = datetime(2026, 8, 3, 6, 30)
SATURDAY = datetime(2026, 8, 8, 10, 0)
PASSWORD = "empty-topic-plan-pass"

PLAN = {
    "topics": [
        {
            "slug": "pharma_rules",
            "label_ru": "Регуляторика фармрынка",
            "label_en": "Pharma regulation",
            "keywords": ["ai", "ии", "фарма"],
        }
    ],
    "schedule": {str(weekday): "pharma_rules" for weekday in range(5)},
}


def _at(service: AINewsService, moment: datetime) -> datetime:
    return moment.replace(tzinfo=ZoneInfo(service.settings.timezone))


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


@pytest.fixture()
def moderator_id(service: AINewsService) -> str:
    """A moderator registered after the release: nothing was seeded for them."""

    return _moderator(service, "new.editor")


def _save_plan(service: AINewsService, account_id: str) -> None:
    service.editorial_for(account_id).update_topic_plan(PLAN, actor="moderator:new.editor")


def _force_automation_on(service: AINewsService, account_id: str) -> None:
    """The edge case the refusal cannot prevent: a plan reset over the API, or a
    moderator whose automation was switched on under the previous image."""

    service.editorial_for(account_id).store.write(DAILY_SCHEDULE_SETTING_KEY, "true", "test")
    service.editorial_by_owner.invalidate(account_id)


def _drafts_of(service: AINewsService, account_id: str) -> int:
    return service.db.conn.execute(
        "SELECT COUNT(*) FROM post_drafts WHERE owner_account_id = ?", (account_id,)
    ).fetchone()[0]


def _no_sources(monkeypatch: pytest.MonkeyPatch, service: AINewsService) -> None:
    def refuse(*_args: object, **_kwargs: object) -> list:
        raise AssertionError("the sources were asked for an empty plan")

    monkeypatch.setattr(service.sources, "fetch_rss", refuse)
    monkeypatch.setattr(service.sources, "fetch_gnews", refuse)


# --- The plan a moderator starts with ---------------------------------------------


def test_a_new_moderator_starts_with_an_empty_plan(service: AINewsService, moderator_id: str) -> None:
    card = service.editorial_for(moderator_id).topic_plan()

    assert card["topics"] == []
    assert card["schedule"] == {}
    assert card["is_custom"] is False
    assert card["default_source"] == "empty"
    # The configuration is their template, carried in the answer: no route of its own.
    assert card["template"] == default_plan(service.settings).as_dict()
    assert card["plan_error"] is None


def test_the_administrator_keeps_the_configuration(service: AINewsService) -> None:
    card = service.editorial.topic_plan()

    assert [topic["slug"] for topic in card["topics"]] == service.settings.daily_topics
    assert card["is_custom"] is False
    assert card["default_source"] == "configuration"
    assert card["template"] == default_plan(service.settings).as_dict()


def test_a_moderators_reset_leaves_an_empty_plan(service: AINewsService, moderator_id: str) -> None:
    _save_plan(service, moderator_id)

    card = service.editorial_for(moderator_id).reset_topic_plan()

    assert card["topics"] == []
    assert card["is_custom"] is False
    assert card["default_source"] == "empty"


@pytest.mark.parametrize("stored", ["{not json", '{"topics": [], "schedule": {}}', ""])
def test_an_unreadable_row_falls_back_to_the_configuration_and_says_so(
    service: AINewsService, moderator_id: str, stored: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Reading it as an empty plan would quietly turn a running automation into
    daily refusals, and the next save would write over what could be repaired."""

    service.db.conn.execute(
        "INSERT INTO account_settings(account_id, key, value, updated_at, updated_by) "
        "VALUES(?, ?, ?, '2026-09-20T10:00:00', 'moderator:new.editor')",
        (moderator_id, TOPIC_PLAN_SETTING_KEY, stored),
    )
    service.db.conn.commit()
    service.editorial_by_owner.invalidate(moderator_id)

    with caplog.at_level(logging.WARNING, logger="app.editorial_settings"):
        card = service.editorial_for(moderator_id).topic_plan()

    assert [topic["slug"] for topic in card["topics"]] == service.settings.daily_topics
    assert card["plan_error"]
    assert any("topic plan" in record.getMessage() for record in caplog.records)


# --- An empty plan refuses the day before anything is spent -----------------------


@pytest.mark.parametrize("moment", [MONDAY, SATURDAY])
def test_the_button_refuses_an_empty_plan_before_sources_budget_or_job(
    service: AINewsService, moderator_id: str, moment: datetime, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Saturday too: the console must not first ask to confirm an
    off-schedule post and then refuse it for another reason."""

    _no_sources(monkeypatch, service)
    # A spent month would refuse too; the empty plan has to be the first answer.
    service.db.update_account(moderator_id, monthly_budget_rub_micros=0)

    with pytest.raises(ValueError) as refused:
        service.generate_daily_draft_now(
            now=_at(service, moment), owner_account_id=moderator_id, allow_skipped_day=True
        )

    assert str(refused.value) == EMPTY_PLAN_DETAIL
    assert service.jobs.get("generate", _at(service, moment).date().isoformat()) is None
    assert service.db.conn.execute("SELECT COUNT(*) FROM generation_usage").fetchone()[0] == 0
    assert _drafts_of(service, moderator_id) == 0
    # The button answers the person who pressed it; the release card is the tick's.
    assert service.pipeline_error_for(moderator_id) is None


def test_ingest_from_sources_refuses_an_empty_plan_first(
    service: AINewsService, moderator_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_sources(monkeypatch, service)

    with pytest.raises(ValueError, match="^topic plan is empty"):
        service.ingest_from_sources(scheduled_post_date="2026-08-03", owner_account_id=moderator_id)

    assert _drafts_of(service, moderator_id) == 0


def test_over_http_the_refusal_is_409_topic_plan_empty(
    settings, service: AINewsService, moderator_id: str, sign_in
) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    sign_in(client, "new.editor", PASSWORD)

    response = client.post("/api/moderation/generate", json={})

    assert response.status_code == 409
    assert response.json()["code"] == "topic_plan_empty"
    assert _drafts_of(service, moderator_id) == 0


def test_a_saved_plan_lifts_the_refusal(service: AINewsService, moderator_id: str) -> None:
    _save_plan(service, moderator_id)

    result = service.generate_daily_draft_now(now=_at(service, MONDAY), owner_account_id=moderator_id)

    assert service.draft_store.owner_of(result["draft_id"]) == moderator_id


# --- The scheduler -----------------------------------------------------------------


def test_the_tick_answers_no_topics_and_leaves_the_pass_to_the_next_owner(
    service: AINewsService, sample_raw_items, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The administrator's day exists already, so the pass's one generation is
    free. The empty desk comes first and must not take it: the moderator after
    it gets their day on the same pass."""

    empty = _moderator(service, "a.empty.editor")
    ready = _moderator(service, "b.ready.editor")
    _save_plan(service, ready)
    service.editorial_for(ready).update_daily_schedule(True, actor="moderator:b.ready.editor")
    _force_automation_on(service, empty)
    service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-08-03")

    result = service.run_scheduler_tick(now=_at(service, MONDAY))

    assert result["action"] == "daily_draft_prepared"
    assert result["owners"][empty] == {"action": "no_topics"}
    assert result["owners"][ready]["action"] == "daily_draft_prepared"
    assert _drafts_of(service, empty) == 0
    # On the desk it concerns, and only there.
    assert service.pipeline_error_for(empty) == EMPTY_PLAN_DETAIL
    assert service.pipeline_error_for(service.admin_account_id) is None
    assert service.pipeline_error_for(ready) is None

    # The next pass asks nobody for anything on the empty desk's behalf.
    _no_sources(monkeypatch, service)
    again = service.run_scheduler_tick(now=_at(service, MONDAY))
    assert again["owners"][empty] == {"action": "no_topics"}


def test_a_saved_plan_clears_the_refusal_on_the_next_pass(
    service: AINewsService, moderator_id: str
) -> None:
    _force_automation_on(service, moderator_id)
    first = service.run_scheduler_tick(now=_at(service, MONDAY))
    assert first["owners"][moderator_id] == {"action": "no_topics"}

    _save_plan(service, moderator_id)
    second = service.run_scheduler_tick(now=_at(service, MONDAY))

    # The administrator's day was generated on the first pass, so this one is theirs.
    assert second["owners"][moderator_id]["action"] == "daily_draft_prepared"
    assert service.pipeline_error_for(moderator_id) is None


def test_a_saved_plan_clears_the_refusal_before_any_pass(
    service: AINewsService, moderator_id: str
) -> None:
    """The refusal describes the plan; once the plan has topics it is history
    at once, not from the next pass on."""

    _force_automation_on(service, moderator_id)
    service.run_scheduler_tick(now=_at(service, MONDAY))
    assert service.pipeline_error_for(moderator_id) == EMPTY_PLAN_DETAIL

    _save_plan(service, moderator_id)

    assert service.pipeline_error_for(moderator_id) is None


def test_switching_automation_off_clears_the_refusal_and_it_stays_cleared(
    settings, service: AINewsService, moderator_id: str, sign_in
) -> None:
    """Only the scheduler writes the refusal, and a moderator with automation
    off is no longer among its owners: nothing would ever clear it but a manual
    day. The release card must not keep saying the plan is empty -- neither
    right after the switch nor once the plan has topics."""

    _force_automation_on(service, moderator_id)
    service.run_scheduler_tick(now=_at(service, MONDAY))
    assert service.pipeline_error_for(moderator_id) == EMPTY_PLAN_DETAIL
    client = TestClient(build_app(settings=settings, service=service))
    sign_in(client, "new.editor", PASSWORD)

    service.editorial_for(moderator_id).update_daily_schedule(False, actor="moderator:new.editor")

    assert service.pipeline_error_for(moderator_id) is None
    status = client.get("/api/pipeline/status/latest").json()
    assert status["last_error"] is None
    scheduler = next(stage for stage in status["stages"] if stage["name"] == "scheduler")
    assert EMPTY_PLAN_DETAIL not in str(scheduler)

    _save_plan(service, moderator_id)
    after = service.run_scheduler_tick(now=_at(service, MONDAY))

    assert moderator_id not in after.get("owners", {})
    assert service.pipeline_error_for(moderator_id) is None
    assert client.get("/api/pipeline/status/latest").json()["last_error"] is None


def test_the_release_card_shows_the_refusal_as_waiting_not_as_a_failure(
    settings, service: AINewsService, moderator_id: str, sign_in
) -> None:
    """A plan with no topics is a state of the settings, not a breakage: red is
    for failures (`docs/design/material-guide.ru.md`, rule 2)."""

    _force_automation_on(service, moderator_id)
    service.run_scheduler_tick(now=_at(service, MONDAY))
    client = TestClient(build_app(settings=settings, service=service))
    sign_in(client, "new.editor", PASSWORD)

    status = client.get("/api/pipeline/status/latest").json()

    assert status["last_error"] == EMPTY_PLAN_DETAIL
    scheduler = next(stage for stage in status["stages"] if stage["name"] == "scheduler")
    assert scheduler == {"name": "scheduler", "status": "pending", "result": EMPTY_PLAN_DETAIL}


def test_regenerating_an_existing_draft_does_not_need_the_plan(
    service: AINewsService, moderator_id: str, sample_raw_items
) -> None:
    """The draft keeps the rubric it was written under (`topic-rename-new-entity-v1`)."""

    _save_plan(service, moderator_id)
    today = service._resolve_local_now(None).date().isoformat()
    draft = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date=today, owner_account_id=moderator_id
    )
    service.editorial_for(moderator_id).reset_topic_plan()

    result = service.moderate_with_result(
        draft.draft_id, request_id="regen-empty-plan", action="regenerate", actor="moderator:new.editor"
    )

    assert result["effective_draft_id"] != draft.draft_id
    assert service.draft_store.owner_of(str(result["effective_draft_id"])) == moderator_id


# --- Automation needs topics -------------------------------------------------------


def test_automation_cannot_be_switched_on_over_an_empty_plan(
    service: AINewsService, moderator_id: str
) -> None:
    """A switch that cannot release anything would be a false promise; switching
    off is never refused."""

    theirs = service.editorial_for(moderator_id)

    with pytest.raises(ValueError) as refused:
        theirs.update_daily_schedule(True, actor="moderator:new.editor")

    assert str(refused.value) == EMPTY_PLAN_DETAIL
    assert theirs.daily_schedule_enabled is False
    assert theirs.store.read(DAILY_SCHEDULE_SETTING_KEY) is None
    assert theirs.update_daily_schedule(False, actor="moderator:new.editor")["daily_schedule_enabled"] is False

    _save_plan(service, moderator_id)

    assert theirs.update_daily_schedule(True, actor="moderator:new.editor")["daily_schedule_enabled"] is True


def test_over_http_switching_automation_on_over_an_empty_plan_is_409(
    settings, service: AINewsService, moderator_id: str, sign_in
) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    sign_in(client, "new.editor", PASSWORD)

    refused = client.post("/api/moderation/schedule/automation", json={"enabled": True})

    assert refused.status_code == 409
    assert refused.json()["code"] == "topic_plan_empty"
    assert service.editorial_for(moderator_id).daily_schedule_enabled is False
    off = client.post("/api/moderation/schedule/automation", json={"enabled": False})
    assert off.status_code == 200
    assert off.json()["daily_schedule_enabled"] is False
