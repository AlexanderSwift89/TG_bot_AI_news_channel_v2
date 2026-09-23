"""Where an owner's editorial settings are kept, and who owns which set.

`EditorialSettings` used to read and write `runtime_settings` directly: one
table, one moderator, one set of values per process. The owner model
(`docs/platform/adr/ADR-001-owner-is-account.md`) gives every account its own
publication time, quota, providers, presets and topic plan, so the storage
becomes a parameter -- a `SettingsStore` -- and the sets are looked up by
owner through `OwnerEditorialSettings`.

There are two stores. `RuntimeSettingsStore` keeps what belongs to the
process -- when the prices were last synced, when the journal was last pruned.
`AccountSettingsStore` keeps what belongs to an owner, and that is where the
five editorial settings live; migration v3 copied the administrator's there.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Protocol

from app.db import Database
from app.time_utils import utc_now_naive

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


class AccountSettingsStore:
    """One account's rows of `account_settings`.

    The same four operations as the process-wide store, with the account fixed:
    every reader and writer of an owner's settings goes through an instance
    bound to that owner, so a query without the account cannot be written by
    accident.
    """

    def __init__(self, db: Database, account_id: str) -> None:
        self.db = db
        self.account_id = account_id

    def read(self, key: str) -> str | None:
        row = self.db.conn.execute(
            "SELECT value FROM account_settings WHERE account_id = ? AND key = ?",
            (self.account_id, key),
        ).fetchone()
        return str(row["value"]) if row is not None else None

    def write(self, key: str, value: str, actor: str | None) -> None:
        self.db.conn.execute(
            """
            INSERT INTO account_settings(account_id, key, value, updated_at, updated_by)
            VALUES(?, ?, ?, ?, ?)
            ON CONFLICT(account_id, key) DO UPDATE SET
              value = excluded.value,
              updated_at = excluded.updated_at,
              updated_by = excluded.updated_by
            """,
            (self.account_id, key, value, utc_now_naive().isoformat(), actor),
        )
        self.db.conn.commit()

    def delete(self, key: str) -> None:
        self.db.conn.execute(
            "DELETE FROM account_settings WHERE account_id = ? AND key = ?",
            (self.account_id, key),
        )
        self.db.conn.commit()

    def row(self, key: str) -> Any:
        return self.db.conn.execute(
            """
            SELECT value, updated_at, updated_by FROM account_settings
            WHERE account_id = ? AND key = ?
            """,
            (self.account_id, key),
        ).fetchone()


class OwnerEditorialSettings:
    """The editorial settings of each owner, created on first use and kept.

    `factory(owner_account_id)` builds and loads one owner's set. `None` means
    "whoever owns what has no other owner" -- the administrator, resolved by
    `default_owner` at lookup time rather than at construction, because the
    account does not exist yet while the service is being built.

    A set is cached per owner: `EditorialSettings` holds the values, and
    rebuilding it on every read would turn each card into five queries. A write
    goes through the same object, so the cache cannot go stale behind it; a
    change made to the row by another process would, which is why
    `invalidate()` exists and why nothing else writes those rows.
    """

    def __init__(
        self,
        factory: Callable[[str | None], "EditorialSettings"],
        default_owner: Callable[[], str | None] = lambda: None,
    ) -> None:
        self._factory = factory
        self._default_owner = default_owner
        self._by_owner: dict[str, EditorialSettings] = {}

    def for_owner(self, owner_account_id: str | None) -> "EditorialSettings":
        owner = owner_account_id or self._default_owner()
        if owner is None:
            # A database with accounts but no administrator: legacy fixtures.
            # Built fresh and not cached, because the key it would be cached
            # under is exactly what is missing.
            return self._factory(None)
        if owner not in self._by_owner:
            self._by_owner[owner] = self._factory(owner)
        return self._by_owner[owner]

    def invalidate(self, owner_account_id: str | None = None) -> None:
        """Forget one owner's set, or every one of them."""

        if owner_account_id is None:
            self._by_owner.clear()
        else:
            self._by_owner.pop(owner_account_id, None)
