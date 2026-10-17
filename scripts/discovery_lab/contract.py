"""The data contract of the lab: topics, candidates, labels, cost journal.

Set by role 1 for wave 0 and fixed in `docs/discovery/10-lab.md`
(«Контракт данных»); the label fields are refined by role 9 in
`docs/discovery/09-evaluation.md`. Every validator returns all the problems it
finds rather than the first one: a contract file is usually written by another
role, and one round trip per typo is the expensive part.

Times are aware UTC inside the lab and ISO 8601 with `Z` on disk. The product
code stores naive UTC; the v1 adapter converts at its boundary.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from scripts.discovery_lab import ensure_repo_app
from scripts.discovery_lab.errors import ContractError, LabConfigError

# `topic_id` doubles as a directory name under the data root and as the slug of
# the v1 rubric, so it follows the slug rule of `app.topic_plan.SLUG_PATTERN`.
TOPIC_ID_PATTERN = re.compile(r"^[a-z0-9_]{2,40}$")
DAY_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# `v1|a|b|c|d|<variant>`: a variant is any short lowercase name (`d_k40`).
PIPELINE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,39}$")
LABELER_PATTERN = re.compile(r"^(human:[A-Za-z0-9_.-]+|llm:[A-Za-z0-9_.-]+/[A-Za-z0-9_.:-]+)$")
EXPERIMENT_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
PROVIDER_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,39}$")

CATEGORIES: tuple[str, ...] = ("control", "broad", "b2b", "regional", "niche_en", "mass", "restricted")
# Forbidden topics never reach the lab as live topics (brief §4, rule 7): there
# is no third tier here on purpose, and the recorder refuses anything else.
TIERS: tuple[str, ...] = ("allowed", "restricted")
FORMULATIONS: tuple[str, ...] = ("short", "normal", "long")
LANGS: tuple[str, ...] = ("ru", "en")
CHANNELS: tuple[str, ...] = (
    "search_sync",
    "search_deferred",
    "gen_search",
    "web_search",
    "feed",
    "sitemap",
    "site_query",
    "gnews",
    "rss_v1",
)
# `fixture` is the offline channel of the dry run; it never appears in a real run.
LAB_CHANNELS: tuple[str, ...] = CHANNELS + ("fixture",)
# Recorded model answers live next to the channels, under this directory name.
MODEL_DIR = "model"
# The other exchanges of the v2 adapter (step DS-3.10 of stage 2,
# `exchanges.py`): the Search API, the vectors and the fetches a run of
# `app/discovery/*` makes, each kept by the hash of its request. Not a channel
# either: nothing in it is a document until the product's own code reads it.
EXCHANGE_DIR = "v2"
RELEVANCE: tuple[int, ...] = (0, 1, 2)
SOURCE_QUALITY: tuple[int, ...] = (1, 2, 3)
POLICY_FLAGS: tuple[str, ...] = ("none", "label", "forbidden")
COST_UNITS: tuple[str, ...] = ("request", "input_tokens", "cached_tokens", "output_tokens", "image")
ROLE_NUMBERS: frozenset[str] = frozenset(str(number) for number in range(1, 14))

CANDIDATE_FIELDS: tuple[str, ...] = (
    "topic_id",
    "day",
    "pipeline",
    "rank",
    "url",
    "canonical_url",
    "title",
    "lang",
    "published_at",
    "source_domain",
    "channel",
    "score",
    "story_id",
    "text_chars",
)
# Lab extension of the candidate row: whether the item is in the issue (true)
# or only in the deeper ranked list given to pooling (false). Absent means
# `rank <= items_per_post`. Other extensions must start with `x_`.
CANDIDATE_EXTENSION_FIELDS: tuple[str, ...] = ("selected",)
LABEL_ITEM_FIELDS: tuple[str, ...] = (
    "canonical_url",
    "title",
    "relevance",
    "story_id",
    "fresh",
    "source_quality",
    "policy_flag",
    "lang",
    "labeler",
    "comment",
)
COST_FIELDS: tuple[str, ...] = ("ts", "role", "experiment", "provider", "model", "unit", "quantity", "rub", "note")

# The issue the lab simulates: the owner's default publication at 09:00 Moscow
# time (`Settings.publish_time`), drafted `draft_lead_time_hours` = 3 earlier
# (`app/config.py`). Every channel is recorded at the draft moment (brief §6.2).
ISSUE_TIMEZONE = ZoneInfo("Europe/Moscow")
ISSUE_LOCAL_TIME = time(9, 0)
DRAFT_LEAD_TIME = timedelta(hours=3)
DEFAULT_WINDOW_HOURS = 48
# `Settings.ru_ratio` and `Settings.items_per_post` defaults: the owner the lab
# simulates has not changed either.
DEFAULT_RU_RATIO = 0.7
ITEMS_PER_POST = 10


# --- days and times ---------------------------------------------------------


def parse_day(value: object) -> date:
    if not isinstance(value, str) or not DAY_PATTERN.match(value):
        raise ContractError("day", [f"expected YYYY-MM-DD, got {value!r}"])
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ContractError("day", [f"not a calendar date: {value!r}"]) from exc


def issue_moment(day: str) -> datetime:
    """The publication moment of the issue `day`, as aware UTC."""
    local = datetime.combine(parse_day(day), ISSUE_LOCAL_TIME, tzinfo=ISSUE_TIMEZONE)
    return local.astimezone(UTC)


def recording_moment(day: str) -> datetime:
    """When the channels of `day` are recorded: the draft moment of the issue."""
    return issue_moment(day) - DRAFT_LEAD_TIME


def to_utc(value: datetime) -> datetime:
    """Aware UTC; a naive value is read as UTC, the product's convention."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    return to_utc(value).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso_utc(value: object) -> datetime | None:
    """An ISO 8601 moment as aware UTC; `None` for null, empty or unreadable."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return to_utc(parsed)


# --- URLs -------------------------------------------------------------------


def canonical_url(url: str) -> str:
    """The single canonical form the lab matches candidates and labels by.

    It is the product's `canonicalize_url` (no `utm_*`, lower-case host, no
    trailing slash, no fragment; anything but http(s) becomes ""), so the v1
    baseline and every candidate are matched to the same labels the same way.
    A stronger form (mobile hosts, AMP) would be a new protocol version.
    """
    ensure_repo_app()
    from app.ingestion import canonicalize_url

    return canonicalize_url(url or "")


def source_domain(url: str) -> str:
    """Host without `www.` and port: the unit of the diversity metric."""
    host = (urlsplit(url or "").hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


# --- topics -----------------------------------------------------------------


@dataclass(frozen=True)
class Topic:
    """One topic of the study (`topics.json`) and the v1 rubric it maps onto.

    `v1_*` is a lab extension: the v1 baseline needs what a moderator would type
    into today's console -- a Russian and an English name and up to 30 keywords
    (`app/topic_plan.py`). Without it the rubric is the short formulation with
    an empty vocabulary, which is a different (and weaker) v1.

    `v1_feeds` is the owner's own feed list the administrator would set
    (`account_settings.source_feeds`, step DS-0b.1): a topic that has one is
    a client's day on "v1.5", and the v1 adapter records it so
    (`pipelines/v1.py`).

    `v2_*` is what the v2 adapter (`pipelines/v2.py`) needs beyond the
    formulations: the brief a person would save on the card -- fields of
    `topic_brief_draft.v2`, checked by the product's `check_brief` when the
    case saves it; the ones not given are derived from the v1 rubric and the
    topic --, the catalogue of sources the run reads (`{"url", "feed_url"}`,
    as the catalogue's machine leaves an active source), and the approval
    conditions of a restricted topic.
    """

    topic_id: str
    category: str
    tier: str
    window_hours: int
    formulations: Mapping[str, str]
    ru_ratio: float = DEFAULT_RU_RATIO
    v1_label_ru: str = ""
    v1_label_en: str = ""
    v1_keywords: tuple[str, ...] = ()
    v1_rubric_given: bool = False
    v1_feeds: tuple[str, ...] = ()
    v2_brief: Mapping[str, Any] | None = None
    v2_catalog: tuple[Mapping[str, str], ...] = ()
    v2_conditions: tuple[str, ...] = ()
    extra: Mapping[str, Any] = field(default_factory=dict)


_TOPIC_KEYS = frozenset({"topic_id", "category", "tier", "window_hours", "formulations", "ru_ratio", "v1", "v2"})
_V2_KEYS = frozenset({"brief", "catalog", "conditions"})


def _v2_problems(value: object, where: str) -> list[str]:
    """The shape of a topic's `v2` extension; its fields are the product's to check when a case saves them."""

    if not isinstance(value, dict):
        return [f"{where}.v2: expected an object with brief, catalog, conditions"]
    problems = [f"{where}.v2.{key}: unknown key" for key in sorted(set(value) - _V2_KEYS)]
    if "brief" in value and not isinstance(value["brief"], dict):
        problems.append(f"{where}.v2.brief: expected an object of topic_brief_draft.v2 fields")
    catalog = value.get("catalog", [])
    if not isinstance(catalog, list):
        problems.append(f"{where}.v2.catalog: expected a list of sources")
    else:
        for index, source in enumerate(catalog):
            if not isinstance(source, dict) or not isinstance(source.get("url"), str) or not source["url"].strip():
                problems.append(f"{where}.v2.catalog[{index}]: expected an object with a url")
            elif set(source) - {"url", "feed_url"} or not isinstance(source.get("feed_url") or "", str):
                problems.append(f"{where}.v2.catalog[{index}]: url and feed_url (a string or null) only")
    conditions = value.get("conditions", [])
    if not isinstance(conditions, list) or not all(isinstance(item, str) for item in conditions):
        problems.append(f"{where}.v2.conditions: expected a list of approval conditions")
    return problems


def _topic_problems(entry: object, index: int) -> list[str]:
    where = f"topics[{index}]"
    if not isinstance(entry, dict):
        return [f"{where}: expected an object"]
    problems: list[str] = []
    topic_id = entry.get("topic_id")
    if not isinstance(topic_id, str) or not TOPIC_ID_PATTERN.match(topic_id):
        problems.append(f"{where}.topic_id: expected [a-z0-9_]{{2,40}}, got {topic_id!r}")
    else:
        where = f"topic {topic_id}"
    if entry.get("category") not in CATEGORIES:
        problems.append(f"{where}.category: expected one of {'|'.join(CATEGORIES)}, got {entry.get('category')!r}")
    if entry.get("tier") not in TIERS:
        problems.append(f"{where}.tier: expected one of {'|'.join(TIERS)}, got {entry.get('tier')!r}")
    window = entry.get("window_hours", DEFAULT_WINDOW_HOURS)
    if isinstance(window, bool) or not isinstance(window, int) or not 1 <= window <= 24 * 14:
        problems.append(f"{where}.window_hours: expected an integer 1..336, got {window!r}")
    formulations = entry.get("formulations")
    if not isinstance(formulations, dict):
        problems.append(f"{where}.formulations: expected an object with {'/'.join(FORMULATIONS)}")
    else:
        for name in FORMULATIONS:
            text = formulations.get(name)
            if not isinstance(text, str) or not text.strip():
                problems.append(f"{where}.formulations.{name}: expected a non-empty string")
    ratio = entry.get("ru_ratio", DEFAULT_RU_RATIO)
    if isinstance(ratio, bool) or not isinstance(ratio, int | float) or not 0.01 <= float(ratio) <= 0.99:
        problems.append(f"{where}.ru_ratio: expected a number 0.01..0.99, got {ratio!r}")
    rubric = entry.get("v1")
    if rubric is not None:
        if not isinstance(rubric, dict):
            problems.append(f"{where}.v1: expected an object with label_ru, label_en, keywords")
        else:
            if not isinstance(rubric.get("label_ru"), str) or not rubric["label_ru"].strip():
                problems.append(f"{where}.v1.label_ru: expected a non-empty string")
            if not isinstance(rubric.get("label_en", ""), str):
                problems.append(f"{where}.v1.label_en: expected a string")
            keywords = rubric.get("keywords", [])
            if not isinstance(keywords, list) or not all(isinstance(word, str) for word in keywords):
                problems.append(f"{where}.v1.keywords: expected a list of strings")
            feeds = rubric.get("feeds", [])
            if not isinstance(feeds, list) or not all(isinstance(url, str) for url in feeds):
                problems.append(f"{where}.v1.feeds: expected a list of feed addresses")
    if entry.get("v2") is not None:
        problems.extend(_v2_problems(entry["v2"], where))
    return problems


def parse_topics(payload: object, source: str = "topics") -> list[Topic]:
    if not isinstance(payload, list) or not payload:
        raise ContractError(source, ["expected a non-empty JSON array of topics"])
    problems: list[str] = []
    seen: set[str] = set()
    for index, entry in enumerate(payload):
        problems.extend(_topic_problems(entry, index))
        topic_id = entry.get("topic_id") if isinstance(entry, dict) else None
        if isinstance(topic_id, str):
            if topic_id in seen:
                problems.append(f"topic {topic_id}: duplicate topic_id")
            seen.add(topic_id)
    if problems:
        raise ContractError(source, problems)
    topics: list[Topic] = []
    for entry in payload:
        rubric = entry.get("v1") or {}
        v2 = entry.get("v2") or {}
        formulations = {name: entry["formulations"][name].strip() for name in FORMULATIONS}
        label_ru = (rubric.get("label_ru") or formulations["short"]).strip()
        topics.append(
            Topic(
                topic_id=entry["topic_id"],
                category=entry["category"],
                tier=entry["tier"],
                window_hours=int(entry.get("window_hours", DEFAULT_WINDOW_HOURS)),
                formulations=formulations,
                ru_ratio=float(entry.get("ru_ratio", DEFAULT_RU_RATIO)),
                v1_label_ru=label_ru,
                v1_label_en=(rubric.get("label_en") or "").strip() or label_ru,
                v1_keywords=tuple(word.strip() for word in rubric.get("keywords", []) if word.strip()),
                v1_rubric_given=bool(rubric),
                # As typed: the product's validator reads it when the day runs,
                # as `pipelines.v1.rubric_plan` reads the keywords.
                v1_feeds=tuple(rubric.get("feeds", [])),
                # As typed as well: `check_brief` reads the brief when a case
                # of v2 saves it (`pipelines/v2.py`), level S the catalogue.
                v2_brief=dict(v2["brief"]) if isinstance(v2.get("brief"), dict) else None,
                v2_catalog=tuple(dict(source) for source in v2.get("catalog", [])),
                v2_conditions=tuple(v2.get("conditions", [])),
                extra={key: value for key, value in entry.items() if key not in _TOPIC_KEYS},
            )
        )
    return topics


def load_topics(path: Path) -> list[Topic]:
    if not Path(path).is_file():
        raise LabConfigError(
            f"topics file not found: {path} (the approved set is decision Р-Д2; "
            "pass --topics, or --dry-run for the fixture topics)"
        )
    return parse_topics(read_json(Path(path)), source=str(path))


def select_topics(topics: list[Topic], wanted: Iterable[str] | None) -> list[Topic]:
    wanted_ids = [topic_id for topic_id in (wanted or []) if topic_id]
    if not wanted_ids:
        return list(topics)
    by_id = {topic.topic_id: topic for topic in topics}
    unknown = [topic_id for topic_id in wanted_ids if topic_id not in by_id]
    if unknown:
        raise LabConfigError(f"unknown topic_id: {', '.join(unknown)}")
    return [by_id[topic_id] for topic_id in wanted_ids]


# --- candidates -------------------------------------------------------------


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def validate_candidate_row(row: object) -> list[str]:
    """Problems of one row of a run's `candidates.jsonl`."""
    if not isinstance(row, dict):
        return ["expected an object"]
    problems = [f"missing field {name!r}" for name in CANDIDATE_FIELDS if name not in row]
    for name in row:
        if name not in CANDIDATE_FIELDS and name not in CANDIDATE_EXTENSION_FIELDS and not name.startswith("x_"):
            problems.append(f"unknown field {name!r} (lab extensions start with x_)")
    if problems:
        return problems
    if not isinstance(row["topic_id"], str) or not TOPIC_ID_PATTERN.match(row["topic_id"]):
        problems.append(f"topic_id: {row['topic_id']!r}")
    if not isinstance(row["day"], str) or not DAY_PATTERN.match(row["day"]):
        problems.append(f"day: {row['day']!r}")
    if not isinstance(row["pipeline"], str) or not PIPELINE_PATTERN.match(row["pipeline"]):
        problems.append(f"pipeline: {row['pipeline']!r}")
    if isinstance(row["rank"], bool) or not isinstance(row["rank"], int) or row["rank"] < 1:
        problems.append(f"rank: expected an integer >= 1, got {row['rank']!r}")
    url = row["url"]
    if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):
        problems.append(f"url: expected http(s), got {url!r}")
    elif row["canonical_url"] != canonical_url(url):
        problems.append(f"canonical_url: expected {canonical_url(url)!r}, got {row['canonical_url']!r}")
    if not isinstance(row["title"], str) or not row["title"].strip():
        problems.append("title: expected a non-empty string")
    if row["lang"] not in LANGS:
        problems.append(f"lang: expected ru|en, got {row['lang']!r}")
    if row["published_at"] is not None and parse_iso_utc(row["published_at"]) is None:
        problems.append(f"published_at: expected ISO 8601 or null, got {row['published_at']!r}")
    if not isinstance(row["source_domain"], str) or not row["source_domain"]:
        problems.append("source_domain: expected a non-empty string")
    if row["channel"] not in LAB_CHANNELS:
        problems.append(f"channel: expected one of {'|'.join(LAB_CHANNELS)}, got {row['channel']!r}")
    if row["score"] is not None and not _is_number(row["score"]):
        problems.append(f"score: expected a number or null, got {row['score']!r}")
    if row["story_id"] is not None and not isinstance(row["story_id"], str):
        problems.append(f"story_id: expected a string or null, got {row['story_id']!r}")
    text_chars = row["text_chars"]
    if text_chars is not None and (isinstance(text_chars, bool) or not isinstance(text_chars, int) or text_chars < 0):
        problems.append(f"text_chars: expected an integer >= 0 or null, got {text_chars!r}")
    if "selected" in row and not isinstance(row["selected"], bool):
        problems.append(f"selected: expected true|false, got {row['selected']!r}")
    return problems


def validate_candidate_rows(rows: Iterable[object], source: str) -> None:
    problems: list[str] = []
    seen: set[tuple[str, str, str, int]] = set()
    for number, row in enumerate(rows, start=1):
        problems.extend(f"row {number}: {problem}" for problem in validate_candidate_row(row))
        if isinstance(row, dict) and all(name in row for name in ("topic_id", "day", "pipeline", "rank")):
            key = (row["topic_id"], row["day"], row["pipeline"], row["rank"])
            if key in seen:
                problems.append(f"row {number}: duplicate rank {row['rank']} for {row['pipeline']} {row['topic_id']} {row['day']}")
            seen.add(key)
    if problems:
        raise ContractError(source, problems)


# --- labels -----------------------------------------------------------------


def validate_labels_doc(doc: object) -> list[str]:
    """Problems of one `golden/<topic_id>/<day>.json` file.

    Fields beyond the contract are allowed: the label format belongs to role 9
    and may grow; the known ones are checked.
    """
    if not isinstance(doc, dict):
        return ["expected an object"]
    problems: list[str] = []
    if not isinstance(doc.get("topic_id"), str) or not TOPIC_ID_PATTERN.match(doc["topic_id"]):
        problems.append(f"topic_id: {doc.get('topic_id')!r}")
    if not isinstance(doc.get("day"), str) or not DAY_PATTERN.match(doc["day"]):
        problems.append(f"day: {doc.get('day')!r}")
    if not isinstance(doc.get("protocol_version"), str) or not doc["protocol_version"].strip():
        problems.append("protocol_version: expected a non-empty string")
    items = doc.get("items")
    if not isinstance(items, list):
        return problems + ["items: expected a list"]
    for index, item in enumerate(items):
        where = f"items[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{where}: expected an object")
            continue
        missing = [name for name in LABEL_ITEM_FIELDS if name not in item and name != "comment"]
        if missing:
            problems.append(f"{where}: missing {', '.join(missing)}")
            continue
        url = item["canonical_url"]
        if not isinstance(url, str) or not url or canonical_url(url) != url:
            problems.append(f"{where}.canonical_url: not canonical: {url!r}")
        if item["relevance"] not in RELEVANCE or isinstance(item["relevance"], bool):
            problems.append(f"{where}.relevance: expected 0|1|2, got {item['relevance']!r}")
        if item["story_id"] is not None and not isinstance(item["story_id"], str):
            problems.append(f"{where}.story_id: expected a string or null")
        if item["fresh"] is not None and not isinstance(item["fresh"], bool):
            problems.append(f"{where}.fresh: expected true|false|null")
        quality = item["source_quality"]
        if quality is not None and (quality not in SOURCE_QUALITY or isinstance(quality, bool)):
            problems.append(f"{where}.source_quality: expected 1|2|3|null, got {quality!r}")
        if item["policy_flag"] not in POLICY_FLAGS:
            problems.append(f"{where}.policy_flag: expected none|label|forbidden, got {item['policy_flag']!r}")
        if item["lang"] not in LANGS:
            problems.append(f"{where}.lang: expected ru|en, got {item['lang']!r}")
        if not isinstance(item["labeler"], str) or not LABELER_PATTERN.match(item["labeler"]):
            problems.append(f"{where}.labeler: expected human:<id> or llm:<provider>/<model>, got {item['labeler']!r}")
        if "comment" in item and not isinstance(item["comment"], str):
            problems.append(f"{where}.comment: expected a string")
    return problems


# --- cost journal -----------------------------------------------------------


def validate_cost_row(row: object) -> list[str]:
    if not isinstance(row, dict):
        return ["expected an object"]
    problems = [f"missing field {name!r}" for name in COST_FIELDS if name not in row]
    if problems:
        return problems
    if parse_iso_utc(row["ts"]) is None:
        problems.append(f"ts: expected ISO 8601, got {row['ts']!r}")
    if str(row["role"]) not in ROLE_NUMBERS:
        problems.append(f"role: expected a role number 1..13, got {row['role']!r}")
    if not isinstance(row["experiment"], str) or not EXPERIMENT_PATTERN.match(row["experiment"]):
        problems.append(f"experiment: expected a short id (S1, L3, record-daily), got {row['experiment']!r}")
    if not isinstance(row["provider"], str) or not PROVIDER_PATTERN.match(row["provider"]):
        problems.append(f"provider: expected a lowercase id (yandex, deepseek, gigachat), got {row['provider']!r}")
    if not isinstance(row["model"], str):
        problems.append("model: expected a string")
    if row["unit"] not in COST_UNITS:
        problems.append(f"unit: expected one of {'|'.join(COST_UNITS)}, got {row['unit']!r}")
    for name in ("quantity", "rub"):
        if not _is_number(row[name]) or row[name] < 0:
            problems.append(f"{name}: expected a number >= 0, got {row[name]!r}")
    if not isinstance(row["note"], str):
        problems.append("note: expected a string")
    return problems


# --- files ------------------------------------------------------------------


def read_json(path: Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ContractError(str(path), [f"not JSON: {exc}"]) from exc


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    with Path(path).open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                problems.append(f"line {number}: not JSON ({exc.msg})")
                continue
            if not isinstance(value, dict):
                problems.append(f"line {number}: expected an object")
                continue
            rows.append(value)
    if problems:
        raise ContractError(str(path), problems)
    return rows


def dumps_line(value: object) -> str:
    """One JSONL line: compact, UTF-8 text, key order as given (deterministic)."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def write_jsonl(path: Path, rows: Iterable[object]) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    # newline="\n": text mode on Windows would otherwise write CRLF.
    with Path(path).open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(dumps_line(row) + "\n")


def append_jsonl(path: Path, row: object) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(dumps_line(row) + "\n")


def write_json(path: Path, value: object) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
