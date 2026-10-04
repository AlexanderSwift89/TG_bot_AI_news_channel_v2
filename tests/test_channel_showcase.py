"""The channel showcase desk (`app/channel_showcase.py`, change channel-showcase-v1).

A channel showcase is the public page of one moderator channel in MAX or
Telegram: what went out in *that* channel, found by a capability token
(decision 15). These are the desk's rules -- who has a showcase, what its
address is, what it shows week by week (`channel-showcase-weeks-v1`) and when
it is not there -- without HTTP; the routes have their own files.

Nothing here reaches a network: channels are published through
`LocalPublisher` or written into `surface_publications` directly.
"""

from __future__ import annotations

import threading
from datetime import date

import pytest

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.channel_showcase import (
    ADDRESSING_FRAGMENT,
    ADDRESSING_PATH,
    NOT_AVAILABLE,
    SLUG_REFUSAL,
    TOKEN_PATTERN,
    new_token,
    parse_week,
    showcase_url,
    transliterate_slug,
    validate_slug,
)
from app.service import AINewsService
from app.surface_service import publication_slug

POST_DATE = "2026-09-14"
WEEK_KEY = "2026-09-20"
# A Thursday of the week `WEEK_KEY` names: the service's local day in these tests.
TODAY = date(2026, 9, 17)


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
    surface_service.channel_showcases.today = lambda: TODAY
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
        draft.draft_id, request_id=f"approve-{draft.draft_id}", action="approve",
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
    assert page["focus"] is None
    # The week of the post's date, the current one: Monday to Sunday.
    assert (page["week_key"], page["window_start"], page["window_end"]) == (WEEK_KEY, POST_DATE, WEEK_KEY)
    assert page["is_current"] is True
    assert page["previous_week_key"] is None and page["next_week_key"] is None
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
    # Sent today, weeks after its Sunday, it stays on the week it sums up.
    assert page["week_key"] == WEEK_KEY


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


def _weekly_channel(service: AINewsService, sample_raw_items, surface_id: str, owner: str) -> dict[str, str]:
    """Posts in three weeks with an empty one between: 09-06, (09-13), 09-20."""

    days = {"early": "2026-09-01", "monday": "2026-09-14", "wednesday": "2026-09-16"}
    drafts = {name: _approved(service, sample_raw_items, owner, day) for name, day in days.items()}
    for name, moment in (
        ("early", "2026-09-01T07:00:00"), ("monday", "2026-09-14T07:00:00"), ("wednesday", "2026-09-16T07:00:00"),
    ):
        _carry(service, surface_id, drafts[name], at=moment)
    return drafts


def _keys(page: dict) -> list[str]:
    return [item["key"] for item in page["items"]]


def test_a_page_is_one_week_and_the_arrows_skip_the_empty_ones(
    surface_service: AINewsService, sample_raw_items, channels, moderator_id: str
) -> None:
    """The site's weeks (`/api/public/weeks/*`): Monday to Sunday by the
    material's date, the current week first, the neighbours the nearest weeks
    that hold something."""

    drafts = _weekly_channel(surface_service, sample_raw_items, channels["their_max"], moderator_id)
    token = _token(surface_service, channels["their_max"])

    current = _page(surface_service, token)
    assert current["week_key"] == WEEK_KEY and current["is_current"] is True
    assert _keys(current) == [drafts["wednesday"], drafts["monday"]]
    assert current["previous_week_key"] == "2026-09-06", "the empty week 09-13 is stepped over"
    assert current["next_week_key"] is None

    earlier = _page(surface_service, token, week="2026-09-06")
    assert _keys(earlier) == [drafts["early"]]
    assert (earlier["window_start"], earlier["window_end"]) == ("2026-08-31", "2026-09-06")
    assert earlier["is_current"] is False
    assert (earlier["previous_week_key"], earlier["next_week_key"]) == (None, WEEK_KEY)

    # An empty week opens only by its own key, and knows its neighbours.
    empty = _page(surface_service, token, week="2026-09-13")
    assert empty["items"] == [] and empty["week_key"] == "2026-09-13"
    assert (empty["previous_week_key"], empty["next_week_key"]) == ("2026-09-06", WEEK_KEY)


def test_the_link_opens_the_week_of_its_post(
    surface_service: AINewsService, sample_raw_items, channels, moderator_id: str
) -> None:
    drafts = _weekly_channel(surface_service, sample_raw_items, channels["their_max"], moderator_id)
    token = _token(surface_service, channels["their_max"])
    # The anchor of the oldest post, as its message carried it -- and a day
    # moved since: the id prefix alone finds it, and its week is its own.
    anchor = publication_slug("2026-08-20", drafts["early"])

    linked = _page(surface_service, token, focus=anchor)
    assert linked["week_key"] == "2026-09-06"
    assert _keys(linked) == [drafts["early"]]
    assert linked["focus"]["key"] == drafts["early"]

    # A week asked for by its key wins; the focused item still comes back.
    asked = _page(surface_service, token, week=WEEK_KEY, focus=anchor)
    assert asked["week_key"] == WEEK_KEY and asked["focus"]["key"] == drafts["early"]

    # A link to what is no longer there opens the default week.
    gone = _page(surface_service, token, focus="2026-09-14-ffffffff")
    assert gone["focus"] is None and gone["week_key"] == WEEK_KEY


@pytest.mark.parametrize(
    ("today", "opens"),
    [
        (date(2026, 9, 30), WEEK_KEY),  # a current week with nothing: the latest before it
        (date(2026, 8, 12), "2026-09-06"),  # nothing before today: the earliest there is
    ],
)
def test_the_default_week_follows_the_sites_rule(
    surface_service: AINewsService, sample_raw_items, channels, moderator_id: str, today: date, opens: str
) -> None:
    _weekly_channel(surface_service, sample_raw_items, channels["their_max"], moderator_id)
    token = _token(surface_service, channels["their_max"])
    surface_service.channel_showcases.today = lambda: today

    page = _page(surface_service, token)

    assert page["week_key"] == opens and page["is_current"] is False


def test_a_channel_with_nothing_opens_the_current_week_empty(surface_service: AINewsService, channels) -> None:
    page = _page(surface_service, _token(surface_service, channels["their_max"]))

    assert page["items"] == [] and page["week_key"] == WEEK_KEY and page["is_current"] is True
    assert page["previous_week_key"] is None and page["next_week_key"] is None


def test_inside_a_week_the_later_day_and_the_later_message_come_first(
    surface_service: AINewsService, sample_raw_items, channels, moderator_id: str
) -> None:
    """A digest sent on the Monday after stays above the posts it sums up; two
    posts of one day run by when the channel got them, the publication id
    breaking a tie."""

    first, second, third = (
        _approved(surface_service, sample_raw_items, moderator_id, "2026-09-16") for _ in range(3)
    )
    monday = _approved(surface_service, sample_raw_items, moderator_id, "2026-09-14")
    surface_service.build_weekly_digest(WEEK_KEY, ["2026-09-14"], owner_account_id=moderator_id)
    digest_key = surface_service.digest_key(WEEK_KEY, moderator_id)
    surface_service.moderate_weekly_digest(
        WEEK_KEY, "approve-their-digest", "approve", "moderator:editor.two", owner_account_id=moderator_id,
    )
    surface_id = channels["their_max"]
    _carry(surface_service, surface_id, digest_key, at="2026-09-21T07:00:00", kind="digest")
    _carry(surface_service, surface_id, monday, at="2026-09-14T07:00:00")
    _carry(surface_service, surface_id, second, at="2026-09-16T09:00:00")
    _carry(surface_service, surface_id, first, at="2026-09-16T07:00:00")
    _carry(surface_service, surface_id, third, at="2026-09-16T09:00:00")

    page = _page(surface_service, _token(surface_service, surface_id))

    assert page["week_key"] == WEEK_KEY
    assert _keys(page) == [digest_key, third, second, first, monday]


def test_a_post_without_a_date_stands_under_the_local_day_it_went_out(
    surface_service: AINewsService, sample_raw_items, channels, moderator_id: str
) -> None:
    """A row written before `scheduled_post_date` existed: 22:30 UTC on Sunday
    is 01:30 on Monday in Moscow, the next week."""

    draft = _approved(surface_service, sample_raw_items, moderator_id, POST_DATE)
    with surface_service.db.lock:
        surface_service.db.conn.execute(
            "UPDATE post_drafts SET scheduled_post_date = NULL WHERE draft_id = ?", (draft,)
        )
        surface_service.db.conn.commit()
    _carry(surface_service, channels["their_max"], draft, at="2026-09-20T22:30:00")

    page = _page(surface_service, _token(surface_service, channels["their_max"]))

    assert page["week_key"] == "2026-09-27" and _keys(page) == [draft]


@pytest.mark.parametrize(
    ("value", "refusal"),
    [
        ("2026-09-21", "week_key must be a Sunday"),
        ("2026-02-30", "week_key must use YYYY-MM-DD"),
        ("20260920", "week_key must use YYYY-MM-DD"),
        ("2026-W38-7", "week_key must use YYYY-MM-DD"),
    ],
)
def test_a_week_is_a_sunday_or_a_refusal(value: str, refusal: str) -> None:
    with pytest.raises(ValueError, match=f"^{refusal}$"):
        parse_week(value)
    assert parse_week(WEEK_KEY) == WEEK_KEY
    assert parse_week(None) is None and parse_week("") is None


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


def test_a_malformed_week_or_focus_is_refused(surface_service: AINewsService, channels) -> None:
    token = _token(surface_service, channels["their_max"])
    with pytest.raises(ValueError, match="week_key"):
        _page(surface_service, token, week="yesterday")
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
