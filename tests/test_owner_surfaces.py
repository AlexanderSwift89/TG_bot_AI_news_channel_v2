"""Expectations for owner-scoped publication surfaces, written before the code.

A message in a channel does not come back. The project rule is therefore that
every change to `app/surface_service.py` and `app/surfaces/*` is preceded by the
test that says what the change must do (`CLAUDE.md`, «Что необратимо»), and this
file is that test for the owner model: T-S1…T-S7 of
`docs/platform/plan-owner-model.md` §8.6.

Every case here is `xfail(strict=True)` until the commit that earns it removes
the marker -- strict, so a case that starts passing by accident fails the suite
instead of quietly becoming a lie.

The worst outcome this file exists to prevent: a moderator's post delivered to
the administrator's production MAX channel. That is invariant I-3, and it is
checked in two places on purpose -- when a publication is armed and again inside
the dispatcher, under `db.lock`, because a row can reach the table by other
means than the arming path.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.moderation_api import build_app
from app.service import AINewsService
from app.surface_service import STATE_FAILED, STATE_IDLE, STATE_PUBLISHED, STATE_SCHEDULED
from app.surfaces.base import PublicationReceipt, RenderedPost
from app.time_utils import utc_now_naive

MODERATOR_PASSWORD = "an-owner-surface-password"


class _CountingPublisher:
    """A surface that records what it was asked to deliver."""

    kind = "telegram"

    def __init__(self) -> None:
        self.deliveries: list[str] = []

    def check(self):  # pragma: no cover - not the subject here
        raise NotImplementedError

    def render(self, payload):
        return RenderedPost(text=payload.body, visible_length=len(payload.body), limit=100_000)

    def publish(self, rendered, *, idempotency_key):
        self.deliveries.append(idempotency_key)
        return PublicationReceipt(external_id=str(len(self.deliveries)), detail="ok")

    def retract(self, receipt):  # pragma: no cover - not the subject here
        raise NotImplementedError


@pytest.fixture()
def publisher(monkeypatch) -> _CountingPublisher:
    counting = _CountingPublisher()
    monkeypatch.setattr(
        "app.surface_service.build_publisher",
        lambda kind, *, secrets, config: counting,
    )
    return counting


@pytest.fixture()
def moderator_id(surface_service: AINewsService) -> str:
    account_id = new_account_id()
    surface_service.db.insert_account(
        account_id=account_id,
        login="editor.two",
        role=ROLE_MODERATOR,
        password_hash=hash_password(MODERATOR_PASSWORD),
        email="editor.two@ainewsdesk.ru",
    )
    return account_id


def _surface(
    service: AINewsService, *, kind: str, title: str, owner: str | None, config: dict[str, str]
) -> str:
    """A surface owned by `owner`.

    The owner is written directly so that this helper works both before and
    after `save_account` learns to take one: what these tests are about is the
    behaviour of the service once a surface has an owner, not how it got one.
    """

    account = service.surfaces.save_account(
        surface_id=None, kind=kind, title=title, enabled=True,
        config=config, secrets={"bot_token": "a-token"}, actor="tester",
    )
    surface_id = str(account["surface_id"])
    with service.db.lock:
        service.db.conn.execute(
            "UPDATE surface_accounts SET owner_account_id = ? WHERE surface_id = ?",
            (owner, surface_id),
        )
        service.db.conn.commit()
    return surface_id


@pytest.fixture()
def surfaces(surface_service: AINewsService, moderator_id: str) -> dict[str, str]:
    """One Telegram and one MAX surface for each of the two owners."""

    admin = str(surface_service.admin_account_id)
    return {
        "admin_telegram": _surface(
            surface_service, kind="telegram", title="@admin_channel", owner=admin,
            config={"chat_id": "@admin_channel"},
        ),
        "admin_max": _surface(
            surface_service, kind="max", title="MAX администратора", owner=admin,
            config={"chat_id": "-70123456789012"},
        ),
        "their_telegram": _surface(
            surface_service, kind="telegram", title="@their_channel", owner=moderator_id,
            config={"chat_id": "@their_channel"},
        ),
        "their_max": _surface(
            surface_service, kind="max", title="MAX модератора", owner=moderator_id,
            config={"chat_id": "-70987654321098"},
        ),
    }


def _approved(service: AINewsService, sample_raw_items, owner: str | None, post_date: str) -> str:
    draft = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date=post_date, owner_account_id=owner
    )
    service.moderate(
        draft.draft_id, request_id=f"approve-{post_date}-{owner or 'admin'}",
        action="approve", actor="moderator:editor.two",
    )
    return draft.draft_id


# --- T-S1: a foreign surface does not exist for this material ---------------------


def test_a_foreign_surface_cannot_be_armed(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str
) -> None:
    """Their post, the administrator's channel: refused, and nothing written.

    `ValueError("surface not found")` rather than a forbidden: the existence of
    somebody else's channel is not this owner's business.
    """

    theirs = _approved(surface_service, sample_raw_items, moderator_id, "2026-09-14")

    with pytest.raises(ValueError, match="surface not found"):
        surface_service.surfaces.schedule(
            surface_id=surfaces["admin_max"], entity_kind="post", entity_key=theirs,
            publish_at=None,
        )
    with pytest.raises(ValueError, match="surface not found"):
        surface_service.surfaces.schedule_many(
            surface_ids=[surfaces["their_telegram"], surfaces["admin_max"]],
            entity_kind="post", entity_key=theirs, publish_at=None,
        )
    with pytest.raises(ValueError, match="surface not found"):
        surface_service.surfaces.publish_now(
            surface_id=surfaces["admin_max"], entity_kind="post", entity_key=theirs,
            actor="moderator:editor.two",
        )
    # Not even the row that arming would have created.
    assert surface_service.db.conn.execute(
        "SELECT COUNT(*) FROM surface_publications WHERE surface_id = ?",
        (surfaces["admin_max"],),
    ).fetchone()[0] == 0


def test_a_crossed_row_is_refused_by_the_dispatcher(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str, publisher
) -> None:
    """The second place I-3 is checked, for a row that reached the table some
    other way: the publisher is never called, and the failure is not retried --
    somebody has to look at it."""

    theirs = _approved(surface_service, sample_raw_items, moderator_id, "2026-09-14")
    now = utc_now_naive()
    with surface_service.db.lock:
        surface_service.db.conn.execute(
            "INSERT INTO surface_publications(surface_id, entity_kind, entity_key, state, "
            "scheduled_at, created_at, updated_at) VALUES(?, 'post', ?, ?, ?, ?, ?)",
            (
                surfaces["admin_max"], theirs, STATE_SCHEDULED,
                (now - timedelta(minutes=1)).isoformat(), now.isoformat(), now.isoformat(),
            ),
        )
        surface_service.db.conn.commit()

    surface_service.surfaces.dispatch_due()

    row = surface_service.db.conn.execute(
        "SELECT state, next_attempt_at, last_error FROM surface_publications WHERE surface_id = ?",
        (surfaces["admin_max"],),
    ).fetchone()
    assert publisher.deliveries == []
    assert row["state"] == STATE_FAILED
    assert row["next_attempt_at"] is None


# --- T-S2: what a material's surfaces are ----------------------------------------


def test_only_the_owners_surfaces_are_offered(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str
) -> None:
    theirs = _approved(surface_service, sample_raw_items, moderator_id, "2026-09-14")
    mine = _approved(surface_service, sample_raw_items, None, "2026-09-15")

    described_theirs = {
        entry["surface_id"] for entry in surface_service.surfaces.describe_all("post", theirs)
    }
    described_mine = {
        entry["surface_id"] for entry in surface_service.surfaces.describe_all("post", mine)
    }

    assert described_theirs == {surfaces["their_telegram"], surfaces["their_max"]}
    assert described_mine == {surfaces["admin_telegram"], surfaces["admin_max"]}
    # MAX follows the Telegram channel *of its own owner*, so only the holder is
    # a target -- adapting it adapts both.
    assert {surface_id for surface_id, _ in surface_service.surfaces.adaptation_targets(moderator_id)} == {
        surfaces["their_telegram"],
    }
    assert {surface_id for surface_id, _ in surface_service.surfaces.adaptation_targets()} == {
        surfaces["admin_telegram"],
    }


# --- T-S3: who holds a shared version --------------------------------------------


def test_a_shared_version_is_held_within_one_owner(
    surface_service: AINewsService, surfaces, moderator_id: str
) -> None:
    """MAX carries the Telegram version -- of its own owner. The administrator's
    Telegram must not hold the version of a moderator's MAX channel."""

    holder = surface_service.surfaces._version_holder(
        surface_service.surfaces.account(surfaces["their_max"])
    )

    assert holder is not None
    assert str(holder["surface_id"]) == surfaces["their_telegram"]


# --- T-S4: where a messenger post points -----------------------------------------


def test_a_moderators_post_points_at_its_own_page(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str
) -> None:
    """The site is the administrator's showcase, so a moderator's post cannot
    send a reader there: it points at its own technical page, under its own
    label."""

    theirs = _approved(surface_service, sample_raw_items, moderator_id, "2026-09-14")
    mine = _approved(surface_service, sample_raw_items, None, "2026-09-15")

    their_payload = surface_service.surfaces.build_payload(
        surface_service.surfaces.account(surfaces["their_max"]), "post", theirs
    )
    my_payload = surface_service.surfaces.build_payload(
        surface_service.surfaces.account(surfaces["admin_max"]), "post", mine
    )

    # The slug is the day plus a prefix of the draft id, the same address Dzen
    # keys an article by (`publication_slug`).
    assert their_payload.public_url.endswith(f"/news/2026-09-14-{theirs[:8]}")
    assert their_payload.link_label == "Читать полностью"
    # The administrator's post still sends the reader to the site's archive,
    # under the label it always had.
    assert my_payload.link_label == ""
    assert my_payload.public_url.startswith("https://site.test/?week=")


# --- T-S5: what the tick arms ----------------------------------------------------


def test_the_tick_arms_the_moderators_channels_once(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str
) -> None:
    """An approved post of a moderator whose automation is on goes to their
    channels at their publication time -- and never to the administrator's."""

    surface_service.editorial_for(moderator_id).update_daily_schedule(
        True, actor="moderator:editor.two"
    )
    monday = "2026-08-03"
    _approved(surface_service, sample_raw_items, moderator_id, monday)
    now = datetime(2026, 8, 3, 12, 0, tzinfo=ZoneInfo(surface_service.settings.timezone))

    first = surface_service.run_scheduler_tick(now=now)
    second = surface_service.run_scheduler_tick(now=now)

    assert first["owners"][moderator_id]["action"] == "daily_surfaces_scheduled"
    assert second["owners"][moderator_id]["action"] != "daily_surfaces_scheduled"
    armed = {
        str(row["surface_id"])
        for row in surface_service.db.conn.execute(
            "SELECT surface_id FROM surface_publications WHERE state = ?", (STATE_SCHEDULED,)
        )
    }
    assert armed == {surfaces["their_telegram"], surfaces["their_max"]}


# --- T-S6: who may manage a surface ----------------------------------------------


def test_a_surface_belongs_to_whoever_created_it(
    surface_settings, surface_service: AINewsService, surfaces, moderator_id: str, sign_in
) -> None:
    """A moderator manages their own channels and cannot see anybody else's; the
    shared operations token manages none."""

    app = build_app(settings=surface_settings, service=surface_service)
    admin = TestClient(app)
    sign_in(admin, surface_settings.moderator_login, surface_settings.moderator_password)
    theirs = TestClient(app)
    sign_in(theirs, "editor.two", MODERATOR_PASSWORD)

    listed = {item["surface_id"] for item in theirs.get("/api/surfaces").json()["surfaces"]}
    assert listed == {surfaces["their_telegram"], surfaces["their_max"]}

    created = theirs.post(
        "/api/surfaces",
        json={
            "kind": "telegram", "title": "@second_channel", "enabled": True,
            "config": {"chat_id": "@second_channel"}, "secrets": {"bot_token": "t"},
        },
    )
    assert created.status_code == 200, created.text
    assert surface_service.db.conn.execute(
        "SELECT owner_account_id FROM surface_accounts WHERE surface_id = ?",
        (created.json()["surface_id"],),
    ).fetchone()[0] == moderator_id

    foreign = surfaces["admin_max"]
    patched = theirs.patch(
        f"/api/surfaces/{foreign}",
        json={
            "kind": "max", "title": "MAX администратора", "enabled": False,
            "config": {"chat_id": "-70123456789012"},
        },
    )
    assert patched.status_code == 404 and patched.json()["code"] == "not_found"
    assert theirs.delete(f"/api/surfaces/{foreign}").status_code == 404
    assert theirs.post(f"/api/surfaces/{foreign}/check").status_code == 404
    # The administrator still manages their own as before, and still cannot see
    # the moderator's in their own list.
    assert {item["surface_id"] for item in admin.get("/api/surfaces").json()["surfaces"]} == {
        surfaces["admin_telegram"], surfaces["admin_max"],
    }
    assert admin.post(f"/api/surfaces/{foreign}/check").status_code in (200, 400, 409)
    # A channel carries a credential, so the shared operations token manages none.
    token = TestClient(app)
    assert token.post(
        "/api/surfaces",
        json={
            "kind": "telegram", "title": "@token_channel", "enabled": True,
            "config": {"chat_id": "@token_channel"}, "secrets": {"bot_token": "t"},
        },
        headers={"X-Moderator-Token": surface_settings.moderator_token},
    ).status_code == 403


def test_a_title_another_owner_took_is_a_refusal_and_not_a_crash(
    surface_settings, surface_service: AINewsService, surfaces, moderator_id: str, sign_in
) -> None:
    """The title of a surface is unique across the service, and the platform
    stage did not rebuild that constraint (plan R7, §1.1 of the deployment
    guide). So two owners will collide -- and the second one must be told, not
    handed a 500: `sqlite3.IntegrityError` is not a `ValueError`, so nothing in
    the transport would classify it.

    What the refusal may not do is name the channel: the asker learns that this
    title is unavailable, which they need, and nothing about whose it is.
    """

    app = build_app(settings=surface_settings, service=surface_service)
    theirs = TestClient(app)
    sign_in(theirs, "editor.two", MODERATOR_PASSWORD)

    taken = theirs.post(
        "/api/surfaces",
        json={
            "kind": "telegram", "title": "@admin_channel", "enabled": True,
            "config": {"chat_id": "@admin_channel"}, "secrets": {"bot_token": "t"},
        },
    )

    assert taken.status_code == 409, taken.text
    assert taken.json()["code"] == "surface_title_taken"
    # Nothing was created, and the administrator's row is untouched.
    assert surface_service.db.conn.execute(
        "SELECT COUNT(*) FROM surface_accounts WHERE title = '@admin_channel'"
    ).fetchone()[0] == 1
    assert surface_service.db.conn.execute(
        "SELECT owner_account_id FROM surface_accounts WHERE title = '@admin_channel'"
    ).fetchone()[0] == str(surface_service.admin_account_id)


# --- T-S7: the dispatcher serves everybody ---------------------------------------


# Not an expectation: this one passes today. It is here because the owner model
# must not narrow it -- `dispatch_due` scans by moment, not by owner, and the
# scoping added around it must leave that alone.
def test_the_dispatcher_delivers_due_rows_of_every_owner(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str, publisher
) -> None:
    """The owner model scopes what may be armed, not what is sent: one pass of
    `dispatch_due` serves every owner's due row."""

    theirs = _approved(surface_service, sample_raw_items, moderator_id, "2026-09-14")
    mine = _approved(surface_service, sample_raw_items, None, "2026-09-15")
    due = utc_now_naive() - timedelta(seconds=1)
    surface_service.surfaces.schedule(
        surface_id=surfaces["their_telegram"], entity_kind="post", entity_key=theirs, publish_at=due
    )
    surface_service.surfaces.schedule(
        surface_id=surfaces["admin_telegram"], entity_kind="post", entity_key=mine, publish_at=due
    )

    surface_service.surfaces.dispatch_due()

    states = {
        str(row["surface_id"]): str(row["state"])
        for row in surface_service.db.conn.execute(
            "SELECT surface_id, state FROM surface_publications"
        )
    }
    assert states[surfaces["their_telegram"]] == STATE_PUBLISHED
    assert states[surfaces["admin_telegram"]] == STATE_PUBLISHED
    assert len(publisher.deliveries) == 2
    assert STATE_IDLE not in states.values()


def test_release_control_reports_the_channels_of_a_desk_with_no_site(
    surface_settings, surface_service: AINewsService, sample_raw_items, surfaces,
    moderator_id: str, sign_in, publisher,
) -> None:
    """«Контроль выпуска» of a moderator answers from their channels: the site's
    publication stage means nothing to a desk that has no site."""

    app = build_app(settings=surface_settings, service=surface_service)
    theirs = TestClient(app)
    sign_in(theirs, "editor.two", MODERATOR_PASSWORD)
    draft_id = _approved(surface_service, sample_raw_items, moderator_id, "2026-09-14")

    def stage() -> dict[str, str]:
        status = theirs.get("/api/pipeline/status/latest").json()
        return next(entry for entry in status["stages"] if entry["name"] == "publish")

    assert stage() == {"name": "publish", "status": "pending", "result": "no surface armed yet"}

    surface_service.surfaces.schedule(
        surface_id=surfaces["their_telegram"], entity_kind="post", entity_key=draft_id,
        publish_at=utc_now_naive() + timedelta(hours=1),
    )
    armed = stage()
    assert armed["status"] == "running" and "armed on 1 of 2" in armed["result"]

    surface_service.surfaces.publish_now(
        surface_id=surfaces["their_max"], entity_kind="post", entity_key=draft_id,
        actor="moderator:editor.two",
    )
    sent = stage()
    assert sent["status"] == "running" and "armed on 1 of 2" in sent["result"]


def test_an_adaptation_and_a_review_are_billed_to_the_material(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str, monkeypatch
) -> None:
    """Both are model calls, and both belong to whoever owns the material --
    whoever pressed the button (`owner-editorial-settings-v1` T4). Read at the
    moment of the call, because that is the only moment the context exists."""

    from app.usage_tracking import current_account

    theirs = _approved(surface_service, sample_raw_items, moderator_id, "2026-09-14")
    accounts: list[str | None] = []

    def recording_adapt(*args, **kwargs):
        accounts.append(current_account())
        return "адаптированный текст"

    def recording_review(*args, **kwargs):
        accounts.append(current_account())
        return "отредактированный текст"

    monkeypatch.setattr(surface_service.generator, "adapt_for_surface", recording_adapt)
    monkeypatch.setattr(
        surface_service.generator, "run_messenger_editorial_review", recording_review
    )
    # The review refuses a local provider before it reaches the model; the
    # subject here is whose account pays, not which network answers.
    monkeypatch.setattr(surface_service.generator, "resolve_review_provider", lambda: "deepseek")
    monkeypatch.setattr(surface_service.settings, "editorial_review_enabled", True)

    surface_service.surfaces.adapt(
        surface_id=surfaces["their_telegram"], entity_kind="post", entity_key=theirs,
        actor="admin:alexa",
    )
    surface_service.surfaces.review(
        surface_id=surfaces["their_telegram"], entity_kind="post", entity_key=theirs,
        actor="admin:alexa", rounds=1, request_id="review-owner",
    )

    assert accounts == [moderator_id, moderator_id]
