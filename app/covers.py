"""Covers: the bytes, their binding to the material they belong to, the history.

Moved out of `AINewsService` as written. Both kinds of material -- a daily
post, owned by its draft, and a weekly digest, owned by its week key -- go
through the same `owner_kind` / `owner_id` pair, which is what made this a
module of its own: `post_images` keeps the bytes by content hash, anonymous;
`post_image_links` says whose each cover is and what prompt produced it.

`apply_draft_cover` and `apply_digest_cover` call the image provider, so
they run under the service's generator lock (every caller holds it); the
writes take `db.lock` inside `Database`.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from typing import TYPE_CHECKING

from app.config import Settings
from app.content_generation import WEEKLY_DIGEST_TOPIC
from app.db import Database
from app.material import merge_prompt_logs, parse_metadata
from app.topic_plan import topic_snapshot
from app.usage_tracking import usage_owned

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.content_generation import ContentGenerator

# Standing moderator instructions for the cover, kept in `metadata_json` next
# to the text one (`app.service.TEXT_GUIDANCE_METADATA_KEY`). They outlive one
# action on purpose: an image prompt typed once applies to every later cover,
# until the moderator clears it.
IMAGE_GUIDANCE_METADATA_KEY = "moderator_image_guidance"
IMAGE_PROMPT_METADATA_KEY = "moderator_image_prompt"

# `post_image_links.owner_kind` values. A daily post is owned by its draft -- the
# publication shares the draft id, so both sides of one material resolve to the
# same history -- and a weekly digest by its week key.
IMAGE_OWNER_DRAFT = "draft"
IMAGE_OWNER_DIGEST = "digest"

# `post_image_links.prompt_source` for a cover a material did not commission.
# A regeneration whose image provider failed keeps its parent's cover, and that
# cover is genuinely the new draft's -- it is what readers will see under it --
# but it was not generated from its text. The binding is written either way, so
# the gallery can account for every cover a post displays; this value is what
# stops it from claiming the post's own text produced one of them.
IMAGE_PROMPT_SOURCE_INHERITED = "inherited"



class CoverStore:
    """Every cover a material has had, and the one it wears."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        generator: "ContentGenerator",
        *,
        default_topic: Callable[..., str],
    ) -> None:
        self.settings = settings
        self.db = db
        self.generator = generator
        # The topic of the day, for a draft whose metadata names none. Takes the
        # owner of that draft: two desks run different rubrics on one weekday,
        # and a cover drawn for the wrong rubric is a wrong picture.
        self.default_topic = default_topic

    def persist(
        self,
        image_url: str | None,
        *,
        owner_kind: str,
        owner_id: str,
    ) -> str | None:
        """Store a freshly generated cover and bind it to the material it is for.

        The generator hands back a `data:` URI because that is what a provider
        returns and because it has no business knowing about the database. This
        is the one place that decides where those bytes live, so every path --
        daily draft, digest, either regeneration -- stores them the same way, and
        it is therefore also the one place that can record *whose* cover this is.

        `post_images` is keyed by content hash and deliberately anonymous; the
        owner, the prompt and the provider go into `post_image_links`, which
        keeps the full history of covers a material has had rather than only the
        one its `image_url` currently points at.

        Anything that is not a `data:` URI passes through untouched: an already
        converted `/api/images/...` reference, an external URL, or `None` when
        generation failed. None of those are bytes this service produced, so
        none of them are linked.
        """

        if not image_url or not image_url.startswith("data:"):
            return image_url
        header, _, payload = image_url.partition(",")
        media_type = header[5:].split(";")[0] or "application/octet-stream"
        try:
            raw = base64.b64decode("".join(payload.split()), validate=True)
        except Exception:
            # Undecodable bytes are not a cover. Returning the value unchanged
            # keeps the existing failure path -- the caller still sees a string
            # and reports it -- rather than inventing a new one here.
            return image_url
        image_id = self.db.store_image(raw, media_type)
        self.db.link_image(
            image_id,
            owner_kind=owner_kind,
            owner_id=owner_id,
            image_prompt=self.generator.last_image_prompt,
            prompt_source=self.generator.last_image_prompt_source,
            provider=self.generator.last_image_provider,
        )
        return f"/api/images/{image_id}"

    def link_inherited(
        self,
        image_url: str | None,
        *,
        owner_kind: str,
        owner_id: str,
    ) -> None:
        """Bind a cover a material inherited rather than generated.

        Without this the gallery of a regenerated draft is empty while a cover is
        on screen under it -- the one state in which "every cover is bound to its
        post" stops being true. The prompt is copied from the binding those bytes
        already have, because the prompt describes the bytes; `prompt_source`
        says the draft inherited them rather than commissioning them.
        """

        if not image_url or not image_url.startswith("/api/images/"):
            return
        suffix = image_url.rsplit("/", 1)[-1]
        if not suffix.isdigit():
            return
        image_id = int(suffix)
        origin = self.db.image_origin(image_id)
        self.db.link_image(
            image_id,
            owner_kind=owner_kind,
            owner_id=owner_id,
            image_prompt=origin["image_prompt"] if origin is not None else None,
            prompt_source=IMAGE_PROMPT_SOURCE_INHERITED,
            provider=origin["provider"] if origin is not None else None,
        )

    def current_url(self, owner_kind: str, owner_id: str) -> str | None:
        """The cover a material is wearing right now, as the stored reference."""

        if owner_kind == IMAGE_OWNER_DIGEST:
            row = self.db.conn.execute(
                "SELECT image_url FROM weekly_summaries WHERE digest_id = ?",
                (owner_id,),
            ).fetchone()
        else:
            row = self.db.conn.execute(
                "SELECT image_url FROM post_drafts WHERE draft_id = ?",
                (owner_id,),
            ).fetchone()
        if row is None or not row["image_url"]:
            return None
        return str(row["image_url"])

    def history(self, owner_kind: str, owner_id: str) -> list[dict[str, object]]:
        """Every cover generated for one material, newest first.

        This is everything that was ever tried, with the prompt each attempt came
        from, and `is_current` marks the one the material is wearing. A moderator
        rejecting a cover reads the prompt to see what the generator was actually
        asked for -- the difference between rewriting the prompt and rolling the
        dice again -- and picks a better one from the same list instead of
        regenerating in the hope of getting the earlier one back.

        `is_current` is decided here rather than by comparing URLs in the console,
        because the console sees absolutised URLs and the rows store relative
        ones; a comparison across that boundary would silently stop matching the
        day `PUBLIC_API_BASE_URL` changes.
        """

        current = self.current_url(owner_kind, owner_id)
        return [
            {
                "image_id": int(row["image_id"]),
                "image_url": f"/api/images/{int(row['image_id'])}",
                "image_prompt": row["image_prompt"] or "",
                "prompt_source": row["prompt_source"] or "",
                "provider": row["provider"] or "",
                "media_type": row["media_type"],
                "byte_size": int(row["byte_size"] or 0),
                "created_at": row["created_at"],
                "is_current": f"/api/images/{int(row['image_id'])}" == current,
            }
            for row in self.db.images_for_owner(owner_kind, owner_id)
        ]

    @usage_owned(IMAGE_OWNER_DRAFT, "draft_id")
    def apply_draft_cover(self, draft_id: str, *, force: bool) -> str:
        """Generate a cover from the stored `body_ru` and persist it on the draft.

        With `force=False` an existing cover is kept as-is. With `force=True` the
        moderator asked for a new cover for unchanged text: the previous cover is
        replaced only when the provider returns a new one, so a provider failure
        never leaves the draft without an image.

        A moderator's recommendation for the cover and a hand-written image prompt
        are read from the draft's own metadata rather than passed in, so every
        route that regenerates a cover -- the button, an approval that repairs a
        missing one, a save from the edit form -- obeys them without having to
        remember to forward them.
        """
        row = self.db.conn.execute(
            """
            SELECT body_ru, image_url, metadata_json, owner_account_id
            FROM post_drafts
            WHERE draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        if row["image_url"] and not force:
            return str(row["image_url"])

        try:
            metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
        except json.JSONDecodeError:
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        topic = str(metadata.get("topic") or self.default_topic(None, row["owner_account_id"]))

        self.generator.drain_prompt_logs()
        # Drawn for the rubric the post was written under, not for whatever the
        # plan calls that slug now: a renamed topic is a new topic.
        with self.generator.pinned_topic(topic_snapshot(metadata)):
            generated = self.generator.generate_image(
                row["body_ru"],
                topic=topic,
                guidance=metadata.get(IMAGE_GUIDANCE_METADATA_KEY),
                prompt_override=metadata.get(IMAGE_PROMPT_METADATA_KEY),
            )
        image_url = self.persist(generated, owner_kind=IMAGE_OWNER_DRAFT, owner_id=draft_id)
        new_logs = self.generator.drain_prompt_logs()
        merge_prompt_logs(metadata, new_logs)
        metadata["image_provider"] = (
            self.generator.last_image_provider or self.generator.resolve_image_provider()
        )
        # The prompt that produced the cover in force, so the console can show it
        # beside the image without joining against the history table.
        if self.generator.last_image_prompt:
            metadata["image_prompt"] = self.generator.last_image_prompt
            metadata["image_prompt_source"] = self.generator.last_image_prompt_source or ""

        if not image_url:
            detail = self.generator.last_image_error or "unknown provider error"
            metadata["image_generation_error"] = detail
            self.db.conn.execute(
                "UPDATE post_drafts SET metadata_json = ? WHERE draft_id = ?",
                (json.dumps(metadata, ensure_ascii=False), draft_id),
            )
            self.db.conn.commit()
            raise ValueError(f"image generation failed: {detail}")

        metadata.pop("image_generation_error", None)
        # A freshly generated cover is no longer an inherited one.
        metadata.pop("image_fallback", None)
        metadata.pop("image_inherited_from", None)
        self.db.conn.execute(
            """
            UPDATE post_drafts
            SET image_url = ?, metadata_json = ?
            WHERE draft_id = ?
            """,
            (image_url, json.dumps(metadata, ensure_ascii=False), draft_id),
        )
        # Keep an existing publication of the same draft in sync with its cover.
        self.db.conn.execute(
            "UPDATE published_posts SET image_url = ? WHERE draft_id = ?",
            (image_url, draft_id),
        )
        self.db.conn.commit()
        return image_url

    @usage_owned(IMAGE_OWNER_DIGEST, "week_key")
    def apply_digest_cover(self, digest_id: str, *, force: bool) -> str:
        """Generate a cover from the stored digest text and persist it.

        Same contract as `apply_draft_cover`: `force=False` keeps an existing
        cover, `force=True` asks the provider for a new one and only replaces the
        stored URL when it answers. Standing image guidance and a hand-written
        prompt are read from this digest's metadata so every cover path -- the
        regenerate-image button, a save from the edit form -- obeys them.

        The digest is named by its key (`app/material.py::digest_material_key`),
        not by its week: a week has one digest per owner, and the cover is filed
        under the same key the row carries.
        """
        row = self.db.conn.execute(
            "SELECT body_ru, image_url, metadata_json FROM weekly_summaries WHERE digest_id = ?",
            (digest_id,),
        ).fetchone()
        if row is None:
            raise ValueError("digest not found")
        if row["image_url"] and not force:
            return str(row["image_url"])

        metadata = parse_metadata(row["metadata_json"])
        self.generator.drain_prompt_logs()
        image_url = self.persist(
            self.generator.generate_image(
                row["body_ru"],
                topic=WEEKLY_DIGEST_TOPIC,
                guidance=metadata.get(IMAGE_GUIDANCE_METADATA_KEY),
                prompt_override=metadata.get(IMAGE_PROMPT_METADATA_KEY),
            ),
            owner_kind=IMAGE_OWNER_DIGEST,
            owner_id=digest_id,
        )
        merge_prompt_logs(metadata, self.generator.drain_prompt_logs())
        metadata["image_provider"] = (
            self.generator.last_image_provider or self.generator.resolve_image_provider()
        )
        if self.generator.last_image_prompt:
            metadata["image_prompt"] = self.generator.last_image_prompt
            metadata["image_prompt_source"] = self.generator.last_image_prompt_source or ""
        if not image_url:
            detail = self.generator.last_image_error or "image provider returned no cover"
            metadata["image_generation_error"] = detail
            self.db.conn.execute(
                "UPDATE weekly_summaries SET metadata_json = ? WHERE digest_id = ?",
                (json.dumps(metadata, ensure_ascii=False), digest_id),
            )
            self.db.conn.commit()
            raise ValueError(f"digest image generation failed: {detail}")
        metadata.pop("image_generation_error", None)
        # A cover of its own replaces the one borrowed from a post of the week.
        metadata.pop("image_fallback", None)
        metadata.pop("image_inherited_from", None)
        self.db.conn.execute(
            "UPDATE weekly_summaries SET image_url = ?, metadata_json = ? WHERE digest_id = ?",
            (image_url, json.dumps(metadata, ensure_ascii=False), digest_id),
        )
        self.db.conn.commit()
        return image_url
