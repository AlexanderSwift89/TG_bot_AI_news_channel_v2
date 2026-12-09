"""Whose material a request reads or changes.

A moderator's request is about their own material and nothing else; an
administrator's is about their own by default, about one moderator's when the
request says `?owner=<account_id>`, and about everybody's in a listing when it
says `?owner=all`. The shared operations token has no account and acts as the
administrator. That resolution is one function, so every router asks the same
question the same way and a foreign identifier gets the same answer
everywhere: `404`, the material does not exist for the asker
(`docs/platform/adr/ADR-001-owner-is-account.md`, point 7).

`owner_scope_for(gate)` wraps a gate into a dependency that yields the scope;
the gate stays the one that refuses, this only says who the request is for.
The dependency's name deliberately does not end in `_auth`:
`tests/test_auth_matrix.py` inventories gates by that suffix, and a scope is
not a gate.

The desk, the digests and the settings resolve a scope on every request; the
surfaces and the spend follow in their own changes (`owner-surfaces-v1`,
`owner-budget-v1`).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Depends, Query, Request

from app.api.auth import AuthContext, admin_auth, moderator_account_auth, moderator_auth
from app.api.deps import get_service
from app.api.errors import moderation_error
from app.auth_accounts import ROLE_ADMIN, has_permission
from app.service import AINewsService

ALL_OWNERS = "all"


@dataclass(slots=True, frozen=True)
class OwnerScope:
    """The request's account, its rights, and the owner it addresses.

    `viewing` is the owner whose material the request is about, or `None`
    when `all` is True. For a moderator `viewing` is always their own account;
    for the administrator it is whoever `?owner=` named, or themselves.
    """

    auth: AuthContext
    account_id: str | None
    is_admin: bool
    viewing: str | None
    all: bool = False

    @property
    def own(self) -> bool:
        """Whether the request is about the asker's own material."""
        return not self.all and self.viewing == self.account_id


def resolve_owner_scope(service: AINewsService, auth: AuthContext, requested: str | None) -> OwnerScope:
    """The scope of `auth`'s request, given the `owner` query parameter.

    Raises the transport's `404` for an owner the asker may not address: a
    moderator naming anyone but themselves, or an administrator naming an
    account that does not exist.
    """

    is_admin = has_permission(auth.role, ROLE_ADMIN)
    # The operations token carries no account; everything it touches is the
    # administrator's (invariant I-6 of the owner model).
    own = auth.account_id if auth.account_id else (service.admin_account_id if is_admin else None)
    wanted = (requested or "").strip()
    if not wanted:
        return OwnerScope(auth=auth, account_id=own, is_admin=is_admin, viewing=own)
    if not is_admin:
        if wanted == own:
            return OwnerScope(auth=auth, account_id=own, is_admin=False, viewing=own)
        raise moderation_error("owner not found")
    if wanted == ALL_OWNERS:
        return OwnerScope(auth=auth, account_id=own, is_admin=True, viewing=None, all=True)
    if wanted == own or service.db.find_account(wanted) is not None:
        return OwnerScope(auth=auth, account_id=own, is_admin=True, viewing=wanted)
    raise moderation_error("owner not found")


def owner_scope_for(gate: Callable[..., AuthContext]) -> Callable[..., OwnerScope]:
    """A dependency yielding the `OwnerScope` of a request that passed `gate`."""

    def owner_scope(
        request: Request,
        owner: str | None = Query(default=None),
        auth: AuthContext = Depends(gate),
        service: AINewsService = Depends(get_service),
    ) -> OwnerScope:
        del request
        return resolve_owner_scope(service, auth, owner)

    # Distinct per gate, and never ending in `_auth` (see the module docstring).
    owner_scope.__name__ = f"{gate.__name__}_owner_scope"
    owner_scope.__qualname__ = owner_scope.__name__
    return owner_scope


# One instance per gate, built once: a route declares the scope that matches the
# gate it already carries, so `tests/test_auth_matrix.py` still counts exactly
# one role gate for it. Two instances of the same gate on one route collapse in
# the inventory, which is a frozenset.
MODERATOR_SCOPE = owner_scope_for(moderator_auth)
SIGNED_SCOPE = owner_scope_for(moderator_account_auth)
ADMIN_SCOPE = owner_scope_for(admin_auth)


def owner_filter(
    service: AINewsService,
    scope: OwnerScope,
    column: str = "d.owner_account_id",
) -> tuple[str, tuple[str, ...]]:
    """The `AND …` a listing adds to see only what the scope may see.

    Empty for `?owner=all`, which only an administrator can ask for. The
    administrator's own listings are filtered like anybody else's: their desk is
    their desk, and "everyone's" is a deliberate request.

    For the administrator the filter also takes rows with no owner at all. There
    should be none -- the migration filled them and every writer sets one -- and
    that is exactly why: a row that somehow arrives ownerless must be visible to
    somebody rather than to nobody, and the administrator is who owns what has
    no other owner.
    """

    if scope.all:
        return "", ()
    if scope.viewing == service.admin_account_id:
        return f" AND ({column} = ? OR {column} IS NULL)", (str(scope.viewing),)
    return f" AND {column} = ?", (str(scope.viewing),)


def scope_owners(service: AINewsService, scope: OwnerScope) -> frozenset[str | None] | None:
    """The owners whose in-memory records the scope may read: the job registry.

    `owner_filter` for what is not a table. `None` -- no limit -- for
    `?owner=all`; the administrator's own view also takes a record filed under
    no owner (a job opened outside any bill), for the reason `owner_filter`
    gives for rows.
    """

    if scope.all:
        return None
    if scope.viewing == service.admin_account_id:
        return frozenset({scope.viewing, None})
    return frozenset({scope.viewing})


def require_own_material(service: AINewsService, scope: OwnerScope, owner_account_id: str | None) -> None:
    """Refuse material that belongs to somebody else, as if it did not exist.

    A row written before the owner model has no owner yet and belongs to the
    administrator until the next start adopts it (`_adopt_ownerless_material`),
    so that is how it is read here.
    """

    if scope.all:
        return
    owner = owner_account_id or service.admin_account_id
    if owner != scope.viewing:
        raise moderation_error("draft not found")
