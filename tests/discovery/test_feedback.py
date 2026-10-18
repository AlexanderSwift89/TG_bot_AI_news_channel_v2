"""The sources of a draft of the search on the desk (step DS-4.2): what each one is, the owner's marks, what they change.

`docs/discovery/stage2/plan.md` §2.3, §2.5 (I-D1, I-D7), §3 step 4.2; decision
R-D24; FB-01 ... FB-09 of `02-product.md`; `12-topic-intake-ux.md` U2 (г);
change `discovery-feedback-v1`; `app/discovery/feedback.py`. What the step is
held to:

- a draft the pool of a run wrote carries `discovery` -- the site, how old,
  the language, how many more on the same story, «почему» by the ranking's
  codes and the brief's own words, the catalogue's word, the mark in force --
  and nothing of a source's text; `source_links` keeps its shape; a draft of
  v1, and a draft of a pool once its owner is out of `live`, carry `None`;
- a mark is its owner's: kept with who and when, one in force on an address
  of an issue, «Отменить» a moment on the row; another owner's draft, or a
  mark of another issue, does not exist for the asker (404);
- «Исключить сайт…» is the catalogue's exclusion, «Добавить в каталог» its
  «Добавить свой»: the next run of the owner drops an excluded site, another
  owner's does not;
- R-D24: six addresses of a site marked «не по теме» or «ненадёжный источник»
  lower the site's trust in the owner's ranking -- five do not, another
  reason does not, another owner's marks never do;
- «Перегенерировать без отмеченных» writes from the same pool with the marked
  sources left out and their places refilled from the reserve, no search, no
  new run, nothing paid to the search; refused with nothing marked or no pool.

Nothing reaches a network (`tests/conftest.py`); every site and name is invented.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.config import Settings
from app.discovery import catalog as cat
from app.discovery import desk as dk
from app.discovery import feedback as fb
from app.discovery import modes
from app.discovery import ranking as rk
from app.discovery import runs as rn
from app.discovery.journal import CHANNEL_SEARCH
from app.discovery.store import PoolEntry, url_digest
from app.moderation_api import build_app
from app.service import AINewsService
from tests.discovery.test_live_actions import _paid_v2, _spy_search
from tests.discovery.test_planner import in_force
from tests.discovery.test_tick_seam import DAY, FETCHED, PLAN, _admin_day_done, _article, _at, _drafts, _pool, _service

PASSWORD = "feedback-desk-pass-01"
SLUG = "housing"
XSS = '<img src=x onerror="globalThis.pwned = 1">'


# --- the world: two moderators in `live`, each with a pool of the day --------------------------------


def _entry(
    service: AINewsService,
    owner: str,
    number: int,
    *,
    place: str = "issue",
    slot: int | None = None,
    why: dict[str, Any] | None = None,
    language: str = "ru",
    host: str | None = None,
    title: str | None = None,
) -> PoolEntry:
    """A candidate of a run as the ranking leaves it: its place in the pool, its slot, its «почему», its text kept."""

    store = service.discovery_store
    assert store is not None
    site = host or f"site-{number}.example.test"
    url = f"https://{site}/news/{owner[-4:]}-{number}"
    text = _article(number)
    ref = store.put_text(url_digest(url), text, fetched_at=FETCHED)
    features: dict[str, Any] = {"text": [ref.url_sha256, ref.fetched_on, ref.chars, ref.text_sha256], "pool": place}
    if slot is not None:
        features["slot"] = slot
    if why is not None:
        features["why"] = why
    return PoolEntry(
        candidate_id=rn.candidate_id(url),
        url=url,
        host=site,
        channel=CHANNEL_SEARCH,
        title=title or f"Застройщик номер {number} сдал дом в срок",
        lead=None,
        language=language,
        published_at="2026-08-03T02:00:00",
        story_id=f"story-{number}",
        rank=number,
        text_status="text",
        features=features,
    )


def _pool_entries(service: AINewsService, owner: str) -> list[PoolEntry]:
    """An issue of four -- the lead first -- and a reserve of two under it, one Russian and one English."""

    return [
        _entry(service, owner, 1, slot=1, why={"grade": "main", "aspects": [1], "tier": "first_hand", "story_size": 4, "date": "known"}),
        _entry(service, owner, 2, slot=2, why={"grade": "on_topic", "aspects": [], "tier": "unknown", "story_size": 1, "date": "known"}, title=XSS),
        _entry(service, owner, 3, slot=3, why={"grade": "on_topic", "aspects": [3], "tier": "general", "story_size": 2, "window_extended": True}),
        _entry(service, owner, 4, slot=4),
        _entry(service, owner, 5, place="reserve", language="en"),
        _entry(service, owner, 6, place="reserve"),
    ]


@dataclass
class Desk:
    service: AINewsService
    one_id: str
    two_id: str
    one: TestClient
    two: TestClient
    admin: TestClient
    runs: dict[str, str]

    def draft_of(self, owner: str) -> dict[str, Any]:
        drafts = _drafts(self.service, owner)
        assert drafts, owner
        return drafts[-1]

    def view(self, client: TestClient, owner: str | None = None) -> dict[str, Any]:
        params = {"date": DAY, **({"owner": owner} if owner else {})}
        answer = client.get("/api/moderation/pending", params=params)
        assert answer.status_code == 200, answer.text
        [item] = [item for item in answer.json()["items"] if item["state"] == "awaiting_moderation"]
        return item


def _account(service: AINewsService, login: str) -> str:
    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id, login=login, role=ROLE_MODERATOR, password_hash=hash_password(PASSWORD),
        email=f"{login}@ainewsdesk.ru",
    )
    editorial = service.editorial_for(account_id)
    editorial.update_topic_plan(PLAN, actor="test")
    editorial.update_daily_schedule(True, actor="test")
    modes.store_mode(service, account_id, modes.MODE_LIVE, by="test")
    # The brief the run searched by: its aspects are the words of «почему», its topic the catalogue's.
    in_force(service, account_id)
    return account_id


@pytest.fixture()
def desk(settings: Settings, sign_in) -> Desk:
    service = _service(settings, discovery_live_enabled=True)
    _admin_day_done(service)
    one, two = _account(service, "editor.one"), _account(service, "editor.two")
    runs = {owner: _pool(service, owner, SLUG, _pool_entries(service, owner)) for owner in (one, two)}
    for _pass in range(3):
        if all(_drafts(service, owner) for owner in (one, two)):
            break
        service.run_scheduler_tick(now=_at(6, 30))
    app = build_app(settings=service.settings, service=service)

    def client(login: str, password: str = PASSWORD) -> TestClient:
        made = TestClient(app, raise_server_exceptions=False)
        sign_in(made, login, password)
        return made

    return Desk(
        service=service, one_id=one, two_id=two, one=client("editor.one"), two=client("editor.two"),
        admin=client(service.settings.moderator_login, service.settings.moderator_password), runs=runs,
    )


def _rows(service: AINewsService, **where: str) -> list[dict[str, Any]]:
    clause = " AND ".join(f"{name} = ?" for name in where) or "1 = 1"
    rows = service.db.conn.execute(f"SELECT * FROM discovery_feedback WHERE {clause} ORDER BY id", tuple(where.values())).fetchall()
    return [dict(row) for row in rows]


def _url(desk: Desk, owner: str, number: int) -> str:
    return next(url for url in desk.draft_of(owner)["urls"] if url.endswith(f"-{number}"))


def _source(view: dict[str, Any], url: str) -> dict[str, Any]:
    return next(source for source in view["discovery"]["sources"] if source["url"] == url)


# --- the field `discovery` ---------------------------------------------------------------------------


def test_a_draft_of_a_pool_says_what_each_source_is_and_nothing_of_its_text(desk: Desk) -> None:
    item = desk.view(desk.one)
    discovery = item["discovery"]

    assert discovery["run_id"] == desk.runs[desk.one_id] and discovery["topic"] == SLUG and discovery["pool"] is True
    assert [source["url"] for source in discovery["sources"]] == [link["url"] for link in item["source_links"]]
    # `source_links` keeps the shape every reader of a draft knows.
    assert all(set(link) <= {"title", "url", "language", "title_en"} for link in item["source_links"])
    first = _source(item, _url(desk, desk.one_id, 1))
    assert (first["host"], first["language"], first["story_more"], first["catalog"], first["site_excluded"], first["mark"]) == (
        "site-1.example.test", "ru", 3, fb.CATALOG_OUT, False, None,
    )
    assert isinstance(first["age_hours"], int) and first["age_hours"] >= 0
    # «Почему»: the grade, the brief's own aspect, at most two signals -- codes, no number of the formula.
    assert first["why"] == {"grade": "main", "aspect": {"ru": "новостройки", "en": "new buildings"}, "signals": ["first_hand", "fresh"], "window_extended": False}
    third = _source(item, _url(desk, desk.one_id, 3))
    assert third["why"]["aspect"]["ru"] == "цены на жильё" and third["why"]["window_extended"] is True
    assert _source(item, _url(desk, desk.one_id, 4))["why"] == {"grade": None, "aspect": None, "signals": ["fresh"], "window_extended": False}
    assert discovery["marked"] == 0 and discovery["can_regenerate_without"] is False
    # I-D7: no title, no lead, no text of a source in the field -- the markup of one included.
    text = json.dumps(discovery, ensure_ascii=False)
    assert "Застройщик" not in text and "onerror" not in text and "Маркер" not in text


def test_a_draft_of_v1_and_a_draft_of_a_pool_out_of_live_carry_no_field(desk: Desk, sample_raw_items) -> None:
    v1 = desk.service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-08-04", owner_account_id=desk.one_id)
    listed = desk.one.get("/api/moderation/pending", params={"date": "2026-08-04"}).json()["items"]
    assert [item["discovery"] for item in listed if item["draft_id"] == v1.draft_id] == [None]

    modes.store_mode(desk.service, desk.one_id, modes.MODE_SHADOW, by="test")
    assert desk.view(desk.one)["discovery"] is None
    refused = desk.one.post(
        f"/api/moderation/discovery/drafts/{desk.draft_of(desk.one_id)['draft_id']}/marks",
        json={"url": _url(desk, desk.one_id, 2), "reason": "off_topic"},
    )
    assert (refused.status_code, refused.json()["code"]) == (409, "discovery_not_live")
    modes.store_mode(desk.service, desk.one_id, modes.MODE_LIVE, by="test")
    on_v1 = desk.one.post(f"/api/moderation/discovery/drafts/{v1.draft_id}/marks", json={"url": sample_raw_items[0].url, "reason": "off_topic"})
    assert (on_v1.status_code, on_v1.json()["code"]) == (409, "discovery_not_pool_draft")
    assert _rows(desk.service) == []


# --- the marks -----------------------------------------------------------------------------------------


def test_a_mark_is_kept_with_who_and_when_and_one_stays_in_force(desk: Desk) -> None:
    draft_id = desk.draft_of(desk.one_id)["draft_id"]
    url = _url(desk, desk.one_id, 2)

    marked = desk.one.post(f"/api/moderation/discovery/drafts/{draft_id}/marks", json={"url": url, "reason": "advertising"})
    again = desk.one.post(f"/api/moderation/discovery/drafts/{draft_id}/marks", json={"url": url, "reason": "outdated"})

    assert marked.status_code == 200 and again.status_code == 200, (marked.text, again.text)
    [row] = _rows(desk.service)
    run = desk.service.runs.run(desk.runs[desk.one_id])
    assert run is not None
    assert (row["account_id"], row["draft_id"], row["run_id"], row["post_date"], row["topic_slug"], row["brief_version"]) == (
        desk.one_id, draft_id, run.run_id, DAY, SLUG, run.brief_version,
    )
    assert (row["source_url"], row["source_host"], row["story_id"], row["kind"], row["reason"], row["note"]) == (
        url, "site-2.example.test", "story-2", fb.KIND_OFF_TOPIC, "advertising", None,
    )
    assert row["created_by"] == "moderator:editor.one" and row["created_at"] and row["withdrawn_at"] is None
    source = _source(again.json(), url)
    assert source["mark"]["reason"] == "advertising"
    assert again.json()["discovery"]["marked"] == 1 and again.json()["discovery"]["can_regenerate_without"] is True

    withdrawn = desk.one.delete(f"/api/moderation/discovery/drafts/{draft_id}/marks/{row['id']}")
    assert withdrawn.status_code == 200, withdrawn.text
    assert _source(withdrawn.json(), url)["mark"] is None
    [kept] = _rows(desk.service)
    assert kept["withdrawn_by"] == "moderator:editor.one" and kept["withdrawn_at"]
    # A mark withdrawn leaves room for a new one; the old row stays.
    note = "Это реклама застройщика"
    remarked = desk.one.post(f"/api/moderation/discovery/drafts/{draft_id}/marks", json={"url": url, "reason": "other", "note": note})
    assert _source(remarked.json(), url)["mark"]["note"] == note
    assert [row["reason"] for row in _rows(desk.service)] == ["advertising", "other"]


def test_the_owners_words_go_with_another_reason_alone(desk: Desk) -> None:
    draft_id = desk.draft_of(desk.one_id)["draft_id"]
    url = _url(desk, desk.one_id, 2)

    for body in (
        {"url": url, "reason": "off_topic", "note": "не та тема"},
        {"url": url, "reason": "other", "note": "я" * 201},
        {"url": url, "reason": "boring"},
    ):
        refused = desk.one.post(f"/api/moderation/discovery/drafts/{draft_id}/marks", json=body)
        assert refused.status_code == 422, body
    assert _rows(desk.service) == []


def test_another_owners_draft_and_marks_do_not_exist_for_the_asker(desk: Desk) -> None:
    """I-D1, FB-06: owner B reaches nothing of owner A's draft -- 404, never 403 -- and A's own mark of another issue is none."""

    draft_id = desk.draft_of(desk.one_id)["draft_id"]
    url = _url(desk, desk.one_id, 2)
    mine = desk.one.post(f"/api/moderation/discovery/drafts/{draft_id}/marks", json={"url": url, "reason": "off_topic"})
    [mark] = _rows(desk.service)
    assert mine.status_code == 200

    for method, path, body in (
        ("post", f"/api/moderation/discovery/drafts/{draft_id}/marks", {"url": url, "reason": "off_topic"}),
        ("delete", f"/api/moderation/discovery/drafts/{draft_id}/marks/{mark['id']}", None),
        ("post", f"/api/moderation/discovery/drafts/{draft_id}/excluded", {"url": url, "scope": "topic"}),
        ("post", f"/api/moderation/discovery/drafts/{draft_id}/catalog", {"url": url}),
        ("post", f"/api/moderation/discovery/drafts/{draft_id}/regenerate", {}),
    ):
        refused = getattr(desk.two, method)(path, **({"json": body} if body is not None else {}))
        assert (refused.status_code, refused.json()["code"]) == (404, "not_found"), path
        named = getattr(desk.two, method)(path + f"?owner={desk.one_id}", **({"json": body} if body is not None else {}))
        assert named.status_code == 404, path
    # B's own draft cannot reach A's mark either, nor an address of somebody else's draft.
    theirs = desk.draft_of(desk.two_id)["draft_id"]
    assert desk.two.delete(f"/api/moderation/discovery/drafts/{theirs}/marks/{mark['id']}").status_code == 404
    stranger = desk.two.post(f"/api/moderation/discovery/drafts/{theirs}/marks", json={"url": url, "reason": "off_topic"})
    assert (stranger.status_code, stranger.json()["code"]) == (404, "not_found")
    # A mark B never saw stays as it was, and B's view knows nothing of it.
    assert _rows(desk.service)[0]["withdrawn_at"] is None and len(_rows(desk.service)) == 1
    assert all(source["mark"] is None for source in desk.view(desk.two)["discovery"]["sources"])
    # The administrator reaches A's draft through `?owner=`; the mark is A's, the hand the administrator's.
    admin = desk.admin.post(
        f"/api/moderation/discovery/drafts/{draft_id}/marks?owner={desk.one_id}",
        json={"url": _url(desk, desk.one_id, 3), "reason": "duplicate"},
    )
    assert admin.status_code == 200, admin.text
    assert [(row["account_id"], row["created_by"].split(":")[0]) for row in _rows(desk.service)][-1] == (desk.one_id, "admin")


# --- the catalogue's actions ----------------------------------------------------------------------------


def test_excluding_a_site_from_a_source_is_the_catalogues_exclusion_for_its_owner_alone(desk: Desk) -> None:
    draft_id = desk.draft_of(desk.one_id)["draft_id"]
    url = _url(desk, desk.one_id, 3)

    excluded = desk.one.post(f"/api/moderation/discovery/drafts/{draft_id}/excluded", json={"url": url, "scope": "topic"})

    assert excluded.status_code == 200, excluded.text
    assert excluded.json()["site"] == "site-3.example.test"
    assert _source(excluded.json(), url)["site_excluded"] is True and excluded.json()["discovery"]["marked"] == 1
    catalog = desk.service.source_catalog
    assert catalog.excluded_hosts(desk.one_id, SLUG) == frozenset({"site-3.example.test"})
    assert catalog.excluded_hosts(desk.two_id, SLUG) == frozenset()
    [row] = _rows(desk.service)
    assert (row["kind"], row["scope"], row["reason"], row["source_url"]) == (fb.KIND_EXCLUDE_SITE, "topic", None, url)
    events = desk.service.db.conn.execute(
        "SELECT payload_json FROM security_events WHERE event_type = 'catalog_site_excluded'"
    ).fetchall()
    assert len(events) == 1 and draft_id in events[0]["payload_json"]
    # R-D24, the explicit rule at once: the owner's next run takes nothing of the site, another owner's does.
    one_run = desk.service.runs.run(desk.runs[desk.one_id])
    two_run = desk.service.runs.run(desk.runs[desk.two_id])
    assert one_run is not None and two_run is not None
    assert desk.service.runs._admits(one_run)("site-3.example.test") is False
    assert desk.service.runs._admits(two_run)("site-3.example.test") is True


def test_a_site_outside_the_catalogue_is_added_as_add_your_own_takes_it(desk: Desk) -> None:
    draft_id = desk.draft_of(desk.one_id)["draft_id"]
    url = _url(desk, desk.one_id, 4)

    added = desk.one.post(f"/api/moderation/discovery/drafts/{draft_id}/catalog", json={"url": url})
    again = desk.one.post(f"/api/moderation/discovery/drafts/{draft_id}/catalog", json={"url": url})

    assert (added.status_code, added.json()["added"], again.json()["added"]) == (200, True, False), added.text
    assert _source(added.json(), url)["catalog"] == fb.CATALOG_IN
    [source] = desk.service.source_catalog.rows(desk.one_id, (SLUG,), kind=cat.KIND_CATALOG)
    assert (source.url, source.origin, source.state) == ("https://site-4.example.test/", cat.ORIGIN_OWNER, cat.STATE_CANDIDATE)
    assert desk.service.source_catalog.rows(desk.two_id, (SLUG,), kind=cat.KIND_CATALOG) == []
    assert [(row["kind"], row["source_host"]) for row in _rows(desk.service)] == [(fb.KIND_CATALOG_ADD, "site-4.example.test")]


# --- R-D24: the trust of a site ---------------------------------------------------------------------------


def _marks(
    service: AINewsService, owner: str, host: str, count: int, *, reason: str = "off_topic", start: int = 0, day: str | None = None
) -> None:
    """Marks of `count` addresses of a site, each of an issue of its own unless `day` names one."""

    with service.db.lock:
        for number in range(start, start + count):
            service.db.conn.execute(
                "INSERT INTO discovery_feedback(account_id, draft_id, run_id, post_date, topic_slug, brief_version, source_url, "
                "source_host, kind, reason, created_by, created_at) VALUES(?, 'draft-x', 'run-x', ?, ?, 1, ?, ?, 'off_topic', ?, "
                "'moderator:test', '2026-08-03T07:00:00')",
                (owner, day or f"2026-07-{number % 28 + 1:02d}", SLUG, f"https://{host}/item/{number}", host, reason),
            )
        service.db.conn.commit()


def test_six_addresses_marked_lower_the_trust_of_a_site_for_its_owner_alone(desk: Desk) -> None:
    service = desk.service
    host = "noisy.example.test"
    scoring = service.runs.scoring

    def trust(owner: str) -> float:
        run = service.runs.run(desk.runs[owner])
        basis = service.briefs.version(owner, SLUG, 1)
        assert run is not None and basis is not None
        return scoring._authority(run, basis)(host)

    _marks(service, desk.one_id, host, 5)
    # Another reason, a withdrawn mark, and the same address twice do not count.
    _marks(service, desk.one_id, host, 3, reason="outdated", start=100)
    _marks(service, desk.one_id, host, 1, start=200)
    service.db.conn.execute("UPDATE discovery_feedback SET withdrawn_at = 'x', withdrawn_by = 'y' WHERE source_url LIKE '%/item/200'")
    service.db.conn.commit()
    _marks(service, desk.one_id, host, 1, start=4, day="2026-08-01")
    assert trust(desk.one_id) == rk.PRIOR_UNKNOWN

    _marks(service, desk.one_id, host, 1, reason="unreliable", start=5)
    assert trust(desk.one_id) == pytest.approx(fb.trusted(rk.PRIOR_UNKNOWN, 6)) == pytest.approx(5 / 16)
    assert trust(desk.two_id) == rk.PRIOR_UNKNOWN
    # A first-hand site loses the lead's tier from six on (`05` §3.3).
    assert fb.trusted(rk.PRIOR_FIRST_HAND, 5) == rk.PRIOR_FIRST_HAND
    assert fb.trusted(rk.PRIOR_FIRST_HAND, 6) < rk.LEAD_AUTHORITY


def test_the_view_says_when_a_site_is_lower_in_the_selection(desk: Desk) -> None:
    _marks(desk.service, desk.one_id, "site-1.example.test", 6)

    first = _source(desk.view(desk.one), _url(desk, desk.one_id, 1))
    other = _source(desk.view(desk.one), _url(desk, desk.one_id, 2))

    assert (first["site_marks"], other["site_marks"]) == (6, 0)


# --- «Перегенерировать без отмеченных» --------------------------------------------------------------------


def test_regenerating_without_the_marked_leaves_them_out_from_the_same_pool_with_no_search(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = desk.service
    draft = desk.draft_of(desk.one_id)
    second, third = _url(desk, desk.one_id, 2), _url(desk, desk.one_id, 3)
    assert desk.one.post(f"/api/moderation/discovery/drafts/{draft['draft_id']}/marks", json={"url": second, "reason": "off_topic"}).status_code == 200
    assert desk.one.post(f"/api/moderation/discovery/drafts/{draft['draft_id']}/excluded", json={"url": third, "scope": "topic"}).status_code == 200
    asked = _spy_search(service, monkeypatch)
    runs = service.db.conn.execute("SELECT COUNT(*) FROM discovery_runs").fetchone()[0]

    answer = desk.one.post(f"/api/moderation/discovery/drafts/{draft['draft_id']}/regenerate", json={})

    assert answer.status_code == 200, answer.text
    new_id = answer.json()["effective_draft_id"]
    new = next(found for found in _drafts(service, desk.one_id) if found["draft_id"] == new_id)
    # The marked and the excluded leave; the Russian reserve takes the first place, the English the second.
    assert new["urls"] == [_url(desk, desk.one_id, n) for n in (1, 4)] + [
        url for url in (f"https://site-6.example.test/news/{desk.one_id[-4:]}-6", f"https://site-5.example.test/news/{desk.one_id[-4:]}-5")
    ]
    assert new["metadata"][dk.META_RUN] == draft["metadata"][dk.META_RUN]
    assert (new["metadata"][dk.META_WITHOUT], new["metadata"]["regenerated_from"]) == ("2", draft["draft_id"])
    # COST-02: no search, no new run, nothing paid to the search.
    assert asked == [] and _paid_v2(service) == []
    assert service.db.conn.execute("SELECT COUNT(*) FROM discovery_runs").fetchone()[0] == runs
    assert service.db.conn.execute("SELECT state FROM post_drafts WHERE draft_id = ?", (draft["draft_id"],)).fetchone()[0] == "superseded"
    # The mark is the issue's: the new version shows it nowhere, since the source is gone, and the count follows.
    view = desk.view(desk.one)
    assert view["draft_id"] == new_id and view["discovery"]["marked"] == 0


def test_regenerating_without_needs_a_mark_and_the_pool(desk: Desk) -> None:
    service = desk.service
    draft_id = desk.draft_of(desk.one_id)["draft_id"]

    nothing = desk.one.post(f"/api/moderation/discovery/drafts/{draft_id}/regenerate", json={})
    assert (nothing.status_code, nothing.json()["code"]) == (409, "discovery_nothing_marked")

    desk.one.post(f"/api/moderation/discovery/drafts/{draft_id}/marks", json={"url": _url(desk, desk.one_id, 2), "reason": "off_topic"})
    store = service.discovery_store
    assert store is not None
    store.drop_candidates(desk.runs[desk.one_id], [entry.candidate_id for entry in store.candidates(desk.runs[desk.one_id], desk.one_id)])
    gone = desk.one.post(f"/api/moderation/discovery/drafts/{draft_id}/regenerate", json={})
    assert (gone.status_code, gone.json()["code"]) == (409, "discovery_pool_gone")
    # The pool gone, the view keeps the addresses, the sites and the marks.
    view = desk.view(desk.one)["discovery"]
    assert view["pool"] is False and view["can_regenerate_without"] is False
    assert [source["why"] for source in view["sources"]] == [None] * len(view["sources"])
    assert sum(1 for source in view["sources"] if source["mark"]) == 1


def test_a_search_file_that_cannot_be_read_leaves_the_desk_listing_every_draft(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """A damaged search file reads as a pool gone: the desk still lists the drafts, and nothing is regenerated."""

    import sqlite3

    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise sqlite3.DatabaseError("database disk image is malformed")

    monkeypatch.setattr(fb, "read_pool", broken)
    draft_id = desk.draft_of(desk.one_id)["draft_id"]
    desk.one.post(f"/api/moderation/discovery/drafts/{draft_id}/marks", json={"url": _url(desk, desk.one_id, 2), "reason": "off_topic"})

    view = desk.view(desk.one)["discovery"]
    refused = desk.one.post(f"/api/moderation/discovery/drafts/{draft_id}/regenerate", json={})

    assert view["pool"] is False and sum(1 for source in view["sources"] if source["mark"]) == 1
    assert (refused.status_code, refused.json()["code"]) == (409, "discovery_pool_gone")


# --- the issue without the marked ---------------------------------------------------------------------------


def _placed(number: int, *, place: str = "issue", host: str | None = None, language: str = "ru") -> PoolEntry:
    url = f"https://{host or f'site-{number}.example.test'}/n/{number}"
    features: dict[str, Any] = {"pool": place}
    if place == "issue":
        features["slot"] = number
    return PoolEntry(
        candidate_id=f"c{number}", url=url, host=host or f"site-{number}.example.test", channel=CHANNEL_SEARCH,
        title=f"Новость {number}", language=language, rank=number, features=features,
    )


def test_the_issue_without_keeps_the_sites_cap_and_the_language_of_a_lost_place() -> None:
    entries = [
        _placed(1, host="busy.example.test"),
        _placed(2, host="busy.example.test"),
        _placed(3),
        _placed(4, place="reserve", host="busy.example.test"),
        _placed(5, place="reserve", language="en"),
        _placed(6, place="reserve"),
        _placed(7, place="member"),
    ]

    # A Russian place lost: the first Russian of the reserve -- the busy site's, under its cap of three.
    assert [entry.candidate_id for entry in dk.issue_without(entries, 10, {entries[2].url}, domain_cap=3)] == ["c1", "c2", "c4"]
    # Its cap of two reached, the busy site waits; the English reserve before the Russian one does not take a Russian place.
    assert [entry.candidate_id for entry in dk.issue_without(entries, 10, {entries[2].url}, domain_cap=2)] == ["c1", "c2", "c6"]
    lost = {entries[0].url, entries[2].url}
    assert [entry.candidate_id for entry in dk.issue_without(entries, 10, lost, domain_cap=2)] == ["c2", "c4", "c6"]
    # No reserve left: a shorter issue, never a member of a story or anything outside the pool.
    everything = {entry.url for entry in entries[:6]} - {entries[1].url}
    assert [entry.candidate_id for entry in dk.issue_without(entries, 10, everything, domain_cap=3)] == ["c2"]


# --- on the wire ---------------------------------------------------------------------------------------

DISCOVERY = {"attempt", "can_regenerate_without", "marked", "pool", "post_date", "run_id", "sources", "topic", "window_hours"}
SOURCE = {"age_hours", "catalog", "host", "language", "mark", "site_excluded", "site_marks", "story_more", "url", "why"}


def test_the_field_keeps_the_recorded_shape(desk: Desk) -> None:
    """The console reads these keys by name, as `tests/test_api_shapes.py` pins a draft's: a key added is a decision."""

    discovery = desk.view(desk.one)["discovery"]

    assert set(discovery) == DISCOVERY
    assert all(set(source) == SOURCE for source in discovery["sources"])
    assert set(discovery["sources"][0]["why"]) == {"grade", "aspect", "signals", "window_extended"}


def test_the_routes_answer_disabled_while_v2_is_off(settings: Settings, sign_in) -> None:
    from app.content_generation import ContentGenerator
    from app.db import Database

    service = AINewsService(settings=settings, db=Database(settings.sqlite_path), generator=ContentGenerator(settings=settings))
    client = TestClient(build_app(settings=settings, service=service), raise_server_exceptions=False)
    sign_in(client, settings.moderator_login, settings.moderator_password)

    for method, path, body in (
        ("post", "/api/moderation/discovery/drafts/d-1/marks", {"url": "https://a.example.test/", "reason": "off_topic"}),
        ("delete", "/api/moderation/discovery/drafts/d-1/marks/1", None),
        ("post", "/api/moderation/discovery/drafts/d-1/excluded", {"url": "https://a.example.test/"}),
        ("post", "/api/moderation/discovery/drafts/d-1/catalog", {"url": "https://a.example.test/"}),
        ("post", "/api/moderation/discovery/drafts/d-1/regenerate", {}),
    ):
        answer = getattr(client, method)(path, **({"json": body} if body is not None else {}))
        assert (answer.status_code, answer.json()["code"]) == (409, "discovery_disabled"), path
