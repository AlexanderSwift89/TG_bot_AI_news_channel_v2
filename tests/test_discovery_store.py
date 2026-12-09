"""The search file of Discovery v2 and the rules of the two files (step DS-2.1b, ADR-D03).

`data/discovery.sqlite3` holds what a run finds and nothing a person wrote:
its own connection and lock, its own version, made only while v2 is enabled
and opened whenever it is there, outside every backup. The main database
stays the truth: a pool is written before its run says `ready`, and handed
out only once the run names the same owner. The two files' locks never nest,
and no paid call goes out under the search file's.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database, lock_state
from app.discovery import paid, retention
from app.discovery.store import (
    APPLICATION_ID,
    STORE_VERSION,
    DiscoveryStore,
    PoolEntry,
    StoreMissing,
    commit_pool,
    open_store,
    read_pool,
)
from app.service import AINewsService
from tests.test_schema_snapshot import SNAPSHOTS, render_schema

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 10, 13, 3, 0, 0)


def _service(settings: Settings, **overrides: object) -> AINewsService:
    configured = settings.model_copy(update=overrides)
    return AINewsService(configured, Database(configured.sqlite_path), ContentGenerator(configured))


@pytest.fixture()
def v2(settings: Settings) -> AINewsService:
    """A service with v2 enabled: its search file is made, in memory."""

    return _service(settings, discovery_enabled=True)


def _pragma(conn: sqlite3.Connection, name: str) -> object:
    return conn.execute(f"PRAGMA {name}").fetchone()[0]


def _run(db: Database, run_id: str, owner: str, state: str = "collecting") -> None:
    at = NOW.isoformat()
    db.conn.execute(
        "INSERT INTO discovery_runs(run_id, account_id, payer_account_id, mode, post_date, topic_slug, "
        "brief_version, policy_version, state, created_at, updated_at) "
        "VALUES(?, ?, ?, 'shadow', '2026-10-13', ?, 1, 1, ?, ?, ?)",
        (run_id, owner, owner, run_id.replace("-", "_"), state, at, at),
    )
    db.conn.commit()


def _state(db: Database, run_id: str) -> str:
    return str(db.conn.execute("SELECT state FROM discovery_runs WHERE run_id = ?", (run_id,)).fetchone()[0])


def _entries(prefix: str, ranked: int = 3, unranked: int = 1) -> list[PoolEntry]:
    entries = [
        PoolEntry(
            candidate_id=f"{prefix}-{index}",
            url=f"https://news.example.test/{prefix}/{index}",
            host="news.example.test",
            channel="search",
            title=f"Заголовок {index}",
            lead="Лид материала. " * 10,
            rank=index,
        )
        for index in range(1, ranked + 1)
    ]
    entries += [
        PoolEntry(candidate_id=f"{prefix}-x{index}", url=f"https://other.example.test/{index}", host="other.example.test", channel="feed")
        for index in range(unranked)
    ]
    return entries


# --- when there is a file ---------------------------------------------------------------


def test_no_file_is_made_while_discovery_is_off(settings: Settings, tmp_path: Path) -> None:
    path = tmp_path / "discovery.sqlite3"
    assert DiscoveryStore.open(str(path), create=False) is None
    assert open_store(settings.model_copy(update={"discovery_sqlite_path": str(path)})) is None

    service = _service(settings, discovery_sqlite_path=str(path))
    assert service.discovery_store is None
    counts = retention.run_retention(service, NOW)
    assert not any(name.startswith("store.") for name in counts)
    assert not path.exists()


def test_the_file_is_made_with_its_properties_and_opened_whenever_it_is_there(tmp_path: Path) -> None:
    path = tmp_path / "data" / "discovery.sqlite3"
    store = DiscoveryStore.open(str(path), create=True)
    assert store is not None and path.is_file()
    # `auto_vacuum` is the file's, from its making; `secure_delete` the connection's.
    assert _pragma(store.conn, "auto_vacuum") == 2
    assert _pragma(store.conn, "secure_delete") == 1
    assert _pragma(store.conn, "journal_mode") == "wal"
    assert store.user_version() == STORE_VERSION
    store.close()

    # With v2 switched off the file that is there is opened, not made again.
    reopened = DiscoveryStore.open(str(path), create=False)
    assert reopened is not None
    assert _pragma(reopened.conn, "secure_delete") == 1
    assert _pragma(reopened.conn, "auto_vacuum") == 2
    reopened.close()


def test_a_file_of_another_version_is_made_again(tmp_path: Path) -> None:
    path = tmp_path / "discovery.sqlite3"

    def foreign(version: int, vacuum: str = "INCREMENTAL") -> None:
        # A search file of another version: made by this code once, so it carries its mark.
        conn = sqlite3.connect(path)
        conn.execute(f"PRAGMA auto_vacuum = {vacuum}")
        conn.execute("CREATE TABLE leftovers (x TEXT)")
        conn.execute(f"PRAGMA user_version = {version}")
        conn.execute(f"PRAGMA application_id = {APPLICATION_ID}")
        conn.commit()
        conn.close()

    # v2 off: the outdated file -- texts of an older shape among it -- goes, and none is made.
    foreign(STORE_VERSION + 1)
    assert DiscoveryStore.open(str(path), create=False) is None
    assert not path.exists()

    # v2 on: made again, of this version, without what the old one held.
    foreign(STORE_VERSION + 1)
    store = DiscoveryStore.open(str(path), create=True)
    assert store is not None and store.user_version() == STORE_VERSION
    tables = {row[0] for row in store.conn.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
    assert "leftovers" not in tables and "texts" in tables
    store.close()

    # Of this version but made without the incremental vacuum: not one of ours either.
    path.unlink()
    foreign(STORE_VERSION, vacuum="NONE")
    store = DiscoveryStore.open(str(path), create=True)
    assert store is not None and _pragma(store.conn, "auto_vacuum") == 2
    assert _pragma(store.conn, "application_id") == APPLICATION_ID
    store.close()

    # An empty file -- a start that stopped before the first table -- holds nothing to lose: made again.
    path.unlink()
    path.write_bytes(b"")
    store = DiscoveryStore.open(str(path), create=True)
    assert store is not None and store.user_version() == STORE_VERSION
    store.close()


def _main_database(path: Path) -> None:
    """A stand-in for `data/service.sqlite3`: a table of the service's and its `user_version`, 4."""

    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE moderator_accounts (account_id TEXT PRIMARY KEY)")
    conn.execute("INSERT INTO moderator_accounts VALUES ('the-owners-account')")
    conn.execute("PRAGMA user_version = 4")
    conn.commit()
    conn.close()


def _accounts(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return [row[0] for row in conn.execute("SELECT account_id FROM moderator_accounts")]
    finally:
        conn.close()


@pytest.mark.parametrize("create", [True, False])
def test_a_file_that_is_not_a_search_file_is_never_removed(tmp_path: Path, caplog, create: bool) -> None:
    """G-S2, finding A-5: the store removed any SQLite file of another version at its path -- the main
    database at a mistyped `DISCOVERY_SQLITE_PATH`, a backup copy, the lab's file. Only a file with the
    search file's mark is its to make again; any other is left alone, and the service goes on without it."""

    copy = tmp_path / "backups" / "service-20261013T0300.sqlite3"
    _main_database(copy)

    assert DiscoveryStore.open(str(copy), create=create) is None

    assert _accounts(copy) == ["the-owners-account"]
    assert "is not a search file" in caplog.text


def test_the_search_file_never_deletes_the_main_database_however_its_path_is_spelt(tmp_path: Path) -> None:
    """G-S2, finding A-5: the guard of the settings compared spellings (`Path.absolute()` folds no `..` and
    follows no link), so `data/../data/service.sqlite3` passed, and the first start deleted the main database
    while its own connection had it open."""

    main = tmp_path / "data" / "service.sqlite3"
    _main_database(main)
    spellings = [str(tmp_path / "data" / ".." / "data" / "service.sqlite3"), str(tmp_path / "data" / "." / "service.sqlite3")]
    link = tmp_path / "linked"
    try:
        link.symlink_to(tmp_path / "data", target_is_directory=True)
    except OSError:
        pass  # no symlinks for this user (Windows without the privilege): the spellings still say it
    else:
        spellings.append(str(link / "service.sqlite3"))
    hard = tmp_path / "data" / "same-inode.sqlite3"
    try:
        os.link(main, hard)
    except OSError:
        pass
    else:
        spellings.append(str(hard))

    for spelling in spellings:
        with pytest.raises(ValidationError, match="discovery_sqlite_path"):
            Settings(sqlite_path=str(main), discovery_sqlite_path=spelling, discovery_enabled=False)
        # And were the settings ever fooled, the store would not take the file for its own.
        assert DiscoveryStore.open(spelling, create=True) is None
    assert _accounts(main) == ["the-owners-account"]


def test_a_file_that_cannot_be_opened_is_left_and_the_service_starts(settings: Settings, tmp_path: Path, caplog) -> None:
    path = tmp_path / "discovery.sqlite3"
    path.write_bytes(b"this is not a database at all; " * 64)

    service = _service(settings, discovery_enabled=True, discovery_sqlite_path=str(path))

    assert service.discovery_store is None
    # The operator moves it aside (deployment guide §11.4); the service does not delete it.
    assert path.read_bytes().startswith(b"this is not a database")
    assert "cannot be opened" in caplog.text


def test_a_fresh_search_file_has_the_recorded_shape() -> None:
    """The shape of the file of this `STORE_VERSION`; the snapshots of the versions before stay as their record
    (`discovery_v1.sql` -- a text keyed by its address and day; `discovery_v2.sql` -- and by its own hash, G-S2 I-6;
    `discovery_v3.sql` -- the log keeps where a page's fetch ended and its canonical, G-S2 I-2)."""

    store = DiscoveryStore.open(":memory:", create=True)
    assert store is not None
    snapshot = f"discovery_v{STORE_VERSION}.sql"
    expected = (SNAPSHOTS / snapshot).read_text(encoding="utf-8")
    assert render_schema(store.conn) == expected, (
        f"the search file's shape differs from tests/snapshots/{snapshot}; a change of it is a new "
        "STORE_VERSION, with a new snapshot, in the same commit"
    )


def test_the_tests_never_make_a_search_file_on_disk(settings: Settings) -> None:
    """`tests/conftest.py` points every `Settings()` of the suite at memory."""

    assert Settings().discovery_sqlite_path == ":memory:"
    assert settings.discovery_sqlite_path == ":memory:"


def test_the_labs_service_keeps_its_search_file_in_memory(monkeypatch, tmp_path: Path) -> None:
    """The H10 lab builds the product's service with `model_construct`, which
    reads no environment, and with v2 on: its search file must not land in
    the working directory."""

    from scripts.discovery_lab.h10 import lab_service

    monkeypatch.chdir(tmp_path)
    service = lab_service(deepseek_key="lab-offline", yandex_key="lab-offline", folder="lab-offline")
    assert service.discovery_store is not None and service.discovery_store.path == ":memory:"
    assert not (tmp_path / "data").exists()


def test_the_search_file_is_never_the_database(tmp_path: Path) -> None:
    same = str(tmp_path / "service.sqlite3")
    with pytest.raises(ValidationError, match="discovery_sqlite_path"):
        Settings(sqlite_path=same, discovery_sqlite_path=same)
    Settings(sqlite_path=":memory:", discovery_sqlite_path=":memory:")


def test_no_backup_copies_the_search_file_and_no_restore_touches_it() -> None:
    backup = (ROOT / "deploy" / "backup-backend.sh").read_text(encoding="utf-8")
    assert 'source = sqlite3.connect("/app/data/service.sqlite3")' in backup
    assert "VACUUM INTO" in backup
    assert "discovery" not in backup
    restore = (ROOT / "deploy" / "restore-backend.sh").read_text(encoding="utf-8")
    assert 'DB_FILE="$DATA_DIR/service.sqlite3"' in restore
    assert "discovery" not in restore


# --- the locks ----------------------------------------------------------------------------


def test_the_locks_of_the_two_files_never_nest(v2: AINewsService) -> None:
    store = v2.discovery_store
    assert store is not None

    with v2.db.lock, pytest.raises(RuntimeError, match="never nest"):
        store.ranked("run-1", "acct-1")
    with store.lock:
        with pytest.raises(RuntimeError, match="never nest"):
            v2.db.read_runtime_setting_entry("landing_enabled")
        with pytest.raises(RuntimeError, match="never nest"):
            with v2.db.lock:
                pass
        # A method that holds `db.lock` by its decorator is refused the same way.
        with pytest.raises(RuntimeError, match="never nest"):
            v2.budget_state()

    # Nothing is left counted: each lock alone works as before.
    assert getattr(lock_state, "db_holds", 0) == 0 and getattr(lock_state, "store_holds", 0) == 0
    with v2.db.lock:
        assert v2.db.conn.execute("SELECT 1").fetchone()[0] == 1
    assert store.ranked("run-1", "acct-1") == []


def test_no_paid_call_starts_under_the_search_files_lock(v2: AINewsService) -> None:
    store = v2.discovery_store
    assert store is not None
    owner = v2.admin_account_id

    with store.lock:
        with pytest.raises(RuntimeError, match="search file"):
            with paid.discovery_billing(v2, owner):
                pass
        with pytest.raises(RuntimeError, match="search file"):
            paid.require_billing(v2, provider="deepseek", model="deepseek-v4-flash")
        ran: list[bool] = []
        with ThreadPoolExecutor(max_workers=1) as executor, pytest.raises(RuntimeError, match="search file"):
            paid.submit_in_context(executor, lambda: ran.append(True))
        assert ran == []


def test_parallel_readers_of_the_search_file_get_their_own_pool(v2: AINewsService) -> None:
    """The one connection, as `tests/test_session_concurrency.py` holds the main one to."""

    store = v2.discovery_store
    assert store is not None
    for run_id, owner in (("run-a", "acct-a"), ("run-b", "acct-b")):
        _run(v2.db, run_id, owner)
        commit_pool(v2.db, store, run_id=run_id, account_id=owner, entries=_entries(run_id), state="ready")

    tally: Counter = Counter()
    guard = threading.Lock()
    start = threading.Barrier(8)

    def read(index: int) -> None:
        run_id, owner = (("run-a", "acct-a"), ("run-b", "acct-b"))[index % 2]
        start.wait()
        for _ in range(40):
            pool = read_pool(v2.db, store, run_id=run_id, account_id=owner) or []
            outcome = "own" if pool and all(entry.candidate_id.startswith(run_id) for entry in pool) else "other"
            with guard:
                tally[outcome] += 1

    threads = [threading.Thread(target=read, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert tally == Counter({"own": 8 * 40})


# --- the rules of the two files -------------------------------------------------------------


def test_a_pool_is_committed_before_its_run_says_ready(v2: AINewsService, monkeypatch) -> None:
    store = v2.discovery_store
    assert store is not None
    _run(v2.db, "run-1", "acct-1")
    seen: list[str] = []
    write = store.put_candidates

    def watched(*args, **kwargs):
        written = write(*args, **kwargs)
        # The pool is in the file and committed; the main database has not moved yet.
        seen.append(_state(v2.db, "run-1"))
        return written

    monkeypatch.setattr(store, "put_candidates", watched)
    commit_pool(v2.db, store, run_id="run-1", account_id="acct-1", entries=_entries("run-1"), state="ready", now=NOW)

    assert seen == ["collecting"]
    assert _state(v2.db, "run-1") == "ready"
    pool = read_pool(v2.db, store, run_id="run-1", account_id="acct-1")
    assert [entry.candidate_id for entry in pool or []] == ["run-1-1", "run-1-2", "run-1-3"]


def test_a_failed_pool_leaves_the_run_where_it_was(v2: AINewsService, monkeypatch) -> None:
    store = v2.discovery_store
    assert store is not None
    _run(v2.db, "run-1", "acct-1")

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(store, "put_candidates", broken)
    with pytest.raises(sqlite3.OperationalError):
        commit_pool(v2.db, store, run_id="run-1", account_id="acct-1", entries=_entries("run-1"), state="ready")
    assert _state(v2.db, "run-1") == "collecting"
    assert read_pool(v2.db, store, run_id="run-1", account_id="acct-1") is None

    with pytest.raises(StoreMissing):
        commit_pool(v2.db, None, run_id="run-1", account_id="acct-1", entries=[], state="partial")
    with pytest.raises(ValueError):
        commit_pool(v2.db, store, run_id="run-1", account_id="acct-1", entries=[], state="failed")


def test_a_ready_run_without_its_pool_reads_as_no_pool(v2: AINewsService) -> None:
    """The search file lost or made again, or a copy of the main database put
    back: the run says `ready`, the file has nothing -- the fallback, not a failure."""

    store = v2.discovery_store
    assert store is not None
    _run(v2.db, "run-1", "acct-1", state="ready")
    assert read_pool(v2.db, store, run_id="run-1", account_id="acct-1") is None
    assert read_pool(v2.db, None, run_id="run-1", account_id="acct-1") is None


def test_a_pool_is_handed_only_to_the_owner_its_run_names(v2: AINewsService) -> None:
    store = v2.discovery_store
    assert store is not None
    _run(v2.db, "run-a", "acct-a")
    commit_pool(v2.db, store, run_id="run-a", account_id="acct-a", entries=_entries("run-a"), state="partial")

    assert read_pool(v2.db, store, run_id="run-a", account_id="acct-b") is None
    assert read_pool(v2.db, store, run_id="run-a", account_id="acct-a")
    # A run the main database does not have: whatever the file holds, nothing.
    store.put_candidates("run-ghost", "acct-a", _entries("run-ghost"))
    assert read_pool(v2.db, store, run_id="run-ghost", account_id="acct-a") is None
    # Nor a run that is not ready yet.
    _run(v2.db, "run-c", "acct-a", state="collecting")
    store.put_candidates("run-c", "acct-a", _entries("run-c"))
    assert read_pool(v2.db, store, run_id="run-c", account_id="acct-a") is None


def test_a_lead_longer_than_the_pool_keeps_is_refused() -> None:
    with pytest.raises(ValueError, match="600"):
        PoolEntry(candidate_id="c", url="https://news.example.test/", host="news.example.test", channel="feed", lead="я" * 601)


# --- retention ------------------------------------------------------------------------------


def _fill_store(store: DiscoveryStore, at: datetime) -> None:
    stamp = at.isoformat()
    conn = store.conn
    with store.lock:
        conn.execute(
            "INSERT INTO candidates(run_id, account_id, candidate_id, url, url_sha256, host, channel, lead, "
            "created_at, updated_at) VALUES('run-1', 'acct-1', ?, 'https://n.example.test/', 'h', "
            "'n.example.test', 'feed', ?, ?, ?)",
            (f"c-{stamp}", "лид " * 100, stamp, stamp),
        )
        conn.execute(
            "INSERT INTO stories(run_id, story_id, size, created_at) VALUES('run-1', ?, 2, ?)", (f"s-{stamp}", stamp)
        )
        conn.execute(
            "INSERT INTO feed_cache(url_sha256, body, fetched_at) VALUES(?, ?, ?)",
            (f"f-{stamp}", b"x" * 4000, stamp),
        )
        conn.execute(
            "INSERT INTO fetch_log(created_at, kind, url_sha256, outcome) VALUES(?, 'page', 'h', 'ok')", (stamp,)
        )
        conn.commit()


def _text(store: DiscoveryStore, key: str, fetched_at: datetime, keep_until: datetime | None) -> None:
    with store.lock:
        store.conn.execute(
            "INSERT INTO texts(url_sha256, fetched_on, body, chars, text_sha256, fetched_at, keep_until) "
            "VALUES(?, ?, ?, 4000, 't', ?, ?)",
            (
                key,
                fetched_at.date().isoformat(),
                b"z" * 4000,
                fetched_at.isoformat(),
                keep_until.isoformat() if keep_until else None,
            ),
        )
        store.conn.commit()


def _keys(store: DiscoveryStore, table: str, column: str) -> set[str]:
    with store.lock:
        return {str(row[0]) for row in store.conn.execute(f"SELECT {column} FROM {table}")}


def test_the_search_file_keeps_each_row_for_its_term_and_gives_the_space_back(tmp_path: Path) -> None:
    store = DiscoveryStore.open(str(tmp_path / "discovery.sqlite3"), create=True)
    assert store is not None
    for age in (15, 13, 8, 6):
        _fill_store(store, NOW - timedelta(days=age))
    # A text: the decision on its draft plus 72 hours, seven days at most.
    _text(store, "decided-long-ago", NOW - timedelta(days=5), NOW - timedelta(hours=1))
    _text(store, "decided-lately", NOW - timedelta(days=2), NOW + timedelta(hours=60))
    _text(store, "never-decided", NOW - timedelta(days=2), None)
    _text(store, "seven-days-old", NOW - timedelta(days=7, minutes=1), NOW + timedelta(days=1))
    with store.lock:
        store.conn.execute(
            "INSERT INTO embeddings(provider, model, dims, sha256, vector, created_at, keep_until) VALUES"
            "('yandexai', 'text-search-doc', 256, 'old', ?, ?, ?), ('yandexai', 'text-search-doc', 256, 'kept', ?, ?, ?)",
            (b"v" * 1024, NOW.isoformat(), (NOW - timedelta(minutes=1)).isoformat(),
             b"v" * 1024, NOW.isoformat(), (NOW + timedelta(days=27)).isoformat()),
        )
        store.conn.execute(
            "INSERT INTO robots_cache(origin, body, fetched_at, expires_at) VALUES"
            "('https://old.example.test', 'User-agent: *', ?, ?), ('https://new.example.test', 'User-agent: *', ?, ?)",
            ((NOW - timedelta(hours=25)).isoformat(), (NOW - timedelta(hours=1)).isoformat(),
             NOW.isoformat(), (NOW + timedelta(hours=23)).isoformat()),
        )
        store.conn.commit()

    counts = store.purge(NOW)

    assert counts == {
        "candidates": 1, "stories": 1, "texts": 2, "embeddings": 1, "feed_cache": 3, "robots_cache": 1,
        "fetch_log": 1,
    }
    assert _keys(store, "texts", "url_sha256") == {"decided-lately", "never-decided"}
    assert _keys(store, "embeddings", "sha256") == {"kept"}
    assert _keys(store, "robots_cache", "origin") == {"https://new.example.test"}
    with store.lock:
        # Nothing deleted stays in free pages or in the log.
        assert _pragma(store.conn, "freelist_count") == 0
    assert (tmp_path / "discovery.sqlite3-wal").stat().st_size == 0
    store.close()


class _StoppedCursor:
    def fetchall(self) -> list[object]:
        return []


class _Python311Connection:
    """The search file's connection as Python 3.11's `sqlite3` reads `PRAGMA incremental_vacuum`.

    The pragma frees a page a row, and its rows have no columns: the 3.11
    cursor ends `fetchall()` before the second row, so one page is freed and
    the statement is dropped. Every other call goes to the real connection.
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def execute(self, sql: str, *args: object) -> object:
        cursor = self._conn.execute(sql, *args)
        if sql.lstrip().upper().startswith("PRAGMA INCREMENTAL_VACUUM"):
            return _StoppedCursor()
        return cursor

    def __getattr__(self, name: str) -> object:
        return getattr(self._conn, name)


def test_the_space_is_given_back_however_the_cursor_reads_the_vacuum(tmp_path: Path) -> None:
    """On Python 3.11 a purge gave back one free page a run: the vacuum must not rest on `fetchall()`."""

    store = DiscoveryStore.open(str(tmp_path / "discovery.sqlite3"), create=True)
    assert store is not None
    for age in (15, 13, 8, 6):
        _fill_store(store, NOW - timedelta(days=age))
    _text(store, "decided-long-ago", NOW - timedelta(days=5), NOW - timedelta(hours=1))
    _text(store, "seven-days-old", NOW - timedelta(days=7, minutes=1), NOW + timedelta(days=1))
    store._conn = _Python311Connection(store.conn)

    store.purge(NOW)

    with store.lock:
        assert _pragma(store.conn, "freelist_count") == 0
    store.close()


def test_the_retention_runs_with_discovery_switched_off(settings: Settings, tmp_path: Path) -> None:
    """Plan §2.4: the texts of a file left by an earlier day of v2 go by their
    term whatever the switches say -- and the switch off makes no new file."""

    path = tmp_path / "discovery.sqlite3"
    store = DiscoveryStore.open(str(path), create=True)
    assert store is not None
    _text(store, "old", NOW - timedelta(days=8), None)
    store.close()

    service = _service(settings, discovery_sqlite_path=str(path))
    assert service.settings.discovery_enabled is False
    assert service.discovery_store is not None
    job = service.discovery_job
    job.clock = lambda: NOW
    assert job.run_retention(job.monotonic() + 60)["store.texts"] == 1
    assert _keys(service.discovery_store, "texts", "url_sha256") == set()


def test_the_job_keeps_the_retention_to_once_an_hour_and_to_the_turns_time(v2: AINewsService) -> None:
    job = v2.discovery_job
    clock = {"now": 1000.0}
    job.monotonic = lambda: clock["now"]
    job.clock = lambda: NOW

    assert job.run_retention(clock["now"] + 20) is not None
    assert job.run_retention(clock["now"] + 20) is None
    clock["now"] += retention.RETENTION_INTERVAL_SECONDS
    # The turn's time is spent: the next turn's.
    assert job.run_retention(clock["now"] - 1) is None
    assert job.run_retention(clock["now"] + 20) is not None


def _at(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat()


def test_the_journals_of_v2_in_the_main_database_are_kept_for_their_terms(v2: AINewsService) -> None:
    db = v2.db
    conn = db.conn
    for days in (91, 89):
        conn.execute(
            "INSERT INTO policy_sync_runs(register, started_at, status) VALUES('extremist_orgs', ?, 'ok')", (_at(days),)
        )
        conn.execute(
            "INSERT INTO discovery_runs(run_id, account_id, payer_account_id, mode, post_date, topic_slug, "
            "brief_version, policy_version, state, created_at, updated_at) "
            "VALUES(?, 'acct-1', 'acct-1', 'shadow', ?, 'mortgage', 1, 1, 'ready', ?, ?)",
            (f"run-{days}", _at(days)[:10], _at(days), _at(days)),
        )
        conn.execute(
            "INSERT INTO discovery_operations(purpose, account_id, payer_account_id, policy_version, state, "
            "created_at, updated_at) VALUES('run', 'acct-1', 'acct-1', 1, 'closed', ?, ?)",
            (_at(days), _at(days)),
        )
    for days in (366, 364):
        conn.execute(
            "INSERT INTO discovery_queries(created_at, kind, channel, purpose, account_id, policy_version, outcome) "
            "VALUES(?, 'search', 'gnews', 'v1_day', 'acct-1', 1, 'sent')",
            (_at(days),),
        )
    for decision_id, days, text in (("D-OLD", 366, None), ("D-REFUSED", 91, "сырой ввод"), ("D-NEW", 10, "свежий ввод")):
        conn.execute(
            "INSERT INTO policy_decisions(decision_id, created_at, account_id, kind, policy_version, outcome, actor, "
            "input_sha256, input_text) VALUES(?, ?, 'acct-1', 'topic_verdict', 1, 'refused', 'system', 'h', ?)",
            (decision_id, _at(days), text),
        )
    for day in ("2026-09-12", "2026-09-14"):
        conn.execute(
            "INSERT INTO discovery_quota_days(account_id, local_day, mode, kind, used, updated_at) "
            "VALUES('acct-1', ?, 'all', 'search', 3, ?)",
            (day, NOW.isoformat()),
        )
    conn.commit()

    counts = retention.purge_journals(db, timezone=v2.settings.timezone, now=NOW)

    assert counts == {
        "policy_sync_runs": 1,
        "discovery_queries": 1,
        "policy_decisions": 1,
        "policy_decisions_input_cleared": 1,
        "discovery_runs": 1,
        "discovery_operations": 1,
        "discovery_quota_days": 1,
    }
    decisions = {row[0]: row[1] for row in conn.execute("SELECT decision_id, input_text FROM policy_decisions")}
    # The raw input goes after 90 days; the decision, its category and hash stay a year (POL-03).
    assert decisions == {"D-REFUSED": None, "D-NEW": "свежий ввод"}
    assert [row[0] for row in conn.execute("SELECT local_day FROM discovery_quota_days")] == ["2026-09-14"]
