from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, NotRequired, TypedDict

DraftState = Literal[
    "draft_created",
    "awaiting_moderation",
    "approved",
    "rejected",
    "expired_sla",
    "superseded",
    "published",
    "skipped",
]

Language = Literal["ru", "en"]


class SourceLink(TypedDict):
    """A source article of a post.

    `title` is always the original headline of the article. `title_en` is its
    English rendering and is present only when the original is not already in
    English, so the reader of the English edition can tell the two apart.
    `language` is the language of the article behind `url`, not of `title_en`.
    """

    title: str
    url: str
    title_en: NotRequired[str]
    language: NotRequired[Language]


@dataclass(slots=True)
class RawNewsItem:
    source_name: str
    title: str
    url: str
    language: Language
    published_at: datetime
    summary: str = ""


@dataclass(slots=True)
class NormalizedNewsItem:
    source_name: str
    title: str
    canonical_url: str
    dedup_signature: str
    language: Language
    quality_score: float
    published_at: datetime
    summary: str = ""


@dataclass(slots=True)
class Draft:
    draft_id: str
    state: DraftState
    body_ru: str
    body_en: str | None
    image_url: str | None
    source_links: list[SourceLink]
    created_at: datetime
    moderation_deadline_at: datetime
    regenerate_attempts: int = 0
    skip_reason: str | None = None
    metadata: dict[str, str] = field(default_factory=dict)
    scheduled_post_date: str | None = None
    # Moderator-chosen publication moment, as naive UTC. `None` means the draft
    # follows the calendar rule (PUBLISH_TIME) instead of a manual time.
    scheduled_publish_at: datetime | None = None
    parent_draft_id: str | None = None
    # The account whose desk this draft is on. `None` only for a draft built by
    # a caller that predates the owner model; the service fills it with the
    # administrator at the next start (`_adopt_ownerless_material`).
    owner_account_id: str | None = None
