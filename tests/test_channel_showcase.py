"""The channel showcase desk (`app/channel_showcase.py`, change channel-showcase-v1).

A channel showcase is the public page of one moderator channel in MAX or
Telegram: what went out in *that* channel, found by a capability token
(decision 15). These are the desk's rules -- who has a showcase, what its
address is, what it shows and when it is not there -- without HTTP; the
routes have their own files.

Nothing here reaches a network: channels are published through
`LocalPublisher` or written into `surface_publications` directly.
"""

from __future__ import annotations

import threading

import pytest

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.channel_showcase import (
    ADDRESSING_FRAGMENT,
    ADDRESSING_PATH,
    NOT_AVAILABLE,
    PAGE_LIMIT_MAX,
    SLUG_REFUSAL,
    TOKEN_PATTERN,
    new_token,
    showcase_url,
    transliterate_slug,
    validate_slug,
)
from app.service import AINewsService
from app.surface_service import publication_slug

POST_DATE = "2026-09-14"
WEEK_KEY = "2026-09-20"


def _item(row: dict) -> dict:
    """The test's serializer: what the desk handed over, as it was."""

    return {"anchor": row["anchor"], "kind": row["entity_kind"], "key": row["entity_key"]}


@pytest.fixture()
def local_publisher(monkeypatch):
    from app.surfaces.local import LocalPublisher

    monkeypatch.setattr(
        "app.surface_service.build_publisher",
        lambda kind, *, secrets, config: LocalPublisher(secrets=secrets, config=config),
    )


@pytest.fixture()
def moderator_id(surface_service: AINewsService) -> str:
    account_id = new_account_id()
    surface_service.db.insert_account(
        account_id=account_id, login="editor.two", role=ROLE_MODERATOR,
        password_hash=hash_password("a-channel-showcase-password"),
        email="editor.two@ainewsdesk.ru",
    )
    # A moderator starts with an empty topic plan (`moderator-empty-topic-plan-v1`);
    # the posts below are written for one.
    surface_service.editorial_for(account_id).update_topic_plan(
        {
            "topics": [{"slug": "pharma_rules", "label_ru": "Фарма", "label_en": "Pharma", "keywords": ["ai"]}],
            "schedule": {str(weekday): "pharma_rules" for weekday in range(5)},
        },
        actor="moderator:editor.two",
    )
    return account_id


def _surface(service: AINewsService, *, kind: str, title: str, owner: str | None, config: dict[str, str]) -> str:
    account = service.surfaces.save_account(
        surface_id=None, kind=kind, title=title, enabled=True, config=config,
        secrets={"bot_token": "a-token", "feed_token": "s3cret"}, actor="tester",
        owner_account_id=owner,
    )
    return str(account["surface_id"])


@pytest.fixture()
def channels(surface_service: AINewsService, moderator_id: str) -> dict[str, str]:
    admin = str(surface_service.admin_account_id)
    return {
        "their_max": _surface(
            surface_service, kind="max", title="Новости ИИ", owner=moderator_id,
            config={"chat_id": "-70987654321098"},
        ),
        "their_telegram": _surface(
            surface_service, kind="telegram", title="@their_channel", owner=moderator_id,
            config={"chat_id": "@their_channel"},
        ),
        "their_dzen": _surface(
            surface_service, kind="dzen", title="Дзен модератора", owner=moderator_id,
            config={"author_name": "AI News Desk"},
        ),
        "admin_max": _surface(
            surface_service, kind="max", title="MAX администратора", owner=admin,
            config={"chat_id": "-70123456789012"},
        ),
    }


def _approved(service: AINewsService, sample_raw_items, owner: str | None, post_date: str = POST_DATE) -> str:
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date=post_date, owner_account_id=owner)
    service.moderate(
        draft.draft_id, request_id=f"approve-{post_date}-{owner or 'admin'}", action="approve",
        actor="moderator:editor.two",
    )
    return draft.draft_id


def _carry(service: AINewsService, surface_id: str, entity_key: str, *, at: str, kind: str = "post", state: str = "published") -> None:
    """A live publication written straight into the table, at a chosen moment."""

    with service.db.lock:
        service.db.conn.execute(
            "INSERT INTO surface_publications(surface_id, entity_kind, entity_key, state, published_at, "
            "created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?)",
            (surface_id, kind, entity_key, state, at, at, at),
        )
        service.db.conn.commit()


def _token(service: AINewsService, surface_id: str) -> str:
    service.channel_showcases.describe(surface_id, "moderator:editor.two")
    return str(service.db.showcase_for_surface(surface_id)["token"])


def _page(service: AINewsService, token: str, **kwargs) -> dict | None:
    return service.channel_showcases.public_page(token, serialize=_item, **kwargs)


# --- the address ------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "kind", "slug"),
    [
        ("Новости ИИ", "max", "novosti-ii"),
        ("@admin_channel", "telegram", "admin-channel"),
        ("Щука и Ёж: объём", "max", "schuka-i-ezh-obem"),
        ("!!", "max", "max-kanal"),
        ("ИИ", "telegram", "telegram-kanal"),
        ("Очень длинное название канала про искусственный интеллект", "max", "ochen-dlinnoe-nazvanie-kanala-pro-iskuss"),
    ],
)
def test_the_default_slug_is_the_title_in_latin(title: str, kind: str, slug: str) -> None:
    assert transliterate_slug(title, kind) == slug
    assert validate_slug(slug) == slug


@pytest.mark.parametrize("value", ["novosti-ii", "abc", "a1b", "x" * 40, "  kanal-2  "])
def test_a_slug_of_latin_letters_digits_and_hyphens_is_accepted(value: str) -> None:
    assert validate_slug(value) == value.strip()


@pytest.mark.parametrize("value", ["", "ab", "x" * 41, "Bad Slug", "-kanal", "kanal-", "новости", "a_b", "a.b"])
def test_any_other_slug_is_refused(value: str) -> None:
    with pytest.raises(ValueError, match="^showcase slug must"):
        validate_slug(value)
    assert SLUG_REFUSAL.startswith("showcase slug must")


def test_a_token_is_22_url_safe_characters_and_never_repeats() -> None:
    first, second = new_token(), new_token()
    assert TOKEN_PATTERN.fullmatch(first) and TOKEN_PATTERN.fullmatch(second)
    assert first != second


def test_the_address_comes_in_two_forms() -> None:
    token = "Q2x0X3Rva2VuX2V4YW1wbA"
    assert showcase_url("https://site.test/", "novosti-ii", token) == f"https://site.test/c/#novosti-ii/{token}"
    assert showcase_url("https://site.test", "novosti-ii", token, "2026-09-14-1a2b3c4d") == (
        f"https://site.test/c/#novosti-ii/{token}/2026-09-14-1a2b3c4d"
    )
    assert showcase_url("https://site.test", "novosti-ii", token, addressing=ADDRESSING_PATH) == (
        f"https://site.test/c/novosti-ii/{token}"
    )
    assert showcase_url(
        "https://site.test", "novosti-ii", token, "digest-2026-09-20", addressing=ADDRESSING_PATH
    ) == f"https://site.test/c/novosti-ii/{token}#digest-2026-09-20"
    assert showcase_url("", "novosti-ii", token) == ""


def test_the_address_form_follows_the_setting(surface_service: AINewsService, channels, monkeypatch) -> None:
    desk = surface_service.channel_showcases
    assert surface_service.settings.channel_showcase_addressing == ADDRESSING_FRAGMENT

    described = desk.describe(channels["their_max"], "moderator:editor.two")
    token = str(surface_service.db.showcase_for_surface(channels["their_max"])["token"])
    assert described["url"] == f"https://site.test/c/#novosti-ii/{token}"

    monkeypatch.setattr(surface_service.settings, "channel_showcase_addressing", ADDRESSING_PATH)
    assert desk.describe(channels["their_max"], "x")["url"] == f"https://site.test/c/novosti-ii/{token}"


# --- who has one -------------------------------------------------------------


def test_only_a_moderators_messenger_channel_has_a_showcase(
    surface_service: AINewsService, channels, moderator_id: str
) -> None:
    desk = surface_service.channel_showcases
    admin = surface_service.admin_account_id

    assert desk.eligible("max", moderator_id) and desk.eligible("telegram", moderator_id)
    assert not desk.eligible("dzen", moderator_id)
    assert not desk.eligible("max", admin)
    assert not desk.eligible("max", None)
    for name in ("their_dzen", "admin_max"):
        with pytest.raises(ValueError, match=f"^{NOT_AVAILABLE}$"):
            desk.describe(channels[name], "tester")
    assert surface_service.db.conn.execute("SELECT COUNT(*) FROM surface_showcases").fetchone()[0] == 0


def test_the_showcase_is_created_enabled_on_first_read_and_kept(
    surface_service: AINewsService, channels
) -> None:
    desk = surface_service.channel_showcases

    first = desk.describe(channels["their_max"], "moderator:editor.two")
    again = desk.describe(channels["their_max"], "admin:alexa")

    assert first["enabled"] is True and first["slug"] == "novosti-ii"
    assert first["url"] == again["url"]
    row = surface_service.db.showcase_for_surface(channels["their_max"])
    assert TOKEN_PATTERN.fullmatch(row["token"])
    assert row["created_by"] == "moderator:editor.two"
    # The Telegram channel of the same owner has its own.
    assert desk.describe(channels["their_telegram"], "x")["slug"] == "their-channel"
    assert surface_service.db.showcase_for_surface(channels["their_telegram"])["token"] != row["token"]


# --- what it shows -------------------------------------------------------------


def test_a_showcase_lists_only_what_its_channel_carried(
    surface_service: AINewsService, sample_raw_items, channels, moderator_id: str, local_publisher
) -> None:
    theirs = _approved(surface_service, sample_raw_items, moderator_id)
    max_token = _token(surface_service, channels["their_max"])
    telegram_token = _token(surface_service, channels["their_telegram"])

    assert _page(surface_service, max_token)["items"] == []

    surface_service.surfaces.publish_now(
        surface_id=channels["their_max"], entity_kind="post", entity_key=theirs,
        actor="moderator:editor.two",
    )

    page = _page(surface_service, max_token)
    assert page["channel"] == {"title": "Новости ИИ", "kind": "max", "slug": "novosti-ii"}
    assert page["items"] == [
        {"anchor": publication_slug(POST_DATE, theirs), "kind": "post", "key": theirs}
    ]
    assert page["next_cursor"] is None and page["focus"] is None
    assert _page(surface_service, telegram_token)["items"] == []


def test_a_retracted_or_reopened_post_leaves_the_showcase(
    surface_service: AINewsService, sample_raw_items, channels, moderator_id: str, local_publisher
) -> None:
    retracted = _approved(surface_service, sample_raw_items, moderator_id, "2026-09-14")
    reopened = _approved(surface_service, sample_raw_items, moderator_id, "2026-09-15")
    token = _token(surface_service, channels["their_max"])
    for draft_id in (retracted, reopened):
        surface_service.surfaces.publish_now(
            surface_id=channels["their_max"], entity_kind="post", entity_key=draft_id,
            actor="moderator:editor.two",
        )
    assert {item["key"] for item in _page(surface_service, token)["items"]} == {retracted, reopened}

    surface_service.surfaces.retract(
        surface_id=channels["their_max"], entity_kind="post", entity_key=retracted,
        actor="moderator:editor.two",
    )
    surface_service.moderate(reopened, request_id="reopen-1", action="reopen", actor="moderator:editor.two")

    assert _page(surface_service, token)["items"] == []


def test_a_digest_is_shown_with_its_week_as_the_anchor(
    surface_service: AINewsService, sample_raw_items, channels, moderator_id: str, local_publisher
) -> None:
    post = _approved(surface_service, sample_raw_items, moderator_id, "2026-09-15")
    surface_service.build_weekly_digest(WEEK_KEY, ["2026-09-15"], owner_account_id=moderator_id)
    digest_key = surface_service.digest_key(WEEK_KEY, moderator_id)
    surface_service.moderate_weekly_digest(
        WEEK_KEY, "approve-their-digest", "approve", "moderator:editor.two", owner_account_id=moderator_id,
    )
    token = _token(surface_service, channels["their_max"])
    surface_service.surfaces.publish_now(
        surface_id=channels["their_max"], entity_kind="digest", entity_key=digest_key,
        actor="moderator:editor.two",
    )

    page = _page(surface_service, token, focus=f"digest-{WEEK_KEY}")

    assert page["items"] == [{"anchor": f"digest-{WEEK_KEY}", "kind": "digest", "key": digest_key}]
    assert page["focus"] == page["items"][0]
    assert post not in {item["key"] for item in page["items"]}


@pytest.mark.parametrize("step", ["reject", "reopen", "regenerate"])
def test_a_rejected_reopened_or_regenerated_digest_leaves_the_showcase(
    surface_service: AINewsService, sample_raw_items, channels, moderator_id: str, local_publisher, step: str
) -> None:
    """Owner fact 4 for a digest: nothing awaiting moderation or rejected is
    public. Taking a sent digest back leaves its publication row `published`
    (only a scheduled one is disarmed), so the showcase asks the digest's own
    state, as it does a post's -- otherwise a rejected text, or a regenerated
    one nobody approved, stays on the page the channel's messages link to."""

    _approved(surface_service, sample_raw_items, moderator_id, "2026-09-15")
    surface_service.build_weekly_digest(WEEK_KEY, ["2026-09-15"], owner_account_id=moderator_id)
    digest_key = surface_service.digest_key(WEEK_KEY, moderator_id)
    surface_service.moderate_weekly_digest(
        WEEK_KEY, "approve-their-digest", "approve", "moderator:editor.two", owner_account_id=moderator_id,
    )
    token = _token(surface_service, channels["their_max"])
    surface_service.surfaces.publish_now(
        surface_id=channels["their_max"], entity_kind="digest", entity_key=digest_key,
        actor="moderator:editor.two",
    )
    assert [item["key"] for item in _page(surface_service, token)["items"]] == [digest_key]

    if step == "regenerate":
        surface_service.regenerate_weekly_digest(
            WEEK_KEY, "regenerate-their-digest", "moderator:editor.two", owner_account_id=moderator_id,
        )
    else:
        surface_service.moderate_weekly_digest(
            WEEK_KEY, f"{step}-their-digest", step, "moderator:editor.two", owner_account_id=moderator_id,
        )

    page = _page(surface_service, token, focus=f"digest-{WEEK_KEY}")
    assert page["items"] == []
    assert page["focus"] is None
    # The channel still carries the message: only the digest's state decides.
    assert surface_service.surfaces.has_live_publication("digest", digest_key)


def test_pages_run_newest_first_and_a_focus_is_found_beyond_the_first(
    surface_service: AINewsService, sample_raw_items, channels, moderator_id: str
) -> None:
    drafts = [
        _approved(surface_service, sample_raw_items, moderator_id, day)
        for day in ("2026-09-14", "2026-09-15", "2026-09-16")
    ]
    token = _token(surface_service, channels["their_max"])
    # The same moment twice: the publication id breaks the tie, so no item is
    # repeated or skipped across the page boundary.
    for draft_id, moment in zip(
        drafts, ("2026-09-14T09:00:00", "2026-09-16T09:00:00", "2026-09-16T09:00:00"), strict=True
    ):
        _carry(surface_service, channels["their_max"], draft_id, at=moment)

    first = _page(surface_service, token, limit=2)
    second = _page(surface_service, token, limit=2, cursor=first["next_cursor"])

    assert [item["key"] for item in first["items"]] == [drafts[2], drafts[1]]
    assert first["next_cursor"] == f"2026-09-16T09:00:00|{_publication_id(surface_service, drafts[1])}"
    assert [item["key"] for item in second["items"]] == [drafts[0]]
    assert second["next_cursor"] is None

    # The anchor of the oldest post, as its message carried it -- and a day
    # moved since: the id prefix alone finds it.
    focused = _page(surface_service, token, limit=1, focus=publication_slug("2026-09-01", drafts[0]))
    assert [item["key"] for item in focused["items"]] == [drafts[2]]
    assert focused["focus"]["key"] == drafts[0]
    assert _page(surface_service, token, focus="2026-09-14-ffffffff")["focus"] is None
    # A page is never longer than the ceiling, whatever the caller asks for.
    assert len(_page(surface_service, token, limit=500)["items"]) == 3 <= PAGE_LIMIT_MAX


def _publication_id(service: AINewsService, draft_id: str) -> int:
    return int(
        service.db.conn.execute(
            "SELECT id FROM surface_publications WHERE entity_key = ?", (draft_id,)
        ).fetchone()[0]
    )


def test_a_crossed_row_and_an_unapproved_post_are_not_shown(
    surface_service: AINewsService, sample_raw_items, channels, moderator_id: str
) -> None:
    """Invariant I-3 as the showcase sees it: the administrator's post on the
    moderator's channel -- a row that can only arrive by hand -- is not the
    moderator's to show. Nor is a post that was never approved."""

    admins = _approved(surface_service, sample_raw_items, None, "2026-09-14")
    unapproved = surface_service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date="2026-09-15", owner_account_id=moderator_id
    ).draft_id
    token = _token(surface_service, channels["their_max"])
    _carry(surface_service, channels["their_max"], admins, at="2026-09-14T09:00:00")
    _carry(surface_service, channels["their_max"], unapproved, at="2026-09-15T09:00:00")

    assert _page(surface_service, token)["items"] == []


def test_a_claimed_publication_counts_and_a_failed_one_does_not(
    surface_service: AINewsService, sample_raw_items, channels, moderator_id: str
) -> None:
    claimed = _approved(surface_service, sample_raw_items, moderator_id, "2026-09-14")
    failed = _approved(surface_service, sample_raw_items, moderator_id, "2026-09-15")
    token = _token(surface_service, channels["their_max"])
    _carry(surface_service, channels["their_max"], claimed, at="2026-09-14T09:00:00", state="claimed")
    _carry(surface_service, channels["their_max"], failed, at="2026-09-15T09:00:00", state="failed")

    assert [item["key"] for item in _page(surface_service, token)["items"]] == [claimed]


# --- when it is not there ------------------------------------------------------


def _switch_off(service: AINewsService, surface_id: str) -> None:
    with service.db.lock:
        service.db.conn.execute("UPDATE surface_showcases SET enabled = 0 WHERE surface_id = ?", (surface_id,))
        service.db.conn.commit()


def _disable_owner(service: AINewsService, owner: str) -> None:
    with service.db.lock:
        service.db.conn.execute("UPDATE moderator_accounts SET status = 'disabled' WHERE account_id = ?", (owner,))
        service.db.conn.commit()


def _foreign_row(service: AINewsService, surface_id: str) -> str:
    """A showcase row on a channel that may not have one -- only by hand."""

    token = new_token()
    service.db.insert_showcase_if_absent(surface_id, "ruchnaya", token, "2026-09-27T10:00:00", "tester")
    return token


@pytest.mark.parametrize(
    "condition",
    [
        "malformed token", "unknown token", "rotated token", "showcase off",
        "channel deleted", "owner disabled", "administrator's channel", "dzen channel",
    ],
)
def test_everything_that_is_not_a_showcase_is_none(
    surface_service: AINewsService, channels, moderator_id: str, condition: str
) -> None:
    service = surface_service
    token = _token(service, channels["their_max"])
    assert _page(service, token) is not None

    if condition == "malformed token":
        token = token[:-1] + "!"
    elif condition == "unknown token":
        token = new_token()
    elif condition == "rotated token":
        service.db.rotate_showcase_token(channels["their_max"], new_token(), "2026-09-28T10:00:00", "tester")
    elif condition == "showcase off":
        _switch_off(service, channels["their_max"])
    elif condition == "channel deleted":
        service.surfaces.delete_account(channels["their_max"], "tester")
    elif condition == "owner disabled":
        _disable_owner(service, moderator_id)
    elif condition == "administrator's channel":
        token = _foreign_row(service, channels["admin_max"])
    elif condition == "dzen channel":
        token = _foreign_row(service, channels["their_dzen"])

    assert _page(service, token) is None


def test_a_paused_channel_keeps_its_showcase(surface_service: AINewsService, channels) -> None:
    """A pause stops sending; what was sent is still in the channel."""

    token = _token(surface_service, channels["their_max"])
    with surface_service.db.lock:
        surface_service.db.conn.execute(
            "UPDATE surface_accounts SET enabled = 0 WHERE surface_id = ?", (channels["their_max"],)
        )
        surface_service.db.conn.commit()

    assert _page(surface_service, token) is not None


def test_a_malformed_cursor_or_focus_is_refused(surface_service: AINewsService, channels) -> None:
    token = _token(surface_service, channels["their_max"])
    with pytest.raises(ValueError, match="cursor"):
        _page(surface_service, token, cursor="yesterday")
    with pytest.raises(ValueError, match="focus"):
        _page(surface_service, token, focus="not-an-anchor")


def test_reading_a_showcase_waits_for_the_database_lock(surface_service: AINewsService, channels) -> None:
    token = _token(surface_service, channels["their_max"])
    done = threading.Event()

    def run() -> None:
        _page(surface_service, token)
        done.set()

    with surface_service.db.lock:
        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        assert not done.wait(0.3), "public_page read while another thread held db.lock"
    assert done.wait(2.0)


# --- the link a post carries ----------------------------------------------------


def test_the_link_for_a_post_needs_a_live_showcase(
    surface_service: AINewsService, channels, moderator_id: str
) -> None:
    desk = surface_service.channel_showcases
    anchor = "2026-09-14-1a2b3c4d"

    # No row, no link: the link creates nothing.
    assert desk.link_for(channels["their_max"], anchor) == ""
    assert surface_service.db.showcase_for_surface(channels["their_max"]) is None

    token = _token(surface_service, channels["their_max"])
    row = surface_service.surfaces.account(channels["their_max"])
    assert desk.link_for(row, anchor) == f"https://site.test/c/#novosti-ii/{token}/{anchor}"

    _disable_owner(surface_service, moderator_id)
    assert desk.link_for(row, anchor) == ""


def test_no_link_when_the_showcase_is_off_or_there_is_no_site(
    surface_service: AINewsService, channels, monkeypatch
) -> None:
    desk = surface_service.channel_showcases
    _token(surface_service, channels["their_max"])

    for name in ("public_site_base_url", "public_api_base_url", "frontend_base_url"):
        monkeypatch.setattr(surface_service.settings, name, "")
    assert desk.link_for(channels["their_max"], "x") == ""

    monkeypatch.setattr(surface_service.settings, "public_site_base_url", "https://site.test")
    assert desk.link_for(channels["their_max"], "") != ""
    _switch_off(surface_service, channels["their_max"])
    assert desk.link_for(channels["their_max"], "") == ""
