"""Whose material each route touches, and that nobody reaches anybody else's.

Two halves, and the first is what makes the second trustworthy.

The **inventory** classifies every registered route into one of five kinds and
fails on a route that is in none of them. Isolation cannot be tested route by
route as they are remembered: the service has 143 of them, and the one that is
forgotten is the one that leaks. Adding a route means naming its kind here, in
the same commit -- the same bargain `tests/test_auth_matrix.py` strikes for gates.

The **matrix** then walks the owner-scoped kind with two moderators and an
administrator and asserts the answers of the owner model: a moderator sees only
their own, a foreign identifier is `404` rather than `403`, the administrator
sees everyone's through `?owner=`, and the site actions belong to the
administrator alone. A case still waiting for its code is marked
`xfail(strict=True)`, so it fails the suite the day it starts passing by
accident and is unmarked by the commit that earns it.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.calendar_logic import digest_window_dates
from app.moderation_api import build_app
from app.service import AINewsService
from tests.test_auth_matrix import _gate_map

MODERATOR_PASSWORD = "isolation-moderator-pass"

# --- The five kinds ----------------------------------------------------------
#
# PUBLIC        no gate: the reader's site, the feeds, the assets, signing in.
# ACCOUNT       the asker's own account: sessions, password, 2FA, their journal.
# PLATFORM      the administrator's service-wide duties: accounts, roles, rates.
# GLOBAL        one answer for the whole service, owned by nobody: the ops token's
#               routes, the legacy console endpoints, the provider catalogue.
# OWNED         reads or changes material, settings, surfaces or spend that
#               belong to an owner. Every one of these needs `?owner=` resolution
#               and a 404 for a foreign identifier.
PUBLIC, ACCOUNT, PLATFORM, GLOBAL, OWNED = "public", "account", "platform", "global", "owned"

PUBLIC_PREFIXES = (
    "/api/public/",
    "/api/images/",
    "/api/auth/",
    "/feeds/",
    "/news/",
    "/digest/",
    # A channel's showcase in the path form of its address (`channel-showcase-v1`).
    "/c/",
)
PUBLIC_PATHS = frozenset(
    {
        "/",
        "/en",
        "/en/",
        "/app.js",
        "/i18n.js",
        "/styles.css",
        "/runtime-config.js",
        "/site.webmanifest",
        "/favicon.ico",
        "/apple-touch-icon.png",
        "/icon-192.png",
        "/icon-512.png",
        "/healthz",
        "/readyz",
        "/feed",
        # The pre-sale pages and their files (`presale-landing-leads-v1`).
        "/business",
        "/business/",
        "/en/business",
        "/en/business/",
        "/privacy",
        "/privacy/",
        "/en/privacy",
        "/en/privacy/",
        "/landing.css",
        "/landing.js",
        "/og-business.png",
        # The showcase page of a channel and its script (`channel-showcase-v1`).
        "/c",
        "/channel-showcase.js",
        # The page the crawler's User-Agent names (Discovery v2, step DS-2.3b).
        "/bot",
        "/bot/",
        "/en/bot",
        "/en/bot/",
    }
)
# Global by decision, not by omission: each is either the operations token's
# break-glass path, a legacy endpoint kept for one client, or an answer that has
# no owner to belong to.
GLOBAL_PATHS = frozenset(
    {
        "/ops/ingest",
        "/ops/publish-approved",
        "/ops/scheduler/tick",
        "/ops/surfaces/dispatch",
        "/moderation/drafts",
        "/moderation/decision",
        "/moderation/events/{draft_id}",
        # The catalogue a provider currently serves: a property of the API key in
        # `.env`, the same answer for every owner.
        "/api/moderation/generation/models/refresh",
        # Prices are the platform's; who may edit them is `admin_auth`'s business.
        "/api/moderation/usage/rates",
        "/api/moderation/usage/rates/sync",
        "/api/moderation/usage/reprice",
    }
)


def classify(method: str, path: str) -> str:
    if path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES):
        return PUBLIC
    if path.startswith("/api/admin/"):
        return PLATFORM
    if path.startswith("/api/security/"):
        return ACCOUNT
    if path in GLOBAL_PATHS:
        return GLOBAL
    if path.startswith(("/api/moderation/", "/api/pipeline/", "/api/surfaces")):
        return OWNED
    return ""


def test_every_route_is_classified() -> None:
    """A route with no kind is a route nobody decided about. The service has
    218; a new one names its kind in the commit that adds it."""

    settings_free_app = _app()
    unclassified = sorted(
        f"{method} {path}"
        for (method, path) in _gate_map(settings_free_app)
        if not classify(method, path)
    )
    assert not unclassified, unclassified


def test_the_kinds_add_up_to_the_recorded_shape() -> None:
    """The counts are here for the same reason `test_auth_matrix` keeps its
    bucket counts: a route that moves from one kind to another is a decision,
    and it should not be possible to make it quietly."""

    counted: dict[str, int] = {}
    for method, path in _gate_map(_app()):
        counted[classify(method, path)] = counted.get(classify(method, path), 0) + 1

    assert counted == {
        # The reader's site and everything that signs somebody in. 35 with the
        # digest page a channel's link names (`owner-surfaces-v1`).
        # 36 with the landing page's intake, `POST /api/public/leads`
        # (`presale-landing-leads-v1`).
        # 45 with the six page routes, two assets and the preview of the pre-sale.
        # 46 with the switch of the page as the pages read it.
        # 48 with the English edition of the policy, `/en/privacy` and `/en/privacy/`.
        # 50 with the self-service password reset, `POST /api/auth/password/forgot`
        # and `/reset` (`moderator-password-recovery-v1`).
        # 51 with a channel's showcase as its page reads it,
        # `GET /api/public/showcases/{token}` (`channel-showcase-v1`).
        # 55 with the showcase page for local development: `/c`, `/c/`,
        # `/c/{slug}/{token}` and `/channel-showcase.js`.
        # 59 with the crawler's page, `/bot` and `/en/bot`, each with and
        # without the slash (Discovery v2, step DS-2.3b).
        PUBLIC: 59,
        # `/api/security/*`: the asker's own sessions, password, 2FA, journal.
        ACCOUNT: 12,
        # `/api/admin/*`: accounts, roles, the service-wide session history,
        # and the two money settings (an account's ceiling, the exchange rate).
        # 14 with the three lead routes of `presale-landing-leads-v1`.
        # 16 with reading and flipping the switch of the «Для бизнеса» page.
        # 26 with the ten administrator routes of Discovery v2 (step DS-1.7):
        # the queue, the decisions on a brief and a dispute, modes, the switch,
        # three journals and the acceptance of a refused synchronisation.
        # 27 with a publisher's refusal (step DS-2.8): the manual register of the policy.
        # 28 with the owners' comparisons of the shadow and gate G-S3 (step DS-3.8b).
        # 29 with level P's queue of doubtful matches of a name across every
        # owner (the review of step DS-4.4b).
        PLATFORM: 29,
        # The price list, the provider catalogue, the ops token's paths, legacy.
        GLOBAL: 12,
        # The desk, digests, settings, surfaces, spend, jobs, pipeline status.
        # 72 with the automation flag of a desk's day, 73 with its budget.
        # 76 with a channel's showcase: read, change, new link (`channel-showcase-v1`).
        # 78 with the feeds of an owner's day, read and replaced by the
        # administrator through `?owner=` (step DS-0b.1); 79 with the switch of
        # its AI top-up (step DS-0b.2).
        # 84 with the owner's routes of Discovery v2 (step DS-1.7): the cabinet,
        # the versions of a brief, the parse, the save and the dispute.
        # 90 with the catalogue of a topic's sources (step DS-2.8): read, add,
        # reject, exclude a site, cancel the exclusion, rebuild -- an owner's
        # catalogue, the administrator's through `?owner=`.
        # 93 with the shadow's blind comparison of a day (step DS-3.8b): read it,
        # mark a source, rate it -- an owner's, the administrator's through `?owner=`.
        # 96 with the day of `live` on the desk (step DS-3.7): read it, «Искать
        # заново» and «Собрать всё равно» of one of the owner's runs; 98 with a
        # material's doubtful matches of a name and the decision on one (the review
        # of step DS-4.4b): the administrator's alone, on the desk of the material's
        # owner through `?owner=`. 103 with the sources of a draft of the search
        # (step DS-4.2): a mark and its withdrawal, «Исключить сайт…», «Добавить в
        # каталог», «Перегенерировать без отмеченных» -- an owner's draft, the
        # administrator's through `?owner=`.
        # 106 with the article length range: read, save, reset (`post-body-length-range-v1`).
        OWNED: 106,
    }
    assert sum(counted.values()) == 218


def test_every_owned_route_carries_a_role_gate() -> None:
    """Nothing that belongs to an owner is reachable without a session that has
    editorial rights: the owner filter narrows what a moderator sees, it is not
    what stops an anonymous caller."""

    app = _app()
    gates = _gate_map(app)
    for (method, path), found in sorted(gates.items()):
        if classify(method, path) != OWNED:
            continue
        assert found & {"moderator_auth", "moderator_account_auth", "admin_auth"}, f"{method} {path}"


def _app():
    """The application, built on a throwaway service.

    Module-level so the inventory tests read as statements about the service
    rather than about a fixture; the service is cheap on `:memory:`.
    """

    from app.config import Settings
    from app.content_generation import ContentGenerator
    from app.db import Database

    settings = Settings(
        sqlite_path=":memory:",
        content_provider="local",
        image_provider="local",
        source_provider="local",
        rss_urls=[],
    )
    service = AINewsService(settings, Database(":memory:"), ContentGenerator(settings))
    return build_app(settings=settings, service=service)


# --- The matrix: expectations of the owner model ------------------------------


@pytest.fixture()
def owners(settings, service: AINewsService, sign_in, email_outbox):
    """An administrator, two moderators, and a draft belonging to the first.

    Returned as a small record rather than a tuple: the assertions read better
    naming the principal than indexing it.
    """

    from types import SimpleNamespace

    app = build_app(settings=settings, service=service)
    accounts = {}
    for login in ("editor.one", "editor.two"):
        account_id = new_account_id()
        service.db.insert_account(
            account_id=account_id,
            login=login,
            role=ROLE_MODERATOR,
            password_hash=hash_password(MODERATOR_PASSWORD),
            email=f"{login}@ainewsdesk.ru",
        )
        client = TestClient(app)
        sign_in(client, login, MODERATOR_PASSWORD)
        accounts[login] = SimpleNamespace(account_id=account_id, client=client)

    admin_client = TestClient(app)
    sign_in(admin_client, settings.moderator_login, settings.moderator_password)
    return SimpleNamespace(
        app=app,
        service=service,
        admin=SimpleNamespace(account_id=service.admin_account_id, client=admin_client),
        one=accounts["editor.one"],
        two=accounts["editor.two"],
    )


def _draft_of(service: AINewsService, sample_raw_items, owner_account_id: str) -> str:
    """A draft owned by `owner_account_id`.

    The writers do not set an owner yet (`owner-schema-v3` is schema only), so
    the fixture writes the column directly. When the writers land, this becomes
    a generation under that owner and the assertions do not change.
    """

    draft = service.ingest_and_prepare(sample_raw_items)
    with service.db.lock:
        service.db.conn.execute(
            "UPDATE post_drafts SET owner_account_id = ? WHERE draft_id = ?",
            (owner_account_id, draft.draft_id),
        )
        service.db.conn.commit()
    return draft.draft_id


def test_a_moderators_queue_holds_only_their_own_material(owners, sample_raw_items) -> None:
    mine = _draft_of(owners.service, sample_raw_items, owners.one.account_id)
    theirs = _draft_of(owners.service, sample_raw_items, owners.two.account_id)

    listed = owners.one.client.get("/api/moderation/pending").json()["items"]
    ids = {item["draft_id"] for item in listed}

    assert mine in ids
    assert theirs not in ids


def test_a_foreign_draft_does_not_exist_for_a_moderator(owners, sample_raw_items) -> None:
    theirs = _draft_of(owners.service, sample_raw_items, owners.two.account_id)

    for path in (f"/api/moderation/{theirs}/events", f"/api/moderation/{theirs}/prompts", f"/api/moderation/{theirs}/images"):
        response = owners.one.client.get(path)
        assert response.status_code == 404, path
        assert response.json()["code"] == "not_found"


def test_the_administrator_reads_a_moderators_desk_by_owner(owners, sample_raw_items) -> None:
    theirs = _draft_of(owners.service, sample_raw_items, owners.two.account_id)

    listed = owners.admin.client.get(
        "/api/moderation/pending", params={"owner": owners.two.account_id}
    ).json()["items"]

    assert {item["draft_id"] for item in listed} == {theirs}
    assert listed[0]["owner"]["login"] == "editor.two"


@contextmanager
def _running_job(service: AINewsService, owner_account_id: str, day: str, draft_id: str) -> Iterator[None]:
    """A day's generation in progress for `owner_account_id`, opened the way the
    service opens one: inside the owner's bill, which is where the job learns
    whose it is (`app/job_progress.py`)."""

    from app.job_progress import STAGES_GENERATE, job_progress, set_result
    from app.usage_tracking import usage_account

    with usage_account(owner_account_id), job_progress(service.jobs, "generate", day, STAGES_GENERATE):
        set_result(draft_id=draft_id)
        yield


def test_a_moderator_sees_only_their_own_running_jobs(owners) -> None:
    """Two owners generate the same day, so both jobs carry the same key."""

    day = "2026-10-12"
    with _running_job(owners.service, owners.one.account_id, day, "draft-of-one"), _running_job(
        owners.service, owners.two.account_id, day, "draft-of-two"
    ):
        listed = owners.one.client.get("/api/moderation/jobs/active").json()["jobs"]
        single = owners.one.client.get(f"/api/moderation/jobs/generate/{day}")

    assert [job["result"]["draft_id"] for job in listed] == ["draft-of-one"]
    assert single.status_code == 200
    assert single.json()["result"]["draft_id"] == "draft-of-one"


def test_a_foreign_job_does_not_exist_for_a_moderator(owners) -> None:
    day = "2026-10-12"
    with _running_job(owners.service, owners.two.account_id, day, "draft-of-two"):
        listed = owners.one.client.get("/api/moderation/jobs/active").json()["jobs"]
        response = owners.one.client.get(f"/api/moderation/jobs/generate/{day}")
        posing = owners.one.client.get(
            "/api/moderation/jobs/active", params={"owner": owners.two.account_id}
        )

    assert listed == []
    assert (response.status_code, response.json()["code"]) == (404, "not_found")
    assert posing.status_code == 404


def test_the_administrator_reads_a_moderators_jobs_by_owner(owners) -> None:
    day = "2026-10-12"
    with _running_job(owners.service, owners.two.account_id, day, "draft-of-two"):
        own = owners.admin.client.get("/api/moderation/jobs/active").json()["jobs"]
        theirs = owners.admin.client.get(
            "/api/moderation/jobs/active", params={"owner": owners.two.account_id}
        ).json()["jobs"]
        everyone = owners.admin.client.get(
            "/api/moderation/jobs/active", params={"owner": "all"}
        ).json()["jobs"]
        single = owners.admin.client.get(
            f"/api/moderation/jobs/generate/{day}", params={"owner": owners.two.account_id}
        )
        not_own = owners.admin.client.get(f"/api/moderation/jobs/generate/{day}")

    assert own == []
    assert [job["result"]["draft_id"] for job in theirs] == ["draft-of-two"]
    assert [job["result"]["draft_id"] for job in everyone] == ["draft-of-two"]
    assert single.status_code == 200
    assert not_own.status_code == 404


def test_publishing_to_the_site_is_the_administrators_alone(owners, sample_raw_items) -> None:
    mine = _draft_of(owners.service, sample_raw_items, owners.one.account_id)
    owners.service.moderate(mine, request_id="approve-own", action="approve", actor="moderator:editor.one")

    refused = owners.one.client.post(f"/api/moderation/{mine}/publish", json={})
    assert refused.status_code == 403

    # The administrator may not put a moderator's material on the showcase either.
    conflict = owners.admin.client.post(
        f"/api/moderation/{mine}/publish", json={}, params={"owner": owners.one.account_id}
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "site_not_allowed"
    assert owners.service.db.conn.execute("SELECT COUNT(*) FROM published_posts").fetchone()[0] == 0


def test_the_console_is_told_the_site_is_closed_for_that_material(owners, sample_raw_items) -> None:
    mine = _draft_of(owners.service, sample_raw_items, owners.one.account_id)
    owners.service.moderate(mine, request_id="approve-actions", action="approve", actor="moderator:editor.one")

    item = next(
        entry
        for entry in owners.one.client.get("/api/moderation/pending").json()["items"]
        if entry["draft_id"] == mine
    )

    assert item["site_allowed"] is False
    assert not {"publish", "unpublish", "hide", "restore", "schedule", "unschedule"} & set(item["allowed_actions"])


# --- The settings row of the matrix -------------------------------------------


def test_a_moderator_saves_their_own_publication_time(owners) -> None:
    saved = owners.one.client.post("/api/moderation/schedule", json={"publish_time": "19:30"})

    assert saved.status_code == 200
    assert saved.json()["publish_time"] == "19:30"
    assert owners.one.client.get("/api/moderation/schedule").json()["publish_time"] == "19:30"
    # The administrator's desk is untouched, and so is the service's own reading
    # of "the publication time", which is theirs.
    assert owners.admin.client.get("/api/moderation/schedule").json()["publish_time"] != "19:30"
    assert owners.service.publish_time != "19:30"


def test_the_administrator_edits_a_moderators_settings_by_owner(owners) -> None:
    saved = owners.admin.client.post(
        "/api/moderation/quota", json={"ru_percent": 80}, params={"owner": owners.two.account_id}
    )

    assert saved.status_code == 200
    assert owners.two.client.get("/api/moderation/quota").json()["ru_percent"] == 80
    assert owners.one.client.get("/api/moderation/quota").json()["ru_percent"] != 80


def test_a_moderator_may_not_address_another_owners_settings(owners) -> None:
    refused = owners.one.client.get(
        "/api/moderation/topics", params={"owner": owners.admin.account_id}
    )

    assert refused.status_code == 404
    assert refused.json()["code"] == "not_found"


def test_settings_are_read_and_saved_one_owner_at_a_time(owners) -> None:
    """`?owner=all` is a listing notion: there is no union of two publication
    times, and a save would have to pick an owner silently."""

    card = owners.admin.client.get("/api/moderation/schedule", params={"owner": "all"})
    saved = owners.admin.client.post(
        "/api/moderation/schedule", json={"publish_time": "07:00"}, params={"owner": "all"}
    )

    assert card.status_code == 422 and card.json()["code"] == "owner_required"
    assert saved.status_code == 422 and saved.json()["code"] == "owner_required"


def test_the_automation_toggle_belongs_to_the_desk_it_is_sent_from(owners) -> None:
    # Automation needs topics, and a moderator starts without any
    # (`moderator-empty-topic-plan-v1`): the desk saves its plan first.
    planned = owners.one.client.post(
        "/api/moderation/topics",
        json={
            "topics": [{"slug": "pharma_rules", "label_ru": "Фарма", "label_en": "Pharma", "keywords": []}],
            "schedule": {str(weekday): "pharma_rules" for weekday in range(5)},
        },
    )
    assert planned.status_code == 200, planned.text
    switched = owners.one.client.post(
        "/api/moderation/schedule/automation", json={"enabled": True}
    )

    assert switched.status_code == 200
    assert switched.json()["daily_schedule_enabled"] is True
    assert owners.one.client.get("/api/moderation/schedule").json()["daily_schedule_enabled"] is True
    assert owners.two.client.get("/api/moderation/schedule").json()["daily_schedule_enabled"] is False


FEEDS = ["https://mortgage-news.example/rss"]


def test_only_the_administrator_lists_an_owners_feeds(owners) -> None:
    """The feeds of a day are the administrator's choice for an owner (step
    DS-0b.1): a moderator is refused on their own desk and on anybody's, and
    no list changes; the administrator reaches one owner through `?owner=`."""

    for params in ({}, {"owner": owners.one.account_id}, {"owner": owners.two.account_id}):
        read = owners.one.client.get("/api/moderation/source-feeds", params=params)
        saved = owners.one.client.post("/api/moderation/source-feeds", json={"feeds": FEEDS}, params=params)
        assert read.status_code == 403, params
        assert saved.status_code == 403, params
        assert saved.json()["detail"] == "administrator role is required"
    for account_id in (owners.one.account_id, owners.two.account_id, owners.admin.account_id):
        assert owners.service.editorial_for(account_id).source_feeds == ()

    saved = owners.admin.client.post(
        "/api/moderation/source-feeds", json={"feeds": FEEDS}, params={"owner": owners.two.account_id}
    )

    assert saved.status_code == 200
    assert owners.service.editorial_for(owners.two.account_id).day_feeds == FEEDS
    # The other moderator's day and the administrator's own are untouched.
    assert owners.service.editorial_for(owners.one.account_id).source_feeds == ()
    assert owners.service.editorial_for(owners.admin.account_id).source_feeds == ()


def test_only_the_administrator_switches_an_owners_ai_top_up(owners) -> None:
    """Step DS-0b.2: a moderator cannot give their own day, or anybody's, the
    top-up with AI material; the administrator switches it for one owner."""

    for params in ({}, {"owner": owners.one.account_id}, {"owner": owners.two.account_id}):
        refused = owners.one.client.post(
            "/api/moderation/source-feeds/ai-top-up", json={"enabled": True}, params=params
        )
        assert refused.status_code == 403, params
    assert owners.service.editorial_for(owners.one.account_id).ai_top_up is False

    switched = owners.admin.client.post(
        "/api/moderation/source-feeds/ai-top-up", json={"enabled": True}, params={"owner": owners.two.account_id}
    )

    assert switched.status_code == 200
    assert owners.service.editorial_for(owners.two.account_id).ai_top_up is True
    assert owners.service.editorial_for(owners.one.account_id).ai_top_up is False


def test_the_feeds_of_an_owner_who_does_not_exist_are_not_found(owners) -> None:
    read = owners.admin.client.get("/api/moderation/source-feeds", params={"owner": "acc-nobody"})
    saved = owners.admin.client.post(
        "/api/moderation/source-feeds", json={"feeds": FEEDS}, params={"owner": "acc-nobody"}
    )

    for response in (read, saved):
        assert (response.status_code, response.json()["code"]) == (404, "not_found")
# --- The brief row of the matrix (Discovery v2, step DS-1.7) -------------------


def _brief_of(service: AINewsService, owner_account_id: str, slug: str = "housing") -> None:
    """A version of a brief of that owner, written as `BriefDesk.save` keeps one."""

    with service.db.lock:
        service.db.conn.execute(
            "INSERT INTO topic_briefs(account_id, topic_slug, version, level, state, brief_json, origin, created_at,"
            " created_by, updated_at) VALUES(?, ?, 1, 'topic', 'active', '{}', 'parse', '2026-10-12T00:00:00',"
            " 'moderator:x', '2026-10-12T00:00:00')",
            (owner_account_id, slug),
        )
        service.db.conn.commit()


def test_a_foreign_brief_does_not_exist_and_the_administrator_reads_it_by_owner(owners, settings) -> None:
    settings.discovery_enabled = True
    _brief_of(owners.service, owners.one.account_id)
    path = "/api/moderation/discovery/briefs/housing"

    own = owners.one.client.get(path)
    foreign = owners.two.client.get(path)
    posing = owners.two.client.get(path, params={"owner": owners.one.account_id})
    by_owner = owners.admin.client.get(path, params={"owner": owners.one.account_id})
    not_own = owners.admin.client.get(path)

    assert own.status_code == 200 and own.json()["topic_slug"] == "housing"
    for response in (foreign, posing, not_own):
        assert (response.status_code, response.json()["code"]) == (404, "not_found")
    assert by_owner.status_code == 200 and by_owner.json()["history"][0]["version"] == 1


# --- The shadow's comparison row of the matrix (step DS-3.8b) ------------------

SHADOW_DAY = "2026-10-19"


def _shadow_of(service: AINewsService, owner_account_id: str) -> tuple[int, int]:
    """A comparison of that owner's shadow day, two lists of one source each, as the shadow writes one."""

    with service.db.lock:
        comparison = service.db.conn.execute(
            "INSERT INTO discovery_shadow_comparisons(account_id, post_date, topic_slug, run_id, run_state, k, v1_side, "
            "draft_id, created_at) VALUES(?, ?, 'housing', ?, 'ready', 1, 'A', 'draft-x', '2026-10-19T03:00:00')",
            (owner_account_id, SHADOW_DAY, f"run-{owner_account_id}"),
        ).lastrowid
        source = None
        for side, site in (("v1", "first.example.test"), ("v2", "second.example.test")):
            row = service.db.conn.execute(
                "INSERT INTO discovery_shadow_ratings(comparison_id, list_side, position, source_url, source_host, title, "
                "excerpt, created_at) VALUES(?, ?, 1, ?, ?, 'A title', '', '2026-10-19T03:00:00')",
                (comparison, side, f"https://{site}/news", site),
            ).lastrowid
            source = source or row
        service.db.conn.commit()
    return int(comparison), int(source)


def test_a_foreign_comparison_does_not_exist_and_the_administrator_reads_it_by_owner(owners, settings) -> None:
    settings.discovery_enabled = True
    comparison, source = _shadow_of(owners.service, owners.one.account_id)
    path = "/api/moderation/discovery/shadow"
    day = {"date": SHADOW_DAY}

    own = owners.one.client.get(path, params=day)
    foreign = owners.two.client.get(path, params=day)
    posing = owners.two.client.get(path, params={**day, "owner": owners.one.account_id})
    by_owner = owners.admin.client.get(path, params={**day, "owner": owners.one.account_id})

    assert own.status_code == 200 and own.json()["comparison"]["id"] == comparison
    assert foreign.json() == {"date": SHADOW_DAY, "state": "none"}
    assert by_owner.status_code == 200 and by_owner.json()["comparison"]["id"] == comparison
    for response in (
        posing,
        owners.two.client.put(f"{path}/{comparison}/sources/{source}", json={"label": 1}),
        owners.two.client.post(f"{path}/{comparison}/rating", json={"choice": "A"}),
        # The administrator's own scope holds no such comparison.
        owners.admin.client.put(f"{path}/{comparison}/sources/{source}", json={"label": 1}),
    ):
        assert (response.status_code, response.json()["code"]) == (404, "not_found")


# --- The digest row of the matrix ----------------------------------------------

DIGEST_SUNDAY = "2026-09-20"
DIGEST_MONDAY = "2026-09-14"


def _digest_of(service: AINewsService, sample_raw_items, owner, login: str) -> str:
    """That owner's digest of `DIGEST_SUNDAY`, built from one approved post."""

    draft = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date=DIGEST_MONDAY, owner_account_id=owner
    )
    service.moderate(
        draft.draft_id,
        request_id=f"approve-{login}",
        action="approve",
        actor=f"moderator:{login}",
    )
    window = [item.isoformat() for item in digest_window_dates(date.fromisoformat(DIGEST_SUNDAY))]
    service.build_weekly_digest(DIGEST_SUNDAY, window, owner_account_id=owner)
    return service.digest_key(DIGEST_SUNDAY, owner)


def test_a_moderator_sees_their_own_digest_of_a_week(owners, sample_raw_items) -> None:
    mine = _digest_of(owners.service, sample_raw_items, owners.one.account_id, "editor.one")
    theirs = _digest_of(owners.service, sample_raw_items, owners.two.account_id, "editor.two")

    listed = owners.one.client.get("/api/moderation/digests").json()["items"]
    keys = {item["digest_id"] for item in listed}

    assert mine != theirs
    assert mine in keys
    assert theirs not in keys
    assert all(item["owner"]["login"] == "editor.one" for item in listed if item["state"])


def test_a_week_another_owner_holds_is_not_a_digest_to_act_on(owners, sample_raw_items) -> None:
    """The week is a name both owners use; the digest under it is not shared. A
    decision on a week where only somebody else has a digest finds nothing."""

    _digest_of(owners.service, sample_raw_items, owners.two.account_id, "editor.two")

    refused = owners.one.client.post(
        f"/api/moderation/digests/{DIGEST_SUNDAY}/reject", json={}
    )

    assert refused.status_code == 404
    assert refused.json()["code"] == "not_found"


def test_the_administrator_reaches_a_moderators_digest_by_owner(owners, sample_raw_items) -> None:
    theirs = _digest_of(owners.service, sample_raw_items, owners.two.account_id, "editor.two")

    listed = owners.admin.client.get(
        "/api/moderation/digests", params={"owner": owners.two.account_id}
    ).json()["items"]
    item = next(entry for entry in listed if entry["digest_id"] == theirs)

    assert item["owner"]["login"] == "editor.two"
    assert item["post_count"] == 1
    assert item["state"] == "awaiting_moderation"


def test_the_site_takes_no_digest_but_the_administrators(owners, sample_raw_items) -> None:
    theirs = _digest_of(owners.service, sample_raw_items, owners.two.account_id, "editor.two")
    owners.service.moderate_weekly_digest(
        DIGEST_SUNDAY,
        "approve-matrix",
        "approve",
        "moderator:editor.two",
        owner_account_id=owners.two.account_id,
    )

    refused = owners.two.client.post(f"/api/moderation/digests/{DIGEST_SUNDAY}/publish", json={})
    conflict = owners.admin.client.post(
        f"/api/moderation/digests/{DIGEST_SUNDAY}/publish",
        json={},
        params={"owner": owners.two.account_id},
    )

    assert refused.status_code == 403
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "site_not_allowed"
    assert owners.service.db.conn.execute(
        "SELECT visibility FROM weekly_summaries WHERE digest_id = ?", (theirs,)
    ).fetchone()[0] == "unpublished"

    # And the card says so, so the buttons are not there to be pressed.
    item = next(
        entry
        for entry in owners.two.client.get("/api/moderation/digests").json()["items"]
        if entry["digest_id"] == theirs
    )
    assert item["site_allowed"] is False
    assert not {"publish", "unpublish", "hide", "restore"} & set(item["allowed_actions"])


def test_release_control_shows_the_owners_own_run(owners, sample_raw_items) -> None:
    """Two desks share the calendar, so "the newest draft" has to be the newest
    draft of whoever is asking."""

    mine = _draft_of(owners.service, sample_raw_items, owners.one.account_id)
    theirs = _draft_of(owners.service, sample_raw_items, owners.two.account_id)

    for client, expected in ((owners.one.client, mine), (owners.two.client, theirs)):
        status = client.get("/api/pipeline/status/latest").json()
        assert status["draft_id"] == expected

    # The administrator's own release control shows neither, and `?owner=` shows one.
    admin_view = owners.admin.client.get("/api/pipeline/status/latest").json()
    assert admin_view.get("draft_id") not in {mine, theirs}
    by_owner = owners.admin.client.get(
        "/api/pipeline/status/latest", params={"owner": owners.two.account_id}
    ).json()
    assert by_owner["draft_id"] == theirs
