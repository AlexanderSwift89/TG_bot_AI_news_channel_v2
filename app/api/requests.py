"""Request bodies of the moderation routes, shared by the draft and digest routers.

Moved out of `app.moderation_api` unchanged so a router module can import them
without importing the application module that mounts it.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.service import MAX_MANUAL_BODY_CHARS, MAX_MANUAL_REVIEW_ROUNDS, MAX_MODERATOR_NOTE_CHARS


class ModerationActionRequest(BaseModel):
    request_id: str | None = None
    comment_text: str | None = None


class GenerateDraftRequest(BaseModel):
    allow_skipped_day: bool = False


class ModerationRequest(BaseModel):
    draft_id: str = Field(min_length=1)
    request_id: str = Field(min_length=1)
    action: str = Field(pattern="^(approve|reject|regenerate|reopen)$")
    comment_text: str | None = None


class PublishRequest(BaseModel):
    draft_id: str = Field(min_length=1)
    post_date: str | None = None


class PublishNowRequest(BaseModel):
    post_date: str | None = None


class UnpublishRequest(BaseModel):
    request_id: str | None = None
    comment_text: str | None = None


class SchedulePublicationRequest(BaseModel):
    """Moderator-chosen publication moment for an approved post.

    `publish_at` is a local wall-clock value in the service `TIMEZONE`, exactly as the
    `datetime-local` control in the console produces it (`YYYY-MM-DDTHH:MM`). Sending an
    explicit UTC offset is also accepted.
    """

    publish_at: str = Field(min_length=10, max_length=40)
    request_id: str | None = None
    comment_text: str | None = None


class ReviewAgainRequest(ModerationActionRequest):
    """Extra editorial cycles a moderator orders for a finished post.

    One `rounds` is one author/editor pass, with the fact-checker joining when the
    editor doubts the sourcing -- the same loop that runs during generation.
    """

    rounds: int = Field(default=1, ge=1, le=MAX_MANUAL_REVIEW_ROUNDS)


class SelectCoverRequest(ModerationActionRequest):
    """Which of the post's existing covers to put back in force.

    `image_id` comes from that post's own cover history. It is checked against
    the history rather than trusted, so this field cannot pin an arbitrary image
    to a post -- see `Database.image_link_for_owner`.
    """

    image_id: int = Field(ge=1)


class DraftEditRequest(ModerationActionRequest):
    """Moderator corrections to a draft, sent as one save.

    Two different meanings of "empty" live in this payload, and the difference is
    deliberate. A body is never legitimately empty, so a blank `body_ru` or
    `body_en` means "I am not editing this field" -- which is what a form with a
    prefilled textarea sends when the reader did not touch it. A recommendation
    *can* be empty, and blank is the only way to withdraw one; `null` leaves the
    stored instruction alone.

    `run_review` sends the saved text through the author/editor/fact-check loop,
    and `regenerate_image` rebuilds the cover. Both run after the text is stored,
    so both see the corrections and the instructions from this same request.
    """

    body_ru: str | None = Field(default=None, max_length=MAX_MANUAL_BODY_CHARS)
    body_en: str | None = Field(default=None, max_length=MAX_MANUAL_BODY_CHARS)
    text_guidance: str | None = Field(default=None, max_length=MAX_MODERATOR_NOTE_CHARS)
    image_guidance: str | None = Field(default=None, max_length=MAX_MODERATOR_NOTE_CHARS)
    image_prompt: str | None = Field(default=None, max_length=MAX_MODERATOR_NOTE_CHARS)
    run_review: bool = False
    rounds: int = Field(default=1, ge=1, le=MAX_MANUAL_REVIEW_ROUNDS)
    regenerate_image: bool = False
