"""The page a reader reaches from a channel, for material that is not on the site.

`/news/{slug}` exists because Dzen needs a resolvable address per article. The
owner model gives it a second job: a moderator has no site, so the link in their
Telegram or MAX post has to point at a page of the material itself
(`docs/platform/plan-owner-model.md` §8.5, `owner-surfaces-v1` T6).

What the page must not become is a second showcase. It resolves only while the
material is actually out -- approved and carried by a live publication -- and it
asks not to be indexed unless Dzen is the channel that needs it, because the API
origin is `noindex` wholesale and this route is the one exception.

Expectations written before the code: `publication_by_slug` lives in
`app/surface_service.py`, and that file is only changed after the test.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.moderation_api import build_app
from app.service import AINewsService
from app.surface_service import publication_slug

POST_DATE = "2026-09-14"


@pytest.fixture()
def moderator_id(surface_service: AINewsService) -> str:
    account_id = new_account_id()
    surface_service.db.insert_account(
        account_id=account_id, login="editor.two", role=ROLE_MODERATOR,
        password_hash=hash_password("a-public-page-password"),
        email="editor.two@ainewsdesk.ru",
    )
    return account_id


@pytest.fixture()
def local_publisher(monkeypatch):
    from app.surfaces.local import LocalPublisher

    monkeypatch.setattr(
        "app.surface_service.build_publisher",
        lambda kind, *, secrets, config: LocalPublisher(secrets=secrets, config=config),
    )


@pytest.fixture()
def client(surface_service: AINewsService) -> TestClient:
    return TestClient(build_app(settings=surface_service.settings, service=surface_service))


def _surface(service: AINewsService, *, kind: str, owner: str | None, config: dict[str, str]) -> str:
    account = service.surfaces.save_account(
        surface_id=None, kind=kind, title=f"{kind} канал", enabled=True,
        config=config, secrets={"bot_token": "a-token", "feed_token": "s3cret"},
        actor="tester", owner_account_id=owner,
    )
    return str(account["surface_id"])


def _approved(service: AINewsService, sample_raw_items, owner: str | None) -> str:
    draft = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date=POST_DATE, owner_account_id=owner
    )
    service.moderate(
        draft.draft_id, request_id=f"approve-{owner or 'admin'}", action="approve",
        actor="moderator:editor.two",
    )
    return draft.draft_id


def test_a_moderators_post_has_no_page_until_it_is_out(
    surface_service: AINewsService, sample_raw_items, moderator_id, client, local_publisher
) -> None:
    """Approved is not published. The page is the reader's copy of a message that
    exists, so it appears with the message and goes with it."""

    draft_id = _approved(surface_service, sample_raw_items, moderator_id)
    slug = publication_slug(POST_DATE, draft_id)
    max_surface = _surface(
        surface_service, kind="max", owner=moderator_id, config={"chat_id": "-70987654321098"}
    )

    assert client.get(f"/news/{slug}").status_code == 404

    surface_service.surfaces.publish_now(
        surface_id=max_surface, entity_kind="post", entity_key=draft_id,
        actor="moderator:editor.two",
    )
    page = client.get(f"/news/{slug}")

    assert page.status_code == 200
    assert f'<link rel="canonical" href="{surface_service.surfaces.public_post_url(POST_DATE, draft_id)}"' in page.text
    # No Dzen publication: the API origin is not a place for a crawler to index.
    assert page.headers["x-robots-tag"] == "noindex"

    surface_service.surfaces.retract(
        surface_id=max_surface, entity_kind="post", entity_key=draft_id,
        actor="moderator:editor.two",
    )
    assert client.get(f"/news/{slug}").status_code == 404


def test_a_page_dzen_carries_asks_to_be_indexed(
    surface_service: AINewsService, sample_raw_items, moderator_id, client, local_publisher
) -> None:
    """The one reason this route is not `noindex`: an item Dzen may not read is an
    item Dzen will not take."""

    draft_id = _approved(surface_service, sample_raw_items, moderator_id)
    dzen = _surface(
        surface_service, kind="dzen", owner=moderator_id, config={"author_name": "AI News Desk"}
    )
    surface_service.surfaces.publish_now(
        surface_id=dzen, entity_kind="post", entity_key=draft_id, actor="moderator:editor.two",
    )

    page = client.get(f"/news/{publication_slug(POST_DATE, draft_id)}")

    assert page.status_code == 200
    assert page.headers["x-robots-tag"] == "all"


def test_the_administrators_page_still_follows_the_site(
    surface_service: AINewsService, sample_raw_items, client
) -> None:
    """The showcase decides for the administrator's material: a published post has
    a page, an approved one does not."""

    draft_id = _approved(surface_service, sample_raw_items, None)
    slug = publication_slug(POST_DATE, draft_id)

    assert client.get(f"/news/{slug}").status_code == 404

    surface_service.publish_if_approved(draft_id, POST_DATE)

    assert client.get(f"/news/{slug}").status_code == 200


def test_a_digest_page_resolves_for_the_link_a_channel_carries(
    surface_service: AINewsService, sample_raw_items, moderator_id, client, local_publisher
) -> None:
    """`public_digest_url` has always named `/digest/{key}`; until now nothing
    answered there. The administrator's digest is answered by the site's rule,
    a moderator's by a live publication."""

    week_key = "2026-09-20"
    window = [POST_DATE]
    mine = _approved(surface_service, sample_raw_items, None)
    surface_service.publish_if_approved(mine, POST_DATE)
    surface_service.build_weekly_digest(week_key, window)

    # Not public yet: the digest is awaiting moderation after a build.
    assert client.get(f"/digest/{week_key}").status_code == 404
    surface_service.moderate_weekly_digest(week_key, "approve-digest", "approve", "admin:alexa")
    surface_service.publish_weekly_digest(week_key, "publish-digest", "admin:alexa")
    assert client.get(f"/digest/{week_key}").status_code == 200

    theirs_post = surface_service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date="2026-09-15", owner_account_id=moderator_id
    )
    surface_service.moderate(
        theirs_post.draft_id, request_id="approve-theirs", action="approve",
        actor="moderator:editor.two",
    )
    surface_service.build_weekly_digest(
        week_key, ["2026-09-15"], owner_account_id=moderator_id
    )
    their_key = surface_service.digest_key(week_key, moderator_id)
    assert client.get(f"/digest/{their_key}").status_code == 404

    max_surface = _surface(
        surface_service, kind="max", owner=moderator_id, config={"chat_id": "-70987654321098"}
    )
    surface_service.moderate_weekly_digest(
        week_key, "approve-their-digest", "approve", "moderator:editor.two",
        owner_account_id=moderator_id,
    )
    surface_service.surfaces.publish_now(
        surface_id=max_surface, entity_kind="digest", entity_key=their_key,
        actor="moderator:editor.two",
    )

    page = client.get(f"/digest/{their_key}")
    assert page.status_code == 200
    assert page.headers["x-robots-tag"] == "noindex"
