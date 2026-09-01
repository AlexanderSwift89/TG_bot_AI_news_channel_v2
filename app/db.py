from __future__ import annotations

import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Iterable

from app.models import NormalizedNewsItem
from app.time_utils import as_utc_naive, local_date_from_utc, utc_now_naive


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        self.lock = threading.RLock()
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA busy_timeout = 5000")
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

            CREATE TABLE IF NOT EXISTS runtime_settings (
              key TEXT PRIMARY KEY,
              value TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              updated_by TEXT
            );

            CREATE TABLE IF NOT EXISTS weekly_summaries (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              week_key TEXT NOT NULL UNIQUE,
              state TEXT NOT NULL DEFAULT 'published',
              body_ru TEXT NOT NULL,
              body_en TEXT,
              image_url TEXT,
              source_links_json TEXT NOT NULL,
              created_at TEXT NOT NULL,
              visibility TEXT NOT NULL DEFAULT 'public',
              metadata_json TEXT NOT NULL DEFAULT '{}'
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
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_published_posts_date_visibility "
            "ON published_posts(post_date, visibility)"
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
        self.conn.commit()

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

    def read_runtime_setting(self, key: str) -> str | None:
        row = self.conn.execute(
            "SELECT value FROM runtime_settings WHERE key = ?",
            (key,),
        ).fetchone()
        return str(row["value"]) if row is not None else None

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

    def _ensure_column(self, table: str, column: str, column_ddl: str) -> None:
        rows = self.conn.execute(f"PRAGMA table_info({table})").fetchall()
        existing = {row["name"] for row in rows}
        if column in existing:
            return
        self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_ddl}")
