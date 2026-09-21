"""Whose material a request is about -- resolved once, the same way everywhere.

Seam of the owner model (`owner-scoped-desk-v1`, T1). No route reads a scope
yet; what is pinned is the resolution itself and the two properties the
gate inventory relies on: the gate still runs inside, and the dependency's
name is not a gate's name.
"""

from __future__ import annotations

import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient

from app.api.auth import AuthContext, admin_auth, moderator_account_auth, moderator_auth
from app.api.errors import ModerationError
from app.api.owner_scope import OwnerScope, owner_scope_for, resolve_owner_scope
from app.auth_accounts import ROLE_ADMIN, ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.moderation_api import build_app
from app.service import AINewsService

MODERATOR_PASSWORD = "editor-two-pass"


@pytest.fixture()
def moderator_id(service: AINewsService) -> str:
    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id,
        login="editor.two",
        role=ROLE_MODERATOR,
        password_hash=hash_password(MODERATOR_PASSWORD),
        email="editor.two@ainewsdesk.ru",
    )
    return account_id


def _admin(service: AINewsService) -> AuthContext:
    return AuthContext(actor="moderator_web_user", account_id=service.admin_account_id, login="alexa", role=ROLE_ADMIN)


def _moderator(account_id: str) -> AuthContext:
    return AuthContext(actor="moderator_web_user", account_id=account_id, login="editor.two", role=ROLE_MODERATOR)


def test_the_administrator_sees_their_own_material_by_default(service: AINewsService) -> None:
    scope = resolve_owner_scope(service, _admin(service), None)

    assert scope.is_admin
    assert scope.viewing == service.admin_account_id
    assert scope.own
    assert not scope.all


def test_the_administrator_may_name_an_existing_owner_or_everybody(service: AINewsService, moderator_id: str) -> None:
    named = resolve_owner_scope(service, _admin(service), moderator_id)
    assert (named.viewing, named.own, named.all) == (moderator_id, False, False)

    everybody = resolve_owner_scope(service, _admin(service), "all")
    assert (everybody.viewing, everybody.own, everybody.all) == (None, False, True)

    with pytest.raises(ModerationError) as refused:
        resolve_owner_scope(service, _admin(service), "no-such-account")
    assert (refused.value.status_code, refused.value.code) == (404, "not_found")


def test_a_moderator_is_always_about_themselves(service: AINewsService, moderator_id: str) -> None:
    scope = resolve_owner_scope(service, _moderator(moderator_id), None)
    assert (scope.is_admin, scope.viewing, scope.own) == (False, moderator_id, True)

    same = resolve_owner_scope(service, _moderator(moderator_id), moderator_id)
    assert same.viewing == moderator_id

    for foreign in (service.admin_account_id, "all", "no-such-account"):
        with pytest.raises(ModerationError) as refused:
            resolve_owner_scope(service, _moderator(moderator_id), foreign)
        assert refused.value.status_code == 404


def test_the_operations_token_acts_as_the_administrator(service: AINewsService) -> None:
    token = AuthContext(actor="moderator_api_user", role=ROLE_ADMIN, auth_method="api_token")

    scope = resolve_owner_scope(service, token, None)
    assert scope.account_id == service.admin_account_id
    assert scope.viewing == service.admin_account_id
    assert scope.is_admin


def test_the_dependency_keeps_the_gate_and_is_not_named_like_one(settings, service, sign_in, moderator_id) -> None:
    """The gate inventory of `tests/test_auth_matrix.py` collects dependencies
    whose name ends in `_auth`, recursively. A scope built on `moderator_auth`
    must still show that gate -- and must not itself count as one."""

    from tests.test_auth_matrix import _all_routes, _gates_of

    router = APIRouter()

    @router.get("/probe")
    def probe(scope: OwnerScope = Depends(owner_scope_for(moderator_auth))) -> dict[str, object]:
        return {"viewing": scope.viewing, "all": scope.all, "own": scope.own}

    app = build_app(settings=settings, service=service)
    app.include_router(router)

    # Starlette 1.4 keeps included routes in `original_router`, not `app.routes`.
    route = next(r for r in _all_routes(app) if getattr(r, "path", "") == "/probe")
    assert _gates_of(route.dependant) == frozenset({"moderator_auth"})
    for gate in (moderator_auth, moderator_account_auth, admin_auth):
        assert not owner_scope_for(gate).__name__.endswith("_auth")

    client = TestClient(app)
    assert client.get("/probe").status_code == 401  # the gate still refuses
    sign_in(client, "editor.two", MODERATOR_PASSWORD)
    assert client.get("/probe").json() == {"viewing": moderator_id, "all": False, "own": True}
    assert client.get("/probe", params={"owner": "all"}).status_code == 404
