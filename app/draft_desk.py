"""The draft desk: every action a moderator takes over a post.

Moved out of `AINewsService` as written: approve, reject, reopen,
regenerate; the edit form with its editorial review; the cover and the
English edition, regenerated or repaired before publication; the cover
switch; the SLA. The Sunday digest desk (`app.digest_desk`) mirrors these
names -- the two are one protocol with two implementations.

A regeneration is a whole day's generation, which stays with the facade
because the scheduler tick owns it; the desk receives it as `ingest`,
together with the day's topic and the SLA floor. Lock discipline is the
service's: `@generating` for anything that reaches the models, `db.lock`
for the state changes, in that order.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, nullcontext
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.body_length import BodyLength, from_metadata
from app.config import Settings
from app.content_generation import LLM_TEXT_PROVIDERS, ContentGenerator, restore_orphaned_title
from app.covers import IMAGE_GUIDANCE_METADATA_KEY, IMAGE_OWNER_DRAFT, IMAGE_PROMPT_METADATA_KEY, CoverStore
from app.db import Database, generating_for, synchronized
from app.discovery.desk import META_RUN, POOL_GONE_DETAIL, clip_source_runs
from app.discovery.extract import AUTHOR_LEAD_MAX
from app.discovery.policy import mention_check
from app.discovery.policy.post_level import PostLevel
from app.draft_store import DraftStore
from app.job_progress import (
    STAGE_COVER,
    STAGE_REVIEW,
    STAGE_SAVE,
    STAGE_TRANSLATE,
    STAGES_GENERATE,
    STAGES_REGENERATE_IMAGE,
    STAGES_REGENERATE_TRANSLATION,
    STAGES_REVIEW,
    JobRegistry,
    job_progress,
    job_tracked,
)
from app.knowledge import knowledge_from_metadata
from app.material import (
    EDITORIAL_REVIEW_VERDICT_KEYS,
    ENTITY_POST,
    MAX_MANUAL_BODY_CHARS,
    MAX_MANUAL_REVIEW_ROUNDS,
    TEXT_GUIDANCE_METADATA_KEY,
    apply_note_metadata,
    clean_moderator_note,
    editorial_review_metadata,
    event_for_request,
    merge_prompt_logs,
    record_moderation_event,
    resolve_source_links_json,
    stored_source_digest,
)
from app.models import Draft, RawNewsItem
from app.state_machine import actions_for_state, normalize_state, transition_state
from app.surface_service import SurfaceService
from app.time_utils import utc_now_naive
from app.topic_plan import TopicSnapshot, topic_snapshot
from app.usage_tracking import usage_owned, usage_scoped


def _edit_stages(arguments: dict[str, Any]) -> tuple[str, ...]:
    """The stages an edit runs, from its flags: only what was asked for is drawn."""

    stages: list[str] = []
    if arguments.get("run_review"):
        stages.append(STAGE_REVIEW)
    if arguments.get("run_review") or (arguments.get("body_ru") and not arguments.get("body_en")):
        stages.append(STAGE_TRANSLATE)
    if arguments.get("regenerate_image"):
        stages.append(STAGE_COVER)
    stages.append(STAGE_SAVE)
    return tuple(stages)


def _no_owner_context(owner_account_id: str | None, *, budget: bool = True):  # pragma: no cover - replaced by the facade
    """The context a desk uses when nobody wired one: no owner, no change.

    A default rather than a required argument so a test can build the desk
    alone; the facade always passes its own.
    """

    del owner_account_id, budget
    return nullcontext()


def _no_post_level() -> PostLevel | None:  # pragma: no cover - replaced by the facade
    """Level P when nobody wired it: none, and «Одобрить» asks nothing of it."""

    return None


class DraftDesk:
    """The moderator's actions over a post."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        generator: ContentGenerator,
        surfaces: SurfaceService,
        covers: CoverStore,
        draft_store: DraftStore,
        *,
        ingest: Callable[..., Draft],
        topic_for_date: Callable[..., str],
        deadline_floor: Callable[..., datetime],
        owner_generation: Callable[[str | None], AbstractContextManager[None]] = _no_owner_context,
        generation_lock: threading.RLock,
        jobs: JobRegistry | None = None,
        post_level: Callable[[], PostLevel | None] = _no_post_level,
        regenerate_from_pool: Callable[..., Draft | None] | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.generator = generator
        self.surfaces = surfaces
        self.covers = covers
        self.draft_store = draft_store
        # Level P of the topic policy over the registers in force
        # (`AINewsService.post_level`): asked before «Одобрить» (I-D10).
        self.post_level = post_level
        # The day's generation, the day's topic and the SLA floor: owned by the
        # scheduler side of the service, lent to the desk for a regeneration.
        self.ingest = ingest
        self.topic_for_date = topic_for_date
        self.deadline_floor = deadline_floor
        self.generation_lock = generation_lock
        self.jobs = jobs
        # Enters the owner of the material: their providers and preset in the
        # generator, their account on every line of the ledger. Lent by the
        # facade, which owns the settings (`AINewsService.owner_generation`).
        self.owner_generation = owner_generation
        # A draft written from a pool of Discovery v2 regenerates from that pool
        # (step DS-3.7, `DiscoveryDesk.regenerate`); `None` from it -- or no
        # hook at all -- is the regeneration of v1 below.
        self.regenerate_from_pool = regenerate_from_pool

    def _owner_of_material(self, draft_id: str | None) -> str | None:
        """Whose draft this is -- what `@generating_for("draft_id")` asks for."""

        return self.draft_store.owner_of(draft_id) if draft_id else None

    def ensure_image(self, draft_id: str) -> str:
        """Generate and persist a missing cover before approval or publication."""
        return self.covers.apply_draft_cover(draft_id, force=False)

    @generating_for("draft_id")
    @usage_scoped("regenerate_image")
    @job_tracked("regenerate_image", key="draft_id", stages=STAGES_REGENERATE_IMAGE)
    @synchronized
    def regenerate_draft_image(
        self,
        draft_id: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str]:
        """Replace only the cover of a draft; `body_ru` and its sources stay untouched."""
        existing = event_for_request(self.db, request_id)
        if existing is not None:
            row = self.db.conn.execute(
                "SELECT state, image_url FROM post_drafts WHERE draft_id = ?",
                (existing["draft_id"],),
            ).fetchone()
            if row is None:
                raise ValueError("draft not found")
            return {
                "draft_id": existing["draft_id"],
                "state": row["state"],
                "image_url": row["image_url"] or "",
            }

        row = self.db.conn.execute(
            "SELECT state FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        current = normalize_state(row["state"])
        if "regenerate_image" not in actions_for_state(current):
            raise ValueError(f"action 'regenerate_image' is unavailable for status '{current}'")

        image_url = self.covers.apply_draft_cover(draft_id, force=True)
        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (
                draft_id,
                request_id,
                "regenerate_image",
                actor,
                comment_text,
                utc_now_naive().isoformat(),
            ),
        )
        self.db.conn.commit()
        return {"draft_id": draft_id, "state": current, "image_url": image_url}

    def ensure_translation(self, draft_id: str) -> str:
        """Translate a draft that has no English text yet, before publication."""
        return self._apply_draft_translation(draft_id, force=False)

    @usage_owned(IMAGE_OWNER_DRAFT, "draft_id")
    def _apply_draft_translation(self, draft_id: str, *, force: bool) -> str:
        """Translate the stored `body_ru` and persist it as `body_en`.

        With `force=False` an existing translation is kept. With `force=True` the
        moderator asked for a new English edition of unchanged text: the previous
        translation is replaced only when the provider returns a new one, so a
        failure never leaves the draft without an English version.
        """
        row = self.db.conn.execute(
            """
            SELECT body_ru, body_en, source_links_json, metadata_json
            FROM post_drafts
            WHERE draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        if row["body_en"] and not force:
            return str(row["body_en"])

        try:
            metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
        except json.JSONDecodeError:
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}

        self.generator.drain_prompt_logs()
        topic = str(metadata.get("topic") or "")
        # The English edition follows the range the Russian text was written
        # to, not whatever the owner's range is today (`app/body_length.py`).
        with self.generator.body_length_scope(from_metadata(metadata)):
            body_en = self.generator.translate_to_en(
                row["body_ru"],
                topic_label=str(
                    metadata.get("topic_label") or self.generator.topic_label(topic)
                ),
                topic_label_en=str(
                    metadata.get("topic_label_en") or self.generator.topic_label(topic, "en")
                ),
            )
        # The English headlines of the sources belong to the same edition, so a
        # rebuild refreshes them together with the body.
        source_links = self.generator.translate_source_titles(
            resolve_source_links_json(self.db, row["source_links_json"]),
            force=force,
        )
        new_logs = self.generator.drain_prompt_logs()
        merge_prompt_logs(metadata, new_logs)
        metadata["translation_provider"] = self.generator.last_translation_provider or ""

        if not body_en:
            detail = self.generator.last_translation_error or "unknown provider error"
            metadata["translation_error"] = detail
            self.db.conn.execute(
                "UPDATE post_drafts SET metadata_json = ? WHERE draft_id = ?",
                (json.dumps(metadata, ensure_ascii=False), draft_id),
            )
            self.db.conn.commit()
            raise ValueError(f"translation failed: {detail}")

        metadata.pop("translation_error", None)
        # A freshly generated translation is no longer an inherited one.
        metadata.pop("translation_fallback", None)
        metadata.pop("translation_inherited_from", None)
        source_links_json = json.dumps(source_links, ensure_ascii=False)
        self.db.conn.execute(
            """
            UPDATE post_drafts
            SET body_en = ?, source_links_json = ?, metadata_json = ?
            WHERE draft_id = ?
            """,
            (body_en, source_links_json, json.dumps(metadata, ensure_ascii=False), draft_id),
        )
        # Keep an existing publication of the same draft in sync with its text.
        self.db.conn.execute(
            "UPDATE published_posts SET body_en = ?, source_links_json = ? WHERE draft_id = ?",
            (body_en, source_links_json, draft_id),
        )
        self.db.conn.commit()
        return body_en

    @usage_owned(IMAGE_OWNER_DRAFT, "draft_id")
    def _apply_draft_review(
        self, draft_id: str, *, rounds: int, source_leads: Mapping[str, str] | None = None
    ) -> dict[str, object]:
        """Send the stored `body_ru` through `rounds` more author/editor cycles.

        The sources are the ones the post was written from: this is another pass over
        the same evidence, not a new selection. The cover is left alone -- the review
        revises text -- and the English edition is rebuilt afterwards, because Russian
        is the source of truth and a translation of the superseded text would
        contradict the post it sits under.

        A recommendation the moderator stored on this draft is read from its own
        metadata and carried into the loop, so it applies to this pass and to every
        later one until it is cleared.

        `source_leads` -- the leads of a draft of a pool of Discovery v2, by the
        address of each source, read by the facade before the lock (step DS-3.7):
        the editor and the fact-checker get them again, as the author did, and
        the prompt log and the review keep at most 300 characters of one (I-D7).
        """
        row = self.db.conn.execute(
            """
            SELECT body_ru, body_en, source_links_json, metadata_json
            FROM post_drafts
            WHERE draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")

        try:
            metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
        except json.JSONDecodeError:
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}

        if not self.settings.editorial_review_enabled:
            raise ValueError(
                "editorial review is disabled: set EDITORIAL_REVIEW_ENABLED=true to run extra cycles"
            )
        provider = self.generator.resolve_review_provider()
        if provider not in LLM_TEXT_PROVIDERS:
            # The offline provider has no critic, so the loop would return the text
            # untouched and the moderator would read that as a review that passed.
            raise ValueError(
                f"editorial review needs a DeepSeek or GigaChat provider; current is '{provider}'"
            )

        stored_body = str(row["body_ru"] or "")
        if not stored_body.strip():
            raise ValueError("draft has no Russian text to review")

        topic = str(metadata.get("topic") or self.topic_for_date())
        # A draft stored with the fallback name over its real title -- what the
        # old split of a lowercase headline left -- takes the title back before
        # the editor reads it; any other first line, a moderator's own
        # included, stays as it is (`headline-title-case-v1`).
        body = restore_orphaned_title(
            stored_body,
            str(metadata.get("topic_label") or self.generator.topic_label(topic)),
            fallback_title=self.generator.fallback_post_title(topic),
        )
        source_links = resolve_source_links_json(self.db, row["source_links_json"])

        self.generator.drain_prompt_logs()
        leads = dict(source_leads or {})
        frozen_length = from_metadata(metadata)
        stored_evidence = stored_source_digest(metadata)
        # The editor reads the text under the rubric it was written under, not
        # under whatever the plan calls that slug now: a renamed topic is a new
        # topic (`ContentGenerator.pinned_topic`). The length range is the one
        # the text was written to, for the same reason.
        with self.generator.pinned_topic(topic_snapshot(metadata)), self.generator.body_length_scope(
            frozen_length
        ):
            reviewed = self.generator.run_editorial_review(
                body,
                topic=topic,
                # The lines the draft was written and checked against; a draft of a
                # pool of Discovery v2 stored without them has its sources' leads
                # again (step DS-3.7); a draft with neither has its headlines only,
                # and its fact-check then reads absence as unverifiable, not as false.
                sources=stored_evidence
                or (
                    self.generator.source_digest_from_links(source_links, leads=leads, limit=AUTHOR_LEAD_MAX)
                    if leads
                    else self.generator.source_digest_from_links(source_links)
                ),
                headlines_only=stored_evidence is None and not leads,
                max_rounds=rounds,
                moderator_notes=metadata.get(TEXT_GUIDANCE_METADATA_KEY),
                entry_author="stored_text",
                # The sheet the draft was written with: its context reaches the
                # reviser and the fact-checker again (`post-knowledge-sheet-v1`).
                knowledge=knowledge_from_metadata(metadata),
            )
        review = self.generator.last_editorial_review
        new_logs = self.generator.drain_prompt_logs()
        if leads:
            new_logs = clip_source_runs(new_logs, leads.values())
            review = clip_source_runs(review, leads.values())

        merge_prompt_logs(metadata, new_logs)

        if not review.get("enabled"):
            detail = str(review.get("error") or "the editor returned no readable verdict")
            metadata["editorial_review_error"] = detail
            self.db.conn.execute(
                "UPDATE post_drafts SET metadata_json = ? WHERE draft_id = ?",
                (json.dumps(metadata, ensure_ascii=False), draft_id),
            )
            self.db.conn.commit()
            raise ValueError(f"editorial review failed: {detail}")

        with self.generator.body_length_scope(frozen_length):
            new_body = self.generator.finalize_reviewed_body(reviewed)
        body_changed = new_body.strip() != stored_body.strip()
        metadata.update(editorial_review_metadata(review))
        # How much work this material has had in total, across every manual request.
        # `editorial_review_rounds` is the last run alone and would keep resetting.
        previous_cycles = 0
        try:
            previous_cycles = int(str(metadata.get("editorial_review_manual_cycles") or 0))
        except ValueError:
            previous_cycles = 0
        metadata["editorial_review_manual_cycles"] = str(previous_cycles + int(review.get("rounds") or 0))

        self.db.conn.execute(
            "UPDATE post_drafts SET body_ru = ?, metadata_json = ? WHERE draft_id = ?",
            (new_body, json.dumps(metadata, ensure_ascii=False), draft_id),
        )
        self.db.conn.execute(
            "UPDATE published_posts SET body_ru = ? WHERE draft_id = ?",
            (new_body, draft_id),
        )
        self.db.conn.commit()

        translation_error = ""
        if body_changed:
            try:
                self._apply_draft_translation(draft_id, force=True)
            except ValueError as exc:
                # The Russian edition is already reviewed and stored; losing the
                # translation must not undo that. The previous English text stays in
                # place and the moderator is told it is now behind.
                translation_error = str(exc)

        return {
            "draft_id": draft_id,
            "body_ru": new_body,
            "body_changed": body_changed,
            "rounds": int(review.get("rounds") or 0),
            "verdict": str(review.get("verdict") or ""),
            "ready": bool(review.get("ready")),
            "fact_check_ran": bool(review.get("fact_check_ran")),
            "revisions_applied": int(review.get("revisions_applied") or 0),
            "translation_error": translation_error,
        }

    @generating_for("draft_id")
    @usage_scoped("edit")
    @job_tracked("edit_apply", key="draft_id", stages=_edit_stages, rounds="rounds")
    @synchronized
    def edit_draft(
        self,
        draft_id: str,
        request_id: str,
        actor: str,
        *,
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
        """Moderator corrections to a draft, in one atomic save.

        Four kinds of correction, deliberately in one call rather than four
        endpoints: they are one editorial decision, and a moderator who rewrites
        a paragraph *and* asks for a new cover means the cover to be generated
        from the rewritten text. Split across calls, the order would be theirs to
        get right, and getting it wrong would be silent.

        - `body_ru` / `body_en` replace the text outright. A human wrote it, so it
          is stored verbatim: no length enforcement, no structure repair, no
          rewrite. `enforce_body_length()` pads a short body with a canned
          paragraph, which is exactly what a moderator editing by hand does not
          want done to their words.
        - `text_guidance` is a recommendation for the author/editor/fact-check
          loop, `image_guidance` one for the art director, and `image_prompt` a
          finished prompt that replaces the art director entirely. All three are
          stored on the draft and keep applying to later runs until cleared, so
          `""` withdraws one and `None` leaves it as it is.
        - `run_review` sends the result through the loop; `regenerate_image`
          rebuilds the cover. Both read the instructions just saved.

        The text is committed before either of those runs, and a failure in
        either is reported rather than raised: the moderator's own words are
        already saved, and losing them because a provider was down would be the
        worse outcome. The caller sees `review_error` / `image_error` and can
        retry the generation alone.
        """

        if rounds < 1 or rounds > MAX_MANUAL_REVIEW_ROUNDS:
            raise ValueError(
                f"review rounds must be between 1 and {MAX_MANUAL_REVIEW_ROUNDS}"
            )

        existing = event_for_request(self.db, request_id)
        if existing is not None:
            return self._draft_edit_result(existing["draft_id"])

        row = self.db.conn.execute(
            """
            SELECT state, body_ru, body_en, metadata_json
            FROM post_drafts
            WHERE draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        current = normalize_state(row["state"])
        if "edit" not in actions_for_state(current):
            raise ValueError(f"action 'edit' is unavailable for status '{current}'")

        try:
            metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
        except json.JSONDecodeError:
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}

        text_guidance = clean_moderator_note(text_guidance, field="text_guidance")
        image_guidance = clean_moderator_note(image_guidance, field="image_guidance")
        image_prompt = clean_moderator_note(image_prompt, field="image_prompt")

        stored_ru = str(row["body_ru"] or "")
        stored_en = str(row["body_en"] or "")
        # A body is never legitimately empty, so a blank field can only mean "I am
        # not editing this one" -- unlike a recommendation, where blank is how a
        # moderator takes one back.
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
            # The stored verdict was passed on a text that no longer exists.
            # Leaving it would show the moderator an approval of someone else's
            # words next to their own.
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
            UPDATE post_drafts
            SET body_ru = ?, body_en = ?, metadata_json = ?
            WHERE draft_id = ?
            """,
            (final_ru, final_en, json.dumps(metadata, ensure_ascii=False), draft_id),
        )
        # A published material carries a copy of the text, so an edit that does not
        # follow it there would leave the site showing the version the moderator
        # just replaced. Every other text-changing path in this service does the
        # same.
        self.db.conn.execute(
            "UPDATE published_posts SET body_ru = ?, body_en = ? WHERE draft_id = ?",
            (final_ru, final_en, draft_id),
        )
        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (draft_id, request_id, "edit", actor, comment_text, utc_now_naive().isoformat()),
        )
        self.db.conn.commit()

        review: dict[str, object] | None = None
        review_error = ""
        translation_error = ""
        image_error = ""

        if run_review:
            try:
                review = self._apply_draft_review(draft_id, rounds=rounds)
                translation_error = str(review.get("translation_error") or "")
            except ValueError as exc:
                review_error = str(exc)
        elif body_changed and not translation_edited:
            # The English edition now translates a text that is gone. Rebuilding it
            # is best effort: the Russian edition is the source of truth and is
            # already saved, so a translation failure downgrades the post to
            # "English is behind" rather than undoing the edit.
            try:
                self._apply_draft_translation(draft_id, force=True)
            except ValueError as exc:
                translation_error = str(exc)

        if regenerate_image:
            try:
                self.covers.apply_draft_cover(draft_id, force=True)
            except ValueError as exc:
                image_error = str(exc)

        result = self._draft_edit_result(draft_id)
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

    def _draft_edit_result(self, draft_id: str) -> dict[str, object]:
        """The draft as the edit form should redraw it after a save."""

        row = self.db.conn.execute(
            """
            SELECT state, body_ru, body_en, image_url, metadata_json
            FROM post_drafts
            WHERE draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        try:
            metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
        except json.JSONDecodeError:
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        return {
            "draft_id": draft_id,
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

    @generating_for("draft_id")
    @usage_scoped("review")
    @job_tracked("review", key="draft_id", stages=STAGES_REVIEW, rounds="rounds")
    @synchronized
    def review_draft_again(
        self,
        draft_id: str,
        request_id: str,
        actor: str,
        rounds: int,
        comment_text: str | None = None,
        source_leads: Mapping[str, str] | None = None,
    ) -> dict[str, object]:
        """Extra editorial cycles asked for by a moderator on a finished post.

        `source_leads` -- a draft of a pool's leads, read by the facade with no
        lock held (step DS-3.7): this method holds `db.lock` throughout.
        """
        if rounds < 1 or rounds > MAX_MANUAL_REVIEW_ROUNDS:
            raise ValueError(
                f"review rounds must be between 1 and {MAX_MANUAL_REVIEW_ROUNDS}"
            )

        existing = event_for_request(self.db, request_id)
        if existing is not None:
            row = self.db.conn.execute(
                "SELECT state, body_ru, metadata_json FROM post_drafts WHERE draft_id = ?",
                (existing["draft_id"],),
            ).fetchone()
            if row is None:
                raise ValueError("draft not found")
            try:
                stored = json.loads(row["metadata_json"] or "{}")
            except json.JSONDecodeError:
                stored = {}
            return {
                "draft_id": existing["draft_id"],
                "state": row["state"],
                "body_ru": row["body_ru"] or "",
                "body_changed": False,
                "rounds": int(str(stored.get("editorial_review_rounds") or 0) or 0),
                "verdict": str(stored.get("editorial_review_verdict") or ""),
                "ready": str(stored.get("editorial_review_ready") or "") == "true",
                "fact_check_ran": False,
                "revisions_applied": 0,
                "translation_error": "",
            }

        row = self.db.conn.execute(
            "SELECT state FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        current = normalize_state(row["state"])
        if "review" not in actions_for_state(current):
            raise ValueError(f"action 'review' is unavailable for status '{current}'")

        result = self._apply_draft_review(draft_id, rounds=rounds, source_leads=source_leads)
        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (
                draft_id,
                request_id,
                "review",
                actor,
                comment_text,
                utc_now_naive().isoformat(),
            ),
        )
        self.db.conn.commit()
        return {**result, "state": current}

    @generating_for("draft_id")
    @usage_scoped("regenerate_translation")
    @job_tracked("regenerate_translation", key="draft_id", stages=STAGES_REGENERATE_TRANSLATION)
    @synchronized
    def regenerate_draft_translation(
        self,
        draft_id: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str]:
        """Replace only the English edition; `body_ru`, cover and sources stay put."""
        existing = event_for_request(self.db, request_id)
        if existing is not None:
            row = self.db.conn.execute(
                "SELECT state, body_en FROM post_drafts WHERE draft_id = ?",
                (existing["draft_id"],),
            ).fetchone()
            if row is None:
                raise ValueError("draft not found")
            return {
                "draft_id": existing["draft_id"],
                "state": row["state"],
                "body_en": row["body_en"] or "",
            }

        row = self.db.conn.execute(
            "SELECT state FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        current = normalize_state(row["state"])
        if "regenerate_translation" not in actions_for_state(current):
            raise ValueError(
                f"action 'regenerate_translation' is unavailable for status '{current}'"
            )

        body_en = self._apply_draft_translation(draft_id, force=True)
        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (
                draft_id,
                request_id,
                "regenerate_translation",
                actor,
                comment_text,
                utc_now_naive().isoformat(),
            ),
        )
        self.db.conn.commit()
        return {"draft_id": draft_id, "state": current, "body_en": body_en}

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
        if state == "awaiting_moderation" and utc_now_naive() > deadline:
            next_state = transition_state("awaiting_moderation", "expired_sla")
            self.draft_store.set_state(draft_id, next_state, skip_reason="moderation SLA expired")
            return next_state
        return state

    @synchronized
    def due_moderation_reminders(self, now: datetime | None = None) -> list[tuple[str, int]]:
        now = now or utc_now_naive()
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

    @generating_for("draft_id", budget=False)
    @usage_scoped("moderate")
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

    @generating_for("draft_id", budget=False)
    @usage_scoped("moderate")
    def moderate_with_result(
        self,
        draft_id: str,
        request_id: str,
        action: str,
        actor: str,
        comment_text: str | None = None,
        *,
        pool_without: frozenset[str] = frozenset(),
    ) -> dict[str, str | None]:
        """Apply a moderator's decision; `regenerate` writes a new version of the day.

        The state changes run under `db.lock` as one unit. A regeneration is a
        whole day's generation -- source fetch, 5-13 model calls, a cover -- so
        it runs between two locked parts: the checks, then the record. The
        parent draft is superseded only once the replacement exists.
        `pool_without` -- «Перегенерировать без отмеченных» of a draft of a pool
        (step DS-4.2): the addresses the new version leaves out.
        """
        if action != "regenerate":
            return self._moderate_locked(draft_id, request_id, action, actor, comment_text)
        checked = self._moderate_locked(draft_id, request_id, action, actor, comment_text)
        if "state" in checked:
            return checked  # an already answered request_id
        with job_progress(
            self.jobs, "regenerate", draft_id, STAGES_GENERATE,
            provider=self.generator.resolve_content_provider(),
            rounds=self.settings.editorial_review_max_rounds,
        ):
            return self._moderate_regenerate(draft_id, request_id, action, actor, comment_text, checked, pool_without)

    def _moderate_regenerate(
        self,
        draft_id: str,
        request_id: str,
        action: str,
        actor: str,
        comment_text: str | None,
        checked: dict[str, Any],
        pool_without: frozenset[str] = frozenset(),
    ) -> dict[str, str | None]:
        new_draft = None
        run_id = str(checked.get("discovery_run_id") or "")
        if run_id and self.regenerate_from_pool is not None:
            # The same pool, no new search (step DS-3.7, COST-02); `None` -- the owner
            # is not in `live`, or their fallback is v1 and the pool is gone (U-3).
            owner_account_id = self.draft_store.owner_of(draft_id)
            target_date = str(checked["target_date"])
            new_draft = self.regenerate_from_pool(
                run_id=run_id,
                owner_account_id=owner_account_id,
                scheduled_post_date=target_date,
                parent_draft_id=draft_id,
                regenerate_attempts=int(str(checked["attempts"])) + 1,
                moderation_deadline_at=utc_now_naive() + timedelta(minutes=self.settings.moderation_sla_minutes),
                moderation_deadline_floor=self.deadline_floor(target_date, owner_account_id),
                fallback_image_url=self.draft_store.cover_url(draft_id),
                fallback_body_en=self.draft_store.translation(draft_id),
                topic_snapshot=checked.get("topic_snapshot"),
                without=pool_without,
            )
        if new_draft is None and pool_without:
            # «Без отмеченных» is a version of the pool or nothing: a pool gone
            # meanwhile, or the owner out of `live`, writes no version of v1 that
            # would bring the marked sources' corpus back.
            raise ValueError(POOL_GONE_DETAIL)
        if new_draft is None:
            new_draft = self._regenerate_from_sources(
                scheduled_post_date=str(checked["target_date"]),
                topic=str(checked["topic"]),
                parent_draft_id=draft_id,
                regenerate_attempts=int(str(checked["attempts"])) + 1,
                topic_snapshot=checked.get("topic_snapshot"),
            )
        return self._record_regeneration_locked(draft_id, new_draft, request_id, actor, comment_text)

    @synchronized
    def _record_regeneration_locked(
        self, draft_id: str, new_draft: Draft, request_id: str, actor: str, comment_text: str | None
    ) -> dict[str, str | None]:
        self.draft_store.supersede(draft_id)
        self.surfaces.request_auto_adaptation(ENTITY_POST, new_draft.draft_id, actor=actor)
        record_moderation_event(self.db, draft_id, request_id, "regenerate", actor, comment_text)
        self.db.conn.commit()
        return {"state": self.draft_store.state(new_draft.draft_id), "effective_draft_id": new_draft.draft_id}

    @synchronized
    def _moderate_locked(
        self,
        draft_id: str,
        request_id: str,
        action: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, Any]:
        existing = event_for_request(self.db, request_id)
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
                   source_links_json, metadata_json, scheduled_post_date, created_at
            FROM post_drafts
            WHERE draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        current = normalize_state(row["state"])

        # Soft SLA: mark expired, but do not block moderator from continuing the cycle.
        if current == "awaiting_moderation":
            deadline = datetime.fromisoformat(row["moderation_deadline_at"])
            if utc_now_naive() > deadline:
                current = self.moderation_deadline_action(draft_id)

        same_state = {
            "approve": "approved",
            "reject": "rejected",
            "reopen": "awaiting_moderation",
        }
        if same_state.get(action) == current:
            raise ValueError(f"publication is already in status '{current}'")
        if action not in actions_for_state(current):
            raise ValueError(f"action '{action}' is unavailable for status '{current}'")

        effective_draft_id = draft_id
        if action == "approve":
            # Level P first (step DS-4.4b, I-D10): a source on an address a
            # register excludes, or a doubtful match of a name the
            # administrator has not decided, keeps the draft where it is,
            # before the cover an approval may still pay for.
            level = self.post_level()
            if level is not None:
                mention_check.ensure_approvable(self.db, level, ENTITY_POST, draft_id)
            if self.settings.image_required:
                self.ensure_image(draft_id)
            if current == "expired_sla":
                current = transition_state(current, "awaiting_moderation")
                self.draft_store.set_state(draft_id, current)
            target = transition_state(current, "approved")
            self.draft_store.set_state(draft_id, target)
        elif action == "reject":
            if current == "expired_sla":
                current = transition_state(current, "awaiting_moderation")
                self.draft_store.set_state(draft_id, current)
            target = transition_state(current, "rejected")
            self.draft_store.set_state(draft_id, target, skip_reason="rejected")
        elif action == "reopen":
            target = transition_state(current, "awaiting_moderation")
            self.draft_store.set_state(
                draft_id,
                target,
                skip_reason=None,
                refresh_deadline=True,
                update_skip_reason=True,
            )
        elif action == "regenerate":
            # Only the inputs of the generation are decided here; the generation
            # itself runs in `moderate_with_result`, outside this lock.
            metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
            publication = self.db.conn.execute(
                "SELECT post_date FROM published_posts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            target_date = row["scheduled_post_date"] or (
                publication["post_date"] if publication is not None else None
            )
            if not target_date:
                created_at = datetime.fromisoformat(row["created_at"])
                if created_at.tzinfo is None:
                    created_at = created_at.replace(tzinfo=UTC)
                target_date = created_at.astimezone(ZoneInfo(self.settings.timezone)).date().isoformat()
            topic = str(metadata.get("topic") or self.topic_for_date(target_date))
            return {
                "target_date": str(target_date),
                "topic": topic,
                "attempts": str(int(row["regenerate_attempts"])),
                # The new version is written under the rubric of the one it
                # replaces, even if the plan has renamed or dropped it since.
                "topic_snapshot": topic_snapshot(metadata),
                # A draft of a pool of Discovery v2 regenerates from it (step DS-3.7).
                "discovery_run_id": str(metadata.get(META_RUN) or ""),
            }
        else:
            raise ValueError("unsupported action")

        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (draft_id, request_id, action, actor, comment_text, utc_now_naive().isoformat()),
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
        scheduled_post_date: str,
        topic: str,
        parent_draft_id: str,
        regenerate_attempts: int,
        topic_snapshot: TopicSnapshot | None = None,
    ) -> Draft:
        target_date = date.fromisoformat(scheduled_post_date)
        local_tz = ZoneInfo(self.settings.timezone)
        normalized_rows = self.db.conn.execute(
            """
            SELECT source_name, title, canonical_url AS url, language, published_at
            FROM news_normalized
            ORDER BY quality_score DESC, id DESC
            """
        ).fetchall()
        corpus: list[RawNewsItem] = []
        for item in normalized_rows:
            published_at = datetime.fromisoformat(item["published_at"])
            if published_at.tzinfo is None:
                # Source timestamps are persisted as naive UTC for compatibility
                # with the rest of the SQLite schema.
                published_at = published_at.replace(tzinfo=UTC)
            local_published_at = published_at.astimezone(local_tz)
            if local_published_at.date() != target_date:
                continue
            language = "ru" if item["language"] == "ru" else "en"
            corpus.append(
                RawNewsItem(
                    source_name=item["source_name"],
                    title=item["title"],
                    url=item["url"],
                    language=language,
                    published_at=local_published_at.replace(tzinfo=None),
                )
            )
        if not corpus:
            raw_rows = self.db.conn.execute(
                """
                SELECT source_name, title, url, language, published_at
                FROM news_raw
                ORDER BY id DESC
                """
            ).fetchall()
            for item in raw_rows:
                published_at = datetime.fromisoformat(item["published_at"])
                if published_at.tzinfo is None:
                    published_at = published_at.replace(tzinfo=UTC)
                local_published_at = published_at.astimezone(local_tz)
                if local_published_at.date() != target_date:
                    continue
                language = "ru" if item["language"] == "ru" else "en"
                corpus.append(
                    RawNewsItem(
                        source_name=item["source_name"],
                        title=item["title"],
                        url=item["url"],
                        language=language,
                        published_at=local_published_at.replace(tzinfo=None),
                    )
                )
        if not corpus:
            raise ValueError(
                f"cannot regenerate: news corpus is empty for {scheduled_post_date} "
                f"in timezone {self.settings.timezone}"
            )
        fallback_image_url = self.draft_store.cover_url(parent_draft_id)
        fallback_body_en = self.draft_store.translation(parent_draft_id)
        # The new version belongs to whoever the old one belonged to, not to
        # whoever pressed regenerate: an administrator working on a moderator's
        # material does not take it over, the spend of the run stays on that
        # moderator, and the review window ends at *their* publication moment.
        owner_account_id = self.draft_store.owner_of(parent_draft_id)
        # And it is written to the length range of the version it replaces: a
        # regeneration is another attempt at the same material.
        with self.generator.body_length_scope(self._frozen_body_length(parent_draft_id)):
            return self._ingest_regenerated(
                corpus,
                scheduled_post_date=scheduled_post_date,
                topic=topic,
                owner_account_id=owner_account_id,
                parent_draft_id=parent_draft_id,
                regenerate_attempts=regenerate_attempts,
                fallback_image_url=fallback_image_url,
                fallback_body_en=fallback_body_en,
                topic_snapshot=topic_snapshot,
            )

    def _frozen_body_length(self, draft_id: str) -> BodyLength | None:
        """The length range a stored draft was written to; `None` for older drafts."""
        row = self.db.conn.execute(
            "SELECT metadata_json FROM post_drafts WHERE draft_id = ?", (draft_id,)
        ).fetchone()
        if row is None or not row["metadata_json"]:
            return None
        try:
            metadata = json.loads(row["metadata_json"])
        except json.JSONDecodeError:
            return None
        return from_metadata(metadata) if isinstance(metadata, dict) else None

    def _ingest_regenerated(
        self,
        corpus: list[RawNewsItem],
        *,
        scheduled_post_date: str,
        topic: str,
        owner_account_id: str | None,
        parent_draft_id: str,
        regenerate_attempts: int,
        fallback_image_url: str | None,
        fallback_body_en: str | None,
        topic_snapshot: TopicSnapshot | None,
    ) -> Draft:
        return self.ingest(
            corpus,
            scheduled_post_date=scheduled_post_date,
            topic=topic,
            source_warnings=[],
            owner_account_id=owner_account_id,
            parent_draft_id=parent_draft_id,
            regenerate_attempts=regenerate_attempts,
            moderation_deadline_at=utc_now_naive()
            + timedelta(minutes=self.settings.moderation_sla_minutes),
            moderation_deadline_floor=self.deadline_floor(scheduled_post_date, owner_account_id),
            extra_metadata={"regenerated_from": parent_draft_id},
            persist_raw_items=False,
            fallback_image_url=fallback_image_url,
            fallback_body_en=fallback_body_en,
            topic_snapshot=topic_snapshot,
        )

    @synchronized
    def select_draft_cover(
        self,
        draft_id: str,
        image_id: int,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str]:
        """Put a cover the post already has back in force.

        Regenerating is destructive in the only way that matters to a moderator:
        the previous cover stops being the one on the post, and the only way back
        used to be to roll the dice until something as good came out. The bytes
        never went anywhere -- `post_image_links` has kept every cover the post
        was given -- so switching between them is a pointer move, not a
        generation, and it costs no provider call.

        Only a cover in *this* post's history can be chosen. The link is the
        authorisation boundary: an id alone would otherwise let any image in the
        database be pinned to any post.
        """

        existing = event_for_request(self.db, request_id)
        if existing is not None:
            row = self.db.conn.execute(
                "SELECT state, image_url FROM post_drafts WHERE draft_id = ?",
                (existing["draft_id"],),
            ).fetchone()
            if row is None:
                raise ValueError("draft not found")
            return {
                "draft_id": existing["draft_id"],
                "state": row["state"],
                "image_url": row["image_url"] or "",
            }

        row = self.db.conn.execute(
            "SELECT state, metadata_json FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        current = normalize_state(row["state"])
        if "select_image" not in actions_for_state(current):
            raise ValueError(f"action 'select_image' is unavailable for status '{current}'")

        link = self.db.image_link_for_owner(image_id, IMAGE_OWNER_DRAFT, draft_id)
        if link is None:
            raise ValueError("image is not in this post's cover history")

        try:
            metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
        except json.JSONDecodeError:
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}

        image_url = f"/api/images/{image_id}"
        # The prompt, its source and the provider describe the cover in force, and
        # the provider also feeds the public credit line -- so all three follow the
        # selection, or the byline would credit whoever made the cover that was
        # just replaced. A backfilled row knows none of them; then the stored
        # values stay, because an empty string is not a better answer than a stale
        # one that at least came from a real generation.
        if link["image_prompt"]:
            metadata["image_prompt"] = str(link["image_prompt"])
        if link["prompt_source"]:
            metadata["image_prompt_source"] = str(link["prompt_source"])
        if link["provider"]:
            metadata["image_provider"] = str(link["provider"])
        # A post with a cover its moderator chose has no outstanding image
        # problem, and it is no longer wearing an automatic fallback -- even when
        # the cover they chose is the one that was inherited, because choosing it
        # is what the fallback marker denies happened.
        metadata.pop("image_generation_error", None)
        metadata.pop("image_fallback", None)
        metadata.pop("image_inherited_from", None)
        metadata["image_selected_at"] = utc_now_naive().isoformat()
        metadata["image_selected_by"] = actor

        self.db.conn.execute(
            "UPDATE post_drafts SET image_url = ?, metadata_json = ? WHERE draft_id = ?",
            (image_url, json.dumps(metadata, ensure_ascii=False), draft_id),
        )
        # A published post carries its own copy of the cover reference, so the
        # site would otherwise keep showing the one the moderator just rejected.
        self.db.conn.execute(
            "UPDATE published_posts SET image_url = ? WHERE draft_id = ?",
            (image_url, draft_id),
        )
        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (
                draft_id,
                request_id,
                "select_image",
                actor,
                comment_text,
                utc_now_naive().isoformat(),
            ),
        )
        self.db.conn.commit()
        return {"draft_id": draft_id, "state": current, "image_url": image_url}
