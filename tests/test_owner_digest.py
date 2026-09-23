"""A week has one digest per owner, and each is built from that owner's material.

The administrator's digest summarises the public site, which is what it has
always done: the showcase is theirs, and a reader of the week sees what it
describes. A moderator has no site, so theirs summarises the posts they
approved -- and it is a different row, under a different key, with its own
cover, events and surface publications
(`docs/platform/adr/ADR-001-owner-is-account.md`, point 3).

The keys matter as much as the rows. Everything recorded about the
administrator's digest before the owner model is addressed by the bare week, so
that key must not move; a moderator's carries their account, so the two can
never collide.
"""

from __future__ import annotations

import json
from datetime import date

import pytest

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.calendar_logic import digest_window_dates
from app.service import AINewsService
from app.usage_tracking import STATUS_OK, UsageRecord

SUNDAY = "2026-09-20"
WINDOW = [item.isoformat() for item in digest_window_dates(date.fromisoformat(SUNDAY))]


@pytest.fixture()
def moderator_id(service: AINewsService) -> str:
    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id,
        login="editor.two",
        role=ROLE_MODERATOR,
        password_hash=hash_password("owner-digest-pass"),
        email="editor.two@ainewsdesk.ru",
    )
    return account_id


def _approved(service: AINewsService, sample_raw_items, owner: str, post_date: str) -> str:
    """A draft of that day, owned by `owner`, approved."""

    draft = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date=post_date, owner_account_id=owner
    )
    service.moderate(
        draft.draft_id,
        request_id=f"approve-{owner[:6]}-{post_date}",
        action="approve",
        actor="moderator:editor.two",
    )
    return draft.draft_id


def _published(service: AINewsService, sample_raw_items, post_date: str) -> str:
    """A draft of that day on the public site: the administrator's material."""

    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date=post_date)
    service.moderate(
        draft.draft_id, request_id=f"approve-admin-{post_date}", action="approve", actor="admin:alexa"
    )
    service.publish_if_approved(draft.draft_id, post_date)
    return draft.draft_id


def _post_count(row) -> int:
    return int(json.loads(row["metadata_json"])["post_count"])


def _digest(service: AINewsService, week_key: str, owner: str | None = None):
    return service.db.conn.execute(
        "SELECT * FROM weekly_summaries WHERE digest_id = ?",
        (service.digest_key(week_key, owner),),
    ).fetchone()


def test_a_moderators_digest_is_built_from_the_posts_they_approved(
    service: AINewsService, sample_raw_items, moderator_id: str
) -> None:
    """Three of five: a rejected post and one still awaiting a decision are not
    what the week was, and a digest that summarised them would describe a week
    that never went out."""

    for post_date in WINDOW[:3]:
        _approved(service, sample_raw_items, moderator_id, post_date)
    rejected = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date=WINDOW[3], owner_account_id=moderator_id
    )
    service.moderate(
        rejected.draft_id, request_id="reject-theirs", action="reject", actor="moderator:editor.two"
    )
    service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date=WINDOW[4], owner_account_id=moderator_id
    )

    assert service.digest_source_dates(SUNDAY, moderator_id) == WINDOW[:3]

    body = service.build_weekly_digest(SUNDAY, WINDOW, owner_account_id=moderator_id)
    row = _digest(service, SUNDAY, moderator_id)

    assert body
    assert row["owner_account_id"] == moderator_id
    assert row["digest_id"] == f"{SUNDAY}-{moderator_id[:8]}"
    assert row["state"] == "awaiting_moderation"
    assert row["visibility"] == "unpublished"


def test_the_administrators_digest_still_summarises_the_public_site(
    service: AINewsService, sample_raw_items
) -> None:
    """And keeps the bare week as its key, so every reference recorded before the
    owner model still resolves."""

    _published(service, sample_raw_items, WINDOW[0])
    _published(service, sample_raw_items, WINDOW[1])

    assert service.digest_source_dates(SUNDAY) == WINDOW[:2]

    service.build_weekly_digest(SUNDAY, WINDOW)
    row = _digest(service, SUNDAY)

    assert row["digest_id"] == SUNDAY
    assert row["owner_account_id"] == service.admin_account_id
    assert service.digest_key(SUNDAY) == SUNDAY

    # And the audit trail is filed under that same bare key.
    service.moderate_weekly_digest(SUNDAY, "approve-admin-digest", "approve", "admin:alexa")
    assert service.db.conn.execute(
        "SELECT COUNT(*) FROM moderation_events WHERE draft_id = ?", (f"digest:{SUNDAY}",)
    ).fetchone()[0] == 1


def test_two_owners_hold_the_same_week_without_touching_each_other(
    service: AINewsService, sample_raw_items, moderator_id: str
) -> None:
    _published(service, sample_raw_items, WINDOW[0])
    _published(service, sample_raw_items, WINDOW[1])
    _approved(service, sample_raw_items, moderator_id, WINDOW[2])

    service.build_weekly_digest(SUNDAY, WINDOW)
    service.build_weekly_digest(SUNDAY, WINDOW, owner_account_id=moderator_id)

    mine = _digest(service, SUNDAY)
    theirs = _digest(service, SUNDAY, moderator_id)

    assert mine["digest_id"] != theirs["digest_id"]
    assert {mine["owner_account_id"], theirs["owner_account_id"]} == {
        service.admin_account_id,
        moderator_id,
    }
    # Each was built from its own owner's material.
    assert mine["metadata_json"] and theirs["metadata_json"]
    assert _post_count(mine) == 2
    assert _post_count(theirs) == 1
    # Two rows for one week, and only two.
    assert service.db.conn.execute(
        "SELECT COUNT(*) FROM weekly_summaries WHERE week_key = ?", (SUNDAY,)
    ).fetchone()[0] == 2


def test_a_week_with_nothing_approved_has_no_digest_to_build(
    service: AINewsService, sample_raw_items, moderator_id: str
) -> None:
    """The moderator's week is empty while the administrator's is not: the
    material is what differs, not the week."""

    _published(service, sample_raw_items, WINDOW[0])

    assert service.digest_source_dates(SUNDAY, moderator_id) == []
    assert service.build_weekly_digest(SUNDAY, WINDOW, owner_account_id=moderator_id) == ""

    with pytest.raises(ValueError, match="no public posts to build a digest from"):
        service.regenerate_weekly_digest(
            SUNDAY, "regen-empty", "moderator:editor.two", owner_account_id=moderator_id
        )


def test_approving_a_post_does_not_rebuild_the_digest(
    service: AINewsService, sample_raw_items, moderator_id: str
) -> None:
    """A rebuild is minutes of paid calls. The Sunday tick and the rebuild button
    are the two ways to pay for one; a decision on a post is not."""

    _approved(service, sample_raw_items, moderator_id, WINDOW[0])
    service.build_weekly_digest(SUNDAY, WINDOW, owner_account_id=moderator_id)
    before = dict(_digest(service, SUNDAY, moderator_id))
    spent_before = service.db.conn.execute("SELECT COUNT(*) FROM generation_usage").fetchone()[0]

    _approved(service, sample_raw_items, moderator_id, WINDOW[1])

    after = dict(_digest(service, SUNDAY, moderator_id))
    assert after["body_ru"] == before["body_ru"]
    assert after["created_at"] == before["created_at"]
    assert _post_count(after) == 1
    # Whatever the generation of the post itself cost, no digest call was added.
    digest_calls = service.db.conn.execute(
        "SELECT COUNT(*) FROM generation_usage WHERE owner_kind = 'digest'"
    ).fetchone()[0]
    assert digest_calls == 0
    assert (
        service.db.conn.execute("SELECT COUNT(*) FROM generation_usage").fetchone()[0]
        >= spent_before
    )


def test_the_showcase_refuses_a_moderators_digest(
    service: AINewsService, sample_raw_items, moderator_id: str
) -> None:
    _approved(service, sample_raw_items, moderator_id, WINDOW[0])
    service.build_weekly_digest(SUNDAY, WINDOW, owner_account_id=moderator_id)
    service.moderate_weekly_digest(
        SUNDAY,
        "approve-theirs",
        "approve",
        "moderator:editor.two",
        owner_account_id=moderator_id,
    )

    with pytest.raises(ValueError, match="site publication is available"):
        service.publish_weekly_digest(SUNDAY, "publish-theirs", "admin:alexa", moderator_id)

    assert _digest(service, SUNDAY, moderator_id)["visibility"] == "unpublished"


def test_the_public_week_shows_the_administrators_digest_only(
    settings, service: AINewsService, sample_raw_items, moderator_id: str
) -> None:
    """Defence in depth for the showcase. A moderator's digest cannot be
    published -- the gate and the refusal above see to that -- so this forces the
    row public by hand and asks what a reader gets."""

    from fastapi.testclient import TestClient

    from app.moderation_api import build_app

    _approved(service, sample_raw_items, moderator_id, WINDOW[0])
    service.build_weekly_digest(SUNDAY, WINDOW, owner_account_id=moderator_id)
    service.db.conn.execute(
        "UPDATE weekly_summaries SET state = 'published', visibility = 'public' WHERE digest_id = ?",
        (service.digest_key(SUNDAY, moderator_id),),
    )
    service.db.conn.commit()

    client = TestClient(build_app(settings=settings, service=service))

    assert client.get(f"/api/public/digest/{SUNDAY}").status_code == 404
    assert client.get("/api/public/digest/latest").json()["item"] is None


def test_a_digest_call_is_billed_to_the_digest_it_is_for(
    service: AINewsService, sample_raw_items, moderator_id: str
) -> None:
    """The ledger files a call under the material, and a digest's key is its
    owner's: a moderator's digest spend must not appear under the week the
    administrator's digest is filed as."""

    _approved(service, sample_raw_items, moderator_id, WINDOW[0])
    service.build_weekly_digest(SUNDAY, WINDOW, owner_account_id=moderator_id)

    service._store_usage(
        UsageRecord(
            call_id="digest-call",
            actor="moderator:editor.two",
            kind="digest",
            provider="deepseek",
            model="deepseek-v4",
            status=STATUS_OK,
            owner_kind="digest",
            owner_id=service.digest_key(SUNDAY, moderator_id),
        )
    )

    owners = {
        str(row[0])
        for row in service.db.conn.execute(
            "SELECT DISTINCT owner_id FROM generation_usage WHERE owner_kind = 'digest'"
        )
    }
    assert owners == {f"{SUNDAY}-{moderator_id[:8]}"}
