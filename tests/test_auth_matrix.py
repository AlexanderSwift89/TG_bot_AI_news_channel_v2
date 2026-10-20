"""The access matrix, and the structural inventory that backs it up.

Four gates guard the API, and two of them are built on a third:

    account_auth              the widest -- any signed-in account, guest included
    moderator_auth            editorial rights, or the shared operations token
    moderator_account_auth    Depends(account_auth) + moderator rights
    admin_auth                Depends(account_auth) + admin rights

Test "moderator gets 200, anonymous gets 401" and all four behave identically.
The only cells that tell them apart are the ones below in bold -- a guest passes
`account_auth` but not `moderator_auth`, and the operations token passes
`moderator_auth` but is deliberately refused by `account_auth` because a shared
secret has no owner to attribute an action to.

That matters because `moderator_account_auth` and `admin_auth` resolve their base
gate by function identity. Split `build_app()` across modules and it becomes easy
to end up with two `account_auth` objects, or to import the wrong one; the role
check then stops running and every 403 quietly turns into a 200. This is not
hypothetical: `admin_auth`'s own docstring claims it is built on
`moderator_account_auth` while the code says `Depends(account_auth)`, and
`moderator_account_auth` is currently wired to no route at all -- a divergence the
suite did not notice.

The matrix asserts behaviour on samples; `test_the_gate_inventory_matches_the_recorded_shape`
and `test_the_admin_gate_always_carries_its_base_gate` assert structure on every
registered route. Both halves are needed: the first catches a route behind the wrong gate,
the second catches a gate that is still declared but no longer reachable.
"""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_GUEST, ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.moderation_api import build_app

GUEST_PASSWORD = "a-guest-password-value"
MODERATOR_PASSWORD = "a-moderator-password"


@pytest.fixture()
def app(settings, service, email_outbox):
    return build_app(settings=settings, service=service)


@pytest.fixture()
def anonymous_client(app) -> TestClient:
    return TestClient(app)


@pytest.fixture()
def guest_client(app, service, sign_in) -> TestClient:
    """A registered person who holds no rights yet.

    The interesting principal: signed in, so `account_auth` lets them manage
    their own password and sessions, but refused by every editorial route.
    """

    service.db.insert_account(
        account_id=new_account_id(),
        login="visitor.one",
        role=ROLE_GUEST,
        password_hash=hash_password(GUEST_PASSWORD),
        email="visitor@ainewsdesk.ru",
    )
    client = TestClient(app)
    sign_in(client, "visitor.one", GUEST_PASSWORD)
    return client


@pytest.fixture()
def moderator_client(app, service, sign_in) -> TestClient:
    service.db.insert_account(
        account_id=new_account_id(),
        login="editor.two",
        role=ROLE_MODERATOR,
        password_hash=hash_password(MODERATOR_PASSWORD),
        email="editor.two@ainewsdesk.ru",
    )
    client = TestClient(app)
    sign_in(client, "editor.two", MODERATOR_PASSWORD)
    return client


@pytest.fixture()
def admin_client(app, settings, sign_in) -> TestClient:
    client = TestClient(app)
    sign_in(client, settings.moderator_login, settings.moderator_password)
    return client


@pytest.fixture()
def token_headers(settings) -> dict[str, str]:
    return {"X-Moderator-Token": settings.moderator_token}


# One GET and one POST per future router group. The POST matters on its own:
# `_verify_browser_origin` only runs on state-changing methods, so a gate that
# passes a GET can still refuse a POST for an unrelated reason.
ACCOUNT_GATE_GET = "/api/security/account"
ACCOUNT_GATE_POST = "/api/security/sessions/revoke-others"
MODERATOR_GATE_GET = "/api/moderation/pending"
MODERATOR_GATE_POST = "/api/moderation/digests/2026-09-06/approve"
ADMIN_GATE_GET = "/api/admin/accounts"
ADMIN_GATE_POST = "/api/admin/security/sessions/any-session/revoke"
PUBLIC_GET = "/api/public/posts/latest"


def test_public_routes_are_open_to_everyone(
    anonymous_client, guest_client, moderator_client, admin_client, token_headers
) -> None:
    assert anonymous_client.get(PUBLIC_GET).status_code == 200
    assert guest_client.get(PUBLIC_GET).status_code == 200
    assert moderator_client.get(PUBLIC_GET).status_code == 200
    assert admin_client.get(PUBLIC_GET).status_code == 200
    assert anonymous_client.get(PUBLIC_GET, headers=token_headers).status_code == 200


def test_health_probes_are_open_and_readyz_touches_the_database(anonymous_client) -> None:
    assert anonymous_client.get("/healthz").json() == {"status": "ok"}
    ready = anonymous_client.get("/readyz").json()
    assert ready["status"] == "ok" and ready["jobs"] == {}  # no scheduler attached in tests


# --- account_auth: the widest gate ------------------------------------------


def test_anonymous_is_refused_by_the_account_gate(anonymous_client) -> None:
    assert anonymous_client.get(ACCOUNT_GATE_GET).status_code == 401
    assert anonymous_client.post(ACCOUNT_GATE_POST).status_code == 401


def test_a_guest_passes_the_account_gate(guest_client) -> None:
    """The cell that separates `account_auth` from `moderator_auth`.

    A registered person with no rights still owns their password and sessions.
    If this ever starts returning 403, `account_auth` has been swapped for one
    of the stricter gates.
    """

    assert guest_client.get(ACCOUNT_GATE_GET).status_code == 200
    assert guest_client.post(ACCOUNT_GATE_POST).status_code == 200


def test_the_operations_token_is_refused_by_the_account_gate(
    anonymous_client, token_headers
) -> None:
    """The cell that separates `account_auth` from `moderator_auth` the other way.

    The token carries admin rights on editorial routes, and is deliberately
    refused here: these actions have to name a person, and a shared secret has
    no owner. The `detail` is asserted because a 403 from the wrong gate would
    otherwise look identical.
    """

    response = anonymous_client.get(ACCOUNT_GATE_GET, headers=token_headers)

    assert response.status_code == 403
    assert response.json()["detail"] == "a signed-in account is required"


# --- moderator_auth: editorial rights ---------------------------------------


def test_anonymous_is_refused_by_the_moderator_gate(anonymous_client) -> None:
    assert anonymous_client.get(MODERATOR_GATE_GET).status_code == 401
    assert anonymous_client.post(MODERATOR_GATE_POST, json={}).status_code == 401


def test_a_guest_is_refused_by_the_moderator_gate(guest_client) -> None:
    """The third empty cell: a guest sees exactly what an anonymous visitor sees.

    Asserting the `detail` distinguishes this refusal from the admin gate's --
    swapping one for the other keeps the status code and changes only this string.
    """

    response = guest_client.get(MODERATOR_GATE_GET)

    assert response.status_code == 403
    assert response.json()["detail"] == "moderator rights are required"
    assert guest_client.post(MODERATOR_GATE_POST, json={}).status_code == 403


def test_a_moderator_passes_the_moderator_gate(moderator_client) -> None:
    assert moderator_client.get(MODERATOR_GATE_GET).status_code == 200


def test_the_operations_token_passes_the_moderator_gate(
    anonymous_client, token_headers
) -> None:
    assert anonymous_client.get(MODERATOR_GATE_GET, headers=token_headers).status_code == 200


# --- admin_auth: a named administrator --------------------------------------


def test_a_moderator_is_refused_by_the_admin_gate(moderator_client) -> None:
    response = moderator_client.get(ADMIN_GATE_GET)

    assert response.status_code == 403
    assert response.json()["detail"] == "administrator role is required"


def test_a_guest_is_refused_by_the_admin_gate(guest_client) -> None:
    assert guest_client.get(ADMIN_GATE_GET).status_code == 403
    assert guest_client.post(ADMIN_GATE_POST).status_code == 403


def test_the_operations_token_is_refused_by_the_admin_gate(
    anonymous_client, token_headers
) -> None:
    """Refused by the base gate, not the role check -- hence this exact detail.

    `admin_auth` is built on `account_auth`, so the token never reaches the role
    comparison. If this message ever becomes "administrator role is required",
    the token has started passing the base gate.
    """

    response = anonymous_client.get(ADMIN_GATE_GET, headers=token_headers)

    assert response.status_code == 403
    assert response.json()["detail"] == "a signed-in account is required"


def test_an_admin_passes_every_gate(admin_client) -> None:
    assert admin_client.get(ACCOUNT_GATE_GET).status_code == 200
    assert admin_client.get(MODERATOR_GATE_GET).status_code == 200
    assert admin_client.get(ADMIN_GATE_GET).status_code == 200


# --- structural: the inventory the matrix cannot see ------------------------


def _gates_of(dependant, seen: set[int] | None = None) -> frozenset[str]:
    """Every `*_auth` dependency reachable from a route, however deep.

    Recursive on purpose: `admin_auth` declares `Depends(account_auth)`, so the
    base gate is a child of the role gate rather than a sibling. A flat scan
    would report `{admin_auth}` and miss the very relationship that breaks.
    """

    seen = seen if seen is not None else set()
    found: set[str] = set()
    for sub in dependant.dependencies:
        name = getattr(sub.call, "__name__", "")
        if name.endswith("_auth"):
            found.add(name)
        if id(sub) not in seen:
            seen.add(id(sub))
            found |= _gates_of(sub, seen)
    return frozenset(found)


def _all_routes(app) -> list:
    """Every route, including those mounted through `include_router`.

    Starlette does not flatten an included router into `app.routes`: it appends
    a wrapper that keeps the real routes on `original_router`. Walking only the
    top level therefore goes blind exactly on the routers being extracted from
    `build_app()` -- the moment these checks matter most. Found by this test
    reporting 17 ungated routes instead of 28 after the first extraction.
    """

    collected = []
    for route in app.routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            collected.extend(getattr(inner, "routes", []))
        else:
            collected.append(route)
    return collected


def _gate_map(app) -> dict[tuple[str, str], frozenset[str]]:
    mapping: dict[tuple[str, str], frozenset[str]] = {}
    for route in _all_routes(app):
        dependant = getattr(route, "dependant", None)
        if dependant is None:
            continue
        for method in sorted(getattr(route, "methods", set()) or {"GET"}):
            if method in {"HEAD", "OPTIONS"}:
                continue
            mapping[(method, route.path)] = _gates_of(dependant)
    return mapping


def test_the_gate_inventory_matches_the_recorded_shape(app) -> None:
    """A snapshot of how many routes sit behind which gate.

    Deliberately counts rather than lists: the point is to fail when a route
    changes gate or loses one, not to be rewritten every time a route is added.
    A new route lands in one of the four buckets and the reviewer confirms the
    bucket is the intended one.
    """

    counts: dict[frozenset[str], int] = {}
    for gates in _gate_map(app).values():
        counts[gates] = counts.get(gates, 0) + 1

    # 70 = 50, plus the nine publication-surface routes, plus the five
    # generation-tuning ones, plus the six for moderator corrections: the daily
    # and digest edit forms, the two cover histories they read, and the two
    # switches between covers.
    # Publishing to a surface is editorial work and sits with the Publish button
    # it stands next to; extra messenger review cycles sit with Adapt on the
    # same card. Choosing the model and its parameters sits with the
    # provider selector, which has always been moderator-level rather than
    # admin-level. Editing a draft or a digest is the most editorial act there
    # is, so it sits with them.
    # 64: the six surface routes that change what a channel shows (version,
    # adapt, review, publish, unschedule, retract) moved to the named-moderator
    # gate -- registry N-12, tier 1. A shared secret in .env must not be able
    # to post to, or delete from, a public channel.
    # 48: tier 2 -- the editorial decisions that change what the site shows
    # (approve, publish, unpublish, hide and edit of a draft and of a digest)
    # and the desk's settings (providers, the tuning profile with activate and
    # reset, the topic plan with reset) moved to the named-moderator gate too.
    # The break-glass path is `/ops/publish-approved`, which publishes only
    # what a person has already approved.
    # 50: the two job-status reads (`/api/moderation/jobs/active`, `/jobs/{kind}/{key}`)
    # sit with the pipeline status they extend -- the operations token may
    # watch a generation it started.
    # 46: the site is the administrator's showcase (`owner-scoped-desk-v1`), so
    # `restore`, `schedule` and `unschedule` of a post and `restore` of a digest
    # moved to the administrator gate. What stays here is editorial: rejecting,
    # reopening, regenerating, reviewing, reading the desk.
    # 48: the two reads of Discovery v2 (step DS-1.7) -- the cabinet «Тематики»
    # and the versions of one brief -- sit with the topic plan they stand next
    # to; what costs money or asks the administrator is a named person's below.
    # 49: the read of a topic's catalogue (step DS-2.8), beside the brief it is built from.
    # 50: the read of the shadow's comparison of a day (step DS-3.8b), beside the desk it stands on.
    # 51: the read of the day of `live` (step DS-3.7), beside the queue of the desk it stands in.
    # 54 with the owner's article length range -- read, save, reset -- gated
    # like the language quota it sits next to (`post-body-length-range-v1`).
    assert counts[frozenset({"moderator_auth"})] == 54
    # 31 ungated: the public feed, the health probes, the static assets,
    # `/api/images/{image_id}` -- which serves cover bytes (GET and HEAD) and is
    # deliberately open, the cover being part of every published post -- and the
    # three added for Dzen: the two feed addresses and `/news/{slug}`. Those
    # three have to be anonymous because Dzen crawls them as an anonymous reader
    # would. HEAD on the cover route is skipped by this inventory (same as
    # other HEAD methods) and is pinned in `test_cover_delivery`. Plus one per
    # file that left the document: `/styles.css`, `/i18n.js`, `/app.js`
    # (DOCUMENT_ASSETS).
    # 35: `/digest/{key}` renders the weekly digest a channel's link names, for
    # the same reason `/news/{slug}` is anonymous -- a reader arriving from a
    # messenger has no session (`owner-surfaces-v1`).
    # 36: `POST /api/public/leads`, the landing page's intake
    # (`presale-landing-leads-v1`). Anonymous by nature -- a visitor has no
    # session -- and guarded by the origin check, the honeypot and the
    # throttle instead; its `leads_intake_enabled` dependency is a switch,
    # not a gate, and carries no `_auth` suffix on purpose.
    # 45: the pre-sale pages on the API origin for local development -- six
    # page routes (`/business`, `/en/business`, `/privacy`, each with and
    # without the slash), their stylesheet and script, and the link preview.
    # 46: `GET /api/public/landing`, the switch of the page as every page of
    # the site reads it on load -- a visitor has no session to show.
    # 48: `/en/privacy` with and without the slash -- the policy has an English
    # edition like the offer (2026-09-25).
    # 50: `POST /api/auth/password/forgot` and `/reset`, the self-service
    # password reset (`moderator-password-recovery-v1`). Anonymous by nature --
    # the person has forgotten how to sign in -- and guarded by the origin
    # check, the throttle and the emailed secret instead; their
    # `password_reset_available` dependency is a switch
    # (`PASSWORD_RESET_ENABLED`), not a gate, and carries no `_auth` suffix.
    # 51: `GET /api/public/showcases/{token}`, a moderator channel's showcase as
    # its page reads it (`channel-showcase-v1`). Anonymous for the same reason
    # `/news/{slug}` is -- a reader arriving from a messenger has no session --
    # and guarded by the token instead: a 128-bit capability, one 404 for
    # everything that is not a showcase.
    # 55: the showcase page on the API origin for local development
    # (`channel-showcase-v1`) -- `/c` and `/c/` (the fragment form of its
    # address), `/c/{slug}/{token}` (the path form) and its script
    # `/channel-showcase.js`. The static host serves the same page; a reader
    # from a messenger has no session, and the token in the address is read
    # by the page, never by these routes.
    # 59: the page of the crawler of Discovery v2 on the API origin for local
    # development (step DS-2.3b) -- `/bot` and `/en/bot`, each with and without
    # the slash: the address its User-Agent names, read by whoever looks it up.
    assert counts[frozenset()] == 59
    assert counts[frozenset({"account_auth"})] == 12
    # 16 = 9 plus the four surface-credential routes, plus the three that change
    # what the console reports as money: repricing the spend ledger, entering a
    # price by hand, and checking the providers' prices on demand. An outbound
    # bot token is a service-wide secret, so it sits with the account-role
    # routes rather than with the editorial ones -- and `admin_auth` refuses
    # the shared operations token, which is the property `test_surface_api.py`
    # pins directly.
    # 26 = 16 plus the ten site actions: `publish`, `unpublish`, `hide`,
    # `restore`, `schedule` and `unschedule` of a post, and `publish`,
    # `unpublish`, `hide`, `restore` of a digest. Only the administrator's own
    # material may go on the site, and the service refuses anybody else's with
    # `site_not_allowed`, so the gate and the refusal answer different questions.
    # 28 = 26 plus the two the administrator decides about money: a monthly
    # ceiling for one account and the exchange rate a rouble ceiling uses.
    # 24: the four surface-credential routes left for the named-moderator gate
    # (`owner-surfaces-v1`). A channel belongs to whoever attached it, so
    # attaching, editing, deleting and checking one is theirs -- and the
    # administrator reaches a moderator's only through `?owner=`.
    # 27: the three routes of the administrator's desk for applications
    # (`presale-landing-leads-v1`) -- list, status, delete. A named person:
    # the rows are personal data, and deleting one is the erasure a data
    # subject may ask for.
    # 29: reading and flipping the switch of the «Для бизнеса» page. Whether
    # the offer is public is the administrator's decision, never the token's.
    # 31: reading and replacing the feeds of an owner's day (step DS-0b.1). The
    # administrator picks a client's sources; the owner never does, and the
    # token cannot -- the list decides what the service fetches every morning.
    # 32: switching the top-up of an owner's short day with AI material
    # (step DS-0b.2), the same card's other half.
    # 42: the ten administrator routes of Discovery v2 (step DS-1.7): the queue,
    # a decision on a brief and on a dispute, the modes and their change, the
    # switch of new paid steps, the journals of decisions, synchronisations and
    # queries, the acceptance of a refused synchronisation. Each changes what
    # the policy lets out, or reads what a moderator may not -- a named
    # administrator, never the operations token `moderator_auth` would admit.
    # 43: a publisher's refusal (step DS-2.8) -- a site into the manual register
    # of the policy and its texts out of the search file: the administrator's.
    # 44: the owners' comparisons of the shadow with gate G-S3 (step DS-3.8b) --
    # everybody's marks and ratings, read by a named administrator.
    # 47: level P's check of a doubtful match of a name (the review of step
    # DS-4.4b) -- the queue, a material's matches and the decision on one: a
    # statement about a person, the administrator's, never the token's.
    assert counts[frozenset({"account_auth", "admin_auth"})] == 47
    # The four spend reads (tiles, summary, chart series, rates) are the first
    # routes on the named-moderator gate: a moderator sees their own bill, the
    # ownerless operations token sees none. 26 = 10 plus the sixteen tier-2
    # routes named above.
    # 20: six of those tier-2 routes are site actions and are now the
    # administrator's (`publish`, `unpublish`, `hide` of a post and of a digest).
    # `approve` and `edit` stay: deciding the text is good is the owner's.
    # 21: `POST /api/moderation/schedule/automation` decides whether a desk
    # starts generating on its own every morning, which is spending -- a named
    # person, never the shared token.
    # 22: `GET /api/moderation/budget` is money, and money is read by a named
    # person for the same reason the rest of the spend tab is.
    # 26: plus the four surface routes that moved here from the administrator
    # gate, now that a channel has an owner.
    # 29: reading, changing and re-issuing a channel's showcase
    # (`channel-showcase-v1`). The answer carries the capability URL, so a named
    # person -- the channel's owner, or the administrator through `?owner=` --
    # never the shared operations token.
    # 32: the parse of a description and the save of a brief's version, which
    # spend money on the models, and the dispute of a refusal (step DS-1.7).
    # 37: the five actions on a topic's catalogue (step DS-2.8) -- «Добавить свой»,
    # «Не подходит», «Исключить сайт» and its cancellation change what the
    # service fetches, a rebuild spends money: a named person, never the token.
    # 39: the mark of a source and the rating of the shadow's comparison (step
    # DS-3.8b) -- a person's judgement, the acceptance metric of G-S3: never the token.
    # 41: «Искать заново» and «Собрать всё равно» of a day of `live` (step DS-3.7):
    # both spend the owner's money and a unit of their day -- a named person.
    # 46: the five actions on the sources of a draft of the search (step DS-4.2) --
    # a mark and its withdrawal are a person's judgement, the inputs of R-D24 and
    # FB-08; «Исключить сайт…» and «Добавить в каталог» change what the service
    # fetches; «Перегенерировать без отмеченных» spends the owner's money.
    assert counts[frozenset({"account_auth", "moderator_account_auth"})] == 46


def test_the_admin_gate_always_carries_its_base_gate(app) -> None:
    """The invariant that survives a refactor; the counts above may not.

    `admin_auth` is only as strong as the `account_auth` underneath it -- that
    is what refuses the ownerless operations token before the role is even
    considered. Split the routers and this pair is the first thing to come
    apart, silently: `admin_auth` bound to a second `account_auth` object, or to
    `moderator_auth`, still returns 200 for an admin and 403 for a moderator.
    """

    for (method, path), gates in _gate_map(app).items():
        if "admin_auth" in gates:
            assert "account_auth" in gates, f"{method} {path} lost its base gate"


def test_no_route_is_guarded_by_two_role_gates(app) -> None:
    """Two role gates on one route means one of them is not doing anything."""

    role_gates = {"moderator_auth", "moderator_account_auth", "admin_auth"}
    for (method, path), gates in _gate_map(app).items():
        assert len(gates & role_gates) <= 1, f"{method} {path} declares {sorted(gates)}"


def test_literal_paths_are_registered_before_the_parameterised_ones(app) -> None:
    """Starlette matches in registration order, so `/latest` must come first.

    Today there are no shadowed routes, but only because of the order the
    decorators happen to appear in one long function. `include_router` replaces
    that order with the order routers are mounted, and the failure is not a 404:
    `/api/public/weeks/current` swallowed by `/api/public/weeks/{week_key}`
    answers 200 with an empty digest for a week named "current".
    """

    routes = [
        (i, set(getattr(r, "methods", set()) or set()), r.path)
        for i, r in enumerate(_all_routes(app))
        if getattr(r, "dependant", None) is not None
    ]

    def matches(pattern: str, literal: str) -> bool:
        """Whether Starlette would route `literal` to `pattern`.

        A parameter matches one whole segment and nothing else, so comparing the
        prefix before `{` is not enough: `/api/moderation/schedule/reset` shares
        a prefix with `/api/moderation/{draft_id}/approve` and is not shadowed
        by it, because the final segments differ.
        """

        expected = re.sub(r"\{[^}]+\}", "[^/]+", re.escape(pattern).replace(r"\{", "{").replace(r"\}", "}"))
        return re.fullmatch(expected, literal) is not None

    for index, methods, path in routes:
        if "{" in path:
            continue
        for other_index, other_methods, other_path in routes:
            if other_index >= index or "{" not in other_path:
                continue
            if not methods & other_methods:
                continue
            assert not matches(other_path, path), (
                f"{path} is registered after {other_path} and would be shadowed by it"
            )


def test_included_routers_are_flat_and_declare_no_gate_at_inclusion(app) -> None:
    """Two ways to lose a gate silently when `build_app()` is split into routers.

    (1) A router included inside another router shows up as an `_IncludedRouter`
    *inside* `original_router.routes`, which `_all_routes` does not descend into:
    every route under it would vanish from the inventory. (2) A gate passed as
    `app.include_router(router, dependencies=[...])` is merged into the
    *effective* route FastAPI builds, not into `original_router.routes[i].dependant`
    -- the inventory reads the latter and would file the route as ungated.
    Both are refused here so the split can only use `Depends(...)` on the
    route or `APIRouter(dependencies=...)`, which `add_api_route` records on
    the `APIRoute` itself.
    """

    for route in app.routes:
        inner = getattr(route, "original_router", None)
        if inner is None:
            continue
        for nested in getattr(inner, "routes", []):
            assert getattr(nested, "original_router", None) is None, (
                f"nested include_router under {getattr(route, 'path', route)!r}: "
                "the gate inventory cannot see it"
            )
        assert not getattr(route, "dependencies", None), (
            f"include_router(dependencies=...) at {getattr(route, 'path', route)!r}: "
            "declare the gate on the route or on APIRouter(...) instead"
        )


def test_every_route_in_the_inventory_has_a_distinct_endpoint_name(app) -> None:
    """Two routes registered under one function name are two routes with the same
    `route.name`; FastAPI keeps both, but `url_path_for` and the OpenAPI
    operation ids collide, and a split into routers copies the wrong one."""

    # One function under two paths (stacked decorators, `/en` and `/en/`) and
    # one definition instantiated in a loop (the asset table in `api/web.py`)
    # are fine: same name, same source line. Two definitions -- two source
    # lines -- under one name is the defect.
    seen: dict[str, tuple[tuple[str, int], str]] = {}
    for route in _all_routes(app):
        endpoint = getattr(route, "endpoint", None)
        code = getattr(endpoint, "__code__", None)
        if code is None:
            continue
        name = endpoint.__name__
        origin = (code.co_filename, code.co_firstlineno)
        previous = seen.get(name)
        if previous is not None and previous[0] != origin:
            raise AssertionError(f"endpoint name {name!r} used for {previous[1]} and {route.path}")
        seen[name] = (origin, route.path)
