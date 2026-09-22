"""The rows of `post_drafts`: saved, moved between states, looked up by day.

Moved out of `AINewsService` as written. Everything here is one table and its
publication row, no network, no model: the persistence the draft desk, the
site publisher and the scheduler tick all share, which is why it is neither
of them. `set_state` is the one place a draft changes state, and it carries
the two side effects every state change has: a manual publish moment is
disarmed when the material leaves `approved`, and the surface publications
are taken off the calendar when it leaves the publishable states.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from app.config import Settings
from app.db import Database
from app.material import ENTITY_POST
from app.models import Draft, DraftState
from app.state_machine import can_transition, is_final_state, normalize_state
from app.surface_service import SurfaceService
from app.time_utils import utc_now_naive


class DraftStore:
    """Persistence of a draft: its row, its state, the day it belongs to."""

    def __init__(self, settings: Settings, db: Database, surfaces: SurfaceService) -> None:
        self.settings = settings
        self.db = db
        self.surfaces = surfaces

    def save(self, draft: Draft) -> None:
        self.db.conn.execute(
            """
            INSERT INTO post_drafts(
              draft_id, state, body_ru, body_en, image_url, source_links_json, created_at,
              moderation_deadline_at, regenerate_attempts, skip_reason, metadata_json, scheduled_post_date,
              scheduled_publish_at, parent_draft_id, owner_account_id
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                draft.draft_id,
                draft.state,
                draft.body_ru,
                draft.body_en,
                draft.image_url,
                json.dumps(draft.source_links, ensure_ascii=False),
                draft.created_at.isoformat(),
                draft.moderation_deadline_at.isoformat(),
                draft.regenerate_attempts,
                draft.skip_reason,
                json.dumps(draft.metadata, ensure_ascii=False),
                draft.scheduled_post_date,
                draft.scheduled_publish_at.isoformat() if draft.scheduled_publish_at else None,
                draft.parent_draft_id,
                draft.owner_account_id,
            ),
        )
        self.db.conn.commit()

    def set_state(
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
        if state != "approved":
            # A manual publish moment belongs to the approved material it was armed for.
            # Rejecting, reopening or superseding that material disarms it, so a later
            # tick can never publish a version the moderator has taken back.
            fields.append("scheduled_publish_at = NULL")
        if update_skip_reason or skip_reason is not None or is_final_state(state):
            fields.append("skip_reason = ?")
            params.append(skip_reason)
        if refresh_deadline:
            fields.append("moderation_deadline_at = ?")
            params.append(
                (
                    utc_now_naive() + timedelta(minutes=self.settings.moderation_sla_minutes)
                ).isoformat()
            )
        params.append(draft_id)
        # Leaving the publishable states takes the material's scheduled surface
        # publications off the calendar too; see `SurfaceService.disarm_if_unpublishable`.
        disarm_surfaces = state not in ("approved", "published")
        self.db.conn.execute(
            f"UPDATE post_drafts SET {', '.join(fields)} WHERE draft_id = ?",
            tuple(params),
        )
        self.db.conn.commit()
        if disarm_surfaces:
            self.surfaces.disarm_if_unpublishable(ENTITY_POST, draft_id)

    def is_post_published_for_date(self, post_date: str) -> bool:
        row = self.db.conn.execute(
            "SELECT 1 FROM published_posts WHERE post_date = ? AND visibility = 'public' LIMIT 1",
            (post_date,),
        ).fetchone()
        return row is not None

    def state(self, draft_id: str) -> str:
        row = self.db.conn.execute(
            "SELECT state FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        return row["state"] if row else "unknown"

    def owner_of(self, draft_id: str) -> str | None:
        """Whose draft this is, or `None` for a row written before the owner model."""

        row = self.db.conn.execute(
            "SELECT owner_account_id FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        return str(row["owner_account_id"]) if row and row["owner_account_id"] else None

    def existing_daily(self, post_date: str, owner_account_id: str | None = None) -> str | None:
        """The current draft of `post_date` on `owner_account_id`'s desk.

        Two owners can both have a draft for the same day -- that is the point of
        the owner model -- so the day alone no longer identifies one. `None` for
        the owner means "whoever's", which is what a caller that has not been
        taught about owners yet still asks for.
        """

        where = "scheduled_post_date = ? AND state != 'superseded'"
        params: list[object] = [post_date]
        if owner_account_id is not None:
            where += " AND owner_account_id = ?"
            params.append(owner_account_id)
        row = self.db.conn.execute(
            f"""
            SELECT draft_id FROM post_drafts
            WHERE {where}
            ORDER BY created_at DESC
            LIMIT 1
            """,
            tuple(params),
        ).fetchone()
        return row["draft_id"] if row else None

    def approved_daily(self, post_date: str, owner_account_id: str | None = None) -> str | None:
        """The version of the day cleared for publication, whatever its position.

        `existing_daily` names the newest version, which is right for
        "is there a draft to moderate". It is wrong for "is there something to
        publish": a moderator may reopen and approve an older version while a
        newer one is still awaiting moderation, and the tick then waited on the
        newer one instead of publishing the approved one.

        Scoped by owner for the same reason `existing_daily` is: the day alone
        does not identify one draft once two desks share the calendar.
        """
        where = "scheduled_post_date = ? AND state = 'approved'"
        params: list[object] = [post_date]
        if owner_account_id is not None:
            where += " AND owner_account_id = ?"
            params.append(owner_account_id)
        row = self.db.conn.execute(
            f"""
            SELECT draft_id FROM post_drafts
            WHERE {where}
            ORDER BY created_at DESC
            LIMIT 1
            """,
            tuple(params),
        ).fetchone()
        return row["draft_id"] if row else None

    def cover_url(self, draft_id: str) -> str | None:
        """Cover of an existing draft, including the one kept by its publication."""
        row = self.db.conn.execute(
            """
            SELECT COALESCE(NULLIF(d.image_url, ''), NULLIF(p.image_url, '')) AS image_url
            FROM post_drafts d
            LEFT JOIN published_posts p ON p.draft_id = d.draft_id
            WHERE d.draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None or not row["image_url"]:
            return None
        return str(row["image_url"])

    def supersede(self, draft_id: str) -> str:
        """Mark a replaced draft as `superseded`; the moderator can still reopen it."""
        current = normalize_state(self.state(draft_id))
        if current == "superseded":
            return current
        if not can_transition(current, "superseded"):
            # Legacy or unknown row: the newer draft already wins by created_at, so keep the
            # old state instead of failing a generation that has produced a valid draft.
            return current
        self.set_state(draft_id, "superseded")
        return "superseded"

    def translation(self, draft_id: str) -> str | None:
        """English edition of an existing draft, including the published copy."""
        row = self.db.conn.execute(
            """
            SELECT COALESCE(NULLIF(d.body_en, ''), NULLIF(p.body_en, '')) AS body_en
            FROM post_drafts d
            LEFT JOIN published_posts p ON p.draft_id = d.draft_id
            WHERE d.draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None or not row["body_en"]:
            return None
        return str(row["body_en"])

    def scheduled_publish_at(self, draft_id: str) -> datetime | None:
        row = self.db.conn.execute(
            "SELECT scheduled_publish_at FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None or not row["scheduled_publish_at"]:
            return None
        return datetime.fromisoformat(str(row["scheduled_publish_at"]))

    def publication_post_date(self, row: object, fallback: date) -> str:
        """Calendar date a publication is filed under.

        A manual publish moment moves *when* the material goes public, not the day it
        reports on, so the draft's own `scheduled_post_date` still wins. `fallback` is
        used only by legacy rows that carry neither a planned date nor a publication.
        """
        planned = row["scheduled_post_date"]
        if planned:
            return str(planned)
        publication = self.db.conn.execute(
            "SELECT post_date FROM published_posts WHERE draft_id = ?",
            (row["draft_id"],),
        ).fetchone()
        if publication is not None and publication["post_date"]:
            return str(publication["post_date"])
        return fallback.isoformat()
