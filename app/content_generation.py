from __future__ import annotations

import base64
import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from app.body_length import (
    BodyLength,
    block_paragraphs,
    en_body_length,
    env_body_length,
)
from app.config import Settings
from app.dedup import source_link_language, unique_news_items, unique_source_links
from app.dossier import (
    MIN_QUESTIONS,
    REASON_NO_SHEET,
    REASON_THIN_SOURCES,
    AuthorDossier,
    dossier_sources,
    parse_dossier,
    thin_sources,
)
from app.edition import AI_EDITION, NEWS_EDITION, Edition, rubric_edition
from app.editorial_chain import (
    CHAIN_PROTOCOL_VERSION,
    FactCheckResult,
    assign_issue_ids,
    parse_fact_check_result,
    parse_issue_resolution,
    pick_best_checked,
    protocol_claims,
    round_record,
    text_sha,
)
from app.editorial_review import (
    HEADLINE_MAX_CHARS,
    ReviewCandidate,
    ReviewIssue,
    criteria_for,
    deterministic_checks,
    fit_to_max,
    is_ready,
    length_blockers,
    length_gap,
    looks_like_headline,
    mark_length_remarks,
    messenger_blockers,
    messenger_criteria,
    messenger_deterministic_checks,
    normalize_messenger_layout,
    normalize_moderator_notes,
    normalize_structure,
    parse_json_object,
    parse_review,
    trim_messenger_to_limit,
)
from app.generation_profile import (
    GenerationPreset,
    GenerationProfile,
    apply_thinking_token_floor,
    default_preset,
    effective_image_preset,
    effective_text_preset,
    resolve_image_value,
    resolve_text_params,
    thinking_on_for_call,
)
from app.http_client import (
    TRANSIENT_ERROR_MARKERS,
    credential_insecure_retry_allowed,
    is_transient_error,
    post_bytes,
    post_json,
    short_error,
)
from app.job_progress import report_prompt
from app.knowledge import (
    REASON_DISABLED,
    REASON_NO_ANSWER,
    REASON_UNPARSEABLE,
    REASON_VETO,
    KnowledgeSheet,
    parse_knowledge,
)
from app.models import NormalizedNewsItem, SourceLink
from app.prompts import (
    DZEN_ADAPT,
    EDITORIAL_REVIEW,
    EDITORIAL_REVISION,
    FACT_CHECK,
    IMAGE_PROMPT,
    LOCAL_COVER,
    MESSENGER_ADAPT,
    MESSENGER_REVIEW,
    MESSENGER_REVISION,
    MODERATOR_REVISION,
    POST_DOSSIER,
    POST_KNOWLEDGE,
    POST_KNOWLEDGE_RESEARCH,
    POST_SUMMARY,
    POST_SUMMARY_EMPTY,
    SOURCE_TITLES,
    TOPIC_SELECTION,
    TOPIC_SELECTION_LOCAL,
    TRANSLATION,
    WEEKLY_DIGEST,
)
from app.prompts.repair import repair_request
from app.prompts.review import editor_verdict_schema
from app.prompts.sources import source_line
from app.time_utils import utc_now_naive
from app.usage_tracking import (
    UsageRecord,
    chat_usage_record,
    image_usage_record,
    new_call_id,
    normalize_image_model,
    stamp_scope,
)

if TYPE_CHECKING:  # pragma: no cover - typing only; `topic_plan` imports this module
    from app.topic_plan import TopicDefinition, TopicPlan, TopicSnapshot


TOPIC_LABELS_RU = {
    "llm_and_agents": "LLM и агенты",
    "ai_in_business": "ИИ в бизнесе",
    "ai_in_development": "ИИ в разработке",
    "robotics_and_hardware": "робототехника и железо",
    "ai_regulation_and_security": "регулирование и безопасность ИИ",
    "weekly_digest": "недельный AI-дайджест",
}

TOPIC_LABELS_EN = {
    "llm_and_agents": "LLM and agents",
    "ai_in_business": "AI in business",
    "ai_in_development": "AI in development",
    "robotics_and_hardware": "robotics and hardware",
    "ai_regulation_and_security": "AI regulation and security",
    "weekly_digest": "weekly AI digest",
}

# Topic used for the Sunday digest cover; it is not part of `DAILY_TOPICS`.
WEEKLY_DIGEST_TOPIC = "weekly_digest"

# Opening of every digest headline. Marker and title share one line:
# `Недельный дайджест: <название недели>`. The card title is that whole line.
WEEKLY_DIGEST_HEADER = "Недельный дайджест:"
WEEKLY_DIGEST_HEADER_EN = "Weekly digest:"

# Shown instead of a headline while a digest has no body yet, or when the body
# carries nothing but the marker line.
DIGEST_TITLE_FALLBACK = "Недельный дайджест"
DIGEST_TITLE_FALLBACK_EN = "Weekly digest"

# Publication languages. `ru` is the source of truth, `en` is derived from it.
LANGUAGES = ("ru", "en")

# Provider selections a moderator can choose in the console. `auto` keeps the
# `.env` behaviour: the first provider whose credentials are configured wins.
CONTENT_PROVIDER_CHOICES = ("auto", "deepseek", "gigachat", "local")
IMAGE_PROVIDER_CHOICES = ("auto", "yandexart", "local")
# Text LLMs that run the same editorial pipeline. Only the HTTP endpoint, model
# name and access token differ; selection, prompts, quota, review, translation
# and the image-prompt call are identical.
LLM_TEXT_PROVIDERS = ("deepseek", "gigachat")


# The four questions the providers card and the generator both ask, answered
# from `Settings` and a selection alone. They are functions rather than
# generator methods because the card must not read the generator: the
# generator carries whichever owner's selection was applied last, and with
# several owners that is not the selection of the one looking at the card
# (`docs/platform/adr/ADR-002-single-generator-owner-settings.md`).
def content_provider_configured(settings: Settings, provider: str) -> bool:
    if provider == "deepseek":
        return bool(settings.deepseek_api_key)
    if provider == "gigachat":
        return bool(settings.gigachat_api_key)
    return provider in CONTENT_PROVIDER_CHOICES


def image_provider_configured(settings: Settings, provider: str) -> bool:
    if provider == "yandexart":
        return bool(settings.yandex_art_api_key and settings.yandex_art_folder_id)
    return provider in IMAGE_PROVIDER_CHOICES


def resolve_content_provider_for(selection: str | None, settings: Settings) -> str:
    """Provider for the next text call: the selection, then `.env`, then auto."""
    chosen = selection or settings.content_provider
    if chosen in {"deepseek", "gigachat", "local"}:
        return chosen
    if settings.deepseek_api_key:
        return "deepseek"
    if settings.gigachat_api_key:
        return "gigachat"
    return "local"


def resolve_image_provider_for(selection: str | None, settings: Settings) -> str:
    """Provider for the next cover: the selection, then `.env`, then auto."""
    chosen = selection or settings.image_provider
    if chosen in {"yandexart", "local"}:
        return chosen
    return "yandexart" if image_provider_configured(settings, "yandexart") else "local"

# Chat calls that must not inherit a custom sampling profile. A warm preset with
# thinking or a tiny max_tokens would otherwise break JSON the editor and the
# translators have to return, or time out the author call and skip review.
STRUCTURED_CHAT_KINDS = frozenset(
    {
        "editorial_review",
        "editorial_fact_check",
        "post_knowledge",
        # The author's dossier (`post-author-dossier-v1`).
        "post_dossier",
        "messenger_editorial_review",
        "messenger_editorial_fact_check",
        "topic_selection",
        "source_titles_translation",
        "post_translation",
        "digest_translation",
        # Discovery v2 (`app/discovery/llm_client.py`): a vote of the topic
        # policy answers `policy_verdict.v1` and must not think its way past
        # the schema or the 40 s (`docs/discovery/06-llm.md` §0).
        "policy_check",
        # The brief of a topic, `topic_brief_draft.v2` (step DS-1.6).
        "topic_brief",
        # The plan of search queries, `query_plan.v1` (step DS-2.7).
        "query_plan",
    }
)
CHAT_COMPLETION_TIMEOUT_SECONDS = 40

# Calls whose answer a parser reads as JSON (`structured-answers-v1`): the
# provider is asked for a JSON object, and an answer no parser can read is
# asked for once more. Translations of a body are text and stay out.
JSON_CHAT_KINDS = frozenset(
    {
        "editorial_review",
        "editorial_fact_check",
        "post_knowledge",
        "post_dossier",
        "messenger_editorial_review",
        "messenger_editorial_fact_check",
        "topic_selection",
        "source_titles_translation",
    }
)
# How a provider says it does not take a request body: the format is dropped
# and the request sent again, once per process and provider.
_REFUSED_BODY_MARKERS = ("HTTP 400", "HTTP 422")


def strict_schema(schema: Mapping[str, Any]) -> dict[str, Any]:
    """A schema in the form a strict provider reads: one type per field, unions to their first.

    The catalogue documents a fact-check source as `integer | string`; a strict
    schema names one type, and the parser takes either.
    """

    def walk(node: Any) -> Any:
        if isinstance(node, list):
            return [walk(item) for item in node]
        if not isinstance(node, Mapping):
            return node
        shaped = {key: walk(value) for key, value in node.items()}
        kind = shaped.get("type")
        if isinstance(kind, list):
            shaped["type"] = next((item for item in kind if item != "null"), kind[0])
        return shaped

    return walk(schema)


def response_format_for(
    settings: Settings, provider: str, schema: Mapping[str, Any] | None
) -> dict[str, object] | None:
    """The provider's JSON mode for an answer of this schema; `None` for free text.

    DeepSeek: `{"type": "json_object"}` -- the prompt itself must ask for JSON,
    and every structured prompt of the catalogue does. GigaChat:
    `{"type": "json_schema", "schema": …, "strict": true}` (developers.sber.ru,
    «Сгенерировать ответ», updated 2026-10-07).
    """

    if schema is None or not settings.llm_structured_output:
        return None
    if provider == "deepseek":
        return {"type": "json_object"}
    if provider == "gigachat":
        return {"type": "json_schema", "schema": strict_schema(schema), "strict": True}
    return None

# Calls that read or write the whole article. A longer range an owner chose
# (`app/body_length.py`) means a longer answer, so their budget grows with it:
# the historic 40 seconds were sized for 1400 characters, and a 5000-character
# translation on that budget would time out and leave the post without its
# English edition.
LENGTH_SENSITIVE_KINDS = frozenset(
    {
        "post_summary",
        "post_knowledge",
        "post_dossier",
        "weekly_digest",
        "editorial_review",
        "editorial_fact_check",
        "editorial_revision",
        "moderator_revision",
        "post_translation",
        "digest_translation",
    }
)
LENGTH_BASELINE_CHARS = 1400
LENGTH_SECONDS_PER_THOUSAND = 15

# Display names of the networks, for the editors: the console's credit line and
# the API field `generated_by`. Readers are not shown them -- every public copy
# ends with the AI disclosure instead (`app/ai_disclosure.py`).
PROVIDER_LABELS = {
    "deepseek": "DeepSeek",
    "gigachat": "GigaChat",
    "yandexart": "Alice AI ART",
    "local": "Local",
    "auto": "Auto",
}


# The plural a Latin word takes: `agent` finds `agents` and nothing longer --
# not `agency`, not `promptly`. Shared by the domain gate and topic keywords.
LATIN_PLURAL_SUFFIX = r"(?:e?s)?"


def _has_cyrillic(text: str) -> bool:
    return any("Ѐ" <= char <= "ӿ" for char in text)


# Vocabulary of this publication's subject, used to keep material that is not
# about AI at all out of a post's `Источники`. Deliberately broad and stemmed
# (`нейросет` covers `нейросети`/`нейросетей`, `agent` covers `agents`): it is a
# domain gate, not a relevance ranking -- that job belongs to topic keywords.
@lru_cache(maxsize=None)
def _domain_term_pattern(term: str) -> re.Pattern[str]:
    """Matcher for one domain term, tuned to how its language inflects.

    A Cyrillic term is given as a stem and matches the whole word family
    (`нейросет` -> `нейросети`, `нейросетей`). A Latin term takes only a plural,
    so `ai` does not fire inside `Airlines` and `agent` still matches `agents`.
    """
    body = re.escape(term)
    if _has_cyrillic(term):
        return re.compile(rf"(?<!\w){body}\w*")
    return re.compile(rf"(?<!\w){body}{LATIN_PLURAL_SUFFIX}(?!\w)")


AI_DOMAIN_TERMS: tuple[str, ...] = (
    "ai", "artificial intelligence", "machine learning", "deep learning",
    "neural", "llm", "gpt", "chatgpt", "claude", "gemini", "openai", "anthropic",
    "copilot", "transformer", "agent", "prompt", "inference", "dataset",
    "ии", "искусственн", "интеллект", "нейросет", "нейронн", "машинное обучени",
    "алгоритм", "чат-бот", "чатбот", "генеративн", "датасет", "языков модел",
)

# What a short day says when its owner takes no other material: the owner's
# top-up with AI material is off (`ContentGenerator.ai_top_up`, step DS-0b.2),
# and the day is an honest thin one. The desk shows it where it showed what a
# top-up borrowed (`topic_selection_reason`, the day's summary).
NO_TOP_UP_REASON = "not topped up: this owner's day takes on-topic material only"

# A topic keyword is found as a whole word; this mark at the end of a word asks
# for every word that begins with it (`нейросет*`). The rule and why --
# `ContentGenerator.topic_relevance`.
KEYWORD_FORMS_MARKER = "*"

# Fewer letters than this before the mark, and the mark is ignored: the word is
# found whole. A stem that short runs on into words of other families -- `ai*`
# would find `airlines`, `чип*` `чипсы`, `рос*` `Россия` -- and the forms of
# such a word are few enough to list (чипы, чипов).
MIN_FORMS_STEM_LETTERS = 4

# A keyword with no word in it; the callers drop blank keywords before asking.
_NEVER_MATCHES = re.compile(r"(?!)")
# The forms marks that end a word with something else in it.
_MARK = re.escape(KEYWORD_FORMS_MARKER)
_FORMS_MARKS = re.compile(rf"(?<=[^\s{_MARK}]){_MARK}+(?=\s|$)")


def _forms_stem(word: str) -> str | None:
    """The part of `word` before its forms mark, if the mark counts; else `None`."""

    stem = word.rstrip(KEYWORD_FORMS_MARKER)
    if stem == word or sum(char.isalpha() for char in stem) < MIN_FORMS_STEM_LETTERS:
        return None
    return stem


def query_keyword(keyword: str) -> str:
    """`keyword` as a search query takes it: the forms mark of each word dropped.

    GNews reads special characters only inside quotes
    (`docs/discovery/04-retrieval.md` §2), so `нейросет*` goes out as `нейросет`,
    the query this keyword made before the mark existed. A keyword without the
    mark goes out exactly as written.
    """

    return _FORMS_MARKS.sub("", keyword)


@lru_cache(maxsize=4096)
def _topic_keyword_pattern(keyword: str) -> re.Pattern[str]:
    """Matcher for one lower-cased topic keyword, by the rule of `topic_relevance`.

    Each word of the keyword is found whole, unless it ends with the forms mark
    and keeps `MIN_FORMS_STEM_LETTERS` letters before it: then the words that
    begin with that stem (`языков* модел*` finds `языковых моделей`). A mark
    anywhere else is the character itself, and so is a word of marks alone. A
    Latin last word found whole also finds its plural. Bounded cache: keywords
    come from every owner's plan, not from a fixed list.
    """
    words = keyword.split()
    if not words:
        return _NEVER_MATCHES
    parts: list[str] = []
    open_end = False
    for word in words:
        stem = _forms_stem(word)
        open_end = stem is not None
        if stem is not None:
            parts.append(re.escape(stem) + r"\w*")
        else:
            parts.append(re.escape(word.rstrip(KEYWORD_FORMS_MARKER) or word))
    body = r"\s+".join(parts)
    if open_end:
        return re.compile(rf"(?<!\w){body}")
    last = words[-1].rstrip(KEYWORD_FORMS_MARKER) or words[-1]
    plural = "" if _has_cyrillic(last) else LATIN_PLURAL_SUFFIX
    return re.compile(rf"(?<!\w){body}{plural}(?!\w)")


def coerce_selection_index(value: object) -> int | None:
    """A 1-based index token from a model's JSON, or `None` if it is not a whole number.

    GigaChat often returns `"1"` or `1.0` instead of `1`. `bool` is rejected because
    it is a subclass of `int` in Python and would otherwise steal index 1.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not value.is_integer():
            return None
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            as_int = int(text)
        except ValueError:
            try:
                as_float = float(text)
            except ValueError:
                return None
            if not as_float.is_integer():
                return None
            return int(as_float)
        return as_int
    return None


def parse_selected_indices(
    answer: str | None,
    *,
    item_count: int,
    limit: int,
) -> list[int]:
    """Zero-based unique indices from a topic-selection JSON answer."""
    if not answer or item_count <= 0 or limit <= 0:
        return []
    # Read like every structured answer (`structured-answers-v1`); the order of
    # the indices is the ranking the quota keeps (`source-relevance-order-v1`).
    payload = parse_json_object(answer)
    selected_indices = payload.get("selected_indices", [])
    if not isinstance(selected_indices, list):
        return []
    unique_zero_based: list[int] = []
    seen: set[int] = set()
    for value in selected_indices:
        number = coerce_selection_index(value)
        if number is None:
            continue
        idx = number - 1
        if 0 <= idx < item_count and idx not in seen:
            unique_zero_based.append(idx)
            seen.add(idx)
        if len(unique_zero_based) >= limit:
            break
    return unique_zero_based


def _source_identity(item: NormalizedNewsItem) -> tuple[str, str]:
    url = item.canonical_url.strip().casefold()
    title = " ".join((item.title or "").split()).casefold()
    return url, title


def _item_in_pool(pool: list[NormalizedNewsItem], item: NormalizedNewsItem) -> bool:
    url, title = _source_identity(item)
    for existing in pool:
        existing_url, existing_title = _source_identity(existing)
        if url and existing_url and url == existing_url:
            return True
        if title and existing_title and title == existing_title:
            return True
    return False


def topic_label(topic: str, language: str = "ru") -> str:
    labels = TOPIC_LABELS_EN if language == "en" else TOPIC_LABELS_RU
    return labels.get(topic, topic)


_GENERIC_HEADLINES = frozenset(
    {
        "заголовок",
        "заголовок одной строкой",
        "<заголовок одной строкой>",
        "title",
        "headline",
        "название дайджеста",
        "<название дайджеста>",
        "<заголовок поста>",
        "<название рубрики>: <заголовок поста>",
        "<название, выведенное из текстов постов недели>",
        "недельный дайджест: <название, выведенное из текстов постов недели>",
    }
)


def headline_prefix(label: str) -> str:
    """`LLM и агенты:` — the left-hand side of a required first line."""
    text = " ".join((label or "").split())
    if not text:
        return ""
    return text if text.endswith(":") else f"{text}:"


def _strip_headline_prefixes(first: str, *prefixes: str) -> str:
    """The first line without its leading markers, however many times repeated.

    A model shown an already prefixed body sometimes prefixes it once more
    («Рубрика: Рубрика: заголовок»), so stripping runs until the line stops
    opening with a known marker.
    """
    line = first.strip()
    markers: list[str] = []
    seen: set[str] = set()
    for item in (*prefixes, WEEKLY_DIGEST_HEADER, WEEKLY_DIGEST_HEADER_EN):
        marker = headline_prefix(item) if item else ""
        if not marker or marker in seen:
            continue
        seen.add(marker)
        markers.append(marker)
    stripped = True
    while stripped and line:
        stripped = False
        for marker in markers:
            if line.startswith(marker):
                line = line[len(marker) :].strip()
                stripped = True
                break
    return line


def _headline_key(text: str) -> str:
    """Comparison form of one headline part: case, quotes and edge punctuation off."""
    return " ".join((text or "").split()).casefold().strip("«»\"'<>.,;:!?-— ")


def _drop_label_echo(title: str, label: str) -> tuple[str, bool]:
    """Title without the colon-separated parts that only repeat the rubric.

    Under the rubric «ИИ в городской среде» a weaker model answers
    «Технологии: ИИ в городской среде»: it invents a rubric for the left side and
    puts the real rubric where the headline belongs. Prefixing that line yields
    «ИИ в городской среде: Технологии: ИИ в городской среде». The parts that say
    nothing but the rubric are dropped, and the flag reports that this happened —
    what such a line leaves behind is usually not a headline either.
    """
    marker = _headline_key(label)
    if not marker:
        return title, False
    present = [part.strip() for part in title.split(":") if part.strip()]
    kept = [part for part in present if _headline_key(part) != marker]
    if len(kept) == len(present):
        return title, False
    return ": ".join(kept), True


def _is_headline_content(title: str) -> bool:
    """Whether what is left of a headline still states a fact or asks a question.

    Consulted only after a rubric echo was removed: such a line usually leaves
    behind a second rubric-like word («Технологии»), which names nothing.
    """
    text = title.strip()
    if not text:
        return False
    if text.endswith("?"):
        return True
    return len(text.split()) >= 3


def _headline_from_lead(body: str) -> str:
    """A headline recovered from the opening paragraph of the same body, or `""`.

    Nothing is invented: the first sentence of the lead is the fact the material
    opens with. Subheading lines end with a colon and are skipped.
    """
    for raw in (body or "").splitlines():
        line = " ".join(raw.split())
        if not line or line.endswith(":"):
            continue
        sentence = re.split(r"(?<=[.!?])\s", line, maxsplit=1)[0]
        words = sentence.strip().rstrip(".!").split()
        if len(words) < 4:
            continue
        return " ".join(words[:10]).rstrip(" ,;:.-—")
    return ""


def _orphaned_title(rest: str, prefix: str) -> tuple[str, str]:
    """The title the old split cut off the rubric, and the body without it.

    Before `headline-title-case-v1` the first line «Рубрика: название» with a
    lowercase title was split as a glued subheading: the rubric stayed alone on
    the first line and the title became a block of its own. Such a block is one
    line, one sentence and no subheading; it fits the headline beside the
    prefix (`looks_like_headline`). A lead paragraph ends with a full stop, so
    it never qualifies. Returns `("", rest)` when the next block is not one.
    """
    blocks = re.split(r"\n{2,}", rest.strip(), maxsplit=1)
    candidate = blocks[0].strip() if blocks else ""
    budget = HEADLINE_MAX_CHARS - len(prefix) - 1
    if (
        not candidate
        or "\n" in candidate
        or len(candidate) > budget
        or len(blocks) < 2
        or not looks_like_headline(candidate)
    ):
        return "", rest
    return candidate, blocks[1]


def restore_orphaned_title(body: str, prefix: str, *, fallback_title: str = "") -> str:
    """The repair of `ensure_prefixed_headline` for an orphaned title, and nothing else.

    A stored draft is the moderator's text: an extra review cycle must not
    rewrite a first line they chose. Only the shape the old split left -- the
    rubric with nothing or the fallback name after it, the title as the next
    block (`_orphaned_title`) -- is joined back; any other body comes back as
    it was.
    """
    marker = headline_prefix(prefix)
    text = (body or "").strip()
    first, _, rest = text.partition("\n")
    if not marker or not first.strip().startswith(marker):
        return body
    title = _strip_headline_prefixes(first, marker)
    if title and _headline_key(title) != _headline_key(fallback_title):
        return body
    orphan, remainder = _orphaned_title(rest, marker)
    if not orphan:
        return body
    return f"{_fit_prefixed_headline(marker, orphan)}\n\n{remainder.strip()}"


def _headline_line(prefix: str, label: str, title: str) -> str:
    """`{prefix} {title}`, or the rubric alone when the title is only the rubric.

    Nothing was recovered beyond the rubric itself — a fallback name equal to it,
    say — and a line that names it on both sides of the colon is exactly the
    defect this module removes. The rubric without a hanging colon is the same
    neutral form `digest_headline()` falls back to.
    """
    if label and _headline_key(title) == _headline_key(label):
        return _fit_prefixed_headline("", label)
    return _fit_prefixed_headline(prefix, title)


def _fit_prefixed_headline(prefix: str, title: str) -> str:
    prefix = headline_prefix(prefix)
    title = " ".join((title or "").split())
    budget = HEADLINE_MAX_CHARS - len(prefix) - (1 if prefix else 0)
    if budget < 1:
        return f"{prefix} {title}".strip()[:HEADLINE_MAX_CHARS]
    if len(title) > budget:
        title = title[:budget].rstrip(" ,;:-")
    return f"{prefix} {title}".strip()


def ensure_prefixed_headline(
    body: str,
    prefix: str,
    *,
    fallback_title: str = "",
) -> str:
    """Guarantee the first line is `{prefix}: {title}`, idempotently.

    Replaces a copied skeleton word such as «Заголовок» and drops a title that
    only echoes the rubric back, which prefixing would otherwise turn into
    «ИИ в городской среде: Технологии: ИИ в городской среде».

    Does not invent a title. A copied skeleton word means the model wrote no
    headline at all, so `fallback_title` names the material. An echoed rubric
    means it wrote a first line and filled it with the rubric, so the opening
    sentence of the same body is closer to the material than a fallback that
    would name the rubric a second time.

    A bare rubric -- or the fallback a body stored before
    `headline-title-case-v1` already carries -- followed by a one-line title
    block takes that title back (`_orphaned_title`).
    """
    prefix = headline_prefix(prefix)
    label = prefix.rstrip(":")
    fallback = " ".join((fallback_title or label).split())
    text = (body or "").strip()
    if not text:
        return _headline_line(prefix, label, fallback)
    first, _, rest = text.partition("\n")
    title = _strip_headline_prefixes(first, prefix)
    generic = title.casefold().strip("<>. ")
    if not title or _headline_key(title) == _headline_key(fallback):
        orphan, remainder = _orphaned_title(rest, prefix)
        if orphan:
            title, rest = orphan, remainder
    if not title or generic in _GENERIC_HEADLINES:
        title = fallback
    else:
        title, echoed = _drop_label_echo(title, label)
        if echoed and not _is_headline_content(title):
            title = _headline_from_lead(rest) or fallback
    line = _headline_line(prefix, label, title)
    remainder = rest.lstrip("\n").strip()
    if remainder:
        return f"{line}\n\n{remainder}"
    return line


def digest_headline(body: str | None, language: str = "ru") -> str:
    """Title of a weekly digest: the first line of its body, prefix included.

    A digest opens with `Недельный дайджест: <название>` (English: `Weekly
    digest: <name>`). That whole line is the card title; the week the digest
    covers belongs to the subtitle. A body that is empty or holds nothing but
    the marker falls back to a neutral label without a hanging colon.
    """

    fallback = DIGEST_TITLE_FALLBACK_EN if language == "en" else DIGEST_TITLE_FALLBACK
    preferred = WEEKLY_DIGEST_HEADER_EN if language == "en" else WEEKLY_DIGEST_HEADER
    markers = (WEEKLY_DIGEST_HEADER, WEEKLY_DIGEST_HEADER_EN)
    for raw_line in str(body or "").splitlines():
        line = raw_line.strip()
        line = line.replace("**", "").replace("__", "").replace("`", "").lstrip("# ").strip()
        if not line:
            continue
        if any(line == marker or line == marker.rstrip(":") for marker in markers):
            continue
        if line.startswith(WEEKLY_DIGEST_HEADER) or line.startswith(WEEKLY_DIGEST_HEADER_EN):
            return line[:HEADLINE_MAX_CHARS]
        return f"{preferred} {line}"[:HEADLINE_MAX_CHARS]
    return fallback


def provider_label(provider: str | None) -> str:
    """Human-readable name of a generation provider, e.g. `deepseek` -> `DeepSeek`."""
    if not provider:
        return ""
    return PROVIDER_LABELS.get(provider, provider)


def uses_standard_sampling(kind: str) -> bool:
    """True when `kind` must send the standard temperature body, not the preset."""
    return kind in STRUCTURED_CHAT_KINDS


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def _message_text(content: Any) -> str:
    """Visible assistant text. `reasoning_content` is never the answer."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str) and item.strip():
                parts.append(item.strip())
            elif isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str) and text.strip():
                    parts.append(text.strip())
        return "\n".join(parts).strip()
    return str(content).strip()


# Finish reasons with which a provider's content filter, not the model, ends a
# completion. `content` then holds a canned refusal (GigaChat) or what the
# filter left of the answer (DeepSeek) -- text that reads like an answer and
# used to be taken for one: as the post body, the English edition, the cover
# prompt. A filter answers the same request the same way, so nothing retries it.
# GigaChat `blacklist`, «запрос попадает под тематические ограничения»:
# developers.sber.ru/docs/ru/gigachat/api/reference/rest/post-chat (updated
# 2026-09-28, read 2026-10-05). DeepSeek `content_filter`, "content was omitted
# due to a flag from our content filters":
# api-docs.deepseek.com/api/create-chat-completion (read 2026-10-05).
CONTENT_FILTER_FINISH_REASONS = frozenset({"blacklist", "content_filter"})


@dataclass(frozen=True, slots=True)
class ChatCompletionExtract:
    """The user-facing answer plus why a 200 can still be empty."""

    text: str | None
    finish_reason: str = ""
    reasoning_tokens: int | None = None
    empty_detail: str = ""

    @property
    def blocked(self) -> bool:
        """The provider's content filter ended the completion, not the model."""
        return self.finish_reason in CONTENT_FILTER_FINISH_REASONS


def extract_chat_completion(
    response: dict[str, Any] | None,
    *,
    max_tokens: int | None = None,
    provider: str = "",
) -> ChatCompletionExtract:
    """Read `message.content` without treating reasoning as the post body.

    DeepSeek thinking returns HTTP 200 with `content` null or blank when
    `max_tokens` was spent on `reasoning_content`. `.strip()` on a null field
    used to crash; a bare "empty completion" hid `finish_reason=length`.

    A completion a content filter ended carries no answer, whatever its
    `content` says; `provider` only names whose filter it was.
    """
    if not isinstance(response, dict):
        return ChatCompletionExtract(text=None, empty_detail="empty completion")
    choices = response.get("choices")
    choice = choices[0] if isinstance(choices, list) and choices else {}
    if not isinstance(choice, dict):
        choice = {}
    message = choice.get("message")
    if not isinstance(message, dict):
        message = {}
    text = _message_text(message.get("content")) or None
    finish_reason = str(choice.get("finish_reason") or "")
    usage = response.get("usage")
    reasoning_tokens: int | None = None
    if isinstance(usage, dict):
        details = usage.get("completion_tokens_details")
        if isinstance(details, dict):
            reasoning_tokens = _as_int(details.get("reasoning_tokens"))
        if reasoning_tokens is None:
            reasoning_tokens = _as_int(usage.get("reasoning_tokens"))
    if finish_reason in CONTENT_FILTER_FINISH_REASONS:
        source = f"{provider_label(provider)} content filter" if provider else "content filter"
        return ChatCompletionExtract(
            text=None,
            finish_reason=finish_reason,
            reasoning_tokens=reasoning_tokens,
            empty_detail=f"{source} blocked the answer (finish_reason={finish_reason})",
        )
    if text:
        return ChatCompletionExtract(
            text=text,
            finish_reason=finish_reason,
            reasoning_tokens=reasoning_tokens,
        )
    extras: list[str] = []
    if finish_reason:
        extras.append(f"finish_reason={finish_reason}")
    if reasoning_tokens is not None:
        extras.append(f"reasoning_tokens={reasoning_tokens}")
    if max_tokens is not None:
        extras.append(f"max_tokens={max_tokens}")
    detail = "empty completion"
    if extras:
        detail = f"{detail} ({', '.join(extras)})"
    return ChatCompletionExtract(
        text=None,
        finish_reason=finish_reason,
        reasoning_tokens=reasoning_tokens,
        empty_detail=detail,
    )


def _payload_max_tokens(payload: dict[str, object]) -> int | None:
    return _as_int(payload.get("max_tokens"))


def chat_completion_timeout_seconds(
    settings: Settings,
    preset: GenerationPreset,
    kind: str,
    provider: str = "",
    max_body_chars: int = 0,
) -> int:
    """How long a chat call may wait.

    Structured kinds stay on the historic 40s budget and send thinking off, so
    the editor does not inherit V4's default reasoning. An authoring call that
    will actually think — including DeepSeek V4 with the knob left unset — gets
    its own budget, `llm_thinking_timeout_seconds`. Checking only an explicit
    `thinking=enabled` left the default-on case on 40s, which aborted the body
    and skipped editorial review.

    `max_body_chars` is the upper bound of the article's length range: a call
    of `LENGTH_SENSITIVE_KINDS` gets 15 more seconds per thousand characters
    above 1400, never more than the thinking budget.
    """
    extra = 0
    if kind in LENGTH_SENSITIVE_KINDS and max_body_chars > LENGTH_BASELINE_CHARS:
        thousands = -(-(max_body_chars - LENGTH_BASELINE_CHARS) // 1000)
        extra = thousands * LENGTH_SECONDS_PER_THOUSAND
    ceiling = max(CHAT_COMPLETION_TIMEOUT_SECONDS, int(settings.llm_thinking_timeout_seconds))
    if uses_standard_sampling(kind):
        return min(CHAT_COMPLETION_TIMEOUT_SECONDS + extra, ceiling)
    network = provider or preset.content_provider
    if thinking_on_for_call(preset, network):
        return int(settings.llm_thinking_timeout_seconds)
    return min(CHAT_COMPLETION_TIMEOUT_SECONDS + extra, ceiling)


def generated_by_label(content_provider: str | None, image_provider: str | None) -> str:
    """`DeepSeek/Alice AI ART` style credit line for a post or a digest, for the editors."""
    parts = [
        provider_label(content_provider),
        provider_label(image_provider),
    ]
    return "/".join(part for part in parts if part)


def build_chat_payload(
    settings: Settings,
    provider: str,
    system_prompt: str,
    user_prompt: str,
    profile: "GenerationProfile | None" = None,
    kind: str = "",
    response_format: dict[str, object] | None = None,
) -> dict[str, object]:
    """Request body for an OpenAI-compatible chat completion.

    `response_format` is the provider's JSON mode (`response_format_for`);
    without it the body is the one this service always sent.

    Module level for the same reason `build_images_payload` is, and the reason
    has already cost this service once: `scripts/check_sources.py` used to build
    its own DeepSeek body, so it went on reporting a healthy provider while the
    model id it carried had been retired.

    With no profile -- and with the standard preset -- the body is byte-for-byte
    the one this service sent before presets existed: the messages, the 0.2
    temperature that used to be a literal here, and the model id. Every other
    knob is absent until a moderator sets it, which is what makes turning the
    feature on a no-op.

    `kind` chooses sampling, not the model. Structured kinds (editor, fact
    check, translations, topic selection) always send the standard temperature
    body so a warm authoring preset cannot break JSON the rest of the pipeline
    has to parse. The model id still comes from the effective text preset.
    """

    text_preset = effective_text_preset(profile, settings)
    params_preset = (
        default_preset(settings) if uses_standard_sampling(kind) else text_preset
    )
    payload: dict[str, object] = {
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    payload.update(resolve_text_params(params_preset, provider))
    if uses_standard_sampling(kind):
        if provider == "deepseek":
            # V4 thinks when the field is omitted. Structured kinds exist so
            # that a warm authoring preset cannot break JSON; they have to
            # disable thinking, not merely omit it.
            payload["thinking"] = {"type": "disabled"}
            payload.pop("reasoning_effort", None)
    else:
        apply_thinking_token_floor(
            payload,
            thinking_on=thinking_on_for_call(params_preset, provider),
        )
    model = text_preset.model_for(provider, settings)
    if model:
        payload["model"] = model
    if response_format is not None:
        payload["response_format"] = response_format
    return payload


def build_images_payload(
    settings: Settings,
    prompt: str,
    profile: "GenerationProfile | None" = None,
) -> dict[str, object]:
    """Request body for the OpenAI-compatible Images API.

    Module level, and shared with `scripts/check_sources.py` on purpose: that
    smoke test exists to prove this exact body against a live key, and it
    proves nothing if it builds a body of its own -- which is precisely how the
    old YandexART check drifted away from the code it was meant to check.

    `profile` is optional and last so that the two-argument call in that script
    keeps building today's body. A second builder taking a profile would be the
    very drift this helper exists to prevent.
    """

    preset = effective_image_preset(profile, settings)
    model = preset.model_for("yandexart", settings) or settings.yandex_art_model
    payload: dict[str, object] = {
        "model": f"art://{settings.yandex_art_folder_id}/{model}",
        "prompt": prompt,
        "n": 1,
        "response_format": "b64_json",
    }
    size = resolve_image_value(preset, settings, "image_size")
    if size:
        payload["size"] = size
    return payload


def build_images_headers(settings: Settings) -> dict[str, str]:
    """Auth and folder headers for the Images API.

    `x-folder-id` is what the Yandex-native hosts expect; `OpenAI-Project` is
    where the OpenAI SDK puts the `project` argument that Yandex documents as
    the way to pass a folder id to this host. Sending both costs nothing and
    spares a round of 400s if only one of them turns out to be honoured.
    """

    return {
        "Authorization": f"Api-Key {settings.yandex_art_api_key}",
        "x-folder-id": settings.yandex_art_folder_id,
        "OpenAI-Project": settings.yandex_art_folder_id,
    }


# Pause before the single retry of an Images API call. A constant rather than a
# setting: one synchronous call already carries its own timeout budget, and a
# second knob for the gap between two attempts would be tuning noise.
_IMAGES_RETRY_DELAY_SECONDS = 3

# Kept as module-level names because tests and the surface publishers import the
# same classifier; the definition itself moved to `app.http_client`, where both
# it and the raw HTTP helpers live.
_TRANSIENT_ERROR_MARKERS = TRANSIENT_ERROR_MARKERS
_is_transient_error = is_transient_error


def _looks_russian(text: str, *, threshold: float = 0.30) -> bool:
    """Whether `text` is Russian rather than a translation of it.

    Deliberately a script ratio and not language detection: the question is only
    "did the model hand back its input". The threshold sits in a very wide gap --
    an echoed body is ~100% Cyrillic and a half-translated one ~50%, while an
    English edition quoting a Russian name or headline runs to a few percent at
    most. It is set well above that upper end rather than just above zero,
    because the cost of the two errors is not symmetric: a false positive burns
    a retry and can block a publication, a false negative ships one bad edition.
    """

    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return False
    cyrillic = sum(1 for ch in letters if "Ѐ" <= ch <= "ӿ")
    return cyrillic / len(letters) > threshold


# Keys under which a provider may legitimately hand back a cover. The response
# walk visits every key, so these gate what counts as an image and keep an error
# envelope's own URLs from being stored as one.
_IMAGE_URL_KEYS = frozenset({"image_url", "imageUrl", "url", "image"})
_IMAGE_BYTES_KEYS = frozenset({"image", "b64_json", "base64", "imageBytes"})


def _data_uri_from_base64(value: str) -> str | None:
    """Data URI for base64 image bytes, typed by what the bytes actually are.

    The old async API was asked for PNG explicitly through `generationOptions`.
    The Images API has no such field and Yandex documents JPEG, so the media
    type has to be read off the payload instead of assumed. A browser would
    sniff past a wrong label; Telegram is not guaranteed to.
    """

    # `validate=True` rejects any character outside the base64 alphabet, and that
    # includes the newlines a REST payload is entitled to wrap its base64 in.
    # Dropping whitespace first keeps the strictness where it belongs -- on the
    # actual data -- instead of turning a transport convention into a lost cover
    # and, because `image_required` is on, a discarded draft.
    compact = "".join(value.split())
    try:
        raw = base64.b64decode(compact, validate=True)
    except Exception:
        return None
    if raw.startswith(b"\xff\xd8\xff"):
        media_type = "image/jpeg"
    elif raw.startswith(b"\x89PNG\r\n\x1a\n"):
        media_type = "image/png"
    elif raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        media_type = "image/webp"
    elif raw.startswith(b"GIF8"):
        media_type = "image/gif"
    elif raw[4:8] == b"ftyp" and raw[8:12] in {b"avif", b"avis"}:
        media_type = "image/avif"
    elif raw[4:8] == b"ftyp" and raw[8:12] in {b"heic", b"heix", b"heim", b"heis"}:
        media_type = "image/heic"
    else:
        # Not any format a browser renders. Guessing `image/png` here used to let
        # an error payload through as a cover; refusing is honest and the caller
        # already has a failure path (`last_image_error` -> `image_generation_error`).
        return None
    return f"data:{media_type};base64,{compact}"


@dataclass(slots=True)
class DraftContent:
    body_ru: str
    source_links: list[SourceLink]
    image_url: str | None
    body_en: str | None = None


logger = logging.getLogger(__name__)


@dataclass(slots=True)
class PromptLogEntry:
    """One model call in the audit trail shown under "Generation prompts".

    `response` and `round` exist for the editorial review: a dialogue between an
    author agent and an editor agent is unreadable without the answers, and the
    round number is what tells a reader which exchange they are looking at.
    Single-shot calls leave `round` at 0 and render without it.

    `call_id` is shared with the rows this call leaves in the spend ledger, so
    a bill can be traced back to the prompt that ran it up. The prompt log
    never carries money: costs are repriced in the ledger, and a number here
    would go stale in `metadata_json`.
    """

    kind: str
    provider: str
    system_prompt: str
    user_prompt: str
    response: str = ""
    round: int = 0
    created_at: str = field(default_factory=lambda: utc_now_naive().isoformat())
    call_id: str = field(default_factory=new_call_id)

    def as_dict(self) -> dict[str, str]:
        return {
            "kind": self.kind,
            "provider": self.provider,
            "system_prompt": self.system_prompt,
            "user_prompt": self.user_prompt,
            "response": self.response,
            "round": str(self.round) if self.round else "",
            "created_at": self.created_at,
            "call_id": self.call_id,
        }


class ContentGenerator:
    """Content/image generator with real-provider and local fallback modes."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        # Providers that refused the JSON mode in this process (`_complete_text`).
        self._refused_formats: set[str] = set()
        self._gigachat_token: str | None = None
        self._gigachat_token_exp_ms: int = 0
        self._prompt_logs: list[PromptLogEntry] = []
        # Spend ledger. The service installs a sink that writes straight to the
        # database; without one (tests, scripts) records collect in memory and
        # `drain_usage_records()` hands them over. Written at the moment a
        # response arrives, not when a draft is saved: a draft that fails
        # validation after the model answered is still a bill.
        self.usage_sink: Callable[[UsageRecord], None] | None = None
        self._usage_records: list[UsageRecord] = []
        # The `image_generation` prompt-log entry whose call the Images API is
        # currently serving, so its ledger rows share the entry's `call_id`.
        self._active_image_call: PromptLogEntry | None = None
        self.last_image_error: str | None = None
        self._last_request_error: str | None = None
        # Set by `_complete_text()` on every path that returns no text, so a
        # caller that falls back to the offline template can say what happened.
        self._last_completion_error: str | None = None
        # Whether that path was a provider's content filter. A loop that spends
        # its second attempt on an empty answer stops on this one instead.
        self._last_completion_blocked = False
        # Moderator-selected providers; `None` keeps the `.env` configuration.
        self.content_provider_override: str | None = None
        self.image_provider_override: str | None = None
        # Moderator-edited topic catalogue; `None` keeps the `.env` topics and the
        # built-in label tables. Injected by `AINewsService`, never read from disk here.
        self.topic_catalogue: "TopicPlan | None" = None
        self.generation_profile: GenerationProfile | None = None
        # The owner's edition: the niche every prompt speaks for
        # (`app/edition.py`). `None` is a moderator, who has no niche of their
        # own before a brief: each prompt then names the rubric of its material.
        # Told by `EditorialSettings.apply_to` with the rest of the owner's
        # settings; a bare generator -- scripts, the lab, the tests -- speaks for
        # the administrator, as it always has.
        self.edition: Edition | None = AI_EDITION
        # Whether a short day borrows other AI material (`AI_DOMAIN_TERMS`,
        # `expand_topic_pool`, `select_topic_pool`): the owner's setting of
        # step DS-0b.2, told by `EditorialSettings.apply_to` like the edition.
        # On for the administrator, whose niche is AI, and for a bare generator.
        self.ai_top_up = True
        # The article's length range (`app/body_length.py`): the owner's saved
        # one, told by `EditorialSettings.apply_to`, and a one-off or frozen
        # range scoped to one job (`body_length_scope`), which `apply_to` never
        # touches -- a nested `owner_generation` re-applies the owner's settings
        # in the middle of a job, and a plain override would be wiped by it.
        self._owner_body_length: BodyLength | None = None
        self._body_length_scope: BodyLength | None = None
        # Provider that actually produced the last text/cover, recorded in draft
        # metadata and shown in the public subtitle.
        self.last_content_provider: str | None = None
        # Why the text LLM produced nothing, when it produced nothing. The body
        # then comes from the offline template, and `last_content_provider` says
        # `local` -- correctly, but without ever saying why. A retired model id
        # went unnoticed for weeks behind exactly that silence, so the reason now
        # travels beside the provider, the way `last_translation_error` does.
        self.last_content_error: str | None = None
        self.last_image_provider: str | None = None
        # The prompt the cover was actually generated from, and who wrote it:
        # 'llm' for the art-director call, 'moderator' for a prompt typed in the
        # console, 'local' for the offline SVG template. Persisted next to the
        # bytes in `post_image_links`, so a moderator looking at a cover they do
        # not like can read the prompt that produced it instead of guessing.
        self.last_image_prompt: str | None = None
        self.last_image_prompt_source: str | None = None
        self.last_translation_provider: str | None = None
        self.last_translation_error: str | None = None
        self.last_source_titles_error: str | None = None
        # Protocol of the last author/editor review, persisted into draft
        # metadata and rendered as the quality panel in the Editorial desk.
        self.last_editorial_review: dict[str, object] = {}
        # The source lines the last post was written and checked against,
        # persisted as `metadata_json.source_digest_json` so a later review
        # checks the draft against the same evidence (`editorial-chain-handoff-v1`).
        self.last_source_digest: list[str] = []
        # The knowledge sheet of the last post (`app/knowledge.py`): whether it
        # ran, what survived the veto, why it failed. Persisted as
        # `metadata_json.knowledge_json` and read back by a review of the draft.
        self.last_knowledge: dict[str, object] = {}
        # The author's dossier of the last post (`app/dossier.py`): what
        # survived the veto, or why there is none. Empty while the switch is
        # off, so nothing is stored then (`metadata_json.dossier_json`).
        self.last_dossier: dict[str, object] = {}

    def set_provider_overrides(
        self,
        *,
        content_provider: str | None,
        image_provider: str | None,
    ) -> None:
        """Apply the moderator's provider selection.

        `auto`, `None`, and any unknown value clear the override, so the `.env`
        configuration decides again.
        """
        self.content_provider_override = (
            content_provider
            if content_provider in CONTENT_PROVIDER_CHOICES and content_provider != "auto"
            else None
        )
        self.image_provider_override = (
            image_provider
            if image_provider in IMAGE_PROVIDER_CHOICES and image_provider != "auto"
            else None
        )

    def set_topic_catalogue(self, plan: "TopicPlan | None") -> None:
        """Apply the moderator's topic catalogue to labels and keyword selection."""
        self.topic_catalogue = plan

    def set_edition(self, edition: Edition | None) -> None:
        """Apply the owner's edition; `None` -- the prompts name the rubric instead."""
        self.edition = edition

    def set_ai_top_up(self, enabled: bool) -> None:
        """Apply the owner's switch: whether a short day borrows other AI material."""
        self.ai_top_up = bool(enabled)

    def set_body_length(self, length: BodyLength | None) -> None:
        """Apply the owner's saved length range; `None` -- the `.env` range."""
        self._owner_body_length = length

    @property
    def body_length(self) -> BodyLength:
        """The range in force: a scoped one-off or frozen range, the owner's, then `.env`."""
        return self._body_length_scope or self._owner_body_length or env_body_length(self.settings)

    @contextmanager
    def body_length_scope(self, length: BodyLength | None) -> Iterator[BodyLength]:
        """Hold one range for a block: a one-off from the console, or a material's frozen one.

        `None` holds nothing and the owner's range answers. The previous scope
        is restored on the way out, also after an error, so a one-off range
        never outlives the job it was given for.
        """
        previous = self._body_length_scope
        if length is not None:
            self._body_length_scope = length
        try:
            yield self.body_length
        finally:
            self._body_length_scope = previous

    def edition_for(self, label_ru: str = "", label_en: str = "") -> Edition:
        """The edition a prompt about material under this rubric speaks for.

        The owner's own, when they have one. Otherwise the rubric's --
        «издание новостей на тему «…»» -- and, for material without a rubric
        (the weekly digest, the source headlines), a news publication's.
        """
        if self.edition is not None:
            return self.edition
        if label_ru:
            return rubric_edition(label_ru, label_en)
        return NEWS_EDITION

    def _topic_edition(self, topic: str) -> Edition:
        """`edition_for` the rubric `topic` names; the digest has none."""
        if topic == WEEKLY_DIGEST_TOPIC:
            return self.edition_for()
        return self.edition_for(self.topic_label(topic), self.topic_label(topic, "en"))

    def _prompt_label(self, topic: str, edition: Edition) -> str:
        """The rubric's name as a prompt quotes it; the digest's is the edition's.

        The weekly digest is not a rubric of any plan: its name in the review and
        cover prompts belongs to the edition -- «недельный AI-дайджест» for the
        AI edition, the same line the label table holds for it.
        """
        if topic == WEEKLY_DIGEST_TOPIC:
            return edition.digest_ru
        return self.topic_label(topic)

    @contextmanager
    def pinned_topic(self, snapshot: "TopicSnapshot | None") -> Iterator["TopicDefinition | None"]:
        """Rewrite an existing draft under the rubric it was written under.

        A renamed topic is a new topic, so the catalogue in force -- the owner's
        plan, applied by `owner_generation` -- may no longer hold the draft's
        rubric, or may hold another rubric under its slug. While the plan still
        holds the same pair (slug, Russian name) nothing is pinned and the live
        definition answers; otherwise the draft's snapshot answers for its slug
        for the duration of the block (`app.topic_plan.draft_topic_definition`).

        Yields the pinned definition, `None` when nothing was pinned. The
        owner's catalogue is put back on the way out, also after an error, so a
        pinned rubric never outlives the action it was pinned for.
        """
        # Imported here for the reason the types are: `app.topic_plan` reaches
        # back into this module for the built-in label tables.
        from app.topic_plan import draft_topic_definition, pin_topic

        definition = draft_topic_definition(snapshot, self.topic_catalogue, self.settings)
        if definition is None:
            yield None
            return
        previous = self.topic_catalogue
        self.topic_catalogue = pin_topic(previous, definition)
        try:
            yield definition
        finally:
            self.topic_catalogue = previous

    def set_generation_profile(self, profile: GenerationProfile | None) -> None:
        """Apply the moderator's model and parameter preset.

        `None` means "nothing saved", which resolves to the standard preset and
        therefore to the configuration in `.env` -- the same shape
        `set_topic_catalogue()` uses, and the reason enabling this feature
        changes no request until somebody saves something.
        """
        self.generation_profile = profile

    def active_preset(self) -> "GenerationPreset":
        """The preset in force, standard when the moderator has saved none."""
        if self.generation_profile is not None:
            return self.generation_profile.active(self.settings)
        return default_preset(self.settings)

    def active_model(self, provider: str) -> str:
        """Model id the next call to `provider` will name.

        A locked engine (`apply_text` / `apply_image` false) still stores a
        model id on the preset, but the next request uses the standard one.
        Provenance and the providers card have to name that same id, or a
        cover-only preset would be credited with a text model it never sent.
        """
        if provider in LLM_TEXT_PROVIDERS:
            preset = effective_text_preset(self.generation_profile, self.settings)
        elif provider == "yandexart":
            preset = effective_image_preset(self.generation_profile, self.settings)
        else:
            preset = self.active_preset()
        return preset.model_for(provider, self.settings)

    def topic_label(self, topic: str, language: str = "ru") -> str:
        """Display name of `topic`: the moderator's, then the built-in, then the slug.

        A draft keeps the slug it was generated under, so a topic the moderator has
        since deleted still has to render -- it falls through to the module-level
        table, which is also what serves `weekly_digest`.
        """
        if self.topic_catalogue is not None:
            label = self.topic_catalogue.label(topic, language)
            if label:
                return label
        return topic_label(topic, language)

    def topic_keywords(self, topic: str) -> list[str]:
        """Vocabulary of `topic`: the moderator's, falling back to `.env`."""
        if self.topic_catalogue is not None:
            keywords = self.topic_catalogue.keywords(topic)
            if keywords:
                return keywords
            # A topic the moderator defined without keywords is a deliberate empty
            # vocabulary, not a reason to reach back into `.env` for another topic.
            if self.topic_catalogue.definition(topic) is not None:
                return []
        return list(self.settings.topic_keywords.get(topic, []))

    def content_provider_available(self, provider: str) -> bool:
        return content_provider_configured(self.settings, provider)

    def image_provider_available(self, provider: str) -> bool:
        return image_provider_configured(self.settings, provider)

    def drain_prompt_logs(self) -> list[dict[str, str]]:
        logs = [entry.as_dict() for entry in self._prompt_logs]
        self._prompt_logs.clear()
        return logs

    def drain_usage_records(self) -> list[UsageRecord]:
        """Records collected while no sink was installed."""
        records = list(self._usage_records)
        self._usage_records.clear()
        return records

    def _record_usage(self, record: UsageRecord) -> None:
        """Hand one ledger row to the sink. A ledger failure must not cost a post."""
        stamp_scope(record)
        if self.usage_sink is None:
            self._usage_records.append(record)
            return
        try:
            self.usage_sink(record)
        except Exception:  # noqa: BLE001 - the ledger is an observer, not a gate
            logger.exception(
                "usage record dropped: provider=%s kind=%s actor=%s",
                record.provider, record.kind, record.actor,
            )

    def _log_prompt(
        self,
        *,
        kind: str,
        provider: str,
        system_prompt: str,
        user_prompt: str,
        round: int = 0,
    ) -> PromptLogEntry:
        """Record a call and hand the entry back so the answer can be attached."""
        entry = PromptLogEntry(
            kind=kind,
            provider=provider,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            round=round,
        )
        self._prompt_logs.append(entry)
        # The console's progress bar learns the stage from the same call the
        # audit trail does; outside a job the report is a no-op.
        report_prompt(kind, round)
        return entry

    def select_items_for_topic(
        self,
        items: list[NormalizedNewsItem],
        topic: str,
        limit: int,
    ) -> tuple[list[NormalizedNewsItem], str | None]:
        if not items:
            return [], "no source items for thematic selection"
        provider = self.resolve_content_provider()
        if provider in LLM_TEXT_PROVIDERS:
            indices = self._select_indices_via_llm(
                items=items,
                topic=topic,
                provider=provider,
                limit=limit,
            )
            if indices:
                selected = unique_news_items(
                    [items[idx] for idx in indices if 0 <= idx < len(items)],
                    by_title=True,
                )
                if selected:
                    return selected[:limit], None
        selected_local = self._select_items_for_topic_local(items=items, topic=topic, limit=limit)
        self._log_prompt(
            kind="topic_selection",
            provider="local_keywords",
            system_prompt=TOPIC_SELECTION_LOCAL.system(),
            user_prompt=TOPIC_SELECTION_LOCAL.build_user(
                topic=topic, limit=limit, keywords=self.topic_keywords(topic)
            ),
        )
        return (
            selected_local,
            "llm topic selection unavailable; used keyword fallback",
        )

    def expand_topic_pool(
        self,
        selected: list[NormalizedNewsItem],
        items: list[NormalizedNewsItem],
        topic: str,
        *,
        target_size: int,
        ru_ratio: float,
        minimum: int,
    ) -> tuple[list[NormalizedNewsItem], str | None]:
        """Widen an LLM (or keyword) cut so quota still has a bilingual pool.

        Semantic selection ranks; it does not close the pool. Remaining
        on-topic items fill the missing language first, then the length, up to
        `target_size`. A quiet day still stops at `minimum` and only borrows
        other AI material -- never the raw feed -- and only when the owner's
        top-up is on (`ai_top_up`, step DS-0b.2): otherwise it is a thin day,
        and the reason says so (`NO_TOP_UP_REASON`).
        """
        pool = unique_news_items(selected, by_title=True)
        llm_count = len(pool)
        keywords = [word for word in self.topic_keywords(topic) if word.strip()]
        if keywords:
            remainder_source = self.filter_items_by_topic(items, topic)
        elif self.ai_top_up:
            # An empty vocabulary cannot judge the rubric. Treating the raw feed
            # as remainder would put off-subject items back under `Источники`.
            remainder_source = [
                item
                for item in unique_news_items(items, by_title=True)
                if self.is_ai_related(item)
            ]
        else:
            # Nor can AI material stand in for it when the owner takes none:
            # the cut is all there is.
            remainder_source = []
        remainder = [
            item for item in remainder_source if not _item_in_pool(pool, item)
        ]

        target_ru = round(target_size * ru_ratio)
        target_en = max(target_size - target_ru, 0)
        ru_have = sum(1 for item in pool if item.language == "ru")
        en_have = sum(1 for item in pool if item.language == "en")
        need_ru = max(target_ru - ru_have, 0)
        need_en = max(target_en - en_have, 0)

        ru_remainder = [item for item in remainder if item.language == "ru"]
        en_remainder = [item for item in remainder if item.language == "en"]
        added = en_remainder[:need_en] + ru_remainder[:need_ru]
        leftover = [item for item in remainder if not _item_in_pool(pool + added, item)]
        slots = max(target_size - len(pool) - len(added), 0)
        added.extend(leftover[:slots])
        keyword_added = len(added)
        pool = unique_news_items(pool + added, by_title=True)

        domain_reason: str | None = None
        if len(pool) < minimum and not self.ai_top_up:
            domain_reason = (
                f"topic '{topic}': {len(pool)} on-topic of "
                f"{len(unique_news_items(items, by_title=True))} fetched, "
                f"below the minimum of {minimum}; {NO_TOP_UP_REASON}"
            )
        elif len(pool) < minimum:
            unique_feed = unique_news_items(items, by_title=True)
            spare = [
                item
                for item in unique_feed
                if not _item_in_pool(pool, item) and self.is_ai_related(item)
            ]
            spare.sort(key=lambda item: item.quality_score, reverse=True)
            top_up = spare[: max(minimum - len(pool), 0)]
            on_topic_count = len(pool)
            pool = unique_news_items(pool + top_up, by_title=True)
            domain_reason = (
                f"topic '{topic}': {on_topic_count} on-topic of {len(unique_feed)} fetched, "
                f"below the minimum of {minimum}"
            )
            if top_up:
                domain_reason = (
                    f"{domain_reason}; topped up with {len(top_up)} related AI items"
                )
            elif not pool:
                domain_reason = f"{domain_reason}; no related AI material to top up with"

        parts: list[str] = []
        if keyword_added:
            parts.append(
                f"llm selected {llm_count} items; "
                f"topped up with {keyword_added} keyword-relevant items"
            )
        if domain_reason:
            parts.append(domain_reason)
        return pool, "; ".join(parts) if parts else None

    def generate_post(self, items: list[NormalizedNewsItem], topic: str) -> tuple[str, list[SourceLink]]:
        items = unique_news_items(items, by_title=True)
        self.last_content_provider = "local"
        self.last_content_error = None
        self.last_editorial_review = {}
        self.last_knowledge = {}
        self.last_dossier = {}
        self.last_source_digest = []
        if not items:
            body = (
                f"{self.topic_label(topic)}: Что происходит в теме?\n\n"
                "Свежих материалов для разбора сейчас недостаточно. "
                "Как только источники вернут релевантные публикации, "
                "здесь появится конкретный анализ тренда."
            )
            self._log_prompt(
                kind="post_summary",
                provider="local_empty",
                system_prompt=POST_SUMMARY_EMPTY.system(self._topic_edition(topic)),
                user_prompt=POST_SUMMARY_EMPTY.build_user(topic_label=self.topic_label(topic)),
            )
            return self.enforce_body_length(body), []
        provider = self.resolve_content_provider()
        sources = self._source_digest(items)
        self.last_source_digest = list(sources)
        if provider in LLM_TEXT_PROVIDERS:
            knowledge = self._generate_knowledge(items=items, topic=topic, provider=provider)
            dossier = self._generate_dossier(items=items, topic=topic, provider=provider, knowledge=knowledge)
            text = self._generate_via_llm(
                items=items, topic=topic, provider=provider, knowledge=knowledge, dossier=dossier
            )
            if text:
                self.last_content_provider = provider
                reviewed = self.run_editorial_review(
                    text,
                    topic=topic,
                    sources=sources,
                    knowledge=knowledge,
                    headline_prefix=self.topic_label(topic),
                    fallback_title=self.fallback_post_title(topic),
                )
                body = self.finalize_reviewed_body(
                    reviewed,
                    prefix=self.topic_label(topic),
                    fallback_title=self.fallback_post_title(topic),
                )
                return body, self._source_links_from_items(items)
            # The selected network was asked and did not answer. The offline
            # template still produces a body, so nothing downstream fails --
            # which is exactly why the reason has to be carried out of here.
            self.last_content_error = (
                self._last_completion_error or f"{provider} returned no text"
            )
        body, links = self._generate_post_local(items=items, topic=topic)
        body = ensure_prefixed_headline(
            body,
            self.topic_label(topic),
            fallback_title=self.fallback_post_title(topic),
        )
        return self.enforce_body_length(body), links

    def run_editorial_review(
        self,
        body: str,
        *,
        topic: str,
        sources: list[str],
        digest: bool = False,
        max_rounds: int | None = None,
        moderator_notes: str | None = None,
        entry_author: str | None = None,
        knowledge: KnowledgeSheet | None = None,
        evidence: list[str] | None = None,
        headlines_only: bool = False,
        headline_prefix: str | None = None,
        fallback_title: str = "",
    ) -> str:
        """Author → editor → fact-checker round trips over a body.

        `max_rounds` overrides the configured budget for one call. A moderator who
        sends a finished post back for more work is spending rounds deliberately,
        so their number is not bound by the budget that governs unattended
        generation -- but `editorial_review_enabled` still gates the loop, because
        a service with the review switched off has no editor to call.

        `moderator_notes` are recommendations a human wrote about this specific
        text. They change the shape of the loop, not only its prompts: the author
        writes first, before any editor reads the text. An editor-first loop can
        answer "approve" on the very first round, and the recommendations would
        then never reach the author at all -- which is the one outcome a
        moderator who typed them cannot accept. After that opening pass the notes
        travel in every editor and revision prompt, so an unfulfilled
        recommendation comes back as an editorial issue rather than silence.

        Each round is a chain in which every output is the next input
        (`app/editorial_chain.py`): the editor reads the version together with
        the issues the author was asked to fix and the claims the last
        fact-check refused; the fact-checker reads the same version, every time,
        with the editor's doubts about the sourcing as hints; the author's
        revision receives both agents' issues with their ids, the claims the
        sources confirm and those they do not. A version is ready only when the
        editor approves it and its own fact-check came back readable without a
        claim the sources do not carry. The fact-check used to run once, in
        round 1, and only when the editor mentioned the sourcing -- a revision
        written after it could put an invented figure in front of an editor who
        approved it.

        `evidence` is what the fact-checker checks against when it differs from
        what the editor reads -- the digest's editor reads the head of each
        post, its fact-checker the whole post. `headlines_only` says the
        evidence is less than the author had (a stored draft generated before
        its source lines were kept): an unsupported claim is then shown as
        unverifiable instead of blocking (`FactCheckResult.on_headlines`).

        Deliberately runs *before* `enforce_body_length()`: the editor has to see
        the real length, so a short piece is expanded with content the author
        writes instead of the canned `_LENGTH_FILLER` paragraph.

        Only versions an editor and the fact-checker actually read become
        candidates. When the loop breaks right after a revision, that unreviewed
        revision is dropped -- the published body then always matches the
        verdict and the ledger shown to the moderator.

        `headline_prefix` puts the rubric in the headline of every version before
        the editor reads it (`post-length-fit-v1`): the editor and Python then
        measure the length the reader will get, not one the prefix adds to after
        the loop. A stored text a moderator edited is reviewed without it.

        The loop never fails a generation: a refused provider, an unreadable
        verdict or an empty revision all end it and return the text that entered.
        The protocol, including the reason it stopped and the chain round by
        round, lands in `last_editorial_review`.
        """
        max_rounds = (
            self.settings.editorial_review_max_rounds if max_rounds is None else max_rounds
        )
        fact_checking = bool(self.settings.editorial_fact_check_enabled)
        record: dict[str, object] = {
            "enabled": False,
            "provider": "",
            "rounds": 0,
            "max_rounds": max_rounds,
            "verdict": "",
            "ready": False,
            "summary": "",
            "scores": {},
            "unresolved_issues": [],
            "advisory_notes": [],
            "revisions_applied": 0,
            "fact_check_ran": False,
            "unreviewed_revision_dropped": False,
            "moderator_notes": "",
            "moderator_notes_applied": False,
            "error": "",
            "protocol_version": CHAIN_PROTOCOL_VERSION,
            "fact_check_mode": "every_version" if fact_checking else "disabled",
            "fact_check_rounds": 0,
            "fact_check_complete": not fact_checking,
            "fact_check_error": "",
            "final_text_sha256": "",
            "published_round": 0,
            "chain": [],
            "claims": [],
            "body_length": self.body_length.as_dict(),
            "knowledge": knowledge.summary() if knowledge is not None else None,
            "evidence": "headlines" if headlines_only else "sources",
        }
        self.last_editorial_review = record

        def prefixed(text: str) -> str:
            if headline_prefix is None or not text:
                return text
            return ensure_prefixed_headline(text, headline_prefix, fallback_title=fallback_title)

        current = prefixed(self.clean_editorial_text(body))
        if not current or not self.settings.editorial_review_enabled or max_rounds <= 0:
            return current

        provider = self.resolve_review_provider()
        author_provider = self.resolve_content_provider()
        if provider not in LLM_TEXT_PROVIDERS:
            # There is no offline critic, and returning before the first
            # `_log_prompt` keeps the local pipeline's audit trail unchanged.
            return current

        record["enabled"] = True
        record["provider"] = provider

        edition = self._topic_edition(topic)
        criteria = criteria_for(digest=digest, edition=edition)
        length = self.body_length
        min_chars, max_chars = length.min_chars, length.max_chars
        paragraphs = block_paragraphs(length)
        min_score = self.settings.editorial_review_min_score
        label = self._prompt_label(topic, edition)
        notes = normalize_moderator_notes(moderator_notes)
        record["moderator_notes"] = notes
        candidates: list[ReviewCandidate] = []
        chain: list[dict[str, object]] = []
        record["chain"] = chain
        pending_revision = False
        author = entry_author or ("weekly_digest" if digest else "post_summary")
        # What the last round handed on: the issues the author was asked to fix
        # and the ledger of the last version the fact-checker read.
        open_issues: list[ReviewIssue] = []
        last_check: FactCheckResult | None = None
        # The sheet's context reaches the reviser and the fact-checker as the
        # edition's explanation; its facts never do (`app/knowledge.py`).
        knowledge_context = list(knowledge.context) if knowledge is not None else []
        fact_sources = evidence if evidence is not None else sources

        if notes:
            improved = self._complete_text(
                provider=author_provider,
                kind="moderator_revision",
                round=0,
                system_prompt=MODERATOR_REVISION.system(edition),
                user_prompt=MODERATOR_REVISION.build_user(
                    current,
                    topic_label=label,
                    sources=sources,
                    notes=notes,
                    criteria=criteria,
                    min_chars=min_chars,
                    max_chars=max_chars,
                    digest=digest,
                    edition=edition,
                    paragraphs_per_block=paragraphs,
                    knowledge_context=knowledge_context,
                ),
            )
            improved_text = prefixed(self.clean_editorial_text(improved or ""))
            if improved_text:
                current = improved_text
                author = "moderator_revision"
                record["moderator_notes_applied"] = True
                record["revisions_applied"] = int(record["revisions_applied"]) + 1
            else:
                # The editor still reads the text below, and the notes still
                # travel in its prompt, so the recommendations are not lost --
                # only the pass that would have applied them in one go is.
                record["error"] = (
                    self._last_request_error
                    or "author returned no revision for the moderator notes"
                )

        for round_no in range(1, max_rounds + 1):
            checks = deterministic_checks(
                current,
                min_chars=min_chars,
                max_chars=max_chars,
                conclusion_heading=edition.conclusion_ru,
            )
            previous_blockers = [claim.text for claim in last_check.blockers] if last_check else []
            answer = self._complete_text(
                provider=provider,
                kind="editorial_review",
                round=round_no,
                schema=editor_verdict_schema(criteria),
                system_prompt=EDITORIAL_REVIEW.system(edition),
                user_prompt=EDITORIAL_REVIEW.build_user(
                    current,
                    topic_label=label,
                    sources=sources,
                    checks=checks,
                    criteria=criteria,
                    min_chars=min_chars,
                    max_chars=max_chars,
                    min_score=min_score,
                    digest=digest,
                    moderator_notes=notes,
                    edition=edition,
                    previous_issues=open_issues,
                    previous_fact_check=previous_blockers,
                    paragraphs_per_block=paragraphs,
                ),
            )
            verdict = parse_review(answer or "", criteria=criteria)
            if verdict is None:
                record["error"] = (
                    self._last_request_error or "editor returned no readable verdict"
                )
                break

            record["rounds"] = round_no
            # The range is the owner's order, not the editor's opinion: a text
            # outside it is not ready whatever the editor answered, and the
            # author gets the shortfall as an issue to fill with content
            # instead of the canned paragraph `enforce_body_length` would add.
            # Python states it once; an editor's own remark about the length
            # is kept for the moderator and no longer counts (`post-length-fit-v1`).
            mark_length_remarks(verdict.issues)
            verdict.issues.extend(length_blockers(current, min_chars=min_chars, max_chars=max_chars))
            assign_issue_ids(verdict.issues, round_no)
            resolution = parse_issue_resolution(answer or "", [issue.id for issue in open_issues])
            editor_ready = is_ready(verdict, min_score=min_score)

            check: FactCheckResult | None = None
            if fact_checking:
                check = self._run_fact_check(
                    body=current,
                    sources=fact_sources,
                    provider=provider,
                    round_no=round_no,
                    edition=edition,
                    editor_issues=[issue for issue in verdict.issues if issue.criterion == "grounding"],
                    previous_blockers=previous_blockers,
                    previous=last_check,
                    background=knowledge_context,
                )
                record["fact_check_ran"] = True
                if not check.reused:
                    record["fact_check_rounds"] = int(record["fact_check_rounds"]) + 1
                if check.ok and headlines_only and not check.reused:
                    check = check.on_headlines()
                if check.ok:
                    found = check.issues()
                    assign_issue_ids(found, round_no)
                    verdict.issues.extend(found)
                    verdict.advisory_notes.extend(check.notes())
                    last_check = check
                else:
                    record["fact_check_error"] = check.error

            fact_check_complete = check.ok if check is not None else not fact_checking
            ready = is_ready(verdict, min_score=min_score) and fact_check_complete
            candidates.append(
                ReviewCandidate(
                    round=round_no,
                    body=current,
                    verdict=verdict,
                    ready=ready,
                    fact_check=check,
                    fact_check_complete=fact_check_complete,
                    text_sha256=text_sha(current),
                    length_gap=length_gap(len(current), min_chars, max_chars),
                )
            )
            chain.append(
                round_record(
                    round_no=round_no,
                    author=author,
                    body=current,
                    verdict=verdict,
                    fact_check=check,
                    fact_check_mode=str(record["fact_check_mode"]),
                    resolution=resolution,
                    ready=ready,
                )
            )
            pending_revision = False
            if ready or round_no == max_rounds:
                break
            if editor_ready and not fact_check_complete:
                # The editor approved and the fact-checker could not answer: a
                # revision would only add words nobody checked. The version stays
                # unready and the protocol says why.
                break

            verified = [claim.text for claim in check.supported] if check and check.ok else []
            unverifiable = [claim.text for claim in check.unverifiable] if check and check.ok else []
            revised = self._complete_text(
                provider=author_provider,
                kind="editorial_revision",
                round=round_no,
                system_prompt=EDITORIAL_REVISION.system(edition),
                user_prompt=EDITORIAL_REVISION.build_user(
                    current,
                    topic_label=label,
                    sources=sources,
                    issues=verdict.issues,
                    criteria=criteria,
                    min_chars=min_chars,
                    max_chars=max_chars,
                    digest=digest,
                    moderator_notes=notes,
                    edition=edition,
                    verified_claims=verified,
                    unverifiable_claims=unverifiable,
                    paragraphs_per_block=paragraphs,
                    knowledge_context=knowledge_context,
                ),
            )
            revised_text = prefixed(self.clean_editorial_text(revised or ""))
            if not revised_text:
                record["error"] = str(record["error"]) or (
                    self._last_request_error or "author returned no revision"
                )
                break
            chain[-1]["revised"] = True
            open_issues = [
                issue for issue in verdict.issues if not issue.advisory and issue.origin != "fact_check"
            ]
            current = revised_text
            author = "editorial_revision"
            pending_revision = True
            record["revisions_applied"] = int(record["revisions_applied"]) + 1

        if not candidates:
            return current

        best = pick_best_checked(candidates)
        verdict = best.verdict
        record["ready"] = best.ready
        record["unreviewed_revision_dropped"] = pending_revision
        record["fact_check_complete"] = best.fact_check_complete
        record["final_text_sha256"] = best.text_sha256
        record["published_round"] = best.round
        record["claims"] = protocol_claims(best.fact_check)
        if verdict is not None:
            record["verdict"] = verdict.verdict
            record["summary"] = verdict.summary
            record["scores"] = dict(verdict.scores)
            record["unresolved_issues"] = [issue.as_dict() for issue in verdict.issues]
            record["advisory_notes"] = list(verdict.advisory_notes)
        return best.body

    def _run_fact_check(
        self,
        *,
        body: str,
        sources: list[str],
        provider: str,
        round_no: int,
        kind: str = "editorial_fact_check",
        edition: Edition = AI_EDITION,
        editor_issues: list[ReviewIssue] | None = None,
        previous_blockers: list[str] | None = None,
        previous: FactCheckResult | None = None,
        background: list[str] | None = None,
    ) -> FactCheckResult:
        """The fact-check of one version, with the editor's doubts as hints.

        Claims the sources do not carry become grounding blockers. Doubts the
        model raises from its own knowledge stay advisory: this service cannot
        verify the outside world, so such a doubt informs the moderator rather
        than rewriting the post. An unchanged text keeps the ledger it already
        has (`previous`) instead of paying for the same answer twice.
        """
        sha = text_sha(body)
        if previous is not None and previous.ok and previous.text_sha256 == sha:
            return previous.again(round_no)
        answer = self._complete_text(
            provider=provider,
            kind=kind,
            round=round_no,
            schema=FACT_CHECK.schema,
            system_prompt=FACT_CHECK.system(edition),
            user_prompt=FACT_CHECK.build_user(
                body,
                sources=sources,
                editor_issues=editor_issues or [],
                previous_blockers=previous_blockers or [],
                background=background or [],
            ),
        )
        result = parse_fact_check_result(
            answer or "", evidence_count=len(sources), round_no=round_no, text_sha256=sha
        )
        if not result.ok and answer is None:
            result.error = self._last_completion_error or result.error
        return result

    def finalize_reviewed_body(
        self,
        body: str,
        *,
        prefix: str | None = None,
        fallback_title: str = "",
    ) -> str:
        """The deterministic steps after the loop, each written into its protocol.

        The headline prefix and the length enforcement change the reviewed text
        without a model. They cannot add a fact -- the prefix is the rubric, the
        filler is the edition's fixed paragraph -- but the moderator reads a
        protocol that says which version the editor and the fact-checker read,
        so what happened to it afterwards is recorded beside it.
        """
        steps: list[dict[str, object]] = []
        text = body
        if prefix is not None:
            prefixed = ensure_prefixed_headline(text, prefix, fallback_title=fallback_title)
            steps.append({"step": "headline_prefix", "changed": prefixed != text})
            text = prefixed
        before = len(self.clean_editorial_text(text))
        text, method = self.fit_body_length(text)
        after = len(text)
        action = "none" if after == before else ("trimmed" if after < before else "padded")
        if after < self.body_length.min_chars:
            # Still short after the one paragraph `enforce_body_length` adds: the
            # moderator reads it here rather than in a repeated paragraph.
            action = "short"
        steps.append(
            {"step": "length", "action": action, "method": method, "before": before, "after": after}
        )
        review = self.last_editorial_review
        if review.get("enabled"):
            review["post_loop"] = steps
            review["published_text_sha256"] = text_sha(text)
        return text

    @staticmethod
    def _source_digest(items: list[NormalizedNewsItem]) -> list[str]:
        """Source lines the editor and the fact-checker verify the body against."""
        return [source_line(item) for item in items]

    @staticmethod
    def source_digest_from_links(links: list[SourceLink]) -> list[str]:
        """Source lines for a review of material that is already stored.

        A stored draft keeps its sources as title and URL; the summaries that fed
        the first review were never persisted. The editor and the fact-checker
        therefore see the headlines alone on a re-review -- less than during
        generation, which is exactly why a claim they cannot confirm against a
        headline comes back as a grounding issue rather than a silent pass.
        """
        lines: list[str] = []
        for link in links:
            title = " ".join(str(link.get("title") or "").split())
            if not title:
                continue
            language = str(link.get("language") or "").strip()
            prefix = f"[{language}] " if language else ""
            lines.append(f"{prefix}{title}.")
        return lines

    def generate_weekly_digest(self, post_bodies: list[str], week_key: str) -> str:
        """Weekly digest body built from the already published posts of that week.

        The provider path returns a model-written review of the week; the local
        path keeps the deterministic offline assembly of the same post bodies.
        Both open with `Недельный дайджест: <название>` on a single first line.
        """
        bodies = [body.strip() for body in post_bodies if body and body.strip()]
        self.last_content_provider = "local"
        self.last_content_error = None
        self.last_editorial_review = {}
        if not bodies:
            return ""
        fallback_title = self._digest_title_from_posts(bodies)
        provider = self.resolve_content_provider()
        if provider in LLM_TEXT_PROVIDERS:
            text = self._complete_text(
                provider=provider,
                kind="weekly_digest",
                system_prompt=WEEKLY_DIGEST.system(self._topic_edition(WEEKLY_DIGEST_TOPIC)),
                user_prompt=self._build_digest_prompt(bodies=bodies, week_key=week_key),
            )
            if text:
                self.last_content_provider = provider
                # The published posts of the week are the digest's sources: the
                # review checks it against them exactly as a daily post is
                # checked against its news items.
                reviewed = self.run_editorial_review(
                    text,
                    topic=WEEKLY_DIGEST_TOPIC,
                    sources=[body[:600] for body in bodies],
                    digest=True,
                    # The author read every post whole; so does its fact-checker.
                    evidence=bodies,
                    headline_prefix=WEEKLY_DIGEST_HEADER,
                    fallback_title=fallback_title,
                )
                return self.finalize_reviewed_body(
                    reviewed,
                    prefix=WEEKLY_DIGEST_HEADER,
                    fallback_title=fallback_title,
                )
            self.last_content_error = (
                self._last_completion_error or f"{provider} returned no text"
            )
        self._log_prompt(
            kind="weekly_digest",
            provider="local",
            system_prompt=WEEKLY_DIGEST.system(self._topic_edition(WEEKLY_DIGEST_TOPIC)),
            user_prompt=self._build_digest_prompt(bodies=bodies, week_key=week_key),
        )
        headline = ensure_prefixed_headline(
            fallback_title,
            WEEKLY_DIGEST_HEADER,
            fallback_title=DIGEST_TITLE_FALLBACK,
        )
        return "\n\n".join([headline, *bodies])

    def _build_digest_prompt(self, bodies: list[str], week_key: str) -> str:
        return WEEKLY_DIGEST.build_user(
            bodies=bodies,
            week_key=week_key,
            min_chars=self.body_length.min_chars,
            max_chars=self.body_length.max_chars,
            edition=self._topic_edition(WEEKLY_DIGEST_TOPIC),
            paragraphs_per_block=block_paragraphs(self.body_length),
        )

    def adapt_for_surface(
        self,
        body_ru: str,
        *,
        surface_kind: str,
        limit_chars: int,
        topic_label: str = "",
    ) -> str:
        """Rewrite a finished post into the shape one surface needs.

        Raises rather than returning the original on failure. A silent fallback
        would hand `TelegramPublisher.render` a 1400-character body, which it
        would refuse anyway -- one step later and with a message about a caption
        limit instead of about the model that did not answer.

        The length ceiling is enforced here as well as asked for in the prompt:
        models treat a character budget as advice, and the surface treats it as
        a rule. Telegram and MAX then go through the messenger editorial loop;
        Dzen stays a single rewrite.
        """

        source = (body_ru or "").strip()
        if not source:
            raise ValueError("нечего адаптировать: исходный текст пуст")

        specs = {
            "telegram": MESSENGER_ADAPT,
            "max": MESSENGER_ADAPT,
            "dzen": DZEN_ADAPT,
        }
        if surface_kind not in specs:
            raise ValueError(f"нет правил адаптации для поверхности '{surface_kind}'")
        spec = specs[surface_kind]
        system_prompt = spec.system(limit=limit_chars, edition=self.edition_for(topic_label))
        messenger = surface_kind in {"telegram", "max"}

        provider = self.resolve_content_provider()
        if provider not in LLM_TEXT_PROVIDERS:
            # The offline stub cannot compress prose. Trimming the canonical body
            # at a sentence boundary is not an adaptation, but it is honest about
            # what it is and it keeps a keyless environment usable.
            if messenger:
                return trim_messenger_to_limit(self.clean_messenger_text(source), limit_chars)
            return self._trim_to_limit(self.clean_editorial_text(source), limit_chars)

        user_prompt = spec.build_user(source=source, topic_label=topic_label)
        text = ""
        cleaned = ""

        for _ in range(2):
            text = self._complete_text(
                provider=provider,
                kind=f"surface_adapt_{surface_kind}",
                system_prompt=system_prompt,
                user_prompt=user_prompt,
            ) or ""
            if not text:
                if self._last_completion_blocked:
                    # The filter refuses the same post the same way.
                    break
                continue
            cleaned = (
                self.clean_messenger_text(text)
                if messenger
                else self.clean_editorial_text(text)
            )
            if len(cleaned) <= limit_chars:
                break
            user_prompt = spec.build_user(
                source=source,
                topic_label=topic_label,
                limit=limit_chars,
                previous_length=len(cleaned),
            )
        if not cleaned:
            # Both attempts came back empty. The docstring promises to raise here,
            # and for a while the code did the opposite: it substituted the
            # canonical site text, and the worker recorded the job as done with
            # an empty `adapt_error` -- a 1400-character post silently saved as
            # the messenger version. The worker knows how to store an exception.
            raise ValueError(
                self._last_completion_error
                or f"{provider} не вернул короткую версию для {surface_kind}"
            )
        if messenger:
            cleaned = self.run_messenger_editorial_review(
                cleaned,
                canonical=source,
                topic_label=topic_label,
                limit_chars=limit_chars,
            )
            fitted = self.fit_messenger_limit(cleaned, limit_chars)
            review = self.last_editorial_review
            if review.get("enabled"):
                # Dropping whole theses changes the checked text without a
                # model; the protocol says so next to the version it read.
                steps: list[dict[str, object]] = []
                if fitted != cleaned:
                    steps.append({"step": "thesis_trim", "before": len(cleaned), "after": len(fitted)})
                review["post_loop"] = steps
                review["published_text_sha256"] = text_sha(fitted)
            return fitted
        return self._trim_to_limit(cleaned, limit_chars)

    @staticmethod
    def fit_messenger_limit(text: str, limit_chars: int) -> str:
        """Last resort after the loop: drop whole theses, never cut inside one."""

        return trim_messenger_to_limit(text, limit_chars)

    def run_messenger_editorial_review(
        self,
        body: str,
        *,
        canonical: str,
        topic_label: str,
        limit_chars: int,
        max_rounds: int | None = None,
    ) -> str:
        """Author → editor → fact-checker round trips over a messenger adaptation.

        Same chain as the site loop (`run_editorial_review`,
        `app/editorial_chain.py`), a different rubric: emoji theses, 700
        characters, grounding against the canonical site body -- the one
        source the short version may use. Every version the channel editor
        reads is fact-checked against the canon; Python's measured blockers
        travel with the issues. This is the text that goes to MAX, where a
        sent message cannot be taken back, so a revision nobody fact-checked
        is never published. A refused provider, an unreadable verdict or an
        empty revision all end the loop and return the text that entered.
        The protocol lands in `last_editorial_review`.
        """

        max_rounds = (
            self.settings.messenger_editorial_review_max_rounds
            if max_rounds is None
            else max_rounds
        )
        fact_checking = bool(self.settings.editorial_fact_check_enabled)
        record: dict[str, object] = {
            "enabled": False,
            "provider": "",
            "rounds": 0,
            "max_rounds": max_rounds,
            "verdict": "",
            "ready": False,
            "summary": "",
            "scores": {},
            "unresolved_issues": [],
            "advisory_notes": [],
            "revisions_applied": 0,
            "fact_check_ran": False,
            "unreviewed_revision_dropped": False,
            "moderator_notes": "",
            "moderator_notes_applied": False,
            "error": "",
            "protocol_version": CHAIN_PROTOCOL_VERSION,
            "fact_check_mode": "every_version" if fact_checking else "disabled",
            "fact_check_rounds": 0,
            "fact_check_complete": not fact_checking,
            "fact_check_error": "",
            "final_text_sha256": "",
            "published_round": 0,
            "chain": [],
            "claims": [],
        }
        self.last_editorial_review = record

        current = self.clean_messenger_text(body)
        if not current or not self.settings.editorial_review_enabled or max_rounds <= 0:
            return current

        provider = self.resolve_review_provider()
        author_provider = self.resolve_content_provider()
        if provider not in LLM_TEXT_PROVIDERS:
            return current

        record["enabled"] = True
        record["provider"] = provider
        min_score = self.settings.editorial_review_min_score
        label = topic_label or ""
        canon = (canonical or "").strip()
        evidence = [canon] if canon else []
        edition = self.edition_for(label)
        criteria = messenger_criteria(edition)
        candidates: list[ReviewCandidate] = []
        chain: list[dict[str, object]] = []
        record["chain"] = chain
        pending_revision = False
        author = "surface_adapt"
        open_issues: list[ReviewIssue] = []
        last_check: FactCheckResult | None = None

        for round_no in range(1, max_rounds + 1):
            checks = messenger_deterministic_checks(current, limit_chars=limit_chars)
            previous_blockers = [claim.text for claim in last_check.blockers] if last_check else []
            answer = self._complete_text(
                provider=provider,
                kind="messenger_editorial_review",
                round=round_no,
                schema=editor_verdict_schema(criteria),
                system_prompt=MESSENGER_REVIEW.system(edition),
                user_prompt=MESSENGER_REVIEW.build_user(
                    current,
                    topic_label=label,
                    canonical=canon,
                    checks=checks,
                    limit_chars=limit_chars,
                    min_score=min_score,
                    criteria=criteria,
                    previous_issues=open_issues,
                    previous_fact_check=previous_blockers,
                ),
            )
            verdict = parse_review(answer or "", criteria=criteria)
            if verdict is None:
                record["error"] = (
                    self._last_request_error or "editor returned no readable verdict"
                )
                break
            # Python's own verdict on length and layout outranks the model's:
            # an approval of a 780-character text or of theses without emoji
            # is not an approval. The blockers travel with the editor's issues,
            # so the author sees them in the revision prompt too.
            verdict.issues.extend(messenger_blockers(current, limit_chars=limit_chars))

            record["rounds"] = round_no
            assign_issue_ids(verdict.issues, round_no)
            resolution = parse_issue_resolution(answer or "", [issue.id for issue in open_issues])
            editor_ready = is_ready(verdict, min_score=min_score)

            check: FactCheckResult | None = None
            if fact_checking:
                check = self._run_fact_check(
                    body=current,
                    sources=evidence,
                    provider=provider,
                    round_no=round_no,
                    kind="messenger_editorial_fact_check",
                    edition=edition,
                    editor_issues=[issue for issue in verdict.issues if issue.criterion == "grounding"],
                    previous_blockers=previous_blockers,
                    previous=last_check,
                )
                record["fact_check_ran"] = True
                if not check.reused:
                    record["fact_check_rounds"] = int(record["fact_check_rounds"]) + 1
                if check.ok:
                    found = check.issues()
                    assign_issue_ids(found, round_no)
                    verdict.issues.extend(found)
                    verdict.advisory_notes.extend(check.notes())
                    last_check = check
                else:
                    record["fact_check_error"] = check.error

            fact_check_complete = check.ok if check is not None else not fact_checking
            ready = is_ready(verdict, min_score=min_score) and fact_check_complete
            candidates.append(
                ReviewCandidate(
                    round=round_no,
                    body=current,
                    verdict=verdict,
                    ready=ready,
                    fact_check=check,
                    fact_check_complete=fact_check_complete,
                    text_sha256=text_sha(current),
                )
            )
            chain.append(
                round_record(
                    round_no=round_no,
                    author=author,
                    body=current,
                    verdict=verdict,
                    fact_check=check,
                    fact_check_mode=str(record["fact_check_mode"]),
                    resolution=resolution,
                    ready=ready,
                )
            )
            pending_revision = False
            if ready or round_no == max_rounds:
                break
            if editor_ready and not fact_check_complete:
                break

            revised = self._complete_text(
                provider=author_provider,
                kind="messenger_editorial_revision",
                round=round_no,
                system_prompt=MESSENGER_REVISION.system(edition),
                user_prompt=MESSENGER_REVISION.build_user(
                    current,
                    topic_label=label,
                    canonical=canon,
                    issues=verdict.issues,
                    limit_chars=limit_chars,
                    criteria=criteria,
                    verified_claims=(
                        [claim.text for claim in check.supported] if check and check.ok else []
                    ),
                ),
            )
            revised_text = self.clean_messenger_text(revised or "")
            if not revised_text:
                record["error"] = str(record["error"]) or (
                    self._last_request_error or "author returned no revision"
                )
                break
            chain[-1]["revised"] = True
            open_issues = [
                issue for issue in verdict.issues if not issue.advisory and issue.origin != "fact_check"
            ]
            current = revised_text
            author = "messenger_revision"
            pending_revision = True
            record["revisions_applied"] = int(record["revisions_applied"]) + 1

        if not candidates:
            return current

        best = pick_best_checked(candidates)
        verdict = best.verdict
        record["ready"] = best.ready
        record["unreviewed_revision_dropped"] = pending_revision
        record["fact_check_complete"] = best.fact_check_complete
        record["final_text_sha256"] = best.text_sha256
        record["published_round"] = best.round
        record["claims"] = protocol_claims(best.fact_check)
        if verdict is not None:
            record["verdict"] = verdict.verdict
            record["summary"] = verdict.summary
            record["scores"] = dict(verdict.scores)
            record["unresolved_issues"] = [issue.as_dict() for issue in verdict.issues]
            record["advisory_notes"] = list(verdict.advisory_notes)
        return best.body

    @staticmethod
    def clean_messenger_text(body: str) -> str:
        """Strip model formatting artifacts, then restore the thesis layout."""

        text = body.replace("\r\n", "\n").replace("\r", "\n").strip()
        text = re.sub(r"```(?:\w+)?\s*", "", text)
        text = text.replace("```", "").replace("`", "")
        text = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", text)
        text = re.sub(r"\*\*(.+?)\*\*", r"\1", text, flags=re.DOTALL)
        text = re.sub(r"__(.+?)__", r"\1", text, flags=re.DOTALL)
        text = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"\1", text)
        text = re.sub(r"(?<!_)_([^_\n]+)_(?!_)", r"\1", text)
        text = re.sub(r"[ \t]+\n", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return normalize_messenger_layout(text)

    @staticmethod
    def _trim_to_limit(text: str, limit_chars: int) -> str:
        """Cut at the last sentence that fits, or hard-cut with an ellipsis."""

        if len(text) <= limit_chars:
            return text
        trimmed = text[:limit_chars].rstrip()
        cut = max(trimmed.rfind("."), trimmed.rfind("!"), trimmed.rfind("?"))
        if cut > limit_chars // 2:
            return trimmed[: cut + 1]
        return f"{trimmed[: limit_chars - 1].rstrip(',:; ')}…"

    def translate_to_en(
        self,
        body_ru: str,
        *,
        kind: str = "post_translation",
        digest: bool = False,
        topic_label: str = "",
        topic_label_en: str = "",
    ) -> str | None:
        """English edition of an already generated Russian body.

        Russian stays the source of truth: this never re-reads the source articles,
        so the two languages cannot disagree on facts. A selected external provider
        never falls back to the offline stub -- publishing a placeholder as if it
        were a translation would be worse than reporting the failure. Returns
        `None` on failure; `translation_required` decides whether that blocks the
        publication.
        """
        self.last_translation_error = None
        source = (body_ru or "").strip()
        if not source:
            self.last_translation_provider = None
            self.last_translation_error = "source body is empty"
            return None
        header, source = ("", source)
        if digest:
            header, source = self._split_digest_header(source)
        elif topic_label:
            header, source = self._split_prefixed_headline(
                source,
                ru_prefix=topic_label,
                en_prefix=topic_label_en or topic_label,
            )
        edition = self.edition_for() if digest else self.edition_for(topic_label, topic_label_en)
        prompt = self._build_translation_prompt(source, edition)
        provider = self.resolve_content_provider()
        if provider in LLM_TEXT_PROVIDERS:
            for _ in range(2):
                text = self._complete_text(
                    provider=provider,
                    kind=kind,
                    system_prompt=TRANSLATION.system(edition),
                    user_prompt=prompt,
                )
                if text and not _looks_russian(text):
                    self.last_translation_provider = provider
                    return self._compose_translation(
                        header,
                        self.enforce_body_length(text, language="en"),
                    )
                if text:
                    # A model that echoes its input is a known failure mode on long
                    # bodies, and "non-empty" was the only test the result had to
                    # pass. The echo is truthy, so it sailed through
                    # `translation_required`, landed in `body_en` and was served
                    # at /en/ as the English edition -- with no signal anywhere,
                    # because the reader-facing "Russian only" badge keys off an
                    # *empty* field. Spend the second attempt on it instead.
                    self._last_request_error = "translation returned Russian text"
                elif self._last_completion_blocked:
                    # The second attempt is for an echo. A content filter
                    # answers the same body the same way, only billed again.
                    break
            self.last_translation_provider = None
            self.last_translation_error = (
                self._last_request_error or f"{provider} returned no translation"
            )
            return None
        self._log_prompt(
            kind=kind,
            provider="local",
            system_prompt=TRANSLATION.system(edition),
            user_prompt=prompt,
        )
        self.last_translation_provider = "local"
        return self._compose_translation(header, self._translate_local(source))

    @staticmethod
    def _split_prefixed_headline(
        body: str,
        *,
        ru_prefix: str,
        en_prefix: str,
    ) -> tuple[str, str]:
        """Detach a required first-line prefix so it is not translated ad hoc."""
        ru = headline_prefix(ru_prefix)
        en = headline_prefix(en_prefix) or ru
        first, _, rest = (body or "").strip().partition("\n")
        first = first.strip()
        if ru and first.startswith(ru):
            name = first[len(ru) :].strip()
            remainder = f"{name}\n{rest}".strip() if name else rest.strip()
            return en, remainder
        return en, body

    @staticmethod
    def _split_digest_header(body: str) -> tuple[str, str]:
        """Detach the Russian digest marker so it is not translated ad hoc."""
        return ContentGenerator._split_prefixed_headline(
            body,
            ru_prefix=WEEKLY_DIGEST_HEADER,
            en_prefix=WEEKLY_DIGEST_HEADER_EN,
        )

    @staticmethod
    def _compose_translation(header: str, body: str) -> str:
        text = (body or "").strip()
        prefix = headline_prefix(header)
        if not prefix:
            return text
        if not text:
            return prefix.rstrip(":")
        return ensure_prefixed_headline(text, prefix, fallback_title=prefix.rstrip(":"))

    def _build_translation_prompt(self, body_ru: str, edition: Edition | None = None) -> str:
        english = en_body_length(self.body_length)
        return TRANSLATION.build_user(
            body_ru=body_ru,
            min_chars=english.min_chars,
            max_chars=english.max_chars,
            edition=edition or self.edition_for(),
        )

    def _translate_local(self, body_ru: str) -> str:
        """Deterministic offline stand-in for the English edition.

        The offline profile has no translation model, yet the English text is
        required before a draft can be stored, so this keeps local development and
        the test suite working without network access. It never pretends to be a
        real translation and says plainly where it came from.
        """
        lines = [line.strip() for line in body_ru.splitlines() if line.strip()]
        headline = lines[0] if lines else "AI News Desk"
        body = "\n\n".join(
            [
                "AI News Desk: offline English edition",
                (
                    "This English version was produced by the local offline writer, not "
                    "by a translation model. The Russian original remains the published "
                    f"source of record: it carries the full story in {len(lines)} "
                    f"paragraphs under the headline: {headline}"
                ),
                "What this text is:",
                (
                    "A structural stand-in that keeps the bilingual pipeline runnable "
                    "without network access. It mirrors the shape of the original "
                    "material -- headline, body, closing block -- so the editorial "
                    "workflow, the moderation queue and the public archive can all be "
                    "exercised end to end offline."
                ),
                "How to replace it:",
                (
                    "Configure DeepSeek or GigaChat as the content provider and run "
                    "Regenerate EN on the draft or the digest. The translation is "
                    "rebuilt from the unchanged Russian body, so the cover, the source "
                    "list and the moderation state stay exactly as they are."
                ),
                "What this means for the industry:",
                (
                    "Nothing here should be read as reporting. Treat it as a build "
                    "artifact of the offline profile rather than as editorial content."
                ),
            ]
        )
        return self.enforce_body_length(body, language="en")

    def translate_source_titles(
        self,
        links: list[SourceLink],
        *,
        force: bool = False,
    ) -> list[SourceLink]:
        """Attach an English headline to every non-English source link.

        Source titles are secondary to the article itself, so a failure here
        degrades instead of blocking: the link keeps its original headline and
        the English page still marks it as a Russian-language source. Links that
        already carry `title_en` are skipped unless `force` is set, which keeps
        a digest rebuilt from translated posts almost free.
        """
        pending: list[int] = []
        for index, link in enumerate(links):
            if source_link_language(link) == "en":
                continue
            if link.get("title_en") and not force:
                continue
            pending.append(index)
        if not pending:
            return [dict(link) for link in links]  # type: ignore[misc]

        provider = self.resolve_content_provider()
        translations: dict[int, str] = {}
        if provider in LLM_TEXT_PROVIDERS:
            translations = self._translate_titles_via_llm(
                titles=[links[index]["title"] for index in pending],
                provider=provider,
            )
        else:
            self._log_prompt(
                kind="source_titles_translation",
                provider="local",
                system_prompt=SOURCE_TITLES.system(self.edition_for()),
                user_prompt=self._build_source_titles_prompt(
                    [links[index]["title"] for index in pending]
                ),
            )

        result: list[SourceLink] = []
        for index, link in enumerate(links):
            updated: SourceLink = dict(link)  # type: ignore[assignment]
            updated["language"] = source_link_language(link)
            position = pending.index(index) if index in pending else None
            if position is not None:
                translated = translations.get(position, "")
                if translated:
                    updated["title_en"] = translated
                elif force:
                    # An explicit rebuild must not leave a stale English title
                    # next to a headline it no longer matches.
                    updated.pop("title_en", None)
            result.append(updated)
        return result

    def _translate_titles_via_llm(self, titles: list[str], provider: str) -> dict[int, str]:
        """Translate the batch in one call and return `{position: english title}`."""
        answer = self._complete_text(
            provider=provider,
            kind="source_titles_translation",
            schema=SOURCE_TITLES.schema,
            system_prompt=SOURCE_TITLES.system(self.edition_for()),
            user_prompt=self._build_source_titles_prompt(titles),
        )
        if not answer:
            self.last_source_titles_error = (
                self._last_request_error or f"{provider} returned no source titles"
            )
            return {}
        payload = parse_json_object(answer)
        raw = payload.get("titles") if isinstance(payload, dict) else None
        if not isinstance(raw, dict):
            self.last_source_titles_error = "source title response is not a JSON object"
            return {}
        translations: dict[int, str] = {}
        for key, value in raw.items():
            try:
                position = int(str(key)) - 1
            except ValueError:
                continue
            text = " ".join(str(value or "").split())
            if 0 <= position < len(titles) and text:
                translations[position] = text[:300]
        if not translations:
            self.last_source_titles_error = "source title response carried no usable titles"
            return {}
        self.last_source_titles_error = None
        return translations

    def _build_source_titles_prompt(self, titles: list[str]) -> str:
        return SOURCE_TITLES.build_user(titles=titles)

    def generate_image(
        self,
        post_text: str,
        topic: str,
        *,
        guidance: str | None = None,
        prompt_override: str | None = None,
    ) -> str | None:
        """Cover for a post, optionally steered by the moderator.

        `prompt_override` is a prompt a moderator typed in the console: it goes
        to the image provider verbatim, without the art-director call, because
        the point of typing one is to stop the LLM from rewriting it. It still
        passes through `_fit_yandex_prompt`, which prepends the configured style
        and enforces the provider's length limit -- a prompt over the limit is
        rejected by the API, and a rejection is not what "use my prompt" means.

        `guidance` is the softer form: a recommendation in free text handed to
        the art director along with the article, so the prompt stays
        machine-written but follows the instruction. An override wins over
        guidance, since a moderator who wrote the whole prompt has already said
        what they want.
        """

        self.last_image_error = None
        self.last_image_prompt = None
        self.last_image_prompt_source = None
        # Only an art director asked by this call can have been refused.
        self._last_completion_blocked = False
        provider = self.resolve_image_provider()
        self.last_image_provider = provider
        override = " ".join((prompt_override or "").split())
        if provider == "yandexart":
            for _ in range(2):
                if override:
                    image_prompt: str | None = override
                    prompt_source = "moderator"
                else:
                    image_prompt = self._generate_image_prompt_via_llm(
                        post_text=post_text, topic=topic, guidance=guidance
                    )
                    prompt_source = "llm"
                if not image_prompt:
                    self.last_image_error = "text LLM did not return an image prompt"
                    if self._last_completion_blocked:
                        # The filter refuses the same article the same way; a
                        # second turn would only pay for the refusal again.
                        self.last_image_error = (
                            f"{self.last_image_error}: {self._last_completion_error}"
                        )
                        break
                    continue
                self._active_image_call = self._log_prompt(
                    kind="image_generation",
                    provider="yandexart",
                    system_prompt=self.image_style(),
                    user_prompt=image_prompt,
                )
                self.last_image_prompt = image_prompt
                self.last_image_prompt_source = prompt_source
                image_url = self._generate_image_via_yandexart(image_prompt)
                if image_url:
                    return image_url
                if override:
                    # A second attempt would resend the same prompt to the same
                    # provider. Nothing about it can come out differently.
                    break
            if not self.last_image_error:
                label = PROVIDER_LABELS["yandexart"]
                self.last_image_error = f"{label} did not return an image"
            return None
        image_prompt = override or self._build_image_prompt(
            post_text=post_text, topic=topic, guidance=guidance
        )
        if not image_prompt.strip():
            return None
        self._log_prompt(
            kind="image_generation",
            provider="local",
            system_prompt=LOCAL_COVER.system(),
            user_prompt=image_prompt,
        )
        self.last_image_prompt = image_prompt
        self.last_image_prompt_source = "moderator" if override else "local"
        return self._generate_image_local(image_prompt)

    def _generate_post_local(self, items: list[NormalizedNewsItem], topic: str) -> tuple[str, list[SourceLink]]:
        facts = [self._as_sentence(self._article_fact(item)) for item in items]
        source_links = self._source_links_from_items(items)
        label = self.topic_label(topic)
        edition = self._topic_edition(topic)
        headline = self._local_headline(facts[0], label)
        opening = (
            f"{facts[0]} Это один из сигналов, которые сейчас задают повестку в теме «{label}»."
        )
        blocks: list[str] = []
        for fact in facts[1:4]:
            blocks.append(self._as_sentence(fact))
        middle = ""
        if blocks:
            middle = (
                "Что уже видно на практике:\n\n"
                + "\n\n".join(blocks)
            )
        extra_facts = facts[4:7]
        extra = ""
        if extra_facts:
            extra = "Дополнительный контекст:\n\n" + "\n\n".join(
                self._as_sentence(fact) for fact in extra_facts
            )
        more_facts = facts[7:]
        more = ""
        if more_facts:
            more = "Ещё сигналы из источников:\n\n" + "\n\n".join(
                self._as_sentence(fact) for fact in more_facts
            )
        conclusion = (
            f"{edition.conclusion_ru}\n\n"
            f"Тема «{label}» перестаёт быть набором разрозненных новостей и складывается "
            "в набор рабочих практик. Команды, которые раньше других собирают такие сигналы "
            "в систему решений, получают преимущество в скорости и доверии пользователей. "
            "Важно не ограничиваться отдельными анонсами: сопоставлять продукты, ограничения "
            "и сценарии внедрения, чтобы отделить маркетинг от реальной пользы на горизонте "
            "ближайших недель."
        )
        body = "\n\n".join(
            part for part in [headline, opening, middle, extra, more, conclusion] if part
        )
        prompt = self._build_summary_prompt(items=items, topic=topic)
        self._log_prompt(
            kind="post_summary",
            provider="local",
            system_prompt=POST_SUMMARY.system(edition),
            user_prompt=prompt,
        )
        return body, source_links

    @staticmethod
    def _source_links_from_items(items: list[NormalizedNewsItem]) -> list[SourceLink]:
        links: list[SourceLink] = []
        for item in unique_news_items(items, by_title=True):
            title = " ".join((item.title or "").split()) or item.canonical_url
            # The article language is known here and nowhere later, so it is
            # recorded on the link instead of being guessed at render time.
            links.append(
                {"title": title, "url": item.canonical_url, "language": item.language}
            )
        return unique_source_links(links)

    # Padding used when a generated body is shorter than `post_body_min_chars`.
    # It must be written in the language of the body: appending the Russian
    # filler to an English translation would produce a mixed-language post.
    _LENGTH_FILLER = {
        "ru": (
            "\n\nДополнительный акцент редакции: важно сопоставлять заявления вендоров "
            "с проверяемыми кейсами внедрения, стоимостью сопровождения и рисками "
            "для данных. Практический вывод — строить пилоты с измеримыми критериями "
            "успеха и коротким циклом обратной связи, а не масштабировать обещания "
            "без операционной проверки."
        ),
        "en": (
            "\n\nAn additional editorial note: vendor claims are worth "
            "checking against verifiable deployment cases, the cost of long-term "
            "support and the risks to data. The practical conclusion is to build "
            "pilots with measurable success criteria and a short feedback loop, "
            "rather than scaling promises never tested in operation."
        ),
    }

    def enforce_body_length(self, body: str, *, language: str = "ru") -> str:
        """Bring a body into the length range in force -- the safety net after the loop."""
        return self.fit_body_length(body, language=language)[0]

    def fit_body_length(self, body: str, *, language: str = "ru") -> tuple[str, str]:
        """The body in the length range in force, and how it got there.

        The loop asks the author for the range and refuses a text outside it
        (`length_blockers`), so a reviewed post rarely gets here out of range.
        What still does: a long text is cut by its structure -- sentences of
        the longest paragraphs, then a whole meaning block, never the headline
        or the closing block (`fit_to_max`, `post-length-fit-v1`); the method
        names the last step it took. A short one gets the edition's fixed
        paragraph once, whole, never cut mid-sentence (`padded`). A text still
        short after that stays short -- the protocol records it
        (`finalize_reviewed_body`) -- because repeating the paragraph to fill a
        long range would publish the same lines a dozen times. The English
        edition uses the English range (`app/body_length.py`).
        """
        text = self.clean_editorial_text(body)
        length = self.body_length
        if language != "ru":
            length = en_body_length(length)
        min_chars, max_chars = length.min_chars, length.max_chars
        filler = self._LENGTH_FILLER.get(language, self._LENGTH_FILLER["ru"])
        method = "none"
        # Once per text: a stored body that already carries the paragraph (a
        # review cycle runs this again) does not get a second copy. Its last
        # sentence is the mark -- `normalize_structure` may have moved the
        # paragraph's lead-in onto a line of its own, never inside a sentence.
        if len(text) < min_chars and filler.strip()[-60:] not in text:
            text = f"{text}{filler}"
            method = "padded"
        if len(text) > max_chars:
            text, method = fit_to_max(text, max_chars, min_chars=min_chars)
        if len(text) > max_chars:
            raise ValueError(
                f"generated post length {len(text)} is outside "
                f"{min_chars}-{max_chars} characters"
            )
        return text, method

    @staticmethod
    def clean_editorial_text(body: str) -> str:
        """Strip model formatting artifacts, then restore the block layout.

        The list markers used to be deleted in place, which left the items as
        single-newline lines inside one block -- invisible to a reader, because
        the console splits blocks on blank lines only. `normalize_structure()`
        turns them into blocks instead, and repairs the rest of the layout a
        model returned as a wall of text.
        """
        text = body.replace("\r\n", "\n").replace("\r", "\n").strip()
        text = re.sub(r"```(?:\w+)?\s*", "", text)
        text = text.replace("```", "").replace("`", "")
        text = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", text)
        text = re.sub(r"\*\*(.+?)\*\*", r"\1", text, flags=re.DOTALL)
        text = re.sub(r"__(.+?)__", r"\1", text, flags=re.DOTALL)
        text = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"\1", text)
        text = re.sub(r"(?<!_)_([^_\n]+)_(?!_)", r"\1", text)
        text = re.sub(r"[ \t]+\n", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return normalize_structure(text)

    def fallback_post_title(self, topic: str) -> str:
        # The rubric is already the left-hand side of the headline, so the
        # fallback name must not repeat it: «ИИ в городской среде: Что меняется
        # в теме сегодня», not «… : Что меняется в теме «ИИ в городской среде»».
        return "Что меняется в теме сегодня"

    @staticmethod
    def _digest_title_from_posts(bodies: list[str]) -> str:
        for body in bodies:
            for raw in body.splitlines():
                line = raw.strip()
                if not line:
                    continue
                title = _strip_headline_prefixes(line)
                if title and title.casefold().strip("<>. ") not in _GENERIC_HEADLINES:
                    return title
        return DIGEST_TITLE_FALLBACK

    @staticmethod
    def _local_headline(lead_fact: str, label: str) -> str:
        cleaned = lead_fact.strip().rstrip(".")
        if cleaned.endswith("?"):
            title = cleaned
        else:
            words = cleaned.split()
            if len(words) >= 6:
                title = " ".join(words[:10]).rstrip(",:;.")
            else:
                # `label` is the prefix of this very line; naming it again here
                # would produce the echo `_drop_label_echo()` exists to remove.
                title = "Что меняется в теме сегодня"
        return ensure_prefixed_headline(title, label, fallback_title=title)

    @staticmethod
    def _generate_image_local(prompt: str) -> str | None:
        if not prompt.strip():
            return None
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630">'
            '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
            '<stop offset="0%" stop-color="#12203d"/>'
            '<stop offset="100%" stop-color="#0b1220"/>'
            "</linearGradient></defs>"
            '<rect width="1200" height="630" fill="url(#g)"/>'
            '<circle cx="940" cy="170" r="110" fill="#4da3ff" fill-opacity="0.28"/>'
            '<circle cx="1040" cy="260" r="60" fill="#3ecf8e" fill-opacity="0.28"/>'
            '<text x="72" y="330" fill="#e9edf5" font-size="48" font-family="Segoe UI, Arial, sans-serif">'
            "AI News</text>"
            '<text x="72" y="390" fill="#9fb0cf" font-size="24" font-family="Segoe UI, Arial, sans-serif">'
            "Stage 1 local cover</text>"
            "</svg>"
        )
        encoded = base64.b64encode(svg.encode("utf-8")).decode("ascii")
        return f"data:image/svg+xml;base64,{encoded}"

    def resolve_content_provider(self) -> str:
        """Provider for the next text call: moderator choice, then `.env`, then auto."""
        return resolve_content_provider_for(self.content_provider_override, self.settings)

    def resolve_review_provider(self) -> str:
        """Provider for the editor agent.

        `same` follows whichever model wrote the post. A named provider is used
        only when its credentials exist -- an editor that cannot be called at all
        is worse than an editor sharing the author's blind spots -- otherwise
        this falls back to the author's provider.
        """
        author = self.resolve_content_provider()
        selection = self.settings.editorial_review_provider
        if selection in LLM_TEXT_PROVIDERS and self.content_provider_available(selection):
            return selection
        return author

    def resolve_image_provider(self) -> str:
        """Provider for the next cover: moderator choice, then `.env`, then auto."""
        return resolve_image_provider_for(self.image_provider_override, self.settings)

    def _generate_knowledge(
        self,
        items: list[NormalizedNewsItem],
        topic: str,
        provider: str,
    ) -> KnowledgeSheet | None:
        """Generated Knowledge Prompting, step one: the knowledge sheet before the author.

        One structured call; its answer goes through the veto of
        `app/knowledge.py`. Any failure -- the switch is off, the provider is
        silent, nothing survives the veto -- leaves the author to write from
        the sources alone, exactly as before, and never fails the post.
        """
        if not self.settings.editorial_knowledge_enabled:
            self.last_knowledge = {"enabled": False, "reason": REASON_DISABLED}
            return None
        edition = self._topic_edition(topic)
        # With the author's dossier the sheet asks five questions of its thesis
        # by key (`post-author-dossier-v1`, D1); the call kind stays the same.
        research = self.settings.editorial_dossier_enabled
        spec = POST_KNOWLEDGE_RESEARCH if research else POST_KNOWLEDGE
        answer = self._complete_text(
            provider=provider,
            kind="post_knowledge",
            schema=spec.schema,
            system_prompt=spec.system(edition),
            user_prompt=spec.build_user(
                items=items,
                topic_label=self.topic_label(topic),
                min_chars=self.body_length.min_chars,
                max_chars=self.body_length.max_chars,
                edition=edition,
            ),
        )
        sheet = parse_knowledge(answer or "", items, slots=research) if answer else None
        error = reason = ""
        if answer is None:
            reason = REASON_NO_ANSWER
            error = self._last_completion_error or f"{provider} returned no knowledge sheet"
        elif sheet is None and not parse_json_object(answer):
            reason = REASON_UNPARSEABLE
            error = "the knowledge sheet answer carried no readable JSON object"
        elif sheet is None:
            reason = REASON_VETO
            error = "the knowledge sheet had nothing usable left after the veto"
        self.last_knowledge = {
            "enabled": True,
            "sheet": sheet.as_dict() if sheet is not None else None,
            "error": error,
            "reason": reason,
        }
        return sheet

    def _generate_dossier(
        self,
        items: list[NormalizedNewsItem],
        topic: str,
        provider: str,
        knowledge: KnowledgeSheet | None,
    ) -> AuthorDossier | None:
        """The author's dossier: the thesis's questions answered from the sources (`post-author-dossier-v1`).

        One structured call between the sheet and the author, only while
        `EDITORIAL_DOSSIER_ENABLED` is on; its answer goes through the veto of
        `app/dossier.py`. It sees the thesis, the questions and the sources the
        sheet's facts cite -- never the facts themselves (D4). Any failure
        leaves the author with the sheet and the sources, as before, and never
        fails the post; without a sheet to question or a description to quote
        (a regeneration from headlines) nothing is asked at all.
        """
        if not self.settings.editorial_dossier_enabled:
            return None
        questions = knowledge.slotted_questions() if knowledge is not None else []
        if knowledge is None or not knowledge.angle or len(questions) < MIN_QUESTIONS:
            self.last_dossier = {"enabled": True, "dossier": None, "error": "", "reason": REASON_NO_SHEET}
            return None
        sources = dossier_sources(knowledge, items)
        if thin_sources(sources):
            self.last_dossier = {"enabled": True, "dossier": None, "error": "", "reason": REASON_THIN_SOURCES}
            return None
        edition = self._topic_edition(topic)
        answer = self._complete_text(
            provider=provider,
            kind="post_dossier",
            schema=POST_DOSSIER.schema,
            system_prompt=POST_DOSSIER.system(edition),
            user_prompt=POST_DOSSIER.build_user(
                sources=sources,
                thesis=knowledge.angle,
                questions=questions,
                topic_label=self.topic_label(topic),
                edition=edition,
            ),
        )
        dossier = (
            parse_dossier(answer, sources=sources, questions=questions, thesis=knowledge.angle)
            if answer
            else None
        )
        error = reason = ""
        if answer is None:
            reason = REASON_NO_ANSWER
            error = self._last_completion_error or f"{provider} returned no dossier"
        elif dossier is None and not parse_json_object(answer):
            reason = REASON_UNPARSEABLE
            error = "the dossier answer carried no readable JSON object"
        elif dossier is None:
            reason = REASON_VETO
            error = "the dossier kept fewer than two answered questions after the veto"
        self.last_dossier = {
            "enabled": True,
            "dossier": dossier.as_dict() if dossier is not None else None,
            "error": error,
            "reason": reason,
        }
        return dossier

    def _generate_via_llm(
        self,
        items: list[NormalizedNewsItem],
        topic: str,
        provider: str,
        knowledge: KnowledgeSheet | None = None,
        dossier: AuthorDossier | None = None,
    ) -> str | None:
        prompt = self._build_summary_prompt(items=items, topic=topic, knowledge=knowledge, dossier=dossier)
        return self._complete_text(
            provider=provider,
            kind="post_summary",
            system_prompt=POST_SUMMARY.system(self._topic_edition(topic)),
            user_prompt=prompt,
        )

    def _generate_image_prompt_via_llm(
        self,
        post_text: str,
        topic: str,
        *,
        guidance: str | None = None,
    ) -> str | None:
        provider = self.resolve_content_provider()
        if provider not in LLM_TEXT_PROVIDERS:
            return None
        edition = self._topic_edition(topic)
        return self._complete_text(
            provider=provider,
            kind="image_prompt",
            system_prompt=IMAGE_PROMPT.system(edition),
            user_prompt=IMAGE_PROMPT.build_user(
                topic_label=self._prompt_label(topic, edition),
                post_text=post_text,
                guidance=guidance,
            ),
        )

    def _gigachat_access_token(self) -> str | None:
        if not self.settings.gigachat_api_key:
            return None
        now_ms = int(time.time() * 1000)
        if self._gigachat_token and now_ms < self._gigachat_token_exp_ms - 60_000:
            return self._gigachat_token

        # If key already looks like a bearer token, use it as-is.
        if "." in self.settings.gigachat_api_key and ":" not in self.settings.gigachat_api_key:
            self._gigachat_token = self.settings.gigachat_api_key
            self._gigachat_token_exp_ms = now_ms + 30 * 60 * 1000
            return self._gigachat_token

        payload = f"scope={self.settings.gigachat_scope}".encode("utf-8")
        try:
            raw = post_bytes(
                self.settings.gigachat_oauth_url,
                payload,
                headers={
                    "Authorization": f"Basic {self.settings.gigachat_api_key}",
                    "RqUID": str(uuid.uuid4()),
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                },
                timeout=20,
                # Sber's chain is signed by Минцифры НУЦ; Python's default CA
                # store often lacks it. Governed by the process TLS policy:
                # off once the root is in the image or in TLS_CA_BUNDLE.
                allow_insecure_retry=credential_insecure_retry_allowed(),
            )
            data = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            self._last_request_error = short_error(exc)
            return None
        token = data.get("access_token") if isinstance(data, dict) else None
        if not token:
            self._last_request_error = "gigachat oauth returned no access_token"
            return None
        self._gigachat_token = token
        self._gigachat_token_exp_ms = int(data.get("expires_at") or (now_ms + 30 * 60 * 1000))
        return token

    def _generate_image_via_yandexart(self, prompt: str) -> str | None:
        """Cover from Yandex AI Studio through the synchronous Images API.

        The method name is kept because it is the seam the rest of the service
        and its tests reach for. The asynchronous Operation contract it used to
        dispatch to was switched off by Yandex on 2026-09-07 and is gone.
        """
        if not self.settings.yandex_art_api_key or not self.settings.yandex_art_folder_id:
            self.last_image_error = "Yandex image API key or folder ID is not configured"
            return None
        positive_prompt = self._fit_yandex_prompt(prompt)
        if not positive_prompt:
            self.last_image_error = "Yandex image prompt is empty"
            return None
        return self._generate_image_via_images_api(positive_prompt)

    def _generate_image_via_images_api(self, positive_prompt: str) -> str | None:
        """One synchronous request to the OpenAI-compatible Images API.

        There is no operation to poll any more: the call blocks for as long as
        the image takes, so the entire generation budget lives in one timeout
        rather than in a loop.
        """
        label = PROVIDER_LABELS["yandexart"]
        payload = build_images_payload(self.settings, positive_prompt, self.generation_profile)
        headers = build_images_headers(self.settings)
        # A synchronous call surfaces a rate limit or a gateway hiccup directly,
        # where the async contract used to absorb it inside the poll loop. One
        # cheap retry here is worth more than another turn of the outer loop in
        # `generate_image`, which would pay for a fresh text-LLM prompt first.
        active = self._active_image_call
        call_id = active.call_id if active is not None else new_call_id()
        model = normalize_image_model(payload.get("model"))
        for attempt in range(2):
            data = self._post_json(
                self.settings.yandex_art_images_url,
                payload,
                headers=headers,
                timeout=self.settings.yandex_art_request_timeout_seconds,
            )
            if data is not None:
                image = self._extract_image_from_payload(data)
                if not image:
                    self.last_image_error = f"{label} response has no image"
                usage = data.get("usage") if isinstance(data, dict) else None
                self._record_usage(
                    image_usage_record(
                        call_id=call_id,
                        model=model,
                        attempt=attempt + 1,
                        succeeded=bool(image),
                        error=None,
                        raw_usage=usage if isinstance(usage, dict) else None,
                    )
                )
                return image
            error = self._last_request_error or f"{label} request failed"
            self.last_image_error = error
            self._record_usage(
                image_usage_record(
                    call_id=call_id, model=model, attempt=attempt + 1, succeeded=None, error=error
                )
            )
            if attempt == 0 and _is_transient_error(error):
                time.sleep(_IMAGES_RETRY_DELAY_SECONDS)
                continue
            return None
        return None

    def image_style(self) -> str:
        """Cover style in force: the preset's, else the configured one."""
        preset = effective_image_preset(self.generation_profile, self.settings)
        return str(resolve_image_value(preset, self.settings, "image_style") or "")

    def _fit_yandex_prompt(self, prompt: str) -> str:
        limit = int(
            resolve_image_value(
                effective_image_preset(self.generation_profile, self.settings),
                self.settings,
                "image_prompt_max_chars",
            )
            or self.settings.yandex_art_prompt_max_chars
        )
        style = " ".join(self.image_style().split()).strip(" .")
        description = " ".join(prompt.split()).strip()
        combined = ". ".join(part for part in (style, description) if part)
        if len(combined) <= limit:
            return combined
        shortened = combined[:limit].rstrip()
        word_boundary = shortened.rfind(" ")
        if word_boundary >= int(limit * 0.8):
            shortened = shortened[:word_boundary]
        return shortened.rstrip(" ,;:-.")

    @staticmethod
    def _extract_image_from_payload(payload: dict[str, object]) -> str | None:
        def extract(value: object, key: str = "") -> str | None:
            if isinstance(value, str):
                # A bare http(s) string is only a cover when it sits under a key
                # that claims to be one. The generic walk below visits every key
                # in the response, so accepting any URL-shaped string made an
                # HTTP-200 error envelope -- or an RFC 7807 body whose `type` is
                # a documentation link -- storable as the cover.
                if key in _IMAGE_URL_KEYS and value.startswith(("http://", "https://")):
                    return value
                if value.startswith("data:image/"):
                    return value
                if key in _IMAGE_BYTES_KEYS and value:
                    return _data_uri_from_base64(value)
                return None
            if isinstance(value, dict):
                priority = (
                    "image_url",
                    "imageUrl",
                    "url",
                    "image",
                    "b64_json",
                    "base64",
                    "imageBytes",
                    "response",
                    "result",
                    "images",
                )
                for child_key in priority:
                    if child_key in value:
                        result = extract(value[child_key], child_key)
                        if result:
                            return result
                for child_key, child_value in value.items():
                    result = extract(child_value, child_key)
                    if result:
                        return result
            if isinstance(value, list):
                for item in value:
                    result = extract(item, key)
                    if result:
                        return result
            return None

        result = extract(payload)
        if result:
            return result
        return None

    def _select_indices_via_llm(
        self,
        items: list[NormalizedNewsItem],
        topic: str,
        provider: str,
        limit: int,
    ) -> list[int]:
        answer = self._complete_text(
            provider=provider,
            kind="topic_selection",
            schema=TOPIC_SELECTION.schema,
            system_prompt=TOPIC_SELECTION.system(),
            user_prompt=TOPIC_SELECTION.build_user(
                topic_label=self.topic_label(topic),
                keywords=self.topic_keywords(topic),
                limit=limit,
                items=items,
            ),
        )
        return parse_selected_indices(answer, item_count=len(items), limit=limit)

    def topic_relevance(self, item: NormalizedNewsItem, topic: str) -> int:
        """How many of `topic`'s keywords the item mentions.

        A keyword is found as a whole word, a Latin one with its plural: `agent`
        finds `agents`, never `agency`, and `prompt` never `promptly`. Every form
        of a word is asked for, with `KEYWORD_FORMS_MARKER` at its end:
        `нейросет*` finds `нейросети` and `нейросетей` (`_topic_keyword_pattern`).
        That is the rule the console states (`topics.catalogueLede`).

        Why not a prefix for every keyword (step DS-0.10 tried it): a match here
        widens the model's cut (`expand_topic_pool`), and the quota then ranks
        by quality alone, so a stem that ran on into another family put
        «…сообщает агентство Moody's» under «LLM и агенты» (`агент`) and a new
        species of spider («открытии») first under «ИИ в разработке» (`открыт`).
        A stem written before the mark existed keeps finding what it always
        found -- itself, as a whole word.

        The start stays word-bounded rather than a bare substring test: the score
        *excludes* material from a post, so `api` must not be found inside
        `capital`. A multi-word keyword (`open source`, `языков* модел*`) is
        matched word by word, with any whitespace between.
        """
        keywords = [word.lower() for word in self.topic_keywords(topic) if word.strip()]
        if not keywords:
            return 0
        haystack = f"{item.title or ''} {item.summary or ''}".lower()
        return sum(1 for word in keywords if _topic_keyword_pattern(word).search(haystack))

    def is_ai_related(self, item: NormalizedNewsItem) -> bool:
        """Whether the item belongs to this publication's subject at all.

        A feed like `nplus1.ru/rss` carries general science, so a post about AI in
        industry once listed an article about a new species of spider under
        `Источники`. Topic keywords alone cannot be the gate -- they are narrow, and
        a real headline such as `Нейросети меняют отрасль` matches none of them --
        so domain membership is judged by its own broad vocabulary.
        """
        haystack = f"{item.title or ''} {item.summary or ''}".lower()
        return any(_domain_term_pattern(term).search(haystack) for term in AI_DOMAIN_TERMS)

    def filter_items_by_topic(
        self,
        items: list[NormalizedNewsItem],
        topic: str,
    ) -> list[NormalizedNewsItem]:
        """Items carrying at least one keyword of `topic`, best match first.

        A topic without a vocabulary cannot judge relevance, so it keeps the pool
        untouched instead of emptying it.
        """
        unique_items = unique_news_items(items, by_title=True)
        if not [word for word in self.topic_keywords(topic) if word.strip()]:
            return unique_items
        scored = [
            (self.topic_relevance(item, topic), item.quality_score, index, item)
            for index, item in enumerate(unique_items)
        ]
        relevant = [entry for entry in scored if entry[0] > 0]
        relevant.sort(key=lambda entry: (-entry[0], -entry[1], entry[2]))
        return [entry[3] for entry in relevant]

    def select_topic_pool(
        self,
        items: list[NormalizedNewsItem],
        topic: str,
        minimum: int,
    ) -> tuple[list[NormalizedNewsItem], str | None]:
        """Evidence a post about `topic` may cite, and why it looks the way it does.

        On-topic material comes first. Only when there is less of it than `minimum`
        is the pool topped up -- and then just to that floor, from other items of
        this publication's subject, never from the raw feed. That bound is the whole
        point: a quiet day used to hand the generator ten arbitrary articles, so the
        post cited material it had never read. An owner whose top-up is off
        (`ai_top_up`, step DS-0b.2) gets the on-topic material alone.
        """
        unique_items = unique_news_items(items, by_title=True)
        on_topic = self.filter_items_by_topic(unique_items, topic)
        if len(on_topic) >= minimum:
            return on_topic, None
        if not self.ai_top_up:
            return on_topic, (
                f"topic '{topic}': {len(on_topic)} on-topic of {len(unique_items)} fetched, "
                f"below the minimum of {minimum}; {NO_TOP_UP_REASON}"
            )

        chosen = {id(item) for item in on_topic}
        spare = [
            item
            for item in unique_items
            if id(item) not in chosen and self.is_ai_related(item)
        ]
        spare.sort(key=lambda item: item.quality_score, reverse=True)
        top_up = spare[: max(minimum - len(on_topic), 0)]
        pool = on_topic + top_up
        reason = (
            f"topic '{topic}': {len(on_topic)} on-topic of {len(unique_items)} fetched, "
            f"below the minimum of {minimum}"
        )
        if top_up:
            reason = f"{reason}; topped up with {len(top_up)} related AI items"
        elif not pool:
            reason = f"{reason}; no related AI material to top up with"
        return pool, reason

    def _select_items_for_topic_local(
        self,
        items: list[NormalizedNewsItem],
        topic: str,
        limit: int,
    ) -> list[NormalizedNewsItem]:
        pool, _ = self.select_topic_pool(
            items, topic, self.settings.topic_selection_min_items
        )
        return pool[:limit]

    def _build_summary_prompt(
        self,
        items: list[NormalizedNewsItem],
        topic: str,
        knowledge: KnowledgeSheet | None = None,
        dossier: AuthorDossier | None = None,
    ) -> str:
        return POST_SUMMARY.build_user(
            items=items,
            topic_label=self.topic_label(topic),
            min_chars=self.body_length.min_chars,
            max_chars=self.body_length.max_chars,
            paragraphs_per_block=block_paragraphs(self.body_length),
            knowledge=knowledge,
            edition=self._topic_edition(topic),
            dossier=dossier,
        )

    def _complete_text(
        self,
        provider: str,
        system_prompt: str,
        user_prompt: str,
        kind: str = "llm_completion",
        round: int = 0,
        schema: Mapping[str, Any] | None = None,
    ) -> str | None:
        """One chat call; `schema` is the JSON answer a parser will read (`structured-answers-v1`).

        With a schema the provider is asked for JSON (`response_format_for`); a
        provider that refuses the format with HTTP 400/422 gets the request
        again without it, and this process does not send it the format again.
        An answer no parser can read is asked for once more, with the model's
        own answer and the reason in the conversation; the readable one wins,
        otherwise the first is returned for the parser to refuse. Every
        request is a ledger row with its attempt number.
        """
        # Logged before the request so a call that dies on the wire still leaves
        # a trace; the answer is attached to the same entry afterwards.
        # The chat payload is identical for every text LLM. Only the URL, model
        # id and how the bearer token is obtained differ — that is transport,
        # not a second editorial pipeline.
        entry = self._log_prompt(
            kind=kind,
            provider=provider,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            round=round,
        )
        self._last_completion_error = None
        self._last_completion_blocked = False
        structured = schema is not None and kind in JSON_CHAT_KINDS
        response_format = (
            response_format_for(self.settings, provider, schema)
            if structured and provider not in self._refused_formats
            else None
        )
        payload = build_chat_payload(
            self.settings,
            provider,
            system_prompt,
            user_prompt,
            self.generation_profile,
            kind,
            response_format=response_format,
        )
        timeout = chat_completion_timeout_seconds(
            self.settings,
            effective_text_preset(self.generation_profile, self.settings),
            kind,
            provider,
            max_body_chars=self.body_length.max_chars,
        )
        if provider == "deepseek":
            if not self.settings.deepseek_api_key:
                entry.response = "(not called: no DeepSeek API key configured)"
                self._last_completion_error = "no DeepSeek API key configured"
                return None
        elif provider == "gigachat":
            if not self._gigachat_access_token():
                entry.response = "(not called: no GigaChat access token)"
                self._last_completion_error = "no GigaChat access token"
                return None
        else:
            entry.response = f"(not called: unknown provider {provider!r})"
            self._last_completion_error = f"unknown provider {provider!r}"
            return None
        attempt = 1
        response = self._post_chat(provider, payload, timeout)
        if (
            not response
            and "response_format" in payload
            and (self._last_request_error or "").startswith(_REFUSED_BODY_MARKERS)
        ):
            # The provider does not take the JSON mode (an older host, a schema
            # it cannot read): the plain request still gets an answer.
            self._record_chat_usage(entry, payload, None, attempt=attempt, error=self._last_request_error)
            self._refused_formats.add(provider)
            logger.warning(
                "%s refused the JSON mode for %s (%s); sending without it from now on",
                provider, kind, self._last_request_error,
            )
            payload = {key: value for key, value in payload.items() if key != "response_format"}
            attempt += 1
            response = self._post_chat(provider, payload, timeout)
        if not response:
            detail = self._last_request_error or "provider returned nothing"
            self._record_chat_usage(entry, payload, None, attempt=attempt, error=detail)
            entry.response = f"(no answer: {detail})"
            self._last_completion_error = detail
            return None
        requested_max = _payload_max_tokens(payload)
        extract = extract_chat_completion(response, max_tokens=requested_max, provider=provider)
        self._record_chat_usage(entry, payload, response, attempt=attempt, has_text=bool(extract.text))
        if (
            extract.text is None
            and extract.finish_reason == "length"
            and requested_max is not None
            and not uses_standard_sampling(kind)
        ):
            retry_payload = dict(payload)
            retry_payload.pop("max_tokens", None)
            attempt += 1
            retry_response = self._post_chat(provider, retry_payload, timeout)
            if retry_response:
                extract = extract_chat_completion(retry_response, max_tokens=None, provider=provider)
                self._record_chat_usage(
                    entry, retry_payload, retry_response, attempt=attempt, has_text=bool(extract.text)
                )
            else:
                self._record_chat_usage(
                    entry, retry_payload, None, attempt=attempt, error=self._last_request_error
                )
        if extract.text and structured and not parse_json_object(extract.text):
            repaired = self._repair_structured(entry, provider, payload, extract.text, timeout, attempt + 1)
            if repaired:
                entry.response = repaired
                return repaired
        if extract.text:
            entry.response = extract.text
            return extract.text
        detail = extract.empty_detail or "empty completion"
        entry.response = f"(no answer: {detail})"
        self._last_completion_error = detail
        if extract.blocked:
            self._last_completion_blocked = True
            # The request came back refused, so the paths that report
            # `_last_request_error` name the filter instead of a bare "no text".
            self._last_request_error = detail
        return None

    def _repair_structured(
        self,
        entry: PromptLogEntry,
        provider: str,
        payload: dict[str, object],
        answer: str,
        timeout: int,
        attempt: int,
    ) -> str | None:
        """The same request once more, with the unreadable answer and why; `None` unless now readable."""

        messages = payload.get("messages")
        conversation = list(messages) if isinstance(messages, list) else []
        repair_payload = {
            **payload,
            "messages": [
                *conversation,
                {"role": "assistant", "content": answer},
                {"role": "user", "content": repair_request("в нём нет ни одного разбираемого объекта")},
            ],
        }
        response = self._post_chat(provider, repair_payload, timeout)
        if not response:
            self._record_chat_usage(entry, repair_payload, None, attempt=attempt, error=self._last_request_error)
            return None
        extract = extract_chat_completion(response, max_tokens=_payload_max_tokens(repair_payload), provider=provider)
        self._record_chat_usage(entry, repair_payload, response, attempt=attempt, has_text=bool(extract.text))
        if extract.text and parse_json_object(extract.text):
            return extract.text
        return None

    def _build_image_prompt(
        self,
        post_text: str,
        topic: str,
        *,
        guidance: str | None = None,
    ) -> str:
        edition = self._topic_edition(topic)
        return LOCAL_COVER.build_user(
            topic_label=self._prompt_label(topic, edition),
            post_text=post_text,
            guidance=guidance,
            edition=edition,
        )

    @staticmethod
    def _summarize_title_locally(title: str) -> str:
        cleaned = " ".join(title.split())
        if len(cleaned) > 150:
            cleaned = f"{cleaned[:147]}..."
        return cleaned.rstrip(".")

    @staticmethod
    def _as_sentence(text: str) -> str:
        cleaned = text.strip()
        if cleaned.endswith((".", "!", "?")):
            return cleaned
        return f"{cleaned}."

    @classmethod
    def _article_fact(cls, item: NormalizedNewsItem) -> str:
        title = cls._summarize_title_locally(item.title)
        snippet = " ".join((item.summary or "").split())
        if len(snippet) > 220:
            snippet = f"{snippet[:217].rsplit(' ', 1)[0]}..."
        if snippet and snippet.lower() not in title.lower():
            return f"{title}: {snippet}"
        return f"{title}."

    def _record_chat_usage(
        self,
        entry: PromptLogEntry,
        payload: dict[str, object],
        response: dict[str, Any] | None,
        *,
        attempt: int,
        has_text: bool = False,
        error: str | None = None,
    ) -> None:
        """One ledger row per HTTP request, including the retry without `max_tokens`.

        The first, empty answer of a retried call carries the reasoning tokens
        that exhausted the budget and is usually the dearer of the two; a ledger
        that only saw the retry would halve the price of every such post.
        """
        # Priced by the model that was ordered: GigaChat echoes `model` with a build
        # version (`GigaChat-2-Max:2.0.28.2`), which no price list names. The echo
        # stays in `raw_usage` through the response's `usage` object only.
        model = str(payload.get("model") or "")
        if not model and isinstance(response, dict):
            model = str(response.get("model") or "").split(":", 1)[0]
        self._record_usage(
            chat_usage_record(
                call_id=entry.call_id,
                kind=entry.kind,
                provider=entry.provider,
                model=model,
                attempt=attempt,
                round=entry.round,
                response=response,
                error=error,
                has_text=has_text,
            )
        )

    def _post_chat(
        self,
        provider: str,
        payload: dict[str, object],
        timeout: int,
    ) -> dict[str, object] | None:
        """One chat HTTP call. Credentials are checked by `_complete_text`."""
        if provider == "deepseek":
            return self._post_json(
                self.settings.deepseek_base_url,
                payload,
                headers={"Authorization": f"Bearer {self.settings.deepseek_api_key}"},
                timeout=timeout,
            )
        if provider == "gigachat":
            access_token = self._gigachat_access_token()
            if not access_token:
                self._last_completion_error = "no GigaChat access token"
                return None
            return self._post_json(
                self.settings.gigachat_base_url,
                payload,
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=timeout,
                allow_insecure_retry=credential_insecure_retry_allowed(),
            )
        self._last_completion_error = f"unknown provider {provider!r}"
        return None

    def _post_json(
        self,
        url: str,
        payload: dict[str, object],
        headers: dict[str, str] | None = None,
        timeout: int = 30,
        allow_insecure_retry: bool = False,
    ) -> dict[str, object] | None:
        self._last_request_error = None
        try:
            return post_json(
                url,
                payload,
                headers=headers,
                timeout=timeout,
                allow_insecure_retry=allow_insecure_retry,
            )
        except Exception as exc:
            self._last_request_error = short_error(exc)
            return None

