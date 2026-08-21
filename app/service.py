from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timedelta
from functools import wraps
from typing import Any, Callable, TypeVar
from zoneinfo import ZoneInfo

from app.calendar_logic import (
    day_decision,
    digest_window_dates,
    parse_publish_time,
)
from app.config import Settings
from app.content_generation import ContentGenerator, topic_label
from app.db import Database
from app.dedup import select_items_with_ratio
from app.models import Draft, DraftState, RawNewsItem, SourceLink
from app.sources import SourceClient
from app.state_machine import ensure_transition, is_final_state

ServiceMethod = TypeVar("ServiceMethod", bound=Callable[..., Any])


def synchronized(method: ServiceMethod) -> ServiceMethod:
    @wraps(method)
    def wrapper(self: "AINewsService", *args: object, **kwargs: object) -> Any:
        with self.db.lock:
            return method(self, *args, **kwargs)

    return wrapper  # type: ignore[return-value]


def normalize_source_links(raw: object) -> list[SourceLink]:
    if not isinstance(raw, list):
        return []
    links: list[SourceLink] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            url = item.strip()
            links.append({"title": url, "url": url})
            continue
        if isinstance(item, dict):
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            title = str(item.get("title") or "").strip() or url
            links.append({"title": title, "url": url})
    return links


def source_link_urls(links: list[SourceLink] | list[str] | list[object]) -> list[str]:
    urls: list[str] = []
    for item in links:
        if isinstance(item, str) and item.strip():
            urls.append(item.strip())
        elif isinstance(item, dict):
            url = str(item.get("url") or "").strip()
            if url:
                urls.append(url)
    return urls


class AINewsService:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        generator: ContentGenerator,
    ) -> None:
        self.settings = settings
        self.db = db
        self.generator = generator
        self.sources = SourceClient(settings)
        self.db.init_schema()

    @synchronized
    def ingest_from_sources(self, scheduled_post_date: str | None = None) -> Draft:
        topic = self.resolve_topic_for_date(scheduled_post_date)
        gnews_query = self._build_gnews_query_for_topic(topic)
        rss_items = self.sources.fetch_rss(self.settings.rss_urls)
        source_warnings = list(self.sources.fetch_warnings)
        gnews_items = self.sources.fetch_gnews(
            self.settings.gnews_api_key,
            query=gnews_query,
        )
        source_warnings.extend(self.sources.fetch_warnings)
        return self.ingest_and_prepare(
            rss_items + gnews_items,
            scheduled_post_date=scheduled_post_date,
            topic=topic,
            source_warnings=source_warnings,
        )

    @synchronized
    def ingest_and_prepare(
        self,
        raw_items: list[RawNewsItem],
        scheduled_post_date: str | None = None,
        topic: str | None = None,
        source_warnings: list[str] | None = None,
        *,
        parent_draft_id: str | None = None,
        regenerate_attempts: int = 0,
        moderation_deadline_at: datetime | None = None,
        extra_metadata: dict[str, str] | None = None,
    ) -> Draft:
        from app.ingestion import normalize_items

        resolved_topic = topic or self.resolve_topic_for_date(scheduled_post_date)
        for item in raw_items:
            self.db.insert_raw_news(
                item.source_name,
                item.title,
                item.url,
                item.language,
                item.published_at,
            )

        normalized = normalize_items(raw_items)
        self.db.insert_normalized_news(normalized)
        self.generator.drain_prompt_logs()
        thematic_candidates, thematic_reason = self.generator.select_items_for_topic(
            normalized,
            topic=resolved_topic,
            limit=max(
                self.settings.items_per_post * 3,
                self.settings.topic_selection_min_items,
            ),
        )
        candidate_pool = thematic_candidates
        if len(thematic_candidates) < self.settings.topic_selection_min_items:
            candidate_pool = normalized
            thematic_reason = (
                f"topic fallback for '{resolved_topic}': "
                f"selected {len(thematic_candidates)} items, "
                f"minimum required {self.settings.topic_selection_min_items}"
            )
        selected, fallback_reason = select_items_with_ratio(
            candidate_pool,
            items_per_post=self.settings.items_per_post,
            ru_ratio=self.settings.ru_ratio,
            en_ratio=self.settings.en_ratio,
        )

        rss_count = sum(1 for item in raw_items if item.source_name != "gnews")
        gnews_count = sum(1 for item in raw_items if item.source_name == "gnews")
        body, source_links = self.generator.generate_post(selected, topic=resolved_topic)
        image_url = self.generator.generate_image(body, topic=resolved_topic)
        if self.settings.image_required and not image_url:
            raise ValueError("image generation failed: draft requires cover image")
        prompt_logs = self.generator.drain_prompt_logs()

        metadata = {
            "topic": resolved_topic,
            "topic_label": topic_label(resolved_topic),
            "topic_selection_reason": thematic_reason or "",
            "quota_fallback_reason": fallback_reason or "",
            "rss_count": str(rss_count),
            "gnews_count": str(gnews_count),
            "selected_count": str(len(source_links)),
            "source_warnings": " | ".join(source_warnings or [])[:1000],
            "prompt_logs_json": json.dumps(prompt_logs, ensure_ascii=False),
            "image_provider": self.generator._resolve_image_provider(),
        }
        if extra_metadata:
            metadata.update(extra_metadata)

        created_at = datetime.utcnow()
        deadline = moderation_deadline_at or (
            created_at + timedelta(minutes=self.settings.moderation_sla_minutes)
        )
        draft = Draft(
            draft_id=str(uuid.uuid4()),
            state="draft_created",
            body_ru=body,
            image_url=image_url,
            source_links=source_links,
            created_at=created_at,
            moderation_deadline_at=deadline,
            regenerate_attempts=regenerate_attempts,
            metadata=metadata,
            scheduled_post_date=scheduled_post_date,
            parent_draft_id=parent_draft_id,
        )
        draft.state = self.transition_state(draft.state, "awaiting_moderation")
        self._save_draft(draft)
        return draft

    @synchronized
    def run_scheduler_tick(self, now: datetime | None = None) -> dict[str, str]:
        now_local = self._resolve_local_now(now)
        today = now_local.date()
        result = {"date": today.isoformat(), "action": "none"}

        self._apply_moderation_sla(now=datetime.utcnow())
        self._run_moderation_reminders(now=datetime.utcnow())

        publish_time = parse_publish_time(self.settings.publish_time)
        if now_local.time() < publish_time:
            result["action"] = "waiting_publish_time"
            return result

        decision = day_decision(today)
        if decision.should_skip_day:
            result["action"] = "skip_day"
            return result

        if decision.should_publish_daily:
            draft_id = self._ensure_daily_draft(today.isoformat())
            draft_state = self._draft_state(draft_id)
            if self.settings.scheduler_auto_publish_approved and draft_state == "approved":
                # Scheduler may auto-publish once; moderator can still unpublish/republish manually.
                if self._is_post_published_for_date(today.isoformat()):
                    result["action"] = "already_published"
                else:
                    state = self.publish_if_approved(draft_id, today.isoformat())
                    result["action"] = f"daily_{state}"
            else:
                result["action"] = f"daily_{draft_state}"
            result["draft_id"] = draft_id
            return result

        if decision.should_publish_digest:
            week_dates = digest_window_dates(today)
            digest_body = self.build_weekly_digest(
                week_key=today.isoformat(),
                post_dates=[d.isoformat() for d in week_dates],
            )
            result["action"] = "digest_built" if digest_body else "digest_no_posts"
            return result

        return result

    def transition_state(self, current: DraftState, target: DraftState) -> DraftState:
        ensure_transition(current, target)
        return target

    @synchronized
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
            return next_state
        return state

    @synchronized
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

    @synchronized
    def moderate(
        self,
        draft_id: str,
        request_id: str,
        action: str,
        actor: str,
        comment_text: str | None = None,
    ) -> str:
        result = self.moderate_with_result(
            draft_id=draft_id,
            request_id=request_id,
            action=action,
            actor=actor,
            comment_text=comment_text,
        )
        return result["state"]

    @synchronized
    def moderate_with_result(
        self,
        draft_id: str,
        request_id: str,
        action: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str | None]:
        existing = self.db.conn.execute(
            "SELECT draft_id, action FROM moderation_events WHERE request_id = ?",
            (request_id,),
        ).fetchone()
        if existing is not None:
            row = self.db.conn.execute(
                "SELECT state FROM post_drafts WHERE draft_id = ?",
                (existing["draft_id"],),
            ).fetchone()
            if row is None:
                raise ValueError("draft not found")
            return {"state": row["state"], "effective_draft_id": existing["draft_id"]}

        row = self.db.conn.execute(
            """
            SELECT state, regenerate_attempts, moderation_deadline_at, body_ru, image_url,
                   source_links_json, metadata_json, scheduled_post_date
            FROM post_drafts
            WHERE draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        current = row["state"]

        # Soft SLA: mark expired, but do not block moderator from continuing the cycle.
        if current == "awaiting_moderation":
            deadline = datetime.fromisoformat(row["moderation_deadline_at"])
            if datetime.utcnow() > deadline:
                current = self.moderation_deadline_action(draft_id)

        effective_draft_id = draft_id
        if action == "approve":
            if current == "expired_sla":
                current = self.transition_state(current, "awaiting_moderation")
                self._set_state(draft_id, current)
            target = self.transition_state(current, "approved")
            self._set_state(draft_id, target)
        elif action == "reject":
            if current == "expired_sla":
                current = self.transition_state(current, "awaiting_moderation")
                self._set_state(draft_id, current)
            target = self.transition_state(current, "rejected")
            self._set_state(draft_id, target, skip_reason="rejected")
        elif action == "reopen":
            target = self.transition_state(current, "awaiting_moderation")
            self._set_state(
                draft_id,
                target,
                skip_reason=None,
                refresh_deadline=True,
                update_skip_reason=True,
            )
        elif action == "regenerate":
            attempts = int(row["regenerate_attempts"])
            if (
                self.settings.max_regenerate_attempts > 0
                and attempts >= self.settings.max_regenerate_attempts
            ):
                raise ValueError("max regenerate attempts exceeded")
            target = self.transition_state(current, "superseded")
            self._set_state(draft_id, target)
            metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
            topic = str(metadata.get("topic") or self.resolve_topic_for_date(row["scheduled_post_date"]))
            new_draft = self._regenerate_from_sources(
                scheduled_post_date=row["scheduled_post_date"],
                topic=topic,
                parent_draft_id=draft_id,
                regenerate_attempts=attempts + 1,
            )
            effective_draft_id = new_draft.draft_id
            target = new_draft.state
        else:
            raise ValueError("unsupported action")

        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (draft_id, request_id, action, actor, comment_text, datetime.utcnow().isoformat()),
        )
        self.db.conn.commit()
        state_row = self.db.conn.execute(
            "SELECT state FROM post_drafts WHERE draft_id = ?",
            (effective_draft_id,),
        ).fetchone()
        state = state_row["state"] if state_row else "unknown"
        return {"state": state, "effective_draft_id": effective_draft_id}

    def _regenerate_from_sources(
        self,
        *,
        scheduled_post_date: str | None,
        topic: str,
        parent_draft_id: str,
        regenerate_attempts: int,
    ) -> Draft:
        gnews_query = self._build_gnews_query_for_topic(topic)
        rss_items = self.sources.fetch_rss(self.settings.rss_urls)
        source_warnings = list(self.sources.fetch_warnings)
        gnews_items = self.sources.fetch_gnews(
            self.settings.gnews_api_key,
            query=gnews_query,
        )
        source_warnings.extend(self.sources.fetch_warnings)
        return self.ingest_and_prepare(
            rss_items + gnews_items,
            scheduled_post_date=scheduled_post_date,
            topic=topic,
            source_warnings=source_warnings,
            parent_draft_id=parent_draft_id,
            regenerate_attempts=regenerate_attempts,
            moderation_deadline_at=datetime.utcnow()
            + timedelta(minutes=self.settings.moderation_sla_minutes),
            extra_metadata={"regenerated_from": parent_draft_id},
        )

    @synchronized
    def publish_if_approved(self, draft_id: str, post_date: str) -> str:
        row = self.db.conn.execute("SELECT * FROM post_drafts WHERE draft_id = ?", (draft_id,)).fetchone()
        if row is None:
            raise ValueError("draft not found")
        if row["state"] != "approved":
            return row["state"]
        if self.settings.image_required and not row["image_url"]:
            raise ValueError("image missing: cannot publish draft without cover image")

        existing = self.db.conn.execute(
            "SELECT id FROM published_posts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if existing is not None:
            self.db.conn.execute(
                """
                UPDATE published_posts
                SET post_date = ?, body_ru = ?, image_url = ?, source_links_json = ?, created_at = ?
                WHERE draft_id = ?
                """,
                (
                    post_date,
                    row["body_ru"],
                    row["image_url"],
                    row["source_links_json"],
                    datetime.utcnow().isoformat(),
                    draft_id,
                ),
            )
        else:
            self.db.conn.execute(
                """
                INSERT INTO published_posts(
                  draft_id, post_date, body_ru, image_url, source_links_json, created_at
                )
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

    @synchronized
    def unpublish(self, draft_id: str, request_id: str, actor: str) -> str:
        existing = self.db.conn.execute(
            "SELECT draft_id FROM moderation_events WHERE request_id = ?",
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
            "SELECT state FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        if row["state"] != "published":
            raise ValueError("draft is not published")

        self.db.conn.execute("DELETE FROM published_posts WHERE draft_id = ?", (draft_id,))
        next_state = self.transition_state("published", "awaiting_moderation")
        self._set_state(
            draft_id,
            next_state,
            skip_reason=None,
            refresh_deadline=True,
            update_skip_reason=True,
        )
        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (draft_id, request_id, "unpublish", actor, None, datetime.utcnow().isoformat()),
        )
        self.db.conn.commit()
        return next_state

    @synchronized
    def build_weekly_digest(self, week_key: str, post_dates: list[str]) -> str:
        placeholders = ",".join(["?"] * len(post_dates))
        rows = self.db.conn.execute(
            f"SELECT body_ru, source_links_json FROM published_posts WHERE post_date IN ({placeholders}) ORDER BY post_date",
            tuple(post_dates),
        ).fetchall()
        if not rows:
            return ""
        digest_lines = ["Недельный AI digest:"]
        links: list[SourceLink] = []
        for row in rows:
            digest_lines.append(row["body_ru"])
            links.extend(normalize_source_links(json.loads(row["source_links_json"])))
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
              moderation_deadline_at, regenerate_attempts, skip_reason, metadata_json, scheduled_post_date, parent_draft_id
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                draft.scheduled_post_date,
                draft.parent_draft_id,
            ),
        )
        self.db.conn.commit()

    def _set_state(
        self,
        draft_id: str,
        state: DraftState,
        skip_reason: str | None = None,
        *,
        refresh_deadline: bool = False,
        update_skip_reason: bool = False,
    ) -> None:
        fields = ["state = ?"]
        params: list[object] = [state]
        if update_skip_reason or skip_reason is not None or is_final_state(state):
            fields.append("skip_reason = ?")
            params.append(skip_reason)
        if refresh_deadline:
            fields.append("moderation_deadline_at = ?")
            params.append(
                (
                    datetime.utcnow() + timedelta(minutes=self.settings.moderation_sla_minutes)
                ).isoformat()
            )
        params.append(draft_id)
        self.db.conn.execute(
            f"UPDATE post_drafts SET {', '.join(fields)} WHERE draft_id = ?",
            tuple(params),
        )
        self.db.conn.commit()

    def _resolve_local_now(self, now: datetime | None) -> datetime:
        if now is None:
            return datetime.now(tz=ZoneInfo(self.settings.timezone))
        if now.tzinfo is None:
            return now.replace(tzinfo=ZoneInfo(self.settings.timezone))
        return now.astimezone(ZoneInfo(self.settings.timezone))

    def _is_post_published_for_date(self, post_date: str) -> bool:
        row = self.db.conn.execute(
            "SELECT 1 FROM published_posts WHERE post_date = ? LIMIT 1",
            (post_date,),
        ).fetchone()
        return row is not None

    def _draft_state(self, draft_id: str) -> str:
        row = self.db.conn.execute(
            "SELECT state FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        return row["state"] if row else "unknown"

    def _ensure_daily_draft(self, post_date: str) -> str:
        row = self.db.conn.execute(
            """
            SELECT draft_id FROM post_drafts
            WHERE scheduled_post_date = ?
              AND state != 'superseded'
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (post_date,),
        ).fetchone()
        if row:
            return row["draft_id"]
        draft = self.ingest_from_sources(scheduled_post_date=post_date)
        return draft.draft_id

    def _apply_moderation_sla(self, now: datetime) -> None:
        rows = self.db.conn.execute(
            """
            SELECT draft_id FROM post_drafts
            WHERE state = 'awaiting_moderation' AND moderation_deadline_at < ?
            """,
            (now.isoformat(),),
        ).fetchall()
        for row in rows:
            self.moderation_deadline_action(row["draft_id"])

    def _run_moderation_reminders(self, now: datetime) -> None:
        due = self.due_moderation_reminders(now=now)
        if not due:
            return
        reminders = "; ".join([f"{draft_id}:{minutes}m" for draft_id, minutes in due])
        print(f"[scheduler] moderation reminders due: {reminders}")

    def resolve_topic_for_date(self, scheduled_post_date: str | None = None) -> str:
        topics = self.settings.daily_topics
        if not topics:
            return "ai_news"
        if scheduled_post_date:
            target_date = date.fromisoformat(scheduled_post_date)
        else:
            target_date = datetime.now(tz=ZoneInfo(self.settings.timezone)).date()
        weekday_index = min(target_date.weekday(), len(topics) - 1)
        return topics[weekday_index]

    def _build_gnews_query_for_topic(self, topic: str) -> str:
        topic_keywords = self.settings.topic_keywords.get(topic, [])
        if topic_keywords:
            return " OR ".join(topic_keywords)
        return self.settings.gnews_query
