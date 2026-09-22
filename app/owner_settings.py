"""Where an owner's editorial settings are kept, and who owns which set.

`EditorialSettings` used to read and write `runtime_settings` directly: one
table, one moderator, one set of values per process. The owner model
(`docs/platform/adr/ADR-001-owner-is-account.md`) gives every account its own
publication time, quota, providers, presets and topic plan, so the storage
becomes a parameter -- a `SettingsStore` -- and the sets are looked up by
owner through `OwnerEditorialSettings`.

Today there is one store, over `runtime_settings`, and one owner, the
administrator: `for_owner()` hands out the same object whoever asks, which
is exactly what the service did before this module existed. The store over
`account_settings` and a set per owner arrive with the schema
(`owner-schema-v3`, `owner-editorial-settings-v1`); nothing here changes
until then.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Protocol

from app.db import Database

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.editorial_settings import EditorialSettings


class SettingsStore(Protocol):
    """One owner's key-value rows: value, and who wrote it when."""

    def read(self, key: str) -> str | None: ...

    def write(self, key: str, value: str, actor: str | None) -> None: ...

    def delete(self, key: str) -> None: ...

    def row(self, key: str) -> Any: ...


class RuntimeSettingsStore:
    """The process's own settings in `runtime_settings` -- the administrator's set.

    `row()` returns the `sqlite3.Row` with `value`, `updated_at`, `updated_by`,
    or `None`; the cards read provenance from it. Reads and deletes run on the
    caller's lock discipline, as the direct calls they replace did: every
    writer is `@synchronized`, and the reads at startup happen before any
    other thread exists.
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    def read(self, key: str) -> str | None:
        return self.db.read_runtime_setting(key)

    def write(self, key: str, value: str, actor: str | None) -> None:
        self.db.write_runtime_setting(key, value, actor)

    def delete(self, key: str) -> None:
        self.db.conn.execute("DELETE FROM runtime_settings WHERE key = ?", (key,))
        self.db.conn.commit()

    def row(self, key: str) -> Any:
        return self.db.conn.execute(
            "SELECT value, updated_at, updated_by FROM runtime_settings WHERE key = ?",
            (key,),
        ).fetchone()


class OwnerEditorialSettings:
    """The editorial settings of each owner, created on first use and kept.

    `factory(owner_account_id)` builds and loads a set. While the only store
    is `runtime_settings`, every owner resolves to the one shared set -- the
    registry is the seam, not yet the separation.
    """

    def __init__(self, factory: Callable[[str | None], "EditorialSettings"]) -> None:
        self._factory = factory
        self._shared: EditorialSettings | None = None

    def for_owner(self, owner_account_id: str | None) -> "EditorialSettings":
        del owner_account_id  # one set for everyone until `account_settings` exists
        if self._shared is None:
            self._shared = self._factory(None)
        return self._shared
