"""The publisher's refusal (step DS-2.8): a site out of reach, its texts and candidates forgotten -- the promise of `/bot`.

`docs/discovery/07-topic-policy.md` §2.2 item 8, decision R-D7: the
administrator enters the site into the manual register of the policy
(`policy_denylist`, register `manual`) by a route of theirs, an event in the
security journal; the service drops at once what the search file kept of the
site -- texts, candidates, cached feeds, `robots.txt`, the addresses of its
log -- and only of it; every owner's catalogue lets the site go; level S
refuses it from then on; the job drops it once more at its next turn, for a
text a pass under way kept meanwhile. Every site here is invented; nothing
reaches a network.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import lock_state
from app.discovery import catalog as cat
from app.discovery import publishers
from app.discovery import store as store_module
from app.discovery.policy.index import load_index
from app.discovery.policy.source_level import admit_url
from app.discovery.store import PoolEntry, url_digest
from app.moderation_api import build_app
from app.service import AINewsService
from tests._topic_policy import add_moderator, discovery_service

NOW = datetime(2026, 10, 13, 6, 0, 0)
SITE = "refusing.example.test"
OTHER = "keeping.example.test"
TEXT = " ".join(f"Предложение {number} статьи издателя." for number in range(80))
LETTER = "Письмо издателя от 12.10.2026"


@pytest.fixture()
def service(settings: Settings) -> AINewsService:
    return discovery_service(settings)


def _store(service: AINewsService):
    store = service.discovery_store
    assert store is not None
    return store


def _keep(service: AINewsService, url: str, *, run: str = "run-1", owner: str = "acct-1") -> str:
    """What a run keeps of a page: its text, its candidate, its fetch in the log."""

    store = _store(service)
    digest = url_digest(url)
    store.put_text(digest, TEXT, fetched_at=NOW)
    store.put_candidates(run, owner, [PoolEntry(candidate_id=digest[:12], url=url, host=url.split("/")[2], channel="search")], now=NOW)
    store.log_fetch(kind="page", url_sha256=digest, url=url, outcome="fetched", account_id=owner, run_id=run, now=NOW)
    return digest


def _count(service: AINewsService, sql: str, *params: object) -> int:
    store = _store(service)
    with store.lock:
        return int(store.conn.execute(sql, params).fetchone()[0])


def test_the_site_enters_the_manual_register_and_level_s_refuses_it(service: AINewsService) -> None:
    # The address as a letter gives it: a domain is the whole site, `www.` and all.
    refusal = publishers.refuse_publisher(service, f"https://www.{SITE}/", actor="admin:test", note="  Письмо   издателя ")

    assert (refusal.address, refusal.kind, refusal.already) == (SITE, "domain", False)
    row = service.db.conn.execute("SELECT * FROM policy_denylist WHERE register = 'manual'").fetchone()
    assert (row["address"], row["kind"], row["status"], row["added_by"], row["note"]) == (SITE, "domain", "active", "admin:test", "Письмо издателя")
    index = load_index(service.db)
    for url in (f"https://{SITE}/news/1", f"http://m.{SITE}/", f"https://www.{SITE}/"):
        decision = admit_url(url, index)
        assert (decision.blocks, decision.refs) == (True, ("manual",)), url
    assert not admit_url(f"https://{OTHER}/news/1", index).blocks
    # Entered again: the same row, nothing changed.
    again = publishers.refuse_publisher(service, SITE, actor="admin:other", note=LETTER)
    assert again.already is True
    assert service.db.conn.execute("SELECT added_by FROM policy_denylist WHERE register = 'manual'").fetchone()[0] == "admin:test"


def test_the_search_file_forgets_the_site_and_only_it(service: AINewsService) -> None:
    store = _store(service)
    mine = _keep(service, f"https://{SITE}/news/1")
    sub = _keep(service, f"https://news.{SITE}/2026/10/12/story", run="run-2")
    theirs = _keep(service, f"https://{OTHER}/news/1")
    # A feed of another site that carried an entry of the refused one, with its full text kept.
    entry_url = f"https://{SITE}/feed-entry/9"
    entry_text = store.put_text(url_digest(entry_url), TEXT, fetched_at=NOW)
    aggregator = url_digest("https://aggregator.example.test/rss")
    store.put_feed(
        aggregator, etag=None, last_modified=None, title="Агрегатор",
        entries=[
            {"url": entry_url, "title": "Запись", "text": [entry_text.url_sha256, entry_text.fetched_on, entry_text.chars, entry_text.text_sha256]},
            {"url": f"https://{OTHER}/n/1", "title": "Другая"},
        ],
        body_sha256="0" * 64, http_status=200, polled_at=NOW,
    )
    kept_feed = url_digest(f"https://{OTHER}/rss")
    store.put_feed(kept_feed, etag=None, last_modified=None, title="Своя", entries=[{"url": f"https://{OTHER}/n/2"}],
                   body_sha256="1" * 64, http_status=200, polled_at=NOW)
    store.put_robots(f"https://{SITE}", http_status=200, body="User-agent: *\nAllow: /\n", fetched_at=NOW, expires_at=NOW + timedelta(days=1))
    store.put_robots(f"https://{OTHER}", http_status=200, body="User-agent: *\nAllow: /\n", fetched_at=NOW, expires_at=NOW + timedelta(days=1))

    refusal = publishers.refuse_publisher(service, SITE, actor="admin:test", note=LETTER)

    assert refusal.dropped == {"texts": 3, "candidates": 2, "feed_cache": 1, "robots_cache": 1, "fetch_log": 2}
    for digest in (mine, sub, entry_text.url_sha256):
        assert _count(service, "SELECT COUNT(*) FROM texts WHERE url_sha256 = ?", digest) == 0
    assert _count(service, "SELECT COUNT(*) FROM texts WHERE url_sha256 = ?", theirs) == 1
    assert _count(service, "SELECT COUNT(*) FROM candidates") == 1
    # The log keeps the hash of the site's fetches, as of a page level S refused (Q6), and the other's address.
    assert _count(service, "SELECT COUNT(*) FROM fetch_log WHERE url_sha256 IN (?, ?) AND url IS NULL", mine, sub) == 2
    assert _count(service, "SELECT COUNT(*) FROM fetch_log WHERE url_sha256 = ? AND url IS NOT NULL", theirs) == 1
    assert store.feed_cache(aggregator) is None and store.feed_cache(kept_feed) is not None
    assert store.robots_entry(f"https://{SITE}", NOW) is None and store.robots_entry(f"https://{OTHER}", NOW) is not None


def test_a_url_prefix_takes_a_section_alone(service: AINewsService) -> None:
    section = _keep(service, f"https://{OTHER}/blog/post-1")
    near = _keep(service, f"https://{OTHER}/blogroll/1", run="run-2")
    elsewhere = _keep(service, f"https://{OTHER}/news/1", run="run-3")

    refusal = publishers.refuse_publisher(service, f"{OTHER}/Blog/", actor="admin:test", note=LETTER)

    assert (refusal.address, refusal.kind) == (f"{OTHER}/blog", "url_prefix")
    assert [_count(service, "SELECT COUNT(*) FROM texts WHERE url_sha256 = ?", digest) for digest in (section, near, elsewhere)] == [0, 1, 1]
    index = load_index(service.db)
    assert admit_url(f"https://{OTHER}/blog/post-2", index).blocks
    assert not admit_url(f"https://{OTHER}/blogroll/2", index).blocks
    with pytest.raises(cat.CatalogError, match="catalog address must be"):
        publishers.refuse_publisher(service, "http://10.0.0.1/", actor="admin:test", note=LETTER)


def test_every_catalogue_lets_the_site_go(service: AINewsService) -> None:
    owners = [add_moderator(service, "editor.one"), add_moderator(service, "editor.two")]
    stamp = NOW.isoformat()
    for number, owner in enumerate(owners):
        for url, host, state in (
            (f"https://{SITE}/", SITE, "active"),
            (f"https://news.{SITE}/realty/", f"news.{SITE}", "probing"),
            (f"https://{OTHER}/", OTHER, "no_feed"),
        ):
            service.db.conn.execute(
                "INSERT INTO owner_sources(account_id, topic_slug, url, host, kind, state, origin, added_at, added_by, updated_at) "
                "VALUES(?, ?, ?, ?, 'catalog', ?, 'search', ?, 'test', ?)",
                (owner, f"topic{number}", url, host, state, stamp, stamp),
            )
    service.db.conn.commit()

    refusal = publishers.refuse_publisher(service, SITE, actor="admin:test", note=LETTER, now=NOW)

    assert refusal.sources == 4
    rows = service.db.conn.execute("SELECT host, state, error FROM owner_sources ORDER BY id").fetchall()
    assert [tuple(row) for row in rows] == [
        (SITE, "refused", "excluded_address"),
        (f"news.{SITE}", "refused", "excluded_address"),
        (OTHER, "no_feed", None),
    ] * 2


def test_a_refusal_reads_the_file_a_portion_at_a_time_and_never_matches_under_its_lock(
    service: AINewsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """G-S2, finding A-9: the refusal held the search file's lock over a scan of every candidate, every row of
    the log and every cached feed inflated -- the job's fetches and the owners' reads waited. The scan reads a
    portion at a time; matching and inflating run with the lock free, and only the deletes hold it."""

    store = _store(service)
    monkeypatch.setattr(store_module, "SCAN_ROWS", 2)
    monkeypatch.setattr(store_module, "SCAN_FEEDS", 1)
    mine = [_keep(service, f"https://{SITE}/news/{number}", run=f"run-{number}") for number in range(5)]
    theirs = [_keep(service, f"https://{OTHER}/news/{number}", run=f"other-{number}") for number in range(3)]
    for number in range(3):
        store.put_feed(
            url_digest(f"https://feeds{number}.example.test/rss"), etag=None, last_modified=None, title="Лента",
            entries=[{"url": f"https://{SITE if number == 1 else OTHER}/feed/{number}", "title": "Запись"}],
            body_sha256=str(number) * 64, http_status=200, polled_at=NOW,
        )
    held: list[int] = []
    _value, _kind, site = publishers.site_matcher(SITE)
    inflate = store_module._inflate_json

    def watched_match(url: str) -> bool:
        held.append(getattr(lock_state, "store_holds", 0))
        return site(url)

    def watched_inflate(body: bytes):
        held.append(getattr(lock_state, "store_holds", 0))
        return inflate(body)

    monkeypatch.setattr(store_module, "_inflate_json", watched_inflate)

    # Asked first as a dry run: the counts, and nothing changes.
    preview = store.drop_site(watched_match, dry_run=True)
    assert preview == {"texts": 5, "candidates": 5, "feed_cache": 1, "robots_cache": 0, "fetch_log": 5}
    assert _count(service, "SELECT COUNT(*) FROM candidates") == 8

    dropped = store.drop_site(watched_match)

    assert dropped == {"texts": 5, "candidates": 5, "feed_cache": 1, "robots_cache": 0, "fetch_log": 5}
    assert held and set(held) == {0}
    assert all(_count(service, "SELECT COUNT(*) FROM texts WHERE url_sha256 = ?", digest) == 0 for digest in mine)
    assert all(_count(service, "SELECT COUNT(*) FROM texts WHERE url_sha256 = ?", digest) == 1 for digest in theirs)
    assert _count(service, "SELECT COUNT(*) FROM candidates") == 3 and _count(service, "SELECT COUNT(*) FROM feed_cache") == 2


def test_the_job_drops_the_site_again_at_its_next_turn(service: AINewsService) -> None:
    publishers.refuse_publisher(service, SITE, actor="admin:test", note=LETTER)
    # A pass that started before the refusal, with yesterday's index, kept a text meanwhile.
    late = _keep(service, f"https://{SITE}/late/1", run="run-9")

    service.discovery_job.run_catalog(service.discovery_job.monotonic() + 30)

    assert _count(service, "SELECT COUNT(*) FROM texts WHERE url_sha256 = ?", late) == 0
    assert _count(service, "SELECT COUNT(*) FROM candidates WHERE url_sha256 = ?", late) == 0
    # Once: the next turn has nothing to drop.
    again = _keep(service, f"https://{SITE}/later/2", run="run-10")
    service.discovery_job.run_catalog(service.discovery_job.monotonic() + 30)
    assert _count(service, "SELECT COUNT(*) FROM texts WHERE url_sha256 = ?", again) == 1


# --- the route --------------------------------------------------------------------------------------

PASSWORD = "publisher-refusal-pass-01"
ROUTE = "/api/admin/discovery/publisher-refusals"


@pytest.fixture()
def clients(settings: Settings, sign_in) -> SimpleNamespace:
    from app.auth_accounts import ROLE_MODERATOR, new_account_id
    from app.auth_passwords import hash_password

    service = discovery_service(settings, discovery_enabled=False)
    service.db.insert_account(
        account_id=new_account_id(), login="editor.one", role=ROLE_MODERATOR, password_hash=hash_password(PASSWORD),
        email="editor.one@ainewsdesk.ru",
    )
    app = build_app(settings=service.settings, service=service)
    admin = TestClient(app)
    sign_in(admin, service.settings.moderator_login, service.settings.moderator_password)
    moderator = TestClient(app)
    sign_in(moderator, "editor.one", PASSWORD)
    return SimpleNamespace(service=service, admin=admin, moderator=moderator, anonymous=TestClient(app),
                           token={"X-Moderator-Token": service.settings.moderator_token})


def test_the_route_is_the_administrators_and_works_with_search_switched_off(clients: SimpleNamespace) -> None:
    """A publisher's refusal is the policy's: it holds before v2 is switched on, as the registers do."""

    assert clients.anonymous.post(ROUTE, json={"address": SITE, "note": LETTER}).status_code == 401
    assert clients.moderator.post(ROUTE, json={"address": SITE, "note": LETTER}).status_code == 403
    assert clients.anonymous.post(ROUTE, json={"address": SITE, "note": LETTER}, headers=clients.token).status_code in (401, 403)
    invalid = clients.admin.post(ROUTE, json={"address": "not a site", "note": LETTER})
    assert (invalid.status_code, invalid.json()["code"]) == (422, "catalog_address_invalid")
    assert clients.service.db.conn.execute("SELECT COUNT(*) FROM policy_denylist").fetchone()[0] == 0

    response = clients.admin.post(ROUTE, json={"address": f"https://{SITE}/", "note": "Письмо от 12.10"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["address"], body["kind"], body["already"], body["sources_refused"]) == (SITE, "domain", False, 0)
    events = clients.service.db.conn.execute(
        "SELECT account_id, payload_json FROM security_events WHERE event_type = 'publisher_refused'"
    ).fetchall()
    assert len(events) == 1
    assert json.loads(events[0]["payload_json"]) == {
        "address": SITE, "kind": "domain", "already": False, "texts": 0, "candidates": 0, "sources": 0,
    }
