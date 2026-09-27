"""Publication to the site: publish, schedule a moment, unpublish, hide, restore.

Moved out of `AINewsService` as written. The website is the one surface
whose publication is `published_posts.visibility`; the other surfaces
(`app.surface_service`) read from it and never write it. Every action here
is idempotent by `request_id`, and every one that changes which posts a
week shows rebuilds that week's digest afterwards -- outside the lock, since
a rebuild is minutes of model calls (`tests/test_lock_contention.py`).

`publish_if_approved` is the pattern the rest of the service copied: the
assets a publication may still need (a cover, an English edition) are
prepared under the generator lock alone; the state change runs under
`db.lock` and re-reads the row rather than trusting anything read before.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from app.config import Settings
from app.covers import CoverStore
from app.db import Database, generating_for, synchronized
from app.digest_desk import DigestDesk
from app.draft_store import DraftStore
from app.material import event_for_request, record_moderation_event
from app.models import DraftState
from app.state_machine import actions_for_state, normalize_state, transition_state
from app.time_utils import format_local_datetime, parse_local_datetime, utc_now_naive
from app.usage_tracking import usage_scoped

# Upper bound for a manually scheduled publication. A moderator plans a release, not
# an archive entry a year out, and the ceiling keeps an obvious typo in the year field
# from parking a draft in the queue forever.
MAX_MANUAL_SCHEDULE_DAYS = 90



def _no_owner_context(owner_account_id: str | None, *, budget: bool = True):  # pragma: no cover - replaced by the facade
    """The context a desk uses when nobody wired one: no owner, no change.

    A default rather than a required argument so a test can build the desk
    alone; the facade always passes its own.
    """

    del owner_account_id, budget
    return nullcontext()


# Publishing to the showcase is a decision, not a generation: the five actions
# below carry `budget=False` so a spent month cannot strand an already approved
# post outside the site. What they may pay for -- a missing cover or a missing
# English edition, repaired once on the way in -- is bounded by the material
# itself, and the ceiling's own overspend allowance is a whole run
# (`app/budget.py`).
class SitePublisher:
    """What "publish" means on this service's own website."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        covers: CoverStore,
        digests: DigestDesk,
        draft_store: DraftStore,
        *,
        ensure_translation: Callable[[str], str],
        generation_lock: threading.RLock,
        site_owner: Callable[[], str | None] = lambda: None,
        owner_generation: Callable[[str | None], AbstractContextManager[None]] = _no_owner_context,
        refresh_digest: Callable[[str], None] | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.covers = covers
        self.digests = digests
        self.draft_store = draft_store
        # Enters the owner of the material. Everything published here is the
        # administrator's, so this is always their context -- but a cover or a
        # translation bought during a publication is still a paid call, and it
        # belongs on their account like any other.
        self.owner_generation = owner_generation
        # The week's digest, rebuilt after the set of public posts changes. Lent
        # by the facade because a rebuild may be refused by the owner's budget,
        # and a refused rebuild must not fail the publication it followed.
        self.refresh_digest = refresh_digest or self.digests.refresh_for_date

        # Whose material the site shows. A callable, resolved per call: the
        # account does not exist yet when this is constructed. The site is the
        # administrator's showcase (`openspec/specs/product-decisions.md`,
        # decision 7), so everything here refuses material of another owner --
        # the route gate refuses the wrong person, this refuses the wrong
        # material, and neither is the other's backstop.
        self.site_owner = site_owner
        # Produces a missing English edition before publication; lent by the
        # draft desk, which owns translation.
        self.ensure_translation = ensure_translation
        self.generation_lock = generation_lock

    def _owner_of_material(self, _key: str | None = None) -> str | None:
        """The site's owner. Everything published here is theirs by definition."""

        return self.site_owner()

    def _ensure_site_material(self, draft_id: str) -> None:
        """Refuse a draft the showcase does not belong to.

        A draft with no owner recorded is the administrator's until the next
        start adopts it, which is how every row that predates the owner model
        reads.
        """

        owner = self.draft_store.owner_of(draft_id) or self.site_owner()
        if owner != self.site_owner():
            raise ValueError(
                "site publication is available for the administrator's material only"
            )

    def _resolve_local_now(self, now: datetime | None) -> datetime:
        if now is None:
            return datetime.now(tz=ZoneInfo(self.settings.timezone))
        if now.tzinfo is None:
            return now.replace(tzinfo=ZoneInfo(self.settings.timezone))
        return now.astimezone(ZoneInfo(self.settings.timezone))

    def scheduled_publication_result(self, draft_id: str) -> dict[str, str]:
        """Schedule fields shared by every schedule-related response."""
        row = self.db.conn.execute(
            """
            SELECT draft_id, state, scheduled_post_date, scheduled_publish_at
            FROM post_drafts
            WHERE draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        scheduled_at = (
            datetime.fromisoformat(str(row["scheduled_publish_at"]))
            if row["scheduled_publish_at"]
            else None
        )
        return {
            "draft_id": draft_id,
            "state": row["state"],
            "scheduled_publish_at": scheduled_at.isoformat() if scheduled_at else "",
            "scheduled_publish_at_local": format_local_datetime(
                scheduled_at, self.settings.timezone
            ),
            "post_date": self.draft_store.publication_post_date(
                row, self._resolve_local_now(None).date()
            ),
            "timezone": self.settings.timezone,
        }

    @synchronized
    def schedule_publication(
        self,
        draft_id: str,
        publish_at: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, str]:
        """Arm a moderator-chosen publication moment for an approved draft.

        `publish_at` is the local wall-clock value typed in the console; it is stored as
        naive UTC so a tick can compare it without knowing the console's timezone. The
        moment must be in the future: a past value would publish on the very next tick,
        which is what the Publish button already does explicitly.

        `now` is naive UTC and exists for the same reason as on `run_scheduler_tick()`:
        a simulated clock. Callers from the API leave it unset.
        """
        self._ensure_site_material(draft_id)
        row = self.db.conn.execute(
            "SELECT draft_id, state, scheduled_post_date FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        current = normalize_state(row["state"])
        if "schedule" not in actions_for_state(current):
            raise ValueError(f"action 'schedule' is unavailable for status '{current}'")
        try:
            moment = parse_local_datetime(publish_at, self.settings.timezone)
        except OverflowError as exc:
            # A year the zone cannot shift into UTC (`0001-01-01T00:00`) is an
            # `OverflowError`, not a `ValueError`, and reached the client as a
            # 500; the surface route already refuses it this way.
            raise ValueError("publish time must be a local moment in YYYY-MM-DDTHH:MM format") from exc
        now = now or utc_now_naive()
        if moment <= now:
            raise ValueError("publish time must be in the future")
        if moment > now + timedelta(days=MAX_MANUAL_SCHEDULE_DAYS):
            raise ValueError(
                f"publish time must be within {MAX_MANUAL_SCHEDULE_DAYS} days from now"
            )
        self.db.conn.execute(
            "UPDATE post_drafts SET scheduled_publish_at = ? WHERE draft_id = ?",
            (moment.isoformat(), draft_id),
        )
        record_moderation_event(self.db, draft_id, request_id, "schedule", actor, comment_text)
        self.db.conn.commit()
        return self.scheduled_publication_result(draft_id)

    @synchronized
    def cancel_scheduled_publication(
        self,
        draft_id: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str]:
        """Disarm the manual publication moment; the draft stays approved."""
        row = self.db.conn.execute(
            "SELECT draft_id, scheduled_publish_at FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        if not row["scheduled_publish_at"]:
            raise ValueError("publication has no scheduled publish time")
        self.db.conn.execute(
            "UPDATE post_drafts SET scheduled_publish_at = NULL WHERE draft_id = ?",
            (draft_id,),
        )
        record_moderation_event(self.db, draft_id, request_id, "unschedule", actor, comment_text)
        self.db.conn.commit()
        return self.scheduled_publication_result(draft_id)

    @synchronized
    def due_scheduled_publications(self, now: datetime | None = None) -> list[str]:
        """Approved drafts whose manual publication moment has arrived."""
        moment = now or utc_now_naive()
        rows = self.db.conn.execute(
            """
            SELECT draft_id FROM post_drafts
            WHERE state = 'approved'
              AND scheduled_publish_at IS NOT NULL
              AND scheduled_publish_at <= ?
            ORDER BY scheduled_publish_at ASC, created_at ASC
            """,
            (moment.isoformat(),),
        ).fetchall()
        return [str(row["draft_id"]) for row in rows]

    @generating_for(budget=False)
    @usage_scoped("publish")
    def publish_due_scheduled(self, now: datetime | None = None) -> list[dict[str, str]]:
        """Publish every draft whose manual moment has arrived, earliest plan first.

        A failure of one publication must not stop the others, so the provider reason is
        reported per draft and the schedule is kept armed: the next tick retries it.
        """
        moment = now or utc_now_naive()
        published: list[dict[str, str]] = []
        for draft_id in self.due_scheduled_publications(moment):
            row = self.db.conn.execute(
                "SELECT draft_id, scheduled_post_date FROM post_drafts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            if row is None:
                continue
            local_moment = moment.replace(tzinfo=UTC).astimezone(ZoneInfo(self.settings.timezone))
            post_date = self.draft_store.publication_post_date(row, local_moment.date())
            try:
                state = self.publish_if_approved(draft_id, post_date)
            except Exception as exc:  # a provider failure must not abort the whole tick
                published.append(
                    {
                        "draft_id": draft_id,
                        "post_date": post_date,
                        "state": "failed",
                        "error": str(exc),
                    }
                )
                continue
            published.append({"draft_id": draft_id, "post_date": post_date, "state": state})
        return published

    @generating_for(budget=False)
    @usage_scoped("publish")
    def publish_if_approved(
        self, draft_id: str, post_date: str, *, actor: str | None = None
    ) -> str:
        """Publish an approved draft, generating what it is still missing.

        Deliberately not `@synchronized`: the two things a publication may still
        have to produce -- a cover and an English edition -- are network calls
        whose budget is minutes, and holding `db.lock` across them stops every
        other request that touches SQLite. They are prepared here, outside the
        lock; only the state change below runs inside it.

        Preparing outside the lock means the draft could change underneath us,
        so `_publish_if_approved_locked` re-reads the row and re-checks the state
        rather than trusting anything read here.
        """

        self._ensure_site_material(draft_id)
        self._prepare_publication_assets(draft_id)
        state = self._publish_if_approved_locked(draft_id, post_date)
        if state == "published":
            # The week's digest, if it exists, is rebuilt from the new set of
            # public posts: model calls, so outside the lock like the assets.
            self.refresh_digest(post_date)
        return state

    def _prepare_publication_assets(self, draft_id: str) -> None:
        """Fill in a missing cover and translation before the lock is taken.

        Silent about failures on purpose: the locked path re-checks both and
        raises the message a caller expects. Reporting here as well would turn a
        best-effort preparation into a second, differently worded failure mode.
        """

        row = self.db.conn.execute(
            "SELECT state, image_url, body_en FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None or normalize_state(row["state"]) != "approved":
            return
        if self.settings.image_required and not row["image_url"]:
            try:
                self.covers.apply_draft_cover(force=False, draft_id=draft_id)
            except ValueError:
                return
        if self.settings.translation_required and not row["body_en"]:
            try:
                self.ensure_translation(draft_id)
            except ValueError:
                return

    @synchronized
    def _publish_if_approved_locked(self, draft_id: str, post_date: str) -> str:
        row = self.db.conn.execute("SELECT * FROM post_drafts WHERE draft_id = ?", (draft_id,)).fetchone()
        if row is None:
            raise ValueError("draft not found")
        state = normalize_state(row["state"])
        if state != "approved":
            return state
        if self.settings.image_required and not row["image_url"]:
            self.covers.apply_draft_cover(force=False, draft_id=draft_id)
            row = self.db.conn.execute(
                "SELECT * FROM post_drafts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            if row is None or not row["image_url"]:
                raise ValueError("image missing: cannot publish draft without cover image")
        if self.settings.translation_required and not row["body_en"]:
            # Drafts created before the bilingual feature reach publication without a
            # translation; recover it from the stored Russian body instead of failing.
            self.ensure_translation(draft_id)
            row = self.db.conn.execute(
                "SELECT * FROM post_drafts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            if row is None or not row["body_en"]:
                raise ValueError("translation missing: cannot publish draft without English text")

        existing = self.db.conn.execute(
            "SELECT id FROM published_posts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        replaced = self.db.conn.execute(
            """
            SELECT draft_id
            FROM published_posts
            WHERE post_date = ? AND visibility = 'public' AND draft_id != ?
            """,
            (post_date, draft_id),
        ).fetchall()
        self.db.conn.execute(
            """
            UPDATE published_posts
            SET visibility = 'unpublished'
            WHERE post_date = ? AND visibility = 'public' AND draft_id != ?
            """,
            (post_date, draft_id),
        )
        for previous in replaced:
            self.db.conn.execute(
                "UPDATE post_drafts SET state = 'superseded' WHERE draft_id = ? AND state = 'published'",
                (previous["draft_id"],),
            )
        if existing is not None:
            self.db.conn.execute(
                """
                UPDATE published_posts
                SET post_date = ?, body_ru = ?, body_en = ?, image_url = ?,
                    source_links_json = ?, created_at = ?, visibility = 'public'
                WHERE draft_id = ?
                """,
                (
                    post_date,
                    row["body_ru"],
                    row["body_en"],
                    row["image_url"],
                    row["source_links_json"],
                    utc_now_naive().isoformat(),
                    draft_id,
                ),
            )
        else:
            self.db.conn.execute(
                """
                INSERT INTO published_posts(
                  draft_id, post_date, body_ru, body_en, image_url, source_links_json,
                  created_at, visibility
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, 'public')
                """,
                (
                    draft_id,
                    post_date,
                    row["body_ru"],
                    row["body_en"],
                    row["image_url"],
                    row["source_links_json"],
                    utc_now_naive().isoformat(),
                ),
            )
        self.db.conn.execute(
            "UPDATE post_drafts SET state = 'published', scheduled_publish_at = NULL WHERE draft_id = ?",
            (draft_id,),
        )
        self.db.conn.commit()
        return "published"

    @generating_for(budget=False)
    @usage_scoped("publication_state")
    def unpublish(self, draft_id: str, request_id: str, actor: str) -> str:
        self._ensure_site_material(draft_id)
        result, post_date = self._unpublish_locked(draft_id, request_id, actor)
        if post_date is not None:
            self.refresh_digest(post_date)
        return result

    @synchronized
    def _unpublish_locked(self, draft_id: str, request_id: str, actor: str) -> tuple[str, str | None]:
        """The state change alone; returns the post's date when the week's digest must follow."""

        existing = event_for_request(self.db, request_id)
        if existing is not None:
            row = self.db.conn.execute(
                "SELECT state FROM post_drafts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            if row is None:
                raise ValueError("draft not found")
            return row["state"], None

        row = self.db.conn.execute(
            """
            SELECT d.state, p.post_date, p.visibility
            FROM post_drafts d
            LEFT JOIN published_posts p ON p.draft_id = d.draft_id
            WHERE d.draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        state = normalize_state(row["state"])
        if row["visibility"] != "public":
            raise ValueError(f"publication is already in visibility '{row['visibility']}'")

        self.db.conn.execute(
            "UPDATE published_posts SET visibility = 'unpublished' WHERE draft_id = ?",
            (draft_id,),
        )
        next_state: DraftState = "awaiting_moderation"
        if state != next_state:
            transition_state(state, next_state)
        self.draft_store.set_state(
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
            (draft_id, request_id, "unpublish", actor, None, utc_now_naive().isoformat()),
        )
        self.db.conn.commit()
        return next_state, row["post_date"]

    @generating_for(budget=False)
    @usage_scoped("publication_state")
    def hide(self, draft_id: str, request_id: str, actor: str) -> str:
        self._ensure_site_material(draft_id)
        result, post_date = self._hide_locked(draft_id, request_id, actor)
        if post_date is not None:
            self.refresh_digest(post_date)
        return result

    @synchronized
    def _hide_locked(self, draft_id: str, request_id: str, actor: str) -> tuple[str, str | None]:
        """The state change alone; returns the post's date when the week's digest must follow."""

        existing = event_for_request(self.db, request_id)
        if existing is not None:
            row = self.db.conn.execute(
                "SELECT visibility FROM published_posts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            if row is None:
                raise ValueError("publication not found")
            return row["visibility"], None
        row = self.db.conn.execute(
            "SELECT post_date, visibility FROM published_posts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("publication not found")
        if row["visibility"] == "hidden":
            raise ValueError("publication is already in visibility 'hidden'")
        self.db.conn.execute(
            "UPDATE published_posts SET visibility = 'hidden' WHERE draft_id = ?",
            (draft_id,),
        )
        record_moderation_event(self.db, draft_id, request_id, "hide", actor)
        self.db.conn.commit()
        return "hidden", row["post_date"]

    @generating_for(budget=False)
    @usage_scoped("publication_state")
    def restore(self, draft_id: str, request_id: str, actor: str) -> str:
        self._ensure_site_material(draft_id)
        result, post_date = self._restore_locked(draft_id, request_id, actor)
        if post_date is not None:
            self.refresh_digest(post_date)
        return result

    @synchronized
    def _restore_locked(self, draft_id: str, request_id: str, actor: str) -> tuple[str, str | None]:
        """The state change alone; returns the post's date when the week's digest must follow."""

        existing = event_for_request(self.db, request_id)
        if existing is not None:
            row = self.db.conn.execute(
                "SELECT visibility FROM published_posts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            if row is None:
                raise ValueError("publication not found")
            return row["visibility"], None
        row = self.db.conn.execute(
            "SELECT post_date, visibility FROM published_posts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("publication not found")
        if row["visibility"] != "hidden":
            raise ValueError(f"publication is already in visibility '{row['visibility']}'")
        replaced = self.db.conn.execute(
            """
            SELECT draft_id FROM published_posts
            WHERE post_date = ? AND visibility = 'public' AND draft_id != ?
            """,
            (row["post_date"], draft_id),
        ).fetchall()
        self.db.conn.execute(
            """
            UPDATE published_posts SET visibility = 'unpublished'
            WHERE post_date = ? AND visibility = 'public' AND draft_id != ?
            """,
            (row["post_date"], draft_id),
        )
        for previous in replaced:
            self.db.conn.execute(
                "UPDATE post_drafts SET state = 'superseded' WHERE draft_id = ? AND state = 'published'",
                (previous["draft_id"],),
            )
        self.db.conn.execute(
            "UPDATE published_posts SET visibility = 'public' WHERE draft_id = ?",
            (draft_id,),
        )
        self.db.conn.execute(
            "UPDATE post_drafts SET state = 'published' WHERE draft_id = ?",
            (draft_id,),
        )
        record_moderation_event(self.db, draft_id, request_id, "restore", actor)
        self.db.conn.commit()
        return "public", row["post_date"]
