"""A publisher's refusal takes one publisher's site, by the letter it came by, and can be asked first (G-S2, finding I-4).

`site_matcher` took any name of two labels, and a domain takes its
subdomains: a letter from the publisher of `gazeta.msk.ru` entered as `msk.ru`
-- or one blog's refusal entered as its platform -- dropped the texts and
candidates of every `*.msk.ru` site from the search file, refused every owner's
sources there and entered the suffix into the manual register, which only an
edit of the database takes back. Nothing asked for the letter, and nothing
showed the reach before it was done.

Now a public suffix is refused as an address at all, a shared platform or a
platform of the catalogue as a whole domain -- a tenant's subdomain or section
is a publisher's site; the refusal names its letter; and a dry run counts what
it would drop and which sources it would refuse, changing nothing.
"""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.discovery import catalog as cat
from app.discovery import publishers
from app.discovery.catalog import CatalogError
from app.discovery.policy.index import load_index
from app.discovery.policy.source_level import admit_url
from app.discovery.store import PoolEntry, url_digest
from app.moderation_api import build_app
from tests._topic_policy import add_moderator, discovery_service

NOW = datetime(2026, 10, 13, 6, 0, 0)
TEXT = " ".join(f"Предложение {number} статьи." for number in range(80))
LETTER = "Письмо редакции gazeta.msk.ru от 12.10.2026"
ROUTE = "/api/admin/discovery/publisher-refusals"


def _keep(service, url: str, owner: str, run: str) -> None:
    store = service.discovery_store
    digest = url_digest(url)
    store.put_text(digest, TEXT, fetched_at=NOW)
    store.put_candidates(run, owner, [PoolEntry(candidate_id=digest[:12], url=url, host=url.split("/")[2], channel="search")], now=NOW)
    store.log_fetch(kind="page", url_sha256=digest, url=url, outcome="fetched", account_id=owner, run_id=run, now=NOW)


def _source(service, owner: str, host: str) -> None:
    with service.db.lock:
        service.db.conn.execute(
            "INSERT INTO owner_sources(account_id, topic_slug, url, host, kind, state, origin, added_at, added_by, updated_at) "
            "VALUES(?, 'housing', ?, ?, 'catalog', 'active', 'owner', ?, 'test', ?)",
            (owner, f"https://{host}/", host, NOW.isoformat(), NOW.isoformat()),
        )
        service.db.conn.commit()


def _world(settings: Settings) -> SimpleNamespace:
    service = discovery_service(settings)
    first, second = add_moderator(service, "editor.first"), add_moderator(service, "editor.second")
    # Three unrelated publishers under one regional suffix, in two owners' catalogues and runs.
    _keep(service, "https://gazeta.msk.ru/news/1", first, "run-1")
    _keep(service, "https://district-news.msk.ru/2026/10/13/a", second, "run-2")
    _source(service, first, "gazeta.msk.ru")
    _source(service, second, "district-news.msk.ru")
    _source(service, second, "theatre.msk.ru")
    return SimpleNamespace(service=service, first=first, second=second)


def _untouched(world: SimpleNamespace) -> None:
    service = world.service
    assert service.db.conn.execute("SELECT COUNT(*) FROM policy_denylist WHERE register = 'manual'").fetchone()[0] == 0
    states = {row["host"]: row["state"] for row in service.db.conn.execute("SELECT host, state FROM owner_sources")}
    assert set(states.values()) == {cat.STATE_ACTIVE}
    store = service.discovery_store
    with store.lock:
        assert store.conn.execute("SELECT COUNT(*) FROM texts").fetchone()[0] == 2
        assert store.conn.execute("SELECT COUNT(*) FROM candidates").fetchone()[0] == 2
    assert not admit_url("https://theatre.msk.ru/premiere", load_index(service.db)).blocks


def test_a_refusal_entered_as_a_public_suffix_is_refused_and_takes_nothing(settings: Settings) -> None:
    world = _world(settings)

    for address in ("msk.ru", "https://www.msk.ru/", "msk.ru/news", "spb.ru", "com.ru", "co.uk"):
        with pytest.raises(CatalogError, match="one publisher's site"):
            publishers.refuse_publisher(world.service, address, actor="admin:test", note=LETTER)

    _untouched(world)
    # The publisher's own site is what the letter names: that one goes, and only it.
    refusal = publishers.refuse_publisher(world.service, "gazeta.msk.ru", actor="admin:test", note=LETTER)
    assert (refusal.address, refusal.dropped["texts"], refusal.dropped["candidates"], refusal.sources) == ("gazeta.msk.ru", 1, 1, 1)
    assert not admit_url("https://district-news.msk.ru/2026/10/13/a", load_index(world.service.db)).blocks


@pytest.mark.parametrize("platform", ["blogspot.com", "teletype.in", "dzen.ru", "vk.com", "github.io"])
def test_a_platform_is_refused_whole_and_a_tenant_of_it_is_a_site(settings: Settings, platform: str) -> None:
    service = discovery_service(settings)

    with pytest.raises(CatalogError, match="one publisher's site"):
        publishers.refuse_publisher(service, platform, actor="admin:test", note=LETTER)
    # A tenant's subdomain, or its section on the platform, is one publisher's.
    tenant = publishers.refuse_publisher(service, f"gazeta.{platform}", actor="admin:test", note=LETTER)
    section = publishers.refuse_publisher(service, f"{platform}/gazeta", actor="admin:test", note=LETTER)
    assert (tenant.kind, section.kind) == ("domain", "url_prefix")


def test_a_refusal_names_the_letter_it_came_by(settings: Settings) -> None:
    world = _world(settings)
    for note in (None, "", "   \n "):
        with pytest.raises(CatalogError, match="a comment is required"):
            publishers.refuse_publisher(world.service, "gazeta.msk.ru", actor="admin:test", note=note)
    _untouched(world)


def test_a_dry_run_counts_the_reach_and_changes_nothing(settings: Settings) -> None:
    world = _world(settings)

    preview = publishers.refuse_publisher(world.service, "gazeta.msk.ru", actor="admin:test", note=LETTER, dry_run=True)

    assert preview.dry_run and (preview.address, preview.kind, preview.already, preview.sources) == ("gazeta.msk.ru", "domain", False, 1)
    assert preview.dropped == {"texts": 1, "candidates": 1, "feed_cache": 0, "robots_cache": 0, "fetch_log": 1}
    _untouched(world)
    assert not world.service.discovery_job._sites_to_drop

    refusal = publishers.refuse_publisher(world.service, "gazeta.msk.ru", actor="admin:test", note=LETTER)
    assert not refusal.dry_run and dict(refusal.dropped) == dict(preview.dropped) and refusal.sources == preview.sources


def test_the_route_asks_the_letter_answers_a_dry_run_and_journals_only_the_refusal(settings: Settings, sign_in) -> None:
    world = _world(settings)
    app = build_app(settings=world.service.settings, service=world.service)
    admin = TestClient(app)
    sign_in(admin, world.service.settings.moderator_login, world.service.settings.moderator_password)

    assert admin.post(ROUTE, json={"address": "gazeta.msk.ru"}).status_code == 422
    blank = admin.post(ROUTE, json={"address": "gazeta.msk.ru", "note": "   "})
    assert (blank.status_code, blank.json()["code"]) == (422, "comment_required")
    broad = admin.post(ROUTE, json={"address": "msk.ru", "note": LETTER})
    assert (broad.status_code, broad.json()["code"]) == (422, "catalog_address_invalid")

    preview = admin.post(ROUTE, json={"address": "gazeta.msk.ru", "note": LETTER, "dry_run": True})
    assert preview.status_code == 200 and preview.json()["dry_run"] is True
    assert preview.json()["dropped"]["texts"] == 1 and preview.json()["sources_refused"] == 1
    _untouched(world)
    events = "SELECT COUNT(*) FROM security_events WHERE event_type = 'publisher_refused'"
    assert world.service.db.conn.execute(events).fetchone()[0] == 0

    done = admin.post(ROUTE, json={"address": "gazeta.msk.ru", "note": LETTER})
    assert done.status_code == 200 and done.json()["dry_run"] is False
    [payload] = [json.loads(row[0]) for row in world.service.db.conn.execute(
        "SELECT payload_json FROM security_events WHERE event_type = 'publisher_refused'"
    )]
    assert payload["address"] == "gazeta.msk.ru" and payload["texts"] == 1
    note = world.service.db.conn.execute("SELECT note FROM policy_denylist WHERE register = 'manual'").fetchone()[0]
    assert note == LETTER
