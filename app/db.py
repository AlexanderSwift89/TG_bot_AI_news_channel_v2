from __future__ import annotations

import hashlib
import inspect
import json
import sqlite3
import threading
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Iterable, TypeVar

from app.migrations import apply_pending
from app.models import NormalizedNewsItem
from app.time_utils import as_utc_naive, local_date_from_utc, utc_now_naive
from app.usage_pricing import BUILTIN_RATES, Rate, cost_for, select_rates
from app.usage_tracking import UsageRecord

LockedMethod = TypeVar("LockedMethod", bound=Callable[..., Any])

# Per-thread depth of `db.lock` (here) and of the service's generator lock
# (`app.service.generating`), so a generation *starting* under `db.lock` can be
# told from a nested call and refused: the lock order is generator -> database.
# The locks of the two database files count their holds here too (`_FileLock`).
lock_state = threading.local()

# The type of a re-entrant lock: what `threading.RLock()` returns.
_RLock = type(threading.RLock())


class _FileLock(_RLock):
    """The re-entrant lock of one SQLite file, never taken under the other file's lock.

    Two files, two connections, two locks (ADR-D03): `data/service.sqlite3`
    behind `db.lock`, the search file of Discovery v2 behind its own
    (`app/discovery/store.py`). Nested, they are the deadlock of two threads
    that take them in opposite orders -- and a long write to the search file
    would stop every reader of the main one. So neither is taken while the
    thread holds the other: each counts its holds per thread in `lock_state`
    and refuses while the other's count is not zero, after the pattern of
    `generating`. Counted in the lock rather than in a decorator, so a plain
    `with db.lock` is held to it as well. A subclass of the `RLock` type:
    `with`, `acquire(timeout=...)` and `_is_owned` -- what the guard of
    `app/discovery/paid.py` asks -- work as they did.
    """

    _holds = ""
    _other_holds = ""
    _name = ""
    _other_name = ""

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if getattr(lock_state, self._other_holds, 0) > 0:
            raise RuntimeError(
                f"{self._name} must not be taken under {self._other_name}: "
                "the locks of the two database files never nest (ADR-D03)"
            )
        acquired = super().acquire(blocking, timeout)
        if acquired:
            setattr(lock_state, self._holds, getattr(lock_state, self._holds, 0) + 1)
        return acquired

    def release(self) -> None:
        super().release()
        setattr(lock_state, self._holds, getattr(lock_state, self._holds, 0) - 1)

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *exc_info: object) -> None:
        self.release()


class DatabaseLock(_FileLock):
    """`db.lock`: the main database's lock, refused under the search file's."""

    _holds = "db_holds"
    _other_holds = "store_holds"
    _name = "db.lock"
    _other_name = "the search file's lock"


class StoreLock(_FileLock):
    """The search file's lock (`app/discovery/store.py`), refused under `db.lock`."""

    _holds = "store_holds"
    _other_holds = "db_holds"
    _name = "the search file's lock"
    _other_name = "db.lock"


def synchronized(method: LockedMethod) -> LockedMethod:
    """Run the method under `self.db.lock`: the database, and nothing slower.

    For any object with a `db` attribute holding a `Database`. One definition
    for the service and its collaborators, so the rule it carries -- no
    network call under this lock -- is read in one place.
    """

    @wraps(method)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        with self.db.lock:
            lock_state.db_depth = getattr(lock_state, "db_depth", 0) + 1
            try:
                return method(self, *args, **kwargs)
            finally:
                lock_state.db_depth -= 1

    return wrapper  # type: ignore[return-value]


def generating_for(
    key: str | None = None, *, owner_is: str | None = None, budget: bool = True
) -> Callable[[LockedMethod], LockedMethod]:
    """`@generating`, and inside the lock, the context of the material's owner.

    The generator is shared and serves one owner at a time: its provider
    selection, tuning preset and topic catalogue have to be the owner's before
    the first call and its spend has to land on their account. Both are what
    `self.owner_generation(owner)` does; this decorator is how a method says
    which owner without repeating three lines of prologue.

    `key` names the argument that identifies the material -- `draft_id` -- and
    the class answers `_owner_of_material(value)` for it. Without a key the class
    is asked for its own default (`None`), which is what a method that works on
    the site needs.

    `owner_is` names an argument that *is* the owner, for material whose
    identifier does not imply one: a week has a digest per owner, so the caller
    says whose. It is also the only form that works before the row exists, which
    is the case every first build of a week.

    `budget=False` says this method exists to decide something rather than to
    spend, so an owner whose month is spent may still run it. The two
    moderation decisions are the only ones: rejecting a draft costs nothing, and
    a desk that cannot be cleared because its budget ran out is a worse failure
    than the cover repair an approval may pay for (`app/budget.py`).

    The order is lock first, context second: applying the owner's settings is
    itself a read of the database and a write to the shared generator, and both
    belong inside the lock that makes them safe.
    """

    if key is not None and owner_is is not None:
        raise TypeError("generating_for takes a material key or an owner argument, not both")

    def decorate(method: LockedMethod) -> LockedMethod:
        if owner_is is not None:
            names = list(inspect.signature(method).parameters)
            if owner_is not in names:
                raise TypeError(f"{method.__name__} has no argument '{owner_is}' to run as")
            owner_index = names.index(owner_is)

            @wraps(method)
            def owned(self: Any, *args: Any, **kwargs: Any) -> Any:
                owner = kwargs.get(owner_is) if owner_is in kwargs else (
                    args[owner_index - 1] if len(args) >= owner_index else None
                )
                with self.owner_generation(owner, budget=budget):
                    return method(self, *args, **kwargs)

            return generating(owned)  # type: ignore[return-value]

        index = None
        if key is not None:
            names = list(inspect.signature(method).parameters)
            if key not in names:
                raise TypeError(f"{method.__name__} has no argument '{key}' to find its owner by")
            index = names.index(key)

        @wraps(method)
        def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
            material_key = None
            if index is not None:
                material_key = kwargs[key] if key in kwargs else (
                    args[index - 1] if len(args) >= index else None
                )
            with self.owner_generation(self._owner_of_material(material_key), budget=budget):
                return method(self, *args, **kwargs)

        return generating(wrapper)  # type: ignore[return-value]

    return decorate


def generating(method: LockedMethod) -> LockedMethod:
    """Run the method under `generation_lock`: one model conversation at a time.

    The generator keeps per-call state (the prompt log, the last editorial
    review, the last error), so two generations must not interleave. Until now
    `db.lock` did that job by accident, at the price of stopping every reader
    of SQLite for the minutes a digest takes to write. The lock order is
    generator -> database: a generating method may take `db.lock` for its
    reads and its commit, a `@synchronized` method must never be the one to
    start a generation. That is refused here rather than left to deadlock.
    """

    @wraps(method)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        depth = getattr(lock_state, "gen_depth", 0)
        if depth == 0 and getattr(lock_state, "db_depth", 0) > 0:
            raise RuntimeError(
                f"{method.__name__}: a generation must not start under db.lock; "
                "the lock order is generation_lock -> db.lock"
            )
        with self.generation_lock:
            lock_state.gen_depth = depth + 1
            try:
                return method(self, *args, **kwargs)
            finally:
                lock_state.gen_depth = depth

    return wrapper  # type: ignore[return-value]


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        self.lock = DatabaseLock()
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        # One connection serves every worker thread, and not every reader holds
        # `lock` (most of the accounts module does not). The module's cache of
        # prepared statements is per connection: two threads running the same
        # SQL at once were handed the same statement, one rebound it while the
        # other was still reading, and a session lookup came back with another
        # account's row (`tests/test_session_concurrency.py`). Without the cache
        # every `execute` prepares its own statement -- microseconds here.
        self._conn = sqlite3.connect(path, check_same_thread=False, cached_statements=0)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA busy_timeout = 5000")
        self._timezone = "UTC"
        if path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")

    @property
    def conn(self) -> sqlite3.Connection:
        return self._conn

    def init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sources (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              source_name TEXT NOT NULL UNIQUE,
              source_type TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS news_raw (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              source_name TEXT NOT NULL,
              title TEXT NOT NULL,
              url TEXT NOT NULL,
              language TEXT NOT NULL,
              published_at TEXT NOT NULL,
              fetched_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS news_normalized (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              source_name TEXT NOT NULL,
              title TEXT NOT NULL,
              canonical_url TEXT NOT NULL,
              dedup_signature TEXT NOT NULL,
              language TEXT NOT NULL,
              quality_score REAL NOT NULL,
              published_at TEXT NOT NULL,
              UNIQUE(canonical_url, dedup_signature)
            );

            CREATE TABLE IF NOT EXISTS post_drafts (
              draft_id TEXT PRIMARY KEY,
              state TEXT NOT NULL,
              body_ru TEXT NOT NULL,
              body_en TEXT,
              image_url TEXT,
              source_links_json TEXT NOT NULL,
              created_at TEXT NOT NULL,
              moderation_deadline_at TEXT NOT NULL,
              regenerate_attempts INTEGER NOT NULL DEFAULT 0,
              skip_reason TEXT,
              metadata_json TEXT NOT NULL DEFAULT '{}',
              scheduled_post_date TEXT,
              scheduled_publish_at TEXT,
              parent_draft_id TEXT
            );

            CREATE TABLE IF NOT EXISTS moderation_events (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              draft_id TEXT NOT NULL,
              request_id TEXT NOT NULL,
              action TEXT NOT NULL,
              actor TEXT NOT NULL,
              comment_text TEXT,
              created_at TEXT NOT NULL,
              UNIQUE(request_id)
            );

            CREATE TABLE IF NOT EXISTS published_posts (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              draft_id TEXT NOT NULL UNIQUE,
              post_date TEXT NOT NULL,
              body_ru TEXT NOT NULL,
              body_en TEXT,
              image_url TEXT NOT NULL,
              source_links_json TEXT NOT NULL,
              created_at TEXT NOT NULL,
              visibility TEXT NOT NULL DEFAULT 'public'
            );

            -- Cover bytes, addressed by content hash rather than by the row that
            -- happens to use them. Covers used to live as base64 `data:` URIs in
            -- `image_url`, which put ~1.9 MiB per row into the database and into
            -- every API response carrying that row: a week page came to ~13 MiB,
            -- and a `data:` URI is not cacheable on its own, so the console
            -- refetched every cover on every list refresh.
            --
            -- `sha256` is unique because publishing copies a draft's cover into
            -- `published_posts`: the same bytes were stored twice, and now they
            -- are stored once and referenced twice.
            CREATE TABLE IF NOT EXISTS post_images (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              sha256 TEXT NOT NULL UNIQUE,
              media_type TEXT NOT NULL,
              bytes BLOB NOT NULL,
              created_at TEXT NOT NULL
            );

            -- Which material a cover was generated for, and from what prompt.
            --
            -- `post_images` answers "what are these bytes"; it deliberately says
            -- nothing about ownership, because the same bytes are referenced by a
            -- draft and by its publication, and two materials can in principle
            -- hash to the same cover. Ownership is therefore a separate relation,
            -- and making it a table rather than a column on `post_images` also
            -- keeps every cover a material ever had, not only the current one:
            -- `post_drafts.image_url` points at the cover in force, this table is
            -- the history behind it.
            --
            -- `owner_kind` is 'draft' (owner_id = post_drafts.draft_id, shared by
            -- the publication of that draft) or 'digest' (owner_id = week_key).
            -- `image_prompt` is the text the generator actually sent, and
            -- `prompt_source` says who wrote it: 'llm' for the art-director call,
            -- 'moderator' for a prompt typed in the console, 'local' for the
            -- offline SVG template, and 'inherited' for a cover this material did
            -- not commission -- a regeneration whose provider failed keeps its
            -- parent's cover, and that cover is bound here too, because it is what
            -- readers will see under the new post.
            CREATE TABLE IF NOT EXISTS post_image_links (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              image_id INTEGER NOT NULL,
              owner_kind TEXT NOT NULL,
              owner_id TEXT NOT NULL,
              image_prompt TEXT,
              prompt_source TEXT,
              provider TEXT,
              created_at TEXT NOT NULL,
              UNIQUE(image_id, owner_kind, owner_id)
            );

            CREATE TABLE IF NOT EXISTS runtime_settings (
              key TEXT PRIMARY KEY,
              value TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              updated_by TEXT
            );

            -- The same key-value shape, but per account: publication time,
            -- language quota, providers, tuning presets, topic plan -- the
            -- settings that belong to whoever the material belongs to
            -- (`docs/platform/adr/ADR-001-owner-is-account.md`).
            --
            -- A separate table rather than a column on `runtime_settings`,
            -- because the two answer different questions and have different
            -- lifetimes: `runtime_settings` keeps what belongs to the process
            -- (when prices were last synced, when the journal was last pruned),
            -- and those rows have no owner to give them. Migration v3 copies
            -- the administrator's editorial keys here and leaves the originals
            -- in place, so the release can be rolled back to an image that
            -- still reads them.
            CREATE TABLE IF NOT EXISTS account_settings (
              account_id TEXT NOT NULL,
              key TEXT NOT NULL,
              value TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              updated_by TEXT,
              PRIMARY KEY (account_id, key)
            );

            -- A week has one digest per owner, so the week alone is not
            -- unique: the constraint is the index `uq_weekly_summaries_owner_week`
            -- below, declared there rather than here because `owner_account_id`
            -- is added by `_ensure_column` (see the note there). A database
            -- created before that split has `UNIQUE` on `week_key` and is
            -- rebuilt by migration v4.
            CREATE TABLE IF NOT EXISTS weekly_summaries (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              week_key TEXT NOT NULL,
              state TEXT NOT NULL DEFAULT 'published',
              body_ru TEXT NOT NULL,
              body_en TEXT,
              image_url TEXT,
              source_links_json TEXT NOT NULL,
              created_at TEXT NOT NULL,
              visibility TEXT NOT NULL DEFAULT 'public',
              metadata_json TEXT NOT NULL DEFAULT '{}'
            );

            -- Publication surfaces: where a post goes besides this site.
            --
            -- The website itself is deliberately absent from these tables. Its
            -- publication is `published_posts.visibility`, written by the path
            -- that has always written it; giving it a row here would be a second
            -- copy of that state to keep in agreement with the first. The API
            -- synthesises a `site` entry when it lists surfaces, so the console
            -- still sees one uniform list.
            CREATE TABLE IF NOT EXISTS surface_accounts (
              surface_id TEXT PRIMARY KEY,
              kind TEXT NOT NULL,
              title TEXT NOT NULL,
              enabled INTEGER NOT NULL DEFAULT 0,
              config_json TEXT NOT NULL DEFAULT '{}',
              -- AES-GCM ciphertext produced by `app/surface_secrets.py`. The
              -- key lives in the environment, never here: this file is copied
              -- to a backup fourteen times over and pulled off the machine by
              -- hand, and a bot token in cleartext would travel with every copy.
              secret_ciphertext BLOB,
              secret_hint TEXT,
              secret_updated_at TEXT,
              status TEXT NOT NULL DEFAULT 'unverified',
              status_checked_at TEXT,
              status_detail TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              created_by TEXT,
              UNIQUE(kind, title)
            );

            -- One row per (surface, material): its own state, its own moment.
            -- This is what makes "своя версия в своё время" expressible -- the
            -- website's publication and a Telegram publication of the same
            -- draft are separate facts that neither implies nor blocks the other.
            CREATE TABLE IF NOT EXISTS surface_publications (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              surface_id TEXT NOT NULL,
              entity_kind TEXT NOT NULL,
              entity_key TEXT NOT NULL,
              state TEXT NOT NULL DEFAULT 'idle',
              scheduled_at TEXT,
              claimed_at TEXT,
              published_at TEXT,
              external_id TEXT,
              external_url TEXT,
              attempts INTEGER NOT NULL DEFAULT 0,
              next_attempt_at TEXT,
              last_error TEXT,
              idempotency_key TEXT,
              content_hash TEXT,
              -- JSON list of the follow-up message ids (the source list sent
              -- as replies to the post), so a retraction removes all of them.
              followup_ids_json TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              UNIQUE(surface_id, entity_kind, entity_key)
            );

            -- Per-surface text. NULL in a column means "inherit the canonical
            -- material", which is why the columns are nullable rather than
            -- filled with a copy: a copy would stop tracking later edits, and
            -- nothing would show whether a version was deliberate or stale.
            --
            -- Separate from `surface_publications` because the two are written
            -- by different actors at different times: a moderator or the model
            -- writes content, and it outlives any number of publications and
            -- retractions of it, while publication state is the machine's.
            CREATE TABLE IF NOT EXISTS surface_content (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              surface_id TEXT NOT NULL,
              entity_kind TEXT NOT NULL,
              entity_key TEXT NOT NULL,
              title_override TEXT,
              body_override TEXT,
              image_url_override TEXT,
              adapted_by TEXT,
              adapted_at TEXT,
              metadata_json TEXT NOT NULL DEFAULT '{}',
              updated_at TEXT NOT NULL,
              updated_by TEXT,
              UNIQUE(surface_id, entity_kind, entity_key)
            );

            CREATE TABLE IF NOT EXISTS moderator_accounts (
              account_id TEXT PRIMARY KEY,
              login TEXT NOT NULL UNIQUE COLLATE NOCASE,
              role TEXT NOT NULL DEFAULT 'moderator',
              password_hash TEXT,
              email TEXT,
              email_verified_at TEXT,
              display_name TEXT,
              status TEXT NOT NULL DEFAULT 'active',
              login_2fa_enabled INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              created_by TEXT,
              updated_at TEXT NOT NULL,
              password_changed_at TEXT,
              last_login_at TEXT
            );

            CREATE TABLE IF NOT EXISTS moderator_sessions (
              session_id TEXT PRIMARY KEY,
              account_id TEXT NOT NULL,
              created_at TEXT NOT NULL,
              expires_at TEXT NOT NULL,
              last_seen_at TEXT NOT NULL,
              revoked_at TEXT,
              revoked_by TEXT,
              revoke_reason TEXT,
              auth_method TEXT NOT NULL,
              ip TEXT,
              user_agent TEXT
            );

            CREATE TABLE IF NOT EXISTS moderator_identities (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              account_id TEXT NOT NULL,
              provider TEXT NOT NULL,
              subject TEXT NOT NULL,
              login_hint TEXT,
              email_hint TEXT,
              linked_at TEXT NOT NULL,
              linked_by TEXT,
              last_login_at TEXT,
              UNIQUE(provider, subject)
            );

            CREATE TABLE IF NOT EXISTS oauth_states (
              state TEXT PRIMARY KEY,
              provider TEXT NOT NULL DEFAULT 'yandex',
              mode TEXT NOT NULL,
              code_verifier TEXT NOT NULL,
              account_id TEXT,
              redirect_to TEXT NOT NULL,
              created_at TEXT NOT NULL,
              expires_at TEXT NOT NULL,
              ip TEXT
            );

            CREATE TABLE IF NOT EXISTS auth_challenges (
              challenge_id TEXT PRIMARY KEY,
              purpose TEXT NOT NULL,
              account_id TEXT NOT NULL,
              destination TEXT NOT NULL,
              code_hash TEXT NOT NULL,
              created_at TEXT NOT NULL,
              expires_at TEXT NOT NULL,
              last_sent_at TEXT NOT NULL,
              attempts INTEGER NOT NULL DEFAULT 0,
              max_attempts INTEGER NOT NULL DEFAULT 5,
              resend_count INTEGER NOT NULL DEFAULT 0,
              consumed_at TEXT,
              consumed_reason TEXT,
              ip TEXT,
              payload_json TEXT NOT NULL DEFAULT '{}'
            );

            CREATE TABLE IF NOT EXISTS security_events (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              event_id TEXT NOT NULL UNIQUE,
              created_at TEXT NOT NULL,
              event_type TEXT NOT NULL,
              outcome TEXT NOT NULL,
              account_id TEXT,
              target_account_id TEXT,
              login_attempted TEXT,
              auth_method TEXT,
              session_id TEXT,
              ip TEXT,
              user_agent TEXT,
              reason TEXT,
              payload_json TEXT NOT NULL DEFAULT '{}'
            );

            -- Applications from the public landing page (presale-landing-leads-v1).
            --
            -- Personal data lives here and nowhere else: the security journal
            -- carries only `lead_id`. `ip` is cleared after the journal's own
            -- retention and the whole row after LEADS_RETENTION_DAYS, both from
            -- the scheduler's purge. Additive table: no MIGRATIONS step, and an
            -- older image simply never looks at it.
            CREATE TABLE IF NOT EXISTS leads (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              lead_id TEXT NOT NULL UNIQUE,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'new',
              closed_reason TEXT,
              admin_note TEXT,
              name TEXT NOT NULL,
              email TEXT NOT NULL,
              company TEXT,
              phone TEXT,
              interest TEXT,
              message TEXT,
              language TEXT NOT NULL DEFAULT 'ru',
              source_page TEXT,
              utm_json TEXT NOT NULL DEFAULT '{}',
              consent_version TEXT NOT NULL,
              consent_at TEXT NOT NULL,
              ip TEXT,
              status_changed_at TEXT,
              status_changed_by TEXT,
              notified_at TEXT
            );

            -- The public page of one moderator channel in MAX or Telegram
            -- (channel-showcase-v1). `token` is the capability: the only key
            -- the public read resolves, 128 bits from `secrets.token_urlsafe(16)`,
            -- stored in the clear because it grants reading what the channel
            -- already made public and the address is rebuilt at every dispatch.
            -- `slug` is decoration and not unique. A table of its own rather than
            -- columns on `surface_accounts`: that row is read with `SELECT *` on
            -- the credential paths and serialised for the console, and a
            -- capability belongs in neither; a deleted channel leaves a row the
            -- public read never joins. Additive: no MIGRATIONS step, and an
            -- older image simply never looks at it.
            CREATE TABLE IF NOT EXISTS surface_showcases (
              surface_id TEXT PRIMARY KEY,
              slug TEXT NOT NULL,
              token TEXT NOT NULL UNIQUE,
              enabled INTEGER NOT NULL DEFAULT 1,
              created_at TEXT NOT NULL,
              created_by TEXT,
              updated_at TEXT NOT NULL,
              updated_by TEXT,
              token_rotated_at TEXT
            );

            -- Spend ledger: one row per paid HTTP request to a model provider.
            --
            -- Tokens are stored as the provider reported them and are the source
            -- of truth; `cost_micros` is a snapshot priced by the rates in force
            -- at insert time and is recomputed by `reprice_usage` when a rate
            -- arrives late. Prompts and answers are deliberately absent -- the
            -- prompt log has them, and a bill needs numbers, not text.
            -- `owner_kind`/`owner_id` name the material for a future per-post
            -- view; nothing reads them yet.
            CREATE TABLE IF NOT EXISTS generation_usage (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              call_id TEXT NOT NULL,
              attempt INTEGER NOT NULL DEFAULT 1,
              created_at TEXT NOT NULL,
              local_day TEXT NOT NULL,
              actor TEXT NOT NULL,
              trigger TEXT NOT NULL DEFAULT '',
              owner_kind TEXT NOT NULL DEFAULT 'none',
              owner_id TEXT NOT NULL DEFAULT '',
              kind TEXT NOT NULL,
              category TEXT NOT NULL,
              round INTEGER NOT NULL DEFAULT 0,
              provider TEXT NOT NULL,
              model TEXT NOT NULL DEFAULT '',
              status TEXT NOT NULL,
              input_tokens INTEGER,
              input_cached_tokens INTEGER,
              output_tokens INTEGER,
              reasoning_tokens INTEGER,
              units INTEGER NOT NULL DEFAULT 0,
              currency TEXT,
              cost_micros INTEGER,
              rate_ids_json TEXT NOT NULL DEFAULT '[]',
              raw_usage_json TEXT NOT NULL DEFAULT '{}',
              error TEXT
            );

            -- Append-only price list. A new price is a new row with a later
            -- `effective_from`; the latest row not after a call prices it.
            CREATE TABLE IF NOT EXISTS usage_rates (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              provider TEXT NOT NULL,
              model TEXT NOT NULL,
              unit TEXT NOT NULL,
              window TEXT NOT NULL DEFAULT 'any',
              currency TEXT NOT NULL,
              price_micros INTEGER NOT NULL,
              effective_from TEXT NOT NULL,
              source TEXT NOT NULL,
              note TEXT,
              created_at TEXT NOT NULL,
              created_by TEXT,
              UNIQUE(provider, model, unit, window, effective_from)
            );

            -- One row per attempt to refresh a provider's prices: what was tried,
            -- whether it worked, what it found. The tab reads the latest row per
            -- provider to say whether the list can be trusted today.
            CREATE TABLE IF NOT EXISTS usage_rate_checks (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              provider TEXT NOT NULL,
              checked_at TEXT NOT NULL,
              status TEXT NOT NULL,
              source TEXT NOT NULL DEFAULT '',
              detail TEXT NOT NULL DEFAULT '',
              rates_found INTEGER NOT NULL DEFAULT 0,
              rates_added INTEGER NOT NULL DEFAULT 0
            );

            -- Discovery v2, schema S1: the topic policy and the brief (step
            -- DS-1.1 of docs/discovery/stage2/plan.md, change topic-policy-v1).
            -- Six additive tables, like `leads`: no MIGRATIONS step,
            -- user_version stays 4, and an older image simply never looks at
            -- them. No FOREIGN KEY, as nowhere in this file: the connection
            -- never turns `PRAGMA foreign_keys` on, so a REFERENCES clause would
            -- be a promise nothing keeps -- and the journals must outlive what
            -- they point at (a decision is kept twelve months, a run ninety
            -- days, a topic's versions for good). The journals with a retention
            -- have an AUTOINCREMENT id: the counters act of the next release
            -- reads their growth from `sqlite_sequence`, which a purge does not
            -- lower (plan §4).

            -- The brief of a topic, one row per saved version (change
            -- topic-brief-v1; the fields B1-B24 of
            -- docs/discovery/12-topic-intake-ux.md travel in `brief_json`).
            -- Here and not in the topic plan: `validate_plan_payload` drops the
            -- keys it does not know (app/topic_plan.py), and saving a plan must
            -- neither lose nor change a brief. A verdict belongs to a version
            -- (POL-05), so an edit is a new row, never a rewrite of
            -- `brief_json`; rows are never deleted -- a renamed or removed topic
            -- keeps its versions as history.
            --
            -- `level` is 'niche' (one per owner, filed under a slug the rubric
            -- pattern `^[a-z0-9_]{2,40}$` cannot produce) or 'topic'. `state`
            -- is B19: 'pending_approval', 'needs_changes', 'rejected', 'active',
            -- 'superseded' (an older version once a newer one is in force) or
            -- 'stopped' (forbidden after a new policy version, POL-07). One
            -- version per topic at most is 'active' -- the one in force, which
            -- an edit awaiting a decision does not displace (K10 proposes that
            -- the approved version keeps going out meanwhile) -- and the
            -- partial unique index below holds that.
            -- `tier`, `verdict`, `primary_code` and `codes_json` are the
            -- policy's answer for this version under `policy_version`, the
            -- catalogue's POLICY_VERSION (app/discovery/policy); NULL means
            -- never classified, and an answer under another version than the
            -- running one is stale: no external request goes out on it (I-D4).
            -- `conditions_json` -- the approval conditions in force, catalogue
            -- codes the code executes; `approved_*` -- who approved, when, and
            -- under which policy version. `origin` -- how the version came to
            -- be: 'parse', 'edit', 'restore', or 'backfill' (the one brief the
            -- platform pays for an existing topic, R-D23).
            CREATE TABLE IF NOT EXISTS topic_briefs (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              account_id TEXT NOT NULL,
              topic_slug TEXT NOT NULL,
              version INTEGER NOT NULL,
              level TEXT NOT NULL DEFAULT 'topic',
              state TEXT NOT NULL,
              tier TEXT,
              verdict TEXT,
              primary_code TEXT,
              codes_json TEXT NOT NULL DEFAULT '[]',
              policy_version INTEGER,
              conditions_json TEXT NOT NULL DEFAULT '[]',
              approved_by TEXT,
              approved_at TEXT,
              approved_policy_version INTEGER,
              brief_json TEXT NOT NULL,
              origin TEXT NOT NULL,
              created_at TEXT NOT NULL,
              created_by TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              updated_by TEXT,
              UNIQUE(account_id, topic_slug, version)
            );

            -- The sources level S excludes (docs/discovery/07-topic-policy.md
            -- §7.2): a domain or a URL prefix in `address`, from a register or
            -- the administrator's manual list. A platform is excluded by
            -- prefix, never whole (`t.me/...`, `habr.com/...`). Synchronisation
            -- rewrites a register's rows: an entry gone from the register turns
            -- 'removed' with its moment, so a domain's history outlives the
            -- register's page. The same domain in two registers is two rows --
            -- leaving one does not readmit it. Only the name, the reference and
            -- the dates of an entry are imported: never a TIN, a SNILS, a date
            -- of birth or bank details, which the registers carry (152-FZ,
            -- minimisation).
            CREATE TABLE IF NOT EXISTS policy_denylist (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              address TEXT NOT NULL,
              kind TEXT NOT NULL,
              register TEXT NOT NULL,
              entry_ref TEXT,
              entry_name TEXT,
              source_url TEXT,
              status TEXT NOT NULL DEFAULT 'active',
              added_at TEXT NOT NULL,
              added_by TEXT NOT NULL,
              removed_at TEXT,
              removed_by TEXT,
              note TEXT,
              UNIQUE(address, kind, register)
            );

            -- The names of the registers (07 §6, §7.1): organisations and
            -- people for the footnotes of level P and the stop list of gate Q3,
            -- and the titles of the federal list of extremist materials, which
            -- serve as a ban only (Q3(b), Q6) and never become a query. One row
            -- per form of a name -- as the register writes it, an alias, a
            -- transliteration -- so a lookup is by `normalized`, the matching
            -- key the code writes. `mark_kind` is the footnote an entry needs
            -- ('extremist', 'liquidated', 'terrorist', 'foreign_agent',
            -- 'undesirable'; NULL for a title). Synchronisation rewrites a
            -- register's rows as it does the denylist's. No TIN, no SNILS, no
            -- date of birth: the register of foreign agents carries them, and a
            -- footnote needs a name, not an identity.
            CREATE TABLE IF NOT EXISTS policy_names (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              register TEXT NOT NULL,
              entry_ref TEXT NOT NULL,
              entity_kind TEXT NOT NULL,
              name TEXT NOT NULL,
              normalized TEXT NOT NULL,
              form TEXT NOT NULL DEFAULT 'register',
              mark_kind TEXT,
              included_on TEXT,
              excluded_on TEXT,
              status TEXT NOT NULL DEFAULT 'active',
              added_at TEXT NOT NULL,
              added_by TEXT NOT NULL,
              removed_at TEXT,
              UNIQUE(register, entry_ref, normalized)
            );

            -- One row per synchronisation of a register (07 §7.2, I-D11): what
            -- was read, whether it was applied, and the diff the administrator
            -- gets by mail. 'refused' is the guard -- an empty or sharply shrunk
            -- list is not applied and the previous one stays in force. The
            -- newest successful row of a mandatory register is its freshness:
            -- none for 72 hours closes search, the loading of pages and the
            -- polling of feeds. Kept 90 days.
            CREATE TABLE IF NOT EXISTS policy_sync_runs (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              register TEXT NOT NULL,
              started_at TEXT NOT NULL,
              finished_at TEXT,
              status TEXT NOT NULL,
              source_url TEXT,
              source_updated_at TEXT,
              content_sha256 TEXT,
              entries_read INTEGER,
              entries_in_force INTEGER,
              added INTEGER,
              removed INTEGER,
              diff_json TEXT NOT NULL DEFAULT '{}',
              error TEXT,
              notified_at TEXT
            );

            -- The journal of decisions on topics (07 §1.7, POL-01..POL-10):
            -- every verdict of level T with its votes and dictionary hits, every
            -- decision of the administrator, every dispute; kept twelve months.
            -- Appended, never rewritten, with the one exception the policy
            -- makes: `input_text`, the raw input of a topic that was refused and
            -- so never saved, is cleared after 90 days, and the category, the
            -- codes and `input_sha256` stay (POL-03). `decision_id` is the
            -- number a refusal shows for a dispute; `refers_to` -- the decision
            -- this one answers (a review of a dispute, a dispute of a refusal).
            -- The votes, the dictionary hits and the `rationale_admin` inside
            -- `votes_json` are the administrator's: a moderator is shown a
            -- category and a reason text (topic-brief-v1).
            CREATE TABLE IF NOT EXISTS policy_decisions (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              decision_id TEXT NOT NULL UNIQUE,
              created_at TEXT NOT NULL,
              account_id TEXT NOT NULL,
              topic_slug TEXT,
              brief_version INTEGER,
              kind TEXT NOT NULL,
              trigger TEXT,
              policy_version INTEGER NOT NULL,
              tier TEXT,
              primary_code TEXT,
              codes_json TEXT NOT NULL DEFAULT '[]',
              outcome TEXT NOT NULL,
              votes_json TEXT NOT NULL DEFAULT '[]',
              dictionary_json TEXT NOT NULL DEFAULT '[]',
              conditions_json TEXT NOT NULL DEFAULT '[]',
              actor TEXT NOT NULL,
              comment TEXT,
              refers_to TEXT,
              input_sha256 TEXT,
              input_text TEXT
            );

            -- The journal of the open web (07 §5.4, R-D42, ADR-D03 item 8): one
            -- row per search query -- the Search API, Wordstat, and the GNews
            -- query of v1 behind the Q gates (R-D19) -- and one per page load,
            -- with the decisions of the gates. It is the evidence under article
            -- 13.53 of the Code of Administrative Offences that nothing was
            -- searched for on purpose, which is why it lives in this file,
            -- inside the backup, and is never aggregated: twelve months, for the
            -- administrator only. Feed polls, robots.txt and catalogue probes go
            -- to `fetch_log` of the search file instead (ADR-D03).
            --
            -- What a row holds and what it never holds: the owner's id and the
            -- versions of the brief and the policy, never the brief; the query
            -- as it was sent or refused, because the query is the evidence;
            -- for a page, `url_sha256` and never the URL -- a page dropped at
            -- Q8 leaves its hash and category (07 §5.3). `gates_json` -- each
            -- gate that ran and its answer; `gate_mode` -- 'enforce', or 'log'
            -- for the GNews queries before their dry run. Nothing here reaches
            -- /readyz or a job's error (I-D12).
            CREATE TABLE IF NOT EXISTS discovery_queries (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              created_at TEXT NOT NULL,
              kind TEXT NOT NULL,
              channel TEXT NOT NULL,
              purpose TEXT NOT NULL,
              account_id TEXT NOT NULL,
              topic_slug TEXT,
              brief_version INTEGER,
              policy_version INTEGER NOT NULL,
              run_id TEXT,
              operation_id TEXT,
              query_text TEXT,
              params_json TEXT NOT NULL DEFAULT '{}',
              url_sha256 TEXT,
              gate_mode TEXT NOT NULL DEFAULT 'enforce',
              gates_json TEXT NOT NULL DEFAULT '{}',
              outcome TEXT NOT NULL,
              results INTEGER,
              dropped INTEGER,
              http_status INTEGER,
              robots TEXT,
              material TEXT,
              error TEXT
            );

            -- Discovery v2, schema S2: the catalogue and the runs (step
            -- DS-2.1a of docs/discovery/stage2/plan.md, change
            -- discovery-retrieval-v1). Four additive tables, like S1: no
            -- MIGRATIONS step, user_version stays 4, no FOREIGN KEY. What a run
            -- finds -- candidates, texts, vectors, stories, the caches of
            -- feeds and robots.txt -- is not here but in the search file,
            -- data/discovery.sqlite3, outside the backup (ADR-D03). This file
            -- keeps what has to outlive that one: whose sources a topic has,
            -- which runs there were and who paid for them, which operations
            -- were paid for, how much of an owner's day is spent.

            -- The catalogue of a topic's sources (step 2.8, decision R-D39):
            -- one row per address, per owner and topic -- a site or a
            -- section, with the feed found for it or without one, and then
            -- searched with `site:`. `kind` -- what the row is: 'catalog' (a
            -- source of the topic), 'excluded' (a site the owner excluded,
            -- B13: nothing of it is fetched or kept for the topic; filed under
            -- the niche's slug, it is excluded from every topic of the niche).
            -- A site a run found outside the catalogue is no row: the desk
            -- tells it by its host and offers «Добавить в каталог», which
            -- writes a 'catalog' row (step 4.2). `state` -- the catalogue's
            -- machine, its names step 2.8's; `checked_at`, `next_check_at`,
            -- `failures` and `error` (a code) are its schedule. `origin` --
            -- where the source came from: the brief's examples (B12), the
            -- domains of the topic's search, a model's suggestion, the owner.
            -- `title` and `why` are what the window shows (step 2.10): the
            -- site's name is a string of the open web, printed as text.
            -- `tier` -- B12's tier, 1-3; `brief_version` -- the version the
            -- source was found or checked for: a catalogue is rebuilt when the
            -- brief's sources, geography, languages or breadth change (R-D21).
            -- `feed_status` and `feed_last_entry_at` -- what the polls of the
            -- feed say (a feed silent for 14 days is failing); the polls
            -- themselves go to the search file's `fetch_log`. Kept for good:
            -- the owner removes their own sources, so the counters act of the
            -- next release counts the table among the counters the service
            -- lowers itself, and each addition and removal leaves an event in
            -- the security journal to explain a lower count (plan §4).
            CREATE TABLE IF NOT EXISTS owner_sources (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              account_id TEXT NOT NULL,
              topic_slug TEXT NOT NULL,
              url TEXT NOT NULL,
              host TEXT NOT NULL,
              kind TEXT NOT NULL DEFAULT 'catalog',
              state TEXT NOT NULL,
              origin TEXT NOT NULL,
              title TEXT,
              why TEXT,
              tier INTEGER,
              language TEXT,
              feed_url TEXT,
              feed_kind TEXT,
              feed_status TEXT,
              feed_last_entry_at TEXT,
              brief_version INTEGER,
              checked_at TEXT,
              next_check_at TEXT,
              failures INTEGER NOT NULL DEFAULT 0,
              error TEXT,
              added_at TEXT NOT NULL,
              added_by TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              updated_by TEXT,
              UNIQUE(account_id, topic_slug, url)
            );

            -- A run of a day (step 2.9, ADR-D01 item 2): one owner's topic
            -- for one post date, under one version of its brief and of the
            -- policy; `attempt` grows with «Искать заново». `run_id`, a UUID4,
            -- is the only key the pool in the search file carries, and a pool
            -- is handed out only once the run here names the same owner
            -- (ADR-D03 items 4-5): a database restored from a copy cannot hand
            -- anybody a pool that is not theirs, and a pool without its run is
            -- an orphan the retention drops. `payer_account_id` and `mode` are
            -- fixed when the run is claimed, by the owner's effective mode
            -- then -- the platform pays in the shadow, the owner in `live` --
            -- and every step of the run bills them, whatever the mode becomes
            -- meanwhile (ADR-D02 item 4); the day's limits are the owner's,
            -- never the payer's (I-D6). `submit_at`, `cutoff_at` and
            -- `generate_at` -- S = G - 60, G - 10 and G, in UTC, so the job
            -- finds what is due by an index rather than by a calendar per
            -- owner. `claimed_at` and `lease_until` -- the lease: a run whose
            -- lease ran out, a restart, goes on from its operations and never
            -- sends a request again (I-D9). `state` -- the run's machine, its
            -- names step 2.9's; the cutoff leaves 'ready' or 'partial', and
            -- only after its pool is committed in the search file (ADR-D03
            -- item 4). `params_json` -- what the run was asked (the channel
            -- mix, k, the window); `counters_json` -- what it did, in numbers;
            -- `cost_rub_micros` -- the snapshot of its accumulated cost, the
            -- ledger's rows of owner kind 'discovery_run' (ADR-D02 item 5);
            -- `reason` and `trace_json` -- codes, never a brief, a query or an
            -- address (I-D12). Kept 90 days.
            CREATE TABLE IF NOT EXISTS discovery_runs (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              run_id TEXT NOT NULL UNIQUE,
              account_id TEXT NOT NULL,
              payer_account_id TEXT NOT NULL,
              mode TEXT NOT NULL,
              post_date TEXT NOT NULL,
              topic_slug TEXT NOT NULL,
              brief_version INTEGER NOT NULL,
              policy_version INTEGER NOT NULL,
              attempt INTEGER NOT NULL DEFAULT 1,
              trigger TEXT NOT NULL DEFAULT 'schedule',
              state TEXT NOT NULL,
              submit_at TEXT,
              cutoff_at TEXT,
              generate_at TEXT,
              claimed_at TEXT,
              lease_until TEXT,
              params_json TEXT NOT NULL DEFAULT '{}',
              counters_json TEXT NOT NULL DEFAULT '{}',
              cost_rub_micros INTEGER,
              reason TEXT,
              trace_json TEXT NOT NULL DEFAULT '[]',
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              finished_at TEXT,
              UNIQUE(account_id, post_date, topic_slug, brief_version, attempt)
            );

            -- One row per deferred operation of the Search API, the thing that
            -- is paid for (I-D9, ADR-D04 item 5). Written in 'submitting'
            -- *before* the request leaves -- the default, so a writer cannot
            -- forget it -- and given the provider's `operation_id` the moment
            -- the answer comes. A row a restart finds without one becomes
            -- 'unknown' and is never sent again: the request may have been
            -- paid for, and the reconciliation with the bill shows a lost one,
            -- where a second request would only pay twice; for the same reason
            -- its reservation of the owner's day stays spent (I-D6). SQLite
            -- lets NULLs share a UNIQUE column, so the requests of a run wait
            -- side by side without an id, and an id, once set, is one
            -- operation's. `purpose` -- a day's run ('run', with its `run_id`),
            -- a catalogue being built ('catalog'), a preview ('preview');
            -- `account_id` -- whose material and whose limits;
            -- `payer_account_id` -- whose bill: the poll runs in a paid context
            -- on that account (clarification U-9). `brief_version` and
            -- `policy_version` -- what every poll checks the topic against
            -- first: the operation of a topic that is no longer allowed is
            -- closed with its results unread (I-D4). `query_id` -- the row of
            -- `discovery_queries` with the query as sent and its gates; the
            -- text of a query lives there and nowhere else. `submitted_at` is
            -- the answer with the id, the moment the ledger bills; `ready_at`,
            -- the operation done, which the latency gate G-S3 measures;
            -- `next_poll_at` and `polls`, the schedule of the polls, which cost
            -- nothing; `reason`, a code. Kept 90 days.
            CREATE TABLE IF NOT EXISTS discovery_operations (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              operation_id TEXT UNIQUE,
              purpose TEXT NOT NULL,
              run_id TEXT,
              account_id TEXT NOT NULL,
              payer_account_id TEXT NOT NULL,
              topic_slug TEXT,
              brief_version INTEGER,
              policy_version INTEGER NOT NULL,
              query_id INTEGER,
              state TEXT NOT NULL DEFAULT 'submitting',
              created_at TEXT NOT NULL,
              submitted_at TEXT,
              next_poll_at TEXT,
              polls INTEGER NOT NULL DEFAULT 0,
              ready_at TEXT,
              closed_at TEXT,
              results INTEGER,
              reason TEXT,
              updated_at TEXT NOT NULL
            );

            -- An owner's day counters of v2 (I-D6, decision R-D21): one row per
            -- owner, local day of the service, mode, kind and topic. `kind` is
            -- what is counted: a Search API request, a Wordstat request, a
            -- preview, a parse of a brief, a rebuild of a catalogue...; `mode`
            -- is 'all' for every one of the kind and 'sync' for the synchronous
            -- among them, each with a limit of its own (150 requests a day, 30
            -- of them synchronous); `topic_slug` names the topic of a limit
            -- per topic (two rebuilds of a catalogue a day), '' the owner's.
            -- The owner is the material's, never the payer: a shadow run the
            -- platform pays for spends its owner's day. `used` is reserved
            -- under `db.lock` before a request leaves, by one conditional
            -- UPDATE (`used + n <= cap`), so of two threads racing for the last
            -- unit one passes; it goes back down only for a request that
            -- certainly never reached the provider, and `returned` counts
            -- those. Kept 30 days; a new day is a new row, so the counters act
            -- never preserves the table (plan §4).
            CREATE TABLE IF NOT EXISTS discovery_quota_days (
              account_id TEXT NOT NULL,
              local_day TEXT NOT NULL,
              mode TEXT NOT NULL,
              kind TEXT NOT NULL,
              topic_slug TEXT NOT NULL DEFAULT '',
              used INTEGER NOT NULL DEFAULT 0,
              returned INTEGER NOT NULL DEFAULT 0,
              updated_at TEXT NOT NULL,
              PRIMARY KEY(account_id, local_day, mode, kind, topic_slug)
            );

            -- Schema S3a of Discovery v2 (step DS-3.8a, plan §2.3 and §4;
            -- decisions R-D17, R-D18, R-D48): the shadow's blind comparison,
            -- the acceptance metric of gate G-S3, kept for good. Two tables:
            -- what is said of a whole day -- its run, the side v1 was shown
            -- on, the one rating, who gave it and when, the run's price then --
            -- is one row, and what is said of each source -- where it was
            -- shown, its mark -- is a row of its own. One row a source with the
            -- day's fields on each would let one day carry two ratings or two
            -- sides. The release that creates them counts both in CHANGING.

            -- The comparison of one shadow day of an owner. `run_id` -- the
            -- run of the shadow whose pool gave the list of v2, or the one that
            -- failed: no list then, and the day counts as a loss of G-S3
            -- (`run_state = 'failed'`); the runs go after 90 days, this row
            -- does not, so the metric is read from these two tables alone.
            -- `run_reason` -- the run's code (I-D12). `draft_id` -- the first
            -- draft v1 wrote for the day, whose sources are the other list;
            -- `NULL` when v1 wrote none (a service account without the daily
            -- draft, R-D44): the list of v2 is marked alone and nothing is
            -- rated. `v1_side` -- 'A' or 'B', where v1 was shown, drawn at
            -- random when the lists were taken (R-D18); `NULL` without two
            -- lists. `k` -- the places of the issue of v2, the run's own.
            -- `rating` -- v2 against v1 (`better`, `same`, `worse`), read from
            -- the side the owner chose, with who and when; set once.
            -- `cost_rub_micros` -- the run's price at the rating, in
            -- micro-roubles (R-D48: shown with the sides, after the rating);
            -- `NULL` before it, and when a part of the cost is in a currency
            -- without a rate.
            CREATE TABLE IF NOT EXISTS discovery_shadow_comparisons (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              account_id TEXT NOT NULL,
              post_date TEXT NOT NULL,
              topic_slug TEXT NOT NULL,
              run_id TEXT NOT NULL UNIQUE,
              run_state TEXT NOT NULL CHECK (run_state IN ('ready', 'partial', 'failed')),
              run_reason TEXT,
              draft_id TEXT,
              v1_side TEXT CHECK (v1_side IS NULL OR v1_side IN ('A', 'B')),
              k INTEGER NOT NULL CHECK (k >= 0),
              rating TEXT CHECK (rating IS NULL OR rating IN ('better', 'same', 'worse')),
              rated_by TEXT,
              rated_at TEXT,
              cost_rub_micros INTEGER,
              created_at TEXT NOT NULL,
              UNIQUE(account_id, post_date),
              CHECK ((rating IS NULL) = (rated_at IS NULL) AND (rating IS NULL) = (rated_by IS NULL)),
              CHECK (rating IS NULL OR v1_side IS NOT NULL),
              CHECK (cost_rub_micros IS NULL OR (cost_rub_micros >= 0 AND rating IS NOT NULL))
            );

            -- The lists of a comparison as they were shown: one row a source of
            -- one list, in its order -- v1's (`list_side = 'v1'`, the draft's
            -- sources) or v2's (the issue of the run's pool). The address, the
            -- site and the title, which plan §2.3 keeps for good (`07` §2.2),
            -- and an excerpt of at most 300 characters (I-D7), never a text.
            -- `label` -- the owner's mark of the source, the relevance of
            -- `docs/discovery/09-evaluation.md` §2.4: 2 what the channel is read
            -- for, 1 on the topic but secondary, 0 off the topic or no news;
            -- who set it and when. Both lists are marked, so the marks do not
            -- tell the lists apart before the rating; P@k of G-S3 is read from
            -- the rows of v2. A row is written once, only its mark changes.
            CREATE TABLE IF NOT EXISTS discovery_shadow_ratings (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              comparison_id INTEGER NOT NULL,
              list_side TEXT NOT NULL CHECK (list_side IN ('v1', 'v2')),
              position INTEGER NOT NULL CHECK (position >= 1),
              source_url TEXT NOT NULL,
              source_host TEXT NOT NULL,
              title TEXT NOT NULL CHECK (length(title) <= 300),
              excerpt TEXT NOT NULL CHECK (length(excerpt) <= 300),
              label INTEGER CHECK (label IS NULL OR label IN (0, 1, 2)),
              labeled_by TEXT,
              labeled_at TEXT,
              created_at TEXT NOT NULL,
              UNIQUE(comparison_id, list_side, position),
              CHECK ((label IS NULL) = (labeled_at IS NULL) AND (label IS NULL) = (labeled_by IS NULL))
            );

            -- Schema S3 of Discovery v2 (step DS-4.1, plan §2.3 and §4;
            -- decision R-D24; FB-03, FB-04, FB-08 of docs/discovery/
            -- 02-product.md): what the owner said of the sources of a draft
            -- written from a pool, kept for good -- the acceptance metric of
            -- gate G-S4 (FB-08) and the input of the selection's rules
            -- (R-D24). One row is one action on one source of one draft:
            -- `off_topic` -- «Не по теме…» with one of its six reasons (FB-03);
            -- `exclude_site` -- «Исключить сайт…» from the topic or the whole
            -- niche, `scope` (FB-04: the rule itself is the catalogue's row of
            -- `owner_sources`, this is who asked for it from which source);
            -- `catalog_add` -- «Добавить в каталог» of a site outside the
            -- topic's catalogue. No row is ever deleted: the owner's «Отменить»
            -- of a mark is `withdrawn_at` and `withdrawn_by`, so the counters
            -- act of the release after this one preserves the count (plan §4).
            --
            -- `account_id` -- the draft's owner, whose marks these are and whose
            -- runs alone they change (I-D1, FB-06); `draft_id` -- the draft the
            -- mark was put on; `run_id` -- the run whose pool the draft was
            -- written from; `post_date`, `topic_slug`, `brief_version` -- the
            -- issue, its rubric and the version of the brief the run searched
            -- by (FB-03). `source_url` -- the source as the draft links it;
            -- `source_host` -- its site in level S's form, what the trust of
            -- R-D24 is kept by; `story_id` -- the pool's story of the source,
            -- while the search file still had it (`05` §6.2). `reason` -- one
            -- of FB-03's six for a mark and nothing else; `note` -- the owner's
            -- words of «Другое…», 200 characters at most and never a source's.
            -- An owner has one mark in force on an address of an issue: the
            -- partial index below holds it, a withdrawn mark leaves room for a
            -- new one.
            CREATE TABLE IF NOT EXISTS discovery_feedback (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              account_id TEXT NOT NULL,
              draft_id TEXT NOT NULL,
              run_id TEXT NOT NULL,
              post_date TEXT NOT NULL,
              topic_slug TEXT NOT NULL,
              brief_version INTEGER NOT NULL,
              source_url TEXT NOT NULL,
              source_host TEXT NOT NULL,
              story_id TEXT,
              kind TEXT NOT NULL CHECK (kind IN ('off_topic', 'exclude_site', 'catalog_add')),
              reason TEXT CHECK (
                reason IS NULL OR reason IN ('off_topic', 'outdated', 'advertising', 'duplicate', 'unreliable', 'other')
              ),
              note TEXT CHECK (note IS NULL OR length(note) BETWEEN 1 AND 200),
              scope TEXT CHECK (scope IS NULL OR scope IN ('topic', 'niche')),
              created_by TEXT NOT NULL,
              created_at TEXT NOT NULL,
              withdrawn_by TEXT,
              withdrawn_at TEXT,
              CHECK ((kind = 'off_topic') = (reason IS NOT NULL)),
              CHECK (note IS NULL OR coalesce(reason, '') = 'other'),
              CHECK ((kind = 'exclude_site') = (scope IS NOT NULL)),
              CHECK ((withdrawn_at IS NULL) = (withdrawn_by IS NULL)),
              CHECK (withdrawn_at IS NULL OR kind = 'off_topic')
            );
            """
        )
        # `body_en` is nullable on purpose: legacy rows created before the
        # bilingual feature keep NULL, and the service layer -- not the schema --
        # enforces that a new publication carries a translation.
        self._ensure_column("post_drafts", "body_en", "TEXT")
        self._ensure_column("published_posts", "body_en", "TEXT")
        self._ensure_column("weekly_summaries", "body_en", "TEXT")
        self._ensure_column("post_drafts", "scheduled_post_date", "TEXT")
        self._ensure_column("post_drafts", "scheduled_publish_at", "TEXT")
        self._ensure_column("post_drafts", "parent_draft_id", "TEXT")
        self._ensure_column("moderation_events", "comment_text", "TEXT")
        self._ensure_column("published_posts", "visibility", "TEXT NOT NULL DEFAULT 'public'")
        self._ensure_column("weekly_summaries", "visibility", "TEXT NOT NULL DEFAULT 'public'")
        self._ensure_column("weekly_summaries", "state", "TEXT NOT NULL DEFAULT 'published'")
        self._ensure_column("weekly_summaries", "image_url", "TEXT")
        self._ensure_column("weekly_summaries", "metadata_json", "TEXT NOT NULL DEFAULT '{}'")
        self._ensure_column("runtime_settings", "updated_by", "TEXT")
        self._ensure_column("surface_publications", "followup_ids_json", "TEXT")
        # Заявка на права живёт колонками учётной записи, а не отдельной таблицей:
        # заявка всегда одна на человека, у неё нет истории состояний, и админ
        # смотрит её в том же списке, где меняет роль.
        self._ensure_column("moderator_accounts", "access_requested_at", "TEXT")
        self._ensure_column("moderator_accounts", "access_request_note", "TEXT")
        # Who owns the material, the surface and the spend. Added here rather
        # than written into the `CREATE TABLE` above so that a database created
        # today and one migrated from v2 end up with the same column order:
        # `ALTER TABLE ... ADD COLUMN` appends, and a fresh database goes
        # through these lines too.
        #
        # Nullable on purpose. The writers still insert without them (that is a
        # separate change), and a row that arrives ownerless is adopted by the
        # administrator at the next start -- see `_adopt_ownerless_material` in
        # `app/service.py`. A `NOT NULL` column here would have meant changing
        # the migration and every writer in one release, which is the mixture
        # the project rules forbid.
        self._ensure_column("post_drafts", "owner_account_id", "TEXT")
        self._ensure_column("weekly_summaries", "owner_account_id", "TEXT")
        self._ensure_column("surface_accounts", "owner_account_id", "TEXT")
        self._ensure_column("generation_usage", "account_id", "TEXT")
        # The key a digest is filed under outside its own table
        # (`app/material.py::digest_material_key`). Equal to `week_key` for
        # every digest that exists today, which is why nothing recorded so far
        # has to be rewritten; a moderator's digest of the same week will carry
        # a different value, and `week_key` is not unique on its own: the pair
        # `(owner_account_id, week_key)` is (migration v4).
        self._ensure_column("weekly_summaries", "digest_id", "TEXT")
        # The monthly ceiling on what a moderator's material may cost, in
        # millionths of a rouble; NULL means no ceiling. Micros, like
        # `generation_usage.cost_micros`, so the budget and the ledger are
        # compared without a float in between.
        self._ensure_column("moderator_accounts", "monthly_budget_rub_micros", "INTEGER")
        # The consent to the privacy policy an account was created with: the
        # edition of `/privacy/` it was given to and the moment
        # (`registration-consent-v1`). The operator has to be able to prove
        # the consent the processing rests on for as long as the account lives;
        # the security journal names the edition too, but the journal is
        # purged after its retention. Columns rather than a table, like the
        # access request: one consent in force per person. NULL on an account
        # made before the console asked for it.
        self._ensure_column("moderator_accounts", "privacy_consent_version", "TEXT")
        self._ensure_column("moderator_accounts", "privacy_consent_at", "TEXT")
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_published_posts_date_visibility "
            "ON published_posts(post_date, visibility)"
        )
        # The console asks "every cover ever generated for this material" on each
        # draft it opens, which is a lookup by owner and nothing else.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_post_image_links_owner "
            "ON post_image_links(owner_kind, owner_id, id)"
        )
        # A tick scans for due manual publications on every pass, so the lookup by
        # state plus scheduled moment must not degrade into a full table scan.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_post_drafts_scheduled_publish "
            "ON post_drafts(state, scheduled_publish_at)"
        )
        # The editorial desk loads one calendar day at a time and orders it by
        # creation, so the day lookup must not scan the whole draft table.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_post_drafts_scheduled_post_date "
            "ON post_drafts(scheduled_post_date, created_at)"
        )
        # Every authenticated request resolves its session by primary key, but the
        # console also lists an account's live sessions and a credential change
        # revokes them in bulk; both filter on the same three columns.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_moderator_sessions_account "
            "ON moderator_sessions(account_id, revoked_at, expires_at)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_moderator_sessions_expiry "
            "ON moderator_sessions(expires_at)"
        )
        # The administrator's history reads every account newest-first. The
        # session id joins the sort only as a tie-break: `moderator_sessions` has
        # no autoincrement key of its own, and OFFSET paging over a non-unique
        # order repeats and skips rows.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_moderator_sessions_created "
            "ON moderator_sessions(created_at DESC)"
        )
        # The security journal is read newest-first, filtered by account, and --
        # on the login path -- counted by type within a time window. The last of
        # those runs on every failed sign-in, so it must not scan the table.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_security_events_created "
            "ON security_events(created_at DESC)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_security_events_account "
            "ON security_events(account_id, created_at DESC)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_security_events_type "
            "ON security_events(event_type, created_at DESC)"
        )
        # The console lists leads newest first, optionally by status; the public
        # intake looks a contact up by e-mail to merge a repeat into its row.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_leads_created ON leads(created_at DESC)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_leads_status ON leads(status, created_at DESC)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_leads_email ON leads(email, updated_at DESC)"
        )
        # A challenge is looked up by id on the hot path, but issuing one also has
        # to find the account's live challenge of the same purpose in order to
        # supersede it and to apply the resend cooldown.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_auth_challenges_lookup "
            "ON auth_challenges(account_id, purpose, consumed_at, expires_at)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_auth_challenges_expiry "
            "ON auth_challenges(expires_at)"
        )
        # The console shows an account's linked identities, and the callback looks
        # one up by provider and subject -- the latter is served by the UNIQUE
        # constraint, which is also the rule that one Yandex account cannot be
        # linked to two moderators.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_moderator_identities_account "
            "ON moderator_identities(account_id, provider)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_oauth_states_expiry "
            "ON oauth_states(expires_at)"
        )
        # The dispatcher scans for due surface publications on every pass of the
        # scheduler loop, so the lookup by state plus moment must not degrade
        # into a full table scan the way the manual publication scan would have.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_surface_publications_due "
            "ON surface_publications(state, scheduled_at)"
        )
        # The editorial desk asks for every surface of one material each time a
        # moderator selects a draft.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_surface_publications_entity "
            "ON surface_publications(entity_kind, entity_key)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_surface_content_entity "
            "ON surface_content(entity_kind, entity_key)"
        )
        # The spend tab aggregates a calendar period, optionally for one actor;
        # both reads walk the ledger by day.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_generation_usage_day "
            "ON generation_usage(local_day, provider)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_generation_usage_actor "
            "ON generation_usage(actor, local_day)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_generation_usage_owner "
            "ON generation_usage(owner_kind, owner_id, id)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_usage_rate_checks_provider "
            "ON usage_rate_checks(provider, checked_at)"
        )
        # The chart reads a time range by moment, not by day.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_generation_usage_created "
            "ON generation_usage(created_at)"
        )
        # The desk, the scheduler and the ledger all ask "this owner's, on this
        # day" once the owner dimension is read; without these the question is
        # a full scan of the table it is asked of.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_post_drafts_owner_date "
            "ON post_drafts(owner_account_id, scheduled_post_date, created_at)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_generation_usage_account "
            "ON generation_usage(account_id, local_day)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_surface_accounts_owner "
            "ON surface_accounts(owner_account_id, kind, title)"
        )
        # A digest's key is unique across the service, not per owner: it is what
        # `surface_publications.entity_key` and `post_image_links.owner_id`
        # point at. The index is unique rather than plain so that a second
        # digest can never claim a key that already addresses another one; NULL
        # does not collide in SQLite, which is what lets the column arrive
        # before the writers fill it.
        self.conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_weekly_summaries_digest_id "
            "ON weekly_summaries(digest_id)"
        )
        # One digest per owner per week -- the constraint the upsert of a rebuild
        # conflicts on. An index rather than a table constraint because
        # `owner_account_id` arrives by `ALTER TABLE`; `ON CONFLICT` accepts
        # either. A row with no owner does not collide (SQLite treats NULLs as
        # distinct), which is what lets the legacy rows wait for adoption.
        self.conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_weekly_summaries_owner_week "
            "ON weekly_summaries(owner_account_id, week_key)"
        )
        # Schema S1 of Discovery v2 (the tables above). A topic has one version
        # in force at most: a second 'active' row would let an edit awaiting
        # approval go out beside the approved version, so the database refuses
        # it rather than leave the choice to whichever reader comes first.
        self.conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_topic_briefs_in_force "
            "ON topic_briefs(account_id, topic_slug) WHERE state = 'active'"
        )
        # The administrator's queue -- the topics awaiting approval, across
        # owners, oldest first.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_topic_briefs_state "
            "ON topic_briefs(state, created_at)"
        )
        # Level S asks "is this address excluded" per candidate, which the
        # UNIQUE constraint serves (address first); synchronisation diffs a
        # register's entries in force against the list it has just read.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_policy_denylist_register "
            "ON policy_denylist(register, status)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_policy_names_normalized "
            "ON policy_names(normalized)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_policy_names_register "
            "ON policy_names(register, status)"
        )
        # Freshness is the newest successful run of each register (I-D11);
        # the purge drops runs older than 90 days by their start.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_policy_sync_runs_register "
            "ON policy_sync_runs(register, finished_at)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_policy_sync_runs_started "
            "ON policy_sync_runs(started_at)"
        )
        # The two journals are read by owner and topic -- a topic's history, a
        # day's refusals of one owner (POL-08), a month's disputes (POL-06), a
        # brief's queries -- and purged by age; the query journal is also read
        # by run, the trace of a day's search.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_policy_decisions_owner "
            "ON policy_decisions(account_id, topic_slug, created_at)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_policy_decisions_created "
            "ON policy_decisions(created_at)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_discovery_queries_owner "
            "ON discovery_queries(account_id, topic_slug, created_at)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_discovery_queries_created "
            "ON discovery_queries(created_at)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_discovery_queries_run "
            "ON discovery_queries(run_id)"
        )
        # Schema S2 (the tables above). The catalogue is read by owner and
        # topic -- the window, a run's sources -- and asked by host whether a
        # site is excluded; its machine looks for the checks that are due
        # across owners; a feed in two catalogues is polled once for both.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_owner_sources_topic "
            "ON owner_sources(account_id, topic_slug, kind, state)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_owner_sources_host "
            "ON owner_sources(account_id, host)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_owner_sources_due "
            "ON owner_sources(state, next_check_at)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_owner_sources_feed "
            "ON owner_sources(feed_url)"
        )
        # The job finds the runs due for their submission and for their cutoff
        # by state and moment; the desk and the tick find an owner's day by the
        # UNIQUE key; the purge drops runs, operations and day counters by age.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_discovery_runs_submit "
            "ON discovery_runs(state, submit_at)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_discovery_runs_cutoff "
            "ON discovery_runs(state, cutoff_at)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_discovery_runs_created "
            "ON discovery_runs(created_at)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_discovery_operations_due "
            "ON discovery_operations(state, next_poll_at)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_discovery_operations_run "
            "ON discovery_operations(run_id)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_discovery_operations_created "
            "ON discovery_operations(created_at)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_discovery_quota_days_day "
            "ON discovery_quota_days(local_day)"
        )
        # Schema S3 (the table above). One mark in force per address of an
        # owner's issue: a second click, a second tab, a regeneration that
        # kept the source cannot count it twice -- the desk reads a day's marks
        # by this key too. The trust of a site (R-D24) is counted by owner and
        # site; FB-08 reads an owner's issues over a window of days.
        self.conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_discovery_feedback_in_force "
            "ON discovery_feedback(account_id, post_date, topic_slug, source_url) "
            "WHERE kind = 'off_topic' AND withdrawn_at IS NULL"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_discovery_feedback_site "
            "ON discovery_feedback(account_id, kind, source_host)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_discovery_feedback_day "
            "ON discovery_feedback(account_id, post_date)"
        )
        self.conn.commit()
        self._ensure_column("usage_rates", "created_by", "TEXT")

        # Everything above is idempotent and describes the current shape of the
        # schema. Anything that has to run exactly once -- a backfill, a rewrite,
        # a data migration -- goes through `apply_pending`, which records what it
        # has done in `PRAGMA user_version`.
        with self.lock:
            apply_pending(self.conn)

    def register_local_date(self, timezone: str) -> None:
        """Expose `local_date(utc_stamp)` to SQL, in the service timezone.

        The desk groups drafts by their local calendar day. A fixed offset would be
        wrong for a timezone with daylight saving, so the conversion goes through the
        same `zoneinfo` path as every other local/UTC conversion in the service.
        """

        self.conn.create_function(
            "local_date",
            1,
            lambda value: local_date_from_utc(value, timezone),
            deterministic=True,
        )
        # The ledger stamps `local_day` at insert time with the same conversion,
        # so a period query is an indexed range rather than a function scan.
        self._timezone = timezone

    def read_runtime_setting(self, key: str) -> str | None:
        row = self.conn.execute(
            "SELECT value FROM runtime_settings WHERE key = ?",
            (key,),
        ).fetchone()
        return str(row["value"]) if row is not None else None

    def read_runtime_setting_entry(self, key: str):
        """The whole row -- value, when and by whom -- or `None`.

        Read from HTTP threads with no lock of the caller's (the console card
        of the landing switch), so it takes the lock itself.
        """

        with self.lock:
            return self.conn.execute(
                "SELECT key, value, updated_at, updated_by FROM runtime_settings WHERE key = ?",
                (key,),
            ).fetchone()

    def write_runtime_setting(self, key: str, value: str, updated_by: str | None = None) -> None:
        self.conn.execute(
            """
            INSERT INTO runtime_settings(key, value, updated_at, updated_by)
            VALUES(?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
              value = excluded.value,
              updated_at = excluded.updated_at,
              updated_by = excluded.updated_by
            """,
            (key, value, utc_now_naive().isoformat(), updated_by),
        )
        self.conn.commit()

    # --- Moderator accounts ------------------------------------------------
    #
    # Credentials live here rather than in `runtime_settings` on purpose. A
    # runtime setting is a value the console may reset back to `.env`; a password
    # must not have a "restore from configuration" button, and an account needs
    # columns of its own so the audit trail can name a person.

    # Columns a caller may update. Anything outside this set -- `account_id`,
    # `created_at`, `created_by` -- is immutable once the row exists.
    _ACCOUNT_UPDATABLE_COLUMNS = frozenset(
        {
            "login",
            "role",
            "password_hash",
            "email",
            "email_verified_at",
            "display_name",
            "status",
            "login_2fa_enabled",
            "password_changed_at",
            "last_login_at",
            "access_requested_at",
            "access_request_note",
            "monthly_budget_rub_micros",
            "privacy_consent_version",
            "privacy_consent_at",
        }
    )

    def count_accounts(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS total FROM moderator_accounts").fetchone()
        return int(row["total"])

    # --- Accounts ----------------------------------------------------------
    #
    # Every writer below is called from HTTP threads with no lock of the
    # caller's -- sign-in, session issue and revoke, account edits,
    # invitations, identities, verification codes -- and all threads share
    # the one connection. A `commit()` from such a thread would commit
    # whatever the scheduler has half-written under `db.lock`, and the
    # scheduler's rollback would then undo nothing. So each writer takes the
    # lock itself, the rule `insert_security_event` set; `RLock` keeps
    # callers that already hold it unaffected. Platform queue item U-1;
    # `tests/test_account_writers_lock.py` holds every writer to it.

    def insert_account(
        self,
        account_id: str,
        login: str,
        role: str,
        password_hash: str | None,
        email: str | None = None,
        email_verified_at: str | None = None,
        display_name: str | None = None,
        status: str = "active",
        created_by: str | None = None,
        privacy_consent_version: str | None = None,
        privacy_consent_at: str | None = None,
    ) -> None:
        # The consent travels in the same INSERT as the account: an account
        # that exists without the consent it was created with is the gap
        # `registration-consent-v1` closes.
        with self.lock:
            now = utc_now_naive().isoformat()
            self.conn.execute(
                """
                INSERT INTO moderator_accounts(
                  account_id, login, role, password_hash, email, email_verified_at,
                  display_name, status, login_2fa_enabled, created_at, created_by, updated_at,
                  privacy_consent_version, privacy_consent_at
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
                """,
                (
                    account_id,
                    login,
                    role,
                    password_hash,
                    email,
                    email_verified_at,
                    display_name,
                    status,
                    now,
                    created_by,
                    now,
                    privacy_consent_version,
                    privacy_consent_at,
                ),
            )
            self.conn.commit()

    def find_account_by_login(self, login: str) -> sqlite3.Row | None:
        # `login` is declared COLLATE NOCASE, so this comparison is already
        # case-insensitive; callers normalize to lower case on write anyway.
        # Locked like the writers: the password reset calls it off the request,
        # and so does every sign-in (`tests/test_account_writers_lock.py`).
        with self.lock:
            return self.conn.execute(
                "SELECT * FROM moderator_accounts WHERE login = ?",
                (login,),
            ).fetchone()

    def find_account_by_email(self, email: str) -> sqlite3.Row | None:
        """Учётная запись с этим адресом, если она есть.

        Нужна для обнаружения столкновения при смене `ADMIN_EMAIL`: адрес
        зарезервирован, поэтому в норме занять его никто не может, но
        отредактированная руками база такое состояние создать способна.
        """

        return self.conn.execute(
            "SELECT * FROM moderator_accounts WHERE lower(email) = lower(?)",
            (email,),
        ).fetchone()

    def list_accounts_by_email(self, email: str, limit: int | None = None) -> list[sqlite3.Row]:
        """The accounts that use this address, oldest first, at most `limit`.

        The address is not unique -- the column has no index, and making it
        unique is a schema change -- so a password reset requested by address
        has to consider every holder rather than an arbitrary one. It reads
        them all and caps the ones it mails (`app.password_reset`): a cap here
        would count holders no link may serve.
        """

        with self.lock:
            return self.conn.execute(
                """
                SELECT * FROM moderator_accounts
                WHERE lower(email) = lower(?)
                ORDER BY created_at ASC, login ASC
                LIMIT ?
                """,
                (email, -1 if limit is None else limit),
            ).fetchall()

    def find_account(self, account_id: str) -> sqlite3.Row | None:
        with self.lock:
            return self.conn.execute(
                "SELECT * FROM moderator_accounts WHERE account_id = ?",
                (account_id,),
            ).fetchone()

    def list_accounts(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM moderator_accounts ORDER BY created_at ASC, login ASC"
        ).fetchall()

    def update_account(self, account_id: str, **fields: object) -> None:
        with self.lock:
            unknown = set(fields) - self._ACCOUNT_UPDATABLE_COLUMNS
            if unknown:
                raise ValueError(f"unknown account columns: {sorted(unknown)}")
            if not fields:
                return
            assignments = ", ".join(f"{column} = ?" for column in fields)
            params = list(fields.values())
            params.append(utc_now_naive().isoformat())
            params.append(account_id)
            self.conn.execute(
                f"UPDATE moderator_accounts SET {assignments}, updated_at = ? WHERE account_id = ?",
                tuple(params),
            )
            self.conn.commit()

    # --- Sessions ----------------------------------------------------------
    #
    # The row holds no secret. The cookie keeps its HMAC envelope and carries only
    # `session_id`, so a leaked database file still cannot be turned into a forged
    # cookie without `SESSION_SECRET`.

    def insert_session(
        self,
        session_id: str,
        account_id: str,
        expires_at: str,
        auth_method: str,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        with self.lock:
            now = utc_now_naive().isoformat()
            self.conn.execute(
                """
                INSERT INTO moderator_sessions(
                  session_id, account_id, created_at, expires_at, last_seen_at,
                  auth_method, ip, user_agent
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (session_id, account_id, now, expires_at, now, auth_method, ip, user_agent),
            )
            self.conn.commit()

    def find_session(self, session_id: str):
        """Any session row by id, live or not.

        `load_active_session` cannot serve the administrator's revoke: it filters
        dead rows out, so an already-revoked session would be reported as unknown
        rather than as already revoked, and the owner needed for the audit trail
        would not come back at all.
        """

        return self.conn.execute(
            "SELECT * FROM moderator_sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()

    def load_active_session(self, session_id: str, now: str):
        """A live session joined to its account, or `None`.

        One statement rather than two lookups: this is the hot path of every
        authenticated request, and the account status is part of what makes the
        session valid, so disabling an account logs it out immediately.

        Called from HTTP threads with no lock of the caller's, several at once
        on every tab switch of the console, so it takes the lock itself -- the
        rule `insert_security_event` follows. `RLock`: holders are unaffected.
        """

        with self.lock:
            return self.conn.execute(
                """
                SELECT s.session_id, s.account_id, s.created_at, s.expires_at, s.last_seen_at,
                       s.auth_method, s.ip, s.user_agent,
                       a.login, a.role, a.status, a.email, a.email_verified_at,
                       a.login_2fa_enabled, a.display_name
                FROM moderator_sessions s
                JOIN moderator_accounts a ON a.account_id = s.account_id
                WHERE s.session_id = ?
                  AND s.revoked_at IS NULL
                  AND s.expires_at > ?
                  AND a.status = 'active'
                """,
                (session_id, now),
            ).fetchone()

    def touch_session(self, session_id: str, seen_at: str) -> None:
        # From the same HTTP threads as the lookup: an unlocked `commit()` here
        # would commit whatever another thread has half-written under the lock.
        with self.lock:
            self.conn.execute(
                "UPDATE moderator_sessions SET last_seen_at = ? WHERE session_id = ?",
                (seen_at, session_id),
            )
            self.conn.commit()

    def revoke_session(self, session_id: str, revoked_by: str | None, reason: str) -> bool:
        """Revoke one live session; False when it was already revoked or gone.

        The `revoked_at IS NULL` guard lives in the UPDATE rather than in a
        preceding SELECT, so two concurrent revocations cannot both report
        success.
        """

        with self.lock:
            cursor = self.conn.execute(
                """
                UPDATE moderator_sessions
                SET revoked_at = ?, revoked_by = ?, revoke_reason = ?
                WHERE session_id = ? AND revoked_at IS NULL
                """,
                (utc_now_naive().isoformat(), revoked_by, reason, session_id),
            )
            self.conn.commit()
            return cursor.rowcount == 1

    def revoke_account_sessions(
        self,
        account_id: str,
        revoked_by: str | None,
        reason: str,
        except_session_id: str | None = None,
    ) -> int:
        with self.lock:
            sql = """
                UPDATE moderator_sessions
                SET revoked_at = ?, revoked_by = ?, revoke_reason = ?
                WHERE account_id = ? AND revoked_at IS NULL
            """
            params: list[object] = [
                utc_now_naive().isoformat(),
                revoked_by,
                reason,
                account_id,
            ]
            if except_session_id is not None:
                sql += " AND session_id != ?"
                params.append(except_session_id)
            cursor = self.conn.execute(sql, tuple(params))
            self.conn.commit()
            return int(cursor.rowcount)

    def list_account_sessions(self, account_id: str, now: str) -> list:
        return self.conn.execute(
            """
            SELECT session_id, account_id, created_at, expires_at, last_seen_at,
                   auth_method, ip, user_agent
            FROM moderator_sessions
            WHERE account_id = ? AND revoked_at IS NULL AND expires_at > ?
            ORDER BY last_seen_at DESC
            """,
            (account_id, now),
        ).fetchall()

    def list_sessions(
        self,
        now: str,
        limit: int,
        offset: int = 0,
        account_id: str | None = None,
        status: str | None = None,
        created_from: str | None = None,
        created_to: str | None = None,
    ) -> tuple[list, int]:
        """A page of the service's session history, newest first, with its total.

        No second table records the history: a session row already outlives its
        own revocation and expiry, and `delete_expired_sessions` on the scheduler
        tick is the only thing that removes one. So this listing *is* the history,
        and nothing new has to be written to keep it.

        `LEFT JOIN`, unlike the live listing it replaces: the table carries no
        foreign key, and an audit view that silently drops a row it cannot name
        is the one failure a session log must not have.
        """

        conditions: list[str] = []
        params: list[object] = []
        if account_id is not None:
            conditions.append("s.account_id = ?")
            params.append(account_id)
        # The status is derived, never stored -- `revoked_at` and `expires_at`
        # already carry it, and nothing runs at the moment a session lapses that
        # could write a stored copy. It arrives here only from the route's
        # whitelist and is never interpolated.
        if status == "active":
            conditions.append("s.revoked_at IS NULL AND s.expires_at > ?")
            params.append(now)
        elif status == "revoked":
            conditions.append("s.revoked_at IS NOT NULL")
        elif status == "expired":
            conditions.append("s.revoked_at IS NULL AND s.expires_at <= ?")
            params.append(now)
        if created_from is not None:
            conditions.append("s.created_at >= ?")
            params.append(created_from)
        if created_to is not None:
            # Half-open on purpose. `created_at` is written with microseconds and
            # the console's picker has minute precision; an inclusive `<=` on a
            # string comparison would drop every session opened inside the chosen
            # minute. The route rounds the bound up to compensate.
            conditions.append("s.created_at < ?")
            params.append(created_to)
        where = ""
        if conditions:
            where = " WHERE " + " AND ".join(conditions)
        joined = (
            " FROM moderator_sessions s"
            " LEFT JOIN moderator_accounts a ON a.account_id = s.account_id"
        )
        total_row = self.conn.execute(
            f"SELECT COUNT(*) AS total{joined}{where}",
            tuple(params),
        ).fetchone()
        rows = self.conn.execute(
            "SELECT s.session_id, s.account_id, s.created_at, s.expires_at, s.last_seen_at,"
            " s.revoked_at, s.revoked_by, s.revoke_reason, s.auth_method, s.ip, s.user_agent,"
            " a.login, a.role"
            f"{joined}{where}"
            " ORDER BY s.created_at DESC, s.session_id DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
        return rows, int(total_row["total"])

    def delete_expired_sessions(self, before: str) -> int:
        cursor = self.conn.execute(
            "DELETE FROM moderator_sessions WHERE expires_at <= ?",
            (before,),
        )
        self.conn.commit()
        return int(cursor.rowcount)

    # --- External identities ------------------------------------------------
    #
    # A table rather than a column on the account, because the rule "only an
    # already-linked account may sign in" is literally a lookup by (provider,
    # subject), and `UNIQUE(provider, subject)` is the invariant that one Yandex
    # account cannot be attached to two moderators.

    def insert_identity(
        self,
        account_id: str,
        provider: str,
        subject: str,
        login_hint: str | None = None,
        email_hint: str | None = None,
        linked_by: str | None = None,
    ) -> None:
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO moderator_identities(
                  account_id, provider, subject, login_hint, email_hint, linked_at, linked_by
                )
                VALUES(?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    account_id,
                    provider,
                    subject,
                    login_hint,
                    email_hint,
                    utc_now_naive().isoformat(),
                    linked_by,
                ),
            )
            self.conn.commit()

    def find_identity(self, provider: str, subject: str):
        return self.conn.execute(
            "SELECT * FROM moderator_identities WHERE provider = ? AND subject = ?",
            (provider, subject),
        ).fetchone()

    def list_identities(self, account_id: str) -> list:
        # Locked: a password reset reads it from an HTTP thread and the operator
        # CLI next to the running service (`tests/test_account_writers_lock.py`).
        with self.lock:
            return self.conn.execute(
                "SELECT * FROM moderator_identities WHERE account_id = ? ORDER BY linked_at ASC",
                (account_id,),
            ).fetchall()

    def touch_identity_login(self, identity_id: int) -> None:
        with self.lock:
            self.conn.execute(
                "UPDATE moderator_identities SET last_login_at = ? WHERE id = ?",
                (utc_now_naive().isoformat(), identity_id),
            )
            self.conn.commit()

    def delete_identity(self, account_id: str, provider: str) -> int:
        with self.lock:
            cursor = self.conn.execute(
                "DELETE FROM moderator_identities WHERE account_id = ? AND provider = ?",
                (account_id, provider),
            )
            self.conn.commit()
            return int(cursor.rowcount)

    # --- OAuth handshake state ----------------------------------------------

    def insert_oauth_state(
        self,
        state: str,
        provider: str,
        mode: str,
        code_verifier: str,
        redirect_to: str,
        expires_at: str,
        account_id: str | None = None,
        ip: str | None = None,
    ) -> None:
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO oauth_states(
                  state, provider, mode, code_verifier, account_id, redirect_to,
                  created_at, expires_at, ip
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    state,
                    provider,
                    mode,
                    code_verifier,
                    account_id,
                    redirect_to,
                    utc_now_naive().isoformat(),
                    expires_at,
                    ip,
                ),
            )
            self.conn.commit()

    def take_oauth_state(self, state: str, now: str):
        """Read a handshake state and delete it in the same breath.

        Deleted rather than flagged: `code_verifier` is a live secret for the
        length of the handshake, and a consumed row has no further use. The
        delete is also what makes the state single-use, so a replayed callback
        finds nothing.
        """

        with self.lock:
            row = self.conn.execute(
                "SELECT * FROM oauth_states WHERE state = ? AND expires_at > ?",
                (state, now),
            ).fetchone()
            cursor = self.conn.execute("DELETE FROM oauth_states WHERE state = ?", (state,))
            self.conn.commit()
            return row if cursor.rowcount == 1 else None

    def delete_account_oauth_states(self, account_id: str) -> int:
        """Drop every handshake an account has in flight.

        A link handshake carries the account it was started for; its callback
        needs no session and no password. A password reset calls this so a
        handshake parked by whoever held the old password cannot link a way
        back in after it.
        """

        with self.lock:
            cursor = self.conn.execute(
                "DELETE FROM oauth_states WHERE account_id = ?",
                (account_id,),
            )
            self.conn.commit()
            return int(cursor.rowcount)

    def delete_expired_oauth_states(self, before: str) -> int:
        cursor = self.conn.execute(
            "DELETE FROM oauth_states WHERE expires_at <= ?",
            (before,),
        )
        self.conn.commit()
        return int(cursor.rowcount)

    # --- Verification codes -------------------------------------------------
    #
    # One table serves signing in with a code, verifying an address, and changing
    # credentials: the machinery is identical -- mint, hash, send, expire, count
    # attempts, consume -- and three copies of a rate limiter would drift.

    def insert_challenge(
        self,
        challenge_id: str,
        purpose: str,
        account_id: str,
        destination: str,
        code_hash: str,
        expires_at: str,
        max_attempts: int,
        ip: str | None = None,
        payload_json: str = "{}",
    ) -> None:
        with self.lock:
            now = utc_now_naive().isoformat()
            self.conn.execute(
                """
                INSERT INTO auth_challenges(
                  challenge_id, purpose, account_id, destination, code_hash,
                  created_at, expires_at, last_sent_at, max_attempts, ip, payload_json
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    challenge_id,
                    purpose,
                    account_id,
                    destination,
                    code_hash,
                    now,
                    expires_at,
                    now,
                    max_attempts,
                    ip,
                    payload_json,
                ),
            )
            self.conn.commit()

    # The readers below are locked as well: the password reset mints its link
    # in a background task after the response, on a pool thread holding no lock
    # of its own, and `issue_challenge` reads the send limits before it writes.

    def find_challenge(self, challenge_id: str):
        with self.lock:
            return self.conn.execute(
                "SELECT * FROM auth_challenges WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchone()

    def latest_live_challenge(self, account_id: str, purpose: str, now: str):
        with self.lock:
            return self.conn.execute(
                """
                SELECT * FROM auth_challenges
                WHERE account_id = ? AND purpose = ? AND consumed_at IS NULL AND expires_at > ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (account_id, purpose, now),
            ).fetchone()

    def consume_challenge(self, challenge_id: str, reason: str) -> bool:
        """Spend a challenge exactly once.

        The `consumed_at IS NULL` guard is inside the UPDATE, so two requests
        racing on the same code cannot both be told they won.
        """

        with self.lock:
            cursor = self.conn.execute(
                """
                UPDATE auth_challenges
                SET consumed_at = ?, consumed_reason = ?
                WHERE challenge_id = ? AND consumed_at IS NULL
                """,
                (utc_now_naive().isoformat(), reason, challenge_id),
            )
            self.conn.commit()
            return cursor.rowcount == 1

    def supersede_challenges(self, account_id: str, purpose: str) -> int:
        """Retire an account's other live codes for the same purpose.

        Several valid codes at once would multiply the guessing surface, so
        issuing a new one invalidates the previous.
        """

        with self.lock:
            cursor = self.conn.execute(
                """
                UPDATE auth_challenges
                SET consumed_at = ?, consumed_reason = 'superseded'
                WHERE account_id = ? AND purpose = ? AND consumed_at IS NULL
                """,
                (utc_now_naive().isoformat(), account_id, purpose),
            )
            self.conn.commit()
            return int(cursor.rowcount)

    def supersede_account_challenges(self, account_id: str, reason: str) -> int:
        """Погасить все живые коды учётной записи, независимо от назначения.

        Нужна, когда меняется сам адрес: код, уже отправленный на прежний ящик,
        иначе оставался бы действительным до конца своего срока, и владелец
        старого ящика мог бы им воспользоваться.
        """

        with self.lock:
            cursor = self.conn.execute(
                """
                UPDATE auth_challenges
                SET consumed_at = ?, consumed_reason = ?
                WHERE account_id = ? AND consumed_at IS NULL
                """,
                (utc_now_naive().isoformat(), reason, account_id),
            )
            self.conn.commit()
            return int(cursor.rowcount)

    def register_challenge_attempt(self, challenge_id: str) -> int:
        """Count a verification attempt and return the new total.

        Committed before the code is compared, so a dropped connection or a
        crash mid-request cannot hand the caller a fresh budget.
        """

        with self.lock:
            self.conn.execute(
                "UPDATE auth_challenges SET attempts = attempts + 1 WHERE challenge_id = ?",
                (challenge_id,),
            )
            self.conn.commit()
            row = self.conn.execute(
                "SELECT attempts FROM auth_challenges WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchone()
            return int(row["attempts"]) if row is not None else 0

    def count_challenges_since(self, account_id: str, purpose: str, since: str) -> int:
        with self.lock:
            row = self.conn.execute(
                """
                SELECT COUNT(*) AS total FROM auth_challenges
                WHERE account_id = ? AND purpose = ? AND created_at >= ?
                """,
                (account_id, purpose, since),
            ).fetchone()
        return int(row["total"])

    def delete_expired_challenges(self, before: str, created_before: str | None = None) -> int:
        """Drop expired codes; with `created_before`, only those created earlier.

        The send ceilings count rows of this table, so the purge keeps a
        ceiling's window of them even after they expire.
        """

        cursor = self.conn.execute(
            "DELETE FROM auth_challenges WHERE expires_at <= ? AND created_at < ?",
            (before, created_before if created_before is not None else before),
        )
        self.conn.commit()
        return int(cursor.rowcount)

    # --- Security journal --------------------------------------------------

    def insert_security_event(
        self,
        event_id: str,
        event_type: str,
        outcome: str,
        account_id: str | None = None,
        target_account_id: str | None = None,
        login_attempted: str | None = None,
        auth_method: str | None = None,
        session_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
        reason: str | None = None,
        payload_json: str = "{}",
    ) -> None:
        # Called from HTTP threads for every anonymous 401/403 and login attempt,
        # i.e. without any lock of the caller's. `commit()` on the shared
        # connection commits whatever transaction the scheduler thread has
        # half-written under `db.lock` -- so this write takes the lock itself.
        # `RLock`: callers that already hold it are unaffected.
        with self.lock:
            self._insert_security_event(
                event_id, event_type, outcome, account_id, target_account_id,
                login_attempted, auth_method, session_id, ip, user_agent, reason, payload_json,
            )

    def _insert_security_event(
        self,
        event_id: str,
        event_type: str,
        outcome: str,
        account_id: str | None,
        target_account_id: str | None,
        login_attempted: str | None,
        auth_method: str | None,
        session_id: str | None,
        ip: str | None,
        user_agent: str | None,
        reason: str | None,
        payload_json: str,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO security_events(
              event_id, created_at, event_type, outcome, account_id, target_account_id,
              login_attempted, auth_method, session_id, ip, user_agent, reason, payload_json
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                utc_now_naive().isoformat(),
                event_type,
                outcome,
                account_id,
                target_account_id,
                login_attempted,
                auth_method,
                session_id,
                ip,
                user_agent,
                reason,
                payload_json,
            ),
        )
        self.conn.commit()

    def list_security_events(
        self,
        limit: int,
        offset: int = 0,
        account_id: str | None = None,
        event_type: str | None = None,
        outcome: str | None = None,
        since: str | None = None,
    ) -> tuple[list, int]:
        conditions: list[str] = []
        params: list[object] = []
        if account_id is not None:
            conditions.append("account_id = ?")
            params.append(account_id)
        if event_type is not None:
            conditions.append("event_type = ?")
            params.append(event_type)
        if outcome is not None:
            conditions.append("outcome = ?")
            params.append(outcome)
        if since is not None:
            conditions.append("created_at >= ?")
            params.append(since)
        where = ""
        if conditions:
            where = " WHERE " + " AND ".join(conditions)
        total_row = self.conn.execute(
            f"SELECT COUNT(*) AS total FROM security_events{where}",
            tuple(params),
        ).fetchone()
        rows = self.conn.execute(
            f"SELECT * FROM security_events{where} "
            "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
        return rows, int(total_row["total"])

    def _throttle_conditions(
        self,
        event_type: str,
        since: str,
        ip: str | None,
        login_attempted: str | None,
    ) -> tuple[str, tuple]:
        conditions = ["event_type = ?", "created_at >= ?"]
        params: list[object] = [event_type, since]
        if ip is not None:
            conditions.append("ip = ?")
            params.append(ip)
        if login_attempted is not None:
            conditions.append("login_attempted = ?")
            params.append(login_attempted)
        return " AND ".join(conditions), tuple(params)

    def count_security_events(
        self,
        event_type: str,
        since: str,
        ip: str | None = None,
        login_attempted: str | None = None,
    ) -> int:
        """Count matching events in a window -- the login throttle's counter.

        One of `ip`/`login_attempted` is expected: the throttle keeps a bucket per
        source address and a bucket per attempted login, so rotating addresses
        does not multiply the budget available against one account.
        """

        where, params = self._throttle_conditions(event_type, since, ip, login_attempted)
        row = self.conn.execute(
            f"SELECT COUNT(*) AS total FROM security_events WHERE {where}",
            params,
        ).fetchone()
        return int(row["total"])

    def oldest_security_event_at(
        self,
        event_type: str,
        since: str,
        ip: str | None = None,
        login_attempted: str | None = None,
    ) -> str | None:
        """When the window's oldest matching event happened, for `Retry-After`."""

        where, params = self._throttle_conditions(event_type, since, ip, login_attempted)
        row = self.conn.execute(
            f"SELECT MIN(created_at) AS oldest FROM security_events WHERE {where}",
            params,
        ).fetchone()
        if row is None or row["oldest"] is None:
            return None
        return str(row["oldest"])

    def delete_security_events_before(self, before: str) -> int:
        cursor = self.conn.execute(
            "DELETE FROM security_events WHERE created_at < ?",
            (before,),
        )
        self.conn.commit()
        return int(cursor.rowcount)

    # --- Leads (applications from the landing page) -------------------------
    #
    # Written by the public intake from HTTP threads and read, updated and
    # deleted by the administrator from the console -- no caller holds the
    # lock, so every method takes it itself (the accounts-module rule).

    def insert_lead(
        self,
        lead_id: str,
        name: str,
        email: str,
        company: str | None,
        phone: str | None,
        interest: str | None,
        message: str | None,
        language: str,
        source_page: str | None,
        utm_json: str,
        consent_version: str,
        consent_at: str,
        ip: str | None,
    ) -> None:
        now = utc_now_naive().isoformat()
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO leads(
                  lead_id, created_at, updated_at, status, name, email, company, phone,
                  interest, message, language, source_page, utm_json,
                  consent_version, consent_at, ip
                )
                VALUES(?, ?, ?, 'new', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lead_id, now, now, name, email, company, phone,
                    interest, message, language, source_page, utm_json,
                    consent_version, consent_at, ip,
                ),
            )
            self.conn.commit()

    def find_lead(self, lead_id: str):
        with self.lock:
            return self.conn.execute(
                "SELECT * FROM leads WHERE lead_id = ?",
                (lead_id,),
            ).fetchone()

    def find_recent_lead_by_email(self, email: str, since: str):
        """The contact's most recently touched lead inside the merge window.

        `updated_at`, not `created_at`: a contact who writes again keeps
        landing in the same row for as long as the conversation is alive.
        The address is compared as stored; callers normalize it first.
        """

        with self.lock:
            return self.conn.execute(
                """
                SELECT * FROM leads
                WHERE email = ? AND updated_at >= ?
                ORDER BY updated_at DESC, id DESC
                LIMIT 1
                """,
                (email, since),
            ).fetchone()

    def append_lead_message(self, lead_id: str, text: str, at: str) -> None:
        """Merge a repeat application into the existing row.

        The new text is dated and appended, the row is touched, and a closed
        lead reopens as `new`: the administrator's note stays, the reason it
        was closed does not -- it no longer holds.
        """

        stamped = f"[{at}] {text}"
        with self.lock:
            self.conn.execute(
                """
                UPDATE leads
                SET message = CASE
                      WHEN message IS NULL OR message = '' THEN ?
                      ELSE message || char(10) || char(10) || ?
                    END,
                    updated_at = ?,
                    status = CASE WHEN status = 'closed' THEN 'new' ELSE status END,
                    closed_reason = CASE WHEN status = 'closed' THEN NULL ELSE closed_reason END
                WHERE lead_id = ?
                """,
                (stamped, stamped, at, lead_id),
            )
            self.conn.commit()

    def list_leads(self, limit: int, offset: int = 0, status: str | None = None) -> tuple[list, int]:
        where = ""
        params: list[object] = []
        if status is not None:
            where = " WHERE status = ?"
            params.append(status)
        with self.lock:
            total_row = self.conn.execute(
                f"SELECT COUNT(*) AS total FROM leads{where}",
                tuple(params),
            ).fetchone()
            rows = self.conn.execute(
                f"SELECT * FROM leads{where} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
        return rows, int(total_row["total"])

    def update_lead_status(
        self,
        lead_id: str,
        status: str,
        closed_reason: str | None,
        admin_note: str | None,
        by: str | None,
    ) -> bool:
        """Set the status, the reason it was closed and the note; False for an unknown id.

        Vocabulary is the router's business (`app/leads.py`); this stores what it
        was given.
        """

        now = utc_now_naive().isoformat()
        with self.lock:
            cursor = self.conn.execute(
                """
                UPDATE leads
                SET status = ?, closed_reason = ?, admin_note = ?,
                    status_changed_at = ?, status_changed_by = ?, updated_at = ?
                WHERE lead_id = ?
                """,
                (status, closed_reason, admin_note, now, by, now, lead_id),
            )
            self.conn.commit()
        return cursor.rowcount == 1

    def mark_lead_notified(self, lead_id: str, at: str) -> None:
        with self.lock:
            self.conn.execute(
                "UPDATE leads SET notified_at = ? WHERE lead_id = ?",
                (at, lead_id),
            )
            self.conn.commit()

    def delete_lead(self, lead_id: str) -> bool:
        with self.lock:
            cursor = self.conn.execute("DELETE FROM leads WHERE lead_id = ?", (lead_id,))
            self.conn.commit()
        return cursor.rowcount == 1

    def delete_leads_before(self, before: str) -> int:
        """Retention of the contact itself: rows not touched since `before` go."""

        with self.lock:
            cursor = self.conn.execute("DELETE FROM leads WHERE updated_at < ?", (before,))
            self.conn.commit()
        return int(cursor.rowcount)

    def clear_lead_ips_before(self, before: str) -> int:
        """The address follows the journal's retention, the contact its own."""

        with self.lock:
            cursor = self.conn.execute(
                "UPDATE leads SET ip = NULL WHERE ip IS NOT NULL AND created_at < ?",
                (before,),
            )
            self.conn.commit()
        return int(cursor.rowcount)

    def leads_created_since(self, since: str) -> tuple[int, str | None]:
        """How many rows the window holds and when its oldest was created -- the service ceiling."""

        with self.lock:
            row = self.conn.execute(
                "SELECT COUNT(*) AS total, MIN(created_at) AS oldest FROM leads WHERE created_at >= ?",
                (since,),
            ).fetchone()
        return int(row["total"]), (str(row["oldest"]) if row["oldest"] is not None else None)

    # --- channel showcases (channel-showcase-v1) ----------------------------
    #
    # Read by the public page from HTTP threads and by the channel-showcase desk,
    # written from the console. Every method takes the lock itself, the
    # accounts-module rule; the desk calls them under its own `@synchronized`,
    # and `lock` is re-entrant.

    def insert_showcase_if_absent(self, surface_id: str, slug: str, token: str, at: str, by: str | None):
        """Create the channel's showcase, enabled, unless it has one; return the stored row.

        The conflict is on the channel only: a token another showcase already
        holds is an `IntegrityError`, never a silent no-op, so the caller can
        mint another.
        """

        with self.lock:
            self.conn.execute(
                """
                INSERT INTO surface_showcases(
                  surface_id, slug, token, enabled, created_at, created_by, updated_at, updated_by
                )
                VALUES(?, ?, ?, 1, ?, ?, ?, ?)
                ON CONFLICT(surface_id) DO NOTHING
                """,
                (surface_id, slug, token, at, by, at, by),
            )
            self.conn.commit()
            return self.showcase_for_surface(surface_id)

    def showcase_for_surface(self, surface_id: str):
        with self.lock:
            return self.conn.execute(
                "SELECT * FROM surface_showcases WHERE surface_id = ?",
                (surface_id,),
            ).fetchone()

    def showcase_by_token(self, token: str):
        """The showcase a token opens, with what decides whether it is shown.

        Joined with its channel -- a showcase whose channel was deleted is not
        found -- and with the channel owner's account status, `NULL` when the
        owner has no account row.
        """

        with self.lock:
            return self.conn.execute(
                """
                SELECT s.*, sa.kind AS kind, sa.title AS title, sa.enabled AS surface_enabled,
                       sa.owner_account_id AS owner_account_id, a.status AS owner_status
                FROM surface_showcases s
                JOIN surface_accounts sa ON sa.surface_id = s.surface_id
                LEFT JOIN moderator_accounts a ON a.account_id = sa.owner_account_id
                WHERE s.token = ?
                """,
                (token,),
            ).fetchone()

    def update_showcase(self, surface_id: str, *, slug: str, enabled: bool, at: str, by: str | None) -> bool:
        """Set the slug and the switch; False when the channel has no showcase."""

        with self.lock:
            cursor = self.conn.execute(
                """
                UPDATE surface_showcases
                SET slug = ?, enabled = ?, updated_at = ?, updated_by = ?
                WHERE surface_id = ?
                """,
                (slug, 1 if enabled else 0, at, by, surface_id),
            )
            self.conn.commit()
        return cursor.rowcount == 1

    def rotate_showcase_token(self, surface_id: str, token: str, at: str, by: str | None) -> bool:
        """Replace the token; the previous one opens nothing from this moment."""

        with self.lock:
            cursor = self.conn.execute(
                """
                UPDATE surface_showcases
                SET token = ?, token_rotated_at = ?, updated_at = ?, updated_by = ?
                WHERE surface_id = ?
                """,
                (token, at, at, by, surface_id),
            )
            self.conn.commit()
        return cursor.rowcount == 1

    def store_image(self, raw: bytes, media_type: str) -> int:
        """Keep cover bytes once, addressed by their own hash.

        Publishing copies a draft's cover into `published_posts`, and a
        regenerated cover often differs from the previous one only by the row
        that points at it. Keying on the content hash means the same bytes are
        stored once however many rows reference them; `INSERT OR IGNORE`
        followed by a lookup is the two-statement form of "get or create" that
        SQLite gives us without an upsert returning clause.
        """

        digest = hashlib.sha256(raw).hexdigest()
        with self.lock:
            self.conn.execute(
                "INSERT OR IGNORE INTO post_images (sha256, media_type, bytes, created_at) "
                "VALUES (?, ?, ?, ?)",
                (digest, media_type, raw, utc_now_naive().isoformat()),
            )
            row = self.conn.execute(
                "SELECT id FROM post_images WHERE sha256 = ?", (digest,)
            ).fetchone()
            self.conn.commit()
        return int(row["id"])

    def link_image(
        self,
        image_id: int,
        *,
        owner_kind: str,
        owner_id: str,
        image_prompt: str | None = None,
        prompt_source: str | None = None,
        provider: str | None = None,
    ) -> None:
        """Record that `image_id` was generated for a given material.

        Idempotent by `UNIQUE(image_id, owner_kind, owner_id)`: regenerating a
        cover that comes back byte-identical -- the offline SVG provider does
        exactly that for an unchanged prompt -- must not grow the history by a
        row that says nothing new. The prompt of the first attempt is the one
        kept, because it is the one those bytes actually came from.
        """

        if not owner_id:
            return
        with self.lock:
            self.conn.execute(
                "INSERT OR IGNORE INTO post_image_links("
                "  image_id, owner_kind, owner_id, image_prompt, prompt_source, provider, created_at"
                ") VALUES(?, ?, ?, ?, ?, ?, ?)",
                (
                    image_id,
                    owner_kind,
                    owner_id,
                    image_prompt,
                    prompt_source,
                    provider,
                    utc_now_naive().isoformat(),
                ),
            )
            self.conn.commit()

    def image_origin(self, image_id: int):
        """How these bytes were first produced, whoever they were produced for.

        The prompt is a fact about the bytes, not about the row pointing at them,
        so a material that inherits a cover can honestly report the prompt it came
        from. Which material *commissioned* it is a different question, and the
        `prompt_source` written beside the inherited link is what answers it.
        """

        with self.lock:
            return self.conn.execute(
                "SELECT image_prompt, prompt_source, provider FROM post_image_links "
                "WHERE image_id = ? ORDER BY id LIMIT 1",
                (image_id,),
            ).fetchone()

    def image_link_for_owner(self, image_id: int, owner_kind: str, owner_id: str):
        """One material's claim on one cover, or `None` when it has none.

        This is the authorisation boundary for putting a stored cover back on a
        post: without it, an id in a request body would let any image in the
        database be pinned to any material, including one generated for somebody
        else's post. A material may only wear a cover its own history records,
        and `None` here is what makes the caller answer "no such cover" rather
        than confirming that the id exists somewhere.
        """

        with self.lock:
            return self.conn.execute(
                """
                SELECT image_id, image_prompt, prompt_source, provider, created_at
                FROM post_image_links
                WHERE image_id = ? AND owner_kind = ? AND owner_id = ?
                """,
                (image_id, owner_kind, owner_id),
            ).fetchone()

    def images_for_owner(self, owner_kind: str, owner_id: str) -> list[sqlite3.Row]:
        """Every cover generated for one material, newest first.

        Returns the metadata only -- never the bytes. The console renders the
        gallery through `/api/images/<id>`, which is cacheable; carrying a
        megabyte of BLOB per entry into a JSON list is what the covers were
        moved out of the content tables to avoid.
        """

        with self.lock:
            return self.conn.execute(
                """
                SELECT l.id AS link_id, l.image_id, l.image_prompt, l.prompt_source,
                       l.provider, l.created_at, i.media_type, i.sha256,
                       LENGTH(i.bytes) AS byte_size
                FROM post_image_links l
                JOIN post_images i ON i.id = l.image_id
                WHERE l.owner_kind = ? AND l.owner_id = ?
                ORDER BY l.id DESC
                """,
                (owner_kind, owner_id),
            ).fetchall()

    def load_image(self, image_id: int):
        with self.lock:
            return self.conn.execute(
                "SELECT media_type, bytes, sha256 FROM post_images WHERE id = ?",
                (image_id,),
            ).fetchone()

    def insert_raw_news(self, source_name: str, title: str, url: str, language: str, published_at: datetime) -> None:
        self.conn.execute(
            """
            INSERT INTO news_raw(source_name, title, url, language, published_at, fetched_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (
                source_name,
                title,
                url,
                language,
                as_utc_naive(published_at).isoformat(),
                utc_now_naive().isoformat(),
            ),
        )
        self.conn.commit()

    def insert_normalized_news(self, items: Iterable[NormalizedNewsItem]) -> int:
        inserted = 0
        for item in items:
            try:
                self.conn.execute(
                    """
                    INSERT INTO news_normalized(
                      source_name, title, canonical_url, dedup_signature, language, quality_score, published_at
                    )
                    VALUES(?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.source_name,
                        item.title,
                        item.canonical_url,
                        item.dedup_signature,
                        item.language,
                        item.quality_score,
                        as_utc_naive(item.published_at).isoformat(),
                    ),
                )
                inserted += 1
            except sqlite3.IntegrityError:
                continue
        self.conn.commit()
        return inserted

    # --- Spend ledger --------------------------------------------------------

    def seed_usage_rates(self, rates: Iterable[Rate] = BUILTIN_RATES) -> int:
        """Write the built-in price list, once per (provider, model, unit, window, date).

        Idempotent through the UNIQUE constraint: a restart adds nothing, a
        release with a new price adds one row and leaves the old one in place.
        """

        inserted = 0
        now = utc_now_naive().isoformat()
        for rate in rates:
            cursor = self.conn.execute(
                """
                INSERT OR IGNORE INTO usage_rates(
                  provider, model, unit, window, currency, price_micros, effective_from,
                  source, note, created_at
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, 'builtin', ?, ?)
                """,
                (
                    rate.provider, rate.model, rate.unit, rate.window, rate.currency,
                    rate.price_micros, rate.effective_from, rate.note, now,
                ),
            )
            inserted += cursor.rowcount if cursor.rowcount > 0 else 0
        self.conn.commit()
        return inserted

    def insert_usage_rate(self, rate: Rate, *, source: str, created_by: str | None) -> int:
        """Append one price row. A duplicate key is a ValueError, never a silent overwrite."""

        try:
            cursor = self.conn.execute(
                """
                INSERT INTO usage_rates(
                  provider, model, unit, window, currency, price_micros, effective_from,
                  source, note, created_at, created_by
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rate.provider, rate.model, rate.unit, rate.window, rate.currency,
                    rate.price_micros, rate.effective_from, source, rate.note,
                    utc_now_naive().isoformat(), created_by,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError(
                "a rate for this provider, model, unit, window and effective_from already exists"
            ) from exc
        self.conn.commit()
        return int(cursor.lastrowid or 0)

    def insert_rate_check(self, check) -> None:
        self.conn.execute(
            """
            INSERT INTO usage_rate_checks(provider, checked_at, status, source, detail, rates_found, rates_added)
            VALUES(?, ?, ?, ?, ?, ?, ?)
            """,
            (
                check.provider, check.checked_at or utc_now_naive().isoformat(), check.status,
                check.source, check.detail, check.rates_found, check.rates_added,
            ),
        )
        self.conn.commit()

    def latest_rate_checks(self, status: str | None = None) -> list[sqlite3.Row]:
        """The newest check per provider, optionally only checks with this status."""

        where = ""
        params: tuple[object, ...] = ()
        if status:
            where = "WHERE status = ?"
            params = (status,)
        query = f"""
            SELECT c.* FROM usage_rate_checks c
            JOIN (
              SELECT provider, MAX(id) AS id FROM usage_rate_checks
              {where}
              GROUP BY provider
            ) last ON last.id = c.id
        """
        return self.conn.execute(query, params).fetchall()

    def latest_manual_rates(self) -> list[sqlite3.Row]:
        """The newest hand-entered rate per provider: for a source-less provider, its freshness."""

        return self.conn.execute(
            """
            SELECT r.provider, r.created_at, r.created_by FROM usage_rates r
            JOIN (
              SELECT provider, MAX(id) AS id FROM usage_rates WHERE source = 'manual' GROUP BY provider
            ) last ON last.id = r.id
            """
        ).fetchall()

    def usage_moments(
        self, from_at: str, to_at: str, actor: str | None = None, account_id: str | None = None
    ) -> list[sqlite3.Row]:
        """Every row in a UTC range, priced or not, for the chart to bucket in local time."""

        query = """
            SELECT created_at, currency, cost_micros
            FROM generation_usage
            WHERE created_at >= ? AND created_at < ?
        """
        params: list[object] = [from_at, to_at]
        if actor is not None:
            query += " AND actor = ?"
            params.append(actor)
        if account_id is not None:
            query += " AND account_id = ?"
            params.append(account_id)
        query += " ORDER BY created_at"
        return self.conn.execute(query, params).fetchall()

    def list_usage_rates(self, provider: str | None = None) -> list[Rate]:
        query = "SELECT * FROM usage_rates"
        params: tuple[object, ...] = ()
        if provider:
            query += " WHERE provider = ?"
            params = (provider,)
        query += " ORDER BY provider, model, unit, window, effective_from"
        return [
            Rate(
                provider=row["provider"], model=row["model"], unit=row["unit"],
                currency=row["currency"], price_micros=int(row["price_micros"]),
                effective_from=row["effective_from"], window=row["window"],
                note=str(row["note"] or ""), rate_id=int(row["id"]),
            )
            for row in self.conn.execute(query, params).fetchall()
        ]

    def insert_usage(self, record: UsageRecord) -> int:
        """Store one paid request, priced by the rates in force at its moment."""

        rates = select_rates(
            self.list_usage_rates(record.provider), record.provider, record.model, record.created_at
        )
        currency, cost_micros, rate_ids = cost_for(record, rates)
        local_day = local_date_from_utc(record.created_at, self._timezone) or record.created_at[:10]
        cursor = self.conn.execute(
            """
            INSERT INTO generation_usage(
              call_id, attempt, created_at, local_day, actor, trigger, owner_kind, owner_id,
              account_id, kind, category, round, provider, model, status,
              input_tokens, input_cached_tokens, output_tokens, reasoning_tokens, units,
              currency, cost_micros, rate_ids_json, raw_usage_json, error
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.call_id, record.attempt, record.created_at, local_day,
                record.actor, record.trigger, record.owner_kind, record.owner_id,
                record.account_id,
                record.kind, record.category, record.round, record.provider, record.model,
                record.status, record.input_tokens, record.input_cached_tokens,
                record.output_tokens, record.reasoning_tokens, record.units,
                currency, cost_micros, json.dumps(rate_ids),
                json.dumps(record.raw_usage, ensure_ascii=False, default=str), record.error,
            ),
        )
        self.conn.commit()
        return int(cursor.lastrowid or 0)

    def reprice_usage(self, from_day: str, to_day: str) -> int:
        """Recompute cost from stored counts for every row in the day range.

        `cost_for` reads what the counts are -- tokens, images, requests -- from
        the row's (provider, model), so a search is repriced per request and an
        embeddings batch by its input tokens, with no column to consult.
        """

        rows = self.conn.execute(
            """
            SELECT id, call_id, attempt, created_at, kind, provider, model, status, round,
                   input_tokens, input_cached_tokens, output_tokens, reasoning_tokens, units
            FROM generation_usage
            WHERE local_day BETWEEN ? AND ?
            """,
            (from_day, to_day),
        ).fetchall()
        rates_by_provider: dict[str, list[Rate]] = {}
        changed = 0
        for row in rows:
            provider = row["provider"]
            if provider not in rates_by_provider:
                rates_by_provider[provider] = self.list_usage_rates(provider)
            record = UsageRecord(
                call_id=row["call_id"], kind=row["kind"], provider=provider, model=row["model"],
                status=row["status"], attempt=int(row["attempt"]), round=int(row["round"]),
                input_tokens=row["input_tokens"], input_cached_tokens=row["input_cached_tokens"],
                output_tokens=row["output_tokens"], reasoning_tokens=row["reasoning_tokens"],
                units=int(row["units"]), created_at=row["created_at"],
            )
            rates = select_rates(rates_by_provider[provider], provider, record.model, record.created_at)
            currency, cost_micros, rate_ids = cost_for(record, rates)
            cursor = self.conn.execute(
                """
                UPDATE generation_usage
                SET currency = ?, cost_micros = ?, rate_ids_json = ?
                WHERE id = ? AND (currency IS NOT ? OR cost_micros IS NOT ?)
                """,
                (currency, cost_micros, json.dumps(rate_ids), row["id"], currency, cost_micros),
            )
            changed += cursor.rowcount if cursor.rowcount > 0 else 0
        self.conn.commit()
        return changed

    def usage_tracking_since(self) -> str | None:
        row = self.conn.execute("SELECT MIN(local_day) AS first FROM generation_usage").fetchone()
        return str(row["first"]) if row is not None and row["first"] else None

    def usage_breakdown(
        self, from_at: str, to_at: str, actor: str | None = None, account_id: str | None = None
    ) -> list[sqlite3.Row]:
        """Sums per (category, provider, model, currency, status) for a UTC range `[from_at, to_at)`.

        `actor` is who pressed the button, `account_id` is whose material was
        generated -- the two differ whenever the scheduler or an administrator
        works on somebody's else's day, and the bill follows the material
        (`docs/platform/adr/ADR-001-owner-is-account.md`).

        `units` is summed as it is: images for one pair, requests for another.
        The report reads which from the pair (`app/usage_pricing.price_form`).
        """

        query = """
            SELECT category, provider, model, currency, status,
                   COUNT(*) AS calls,
                   SUM(COALESCE(cost_micros, 0)) AS cost_micros,
                   SUM(cost_micros IS NULL AND status IN ('ok', 'empty')) AS unpriced,
                   SUM(COALESCE(input_tokens, 0)) AS input_tokens,
                   SUM(COALESCE(input_cached_tokens, 0)) AS input_cached_tokens,
                   SUM(COALESCE(output_tokens, 0)) AS output_tokens,
                   SUM(units) AS units
            FROM generation_usage
            WHERE created_at >= ? AND created_at < ?
        """
        params: list[object] = [from_at, to_at]
        if actor is not None:
            query += " AND actor = ?"
            params.append(actor)
        if account_id is not None:
            query += " AND account_id = ?"
            params.append(account_id)
        query += " GROUP BY category, provider, model, currency, status"
        return self.conn.execute(query, params).fetchall()

    def usage_by_kind(
        self, from_at: str, to_at: str, kinds: tuple[str, ...], actor: str | None = None, account_id: str | None = None
    ) -> list[sqlite3.Row]:
        """`usage_breakdown`'s sums for the calls of the given kinds, per (kind, provider, model, currency, status).

        The lines of the search by the topic's description in «Расходы» (step
        DS-4.3): its kinds of call are its own, so the kind says which step paid.
        """

        if not kinds:
            return []
        marks = ", ".join("?" for _ in kinds)
        query = f"""
            SELECT kind, provider, model, currency, status,
                   COUNT(*) AS calls,
                   SUM(COALESCE(cost_micros, 0)) AS cost_micros,
                   SUM(cost_micros IS NULL AND status IN ('ok', 'empty')) AS unpriced,
                   SUM(COALESCE(input_tokens, 0)) AS input_tokens,
                   SUM(COALESCE(input_cached_tokens, 0)) AS input_cached_tokens,
                   SUM(COALESCE(output_tokens, 0)) AS output_tokens,
                   SUM(units) AS units
            FROM generation_usage
            WHERE created_at >= ? AND created_at < ? AND kind IN ({marks})
        """
        params: list[object] = [from_at, to_at, *kinds]
        if actor is not None:
            query += " AND actor = ?"
            params.append(actor)
        if account_id is not None:
            query += " AND account_id = ?"
            params.append(account_id)
        query += " GROUP BY kind, provider, model, currency, status"
        return self.conn.execute(query, params).fetchall()

    def usage_by_actor(
        self, from_at: str, to_at: str, account_id: str | None = None
    ) -> list[sqlite3.Row]:
        """Who pressed the buttons in a range, and what their calls cost.

        With `account_id` it answers for one owner's material: the same list the
        administrator reads for the whole service, narrowed to whose day it was.
        """

        query = """
            SELECT actor, currency, COUNT(*) AS calls,
                   SUM(COALESCE(cost_micros, 0)) AS cost_micros
            FROM generation_usage
            WHERE created_at >= ? AND created_at < ?
        """
        params: list[object] = [from_at, to_at]
        if account_id is not None:
            query += " AND account_id = ?"
            params.append(account_id)
        query += " GROUP BY actor, currency ORDER BY actor"
        return self.conn.execute(query, params).fetchall()

    def usage_unpriced(
        self, from_at: str, to_at: str, actor: str | None = None, account_id: str | None = None
    ) -> list[sqlite3.Row]:
        """Successful calls in a UTC range that have no cost, whatever they counted.

        The rows the tab marks "no rate"; the report works out from the price
        list why each one could not be priced, so the badge can say what to add.
        """

        query = """
            SELECT created_at, category, provider, model,
                   input_tokens, input_cached_tokens, output_tokens, units
            FROM generation_usage
            WHERE created_at >= ? AND created_at < ?
              AND cost_micros IS NULL AND status IN ('ok', 'empty')
        """
        params: list[object] = [from_at, to_at]
        if actor is not None:
            query += " AND actor = ?"
            params.append(actor)
        if account_id is not None:
            query += " AND account_id = ?"
            params.append(account_id)
        query += " ORDER BY created_at"
        return self.conn.execute(query, params).fetchall()

    def usage_models(self) -> list[tuple[str, str]]:
        """Every (provider, model) the ledger has ever billed, for the rate form's list."""

        rows = self.conn.execute(
            "SELECT DISTINCT provider, model FROM generation_usage WHERE model <> '' ORDER BY provider, model"
        ).fetchall()
        return [(str(row["provider"]), str(row["model"])) for row in rows]

    def usage_totals(
        self,
        from_day: str,
        to_day: str,
        actor: str | None = None,
        account_id: str | None = None,
    ) -> list[sqlite3.Row]:
        """Spend per currency over a range of local days.

        By local day, not by moment: a month of spend is the month the desk
        lived through, and `local_day` is stamped at insert time with the same
        conversion. That is also what a monthly budget is measured against
        (`app/budget.py`).
        """

        query = """
            SELECT currency, COUNT(*) AS calls, SUM(COALESCE(cost_micros, 0)) AS cost_micros
            FROM generation_usage
            WHERE local_day BETWEEN ? AND ?
        """
        params: list[object] = [from_day, to_day]
        if actor is not None:
            query += " AND actor = ?"
            params.append(actor)
        if account_id is not None:
            query += " AND account_id = ?"
            params.append(account_id)
        query += " GROUP BY currency"
        return self.conn.execute(query, params).fetchall()

    def usage_unpriced_count(
        self, from_day: str, to_day: str, account_id: str | None = None
    ) -> int:
        """Successful calls in a range of local days that carry no price.

        By local day, like `usage_totals`, because the budget that reads it is
        monthly: a month whose provider has no rate row would otherwise look
        free, and the console has to be able to say why.
        """

        query = """
            SELECT COUNT(*) AS unpriced
            FROM generation_usage
            WHERE local_day BETWEEN ? AND ?
              AND cost_micros IS NULL AND status IN ('ok', 'empty')
        """
        params: list[object] = [from_day, to_day]
        if account_id is not None:
            query += " AND account_id = ?"
            params.append(account_id)
        row = self.conn.execute(query, params).fetchone()
        return int(row["unpriced"]) if row is not None else 0

    def _ensure_column(self, table: str, column: str, column_ddl: str) -> None:
        rows = self.conn.execute(f"PRAGMA table_info({table})").fetchall()
        existing = {row["name"] for row in rows}
        if column in existing:
            return
        self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_ddl}")
