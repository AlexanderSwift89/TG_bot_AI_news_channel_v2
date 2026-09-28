"""The `surface_showcases` table and its `Database` methods (channel-showcase-v1).

A channel showcase is the public page of one moderator channel in MAX or
Telegram, addressed by a capability token (design D1, D3). The table is read
by the channel-showcase desk and by the public read from an HTTP thread, and
written from the console: every method takes `db.lock` itself, the rule the
accounts module follows (`tests/test_account_writers_lock.py`).
"""

from __future__ import annotations

import sqlite3
import threading

import pytest

from app.db import Database

NOW = "2026-09-27T10:00:00"
LATER = "2026-09-28T10:00:00"
TOKEN = "AAAAAAAAAAAAAAAAAAAAAA"
OTHER_TOKEN = "BBBBBBBBBBBBBBBBBBBBBB"


def _database() -> Database:
    db = Database(":memory:")
    db.init_schema()
    return db


def _channel(db: Database, surface_id: str = "surface-1", *, kind: str = "max", owner: str | None = "owner-1") -> str:
    db.conn.execute(
        "INSERT INTO surface_accounts(surface_id, kind, title, enabled, created_at, updated_at, owner_account_id) "
        "VALUES(?, ?, ?, 1, ?, ?, ?)",
        (surface_id, kind, f"Канал {surface_id}", NOW, NOW, owner),
    )
    db.conn.commit()
    return surface_id


def _owner(db: Database, account_id: str = "owner-1", status: str = "active") -> str:
    db.conn.execute(
        "INSERT INTO moderator_accounts(account_id, login, role, status, created_at, updated_at) "
        "VALUES(?, ?, 'moderator', ?, ?, ?)",
        (account_id, f"login-{account_id}", status, NOW, NOW),
    )
    db.conn.commit()
    return account_id


def test_creating_a_showcase_waits_for_the_database_lock() -> None:
    db = _database()
    done = threading.Event()

    def run() -> None:
        db.insert_showcase_if_absent("surface-1", "novosti-ii", TOKEN, NOW, "moderator:editor")
        done.set()

    with db.lock:
        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        assert not done.wait(0.3), "insert_showcase_if_absent wrote while another thread held db.lock"
    assert done.wait(2.0)


@pytest.mark.parametrize(
    "call",
    [
        lambda db: db.showcase_for_surface("surface-1"),
        lambda db: db.showcase_by_token(TOKEN),
        lambda db: db.update_showcase("surface-1", slug="kanal", enabled=False, at=LATER, by="x"),
        lambda db: db.rotate_showcase_token("surface-1", OTHER_TOKEN, LATER, "x"),
    ],
    ids=["for_surface", "by_token", "update", "rotate"],
)
def test_every_method_takes_the_lock_itself(call) -> None:
    db = _database()
    db.insert_showcase_if_absent("surface-1", "novosti-ii", TOKEN, NOW, "moderator:editor")
    done = threading.Event()

    def run() -> None:
        call(db)
        done.set()

    with db.lock:
        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        assert not done.wait(0.3), "a showcase method ran while another thread held db.lock"
    assert done.wait(2.0)


def test_a_new_showcase_is_enabled_and_keeps_its_first_token() -> None:
    db = _database()

    first = db.insert_showcase_if_absent("surface-1", "novosti-ii", TOKEN, NOW, "moderator:editor")
    again = db.insert_showcase_if_absent("surface-1", "drugoe-imya", OTHER_TOKEN, LATER, "admin:alexa")

    assert first["token"] == TOKEN and first["slug"] == "novosti-ii"
    assert first["enabled"] == 1
    assert (first["created_at"], first["created_by"]) == (NOW, "moderator:editor")
    assert (first["updated_at"], first["updated_by"]) == (NOW, "moderator:editor")
    assert first["token_rotated_at"] is None
    # A second creation is no creation: the first token and slug stay.
    assert (again["token"], again["slug"], again["created_at"]) == (TOKEN, "novosti-ii", NOW)
    assert db.conn.execute("SELECT COUNT(*) FROM surface_showcases").fetchone()[0] == 1


def test_a_token_belongs_to_one_showcase() -> None:
    db = _database()
    db.insert_showcase_if_absent("surface-1", "odin", TOKEN, NOW, "x")

    with pytest.raises(sqlite3.IntegrityError):
        db.insert_showcase_if_absent("surface-2", "dva", TOKEN, NOW, "x")


def test_a_token_is_looked_up_with_its_channel_and_owner() -> None:
    db = _database()
    _owner(db, "owner-1", status="disabled")
    _channel(db, "surface-1", kind="telegram", owner="owner-1")
    db.insert_showcase_if_absent("surface-1", "odin", TOKEN, NOW, "x")

    head = db.showcase_by_token(TOKEN)

    assert db.showcase_by_token(OTHER_TOKEN) is None
    assert head["surface_id"] == "surface-1"
    assert head["slug"] == "odin" and head["enabled"] == 1
    assert head["kind"] == "telegram"
    assert head["title"] == "Канал surface-1"
    assert head["surface_enabled"] == 1
    assert head["owner_account_id"] == "owner-1"
    assert head["owner_status"] == "disabled"


def test_a_showcase_without_its_channel_is_not_found_by_token() -> None:
    """A deleted channel leaves an inert row: the public read joins the channel."""

    db = _database()
    db.insert_showcase_if_absent("gone", "odin", TOKEN, NOW, "x")

    assert db.showcase_for_surface("gone") is not None
    assert db.showcase_by_token(TOKEN) is None


def test_update_and_rotate_change_only_their_columns() -> None:
    db = _database()
    db.insert_showcase_if_absent("surface-1", "odin", TOKEN, NOW, "moderator:editor")

    assert db.update_showcase("surface-1", slug="dva", enabled=False, at=LATER, by="admin:alexa") is True
    updated = db.showcase_for_surface("surface-1")
    assert (updated["slug"], updated["enabled"], updated["token"]) == ("dva", 0, TOKEN)
    assert (updated["updated_at"], updated["updated_by"]) == (LATER, "admin:alexa")
    assert (updated["created_at"], updated["created_by"]) == (NOW, "moderator:editor")
    assert updated["token_rotated_at"] is None

    assert db.rotate_showcase_token("surface-1", OTHER_TOKEN, "2026-09-29T10:00:00", "moderator:editor") is True
    rotated = db.showcase_for_surface("surface-1")
    assert (rotated["token"], rotated["slug"], rotated["enabled"]) == (OTHER_TOKEN, "dva", 0)
    assert rotated["token_rotated_at"] == "2026-09-29T10:00:00"
    assert (rotated["updated_at"], rotated["updated_by"]) == ("2026-09-29T10:00:00", "moderator:editor")
    assert db.showcase_by_token(TOKEN) is None

    assert db.update_showcase("nothing", slug="x", enabled=True, at=LATER, by="x") is False
    assert db.rotate_showcase_token("nothing", "CCCCCCCCCCCCCCCCCCCCCC", LATER, "x") is False
