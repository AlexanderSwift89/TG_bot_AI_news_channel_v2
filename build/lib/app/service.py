from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.dedup import select_items_with_ratio
from app.models import Draft, DraftState, RawNewsItem
from app.sources import SourceClient
from app.state_machine import ensure_transition, is_final_state


class AINewsService:
    def __init__(self, settings: Settings, db: Database, generator: ContentGenerator) -> None:
        self.settings = settings
        self.db = db
        self.generator = generator
        self.sources = SourceClient()
        self.db.init_schema()

    def ingest_from_sources(self) -> Draft:
        rss_items = self.sources.fetch_rss(self.settings.rss_urls)
        gnews_items = self.sources.fetch_gnews(self.settings.gnews_api_key)
        return self.ingest_and_prepare(rss_items + gnews_items)

    def ingest_and_prepare(self, raw_items: list[RawNewsItem]) -> Draft:
        from app.ingestion import normalize_items

        for item in raw_items:
            self.db.insert_raw_news(item.source_name, item.title, item.url, item.language, item.published_at)

        normalized = normalize_items(raw_items)
        self.db.insert_normalized_news(normalized)
        selected, fallback_reason = select_items_with_ratio(
            normalized,
            items_per_post=self.settings.items_per_post,
            ru_ratio=self.settings.ru_ratio,
            en_ratio=self.settings.en_ratio,
        )

        body, source_links = self.generator.generate_post(selected)
        image_url = self.generator.generate_image(body) if self.settings.image_required else None

        draft = Draft(
            draft_id=str(uuid.uuid4()),
            state="draft_created",
            body_ru=body,
            image_url=image_url,
            source_links=source_links,
            created_at=datetime.utcnow(),
            moderation_deadline_at=datetime.utcnow() + timedelta(minutes=self.settings.moderation_sla_minutes),
            metadata={"quota_fallback_reason": fallback_reason or ""},
        )
        draft.state = self.transition_state(draft.state, "awaiting_moderation")
        self._save_draft(draft)
        return draft

    def transition_state(self, current: DraftState, target: DraftState) -> DraftState:
        ensure_transition(current, target)
        return target

    def moderation_deadline_action(self, draft_id: str) -> str:
        row = self.db.conn.execute(
            "SELECT state, moderation_deadline_at FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        state = row["state"]
        deadline = datetime.fromisoformat(row["moderation_deadline_at"])
        if state == "awaiting_moderation" and datetime.utcnow() > deadline:
            next_state = self.transition_state("awaiting_moderation", "expired_sla")
            self._set_state(draft_id, next_state, skip_reason="moderation SLA expired")
            final_state = self.transition_state("expired_sla", "skipped")
            self._set_state(draft_id, final_state, skip_reason="moderation SLA expired")
            return final_state
        return state

    def due_moderation_reminders(self, now: datetime | None = None) -> list[tuple[str, int]]:
        now = now or datetime.utcnow()
        rows = self.db.conn.execute(
            """
            SELECT draft_id, moderation_deadline_at
            FROM post_drafts
            WHERE state = 'awaiting_moderation'
            """
        ).fetchall()
        due: list[tuple[str, int]] = []
        for row in rows:
            deadline = datetime.fromisoformat(row["moderation_deadline_at"])
            remaining_minutes = int((deadline - now).total_seconds() // 60)
            if remaining_minutes in set(self.settings.moderation_reminders_minutes):
                due.append((row["draft_id"], remaining_minutes))
        return due

    def moderate(self, draft_id: str, request_id: str, action: str, actor: str) -> str:
        existing = self.db.conn.execute(
            "SELECT action FROM moderation_events WHERE request_id = ?",
            (request_id,),
        ).fetchone()
        if existing is not None:
            row = self.db.conn.execute(
                "SELECT state FROM post_drafts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            if row is None:
                raise ValueError("draft not found")
            return row["state"]

        row = self.db.conn.execute(
            "SELECT state, regenerate_attempts, moderation_deadline_at FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        current = row["state"]
        deadline = datetime.fromisoformat(row["moderation_deadline_at"])
        if datetime.utcnow() > deadline and current == "awaiting_moderation":
            self.moderation_deadline_action(draft_id)
            return "skipped"

        if action == "approve":
            target = self.transition_state(current, "approved")
            self._set_state(draft_id, target)
        elif action == "reject":
            target = self.transition_state(current, "rejected")
            self._set_state(draft_id, target)
            self._set_state(draft_id, self.transition_state("rejected", "skipped"), skip_reason="rejected")
        elif action == "regenerate":
            attempts = int(row["regenerate_attempts"])
            if attempts >= self.settings.max_regenerate_attempts:
                raise ValueError("max regenerate attempts exceeded")
            target = self.transition_state(current, "superseded")
            self._set_state(draft_id, target)
            self.db.conn.execute(
                "UPDATE post_drafts SET regenerate_attempts = ? WHERE draft_id = ?",
                (attempts + 1, draft_id),
            )
            self.db.conn.commit()
            self._set_state(draft_id, self.transition_state("superseded", "awaiting_moderation"))
        else:
            raise ValueError("unsupported action")

        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, created_at)
            VALUES(?, ?, ?, ?, ?)
            """,
            (draft_id, request_id, action, actor, datetime.utcnow().isoformat()),
        )
        self.db.conn.commit()
        state_row = self.db.conn.execute("SELECT state FROM post_drafts WHERE draft_id = ?", (draft_id,)).fetchone()
        return state_row["state"] if state_row else "unknown"

    def publish_if_approved(self, draft_id: str, post_date: str) -> str:
        row = self.db.conn.execute("SELECT * FROM post_drafts WHERE draft_id = ?", (draft_id,)).fetchone()
        if row is None:
            raise ValueError("draft not found")
        if row["state"] != "approved":
            return row["state"]
        if self.settings.image_required and not row["image_url"]:
            self._set_state(draft_id, self.transition_state("approved", "skipped"), skip_reason="image missing")
            return "skipped"

        self.db.conn.execute(
            """
            INSERT INTO published_posts(draft_id, post_date, body_ru, image_url, source_links_json, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (
                draft_id,
                post_date,
                row["body_ru"],
                row["image_url"],
                row["source_links_json"],
                datetime.utcnow().isoformat(),
            ),
        )
        self.db.conn.commit()
        self._set_state(draft_id, self.transition_state("approved", "published"))
        return "published"

    def build_weekly_digest(self, week_key: str, post_dates: list[str]) -> str:
        placeholders = ",".join(["?"] * len(post_dates))
        rows = self.db.conn.execute(
            f"SELECT body_ru, source_links_json FROM published_posts WHERE post_date IN ({placeholders}) ORDER BY post_date",
            tuple(post_dates),
        ).fetchall()
        if not rows:
            return ""
        digest_lines = ["Недельный AI digest:"]
        links: list[str] = []
        for row in rows:
            digest_lines.append(row["body_ru"])
            links.extend(json.loads(row["source_links_json"]))
        body = "\n\n".join(digest_lines)
        self.db.conn.execute(
            """
            INSERT OR REPLACE INTO weekly_summaries(week_key, body_ru, source_links_json, created_at)
            VALUES(?, ?, ?, ?)
            """,
            (week_key, body, json.dumps(links, ensure_ascii=False), datetime.utcnow().isoformat()),
        )
        self.db.conn.commit()
        return body

    def _save_draft(self, draft: Draft) -> None:
        self.db.conn.execute(
            """
            INSERT INTO post_drafts(
              draft_id, state, body_ru, image_url, source_links_json, created_at,
              moderation_deadline_at, regenerate_attempts, skip_reason, metadata_json
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                draft.draft_id,
                draft.state,
                draft.body_ru,
                draft.image_url,
                json.dumps(draft.source_links, ensure_ascii=False),
                draft.created_at.isoformat(),
                draft.moderation_deadline_at.isoformat(),
                draft.regenerate_attempts,
                draft.skip_reason,
                json.dumps(draft.metadata, ensure_ascii=False),
            ),
        )
        self.db.conn.commit()

    def _set_state(self, draft_id: str, state: DraftState, skip_reason: str | None = None) -> None:
        if is_final_state(state) and skip_reason:
            self.db.conn.execute(
                "UPDATE post_drafts SET state = ?, skip_reason = ? WHERE draft_id = ?",
                (state, skip_reason, draft_id),
            )
        else:
            self.db.conn.execute(
                "UPDATE post_drafts SET state = ? WHERE draft_id = ?",
                (state, draft_id),
            )
        self.db.conn.commit()
