"""The search file of Discovery v2, `data/discovery.sqlite3`: one connection, its own lock, its own version.

ADR-D03 and `docs/discovery/stage2/plan.md` §2.3. What a run finds -- its
candidates and their leads, the full texts of the pages, the vectors, the
stories, the caches of feeds and `robots.txt`, the details of every fetch --
lives here and not in `data/service.sqlite3`. The main file is copied every
night and before every deploy and the copies are kept for a month: a megabyte
there is some thirty on the disk, and a text may not outlive decision R-D7 in
any copy. This file is in no backup (`deploy/backup-backend.sh` copies the
main one alone), and losing it costs the pools of the current days and the
caches, never what a person wrote: the main database stays the truth.

**One connection, one lock.** As `Database`: one `sqlite3` connection for
every thread, the cache of statements off (`cached_statements=0`, the bug of
`tests/test_session_concurrency.py`), WAL, a busy timeout. Every method takes
the file's lock itself, and nothing outside this module touches the
connection. The lock refuses to be taken under `db.lock`, and `db.lock`
refuses to be taken under it (`app.db.StoreLock`); the network never runs
under it -- the guard of the paid calls asks for it (`app/discovery/paid.py`).

**The file's own properties.** `auto_vacuum=INCREMENTAL` is a property of the
file: it is set the moment the file is made, before its first table.
`secure_delete=ON` is a property of the connection: it is set at every
opening, so a deleted text is overwritten in the file. After a retention pass
that deleted anything, `incremental_vacuum` gives the free pages back and
`wal_checkpoint(TRUNCATE)` empties the log: what was deleted stays neither in
free pages nor in the WAL.

**Its own version.** `PRAGMA user_version` of this file is `STORE_VERSION`,
and the schema never migrates: a file of another version, or one made
without `auto_vacuum`, is removed with its `-wal` and `-shm` and made again
when v2 may make it. What is lost is caches and data of fourteen days at
most; a day whose pool is gone goes by its owner's fallback. Only a search
file is ever removed: the file carries the store's mark,
`PRAGMA application_id = APPLICATION_ID`, from its making, and a file at the
path without it -- the main database at a mistyped `DISCOVERY_SQLITE_PATH`,
a backup copy -- is left alone, logged, and the service goes on without a
store (G-S2, finding A-5). An empty file, a start that stopped before the
first table, holds nothing to lose and is made again.

**When there is a file.** It is *made* only while `DISCOVERY_ENABLED=true`; a
file that is already there is *opened* whatever the switch says, because the
retention of its texts (R-D7) and the poll of the operations already paid for
go on with v2 switched off (ADR-D01 item 3). No file and v2 off: there is no
store (`open_store` returns `None`), the retention is an empty pass and a pool
reads as absent. A file that cannot be opened is logged and left alone: the
service starts without it, and the operator moves it aside
(`docs/deployment/deployment-guide.ru.md` §11.4).

**The rules of the two files** (ADR-D03 items 4-5) are the two functions at
the end. `commit_pool` writes a run's pool here, commits, and only then marks
the run `ready` or `partial` in the main database: a reader trusts the main
database, so a run marked ready without its pool falls back, and a pool
without its run is an orphan nobody reads and the retention drops.
`read_pool` hands a pool out only once the run in the main database names the
same owner. The two locks are taken one after the other, never one inside the
other.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import sqlite3
import sys
import zlib
from array import array
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.db import Database, StoreLock
from app.time_utils import utc_now_naive

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.config import Settings

logger = logging.getLogger(__name__)

STORE_VERSION = 3
# The search file's mark, the 32-bit number at offset 68 of an SQLite header
# (`PRAGMA application_id`): «AIND». A file without it is not this store's to remove.
APPLICATION_ID = 0x41494E44
MEMORY = ":memory:"

# How long each kind of row lives (plan §2.3). The texts' clock is the
# decision on the last draft that refers to them plus 72 hours, which the
# desk writes into `texts.keep_until` (`hold_texts`), and seven days from the
# fetch whatever happens (R-D7); a vector's -- three days for a candidate's,
# thirty for a selected one's -- is written by the step that stores it, into
# `embeddings.keep_until`, as `robots.txt`'s day is into `expires_at`.
CANDIDATE_DAYS = 14
STORY_DAYS = 14
FETCH_LOG_DAYS = 14
TEXT_MAX_DAYS = 7
TEXT_HOLD = timedelta(hours=72)
FEED_CACHE_DAYS = 7
# A vector's terms (`docs/discovery/05-ranking.md` §5.3): a candidate's for
# three days from its last use -- the link of a story from yesterday to today,
# and a regeneration of the draft -- a selected one's for thirty, the memory of
# novelty being the owner's posts of fourteen days with room to spare.
VECTOR_DAYS = 3
SELECTED_VECTOR_DAYS = 30
# How many keys one statement names: SQLite's own limit of variables is 999 in
# older builds.
_KEYS_PER_STATEMENT = 500
# The lead a candidate keeps is the input of its vector and the pool's
# promise of decision R-D29: at most 600 characters, for fourteen days.
LEAD_MAX_CHARS = 600
# The longest text kept. A news article is a few thousand characters; what
# the extractor brings past this is a page of something else, and is cut.
TEXT_MAX_CHARS = 200_000
# UTF-8 spends at most four bytes on a character: the most a kept text inflates to.
_UTF8_MAX = 4
# The most a cached feed inflates to: fifty entries are a few hundred kilobytes.
_FEED_CACHE_BYTES = 8 * 1024 * 1024

# How much of the file a scan reads under one hold of its lock (`drop_site`):
# rows of the candidates, the log and `robots.txt` -- and cached feeds, each
# up to `_FEED_CACHE_BYTES` once inflated, which is done with the lock free.
SCAN_ROWS = 500
SCAN_FEEDS = 16

# The states of a run, in the main database, under which its pool may be read.
POOL_STATES = ("ready", "partial")

SCHEMA = """
-- The candidates of a run (plan §2.3; `docs/discovery/05-ranking.md`): one
-- row per page a run found, the lead the vector is made of -- at most 600
-- characters, R-D29 -- its date and where the date came from, its story,
-- its score and, once ranked, its place in the pool. `run_id` is the key of
-- `discovery_runs` in the main database, and the only owner a row has:
-- `account_id` is a copy, for the retention and for debugging, never the
-- truth (ADR-D03 item 5). The pool is the rows of a run with a `rank`.
-- Kept 14 days (decision C10 of `docs/discovery/99-conclusion.md`).
CREATE TABLE IF NOT EXISTS candidates (
  id INTEGER PRIMARY KEY,
  run_id TEXT NOT NULL,
  account_id TEXT NOT NULL,
  candidate_id TEXT NOT NULL,
  url TEXT NOT NULL,
  url_sha256 TEXT NOT NULL,
  host TEXT NOT NULL,
  channel TEXT NOT NULL,
  title TEXT,
  lead TEXT,
  language TEXT,
  published_at TEXT,
  date_source TEXT,
  story_id TEXT,
  score REAL,
  rank INTEGER,
  text_status TEXT,
  features_json TEXT NOT NULL DEFAULT '{}',
  flags_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(run_id, candidate_id)
);
CREATE INDEX IF NOT EXISTS idx_candidates_created ON candidates(created_at);

-- The full text of a page, compressed with zlib (plan §2.3, R-D7): shared by
-- every owner whose run fetched the page that day, keyed by the hash of the
-- address, the day of the fetch and the hash of the text -- none says whose
-- brief asked. Another text of the same address that day -- a counter, an
-- «updated» line -- is a row of its own: one owner's fetch never takes away
-- the text another owner's candidate refers to (version 2, G-S2 I-6).
-- `chars` and `text_sha256` check what is read back (`99` §8). `keep_until` is
-- the decision on the last draft that refers to the text plus 72 hours; the
-- text goes then, and seven days after `fetched_at` in any case.
CREATE TABLE IF NOT EXISTS texts (
  url_sha256 TEXT NOT NULL,
  fetched_on TEXT NOT NULL,
  body BLOB NOT NULL,
  chars INTEGER NOT NULL,
  text_sha256 TEXT NOT NULL,
  fetched_at TEXT NOT NULL,
  keep_until TEXT,
  PRIMARY KEY(url_sha256, fetched_on, text_sha256)
);
CREATE INDEX IF NOT EXISTS idx_texts_fetched ON texts(fetched_at);
CREATE INDEX IF NOT EXISTS idx_texts_keep ON texts(keep_until);

-- A vector of a text, shared: keyed by the model and the hash of what was
-- embedded, never by an owner (ADR-D03 item 7). `model_version` is what the
-- provider answered -- a value, not part of the key. `keep_until` -- three
-- days for a candidate's vector, thirty for a selected one's.
CREATE TABLE IF NOT EXISTS embeddings (
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  dims INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  vector BLOB NOT NULL,
  model_version TEXT,
  created_at TEXT NOT NULL,
  keep_until TEXT NOT NULL,
  PRIMARY KEY(provider, model, dims, sha256)
);
CREATE INDEX IF NOT EXISTS idx_embeddings_keep ON embeddings(keep_until);

-- The stories of a run: the candidates about one event, its head and its
-- size -- what the desk shows as «ещё N о том же». Kept 14 days.
CREATE TABLE IF NOT EXISTS stories (
  run_id TEXT NOT NULL,
  story_id TEXT NOT NULL,
  head_candidate_id TEXT,
  size INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  PRIMARY KEY(run_id, story_id)
);
CREATE INDEX IF NOT EXISTS idx_stories_created ON stories(created_at);

-- The cache of a feed, shared by every catalogue that lists it, so a feed in
-- two owners' catalogues is fetched once (plan §2.3, step 2.5): the validators
-- of the conditional GET and what the last body gave, keyed by the hash of the
-- feed's address -- the address itself is in the catalogues, `owner_sources`.
-- `body` is the feed's title and newest entries, zlib-compressed JSON, never
-- the feed as it came: their full texts are in `texts`, by their own term
-- (`app/discovery/feeds.py`); `body_sha256` is the hash of the feed as it came,
-- `entries` how many it gave. `fetched_at` -- the last poll, whatever it
-- brought; `changed_at` -- when the body was another one than before. Kept
-- seven days after the last poll.
CREATE TABLE IF NOT EXISTS feed_cache (
  url_sha256 TEXT PRIMARY KEY,
  etag TEXT,
  last_modified TEXT,
  body BLOB,
  body_sha256 TEXT,
  http_status INTEGER,
  entries INTEGER,
  fetched_at TEXT NOT NULL,
  changed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_feed_cache_fetched ON feed_cache(fetched_at);

-- `robots.txt` of an origin (RFC 9309, step 2.3b): the rules as read and the
-- status they came with, until `expires_at`, a day after the fetch.
CREATE TABLE IF NOT EXISTS robots_cache (
  origin TEXT PRIMARY KEY,
  http_status INTEGER,
  body TEXT,
  fetched_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_robots_cache_expires ON robots_cache(expires_at);

-- The details of every fetch and poll (plan §2.3, ADR-D03 item 8): the polls
-- of feeds, `robots.txt` and the probes of a catalogue, which the journal of
-- the main database (`discovery_queries`, the evidence of searches and page
-- loads) does not take. A page a gate dropped (Q6) leaves its hash and the
-- reason and no address. `reason` is a code. `final_url` -- where a page's
-- fetch ended when a redirect took it elsewhere, `canonical` -- the address
-- the page names as its own: a publisher's refusal finds by them the text of
-- a page asked by another address (version 3, G-S2 I-2). Kept 14 days.
CREATE TABLE IF NOT EXISTS fetch_log (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL,
  kind TEXT NOT NULL,
  account_id TEXT,
  run_id TEXT,
  url_sha256 TEXT NOT NULL,
  url TEXT,
  outcome TEXT NOT NULL,
  reason TEXT,
  http_status INTEGER,
  bytes INTEGER,
  elapsed_ms INTEGER,
  final_url TEXT,
  canonical TEXT
);
CREATE INDEX IF NOT EXISTS idx_fetch_log_created ON fetch_log(created_at);
"""


class StoreMissing(RuntimeError):
    """A pool was to be written, and there is no search file."""


@dataclass(frozen=True, slots=True)
class PoolEntry:
    """One candidate of a run, as the pool keeps it."""

    candidate_id: str
    url: str
    host: str
    channel: str
    title: str | None = None
    lead: str | None = None
    language: str | None = None
    published_at: str | None = None
    date_source: str | None = None
    story_id: str | None = None
    score: float | None = None
    rank: int | None = None
    text_status: str | None = None
    features: Mapping[str, Any] = field(default_factory=dict)
    flags: Sequence[str] = ()

    def __post_init__(self) -> None:
        if self.lead is not None and len(self.lead) > LEAD_MAX_CHARS:
            raise ValueError(f"a pool lead must be at most {LEAD_MAX_CHARS} characters")

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> PoolEntry:
        return cls(
            candidate_id=row["candidate_id"],
            url=row["url"],
            host=row["host"],
            channel=row["channel"],
            title=row["title"],
            lead=row["lead"],
            language=row["language"],
            published_at=row["published_at"],
            date_source=row["date_source"],
            story_id=row["story_id"],
            score=row["score"],
            rank=row["rank"],
            text_status=row["text_status"],
            features=json.loads(row["features_json"] or "{}"),
            flags=tuple(json.loads(row["flags_json"] or "[]")),
        )


@dataclass(frozen=True, slots=True)
class RobotsEntry:
    """An origin's answer for `robots.txt` as kept: the status (`None` -- no answer came), the text, its term."""

    http_status: int | None
    body: str | None
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class FeedCache:
    """A feed as `feed_cache` keeps it (step 2.5): its validators, its title and entries, when it was asked.

    `entries` is `None` for a feed that was asked and never parsed -- its polls
    failed: its row only says when it was last asked.
    """

    url_sha256: str
    etag: str | None
    last_modified: str | None
    title: str | None
    entries: list[dict[str, Any]] | None
    body_sha256: str | None
    http_status: int | None
    polled_at: datetime
    changed_at: datetime | None


@dataclass(frozen=True, slots=True)
class TextRef:
    """A kept text: its key in `texts` and the size and hash it is read back against (`99` §8).

    What a candidate keeps of its text (step 2.9) and what a draft refers to:
    `read_text` hands back exactly this text or nothing -- never another one
    the same address answered later that day.
    """

    url_sha256: str
    fetched_on: str
    chars: int
    text_sha256: str


@dataclass(frozen=True, slots=True)
class KeptVector:
    """A vector as `embeddings` keeps it: its values, the model's version it was made by, when."""

    values: tuple[float, ...]
    model_version: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class StoryRow:
    """A story of a run as `stories` keeps it: its id, its head candidate, how many candidates it has."""

    story_id: str
    head_candidate_id: str | None
    size: int


def url_digest(url: str) -> str:
    """sha256 of an address as fetched: the key of the shared caches."""

    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def text_digest(text: str) -> str:
    """sha256 of a text as kept, its UTF-8."""

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def encode_vector(values: Sequence[float]) -> bytes:
    """A vector as kept: float32, little-endian on any machine -- 1 KiB for 256 dimensions (`05` §1.5)."""

    packed = array("f", values)
    if sys.byteorder != "little":
        packed.byteswap()
    return packed.tobytes()


def decode_vector(blob: bytes, dims: int) -> tuple[float, ...] | None:
    """The values of a kept vector, or `None` for a row that is not `dims` finite float32 numbers."""

    if dims < 1 or len(blob) != dims * 4:
        return None
    packed = array("f")
    packed.frombytes(blob)
    if sys.byteorder != "little":
        packed.byteswap()
    values = tuple(packed)
    return values if all(math.isfinite(value) for value in values) else None


def _chunks(keys: Sequence[str]) -> Iterable[Sequence[str]]:
    for start in range(0, len(keys), _KEYS_PER_STATEMENT):
        yield keys[start : start + _KEYS_PER_STATEMENT]


def _connect(target: str, *, uri: bool = False) -> sqlite3.Connection:
    conn = sqlite3.connect(target, uri=uri, check_same_thread=False, cached_statements=0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def _ours(conn: sqlite3.Connection) -> bool:
    """Whether the file is a search file at all: its mark -- or no table in it, nothing to lose."""

    if conn.execute("PRAGMA application_id").fetchone()[0] == APPLICATION_ID:
        return True
    return conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0] == 0


def _current(conn: sqlite3.Connection) -> bool:
    """Whether the file is one this code made: its mark, its version, and the vacuum it was made with."""

    mark = conn.execute("PRAGMA application_id").fetchone()[0]
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    vacuum = conn.execute("PRAGMA auto_vacuum").fetchone()[0]
    return mark == APPLICATION_ID and version == STORE_VERSION and vacuum == 2


def _make(conn: sqlite3.Connection, *, memory: bool) -> None:
    # The order matters: `auto_vacuum` can change only before the first table.
    conn.execute("PRAGMA auto_vacuum = INCREMENTAL")
    if not memory:
        conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    conn.execute(f"PRAGMA application_id = {APPLICATION_ID}")
    conn.execute(f"PRAGMA user_version = {STORE_VERSION}")
    conn.commit()


def _remove(path: Path) -> None:
    for name in (path.name, f"{path.name}-wal", f"{path.name}-shm"):
        (path.parent / name).unlink(missing_ok=True)


class DiscoveryStore:
    """The one connection to the search file, behind its own lock."""

    def __init__(self, conn: sqlite3.Connection, path: str) -> None:
        self.path = path
        self.lock = StoreLock()
        self._conn = conn
        # A property of the connection, not of the file: at every opening.
        conn.execute("PRAGMA secure_delete = ON")
        if path != MEMORY:
            conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)

    @classmethod
    def open(cls, path: str, *, create: bool) -> DiscoveryStore | None:
        """The store over `path`: opened if the file is there, made only if `create`, else `None`.

        `:memory:` is a file that is never there before: made when `create`, else none.
        """

        if path == MEMORY:
            if not create:
                return None
            conn = _connect(MEMORY)
            _make(conn, memory=True)
            return cls(conn, path)
        file = Path(path)
        conn: sqlite3.Connection | None = None
        try:
            if file.exists():
                # `mode=rw`: opening never makes a file, even if this one went
                # away between the check and the call.
                conn = _connect(file.absolute().as_uri() + "?mode=rw", uri=True)
                if _current(conn):
                    return cls(conn, path)
                ours = _ours(conn)
                conn.close()
                conn = None
                if not ours:
                    logger.error(
                        "discovery store: %s is not a search file (no mark of the store); it is left alone and the "
                        "service goes on without it -- check DISCOVERY_SQLITE_PATH (deployment guide §11.4)",
                        file.name,
                    )
                    return None
                _remove(file)
                logger.warning(
                    "discovery store: %s was not of version %s with incremental vacuum; removed", file.name, STORE_VERSION
                )
            if not create:
                return None
            file.parent.mkdir(parents=True, exist_ok=True)
            conn = _connect(str(file))
            _make(conn, memory=False)
            return cls(conn, path)
        except sqlite3.DatabaseError as exc:
            if conn is not None:
                conn.close()
            # Not a reason for the service not to start: the search file holds
            # no data of a person, and v2 falls back without it.
            logger.error(
                "discovery store: %s cannot be opened (%s); the service goes on without it -- "
                "move the file with its -wal and -shm aside (deployment guide §11.4)",
                file.name,
                type(exc).__name__,
            )
            return None

    @property
    def conn(self) -> sqlite3.Connection:
        return self._conn

    def close(self) -> None:
        with self.lock:
            self._conn.close()

    def user_version(self) -> int:
        with self.lock:
            return int(self._conn.execute("PRAGMA user_version").fetchone()[0])

    # --- the pool ------------------------------------------------------------------------

    _CANDIDATE_COLUMNS = (
        "run_id, account_id, candidate_id, url, url_sha256, host, channel, title, lead, language, published_at, "
        "date_source, story_id, score, rank, text_status, features_json, flags_json, created_at, updated_at"
    )

    @staticmethod
    def _candidate_rows(run_id: str, account_id: str, entries: Iterable[PoolEntry], stamp: str) -> list[tuple[Any, ...]]:
        return [
            (
                run_id, account_id, entry.candidate_id, entry.url, url_digest(entry.url), entry.host, entry.channel,
                entry.title, entry.lead, entry.language, entry.published_at, entry.date_source, entry.story_id,
                entry.score, entry.rank, entry.text_status,
                json.dumps(dict(entry.features), ensure_ascii=False, sort_keys=True),
                json.dumps(list(entry.flags), ensure_ascii=False),
                stamp, stamp,
            )
            for entry in entries
        ]

    def put_candidates(
        self, run_id: str, account_id: str, entries: Iterable[PoolEntry], *, now: datetime | None = None
    ) -> int:
        """Write a run's candidates, a new one or a better-known one again; committed. How many."""

        rows = self._candidate_rows(run_id, account_id, entries, (now or utc_now_naive()).isoformat())
        with self.lock:
            self._conn.executemany(
                f"""
                INSERT INTO candidates({self._CANDIDATE_COLUMNS})
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id, candidate_id) DO UPDATE SET
                  url = excluded.url, url_sha256 = excluded.url_sha256, host = excluded.host,
                  channel = excluded.channel, title = excluded.title, lead = excluded.lead,
                  language = excluded.language, published_at = excluded.published_at,
                  date_source = excluded.date_source, story_id = excluded.story_id, score = excluded.score,
                  rank = excluded.rank, text_status = excluded.text_status,
                  features_json = excluded.features_json, flags_json = excluded.flags_json,
                  updated_at = excluded.updated_at
                """,
                rows,
            )
            self._conn.commit()
        return len(rows)

    def add_candidates(
        self, run_id: str, account_id: str, entries: Iterable[PoolEntry], *, now: datetime | None = None
    ) -> int:
        """Write the run's candidates it does not have yet, leaving the ones it has as they are; committed. How many new.

        A run meets one address again and again -- the same entry of a feed
        at every poll, a page in two searches -- and what a fetch has learnt of
        it since must not go back to what it came with (step 2.9).
        """

        rows = self._candidate_rows(run_id, account_id, entries, (now or utc_now_naive()).isoformat())
        with self.lock:
            before = self._conn.total_changes
            self._conn.executemany(
                f"INSERT INTO candidates({self._CANDIDATE_COLUMNS}) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(run_id, candidate_id) DO NOTHING",
                rows,
            )
            added = self._conn.total_changes - before
            self._conn.commit()
        return added

    def candidates(
        self,
        run_id: str,
        account_id: str,
        *,
        statuses: Sequence[str] | None = None,
        channel: str | None = None,
        limit: int | None = None,
    ) -> list[PoolEntry]:
        """A run's candidates as written, oldest first: those of `statuses` and `channel`, `limit` at most."""

        query = "SELECT * FROM candidates WHERE run_id = ? AND account_id = ?"
        params: list[Any] = [run_id, account_id]
        if statuses is not None:
            query += f" AND text_status IN ({', '.join('?' for _ in statuses)})"
            params.extend(statuses)
        if channel is not None:
            query += " AND channel = ?"
            params.append(channel)
        query += " ORDER BY id"
        if limit is not None:
            query += " LIMIT ?"
            params.append(limit)
        with self.lock:
            rows = self._conn.execute(query, tuple(params)).fetchall()
        return [PoolEntry.from_row(row) for row in rows]

    def candidate_count(self, run_id: str, account_id: str) -> int:
        """How many candidates the run has."""

        with self.lock:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM candidates WHERE run_id = ? AND account_id = ?", (run_id, account_id)
            ).fetchone()
        return int(row[0])

    def drop_candidate(self, run_id: str, candidate_id: str) -> int:
        """One candidate out of its run -- its page was refused by a gate of the policy on the way; committed. How many."""

        return self.drop_candidates(run_id, (candidate_id,))

    def drop_candidates(self, run_id: str, candidate_ids: Sequence[str]) -> int:
        """Candidates out of their run in one transaction -- a site the owner excluded, a page refused. How many."""

        if not candidate_ids:
            return 0
        with self.lock:
            dropped = 0
            for start in range(0, len(candidate_ids), 500):
                chunk = list(candidate_ids[start : start + 500])
                marks = ", ".join("?" for _ in chunk)
                dropped += int(
                    self._conn.execute(
                        f"DELETE FROM candidates WHERE run_id = ? AND candidate_id IN ({marks})", (run_id, *chunk)
                    ).rowcount
                    or 0
                )
            self._conn.commit()
        return dropped

    def note_candidates(
        self,
        run_id: str,
        account_id: str,
        notes: Iterable[tuple[str, Mapping[str, Any], Sequence[str]]],
        *,
        now: datetime | None = None,
    ) -> int:
        """The features and flags of candidates the run already has, in one transaction; committed. How many rows.

        An update and never an insert: a candidate «Исключить сайт» took out
        of the run meanwhile (an HTTP thread, `DayRuns.drop_excluded_site`)
        is not brought back by a vector or a grade written after it (step
        DS-3.3). `notes` -- `(candidate id, features, flags)`, each written whole.
        """

        stamp = (now or utc_now_naive()).isoformat()
        rows = [
            (
                json.dumps(dict(features), ensure_ascii=False, sort_keys=True),
                json.dumps(list(flags), ensure_ascii=False),
                stamp,
                run_id,
                account_id,
                candidate_id,
            )
            for candidate_id, features, flags in notes
        ]
        if not rows:
            return 0
        with self.lock:
            before = self._conn.total_changes
            self._conn.executemany(
                "UPDATE candidates SET features_json = ?, flags_json = ?, updated_at = ? "
                "WHERE run_id = ? AND account_id = ? AND candidate_id = ?",
                rows,
            )
            changed = self._conn.total_changes - before
            self._conn.commit()
        return changed

    def ranked(self, run_id: str, account_id: str) -> list[PoolEntry]:
        """The pool of a run as written: its ranked candidates, in their order. No check of the run."""

        with self.lock:
            rows = self._conn.execute(
                "SELECT * FROM candidates WHERE run_id = ? AND account_id = ? AND rank IS NOT NULL ORDER BY rank",
                (run_id, account_id),
            ).fetchall()
        return [PoolEntry.from_row(row) for row in rows]

    # --- robots.txt (step 2.3b) ------------------------------------------------------------

    def robots_entry(self, origin: str, now: datetime | None = None) -> RobotsEntry | None:
        """What an origin's `robots.txt` answered, while it still holds (`expires_at` is later than `now`)."""

        stamp = (now or utc_now_naive()).isoformat()
        with self.lock:
            row = self._conn.execute(
                "SELECT http_status, body, expires_at FROM robots_cache WHERE origin = ? AND expires_at > ?",
                (origin, stamp),
            ).fetchone()
        if row is None:
            return None
        return RobotsEntry(row["http_status"], row["body"], datetime.fromisoformat(row["expires_at"]))

    def put_robots(
        self, origin: str, *, http_status: int | None, body: str | None, fetched_at: datetime, expires_at: datetime
    ) -> None:
        """Keep an origin's answer for `robots.txt` -- its status, its text -- until `expires_at`; committed."""

        with self.lock:
            self._conn.execute(
                """
                INSERT INTO robots_cache(origin, http_status, body, fetched_at, expires_at) VALUES(?, ?, ?, ?, ?)
                ON CONFLICT(origin) DO UPDATE SET
                  http_status = excluded.http_status, body = excluded.body,
                  fetched_at = excluded.fetched_at, expires_at = excluded.expires_at
                """,
                (origin, http_status, body, fetched_at.isoformat(), expires_at.isoformat()),
            )
            self._conn.commit()

    # --- the texts (step 2.4, R-D7) --------------------------------------------------------

    def put_text(self, url_sha256: str, text: str, *, fetched_at: datetime) -> TextRef:
        """Keep the full text of an address for the day of its fetch; committed. Its reference.

        One row per address, day and text, shared by every owner whose run
        met the address that day -- no key says whose brief asked. The same
        text again changes nothing, its seven days included; another text of
        the same address that day is kept beside it, so a reference to either
        reads back what it referred to.
        """

        if len(text) > TEXT_MAX_CHARS:
            raise ValueError(f"a kept text is at most {TEXT_MAX_CHARS} characters")
        data = text.encode("utf-8")
        ref = TextRef(url_sha256, fetched_at.date().isoformat(), len(text), hashlib.sha256(data).hexdigest())
        body = zlib.compress(data, 6)
        with self.lock:
            self._conn.execute(
                """
                INSERT INTO texts(url_sha256, fetched_on, body, chars, text_sha256, fetched_at, keep_until)
                VALUES(?, ?, ?, ?, ?, ?, NULL)
                ON CONFLICT(url_sha256, fetched_on, text_sha256) DO NOTHING
                """,
                (ref.url_sha256, ref.fetched_on, body, ref.chars, ref.text_sha256, fetched_at.isoformat()),
            )
            self._conn.commit()
        return ref

    def read_text(self, url_sha256: str, fetched_on: str, *, text_sha256: str | None = None) -> str | None:
        """The text kept under the key -- the one of `text_sha256`, else the latest of the day -- checked.

        `None` when there is none, or when it does not read back as it was
        written: a row that fails its own size or hash is not trusted and is
        dropped.
        """

        query = "SELECT body, chars, text_sha256 FROM texts WHERE url_sha256 = ? AND fetched_on = ?"
        params: tuple[str, ...] = (url_sha256, fetched_on)
        if text_sha256 is not None:
            query += " AND text_sha256 = ?"
            params += (text_sha256,)
        with self.lock:
            row = self._conn.execute(query + " ORDER BY fetched_at DESC LIMIT 1", params).fetchone()
        if row is None:
            return None
        text = _inflate_text(bytes(row["body"]), int(row["chars"]))
        if text is None or len(text) != row["chars"] or text_digest(text) != row["text_sha256"]:
            logger.warning("discovery store: a kept text failed its size or hash and was dropped")
            with self.lock:
                self._conn.execute(
                    "DELETE FROM texts WHERE url_sha256 = ? AND fetched_on = ? AND text_sha256 = ?",
                    (url_sha256, fetched_on, row["text_sha256"]),
                )
                self._conn.commit()
            return None
        return text

    def hold_texts(self, refs: Iterable[TextRef | tuple[str, str]], *, decided_at: datetime) -> int:
        """The desk's decision on a draft that refers to these texts: each is kept until it plus 72 hours.

        A `TextRef` holds the text it names; a pair of an address and a day,
        every text of that address that day. Never shortened: the clock of a
        text is the decision on the *last* draft that refers to it (R-D7).
        Seven days from the fetch still end it whatever is held (`purge`). How
        many rows moved.
        """

        until = (decided_at + TEXT_HOLD).isoformat()
        moved = 0
        with self.lock:
            for ref in refs:
                if isinstance(ref, TextRef):
                    where = "url_sha256 = ? AND fetched_on = ? AND text_sha256 = ?"
                    key: tuple[str, ...] = (ref.url_sha256, ref.fetched_on, ref.text_sha256)
                else:
                    where, key = "url_sha256 = ? AND fetched_on = ?", tuple(ref)
                moved += int(
                    self._conn.execute(
                        f"UPDATE texts SET keep_until = ? WHERE {where} AND (keep_until IS NULL OR keep_until < ?)",
                        (until, *key, until),
                    ).rowcount
                    or 0
                )
            self._conn.commit()
        return moved

    def drop_texts(self, url_sha256: str) -> int:
        """Drop every kept text of an address, whatever its day: its publisher refused it (R-D7, item 8). How many."""

        with self.lock:
            dropped = int(self._conn.execute("DELETE FROM texts WHERE url_sha256 = ?", (url_sha256,)).rowcount or 0)
            self._conn.commit()
            if dropped:
                self._give_back()
        return dropped

    def drop_material(self, url_sha256: str) -> dict[str, int]:
        """Gate Q8: nothing of a material is kept -- its texts, its candidates in every run, its address in the log.

        What stays is what `07` §5.3 keeps: the hash of the address, in the
        rows of `fetch_log` (and the category in the main journal, which its
        caller writes). The space is given back at once, the log included.
        """

        return self.drop_materials((url_sha256,))

    def drop_materials(self, digests: Sequence[str]) -> dict[str, int]:
        """`drop_material` for several addresses in one transaction -- a feed's, one hold of the lock. Rows by table."""

        values = sorted(set(digests))
        with self.lock:
            counts = {
                "texts": self._each("DELETE FROM texts WHERE url_sha256 IN ({})", values),
                "candidates": self._each("DELETE FROM candidates WHERE url_sha256 IN ({})", values),
                "fetch_log": self._each(_FORGET_ADDRESSES, values),
            }
            self._conn.commit()
            if any(counts.values()):
                self._give_back()
        return counts

    def drop_site(self, matches: Callable[[str], bool], *, dry_run: bool = False) -> dict[str, int]:
        """A publisher's refusal (R-D7 item 8, `/bot`): nothing of its site is kept. Rows by table.

        `matches` says whether an address is the site's
        (`app/discovery/publishers.py`). A text is keyed by the hash of an
        address, never by its site, so the site's are found by the addresses
        this file knows: the candidates, the log, the entries of the cached
        feeds and the texts they kept. A page is the site's by the address it
        was asked by, by where its fetch ended -- a tracker's or a shortener's
        redirect -- or by the canonical address it names, in the log and in
        its candidate's features alike; a candidate whose address the log saw
        land on the site goes with it (G-S2, finding I-2). The candidates of
        every run go; a cached
        feed goes whole when an entry of it is the site's or when it is the
        site's own (its polls are in the log) -- the next poll reads it again
        through today's level S; the site's `robots.txt` goes. What stays is
        what a page level S refused leaves: the hash in `fetch_log` (gate Q6).
        The space is given back at once, the log included.

        The file is read a portion at a time (`_portions`) and matched -- the
        cached feeds inflated -- with the lock released, and only the deletes
        hold it, in one transaction: a refusal never holds the file for the
        whole scan while the job's fetches and the owners' reads wait (G-S2,
        finding A-9). A row written between the scan and the deletes is the
        job's second drop's (`DiscoveryJob.request_site_drop`). `dry_run`
        counts what would go and changes nothing.
        """

        logged: set[str] = set()
        for rows in self._portions(
            "SELECT id, url_sha256, url, final_url, canonical FROM fetch_log WHERE url IS NOT NULL AND id > ? ORDER BY id LIMIT ?",
            -1,
            "id",
        ):
            logged.update(
                str(row["url_sha256"])
                for row in rows
                if any(isinstance(address, str) and matches(address) for address in (row["url"], row["final_url"], row["canonical"]))
            )
        candidates: list[int] = []
        texts: set[str] = set(logged)
        for rows in self._portions(
            "SELECT id, url, url_sha256, features_json FROM candidates WHERE id > ? ORDER BY id LIMIT ?", -1, "id"
        ):
            for row in rows:
                features = _features(row["features_json"])
                addresses = (row["url"], features.get("final_url"), features.get("canonical"))
                if str(row["url_sha256"]) in logged or any(isinstance(address, str) and matches(address) for address in addresses):
                    candidates.append(int(row["id"]))
                    texts.add(str(row["url_sha256"]))
                    kept = features.get("text")
                    if isinstance(kept, list) and kept and isinstance(kept[0], str):
                        texts.add(kept[0])
        feeds: set[str] = set()
        for rows in self._portions(
            "SELECT url_sha256, body FROM feed_cache WHERE body IS NOT NULL AND url_sha256 > ? ORDER BY url_sha256 LIMIT ?",
            "",
            "url_sha256",
            size=SCAN_FEEDS,
        ):
            for row in rows:
                held = _inflate_json(bytes(row["body"]))
                entries = held.get("entries") if isinstance(held, dict) else None
                hits = [
                    entry
                    for entry in (entries if isinstance(entries, list) else [])
                    if isinstance(entry, dict) and isinstance(entry.get("url"), str) and matches(entry["url"])
                ]
                if hits:
                    feeds.add(str(row["url_sha256"]))
                for entry in hits:
                    texts.add(url_digest(entry["url"]))
                    kept = entry.get("text")
                    if isinstance(kept, list) and kept and isinstance(kept[0], str):
                        texts.add(kept[0])
        origins: list[str] = []
        for rows in self._portions("SELECT origin FROM robots_cache WHERE origin > ? ORDER BY origin LIMIT ?", "", "origin"):
            origins.extend(str(row["origin"]) for row in rows if matches(str(row["origin"]) + "/"))
        if dry_run:
            with self.lock:
                return {
                    "texts": self._tally("SELECT COUNT(*) FROM texts WHERE url_sha256 IN ({})", sorted(texts)),
                    "candidates": self._tally("SELECT COUNT(*) FROM candidates WHERE id IN ({})", candidates),
                    "feed_cache": self._tally("SELECT COUNT(*) FROM feed_cache WHERE url_sha256 IN ({})", sorted(feeds | logged)),
                    "robots_cache": self._tally("SELECT COUNT(*) FROM robots_cache WHERE origin IN ({})", origins),
                    "fetch_log": self._tally(_COUNT_ADDRESSES, sorted(logged)),
                }
        with self.lock:
            counts = {
                "texts": self._each("DELETE FROM texts WHERE url_sha256 IN ({})", sorted(texts)),
                "candidates": self._each("DELETE FROM candidates WHERE id IN ({})", candidates),
                "feed_cache": self._each("DELETE FROM feed_cache WHERE url_sha256 IN ({})", sorted(feeds | logged)),
                "robots_cache": self._each("DELETE FROM robots_cache WHERE origin IN ({})", origins),
                "fetch_log": self._each(_FORGET_ADDRESSES, sorted(logged)),
            }
            self._conn.commit()
            if any(counts.values()):
                self._give_back()
        return counts

    def _portions(self, sql: str, start: Any, key: str, *, size: int | None = None) -> Iterator[list[sqlite3.Row]]:
        """The rows of a keyset query (`... WHERE <key> > ? ORDER BY <key> LIMIT ?`), `size` at a time (`SCAN_ROWS`).

        The lock is taken for each portion alone: what the caller does with a
        portion -- match it, inflate it -- runs with the file free.
        """

        size = size or SCAN_ROWS
        after = start
        while True:
            with self.lock:
                rows = self._conn.execute(sql, (after, size)).fetchall()
            if rows:
                yield rows
            if len(rows) < size:
                return
            after = rows[-1][key]

    def _each(self, sql: str, values: Sequence[Any]) -> int:
        """Under the lock: `sql` over `values`, a few hundred at a time (the limit of SQLite's parameters). Rows touched."""

        touched = 0
        for start in range(0, len(values), 500):
            chunk = values[start : start + 500]
            touched += int(self._conn.execute(sql.format(", ".join("?" for _ in chunk)), tuple(chunk)).rowcount or 0)
        return touched

    def _tally(self, sql: str, values: Sequence[Any]) -> int:
        """Under the lock: the count of a `SELECT COUNT(*)` over `values`, a few hundred at a time."""

        counted = 0
        for start in range(0, len(values), 500):
            chunk = values[start : start + 500]
            counted += int(self._conn.execute(sql.format(", ".join("?" for _ in chunk)), tuple(chunk)).fetchone()[0])
        return counted

    # --- the feeds (step 2.5) ---------------------------------------------------------------

    def feed_cache(self, url_sha256: str) -> FeedCache | None:
        """What `feed_cache` holds of a feed: `None` if it was never asked; `entries` is `None` if it never parsed."""

        with self.lock:
            row = self._conn.execute("SELECT * FROM feed_cache WHERE url_sha256 = ?", (url_sha256,)).fetchone()
        if row is None:
            return None
        title: str | None = None
        entries: list[dict[str, Any]] | None = None
        held = _inflate_json(bytes(row["body"])) if row["body"] is not None else None
        if isinstance(held, dict) and isinstance(held.get("entries"), list):
            title = held["title"] if isinstance(held.get("title"), str) else None
            entries = [entry for entry in held["entries"] if isinstance(entry, dict)]
        return FeedCache(
            url_sha256=url_sha256,
            etag=row["etag"],
            last_modified=row["last_modified"],
            title=title,
            entries=entries,
            body_sha256=row["body_sha256"],
            http_status=row["http_status"],
            polled_at=datetime.fromisoformat(row["fetched_at"]),
            changed_at=datetime.fromisoformat(row["changed_at"]) if row["changed_at"] else None,
        )

    def put_feed(
        self,
        url_sha256: str,
        *,
        etag: str | None,
        last_modified: str | None,
        title: str | None,
        entries: Sequence[Mapping[str, Any]],
        body_sha256: str,
        http_status: int,
        polled_at: datetime,
    ) -> None:
        """A feed read now, for every owner until it is asked again: its validators, title and entries; committed.

        The entries, not the body: at most fifty, their summaries short, their
        full texts in `texts` by R-D7 (`app/discovery/feeds.py`). `changed_at`
        moves only when the body is another one than the one before.
        """

        held = [dict(entry) for entry in entries]
        body = zlib.compress(json.dumps({"title": title, "entries": held}, ensure_ascii=False, sort_keys=True).encode("utf-8"), 6)
        stamp = polled_at.isoformat()
        with self.lock:
            self._conn.execute(
                """
                INSERT INTO feed_cache(
                  url_sha256, etag, last_modified, body, body_sha256, http_status, entries, fetched_at, changed_at
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(url_sha256) DO UPDATE SET
                  etag = excluded.etag, last_modified = excluded.last_modified, body = excluded.body,
                  http_status = excluded.http_status, entries = excluded.entries, fetched_at = excluded.fetched_at,
                  changed_at = CASE
                    WHEN feed_cache.body_sha256 IS excluded.body_sha256 AND feed_cache.changed_at IS NOT NULL
                    THEN feed_cache.changed_at ELSE excluded.changed_at END,
                  body_sha256 = excluded.body_sha256
                """,
                (url_sha256, etag, last_modified, body, body_sha256, http_status, len(held), stamp, stamp),
            )
            self._conn.commit()

    def touch_feed(self, url_sha256: str, *, http_status: int | None, polled_at: datetime) -> None:
        """A poll that brought nothing new -- a `304`, an error: when and how it ended, the entries kept; committed."""

        with self.lock:
            self._conn.execute(
                "INSERT INTO feed_cache(url_sha256, http_status, fetched_at) VALUES(?, ?, ?) "
                "ON CONFLICT(url_sha256) DO UPDATE SET http_status = excluded.http_status, fetched_at = excluded.fetched_at",
                (url_sha256, http_status, polled_at.isoformat()),
            )
            self._conn.commit()

    # --- the vectors (step DS-3.1) ---------------------------------------------------------

    def vectors(
        self, provider: str, model: str, dims: int, digests: Iterable[str], *, now: datetime | None = None
    ) -> dict[str, KeptVector]:
        """The kept vectors of these texts in one series, by the hash of the text; only those within their term.

        Shared by every owner (ADR-D03 item 7): the key is the model and the
        hash of a public text, never an owner. A row that does not read back as
        `dims` finite numbers is not trusted and is dropped.
        """

        keys = list(dict.fromkeys(digests))
        stamp = (now or utc_now_naive()).isoformat()
        rows: list[sqlite3.Row] = []
        with self.lock:
            for chunk in _chunks(keys):
                marks = ", ".join("?" for _ in chunk)
                rows.extend(
                    self._conn.execute(
                        "SELECT sha256, vector, model_version, created_at FROM embeddings "
                        f"WHERE provider = ? AND model = ? AND dims = ? AND keep_until >= ? AND sha256 IN ({marks})",
                        (provider, model, dims, stamp, *chunk),
                    ).fetchall()
                )
        found: dict[str, KeptVector] = {}
        broken: list[str] = []
        for row in rows:
            values = decode_vector(bytes(row["vector"]), dims)
            if values is None:
                broken.append(str(row["sha256"]))
                continue
            found[str(row["sha256"])] = KeptVector(values, row["model_version"], datetime.fromisoformat(row["created_at"]))
        if broken:
            logger.warning("discovery store: %s kept vectors did not read back and were dropped", len(broken))
            with self.lock:
                self._conn.executemany(
                    "DELETE FROM embeddings WHERE provider = ? AND model = ? AND dims = ? AND sha256 = ?",
                    [(provider, model, dims, digest) for digest in broken],
                )
                self._conn.commit()
        return found

    def put_vectors(
        self,
        provider: str,
        model: str,
        dims: int,
        items: Iterable[tuple[str, Sequence[float], str | None]],
        *,
        now: datetime | None = None,
        days: int = VECTOR_DAYS,
    ) -> int:
        """Keep vectors -- `(text hash, values, model version)` -- for `days` from now; committed. How many.

        A vector made again takes the row with its version; its term is never
        shortened: a selected one's thirty days outlive a candidate's three.
        """

        moment = now or utc_now_naive()
        stamp = moment.isoformat()
        until = (moment + timedelta(days=days)).isoformat()
        rows = []
        for digest, values, version in items:
            if len(values) != dims:
                raise ValueError(f"a vector of this series has {dims} values, not {len(values)}")
            rows.append((provider, model, dims, digest, encode_vector(values), version, stamp, until))
        with self.lock:
            self._conn.executemany(
                """
                INSERT INTO embeddings(provider, model, dims, sha256, vector, model_version, created_at, keep_until)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(provider, model, dims, sha256) DO UPDATE SET
                  vector = excluded.vector, model_version = excluded.model_version, created_at = excluded.created_at,
                  keep_until = MAX(embeddings.keep_until, excluded.keep_until)
                """,
                rows,
            )
            self._conn.commit()
        return len(rows)

    def keep_vectors(
        self,
        provider: str,
        model: str,
        dims: int,
        digests: Iterable[str],
        *,
        now: datetime | None = None,
        days: int = SELECTED_VECTOR_DAYS,
    ) -> int:
        """Keep these vectors at least `days` from now -- a selected one thirty, one used again three. How many moved.

        Never shortened, like a text's term (`hold_texts`).
        """

        keys = list(dict.fromkeys(digests))
        until = ((now or utc_now_naive()) + timedelta(days=days)).isoformat()
        moved = 0
        with self.lock:
            for chunk in _chunks(keys):
                marks = ", ".join("?" for _ in chunk)
                moved += int(
                    self._conn.execute(
                        "UPDATE embeddings SET keep_until = ? WHERE provider = ? AND model = ? AND dims = ? "
                        f"AND keep_until < ? AND sha256 IN ({marks})",
                        (until, provider, model, dims, until, *chunk),
                    ).rowcount
                    or 0
                )
            self._conn.commit()
        return moved

    # --- the stories (step DS-3.2) ------------------------------------------------------------

    def put_stories(
        self, run_id: str, stories: Iterable[StoryRow], assignment: Mapping[str, str], *, now: datetime | None = None
    ) -> int:
        """A run's stories, the ones it had before replaced, and the story of each of its candidates kept here.

        One transaction, committed: a later cut of the same run replaces the
        earlier one whole. `assignment` -- candidate id to story id; a
        candidate the file does not hold yet takes its story when its row is
        written (`PoolEntry.story_id`). How many stories.
        """

        stamp = (now or utc_now_naive()).isoformat()
        rows = [(run_id, story.story_id, story.head_candidate_id, int(story.size), stamp) for story in stories]
        with self.lock:
            try:
                self._conn.execute("DELETE FROM stories WHERE run_id = ?", (run_id,))
                self._conn.executemany(
                    "INSERT INTO stories(run_id, story_id, head_candidate_id, size, created_at) VALUES(?, ?, ?, ?, ?)",
                    rows,
                )
                self._conn.executemany(
                    "UPDATE candidates SET story_id = ?, updated_at = ? WHERE run_id = ? AND candidate_id = ?",
                    [(story_id, stamp, run_id, candidate_id) for candidate_id, story_id in assignment.items()],
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return len(rows)

    def stories(self, run_id: str) -> list[StoryRow]:
        """A run's stories as kept, by id. No check of the run: its caller has made it (`read_pool`)."""

        with self.lock:
            rows = self._conn.execute(
                "SELECT story_id, head_candidate_id, size FROM stories WHERE run_id = ? ORDER BY story_id", (run_id,)
            ).fetchall()
        return [StoryRow(row["story_id"], row["head_candidate_id"], int(row["size"])) for row in rows]

    # --- the fetch log (step 2.3a) -------------------------------------------------------

    def log_fetch(
        self,
        *,
        kind: str,
        url_sha256: str,
        outcome: str,
        url: str | None = None,
        account_id: str | None = None,
        run_id: str | None = None,
        reason: str | None = None,
        http_status: int | None = None,
        size: int | None = None,
        elapsed_ms: int | None = None,
        now: datetime | None = None,
    ) -> None:
        """One row of `fetch_log`: a fetch or a poll and how it ended; committed.

        `url` is `None` for an address a gate of the policy refused -- the
        hash and the reason are all that is kept of it (gate Q6).
        """

        with self.lock:
            self._conn.execute(
                """
                INSERT INTO fetch_log(
                  created_at, kind, account_id, run_id, url_sha256, url, outcome, reason, http_status, bytes, elapsed_ms
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    (now or utc_now_naive()).isoformat(), kind, account_id, run_id, url_sha256, url, outcome, reason,
                    http_status, size, elapsed_ms,
                ),
            )
            self._conn.commit()

    def note_page(
        self, url_sha256: str, run_id: str | None, *, final_url: str | None = None, canonical: str | None = None
    ) -> None:
        """Where a page's fetch ended and the address it names as its own, in its rows of the log; committed.

        Beside the address it was asked by: a publisher's refusal finds the
        text of a page reached through a redirect, or a copy of its article
        under another address, by them (`drop_site`; G-S2, finding I-2). Rows
        that keep no address -- a page a gate refused -- get none.
        """

        if not final_url and not canonical:
            return
        with self.lock:
            self._conn.execute(
                "UPDATE fetch_log SET final_url = COALESCE(?, final_url), canonical = COALESCE(?, canonical) "
                "WHERE kind = 'page' AND url_sha256 = ? AND run_id IS ? AND url IS NOT NULL",
                (final_url, canonical, url_sha256, run_id),
            )
            self._conn.commit()

    # --- retention -----------------------------------------------------------------------

    def purge(self, now: datetime | None = None) -> dict[str, int]:
        """Drop what is past its term (plan §2.3), then give the space back and empty the log. Rows by table."""

        moment = now or utc_now_naive()
        stamp = moment.isoformat()

        def days_ago(days: int) -> str:
            return (moment - timedelta(days=days)).isoformat()

        statements = (
            ("candidates", "DELETE FROM candidates WHERE created_at < ?", (days_ago(CANDIDATE_DAYS),)),
            ("stories", "DELETE FROM stories WHERE created_at < ?", (days_ago(STORY_DAYS),)),
            ("texts", "DELETE FROM texts WHERE fetched_at < ? OR keep_until < ?", (days_ago(TEXT_MAX_DAYS), stamp)),
            ("embeddings", "DELETE FROM embeddings WHERE keep_until < ?", (stamp,)),
            ("feed_cache", "DELETE FROM feed_cache WHERE fetched_at < ?", (days_ago(FEED_CACHE_DAYS),)),
            ("robots_cache", "DELETE FROM robots_cache WHERE expires_at < ?", (stamp,)),
            ("fetch_log", "DELETE FROM fetch_log WHERE created_at < ?", (days_ago(FETCH_LOG_DAYS),)),
        )
        with self.lock:
            counts = {name: int(self._conn.execute(sql, params).rowcount or 0) for name, sql, params in statements}
            self._conn.commit()
            if any(counts.values()):
                self._give_back()
        return counts

    def _give_back(self) -> None:
        """The free pages to the disk and the log emptied: what was deleted stays in neither. Under the lock."""

        # Both run to completion only when their rows are read.
        self._conn.execute("PRAGMA incremental_vacuum").fetchall()
        self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()


# A row of the log forgets every address it holds and keeps the hash of the
# one it was asked by: what a page level S refused leaves (gate Q6).
_FORGET_ADDRESSES = (
    "UPDATE fetch_log SET url = NULL, final_url = NULL, canonical = NULL WHERE url IS NOT NULL AND url_sha256 IN ({})"
)
_COUNT_ADDRESSES = "SELECT COUNT(*) FROM fetch_log WHERE url IS NOT NULL AND url_sha256 IN ({})"


def _features(text: Any) -> dict[str, Any]:
    """A candidate's features as stored; `{}` for what does not read."""

    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _inflate_json(body: bytes) -> Any:
    """A cached feed from its row, inflated no further than `_FEED_CACHE_BYTES`; `None` if it does not read."""

    decompressor = zlib.decompressobj()
    try:
        data = decompressor.decompress(body, _FEED_CACHE_BYTES + 1)
        if not decompressor.eof or len(data) > _FEED_CACHE_BYTES:
            return None
        return json.loads(data.decode("utf-8"))
    except (zlib.error, UnicodeDecodeError, ValueError, RecursionError):
        return None


def _inflate_text(body: bytes, chars: int) -> str | None:
    """A kept text from its row, inflated no further than its size allows; `None` if it does not read."""

    decompressor = zlib.decompressobj()
    try:
        data = decompressor.decompress(body, chars * _UTF8_MAX + 1)
        if not decompressor.eof or decompressor.unconsumed_tail or len(data) > chars * _UTF8_MAX:
            return None
        return data.decode("utf-8")
    except (zlib.error, UnicodeDecodeError):
        return None


def open_store(settings: Settings) -> DiscoveryStore | None:
    """The search file of this process: made only while v2 is enabled, opened whenever it is there."""

    return DiscoveryStore.open(settings.discovery_sqlite_path, create=bool(settings.discovery_enabled))


# --- the rules of the two files (ADR-D03 items 4-5) ---------------------------------------


def commit_pool(
    db: Database,
    store: DiscoveryStore | None,
    *,
    run_id: str,
    account_id: str,
    entries: Iterable[PoolEntry],
    state: str,
    now: datetime | None = None,
) -> int:
    """Write a run's pool, commit it, and only then mark the run `state` in the main database.

    The order is the rule: the main database is what a reader trusts, so it
    says `ready` only of a pool that is already in the file. A failure in
    between leaves an orphan -- a pool without its `ready` -- which nobody
    reads and the retention drops. `LookupError` when the main database has
    no such run of this owner; the pool written is then such an orphan.
    """

    if state not in POOL_STATES:
        raise ValueError(f"a pool leaves its run in {' or '.join(POOL_STATES)}, not {state!r}")
    if store is None:
        raise StoreMissing("there is no search file to write the pool of a run to")
    moment = now or utc_now_naive()
    written = store.put_candidates(run_id, account_id, entries, now=moment)
    # The search file's lock is released by now; the main one is taken after it.
    stamp = moment.isoformat()
    with db.lock:
        cursor = db.conn.execute(
            "UPDATE discovery_runs SET state = ?, updated_at = ?, finished_at = ? WHERE run_id = ? AND account_id = ?",
            (state, stamp, stamp, run_id, account_id),
        )
        db.conn.commit()
    if cursor.rowcount != 1:
        raise LookupError("run not found")
    return written


def read_pool(db: Database, store: DiscoveryStore | None, *, run_id: str, account_id: str) -> list[PoolEntry] | None:
    """A run's pool for its owner, or `None`: then the day goes by the owner's fallback.

    `None` unless the main database has the run, under this owner, `ready` or
    `partial` -- whatever the search file holds -- and unless the file holds
    its pool: a ready run whose pool is gone (a file lost, made again, or a
    copy of the main database put back) falls back rather than fails.
    """

    with db.lock:
        row = db.conn.execute("SELECT account_id, state FROM discovery_runs WHERE run_id = ?", (run_id,)).fetchone()
    if row is None or row["account_id"] != account_id or row["state"] not in POOL_STATES:
        return None
    if store is None:
        return None
    return store.ranked(run_id, account_id) or None
