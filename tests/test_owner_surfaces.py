"""Expectations for owner-scoped publication surfaces, written before the code.

A message in a channel does not come back. The project rule is therefore that
every change to `app/surface_service.py` and `app/surfaces/*` is preceded by the
test that says what the change must do (`CLAUDE.md`, «Что необратимо»), and this
file is that test for the owner model: T-S1…T-S7 of
`docs/platform/plan-owner-model.md` §8.6, and T-S8 for the link a moderator's
messenger post carries to its channel's showcase (`channel-showcase-v1`).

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
from app.surfaces.base import CredentialCheck, PublicationReceipt, RenderedPost
from app.time_utils import utc_now_naive

MODERATOR_PASSWORD = "an-owner-surface-password"


class _CountingPublisher:
    """A surface that records what it was asked to deliver, and the payloads it rendered."""

    kind = "telegram"

    def __init__(self) -> None:
        self.deliveries: list[str] = []
        self.payloads: list = []

    def check(self):  # pragma: no cover - not the subject here
        raise NotImplementedError

    def render(self, payload):
        self.payloads.append(payload)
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
def checked_chats(monkeypatch) -> list[str]:
    """The chats whose credentials were checked: a stand-in answers instead of the provider.

    The real check asks MAX for `/me`; the socket guard refuses that, and a
    developer's loopback proxy lets it through, so the outcome would differ
    between CI and the developer's machine.
    """

    checked: list[str] = []

    class _Answering(_CountingPublisher):
        def __init__(self, chat_id: str) -> None:
            super().__init__()
            self._chat_id = chat_id

        def check(self) -> CredentialCheck:
            checked.append(self._chat_id)
            return CredentialCheck(ok=True, detail="ok")

    monkeypatch.setattr(
        "app.surface_service.build_publisher",
        lambda kind, *, secrets, config: _Answering(config["chat_id"]),
    )
    return checked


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
    service: AINewsService, *, kind: str, title: str, owner: str | None, config: dict[str, str],
    secrets: dict[str, str] | None = None,
) -> str:
    """A surface owned by `owner`.

    The owner is written directly so that this helper works both before and
    after `save_account` learns to take one: what these tests are about is the
    behaviour of the service once a surface has an owner, not how it got one.
    """

    account = service.surfaces.save_account(
        surface_id=None, kind=kind, title=title, enabled=True,
        config=config, secrets=secrets or {"bot_token": "a-token"}, actor="tester",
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


def _open_showcase(service: AINewsService, surface_id: str) -> dict:
    """The owner opens «Витрина» in the console: from then on the channel has one (design D5)."""

    service.channel_showcases.describe(surface_id, "moderator:editor.two")
    return dict(service.db.showcase_for_surface(surface_id))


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


def test_with_the_showcase_off_a_moderators_post_points_at_its_own_page(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str
) -> None:
    """The site is the administrator's showcase, so a moderator's post cannot
    send a reader there. With the channel's own showcase switched off
    (channel-showcase-v1), it points at its own technical page, under its own
    label -- the address every post carried before the showcase, and the one a
    moderator gets back by switching the showcase off."""

    theirs = _approved(surface_service, sample_raw_items, moderator_id, "2026-09-14")
    mine = _approved(surface_service, sample_raw_items, None, "2026-09-15")
    _open_showcase(surface_service, surfaces["their_max"])
    surface_service.channel_showcases.update(
        surfaces["their_max"], enabled=False, actor="moderator:editor.two"
    )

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


# --- T-S8: a moderator's messenger post opens its channel's showcase -------------
#
# channel-showcase-v1 (decision 15, OR-7). The link of a moderator's
# post in MAX or Telegram goes to the showcase of *that* channel, at the post,
# under the same «Читать полностью»; a showcase switched off gives the old
# address back. Dzen and the administrator's channels keep what they had. The
# first seven cases were committed as `xfail(strict=True)` before the commit
# that touched `build_payload`; the guards after them held before it too.

POST_DATE = "2026-09-14"
WEEK_KEY = "2026-09-20"
READ_IN_FULL = "Читать полностью"


def _showcase_link(showcase: dict, anchor: str, *, addressing: str = "fragment") -> str:
    """The address `CHANNEL_SHOWCASE_ADDRESSING` gives a showcase, spelled out (design D2)."""

    if addressing == "path":
        return f"https://site.test/c/{showcase['slug']}/{showcase['token']}#{anchor}"
    return f"https://site.test/c/#{showcase['slug']}/{showcase['token']}/{anchor}"


def _payload(service: AINewsService, surface_id: str, entity_kind: str, entity_key: str):
    return service.surfaces.build_payload(
        service.surfaces.account(surface_id), entity_kind, entity_key
    )


def _their_digest(service: AINewsService, sample_raw_items, moderator_id: str) -> str:
    """The moderator's approved digest of `WEEK_KEY`; returns its key."""

    _approved(service, sample_raw_items, moderator_id, "2026-09-15")
    service.build_weekly_digest(WEEK_KEY, ["2026-09-15"], owner_account_id=moderator_id)
    service.moderate_weekly_digest(
        WEEK_KEY, "approve-their-digest", "approve", "moderator:editor.two",
        owner_account_id=moderator_id,
    )
    return service.digest_key(WEEK_KEY, moderator_id)


def test_a_moderators_max_post_links_to_its_channel_showcase_at_the_post(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str
) -> None:
    theirs = _approved(surface_service, sample_raw_items, moderator_id, POST_DATE)
    showcase = _open_showcase(surface_service, surfaces["their_max"])

    payload = _payload(surface_service, surfaces["their_max"], "post", theirs)

    # The anchor is the post's `/news` segment: the showcase finds the post by
    # the eight characters of its id, even after it moved to another day.
    assert payload.public_url == _showcase_link(showcase, f"{POST_DATE}-{theirs[:8]}")
    assert payload.link_label == READ_IN_FULL


def test_the_link_takes_the_configured_form_of_the_address(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str, monkeypatch
) -> None:
    """`fragment` by default; `path` once P-2 has shown the host runs `c/.htaccess`."""

    theirs = _approved(surface_service, sample_raw_items, moderator_id, POST_DATE)
    showcase = _open_showcase(surface_service, surfaces["their_max"])
    monkeypatch.setattr(surface_service.settings, "channel_showcase_addressing", "path")

    payload = _payload(surface_service, surfaces["their_max"], "post", theirs)

    assert payload.public_url == _showcase_link(
        showcase, f"{POST_DATE}-{theirs[:8]}", addressing="path"
    )


def test_each_channel_links_to_its_own_showcase(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str
) -> None:
    """One showcase per channel (owner's decision 2): the same post in MAX and in
    Telegram carries two different tokens, each of its own channel."""

    theirs = _approved(surface_service, sample_raw_items, moderator_id, POST_DATE)
    on_max = _open_showcase(surface_service, surfaces["their_max"])
    on_telegram = _open_showcase(surface_service, surfaces["their_telegram"])
    anchor = f"{POST_DATE}-{theirs[:8]}"

    max_payload = _payload(surface_service, surfaces["their_max"], "post", theirs)
    telegram_payload = _payload(surface_service, surfaces["their_telegram"], "post", theirs)

    assert on_max["token"] != on_telegram["token"]
    assert max_payload.public_url == _showcase_link(on_max, anchor)
    assert telegram_payload.public_url == _showcase_link(on_telegram, anchor)
    assert telegram_payload.link_label == READ_IN_FULL


def test_a_moderators_digest_links_to_its_week_on_the_showcase(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str, monkeypatch
) -> None:
    digest_key = _their_digest(surface_service, sample_raw_items, moderator_id)
    showcase = _open_showcase(surface_service, surfaces["their_max"])

    payload = _payload(surface_service, surfaces["their_max"], "digest", digest_key)

    assert payload.public_url == _showcase_link(showcase, f"digest-{WEEK_KEY}")
    assert payload.link_label == READ_IN_FULL
    monkeypatch.setattr(surface_service.settings, "channel_showcase_addressing", "path")
    assert _payload(
        surface_service, surfaces["their_max"], "digest", digest_key
    ).public_url.endswith(f"/{showcase['token']}#digest-{WEEK_KEY}")


def test_the_max_message_carries_the_showcase_link(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str
) -> None:
    """What the reader gets in MAX: the showcase link under «Читать полностью».
    Rendered by the real adapter, which reaches no network to render."""

    from app.surfaces.max import MaxPublisher

    theirs = _approved(surface_service, sample_raw_items, moderator_id, POST_DATE)
    showcase = _open_showcase(surface_service, surfaces["their_max"])
    adapter = MaxPublisher(secrets={"bot_token": "a-token"}, config={"chat_id": "-70987654321098"})

    rendered = adapter.render(_payload(surface_service, surfaces["their_max"], "post", theirs))

    link = _showcase_link(showcase, f"{POST_DATE}-{theirs[:8]}")
    assert f'<a href="{link}">{READ_IN_FULL}</a>' in rendered.text
    assert "/news/" not in rendered.text


def test_the_first_message_of_a_channel_opens_its_showcase(
    surface_settings, surface_service: AINewsService, sample_raw_items, surfaces,
    moderator_id: str, publisher,
) -> None:
    """Nobody opened «Витрина» in the console: the first message the channel
    sends creates its showcase, enabled, and links to it (design D5 -- the row
    is created on the dispatch path, and only there). The link opens: the
    public read finds the post by the anchor the message carries."""

    theirs = _approved(surface_service, sample_raw_items, moderator_id, POST_DATE)
    anchor = f"{POST_DATE}-{theirs[:8]}"
    assert surface_service.db.showcase_for_surface(surfaces["their_max"]) is None

    surface_service.surfaces.publish_now(
        surface_id=surfaces["their_max"], entity_kind="post", entity_key=theirs,
        actor="moderator:editor.two",
    )

    showcase = surface_service.db.showcase_for_surface(surfaces["their_max"])
    assert showcase is not None
    assert showcase["enabled"] == 1
    assert showcase["created_by"] == "system:dispatch"
    assert publisher.payloads[-1].public_url == _showcase_link(dict(showcase), anchor)
    assert publisher.payloads[-1].link_label == READ_IN_FULL

    client = TestClient(build_app(settings=surface_settings, service=surface_service))
    answer = client.get(f"/api/public/showcases/{showcase['token']}", params={"focus": anchor})
    assert answer.status_code == 200, answer.text
    assert answer.json()["focus"]["anchor"] == anchor


def test_after_a_new_link_the_next_post_carries_the_new_token(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str
) -> None:
    theirs = _approved(surface_service, sample_raw_items, moderator_id, POST_DATE)
    before = _open_showcase(surface_service, surfaces["their_max"])
    surface_service.channel_showcases.rotate(surfaces["their_max"], "moderator:editor.two")
    after = dict(surface_service.db.showcase_for_surface(surfaces["their_max"]))

    payload = _payload(surface_service, surfaces["their_max"], "post", theirs)

    assert after["token"] != before["token"]
    assert payload.public_url == _showcase_link(after, f"{POST_DATE}-{theirs[:8]}")
    assert before["token"] not in payload.public_url


# Guards: these hold before the showcase link and after it.


def test_a_payload_built_outside_a_dispatch_creates_no_showcase(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str
) -> None:
    """Adapting, a review and the Dzen feed build a payload too. Only a message
    going out creates a showcase, so nothing mints a token for a channel that
    sends nothing (design D5)."""

    theirs = _approved(surface_service, sample_raw_items, moderator_id, POST_DATE)

    payload = _payload(surface_service, surfaces["their_max"], "post", theirs)

    assert payload.public_url.endswith(f"/news/{POST_DATE}-{theirs[:8]}")
    assert payload.link_label == READ_IN_FULL
    assert surface_service.db.showcase_for_surface(surfaces["their_max"]) is None


def test_a_switched_off_showcase_stays_off_when_a_message_goes_out(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str, publisher
) -> None:
    """The switch is the owner's: a message does not turn the showcase back on,
    and it goes out with the old address."""

    theirs = _approved(surface_service, sample_raw_items, moderator_id, POST_DATE)
    _open_showcase(surface_service, surfaces["their_max"])
    surface_service.channel_showcases.update(
        surfaces["their_max"], enabled=False, actor="moderator:editor.two"
    )

    surface_service.surfaces.publish_now(
        surface_id=surfaces["their_max"], entity_kind="post", entity_key=theirs,
        actor="moderator:editor.two",
    )

    assert publisher.payloads[-1].public_url.endswith(f"/news/{POST_DATE}-{theirs[:8]}")
    assert publisher.payloads[-1].link_label == READ_IN_FULL
    assert surface_service.db.showcase_for_surface(surfaces["their_max"])["enabled"] == 0


def test_with_the_showcase_off_a_moderators_digest_points_at_its_own_page(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str
) -> None:
    digest_key = _their_digest(surface_service, sample_raw_items, moderator_id)
    _open_showcase(surface_service, surfaces["their_max"])
    surface_service.channel_showcases.update(
        surfaces["their_max"], enabled=False, actor="moderator:editor.two"
    )

    payload = _payload(surface_service, surfaces["their_max"], "digest", digest_key)

    assert payload.public_url.endswith(f"/digest/{digest_key}")
    assert payload.link_label == READ_IN_FULL


def test_a_moderators_dzen_item_never_carries_a_showcase_token(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str, publisher
) -> None:
    """Dzen keys an article by its URL and needs a page of its own: its item
    points at `/news/{slug}`, whatever the moderator's messenger channels carry,
    and a message to Dzen creates no showcase."""

    dzen = _surface(
        surface_service, kind="dzen", title="Дзен модератора", owner=moderator_id,
        config={"author_name": "AI News Desk"}, secrets={"feed_token": "s3cret"},
    )
    theirs = _approved(surface_service, sample_raw_items, moderator_id, POST_DATE)
    showcase = _open_showcase(surface_service, surfaces["their_max"])

    feed_payload = _payload(surface_service, dzen, "post", theirs)
    surface_service.surfaces.publish_now(
        surface_id=dzen, entity_kind="post", entity_key=theirs, actor="moderator:editor.two",
    )

    for payload in (feed_payload, publisher.payloads[-1]):
        assert payload.public_url.endswith(f"/news/{POST_DATE}-{theirs[:8]}")
        assert "/c/" not in payload.public_url
        assert showcase["token"] not in payload.public_url
    assert surface_service.db.showcase_for_surface(dzen) is None


def test_the_administrators_messages_are_unchanged(
    surface_service: AINewsService, sample_raw_items, surfaces, publisher
) -> None:
    """The site is the administrator's showcase: their message still points at
    the archive, under the site's label, and their channel gets no showcase."""

    mine = _approved(surface_service, sample_raw_items, None, "2026-09-15")

    surface_service.surfaces.publish_now(
        surface_id=surfaces["admin_max"], entity_kind="post", entity_key=mine, actor="admin:alexa",
    )

    assert publisher.payloads[-1].link_label == ""
    assert publisher.payloads[-1].public_url.startswith("https://site.test/?week=")
    assert "/c/" not in publisher.payloads[-1].public_url
    assert surface_service.db.showcase_for_surface(surfaces["admin_max"]) is None


# --- T-S5: what the tick arms ----------------------------------------------------


def test_the_tick_arms_the_moderators_channels_once(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str
) -> None:
    """An approved post of a moderator whose automation is on goes to their
    channels at their publication time -- and never to the administrator's."""

    # Automation needs topics, and a moderator starts without any
    # (`moderator-empty-topic-plan-v1`).
    surface_service.editorial_for(moderator_id).update_topic_plan(
        {
            "topics": [{"slug": "pharma_rules", "label_ru": "Фарма", "label_en": "Pharma", "keywords": ["ai"]}],
            "schedule": {str(weekday): "pharma_rules" for weekday in range(5)},
        },
        actor="moderator:editor.two",
    )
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
    surface_settings, surface_service: AINewsService, surfaces, moderator_id: str, sign_in,
    checked_chats: list[str],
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
    assert admin.post(f"/api/surfaces/{foreign}/check").status_code == 200
    # Only the owner's check reached the channel; the moderator's 404 asked nobody.
    assert checked_chats == ["-70123456789012"]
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


def test_a_review_is_allowed_or_refused_by_its_own_owners_provider(
    surface_service: AINewsService, sample_raw_items, surfaces, moderator_id: str, monkeypatch
) -> None:
    """«Дополнительные циклы» need an editor, DeepSeek or GigaChat, and whether
    there is one is the material owner's selection -- not the one the last
    generation, somebody else's, left on the shared generator (ADR-002).

    Both ways round: an owner on DeepSeek is not refused for a moderator's
    local provider, and a moderator on the local provider is not let through
    by the administrator's DeepSeek -- their loop would hand the text back
    untouched, and the console would show it as reviewed.
    """

    from app.usage_tracking import current_account

    admin = str(surface_service.admin_account_id)
    mine = _approved(surface_service, sample_raw_items, admin, "2026-09-14")
    theirs = _approved(surface_service, sample_raw_items, moderator_id, "2026-09-15")
    # Writing the posts queued their adaptations on the worker; each applies its
    # owner to the generator, so they have to be over before it is set up here.
    assert surface_service.surfaces.wait_for_adaptations(timeout=30)

    # A key only now, after the local template wrote the posts: from here on the
    # one model call is the review, and it is answered below.
    monkeypatch.setattr(surface_service.settings, "deepseek_api_key", "a-test-key")
    surface_service.editorial_for(admin).update_provider_settings(content_provider="deepseek")
    surface_service.editorial_for(moderator_id).update_provider_settings(content_provider="local")
    for surface_id, draft_id in ((surfaces["admin_telegram"], mine), (surfaces["their_telegram"], theirs)):
        surface_service.surfaces.save_override(
            surface_id=surface_id, entity_kind="post", entity_key=draft_id,
            title=None, body="Версия для канала.", image_url=None,
            adapted_by="manual", actor="moderator:editor.two",
        )
    reviewed: list[str | None] = []

    def recording_review(body, **_kwargs):
        reviewed.append(current_account())
        return body

    monkeypatch.setattr(
        surface_service.generator, "run_messenger_editorial_review", recording_review
    )

    # The moderator's generation ran last: the generator holds their local provider.
    with surface_service.owner_generation(moderator_id):
        pass
    surface_service.surfaces.review(
        surface_id=surfaces["admin_telegram"], entity_kind="post", entity_key=mine,
        actor="admin:alexa", rounds=1, request_id="review-mine",
    )
    assert reviewed == [admin]

    # The administrator's ran last: the generator holds DeepSeek, which is not theirs.
    with surface_service.owner_generation(admin):
        pass
    with pytest.raises(ValueError, match="needs a DeepSeek or GigaChat provider; current is 'local'"):
        surface_service.surfaces.review(
            surface_id=surfaces["their_telegram"], entity_kind="post", entity_key=theirs,
            actor="moderator:editor.two", rounds=1, request_id="review-theirs",
        )
    assert reviewed == [admin]
