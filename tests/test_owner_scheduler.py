"""The pass prepares every owner's day, and says whose it prepared.

One pass, one generation: a day's draft is minutes of model calls under the
generator lock, and the thread that runs it has to come back. So the owners who
did not get this pass are told `daily_generation_deferred` and picked up by the
next one. What matters in these tests is that nothing is lost by the deferral,
that one owner's settings never decide another owner's day, and that a service
with one owner answers exactly as it did before any of this existed
(`docs/platform/plan-owner-model.md` §5 and §8.2).
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.auth_accounts import ROLE_MODERATOR, STATUS_DISABLED, new_account_id
from app.auth_passwords import hash_password
from app.service import AINewsService
from app.usage_pricing import MICRO
from app.usage_tracking import STATUS_OK

MONDAY = datetime(2026, 8, 3, 6, 30)
SUNDAY = datetime(2026, 8, 9, 10, 0)


def _at(service: AINewsService, moment: datetime) -> datetime:
    return moment.replace(tzinfo=ZoneInfo(service.settings.timezone))


@pytest.fixture()
def moderator_id(service: AINewsService) -> str:
    """An active moderator who has asked the scheduler to work their desk."""

    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id,
        login="editor.two",
        role=ROLE_MODERATOR,
        password_hash=hash_password("owner-scheduler-pass"),
        email="editor.two@ainewsdesk.ru",
    )
    # Automation is refused over an empty plan, and a moderator starts with one
    # (`moderator-empty-topic-plan-v1`): the desk is set up first, as in life.
    _save_one_topic_plan(service, account_id)
    service.editorial_for(account_id).update_daily_schedule(True, actor="moderator:editor.two")
    return account_id


def _owner_of(service: AINewsService, draft_id: str) -> str | None:
    return service.draft_store.owner_of(draft_id)


def _save_one_topic_plan(service: AINewsService, account_id: str) -> None:
    """A plan of the moderator's own: one rubric for the whole week."""

    service.editorial_for(account_id).update_topic_plan(
        {
            "topics": [
                {
                    "slug": "pharma_rules",
                    "label_ru": "Регуляторика фармрынка",
                    "label_en": "Pharma regulation",
                    "keywords": ["ai", "ии", "фарма"],
                }
            ],
            "schedule": {str(weekday): "pharma_rules" for weekday in range(5)},
        },
        actor="moderator:editor.two",
    )


# --- (а) one owner: the answer is the answer it always was -------------------------


def test_one_owner_answers_exactly_as_before(service: AINewsService) -> None:
    result = service.run_scheduler_tick(now=_at(service, MONDAY))

    assert result["action"] == "daily_draft_prepared"
    assert "owners" not in result
    assert "generated" not in result


# --- (б) two owners, two publication times ----------------------------------------


def test_each_owner_waits_for_their_own_window(service: AINewsService, moderator_id: str) -> None:
    """The administrator publishes at 09:00, the moderator at 12:00. At 06:30 the
    administrator's window is open and the moderator's is not, and the pass says
    so for each of them."""

    service.editorial_for(moderator_id).update_publish_time("12:00", actor="moderator:editor.two")

    result = service.run_scheduler_tick(now=_at(service, MONDAY))

    assert result["action"] == "daily_draft_prepared"
    owners = result["owners"]
    assert owners[str(service.admin_account_id)]["action"] == "daily_draft_prepared"
    assert owners[moderator_id] == {
        "action": "waiting_draft_window",
        "draft_window_opens_at": "09:00",
    }
    # The administrator's draft is theirs, and there is only one.
    drafts = service.db.conn.execute(
        "SELECT draft_id, owner_account_id FROM post_drafts"
    ).fetchall()
    assert len(drafts) == 1
    assert drafts[0]["owner_account_id"] == service.admin_account_id


def test_the_second_owner_gets_the_next_pass(service: AINewsService, moderator_id: str) -> None:
    """One generation per pass: the moderator's day is deferred, not dropped, and
    the following pass generates it -- with their settings, on their desk."""

    service.editorial_for(moderator_id).update_topic_plan(
        {
            "topics": [
                {
                    "slug": "pharma_rules",
                    "label_ru": "Регуляторика фармрынка",
                    "label_en": "Pharma regulation",
                    "keywords": ["ai", "ии", "фарма"],
                }
            ],
            "schedule": {str(weekday): "pharma_rules" for weekday in range(5)},
        },
        actor="moderator:editor.two",
    )

    first = service.run_scheduler_tick(now=_at(service, MONDAY))
    assert first["owners"][moderator_id]["action"] == "daily_generation_deferred"

    second = service.run_scheduler_tick(now=_at(service, MONDAY))
    theirs = second["owners"][moderator_id]

    assert theirs["action"] == "daily_draft_prepared"
    assert _owner_of(service, theirs["draft_id"]) == moderator_id
    # Generated under their plan, not the administrator's.
    metadata = service.db.conn.execute(
        "SELECT metadata_json FROM post_drafts WHERE draft_id = ?", (theirs["draft_id"],)
    ).fetchone()["metadata_json"]
    assert '"topic": "pharma_rules"' in metadata
    # And the administrator's day was not generated a second time.
    assert second["action"] == "daily_draft_prepared"
    assert service.db.conn.execute("SELECT COUNT(*) FROM post_drafts").fetchone()[0] == 2


# --- (г, д) who takes part --------------------------------------------------------


def test_a_moderator_who_did_not_ask_is_not_prepared(service: AINewsService, moderator_id: str) -> None:
    service.editorial_for(moderator_id).update_daily_schedule(False, actor="moderator:editor.two")

    result = service.run_scheduler_tick(now=_at(service, MONDAY))

    assert "owners" not in result
    assert service.db.conn.execute(
        "SELECT COUNT(*) FROM post_drafts WHERE owner_account_id = ?", (moderator_id,)
    ).fetchone()[0] == 0


def test_a_disabled_account_is_not_prepared(service: AINewsService, moderator_id: str) -> None:
    service.db.update_account(moderator_id, status=STATUS_DISABLED)

    result = service.run_scheduler_tick(now=_at(service, MONDAY))

    assert "owners" not in result


# --- (е) Sunday: a digest per owner ------------------------------------------------


def test_sunday_builds_one_digest_per_owner(service: AINewsService, sample_raw_items, moderator_id: str) -> None:
    """The administrator's digest summarises the public site, the moderator's
    their own approved posts -- and the pass still builds one at a time."""

    # The administrator's week: a published post. The moderator's: an approved one.
    mine = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-08-03")
    service.moderate(mine.draft_id, request_id="a-1", action="approve", actor="admin:alexa")
    service.publish_if_approved(mine.draft_id, "2026-08-03")
    theirs = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date="2026-08-04", owner_account_id=moderator_id
    )
    service.moderate(theirs.draft_id, request_id="m-1", action="approve", actor="moderator:editor.two")

    first = service.run_scheduler_tick(now=_at(service, SUNDAY))
    assert first["action"] == "digest_built"
    assert first["owners"][moderator_id]["action"] == "digest_generation_deferred"

    second = service.run_scheduler_tick(now=_at(service, SUNDAY))
    assert second["owners"][moderator_id]["action"] == "digest_built"

    rows = service.db.conn.execute(
        "SELECT owner_account_id, digest_id, metadata_json FROM weekly_summaries ORDER BY digest_id"
    ).fetchall()
    assert [row["owner_account_id"] for row in rows] == sorted(
        [str(service.admin_account_id), moderator_id],
        key=lambda owner: service.digest_key("2026-08-09", owner),
    )
    assert {row["digest_id"] for row in rows} == {
        "2026-08-09",
        f"2026-08-09-{moderator_id[:8]}",
    }


# --- (ж) a spent month ------------------------------------------------------------


def test_an_exhausted_budget_is_that_owners_outcome(service: AINewsService, moderator_id: str) -> None:
    """The pass is not stopped by it: the administrator's day is prepared, the
    moderator's says why it was not, and the generator was never asked."""

    service.db.update_account(moderator_id, monthly_budget_rub_micros=MICRO)
    # Dated by the service clock: a budget is measured in the month the desk is
    # living through, while the pass below is driven by a frozen `now`.
    spent_day = datetime.now(tz=ZoneInfo(service.settings.timezone)).date().isoformat()
    service.db.conn.execute(
        """
        INSERT INTO generation_usage(
          call_id, attempt, created_at, local_day, actor, trigger, owner_kind, owner_id,
          account_id, kind, category, round, provider, model, status, units,
          currency, cost_micros, rate_ids_json, raw_usage_json
        )
        VALUES('spent', 1, ?, ?, 'scheduler', 'scheduled', 'draft', 'd', ?, 'post_summary',
               'text', 0, 'gigachat', 'GigaChat-2-Max', ?, 0, 'RUB', ?, '[]', '{}')
        """,
        (f"{spent_day}T06:00:00", spent_day, moderator_id, STATUS_OK, 5 * MICRO),
    )
    service.db.conn.commit()

    result = service.run_scheduler_tick(now=_at(service, MONDAY))

    assert result["action"] == "daily_draft_prepared"
    assert result["owners"][moderator_id] == {"action": "budget_exhausted"}
    assert service.db.conn.execute(
        "SELECT COUNT(*) FROM post_drafts WHERE owner_account_id = ?", (moderator_id,)
    ).fetchone()[0] == 0


# --- (з) the day's failure is its owner's ---------------------------------------------


def test_a_moderators_failed_day_is_their_error_and_not_the_administrators(
    service: AINewsService, moderator_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The release card of each desk reads its own slot: a moderator's failed
    day used to be written into the administrator's."""

    _save_one_topic_plan(service, moderator_id)

    def fail(**_kwargs: object) -> None:
        raise ValueError("boom")

    monkeypatch.setattr(service, "ingest_from_sources", fail)

    with pytest.raises(ValueError, match="boom"):
        service.generate_daily_draft_now(now=_at(service, MONDAY), owner_account_id=moderator_id)

    assert "boom" in (service.pipeline_error_for(moderator_id) or "")
    assert service.pipeline_error_for(service.admin_account_id) is None


def test_a_moderators_good_day_clears_their_error_and_leaves_the_administrators(
    service: AINewsService, moderator_id: str
) -> None:
    _save_one_topic_plan(service, moderator_id)
    service.last_pipeline_error = "2026-08-03: the administrator's own failure"
    service._pipeline_errors[moderator_id] = "2026-08-03: an earlier failure of theirs"

    result = service.generate_daily_draft_now(now=_at(service, MONDAY), owner_account_id=moderator_id)

    assert _owner_of(service, result["draft_id"]) == moderator_id
    assert service.pipeline_error_for(moderator_id) is None
    assert service.pipeline_error_for(service.admin_account_id) == (
        "2026-08-03: the administrator's own failure"
    )
