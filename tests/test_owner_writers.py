"""Every row written from now on names its owner.

Migration v3 gave the existing rows to the administrator and the start-up pass
adopts what it missed, but a row that arrives with no owner is invisible the
moment the readers start filtering by one. So the writers are pinned here: a
draft, its regenerated version, a digest and a ledger line each say whose they
are at the moment they are written, not at the next restart.

Who the owner is, is a separate question from who pressed the button. A
regeneration of a moderator's draft by the administrator stays the moderator's,
and so does its spend.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.service import AINewsService
from app.usage_tracking import STATUS_OK, UsageRecord


@pytest.fixture()
def moderator_id(service: AINewsService) -> str:
    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id,
        login="editor.two",
        role=ROLE_MODERATOR,
        password_hash=hash_password("owner-writers-pass"),
        email="editor.two@ainewsdesk.ru",
    )
    return account_id


def _owner_of(service: AINewsService, draft_id: str) -> str | None:
    return service.draft_store.owner_of(draft_id)


def test_a_generated_draft_belongs_to_the_administrator_by_default(service, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)

    assert _owner_of(service, draft.draft_id) == service.admin_account_id


def test_a_draft_generated_for_a_moderator_is_theirs(service, sample_raw_items, moderator_id) -> None:
    draft = service.ingest_and_prepare(sample_raw_items, owner_account_id=moderator_id)

    assert _owner_of(service, draft.draft_id) == moderator_id


def test_the_manual_run_lands_on_the_desk_of_whoever_asked(service, moderator_id, monkeypatch) -> None:
    """`generate_daily_draft_now` is the console's button; the route passes the
    account behind the session, and the operations token has none -- which is
    the administrator."""

    seen: list[str | None] = []
    # A moderator's desk starts with no topics, and an empty plan refuses the
    # day before any desk is chosen (`moderator-empty-topic-plan-v1`).
    service.editorial_for(moderator_id).update_topic_plan(
        {
            "topics": [{"slug": "pharma_rules", "label_ru": "Фарма", "label_en": "Pharma", "keywords": ["ai"]}],
            "schedule": {str(weekday): "pharma_rules" for weekday in range(5)},
        },
        actor="moderator:editor.two",
    )

    def fake_create(post_date, *, owner_account_id=None, parent_draft_id=None, extra_metadata=None):
        seen.append(owner_account_id)
        return "draft-x"

    monkeypatch.setattr(service, "_create_daily_draft", fake_create)
    monkeypatch.setattr(service, "_draft_state", lambda draft_id: "awaiting_moderation")
    # A fixed weekday: without it the run follows the calendar of the day the
    # suite runs, and on a Sunday the manual run is refused before any owner is
    # chosen. 2026-08-03 is a Monday.
    monday = datetime(2026, 8, 3, 7, 0, tzinfo=ZoneInfo(service.settings.timezone))

    service.generate_daily_draft_now(now=monday, owner_account_id=moderator_id)
    service.generate_daily_draft_now(now=monday, owner_account_id=None)

    assert seen == [moderator_id, service.admin_account_id]


def test_a_regeneration_stays_with_the_owner_of_the_version_it_replaces(
    service, sample_raw_items, moderator_id
) -> None:
    # The regeneration reads the stored corpus of the day it is for, and the
    # fixture's articles are published now -- so the day has to be today.
    today = service._resolve_local_now(None).date().isoformat()
    original = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date=today, owner_account_id=moderator_id
    )

    replacement = service.drafts._regenerate_from_sources(
        parent_draft_id=original.draft_id,
        scheduled_post_date=today,
        topic="ai_news",
        regenerate_attempts=1,
    )

    assert _owner_of(service, replacement.draft_id) == moderator_id
    assert replacement.draft_id != original.draft_id


def test_a_digest_is_the_administrators(service, sample_raw_items) -> None:
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-09-14")
    service.moderate(draft.draft_id, request_id="approve-digest", action="approve", actor="moderator")
    service.publish_if_approved(draft.draft_id, "2026-09-14")

    service.build_weekly_digest(week_key="2026-09-20", post_dates=["2026-09-14"])

    owner = service.db.conn.execute(
        "SELECT owner_account_id FROM weekly_summaries WHERE week_key = '2026-09-20'"
    ).fetchone()[0]
    assert owner == service.admin_account_id


def test_a_ledger_line_records_the_paying_account(service, moderator_id) -> None:
    service.db.insert_usage(
        UsageRecord(
            call_id="c-1", kind="post_summary", provider="deepseek", model="m", status=STATUS_OK,
            actor="admin:alexa", account_id=moderator_id,
        )
    )

    stored = service.db.conn.execute(
        "SELECT actor, account_id FROM generation_usage WHERE call_id = 'c-1'"
    ).fetchone()
    assert tuple(stored) == ("admin:alexa", moderator_id)


def test_the_generation_puts_its_spend_on_the_owner(service, sample_raw_items, moderator_id) -> None:
    service.ingest_and_prepare(sample_raw_items, owner_account_id=moderator_id)

    accounts = {
        row[0]
        for row in service.db.conn.execute("SELECT DISTINCT account_id FROM generation_usage")
    }
    # The local providers of the test settings may make no paid call at all; what
    # must never happen is a line billed to somebody else.
    assert accounts <= {moderator_id}


def test_two_owners_each_have_a_draft_for_the_same_day(service, sample_raw_items, moderator_id) -> None:
    """The day alone stopped identifying one draft: that is what `existing_daily`
    is scoped for, and the tick relies on it to prepare each desk once."""

    mine = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date="2026-09-14", owner_account_id=moderator_id
    )
    admin = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date="2026-09-14", owner_account_id=service.admin_account_id
    )

    assert service.draft_store.existing_daily("2026-09-14", moderator_id) == mine.draft_id
    assert service.draft_store.existing_daily("2026-09-14", service.admin_account_id) == admin.draft_id
    # Without an owner the question is "whoever's", which is what the callers
    # that have not been taught about owners still ask.
    assert service.draft_store.existing_daily("2026-09-14") in {mine.draft_id, admin.draft_id}
