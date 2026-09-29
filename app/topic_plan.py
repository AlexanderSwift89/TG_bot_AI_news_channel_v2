"""Moderator-editable topic plan: the topic catalogue and the Mon-Fri schedule.

The plan is a single persistent revision, not a per-week document. One saved
revision governs every future week until a moderator edits it, so nothing has to
be re-approved on Monday. It lives under one key of its owner's settings and is
read back through `read_stored_plan()`. While the key is absent, what is in force
depends on the owner: the administrator's plan is derived from `DAILY_TOPICS` /
`TOPIC_KEYWORDS`, which keeps a fresh install behaving exactly as it did before
the plan existed; a moderator's is empty, and the configuration is only their
template (`moderator-empty-topic-plan-v1`, decision 14). A stored value that
cannot be read falls back to the configuration for everyone, and says why.

This module deliberately knows nothing about the database or the API: it parses,
validates and answers questions about a plan, and the service layer owns storage.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from app.material import TOPIC_KEYWORDS_METADATA_KEY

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

# The refusal of a day for an owner whose plan has no topics. The console and the
# API read the code (`topic_plan_empty`, `app/api/errors.py`); the text is what
# the release card and the scheduler's outcome carry.
EMPTY_PLAN_DETAIL = "topic plan is empty: add at least one topic"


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


def empty_plan() -> TopicPlan:
    """No topics and no schedule: where a moderator's desk starts."""
    return TopicPlan(topics=[], schedule={})


def serialize_plan(plan: TopicPlan) -> str:
    return json.dumps(plan.as_dict(), ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class StoredPlan:
    """What a stored plan yielded: the plan in force, and why it is not the stored one.

    `error` is `None` when the value was taken as it is, or when there was no
    value at all. Otherwise it says, in the console's language, why the value
    could not be read -- the precedent is `StoredProfile` of the generation
    profile: a row that stopped validating must not vanish without a trace.
    """

    plan: TopicPlan
    error: str | None = None


def read_stored_plan(raw: str | None, settings: "Settings", *, empty_default: bool = False) -> StoredPlan:
    """Read an owner's stored plan.

    No value (`None`): nothing was saved, and `empty_default` decides what that
    means -- the empty plan of a moderator, or the configuration of the
    administrator. A value that cannot be read -- not JSON, not a plan, an
    empty string -- is not "nothing saved": it falls back to the configuration
    for every owner, the safe, previously-working state, and the reason comes
    back with it. Reading it as empty instead would silently turn a moderator's
    running automation into daily refusals, and the next save would write over
    a row that could still be repaired.
    """
    if raw is None:
        return StoredPlan(empty_plan() if empty_default else default_plan(settings))
    if not raw.strip():
        return StoredPlan(default_plan(settings), error="сохранённый план пуст")
    try:
        payload = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        return StoredPlan(default_plan(settings), error=f"сохранённый план не читается как JSON: {exc}")
    try:
        return StoredPlan(validate_plan_payload(payload))
    except ValueError as exc:
        return StoredPlan(default_plan(settings), error=str(exc))


def parse_plan(raw: str | None, settings: "Settings", *, empty_default: bool = False) -> TopicPlan:
    """The plan in force for a stored value; `read_stored_plan()` without the reason."""
    return read_stored_plan(raw, settings, empty_default=empty_default).plan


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


@dataclass(frozen=True, slots=True)
class TopicSnapshot:
    """The rubric a draft was written under, as frozen into its `metadata_json`.

    `keywords` is `None` for a draft generated before the vocabulary was frozen
    with it: a vocabulary nobody recorded is not an empty one.
    """

    slug: str
    label_ru: str
    label_en: str
    keywords: tuple[str, ...] | None = None


def topic_snapshot(metadata: Mapping[str, Any] | None) -> TopicSnapshot | None:
    """Read a draft's rubric back from its metadata, or `None` when it has none.

    A draft without `topic_label` predates the topic plan, which is when the
    names started to be frozen; for it the slug is all there is, and it
    resolves through the plan like before.
    """

    if not metadata:
        return None
    slug = str(metadata.get("topic") or "").strip()
    label_ru = str(metadata.get("topic_label") or "").strip()
    if not slug or not label_ru:
        return None
    label_en = str(metadata.get("topic_label_en") or "").strip() or label_ru
    return TopicSnapshot(
        slug=slug,
        label_ru=label_ru,
        label_en=label_en,
        keywords=_snapshot_keywords(metadata.get(TOPIC_KEYWORDS_METADATA_KEY)),
    )


def _snapshot_keywords(raw: Any) -> tuple[str, ...] | None:
    if raw is None:
        return None
    value = raw
    if not isinstance(raw, list):
        try:
            value = json.loads(str(raw))
        except ValueError:
            return None
    if not isinstance(value, list):
        return None
    return tuple(word.strip() for word in value if isinstance(word, str) and word.strip())


def same_topic_name(left: str, right: str) -> bool:
    """Whether two Russian names name one rubric: case and repeated spaces aside.

    A new name is a new rubric (`topic-rename-new-entity-v1`), but a changed
    capital letter is not a new name. Without the normalisation the same edit
    would make a new rubric of a configuration topic and not of a moderator's.
    """

    return " ".join(left.split()).casefold() == " ".join(right.split()).casefold()


def draft_topic_definition(
    snapshot: TopicSnapshot | None,
    plan: TopicPlan | None,
    settings: "Settings",
) -> TopicDefinition | None:
    """The rubric an action on an existing draft runs under, `None` for the live one.

    A rubric is the pair (slug, Russian name). While the owner's plan holds the
    same pair, the draft belongs to that rubric as it is now -- a fixed keyword
    list or English name should reach a regeneration -- and nothing needs to be
    pinned. Otherwise the rubric was renamed, deleted or its slug was taken by
    another one, and the draft keeps the rubric it was written under.

    A snapshot from before the vocabulary was frozen falls back to the
    configured words of its slug, never to the plan: if another rubric holds
    that slug now, its words belong to a different topic.
    """

    if snapshot is None:
        return None
    live = plan.definition(snapshot.slug) if plan is not None else None
    if live is not None and same_topic_name(live.label_ru, snapshot.label_ru):
        return None
    if snapshot.keywords is not None:
        keywords = list(snapshot.keywords)
    else:
        keywords = list(settings.topic_keywords.get(snapshot.slug, []))
    return TopicDefinition(
        slug=snapshot.slug,
        label_ru=snapshot.label_ru,
        label_en=snapshot.label_en,
        keywords=keywords,
    )


def pin_topic(plan: TopicPlan | None, definition: TopicDefinition) -> TopicPlan:
    """A copy of `plan` in which `definition` answers for its slug.

    The rest of the catalogue and the schedule are kept as they are, and
    `plan` itself is not touched: it is the owner's plan in force, shared with
    their settings.
    """

    topics = list(plan.topics) if plan is not None else []
    for index, topic in enumerate(topics):
        if topic.slug == definition.slug:
            topics[index] = definition
            break
    else:
        topics.append(definition)
    schedule = dict(plan.schedule) if plan is not None else {}
    return TopicPlan(topics=topics, schedule=schedule)


def weekday_options(language: str = "ru") -> list[dict[str, Any]]:
    """Weekday rows for the console, so the client never hardcodes day names."""
    labels = WEEKDAY_LABELS_EN if language == "en" else WEEKDAY_LABELS_RU
    return [{"weekday": day, "label": labels[day]} for day in SCHEDULED_WEEKDAYS]
