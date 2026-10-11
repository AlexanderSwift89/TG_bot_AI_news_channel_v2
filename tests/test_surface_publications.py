"""Per-surface versions and per-surface moments.

The feature this file pins is the whole point of the change: a post may go to
Telegram at one time with one text and to Dzen at another time with another,
and neither implies anything about the other or about the website.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.calendar_logic import week_key_for_date
from app.service import AINewsService
from app.surface_service import (
    STATE_IDLE,
    STATE_PUBLISHED,
    STATE_SCHEDULED,
    publication_slug,
)
from app.surfaces.local import LocalPublisher
from app.time_utils import utc_now_naive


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


# -- one version for both messengers -----------------------------------------


def test_max_publishes_the_telegram_version_verbatim(
    surface_service: AINewsService, telegram_surface: str, max_surface: str, approved_draft
) -> None:
    """A MAX post is the Telegram post: adapt or edit Telegram, and MAX follows."""

    max_account = surface_service.surfaces.account(max_surface)

    before = surface_service.surfaces.build_payload(max_account, "post", approved_draft.draft_id)
    assert before.body == approved_draft.body_ru

    surface_service.surfaces.save_override(
        surface_id=telegram_surface, entity_kind="post", entity_key=approved_draft.draft_id,
        title=None, body="Заголовок\n\n🚀 Версия для мессенджеров.", image_url=None,
        adapted_by="manual", actor="moderator",
    )

    after = surface_service.surfaces.build_payload(max_account, "post", approved_draft.draft_id)
    assert after.body == "Заголовок\n\n🚀 Версия для мессенджеров."
    described = surface_service.surfaces.describe(max_surface, "post", approved_draft.draft_id)
    assert described["shared_from"] == {
        "kind": "telegram", "kind_title_ru": "Telegram", "kind_title_en": "Telegram",
        "surface_id": telegram_surface, "title": "@test_channel",
    }
    assert described["effective_body"] == "Заголовок\n\n🚀 Версия для мессенджеров."
    # The buttons stay on the MAX card; the console routes them to the holder.
    assert {"adapt", "edit", "publish"} <= set(described["actions"])


def test_a_max_only_version_is_ignored_while_telegram_holds_the_shared_one(
    surface_service: AINewsService, telegram_surface: str, max_surface: str, approved_draft
) -> None:
    surface_service.surfaces.save_override(
        surface_id=max_surface, entity_kind="post", entity_key=approved_draft.draft_id,
        title=None, body="Своя версия MAX.", image_url=None,
        adapted_by="manual", actor="moderator",
    )
    max_account = surface_service.surfaces.account(max_surface)

    payload = surface_service.surfaces.build_payload(max_account, "post", approved_draft.draft_id)

    assert payload.body == approved_draft.body_ru


def test_max_stands_alone_without_an_enabled_telegram_surface(
    surface_service: AINewsService, telegram_surface: str, max_surface: str, approved_draft
) -> None:
    telegram = surface_service.surfaces.account(telegram_surface)
    surface_service.surfaces.save_account(
        surface_id=telegram_surface, kind="telegram", title=str(telegram["title"]),
        enabled=False, config={"chat_id": "@test_channel"}, secrets=None, actor="tester",
    )
    surface_service.surfaces.save_override(
        surface_id=max_surface, entity_kind="post", entity_key=approved_draft.draft_id,
        title=None, body="Своя версия MAX.", image_url=None,
        adapted_by="manual", actor="moderator",
    )
    max_account = surface_service.surfaces.account(max_surface)

    payload = surface_service.surfaces.build_payload(max_account, "post", approved_draft.draft_id)
    described = surface_service.surfaces.describe(max_surface, "post", approved_draft.draft_id)

    assert payload.body == "Своя версия MAX."
    assert described["shared_from"] is None


def test_the_console_is_told_what_kind_a_surface_is(
    surface_service: AINewsService, telegram_surface: str, approved_draft
) -> None:
    described = surface_service.surfaces.describe(telegram_surface, "post", approved_draft.draft_id)

    assert described["kind_title_ru"] == "Telegram"
    assert described["kind_title_en"] == "Telegram"
    assert described["effective_body"] == approved_draft.body_ru


def test_the_site_host_reaches_the_renderer(
    surface_service: AINewsService, telegram_surface: str, approved_draft
) -> None:
    account = surface_service.surfaces.account(telegram_surface)

    payload = surface_service.surfaces.build_payload(account, "post", approved_draft.draft_id)

    assert payload.site_host == "site.test"


def _published_id(service: AINewsService, draft_id: str) -> int:
    row = service.db.conn.execute(
        "SELECT id FROM published_posts WHERE draft_id = ?", (draft_id,)
    ).fetchone()
    assert row is not None
    return int(row["id"])


def test_a_messenger_links_to_the_archive_card_not_the_dzen_slug(
    surface_service: AINewsService, telegram_surface: str, max_surface: str, approved_draft
) -> None:
    """«Читать на …» opens the SPA card, never `/news/{date}-{draft prefix}`."""

    post_date = "2026-09-07"
    surface_service.publish_if_approved(approved_draft.draft_id, post_date)
    post_id = _published_id(surface_service, approved_draft.draft_id)
    week = week_key_for_date(date.fromisoformat(post_date)).isoformat()
    expected = f"https://site.test/?week={week}#post-{post_id}"

    telegram = surface_service.surfaces.build_payload(
        surface_service.surfaces.account(telegram_surface), "post", approved_draft.draft_id
    )
    max_payload = surface_service.surfaces.build_payload(
        surface_service.surfaces.account(max_surface), "post", approved_draft.draft_id
    )

    assert telegram.public_url == expected
    assert max_payload.public_url == expected
    assert "/news/" not in telegram.public_url
    assert approved_draft.draft_id[:8] not in telegram.public_url
    assert telegram.site_host == "site.test"


def test_dzen_still_addresses_the_resolvable_slug_page(
    surface_service: AINewsService, approved_draft
) -> None:
    post_date = "2026-09-07"
    surface_service.publish_if_approved(approved_draft.draft_id, post_date)
    dzen = _dzen_surface(surface_service)
    payload = surface_service.surfaces.build_payload(
        surface_service.surfaces.account(dzen), "post", approved_draft.draft_id
    )
    slug = publication_slug(post_date, approved_draft.draft_id)

    assert payload.public_url == f"https://site.test/news/{slug}"
    assert slug.endswith(approved_draft.draft_id[:8])


def test_a_partial_delivery_is_published_with_a_warning_and_its_reply_ids(
    surface_service: AINewsService, telegram_surface: str, approved_draft, monkeypatch
) -> None:
    """The post reached the channel; the replies did not. That is not a retry."""

    from app.surfaces.base import PublicationReceipt

    class _Partial(LocalPublisher):
        def publish(self, rendered, *, idempotency_key):
            return PublicationReceipt(
                external_id="main-1", followup_ids=("reply-1",),
                warning="пост отправлен, но ответ (2 из 2) не доставлен: flood",
            )

    monkeypatch.setattr(
        "app.surface_service.build_publisher",
        lambda kind, *, secrets, config: _Partial(secrets=secrets, config=config),
    )

    result = surface_service.surfaces.publish_now(
        surface_id=telegram_surface, entity_kind="post",
        entity_key=approved_draft.draft_id, actor="moderator",
    )

    assert result["state"] == STATE_PUBLISHED
    assert "не доставлен" in result["last_error"]
    record = surface_service.db.conn.execute(
        "SELECT followup_ids_json FROM surface_publications WHERE surface_id = ?",
        (telegram_surface,),
    ).fetchone()
    assert record["followup_ids_json"] == '["reply-1"]'


def test_retract_hands_the_reply_ids_back_to_the_publisher(
    surface_service: AINewsService, telegram_surface: str, approved_draft, monkeypatch
) -> None:
    from app.surfaces.base import PublicationReceipt

    seen: list[PublicationReceipt] = []

    class _Recording(LocalPublisher):
        def publish(self, rendered, *, idempotency_key):
            return PublicationReceipt(external_id="main-1", followup_ids=("reply-1", "reply-2"))

        def retract(self, receipt):
            seen.append(receipt)

    monkeypatch.setattr(
        "app.surface_service.build_publisher",
        lambda kind, *, secrets, config: _Recording(secrets=secrets, config=config),
    )
    surface_service.surfaces.publish_now(
        surface_id=telegram_surface, entity_kind="post",
        entity_key=approved_draft.draft_id, actor="moderator",
    )

    surface_service.surfaces.retract(
        surface_id=telegram_surface, entity_kind="post",
        entity_key=approved_draft.draft_id, actor="moderator",
    )

    assert seen[0].external_id == "main-1"
    assert seen[0].followup_ids == ("reply-1", "reply-2")


# -- the weekly digest goes the same way ------------------------------------


def _digest_row(service: AINewsService, week_key: str = "2026-08-09") -> str:
    service.db.conn.execute(
        """
        INSERT INTO weekly_summaries(
          week_key, state, body_ru, body_en, image_url, source_links_json, created_at,
          visibility, metadata_json, owner_account_id, digest_id
        ) VALUES(?, 'published', ?, NULL, NULL, ?, ?, 'public', '{}', ?, ?)
        """,
        (
            week_key,
            "Дайджест недели\n\nПервый вывод.\n\nВторой вывод.",
            '[{"title": "Первый источник", "url": "https://a.test/1"},'
            ' {"title": "Второй источник", "url": "https://b.test/2"}]',
            utc_now_naive().isoformat(),
            # The administrator's digest, whose key is the bare week -- what the
            # build writes, and what every reference to it uses.
            service.admin_account_id,
            service.digest_key(week_key),
        ),
    )
    service.db.conn.commit()
    return week_key


def test_a_digest_is_published_to_a_messenger_like_a_post(
    surface_service: AINewsService, telegram_surface: str, max_surface: str
) -> None:
    """The same one message, addressed at the archive digest card rather than a Dzen path."""

    from app.surfaces.telegram import TelegramPublisher

    week_key = _digest_row(surface_service)
    account = surface_service.surfaces.account(telegram_surface)

    payload = surface_service.surfaces.build_payload(account, "digest", week_key)
    rendered = TelegramPublisher(
        secrets={"bot_token": "1:AA"}, config={"chat_id": "@channel"}
    ).render(payload)

    assert payload.public_url == "https://site.test/?week=2026-08-09#digest"
    assert rendered.text.startswith("<b>Дайджест недели</b>")
    assert "Читать на site.test" in rendered.text
    assert rendered.followups == ()

    described = surface_service.surfaces.describe_all("digest", week_key)
    # The holder of the shared version first, then the surface that follows it.
    assert [entry["kind"] for entry in described] == ["telegram", "max"]
    assert described[1]["shared_from"]["surface_id"] == telegram_surface
    assert described[0]["effective_body"].startswith("Дайджест недели")


def test_a_digest_version_lives_apart_from_the_post_version(
    surface_service: AINewsService, telegram_surface: str, approved_draft
) -> None:
    week_key = _digest_row(surface_service)
    surface_service.surfaces.save_override(
        surface_id=telegram_surface, entity_kind="digest", entity_key=week_key,
        title=None, body="Дайджест\n\n📰 Коротко о неделе.", image_url=None,
        adapted_by="manual", actor="moderator",
    )

    digest = surface_service.surfaces.describe(telegram_surface, "digest", week_key)
    post = surface_service.surfaces.describe(telegram_surface, "post", approved_draft.draft_id)

    assert digest["has_override"] is True
    assert post["has_override"] is False


# -- after publication, the work is not over -----------------------------------


def test_every_settled_state_keeps_adapt_edit_and_publish() -> None:
    """A mistake noticed after the post went out is fixed and republished, not lived with."""

    from app.surface_service import STATE_FAILED, STATE_RETRACTED, SURFACE_ACTIONS

    for state in (STATE_IDLE, STATE_SCHEDULED, STATE_PUBLISHED, STATE_FAILED, STATE_RETRACTED):
        assert {"adapt", "edit", "publish"} <= set(SURFACE_ACTIONS[state]), state


def test_republishing_takes_the_old_message_down_first(
    surface_service: AINewsService, telegram_surface: str, approved_draft, monkeypatch
) -> None:
    from app.surfaces.base import PublicationReceipt

    log: list[tuple[str, str]] = []

    class _Channel(LocalPublisher):
        counter = 0

        def publish(self, rendered, *, idempotency_key):
            _Channel.counter += 1
            log.append(("publish", rendered.text[:20]))
            return PublicationReceipt(external_id=f"msg-{_Channel.counter}", followup_ids=(f"reply-{_Channel.counter}",))

        def retract(self, receipt):
            log.append(("retract", receipt.external_id + "+" + ",".join(receipt.followup_ids)))

    monkeypatch.setattr(
        "app.surface_service.build_publisher",
        lambda kind, *, secrets, config: _Channel(secrets=secrets, config=config),
    )
    first = surface_service.surfaces.publish_now(
        surface_id=telegram_surface, entity_kind="post",
        entity_key=approved_draft.draft_id, actor="moderator",
    )
    assert first["state"] == STATE_PUBLISHED
    surface_service.surfaces.save_override(
        surface_id=telegram_surface, entity_kind="post", entity_key=approved_draft.draft_id,
        title=None, body="Исправленный заголовок\n\n🚀 Тезис.", image_url=None,
        adapted_by="manual", actor="moderator",
    )

    second = surface_service.surfaces.publish_now(
        surface_id=telegram_surface, entity_kind="post",
        entity_key=approved_draft.draft_id, actor="moderator",
    )

    assert second["state"] == STATE_PUBLISHED
    assert second["external_id"] == "msg-2"
    assert second["last_error"] == ""
    assert [kind for kind, _ in log] == ["publish", "retract", "publish"]
    assert log[1] == ("retract", "msg-1+reply-1")
    assert log[2][1].startswith("Исправленный")


def test_a_republication_past_the_retract_window_still_goes_out_with_a_warning(
    surface_service: AINewsService, telegram_surface: str, approved_draft, monkeypatch
) -> None:
    from app.surfaces.base import PublicationReceipt, SurfaceError

    class _Strict(LocalPublisher):
        counter = 0

        def publish(self, rendered, *, idempotency_key):
            _Strict.counter += 1
            return PublicationReceipt(external_id=f"msg-{_Strict.counter}")

        def retract(self, receipt):
            raise SurfaceError("Telegram: срок отзыва истёк")

    monkeypatch.setattr(
        "app.surface_service.build_publisher",
        lambda kind, *, secrets, config: _Strict(secrets=secrets, config=config),
    )
    surface_service.surfaces.publish_now(
        surface_id=telegram_surface, entity_kind="post",
        entity_key=approved_draft.draft_id, actor="moderator",
    )

    again = surface_service.surfaces.publish_now(
        surface_id=telegram_surface, entity_kind="post",
        entity_key=approved_draft.draft_id, actor="moderator",
    )

    assert again["state"] == STATE_PUBLISHED
    assert again["external_id"] == "msg-2"
    assert "прежнее сообщение не удалено" in again["last_error"]
    assert "срок отзыва истёк" in again["last_error"]


@pytest.mark.xfail(
    strict=True,
    reason="the dispatcher takes the old message down before publish refuses the new one; fixed next",
)
@pytest.mark.parametrize("surface_fixture", ["telegram_surface", "max_surface"])
def test_a_republication_over_the_limit_leaves_the_old_message_in_the_channel(
    surface_service: AINewsService, approved_draft, monkeypatch, request, surface_fixture: str
) -> None:
    """A version saved over the limit is refused by `publish` before the network.

    The dispatcher used to take the old message down first, so the channel was
    left with neither version and the row forgot the message (review of part 3
    of wave 0; the defect predates it). A text the surface refuses changes
    nothing in the channel: no deletion, no message, the row still points at
    what is there. The transports are the real publishers' with the wire faked.
    """
    from app.surface_service import STATE_FAILED
    from app.surfaces import max as max_module
    from app.surfaces import telegram as telegram_module
    from app.surfaces.base import MESSENGER_BODY_LIMIT

    calls: list[str] = []

    def telegram_post(url, payload, **_kwargs):
        method = url.rsplit("/", 1)[-1]
        calls.append(method)
        if method in ("sendPhoto", "sendMessage"):
            return {"ok": True, "result": {"message_id": 100 + len(calls), "chat": {"username": "test_channel"}}}
        return {"ok": True, "result": True}

    def max_post(url, payload, **_kwargs):
        calls.append("POST /messages")
        return {"message": {"body": {"mid": f"mid-{len(calls)}"}, "url": "https://max.ru/c/post/1"}}

    def max_delete(url, **_kwargs):
        calls.append("DELETE /messages")
        return {"success": True}

    monkeypatch.setattr(telegram_module, "post_json", telegram_post)
    monkeypatch.setattr(max_module, "post_json", max_post)
    monkeypatch.setattr(max_module, "delete_json", max_delete)
    # One surface at a time: with Telegram enabled, MAX would publish Telegram's version.
    surface = request.getfixturevalue(surface_fixture)
    key = approved_draft.draft_id

    surface_service.surfaces.save_override(
        surface_id=surface, entity_kind="post", entity_key=key, title=None,
        body="Новости недели\n\n🚀 Тезис один.\n\n📊 Тезис два.", image_url=None,
        adapted_by="manual", actor="moderator",
    )
    first = surface_service.surfaces.publish_now(
        surface_id=surface, entity_kind="post", entity_key=key, actor="moderator",
    )
    assert first["state"] == STATE_PUBLISHED and first["external_id"]

    # The editor saves a version without measuring it; the renderer measures it.
    calls.clear()
    surface_service.surfaces.save_override(
        surface_id=surface, entity_kind="post", entity_key=key, title=None,
        body="Новости недели\n\n" + "Тезис. " * (MESSENGER_BODY_LIMIT // 7 + 1), image_url=None,
        adapted_by="manual", actor="moderator",
    )
    second = surface_service.surfaces.publish_now(
        surface_id=surface, entity_kind="post", entity_key=key, actor="moderator",
    )

    assert second["state"] == STATE_FAILED
    assert "текст длиннее лимита" in second["last_error"]
    assert calls == [], "nothing may reach the channel: neither a deletion nor a message"
    assert second["external_id"] == first["external_id"], "the row still points at the message in the channel"


def test_a_retracted_row_forgets_its_message_so_the_next_publication_is_clean(
    surface_service: AINewsService, telegram_surface: str, approved_draft, monkeypatch
) -> None:
    from app.surfaces.base import PublicationReceipt

    retracted: list[str] = []

    class _Channel(LocalPublisher):
        counter = 0

        def publish(self, rendered, *, idempotency_key):
            _Channel.counter += 1
            return PublicationReceipt(external_id=f"msg-{_Channel.counter}", external_url="https://t.me/c/1")

        def retract(self, receipt):
            retracted.append(receipt.external_id)

    monkeypatch.setattr(
        "app.surface_service.build_publisher",
        lambda kind, *, secrets, config: _Channel(secrets=secrets, config=config),
    )
    surface_service.surfaces.publish_now(
        surface_id=telegram_surface, entity_kind="post",
        entity_key=approved_draft.draft_id, actor="moderator",
    )
    gone = surface_service.surfaces.retract(
        surface_id=telegram_surface, entity_kind="post",
        entity_key=approved_draft.draft_id, actor="moderator",
    )
    assert gone["external_id"] == "" and gone["external_url"] == ""
    assert {"adapt", "edit", "publish"} <= set(gone["actions"])

    surface_service.surfaces.publish_now(
        surface_id=telegram_surface, entity_kind="post",
        entity_key=approved_draft.draft_id, actor="moderator",
    )

    # Only the retraction the moderator asked for; the republication had nothing to take down.
    assert retracted == ["msg-1"]


def test_cancelling_a_scheduled_republication_returns_the_row_to_published(
    surface_service: AINewsService, telegram_surface: str, approved_draft, fake_transport
) -> None:
    """The channel still has the message, so the state must say so -- and offer «Снять»."""

    from app.surface_service import SURFACE_ACTIONS

    assert "schedule" in SURFACE_ACTIONS[STATE_PUBLISHED]
    published = surface_service.surfaces.publish_now(
        surface_id=telegram_surface, entity_kind="post",
        entity_key=approved_draft.draft_id, actor="moderator",
    )
    assert published["state"] == STATE_PUBLISHED and published["external_id"]

    armed = surface_service.surfaces.schedule(
        surface_id=telegram_surface, entity_kind="post",
        entity_key=approved_draft.draft_id, publish_at=utc_now_naive() + timedelta(hours=3),
    )
    assert armed["state"] == STATE_SCHEDULED
    assert armed["external_id"] == published["external_id"]

    back = surface_service.surfaces.unschedule(
        surface_id=telegram_surface, entity_kind="post", entity_key=approved_draft.draft_id,
    )

    assert back["state"] == STATE_PUBLISHED
    assert back["external_id"] == published["external_id"]
    assert "retract" in back["actions"]
    assert back["scheduled_at"] == ""


def test_cancelling_a_schedule_that_never_went_out_returns_to_idle(
    surface_service: AINewsService, telegram_surface: str, approved_draft, fake_transport
) -> None:
    surface_service.surfaces.schedule(
        surface_id=telegram_surface, entity_kind="post",
        entity_key=approved_draft.draft_id, publish_at=utc_now_naive() + timedelta(hours=3),
    )

    back = surface_service.surfaces.unschedule(
        surface_id=telegram_surface, entity_kind="post", entity_key=approved_draft.draft_id,
    )

    assert back["state"] == STATE_IDLE
    assert "retract" not in back["actions"]
