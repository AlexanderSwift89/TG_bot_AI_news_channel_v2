"""The Sunday digest desk: built from the week's public posts, moderated, edited, republished.

Moved out of `AINewsService` as written (~1,000 lines): the largest of its
domains and the one with its own state -- a `weekly_summaries` row per week,
its cover, its English edition, its editorial protocol, its surface
versions. The draft desk mirrors its method names (`edit`, `review_again`,
`regenerate_translation`, `select_cover`, `moderate`); the two are the "one
protocol, two implementations" the review named.

Lock discipline is the service's: `@generating` for anything that reaches
the models, `db.lock` for reads and writes only, in that order.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from datetime import date
from typing import Any

from app.body_length import BODY_LENGTH_METADATA_KEY, from_metadata
from app.body_length import metadata_value as body_length_metadata
from app.calendar_logic import digest_window_dates, week_key_for_date
from app.config import Settings
from app.content_generation import (
    DIGEST_TITLE_FALLBACK,
    LLM_TEXT_PROVIDERS,
    WEEKLY_DIGEST_HEADER,
    WEEKLY_DIGEST_TOPIC,
    ContentGenerator,
)
from app.covers import IMAGE_GUIDANCE_METADATA_KEY, IMAGE_OWNER_DIGEST, IMAGE_PROMPT_METADATA_KEY, CoverStore
from app.db import Database, generating_for, synchronized
from app.dedup import unique_source_links
from app.discovery.policy import mention_check
from app.discovery.policy.post_level import PostLevel
from app.draft_desk import _edit_stages, _no_post_level
from app.job_progress import (
    STAGES_DIGEST_BUILD,
    STAGES_REGENERATE_IMAGE,
    STAGES_REGENERATE_TRANSLATION,
    STAGES_REVIEW,
    JobRegistry,
    job_tracked,
)
from app.material import (
    EDITORIAL_REVIEW_VERDICT_KEYS,
    ENTITY_DIGEST,
    MAX_MANUAL_BODY_CHARS,
    MAX_MANUAL_REVIEW_ROUNDS,
    TEXT_GUIDANCE_METADATA_KEY,
    apply_note_metadata,
    clean_moderator_note,
    digest_material_key,
    editorial_review_metadata,
    event_for_request,
    merge_prompt_logs,
    normalize_source_links,
    parse_metadata,
    resolve_source_links_json,
)
from app.models import DraftState, SourceLink
from app.state_machine import actions_for_publication, normalize_state, transition_state
from app.surface_service import SurfaceService
from app.time_utils import utc_now_naive
from app.usage_tracking import current_actor, usage_owned, usage_scoped


def _digest_owner_key(arguments: dict[str, Any]) -> str:
    """The digest a decorated call is about, spelled from its own arguments.

    `usage_owned` and `job_tracked` both file work under the material's key, and
    a digest's key is its owner's: two owners' digests of one week must share
    neither a line of the ledger nor a progress record.
    """

    desk = arguments["self"]
    return desk.digest_key(
        str(arguments.get("week_key") or ""), arguments.get("owner_account_id")
    )


def _no_owner_context(owner_account_id: str | None, *, budget: bool = True):  # pragma: no cover - replaced by the facade
    """The context a desk uses when nobody wired one: no owner, no change.

    A default rather than a required argument so a test can build the desk
    alone; the facade always passes its own.
    """

    del owner_account_id, budget
    return nullcontext()


class DigestDesk:
    """Everything the service does to a week's digest."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        generator: ContentGenerator,
        surfaces: SurfaceService,
        covers: CoverStore,
        *,
        generation_lock: threading.RLock,
        jobs: JobRegistry | None = None,
        default_owner: Callable[[], str | None] = lambda: None,
        owner_generation: Callable[[str | None], AbstractContextManager[None]] = _no_owner_context,
        post_level: Callable[[], PostLevel | None] = _no_post_level,
    ) -> None:
        self.settings = settings
        self.db = db
        self.generator = generator
        self.surfaces = surfaces
        self.covers = covers
        self.generation_lock = generation_lock
        self.jobs = jobs
        # Level P of the topic policy over the registers in force
        # (`AINewsService.post_level`): asked before «Одобрить» (I-D10).
        self.post_level = post_level
        # Enters the owner of the digest: their settings in the generator,
        # their account on the bill. Lent by the facade.
        self.owner_generation = owner_generation
        # Whose digest this desk builds when the caller names nobody: the
        # administrator, whose digest is the one the public site shows. A
        # callable, like the topic of a cover, because the account is resolved by
        # the facade and must not be read at construction time, when the
        # bootstrap has not created it yet.
        self.default_owner = default_owner

    def _owner_of_material(self, _key: str | None = None) -> str | None:
        """Whose digest this desk builds when the caller names nobody.

        The site's, which is the administrator's: `refresh_for_date` is a
        consequence of a site action. Everything else says whose digest it is
        (`@generating_for(owner_is=...)`), because a week does not imply an owner.
        """

        return self.default_owner()

    def digest_key(self, week_key: str, owner_account_id: str | None = None) -> str:
        """`digest_id` of `owner_account_id`'s digest of that week.

        Every reference to a digest outside `weekly_summaries` -- its cover, its
        events, its surface publications, its progress record -- is filed under
        this, and the row itself carries it.
        """

        return digest_material_key(week_key, owner_account_id, self.default_owner())

    def _is_site_owner(self, owner_account_id: str | None) -> bool:
        """Whether this owner is the one whose digest summarises the public site."""

        return not owner_account_id or owner_account_id == self.default_owner()

    def _ensure_site_digest(self, owner_account_id: str | None) -> None:
        """Refuse to put anybody else's digest on the showcase.

        The gate already refuses the wrong person; this refuses the wrong
        material, which is a different question -- an administrator naming a
        moderator's digest is the right role and the wrong row. Same refusal as
        a post's (`app/site_publisher.py`), so the console reads one code.
        """

        if not self._is_site_owner(owner_account_id):
            raise ValueError(
                "site publication is available for the administrator's material only"
            )

    def _source_rows(self, owner_account_id: str | None, dates: list[str]) -> list[Any]:
        """The material a digest of those dates is built from, for that owner.

        The administrator's digest summarises the public site -- the showcase is
        theirs, and the week a reader sees is what it describes. A moderator has
        no site, so theirs summarises what they approved: the newest approved
        version of each day, because a day can carry a chain of regenerations and
        only one of them is the post that went out.
        """

        placeholders = ",".join(["?"] * len(dates))
        if self._is_site_owner(owner_account_id):
            return self.db.conn.execute(
                f"""
                SELECT post_date AS source_date, draft_id, body_ru, source_links_json, image_url
                FROM published_posts
                WHERE post_date IN ({placeholders}) AND visibility = 'public'
                ORDER BY post_date, id
                """,
                tuple(dates),
            ).fetchall()
        return self.db.conn.execute(
            f"""
            SELECT scheduled_post_date AS source_date, draft_id, body_ru, source_links_json, image_url
            FROM post_drafts d
            WHERE owner_account_id = ?
              AND scheduled_post_date IN ({placeholders})
              AND state = 'approved'
              AND d.rowid = (
                SELECT x.rowid FROM post_drafts x
                WHERE x.owner_account_id = d.owner_account_id
                  AND x.scheduled_post_date = d.scheduled_post_date
                  AND x.state = 'approved'
                ORDER BY x.created_at DESC, x.rowid DESC
                LIMIT 1
              )
            ORDER BY scheduled_post_date, d.rowid
            """,
            (owner_account_id, *dates),
        ).fetchall()

    def source_dates(self, week_key: str, owner_account_id: str | None = None) -> list[str]:
        """The days this owner's digest of that week is built from.

        What the console lists under a week, and what tells a rebuild whether
        there is anything to rebuild from.
        """

        window = [item.isoformat() for item in digest_window_dates(self._validate_digest_week_key(week_key))]
        return [str(row["source_date"]) for row in self._source_rows(owner_account_id, window)]

    @generating_for(owner_is="owner_account_id")
    @usage_scoped("digest")
    @usage_owned(IMAGE_OWNER_DIGEST, _digest_owner_key)
    def build_weekly_digest(
        self,
        week_key: str,
        post_dates: list[str],
        *,
        force_image: bool = False,
        require_image: bool | None = None,
        owner_account_id: str | None = None,
    ) -> str:
        """Rebuild this owner's Sunday digest from the material of `post_dates`.

        The cover is generated only when the digest has none yet or when
        `force_image=True`; a refresh triggered by another moderation action keeps
        the stored cover so it does not call the image provider on every publish.

        Three phases: the week's posts and the stored row are read under
        `db.lock`; the text, the translation and the cover are produced under
        the generator lock alone; the row is written under `db.lock` again.
        The posts could change between the phases -- a moderator hides one while
        the model writes -- and that action triggers its own rebuild, so the
        last one to finish describes the week as it then is.
        """
        digest_id = self.digest_key(week_key, owner_account_id)
        inputs = self._digest_inputs_locked(digest_id, owner_account_id, post_dates)
        if inputs is None:
            return ""
        rows, metadata, image_url = inputs

        links: list[SourceLink] = []
        bodies: list[str] = []
        for row in rows:
            bodies.append(row["body_ru"])
            links.extend(normalize_source_links(json.loads(row["source_links_json"])))
        links = unique_source_links(links)

        self.generator.drain_prompt_logs()
        # Links inherited from already translated posts keep their English
        # headline; only the ones still missing it cost a provider call.
        links = self.generator.translate_source_titles(links)
        # The digest keeps the length range of its first build: the week's
        # moderation actions rebuild it, and an owner who changed their range
        # mid-week must not see the digest jump to it (`post-body-length-range-v1`).
        with self.generator.body_length_scope(from_metadata(metadata)):
            body = self.generator.generate_weekly_digest(bodies, week_key=week_key)
            metadata[BODY_LENGTH_METADATA_KEY] = body_length_metadata(self.generator.body_length)
        metadata["content_provider"] = (
            self.generator.last_content_provider or self.generator.resolve_content_provider()
        )
        # A rebuild that reached the network must not leave the previous
        # rebuild's failure standing next to a body the model did write.
        if self.generator.last_content_error:
            metadata["content_generation_error"] = self.generator.last_content_error
        else:
            metadata.pop("content_generation_error", None)
        # A rebuild that skipped the review must not leave the previous
        # rebuild's verdict standing next to a body it never saw.
        for key in EDITORIAL_REVIEW_VERDICT_KEYS:
            metadata.pop(key, None)
        metadata.update(editorial_review_metadata(self.generator.last_editorial_review))
        with self.generator.body_length_scope(from_metadata(metadata)):
            body_en = self.generator.translate_to_en(
                body,
                kind="digest_translation",
                digest=True,
            )
        metadata["translation_provider"] = self.generator.last_translation_provider or ""
        if self.generator.last_translation_error:
            metadata["translation_error"] = self.generator.last_translation_error
        else:
            metadata.pop("translation_error", None)
        if self.settings.translation_required and not body_en:
            detail = self.generator.last_translation_error or "translation provider returned no text"
            raise ValueError(f"digest translation failed: {detail}")
        if force_image or not image_url:
            new_image = self.covers.persist(
                self.generator.generate_image(
                    body,
                    topic=WEEKLY_DIGEST_TOPIC,
                    guidance=metadata.get(IMAGE_GUIDANCE_METADATA_KEY),
                    prompt_override=metadata.get(IMAGE_PROMPT_METADATA_KEY),
                ),
                owner_kind=IMAGE_OWNER_DIGEST,
                owner_id=digest_id,
            )
            # Only a real attempt updates the recorded cover provider; a kept cover
            # keeps the provider that actually produced it.
            metadata["image_provider"] = (
                self.generator.last_image_provider or self.generator.resolve_image_provider()
            )
            if new_image:
                image_url = new_image
                metadata.pop("image_generation_error", None)
                metadata.pop("image_fallback", None)
                metadata.pop("image_inherited_from", None)
            else:
                detail = self.generator.last_image_error or "image provider returned no cover"
                metadata["image_generation_error"] = detail
                if not image_url:
                    # The text the model has just written must not be thrown
                    # away because the cover failed: a Sunday tick used to
                    # abort here, save nothing, and try the whole build again
                    # on the next pass -- paying for the digest text every
                    # time and never producing one while the image provider
                    # was down. The digest borrows the cover of the latest
                    # post of its week instead, the way a regenerated draft
                    # borrows its parent's, and says so in its metadata; the
                    # moderator can regenerate the cover from the console.
                    inherited = self._latest_post_cover(rows)
                    if inherited is not None:
                        image_url, source_draft = inherited
                        self.covers.link_inherited(
                            image_url, owner_kind=IMAGE_OWNER_DIGEST, owner_id=digest_id
                        )
                        metadata["image_fallback"] = "inherited_post_cover"
                        metadata["image_inherited_from"] = source_draft
                    else:
                        required = (
                            self.settings.image_required
                            if require_image is None
                            else require_image
                        )
                        if required:
                            raise ValueError(f"digest image generation failed: {detail}")
        metadata["prompt_logs_json"] = json.dumps(
            self.generator.drain_prompt_logs(),
            ensure_ascii=False,
        )
        metadata["post_count"] = str(len(rows))
        self._store_digest_locked(
            week_key, digest_id, owner_account_id, body, body_en, image_url, links, metadata
        )
        return body

    @synchronized
    def _digest_inputs_locked(
        self, digest_id: str, owner_account_id: str | None, post_dates: list[str]
    ) -> tuple[list[Any], dict[str, str], str | None] | None:
        """The week's material for this owner, and what their stored digest carries.

        `None` when the week has nothing to summarise: the stored digest, if any,
        is then taken back to moderation here, and there is nothing to build.
        """
        rows = self._source_rows(owner_account_id, post_dates)
        if not rows:
            self.db.conn.execute(
                """
                UPDATE weekly_summaries
                SET state = 'awaiting_moderation', visibility = 'unpublished', created_at = ?
                WHERE digest_id = ?
                """,
                (utc_now_naive().isoformat(), digest_id),
            )
            self.surfaces.disarm_if_unpublishable(ENTITY_DIGEST, digest_id)
            self.db.conn.commit()
            return None

        existing = self.db.conn.execute(
            """
            SELECT state, visibility, image_url, metadata_json
            FROM weekly_summaries
            WHERE digest_id = ?
            """,
            (digest_id,),
        ).fetchone()
        metadata = self._digest_metadata(existing["metadata_json"] if existing else None)
        image_url = str(existing["image_url"]) if existing and existing["image_url"] else None
        return rows, metadata, image_url

    @synchronized
    def _store_digest_locked(
        self,
        week_key: str,
        digest_id: str,
        owner_account_id: str | None,
        body: str,
        body_en: str,
        image_url: str | None,
        links: list[SourceLink],
        metadata: dict[str, str],
    ) -> None:
        self.db.conn.execute(
            """
            INSERT INTO weekly_summaries(
              week_key, state, body_ru, body_en, image_url, source_links_json, created_at,
              visibility, metadata_json, owner_account_id, digest_id
            )
            VALUES(?, 'awaiting_moderation', ?, ?, ?, ?, ?, 'unpublished', ?, ?, ?)
            ON CONFLICT(owner_account_id, week_key) DO UPDATE SET
              body_ru = excluded.body_ru,
              body_en = excluded.body_en,
              image_url = excluded.image_url,
              source_links_json = excluded.source_links_json,
              created_at = excluded.created_at,
              metadata_json = excluded.metadata_json
            """,
            (
                week_key,
                body,
                body_en,
                image_url,
                json.dumps(links, ensure_ascii=False),
                utc_now_naive().isoformat(),
                json.dumps(metadata, ensure_ascii=False),
                owner_account_id or self.default_owner(),
                digest_id,
            ),
        )
        self.db.conn.commit()
        # Every rebuild changes the text the surfaces carry, so every rebuild
        # re-adapts it; the versions are then ready when the digest is opened.
        self.surfaces.request_auto_adaptation(ENTITY_DIGEST, digest_id, actor=current_actor())

    @staticmethod
    def _latest_post_cover(rows: list[Any]) -> tuple[str, str] | None:
        """`(image_url, draft_id)` of the newest public post of the week that has a cover."""
        for row in reversed(rows):
            image_url = str(row["image_url"] or "")
            if image_url:
                return image_url, str(row["draft_id"])
        return None

    @staticmethod
    def _digest_metadata(value: str | None) -> dict[str, str]:
        return parse_metadata(value)

    @staticmethod
    def _validate_digest_week_key(week_key: str) -> date:
        try:
            sunday = date.fromisoformat(week_key)
        except ValueError as exc:
            raise ValueError("week_key must use YYYY-MM-DD") from exc
        if sunday.weekday() != 6:
            raise ValueError("week_key must be a Sunday")
        return sunday

    def _digest_row(self, digest_id: str):
        row = self.db.conn.execute(
            """
            SELECT state, visibility, body_ru, body_en, image_url, week_key, digest_id, source_links_json
            FROM weekly_summaries
            WHERE digest_id = ?
            """,
            (digest_id,),
        ).fetchone()
        if row is None:
            raise ValueError("digest not found")
        return row

    def _ensure_digest_action(self, digest_id: str, action: str):
        row = self._digest_row(digest_id)
        state = normalize_state(row["state"])
        if action not in actions_for_publication(state, row["visibility"]):
            raise ValueError(f"action '{action}' is unavailable for status '{state}'")
        return row

    @synchronized
    def moderate_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        action: str,
        actor: str,
        comment_text: str | None = None,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        """Apply the daily-post decision transitions to a stored weekly digest."""
        digest_id = self.digest_key(week_key, owner_account_id)
        if self._digest_event(request_id) is not None:
            return self._digest_result(week_key, digest_id)
        self._validate_digest_week_key(week_key)
        row = self._digest_row(digest_id)
        current = normalize_state(row["state"])
        same_state = {
            "approve": "approved",
            "reject": "rejected",
            "reopen": "awaiting_moderation",
        }
        if same_state.get(action) == current:
            raise ValueError(f"publication is already in status '{current}'")
        self._ensure_digest_action(digest_id, action)
        if action not in {"approve", "reject", "reopen"}:
            raise ValueError("unsupported action")
        level = self.post_level() if action == "approve" else None
        if level is not None:
            # Level P (step DS-4.4b, I-D10): a source on an address a register
            # excludes, or a doubtful match of a name the administrator has not
            # decided, keeps the digest where it is.
            mention_check.ensure_approvable(self.db, level, ENTITY_DIGEST, digest_id)
        if current == "expired_sla":
            current = transition_state(current, "awaiting_moderation")
        target: DraftState
        if action == "approve":
            target = transition_state(current, "approved")
        elif action == "reject":
            target = transition_state(current, "rejected")
        else:
            target = transition_state(current, "awaiting_moderation")
        self.db.conn.execute(
            "UPDATE weekly_summaries SET state = ? WHERE digest_id = ?",
            (target, digest_id),
        )
        self.surfaces.disarm_if_unpublishable(ENTITY_DIGEST, digest_id)
        self._record_digest_event(digest_id, request_id, action, actor, comment_text)
        return self._digest_result(week_key, digest_id)

    @synchronized
    def publish_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        digest_id = self.digest_key(week_key, owner_account_id)
        self._ensure_site_digest(owner_account_id)
        if self._digest_event(request_id) is not None:
            return self._digest_result(week_key, digest_id)
        self._validate_digest_week_key(week_key)
        row = self._digest_row(digest_id)
        state = normalize_state(row["state"])
        if state == "published" and row["visibility"] == "public":
            raise ValueError("publication is already in status 'published'")
        self._ensure_digest_action(digest_id, "publish")
        if self.settings.image_required and not row["image_url"]:
            raise ValueError("image missing: cannot publish digest without cover image")
        transition_state(state, "published")
        self.db.conn.execute(
            """
            UPDATE weekly_summaries
            SET state = 'published', visibility = 'public', created_at = ?
            WHERE digest_id = ?
            """,
            (utc_now_naive().isoformat(), digest_id),
        )
        self._record_digest_event(digest_id, request_id, "publish", actor)
        return self._digest_result(week_key, digest_id)

    @synchronized
    def unpublish_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        digest_id = self.digest_key(week_key, owner_account_id)
        if self._digest_event(request_id) is not None:
            return self._digest_result(week_key, digest_id)
        self._validate_digest_week_key(week_key)
        row = self._digest_row(digest_id)
        state = normalize_state(row["state"])
        if row["visibility"] != "public":
            raise ValueError(f"publication is already in visibility '{row['visibility']}'")
        self._ensure_digest_action(digest_id, "unpublish")
        transition_state(state, "awaiting_moderation")
        self.db.conn.execute(
            """
            UPDATE weekly_summaries
            SET state = 'awaiting_moderation', visibility = 'unpublished'
            WHERE digest_id = ?
            """,
            (digest_id,),
        )
        self.surfaces.disarm_if_unpublishable(ENTITY_DIGEST, digest_id)
        self._record_digest_event(digest_id, request_id, "unpublish", actor)
        return self._digest_result(week_key, digest_id)

    @synchronized
    def hide_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        digest_id = self.digest_key(week_key, owner_account_id)
        if self._digest_event(request_id) is not None:
            return self._digest_result(week_key, digest_id)
        self._validate_digest_week_key(week_key)
        row = self._digest_row(digest_id)
        if row["visibility"] == "hidden":
            raise ValueError("publication is already in visibility 'hidden'")
        self._ensure_digest_action(digest_id, "hide")
        self.db.conn.execute(
            "UPDATE weekly_summaries SET visibility = 'hidden' WHERE digest_id = ?",
            (digest_id,),
        )
        self._record_digest_event(digest_id, request_id, "hide", actor)
        return self._digest_result(week_key, digest_id)

    @synchronized
    def restore_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        digest_id = self.digest_key(week_key, owner_account_id)
        self._ensure_site_digest(owner_account_id)
        if self._digest_event(request_id) is not None:
            return self._digest_result(week_key, digest_id)
        self._validate_digest_week_key(week_key)
        row = self._digest_row(digest_id)
        if row["visibility"] != "hidden":
            raise ValueError(f"publication is already in visibility '{row['visibility']}'")
        self._ensure_digest_action(digest_id, "restore")
        self.db.conn.execute(
            """
            UPDATE weekly_summaries
            SET state = 'published', visibility = 'public'
            WHERE digest_id = ?
            """,
            (digest_id,),
        )
        self._record_digest_event(digest_id, request_id, "restore", actor)
        return self._digest_result(week_key, digest_id)

    @generating_for(owner_is="owner_account_id")
    @usage_scoped("regenerate_digest")
    @job_tracked("digest_regenerate", key=_digest_owner_key, stages=STAGES_DIGEST_BUILD)
    def regenerate_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        """Rebuild this owner's digest of the week, and its cover, from their material."""
        digest_id = self.digest_key(week_key, owner_account_id)
        with self.db.lock:
            existing_event = self._digest_event(request_id)
            if existing_event is not None:
                return self._digest_result(week_key, digest_id)
            sunday = self._validate_digest_week_key(week_key)
            existing = self.db.conn.execute(
                "SELECT 1 FROM weekly_summaries WHERE digest_id = ?",
                (digest_id,),
            ).fetchone()
            if existing is not None:
                self._ensure_digest_action(digest_id, "regenerate")
        window = [item.isoformat() for item in digest_window_dates(sunday)]
        body = self.build_weekly_digest(
            week_key, window, force_image=True, owner_account_id=owner_account_id
        )
        if not body:
            raise ValueError(f"week {week_key} has no public posts to build a digest from")
        return self._record_digest_regeneration(
            week_key, digest_id, request_id, actor, comment_text
        )

    @synchronized
    def _record_digest_regeneration(
        self, week_key: str, digest_id: str, request_id: str, actor: str, comment_text: str | None
    ) -> dict[str, str]:
        self._return_digest_to_moderation(digest_id)
        self._record_digest_event(digest_id, request_id, "regenerate_digest", actor, comment_text)
        return self._digest_result(week_key, digest_id)

    @generating_for(owner_is="owner_account_id")
    @usage_scoped("regenerate_digest_image")
    @job_tracked("digest_regenerate_image", key=_digest_owner_key, stages=STAGES_REGENERATE_IMAGE)
    @synchronized
    def regenerate_weekly_digest_image(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        """Replace only the digest cover; the digest text stays untouched."""
        digest_id = self.digest_key(week_key, owner_account_id)
        existing_event = self._digest_event(request_id)
        if existing_event is not None:
            return self._digest_result(week_key, digest_id)
        self._validate_digest_week_key(week_key)
        self._ensure_digest_action(digest_id, "regenerate_image")
        self.covers.apply_digest_cover(digest_id, force=True)
        self._record_digest_event(
            digest_id, request_id, "regenerate_digest_image", actor, comment_text
        )
        self.db.conn.commit()
        return self._digest_result(week_key, digest_id)

    @generating_for(owner_is="owner_account_id")
    @usage_scoped("regenerate_digest_translation")
    @job_tracked("digest_regenerate_translation", key=_digest_owner_key, stages=STAGES_REGENERATE_TRANSLATION)
    @synchronized
    def regenerate_weekly_digest_translation(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        """Replace only the English digest edition; the Russian text stays untouched."""
        digest_id = self.digest_key(week_key, owner_account_id)
        existing_event = self._digest_event(request_id)
        if existing_event is not None:
            return self._digest_result(week_key, digest_id)
        self._validate_digest_week_key(week_key)
        self._ensure_digest_action(digest_id, "regenerate_translation")
        self._apply_digest_translation(digest_id)
        self._record_digest_event(
            digest_id, request_id, "regenerate_digest_translation", actor, comment_text
        )
        self.db.conn.commit()
        return self._digest_result(week_key, digest_id)

    @usage_owned(IMAGE_OWNER_DIGEST, "digest_id")
    def _apply_digest_translation(self, digest_id: str) -> str:
        """Rebuild the English digest edition from the stored Russian one.

        Extracted so an extra review cycle can bring the translation along without
        writing a second decision into the history: a moderator asked for a review,
        not for a translation rebuild. `regenerate_weekly_digest_translation()` is
        the same work with an event attached, exactly as `_apply_draft_translation()`
        relates to `regenerate_draft_translation()`.
        """
        row = self.db.conn.execute(
            """
            SELECT body_ru, body_en, source_links_json, metadata_json
            FROM weekly_summaries
            WHERE digest_id = ?
            """,
            (digest_id,),
        ).fetchone()
        if row is None:
            raise ValueError("digest not found")
        metadata = self._digest_metadata(row["metadata_json"])
        self.generator.drain_prompt_logs()
        with self.generator.body_length_scope(from_metadata(metadata)):
            body_en = self.generator.translate_to_en(
                row["body_ru"],
                kind="digest_translation",
                digest=True,
            )
        source_links = self.generator.translate_source_titles(
            resolve_source_links_json(self.db, row["source_links_json"]),
            force=True,
        )
        merge_prompt_logs(metadata, self.generator.drain_prompt_logs())
        metadata["translation_provider"] = self.generator.last_translation_provider or ""
        if not body_en:
            detail = (
                self.generator.last_translation_error
                or "translation provider returned no text"
            )
            metadata["translation_error"] = detail
            self.db.conn.execute(
                "UPDATE weekly_summaries SET metadata_json = ? WHERE digest_id = ?",
                (json.dumps(metadata, ensure_ascii=False), digest_id),
            )
            self.db.conn.commit()
            raise ValueError(f"digest translation failed: {detail}")
        metadata.pop("translation_error", None)
        self.db.conn.execute(
            """
            UPDATE weekly_summaries
            SET body_en = ?, source_links_json = ?, metadata_json = ?
            WHERE digest_id = ?
            """,
            (
                body_en,
                json.dumps(source_links, ensure_ascii=False),
                json.dumps(metadata, ensure_ascii=False),
                digest_id,
            ),
        )
        self.db.conn.commit()
        return body_en

    @usage_owned(IMAGE_OWNER_DIGEST, "digest_id")
    def _apply_digest_review(
        self, week_key: str, digest_id: str, owner_account_id: str | None, *, rounds: int
    ) -> dict[str, object]:
        """Send the stored digest through `rounds` more author/editor cycles.

        Sources are the week's published posts, the same evidence the digest was
        written from. No event is recorded here: `review_weekly_digest_again`
        writes `review_digest`, and `edit_weekly_digest` already wrote `edit`.
        """
        sunday = self._validate_digest_week_key(week_key)
        row = self.db.conn.execute(
            "SELECT body_ru, metadata_json FROM weekly_summaries WHERE digest_id = ?",
            (digest_id,),
        ).fetchone()
        if row is None:
            raise ValueError("digest not found")

        if not self.settings.editorial_review_enabled:
            raise ValueError(
                "editorial review is disabled: set EDITORIAL_REVIEW_ENABLED=true to run extra cycles"
            )
        provider = self.generator.resolve_review_provider()
        if provider not in LLM_TEXT_PROVIDERS:
            raise ValueError(
                f"editorial review needs a DeepSeek or GigaChat provider; current is '{provider}'"
            )

        stored_body = str(row["body_ru"] or "")
        if not stored_body.strip():
            raise ValueError("digest has no Russian text to review")

        window = [item.isoformat() for item in digest_window_dates(sunday)]
        # The same material the digest was written from -- the week's public posts
        # for the site's digest, this owner's approved posts for theirs.
        source_rows = self._source_rows(owner_account_id, window)

        metadata = self._digest_metadata(row["metadata_json"])
        self.generator.drain_prompt_logs()
        frozen_length = from_metadata(metadata)
        with self.generator.body_length_scope(frozen_length):
            reviewed = self.generator.run_editorial_review(
                stored_body,
                topic=WEEKLY_DIGEST_TOPIC,
                sources=[str(item["body_ru"])[:600] for item in source_rows],
                digest=True,
                max_rounds=rounds,
                moderator_notes=metadata.get(TEXT_GUIDANCE_METADATA_KEY),
                entry_author="stored_text",
                # The author read every post whole; so does its fact-checker.
                evidence=[str(item["body_ru"]) for item in source_rows],
                headline_prefix=WEEKLY_DIGEST_HEADER,
                fallback_title=DIGEST_TITLE_FALLBACK,
            )
        review = self.generator.last_editorial_review
        merge_prompt_logs(metadata, self.generator.drain_prompt_logs())

        if not review.get("enabled"):
            detail = str(review.get("error") or "the editor returned no readable verdict")
            metadata["editorial_review_error"] = detail
            self.db.conn.execute(
                "UPDATE weekly_summaries SET metadata_json = ? WHERE digest_id = ?",
                (json.dumps(metadata, ensure_ascii=False), digest_id),
            )
            self.db.conn.commit()
            raise ValueError(f"editorial review failed: {detail}")

        with self.generator.body_length_scope(frozen_length):
            new_body = self.generator.finalize_reviewed_body(
                reviewed,
                prefix=WEEKLY_DIGEST_HEADER,
                fallback_title=DIGEST_TITLE_FALLBACK,
            )
        body_changed = new_body.strip() != stored_body.strip()
        metadata.update(editorial_review_metadata(review))
        previous_cycles = 0
        try:
            previous_cycles = int(str(metadata.get("editorial_review_manual_cycles") or 0))
        except ValueError:
            previous_cycles = 0
        metadata["editorial_review_manual_cycles"] = str(
            previous_cycles + int(review.get("rounds") or 0)
        )

        self.db.conn.execute(
            "UPDATE weekly_summaries SET body_ru = ?, metadata_json = ? WHERE digest_id = ?",
            (new_body, json.dumps(metadata, ensure_ascii=False), digest_id),
        )
        self.db.conn.commit()

        translation_error = ""
        if body_changed:
            try:
                self._apply_digest_translation(digest_id)
            except ValueError as exc:
                translation_error = str(exc)

        return {
            "week_key": week_key,
            "body_ru": new_body,
            "body_changed": body_changed,
            "rounds": int(review.get("rounds") or 0),
            "verdict": str(review.get("verdict") or ""),
            "ready": bool(review.get("ready")),
            "fact_check_ran": bool(review.get("fact_check_ran")),
            "revisions_applied": int(review.get("revisions_applied") or 0),
            "translation_error": translation_error,
        }

    @generating_for(owner_is="owner_account_id")
    @usage_scoped("digest_review")
    @job_tracked("digest_review", key=_digest_owner_key, stages=STAGES_REVIEW, rounds="rounds")
    @synchronized
    def review_weekly_digest_again(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        rounds: int,
        comment_text: str | None = None,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        """Extra editorial cycles on the stored digest, the counterpart of `review`.

        The digest is checked against the week's published posts, exactly as it was
        when it was written: those posts are its sources.
        """
        if rounds < 1 or rounds > MAX_MANUAL_REVIEW_ROUNDS:
            raise ValueError(
                f"review rounds must be between 1 and {MAX_MANUAL_REVIEW_ROUNDS}"
            )
        digest_id = self.digest_key(week_key, owner_account_id)
        existing_event = self._digest_event(request_id)
        if existing_event is not None:
            return self._digest_result(week_key, digest_id)
        self._validate_digest_week_key(week_key)
        self._ensure_digest_action(digest_id, "review")
        review = self._apply_digest_review(
            week_key, digest_id, owner_account_id, rounds=rounds
        )
        self._record_digest_event(digest_id, request_id, "review_digest", actor, comment_text)
        self.db.conn.commit()
        result = self._digest_result(week_key, digest_id)
        result["translation_error"] = str(review.get("translation_error") or "")
        return result

    @generating_for(owner_is="owner_account_id")
    @usage_scoped("digest_edit")
    @job_tracked("digest_edit_apply", key=_digest_owner_key, stages=_edit_stages, rounds="rounds")
    @synchronized
    def edit_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        *,
        owner_account_id: str | None = None,
        body_ru: str | None = None,
        body_en: str | None = None,
        text_guidance: str | None = None,
        image_guidance: str | None = None,
        image_prompt: str | None = None,
        run_review: bool = False,
        rounds: int = 1,
        regenerate_image: bool = False,
        comment_text: str | None = None,
    ) -> dict[str, object]:
        """Moderator corrections to a weekly digest, the counterpart of `edit_draft`.

        The digest has no `post_drafts` row: instructions live on
        `weekly_summaries.metadata_json` under the same keys a daily post uses.
        Public APIs read that same row, so a published digest shows the edit
        without a second table to keep in step.
        """
        if rounds < 1 or rounds > MAX_MANUAL_REVIEW_ROUNDS:
            raise ValueError(
                f"review rounds must be between 1 and {MAX_MANUAL_REVIEW_ROUNDS}"
            )

        digest_id = self.digest_key(week_key, owner_account_id)
        existing = self._digest_event(request_id)
        if existing is not None:
            return self._digest_edit_result(week_key, digest_id)

        self._validate_digest_week_key(week_key)
        self._ensure_digest_action(digest_id, "edit")
        row = self.db.conn.execute(
            """
            SELECT body_ru, body_en, metadata_json
            FROM weekly_summaries
            WHERE digest_id = ?
            """,
            (digest_id,),
        ).fetchone()
        if row is None:
            raise ValueError("digest not found")

        metadata = self._digest_metadata(row["metadata_json"])
        text_guidance = clean_moderator_note(text_guidance, field="text_guidance")
        image_guidance = clean_moderator_note(image_guidance, field="image_guidance")
        image_prompt = clean_moderator_note(image_prompt, field="image_prompt")

        stored_ru = str(row["body_ru"] or "")
        stored_en = str(row["body_en"] or "")
        new_ru = (body_ru or "").strip()
        new_en = (body_en or "").strip()
        for field, value in (("body_ru", new_ru), ("body_en", new_en)):
            if len(value) > MAX_MANUAL_BODY_CHARS:
                raise ValueError(f"{field} must be at most {MAX_MANUAL_BODY_CHARS} characters")

        body_changed = bool(new_ru) and new_ru != stored_ru.strip()
        translation_edited = bool(new_en) and new_en != stored_en.strip()

        if body_changed:
            metadata["manual_edit_at"] = utc_now_naive().isoformat()
            metadata["manual_edit_by"] = actor
            try:
                edits = int(str(metadata.get("manual_edit_count") or 0))
            except ValueError:
                edits = 0
            metadata["manual_edit_count"] = str(edits + 1)
            for key in EDITORIAL_REVIEW_VERDICT_KEYS:
                metadata.pop(key, None)
        if translation_edited:
            metadata["translation_provider"] = "moderator"
            metadata.pop("translation_error", None)
            metadata.pop("translation_fallback", None)
            metadata.pop("translation_inherited_from", None)

        apply_note_metadata(metadata, TEXT_GUIDANCE_METADATA_KEY, text_guidance)
        apply_note_metadata(metadata, IMAGE_GUIDANCE_METADATA_KEY, image_guidance)
        apply_note_metadata(metadata, IMAGE_PROMPT_METADATA_KEY, image_prompt)

        final_ru = new_ru if body_changed else stored_ru
        final_en = new_en if translation_edited else (stored_en or None)
        self.db.conn.execute(
            """
            UPDATE weekly_summaries
            SET body_ru = ?, body_en = ?, metadata_json = ?
            WHERE digest_id = ?
            """,
            (final_ru, final_en, json.dumps(metadata, ensure_ascii=False), digest_id),
        )
        self._record_digest_event(digest_id, request_id, "edit", actor, comment_text)

        review: dict[str, object] | None = None
        review_error = ""
        translation_error = ""
        image_error = ""

        if run_review:
            try:
                review = self._apply_digest_review(
                    week_key, digest_id, owner_account_id, rounds=rounds
                )
                translation_error = str(review.get("translation_error") or "")
            except ValueError as exc:
                review_error = str(exc)
        elif body_changed and not translation_edited:
            try:
                self._apply_digest_translation(digest_id)
            except ValueError as exc:
                translation_error = str(exc)

        if regenerate_image:
            try:
                self.covers.apply_digest_cover(digest_id, force=True)
            except ValueError as exc:
                image_error = str(exc)

        result = self._digest_edit_result(week_key, digest_id)
        result.update(
            {
                "body_changed": body_changed or bool(review and review.get("body_changed")),
                "review": review,
                "review_error": review_error,
                "translation_error": translation_error,
                "image_error": image_error,
            }
        )
        return result

    def _digest_edit_result(self, week_key: str, digest_id: str) -> dict[str, object]:
        """The digest as the edit form should redraw it after a save."""

        row = self.db.conn.execute(
            """
            SELECT state, body_ru, body_en, image_url, metadata_json
            FROM weekly_summaries
            WHERE digest_id = ?
            """,
            (digest_id,),
        ).fetchone()
        if row is None:
            raise ValueError("digest not found")
        metadata = self._digest_metadata(row["metadata_json"])
        return {
            "week_key": week_key,
            "digest_id": digest_id,
            "state": normalize_state(row["state"]),
            "body_ru": row["body_ru"] or "",
            "body_en": row["body_en"] or "",
            "image_url": row["image_url"] or "",
            "text_guidance": str(metadata.get(TEXT_GUIDANCE_METADATA_KEY) or ""),
            "image_guidance": str(metadata.get(IMAGE_GUIDANCE_METADATA_KEY) or ""),
            "image_prompt": str(metadata.get(IMAGE_PROMPT_METADATA_KEY) or ""),
            "body_changed": False,
            "review": None,
            "review_error": "",
            "translation_error": "",
            "image_error": "",
        }

    @synchronized
    def select_digest_cover(
        self,
        week_key: str,
        image_id: int,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        """Put a cover this digest already has back in force."""

        digest_id = self.digest_key(week_key, owner_account_id)
        existing = self._digest_event(request_id)
        if existing is not None:
            return self._digest_result(week_key, digest_id)

        self._validate_digest_week_key(week_key)
        row = self._ensure_digest_action(digest_id, "select_image")
        link = self.db.image_link_for_owner(image_id, IMAGE_OWNER_DIGEST, digest_id)
        if link is None:
            raise ValueError("image is not in this digest's cover history")

        metadata = self._digest_metadata(
            self.db.conn.execute(
                "SELECT metadata_json FROM weekly_summaries WHERE digest_id = ?",
                (digest_id,),
            ).fetchone()["metadata_json"]
        )
        image_url = f"/api/images/{image_id}"
        if link["image_prompt"]:
            metadata["image_prompt"] = str(link["image_prompt"])
        if link["prompt_source"]:
            metadata["image_prompt_source"] = str(link["prompt_source"])
        if link["provider"]:
            metadata["image_provider"] = str(link["provider"])
        metadata.pop("image_generation_error", None)
        metadata.pop("image_fallback", None)
        metadata.pop("image_inherited_from", None)
        metadata["image_selected_at"] = utc_now_naive().isoformat()
        metadata["image_selected_by"] = actor

        self.db.conn.execute(
            "UPDATE weekly_summaries SET image_url = ?, metadata_json = ? WHERE digest_id = ?",
            (image_url, json.dumps(metadata, ensure_ascii=False), digest_id),
        )
        self._record_digest_event(digest_id, request_id, "select_image", actor, comment_text)
        self.db.conn.commit()
        return {
            "week_key": week_key,
            "digest_id": digest_id,
            "state": normalize_state(row["state"]),
            "image_url": image_url,
        }

    def _digest_event(self, request_id: str) -> str | None:
        row = event_for_request(self.db, request_id)
        return str(row["draft_id"]) if row is not None else None

    def _record_digest_event(
        self,
        digest_id: str,
        request_id: str,
        action: str,
        actor: str,
        comment_text: str | None = None,
    ) -> None:
        # Digest audit reuses `moderation_events` with `digest:<key>` as the subject id.
        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (
                f"digest:{digest_id}",
                request_id,
                action,
                actor,
                comment_text,
                utc_now_naive().isoformat(),
            ),
        )
        self.db.conn.commit()

    def _digest_result(self, week_key: str, digest_id: str) -> dict[str, str]:
        row = self.db.conn.execute(
            """
            SELECT state, body_ru, body_en, image_url, visibility
            FROM weekly_summaries
            WHERE digest_id = ?
            """,
            (digest_id,),
        ).fetchone()
        if row is None:
            raise ValueError("digest not found")
        return {
            "week_key": week_key,
            "digest_id": digest_id,
            "state": row["state"],
            "body_ru": row["body_ru"],
            "body_en": row["body_en"] or "",
            "image_url": row["image_url"] or "",
            "visibility": row["visibility"],
        }

    @generating_for()
    def refresh_for_date(self, post_date: str) -> None:
        """Rebuild the digest of the week `post_date` falls in, if there is one.

        Called after a publication, an unpublish, a hide or a restore, once the
        action itself has committed; the model calls run under the generator
        lock only, and the row is taken back to moderation under `db.lock`.
        """
        target = date.fromisoformat(post_date)
        sunday = week_key_for_date(target)
        # The site's digest, which is the administrator's: this runs because a
        # publication of the showcase changed.
        digest_id = self.digest_key(sunday.isoformat())
        with self.db.lock:
            existing = self.db.conn.execute(
                "SELECT visibility FROM weekly_summaries WHERE digest_id = ?",
                (digest_id,),
            ).fetchone()
        if existing is None:
            return
        if existing["visibility"] == "hidden":
            # Hide/restore is a reversible visibility operation. Keep the exact hidden
            # snapshot until the moderator explicitly restores or regenerates it.
            return
        window = [item.isoformat() for item in digest_window_dates(sunday)]
        # A refresh must never fail the moderation action that triggered it, so a missing
        # cover is reported in digest metadata instead of raising.
        body = self.build_weekly_digest(sunday.isoformat(), window, require_image=False)
        if body:
            # The aggregate changed, so the new digest text must pass the same gate as
            # any other regenerated publication before it can return to the public site.
            self._return_digest_to_moderation(digest_id)

    @synchronized
    def _return_digest_to_moderation(self, digest_id: str) -> None:
        self.db.conn.execute(
            """
            UPDATE weekly_summaries
            SET state = 'awaiting_moderation', visibility = 'unpublished'
            WHERE digest_id = ?
            """,
            (digest_id,),
        )
        self.surfaces.disarm_if_unpublishable(ENTITY_DIGEST, digest_id)
        self.db.conn.commit()
