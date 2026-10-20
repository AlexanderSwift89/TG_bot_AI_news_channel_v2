"""Request bodies of the moderation routes, shared by the draft and digest routers.

Moved out of `app.moderation_api` unchanged so a router module can import them
without importing the application module that mounts it.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, Field, StrictBool, StrictInt, field_validator, model_validator

from app.auth_accounts import AccountError, normalize_email
from app.body_length import MAX_BODY_CHARS_CEILING, MIN_BODY_CHARS_FLOOR, MIN_BODY_LENGTH_GAP
from app.discovery.brief import ANSWER_MAX_CHARS, MAX_ANSWERS, SOURCE_MAX_CHARS
from app.discovery.disputes import COMMENT_MAX_CHARS as DISPUTE_COMMENT_MAX_CHARS
from app.discovery.feedback import NOTE_MAX_CHARS as FEEDBACK_NOTE_MAX_CHARS
from app.discovery.feedback import NOTE_WITHOUT_OTHER as FEEDBACK_NOTE_WITHOUT_OTHER
from app.discovery.feedback import REASON_OTHER as FEEDBACK_REASON_OTHER
from app.discovery.fetcher import MAX_URL_CHARS
from app.leads import (
    CLOSED_REASONS,
    INTERESTS,
    LANGUAGES,
    LEAD_STATUSES,
    UTM_KEY_PATTERN,
    UTM_MAX_KEYS,
    UTM_MAX_VALUE_LENGTH,
    UTM_SOURCES,
)
from app.service import MAX_MANUAL_BODY_CHARS, MAX_MANUAL_REVIEW_ROUNDS, MAX_MODERATOR_NOTE_CHARS

# Every free-text field the console sends has a bound here, not only a
# `maxlength` in the form (form-input-contracts-v1): each value is written
# under the one shared database lock. A moderator note is bounded like the
# edit form's recommendations; a request id is the console's own retry key
# (`web-surface-publish-all-<ms>` is under 40 characters).
MAX_REQUEST_ID_CHARS = 128
# A publication moment is `YYYY-MM-DDTHH:MM`, with an optional offset.
MAX_PUBLISH_AT_CHARS = 40


class ModerationActionRequest(BaseModel):
    request_id: str | None = Field(default=None, max_length=MAX_REQUEST_ID_CHARS)
    comment_text: str | None = Field(default=None, max_length=MAX_MODERATOR_NOTE_CHARS)


class BodyLengthRequest(BaseModel):
    """The article's length range «от и до», in characters (`post-body-length-range-v1`).

    Each bound is checked here against the owner's limits; that the two leave
    the author room between them is the service's rule, so its refusal comes
    back with a code (`body_length_invalid`).
    """

    min_chars: int = Field(ge=MIN_BODY_CHARS_FLOOR, le=MAX_BODY_CHARS_CEILING - MIN_BODY_LENGTH_GAP)
    max_chars: int = Field(ge=MIN_BODY_CHARS_FLOOR + MIN_BODY_LENGTH_GAP, le=MAX_BODY_CHARS_CEILING)


class GenerateDraftRequest(BaseModel):
    allow_skipped_day: bool = False
    # A one-off range for this run; with `remember_body_length` it becomes the
    # owner's range before the run starts.
    body_length: BodyLengthRequest | None = None
    remember_body_length: StrictBool = False


class ModerationRequest(BaseModel):
    draft_id: str = Field(min_length=1)
    request_id: str = Field(min_length=1, max_length=MAX_REQUEST_ID_CHARS)
    action: str = Field(pattern="^(approve|reject|regenerate|reopen)$")
    comment_text: str | None = Field(default=None, max_length=MAX_MODERATOR_NOTE_CHARS)


class PublishRequest(BaseModel):
    draft_id: str = Field(min_length=1)
    post_date: str | None = None


class PublishNowRequest(BaseModel):
    post_date: str | None = None


class UnpublishRequest(BaseModel):
    request_id: str | None = Field(default=None, max_length=MAX_REQUEST_ID_CHARS)
    comment_text: str | None = Field(default=None, max_length=MAX_MODERATOR_NOTE_CHARS)


class SchedulePublicationRequest(BaseModel):
    """Moderator-chosen publication moment for an approved post.

    `publish_at` is a local wall-clock value in the service `TIMEZONE`, exactly as the
    `datetime-local` control in the console produces it (`YYYY-MM-DDTHH:MM`). Sending an
    explicit UTC offset is also accepted.
    """

    publish_at: str = Field(min_length=10, max_length=MAX_PUBLISH_AT_CHARS)
    request_id: str | None = Field(default=None, max_length=MAX_REQUEST_ID_CHARS)
    comment_text: str | None = Field(default=None, max_length=MAX_MODERATOR_NOTE_CHARS)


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


class LeadRequest(BaseModel):
    """The landing page form (`POST /api/public/leads`).

    Four fields a person fills in (owner, 2026-09-25): first name and e-mail
    required, last name and phone optional. The rest is the page's: `interest`
    is the button that opened the form (`pilot` for «Записаться на пилот»,
    `other` for «Оставить заявку»), then the language and address of the page,
    the campaign, the consent and the version of the policy it was given to.

    Every limit here is the security control, not a style choice: each field
    lands in SQLite under the shared lock, and the endpoint is anonymous.
    `consent` must be literally true -- an unchecked box is a refused
    application, not a default. `website` is the honeypot: it is *not*
    validated as empty, because a bot that filled it must get the same 202 as
    everybody else (`app.leads.accept_lead`).
    """

    first_name: str = Field(min_length=1, max_length=80)
    last_name: str | None = Field(default=None, max_length=80)
    email: str = Field(min_length=3, max_length=320)
    phone: str | None = Field(default=None, max_length=40, pattern=r"^[+0-9()\s-]{6,40}$")
    interest: str = Field(default="other", pattern="^(" + "|".join(INTERESTS) + ")$")
    language: str = Field(default="ru", pattern="^(" + "|".join(LANGUAGES) + ")$")
    source_page: str | None = Field(default=None, max_length=120, pattern=r"^/")
    utm: dict[str, str] = Field(default_factory=dict)
    consent: Literal[True]
    consent_version: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    website: str = Field(default="", max_length=200)

    @field_validator("first_name")
    @classmethod
    def _first_name_is_not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("first name is required")
        return stripped

    @field_validator("last_name")
    @classmethod
    def _blank_last_name_is_none(cls, value: str | None) -> str | None:
        stripped = (value or "").strip()
        return stripped or None

    @field_validator("email")
    @classmethod
    def _valid_email(cls, value: str) -> str:
        try:
            return normalize_email(value)
        except AccountError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("utm")
    @classmethod
    def _valid_utm(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > UTM_MAX_KEYS:
            raise ValueError("too many utm keys")
        for key, item in value.items():
            if not UTM_KEY_PATTERN.match(key):
                raise ValueError(f"unexpected utm key: {key}")
            if len(item) > UTM_MAX_VALUE_LENGTH:
                raise ValueError(f"utm value is too long: {key}")
        source = value.get("utm_source")
        if source is not None and source not in UTM_SOURCES:
            raise ValueError("unknown utm_source")
        return value


class LeadStatusRequest(BaseModel):
    """The administrator's decision on a lead (`PATCH /api/admin/leads/{lead_id}`).

    Closing needs a reason -- that is what makes the funnel measurable -- and
    any other status drops it: a reopened lead is not "declined" any more.
    """

    status: str = Field(pattern="^(" + "|".join(LEAD_STATUSES) + ")$")
    closed_reason: str | None = Field(default=None, pattern="^(" + "|".join(CLOSED_REASONS) + ")$")
    admin_note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _reason_follows_status(self) -> LeadStatusRequest:
        if self.status == "closed" and self.closed_reason is None:
            raise ValueError("closing a lead needs a closed_reason")
        if self.status != "closed":
            self.closed_reason = None
        return self


class LandingSwitchRequest(BaseModel):
    """The administrator's switch of the «Для бизнеса» page (`PUT /api/admin/landing`).

    A JSON boolean and nothing else: a toggle that read "no" or 0 as a value
    would be a guess about what the console meant.
    """

    enabled: StrictBool


# --- Discovery v2: the brief of a topic, its disputes, the administrator's decisions -------------
#
# Step DS-1.7 (`app/api/discovery.py`). The service checks every field of a
# brief to its own limits and refuses with a code the console reads
# (`brief_invalid`); the bounds here only keep a body from growing without
# end under the shared lock -- each is twice what the service accepts.

BRIEF_LEVEL_PATTERN = r"^(niche|topic)$"
BRIEF_FIELDS_MAX_BYTES = 64 * 1024


class BriefParseRequest(BaseModel):
    """The owner's words for the brief of the niche or of one rubric, and the answers to the card's questions."""

    level: str = Field(pattern=BRIEF_LEVEL_PATTERN)
    topic_slug: str | None = Field(default=None, max_length=64)
    source_text: str = Field(max_length=2 * SOURCE_MAX_CHARS)
    answers: list[str] = Field(default_factory=list, max_length=2 * MAX_ANSWERS)

    @field_validator("answers")
    @classmethod
    def _bounded_answers(cls, value: list[str]) -> list[str]:
        if any(len(answer) > 2 * ANSWER_MAX_CHARS for answer in value):
            raise ValueError("an answer is too long")
        return value


class BriefSaveRequest(BaseModel):
    """A version of a brief as the card leaves it: the words, the fields, how the card came to be."""

    level: str = Field(pattern=BRIEF_LEVEL_PATTERN)
    topic_slug: str | None = Field(default=None, max_length=64)
    source_text: str = Field(max_length=2 * SOURCE_MAX_CHARS)
    fields: dict[str, Any]
    parsed_by: str = Field(default="model", pattern=r"^(model|manual)$")
    # `backfill` is the platform's (R-D23), never the console's.
    origin: str = Field(default="parse", pattern=r"^(parse|edit|restore)$")

    @field_validator("fields")
    @classmethod
    def _bounded_fields(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(value, ensure_ascii=False)) > BRIEF_FIELDS_MAX_BYTES:
            raise ValueError("brief fields are too large")
        return value


class BriefDecisionRequest(BaseModel):
    """The administrator's decision on a version awaiting one (`BriefDesk.decide`)."""

    decision: str = Field(pattern=r"^(approve|reject|needs_changes)$")
    # Catalogue codes of approval conditions; `None` keeps the version's own.
    conditions: list[str] | None = Field(default=None, max_length=10)
    comment: str | None = Field(default=None, max_length=1000)


class DisputeRequest(BaseModel):
    """A moderator's dispute of a refusal, by the number the refusal showed (`new_decision_id`)."""

    decision_id: str = Field(pattern=r"^[0-9A-F]{10}$")
    comment: str | None = Field(default=None, max_length=DISPUTE_COMMENT_MAX_CHARS)


class DisputeDecisionRequest(BaseModel):
    """The administrator's answer to a dispute: «Отказ верен» or «Отказ ошибочен»."""

    decision: str = Field(pattern=r"^(uphold|overturn)$")
    comment: str | None = Field(default=None, max_length=1000)


class DiscoveryModeRequest(BaseModel):
    """An owner's stored mode of Discovery v2; a client's `live` acts as the shadow until `DISCOVERY_LIVE_ENABLED`."""

    mode: str = Field(pattern=r"^(off|shadow|live)$")


class DiscoverySwitchRequest(BaseModel):
    """The administrator's switch of new paid steps of v2 (`runtime_settings.discovery_enabled`)."""

    enabled: StrictBool


# The longest address the catalogue takes (`MAX_URL_CHARS` of the fetcher is
# twice this): a site with the path of its section, never a page of a query.
CATALOG_ADDRESS_MAX_CHARS = 2048


class CatalogSourceRequest(BaseModel):
    """«Добавить свой»: a site, or a section of it, for the topic's catalogue (`CatalogDesk.add_source`)."""

    address: str = Field(min_length=1, max_length=CATALOG_ADDRESS_MAX_CHARS)


class CatalogExcludeRequest(BaseModel):
    """«Исключить сайт»: from the topic, or from every topic of the niche (`CatalogDesk.exclude_site`)."""

    address: str = Field(min_length=1, max_length=CATALOG_ADDRESS_MAX_CHARS)
    scope: str = Field(default="topic", pattern=r"^(topic|niche)$")


class CatalogRebuildRequest(BaseModel):
    """A rebuild of the topic's catalogue at the price the window showed, in roubles (R-D21)."""

    price_rub: str = Field(pattern=r"^\d{1,6}(\.\d{1,6})?$")


class PublisherRefusalRequest(BaseModel):
    """A publisher's refusal (`/bot`): a site, or a section of it, and the letter it came by -- its sender and date or
    its number (`note`, required: a refusal is for every owner and only an edit of the database takes it back).
    `dry_run` -- what it would drop, counted, nothing changed (G-S2, finding I-4)."""

    address: str = Field(min_length=1, max_length=CATALOG_ADDRESS_MAX_CHARS)
    note: str = Field(min_length=1, max_length=1000)
    dry_run: bool = False


class ShadowLabelRequest(BaseModel):
    """The owner's mark of a source of the shadow's comparison (step DS-3.8b): the relevance of
    `docs/discovery/09-evaluation.md` §2.4 -- 2, 1 or 0 -- or `null` to clear it before the rating."""

    label: StrictInt | None = Field(ge=0, le=2)


class ShadowRatingRequest(BaseModel):
    """The owner's choice between the two lists of the comparison, by the side they were shown on: «А», «Б» or the same."""

    choice: str = Field(pattern=r"^(A|B|same)$")


# A source of a draft of a pool is named by its address as the draft links it:
# an address the fetcher took, so no longer than it takes one.
SOURCE_URL_MAX_CHARS = MAX_URL_CHARS


class SourceMarkRequest(BaseModel):
    """«Не по теме…» on a source of the owner's draft of a pool (step DS-4.2): one of FB-03's six reasons, and for
    «Другое…» the owner's words, 200 characters at most -- never with another reason."""

    url: str = Field(min_length=1, max_length=SOURCE_URL_MAX_CHARS)
    reason: Literal["off_topic", "outdated", "advertising", "duplicate", "unreliable", "other"]
    note: str | None = Field(default=None, max_length=FEEDBACK_NOTE_MAX_CHARS)

    @model_validator(mode="after")
    def _note_with_other_alone(self) -> SourceMarkRequest:
        words = " ".join((self.note or "").split())
        if words and self.reason != FEEDBACK_REASON_OTHER:
            raise ValueError(FEEDBACK_NOTE_WITHOUT_OTHER)
        self.note = words or None
        return self


class SourceExcludeRequest(BaseModel):
    """«Исключить сайт…» of a source of the owner's draft of a pool: from the run's topic, or every topic of the niche."""

    url: str = Field(min_length=1, max_length=SOURCE_URL_MAX_CHARS)
    scope: Literal["topic", "niche"] = "topic"


class SourceCatalogRequest(BaseModel):
    """«Добавить в каталог»: the site of a source of the owner's draft of a pool, for the run's topic."""

    url: str = Field(min_length=1, max_length=SOURCE_URL_MAX_CHARS)


class MentionDecisionRequest(BaseModel):
    """The administrator's answer to a doubtful match of a name in a material (level P, step DS-4.4b).

    `entry` -- the entry of the register, `register:entry_ref`, as the material's
    matches name it; `decision` -- «Это он/она — поставить пометку» (`mark`) or
    «Совпадение имён — без пометки» (`dismiss`).
    """

    entry: str = Field(min_length=3, max_length=200)
    decision: Literal["mark", "dismiss"]
