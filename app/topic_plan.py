"""Moderator-editable topic plan: the topic catalogue and the Mon-Fri schedule.

The plan is a single persistent revision, not a per-week document. One saved
revision governs every future week until a moderator edits it, so nothing has to
be re-approved on Monday. It lives under one `runtime_settings` key and is read
back through `parse_plan()`; while that key is absent the plan is derived from
`DAILY_TOPICS` / `TOPIC_KEYWORDS`, which keeps a fresh install behaving exactly
as it did before the plan existed.

This module deliberately knows nothing about the database or the API: it parses,
validates and answers questions about a plan, and the service layer owns storage.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - import cycle guard, typing only
    from app.config import Settings


# Weekday indices the schedule covers, as `date.weekday()` reports them. Saturday
# (5) is clamped onto Friday's topic by `TopicPlan.topic_for_weekday()` and Sunday
# (6) belongs to the weekly digest, so neither is stored.
SCHEDULED_WEEKDAYS: tuple[int, ...] = (0, 1, 2, 3, 4)

WEEKDAY_LABELS_RU: dict[int, str] = {
    0: "Понедельник",
    1: "Вторник",
    2: "Среда",
    3: "Четверг",
    4: "Пятница",
}

WEEKDAY_LABELS_EN: dict[int, str] = {
    0: "Monday",
    1: "Tuesday",
    2: "Wednesday",
    3: "Thursday",
    4: "Friday",
}

# The Sunday digest is not a daily topic and must never be claimed by a
# moderator-defined one: `WEEKLY_DIGEST_TOPIC` addresses it by this exact slug.
RESERVED_SLUGS: frozenset[str] = frozenset({"weekly_digest"})

SLUG_PATTERN = re.compile(r"^[a-z0-9_]{2,40}$")

MAX_TOPICS = 20
MAX_KEYWORDS_PER_TOPIC = 30
MAX_LABEL_CHARS = 80
MAX_KEYWORD_CHARS = 60

PLAN_VERSION = 1


@dataclass(slots=True)
class TopicDefinition:
    """One rubric: the stable slug plus what the moderator calls it."""

    slug: str
    label_ru: str
    label_en: str
    keywords: list[str] = field(default_factory=list)

    def label(self, language: str = "ru") -> str:
        if language == "en":
            return self.label_en or self.label_ru
        return self.label_ru

    def as_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "label_ru": self.label_ru,
            "label_en": self.label_en,
            "keywords": list(self.keywords),
        }


@dataclass(slots=True)
class TopicPlan:
    """The catalogue plus the weekday assignment that selects from it."""

    topics: list[TopicDefinition]
    schedule: dict[int, str]

    def definition(self, slug: str) -> TopicDefinition | None:
        for topic in self.topics:
            if topic.slug == slug:
                return topic
        return None

    def label(self, slug: str, language: str = "ru") -> str | None:
        """The moderator's name for `slug`, or `None` when the plan forgot it.

        A published draft keeps the slug it was generated under, and the moderator
        may delete that topic later. Returning `None` lets the caller fall back to
        the built-in label table rather than showing a bare slug.
        """
        topic = self.definition(slug)
        return topic.label(language) if topic is not None else None

    def keywords(self, slug: str) -> list[str]:
        topic = self.definition(slug)
        return list(topic.keywords) if topic is not None else []

    def topic_for_weekday(self, weekday: int) -> str | None:
        """Topic for a `date.weekday()` value, clamping Saturday onto Friday.

        The clamp reproduces the positional rule this plan replaces: a manual
        Saturday post has always reused the last weekday's topic.
        """
        if not self.topics:
            return None
        clamped = min(weekday, SCHEDULED_WEEKDAYS[-1])
        slug = self.schedule.get(clamped)
        if slug and self.definition(slug) is not None:
            return slug
        return self.topics[0].slug

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": PLAN_VERSION,
            "topics": [topic.as_dict() for topic in self.topics],
            # JSON object keys are strings; `parse_plan()` reads them back as ints.
            "schedule": {str(day): slug for day, slug in sorted(self.schedule.items())},
        }


def default_plan(settings: "Settings") -> TopicPlan:
    """The plan implied by `.env`, used until a moderator saves their own.

    Labels come from the built-in tables so the default plan renders exactly the
    text the service produced before this feature.
    """
    from app.content_generation import TOPIC_LABELS_EN, TOPIC_LABELS_RU

    topics = [
        TopicDefinition(
            slug=slug,
            label_ru=TOPIC_LABELS_RU.get(slug, slug),
            label_en=TOPIC_LABELS_EN.get(slug, slug),
            keywords=list(settings.topic_keywords.get(slug, [])),
        )
        for slug in settings.daily_topics
    ]
    schedule = {
        day: topics[min(day, len(topics) - 1)].slug
        for day in SCHEDULED_WEEKDAYS
        if topics
    }
    return TopicPlan(topics=topics, schedule=schedule)


def serialize_plan(plan: TopicPlan) -> str:
    return json.dumps(plan.as_dict(), ensure_ascii=False)


def parse_plan(raw: str | None, settings: "Settings") -> TopicPlan:
    """Read a stored plan, falling back to the default on anything unreadable.

    A corrupt row must not take the service down on startup: an unparsable value
    is treated as "no plan saved yet", which is the safe, previously-working state.
    """
    if not raw:
        return default_plan(settings)
    try:
        payload = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return default_plan(settings)
    try:
        return validate_plan_payload(payload)
    except ValueError:
        return default_plan(settings)


def _clean_keywords(value: Any, *, slug: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"тема '{slug}': ключевые слова должны быть списком строк")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise ValueError(f"тема '{slug}': ключевые слова должны быть списком строк")
        word = item.strip()
        if not word:
            continue
        if len(word) > MAX_KEYWORD_CHARS:
            raise ValueError(
                f"тема '{slug}': ключевое слово длиннее {MAX_KEYWORD_CHARS} символов"
            )
        lowered = word.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        cleaned.append(word)
    if len(cleaned) > MAX_KEYWORDS_PER_TOPIC:
        raise ValueError(
            f"тема '{slug}': не больше {MAX_KEYWORDS_PER_TOPIC} ключевых слов"
        )
    return cleaned


def _clean_label(value: Any, *, slug: str, field_name: str, required: bool) -> str:
    if value is None:
        text = ""
    elif isinstance(value, str):
        text = value.strip()
    else:
        raise ValueError(f"тема '{slug}': {field_name} должно быть строкой")
    if not text and required:
        raise ValueError(f"тема '{slug}': название не может быть пустым")
    if len(text) > MAX_LABEL_CHARS:
        raise ValueError(
            f"тема '{slug}': название длиннее {MAX_LABEL_CHARS} символов"
        )
    return text


def validate_plan_payload(payload: Any) -> TopicPlan:
    """Turn a moderator-submitted payload into a plan, or explain what is wrong.

    Every message is written for the console, because `ValueError` from here is
    surfaced to the moderator verbatim as the HTTP `detail`.
    """
    if not isinstance(payload, dict):
        raise ValueError("план тематик должен быть объектом")

    raw_topics = payload.get("topics")
    if not isinstance(raw_topics, list) or not raw_topics:
        raise ValueError("в плане должна быть хотя бы одна тема")
    if len(raw_topics) > MAX_TOPICS:
        raise ValueError(f"в плане не больше {MAX_TOPICS} тем")

    topics: list[TopicDefinition] = []
    seen_slugs: set[str] = set()
    for entry in raw_topics:
        if not isinstance(entry, dict):
            raise ValueError("каждая тема должна быть объектом")
        raw_slug = entry.get("slug")
        slug = raw_slug.strip().lower() if isinstance(raw_slug, str) else ""
        if not SLUG_PATTERN.match(slug):
            raise ValueError(
                f"идентификатор темы '{raw_slug}' недопустим: "
                "разрешены латиница в нижнем регистре, цифры и подчёркивание, от 2 до 40 символов"
            )
        if slug in RESERVED_SLUGS:
            raise ValueError(f"идентификатор '{slug}' зарезервирован за недельным дайджестом")
        if slug in seen_slugs:
            raise ValueError(f"идентификатор темы '{slug}' повторяется")
        seen_slugs.add(slug)
        label_ru = _clean_label(entry.get("label_ru"), slug=slug, field_name="label_ru", required=True)
        label_en = _clean_label(entry.get("label_en"), slug=slug, field_name="label_en", required=False)
        topics.append(
            TopicDefinition(
                slug=slug,
                label_ru=label_ru,
                # An empty English name falls back to the Russian one rather than
                # leaving the English edition with a bare slug.
                label_en=label_en or label_ru,
                keywords=_clean_keywords(entry.get("keywords"), slug=slug),
            )
        )

    raw_schedule = payload.get("schedule")
    if not isinstance(raw_schedule, dict):
        raise ValueError("расписание недели должно быть объектом")
    schedule: dict[int, str] = {}
    for key, value in raw_schedule.items():
        try:
            day = int(key)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"день недели '{key}' не распознан") from exc
        if day not in SCHEDULED_WEEKDAYS:
            raise ValueError(
                f"день недели {day} вне расписания: план задаётся на понедельник–пятницу"
            )
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{WEEKDAY_LABELS_RU[day]}: тема не выбрана")
        slug = value.strip().lower()
        if slug not in seen_slugs:
            raise ValueError(
                f"{WEEKDAY_LABELS_RU[day]}: тема '{slug}' отсутствует в справочнике"
            )
        schedule[day] = slug

    missing = [day for day in SCHEDULED_WEEKDAYS if day not in schedule]
    if missing:
        names = ", ".join(WEEKDAY_LABELS_RU[day] for day in missing)
        raise ValueError(f"не заданы темы для дней: {names}")

    return TopicPlan(topics=topics, schedule=schedule)


def weekday_options(language: str = "ru") -> list[dict[str, Any]]:
    """Weekday rows for the console, so the client never hardcodes day names."""
    labels = WEEKDAY_LABELS_EN if language == "en" else WEEKDAY_LABELS_RU
    return [{"weekday": day, "label": labels[day]} for day in SCHEDULED_WEEKDAYS]
