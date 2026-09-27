"""The owner's side of a channel showcase: read it, change it, issue a new link.

`GET|PATCH /api/surfaces/{surface_id}/showcase` and `POST …/showcase/rotate`
(channel-showcase-v1, D9). A named person with editorial rights -- the channel's
owner, or the administrator through `?owner=` -- never the shared operations
token; somebody else's channel does not exist (404, not 403), and a channel that
cannot have a showcase answers the same way. The capability URL is shown only
here, behind the named-person gate: the channel list, which the token can read,
says only whether a channel has a showcase.

The origin rule on writes is `verify_browser_origin`'s own contract (a missing
`Origin` is refused in production, `tests/test_moderation_api_auth.py`); here
it is proved wired by a foreign `Origin`, which every environment refuses.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.channel_showcase import TOKEN_PATTERN
from app.moderation_api import build_app
from app.security_audit import EVENT_TYPES
from app.service import AINewsService
from app.time_utils import utc_now_naive

PASSWORD = "an-owner-showcase-password"
FOREIGN_ORIGIN = {"Origin": "https://evil.example"}


def _moderator(service: AINewsService, login: str) -> str:
    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id, login=login, role=ROLE_MODERATOR,
        password_hash=hash_password(PASSWORD), email=f"{login}@ainewsdesk.ru",
    )
    # A moderator starts with an empty topic plan (`moderator-empty-topic-plan-v1`).
    service.editorial_for(account_id).update_topic_plan(
        {
            "topics": [{"slug": "pharma_rules", "label_ru": "Фарма", "label_en": "Pharma", "keywords": ["ai"]}],
            "schedule": {str(weekday): "pharma_rules" for weekday in range(5)},
        },
        actor=f"moderator:{login}",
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
def world(surface_service: AINewsService, sign_in) -> dict:
    service = surface_service
    first_id = _moderator(service, "editor.one")
    _moderator(service, "editor.two")
    admin_id = str(service.admin_account_id)
    channels = {
        "first_max": _surface(
            service, kind="max", title="Новости ИИ", owner=first_id, config={"chat_id": "-70987654321098"},
        ),
        "first_telegram": _surface(
            service, kind="telegram", title="@first_channel", owner=first_id, config={"chat_id": "@first_channel"},
        ),
        "first_dzen": _surface(
            service, kind="dzen", title="Дзен модератора", owner=first_id, config={"author_name": "AI News Desk"},
        ),
        "admin_max": _surface(
            service, kind="max", title="MAX администратора", owner=admin_id, config={"chat_id": "-70123456789012"},
        ),
    }
    app = build_app(settings=service.settings, service=service)
    clients = {}
    for name, login, password in (
        ("first", "editor.one", PASSWORD),
        ("second", "editor.two", PASSWORD),
        ("admin", service.settings.moderator_login, service.settings.moderator_password),
    ):
        client = TestClient(app)
        sign_in(client, login, password)
        clients[name] = client
    return {"service": service, "app": app, "first_id": first_id, "channels": channels, **clients}


def _path(surface_id: str, tail: str = "") -> str:
    return f"/api/surfaces/{surface_id}/showcase{tail}"


def _token(url: str) -> str:
    return url.rsplit("/", 1)[-1]


def _public(world: dict, url: str) -> int:
    return TestClient(world["app"]).get(f"/api/public/showcases/{_token(url)}").status_code


def test_the_owner_reads_the_showcase_of_their_channel(world: dict) -> None:
    first, surface_id = world["first"], world["channels"]["first_max"]

    response = first.get(_path(surface_id))
    again = first.get(_path(surface_id))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["surface_id"] == surface_id
    assert body["enabled"] is True and body["slug"] == "novosti-ii"
    assert body["addressing"] == "fragment"
    assert body["url"].startswith("https://site.test/c/#novosti-ii/")
    assert TOKEN_PATTERN.fullmatch(_token(body["url"]))
    assert again.json() == body
    assert _public(world, body["url"]) == 200


def test_nobody_else_reaches_a_showcase(world: dict, surface_settings) -> None:
    channels, first_id = world["channels"], world["first_id"]
    their_max = channels["first_max"]

    foreign = world["second"].get(_path(their_max))
    assert foreign.status_code == 404 and foreign.json()["code"] == "not_found"
    assert world["second"].patch(_path(their_max), json={"enabled": False}).status_code == 404
    assert world["second"].post(_path(their_max, "/rotate")).status_code == 404

    # The administrator reaches it through the owner selector, and only so.
    admin = world["admin"]
    assert admin.get(_path(their_max), params={"owner": first_id}).status_code == 200
    assert admin.get(_path(their_max)).status_code == 404
    all_owners = admin.get(_path(their_max), params={"owner": "all"})
    assert all_owners.status_code == 422 and all_owners.json()["code"] == "owner_required"

    # A channel that cannot have one does not have one.
    for surface_id, client, params in (
        (channels["admin_max"], admin, {}),
        (channels["first_dzen"], world["first"], {}),
        (channels["first_dzen"], admin, {"owner": first_id}),
    ):
        refused = client.get(_path(surface_id), params=params)
        assert refused.status_code == 404 and refused.json()["code"] == "not_found", refused.text

    # The shared operations token manages no channel, and a stranger sees nothing.
    token = TestClient(world["app"])
    headers = {"X-Moderator-Token": surface_settings.moderator_token}
    assert token.get(_path(their_max), headers=headers).status_code == 403
    assert token.patch(_path(their_max), json={"enabled": False}, headers=headers).status_code == 403
    assert token.post(_path(their_max, "/rotate"), headers=headers).status_code == 403
    assert TestClient(world["app"]).get(_path(their_max)).status_code == 401
    # Only the administrator's read through the selector created a showcase.
    assert [
        tuple(row) for row in world["service"].db.conn.execute("SELECT surface_id FROM surface_showcases")
    ] == [(their_max,)]


def test_a_new_slug_keeps_the_token_and_a_bad_one_is_refused(world: dict) -> None:
    first, surface_id = world["first"], world["channels"]["first_max"]
    before = first.get(_path(surface_id)).json()

    renamed = first.patch(_path(surface_id), json={"slug": "ii-dlya-farmy"})
    refused = first.patch(_path(surface_id), json={"slug": "Bad Slug"})
    too_long = first.patch(_path(surface_id), json={"slug": "x" * 65})

    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["slug"] == "ii-dlya-farmy"
    assert renamed.json()["url"] == f"https://site.test/c/#ii-dlya-farmy/{_token(before['url'])}"
    # A link sent with the old slug still opens: the token is the key.
    assert _public(world, before["url"]) == 200
    assert refused.status_code == 422 and refused.json()["code"] == "showcase_slug_invalid"
    assert too_long.status_code == 422
    assert first.get(_path(surface_id)).json()["slug"] == "ii-dlya-farmy"


def test_switching_off_closes_the_page_and_is_journaled(world: dict) -> None:
    first, surface_id = world["first"], world["channels"]["first_max"]
    url = first.get(_path(surface_id)).json()["url"]

    off = first.patch(_path(surface_id), json={"enabled": False})
    assert off.status_code == 200 and off.json()["enabled"] is False
    assert _public(world, url) == 404

    on = world["admin"].patch(_path(surface_id), json={"enabled": True}, params={"owner": world["first_id"]})
    assert on.status_code == 200 and on.json()["enabled"] is True
    assert _public(world, url) == 200
    # Nothing to change is nothing to journal.
    assert first.patch(_path(surface_id), json={}).status_code == 200

    events = world["service"].db.conn.execute(
        "SELECT account_id, payload_json FROM security_events WHERE event_type = 'showcase_updated' ORDER BY id"
    ).fetchall()
    assert [row["account_id"] for row in events] == ["moderator:editor.one", f"admin:{world['service'].settings.moderator_login}"]
    assert [json.loads(row["payload_json"]) for row in events] == [
        {"surface_id": surface_id, "enabled": False},
        {"surface_id": surface_id, "enabled": True},
    ]


def test_a_new_link_retires_the_old_one_at_once(world: dict) -> None:
    first, surface_id = world["first"], world["channels"]["first_max"]
    old = first.get(_path(surface_id)).json()

    rotated = first.post(_path(surface_id, "/rotate"))

    assert rotated.status_code == 200, rotated.text
    new = rotated.json()
    assert _token(new["url"]) != _token(old["url"]) and new["slug"] == old["slug"]
    assert new["token_rotated_at"]
    assert _public(world, old["url"]) == 404
    assert _public(world, new["url"]) == 200
    rows = world["service"].db.conn.execute(
        "SELECT account_id, payload_json FROM security_events WHERE event_type = 'showcase_rotated'"
    ).fetchall()
    assert [(row["account_id"], json.loads(row["payload_json"])) for row in rows] == [
        ("moderator:editor.one", {"surface_id": surface_id}),
    ]
    # The journal never carries a capability.
    journal = " ".join(
        str(value) for row in world["service"].db.conn.execute("SELECT * FROM security_events") for value in row
    )
    assert _token(old["url"]) not in journal and _token(new["url"]) not in journal
    # Kept out of the Access tab's filter list, like the `surface_*` events.
    assert not {"showcase_updated", "showcase_rotated"} & set(EVENT_TYPES)


def test_a_new_link_waits_for_a_message_in_flight(world: dict) -> None:
    """The message is assembled before the network call: a new token or a
    switched-off showcase in that window would send a link that no longer
    opens, into a message nobody can edit."""

    service, first, surface_id = world["service"], world["first"], world["channels"]["first_max"]
    old = first.get(_path(surface_id)).json()
    now = utc_now_naive().isoformat()
    with service.db.lock:
        service.db.conn.execute(
            "INSERT INTO surface_publications(surface_id, entity_kind, entity_key, state, claimed_at, "
            "created_at, updated_at) VALUES(?, 'post', 'draft-in-flight', 'claimed', ?, ?, ?)",
            (surface_id, now, now, now),
        )
        service.db.conn.commit()

    rotated = first.post(_path(surface_id, "/rotate"))
    switched_off = first.patch(_path(surface_id), json={"enabled": False})

    assert rotated.status_code == 409 and rotated.json()["code"] == "publication_claimed"
    assert switched_off.status_code == 409 and switched_off.json()["code"] == "publication_claimed"
    assert first.get(_path(surface_id)).json() == old
    # A new slug changes no link that is being sent -- the token stays -- and
    # another channel of the same owner is not held up.
    assert first.patch(_path(surface_id), json={"slug": "drugoe-imya"}).status_code == 200
    other = world["channels"]["first_telegram"]
    first.get(_path(other))
    assert first.post(_path(other, "/rotate")).status_code == 200


def test_writes_come_from_the_console_origin(world: dict) -> None:
    first, surface_id = world["first"], world["channels"]["first_max"]
    before = first.get(_path(surface_id)).json()

    assert first.patch(_path(surface_id), json={"enabled": False}, headers=FOREIGN_ORIGIN).status_code == 403
    assert first.post(_path(surface_id, "/rotate"), headers=FOREIGN_ORIGIN).status_code == 403
    assert first.get(_path(surface_id)).json() == before


def test_the_channel_list_says_which_channels_have_a_showcase(world: dict) -> None:
    channels = world["channels"]

    listed = {item["surface_id"]: item for item in world["first"].get("/api/surfaces").json()["surfaces"]}
    admins = {item["surface_id"]: item for item in world["admin"].get("/api/surfaces").json()["surfaces"]}
    through_owner = {
        item["surface_id"]: item
        for item in world["admin"].get("/api/surfaces", params={"owner": world["first_id"]}).json()["surfaces"]
    }

    assert listed[channels["first_max"]]["showcase_eligible"] is True
    assert listed[channels["first_telegram"]]["showcase_eligible"] is True
    assert listed[channels["first_dzen"]]["showcase_eligible"] is False
    assert admins[channels["admin_max"]]["showcase_eligible"] is False
    assert through_owner[channels["first_max"]]["showcase_eligible"] is True
    # The list carries no address: the token-readable list must not hand out the capability.
    url = world["first"].get(_path(channels["first_max"])).json()["url"]
    assert _token(url) not in world["first"].get("/api/surfaces").text
