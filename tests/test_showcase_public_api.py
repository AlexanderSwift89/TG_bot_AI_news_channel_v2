"""`GET /api/public/showcases/{token}`: a channel showcase as the page reads it.

Anonymous by nature -- a reader who followed a link in MAX has no session --
and therefore guarded by what the design asks of a capability (channel-showcase-v1,
D4, D8): one byte-identical 404 for everything that is not a showcase, no
journal row per miss, parameters checked before the lookup, a cache that stays
with the reader, and nothing internal in the answer.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.channel_showcase import new_token
from app.moderation_api import build_app
from app.service import AINewsService
from app.surface_service import publication_slug

POST_DATE = "2026-09-14"

SHOWCASE_PAGE = {"channel": "dict", "focus": "dict|null", "items": "list", "next_cursor": "str|null"}
SHOWCASE_CHANNEL = {"kind": "str", "slug": "str", "title": "str"}
SHOWCASE_ITEM = {
    "anchor": "str", "body_ru": "str", "generated_by": "str", "image_url": "str|null",
    "kind": "str", "post_date": "str|null", "published_at": "str", "source_links": "list",
    "title": "str", "week_key": "str|null", "window_end": "str|null", "window_start": "str|null",
}
# What the answer must never carry: internal identifiers and the capability itself.
FORBIDDEN_KEYS = {"draft_id", "surface_id", "entity_key", "owner", "owner_account_id", "token", "publication_id"}


def _shape(payload: dict) -> dict[str, str]:
    def kind(value: object) -> str:
        if value is None:
            return "null"
        return {bool: "bool", int: "int", str: "str", list: "list", dict: "dict"}[type(value)]

    return {key: kind(value) for key, value in payload.items()}


def _accepts(actual: dict[str, str], expected: dict[str, str]) -> bool:
    return set(actual) == set(expected) and all(
        actual[key] in expected[key].split("|") for key in expected
    )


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
        password_hash=hash_password("a-showcase-reader-password"),
        email="editor.two@ainewsdesk.ru",
    )
    # A moderator starts with an empty topic plan (`moderator-empty-topic-plan-v1`).
    surface_service.editorial_for(account_id).update_topic_plan(
        {
            "topics": [{"slug": "pharma_rules", "label_ru": "Фарма", "label_en": "Pharma", "keywords": ["ai"]}],
            "schedule": {str(weekday): "pharma_rules" for weekday in range(5)},
        },
        actor="moderator:editor.two",
    )
    return account_id


@pytest.fixture()
def client(surface_service: AINewsService) -> TestClient:
    return TestClient(build_app(settings=surface_service.settings, service=surface_service))


@pytest.fixture()
def their_max(surface_service: AINewsService, moderator_id: str) -> str:
    account = surface_service.surfaces.save_account(
        surface_id=None, kind="max", title="Новости ИИ", enabled=True,
        config={"chat_id": "-70987654321098"}, secrets={"bot_token": "a-token"},
        actor="tester", owner_account_id=moderator_id,
    )
    return str(account["surface_id"])


@pytest.fixture()
def published(surface_service: AINewsService, sample_raw_items, moderator_id: str, their_max: str, local_publisher) -> str:
    draft = surface_service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date=POST_DATE, owner_account_id=moderator_id
    )
    surface_service.moderate(draft.draft_id, request_id="approve-1", action="approve", actor="moderator:editor.two")
    surface_service.surfaces.publish_now(
        surface_id=their_max, entity_kind="post", entity_key=draft.draft_id, actor="moderator:editor.two",
    )
    return draft.draft_id


def _token(service: AINewsService, surface_id: str) -> str:
    service.channel_showcases.describe(surface_id, "moderator:editor.two")
    return str(service.db.showcase_for_surface(surface_id)["token"])


def test_a_reader_gets_the_channel_and_its_posts_without_internals(
    client: TestClient, surface_service: AINewsService, their_max: str, published: str
) -> None:
    token = _token(surface_service, their_max)

    response = client.get(f"/api/public/showcases/{token}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert _accepts(_shape(body), SHOWCASE_PAGE), _shape(body)
    assert body["channel"] == {"title": "Новости ИИ", "kind": "max", "slug": "novosti-ii"}
    assert _accepts(_shape(body["channel"]), SHOWCASE_CHANNEL)
    [item] = body["items"]
    assert _accepts(_shape(item), SHOWCASE_ITEM), _shape(item)
    assert item["kind"] == "post"
    assert item["anchor"] == publication_slug(POST_DATE, published)
    assert item["post_date"] == POST_DATE
    assert item["week_key"] is None and item["window_start"] is None
    assert item["title"] and item["body_ru"]
    # A stored cover is an absolute address on the API origin: the page lives
    # on another host.
    assert item["image_url"].startswith("https://api.test/api/images/")
    assert body["focus"] is None and body["next_cursor"] is None
    for key in FORBIDDEN_KEYS:
        assert key not in body and key not in item and key not in body["channel"]
    assert token not in response.text
    assert published not in response.text


def test_the_page_asks_for_the_post_its_link_named(
    client: TestClient, surface_service: AINewsService, their_max: str, published: str
) -> None:
    token = _token(surface_service, their_max)
    anchor = publication_slug(POST_DATE, published)

    body = client.get(f"/api/public/showcases/{token}", params={"focus": anchor, "limit": 1}).json()

    assert body["focus"]["anchor"] == anchor


def test_the_cache_stays_with_the_reader_and_revalidates(
    client: TestClient, surface_service: AINewsService, their_max: str, published: str
) -> None:
    token = _token(surface_service, their_max)

    first = client.get(f"/api/public/showcases/{token}")
    again = client.get(f"/api/public/showcases/{token}", headers={"If-None-Match": first.headers["etag"]})

    assert first.headers["cache-control"] == "private, no-cache"
    assert first.headers["etag"].startswith('"') and first.headers["etag"].endswith('"')
    assert again.status_code == 304
    assert again.headers["etag"] == first.headers["etag"]
    assert again.headers["cache-control"] == "private, no-cache"
    assert again.content == b""
    # The proxy marks `/api/*` noindex; a second header from the application
    # would contradict it (news-robots-single-source-v1).
    assert "x-robots-tag" not in {name.lower() for name in first.headers}


def test_everything_that_is_not_a_showcase_is_the_same_404(
    client: TestClient, surface_service: AINewsService, their_max: str, moderator_id: str
) -> None:
    """Unknown, malformed, rotated, switched off, deleted, owner disabled: a
    reader -- or a scanner -- learns nothing from which one it was."""

    service = surface_service
    live = _token(service, their_max)
    rotated = live
    service.db.rotate_showcase_token(their_max, new_token(), "2026-09-28T10:00:00", "tester")
    fresh = str(service.db.showcase_for_surface(their_max)["token"])
    answers = [
        client.get(f"/api/public/showcases/{token}")
        for token in (new_token(), "not-a-token", "x" * 300, rotated)
    ]
    with service.db.lock:
        service.db.conn.execute("UPDATE surface_showcases SET enabled = 0 WHERE surface_id = ?", (their_max,))
        service.db.conn.commit()
    answers.append(client.get(f"/api/public/showcases/{fresh}"))
    with service.db.lock:
        service.db.conn.execute("UPDATE surface_showcases SET enabled = 1 WHERE surface_id = ?", (their_max,))
        service.db.conn.execute("UPDATE moderator_accounts SET status = 'disabled' WHERE account_id = ?", (moderator_id,))
        service.db.conn.commit()
    answers.append(client.get(f"/api/public/showcases/{fresh}"))
    service.surfaces.delete_account(their_max, "tester")
    answers.append(client.get(f"/api/public/showcases/{fresh}"))

    def signature(response) -> tuple:
        headers = {name.lower(): value for name, value in response.headers.items() if name.lower() != "date"}
        return response.status_code, response.content, tuple(sorted(headers.items()))

    assert {signature(answer) for answer in answers} == {signature(answers[0])}
    assert answers[0].status_code == 404
    assert answers[0].json() == {"detail": "showcase not found"}
    # A miss writes nothing: a scanner must not grow the database.
    assert service.db.conn.execute(
        "SELECT COUNT(*) FROM security_events WHERE event_type LIKE 'showcase%'"
    ).fetchone()[0] == 0


@pytest.mark.parametrize(
    "params",
    [{"limit": 21}, {"limit": 0}, {"cursor": "yesterday"}, {"cursor": "2026-09-14T09:00:00|x"}, {"focus": "<script>"}],
)
def test_parameters_are_checked_before_the_lookup(
    client: TestClient, surface_service: AINewsService, their_max: str, params: dict
) -> None:
    """A 422 for a known token and for an unknown one alike, so the parameters
    are not an oracle of which tokens exist."""

    known = _token(surface_service, their_max)
    for token in (known, new_token()):
        response = client.get(f"/api/public/showcases/{token}", params=params)
        assert response.status_code == 422, (token, response.text)


def test_an_anonymous_reader_with_no_origin_is_served(
    client: TestClient, surface_service: AINewsService, their_max: str
) -> None:
    token = _token(surface_service, their_max)
    response = client.get(f"/api/public/showcases/{token}")
    assert response.status_code == 200
    assert response.json()["items"] == []
