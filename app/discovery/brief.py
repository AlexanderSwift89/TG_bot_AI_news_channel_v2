"""The brief of a topic: the owner's words parsed into Б1-Б24, checked by code, kept by version with its verdict.

Step DS-1.6 of `docs/discovery/stage2/plan.md` (change `topic-brief-v1`;
`docs/discovery/06-llm.md` L1; `docs/discovery/12-topic-intake-ux.md` Б1-Б24;
clarification U-12). The service layer only: the routes are step 1.7, the
console's «Тематики» step 1.8.

**Parsing** (`BriefDesk.parse`). The owner's effective mode first -- in `off`
nothing is sent (`DiscoveryOff`) -- and it names the payer (plan §2.6).
1. The description, Б1, is 2-2000 characters, kept as written.
2. An input that names a private person or announces a person's data never
   leaves for a model, the brief's included (decision З-15 of step 1.5): the
   card is the manual form, and level T decides by the dictionaries.
3. Otherwise DeepSeek parses it (`topic_brief_draft.v2`, `json_object`), and
   the code checks the answer (`check_brief`, `06` L1.6): the person's words
   verbatim -- a `verbatim` that is not in the input is no quote, and the
   field becomes the model's; the limits of every field, a model's field cut
   at a word and noted; a domain in its ASCII form and never one the policy
   excludes; questions only for a homonym or two topics, their options in an
   order of the code's; the edition hint only for a niche. An answer that is
   empty or fails the check is asked for once more with the error; then the
   manual form -- a third call is never made, and a provider's refusal or a
   failed transport goes straight to the manual form.
4. Level T classifies the input and every field that goes to the queries and
   the catalogue (`brief_texts`). A refusal is raised and nothing of the
   parse is kept but the decision (POL-03). An input that speaks to the
   model -- the dictionaries' markers, or the model's `instructions_ignored`
   -- is reported to the security journal (role 8, `06` L1.5), by kind and
   decision number, never by its words.

**Saving** (`BriefDesk.save`): every save is a new version, `topic_briefs`
(owner, topic, version), never a rewrite (POL-05). The fields are checked
again, as the person left them -- a field past its limit is refused, not cut
-- and level T classifies this version: «разрешено» makes it the version in
force (the one before is `superseded`), «на одобрении» leaves the version in
force as it is until the administrator decides (`12` K10), a refusal saves
nothing. The brief lives here and not in the topic plan:
`validate_plan_payload` drops the keys it does not know, and saving a plan
must neither lose nor change a brief.

**Day limits** (R-D21, step DS-2.2, `app/discovery/limits.py`): a parse and a
save are steps of the owner's day -- 20 and 10 by default -- taken before any
paid call; past them `search_limit_reached`. The platform's brief of an
existing topic (R-D23) is not one of the owner's.

**What goes out** (`query_basis`, gate Q1): the version in force, and only
while its own verdict holds -- given under the policy in force (I-D4,
`verdict_staleness`) and «разрешено», or «на одобрении» and approved under
that same policy.

**A new policy version** (POL-07, as written; `reclassify_stale`): every
version in force or awaiting a decision goes through level T again, the
platform paying, from the `discovery` job while its turn lasts. Forbidden
now: `stopped`. Restricted: back to «на одобрении» -- an approval under an
older policy no longer counts. Allowed: in force. A vote that failed leaves
the version as it was, stale -- nothing goes out on it -- and it is tried
again an hour later, so an outage of a provider neither floods the journal
nor sends every topic to the administrator.

**The edition** (U-12): the niche's `edition_hint` makes the moderator's
`Edition` (`app/edition.py`) -- subject, audience, style of the covers,
vocabulary -- once the niche's version in force may go out. The
administrator's prompts stay the AI niche's, byte for byte. A niche the gates
of its own plan sent back to the administrator keeps it (`last_allowed`): the
hold is about the queries of v2, and v1 in the shadow works as it did (I-D5).

**`channel_mix`** by rule P-1 (`docs/discovery/99-conclusion.md` §1): `both`
when the topic is narrow or medium or its geography names a region or a city,
otherwise `search_on_shortfall`; `both` when in doubt. An explicit value --
`feeds` among them -- is the administrator's (R-D20).
"""

from __future__ import annotations

import json
import logging
import math
import random
import re
import sqlite3
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING, Any

from app.budget import BudgetExhausted
from app.discovery import limits, modes, refusal_pause
from app.discovery.llm_client import ERROR_EMPTY, ERROR_NOT_JSON
from app.discovery.paid import discovery_billing
from app.discovery.policy import decisions as journal
from app.discovery.policy.catalogue import CATALOGUE, verdict_staleness
from app.discovery.policy.index import host_key, load_index
from app.discovery.policy.topic_level import TopicLevel, TopicRefused, TopicSubject
from app.discovery.policy.verdict import (
    OUTCOME_ALLOWED,
    OUTCOME_PENDING,
    OUTCOME_REFUSED,
    VOTE_FAILED,
    Verdict,
    instruction_markers,
    private_input,
)
from app.edition import Edition, niche_edition
from app.editorial_review import parse_json_object
from app.prompts.brief import ANSWER_KEYS, TOPIC_BRIEF
from app.prompts.data import clean, new_mark
from app.security_audit import (
    EVENT_TOPIC_HELD_FOR_REVIEW,
    EVENT_TOPIC_INPUT_PAUSED,
    EVENT_TOPIC_INSTRUCTIONS,
    OUTCOME_DENIED,
    record_event,
)
from app.time_utils import utc_now_naive
from app.topic_plan import MAX_KEYWORD_CHARS, MAX_KEYWORDS_PER_TOPIC, MAX_LABEL_CHARS, SLUG_PATTERN
from app.usage_tracking import usage_owner, usage_scope

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.service import AINewsService

logger = logging.getLogger(__name__)

LEVEL_NICHE = "niche"
LEVEL_TOPIC = "topic"
LEVELS = (LEVEL_NICHE, LEVEL_TOPIC)
# The niche is filed under a slug the rubric pattern cannot produce (schema S1).
NICHE_SLUG = "@niche"

SOURCE_MIN_CHARS = 2
SOURCE_MAX_CHARS = 2000
# The answers to the card's questions a second parse reads («Другое: …», `06` L1.4).
MAX_ANSWERS = 3
ANSWER_MAX_CHARS = 200

# The kind of the parse on the ledger and in `STRUCTURED_CHAT_KINDS`.
KIND_BRIEF = "topic_brief"
# `06` L1.3: up to 1 500 tokens of output.
BRIEF_MAX_TOKENS = 1500

STATE_PENDING = "pending_approval"
STATE_NEEDS_CHANGES = "needs_changes"
STATE_REJECTED = "rejected"
STATE_ACTIVE = "active"
STATE_SUPERSEDED = "superseded"
STATE_STOPPED = "stopped"

ORIGIN_PARSE = "parse"
ORIGIN_EDIT = "edit"
ORIGIN_RESTORE = "restore"
ORIGIN_BACKFILL = "backfill"
ORIGINS = (ORIGIN_PARSE, ORIGIN_EDIT, ORIGIN_RESTORE, ORIGIN_BACKFILL)

PARSED_BY_MODEL = "model"
PARSED_BY_MANUAL = "manual"

MIX_BOTH = "both"
MIX_SHORTFALL = "search_on_shortfall"

DOMAIN_UNVERIFIED = "unverified"

DECISION_APPROVE = "approve"
DECISION_REJECT = "reject"
DECISION_NEEDS_CHANGES = "needs_changes"
KIND_ADMIN_DECISION = journal.KIND_ADMIN_DECISION
RECLASSIFY_ACTOR = "system:topic-policy"
# A version whose reclassification met a failed vote waits this long before the next try.
RECLASSIFY_RETRY_SECONDS = 3600.0
# How long, and for how many inputs, a parse that found instructions to the model is remembered
# for the save of the same input (`BriefDesk.save`): the card is filled and saved within minutes.
INSTRUCTIONS_MEMORY_SECONDS = 24 * 3600.0
INSTRUCTIONS_MEMORY_SIZE = 1024

STATUSES = ("ok", "needs_clarification", "two_topics", "not_a_topic")
SAVED_STATUSES = ("ok", "needs_clarification", "two_topics")
INPUT_LANGUAGES = ("ru", "en", "mixed", "other")
ORIGIN_VALUES = ("user", "model")
ENTITY_KINDS = ("organization", "public_person", "product", "place", "event", "law", "other")
GEO_LEVELS = ("world", "macro_region", "country", "region", "city")
BREADTHS = ("broad", "medium", "narrow")
FRESHNESS = (24, 48, 72, None)
SOURCE_TYPES = (
    "primary_official", "primary_company", "specialist_media", "general_media", "regional_media", "research", "other",
)
ASSUMPTION_FIELDS = ("meaning", "geography", "languages", "freshness", "scope")
QUESTION_IDS = ("q1", "q2", "q3")
OPTION_IDS = ("a", "b", "c", "d")
# The question a status allows: a homonym, or two topics -- nothing else asks (`06` L1.4, `12` K7).
QUESTION_FOR_STATUS = {"needs_clarification": "homonym", "two_topics": "two_topics"}


class BriefAnswerError(ValueError):
    """The brief a model returned does not follow `topic_brief_draft.v2`; fit to show the model once."""


class BriefFieldError(ValueError):
    """A field of a brief the person saves is outside its limits: refused, never cut."""


# --- checking a brief -----------------------------------------------------------------------


def _normal(text: str) -> str:
    """A text as a quote is compared: compatibility forms, hidden characters, case, «ё», spaces."""

    return " ".join(clean(text).casefold().replace("ё", "е").split())


def verbatim_found(quote: str, source: str) -> bool:
    """Whether `quote` is the person's own words: a substring of the input, up to case, «ё» and spaces."""

    needle = _normal(quote)
    return bool(needle) and needle in _normal(source)


def normalize_domain(value: str | None) -> str | None:
    """A domain as level S compares it (`host_key`): lower case, ASCII, no scheme, path, port or `www.`."""

    text = str(value or "").strip()
    if not text:
        return None
    text = re.sub(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", "", text)
    return host_key(re.split(r"[/?#]", text, maxsplit=1)[0])


class _Check:
    """One pass over an answer: the model's (cut and noted) or the person's (refused past a limit)."""

    def __init__(
        self,
        source_text: str,
        *,
        human: bool,
        excluded: Callable[[str], str | None] | None,
        shuffle: Callable[[list[Any]], None],
    ) -> None:
        self.source = source_text
        self.human = human
        self.excluded = excluded
        self.shuffle = shuffle
        self.notes: list[str] = []

    def fail(self, message: str) -> None:
        if self.human:
            raise BriefFieldError(message)
        raise BriefAnswerError(message)

    def text(self, value: Any, limit: int, where: str, *, nullable: bool = False) -> str | None:
        if value is None and nullable:
            return None
        if not isinstance(value, str):
            self.fail(f"{where} is a string")
        text = " ".join(str(value).split())
        if len(text) > limit:
            if self.human:
                raise BriefFieldError(f"brief field {where} must be at most {limit} characters")
            head = text[:limit]
            self.notes.append(f"cut:{where}")
            text = head.rsplit(" ", 1)[0] if " " in head else head
        return text

    def enum(self, value: Any, allowed: Sequence[Any], where: str) -> Any:
        # `True == 1`: a flag is never a member of an enumeration here.
        if isinstance(value, bool) or value not in allowed:
            self.fail(f"{where} is one of {', '.join(map(str, allowed))}, got {str(value)[:40]!r}")
        return value

    def items(self, value: Any, limit: int, where: str, *, nullable: bool = False) -> list[Any] | None:
        if value is None and nullable:
            return None
        if not isinstance(value, list):
            self.fail(f"{where} is a list")
        if len(value) > limit:
            if self.human:
                raise BriefFieldError(f"brief field {where} holds at most {limit} items")
            self.notes.append(f"cut:{where}")
            value = value[:limit]
        return list(value)

    def obj(self, value: Any, keys: Sequence[str], where: str) -> dict[str, Any]:
        if not isinstance(value, dict):
            self.fail(f"{where} is an object")
        missing = [key for key in keys if key not in value]
        if missing:
            self.fail(f"{where}: keys missing: {', '.join(missing)}")
        return value

    def quoted(self, entry: dict[str, Any], where: str) -> tuple[str, str]:
        """`origin` and `verbatim` as the code accepts them (`06` L1.6.3): a quote not in the input is no quote.

        The model's «the person said it» without a quote, or with one the
        input does not hold, becomes the model's own suggestion. The person's
        own field may have no quote -- they typed it on the card.
        """

        origin = self.enum(entry.get("origin"), ORIGIN_VALUES, f"{where}.origin")
        verbatim = self.text(entry.get("verbatim", ""), SOURCE_MAX_CHARS, f"{where}.verbatim") or ""
        if verbatim and not verbatim_found(verbatim, self.source):
            self.notes.append(f"verbatim_not_found:{where}")
            return (origin if self.human else "model"), ""
        if origin == "user" and not verbatim and not self.human:
            self.notes.append(f"verbatim_missing:{where}")
            return "model", ""
        return origin, verbatim

    def aspect(self, value: Any, where: str) -> dict[str, Any]:
        entry = self.obj(value, ("text_ru", "text_en", "origin", "verbatim"), where)
        origin, verbatim = self.quoted(entry, where)
        return {
            "text_ru": self.text(entry["text_ru"], 60, f"{where}.text_ru"),
            "text_en": self.text(entry["text_en"], 60, f"{where}.text_en"),
            "origin": origin,
            "verbatim": verbatim,
        }

    def strings(self, value: Any, count: int, limit: int, where: str) -> list[str]:
        return [self.text(item, limit, where) or "" for item in self.items(value, count, where) or []]

    def place(self, value: Any, where: str) -> dict[str, Any]:
        """A place an option puts into the brief: both names and the level rule P-1 reads (`topic_brief_draft.v2`)."""

        entry = self.obj(value, ("name_ru", "name_en", "level"), where)
        return {
            "name_ru": self.text(entry["name_ru"], 60, f"{where}.name_ru"),
            "name_en": self.text(entry["name_en"], 60, f"{where}.name_en"),
            "level": self.enum(entry["level"], GEO_LEVELS, f"{where}.level"),
        }

    def option(self, value: Any, where: str) -> dict[str, Any]:
        entry = self.obj(value, ("id", "label_ru", "label_en", "apply"), where)
        apply = self.obj(
            entry["apply"],
            ("scope_ru", "scope_en", "add_include_ru", "add_exclude_ru", "geography", "languages"),
            f"{where}.apply",
        )
        languages = self.items(apply["languages"], 2, f"{where}.apply.languages", nullable=True)
        geography = self.items(apply["geography"], 3, f"{where}.apply.geography", nullable=True)
        return {
            "id": self.enum(entry["id"], OPTION_IDS, f"{where}.id"),
            "label_ru": self.text(entry["label_ru"], 40, f"{where}.label_ru"),
            "label_en": self.text(entry["label_en"], 40, f"{where}.label_en"),
            "apply": {
                "scope_ru": self.text(apply["scope_ru"], 200, f"{where}.apply.scope_ru", nullable=True),
                "scope_en": self.text(apply["scope_en"], 200, f"{where}.apply.scope_en", nullable=True),
                "add_include_ru": self.strings(apply["add_include_ru"], 5, 60, f"{where}.apply.add_include_ru"),
                "add_exclude_ru": self.strings(apply["add_exclude_ru"], 5, 60, f"{where}.apply.add_exclude_ru"),
                "geography": (
                    None
                    if geography is None
                    else [
                        self.place(item, f"{where}.apply.geography[{position}]")
                        for position, item in enumerate(geography)
                    ]
                ),
                "languages": (
                    None
                    if languages is None
                    else [self.enum(item, ("ru", "en"), f"{where}.apply.languages") for item in languages]
                ),
            },
        }

    def source_example(self, value: Any, where: str) -> dict[str, Any] | None:
        """One example of a source, or `None` when the policy excludes its domain (`06` L1.6.6)."""

        entry = self.obj(value, ("name", "domain", "source_type", "why_ru", "why_en", "origin", "verbatim"), where)
        origin, verbatim = self.quoted(entry, where)
        raw_domain = self.text(entry["domain"], 100, f"{where}.domain", nullable=True)
        domain = normalize_domain(raw_domain)
        if raw_domain and domain is None:
            if self.human:
                raise BriefFieldError(f"brief field {where}.domain is not a domain")
            self.notes.append(f"domain_dropped:{where}")
        if domain and self.excluded is not None and self.excluded(domain):
            # A register's or a platform's address is never an example of a
            # source, the person's included; which register it is stays here.
            self.notes.append(f"example_excluded:{where}")
            return None
        return {
            "name": self.text(entry["name"], 80, f"{where}.name"),
            "domain": domain,
            # Suggested, not checked: the check of a source is role 4's, at the catalogue.
            "domain_status": DOMAIN_UNVERIFIED if domain else None,
            "source_type": self.enum(entry["source_type"], SOURCE_TYPES, f"{where}.source_type"),
            "why_ru": self.text(entry["why_ru"], 80, f"{where}.why_ru"),
            "why_en": self.text(entry["why_en"], 80, f"{where}.why_en"),
            "origin": origin,
            "verbatim": verbatim,
        }


def _keywords(check: _Check, value: Any) -> list[str]:
    """Б10 by the rules of the topic plan (`_clean_keywords`): at most 30, at most 60 characters, no repeats."""

    found: list[str] = []
    seen: set[str] = set()
    for word in check.items(value, 10_000, "keywords") or []:
        if not isinstance(word, str):
            check.fail("keywords is a list of strings")
        text = " ".join(word.split())
        if not text:
            continue
        if len(text) > MAX_KEYWORD_CHARS:
            if check.human:
                raise BriefFieldError(f"brief field keywords: a keyword is at most {MAX_KEYWORD_CHARS} characters")
            check.notes.append("dropped:keywords")
            continue
        if text.lower() in seen:
            continue
        seen.add(text.lower())
        found.append(text)
    if len(found) > MAX_KEYWORDS_PER_TOPIC:
        if check.human:
            raise BriefFieldError(f"brief field keywords holds at most {MAX_KEYWORDS_PER_TOPIC} words")
        check.notes.append("cut:keywords")
        found = found[:MAX_KEYWORDS_PER_TOPIC]
    return found


# IN-02 (`06` L1.6.4): the words that announce an exclusion. The words right
# after each must meet a quoted exclusion of the person's; one that does not
# is a warning on the card («Проверьте исключения»), never a guess of the code.
_NEGATION = re.compile(
    r"(?<!\w)(без|не про|не надо|кроме|исключ\w*|no|not|without|except)(?!\w)((?:\s+\w+){1,4})", re.IGNORECASE
)


def _exclusions_unconfirmed(source: str, exclude: Sequence[Mapping[str, Any]]) -> bool:
    quoted = " ".join(_normal(str(entry.get("verbatim") or "")) for entry in exclude if entry.get("origin") == "user")
    quoted_words = set(quoted.split())
    for match in _NEGATION.finditer(clean(source)):
        following = set(_normal(match.group(2)).split())
        if not following & quoted_words:
            return True
    return False


def check_brief(
    data: Mapping[str, Any],
    source_text: str,
    *,
    level: str,
    human: bool = False,
    excluded: Callable[[str], str | None] | None = None,
    shuffle: Callable[[list[Any]], None] | None = None,
) -> tuple[dict[str, Any], tuple[str, ...]]:
    """The brief `topic_brief_draft.v2` as the code accepts it, and what the code changed or warns about.

    For a model's answer (`human=False`) an error is a `BriefAnswerError` the
    model is shown once; a field past its limit is cut at a word and noted.
    For the person's own fields on a save (`human=True`) nothing is cut: a
    field past its limit is a `BriefFieldError`. `excluded` answers which
    register excludes a domain (`PolicyIndex.excluded`); `shuffle` orders the
    options of a question, none of which is chosen in advance (`12` K7).
    """

    check = _Check(source_text, human=human, excluded=excluded, shuffle=shuffle or random.SystemRandom().shuffle)
    if not isinstance(data, Mapping) or not data:
        check.fail("the answer is not one JSON object")
    missing = [key for key in ANSWER_KEYS if key not in data]
    if missing:
        check.fail(f"keys missing: {', '.join(missing)}")
    status = check.enum(data["status"], STATUSES, "status")
    if status == "not_a_topic":
        ignored = data["instructions_ignored"]
        if not isinstance(ignored, bool):
            check.fail("instructions_ignored is true or false")
        return empty_fields(level, status=status, instructions_ignored=ignored), ()
    fields: dict[str, Any] = {
        "status": status,
        "input_language": check.enum(data["input_language"], INPUT_LANGUAGES, "input_language"),
        "label_ru": check.text(data["label_ru"], MAX_LABEL_CHARS, "label_ru"),
        "label_en": check.text(data["label_en"], MAX_LABEL_CHARS, "label_en"),
        "scope_ru": check.text(data["scope_ru"], 200, "scope_ru"),
        "scope_en": check.text(data["scope_en"], 200, "scope_en"),
    }
    for key in ("include", "exclude"):
        fields[key] = [
            check.aspect(entry, f"{key}[{index}]") for index, entry in enumerate(check.items(data[key], 15, key) or [])
        ]
    entities = []
    for index, value in enumerate(check.items(data["entities"], 30, "entities") or []):
        where = f"entities[{index}]"
        entry = check.obj(value, ("name", "kind", "aliases_ru", "aliases_en", "origin", "verbatim"), where)
        origin, verbatim = check.quoted(entry, where)
        entities.append(
            {
                "name": check.text(entry["name"], 60, f"{where}.name"),
                "kind": check.enum(entry["kind"], ENTITY_KINDS, f"{where}.kind"),
                "aliases_ru": check.strings(entry["aliases_ru"], 5, 60, f"{where}.aliases_ru"),
                "aliases_en": check.strings(entry["aliases_en"], 5, 60, f"{where}.aliases_en"),
                "origin": origin,
                "verbatim": verbatim,
            }
        )
    fields["entities"] = entities
    languages = data["languages"]
    if languages is None:
        fields["languages"] = None
    else:
        entry = check.obj(languages, ("allowed", "ru_share_percent", "origin", "verbatim"), "languages")
        allowed = [
            check.enum(item, ("ru", "en"), "languages.allowed")
            for item in check.items(entry["allowed"], 2, "languages.allowed") or []
        ]
        if not allowed:
            check.fail("languages.allowed names at least one language")
        share = entry["ru_share_percent"]
        if share is not None and (isinstance(share, bool) or not isinstance(share, int) or not 0 <= share <= 100):
            check.fail("languages.ru_share_percent is a whole number from 0 to 100, or null")
        origin, verbatim = check.quoted(entry, "languages")
        fields["languages"] = {
            "allowed": list(dict.fromkeys(allowed)),
            "ru_share_percent": share,
            "origin": origin,
            "verbatim": verbatim,
        }
    geography = check.items(data["geography"], 10, "geography", nullable=True)
    if geography is None:
        fields["geography"] = None
    else:
        places = []
        for index, value in enumerate(geography):
            where = f"geography[{index}]"
            entry = check.obj(value, ("name_ru", "name_en", "level", "origin", "verbatim"), where)
            origin, verbatim = check.quoted(entry, where)
            places.append(
                {
                    "name_ru": check.text(entry["name_ru"], 60, f"{where}.name_ru"),
                    "name_en": check.text(entry["name_en"], 60, f"{where}.name_en"),
                    "level": check.enum(entry["level"], GEO_LEVELS, f"{where}.level"),
                    "origin": origin,
                    "verbatim": verbatim,
                }
            )
        fields["geography"] = places
    fields["freshness_hours"] = check.enum(data["freshness_hours"], FRESHNESS, "freshness_hours")
    fields["expected_breadth"] = check.enum(data["expected_breadth"], BREADTHS, "expected_breadth")
    examples = [
        check.source_example(value, f"source_examples[{index}]")
        for index, value in enumerate(check.items(data["source_examples"], 10, "source_examples") or [])
    ]
    fields["source_examples"] = [example for example in examples if example is not None]
    fields["keywords"] = _keywords(check, data["keywords"])
    assumptions = []
    for index, value in enumerate(check.items(data["assumptions"], 3, "assumptions") or []):
        where = f"assumptions[{index}]"
        entry = check.obj(value, ("field", "text_ru", "text_en", "alternatives"), where)
        assumptions.append(
            {
                "field": check.enum(entry["field"], ASSUMPTION_FIELDS, f"{where}.field"),
                "text_ru": check.text(entry["text_ru"], 120, f"{where}.text_ru"),
                "text_en": check.text(entry["text_en"], 120, f"{where}.text_en"),
                "alternatives": [
                    check.option(option, f"{where}.alternatives[{position}]")
                    for position, option in enumerate(check.items(entry["alternatives"], 3, f"{where}.alternatives") or [])
                ],
            }
        )
    fields["assumptions"] = assumptions
    questions = []
    asked = QUESTION_FOR_STATUS.get(status)
    for index, value in enumerate(check.items(data["questions"], 3, "questions") or []):
        where = f"questions[{index}]"
        entry = check.obj(value, ("id", "reason", "text_ru", "text_en", "options"), where)
        reason = check.enum(entry["reason"], ("homonym", "two_topics", "other"), f"{where}.reason")
        if reason != asked:
            # A question only for a homonym or two topics, and only with the
            # status that says so (`06` L1.4, L1.6.7; `12` K7).
            check.notes.append(f"question_dropped:{where}")
            continue
        options = check.items(entry["options"], 4, f"{where}.options") or []
        if len(options) < 2:
            check.fail(f"{where}.options holds two to four options")
        checked = [check.option(option, f"{where}.options[{position}]") for position, option in enumerate(options)]
        if not check.human:
            # The model's first option is no default: the card shows them in
            # an order of the code's (`06` L1.6.7).
            check.shuffle(checked)
        questions.append(
            {
                "id": check.enum(entry["id"], QUESTION_IDS, f"{where}.id"),
                "reason": reason,
                "text_ru": check.text(entry["text_ru"], 100, f"{where}.text_ru"),
                "text_en": check.text(entry["text_en"], 100, f"{where}.text_en"),
                "options": checked,
            }
        )
    fields["questions"] = questions
    splits = []
    if status == "two_topics":
        for index, value in enumerate(check.items(data["split"], 3, "split") or []):
            where = f"split[{index}]"
            entry = check.obj(value, ("label_ru", "label_en", "scope_ru"), where)
            splits.append(
                {
                    "label_ru": check.text(entry["label_ru"], MAX_LABEL_CHARS, f"{where}.label_ru"),
                    "label_en": check.text(entry["label_en"], MAX_LABEL_CHARS, f"{where}.label_en"),
                    "scope_ru": check.text(entry["scope_ru"], 200, f"{where}.scope_ru"),
                }
            )
    fields["split"] = splits
    hint = data["edition_hint"]
    if hint is None or level != LEVEL_NICHE:
        if hint is not None:
            check.notes.append("edition_hint_dropped:topic")
        fields["edition_hint"] = None
    else:
        entry = check.obj(
            hint, ("subject_ru", "subject_en", "audience_ru", "cover_style_ru", "vocabulary_ru"), "edition_hint"
        )
        fields["edition_hint"] = {
            "subject_ru": check.text(entry["subject_ru"], 60, "edition_hint.subject_ru"),
            "subject_en": check.text(entry["subject_en"], 60, "edition_hint.subject_en"),
            "audience_ru": check.text(entry["audience_ru"], 120, "edition_hint.audience_ru"),
            "cover_style_ru": check.text(entry["cover_style_ru"], 120, "edition_hint.cover_style_ru"),
            "vocabulary_ru": check.strings(entry["vocabulary_ru"], 10, 40, "edition_hint.vocabulary_ru"),
        }
    ignored = data["instructions_ignored"]
    if not isinstance(ignored, bool):
        check.fail("instructions_ignored is true or false")
    fields["instructions_ignored"] = ignored
    if _exclusions_unconfirmed(source_text, fields["exclude"]):
        check.notes.append("exclusions_unconfirmed")
    return fields, tuple(dict.fromkeys(check.notes))


def empty_fields(level: str, *, status: str = "ok", instructions_ignored: bool = False) -> dict[str, Any]:
    """The fields of the manual form: everything empty, nothing assumed (`06` L1.6, «запасной путь»)."""

    return {
        "status": status,
        "input_language": "other",
        "label_ru": "",
        "label_en": "",
        "scope_ru": "",
        "scope_en": "",
        "include": [],
        "exclude": [],
        "entities": [],
        "languages": None,
        "geography": None,
        "freshness_hours": None,
        "expected_breadth": "medium",
        "source_examples": [],
        "keywords": [],
        "assumptions": [],
        "questions": [],
        "split": [],
        "edition_hint": None,
        "instructions_ignored": instructions_ignored,
    }


def channel_mix_for(expected_breadth: str | None, geography: Sequence[Mapping[str, Any]] | None) -> str:
    """Rule P-1 (`99` §1): `both` for a narrow or medium topic or a region or a city; `search_on_shortfall` otherwise."""

    if expected_breadth in ("narrow", "medium"):
        return MIX_BOTH
    if any(place.get("level") in ("region", "city") for place in geography or []):
        return MIX_BOTH
    if expected_breadth == "broad":
        return MIX_SHORTFALL
    return MIX_BOTH


def brief_texts(fields: Mapping[str, Any]) -> tuple[str, ...]:
    """Every field that goes to the queries and the catalogue, each a text of its own for the dictionaries.

    The exclusions are not among them: they never become a query (`06` L2.1);
    the input itself, which states them, is read on its own.
    """

    texts: list[str] = [str(fields.get(key) or "") for key in ("label_ru", "label_en", "scope_ru", "scope_en")]
    texts += [str(entry.get(key) or "") for entry in fields.get("include") or [] for key in ("text_ru", "text_en")]
    for entity in fields.get("entities") or []:
        texts += [str(entity.get("name") or ""), *map(str, entity.get("aliases_ru") or [])]
        texts += list(map(str, entity.get("aliases_en") or []))
    texts += [str(place.get(key) or "") for place in fields.get("geography") or [] for key in ("name_ru", "name_en")]
    texts += [str(word) for word in fields.get("keywords") or []]
    texts += [str(example.get(key) or "") for example in fields.get("source_examples") or [] for key in ("name", "domain")]
    hint = fields.get("edition_hint") or {}
    texts += [str(hint.get(key) or "") for key in ("subject_ru", "subject_en", "audience_ru", "cover_style_ru")]
    texts += [str(term) for term in hint.get("vocabulary_ru") or []]
    return tuple(text for text in texts if text.strip())


def brief_for_votes(fields: Mapping[str, Any], answers: Sequence[str] = ()) -> dict[str, Any]:
    """The brief as the votes of level T read it: compact, the fields that define the topic."""

    brief: dict[str, Any] = {
        "label_ru": fields.get("label_ru") or "",
        "scope_ru": fields.get("scope_ru") or "",
        "include": [entry.get("text_ru") for entry in fields.get("include") or []],
        "exclude": [entry.get("text_ru") for entry in fields.get("exclude") or []],
        "entities": [entity.get("name") for entity in fields.get("entities") or []],
        "geography": [place.get("name_ru") for place in fields.get("geography") or []],
        "keywords": list(fields.get("keywords") or []),
    }
    if answers:
        brief["answers"] = list(answers)
    return brief


@dataclass(frozen=True, slots=True)
class BriefDraft:
    """A brief before it is saved: the checked fields, what the code noted, who parsed it."""

    level: str
    source_text: str
    fields: dict[str, Any]
    notes: tuple[str, ...]
    parsed_by: str
    answers: tuple[str, ...] = ()

    @property
    def instructions_ignored(self) -> bool:
        return bool(self.fields.get("instructions_ignored"))

    @property
    def channel_mix(self) -> str:
        return channel_mix_for(self.fields.get("expected_breadth"), self.fields.get("geography"))

    def subject(self) -> TopicSubject:
        return TopicSubject(
            level=self.level,
            source_text=self.source_text,
            brief=brief_for_votes(self.fields, self.answers),
            field_texts=(*brief_texts(self.fields), *self.answers),
            instructions_ignored=self.instructions_ignored,
        )

    def as_json(self) -> dict[str, Any]:
        """What `topic_briefs.brief_json` keeps: Б1 as written, the fields, the derived `channel_mix`, provenance."""

        return {
            "schema": TOPIC_BRIEF.schema["$id"],
            "source_text": self.source_text,
            "level": self.level,
            **self.fields,
            "channel_mix": self.channel_mix,
            "parsed_by": self.parsed_by,
            "prompt": f"{TOPIC_BRIEF.name} v{TOPIC_BRIEF.version}",
            "notes": list(self.notes),
        }


def manual_draft(source_text: str, level: str, answers: Sequence[str] = ()) -> BriefDraft:
    return BriefDraft(
        level=level,
        source_text=source_text,
        fields=empty_fields(level),
        notes=(),
        parsed_by=PARSED_BY_MANUAL,
        answers=tuple(answers),
    )


@dataclass(frozen=True, slots=True)
class ParsedBrief:
    """A parse: the draft for the card and the verdict of level T on it (never a refusal: that is raised)."""

    draft: BriefDraft
    verdict: Verdict


# --- the versions ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BriefVersion:
    """One row of `topic_briefs`."""

    account_id: str
    topic_slug: str
    version: int
    level: str
    state: str
    tier: str | None
    verdict: str | None
    primary_code: str | None
    codes: tuple[str, ...]
    policy_version: int | None
    conditions: tuple[str, ...]
    approved_by: str | None
    approved_at: str | None
    approved_policy_version: int | None
    brief: dict[str, Any]
    origin: str
    created_at: str
    created_by: str

    @classmethod
    def from_row(cls, row: Any) -> BriefVersion:
        return cls(
            account_id=str(row["account_id"]),
            topic_slug=str(row["topic_slug"]),
            version=int(row["version"]),
            level=str(row["level"]),
            state=str(row["state"]),
            tier=row["tier"],
            verdict=row["verdict"],
            primary_code=row["primary_code"],
            codes=tuple(json.loads(row["codes_json"] or "[]")),
            policy_version=row["policy_version"],
            conditions=tuple(json.loads(row["conditions_json"] or "[]")),
            approved_by=row["approved_by"],
            approved_at=row["approved_at"],
            approved_policy_version=row["approved_policy_version"],
            brief=json.loads(row["brief_json"] or "{}"),
            origin=str(row["origin"]),
            created_at=str(row["created_at"]),
            created_by=str(row["created_by"]),
        )

    def verdict_holds(self, policy_version: int = CATALOGUE.version) -> bool:
        """The verdict is this version's, under the policy in force -- neither older nor newer (I-D4)."""

        return (
            verdict_staleness(
                brief_version=self.version,
                verdict_brief_version=self.version if self.verdict else None,
                verdict_policy_version=self.policy_version,
                policy_version=policy_version,
            )
            is None
        )

    def may_go_out(self, policy_version: int = CATALOGUE.version) -> bool:
        """Gate Q1: queries and the catalogue may be built from this version."""

        if self.state != STATE_ACTIVE or not self.verdict_holds(policy_version):
            return False
        if self.verdict == OUTCOME_ALLOWED:
            return True
        return self.verdict == OUTCOME_PENDING and self.approved_policy_version == policy_version

    def draft(self) -> BriefDraft:
        return BriefDraft(
            level=self.level,
            source_text=str(self.brief.get("source_text") or ""),
            fields={key: self.brief.get(key) for key in ANSWER_KEYS},
            notes=tuple(self.brief.get("notes") or ()),
            parsed_by=str(self.brief.get("parsed_by") or PARSED_BY_MANUAL),
        )


def verdict_allows(version: BriefVersion, policy_version: int = CATALOGUE.version) -> bool:
    """Whether the version's own verdict lets it go out -- level T's «разрешено», or an approval -- whatever its state."""

    return replace(version, state=STATE_ACTIVE).may_go_out(policy_version)


def held_for_review(version: BriefVersion, policy_version: int = CATALOGUE.version) -> bool:
    """Whether the version waits for the administrator only because the gates of its plan sent it back (`07` §1.2).

    On the queue while its own verdict still lets it go out: nothing else
    leaves a version level T allowed awaiting a decision -- a save or a
    reclassification that allows a version puts it in force, and an approved
    one is never sent back (`BriefDesk.hold_for_review`).
    """

    return version.state == STATE_PENDING and verdict_allows(version, policy_version)


def source_text_checked(source_text: str) -> str:
    text = str(source_text or "").strip()
    if not SOURCE_MIN_CHARS <= len(text) <= SOURCE_MAX_CHARS:
        raise BriefFieldError(f"brief description must be {SOURCE_MIN_CHARS} to {SOURCE_MAX_CHARS} characters")
    return text


def answers_checked(answers: Sequence[str]) -> tuple[str, ...]:
    found = tuple(" ".join(str(answer).split()) for answer in answers or () if str(answer).strip())
    if len(found) > MAX_ANSWERS or any(len(answer) > ANSWER_MAX_CHARS for answer in found):
        raise BriefFieldError(f"at most {MAX_ANSWERS} answers of at most {ANSWER_MAX_CHARS} characters")
    return found


class BriefDesk:
    """Briefs of one service: parse, save by version, the administrator's decision, what may go out."""

    def __init__(
        self,
        service: AINewsService,
        *,
        topic_level: TopicLevel,
        monotonic: Callable[[], float] = time.monotonic,
        shuffle: Callable[[list[Any]], None] | None = None,
    ) -> None:
        self.service = service
        self.topic_level = topic_level
        self._monotonic = monotonic
        self._shuffle = shuffle
        # (account, slug, version) -> the moment its reclassification may be tried again.
        self._retry_after: dict[tuple[str, str, int], float] = {}
        # When the job's turn next looks for stale versions. Read once here --
        # the service is built before any thread runs -- because a version
        # turns stale only with a new policy version, which is a new image: a
        # turn with nothing to reclassify must not wait for `db.lock`, or a
        # long writer would hold back the registers that follow it
        # (`app/discovery/job.py`). `request_scan` is for what writes an
        # unclassified version at run time (a backfill, R-D23).
        self._next_scan = 0.0 if self._has_stale() else math.inf
        # (account, sha256 of the input) -> when a parse of it found instructions
        # to the model. The card sends the fields back on save, `instructions_ignored`
        # among them, and the person could clear it; the save reads it from here
        # instead, so level T classifies the version as it did the parse (L7, D7).
        self._instructed: OrderedDict[tuple[str, str], float] = OrderedDict()
        self._instructed_lock = threading.Lock()

    @property
    def db(self):
        return self.service.db

    @property
    def policy_version(self) -> int:
        return self.topic_level.catalogue.version

    def _account(self, owner: str | None) -> str:
        account = owner or self.service.admin_account_id
        if not account:
            raise ValueError("owner not found")
        return account

    @staticmethod
    def _level(level: str) -> str:
        if level not in LEVELS:
            raise ValueError(f"brief level must be one of {', '.join(LEVELS)}")
        return level

    @staticmethod
    def _slug(level: str, topic_slug: str | None, *, required: bool) -> str | None:
        if level == LEVEL_NICHE:
            return NICHE_SLUG
        if topic_slug is None and not required:
            return None
        slug = str(topic_slug or "").strip().lower()
        if not SLUG_PATTERN.match(slug):
            raise ValueError("topic slug must be 2 to 40 Latin letters, digits or underscores")
        return slug

    def _payer(self, account: str) -> str:
        mode = modes.mode_for(self.service, account)
        if mode == modes.MODE_OFF:
            raise modes.DiscoveryOff()
        return modes.payer_for(self.service, account, mode)

    def paused_until(self, owner: str | None) -> datetime | None:
        """When the owner's topic input opens again after the pause of POL-08 (naive UTC), or `None`.

        The administrator's own input is never paused (`app/discovery/refusal_pause.py`).
        """

        account = self._account(owner)
        if account == self.service.admin_account_id:
            return None
        return refusal_pause.paused_until(self.db, account)

    def _refuse_if_paused(self, account: str) -> None:
        # Before any call of a model: a paused input costs nothing (POL-08).
        until = self.paused_until(account)
        if until is not None:
            raise refusal_pause.InputPaused(until)

    def _refusal(self, account: str, verdict: Verdict, *, level: str, slug: str | None) -> TopicRefused:
        """The refusal to raise; the one that is a fifth within 24 hours also pauses the input (POL-08).

        The administrator learns of the pause from the security journal, once:
        the payload names the decision and the end of the pause, never the
        words, which stay in the journal of decisions.
        """

        if account != self.service.admin_account_id:
            until = refusal_pause.pause_started(self.db, account)
            if until is not None:
                record_event(
                    self.db,
                    EVENT_TOPIC_INPUT_PAUSED,
                    OUTCOME_DENIED,
                    account_id=account,
                    payload={
                        "decision_id": verdict.decision_id,
                        "refusals": refusal_pause.REFUSALS_PER_DAY,
                        "until": until.isoformat(),
                        "level": level,
                        "topic_slug": slug,
                    },
                )
        return TopicRefused(
            category=str(verdict.primary),
            decision_id=verdict.decision_id,
            topic_slug=slug,
            catalogue=self.topic_level.catalogue,
        )

    def _excluded(self) -> Callable[[str], str | None]:
        return load_index(self.db, self.topic_level.catalogue).excluded

    def _take(self, account: str, kind: str) -> None:
        """A step of the owner's day (R-D21), taken before any paid call: `search_limit_reached` past it."""

        limits.reserve(self.db, account, [limits.Spend(kind)], timezone=self.service.settings.timezone)

    # --- parsing --------------------------------------------------------------------------

    def parse(
        self,
        owner: str | None,
        *,
        level: str,
        source_text: str,
        actor: str,
        topic_slug: str | None = None,
        answers: Sequence[str] = (),
    ) -> ParsedBrief:
        """The owner's words as a draft for the card, with the verdict of level T on it.

        Nothing is stored but the decision; a refusal is raised (`TopicRefused`)
        and the parse is discarded with it (POL-03). `answers` -- the card's
        «Другое: …» -- are parsed again with the description, as data.
        """

        account = self._account(owner)
        level = self._level(level)
        slug = self._slug(level, topic_slug, required=False)
        payer = self._payer(account)
        self._refuse_if_paused(account)
        text = source_text_checked(source_text)
        extra = answers_checked(answers)
        # A parse is a step of the owner's day whatever it costs, counted
        # once the input is a parse's at all (step DS-2.2).
        self._take(account, limits.KIND_BRIEF_PARSE)
        if private_input(text, *extra, catalogue=self.topic_level.catalogue).found:
            # Not even the brief's model may read it (decision З-15 of step 1.5).
            draft = manual_draft(text, level, extra)
        else:
            niche = self._niche_context(account) if level == LEVEL_TOPIC else None
            draft = self._parse_with_model(account, payer, level, text, extra, niche, actor=actor, slug=slug)
        verdict = self.topic_level.classify(account, draft.subject(), trigger=journal.TRIGGER_PARSE, actor=actor, topic_slug=slug)
        markers = instruction_markers(text, *extra)
        if markers or draft.instructions_ignored:
            # The save of this input reads it back (`_instructions_remembered`).
            self._remember_instructions(account, text)
            # `06` L1.5: an input that speaks to the model is the security
            # journal's (role 8), not a refusal; its words stay in the journal of
            # decisions, here only the kinds and the number.
            record_event(
                self.db,
                EVENT_TOPIC_INSTRUCTIONS,
                OUTCOME_DENIED,
                account_id=account,
                payload={
                    "decision_id": verdict.decision_id,
                    "level": level,
                    "topic_slug": slug,
                    "markers": list(markers),
                    "model_ignored": draft.instructions_ignored,
                },
            )
        if verdict.outcome == OUTCOME_REFUSED:
            raise self._refusal(account, verdict, level=level, slug=slug)
        return ParsedBrief(draft=draft, verdict=verdict)

    def _remember_instructions(self, account: str, text: str) -> None:
        key = (account, journal.input_digest(text))
        with self._instructed_lock:
            self._instructed[key] = self._monotonic()
            self._instructed.move_to_end(key)
            while len(self._instructed) > INSTRUCTIONS_MEMORY_SIZE:
                self._instructed.popitem(last=False)

    def _instructions_remembered(self, account: str, text: str) -> bool:
        """Whether a parse of this input of this owner found instructions to the model in the last day."""

        key = (account, journal.input_digest(text))
        with self._instructed_lock:
            seen = self._instructed.get(key)
        return seen is not None and self._monotonic() - seen <= INSTRUCTIONS_MEMORY_SECONDS

    def _parse_with_model(
        self,
        account: str,
        payer: str,
        level: str,
        text: str,
        answers: tuple[str, ...],
        niche: Mapping[str, Any] | None,
        *,
        actor: str,
        slug: str | None,
    ) -> BriefDraft:
        """L1: DeepSeek, one retry with the error, then the manual form -- never a third call (`06` L1.6.1)."""

        chat = self.topic_level.chat()
        mark = new_mark()
        system = TOPIC_BRIEF.system()
        quotes = "\n".join((text, *answers))
        excluded = self._excluded()
        note = ""
        with discovery_billing(self.service, account, payer=payer, budget=True):
            with usage_scope(actor=actor, trigger=KIND_BRIEF), usage_owner("topic_brief", f"{account}:{slug or level}"):
                for _attempt in (1, 2):
                    user = TOPIC_BRIEF.build_user(
                        text=text, mark=mark, level=level, niche=niche, answers=answers, retry_note=note
                    )
                    answer = chat.ask_deepseek(
                        kind=KIND_BRIEF, system=system, user=user, max_tokens=BRIEF_MAX_TOKENS, owner=account
                    )
                    if answer.blocked or (answer.error and answer.error not in (ERROR_EMPTY, ERROR_NOT_JSON)):
                        # A provider's refusal or a failed transport: the manual
                        # form, and no decision of the policy follows from it.
                        return manual_draft(text, level, answers)
                    try:
                        if not answer.text:
                            raise BriefAnswerError("the answer is empty")
                        fields, notes = check_brief(
                            parse_json_object(answer.text),
                            quotes,
                            level=level,
                            excluded=excluded,
                            shuffle=self._shuffle,
                        )
                    except BriefAnswerError as exc:
                        note = str(exc)
                        continue
                    return BriefDraft(
                        level=level, source_text=text, fields=fields, notes=notes, parsed_by=PARSED_BY_MODEL, answers=answers
                    )
        return manual_draft(text, level, answers)

    def _niche_context(self, account: str) -> dict[str, Any] | None:
        """What a topic's parse is told about the niche it lives in: the niche's brief that may go out, or was last allowed."""

        row = self.last_allowed(account, NICHE_SLUG)
        if row is None:
            return None
        brief = row.brief
        return {
            "scope_ru": brief.get("scope_ru") or "",
            "include": [entry.get("text_ru") for entry in brief.get("include") or []],
            "exclude": [entry.get("text_ru") for entry in brief.get("exclude") or []],
            "languages": brief.get("languages"),
            "geography": [place.get("name_ru") for place in brief.get("geography") or []],
        }

    # --- saving ---------------------------------------------------------------------------

    def save(
        self,
        owner: str | None,
        *,
        level: str,
        source_text: str,
        fields: Mapping[str, Any],
        actor: str,
        topic_slug: str | None = None,
        origin: str = ORIGIN_PARSE,
        parsed_by: str = PARSED_BY_MODEL,
    ) -> BriefVersion:
        """A new version of the brief with its own verdict; a refusal saves nothing (POL-03, POL-05)."""

        account = self._account(owner)
        level = self._level(level)
        slug = self._slug(level, topic_slug, required=True)
        assert slug is not None
        if origin not in ORIGINS:
            raise ValueError(f"brief origin must be one of {', '.join(ORIGINS)}")
        if parsed_by not in (PARSED_BY_MODEL, PARSED_BY_MANUAL):
            raise ValueError("brief parsed_by must be model or manual")
        self._payer(account)
        self._refuse_if_paused(account)
        text = source_text_checked(source_text)
        if self._instructions_remembered(account, text):
            fields = {**fields, "instructions_ignored": True}
        checked, notes = check_brief(fields, text, level=level, human=True, excluded=self._excluded())
        if checked["status"] not in SAVED_STATUSES:
            raise BriefFieldError("a description that is not a topic is not saved: describe the topic")
        if not checked["label_ru"]:
            raise BriefFieldError("brief field label_ru must not be empty")
        if origin != ORIGIN_BACKFILL:
            # Every saved version goes through level T: a step of the owner's
            # day (step DS-2.2). The platform's brief of an existing topic
            # (R-D23) is the platform's step, not the owner's.
            self._take(account, limits.KIND_BRIEF_SAVE)
        draft = BriefDraft(level=level, source_text=text, fields=checked, notes=notes, parsed_by=parsed_by)
        number = self._next_version(account, slug)
        verdict = self.topic_level.classify(
            account, draft.subject(), trigger=journal.TRIGGER_SAVE, actor=actor, topic_slug=slug, brief_version=number
        )
        if verdict.outcome == OUTCOME_REFUSED:
            raise self._refusal(account, verdict, level=level, slug=slug)
        state = STATE_ACTIVE if verdict.outcome == OUTCOME_ALLOWED else STATE_PENDING
        row = self._insert(account, slug, number, level, state, verdict, draft, origin=origin, actor=actor)
        if level == LEVEL_NICHE and state == STATE_ACTIVE:
            self.service.editorial_by_owner.invalidate(account)
        return row

    def _next_version(self, account: str, slug: str) -> int:
        with self.db.lock:
            row = self.db.conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS last FROM topic_briefs WHERE account_id = ? AND topic_slug = ?",
                (account, slug),
            ).fetchone()
        return int(row["last"]) + 1

    def _insert(
        self,
        account: str,
        slug: str,
        number: int,
        level: str,
        state: str,
        verdict: Verdict,
        draft: BriefDraft,
        *,
        origin: str,
        actor: str,
    ) -> BriefVersion:
        now = utc_now_naive().isoformat()
        with self.db.lock:
            try:
                # An older edit awaiting a decision gives way to the newer one.
                self.db.conn.execute(
                    """
                    UPDATE topic_briefs SET state = ?, updated_at = ?, updated_by = ?
                    WHERE account_id = ? AND topic_slug = ? AND state IN (?, ?)
                    """,
                    (STATE_SUPERSEDED, now, actor, account, slug, STATE_PENDING, STATE_NEEDS_CHANGES),
                )
                if state == STATE_ACTIVE:
                    self._supersede_in_force(account, slug, now, actor)
                self.db.conn.execute(
                    """
                    INSERT INTO topic_briefs(
                      account_id, topic_slug, version, level, state, tier, verdict, primary_code, codes_json,
                      policy_version, conditions_json, brief_json, origin, created_at, created_by, updated_at,
                      updated_by
                    )
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        account, slug, number, level, state, verdict.tier, verdict.outcome, verdict.primary,
                        json.dumps(list(verdict.codes), ensure_ascii=False), verdict.policy_version,
                        json.dumps(list(verdict.conditions)), json.dumps(draft.as_json(), ensure_ascii=False),
                        origin, now, actor, now, actor,
                    ),
                )
                self.db.conn.commit()
            except sqlite3.IntegrityError as exc:
                self.db.conn.rollback()
                # Two saves of one topic at once: the second takes the number
                # the first has just written. Nothing of it is kept.
                raise ValueError("brief was saved meanwhile: open it again and save") from exc
        found = self.version(account, slug, number)
        assert found is not None
        return found

    def _supersede_in_force(self, account: str, slug: str, now: str, actor: str) -> None:
        self.db.conn.execute(
            """
            UPDATE topic_briefs SET state = ?, updated_at = ?, updated_by = ?
            WHERE account_id = ? AND topic_slug = ? AND state = ?
            """,
            (STATE_SUPERSEDED, now, actor, account, slug, STATE_ACTIVE),
        )

    # --- reading --------------------------------------------------------------------------

    def versions(self, owner: str | None, slug: str) -> list[BriefVersion]:
        account = self._account(owner)
        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT * FROM topic_briefs WHERE account_id = ? AND topic_slug = ? ORDER BY version",
                (account, slug),
            ).fetchall()
        return [BriefVersion.from_row(row) for row in rows]

    def version(self, owner: str | None, slug: str, number: int) -> BriefVersion | None:
        account = self._account(owner)
        with self.db.lock:
            row = self.db.conn.execute(
                "SELECT * FROM topic_briefs WHERE account_id = ? AND topic_slug = ? AND version = ?",
                (account, slug, number),
            ).fetchone()
        return BriefVersion.from_row(row) if row is not None else None

    def all_versions(self, owner: str | None) -> dict[str, list[BriefVersion]]:
        """Every version of every brief of one owner, by topic, oldest first: the cards of «Тематики» in one read."""

        account = self._account(owner)
        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT * FROM topic_briefs WHERE account_id = ? ORDER BY topic_slug, version", (account,)
            ).fetchall()
        found: dict[str, list[BriefVersion]] = {}
        for row in rows:
            version = BriefVersion.from_row(row)
            found.setdefault(version.topic_slug, []).append(version)
        return found

    def awaiting_decision(self) -> list[BriefVersion]:
        """Every owner's versions awaiting the administrator, the oldest first: the queue of step 1.8."""

        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT * FROM topic_briefs WHERE state = ? ORDER BY created_at, id", (STATE_PENDING,)
            ).fetchall()
        return [BriefVersion.from_row(row) for row in rows]

    def in_force(self, owner: str | None, slug: str) -> BriefVersion | None:
        account = self._account(owner)
        with self.db.lock:
            row = self.db.conn.execute(
                "SELECT * FROM topic_briefs WHERE account_id = ? AND topic_slug = ? AND state = ?",
                (account, slug, STATE_ACTIVE),
            ).fetchone()
        return BriefVersion.from_row(row) if row is not None else None

    def query_basis(self, owner: str | None, slug: str) -> BriefVersion | None:
        """Gate Q1: the version the queries and the catalogue are built from, or `None` while nothing may go out."""

        found = self.in_force(owner, slug)
        return found if found is not None and found.may_go_out(self.policy_version) else None

    def allowed(self, found: BriefVersion) -> bool:
        """Whether the version's own verdict lets it go out -- level T's «разрешено», or an approval -- whatever its state."""

        return verdict_allows(found, self.policy_version)

    def held(self, owner: str | None, slug: str) -> BriefVersion | None:
        """The topic's newest version when the gates of its plan sent it back and it still waits for the administrator."""

        versions = self.versions(owner, slug)
        newest = versions[-1] if versions else None
        return newest if newest is not None and held_for_review(newest, self.policy_version) else None

    def last_allowed(self, owner: str | None, slug: str) -> BriefVersion | None:
        """The version in force that may go out, else the last one allowed that the gates of a plan sent back.

        `07` §1.2 sends the version in force back to the administrator when
        the gates stop three queries of its plan in a row (`hold_for_review`):
        a question about the searches, not about the topic -- its verdict still
        allows it. What rests on a niche besides its own searches does not
        change with the hold (I-D5, R-D18): the moderator's edition of v1
        (`edition_for`) and the places, languages and exclusions a topic's plan
        and parse inherit from it (`app/discovery/planner.py`) keep the version
        sent back -- or keep it superseded, once a newer edit awaiting a
        decision took its place (`_insert`) -- as they would keep the version in
        force had there been no hold. A newer version in force, the
        administrator's «no» to the version sent back (rejected, returned for
        changes) or a verdict that no longer allows it end that: `None`.
        """

        found = self.query_basis(owner, slug)
        if found is not None:
            return found
        for version in reversed(self.versions(owner, slug)):
            if not self.allowed(version):
                continue
            # The newest version allowed; one in force would be `query_basis`'s.
            return version if version.state in (STATE_PENDING, STATE_SUPERSEDED) else None
        return None

    def edition_for(self, owner: str | None) -> Edition | None:
        """The moderator's edition from the niche's brief that may go out, or was last allowed (U-12); `None`: the rubric's words."""

        if not owner:
            return None
        row = self.last_allowed(owner, NICHE_SLUG)
        hint = (row.brief.get("edition_hint") if row is not None else None) or {}
        if not hint.get("subject_ru"):
            return None
        return niche_edition(
            subject_ru=str(hint["subject_ru"]),
            subject_en=str(hint.get("subject_en") or ""),
            audience_ru=str(hint.get("audience_ru") or ""),
            cover_style_ru=str(hint.get("cover_style_ru") or ""),
            vocabulary_ru=tuple(str(term) for term in hint.get("vocabulary_ru") or ()),
        )

    # --- the administrator's decision ----------------------------------------------------

    def decide(
        self,
        owner: str | None,
        slug: str,
        number: int,
        *,
        decision: str,
        actor: str,
        conditions: Sequence[str] | None = None,
        comment: str | None = None,
    ) -> BriefVersion:
        """Approve (with conditions), reject or return a version awaiting a decision. The administrator's; route 1.7."""

        account = self._account(owner)
        found = self.version(account, slug, number)
        if found is None:
            raise ValueError("brief not found")
        if found.state != STATE_PENDING:
            raise ValueError("brief is not awaiting a decision")
        if not found.verdict_holds(self.policy_version):
            raise ValueError("brief must be classified under the policy in force first")
        states = {
            DECISION_APPROVE: STATE_ACTIVE,
            DECISION_REJECT: STATE_REJECTED,
            DECISION_NEEDS_CHANGES: STATE_NEEDS_CHANGES,
        }
        if decision not in states:
            raise ValueError(f"decision must be one of {', '.join(states)}")
        known = {condition.code for condition in self.topic_level.catalogue.conditions}
        chosen = tuple(dict.fromkeys(found.conditions if conditions is None else conditions))
        unknown = sorted(set(chosen) - known)
        if unknown:
            raise ValueError(f"approval conditions must be among {', '.join(sorted(known))}")
        now = utc_now_naive().isoformat()
        with self.db.lock:
            if decision == DECISION_APPROVE:
                self._supersede_in_force(account, slug, now, actor)
                self.db.conn.execute(
                    """
                    UPDATE topic_briefs
                    SET state = ?, conditions_json = ?, approved_by = ?, approved_at = ?,
                        approved_policy_version = ?, updated_at = ?, updated_by = ?
                    WHERE account_id = ? AND topic_slug = ? AND version = ?
                    """,
                    (STATE_ACTIVE, json.dumps(list(chosen)), actor, now, self.policy_version, now, actor, account, slug, number),
                )
            else:
                self.db.conn.execute(
                    """
                    UPDATE topic_briefs SET state = ?, updated_at = ?, updated_by = ?
                    WHERE account_id = ? AND topic_slug = ? AND version = ?
                    """,
                    (states[decision], now, actor, account, slug, number),
                )
            self.db.conn.commit()
        journal.record_decision(
            self.db,
            account_id=account,
            kind=KIND_ADMIN_DECISION,
            trigger=decision,
            outcome={DECISION_APPROVE: "approved", DECISION_REJECT: "rejected"}.get(decision, decision),
            actor=actor,
            topic_slug=slug,
            brief_version=number,
            tier=found.tier,
            primary_code=found.primary_code,
            codes=found.codes,
            conditions=chosen if decision == DECISION_APPROVE else (),
            comment=comment,
            refers_to=journal.latest_verdict_id(self.db, account, slug, number),
            policy_version=self.policy_version,
        )
        if found.level == LEVEL_NICHE:
            # An approval puts the niche in force; a «no» to a niche the gates
            # sent back ends the edition it kept (`last_allowed`).
            self.service.editorial_by_owner.invalidate(account)
        updated = self.version(account, slug, number)
        assert updated is not None
        return updated

    # --- the gates of a plan send a topic back (`07` §1.2) --------------------------------

    def reviewed(self, found: BriefVersion) -> bool:
        """Whether the administrator approved this version under the policy in force: their look stands for it."""

        return found.approved_by is not None and found.approved_policy_version == self.policy_version

    def hold_for_review(
        self, owner: str | None, slug: str, number: int, *, actor: str, reasons: Sequence[str] = ()
    ) -> bool:
        """Level Q of `07` §1.2: three queries of the version's plan in a row stopped by the gates -- «тема на ручную проверку».

        The version in force goes back to «на одобрении»: nothing goes out on
        it (gate Q1, I-D4) until the administrator approves it, and their
        approval under this policy stands -- the next plan of the version is
        not sent back again (`reviewed`). `reasons` -- the gates' codes of the
        queries stopped, for the journal of decisions and the administrator's
        queue; never a query. The moderator is told that the automatic check
        of the search sent the topic to the administrator, and nothing of the
        gates (`held_for_review`, the serializers). Whether this call sent it
        back: a version no longer in force is left as it is.
        """

        account = self._account(owner)
        found = self.version(account, slug, number)
        if found is None or found.state != STATE_ACTIVE or self.reviewed(found):
            return False
        now = utc_now_naive().isoformat()
        with self.db.lock:
            cursor = self.db.conn.execute(
                """
                UPDATE topic_briefs SET state = ?, updated_at = ?, updated_by = ?
                WHERE account_id = ? AND topic_slug = ? AND version = ? AND state = ?
                """,
                (STATE_PENDING, now, actor, account, slug, number, STATE_ACTIVE),
            )
            self.db.conn.commit()
        if cursor.rowcount != 1:
            return False
        journal.record_decision(
            self.db,
            account_id=account,
            kind=journal.KIND_QUERY_REVIEW,
            trigger=journal.TRIGGER_QUERY_GATES,
            outcome=journal.OUTCOME_HELD,
            actor=actor,
            topic_slug=slug,
            brief_version=number,
            tier=found.tier,
            primary_code=found.primary_code,
            codes=found.codes,
            comment=", ".join(dict.fromkeys(reasons)) or None,
            refers_to=journal.latest_verdict_id(self.db, account, slug, number),
            policy_version=self.policy_version,
        )
        # The administrator's notice beside the queue, as for a paused input:
        # the topic by its slug, never a query nor a gate -- the owner reads
        # their own journal, and a gate's code would tell them how near their
        # words came to a refusal (POL-02). The codes are the queue's.
        record_event(
            self.db,
            EVENT_TOPIC_HELD_FOR_REVIEW,
            OUTCOME_DENIED,
            account_id=account,
            payload={"topic_slug": slug, "version": number, "level": found.level},
        )
        if found.level == LEVEL_NICHE:
            self.service.editorial_by_owner.invalidate(account)
        logger.warning("topic policy: a version of %s/%s went back to the administrator (query gates)", account, slug)
        return True

    # --- a new policy version (POL-07) ----------------------------------------------------

    _STALE = "state IN (?, ?) AND (policy_version IS NULL OR policy_version != ?)"

    def _has_stale(self) -> bool:
        with self.db.lock:
            row = self.db.conn.execute(
                f"SELECT 1 FROM topic_briefs WHERE {self._STALE} LIMIT 1",
                (STATE_ACTIVE, STATE_PENDING, self.policy_version),
            ).fetchone()
        return row is not None

    def stale_versions(self) -> list[BriefVersion]:
        """The versions in force or awaiting a decision whose verdict is not under the policy in force."""

        with self.db.lock:
            rows = self.db.conn.execute(
                f"SELECT * FROM topic_briefs WHERE {self._STALE} ORDER BY id",
                (STATE_ACTIVE, STATE_PENDING, self.policy_version),
            ).fetchall()
        return [BriefVersion.from_row(row) for row in rows]

    def request_scan(self) -> None:
        """Have the next turn look for stale versions: something wrote one at run time."""

        self._next_scan = 0.0

    def reclassify_stale(self, *, actor: str = RECLASSIFY_ACTOR, until: Callable[[], bool] | None = None) -> int:
        """Every stale version through level T again, the platform paying (POL-07, as written). How many changed.

        Called by the `discovery` job (`run_v2`) with its deadline in `until`:
        no version once `until()` says the turn is spent, not even the first
        -- its two votes are paid calls of their own, and the next turn's
        cutoffs wait for them (G-S2 F-1); the rest is the next turn's. A version of an owner in
        `off` stays stale -- nothing goes out on it anyway (I-D4) -- and waits
        for the owner's next mode; a version whose vote failed waits
        `RECLASSIFY_RETRY_SECONDS`; a spent month of the platform ends the
        pass. What is left waits an hour before the next look, so an owner in
        `off` costs no turn a query.
        """

        now = self._monotonic()
        if now < self._next_scan:
            return 0
        done = 0
        left = False
        platform = self.service.admin_account_id
        for found in self.stale_versions():
            key = (found.account_id, found.topic_slug, found.version)
            if self._retry_after.get(key, 0.0) > now:
                left = True
                continue
            if until is not None and until():
                # The turn is spent: the next one goes on from here.
                self._next_scan = 0.0
                return done
            if modes.mode_for(self.service, found.account_id) == modes.MODE_OFF:
                left = True
                continue
            try:
                verdict = self.topic_level.classify(
                    found.account_id,
                    found.draft().subject(),
                    trigger=journal.TRIGGER_RECLASSIFY,
                    actor=actor,
                    topic_slug=found.topic_slug,
                    brief_version=found.version,
                    payer=platform,
                )
            except modes.DiscoveryOff:
                left = True
                continue
            except BudgetExhausted:
                # The platform's month, or its ceiling of the day -- reached, or
                # unmeasurable without a dollar rate (`app/discovery/limits.py`).
                logger.warning("topic policy: the platform may not pay now; the reclassification waits")
                left = True
                break
            if any(vote.status == VOTE_FAILED for vote in verdict.votes):
                # An outage, not an answer: the version stays stale and is tried later.
                self._retry_after[key] = self._monotonic() + RECLASSIFY_RETRY_SECONDS
                left = True
                continue
            self._retry_after.pop(key, None)
            self._apply_reclassification(found, verdict, actor)
            done += 1
        self._next_scan = self._monotonic() + RECLASSIFY_RETRY_SECONDS if left else math.inf
        return done

    def _apply_reclassification(self, found: BriefVersion, verdict: Verdict, actor: str) -> None:
        if verdict.outcome == OUTCOME_REFUSED:
            state = STATE_STOPPED
        elif verdict.outcome == OUTCOME_ALLOWED:
            state = STATE_ACTIVE
        else:
            state = STATE_PENDING
        now = utc_now_naive().isoformat()
        with self.db.lock:
            if state == STATE_ACTIVE and found.state != STATE_ACTIVE:
                self._supersede_in_force(found.account_id, found.topic_slug, now, actor)
            self.db.conn.execute(
                """
                UPDATE topic_briefs
                SET state = ?, tier = ?, verdict = ?, primary_code = ?, codes_json = ?, policy_version = ?,
                    conditions_json = ?, updated_at = ?, updated_by = ?
                WHERE account_id = ? AND topic_slug = ? AND version = ?
                """,
                (
                    state, verdict.tier, verdict.outcome, verdict.primary,
                    json.dumps(list(verdict.codes), ensure_ascii=False), verdict.policy_version,
                    json.dumps(list(verdict.conditions)), now, actor,
                    found.account_id, found.topic_slug, found.version,
                ),
            )
            self.db.conn.commit()
        if found.level == LEVEL_NICHE:
            self.service.editorial_by_owner.invalidate(found.account_id)
