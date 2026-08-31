from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, TypedDict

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
    title: str
    url: str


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
    parent_draft_id: str | None = None
