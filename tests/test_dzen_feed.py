"""The document Dzen fetches, and the pages its items point at.

Dzen's requirements are specific and unforgiving -- a wrong namespace, a tag
outside the whitelist or an unresolvable `link` and the material is dropped
without an error anyone can see. These assertions are that specification.
"""

from __future__ import annotations

import html
import re
from datetime import datetime, timedelta
from xml.etree import ElementTree

import pytest

from app.service import AINewsService
from app.surfaces.base import SurfaceError, SurfacePayload
from app.surfaces.dzen import (
    ALLOWED_HTML_TAGS,
    DzenPublisher,
    body_to_html,
    build_feed,
    build_item,
)
from app.time_utils import utc_now_naive

CONTENT_NS = "https://purl.org/rss/1.0/modules/content/"


def _payload(**overrides) -> SurfacePayload:
    values = dict(
        entity_kind="post",
        entity_key="d1",
        title="Технологии: заголовок дня",
        body=(
            "Технологии: заголовок дня\n\n"
            "Вводный абзац про новость.\n\n"
            "Что произошло:\n\n"
            "Подробности события.\n\n"
            "Что это значит для индустрии: короткий вывод."
        ),
        image_url="/api/images/3",
        image_absolute_url="https://api.test/api/images/3",
        source_links=[{"title": "Источник A & B", "url": "https://example.com/a?x=1&y=2"}],
        public_url="https://site.test/news/2026-09-07-abcdef12",
        topic="llm_and_agents",
        topic_label="LLM и агенты",
        credit="DeepSeek/Alice AI ART",
        published_at="2026-09-07T09:00:00",
    )
    values.update(overrides)
    return SurfacePayload(**values)


def _feed(*items: str) -> str:
    return build_feed(
        list(items),
        channel_title="AI News Desk",
        channel_link="https://site.test",
        channel_description="Новости ИИ",
    )


def test_the_feed_parses_and_declares_the_namespaces_dzen_requires() -> None:
    root = ElementTree.fromstring(_feed(build_item(_payload())))

    assert root.tag == "rss"
    assert root.attrib["version"] == "2.0"
    item = root.find("./channel/item")
    assert item is not None
    assert item.find(f"{{{CONTENT_NS}}}encoded") is not None


def test_an_item_carries_every_required_element() -> None:
    item = ElementTree.fromstring(_feed(build_item(_payload()))).find("./channel/item")

    assert item.findtext("title") == "Технологии: заголовок дня"
    assert item.findtext("link") == "https://site.test/news/2026-09-07-abcdef12"
    assert item.findtext("guid") == "https://site.test/news/2026-09-07-abcdef12"
    assert item.find("guid").attrib["isPermaLink"] == "true"
    # RFC-822, which is what Dzen documents and what `email.utils` produces.
    assert re.match(
        r"^[A-Z][a-z]{2}, \d{2} [A-Z][a-z]{2} \d{4} \d{2}:\d{2}:\d{2} [+-]\d{4}$",
        item.findtext("pubDate"),
    )
    assert item.findtext("category") == "LLM и агенты"
    assert item.find("enclosure").attrib["url"] == "https://api.test/api/images/3"


def test_the_block_structure_becomes_headings_and_paragraphs() -> None:
    """The mapping reuses the editorial parser, so the two cannot drift apart."""

    markup = body_to_html(_payload().body)

    assert "<h2>Что произошло</h2>" in markup
    assert "<p>Подробности события.</p>" in markup
    # The headline travels in <title>; repeating it in the body would show twice.
    assert "заголовок дня" not in markup


def test_only_whitelisted_tags_reach_the_article_body() -> None:
    markup = body_to_html(_payload().body) + build_item(_payload())
    used = {tag.lower() for tag in re.findall(r"<\s*([a-zA-Z0-9]+)", markup)}
    article_tags = used & {
        "p", "a", "b", "i", "u", "s", "h1", "h2", "h3", "h4",
        "blockquote", "ul", "ol", "li", "figure", "img", "figcaption", "video",
        "div", "span", "table", "script", "style", "br", "hr",
    }

    assert article_tags <= ALLOWED_HTML_TAGS, f"tags Dzen would drop: {article_tags - ALLOWED_HTML_TAGS}"


def test_a_source_url_reaches_the_reader_with_its_query_intact() -> None:
    """Two layers have to agree: XML, then the HTML inside `content:encoded`.

    An unescaped `&` would make the feed unparseable; a double-escaped one would
    reach the reader as a broken link. The contract is what the *HTML* parser on
    Dzen's side decodes, so the assertion goes through both layers rather than
    matching raw characters in the middle.
    """

    root = ElementTree.fromstring(_feed(build_item(_payload())))
    encoded = root.find("./channel/item").findtext(f"{{{CONTENT_NS}}}encoded")

    href = re.search(r'href="([^"]+)"', encoded).group(1)
    assert html.unescape(href) == "https://example.com/a?x=1&y=2"


def test_a_body_containing_a_cdata_terminator_does_not_break_the_feed() -> None:
    """`]]>` in the text must not end the section early and truncate the article.

    It survives as an escaped sequence rather than as literal characters, which
    is the safe form: XML sees no terminator, and the HTML parser on the far
    side renders it back to what the author wrote.
    """

    body = "Заголовок\n\nВот такой текст с ]]> внутри.\n\nВывод: всё в порядке."

    root = ElementTree.fromstring(_feed(build_item(_payload(body=body))))
    encoded = root.find("./channel/item").findtext(f"{{{CONTENT_NS}}}encoded")

    assert "]]>" in html.unescape(encoded)
    # The closing block after it is still there: nothing was cut short.
    assert "всё в порядке" in encoded


def test_a_publication_without_a_public_address_is_refused() -> None:
    """Dzen keys an article by its URL; there is nothing to publish without one."""

    with pytest.raises(SurfaceError, match="постоянного адреса"):
        build_item(_payload(public_url=""))


def test_an_over_long_address_is_refused() -> None:
    with pytest.raises(SurfaceError, match="243"):
        build_item(_payload(public_url="https://site.test/news/" + "x" * 250))


def test_a_long_headline_is_cut_to_the_documented_ceiling() -> None:
    item = build_item(_payload(title="Ж" * 260))
    title = ElementTree.fromstring(_feed(item)).find("./channel/item").findtext("title")

    assert len(title) == 200


def test_publishing_to_dzen_makes_no_outbound_call() -> None:
    """A pull surface has nowhere to push to: eligibility is the publication."""

    publisher = DzenPublisher(secrets={}, config={"author_name": "AI News Desk"})
    rendered = publisher.render(_payload())

    receipt = publisher.publish(rendered, idempotency_key="k")

    assert receipt.external_id == "https://site.test/news/2026-09-07-abcdef12"
    # We never learn where Dzen put it, so we do not claim to.
    assert receipt.external_url is None
    assert "2-5 минут" in receipt.detail


def test_retracting_after_the_edit_window_says_so_instead_of_pretending() -> None:
    publisher = DzenPublisher(secrets={}, config={})
    stale = (utc_now_naive() - timedelta(days=8)).isoformat()

    from app.surfaces.base import PublicationReceipt

    with pytest.raises(SurfaceError, match="срок отзыва"):
        publisher.retract(PublicationReceipt(external_id="u", published_at=stale))


def test_the_feed_endpoint_serves_published_items_and_honours_etags(
    surface_service: AINewsService, approved_draft, monkeypatch
) -> None:
    from fastapi.testclient import TestClient

    from app.moderation_api import build_app
    from app.surfaces.local import LocalPublisher

    monkeypatch.setattr(
        "app.surface_service.build_publisher",
        lambda kind, *, secrets, config: LocalPublisher(secrets=secrets, config=config),
    )
    dzen = surface_service.surfaces.save_account(
        surface_id=None, kind="dzen", title="Дзен-канал", enabled=True,
        config={"author_name": "AI News Desk"}, secrets={"feed_token": "s3cret"},
        actor="tester",
    )["surface_id"]
    surface_service.surfaces.publish_now(
        surface_id=dzen, entity_kind="post",
        entity_key=approved_draft.draft_id, actor="moderator",
    )

    client = TestClient(build_app(settings=surface_service.settings, service=surface_service))

    # The token is part of the address, so the bare path is not this feed.
    assert client.get("/feeds/dzen.xml").status_code == 404

    response = client.get("/feeds/dzen/s3cret.xml")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/rss+xml")
    # The API origin is noindex wholesale; the feed has to be the exception.
    assert response.headers["x-robots-tag"] == "all"
    root = ElementTree.fromstring(response.text)
    assert len(root.findall("./channel/item")) == 1

    tag = response.headers["etag"]
    assert client.get("/feeds/dzen/s3cret.xml", headers={"If-None-Match": tag}).status_code == 304


def test_a_publication_page_resolves_for_the_link_dzen_stores(
    surface_service: AINewsService, approved_draft
) -> None:
    from fastapi.testclient import TestClient

    from app.moderation_api import build_app
    from app.surface_service import publication_slug

    surface_service.publish_if_approved(approved_draft.draft_id, "2026-09-07")
    client = TestClient(build_app(settings=surface_service.settings, service=surface_service))

    slug = publication_slug("2026-09-07", approved_draft.draft_id)
    response = client.get(f"/news/{slug}")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert 'rel="canonical"' in response.text
    # Resolvable, but not for a crawler: the API origin is `noindex` wholesale and
    # this route is the exception only while Dzen is carrying the item -- which is
    # the one reader that refuses an article it may not read
    # (`tests/test_public_material_page.py`).
    assert response.headers["x-robots-tag"] == "noindex"


def test_the_feed_dates_an_item_by_when_it_was_published(
    surface_service: AINewsService, approved_draft, monkeypatch
) -> None:
    """`pubDate` is a fact about the item, so two polls see the same document.

    A post that is on Dzen but not on the site had no publication moment to read,
    and the payload fell back to "now" -- which made the feed change on every
    fetch, defeated the ETag, and told Dzen the same item had just been
    republished. The moment the surface recorded is the one it went out at.
    """

    from fastapi.testclient import TestClient

    from app.moderation_api import build_app
    from app.surfaces.local import LocalPublisher

    monkeypatch.setattr(
        "app.surface_service.build_publisher",
        lambda kind, *, secrets, config: LocalPublisher(secrets=secrets, config=config),
    )
    dzen = surface_service.surfaces.save_account(
        surface_id=None, kind="dzen", title="Дзен-канал", enabled=True,
        config={"author_name": "AI News Desk"}, secrets={"feed_token": "s3cret"},
        actor="tester",
    )["surface_id"]
    surface_service.surfaces.publish_now(
        surface_id=dzen, entity_kind="post", entity_key=approved_draft.draft_id, actor="moderator",
    )
    # Backdated on purpose: "now" would agree with the old behaviour by accident
    # for as long as both fetches land in the same second.
    published_at = "2026-09-07T09:00:00"
    with surface_service.db.lock:
        surface_service.db.conn.execute(
            "UPDATE surface_publications SET published_at = ? WHERE surface_id = ?",
            (published_at, dzen),
        )
        surface_service.db.conn.commit()

    client = TestClient(build_app(settings=surface_service.settings, service=surface_service))
    first = client.get("/feeds/dzen/s3cret.xml")
    second = client.get("/feeds/dzen/s3cret.xml")

    assert first.text == second.text
    assert first.headers["etag"] == second.headers["etag"]

    from email.utils import parsedate_to_datetime

    stamp = ElementTree.fromstring(first.text).find("./channel/item/pubDate").text
    assert parsedate_to_datetime(stamp).replace(tzinfo=None) == datetime.fromisoformat(published_at)


def test_the_feed_says_what_its_owners_channel_is_about(surface_service: AINewsService) -> None:
    """The channel's description is the owner's edition's (step DS-0.7b).

    It used to be «Ежедневные материалы об искусственном интеллекте» in every
    owner's feed, a mortgage channel's too (review of part 3 of wave 0). The
    administrator's stays that, byte for byte; a moderator's names no AI niche.
    """

    from fastapi.testclient import TestClient

    from app.auth_accounts import ROLE_MODERATOR, new_account_id
    from app.auth_passwords import hash_password
    from app.edition import NEWS_EDITION
    from app.moderation_api import build_app
    from tests.test_owner_edition import AI_NICHE

    moderator = new_account_id()
    surface_service.db.insert_account(
        account_id=moderator,
        login="editor.feed",
        role=ROLE_MODERATOR,
        password_hash=hash_password("feed-unit-pass"),
        email="editor.feed@ainewsdesk.ru",
    )
    for owner, token in ((None, "admin-feed"), (moderator, "editor-feed")):
        surface_service.surfaces.save_account(
            surface_id=None, kind="dzen", title=f"Дзен {token}", enabled=True,
            config={"author_name": "Редакция"}, secrets={"feed_token": token},
            actor="tester", owner_account_id=owner,
        )
    client = TestClient(build_app(settings=surface_service.settings, service=surface_service))

    def description(token: str) -> str:
        response = client.get(f"/feeds/dzen/{token}.xml")
        assert response.status_code == 200
        return ElementTree.fromstring(response.text).findtext("./channel/description") or ""

    assert description("admin-feed") == "Ежедневные материалы об искусственном интеллекте"
    theirs = description("editor-feed")
    assert AI_NICHE.findall(theirs) == [], theirs
    assert theirs == "Ежедневные новостные материалы" == NEWS_EDITION.feed_description_ru
