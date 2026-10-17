"""The plan of search queries (L2): from the brief of a topic to the queries a run sends, every operator the code's.

Step DS-2.7 of `docs/discovery/stage2/plan.md` (change `discovery-retrieval-v1`;
decision R-D33; `docs/discovery/06-llm.md` L2, `04-retrieval.md` §2 and C3).
The service layer only: the run of a day (step 2.9) and the catalogue (step
2.8) ask for a plan, the search client (step 2.6) sends it.

**What may be planned** (gate Q1, I-D4): the version of the brief in force,
while `BriefDesk.query_basis` lets it go out. A version the caller names that
is no longer that one, or a topic with none, is refused (`PlanRefused`) before
anything is asked of anybody -- no model, no Wordstat, no journal row. In `off`
nothing either (`DiscoveryOff`): the payer follows the owner's effective mode
(plan §2.6), unless a run brings the payer its claim fixed.

**Who writes what.** DeepSeek proposes words -- `query_plan.v1`
(`app/prompts/plan.py`), asked through `app/discovery/llm_client.py` inside
`discovery_billing`, outside every lock (I-D2), its answer a `json_object` the
code checks (`check_answer`); one retry with the error, then the template
path. The code writes the rest:
- the operators. Whatever a model or a field of the brief brings -- `site:` and
  the other operators with their argument, an address, a minus word, quotes,
  `|`, brackets -- is reduced to words (`words_only`). The code's own are
  `site:` to a domain the person named in the brief (`origin: user`) or the
  caller's catalogue hands over, and `|` between the brief's keywords on the
  template path;
- the request's parameters (`PlannedQuery.params`, the JSON names of the
  Search API, and its values by the proto's names, which the search client
  holds): `searchType` by the language of the query -- `ru` `SEARCH_TYPE_RU`,
  `en` `SEARCH_TYPE_COM`, Russian alone under the approval condition `ru_only`
  (`07` §7.5); `familyMode` the policy's (gate Q4); `period` on every query,
  `site:` ones included (R-D30, gate Q3(e)) -- `PERIOD_DAY` for a run's day,
  `PERIOD_2_WEEKS` for the catalogue (R-D39); `groupMode` and `fixTypoMode` by
  the query (`04` §1.1: `GROUP_MODE_FLAT` and `FIX_TYPO_MODE_OFF` for
  `site:`, no typo fix for a Russian query with a Latin name). The platform's
  constants -- groups on a page, documents in a group, passages, sorting,
  region -- are the client's (`PlannedQuery.search_query`);
- the size (R-D33): 12 queries by default, 10 to 16, each at most 120
  characters and 400 with its operators (and 40 words, the Search API's
  limit), plus `site:` queries -- 3, 10 for a narrow topic -- which the run
  sends out of the draft's window (C4);
- the coverage (`06` L2.1): every aspect of `include` and every entity the
  person named is in at least one query. The model's `covers` is a claim the
  words of the query must bear out (`Facet`); a facet no query covers gets
  its template query.

**Gates.** Every query passes gates Q1, Q3(a)-(e) and Q4
(`QueryGates.check_search`; `strict_q3` under that approval condition) before
it leaves the planner. A query a gate stops is journaled in
`discovery_queries` -- outcome `blocked`, channel `search_deferred`, the way a
plan goes out (a run's, R-D40; a catalogue's, R-D39), the query as it would
have gone and the gates' answer, the evidence of article 13.53 -- and the next
template query takes its place: «запрос снимается, план пересобирается» (`07`
§1.2). A query that passes is journaled by the search client alone, once,
when it is handed over (`QueryPlan.search_queries`, `search_scope`): the
client gates it again at its entry, as the plan's step 2.6 requires, and its
row carries the plan's origin and kind beside the gates' answer. Its own
`gates` stay in the plan as the trace of the planning.

**Three in a row** (`07` §1.2, «три снятых подряд → тема на ручную
проверку»; step DS-2.9). The rule lives here, where the queries are gated in
the order they are offered -- the model's, then the templates', then the
`site:` ones -- so «in a row» is exact: three gate refusals with no query
passing between them (a query skipped for its language, an exclusion or its
length is no gate's answer and neither breaks nor extends the run). Every plan
goes through here -- a run's and a catalogue's alike --, which a run reading
`QueryPlan.blocked` afterwards could not say: the codes there have lost their
order among the queries that passed. The version in force then goes back to
the administrator (`BriefDesk.hold_for_review`) and the plan is refused
(`PlanRefused`, `held_for_review`): nothing of it goes out. A version the
administrator approved under the policy in force is not sent back again: the
stopped queries still never leave, and the rest of the plan goes.

**The template path** (`06` L2.4) -- no model, nothing paid, the same every
time: the labels, each aspect with the first place of the geography, the five
main entities with the place (a place with the first aspect: a city alone is
everything that happens in it), the `site:` queries, the brief's keywords
glued with `|` as v1 glues them with `OR`, then the keywords one by one. Taken when the
caller asks for it, when DeepSeek has no key, when the payer's month or the
platform's day is spent (`BudgetExhausted`), when the provider refuses or the
transport fails, and after a second answer that fails the check. It is the
base of experiment H3, too.

**Wordstat** (`04` §1.7, C3): `GetTop` 1-3 times per version of the brief of
a Russian topic -- its label and two of its entities -- through the narrow
interface `Wordstat`: `ClientWordstat`, the search client's
(`SearchClient.wordstat_top`). The phrases are data for the prompt, fenced;
the model may take three of them. The client keeps the whole of a request's
account, as it does for every paid request of its own -- gates Q1 and
Q3(a)-(d) (Wordstat has no window and no family filter), the owner's day
(`wordstat`, 10 by default, R-D21), the three of a version (one conditional
`INSERT` of the journal row before the request: neither a restart nor a
second thread makes a fourth), the cloud's hour and the breaker, the journal
row and the ledger row --, so nothing of it is counted twice; the planner
neither reserves nor journals. A request that certainly never left comes
back as `WordstatNotSent` with the client's code; any other failure is a
request that may have left. None while a mandatory register is stale
(I-D11), on the template path, or for a topic without Russian.

**Money.** The model's call bills the payer under `usage_owner`
`discovery_run` of the run that asked -- its ceiling counts it (plan §5) -- or
`query_plan` of the brief's version without one; Wordstat bills `query_plan`
always, a step of the brief and not of a run (plan §2.6). The platform's
ceiling counts both (`V2_OWNER_KINDS`).

**The cache** -- in memory, per owner, topic, brief version and policy version:
the model's answer as the code accepted it, reused by every purpose and day,
as `06` L2.1 keeps the plan per version of the brief. The gates and the
assembly run on every call: the registers change. An answer that failed the
check twice, or that the provider refused, waits a day before the model is
asked again. A restart asks the model anew (≈ 0.1 ₽); the rule of three of
Wordstat holds across it, by the journal.
"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Protocol

from app.budget import BudgetExhausted
from app.discovery import limits, modes
from app.discovery.brief import NICHE_SLUG, BriefVersion, normalize_domain
from app.discovery.journal import (
    CHANNEL_SEARCH_DEFERRED,
    GATE_MODE_ENFORCE,
    KIND_QUERY,
    OUTCOME_BLOCKED,
    PURPOSE_CATALOG,
    PURPOSE_PLAN,
    PURPOSE_RUN,
)
from app.discovery.llm_client import ERROR_EMPTY, ERROR_NOT_CONFIGURED, ERROR_NOT_JSON, DiscoveryChat, PostBytes
from app.discovery.paid import BillingRefused, discovery_billing
from app.discovery.policy.catalogue import CATALOGUE, Catalogue
from app.discovery.policy.gates import PASS, Q1, GateDecision, QueryDecision, QueryGates
from app.discovery.policy.index import load_index
from app.discovery.search_client import (
    CODE_BILLING_REFUSED,
    CODE_NOT_SENT,
    CODE_QUERY_BLOCKED,
    CODE_WORDSTAT_PER_BRIEF,
    FIX_TYPO_MODE_OFF,
    FIX_TYPO_MODE_ON,
    GROUP_MODE_DEEP,
    GROUP_MODE_FLAT,
    PERIOD_2_WEEKS,
    PERIOD_DAY,
    SEARCH_TYPE_COM,
    WORDSTAT_PER_BRIEF_VERSION,
    SearchFailed,
    SearchQuery,
    SearchRefused,
    SearchScope,
)
from app.editorial_review import parse_json_object
from app.prompts.data import clean, new_mark
from app.prompts.plan import (
    ANSWER_KEYS,
    HYDE_MAX_CHARS,
    HYDE_TEXTS,
    LANGUAGES,
    MAX_QUERIES,
    MIN_QUERIES,
    NEGATIVE_TERM_MAX_CHARS,
    NEGATIVE_TERMS,
    QUERY_KINDS,
    QUERY_PLAN,
    TEXT_MAX_CHARS,
)
from app.time_utils import utc_now_naive
from app.usage_tracking import usage_owner, usage_scope

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.service import AINewsService

logger = logging.getLogger(__name__)

# The kind of the call on the ledger and in `STRUCTURED_CHAT_KINDS`.
KIND_PLAN = "query_plan"
# `06` L8.4: some 800 tokens of output; sixteen queries, the noise words and
# three headlines of 300 characters in Russian fit with room.
PLAN_MAX_TOKENS = 2000
# The calls of the model a plan makes at most: an answer and one retry with
# its error (`06` L2) -- each billed, so a price of a plan counts both (G-S2 F-2).
PLAN_ATTEMPTS = 2

# What a plan is for -- the journal's words, `app/discovery/journal.py` -- and
# the window its queries search in (R-D30, R-D39).
WINDOW_OF = {PURPOSE_RUN: PERIOD_DAY, PURPOSE_CATALOG: PERIOD_2_WEEKS}

# R-D33: the plan, and the `site:` queries beside it.
DEFAULT_SIZE = 12
MIN_SIZE = 10
MAX_SIZE = MAX_QUERIES
SITE_MAX = 3
SITE_MAX_NARROW = 10
# The Search API's limits of one query, its operators included (`04` §1.1).
QUERY_MAX_CHARS = 400
QUERY_MAX_WORDS = 40

# Wordstat (`04` §1.7): at most three requests per version of a brief -- the
# client's rule, and so the number of seeds --, the phrases each brings, how
# many of them the model is shown.
WORDSTAT_PER_VERSION = WORDSTAT_PER_BRIEF_VERSION
WORDSTAT_NUM_PHRASES = 50
DEMAND_SHOWN = 20
DEMAND_MAX_CHARS = 60
# Why a Wordstat request did not leave (`WordstatNotSent.code`), beside the
# client's own codes: the owner's day spent, the owner's effective mode `off`.
WORDSTAT_DAY_LIMIT = "day_limit"
WORDSTAT_OFF = "discovery_off"
# A refusal that is the seed's alone: the next seed may still go. Every other
# refusal -- the version spent, the day, the hour, the breaker, the key, the
# registers, the topic, the mode -- would refuse the next seed the same way.
_WORDSTAT_SEED_ONLY = frozenset({CODE_QUERY_BLOCKED, CODE_NOT_SENT})
_WORDSTAT_NOTES = {
    CODE_QUERY_BLOCKED: "wordstat_seed_blocked",
    CODE_NOT_SENT: "wordstat_not_sent",
    CODE_WORDSTAT_PER_BRIEF: "wordstat_skipped:version_spent",
}

PATH_MODEL = "model"
PATH_TEMPLATE = "template"
ORIGIN_MODEL = "model"
ORIGIN_TEMPLATE = "template"

# Why a plan took the template path (`QueryPlan.reason`): codes for the trace.
REASON_MODEL_OFF = "model_off"
REASON_NOT_CONFIGURED = "not_configured"
REASON_BUDGET = "budget"
REASON_TRANSPORT = "transport"
REASON_PROVIDER_REFUSED = "provider_refused"
REASON_INVALID_ANSWER = "invalid_answer"
# A failure the same brief would repeat is remembered this long; the others --
# a transport, a key, a budget -- are tried again at the next call.
FAILURE_RETRY_SECONDS = 24 * 3600.0
_REMEMBERED_FAILURES = (REASON_INVALID_ANSWER, REASON_PROVIDER_REFUSED)

# Why nothing was planned (`PlanRefused.code`).
REFUSED_NOT_ALLOWED = "topic_not_allowed"
REFUSED_STALE_VERSION = "stale_brief_version"
REFUSED_HELD_FOR_REVIEW = "held_for_review"
# `07` §1.2: this many queries of a plan in a row stopped by the gates send its topic to the administrator.
REVIEW_AFTER_BLOCKED = 3

# The kinds of a query that are capped inside a model's answer (`06` L2.3).
_KIND_CAPS = {"headline": 4, "wordstat": 3}
# A source type whose site is about the topic as a whole: its `site:` query
# is the site alone, a pseudo-feed of its latest pages (`04` §1.4).
_DEDICATED_SOURCES = frozenset({"primary_official", "primary_company", "specialist_media", "research"})
_SITE_WORDS = 4


class PlanRefused(ValueError):
    """Nothing may be planned for this topic now (gate Q1, I-D4); nothing was asked of anybody."""

    def __init__(self, code: str) -> None:
        super().__init__(f"query plan refused: {code}")
        self.code = code


class PlanAnswerError(ValueError):
    """The plan a model returned does not follow `query_plan.v1`; fit to show the model once."""


class WordstatNotSent(RuntimeError):
    """A Wordstat request certainly never reached the provider: refused before the network, or never connected.

    `code` says why: a code of the search client (`query_blocked`,
    `wordstat_per_brief`, `not_sent`, `breaker_open`...), `day_limit` or
    `discovery_off`. It spent nothing that stays spent: no unit of the owner's
    day, no place among the three of a version (I-D6).
    """

    def __init__(self, code: str) -> None:
        super().__init__(f"wordstat not sent: {code}")
        self.code = code


class Wordstat(Protocol):
    """Wordstat `GetTop` for one phrase of a version's plan: the popular queries that contain it, the most frequent first.

    `ClientWordstat` -- the search client (step 2.6), which keeps the whole of
    a request's account: it gates the phrase, reserves the owner's day, keeps
    the three of a version and the cloud's hour, writes the journal row and
    the ledger row, under the paid context the planner holds open. `scope`
    names the owner, the topic and the versions the request is counted and
    journaled under. `WordstatNotSent` when the request certainly never left;
    any other exception is a request that may have.
    """

    def __call__(self, phrase: str, *, num_phrases: int, scope: SearchScope) -> Sequence[str]: ...


class ClientWordstat:
    """`Wordstat` through the service's search client: the planner's answers from the client's.

    `SearchClient.wordstat_top` does the work and the accounting; this reads
    its outcome for the planner. A refusal before the network -- the client's
    `SearchRefused`, the owner's day (`SearchLimitReached`), the mode `off` --
    and a request whose connection never opened are `WordstatNotSent`; a
    failure after the request may have left is raised as it is. The client is
    the service's at the moment of the call (`AINewsService.search_client`),
    one per process, as its limiters are.
    """

    def __init__(self, service: AINewsService) -> None:
        self.service = service

    def __call__(self, phrase: str, *, num_phrases: int, scope: SearchScope) -> Sequence[str]:
        try:
            top = self.service.search_client.wordstat_top(phrase, scope, num_phrases=num_phrases)
        except SearchRefused as exc:
            raise WordstatNotSent(exc.code) from exc
        except limits.SearchLimitReached as exc:
            raise WordstatNotSent(WORDSTAT_DAY_LIMIT) from exc
        except modes.DiscoveryOff as exc:
            raise WordstatNotSent(WORDSTAT_OFF) from exc
        except BillingRefused as exc:
            # `require_billing` stopped it before it was built; the next seed would be stopped the same way.
            raise WordstatNotSent(CODE_BILLING_REFUSED) from exc
        except SearchFailed as exc:
            if exc.code == CODE_NOT_SENT:
                raise WordstatNotSent(CODE_NOT_SENT) from exc
            raise
        return [item.phrase for item in top.results]


# --- words ----------------------------------------------------------------------------------

_URL = re.compile(r"(?i)(?:\b[a-z][a-z0-9+.-]*://|\bwww\.)\S*")
# The operators of a search engine, with their argument: a place to look in, a
# date, a language, a type -- none of it is a model's or a field's to write.
_OPERATOR = re.compile(
    r"(?i)(?<![\w-])(?:site|host|rhost|url|inurl|domain|date|lang|mime|title|intitle|cat|filetype)"
    r"\s*:\s*(?:\"[^\"]*\"|\S*)"
)
# A minus word goes with its word: a word a model meant to exclude must not
# turn into one the query asks for.
_MINUS_WORD = re.compile(r"(?<!\S)[-\N{MINUS SIGN}]+\S*")
# The signs of the query language a model was told not to write (for the note).
_SYNTAX = re.compile(r"[\"|()!+*~]|(?<!\S)[-\N{MINUS SIGN}]\S")
_WORD = re.compile(r"\w+(?:['\N{RIGHT SINGLE QUOTATION MARK}.-]\w+)*")
_BOOLEAN = frozenset({"OR", "AND", "NOT"})
_CYRILLIC = re.compile("[\N{CYRILLIC SMALL LETTER A}-\N{CYRILLIC SMALL LETTER YA}\N{CYRILLIC SMALL LETTER IO}]", re.IGNORECASE)
_LATIN_WORD = re.compile(r"[A-Za-z]{2,}")
_WORD_CHAR = re.compile(r"\w")


def words_only(text: Any) -> str:
    """A text as a query may carry it: its words, one space apart, and no operator of any search engine.

    Hidden characters and the marks of a fence go first (`clean`), then
    addresses, operators with their argument, minus words; of the rest only
    the words stay -- quotes, `|`, `+`, `!`, brackets and `*` do not.
    """

    plain = clean(str(text or ""))
    plain = _URL.sub(" ", plain)
    plain = _OPERATOR.sub(" ", plain)
    plain = _MINUS_WORD.sub(" ", plain)
    return " ".join(word for word in _WORD.findall(plain) if word not in _BOOLEAN)


def _word_count(query: str) -> int:
    return sum(1 for token in query.split() if _WORD_CHAR.search(token))


# How the coverage of a facet is read: words compared by their beginning, the
# little words of both languages left out.
_KEY_STOP = frozenset(
    "и в во на по о об от для с со к у из за под над при без про не а но или же ли как что "
    "the of and or in on for to a an with by at from about as".split()
)
_TOKEN = re.compile(r"\w+")


def word_keys(text: Any) -> tuple[str, ...]:
    """The words of a text as the coverage compares them: case, «ё» and the little words gone."""

    folded = unicodedata.normalize("NFKC", str(text or "")).casefold()
    folded = folded.replace("\N{CYRILLIC SMALL LETTER IO}", "\N{CYRILLIC SMALL LETTER IE}")
    return tuple(word for word in _TOKEN.findall(folded) if word not in _KEY_STOP and (len(word) >= 2 or word.isdigit()))


def _same_word(left: str, right: str) -> bool:
    """One word in two forms: all but the ending of the shorter, five letters at most («жильё», «жилья»).

    A word of three letters or fewer is compared whole («ЖК», «ИИ»). A sanity
    check of a claim, not a stemmer: «банк» and «бант» meet, and may.
    """

    shortest = min(len(left), len(right))
    if shortest <= 3:
        return left == right
    size = min(shortest - 1, 5)
    return left[:size] == right[:size]


def _hits(form: Sequence[str], words: Sequence[str]) -> int:
    return sum(1 for word in form if any(_same_word(word, other) for other in words))


@dataclass(frozen=True, slots=True)
class Facet:
    """A facet the plan must cover: an aspect of `include` (`inc:N`) or an entity the person named (`ent:N`)."""

    id: str
    forms: tuple[tuple[str, ...], ...]

    @property
    def entity(self) -> bool:
        return self.id.startswith("ent:")

    def covered_by(self, words: Sequence[str], *, claimed: bool) -> bool:
        """Whether a query of these words covers the facet.

        An entity: every word of its name or of one alias. An aspect: half its
        words in Russian or in English, or one of them when the model claimed
        it in `covers` -- a claim the words must bear out, not replace.
        """

        for form in self.forms:
            if not form:
                continue
            hits = _hits(form, words)
            if self.entity:
                if hits == len(form):
                    return True
            elif (claimed and hits >= 1) or hits * 2 >= len(form):
                return True
        return False


# --- the brief as the planner reads it -----------------------------------------------------


@dataclass(frozen=True, slots=True)
class TopicView:
    """The version of a brief in force, read for a plan: its fields, the niche's where the topic leaves them to it."""

    account_id: str
    topic_slug: str
    brief_version: int
    policy_version: int
    # The niche's version the topic inherits from, `None` without one.
    niche_version: int | None
    label_ru: str
    label_en: str
    scope_ru: str
    scope_en: str
    # (Russian, English) of each aspect of `include`.
    include: tuple[tuple[str, str], ...]
    # name, aliases_ru, aliases_en, kind, user -- the person named it.
    entities: tuple[Mapping[str, Any], ...]
    # The texts of the topic's and the niche's exclusions: what no query targets.
    exclude: tuple[str, ...]
    languages: tuple[str, ...]
    # (Russian, English, level) of each place.
    places: tuple[tuple[str, str, str], ...]
    keywords: tuple[str, ...]
    breadth: str
    # (domain, source type or None) a `site:` query may name.
    sites: tuple[tuple[str, str | None], ...]
    conditions: tuple[str, ...]
    facets: tuple[Facet, ...]

    @property
    def strict_q3(self) -> bool:
        return "strict_q3" in self.conditions

    @property
    def primary_language(self) -> str:
        return "ru" if "ru" in self.languages else self.languages[0]

    @property
    def place(self) -> tuple[str, str] | None:
        """The first place of the geography that is not the world: the place of the template queries."""

        for ru, en, level in self.places:
            if level != "world" and (ru or en):
                return ru, en
        return None

    @property
    def site_max(self) -> int:
        return SITE_MAX_NARROW if self.breadth == "narrow" else SITE_MAX

    @property
    def site_domains(self) -> frozenset[str]:
        return frozenset(domain for domain, _ in self.sites)

    @property
    def facet_ids(self) -> frozenset[str]:
        """Every id the model may name in `covers`: each aspect and each entity, the person's or not."""

        return frozenset(
            [f"inc:{number}" for number in range(1, len(self.include) + 1)]
            + [f"ent:{number}" for number in range(1, len(self.entities) + 1)]
        )

    def coverage(self, text: str, claimed: Sequence[str] = ()) -> tuple[str, ...]:
        """The facets a query of this text covers -- a claimed one on weaker evidence than an unclaimed one."""

        words = word_keys(text)
        return tuple(facet.id for facet in self.facets if facet.covered_by(words, claimed=facet.id in claimed))

    def excludes(self, text: str) -> bool:
        """Whether a query names an exclusion whole: every word of one of them is in it («реклама ЖК»)."""

        words = word_keys(text)
        for phrase in self.exclude:
            form = word_keys(phrase)
            if form and _hits(form, words) == len(form):
                return True
        return False


def _languages(brief: Mapping[str, Any], niche: Mapping[str, Any]) -> tuple[str, ...]:
    """The topic's languages, else the niche's (a topic leaves them null to inherit), else by the input's language."""

    for source in (brief, niche):
        entry = source.get("languages")
        if isinstance(entry, Mapping):
            allowed = tuple(language for language in LANGUAGES if language in (entry.get("allowed") or []))
            if allowed:
                return allowed
    return {"en": ("en",), "mixed": ("ru", "en")}.get(str(brief.get("input_language") or ""), ("ru",))


def _texts(entries: Any, *keys: str) -> list[str]:
    return [str(entry.get(key) or "") for entry in entries or [] if isinstance(entry, Mapping) for key in keys]


def _sites(brief: Mapping[str, Any], site_domains: Sequence[str] | None, *, official_only: bool) -> tuple[tuple[str, str | None], ...]:
    """The domains a `site:` query may name (`06` L2.2): the caller's catalogue, else the person's own examples.

    A model's suggestion of a source is never one: it is checked by the
    catalogue first (step 2.8). Under `official_sources_only` the examples are
    the person's official sources alone; a catalogue the caller hands over has
    applied the condition at level S itself.
    """

    found: dict[str, str | None] = {}
    if site_domains is None:
        for example in brief.get("source_examples") or []:
            if not isinstance(example, Mapping) or example.get("origin") != "user":
                continue
            if official_only and example.get("source_type") != "primary_official":
                continue
            domain = normalize_domain(example.get("domain"))
            if domain:
                found.setdefault(domain, example.get("source_type"))
    else:
        for value in site_domains:
            domain = normalize_domain(value)
            if domain:
                found.setdefault(domain, None)
    return tuple(found.items())


def topic_view(
    basis: BriefVersion,
    niche: BriefVersion | None = None,
    *,
    site_domains: Sequence[str] | None = None,
    policy_version: int = CATALOGUE.version,
) -> TopicView:
    """The brief of `basis` as a plan reads it, the niche's languages, geography and exclusions where they apply."""

    brief = basis.brief
    niche_brief = niche.brief if niche is not None else {}
    languages = ("ru",) if "ru_only" in basis.conditions else _languages(brief, niche_brief)
    geography = brief.get("geography")
    if geography is None:
        geography = niche_brief.get("geography")
    places = tuple(
        (str(place.get("name_ru") or ""), str(place.get("name_en") or ""), str(place.get("level") or ""))
        for place in geography or []
        if isinstance(place, Mapping)
    )
    include = tuple(
        (str(entry.get("text_ru") or ""), str(entry.get("text_en") or ""))
        for entry in brief.get("include") or []
        if isinstance(entry, Mapping)
    )
    entities = tuple(
        {
            "name": str(entry.get("name") or ""),
            "aliases_ru": tuple(str(alias) for alias in entry.get("aliases_ru") or []),
            "aliases_en": tuple(str(alias) for alias in entry.get("aliases_en") or []),
            "kind": str(entry.get("kind") or "other"),
            "user": entry.get("origin") == "user",
        }
        for entry in brief.get("entities") or []
        if isinstance(entry, Mapping)
    )
    exclude = tuple(
        text
        for text in dict.fromkeys(
            _texts(brief.get("exclude"), "text_ru", "text_en") + _texts(niche_brief.get("exclude"), "text_ru", "text_en")
        )
        if text.strip()
    )
    facets = [
        Facet(f"inc:{number}", tuple(word_keys(text) for text in (ru, en) if text))
        for number, (ru, en) in enumerate(include, start=1)
    ]
    facets += [
        Facet(
            f"ent:{number}",
            tuple(word_keys(text) for text in (entity["name"], *entity["aliases_ru"], *entity["aliases_en"]) if text),
        )
        for number, entity in enumerate(entities, start=1)
        if entity["user"]
    ]
    return TopicView(
        account_id=basis.account_id,
        topic_slug=basis.topic_slug,
        brief_version=basis.version,
        policy_version=policy_version,
        niche_version=niche.version if niche is not None else None,
        label_ru=str(brief.get("label_ru") or ""),
        label_en=str(brief.get("label_en") or ""),
        scope_ru=str(brief.get("scope_ru") or ""),
        scope_en=str(brief.get("scope_en") or ""),
        include=include,
        entities=entities,
        exclude=exclude,
        languages=languages,
        places=places,
        keywords=tuple(str(word) for word in brief.get("keywords") or []),
        breadth=str(brief.get("expected_breadth") or "medium"),
        sites=_sites(brief, site_domains, official_only="official_sources_only" in basis.conditions),
        conditions=tuple(basis.conditions),
        facets=tuple(facets),
    )


def model_brief(view: TopicView) -> dict[str, Any]:
    """What the model reads, fenced: the fields that make queries, the ids of the facets, the sites it may name.

    Never the person's raw description, the quotes, the notes or the edition:
    the brief is what goes out (`06` L2.3), and the rest is nobody's business.
    """

    return {
        "label_ru": view.label_ru,
        "label_en": view.label_en,
        "scope_ru": view.scope_ru,
        "scope_en": view.scope_en,
        "include": [{"id": f"inc:{number}", "ru": ru, "en": en} for number, (ru, en) in enumerate(view.include, start=1)],
        "entities": [
            {
                "id": f"ent:{number}",
                "name": entity["name"],
                "aliases_ru": list(entity["aliases_ru"]),
                "aliases_en": list(entity["aliases_en"]),
                "kind": entity["kind"],
                "user": entity["user"],
            }
            for number, entity in enumerate(view.entities, start=1)
        ],
        "exclude": list(view.exclude),
        "languages": list(view.languages),
        "geography": [{"ru": ru, "en": en, "level": level} for ru, en, level in view.places],
        "keywords": list(view.keywords),
        "breadth": view.breadth,
        "sites": sorted(view.site_domains),
    }


# --- candidates, the model's and the templates' ---------------------------------------------


@dataclass(frozen=True, slots=True)
class Candidate:
    """A query before the code's operators and the gates: its words, language, kind, origin, the facets it covers."""

    text: str
    lang: str
    kind: str
    origin: str
    covers: tuple[str, ...] = ()
    site: str | None = None
    region_hint: str | None = None
    # The keywords of the template path, joined by `|` -- the code's operator.
    alternatives: bool = False

    def key(self) -> tuple[str, str, str]:
        """Two queries that search the same: the same site, language and words, in any order and form."""

        return self.site or "", self.lang, " ".join(sorted({word[:5] for word in word_keys(self.text)}))


@dataclass(frozen=True, slots=True)
class ModelAnswer:
    """`query_plan.v1` as the code accepted it."""

    queries: tuple[Candidate, ...]
    negative_terms: Mapping[str, tuple[str, ...]]
    hyde_texts: tuple[tuple[str, str], ...]
    notes: tuple[str, ...] = ()


def _cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    head = text[:limit]
    return head.rsplit(" ", 1)[0] if " " in head else head


def _string(item: Mapping[str, Any], key: str, where: str, *, nullable: bool) -> str | None:
    value = item.get(key)
    if value is None and nullable:
        return None
    if not isinstance(value, str):
        raise PlanAnswerError(f"{where}.{key} is a string" + (" or null" if nullable else ""))
    return value


def check_answer(data: Any, view: TopicView, *, demand: bool = False) -> ModelAnswer:
    """`query_plan.v1` as the code accepts it, or `PlanAnswerError` to show the model once.

    The shape is the model's to get right: an answer that is not an object with
    the three keys, a query without its text, language or kind, a value of the
    wrong type -- each is an error. What the code puts right is noted instead:
    operators are reduced to words; a query past 120 characters, in a language
    the brief does not have, on a site the brief does not name, naming an
    exclusion whole or repeating another is dropped; an English query in
    Cyrillic is Russian; past four headlines and three Wordstat phrases the
    rest are dropped; a `covers` the words do not bear out does not count.
    Fewer than five usable queries is an error.
    """

    if not isinstance(data, Mapping) or not data:
        raise PlanAnswerError("the answer is not one JSON object")
    missing = [key for key in ANSWER_KEYS if key not in data]
    if missing:
        raise PlanAnswerError(f"keys missing: {', '.join(missing)}")
    items = data["queries"]
    if not isinstance(items, list):
        raise PlanAnswerError("queries is a list")
    notes: list[str] = []
    if len(items) > MAX_QUERIES:
        notes.append("cut:queries")
        items = items[:MAX_QUERIES]
    known = view.facet_ids
    places = {name.casefold() for ru, en, _level in view.places for name in (ru, en) if name}
    accepted: list[Candidate] = []
    seen: set[tuple[str, str, str]] = set()
    counted = dict.fromkeys(_KIND_CAPS, 0)
    for index, item in enumerate(items):
        where = f"queries[{index}]"
        number = f"q{index + 1:02d}"
        if not isinstance(item, Mapping):
            raise PlanAnswerError(f"{where} is an object")
        absent = [key for key in ("text", "lang", "kind") if key not in item]
        if absent:
            raise PlanAnswerError(f"{where}: keys missing: {', '.join(absent)}")
        text = _string(item, "text", where, nullable=False) or ""
        lang, kind = item["lang"], item["kind"]
        if not isinstance(lang, str) or lang not in LANGUAGES:
            raise PlanAnswerError(f"{where}.lang is one of {', '.join(LANGUAGES)}, got {str(lang)[:20]!r}")
        if not isinstance(kind, str) or kind not in QUERY_KINDS:
            raise PlanAnswerError(f"{where}.kind is one of {', '.join(QUERY_KINDS)}, got {str(kind)[:20]!r}")
        covers = item.get("covers")
        if covers is not None and not isinstance(covers, list):
            raise PlanAnswerError(f"{where}.covers is a list")
        site = _string(item, "site", where, nullable=True)
        region = _string(item, "region_hint", where, nullable=True)
        words = words_only(text)
        if _SYNTAX.search(text) or _OPERATOR.search(text) or _URL.search(text):
            notes.append(f"operators_removed:{number}")
        if not words:
            notes.append(f"empty:{number}")
            continue
        if len(words) > TEXT_MAX_CHARS:
            notes.append(f"too_long:{number}")
            continue
        if lang == "en" and _CYRILLIC.search(words):
            lang = "ru"
            notes.append(f"lang_fixed:{number}")
        if lang not in view.languages:
            notes.append(f"language:{number}")
            continue
        domain = normalize_domain(site) if site else None
        if site and (domain is None or domain not in view.site_domains):
            notes.append(f"site_not_allowed:{number}")
            continue
        if kind == "source" and domain is None:
            notes.append(f"source_without_site:{number}")
            continue
        if kind == "wordstat" and not demand:
            kind = "synonym"
            notes.append(f"wordstat_without_demand:{number}")
        if view.excludes(words):
            notes.append(f"excluded:{number}")
            continue
        claimed = tuple(dict.fromkeys(value for value in covers or [] if isinstance(value, str)))
        if any(value not in known for value in claimed):
            notes.append(f"covers_unknown:{number}")
        covered = view.coverage(words, claimed)
        if any(value in known and value not in covered for value in claimed):
            notes.append(f"covers_unverified:{number}")
        candidate = Candidate(
            text=words,
            lang=lang,
            kind=kind,
            origin=ORIGIN_MODEL,
            covers=covered,
            site=domain,
            region_hint=region if region and region.casefold() in places else None,
        )
        if candidate.key() in seen:
            notes.append(f"duplicate:{number}")
            continue
        if kind in counted:
            if counted[kind] >= _KIND_CAPS[kind]:
                notes.append(f"cut:{kind}:{number}")
                continue
            counted[kind] += 1
        seen.add(candidate.key())
        accepted.append(candidate)
    usable = sum(1 for candidate in accepted if candidate.site is None)
    if usable < MIN_QUERIES:
        raise PlanAnswerError(
            f"only {usable} queries are usable and at least {MIN_QUERIES} are needed"
            f" ({', '.join(note.partition(':')[0] for note in notes[-6:]) or 'too few queries'})"
        )
    return ModelAnswer(
        queries=tuple(accepted),
        negative_terms=_negative_terms(data["negative_terms"], view, notes),
        hyde_texts=_hyde_texts(data["hyde_texts"], view),
        notes=tuple(notes),
    )


def _negative_terms(value: Any, view: TopicView, notes: list[str]) -> dict[str, tuple[str, ...]]:
    """Noise words for the filter after the search, never minus words of a query, none of the topic's own."""

    if not isinstance(value, Mapping):
        raise PlanAnswerError("negative_terms is an object with ru and en")
    included = [word for ru, en in view.include for word in (*word_keys(ru), *word_keys(en))]
    terms: dict[str, tuple[str, ...]] = {}
    for language in LANGUAGES:
        entries = value.get(language) or []
        if not isinstance(entries, list):
            raise PlanAnswerError(f"negative_terms.{language} is a list")
        found: list[str] = []
        for entry in entries[:NEGATIVE_TERMS]:
            if not isinstance(entry, str):
                raise PlanAnswerError(f"negative_terms.{language} is a list of strings")
            # A noise word written as a minus word is still the noise word: here
            # it is a word for the filter, and the minus is no operator of ours.
            words = words_only(entry.strip().lstrip("-\N{MINUS SIGN}"))
            if not words or len(words) > NEGATIVE_TERM_MAX_CHARS:
                continue
            if any(_same_word(word, other) for word in word_keys(words) for other in included):
                notes.append(f"negative_term_of_the_topic:{language}")
                continue
            if words.casefold() not in {term.casefold() for term in found}:
                found.append(words)
        if language in view.languages:
            terms[language] = tuple(found)
    return terms


def _hyde_texts(value: Any, view: TopicView) -> tuple[tuple[str, str], ...]:
    """The conditional headlines: in the brief's languages, at most three of 300 characters, cut at a word."""

    if not isinstance(value, list):
        raise PlanAnswerError("hyde_texts is a list")
    found: list[tuple[str, str]] = []
    for index, entry in enumerate(value[:HYDE_TEXTS]):
        if not isinstance(entry, Mapping) or entry.get("lang") not in LANGUAGES or not isinstance(entry.get("text"), str):
            raise PlanAnswerError(f"hyde_texts[{index}] is an object with lang ru or en and a text")
        if entry["lang"] not in view.languages:
            continue
        text = _cut(" ".join(clean(entry["text"]).split()), HYDE_MAX_CHARS)
        if text:
            found.append((str(entry["lang"]), text))
    return tuple(found)


def _language_of(text: str, view: TopicView) -> str:
    """Russian for a text in Cyrillic or a topic without English; English otherwise."""

    if _CYRILLIC.search(text) or "en" not in view.languages:
        return "ru"
    return "en"


def _with_place(text: str, view: TopicView, lang: str) -> str:
    place = view.place
    if place is None or not text:
        return text
    name = words_only(place[0] if lang == "ru" else place[1])
    if not name or _hits(word_keys(name), word_keys(text)) == len(word_keys(name)):
        return text
    return f"{text} {name}"


def _about(place: str, view: TopicView, lang: str) -> str:
    """A place of the brief with what the topic is about: its first aspect, else its label."""

    first = next((text for ru, en in view.include if (text := ru if lang == "ru" else en)), "")
    base = words_only(first or (view.label_ru if lang == "ru" else view.label_en))
    if not base or not place:
        return place
    if _hits(word_keys(place), word_keys(base)) == len(word_keys(place)):
        return base
    return f"{base} {place}"


def _main_entities(view: TopicView) -> list[Mapping[str, Any]]:
    """The five main entities of `06` L2.4 -- the person's first -- and every other entity the person named."""

    ordered = sorted(view.entities, key=lambda entity: not entity["user"])
    return ordered[:5] + [entity for entity in ordered[5:] if entity["user"]]


def _keyword_chunks(view: TopicView) -> list[tuple[str, str]]:
    """The brief's keywords glued with `|`, at most five and 120 characters a query, by language: v1's `OR`."""

    groups: dict[str, list[str]] = {}
    for keyword in view.keywords:
        words = words_only(keyword)
        if words:
            groups.setdefault(_language_of(words, view), []).append(words)
    chunks: list[tuple[str, str]] = []
    for lang, words in groups.items():
        chunk: list[str] = []
        for word in words:
            if chunk and (len(chunk) == 5 or len(" | ".join([*chunk, word])) > TEXT_MAX_CHARS):
                chunks.append((" | ".join(chunk), lang))
                chunk = []
            if len(word) <= TEXT_MAX_CHARS:
                chunk.append(word)
        if chunk:
            chunks.append((" | ".join(chunk), lang))
    return chunks


def template_candidates(view: TopicView) -> list[Candidate]:
    """The queries of the template path (`06` L2.4), in the order the plan takes them. Deterministic, free."""

    found: list[Candidate] = []

    def add(text: str, lang: str, kind: str, *, alternatives: bool = False) -> None:
        words = text if alternatives else words_only(text)
        if words and lang in view.languages:
            found.append(Candidate(words, lang, kind, ORIGIN_TEMPLATE, view.coverage(words), alternatives=alternatives))

    add(view.label_ru, "ru", "core")
    add(view.label_en, "en", "core")
    for ru, _en in view.include:
        add(_with_place(words_only(ru), view, "ru"), "ru", "aspect")
    entities = _main_entities(view)
    for entity in entities:
        name = words_only(entity["name"])
        lang = _language_of(name, view)
        # A place alone is everything that happens there: it goes with what the topic is about.
        add(_about(name, view, lang) if entity["kind"] == "place" else _with_place(name, view, lang), lang, "entity")
    for _ru, en in view.include:
        add(_with_place(words_only(en), view, "en"), "en", "aspect")
    for text, lang in _keyword_chunks(view):
        add(text, lang, "core", alternatives=True)
    for keyword in view.keywords:
        words = words_only(keyword)
        lang = _language_of(words, view)
        add(_with_place(words, view, lang), lang, "synonym")
    # The same without the place: a place in every query narrows a topic that
    # is not only about it.
    for ru, en in view.include:
        add(ru, "ru", "aspect")
        add(en, "en", "aspect")
    for entity in entities:
        if entity["kind"] != "place":
            name = words_only(entity["name"])
            add(name, _language_of(name, view), "entity")
    return found


def site_candidates(view: TopicView, model: Sequence[Candidate]) -> list[Candidate]:
    """The `site:` queries: the model's for a site of the brief first, then one per remaining site."""

    found: list[Candidate] = []
    taken: set[str] = set()
    for candidate in model:
        if candidate.site and candidate.site in view.site_domains and candidate.site not in taken:
            found.append(candidate)
            taken.add(candidate.site)
    lang = view.primary_language
    label = words_only(view.label_ru if lang == "ru" else view.label_en)
    topic_words = " ".join(label.split()[:_SITE_WORDS])
    for domain, source_type in view.sites:
        if domain in taken:
            continue
        words = "" if source_type in _DEDICATED_SOURCES else topic_words
        found.append(Candidate(words, lang, "source", ORIGIN_TEMPLATE, view.coverage(words), site=domain))
        taken.add(domain)
    return found


def compose(candidate: Candidate, *, period: str, catalogue: Catalogue = CATALOGUE) -> tuple[str, dict[str, str]] | None:
    """The query as it is sent -- the code's operators added -- and its parameters; `None` past the limits."""

    text = candidate.text
    if candidate.site:
        query = f"site:{candidate.site} {text}".strip()
        group, typo = GROUP_MODE_FLAT, FIX_TYPO_MODE_OFF
    else:
        query = text
        group = GROUP_MODE_DEEP
        typo = FIX_TYPO_MODE_OFF if candidate.lang == "ru" and _LATIN_WORD.search(text) else FIX_TYPO_MODE_ON
    if len(text) > TEXT_MAX_CHARS or len(query) > QUERY_MAX_CHARS or _word_count(query) > QUERY_MAX_WORDS:
        return None
    # The Russian type and the family filter are the policy catalogue's
    # (`SearchRules`), named by the proto as the client's constants are.
    params = {
        "searchType": catalogue.search.ru_search_type if candidate.lang == "ru" else SEARCH_TYPE_COM,
        "familyMode": catalogue.search.family_mode,
        "fixTypoMode": typo,
        "period": period,
        "groupMode": group,
    }
    return query, params


def wordstat_seeds(view: TopicView) -> tuple[str, ...]:
    """What Wordstat is asked about (`06` L2.1): the Russian label and two entities, the person's first."""

    seeds: list[str] = []
    label = words_only(view.label_ru)
    if label:
        seeds.append(label)
    for entity in sorted(view.entities, key=lambda entity: not entity["user"]):
        if len(seeds) >= WORDSTAT_PER_VERSION:
            break
        form = next(
            (words_only(text) for text in (entity["name"], *entity["aliases_ru"]) if _CYRILLIC.search(words_only(text))),
            "",
        )
        if form and form.casefold() not in {seed.casefold() for seed in seeds}:
            seeds.append(form)
    return tuple(seeds[:WORDSTAT_PER_VERSION])


def demand_phrases(answers: Sequence[Sequence[str]]) -> tuple[str, ...]:
    """The phrases the model is shown: words only, by turns from each seed's answer, at most twenty."""

    found: list[str] = []
    seen: set[str] = set()
    for position in range(max((len(answer) for answer in answers), default=0)):
        for answer in answers:
            if position >= len(answer) or len(found) >= DEMAND_SHOWN:
                continue
            phrase = answer[position]
            words = words_only(phrase) if isinstance(phrase, str) else ""
            if not words or len(words) > DEMAND_MAX_CHARS or words.casefold() in seen:
                continue
            seen.add(words.casefold())
            found.append(words)
    return tuple(found)


# --- the plan -------------------------------------------------------------------------------


# `SearchQuery.facet` holds 64 characters: as many whole ids of facets as fit.
_FACET_MAX_CHARS = 64


def _facet(covers: Sequence[str]) -> str:
    taken: list[str] = []
    for facet in covers:
        if len(",".join([*taken, facet])) > _FACET_MAX_CHARS:
            break
        taken.append(facet)
    return ",".join(taken)


@dataclass(frozen=True, slots=True)
class PlannedQuery:
    """One query of a plan, as the search client sends it, and why it passed."""

    id: str
    # Its words, at most 120 characters.
    text: str
    # As sent: the code's operators added, at most 400 characters.
    query_text: str
    lang: str
    kind: str
    origin: str
    covers: tuple[str, ...]
    site: str | None
    region_hint: str | None
    # `searchType`, `familyMode`, `fixTypoMode`, `period`, `groupMode`.
    params: Mapping[str, str]
    # The gates' answer when the plan was made: the plan's trace. The client
    # gates the query again when it is handed over and journals its own answer.
    gates: Mapping[str, object]

    def search_query(self) -> SearchQuery:
        """The query as the search client sends it (step DS-2.6): the words with the code's operators, the plan's parameters.

        Nothing is put in by default: a window or a family filter the plan did
        not set stays unset, and the client's gates Q3(e) and Q4 stop the
        query rather than a default sending it. `plan` -- the origin and the
        kind -- goes to the query's one row of the journal beside the gates'
        answer; `facet` names the facets it covers.
        """

        params = self.params
        return SearchQuery(
            self.query_text,
            search_type=str(params.get("searchType") or ""),
            period=params.get("period"),
            family_mode=params.get("familyMode"),
            group_mode=params.get("groupMode", GROUP_MODE_DEEP),
            fix_typo_mode=params.get("fixTypoMode"),
            facet=_facet(self.covers),
            plan={"origin": self.origin, "kind": self.kind},
        )


@dataclass(frozen=True, slots=True)
class QueryPlan:
    """The plan of one version of a brief, for one purpose."""

    account_id: str
    topic_slug: str
    brief_version: int
    policy_version: int
    purpose: str
    # The run that asked for the plan, if one did: a run's plan is sent under it.
    run_id: str | None
    period: str
    path: str
    # Why the template path, or `None` for the model's.
    reason: str | None
    queries: tuple[PlannedQuery, ...]
    site_queries: tuple[PlannedQuery, ...]
    negative_terms: Mapping[str, tuple[str, ...]]
    hyde_texts: tuple[tuple[str, str], ...]
    # The Wordstat phrases the model was shown: data, never a query of their own.
    demand: tuple[str, ...]
    # The facets no query covers.
    uncovered: tuple[str, ...]
    # The gates' reasons of each query they stopped, as codes.
    blocked: tuple[str, ...]
    wordstat_calls: int
    notes: tuple[str, ...]
    prompt: str | None
    # The longest run of queries the gates stopped one after another (`07` §1.2).
    blocked_in_a_row: int = 0

    def search_scope(self) -> SearchScope:
        """Whose search the plan is, for the search client: the owner, the topic at the plan's versions, the purpose, the run.

        A run's plan names its run, or the client refuses it: its requests
        are billed to the payer the run was claimed with (I-D8).
        """

        return SearchScope(
            account_id=self.account_id,
            topic_slug=self.topic_slug,
            brief_version=self.brief_version,
            policy_version=self.policy_version,
            purpose=self.purpose,
            run_id=self.run_id,
        )

    def search_queries(self, *, site: bool = False) -> list[SearchQuery]:
        """The plan's queries as the client sends them (`submit_deferred`); `site=True` -- its `site:` queries.

        A run sends its `site:` queries out of the draft's window (C4, plan
        step 2.9), so the two are asked for apart.
        """

        return [query.search_query() for query in (self.site_queries if site else self.queries)]

    def summary(self) -> dict[str, object]:
        """Codes and numbers for a run's trace: no query, no brief (I-D12)."""

        languages: dict[str, int] = {}
        for query in (*self.queries, *self.site_queries):
            languages[query.lang] = languages.get(query.lang, 0) + 1
        return {
            "path": self.path,
            "reason": self.reason,
            "brief_version": self.brief_version,
            "policy_version": self.policy_version,
            "queries": len(self.queries),
            "site_queries": len(self.site_queries),
            "languages": languages,
            "blocked": len(self.blocked),
            "blocked_in_a_row": self.blocked_in_a_row,
            "uncovered": len(self.uncovered),
            "wordstat_calls": self.wordstat_calls,
        }


@dataclass(frozen=True, slots=True)
class _Built:
    """What the model gave for a version of a brief, or why it gave nothing."""

    answer: ModelAnswer | None
    reason: str | None
    demand: tuple[str, ...] = ()
    wordstat_calls: int = 0
    notes: tuple[str, ...] = ()


_Q1_PASS = GateDecision(Q1, PASS)
_CacheKey = tuple[str, str, int, int, int | None]


@contextmanager
def _billed_as(run_id: str | None, plan_id: str) -> Iterator[None]:
    """The material a call of the plan is billed to: the run that asked (its ceiling), or the plan of the version."""

    if run_id:
        with usage_owner("discovery_run", run_id):
            yield
    else:
        with usage_owner("query_plan", plan_id):
            yield


class QueryPlanner:
    """Plans of search queries for one service: the model's or the templates', gated, with the brief covered."""

    def __init__(
        self,
        service: AINewsService,
        *,
        wordstat: Wordstat | None = None,
        transport: PostBytes | None = None,
        freshness: Callable[[], Sequence[str]] | None = None,
        catalogue: Catalogue = CATALOGUE,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.service = service
        # The service's is `ClientWordstat`; without one the plans go without demand.
        self.wordstat = wordstat
        # `None`: the client's own transport, `app.http_client.direct`.
        self._transport = transport
        self._freshness = freshness
        self.catalogue = catalogue
        self._monotonic = monotonic
        self._lock = threading.Lock()
        # (owner, topic, brief version, policy version, niche version) -> what
        # the model gave, and until when it holds.
        self._cache: dict[_CacheKey, tuple[_Built, float]] = {}

    def chat(self) -> DiscoveryChat:
        return DiscoveryChat(self.service.settings, post_bytes=self._transport, record_usage=self.service._store_usage)

    def stale_registers(self) -> tuple[str, ...]:
        """I-D11: the mandatory registers without a synchronisation for 72 hours; Wordstat waits for them."""

        if self._freshness is not None:
            return tuple(self._freshness())
        return self.service.register_freshness.stale()

    def _payer(self, account: str) -> str:
        mode = modes.mode_for(self.service, account)
        if mode == modes.MODE_OFF:
            raise modes.DiscoveryOff()
        return modes.payer_for(self.service, account, mode)

    # --- the plan -----------------------------------------------------------------------------

    def plan(
        self,
        owner: str | None,
        topic_slug: str,
        *,
        actor: str,
        purpose: str = PURPOSE_RUN,
        payer: str | None = None,
        budget: bool = True,
        run_id: str | None = None,
        brief_version: int | None = None,
        site_domains: Sequence[str] | None = None,
        size: int = DEFAULT_SIZE,
        period: str | None = None,
        use_model: bool = True,
    ) -> QueryPlan:
        """The plan of the topic's brief in force, every query gated; the template path when there is no model.

        `payer` and `budget=False` are a run's: the payer its claim fixed and
        the month it checked then (I-D3); without them the payer is the owner's
        effective mode's and the month is checked here. `run_id` bills the
        model's call to that run. `brief_version` -- the version the caller
        planned for; another one in force refuses. `site_domains` -- the
        catalogue's sites without a feed; `None` before there is a catalogue:
        the person's examples. `period` -- a window of the policy's, the
        purpose's by default. `use_model=False` -- the template path at once.
        """

        if purpose not in WINDOW_OF:
            raise ValueError(f"query plan purpose must be one of {', '.join(WINDOW_OF)}")
        if isinstance(size, bool) or not isinstance(size, int) or not MIN_SIZE <= size <= MAX_SIZE:
            raise ValueError(f"query plan size must be from {MIN_SIZE} to {MAX_SIZE} (R-D33)")
        window = period or WINDOW_OF[purpose]
        if window not in self.catalogue.search.windows:
            raise ValueError(f"query plan window must be one of {', '.join(self.catalogue.search.windows)}")
        account = owner or self.service.admin_account_id
        if not account:
            raise ValueError("owner not found")
        bill_to = payer or self._payer(account)
        basis = self.service.briefs.query_basis(account, topic_slug)
        if basis is None:
            raise PlanRefused(REFUSED_NOT_ALLOWED)
        if brief_version is not None and brief_version != basis.version:
            raise PlanRefused(REFUSED_STALE_VERSION)
        # A niche the gates of its own plan sent back to the administrator still
        # gives a topic its places, languages and exclusions (`last_allowed`):
        # the topic's search must not go national meanwhile.
        niche = None if topic_slug == NICHE_SLUG else self.service.briefs.last_allowed(account, NICHE_SLUG)
        view = topic_view(basis, niche, site_domains=site_domains, policy_version=self.catalogue.version)
        gates = QueryGates(load_index(self.service.db, self.catalogue), self.catalogue)
        built = self._model_answer(
            view, bill_to=bill_to, budget=budget, actor=actor, run_id=run_id, size=size, use_model=use_model
        )
        model = built.answer.queries if built.answer is not None else ()
        assembly = _Assembly(self, view, gates, purpose=purpose, run_id=run_id, period=window)
        # The model's queries in its order, then the templates in theirs: the
        # coverage takes from them first, the rest fills the plan to its size,
        # and the plan keeps this order whatever was taken first.
        ordered = [*(candidate for candidate in model if candidate.site is None), *template_candidates(view)]
        for facet in view.facets:
            if facet.id in assembly.covered:
                continue
            for order, candidate in enumerate(ordered):
                if facet.id in candidate.covers and assembly.offer(candidate, limit=MAX_SIZE, order=order):
                    break
        for order, candidate in enumerate(ordered):
            if assembly.count >= size:
                break
            assembly.offer(candidate, limit=size, order=order)
        for candidate in site_candidates(view, model):
            assembly.offer(candidate, limit=view.site_max, site=True)
        if assembly.longest_streak >= REVIEW_AFTER_BLOCKED and not self.service.briefs.reviewed(basis):
            # `07` §1.2: the stopped queries are journaled already; nothing of
            # the plan leaves, and the topic waits for the administrator.
            self.service.briefs.hold_for_review(account, topic_slug, basis.version, actor=actor, reasons=assembly.blocked)
            raise PlanRefused(REFUSED_HELD_FOR_REVIEW)
        queries = assembly.plain()
        notes = [*built.notes, *(built.answer.notes if built.answer is not None else ()), *assembly.notes]
        if len(queries) < MIN_SIZE:
            notes.append("thin_brief")
        uncovered = tuple(facet.id for facet in view.facets if facet.id not in assembly.covered)
        result = QueryPlan(
            account_id=view.account_id,
            topic_slug=view.topic_slug,
            brief_version=view.brief_version,
            policy_version=view.policy_version,
            purpose=purpose,
            run_id=run_id,
            period=window,
            path=PATH_MODEL if built.answer is not None else PATH_TEMPLATE,
            reason=built.reason if built.answer is None else None,
            queries=queries,
            site_queries=tuple(assembly.site_queries),
            negative_terms=dict(built.answer.negative_terms) if built.answer is not None else {},
            hyde_texts=built.answer.hyde_texts if built.answer is not None else (),
            demand=built.demand,
            uncovered=uncovered,
            blocked=tuple(assembly.blocked),
            wordstat_calls=built.wordstat_calls,
            notes=tuple(dict.fromkeys(notes)),
            prompt=f"{QUERY_PLAN.name} v{QUERY_PLAN.version}" if built.answer is not None else None,
            blocked_in_a_row=assembly.longest_streak,
        )
        # Codes and numbers only: the queries are the journal's, the brief nobody's.
        logger.info(
            "query plan: %s/%s v%s, %s path (%s), %s queries, %s site queries, %s blocked, %s uncovered",
            view.account_id, view.topic_slug, view.brief_version, result.path, result.reason or "-",
            len(result.queries), len(result.site_queries), len(result.blocked), len(uncovered),
        )
        return result

    # --- the model ----------------------------------------------------------------------------

    def _model_answer(
        self,
        view: TopicView,
        *,
        bill_to: str,
        budget: bool,
        actor: str,
        run_id: str | None,
        size: int,
        use_model: bool,
    ) -> _Built:
        if not use_model:
            return _Built(None, REASON_MODEL_OFF)
        key = (view.account_id, view.topic_slug, view.brief_version, view.policy_version, view.niche_version)
        cached = self._cached(key)
        if cached is not None:
            return cached
        if not self.service.settings.deepseek_api_key:
            # Not even Wordstat: its phrases are for a model that cannot be asked.
            return _Built(None, REASON_NOT_CONFIGURED)
        plan_id = f"{view.account_id}:{view.topic_slug}:{view.brief_version}"
        try:
            with discovery_billing(self.service, view.account_id, payer=bill_to, budget=budget):
                with usage_scope(actor=actor, trigger=KIND_PLAN):
                    demand, calls, notes = self._demand(view, run_id=run_id, plan_id=plan_id)
                    with _billed_as(run_id, plan_id):
                        answer, reason = self._ask(view, demand, size)
        except BudgetExhausted as exc:
            # The payer's month, or the platform's day -- reached, or not
            # measurable without a dollar rate (U-2): the plan costs nothing.
            logger.warning("query plan: %s/%s goes by the templates, the payer may not pay now (%s)",
                           view.account_id, view.topic_slug, type(exc).__name__)
            return _Built(None, REASON_BUDGET)
        built = _Built(answer, reason, demand, calls, notes)
        if answer is not None or reason in _REMEMBERED_FAILURES:
            self._store(key, built)
        return built

    def _ask(self, view: TopicView, demand: tuple[str, ...], size: int) -> tuple[ModelAnswer | None, str | None]:
        """L2: DeepSeek, one retry with the error, then the template path -- never a third call (`06` L2)."""

        chat = self.chat()
        mark = new_mark()
        system = QUERY_PLAN.system()
        brief = model_brief(view)
        note = ""
        for _attempt in range(PLAN_ATTEMPTS):
            user = QUERY_PLAN.build_user(brief=brief, mark=mark, size=size, demand=demand, retry_note=note)
            answer = chat.ask_deepseek(kind=KIND_PLAN, system=system, user=user, max_tokens=PLAN_MAX_TOKENS, owner=view.account_id)
            if answer.blocked:
                return None, REASON_PROVIDER_REFUSED
            if answer.error == ERROR_NOT_CONFIGURED:
                return None, REASON_NOT_CONFIGURED
            if answer.error and answer.error not in (ERROR_EMPTY, ERROR_NOT_JSON):
                return None, REASON_TRANSPORT
            try:
                if not answer.text:
                    raise PlanAnswerError("the answer is empty")
                return check_answer(parse_json_object(answer.text), view, demand=bool(demand)), None
            except PlanAnswerError as exc:
                note = str(exc)
        return None, REASON_INVALID_ANSWER

    def cached_hyde(self, owner: str, topic_slug: str, brief_version: int) -> tuple[tuple[str, str], ...]:
        """The conditional headlines of the model's plan of this version, `(lang, text)`, from memory: no call.

        The ranking of a run reads them as facets of the brief (`05` §3.1,
        step DS-3.3). `()` when the plan went by the templates or a restart
        forgot it: the facets of the brief itself stay.
        """

        with self._lock:
            for key, (built, _until) in self._cache.items():
                if key[:3] == (owner, topic_slug, brief_version) and built.answer is not None:
                    return built.answer.hyde_texts
        return ()

    def _cached(self, key: _CacheKey) -> _Built | None:
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            built, until = entry
            if self._monotonic() >= until:
                del self._cache[key]
                return None
        return replace(built, wordstat_calls=0, notes=("cached",))

    def _store(self, key: _CacheKey, built: _Built) -> None:
        until = math.inf if built.answer is not None else self._monotonic() + FAILURE_RETRY_SECONDS
        with self._lock:
            # A topic keeps the plan of one version: the version in force.
            for other in [other for other in self._cache if other[:2] == key[:2] and other != key]:
                del self._cache[other]
            self._cache[key] = (built, until)

    # --- Wordstat -----------------------------------------------------------------------------

    def _demand(self, view: TopicView, *, run_id: str | None, plan_id: str) -> tuple[tuple[str, ...], int, tuple[str, ...]]:
        """The phrases of demand for the prompt: Wordstat through the search client, inside the paid context.

        The client keeps the whole of a request's account -- the gates, the
        owner's day, the three of a version, the journal row, the ledger row
        (`SearchClient.wordstat_top`) --, so nothing here reserves or
        journals. A request is a step of the brief, not of the run that asked
        (plan §2.6): it is journaled under the purpose `plan`, with the run's
        id for the trace, and billed to the plan of the version.
        """

        if self.wordstat is None:
            return (), 0, ()
        if "ru" not in view.languages:
            return (), 0, ("wordstat_skipped:language",)
        if self.stale_registers():
            return (), 0, ("wordstat_skipped:registers_stale",)
        scope = SearchScope(
            account_id=view.account_id,
            topic_slug=view.topic_slug,
            brief_version=view.brief_version,
            policy_version=view.policy_version,
            purpose=PURPOSE_PLAN,
            run_id=run_id,
        )
        answers: list[Sequence[str]] = []
        calls = 0
        notes: list[str] = []
        with usage_owner("query_plan", plan_id):
            for seed in wordstat_seeds(view):
                try:
                    found = self.wordstat(seed, num_phrases=WORDSTAT_NUM_PHRASES, scope=scope)
                except WordstatNotSent as exc:
                    # It never left, and nothing of it stays spent. A gate or a
                    # connection refused this seed alone: the next one is asked.
                    # Any other refusal would refuse the next one the same way.
                    notes.append(_WORDSTAT_NOTES.get(exc.code, f"wordstat_skipped:{exc.code}"))
                    if exc.code in _WORDSTAT_SEED_ONLY:
                        continue
                    break
                except Exception as exc:  # noqa: BLE001 - a hint that failed is no plan that failed
                    # It may have reached the provider: the client keeps its unit and its place among the three.
                    logger.warning("query plan: a Wordstat request of %s/%s failed (%s)",
                                   view.account_id, view.topic_slug, type(exc).__name__)
                    calls += 1
                    notes.append("wordstat_failed")
                    continue
                calls += 1
                answers.append([phrase for phrase in found or () if isinstance(phrase, str)])
        return demand_phrases(answers), calls, tuple(notes)

    # --- the journal --------------------------------------------------------------------------

    def _journal(
        self,
        view: TopicView,
        *,
        purpose: str,
        run_id: str | None,
        channel: str,
        query_text: str,
        params: Mapping[str, object],
        gates: Mapping[str, object],
        outcome: str,
    ) -> None:
        """A row of `discovery_queries`: the query as it was, or would have been, sent, and the gates' answer."""

        db = self.service.db
        with db.lock:
            try:
                db.conn.execute(
                    """
                    INSERT INTO discovery_queries(
                      created_at, kind, channel, purpose, account_id, topic_slug, brief_version, policy_version,
                      run_id, query_text, params_json, gate_mode, gates_json, outcome
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        utc_now_naive().isoformat(), KIND_QUERY, channel, purpose, view.account_id, view.topic_slug,
                        view.brief_version, view.policy_version, run_id, query_text,
                        json.dumps(params, ensure_ascii=False, sort_keys=True), GATE_MODE_ENFORCE,
                        json.dumps(gates, ensure_ascii=False, sort_keys=True), outcome,
                    ),
                )
                db.conn.commit()
            except Exception:
                db.conn.rollback()
                raise


class _Assembly:
    """The queries of one plan as they are taken: each gated once, a stopped one journaled, the facets covered."""

    def __init__(
        self, planner: QueryPlanner, view: TopicView, gates: QueryGates, *, purpose: str, run_id: str | None, period: str
    ) -> None:
        self.planner = planner
        self.view = view
        self.gates = gates
        self.purpose = purpose
        self.run_id = run_id
        self.period = period
        # The plain queries with their place in the candidates' order.
        self._plain: list[tuple[int, PlannedQuery]] = []
        self.site_queries: list[PlannedQuery] = []
        self.covered: set[str] = set()
        # One code per query a gate stopped: its gates and their reasons.
        self.blocked: list[str] = []
        self.notes: list[str] = []
        self._seen: set[tuple[str, str, str]] = set()
        # The gates' refusals one after another, in the order the queries are
        # offered, and the longest such run (`07` §1.2).
        self._streak = 0
        self.longest_streak = 0

    @property
    def count(self) -> int:
        return len(self._plain)

    def plain(self) -> tuple[PlannedQuery, ...]:
        """The plain queries in the candidates' order, numbered `q01`..."""

        ordered = sorted(self._plain, key=lambda item: item[0])
        return tuple(replace(query, id=f"q{number:02d}") for number, (_order, query) in enumerate(ordered, start=1))

    def offer(self, candidate: Candidate, *, limit: int, site: bool = False, order: int = 0) -> bool:
        """Take the candidate if there is room and it passes; each candidate is decided once."""

        taken = len(self.site_queries) if site else self.count
        if taken >= limit or candidate.key() in self._seen:
            return False
        self._seen.add(candidate.key())
        if candidate.lang not in self.view.languages:
            # A cached answer of the version, under a niche that has changed its languages since.
            self.notes.append(f"language:{candidate.origin}")
            return False
        if self.view.excludes(candidate.text):
            self.notes.append(f"excluded:{candidate.origin}")
            return False
        composed = compose(candidate, period=self.period, catalogue=self.planner.catalogue)
        if composed is None:
            self.notes.append(f"too_long:{candidate.origin}")
            return False
        query, params = composed
        checked = self.gates.check_search(query, params, topic=_Q1_PASS, strict=self.view.strict_q3)
        decision = QueryDecision(checked.decisions, extra={"plan": {"origin": candidate.origin, "kind": candidate.kind}})
        if not decision.allowed:
            # The query leaves no further than the journal: the evidence that
            # it was refused, as it would have gone (`07` §5.4) -- the way a
            # plan goes out, the deferred search; the client never sees it.
            self.blocked.append("+".join(f"{gate.gate}:{gate.reason}" for gate in decision.blocking))
            self._streak += 1
            self.longest_streak = max(self.longest_streak, self._streak)
            self.planner._journal(
                self.view, purpose=self.purpose, run_id=self.run_id, channel=CHANNEL_SEARCH_DEFERRED,
                query_text=query, params=params, gates=decision.journal(), outcome=OUTCOME_BLOCKED,
            )
            return False
        self._streak = 0
        planned = PlannedQuery(
            id=f"s{len(self.site_queries) + 1:02d}" if site else "",
            text=candidate.text,
            query_text=query,
            lang=candidate.lang,
            kind=candidate.kind,
            origin=candidate.origin,
            covers=candidate.covers,
            site=candidate.site,
            region_hint=candidate.region_hint,
            params=params,
            gates=decision.journal(),
        )
        if site:
            # A `site:` query searches one site: it covers no facet of the topic.
            self.site_queries.append(planned)
        else:
            self._plain.append((order, planned))
            self.covered.update(candidate.covers)
        return True
