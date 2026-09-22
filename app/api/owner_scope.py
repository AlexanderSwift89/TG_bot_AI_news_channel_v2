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

Today the only owner of anything is the administrator, so nothing reads a
scope yet; the routers take it up as the owner filters land
(`owner-scoped-desk-v1`).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Depends, Query, Request

from app.api.auth import AuthContext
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
