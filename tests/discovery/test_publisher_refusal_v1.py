"""A publisher's refusal reaches the day of v1 too -- and otherwise the day of v1 is what it was.

Finding P-3 of the red team of gate G-S2 (role 2). The crawler's page promises
a publisher: «Напишите нам — исключим ваш сайт и удалим сохранённые тексты его
страниц» (`bot.contact.text`). The administrator's route that keeps it
(`POST /api/admin/discovery/publisher-refusals`, `app/discovery/publishers.py`)
entered the site into the manual register of the policy and cleared the search
file and the catalogues of v2 -- and nothing of v1: the day of v1 read its feeds
(`RSS_URLS` or the owner's «Источники дня») with no look at the register, so
the refused site's articles kept going into the moderator's drafts and, once
approved, into the channel with a link to the publisher.

Now the day of v1 asks the manual register (`app/discovery/policy/
manual_sites.py`): a feed on a refused site is not asked, an item on one --
from another feed, from GNews in any mode of its gate, from the stored corpus
a regeneration reads -- makes no draft and is not stored. With nothing refused,
or with a site of another register, the day asks and keeps what it did before.
"""

from __future__ import annotations

import pytest

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.discovery import publishers
from app.discovery.policy.manual_sites import load_manual_sites
from app.models import RawNewsItem
from app.service import AINewsService
from app.time_utils import utc_now_naive
from tests.test_owner_source_feeds import _moderator

REFUSING = "refusing-publisher.example"
OTHER = "city-portal.example"
AGGREGATOR = "aggregator.example"
FEED = f"https://{REFUSING}/rss"
OTHER_FEED = f"https://{OTHER}/rss"
AGGREGATOR_FEED = f"https://{AGGREGATOR}/rss"


def _item(host: str, index: int, path: str = "news") -> RawNewsItem:
    return RawNewsItem(
        source_name=host,
        title=f"Ипотека: новость {host} {path} {index}",
        url=f"https://{host}/{path}/{index}",
        language="ru",
        published_at=utc_now_naive(),
    )


class _Sources:
    """The day's source client: each feed answers with its own articles; the aggregator's and GNews carry the publisher's too."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, ...]] = []
        self.fetch_warnings: list[str] = []

    def fetch_rss(self, urls):
        self.asked.append(tuple(urls))
        self.fetch_warnings = []
        items: list[RawNewsItem] = []
        for url in urls:
            if url == FEED:
                items += [_item(REFUSING, index) for index in range(1, 4)]
            elif url == OTHER_FEED:
                items += [_item(OTHER, index) for index in range(1, 4)]
            elif url == AGGREGATOR_FEED:
                items += [_item(REFUSING, index, "reprint") for index in range(1, 3)] + [_item(AGGREGATOR, 1)]
        return items

    def fetch_gnews(self, api_key, query=None):
        self.fetch_warnings = []
        return [_item(f"www.{REFUSING}", 9, "gnews"), _item(OTHER, 9, "gnews")]


@pytest.fixture()
def service(settings: Settings) -> AINewsService:
    configured = settings.model_copy(update={"rss_urls": [FEED]})
    built = AINewsService(settings=configured, db=Database(configured.sqlite_path), generator=ContentGenerator(settings=configured))
    built.sources = _Sources()
    return built


def _links(draft) -> list[str]:
    return [str(link.get("url") or "") for link in (draft.source_links or [])]


def _stored(service: AINewsService) -> list[str]:
    return [str(row["url"]) for row in service.db.conn.execute("SELECT url FROM news_raw ORDER BY id").fetchall()]


def test_a_refused_publisher_is_out_of_the_v1_day_too(service: AINewsService) -> None:
    owner = _moderator(service)
    service.editorial_for(owner).update_source_feeds([FEED, OTHER_FEED], actor="admin:test")

    refusal = publishers.refuse_publisher(service, REFUSING, actor="admin:test", note="письмо издателя")
    assert refusal.address == REFUSING

    draft = service.ingest_from_sources(owner_account_id=owner)

    # Its feed is not asked; the other feed is, as before.
    assert service.sources.asked == [(OTHER_FEED,)]
    links = _links(draft)
    assert links and not any(REFUSING in link for link in links), links
    assert not any(REFUSING in url for url in _stored(service))


def test_the_publishers_articles_from_another_feed_and_from_gnews_are_left_out(service: AINewsService) -> None:
    owner = _moderator(service)
    service.editorial_for(owner).update_source_feeds([AGGREGATOR_FEED, OTHER_FEED], actor="admin:test")
    publishers.refuse_publisher(service, REFUSING, actor="admin:test", note="письмо издателя")

    draft = service.ingest_from_sources(owner_account_id=owner)

    stored = _stored(service)
    assert not any(REFUSING in url for url in stored), stored
    assert f"https://{AGGREGATOR}/news/1" in stored and f"https://{OTHER}/gnews/9" in stored
    assert not any(REFUSING in link for link in _links(draft))


def test_a_refused_section_leaves_the_rest_of_the_site(service: AINewsService) -> None:
    owner = _moderator(service)
    service.editorial_for(owner).update_source_feeds([AGGREGATOR_FEED], actor="admin:test")
    publishers.refuse_publisher(service, f"{REFUSING}/reprint", actor="admin:test", note="письмо издателя")

    service.ingest_from_sources(owner_account_id=owner)

    stored = _stored(service)
    assert not any("/reprint/" in url for url in stored), stored
    assert f"https://www.{REFUSING}/gnews/9" in stored


def test_a_regeneration_leaves_out_what_was_stored_before_the_refusal(service: AINewsService) -> None:
    owner = _moderator(service)
    before = [_item(REFUSING, index) for index in range(1, 4)] + [_item(OTHER, index) for index in range(1, 4)]
    publishers.refuse_publisher(service, REFUSING, actor="admin:test", note="письмо издателя")

    draft = service.ingest_and_prepare(before, owner_account_id=owner, persist_raw_items=False)

    assert not any(REFUSING in link for link in _links(draft))
    assert any(OTHER in link for link in _links(draft))


def test_every_feed_refused_asks_no_feed_and_no_offline_corpus(service: AINewsService) -> None:
    owner = _moderator(service)
    service.editorial_for(owner).update_source_feeds([FEED], actor="admin:test")
    publishers.refuse_publisher(service, REFUSING, actor="admin:test", note="письмо издателя")

    service.ingest_from_sources(owner_account_id=owner)

    assert service.sources.asked == []
    assert not any(REFUSING in url for url in _stored(service))


# --- the day of v1 otherwise as it was ---------------------------------------------------------


def test_with_nothing_refused_the_day_asks_and_keeps_what_it_did(service: AINewsService) -> None:
    owner = _moderator(service)
    service.editorial_for(owner).update_source_feeds([FEED, AGGREGATOR_FEED], actor="admin:test")
    assert not load_manual_sites(service.db)

    draft = service.ingest_from_sources(owner_account_id=owner)

    assert service.sources.asked == [(FEED, AGGREGATOR_FEED)]
    stored = _stored(service)
    assert stored == [
        *(f"https://{REFUSING}/news/{index}" for index in range(1, 4)),
        *(f"https://{REFUSING}/reprint/{index}" for index in range(1, 3)),
        f"https://{AGGREGATOR}/news/1",
        f"https://www.{REFUSING}/gnews/9",
        f"https://{OTHER}/gnews/9",
    ]
    assert any(REFUSING in link for link in _links(draft))


def test_the_shared_feeds_of_the_administrators_day_are_asked_as_before(service: AINewsService) -> None:
    """`RSS_URLS` of a day without a list of its own: asked whole while nothing is refused."""

    owner = _moderator(service)

    service.ingest_from_sources(owner_account_id=owner)

    assert service.sources.asked == [(FEED,)]


def test_a_site_of_another_register_is_still_read_by_v1(service: AINewsService) -> None:
    """Only the manual register reaches v1: the other registers' sites are level S's business in v2."""

    owner = _moderator(service)
    service.editorial_for(owner).update_source_feeds([FEED], actor="admin:test")
    moment = utc_now_naive().isoformat()
    with service.db.lock:
        service.db.conn.execute(
            "INSERT INTO policy_denylist(address, kind, register, entry_name, status, added_at, added_by) "
            "VALUES(?, 'domain', 'foreign_agents', 'entry', 'active', ?, 'sync')",
            (REFUSING, moment),
        )
        service.db.conn.commit()
    assert not load_manual_sites(service.db)

    service.ingest_from_sources(owner_account_id=owner)

    assert service.sources.asked == [(FEED,)]
    assert any(REFUSING in url for url in _stored(service))


def test_a_lifted_refusal_lets_the_site_back_into_the_day(service: AINewsService) -> None:
    owner = _moderator(service)
    service.editorial_for(owner).update_source_feeds([FEED], actor="admin:test")
    publishers.refuse_publisher(service, REFUSING, actor="admin:test", note="письмо издателя")
    with service.db.lock:
        service.db.conn.execute("UPDATE policy_denylist SET status = 'removed' WHERE register = 'manual'")
        service.db.conn.commit()

    service.ingest_from_sources(owner_account_id=owner)

    assert service.sources.asked == [(FEED,)]
