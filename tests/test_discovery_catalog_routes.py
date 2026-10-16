"""The routes of the catalogue and of a publisher's refusal (step DS-2.8), as the red team of G-S2 checked them.

What holds: every action is a named person's and refuses a cross-site browser
request; another owner's catalogue, source and exclusion are `404 not_found` --
also through `?owner=`, also the niche's `@niche`, also a row of the same owner
under another topic or of the other kind; the operations token reads but never
acts; a moderator never reaches the publisher's refusal; `/readyz` names nobody.

Finding I-5: a number past SQLite's integer in a path or a query reached the
driver as an `OverflowError` -- a `500`, not the answer of a row that is not
there. Every integer key of the routes of v2 is bounded now, and refused as a
malformed request (`422`) before anything is read.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.config import Settings
from app.discovery import modes
from app.discovery.brief import NICHE_SLUG
from app.moderation_api import build_app
from tests._topic_policy import discovery_service
from tests.discovery.test_planner import housing_fields, in_force

PASSWORD = "rt-iso-routes-pass-01"
BASE = "/api/moderation/discovery/catalog"
SLUG = "housing"
HUGE = "9" * 25


def _client(app, sign_in, login: str, password: str, **options) -> TestClient:
    client = TestClient(app, **options)
    sign_in(client, login, password)
    return client


@pytest.fixture()
def world(settings: Settings, sign_in) -> SimpleNamespace:
    service = discovery_service(settings, deepseek_api_key="")
    modes.store_switch(service, True, by="test")
    accounts = {}
    for login in ("editor.one", "editor.two"):
        account_id = new_account_id()
        service.db.insert_account(
            account_id=account_id, login=login, role=ROLE_MODERATOR, password_hash=hash_password(PASSWORD), email=f"{login}@ainewsdesk.ru"
        )
        modes.store_mode(service, account_id, modes.MODE_SHADOW, by="test")
        accounts[login] = account_id
    # Both owners describe the same rubric, and the first has a niche too.
    in_force(service, accounts["editor.one"], housing_fields())
    in_force(service, accounts["editor.one"], housing_fields(), slug=NICHE_SLUG, level="niche")
    in_force(service, accounts["editor.one"], housing_fields(), slug="credit")
    in_force(service, accounts["editor.two"], housing_fields())
    app = build_app(settings=service.settings, service=service)
    return SimpleNamespace(
        service=service,
        app=app,
        one_id=accounts["editor.one"],
        two_id=accounts["editor.two"],
        one=_client(app, sign_in, "editor.one", PASSWORD, raise_server_exceptions=False),
        two=_client(app, sign_in, "editor.two", PASSWORD, raise_server_exceptions=False),
        admin=_client(app, sign_in, service.settings.moderator_login, service.settings.moderator_password),
        token={"X-Moderator-Token": service.settings.moderator_token},
    )


def _code(response) -> tuple[int, str | None]:
    try:
        return response.status_code, response.json().get("code")
    except ValueError:
        return response.status_code, None


def test_another_owners_rows_are_404_from_every_door(world: SimpleNamespace) -> None:
    one, two = world.one, world.two
    source = one.post(f"{BASE}/{SLUG}/sources", json={"address": "agency.example.test/realty"}).json()["source"]["id"]
    topic_exclusion = one.post(f"{BASE}/{SLUG}/excluded", json={"address": "spam.example.test"}).json()["excluded"]["id"]
    niche_exclusion = one.post(f"{BASE}/{SLUG}/excluded", json={"address": "junk.example.test", "scope": "niche"}).json()["excluded"]["id"]
    niche_source = one.post(f"{BASE}/{NICHE_SLUG}/sources", json={"address": "niche-only.example.test"}).json()["source"]["id"]

    # The second owner has the same rubric: the first owner's ids do not exist for them.
    for response in (
        two.post(f"{BASE}/{SLUG}/sources/{source}/reject"),
        two.post(f"{BASE}/{SLUG}/sources/{niche_source}/reject"),
        two.delete(f"{BASE}/{SLUG}/excluded/{topic_exclusion}"),
        two.delete(f"{BASE}/{SLUG}/excluded/{niche_exclusion}"),
        two.get(f"{BASE}/{NICHE_SLUG}"),
        two.get(f"{BASE}/{SLUG}?owner={world.one_id}"),
        two.post(f"{BASE}/{SLUG}/sources?owner={world.one_id}", json={"address": "x.example.test"}),
        two.get(f"{BASE}/credit"),
    ):
        assert _code(response) == (404, "not_found"), response.request.url
    # The first owner's own rows under another topic, or of the other kind, are not this topic's either.
    for response in (
        one.post(f"{BASE}/credit/sources/{source}/reject"),
        one.post(f"{BASE}/{SLUG}/sources/{topic_exclusion}/reject"),
        one.delete(f"{BASE}/{SLUG}/excluded/{source}"),
        one.delete(f"{BASE}/credit/excluded/{topic_exclusion}"),
    ):
        assert _code(response) == (404, "not_found"), response.request.url
    # An exclusion of the niche is cancelled from any topic of the owner (FB-04), and only of theirs.
    assert one.delete(f"{BASE}/credit/excluded/{niche_exclusion}").status_code == 200
    # Nothing of the first owner changed through the second. A section the owner
    # added starts at its feed guess (`probing`, G-S2 P-7); a rejection would
    # have moved it.
    rows = {row.id: row.state for row in world.service.source_catalog.rows(world.one_id, (SLUG,))}
    assert rows[source] == "probing"
    # `?owner=all` names nobody: an action is one owner's.
    assert _code(world.admin.post(f"{BASE}/{SLUG}/sources?owner=all", json={"address": "y.example.test"})) == (422, "owner_required")


def test_a_cross_site_request_never_acts_and_the_token_never_acts(world: SimpleNamespace) -> None:
    evil = {"Origin": "https://evil.example"}
    one = world.one
    source = one.post(f"{BASE}/{SLUG}/sources", json={"address": "agency.example.test"}).json()["source"]["id"]
    excluded = one.post(f"{BASE}/{SLUG}/excluded", json={"address": "spam.example.test"}).json()["excluded"]["id"]
    for response in (
        one.post(f"{BASE}/{SLUG}/sources", json={"address": "other.example.test"}, headers=evil),
        one.post(f"{BASE}/{SLUG}/sources/{source}/reject", headers=evil),
        one.post(f"{BASE}/{SLUG}/excluded", json={"address": "x.example.test"}, headers=evil),
        one.delete(f"{BASE}/{SLUG}/excluded/{excluded}", headers=evil),
        one.post(f"{BASE}/{SLUG}/rebuild", json={"price_rub": "1.00"}, headers=evil),
        world.admin.post("/api/admin/discovery/publisher-refusals", json={"address": "agency.example.test", "note": "Письмо"}, headers=evil),
    ):
        assert response.status_code == 403 and response.json()["detail"] == "origin is not allowed", response.request.url
    anonymous = TestClient(world.app)
    for response in (
        anonymous.post(f"{BASE}/{SLUG}/sources/{source}/reject?owner={world.one_id}", headers=world.token),
        anonymous.delete(f"{BASE}/{SLUG}/excluded/{excluded}?owner={world.one_id}", headers=world.token),
        anonymous.post(
            "/api/admin/discovery/publisher-refusals", json={"address": "agency.example.test", "note": "Письмо"}, headers=world.token
        ),
    ):
        assert response.status_code in (401, 403), response.request.url
    # A moderator never reaches a publisher's refusal.
    refused = one.post("/api/admin/discovery/publisher-refusals", json={"address": "agency.example.test", "note": "Письмо"})
    assert refused.status_code == 403
    assert world.service.db.conn.execute("SELECT COUNT(*) FROM policy_denylist WHERE register = 'manual'").fetchone()[0] == 0


def test_readyz_says_nothing_of_owners_topics_or_sites(world: SimpleNamespace) -> None:
    """Item 5 of the brief: `/readyz` is public -- codes and marks only, after catalogue work and a refusal."""

    world.one.post(f"{BASE}/{SLUG}/sources", json={"address": "agency.example.test/realty"})
    world.one.post(f"{BASE}/{SLUG}/excluded", json={"address": "spam.example.test", "scope": "niche"})
    refusal = {"address": "refusing.example.test", "note": "Письмо издателя от 12.10.2026"}
    assert world.admin.post("/api/admin/discovery/publisher-refusals", json=refusal).status_code == 200

    body = TestClient(world.app).get("/readyz").text

    for secret in (world.one_id, world.two_id, SLUG, NICHE_SLUG, "agency.example.test", "spam.example.test", "refusing.example.test", "editor."):
        assert secret not in body, secret


def test_a_number_past_sqlites_integer_is_a_malformed_request_never_a_500(world: SimpleNamespace) -> None:
    one, admin = world.one, world.admin
    assert _code(one.post(f"{BASE}/{SLUG}/sources/999/reject")) == (404, "not_found")
    assert _code(one.delete(f"{BASE}/{SLUG}/excluded/999")) == (404, "not_found")
    for number in (HUGE, str(2**63), "0", "-1"):
        for response in (
            one.post(f"{BASE}/{SLUG}/sources/{number}/reject"),
            one.delete(f"{BASE}/{SLUG}/excluded/{number}"),
            admin.post(f"/api/admin/discovery/registers/runs/{number}/accept"),
            admin.post(f"/api/admin/discovery/briefs/{world.one_id}/{SLUG}/{number}/decision", json={"decision": "approve"}),
            admin.get(f"/api/admin/discovery/decisions?before={number}"),
            admin.get(f"/api/admin/discovery/registers?before={number}"),
            admin.get(f"/api/admin/discovery/queries?before={number}"),
        ):
            assert response.status_code == 422, (number, response.request.url, response.status_code)
    # The largest key SQLite stores is a key like any other: not there, so not found.
    assert _code(one.post(f"{BASE}/{SLUG}/sources/{2**63 - 1}/reject")) == (404, "not_found")
    assert admin.post(f"/api/admin/discovery/registers/runs/{2**63 - 1}/accept").status_code == 404
