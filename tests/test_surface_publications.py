"""Per-surface versions and per-surface moments.

The feature this file pins is the whole point of the change: a post may go to
Telegram at one time with one text and to Dzen at another time with another,
and neither implies anything about the other or about the website.
"""

from __future__ import annotations

import pytest

from app.service import AINewsService
from app.surface_service import (
    STATE_IDLE,
    STATE_PUBLISHED,
    STATE_SCHEDULED,
    publication_slug,
)
from app.surfaces.local import LocalPublisher
from app.time_utils import utc_now_naive
from datetime import timedelta


@pytest.fixture()
def fake_transport(monkeypatch) -> dict[str, LocalPublisher]:
    """Give every surface a publisher that records instead of sending.

    Replaces the factory rather than the HTTP helpers, so the test exercises the
    real claim/dispatch/record machinery and only the wire is fake -- the same
    division `content_provider="local"` draws.
    """

    made: dict[str, LocalPublisher] = {}

    def _build(kind: str, *, secrets, config):
        publisher = LocalPublisher(secrets=secrets, config=config)
        made[kind] = publisher
        return publisher

    monkeypatch.setattr("app.surface_service.build_publisher", _build)
    return made


def _dzen_surface(service: AINewsService) -> str:
    account = service.surfaces.save_account(
        surface_id=None, kind="dzen", title="Дзен-канал", enabled=True,
        config={"author_name": "AI News Desk"}, secrets={"feed_token": "s3cret"},
        actor="tester",
    )
    return account["surface_id"]


def test_each_surface_carries_its_own_state_and_moment(
    surface_service: AINewsService, telegram_surface: str, approved_draft, fake_transport
) -> None:
    dzen = _dzen_surface(surface_service)
    later = utc_now_naive() + timedelta(hours=5)

    surface_service.surfaces.publish_now(
        surface_id=telegram_surface, entity_kind="post",
        entity_key=approved_draft.draft_id, actor="moderator",
    )
    surface_service.surfaces.schedule(
        surface_id=dzen, entity_kind="post",
        entity_key=approved_draft.draft_id, publish_at=later,
    )

    states = {
        entry["surface_id"]: entry
        for entry in surface_service.surfaces.describe_all("post", approved_draft.draft_id)
    }
    assert states[telegram_surface]["state"] == STATE_PUBLISHED
    assert states[dzen]["state"] == STATE_SCHEDULED
    assert states[dzen]["scheduled_at"].startswith(later.isoformat()[:16])


def test_publishing_to_one_surface_leaves_the_website_alone(
    surface_service: AINewsService, telegram_surface: str, approved_draft, fake_transport
) -> None:
    """A Telegram publication is not a site publication.

    The site's state is `published_posts.visibility`, and nothing in the surface
    path may touch it -- otherwise "опубликовать в Telegram" would silently put
    the post on the website too.
    """

    surface_service.surfaces.publish_now(
        surface_id=telegram_surface, entity_kind="post",
        entity_key=approved_draft.draft_id, actor="moderator",
    )

    published = surface_service.db.conn.execute(
        "SELECT COUNT(*) AS n FROM published_posts WHERE draft_id = ?",
        (approved_draft.draft_id,),
    ).fetchone()
    assert published["n"] == 0
    assert surface_service._draft_state(approved_draft.draft_id) == "approved"


def test_an_override_replaces_the_body_and_clearing_it_restores_inheritance(
    surface_service: AINewsService, telegram_surface: str, approved_draft
) -> None:
    account = surface_service.surfaces.account(telegram_surface)

    inherited = surface_service.surfaces.build_payload(
        account, "post", approved_draft.draft_id
    )
    assert inherited.body == approved_draft.body_ru

    surface_service.surfaces.save_override(
        surface_id=telegram_surface, entity_kind="post", entity_key=approved_draft.draft_id,
        title=None, body="Короткая версия для канала.", image_url=None,
        adapted_by="manual", actor="moderator",
    )
    overridden = surface_service.surfaces.build_payload(
        account, "post", approved_draft.draft_id
    )
    assert overridden.body == "Короткая версия для канала."

    surface_service.surfaces.clear_override(
        surface_id=telegram_surface, entity_kind="post", entity_key=approved_draft.draft_id
    )
    restored = surface_service.surfaces.build_payload(
        account, "post", approved_draft.draft_id
    )
    assert restored.body == approved_draft.body_ru


def test_the_fan_out_arms_every_surface_at_one_moment(
    surface_service: AINewsService, telegram_surface: str, approved_draft, fake_transport
) -> None:
    dzen = _dzen_surface(surface_service)
    moment = utc_now_naive() + timedelta(hours=2)

    results = surface_service.surfaces.schedule_many(
        surface_ids=[telegram_surface, dzen], entity_kind="post",
        entity_key=approved_draft.draft_id, publish_at=moment,
    )

    assert [entry["state"] for entry in results] == [STATE_SCHEDULED, STATE_SCHEDULED]
    assert len({entry["scheduled_at"] for entry in results}) == 1


def test_unscheduling_returns_a_surface_to_idle_without_touching_the_others(
    surface_service: AINewsService, telegram_surface: str, approved_draft, fake_transport
) -> None:
    dzen = _dzen_surface(surface_service)
    moment = utc_now_naive() + timedelta(hours=2)
    surface_service.surfaces.schedule_many(
        surface_ids=[telegram_surface, dzen], entity_kind="post",
        entity_key=approved_draft.draft_id, publish_at=moment,
    )

    surface_service.surfaces.unschedule(
        surface_id=telegram_surface, entity_kind="post", entity_key=approved_draft.draft_id
    )

    states = {
        entry["surface_id"]: entry["state"]
        for entry in surface_service.surfaces.describe_all("post", approved_draft.draft_id)
    }
    assert states[telegram_surface] == STATE_IDLE
    assert states[dzen] == STATE_SCHEDULED


def test_deleting_a_surface_takes_its_publications_and_versions_with_it(
    surface_service: AINewsService, telegram_surface: str, approved_draft, fake_transport
) -> None:
    surface_service.surfaces.publish_now(
        surface_id=telegram_surface, entity_kind="post",
        entity_key=approved_draft.draft_id, actor="moderator",
    )
    surface_service.surfaces.save_override(
        surface_id=telegram_surface, entity_kind="post", entity_key=approved_draft.draft_id,
        title=None, body="версия", image_url=None, adapted_by="manual", actor="moderator",
    )

    surface_service.surfaces.delete_account(telegram_surface, "admin")

    for table in ("surface_publications", "surface_content"):
        left = surface_service.db.conn.execute(
            f"SELECT COUNT(*) AS n FROM {table} WHERE surface_id = ?", (telegram_surface,)
        ).fetchone()
        assert left["n"] == 0, table


def test_a_slug_survives_the_post_moving_to_another_day(
    surface_service: AINewsService, approved_draft
) -> None:
    """Dzen keys an article by its URL, so the id prefix -- not the date -- resolves it."""

    slug = publication_slug("2026-09-07", approved_draft.draft_id)
    assert slug.startswith("2026-09-07-")
    assert slug.endswith(approved_draft.draft_id[:8])


def test_a_saved_surface_never_returns_its_secret(
    surface_service: AINewsService, telegram_surface: str
) -> None:
    [account] = surface_service.surfaces.list_accounts()

    assert "123456789:TESTTOKEN" not in repr(account)
    assert account["secret_hint"] == "...OKEN"
    assert account["has_secret"] is True
    assert "secret_ciphertext" not in account


def test_editing_a_surface_without_sending_secrets_keeps_the_stored_token(
    surface_service: AINewsService, telegram_surface: str
) -> None:
    """The form cannot show a secret, so it cannot send one back unchanged."""

    surface_service.surfaces.save_account(
        surface_id=telegram_surface, kind="telegram", title="@renamed", enabled=True,
        config={"chat_id": "@renamed"}, secrets=None, actor="admin",
    )

    row = surface_service.surfaces.account(telegram_surface)
    assert surface_service.surfaces._secrets(row) == {"bot_token": "123456789:TESTTOKEN"}
