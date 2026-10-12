"""The feeds of an owner's day: the administrator lists them, the day reads them.

Step DS-0b.1 of the Discovery v2 stage 2 plan (decision R-D41;
`openspec/changes/v1-topic-fixes-v1`). Every day of v1 read one instance-wide
list, `RSS_URLS`; an owner the administrator gives a list of their own
(`account_settings.source_feeds`) now reads that list instead, on every path
of the day -- the scheduler's pass, «Собрать черновик дня», `/ops/ingest` --
and an owner without one reads `RSS_URLS`, as before. The sources are a fake
that records what is asked of it, or the real client over a fake transport;
nothing leaves the machine.
"""

from __future__ import annotations

import json
from datetime import datetime
from urllib.error import URLError
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.models import RawNewsItem
from app.moderation_api import build_app
from app.owner_settings import AccountSettingsStore
from app.service import AINewsService
from app.source_feeds import (
    MAX_FEED_URL_CHARS,
    MAX_SOURCE_FEEDS,
    SOURCE_FEEDS_SETTING_KEY,
    read_stored_source_feeds,
    validate_source_feeds,
)
from app.time_utils import utc_now_naive

SHARED = ["https://shared-one.example/rss", "https://shared-two.example/feed.xml"]
OWN = ["https://mortgage-news.example/rss", "https://housing.example/atom.xml"]
MONDAY = datetime(2026, 8, 3, 6, 30)
MODERATOR_PASSWORD = "source-feeds-moderator"


class _Sources:
    """The service's source client, recording every feed list it is asked for."""

    def __init__(self) -> None:
        self.feed_lists: list[tuple[str, ...]] = []
        self.fetch_warnings: list[str] = []

    def fetch_rss(self, urls):
        self.feed_lists.append(tuple(urls))
        self.fetch_warnings = []
        now = utc_now_naive()
        return [
            RawNewsItem(
                source_name=urls[0] if urls else "rss",
                title=f"AI update RU {index}",
                url=f"https://example.ru/news/{len(self.feed_lists)}-{index}",
                language="ru",
                published_at=now,
            )
            for index in range(1, 6)
        ]

    def fetch_gnews(self, api_key, query=None):
        self.fetch_warnings = []
        return []


def _moderator(service: AINewsService, login: str = "editor.mortgage") -> str:
    """An active moderator with a plan of their own: a day can be prepared for them."""

    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id,
        login=login,
        role=ROLE_MODERATOR,
        password_hash=hash_password(MODERATOR_PASSWORD),
        email=f"{login}@ainewsdesk.ru",
    )
    service.editorial_for(account_id).update_topic_plan(
        {
            "topics": [
                {
                    "slug": "mortgage_housing",
                    "label_ru": "Ипотека и рынок жилья",
                    "label_en": "Mortgages and housing",
                    "keywords": ["ипотек*", "ai", "ии"],
                }
            ],
            "schedule": {str(weekday): "mortgage_housing" for weekday in range(5)},
        },
        actor=f"moderator:{login}",
    )
    return account_id


@pytest.fixture()
def shared_settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"rss_urls": list(SHARED)})


@pytest.fixture()
def feeds_service(shared_settings: Settings) -> AINewsService:
    service = AINewsService(
        settings=shared_settings,
        db=Database(shared_settings.sqlite_path),
        generator=ContentGenerator(settings=shared_settings),
    )
    service.sources = _Sources()
    return service


def _at(service: AINewsService, moment: datetime) -> datetime:
    return moment.replace(tzinfo=ZoneInfo(service.settings.timezone))


# --- the day reads the owner's feeds -------------------------------------------------


def test_an_owner_with_their_own_feeds_never_asks_the_shared_ones(feeds_service: AINewsService) -> None:
    owner = _moderator(feeds_service)
    feeds_service.editorial_for(owner).update_source_feeds(OWN, actor="admin:test")

    draft = feeds_service.ingest_from_sources(owner_account_id=owner)

    assert feeds_service.sources.feed_lists == [tuple(OWN)]
    assert draft.owner_account_id == owner
    # The administrator's day is not the owner's: it still reads `RSS_URLS`.
    feeds_service.ingest_from_sources()
    assert feeds_service.sources.feed_lists[-1] == tuple(SHARED)


def test_without_a_list_the_day_reads_rss_urls_as_before(feeds_service: AINewsService) -> None:
    owner = _moderator(feeds_service)

    feeds_service.ingest_from_sources(owner_account_id=owner)
    feeds_service.ingest_from_sources()

    assert feeds_service.sources.feed_lists == [tuple(SHARED), tuple(SHARED)]
    assert feeds_service.editorial_for(owner).source_feeds_card()["is_custom"] is False


def test_every_path_of_the_day_reads_the_owners_feeds(
    feeds_service: AINewsService, shared_settings: Settings
) -> None:
    """The scheduler's pass, «Собрать черновик дня» and `/ops/ingest` alike."""

    owner = _moderator(feeds_service)
    feeds_service.editorial_for(owner).update_source_feeds(OWN, actor="admin:test")
    feeds_service.editorial_for(owner).update_daily_schedule(True, actor="moderator:editor.mortgage")

    # One generation a pass: the administrator's day first, the owner's next.
    feeds_service.run_scheduler_tick(now=_at(feeds_service, MONDAY))
    feeds_service.run_scheduler_tick(now=_at(feeds_service, MONDAY))
    assert feeds_service.sources.feed_lists == [tuple(SHARED), tuple(OWN)]

    feeds_service.generate_daily_draft_now(now=_at(feeds_service, MONDAY), owner_account_id=owner)
    assert feeds_service.sources.feed_lists[-1] == tuple(OWN)

    # `/ops/ingest` prepares the administrator's day, whose feeds are theirs.
    client = TestClient(build_app(settings=shared_settings, service=feeds_service))
    answered = client.post("/ops/ingest", headers={"X-Moderator-Token": shared_settings.moderator_token})
    assert answered.status_code == 200, answered.text
    assert feeds_service.sources.feed_lists[-1] == tuple(SHARED)
    assert all(SHARED[0] not in feeds for feeds in feeds_service.sources.feed_lists[1:3])


def test_the_administrators_own_list_is_their_days_too(feeds_service: AINewsService) -> None:
    """Nothing is special about the administrator: a list of their own replaces `RSS_URLS` for their day."""

    feeds_service.editorial_for(feeds_service.admin_account_id).update_source_feeds(OWN[:1], actor="admin:test")

    feeds_service.ingest_from_sources()

    assert feeds_service.sources.feed_lists == [(OWN[0],)]


def test_an_owners_failing_feed_is_a_warning_and_the_day_goes_on(
    shared_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real client over a fake transport: a feed of the owner's list that
    does not answer is a warning of the day, as a shared feed's always was
    (`SourceClient._fetch_rss_real`), and the other feeds still make the day."""

    service = AINewsService(
        settings=shared_settings,
        db=Database(shared_settings.sqlite_path),
        generator=ContentGenerator(settings=shared_settings),
    )
    owner = _moderator(service)
    service.editorial_for(owner).update_source_feeds(OWN, actor="admin:test")
    asked: list[str] = []
    feed = (
        '<?xml version="1.0"?><rss version="2.0"><channel><title>Ипотека</title>'
        "<item><title>Ставки по ипотеке снизились</title><link>https://mortgage-news.example/news/1</link>"
        "<pubDate>Mon, 03 Aug 2026 01:00:00 +0000</pubDate></item>"
        "</channel></rss>"
    ).encode()

    def transport(url, **_kwargs):
        asked.append(url)
        if url == OWN[1]:
            raise URLError("timed out")
        return feed

    monkeypatch.setattr("app.sources.get_bytes", transport)

    draft = service.ingest_from_sources(owner_account_id=owner)

    assert asked == OWN
    assert f"{OWN[1]}: URLError: timed out" in draft.metadata["source_warnings"]
    assert draft.metadata["rss_count"] == "1"
    assert draft.state == "awaiting_moderation"


# --- the list as it is saved and read -------------------------------------------------


@pytest.mark.parametrize(
    ("address", "rule"),
    [
        ("ftp://feeds.example/rss", "not an http or https address"),
        ("file:///etc/passwd", "not an http or https address"),
        ("javascript:alert(1)", "not an http or https address"),
        ("feeds.example/rss", "not an http or https address"),
        ("https://user:secret@feeds.example/rss", "login or a password"),
        ("https://token@feeds.example/rss", "login or a password"),
        ("https:///rss", "has no host"),
        ("https://feeds.example/a b", "space or a control character"),
        ("https://feeds.example/\x00", "space or a control character"),
        ("http://localhost/rss", "points inside the service"),
        ("http://feeds.localhost/rss", "points inside the service"),
        ("http://127.0.0.1/rss", "points inside the service"),
        ("http://10.0.0.7/rss", "points inside the service"),
        ("http://169.254.169.254/latest/meta-data", "points inside the service"),
        ("http://[::1]/rss", "points inside the service"),
        ("http://[::ffff:127.0.0.1]/rss", "points inside the service"),
        ("http://2130706433/rss", "points inside the service"),
        ("http://0x7f000001/rss", "points inside the service"),
        ("http://127.1/rss", "points inside the service"),
        ("https://feeds.example/" + "a" * MAX_FEED_URL_CHARS, f"longer than {MAX_FEED_URL_CHARS}"),
    ],
)
def test_an_address_that_breaks_a_rule_is_refused_with_its_line(address: str, rule: str) -> None:
    with pytest.raises(ValueError) as refused:
        validate_source_feeds(["https://feeds.example/ok", address])

    assert str(refused.value).startswith("source feeds: line 2 ")
    assert rule in str(refused.value)


def test_a_list_is_taken_as_text_one_address_a_line() -> None:
    accepted = validate_source_feeds(
        ["  https://feeds.example/rss  ", "", "   ", "HTTP://Feeds.Example/Atom.xml", "https://93.184.216.34/rss"]
    )

    assert accepted == ["https://feeds.example/rss", "HTTP://Feeds.Example/Atom.xml", "https://93.184.216.34/rss"]
    assert validate_source_feeds([]) == []
    assert validate_source_feeds(["", " "]) == []


def test_a_list_too_long_or_repeating_itself_is_refused_whole() -> None:
    too_many = [f"https://feed{index}.example/rss" for index in range(MAX_SOURCE_FEEDS + 1)]
    with pytest.raises(ValueError, match=rf"{MAX_SOURCE_FEEDS + 1} addresses, at most {MAX_SOURCE_FEEDS}"):
        validate_source_feeds(too_many)
    assert len(validate_source_feeds(too_many[:MAX_SOURCE_FEEDS])) == MAX_SOURCE_FEEDS
    with pytest.raises(ValueError, match="line 3 repeats an address"):
        validate_source_feeds(["https://a.example/rss", "https://b.example/rss", "https://a.example/rss"])
    for not_a_list in ("https://a.example/rss", {"feeds": []}, None, [1]):
        with pytest.raises(ValueError, match="^source feeds: "):
            validate_source_feeds(not_a_list)


def test_a_save_touches_no_network(feeds_service: AINewsService, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args, **_kwargs):
        raise AssertionError("a save asked the network")

    for name in ("app.sources.get_bytes", "app.http_client.get_bytes", "socket.getaddrinfo"):
        monkeypatch.setattr(name, refuse)
    owner = _moderator(feeds_service)

    card = feeds_service.editorial_for(owner).update_source_feeds(
        ["https://does-not-exist.example/rss"], actor="admin:test"
    )

    assert card["feeds"] == ["https://does-not-exist.example/rss"]
    assert feeds_service.sources.feed_lists == []


def test_emptying_the_list_takes_the_owner_back_to_rss_urls(feeds_service: AINewsService) -> None:
    owner = _moderator(feeds_service)
    editorial = feeds_service.editorial_for(owner)
    custom = editorial.update_source_feeds(OWN, actor="admin:alexa")

    assert custom["is_custom"] is True and custom["feeds"] == OWN
    assert custom["updated_by"] == "admin:alexa"
    assert custom["shared_feeds_count"] == len(SHARED)
    assert (custom["max_feeds"], custom["max_url_chars"]) == (MAX_SOURCE_FEEDS, MAX_FEED_URL_CHARS)
    assert json.loads(AccountSettingsStore(feeds_service.db, owner).read(SOURCE_FEEDS_SETTING_KEY)) == OWN

    back = editorial.update_source_feeds([], actor="admin:alexa")

    assert back["is_custom"] is False and back["feeds"] == []
    assert back["updated_at"] is None
    # No row is left behind: an empty list is not stored as "no feeds at all".
    assert AccountSettingsStore(feeds_service.db, owner).read(SOURCE_FEEDS_SETTING_KEY) is None
    assert editorial.day_feeds == SHARED


def test_a_refused_list_leaves_the_stored_one_in_force(feeds_service: AINewsService) -> None:
    owner = _moderator(feeds_service)
    editorial = feeds_service.editorial_for(owner)
    editorial.update_source_feeds(OWN, actor="admin:test")

    with pytest.raises(ValueError):
        editorial.update_source_feeds(["https://fine.example/rss", "ftp://not.example/rss"], actor="admin:test")

    assert editorial.day_feeds == OWN


def test_a_stored_list_that_cannot_be_read_is_no_list_and_says_why(feeds_service: AINewsService) -> None:
    """A row written by hand, or before a rule existed: the day reads
    `RSS_URLS`, the card and the log say why -- the day is still prepared."""

    owner = _moderator(feeds_service)
    store = AccountSettingsStore(feeds_service.db, owner)
    for raw in ("not json", json.dumps(["http://127.0.0.1/rss"]), json.dumps({"feeds": OWN})):
        store.write(SOURCE_FEEDS_SETTING_KEY, raw, "hand")
        feeds_service.editorial_by_owner.invalidate(owner)
        editorial = feeds_service.editorial_for(owner)

        assert editorial.day_feeds == SHARED, raw
        card = editorial.source_feeds_card()
        assert card["is_custom"] is False and card["feeds_error"], raw
    assert read_stored_source_feeds(None).error is None


# --- the administrator's route -----------------------------------------------------------


@pytest.fixture()
def clients(shared_settings: Settings, feeds_service: AINewsService, sign_in, email_outbox):
    from types import SimpleNamespace

    app = build_app(settings=shared_settings, service=feeds_service)
    owner = _moderator(feeds_service)
    moderator = TestClient(app)
    sign_in(moderator, "editor.mortgage", MODERATOR_PASSWORD)
    admin = TestClient(app)
    sign_in(admin, shared_settings.moderator_login, shared_settings.moderator_password)
    return SimpleNamespace(app=app, owner=owner, moderator=moderator, admin=admin, anonymous=TestClient(app))


def test_the_administrator_lists_an_owners_feeds_through_the_selector(clients, feeds_service) -> None:
    saved = clients.admin.post(
        "/api/moderation/source-feeds", json={"feeds": [f"  {OWN[0]}  ", "", OWN[1]]}, params={"owner": clients.owner}
    )

    assert saved.status_code == 200, saved.text
    assert saved.json()["feeds"] == OWN and saved.json()["message"] == "source feeds updated"
    card = clients.admin.get("/api/moderation/source-feeds", params={"owner": clients.owner}).json()
    assert card["is_custom"] is True and card["updated_by"].startswith("admin:")
    assert feeds_service.editorial_for(clients.owner).day_feeds == OWN
    # Their own desk, without `?owner=`, is the administrator's: untouched.
    own_card = clients.admin.get("/api/moderation/source-feeds").json()
    assert own_card["is_custom"] is False and own_card["shared_feeds_count"] == len(SHARED)


def test_a_refused_list_is_a_coded_422_and_changes_nothing(clients, feeds_service) -> None:
    clients.admin.post("/api/moderation/source-feeds", json={"feeds": OWN}, params={"owner": clients.owner})

    refused = clients.admin.post(
        "/api/moderation/source-feeds",
        json={"feeds": ["https://fine.example/rss", "https://user:pw@feeds.example/rss"]},
        params={"owner": clients.owner},
    )
    forgotten = clients.admin.post("/api/moderation/source-feeds", json={}, params={"owner": clients.owner})

    assert refused.status_code == 422
    assert refused.json()["code"] == "source_feeds_invalid"
    assert refused.json()["detail"].startswith("source feeds: line 2 ")
    # A body without the list is not a reset.
    assert forgotten.status_code == 422
    assert feeds_service.editorial_for(clients.owner).day_feeds == OWN


def test_nobody_but_a_named_administrator_reaches_the_list(clients, feeds_service, shared_settings) -> None:
    token = {"X-Moderator-Token": shared_settings.moderator_token}

    assert clients.anonymous.get("/api/moderation/source-feeds").status_code == 401
    by_token = clients.anonymous.post("/api/moderation/source-feeds", json={"feeds": OWN}, headers=token)
    assert by_token.status_code == 403
    assert by_token.json()["detail"] == "a signed-in account is required"
    assert feeds_service.editorial_for(feeds_service.admin_account_id).day_feeds == SHARED


def test_the_overview_names_no_owner_to_list_feeds_for(clients) -> None:
    card = clients.admin.get("/api/moderation/source-feeds", params={"owner": "all"})
    saved = clients.admin.post("/api/moderation/source-feeds", json={"feeds": OWN}, params={"owner": "all"})

    assert (card.status_code, card.json()["code"]) == (422, "owner_required")
    assert (saved.status_code, saved.json()["code"]) == (422, "owner_required")
