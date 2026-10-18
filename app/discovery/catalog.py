"""The catalogue of a topic's sources: built by the job, checked one fetch at a time, kept by the owner (step DS-2.8).

Decision R-D39, step 2.8 of `docs/discovery/stage2/plan.md` (change
discovery-retrieval-v1); `docs/discovery/04-retrieval.md` §1.8 and C4,
`99-conclusion.md` C4. The rows are `owner_sources` of schema S2 (`app/db.py`),
one per owner, topic and address: a source of the catalogue (`catalog`), or a
site the owner excluded (`excluded`; filed under the niche's slug it is
excluded from every topic of the niche, Б13). The niche is a topic like the
others here -- its catalogue is built from its own brief -- and a topic's run
reads both (`members`).

**A build** brings the candidates (`BuildRecord`, one row of `account_settings`
per topic under `discovery_catalog:<slug>` -- the build's schedule, its paid
operations and the tally of their results, so a restart loses nothing):

- the brief's examples (Б12): the person's own (`brief`) and the brief model's
  suggestions (`model`). The model of L1 already proposes sources there, so no
  other call of a model is made for them;
- the domains frequent in the topic's search: one deferred plan of the
  planner (`purpose="catalog"`, `PERIOD_2_WEEKS`, R-D39), billed under
  `usage_owner("discovery_catalog")`, whose results are read as they become
  ready and tallied by site. A site the results found under two queries or
  more is taken, and the best of the rest while there are fewer than eight; a
  site whose results keep to one section is entered by that section
  (`/auto/`), whose page names the section's feed («разделы», `99` C4).

Under the approval condition `official_sources_only` the catalogue is the
person's official examples alone and nothing is searched (`07` §1.4): the
condition is executed by code at level S, so a search would only buy refusals.

The first build of a topic starts once its brief may go out (gate Q1) and the
owner's effective mode is not `off`: the brief's examples are seeded and
checked at once -- that costs nothing --, and its search starts by itself when
the platform pays (the shadow) but waits for the owner to confirm its price
when the owner pays (`live`; decision R-D48, the price as transparent as can
be). A rebuild is the owner's: only when the brief's sources, geography,
languages or breadth changed since the build, with its price confirmed (R-D21).
The price is an upper bound, as the window says «до N ₽» (`rebuild_price`): the
largest plan, its Wordstat and the model's two calls, each at the dearest of
the rates in force from now on. A build never spends past its confirmed price
-- a rise waits for a new confirmation --, and its plan's model is paid for
once: a later process plans it by the templates. Every build that searches
takes one of the two builds a topic has a day (`catalog_rebuild`, R-D21) -- the
first one too: the limit is there because a build costs money, and the first
one costs the same.
A build searches through the owner's 150 requests a day (`search`, R-D21), and
its payer is the owner's effective mode's when it is submitted (plan §2.6):
the platform in the shadow, the owner in `live`; the month of the payer and,
for the platform, its ceiling of the day are checked first (`discovery_billing`
with the budget). The cost of a build is not a run's: its own owner kind,
outside a run's ceiling, inside the platform's (R-D26, `V2_OWNER_KINDS`). A
build's search is marked `sending` in its record before anything of it is
paid for, as a run marks its batch (I-D9): a process stopped in the middle
leaves a build the next one takes as sent with the operations it finds, and
nothing of it leaves again.

**The path of a candidate** -- one fetch a step, its progress kept in the row
(`state`, `feed_url`, `feed_kind`, `failures`, `next_check_at`), so a turn of
the job stops between any two fetches and the next one goes on:

1. level S, the owner's exclusions and the approval condition -- no request;
2. the source's page (`probe`): the fetcher asks `robots.txt` of the origin
   first and refuses what it closes; the page's `<link rel="alternate">` feeds;
3. the guesses, each fetched and checked: the page's first feed, the typical
   paths `/rss`, `/rss.xml`, `/feed`, `/atom.xml`, `/rss/news`, then the news
   sitemaps `robots.txt` names. A feed passes when it parses and has an entry
   of the last seven days with its date; a news sitemap, when it lists an
   article of the last two days (`04` §1.8);
4. none passes -- the source stays in the catalogue without a feed and is
   searched with `site:` by the runs (`99` C4).

The machine of a source of the catalogue::

    candidate --S, a site excluded, robots.txt, not official--> refused       a week later: again
    candidate --its page read--> probing (the first guess)
    candidate --no answer, three times--> unreachable                        a week later: again
    probing --a guess passes--> active                                        checked again in a week
    probing --a guess fails--> probing (the next guess) | no_feed             a week later: again
    active --the feed silent 14 days, broken, or no answer three times--> failing
    failing --the feed fresh again--> active
    failing --three checks a day apart--> candidate                           its feed looked for anew
    any of them --«Не подходит»--> rejected                                   never checked, never re-added
    a search or model source a rebuild did not find again --> superseded

`active`, `no_feed` and `failing` are the catalogue (`MEMBER_STATES`);
`candidate` and `probing` are on their way and count towards its 40 sources
(R-D21) as well. A topic that may no longer go out (I-D4) or an owner in `off`
gets no request: the row waits an hour, unchanged. While a mandatory register
is stale (I-D11) the step does nothing at all -- no search, no fetch.

**The owner's actions**: «Добавить свой» (`add_source`; ten a day a topic,
R-D21, and forty sources at most), «Не подходит» (`reject_source`),
«Исключить сайт» (`exclude_site`, the topic's or the whole niche's; its rows
leave the catalogue, and the runs drop the site, `excluded_hosts`) and its
cancellation (`restore_site`, FB-04, FB-07), the rebuild with its price
(`request_rebuild`). Another owner's catalogue does not exist for the asker:
every query is by owner, the routes answer `404` (I-D1).

**What is written down.** Every source that joins a catalogue -- found by a
build or named by the owner -- leaves a row in `fetch_log` of the search file
(kind `catalog`, outcome `added`, the way it came in the words of
`app/discovery/journal.py`), before its probes leave theirs; the searches are
the search client's rows of `discovery_queries`; the owner's own actions are
the security journal's (the routes). Nothing of a brief, a query or an address
reaches a log line or the job's error (I-D12): codes, counts and row numbers.

**Locks and threads.** The network -- the fetcher, the planner, the search
client -- goes with neither `db.lock` nor the search file's lock held, and no
thread or pool of its own; the rows are written one statement at a time, each
step's write guarded by the row's state and moment, so an owner's action taken
while a fetch was out wins over it.
"""

from __future__ import annotations

import html
import io
import json
import logging
import math
import re
import string
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from typing import TYPE_CHECKING, Any
from urllib.parse import urljoin, urlsplit
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml import ElementTree as SafeElementTree

from app.budget import BUDGET_FX_SETTING_KEY, BudgetExhausted, parse_fx, to_rub
from app.discovery import journal, limits, modes
from app.discovery.brief import NICHE_SLUG, BriefVersion, normalize_domain
from app.discovery.extract import decode_page, parse_date
from app.discovery.feeds import MAX_ATTRIBUTES, FeedError, crowded_tag, parse_feed
from app.discovery.fetcher import (
    ADDRESS_REASONS,
    KIND_FEED,
    KIND_PROBE,
    KIND_SITEMAP,
    MAX_URL_CHARS,
    REASON_BAD_URL,
    REASON_COMPRESSED,
    REASON_CREDENTIALS,
    REASON_ENCODING,
    REASON_MEDIA_TYPE,
    REASON_PORT,
    REASON_REDIRECTS,
    REASON_REGISTERS_STALE,
    REASON_ROBOTS_DISALLOWED,
    REASON_SCHEME,
    REASON_TOO_LARGE,
    REASON_TOPIC,
    Fetcher,
    FetchError,
    FetchResult,
    FetchScope,
)
from app.discovery.paid import discovery_billing
from app.discovery.planner import MAX_SIZE as PLAN_MAX_QUERIES
from app.discovery.planner import PLAN_ATTEMPTS, PLAN_MAX_TOKENS, WORDSTAT_PER_VERSION, PlanRefused, QueryPlanner
from app.discovery.policy.index import PolicyIndex, host_key, load_index
from app.discovery.policy.manual_sites import PUBLISHER_REFUSAL, load_manual_sites
from app.discovery.policy.material_level import MaterialGate
from app.discovery.policy.source_level import admit_url
from app.discovery.search_client import (
    CODE_EXPIRED,
    CODE_NOT_SENT,
    CODE_TOPIC_NOT_ALLOWED,
    CODE_UNREADABLE,
    MODEL_ASYNC,
    MODEL_WORDSTAT_TOP,
    NOT_SENT,
    PROVIDER,
    SearchClient,
    SearchFailed,
    SearchRefused,
    SearchResults,
)
from app.discovery.store import url_digest
from app.time_utils import utc_now_naive
from app.topic_plan import SLUG_PATTERN
from app.usage_pricing import WINDOW_ANY, Rate, billing_window, cost_for, select_rates, windows_for
from app.usage_tracking import STATUS_OK, UsageRecord, usage_owner, usage_scope

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.service import AINewsService

logger = logging.getLogger(__name__)

# --- the rows -------------------------------------------------------------------------------

# What a row of `owner_sources` is (`kind`). A site outside the catalogue is no row: the desk
# tells it by its host, and «Добавить в каталог» is `add_source` (step 4.2, `app/discovery/feedback.py`).
KIND_CATALOG = "catalog"
KIND_EXCLUDED = "excluded"

# Where a source came from (`origin`).
ORIGIN_BRIEF = "brief"  # the person's own example in Б12
ORIGIN_MODEL = "model"  # the brief model's suggestion in Б12
ORIGIN_SEARCH = "search"  # a site frequent in the topic's search
ORIGIN_OWNER = "owner"  # «Добавить свой»
# The way each came in, in the words of the journal (`fetch_log.reason` of an addition).
ORIGIN_CHANNELS: Mapping[str, str] = {
    ORIGIN_BRIEF: journal.CHANNEL_CATALOG,
    ORIGIN_MODEL: journal.CHANNEL_CATALOG,
    ORIGIN_SEARCH: journal.CHANNEL_SEARCH,
    ORIGIN_OWNER: journal.CHANNEL_OWNER,
}

# The machine of a source (`state`); see the module's docstring.
STATE_CANDIDATE = "candidate"
STATE_PROBING = "probing"
STATE_ACTIVE = "active"
STATE_NO_FEED = "no_feed"
STATE_FAILING = "failing"
STATE_REFUSED = "refused"
STATE_UNREACHABLE = "unreachable"
STATE_REJECTED = "rejected"
STATE_SUPERSEDED = "superseded"
# The state of a row of an excluded site.
STATE_EXCLUDED = "excluded"

# In the catalogue: the runs read their feeds or search them with `site:`.
MEMBER_STATES = (STATE_ACTIVE, STATE_NO_FEED, STATE_FAILING)
# On their way in: checked, and counted towards the 40.
PENDING_STATES = (STATE_CANDIDATE, STATE_PROBING)
COUNTED_STATES = PENDING_STATES + MEMBER_STATES
# Visited by the machine when due.
CHECKED_STATES = COUNTED_STATES + (STATE_REFUSED, STATE_UNREACHABLE)

# How a feed was found (`feed_kind`) and what its checks say (`feed_status`):
# `owner` -- the address the owner gave «Добавить свой», the first guess of its
# source (`owner_address`).
FEED_KIND_ALTERNATE = "alternate"
FEED_KIND_PATH = "path"
FEED_KIND_SITEMAP = "sitemap"
FEED_KIND_OWNER = "owner"
FEED_STATUS_OK = "ok"
FEED_STATUS_SILENT = "silent"
FEED_STATUS_BROKEN = "broken"

# Why a source is not in the catalogue (`error`), beside the fetcher's own codes.
ERROR_SITE_EXCLUDED = "site_excluded"
ERROR_NOT_OFFICIAL = "not_official"
ERROR_FEED_SILENT = "feed_silent"
ERROR_FEED_BROKEN = "feed_broken"

# --- the numbers ------------------------------------------------------------------------------

# R-D21: forty sources a topic; the excluded sites are bounded too, so a
# script cannot grow a table that is kept for good.
MAX_SOURCES = 40
MAX_EXCLUDED = 100
# What a new feed's newest entry must be within, and a news sitemap's
# (`04` §1.8: a news sitemap lists the articles of two days).
FEED_FRESH = timedelta(days=7)
SITEMAP_FRESH = timedelta(hours=48)
# A feed silent this long is failing (`03` §1.4).
FEED_SILENT = timedelta(days=14)
# When a source is looked at again: a week in the catalogue or out of it, a
# day while it is failing, an hour while its topic may not go out.
RECHECK = timedelta(days=7)
FAILING_RECHECK = timedelta(days=1)
WAIT_TOPIC = timedelta(hours=1)
# A fetch that got no answer is tried again an hour later, then six; the third
# in a row ends the attempt (the registers' schedule, plan §2.4).
RETRY_AFTER = (timedelta(hours=1), timedelta(hours=6))
MAX_FAILURES = 3
# `04` §1.8.
TYPICAL_PATHS = ("/rss", "/rss.xml", "/feed", "/atom.xml", "/rss/news")
# The news sitemaps a site is asked for, from its `robots.txt`.
SITEMAPS_TRIED = 2
# A build's search: the sites found by this many queries are taken, and the
# best of the rest while there are fewer than `SEARCH_MIN_SITES`.
SEARCH_MIN_QUERIES = 2
SEARCH_MIN_SITES = 8
# The tally a build keeps of its results, by site.
TALLY_SITES = 300
# A site is entered by a section when this share of its results lives there.
SECTION_SHARE = 0.6
# A paid step of a build starts only while the turn has this much left; one
# fetch of the machine only while a whole deadline of the fetcher fits.
BUILD_MIN_SECONDS = 10.0
# A due search that cannot go now -- no key, the payer's month, the
# platform's day, the owner's 150 -- waits this long before it asks again.
BUILD_RETRY = timedelta(hours=1)
BUDGET_RETRY = timedelta(hours=6)
# The due rows read in one pass of the machine.
DUE_BATCH = 500
# How often an idle catalogue looks at the database; how soon a build whose
# search went out is looked at again (its operations take five minutes at
# least, and the job polls them); how long a pass that failed waits.
RESCAN_SECONDS = 300.0
SENT_RECHECK = timedelta(seconds=60)
FAILED_PASS_SECONDS = 60.0
# The text a row keeps of the open web.
TITLE_MAX_CHARS = 120
WHY_MAX_CHARS = 160
# The upper bound of a build's model call, for the price a rebuild shows: the
# planner's answer at most, and a brief well past any the planner sends.
PLAN_INPUT_TOKENS = 8000
# How far ahead the price looks for a moment of each billing window of a pair:
# a week and a day holds a weekday's peak of DeepSeek from any moment.
PRICE_HORIZON_HOURS = 24 * 8

ACTOR = "system:catalog"
SETTING_PREFIX = "discovery_catalog:"

# How a build came to be, and how its search stands. `sending` is written
# before anything of the search is paid for -- the plan's model, the requests
# (I-D9, as a run marks its batch): a process that stops from there on leaves
# a build the next one recovers from its rows of `discovery_operations`, and
# never searches again.
BUILD_INITIAL = "initial"
BUILD_REBUILD = "rebuild"
SEARCH_DUE = "due"
# A build the owner pays for waits for its price to be confirmed before
# anything of it is paid for: the first one in `live`, and one whose price
# rose past the confirmed one (decision R-D48: the price shown is what is
# charged at most).
SEARCH_AWAITING = "awaiting_confirmation"
SEARCH_SENDING = "sending"
SEARCH_SENT = "sent"
SEARCH_DONE = "done"
SEARCH_SKIPPED = "skipped"
# What the trace of a build says of a search a stopped process left.
NOTE_RECOVERED = "submission_recovered"
# Why a build waits (`BuildRecord.note`) beside the codes of the refusals: the
# platform's ceiling of the day, the payer's month, no dollar rate (U-2); the
# owner's 150 a day, the topic's two builds a day; a price that rose past the
# confirmed one, or one that cannot be said.
NOTE_PLATFORM_LIMIT = "platform_limit"
NOTE_MONTH_LIMIT = "month_limit"
NOTE_FX_MISSING = "fx_missing"
NOTE_SEARCH_LIMIT = "search_limit"
NOTE_BUILD_LIMIT = "build_limit"
NOTE_PRICE_CHANGED = "price_changed"
NOTE_PRICE_UNKNOWN = "price_unknown"
_MONEY_NOTES = frozenset({NOTE_PLATFORM_LIMIT, NOTE_MONTH_LIMIT, NOTE_FX_MISSING, NOTE_SEARCH_LIMIT})

# Why a rebuild is not offered (`RebuildOffer.reason`).
REBUILD_TOPIC_NOT_ALLOWED = "topic_not_allowed"
REBUILD_OFF = "discovery_off"
REBUILD_FIRST_PENDING = "first_build_pending"
REBUILD_IN_PROGRESS = "build_in_progress"
REBUILD_UNCHANGED = "brief_unchanged"
REBUILD_LIMIT = "limit_reached"
REBUILD_NO_PRICE = "price_unknown"

# The state of a catalogue as the window shows it (step 2.10): `waiting` -- the
# search of a build waits (`BuildRecord.note`: money, a limit, the topic, the
# registers, no key) and nothing is being checked; `awaiting` -- a build waits
# for its owner to confirm its price (`live` pays its own builds, the first one
# too; plan §2.6, R-D48).
CATALOG_NONE = "none"
CATALOG_BUILDING = "building"
CATALOG_WAITING = "waiting"
CATALOG_AWAITING = "awaiting"
CATALOG_READY = "ready"

# Б12's tiers (`docs/discovery/12-topic-intake-ux.md`): first-hand sources,
# the trade press and research, the rest.
TIERS: Mapping[str, int] = {
    "primary_official": 1,
    "primary_company": 1,
    "specialist_media": 2,
    "research": 2,
    "general_media": 3,
    "regional_media": 3,
    "other": 3,
}

# The refusals of the fetcher that close a source for good -- until its next
# look a week later: the policy, the address, `robots.txt`.
_LEVEL_S_REASONS = frozenset({"not_web", "not_a_domain", "excluded_address"})
_CLOSED_REASONS = _LEVEL_S_REASONS | ADDRESS_REASONS | {REASON_SCHEME, REASON_BAD_URL, REASON_CREDENTIALS, REASON_PORT}
# What a page or a guess is not, rather than a way that broke: the next guess.
_NOT_THIS_REASONS = frozenset({REASON_MEDIA_TYPE, REASON_TOO_LARGE, REASON_ENCODING, REASON_COMPRESSED, REASON_REDIRECTS})
# The run's own question said no: the row waits, unchanged.
_WAIT_REASONS = frozenset({REASON_TOPIC, REASON_REGISTERS_STALE})

# Error details the transport answers with codes (`app/api/errors.py`).
CATALOG_NOT_FOUND = "catalog not found"
SOURCE_NOT_FOUND = "source not found"
EXCLUDED_NOT_FOUND = "excluded site not found"
ADDRESS_INVALID = "catalog address must be a site's address: a domain name, with a path for a section"


class CatalogError(ValueError):
    """An owner's action the catalogue refuses; its text is the transport's (`app/api/errors.py`)."""


# --- what a row is ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CatalogSource:
    """One row of `owner_sources`."""

    id: int
    account_id: str
    topic_slug: str
    url: str
    host: str
    kind: str
    state: str
    origin: str
    title: str | None
    why: Mapping[str, Any]
    tier: int | None
    language: str | None
    feed_url: str | None
    feed_kind: str | None
    feed_status: str | None
    feed_last_entry_at: str | None
    brief_version: int | None
    checked_at: str | None
    next_check_at: str | None
    failures: int
    error: str | None
    added_at: str
    added_by: str
    updated_at: str
    updated_by: str | None

    @classmethod
    def from_row(cls, row: Any) -> CatalogSource:
        try:
            why = json.loads(row["why"]) if row["why"] else {}
        except ValueError:
            why = {}
        return cls(
            id=int(row["id"]),
            account_id=str(row["account_id"]),
            topic_slug=str(row["topic_slug"]),
            url=str(row["url"]),
            host=str(row["host"]),
            kind=str(row["kind"]),
            state=str(row["state"]),
            origin=str(row["origin"]),
            title=row["title"],
            why=why if isinstance(why, dict) else {},
            tier=row["tier"],
            language=row["language"],
            feed_url=row["feed_url"],
            feed_kind=row["feed_kind"],
            feed_status=row["feed_status"],
            feed_last_entry_at=row["feed_last_entry_at"],
            brief_version=row["brief_version"],
            checked_at=row["checked_at"],
            next_check_at=row["next_check_at"],
            failures=int(row["failures"] or 0),
            error=row["error"],
            added_at=str(row["added_at"]),
            added_by=str(row["added_by"]),
            updated_at=str(row["updated_at"]),
            updated_by=row["updated_by"],
        )

    @property
    def member(self) -> bool:
        return self.kind == KIND_CATALOG and self.state in MEMBER_STATES

    @property
    def niche(self) -> bool:
        return self.topic_slug == NICHE_SLUG


@dataclass
class BuildRecord:
    """One build of a topic's catalogue: what it was asked for, its search, the tally of its results."""

    build: int
    reason: str
    brief_version: int
    requested_at: str
    requested_by: str
    search: str = SEARCH_DUE
    price_micros: int | None = None
    retry_at: str | None = None
    # Why the search waits or was skipped: a code.
    note: str | None = None
    searched_at: str | None = None
    # While `sending`: the last row of `discovery_operations` before the
    # search began -- the build's are the topic's rows after it -- the local
    # day its unit of `catalog_rebuild` was taken on, and the units of the
    # owner's 150 its requests took, with their day (A-7).
    sending_from: int | None = None
    unit_day: str | None = None
    search_units: int | None = None
    search_day: str | None = None
    # When the owner confirmed `price_micros` -- the first build in `live`, a
    # rebuild -- and whether an attempt of the build may have paid for the
    # plan's model: a later process plans it by the templates, so the model is
    # paid for once a build (G-S2 F-2).
    confirmed_at: str | None = None
    planned: bool = False
    # The ids of the build's rows of `discovery_operations`, and those read.
    operations: list[int] = field(default_factory=list)
    read: list[int] = field(default_factory=list)
    # By site: queries, documents, the best position, sections, languages.
    hosts: dict[str, list[Any]] = field(default_factory=dict)
    found: int | None = None
    done_at: str | None = None

    @classmethod
    def from_json(cls, text: str | None) -> BuildRecord | None:
        try:
            data = json.loads(text or "")
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        known = {name: data[name] for name in cls.__dataclass_fields__ if name in data}
        try:
            return cls(**known)
        except TypeError:
            return None

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, sort_keys=True)

    @property
    def finished(self) -> bool:
        return self.search in (SEARCH_DONE, SEARCH_SKIPPED)

    @property
    def awaiting_confirmation(self) -> bool:
        """The build waits for the owner to confirm its price (`request_rebuild`) before anything is paid for."""

        return self.search == SEARCH_AWAITING


@dataclass(frozen=True, slots=True)
class RebuildOffer:
    """Whether the owner may build now, why not, and what it would cost at most (R-D21, R-D48).

    `kind` -- what `request_rebuild` would confirm: `initial`, the first build
    of a topic the owner pays for, or a build whose price rose; `rebuild`, a
    new build after the brief changed.
    """

    available: bool
    reason: str | None
    price_micros: int | None
    used: int
    limit: int
    kind: str = BUILD_REBUILD

    @property
    def price_rub(self) -> str | None:
        return rub_text(self.price_micros)


@dataclass(frozen=True, slots=True)
class CatalogView:
    """A topic's catalogue as the window reads it (step 2.10)."""

    account_id: str
    topic_slug: str
    state: str
    allowed: bool
    official_only: bool
    brief_version: int | None
    build: BuildRecord | None
    sources: tuple[CatalogSource, ...]
    excluded: tuple[CatalogSource, ...]
    additions_used: int
    additions_limit: int
    rebuild: RebuildOffer
    # The topic does not go out because the gates of its plan sent its version
    # in force back to the administrator (`07` §1.2): the window says that, not
    # «ждёт одобрения или проверки».
    held: bool = False
    # The sources out of the catalogue because their publisher refused
    # (`app/discovery/publishers.py`): «Издатель отказался», by their ids.
    publisher_refused: frozenset[int] = frozenset()

    @property
    def counted(self) -> int:
        return sum(1 for source in self.sources if source.state in COUNTED_STATES)


def rub_text(micros: int | None) -> str | None:
    """`760000` -> `"0.76"`: a price in roubles to the kopeck, as the window shows it and the owner confirms it."""

    if micros is None:
        return None
    return f"{Decimal(micros) / Decimal(1_000_000):.2f}"


def rub_micros(text: str) -> int:
    """`"0.76"` -> `760000`: a price the owner confirms; refused with `CatalogError` when it is no sum."""

    value = (text or "").strip()
    if not re.fullmatch(r"\d{1,6}(?:\.\d{1,6})?", value):
        raise CatalogError("catalog price must be a sum of roubles, like 0.76")
    return int(Decimal(value) * 1_000_000)


def _ceil_kopecks(micros: int) -> int:
    return int((Decimal(micros) / 10_000).to_integral_value(ROUND_CEILING)) * 10_000


def _first_in_window(provider: str, window: str, start: datetime) -> datetime | None:
    """The first moment from `start` on that a call of `provider` is billed in `window`, within the price's horizon."""

    if window == WINDOW_ANY:
        return start
    moment = start
    for _hour in range(PRICE_HORIZON_HOURS + 1):
        if billing_window(provider, moment.isoformat()) == window:
            return moment
        # The windows change on the hour, of UTC (DeepSeek) and of Moscow (Search API) alike.
        moment = moment.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    return None


def dearest_cost(call: UsageRecord, listed: Sequence[Rate], now: datetime, fx: Decimal | None) -> int | None:
    """What `call` costs at most in micro-roubles, by the rates in force from `now` on; `None` when a moment has no price.

    Every billing window its pair is sold by, the first moment of each from
    now -- and from every later `effective_from` of a rate of the pair, typed
    for a moment to come. A moment that prices the call in a currency without
    the administrator's rate cannot be said in roubles: `None` (U-2).
    """

    windows = [window for window in windows_for(call.provider, call.model) if window != WINDOW_ANY] or [WINDOW_ANY]
    starts = [now]
    for rate in listed:
        if rate.provider != call.provider or rate.model not in (call.model, "*"):
            continue
        try:
            effective = datetime.fromisoformat(rate.effective_from)
        except ValueError:
            continue
        if effective.tzinfo is not None:
            effective = effective.astimezone(UTC).replace(tzinfo=None)
        if effective > now:
            starts.append(effective)
    dearest: int | None = None
    for start in sorted(set(starts)):
        for window in windows:
            moment = _first_in_window(call.provider, window, start)
            if moment is None:
                continue
            currency, cost, _ids = cost_for(call, select_rates(listed, call.provider, call.model, moment.isoformat()))
            if currency is None or cost is None:
                return None
            roubles, unconverted = to_rub({currency: cost}, fx)
            if unconverted:
                return None
            dearest = roubles if dearest is None else max(dearest, roubles)
    return dearest


def _budget_note(exc: BudgetExhausted) -> str:
    """Why a build's payer may not pay now, for the window: the platform's day, no dollar rate, or the payer's month."""

    if isinstance(exc, limits.PlatformLimitReached):
        return NOTE_FX_MISSING if exc.code == limits.CAP_FX_MISSING else NOTE_PLATFORM_LIMIT
    return NOTE_MONTH_LIMIT


# --- addresses ----------------------------------------------------------------------------------


def site_address(address: str) -> tuple[str, str] | None:
    """`(url, host)` of a source as typed or found -- the scheme kept (https by default), the path a section -- or `None`.

    The host is level S's form (`host_key`): lower case, no `www.`, its ASCII
    form, never an IP address. The query and the fragment go; the path keeps a
    trailing slash, so `/auto` and `/auto/` are one section.
    """

    text = (address or "").strip()
    if not text or len(text) > MAX_URL_CHARS or any(character.isspace() for character in text):
        return None
    if "://" not in text:
        text = "https://" + text.lstrip("/")
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or parts.username or parts.password or port not in (None, 80, 443):
        return None
    host = host_key(parts.hostname or "")
    if host is None:
        return None
    path = parts.path or "/"
    if not path.endswith("/"):
        path += "/"
    if "//" in path or len(path) > 200:
        return None
    return f"{scheme}://{host}{path}", host


# The last segment of a path that is a file: a feed, a script that may answer
# with one, an article's page.
_FILE = re.compile(r"[^/]*\.([a-z0-9]{1,8})")
_PAGE_EXTENSIONS = frozenset({"html", "htm", "shtml", "xhtml"})
# A path of an article rather than of a section: a year in it, a number of
# five digits or more, or a slug of four words and more.
_YEAR_SEGMENT = re.compile(r"(?:19|20)\d{2}")
_LONG_NUMBER = re.compile(r"\d{5,}")
_SLUG_WORDS = 4


@dataclass(frozen=True, slots=True)
class OwnerAddress:
    """What «Добавить свой» was given: the source's address and host, and the feed to try first, if any."""

    url: str
    host: str
    feed_url: str | None


def owner_address(address: str) -> OwnerAddress | None:
    """The source an owner's address stands for -- a site, a section, a feed, an article -- or `None` (G-S2 P-7).

    `site_address` makes every path a section. A moderator who knows a feed
    pastes its address, and `…/export/news.rss` became the section
    `…/export/news.rss/`: its page was probed, then the typical paths, and the
    feed itself never; an article became a section of one page. Here:

    - a path whose last segment is a file -- `news.rss`, `rss.xml`,
      `export.php` -- is the site's: the source is the site, and the address as
      given (no slash added, its query kept) its first guess of a feed;
    - an article -- a page `.html`, a year or a long number in the path, a
      slug of four words -- is the site's, with no guess: a page is no feed;
    - any other path is a section, as before, and given without its closing
      slash it is its first guess as well: an address that answers with a
      feed is the feed. Otherwise the section's own page is read as usual.
    """

    found = site_address(address)
    if found is None:
        return None
    url, host = found
    text = (address or "").strip()
    if "://" not in text:
        text = "https://" + text.lstrip("/")
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    path = parts.path or "/"
    segments = [segment for segment in path.split("/") if segment]
    root = f"{url.split('://', 1)[0]}://{host}/"
    if not segments:
        return OwnerAddress(url, host, None)
    guess = f"{root}{path.lstrip('/')}" + (f"?{parts.query}" if parts.query else "")
    last = segments[-1].lower()
    file = _FILE.fullmatch(last)
    if file is not None:
        if file.group(1) in _PAGE_EXTENSIONS:
            return OwnerAddress(root, host, None)
        return OwnerAddress(root, host, guess)
    article = (
        any(_YEAR_SEGMENT.fullmatch(segment) for segment in segments)
        or bool(_LONG_NUMBER.search(last))
        or len([word for word in last.split("-") if word]) >= _SLUG_WORDS
    )
    if len(segments) > 1 and article:
        return OwnerAddress(root, host, None)
    return OwnerAddress(url, host, None if path.endswith("/") else guess)


def _origin(url: str) -> str | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if not host:
        return None
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    return f"{parts.scheme.lower()}://{host}"


def host_matches(host: str, excluded: Iterable[str]) -> bool:
    """Whether `host` is one of `excluded` or a subdomain of one, as level S compares domains.

    Both read as level S writes them (`host_key`): an internationalised name,
    a final dot, `www.` or capitals are one site whichever way an address
    spells them (G-S2, finding N-3).
    """

    key = host_key(host) or (host or "").strip().strip(".").lower()
    for other in excluded:
        site = host_key(other) or (other or "").strip().strip(".").lower()
        if site and (key == site or key.endswith("." + site)):
            return True
    return False


def _clip(text: Any, limit: int) -> str | None:
    if not isinstance(text, str):
        return None
    value = " ".join(html.unescape(text).split())[:limit].strip()
    return value or None


# --- the page of a source: its feeds, its name, its language --------------------------------------

_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)
_TAG_NAME = re.compile(r"/?[a-z][a-z0-9-]*")
_ATTRIBUTE = re.compile(r"""([a-z_:][-a-z0-9_:.]*)\s*(?:=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?""")
_FEED_TYPES = frozenset({"application/rss+xml", "application/atom+xml", "application/rdf+xml"})
# Where the head of a page ends at the latest: a feed is announced in it.
_HEAD_CHARS = 512 * 1024
_LANGUAGE = re.compile(r"[a-z]{2}")


@dataclass(frozen=True, slots=True)
class PageHead:
    """What the head of a source's page says: its feeds (RSS Autodiscovery), its name, its language."""

    feeds: tuple[str, ...]
    title: str | None
    site_name: str | None
    language: str | None


def _attributes(tag: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for match in _ATTRIBUTE.finditer(tag.translate(_ASCII_LOWER)):
        name = match.group(1)
        if name in found:
            continue
        # The values from the tag as written: an address keeps its case.
        start, end = next(
            ((match.start(group), match.end(group)) for group in (2, 3, 4) if match.group(group) is not None), (0, 0)
        )
        found[name] = html.unescape(tag[start:end]) if end > start else ""
    return found


def read_head(text: str, base_url: str) -> PageHead:
    """The feeds a page announces in its head, resolved and http(s) only, with the page's name and language.

    One pass over the text, positions moving only forward (`str.find`, as
    `app/discovery/robots.py` scans a page): an unclosed tag, comment or script
    ends the scan, so two megabytes of either cost one pass. The scan stops at
    `<body>` or `</head>`. A `<base href>` moves where relative feeds point.
    """

    text = text[:_HEAD_CHARS]
    lower = text.translate(_ASCII_LOWER)
    base = base_url
    feeds: list[str] = []
    title: str | None = None
    site_name: str | None = None
    language: str | None = None
    position = 0
    while True:
        start = lower.find("<", position)
        if start < 0:
            break
        if lower.startswith("<!--", start):
            end = lower.find("-->", start + 4)
            if end < 0:
                break
            position = end + 3
            continue
        end = lower.find(">", start + 1)
        if end < 0:
            break
        found = _TAG_NAME.match(lower, start + 1, end)
        position = end + 1
        if found is None:
            continue
        name = found.group(0)
        if name in ("body", "/head"):
            break
        attributes = _attributes(text[found.end() : end])
        if name in ("script", "style"):
            close = lower.find(f"</{name}", position)
            if close < 0:
                break
            position = close
        elif name == "title" and title is None:
            close = lower.find("</title", position)
            if close < 0:
                break
            title = _clip(text[position:close], TITLE_MAX_CHARS)
            position = close
        elif name == "html":
            code = attributes.get("lang", "").strip().lower()[:2]
            language = code if _LANGUAGE.fullmatch(code) else None
        elif name == "base" and attributes.get("href"):
            moved = _resolved(attributes["href"], base_url)
            if moved is not None:
                base = moved
        elif name == "meta" and (attributes.get("property") or attributes.get("name", "")).strip().lower() == "og:site_name":
            site_name = _clip(attributes.get("content"), TITLE_MAX_CHARS) or site_name
        elif name == "link":
            rels = attributes.get("rel", "").lower().split()
            kind = attributes.get("type", "").split(";")[0].strip().lower()
            if "alternate" in rels and kind in _FEED_TYPES and attributes.get("href"):
                address = _resolved(attributes["href"], base)
                if address is not None and address not in feeds:
                    feeds.append(address)
    return PageHead(tuple(feeds), title, site_name, language)


def _resolved(href: str, base: str) -> str | None:
    try:
        address = urljoin(base, href.strip())
    except ValueError:
        return None
    if not address.lower().startswith(("http://", "https://")) or len(address) > MAX_URL_CHARS:
        return None
    if any(character.isspace() for character in address):
        return None
    return address.split("#", 1)[0]


def _absolute(text: str | None) -> str | None:
    """An address a sitemap or `robots.txt` writes: absolute http(s) only (sitemaps.org, RFC 9309 §2.2.4)."""

    value = (text or "").strip()
    if not value.lower().startswith(("http://", "https://")):
        return None
    return _resolved(value, value)


# --- a news sitemap -------------------------------------------------------------------------------

# A sitemap holds at most 50 000 addresses (sitemaps.org); a few elements each.
_SITEMAP_ELEMENTS = 250_000
# How deep its elements nest: `urlset > url > news > publication > name` is
# five. A body nested deeper is no sitemap, and each level is an element held
# open until its end.
_SITEMAP_DEPTH = 32


class SitemapError(Exception):
    """What does not read as a sitemap. `reason` is a code and the whole message (I-D12)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class SitemapView:
    """A sitemap as read: an index and the news sitemaps it names, or the articles it dates."""

    index: bool
    articles: int
    newest: datetime | None
    children: tuple[str, ...]


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def read_sitemap(body: bytes, *, now: datetime) -> SitemapView:
    """A sitemap, as a stream with every DTD refused (`defusedxml`, as the feeds are read, `08` T2-XML).

    A news sitemap is the articles with a `<news:publication_date>` and the
    newest of those dates; an index, the sitemaps it names that look like news
    ones (`news` in their address), five at most.

    Linear in the body, whatever its shape (red team G-S2, N-1): a date is a
    news one by a count of the `<news>` elements open around it, not by a look
    up the stack; an element is let go of by its parent when it ends, so
    nothing is ever looked for among siblings left behind; deeper than
    `_SITEMAP_DEPTH` is no sitemap (`xml_malformed`). Attributes are bounded
    as a feed's are (N-6): a tag crowded with them is refused before the
    parse (`xml_refused`), and past `MAX_ATTRIBUTES` the body is read no further.
    """

    if crowded_tag(body):
        raise SitemapError("xml_refused")
    stack: list[Element] = []
    kind: str | None = None
    articles = 0
    newest: datetime | None = None
    children: list[str] = []
    elements = attributes = 0
    news = 0
    try:
        for event, element in SafeElementTree.iterparse(io.BytesIO(body), events=("start", "end"), forbid_dtd=True):
            name = _local(element.tag)
            if event == "start":
                elements += 1
                attributes += len(element.attrib)
                if elements > _SITEMAP_ELEMENTS or attributes > MAX_ATTRIBUTES:
                    break
                if kind is None:
                    kind = name
                    if kind not in ("urlset", "sitemapindex"):
                        raise SitemapError("not_a_sitemap")
                if len(stack) >= _SITEMAP_DEPTH:
                    raise SitemapError("xml_malformed")
                if name == "news":
                    news += 1
                stack.append(element)
                continue
            stack.pop()
            if name == "news":
                news -= 1
            elif name == "publication_date" and news:
                found = parse_date((element.text or "").strip(), "sitemap", now=now)
                if found is not None:
                    articles += 1
                    newest = found.at if newest is None or found.at > newest else newest
            elif name == "loc" and kind == "sitemapindex" and stack and _local(stack[-1].tag) == "sitemap":
                address = _absolute(element.text)
                if address is not None and "news" in address.lower() and address not in children and len(children) < 5:
                    children.append(address)
            # Read and done with: its parent lets go of it -- and of whatever
            # else it holds, the elements the parser built ahead of their events
            # among them, which are read from the events and not from the tree --
            # so a long or a wide sitemap is never a long tree, and nothing is
            # looked for among siblings left behind. A parent's own text goes
            # with them: an address and a date are leaves, read at their end.
            if stack:
                stack[-1].clear()
    except DefusedXmlException:
        raise SitemapError("xml_refused") from None
    except (ParseError, ValueError, UnicodeError):
        raise SitemapError("xml_malformed") from None
    if kind is None:
        raise SitemapError("not_a_sitemap")
    return SitemapView(kind == "sitemapindex", articles, newest, tuple(children))


def robots_sitemaps(text: str | None) -> tuple[str, ...]:
    """The sitemaps a `robots.txt` names (`Sitemap:` lines, RFC 9309 §2.2.4) that look like news ones."""

    found: list[str] = []
    for line in (text or "").splitlines():
        key, colon, value = line.split("#", 1)[0].partition(":")
        if not colon or key.strip().lower() != "sitemap":
            continue
        address = _absolute(value)
        if address is not None and "news" in address.lower() and address not in found:
            found.append(address)
    return tuple(found[:SITEMAPS_TRIED])


# --- the build's tally of its search ------------------------------------------------------------

_SECTION = re.compile(r"[a-z][a-z0-9-]{1,39}")
# First segments of an address that name no section of a site: an article, an
# edition's language, a page of a listing.
_NOT_SECTIONS = frozenset(
    {
        "a", "p", "s", "id", "amp", "article", "articles", "post", "posts", "story", "stories", "item", "items",
        "material", "materials", "doc", "docs", "publication", "publications", "page", "pages", "ru", "en",
        "uk", "de", "fr", "index", "html", "search", "tag", "tags",
    }
)


def _section_of(url: str) -> str | None:
    try:
        path = urlsplit(url).path
    except ValueError:
        return None
    first = path.strip("/").split("/", 1)[0].lower()
    if "/" not in path.strip("/") or not _SECTION.fullmatch(first) or first in _NOT_SECTIONS:
        return None
    return first


def tally_results(hosts: dict[str, list[Any]], results: SearchResults, index: PolicyIndex) -> dict[str, list[Any]]:
    """The build's tally with one query's results added: by site -- queries, documents, best position, sections, languages.

    A site level S refuses is not counted; the tally keeps its `TALLY_SITES`
    strongest sites, so a build's record stays small.
    """

    seen: dict[str, list[Any]] = {}
    for document in results.documents:
        host = host_key(document.domain or "") or host_key(urlsplit(document.url).hostname or "")
        if host is None or admit_url(f"https://{host}/", index).blocks:
            continue
        entry = seen.setdefault(host, [0, 1_000_000, {}, {}])
        entry[0] += 1
        entry[1] = min(entry[1], int(document.position))
        section = _section_of(document.url)
        if section is not None:
            entry[2][section] = entry[2].get(section, 0) + 1
        if document.language:
            entry[3][document.language[:2]] = entry[3].get(document.language[:2], 0) + 1
    merged = {host: list(value) for host, value in hosts.items()}
    for host, (documents, position, sections, languages) in seen.items():
        current = merged.get(host) or [0, 0, 1_000_000, {}, {}]
        current[0] += 1
        current[1] += documents
        current[2] = min(int(current[2]), position)
        for name, count in sections.items():
            current[3][name] = int(current[3].get(name, 0)) + count
        for name, count in languages.items():
            current[4][name] = int(current[4].get(name, 0)) + count
        merged[host] = current
    if len(merged) > TALLY_SITES:
        kept = sorted(merged.items(), key=lambda item: (-item[1][0], -item[1][1], item[1][2], item[0]))[:TALLY_SITES]
        merged = dict(kept)
    return merged


def choose_sites(hosts: Mapping[str, list[Any]]) -> list[tuple[str, str | None, list[Any]]]:
    """The sites a build takes from its tally, the strongest first: `(host, section, entry)`.

    Two queries or more; then the best of the rest while there are fewer than
    `SEARCH_MIN_SITES` -- a narrow topic finds few sites twice.
    """

    ranked = sorted(hosts.items(), key=lambda item: (-int(item[1][0]), -int(item[1][1]), int(item[1][2]), item[0]))
    chosen = [item for item in ranked if int(item[1][0]) >= SEARCH_MIN_QUERIES]
    for item in ranked:
        if len(chosen) >= SEARCH_MIN_SITES:
            break
        if item not in chosen:
            chosen.append(item)
    taken = []
    for host, entry in chosen:
        documents = int(entry[1])
        sections: Mapping[str, int] = entry[3] if isinstance(entry[3], dict) else {}
        section = None
        if sections:
            name, count = max(sections.items(), key=lambda pair: (pair[1], pair[0]))
            if count >= 2 and count >= SECTION_SHARE * documents:
                section = name
        taken.append((host, section, entry))
    return taken


def _language_of(entry: Sequence[Any]) -> str | None:
    languages = entry[4] if len(entry) > 4 and isinstance(entry[4], dict) else {}
    if not languages:
        return None
    return max(languages.items(), key=lambda pair: (pair[1], pair[0]))[0]


# --- the brief as the catalogue reads it --------------------------------------------------------


def _examples(brief: Mapping[str, Any], *, official_only: bool) -> list[tuple[str, Mapping[str, Any]]]:
    """Б12's examples that name a domain, as `(host, example)`: the person's first, then the model's."""

    found: list[tuple[str, Mapping[str, Any]]] = []
    seen: set[str] = set()
    examples = [example for example in brief.get("source_examples") or [] if isinstance(example, Mapping)]
    for wanted in ("user", "model"):
        for example in examples:
            if example.get("origin") != wanted:
                continue
            if official_only and (wanted != "user" or example.get("source_type") != "primary_official"):
                continue
            host = normalize_domain(example.get("domain"))
            if host is None or host in seen:
                continue
            seen.add(host)
            found.append((host, example))
    return found


def catalogue_basis(brief: Mapping[str, Any]) -> dict[str, Any]:
    """What a catalogue is built from (R-D21): the sources, the geography, the languages and the breadth of a brief."""

    languages = brief.get("languages") if isinstance(brief.get("languages"), Mapping) else {}
    return {
        "sources": sorted(
            (str(normalize_domain(example.get("domain")) or ""), str(example.get("origin") or ""), str(example.get("source_type") or ""))
            for example in brief.get("source_examples") or []
            if isinstance(example, Mapping) and normalize_domain(example.get("domain"))
        ),
        "geography": sorted(
            (str(place.get("name_ru") or ""), str(place.get("name_en") or ""), str(place.get("level") or ""))
            for place in brief.get("geography") or []
            if isinstance(place, Mapping)
        ),
        "languages": sorted(str(language) for language in (languages or {}).get("allowed") or []),
        "breadth": str(brief.get("expected_breadth") or ""),
    }


def _official(host: str, basis: BriefVersion) -> bool:
    """Whether a site is one of the official sources the person named in the brief in force (`official_sources_only`)."""

    return host in {found for found, _example in _examples(basis.brief, official_only=True)}


# --- the desk -------------------------------------------------------------------------------------


class CatalogDesk:
    """The catalogues of one service: the owner's actions, the window's reading and the job's step.

    `fetcher_factory` makes the fetcher of a pass (`Fetcher.for_service`, its
    index of the registers read then); `planner` and `search_client` are the
    service's. They, the clock and the monotonic clock are the tests' seams.
    """

    def __init__(
        self,
        service: AINewsService,
        *,
        fetcher_factory: Callable[[], Fetcher] | None = None,
        planner: QueryPlanner | None = None,
        search_client: SearchClient | None = None,
        clock: Callable[[], datetime] = utc_now_naive,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.service = service
        self._fetcher_factory = fetcher_factory
        self._planner = planner
        self._search_client = search_client
        self.clock = clock
        self.monotonic = monotonic
        # Owners are taken in turn from a moving start, so one owner's work
        # does not always go first.
        self._turn = 0
        # The builds this process planned, by (owner, topic, build): their
        # model's answer is in the planner's cache, and another attempt asks it
        # for nothing more (G-S2 F-2).
        self._planned: set[tuple[str, str, int]] = set()
        # When the job's step next has something to do, on the monotonic
        # clock. Read once here -- the service is built before any thread
        # runs -- and kept by every pass and every action of an owner: a turn
        # with nothing to do does not wait for `db.lock` (`app/discovery/
        # job.py`), which a long writer holds while the registers that follow
        # the catalogue wait. An idle catalogue looks again every
        # `RESCAN_SECONDS`: a topic approved meanwhile starts its build then.
        self._schedule_lock = threading.Lock()
        self._next_check = self._due()

    def wake(self) -> None:
        """Have the job's next turn look at the catalogues: an owner's action, or a topic newly allowed out."""

        with self._schedule_lock:
            self._next_check = 0.0

    @property
    def db(self):
        return self.service.db

    @property
    def planner(self) -> QueryPlanner:
        return self._planner or self.service.query_planner

    @property
    def search_client(self) -> SearchClient:
        return self._search_client or self.service.search_client

    def _fetcher(self) -> Fetcher:
        return self._fetcher_factory() if self._fetcher_factory is not None else Fetcher.for_service(self.service)

    # --- reading -------------------------------------------------------------------------------

    @staticmethod
    def check_slug(slug: str) -> str:
        """A topic's slug as the routes take it: a rubric's, or the niche's."""

        value = str(slug or "").strip().lower()
        if value != NICHE_SLUG and not SLUG_PATTERN.match(value):
            raise CatalogError("topic slug must be 2 to 40 Latin letters, digits or underscores")
        return value

    def require_topic(self, owner: str, slug: str) -> str:
        """The slug of a topic the owner has a brief for -- any version -- or `catalog not found` (I-D1)."""

        value = self.check_slug(slug)
        with self.db.lock:
            row = self.db.conn.execute(
                "SELECT 1 FROM topic_briefs WHERE account_id = ? AND topic_slug = ? LIMIT 1", (owner, value)
            ).fetchone()
        if row is None:
            raise CatalogError(CATALOG_NOT_FOUND)
        return value

    def rows(self, owner: str, slugs: Sequence[str], *, kind: str | None = None) -> list[CatalogSource]:
        marks = ", ".join("?" for _ in slugs)
        query = f"SELECT * FROM owner_sources WHERE account_id = ? AND topic_slug IN ({marks})"
        params: list[Any] = [owner, *slugs]
        if kind is not None:
            query += " AND kind = ?"
            params.append(kind)
        with self.db.lock:
            found = self.db.conn.execute(query + " ORDER BY id", tuple(params)).fetchall()
        return [CatalogSource.from_row(row) for row in found]

    def _slugs(self, slug: str) -> tuple[str, ...]:
        return (slug,) if slug == NICHE_SLUG else (slug, NICHE_SLUG)

    def excluded_hosts(self, owner: str, slug: str) -> frozenset[str]:
        """The sites the owner excluded from the topic or the whole niche: nothing of them is fetched or kept for it."""

        return frozenset(source.host for source in self.rows(owner, self._slugs(slug), kind=KIND_EXCLUDED))

    def members(self, owner: str, slug: str) -> list[CatalogSource]:
        """The catalogue a topic's run reads (step 2.9): its own sources and the niche's, an excluded site never.

        A feed for those `active`, `site:` for the rest; one row an address,
        the topic's before the niche's. The niche's sources only while the
        niche's own brief may go out (gate Q1): a niche stopped by POL-07 or
        waiting for the administrator feeds no topic -- no feed of it is
        polled, no `site:` names its sites (I-D4; G-S2, finding P-4). Its
        exclusions hold whatever its state: they only take away.
        """

        excluded = self.excluded_hosts(owner, slug)
        slugs = self._slugs(slug) if slug == NICHE_SLUG or self.niche_allowed(owner) else (slug,)
        found: dict[str, CatalogSource] = {}
        for source in self.rows(owner, slugs, kind=KIND_CATALOG):
            if source.state in MEMBER_STATES and not host_matches(source.host, excluded):
                if source.url not in found or found[source.url].niche:
                    found[source.url] = source
        return list(found.values())

    def niche_allowed(self, owner: str) -> bool:
        """Whether the owner's niche may go out now (gate Q1, I-D4): its sources feed its topics only then."""

        return self.service.briefs.query_basis(owner, NICHE_SLUG) is not None

    def build_record(self, owner: str, slug: str) -> BuildRecord | None:
        with self.db.lock:
            row = self.db.conn.execute(
                "SELECT value FROM account_settings WHERE account_id = ? AND key = ?", (owner, SETTING_PREFIX + slug)
            ).fetchone()
        return BuildRecord.from_json(row["value"]) if row is not None else None

    def _store_record(self, owner: str, slug: str, record: BuildRecord, *, actor: str, expected: int | None) -> bool:
        """Write a build's record -- only while the stored one is still build `expected` (`None`: none stored yet)."""

        with self.db.lock:
            try:
                row = self.db.conn.execute(
                    "SELECT value FROM account_settings WHERE account_id = ? AND key = ?", (owner, SETTING_PREFIX + slug)
                ).fetchone()
                current = BuildRecord.from_json(row["value"]) if row is not None else None
                if (current.build if current is not None else None) != expected:
                    return False
                self.db.conn.execute(
                    """
                    INSERT INTO account_settings(account_id, key, value, updated_at, updated_by) VALUES(?, ?, ?, ?, ?)
                    ON CONFLICT(account_id, key) DO UPDATE SET
                      value = excluded.value, updated_at = excluded.updated_at, updated_by = excluded.updated_by
                    """,
                    (owner, SETTING_PREFIX + slug, record.to_json(), self.clock().isoformat(), actor),
                )
                self.db.conn.commit()
            except Exception:
                self.db.conn.rollback()
                raise
        return True

    def state(self, owner: str, slug: str) -> str:
        """How the catalogue stands for the window: `building`, `waiting`, `awaiting`, `ready`, or `none`.

        `building` only while a build is under way: about to start for a topic
        allowed out with no build yet (R-D39: the topic works by search
        meanwhile), its search about to go or out, or a source it brought not
        checked even once. Nothing else is a build (G-S2 P-6): a site waiting
        for its retry, a feed looked for anew, a source the owner added or
        brought back are their rows' business, and the window says them there
        -- a built catalogue stays `ready`. `waiting` -- the build's search
        waits for what its note names, an hour or days, and nothing is
        checked meanwhile. `awaiting` -- the build waits for its owner to
        confirm its price, as the first one does in `live` before it has a
        record at all (R-D48: the owner sees the price before paying it).
        `none` while nothing can be built.
        """

        record = self.build_record(owner, slug)
        if record is not None and record.search == SEARCH_AWAITING:
            return CATALOG_AWAITING
        if record is None:
            if self.service.briefs.query_basis(owner, slug) is None:
                return CATALOG_NONE
            mode = modes.mode_for(self.service, owner)
            if mode == modes.MODE_OFF:
                return CATALOG_NONE
            return CATALOG_AWAITING if mode == modes.MODE_LIVE else CATALOG_BUILDING
        first_check = any(
            source.state in PENDING_STATES and source.checked_at is None and source.origin != ORIGIN_OWNER
            for source in self.rows(owner, (slug,), kind=KIND_CATALOG)
        )
        if first_check:
            return CATALOG_BUILDING
        if record.finished:
            return CATALOG_READY
        return CATALOG_WAITING if record.search == SEARCH_DUE and record.note else CATALOG_BUILDING

    def view(self, owner: str, slug: str) -> CatalogView:
        """The window's catalogue of a topic the owner has (`require_topic` first)."""

        basis = self.service.briefs.query_basis(owner, slug)
        sources = self.rows(owner, (slug,), kind=KIND_CATALOG)
        excluded = self.rows(owner, self._slugs(slug), kind=KIND_EXCLUDED)
        used = limits.used_today(self.db, owner, timezone=self.service.settings.timezone, now=self.clock())
        return CatalogView(
            account_id=owner,
            topic_slug=slug,
            state=self.state(owner, slug),
            allowed=basis is not None,
            official_only=basis is not None and "official_sources_only" in basis.conditions,
            brief_version=basis.version if basis is not None else None,
            build=self.build_record(owner, slug),
            sources=tuple(sources),
            excluded=tuple(excluded),
            additions_used=int(used.get(f"catalog_add:{slug}", 0)),
            additions_limit=int(limits.load_limits(self.db).cap(limits.KIND_CATALOG_ADD, limits.MODE_ALL) or 0),
            rebuild=self.rebuild_offer(owner, slug),
            held=basis is None and self.service.briefs.held(owner, slug) is not None,
            publisher_refused=self._publisher_refused(sources),
        )

    def _publisher_refused(self, sources: Sequence[CatalogSource]) -> frozenset[int]:
        """The sources level S refused that sit on a site its publisher asked to be left out of."""

        refused = [source for source in sources if source.state == STATE_REFUSED and source.error == "excluded_address"]
        if not refused:
            return frozenset()
        refusals = load_manual_sites(self.db, entry_name=PUBLISHER_REFUSAL)
        return frozenset(source.id for source in refused if refusals.excludes(source.url))

    # --- the owner's actions -------------------------------------------------------------------

    def _counted(self, owner: str, slug: str) -> int:
        """Under `db.lock`: the sources counted towards the 40."""

        marks = ", ".join("?" for _ in COUNTED_STATES)
        row = self.db.conn.execute(
            f"SELECT COUNT(*) FROM owner_sources WHERE account_id = ? AND topic_slug = ? AND kind = ? AND state IN ({marks})",
            (owner, slug, KIND_CATALOG, *COUNTED_STATES),
        ).fetchone()
        return int(row[0])

    def _same_address(self, owner: str, slug: str, url: str) -> CatalogSource | None:
        """Under `db.lock`: the source of this address, by either scheme."""

        tail = url.split("://", 1)[1]
        row = self.db.conn.execute(
            "SELECT * FROM owner_sources WHERE account_id = ? AND topic_slug = ? AND kind = ? AND url IN (?, ?)",
            (owner, slug, KIND_CATALOG, f"https://{tail}", f"http://{tail}"),
        ).fetchone()
        return CatalogSource.from_row(row) if row is not None else None

    def _require_v2(self, owner: str) -> None:
        if modes.mode_for(self.service, owner) == modes.MODE_OFF:
            raise modes.DiscoveryOff()

    def add_source(self, owner: str, slug: str, address: str, *, actor: str) -> tuple[CatalogSource, bool]:
        """«Добавить свой»: the owner's address as a candidate of the topic's catalogue. The row, and whether it was new.

        Refused before anything is kept: an address that is not a site's;
        one level S excludes -- a register's site, a platform (Б12: «домен из
        исключённых помечается и не добавляется»); a site the owner excluded
        from the topic or the niche; a full catalogue; the topic's ten
        additions of the day (R-D21). An address the catalogue already has is
        returned as it is; one the owner rejected, or a build superseded,
        comes back as a candidate -- an addition like a new one.
        """

        self._require_v2(owner)
        found = owner_address(address)
        if found is None:
            raise CatalogError(ADDRESS_INVALID)
        url, host = found.url, found.host
        if admit_url(url, load_index(self.db)).blocks:
            raise CatalogError("source is excluded by the topic policy: its site cannot be a source")
        if host_matches(host, self.excluded_hosts(owner, slug)):
            raise CatalogError("site is excluded from this topic or its niche: restore it first")
        now = self.clock()
        with self.db.lock:
            existing = self._same_address(owner, slug, url)
            if existing is not None and existing.state in COUNTED_STATES + (STATE_REFUSED, STATE_UNREACHABLE):
                return existing, False
            if self._counted(owner, slug) >= MAX_SOURCES:
                raise CatalogError(f"catalog is full: {MAX_SOURCES} sources at most")
            reservation = limits.reserve(
                self.db, owner, [limits.Spend(limits.KIND_CATALOG_ADD, topic=slug)], timezone=self.service.settings.timezone, now=now
            )
            try:
                if existing is not None:
                    source = self._revive(existing, now=now, actor=actor, origin=ORIGIN_OWNER, why={"code": ORIGIN_OWNER})
                else:
                    source = self._insert(owner, slug, url, host, origin=ORIGIN_OWNER, why={"code": ORIGIN_OWNER}, now=now, actor=actor)
                if found.feed_url is not None:
                    # The address the owner gave is the first guess of its feed.
                    self.db.conn.execute(
                        "UPDATE owner_sources SET state = ?, feed_url = ?, feed_kind = ? WHERE id = ?",
                        (STATE_PROBING, found.feed_url, FEED_KIND_OWNER, source.id),
                    )
                    self.db.conn.commit()
                    row = self.db.conn.execute("SELECT * FROM owner_sources WHERE id = ?", (source.id,)).fetchone()
                    source = CatalogSource.from_row(row)
            except Exception:
                limits.release(self.db, reservation, now=now)
                raise
        self._journal_addition(source)
        self.wake()
        return source, True

    def reject_source(self, owner: str, slug: str, source_id: int, *, actor: str) -> CatalogSource:
        """«Не подходит»: the source leaves the catalogue for good -- never checked, never brought back by a build."""

        self._require_v2(owner)
        now = self.clock().isoformat()
        with self.db.lock:
            source = self._own_row(owner, slug, source_id, KIND_CATALOG, SOURCE_NOT_FOUND)
            if source.state != STATE_REJECTED:
                self.db.conn.execute(
                    "UPDATE owner_sources SET state = ?, next_check_at = NULL, updated_at = ?, updated_by = ? WHERE id = ?",
                    (STATE_REJECTED, now, actor, source.id),
                )
                self.db.conn.commit()
            row = self.db.conn.execute("SELECT * FROM owner_sources WHERE id = ?", (source.id,)).fetchone()
        return CatalogSource.from_row(row)

    def _own_row(self, owner: str, slug: str, source_id: int, kind: str, missing: str, *, niche: bool = False) -> CatalogSource:
        """Under `db.lock`: a row of the owner's topic -- or of the niche, when `niche` -- else `missing` (I-D1)."""

        slugs = self._slugs(slug) if niche else (slug,)
        marks = ", ".join("?" for _ in slugs)
        row = self.db.conn.execute(
            f"SELECT * FROM owner_sources WHERE id = ? AND account_id = ? AND kind = ? AND topic_slug IN ({marks})",
            (int(source_id), owner, kind, *slugs),
        ).fetchone()
        if row is None:
            raise CatalogError(missing)
        return CatalogSource.from_row(row)

    def exclude_site(self, owner: str, slug: str, address: str, *, niche: bool, actor: str) -> tuple[CatalogSource, int]:
        """«Исключить сайт»: nothing of the site is fetched or kept for the topic -- or for every topic, `niche`.

        The site, never a page of it: the path is dropped. The row's `url` is
        the bare domain, so it never meets the address of a source of the same
        topic under `UNIQUE(account_id, topic_slug, url)`. The catalogue's
        sources on the site leave it (`refused`, `site_excluded`) -- the
        topic's, or every topic's under the niche. The row and how many sources left.
        """

        self._require_v2(owner)
        found = site_address(address)
        if found is None:
            raise CatalogError(ADDRESS_INVALID)
        _url, host = found
        scope = NICHE_SLUG if niche else slug
        now = self.clock()
        stamp = now.isoformat()
        with self.db.lock:
            try:
                row = self.db.conn.execute(
                    "SELECT * FROM owner_sources WHERE account_id = ? AND topic_slug = ? AND kind = ? AND host = ?",
                    (owner, scope, KIND_EXCLUDED, host),
                ).fetchone()
                if row is None:
                    count = self.db.conn.execute(
                        "SELECT COUNT(*) FROM owner_sources WHERE account_id = ? AND topic_slug = ? AND kind = ?",
                        (owner, scope, KIND_EXCLUDED),
                    ).fetchone()[0]
                    if int(count) >= MAX_EXCLUDED:
                        raise CatalogError(f"catalog is full: {MAX_EXCLUDED} excluded sites at most")
                    cursor = self.db.conn.execute(
                        """
                        INSERT INTO owner_sources(
                          account_id, topic_slug, url, host, kind, state, origin, why, added_at, added_by, updated_at, updated_by
                        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            owner, scope, host, host, KIND_EXCLUDED, STATE_EXCLUDED, ORIGIN_OWNER,
                            json.dumps({"code": ORIGIN_OWNER}), stamp, actor, stamp, actor,
                        ),
                    )
                    row = self.db.conn.execute("SELECT * FROM owner_sources WHERE id = ?", (cursor.lastrowid,)).fetchone()
                left = self._leave_for_exclusion(owner, scope, host, stamp, actor)
                self.db.conn.commit()
            except Exception:
                self.db.conn.rollback()
                raise
        # The runs under way lose the site's candidates now, not at their next
        # step: a page of it is never fetched and never cut into a pool after
        # the owner excluded it (G-S2, finding A-4).
        self.service.runs.drop_excluded_site(owner, None if niche else slug, host)
        return CatalogSource.from_row(row), left

    def _leave_for_exclusion(self, owner: str, scope: str, host: str, stamp: str, actor: str) -> int:
        """Under `db.lock`: the sources on an excluded site leave the catalogue -- the topic's, or the owner's every one.

        A source another exclusion already took out is not counted again; one
        refused on other grounds is filed under the exclusion, so cancelling it
        has the source checked anew.
        """

        query = "SELECT id, host, state, error FROM owner_sources WHERE account_id = ? AND kind = ? AND state IN ({})".format(
            ", ".join("?" for _ in CHECKED_STATES)
        )
        params: list[Any] = [owner, KIND_CATALOG, *CHECKED_STATES]
        if scope != NICHE_SLUG:
            query += " AND topic_slug = ?"
            params.append(scope)
        rows = self.db.conn.execute(query, tuple(params)).fetchall()
        ids = [
            int(row["id"])
            for row in rows
            if host_matches(str(row["host"]), (host,)) and not (row["state"] == STATE_REFUSED and row["error"] == ERROR_SITE_EXCLUDED)
        ]
        self.db.conn.executemany(
            "UPDATE owner_sources SET state = ?, error = ?, feed_status = NULL, next_check_at = NULL, failures = 0, "
            "updated_at = ?, updated_by = ? WHERE id = ?",
            [(STATE_REFUSED, ERROR_SITE_EXCLUDED, stamp, actor, row_id) for row_id in ids],
        )
        return len(ids)

    def restore_site(self, owner: str, slug: str, exclusion_id: int, *, actor: str) -> tuple[CatalogSource, int]:
        """The exclusion cancelled (FB-04, FB-07): the row goes, and the sources it took out are checked again now.

        An exclusion of the niche is cancelled from any of its topics. A source
        the other scope still excludes stays out. The removed row, and how many
        sources came back.
        """

        self._require_v2(owner)
        stamp = self.clock().isoformat()
        with self.db.lock:
            try:
                row = self._own_row(owner, slug, exclusion_id, KIND_EXCLUDED, EXCLUDED_NOT_FOUND, niche=True)
                self.db.conn.execute("DELETE FROM owner_sources WHERE id = ?", (row.id,))
                # One site may be excluded from a topic and from the niche at once.
                remaining = [
                    (str(found["host"]), str(found["topic_slug"]))
                    for found in self.db.conn.execute(
                        "SELECT host, topic_slug FROM owner_sources WHERE account_id = ? AND kind = ?", (owner, KIND_EXCLUDED)
                    ).fetchall()
                ]
                query = "SELECT id, host, topic_slug FROM owner_sources WHERE account_id = ? AND kind = ? AND state = ? AND error = ?"
                params: list[Any] = [owner, KIND_CATALOG, STATE_REFUSED, ERROR_SITE_EXCLUDED]
                if not row.niche:
                    query += " AND topic_slug = ?"
                    params.append(row.topic_slug)
                back = []
                for found in self.db.conn.execute(query, tuple(params)).fetchall():
                    host = str(found["host"])
                    if not host_matches(host, (row.host,)):
                        continue
                    still = [other for other, scope in remaining if scope in (NICHE_SLUG, str(found["topic_slug"]))]
                    if host_matches(host, still):
                        continue
                    back.append(int(found["id"]))
                self.db.conn.executemany(
                    "UPDATE owner_sources SET state = ?, error = NULL, failures = 0, next_check_at = ?, updated_at = ?, "
                    "updated_by = ? WHERE id = ?",
                    [(STATE_CANDIDATE, stamp, stamp, actor, row_id) for row_id in back],
                )
                self.db.conn.commit()
            except Exception:
                self.db.conn.rollback()
                raise
        if back:
            self.wake()
        return row, len(back)

    # --- the rebuild ---------------------------------------------------------------------------

    def _owner_pays(self, owner: str) -> bool:
        """Whether the owner's effective mode puts a build on the owner's bill (`live`), not the platform's (plan §2.6)."""

        mode = modes.mode_for(self.service, owner)
        return mode != modes.MODE_OFF and modes.payer_for(self.service, owner, mode) != self.service.admin_account_id

    def rebuild_offer(self, owner: str, slug: str) -> RebuildOffer:
        """Whether a build is offered now (R-D21, R-D48) and its price at most; nothing is reserved.

        The first build of a topic the owner pays for (`live`), and a build
        whose price rose past the confirmed one, wait for the owner's
        confirmation: the offer is theirs, `kind` the build's. The first build
        the platform pays for (the shadow) starts by itself: its price is shown
        all the same, not offered (decision R-D48).
        """

        cap = limits.load_limits(self.db).cap(limits.KIND_CATALOG_REBUILD, limits.MODE_ALL) or 0
        used = int(limits.used_today(self.db, owner, timezone=self.service.settings.timezone, now=self.clock()).get(f"catalog_rebuild:{slug}", 0))

        def refused(reason: str, price: int | None = None, kind: str = BUILD_REBUILD) -> RebuildOffer:
            return RebuildOffer(False, reason, price, used, cap, kind)

        if modes.mode_for(self.service, owner) == modes.MODE_OFF:
            return refused(REBUILD_OFF)
        basis = self.service.briefs.query_basis(owner, slug)
        if basis is None:
            return refused(REBUILD_TOPIC_NOT_ALLOWED)
        record = self.build_record(owner, slug)
        if record is None or record.awaiting_confirmation:
            kind = record.reason if record is not None else BUILD_INITIAL
            official = "official_sources_only" in basis.conditions
            price = 0 if official else self.rebuild_price()
            if price is None:
                return refused(REBUILD_NO_PRICE, kind=kind)
            if record is None and (official or not self._owner_pays(owner)):
                # The job's next turn starts it: nothing to confirm (the platform pays, or nothing is searched).
                return refused(REBUILD_FIRST_PENDING, price, kind)
            if used >= cap:
                return refused(REBUILD_LIMIT, price, kind)
            return RebuildOffer(True, None, price, used, cap, kind)
        if not record.finished:
            return refused(REBUILD_IN_PROGRESS)
        built_for = self.service.briefs.version(owner, slug, record.brief_version)
        if built_for is not None and catalogue_basis(built_for.brief) == catalogue_basis(basis.brief):
            return refused(REBUILD_UNCHANGED)
        official = "official_sources_only" in basis.conditions
        price = 0 if official else self.rebuild_price()
        if price is None:
            return refused(REBUILD_NO_PRICE)
        if used >= cap:
            return refused(REBUILD_LIMIT, price)
        return RebuildOffer(True, None, price, used, cap)

    def rebuild_price(self) -> int | None:
        """What a build's search costs at most, in micro-roubles to the kopeck up: `None` when it cannot be said.

        An upper bound, as the window says «до N ₽» (decision R-D48; G-S2 F-2):
        the largest plan (16 deferred requests), its three Wordstat requests,
        and the plan's model called twice -- an answer and one retry with its
        error, each with the longest answer the planner allows. Each call at
        the dearest of the rates in force from now on: every billing window of
        its pair -- the day of Search API, the weekday peak of DeepSeek, on a
        weekend too, since a build that waits may be charged on a weekday --
        and every rate typed for a later moment. Dollars by the
        administrator's rate (without one the price is not known, U-2).
        """

        now = self.clock()
        settings = self.service.settings
        calls = [
            (UsageRecord(call_id="", kind="", provider=PROVIDER, model=MODEL_ASYNC, status=STATUS_OK, units=PLAN_MAX_QUERIES), 1),
            (UsageRecord(call_id="", kind="", provider=PROVIDER, model=MODEL_WORDSTAT_TOP, status=STATUS_OK, units=WORDSTAT_PER_VERSION), 1),
        ]
        if settings.deepseek_api_key:
            calls.append(
                (
                    UsageRecord(
                        call_id="", kind="", provider="deepseek", model=settings.discovery_llm_model, status=STATUS_OK,
                        input_tokens=PLAN_INPUT_TOKENS, output_tokens=PLAN_MAX_TOKENS,
                    ),
                    PLAN_ATTEMPTS,
                )
            )
        total = 0
        with self.db.lock:
            fx = parse_fx(self.db.read_runtime_setting(BUDGET_FX_SETTING_KEY))
            listed = {provider: self.db.list_usage_rates(provider) for provider in {call.provider for call, _times in calls}}
        for call, times in calls:
            dearest = dearest_cost(call, listed[call.provider], now, fx)
            if dearest is None:
                return None
            total += dearest * times
        return _ceil_kopecks(total)

    def request_rebuild(self, owner: str, slug: str, *, confirmed_micros: int, actor: str) -> BuildRecord:
        """The owner's rebuild at a confirmed price: the brief's examples again now, the search at the next turn.

        Refused while the offer is not (`rebuild_offer`), and when the price
        confirmed is below the one in force -- the rates moved: the window
        shows the new one. Every source is checked again; a source of the brief
        or of the model the brief no longer names is superseded now, one of the
        search when the new search has answered. A build that waits for its
        price -- the first one the owner pays for, or one whose price rose --
        is confirmed instead, through the same call (`_confirm`, R-D48).
        """

        offer = self.rebuild_offer(owner, slug)
        if not offer.available:
            if offer.reason == REBUILD_OFF:
                raise modes.DiscoveryOff()
            if offer.reason == REBUILD_LIMIT:
                cap = offer.limit
                raise limits.SearchLimitReached(f"search limit reached: catalog_rebuild, {cap} a day for topic {slug}")
            raise CatalogError(f"catalog rebuild is unavailable: {offer.reason}")
        assert offer.price_micros is not None
        if confirmed_micros < offer.price_micros:
            raise CatalogError(f"catalog price changed: {offer.price_rub} RUB at most now")
        basis = self.service.briefs.query_basis(owner, slug)
        record = self.build_record(owner, slug)
        if basis is None:
            raise CatalogError(f"catalog rebuild is unavailable: {REBUILD_TOPIC_NOT_ALLOWED}")
        now = self.clock()
        if record is None or record.awaiting_confirmation:
            return self._confirm(owner, slug, basis, record, offer, actor=actor, now=now)
        official = "official_sources_only" in basis.conditions
        fresh = BuildRecord(
            build=record.build + 1,
            reason=BUILD_REBUILD,
            brief_version=basis.version,
            requested_at=now.isoformat(),
            requested_by=actor,
            search=SEARCH_SKIPPED if official else SEARCH_DUE,
            price_micros=offer.price_micros,
            note="official_sources_only" if official else None,
            confirmed_at=now.isoformat(),
        )
        if not self._store_record(owner, slug, fresh, actor=actor, expected=record.build):
            raise CatalogError(f"catalog rebuild is unavailable: {REBUILD_IN_PROGRESS}")
        self._seed(owner, slug, basis, now=now, rebuild=True)
        with self.db.lock:
            marks = ", ".join("?" for _ in CHECKED_STATES)
            # The row's moment moves with it, as every owner's action moves it:
            # a step that read the row before has its write refused
            # (`_write`) instead of putting its own next check over this
            # «now» (G-S2, finding A-6).
            self.db.conn.execute(
                f"UPDATE owner_sources SET next_check_at = ?, brief_version = ?, updated_at = ?, updated_by = ? "
                f"WHERE account_id = ? AND topic_slug = ? AND kind = ? AND state IN ({marks})",
                (now.isoformat(), basis.version, now.isoformat(), actor, owner, slug, KIND_CATALOG, *CHECKED_STATES),
            )
            self.db.conn.commit()
        if official:
            self._finish_build(owner, slug, fresh, now=now)
        self.wake()
        return fresh

    def _confirm(
        self,
        owner: str,
        slug: str,
        basis: BriefVersion,
        record: BuildRecord | None,
        offer: RebuildOffer,
        *,
        actor: str,
        now: datetime,
    ) -> BuildRecord:
        """The owner's confirmation of a build that waits for its price: the first one -- started here when the job has
        not yet -- or one whose price rose. Its search goes at the job's next turn, bound by this price."""

        if record is None:
            record = self._start(owner, slug, basis, Counter()) or self.build_record(owner, slug)
            if record is None:
                raise CatalogError(f"catalog rebuild is unavailable: {REBUILD_IN_PROGRESS}")
        if not record.awaiting_confirmation:
            # The job started it meanwhile -- by itself, the platform paying -- or it needs no search.
            raise CatalogError(f"catalog rebuild is unavailable: {REBUILD_IN_PROGRESS}")
        confirmed = replace(
            record, search=SEARCH_DUE, price_micros=offer.price_micros, confirmed_at=now.isoformat(), requested_by=actor,
            note=None, retry_at=None,
        )
        if not self._store_record(owner, slug, confirmed, actor=actor, expected=record.build):
            raise CatalogError(f"catalog rebuild is unavailable: {REBUILD_IN_PROGRESS}")
        self.wake()
        return confirmed

    # --- rows the machine and the builds write ---------------------------------------------

    def _insert(
        self,
        owner: str,
        slug: str,
        url: str,
        host: str,
        *,
        origin: str,
        why: Mapping[str, Any],
        now: datetime,
        actor: str,
        title: str | None = None,
        tier: int | None = None,
        language: str | None = None,
        brief_version: int | None = None,
    ) -> CatalogSource:
        """Under `db.lock`: a new candidate, due now; committed."""

        stamp = now.isoformat()
        cursor = self.db.conn.execute(
            """
            INSERT INTO owner_sources(
              account_id, topic_slug, url, host, kind, state, origin, title, why, tier, language, brief_version,
              next_check_at, failures, added_at, added_by, updated_at, updated_by
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
            """,
            (
                owner, slug, url, host, KIND_CATALOG, STATE_CANDIDATE, origin, title,
                json.dumps(dict(why), ensure_ascii=False, sort_keys=True), tier, language, brief_version,
                stamp, stamp, actor, stamp, actor,
            ),
        )
        self.db.conn.commit()
        row = self.db.conn.execute("SELECT * FROM owner_sources WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return CatalogSource.from_row(row)

    def _revive(
        self, source: CatalogSource, *, now: datetime, actor: str, origin: str | None = None, why: Mapping[str, Any] | None = None
    ) -> CatalogSource:
        """Under `db.lock`: a row out of the catalogue back as a candidate, due now; committed."""

        stamp = now.isoformat()
        self.db.conn.execute(
            "UPDATE owner_sources SET state = ?, origin = ?, why = ?, error = NULL, failures = 0, feed_url = NULL, "
            "feed_kind = NULL, feed_status = NULL, next_check_at = ?, updated_at = ?, updated_by = ? WHERE id = ?",
            (
                STATE_CANDIDATE, origin or source.origin, json.dumps(dict(why or source.why), ensure_ascii=False, sort_keys=True),
                stamp, stamp, actor, source.id,
            ),
        )
        self.db.conn.commit()
        row = self.db.conn.execute("SELECT * FROM owner_sources WHERE id = ?", (source.id,)).fetchone()
        return CatalogSource.from_row(row)

    def _journal_addition(self, source: CatalogSource) -> None:
        """The row of `fetch_log` an addition leaves: its address, its owner, the way it came in."""

        store = self.service.discovery_store
        if store is None:
            return
        store.log_fetch(
            kind=KIND_CATALOG,
            url_sha256=url_digest(source.url),
            url=source.url,
            outcome="added",
            account_id=source.account_id,
            reason=ORIGIN_CHANNELS.get(source.origin, source.origin),
            now=self.clock(),
        )

    def _add_found(
        self,
        owner: str,
        slug: str,
        url: str,
        host: str,
        *,
        origin: str,
        why: Mapping[str, Any],
        now: datetime,
        title: str | None = None,
        tier: int | None = None,
        language: str | None = None,
        brief_version: int | None = None,
        excluded: frozenset[str] = frozenset(),
        index: PolicyIndex | None = None,
    ) -> str:
        """A build's candidate: added, `kept` (already in), `revived`, `skipped` (out of bounds) or `full`."""

        if host_matches(host, excluded) or (index is not None and admit_url(url, index).blocks):
            return "skipped"
        with self.db.lock:
            existing = self._same_address(owner, slug, url)
            if existing is not None:
                if existing.state != STATE_SUPERSEDED:
                    return "kept"
                if self._counted(owner, slug) >= MAX_SOURCES:
                    return "full"
                source = self._revive(existing, now=now, actor=ACTOR, origin=origin, why=why)
            else:
                if self._counted(owner, slug) >= MAX_SOURCES:
                    return "full"
                source = self._insert(
                    owner, slug, url, host, origin=origin, why=why, now=now, actor=ACTOR, title=title, tier=tier,
                    language=language, brief_version=brief_version,
                )
        self._journal_addition(source)
        return "revived" if existing is not None else "added"

    def _seed(self, owner: str, slug: str, basis: BriefVersion, *, now: datetime, rebuild: bool) -> dict[str, int]:
        """The brief's examples as candidates (Б12); on a rebuild, its old ones the brief no longer names superseded."""

        official = "official_sources_only" in basis.conditions
        examples = _examples(basis.brief, official_only=official)
        excluded = self.excluded_hosts(owner, slug)
        index = load_index(self.db)
        counts: Counter[str] = Counter()
        for host, example in examples:
            origin = ORIGIN_BRIEF if example.get("origin") == "user" else ORIGIN_MODEL
            why = {
                "code": origin,
                "ru": _clip(example.get("why_ru"), WHY_MAX_CHARS),
                "en": _clip(example.get("why_en"), WHY_MAX_CHARS),
            }
            outcome = self._add_found(
                owner, slug, f"https://{host}/", host, origin=origin, why=why, now=now,
                title=_clip(example.get("name"), TITLE_MAX_CHARS), tier=TIERS.get(str(example.get("source_type") or "")),
                brief_version=basis.version, excluded=excluded, index=index,
            )
            counts[outcome] += 1
        if rebuild:
            named = {host for host, _example in examples}
            stamp = now.isoformat()
            with self.db.lock:
                marks = ", ".join("?" for _ in CHECKED_STATES)
                rows = self.db.conn.execute(
                    f"SELECT id, host FROM owner_sources WHERE account_id = ? AND topic_slug = ? AND kind = ? "
                    f"AND origin IN (?, ?) AND state IN ({marks})",
                    (owner, slug, KIND_CATALOG, ORIGIN_BRIEF, ORIGIN_MODEL, *CHECKED_STATES),
                ).fetchall()
                gone = [int(row["id"]) for row in rows if str(row["host"]) not in named]
                self.db.conn.executemany(
                    "UPDATE owner_sources SET state = ?, next_check_at = NULL, updated_at = ?, updated_by = ? WHERE id = ?",
                    [(STATE_SUPERSEDED, stamp, ACTOR, row_id) for row_id in gone],
                )
                self.db.conn.commit()
            counts["superseded"] += len(gone)
        return dict(counts)

    # --- the job's step ----------------------------------------------------------------------

    def run_due(self, deadline: float) -> dict[str, int]:
        """One step of the `discovery` job (priority 5 of plan §2.4): builds, then the machine, within the turn.

        Only for owners whose effective mode is not `off`; nothing at all while
        a mandatory register is stale (I-D11). One owner's failure is logged and
        the others go on; the step then ends with a count of the owners that
        failed, never a word of theirs (I-D12).
        """

        with self._schedule_lock:
            if self.monotonic() < self._next_check:
                return {}
            # An action of an owner during the pass wakes the next turn again.
            self._next_check = math.inf
        report: Counter[str] = Counter()
        failed: set[str] = set()
        try:
            owners = self._owners()
            if not owners:
                return {}
            if self.service.register_freshness.stale():
                report["registers_stale"] += 1
                return dict(report)
            for owner in owners:
                try:
                    self._builds(owner, deadline, report)
                except Exception:
                    logger.exception("catalogue: the builds of an owner failed")
                    failed.add(owner)
            self._checks([owner for owner in owners if owner not in failed], deadline, report, failed)
        finally:
            due = self.monotonic() + FAILED_PASS_SECONDS if failed else self._due()
            with self._schedule_lock:
                self._next_check = min(self._next_check, due)
        if failed:
            raise RuntimeError(f"catalogue: {len(failed)} owner(s) failed")
        return dict(report)

    def _v2_owners(self) -> list[str]:
        """The active accounts whose effective mode is not `off`."""

        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT account_id FROM moderator_accounts WHERE status = 'active' ORDER BY created_at, account_id"
            ).fetchall()
        return [str(row["account_id"]) for row in rows if modes.mode_for(self.service, str(row["account_id"])) != modes.MODE_OFF]

    def _owners(self) -> list[str]:
        """The owners of v2, taken from a moving start."""

        owners = self._v2_owners()
        if not owners:
            return []
        self._turn = (self._turn + 1) % len(owners)
        return owners[self._turn :] + owners[: self._turn]

    def _due(self) -> float:
        """When the job's step next has work, on the monotonic clock: a build to start, search or read, a source due.

        Later than `RESCAN_SECONDS` from now is never waited for: the idle
        catalogue looks again then, for a topic allowed out or an owner put
        in v2 meanwhile.
        """

        now = self.clock()
        moments: list[datetime] = []
        for owner in self._v2_owners():
            for slug in self._build_slugs(owner):
                record = self.build_record(owner, slug)
                if record is None:
                    if self.service.briefs.query_basis(owner, slug) is not None:
                        moments.append(now)
                elif record.search == SEARCH_DUE:
                    moments.append(datetime.fromisoformat(record.retry_at) if record.retry_at else now)
                elif record.search == SEARCH_SENDING:
                    # A search a stopped process left: recovered at once.
                    moments.append(now)
                elif record.search == SEARCH_SENT:
                    moments.append(now + SENT_RECHECK)
            marks = ", ".join("?" for _ in CHECKED_STATES)
            with self.db.lock:
                row = self.db.conn.execute(
                    f"SELECT MIN(next_check_at) FROM owner_sources WHERE account_id = ? AND kind = ? AND state IN ({marks}) "
                    "AND next_check_at IS NOT NULL",
                    (owner, KIND_CATALOG, *CHECKED_STATES),
                ).fetchone()
            if row is not None and row[0]:
                moments.append(datetime.fromisoformat(str(row[0])))
        delay = min(((min(moments) - now).total_seconds() if moments else RESCAN_SECONDS), RESCAN_SECONDS)
        return self.monotonic() + max(delay, 0.0)

    def _build_slugs(self, owner: str) -> list[str]:
        """The owner's topics with a brief in force, and those with a build record of their own."""

        with self.db.lock:
            found = {
                str(row["topic_slug"])
                for row in self.db.conn.execute(
                    "SELECT DISTINCT topic_slug FROM topic_briefs WHERE account_id = ? AND state = 'active'", (owner,)
                ).fetchall()
            }
            found |= {
                str(row["key"])[len(SETTING_PREFIX) :]
                for row in self.db.conn.execute(
                    "SELECT key FROM account_settings WHERE account_id = ? AND substr(key, 1, ?) = ?",
                    (owner, len(SETTING_PREFIX), SETTING_PREFIX),
                ).fetchall()
            }
        return sorted(found)

    def _remaining(self, deadline: float) -> float:
        return deadline - self.monotonic()

    # --- builds ------------------------------------------------------------------------------

    def _builds(self, owner: str, deadline: float, report: Counter[str]) -> None:
        """The owner's topics with a brief in force, and those with a build of their own: started, searched, read, finished."""

        for slug in self._build_slugs(owner):
            basis = self.service.briefs.query_basis(owner, slug)
            record = self.build_record(owner, slug)
            if record is None:
                if basis is None:
                    continue
                record = self._start(owner, slug, basis, report)
                if record is None:
                    continue
            if record.finished:
                continue
            if record.search == SEARCH_SENDING:
                # `_search` runs to its end on this thread: a build still
                # `sending` is one a stopped process left (I-D9).
                record = self._recover(owner, slug, record, report)
            if record.awaiting_confirmation:
                if record.confirmed_at is not None or self._owner_pays(owner):
                    # The owner's word is waited for: nothing of it is paid for meanwhile.
                    continue
                # Nobody confirmed it, and the platform pays now (the owner left `live`): it starts by itself.
                record = replace(record, search=SEARCH_DUE, note=None)
                if not self._store_record(owner, slug, record, actor=ACTOR, expected=record.build):
                    continue
            now = self.clock()
            if record.search == SEARCH_DUE:
                if basis is None or (record.retry_at and record.retry_at > now.isoformat()):
                    continue
                if self._remaining(deadline) < BUILD_MIN_SECONDS:
                    continue
                self._search(owner, slug, basis, record, report)
            elif record.search == SEARCH_SENT:
                self._read_results(owner, slug, record, deadline, report)

    def _start(self, owner: str, slug: str, basis: BriefVersion, report: Counter[str]) -> BuildRecord | None:
        """The first build of a topic whose brief may go out: its record, and the brief's examples as candidates.

        The examples cost nothing and are checked at once. The search waits
        for the owner's confirmation of its price when the owner pays
        (`live`); the platform's starts by itself (decision R-D48).
        """

        now = self.clock()
        official = "official_sources_only" in basis.conditions
        if official:
            search = SEARCH_SKIPPED
        else:
            search = SEARCH_AWAITING if self._owner_pays(owner) else SEARCH_DUE
        record = BuildRecord(
            build=1,
            reason=BUILD_INITIAL,
            brief_version=basis.version,
            requested_at=now.isoformat(),
            requested_by=ACTOR,
            search=search,
            note="official_sources_only" if official else None,
            price_micros=0 if official else self.rebuild_price(),
        )
        if not self._store_record(owner, slug, record, actor=ACTOR, expected=None):
            return None
        counts = self._seed(owner, slug, basis, now=now, rebuild=False)
        report["builds_started"] += 1
        report["seeded"] += counts.get("added", 0) + counts.get("revived", 0)
        if official:
            self._finish_build(owner, slug, record, now=now)
        return record

    def _await_price(self, owner: str, slug: str, record: BuildRecord, note: str | None, report: Counter[str]) -> None:
        """The build waits for the owner to confirm its price: nothing of it is paid for meanwhile (R-D48)."""

        waiting = replace(
            record, search=SEARCH_AWAITING, note=note, retry_at=None, confirmed_at=None, sending_from=None, unit_day=None,
        )
        self._store_record(owner, slug, waiting, actor=ACTOR, expected=record.build)
        report["builds_awaiting"] += 1

    def _wait(self, owner: str, slug: str, record: BuildRecord, note: str, delay: timedelta) -> None:
        """The build's search due again `delay` from now, `note` saying why it waits."""

        moment = self.clock() + delay
        waiting = replace(record, search=SEARCH_DUE, retry_at=moment.isoformat(), note=note, sending_from=None, unit_day=None)
        self._store_record(owner, slug, waiting, actor=ACTOR, expected=record.build)

    def _search(self, owner: str, slug: str, basis: BriefVersion, record: BuildRecord, report: Counter[str]) -> None:
        """The build's paid search: a unit of the topic's builds, the payer's month, the plan, its submission.

        The build is marked `sending` before anything is paid for (I-D9): a
        process that stops from there on -- a deploy's stop does not wait for
        the job's thread -- leaves a build the next process recovers from its
        operations (`_recover`) and never searches again. What the build sent
        is read back from `discovery_operations` -- the rows the client writes
        before a request leaves -- whatever came of the call, so a build is
        never sent twice: a defect half-way through a plan keeps the operations
        it made, and the step reports it.
        """

        mode = modes.mode_for(self.service, owner)
        if mode == modes.MODE_OFF:
            return
        payer = modes.payer_for(self.service, owner, mode)
        owner_pays = payer != self.service.admin_account_id
        if record.confirmed_at is None and owner_pays:
            # The owner pays and has not confirmed a price: nothing is spent before they do (R-D48).
            self._await_price(owner, slug, record, None, report)
            return
        price = self.rebuild_price()
        if record.confirmed_at is not None:
            # A confirmed build never spends past its price (G-S2 F-2): the
            # rates or the dollar may have moved since the confirmation.
            if price is None:
                self._wait(owner, slug, record, NOTE_PRICE_UNKNOWN, BUILD_RETRY)
                report["builds_waiting"] += 1
                return
            if price > (record.price_micros or 0):
                self._await_price(owner, slug, record, NOTE_PRICE_CHANGED, report)
                return
        else:
            # The platform's own build: its price as it starts, shown to the owner.
            record = replace(record, price_micros=price)
        now = self.clock()
        try:
            reservation = limits.reserve(
                self.db, owner, [limits.Spend(limits.KIND_CATALOG_REBUILD, topic=slug)], timezone=self.service.settings.timezone, now=now
            )
        except limits.SearchLimitReached:
            self._wait(owner, slug, record, NOTE_BUILD_LIMIT, BUDGET_RETRY)
            report["builds_waiting"] += 1
            return
        before = self._last_operation()
        key = (owner, slug, record.build)
        # The plan's model is paid for once a build: a later process -- its
        # cache of the answer gone -- plans by the templates (G-S2 F-2).
        use_model = not record.planned or key in self._planned
        marked = replace(
            record, search=SEARCH_SENDING, searched_at=now.isoformat(), sending_from=before, unit_day=reservation.local_day,
            retry_at=None, note=None, planned=True,
        )
        if not self._store_record(owner, slug, marked, actor=ACTOR, expected=record.build):
            # Another build took the topic's record meanwhile: nothing was sent.
            limits.release(self.db, reservation, now=self.clock())
            return
        self._planned.add(key)
        submissions: list[Any] = []
        note: str | None = None
        defect: Exception | None = None
        try:
            with discovery_billing(self.service, owner, payer=payer, budget=True):
                with usage_scope(actor=ACTOR, trigger="catalog"), usage_owner("discovery_catalog", f"{owner}:{slug}"):
                    plan = self.planner.plan(
                        owner, slug, actor=ACTOR, purpose=journal.PURPOSE_CATALOG, payer=payer, budget=False, use_model=use_model
                    )
                    submissions = self.search_client.submit_deferred(
                        plan.search_queries(), plan.search_scope(),
                        on_reserved=lambda reservation: self._note_units(owner, slug, marked, reservation),
                    )
        except BudgetExhausted as exc:
            note = _budget_note(exc)
        except limits.SearchLimitReached:
            note = NOTE_SEARCH_LIMIT
        except (SearchRefused, PlanRefused) as exc:
            note = exc.code
        except modes.DiscoveryOff:
            note = "discovery_off"
        except Exception as exc:  # noqa: BLE001 - recorded first, raised below
            defect = exc
        made = self._operations_since(before, owner, slug)
        # A request that certainly never left is no part of the build's bill.
        paid = [operation for operation, state, reason in made if not (state == "failed" and reason == CODE_NOT_SENT)]
        not_sent = any(submission.outcome == NOT_SENT for submission in submissions)
        if not paid and (note is not None or defect is not None or not_sent):
            # Nothing of the build left: its unit of the day goes back, and it waits.
            limits.release(self.db, reservation, now=self.clock())
            reason = note or ("defect" if defect is not None else CODE_NOT_SENT)
            self._wait(owner, slug, marked, reason, BUDGET_RETRY if reason in _MONEY_NOTES else BUILD_RETRY)
            if defect is not None:
                raise defect
            logger.warning("catalogue: a build of %s/%s waits (%s)", owner, slug, reason)
            report["builds_waiting"] += 1
            return
        searched = replace(
            marked, search=SEARCH_SENT, operations=paid, retry_at=None, note=note, sending_from=None, unit_day=None
        )
        self._store_record(owner, slug, searched, actor=ACTOR, expected=record.build)
        report["searches_sent"] += 1
        report["operations"] += len(paid)
        if defect is not None:
            raise defect
        if not paid:
            # Every query of the plan stopped at a gate: the build has what the brief gave.
            self._finish_build(owner, slug, searched, now=self.clock())

    def _recover(self, owner: str, slug: str, record: BuildRecord, report: Counter[str]) -> BuildRecord:
        """A build a stopped process left `sending`: what it sent is the build's search, and nothing leaves again (I-D9).

        Its operations are the topic's rows of `discovery_operations` after the
        mark -- the client writes each before its request leaves; a row the
        restart left without an id becomes `unknown` at the poll and is billed
        as sent. With none at all nothing left: the unit of the day goes back,
        and the search is due again. The record as it stands after.
        """

        made = self._operations_since(record.sending_from or 0, owner, slug)
        paid = [operation for operation, state, reason in made if not (state == "failed" and reason == CODE_NOT_SENT)]
        logger.warning("catalogue: a build of %s/%s its last process was searching is recovered (I-D9)", owner, slug)
        report["searches_recovered"] += 1
        # The units of the requests it never tried go back (A-7): each request
        # that may leave has its row first, so a unit without a row is one
        # whose request never left.
        untried = max((record.search_units or 0) - len(made), 0)
        if untried and record.search_day:
            limits.release(
                self.db,
                limits.Reservation(
                    account_id=owner, local_day=record.search_day, items=((limits.KIND_SEARCH, limits.MODE_ALL, "", untried),)
                ),
                now=self.clock(),
            )
        if paid:
            after = replace(record, search=SEARCH_SENT, operations=paid, retry_at=None, note=NOTE_RECOVERED)
        else:
            if record.unit_day:
                limits.release(
                    self.db,
                    limits.Reservation(
                        account_id=owner, local_day=record.unit_day,
                        items=((limits.KIND_CATALOG_REBUILD, limits.MODE_ALL, slug, 1),),
                    ),
                    now=self.clock(),
                )
            after = replace(record, search=SEARCH_DUE, retry_at=None, note=NOTE_RECOVERED)
        after = replace(after, sending_from=None, unit_day=None, search_units=None, search_day=None)
        if not self._store_record(owner, slug, after, actor=ACTOR, expected=record.build):
            return self.build_record(owner, slug) or record
        return after

    def _note_units(self, owner: str, slug: str, marked: BuildRecord, reservation: limits.Reservation) -> None:
        """Kept with the build's mark before its first request: the units of the owner's day its requests took (A-7)."""

        taken = sum(n for kind, mode, _topic, n in reservation.items if kind == limits.KIND_SEARCH and mode == limits.MODE_ALL)
        noted = replace(marked, search_units=taken, search_day=reservation.local_day)
        self._store_record(owner, slug, noted, actor=ACTOR, expected=marked.build)

    def _last_operation(self) -> int:
        with self.db.lock:
            return int(self.db.conn.execute("SELECT COALESCE(MAX(id), 0) FROM discovery_operations").fetchone()[0])

    def _operations_since(self, before: int, owner: str, slug: str) -> list[tuple[int, str, str | None]]:
        """The operations of the topic's catalogue the client wrote after `before`: id, state, reason."""

        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT id, state, reason FROM discovery_operations WHERE id > ? AND purpose = ? AND account_id = ? "
                "AND topic_slug = ? ORDER BY id",
                (before, journal.PURPOSE_CATALOG, owner, slug),
            ).fetchall()
        return [(int(row["id"]), str(row["state"]), row["reason"]) for row in rows]

    def _read_results(self, owner: str, slug: str, record: BuildRecord, deadline: float, report: Counter[str]) -> None:
        """The build's operations that are ready: read, tallied by site, closed; the build finished once none is pending."""

        if not record.operations:
            self._finish_build(owner, slug, record, now=self.clock())
            return
        marks = ", ".join("?" for _ in record.operations)
        with self.db.lock:
            states = {
                int(row["id"]): str(row["state"])
                for row in self.db.conn.execute(
                    f"SELECT id, state FROM discovery_operations WHERE id IN ({marks})", tuple(record.operations)
                ).fetchall()
            }
        index = load_index(self.db)
        for operation in record.operations:
            if operation in record.read or states.get(operation) != "ready":
                continue
            if self._remaining(deadline) < BUILD_MIN_SECONDS:
                return
            try:
                results = self.search_client.read_results(operation)
            except SearchRefused as exc:
                # The topic may no longer go out: the client closed it unread (I-D4). No key: it waits.
                states[operation] = "closed" if exc.code == CODE_TOPIC_NOT_ALLOWED else "ready"
                continue
            except SearchFailed as exc:
                logger.warning("catalogue: the results of operation %s are not read now (%s)", operation, exc.code)
                states[operation] = "failed" if exc.code in (CODE_EXPIRED, CODE_UNREADABLE) else "ready"
                continue
            record = replace(record, hosts=tally_results(record.hosts, results, index), read=[*record.read, operation])
            if not self._store_record(owner, slug, record, actor=ACTOR, expected=record.build):
                return
            self.search_client.close(operation)
            states[operation] = "closed"
            report["results_read"] += 1
        pending = [operation for operation in record.operations if states.get(operation) in ("submitting", "submitted", "ready", "late")]
        pending = [operation for operation in pending if operation not in record.read]
        if not pending:
            self._finish_build(owner, slug, record, now=self.clock())

    def _finish_build(self, owner: str, slug: str, record: BuildRecord, *, now: datetime) -> None:
        """The build's sites as candidates, the 40 kept; on a rebuild that got answers, the search's old sources superseded."""

        excluded = self.excluded_hosts(owner, slug)
        index = load_index(self.db)
        basis = self.service.briefs.query_basis(owner, slug)
        added = 0
        chosen = choose_sites(record.hosts) if record.search == SEARCH_SENT else []
        for host, section, entry in chosen:
            url = f"https://{host}/{section}/" if section else f"https://{host}/"
            outcome = self._add_found(
                owner, slug, url, host, origin=ORIGIN_SEARCH,
                why={"code": ORIGIN_SEARCH, "queries": int(entry[0]), "documents": int(entry[1])},
                now=now, language=_language_of(entry), brief_version=basis.version if basis is not None else record.brief_version,
                excluded=excluded, index=index,
            )
            if outcome in ("added", "revived"):
                added += 1
            if outcome == "full":
                break
        if record.reason == BUILD_REBUILD and record.read:
            taken = {(f"https://{host}/{section}/" if section else f"https://{host}/") for host, section, _entry in chosen}
            stamp = now.isoformat()
            with self.db.lock:
                marks = ", ".join("?" for _ in CHECKED_STATES)
                rows = self.db.conn.execute(
                    f"SELECT id, url FROM owner_sources WHERE account_id = ? AND topic_slug = ? AND kind = ? AND origin = ? "
                    f"AND state IN ({marks})",
                    (owner, slug, KIND_CATALOG, ORIGIN_SEARCH, *CHECKED_STATES),
                ).fetchall()
                gone = [int(row["id"]) for row in rows if str(row["url"]).replace("http://", "https://", 1) not in taken]
                self.db.conn.executemany(
                    "UPDATE owner_sources SET state = ?, next_check_at = NULL, updated_at = ?, updated_by = ? WHERE id = ?",
                    [(STATE_SUPERSEDED, stamp, ACTOR, row_id) for row_id in gone],
                )
                self.db.conn.commit()
        finished = replace(
            record, search=SEARCH_DONE if record.search == SEARCH_SENT else record.search, found=added, done_at=now.isoformat()
        )
        self._store_record(owner, slug, finished, actor=ACTOR, expected=record.build)

    # --- the machine ---------------------------------------------------------------------------

    def _checks(self, owners: Sequence[str], deadline: float, report: Counter[str], failed: set[str]) -> None:
        """The sources due, owner by owner in turn, one fetch a step, while a whole fetch fits in the turn."""

        if not owners:
            return
        now = self.clock()
        marks = ", ".join("?" for _ in CHECKED_STATES)
        owner_marks = ", ".join("?" for _ in owners)
        with self.db.lock:
            rows = self.db.conn.execute(
                f"SELECT * FROM owner_sources WHERE kind = ? AND state IN ({marks}) AND next_check_at IS NOT NULL "
                f"AND next_check_at <= ? AND account_id IN ({owner_marks}) ORDER BY next_check_at, id LIMIT ?",
                (KIND_CATALOG, *CHECKED_STATES, now.isoformat(), *owners, DUE_BATCH),
            ).fetchall()
        if not rows:
            return
        queues: dict[str, list[CatalogSource]] = {owner: [] for owner in owners}
        for row in rows:
            queues[str(row["account_id"])].append(CatalogSource.from_row(row))
        fetcher = self._fetcher()
        order = [owner for owner in owners if queues[owner]]
        while order:
            for owner in list(order):
                if self._remaining(deadline) < fetcher.limits.deadline:
                    return
                queue = queues[owner]
                if not queue or owner in failed:
                    order.remove(owner)
                    continue
                source = queue.pop(0)
                try:
                    report[self.step(source, fetcher)] += 1
                except Exception:
                    logger.exception("catalogue: a check of source %s failed", source.id)
                    failed.add(owner)
                    order.remove(owner)

    def _permit(self, owner: str, slug: str) -> Callable[[], str | None]:
        """The run's question before every request (I-D4): the owner in v2, the topic's brief allowed out."""

        def permit() -> str | None:
            if modes.mode_for(self.service, owner) == modes.MODE_OFF:
                return "discovery_off"
            if self.service.briefs.query_basis(owner, slug) is None:
                return "topic_not_allowed"
            return None

        return permit

    def step(self, source: CatalogSource, fetcher: Fetcher) -> str:
        """One step of a source's machine -- one fetch at most -- and its outcome, a code for the report."""

        owner, slug = source.account_id, source.topic_slug
        permit = self._permit(owner, slug)
        basis = self.service.briefs.query_basis(owner, slug)
        if basis is None or permit() is not None:
            # I-D4: no request for a topic that may not go out, or for an owner in `off`.
            return self._write(source, {"next_check_at": (self.clock() + WAIT_TOPIC).isoformat()}, "waiting")
        # The checks that need no request, first and every time.
        decision = admit_url(source.url, fetcher.index)
        if decision.blocks:
            return self._refuse(source, decision.reason or "excluded_address")
        if host_matches(source.host, self.excluded_hosts(owner, slug)):
            return self._refuse(source, ERROR_SITE_EXCLUDED)
        if "official_sources_only" in basis.conditions and not _official(source.host, basis):
            return self._refuse(source, ERROR_NOT_OFFICIAL)
        if source.feed_url and source.state in (STATE_PROBING, STATE_ACTIVE, STATE_FAILING):
            feed_host = host_key(urlsplit(source.feed_url).hostname or "") or ""
            if host_matches(feed_host, self.excluded_hosts(owner, slug)) or (
                "official_sources_only" in basis.conditions and not _official(feed_host, basis)
            ):
                # The feed lives on a site the owner excluded, or an unofficial
                # one: never asked; the source's own site is looked at for
                # another (G-S2, finding N-10).
                return self._next_guess(source)
        scope = FetchScope(
            account_id=owner,
            purpose=journal.PURPOSE_CATALOG,
            channel=journal.CHANNEL_OWNER if source.origin == ORIGIN_OWNER else journal.CHANNEL_CATALOG,
            topic_slug=slug,
            brief_version=basis.version,
        )
        if source.state == STATE_PROBING and source.feed_url:
            return self._try_guess(source, fetcher, scope, permit)
        if source.state in (STATE_ACTIVE, STATE_FAILING) and source.feed_url:
            return self._verify(source, fetcher, scope, permit)
        return self._discover(source, fetcher, scope, permit)

    # --- one step each ---------------------------------------------------------------------------

    def _discover(self, source: CatalogSource, fetcher: Fetcher, scope: FetchScope, permit: Callable[[], str | None]) -> str:
        """The source's page: its feeds, its name, its language; the first guess."""

        try:
            result = fetcher.fetch(source.url, kind=KIND_PROBE, scope=scope, permit=permit)
        except FetchError as error:
            if error.reason in _WAIT_REASONS:
                return self._write(source, {"next_check_at": (self.clock() + WAIT_TOPIC).isoformat()}, "waiting")
            if error.reason in _CLOSED_REASONS or error.reason == REASON_ROBOTS_DISALLOWED:
                return self._refuse(source, error.reason)
            if error.reason in _NOT_THIS_REASONS:
                # A page that is no page -- the site may still have its feeds.
                return self._guess(source, None)
            return self._failed(source, error.reason, give_up=STATE_UNREACHABLE)
        if result.ok:
            text, _encoding = decode_page(result.body, result.charset)
            head = read_head(text, result.final_url or source.url)
            values: dict[str, Any] = {}
            if not source.title and (head.site_name or head.title):
                values["title"] = head.site_name or head.title
            if not source.language and head.language:
                values["language"] = head.language
            first = head.feeds[0] if head.feeds else None
            return self._guess(source, first, values=values, kind=FEED_KIND_ALTERNATE)
        if result.status == 429 or result.status >= 500:
            return self._failed(source, f"http_{result.status}", give_up=STATE_UNREACHABLE)
        # The page is gone or closed (4xx): the typical paths of the site may still answer.
        return self._guess(source, None)

    def _guess(
        self,
        source: CatalogSource,
        address: str | None,
        *,
        values: Mapping[str, Any] | None = None,
        kind: str = FEED_KIND_PATH,
    ) -> str:
        """The row in `probing` with the guess to fetch next -- `address`, else the first typical path -- written now.

        The typical paths are the source's own origin's, as `_next_guess` counts
        them: a site that moved to `www.` answers them with its redirect.
        """

        if address is None:
            origin = _origin(source.url)
            if origin is None:
                return self._no_feed(source)
            address, kind = origin + TYPICAL_PATHS[0], FEED_KIND_PATH
        changes = {
            **(values or {}),
            "state": STATE_PROBING,
            "feed_url": address,
            "feed_kind": kind,
            "failures": 0,
            "error": None,
            "next_check_at": self.clock().isoformat(),
        }
        return self._write(source, changes, STATE_PROBING)

    def _next_guess(self, source: CatalogSource) -> str:
        """After a guess that failed: the next one -- the typical paths, then the news sitemaps -- or no feed at all.

        The owner's own address that is no feed sends the source to its page,
        as any source starts: its announced feeds, then the typical paths.
        """

        if source.feed_kind == FEED_KIND_OWNER:
            changes = {
                "state": STATE_CANDIDATE, "feed_url": None, "feed_kind": None, "failures": 0, "error": None,
                "next_check_at": self.clock().isoformat(),
            }
            return self._write(source, changes, STATE_CANDIDATE)
        current = source.feed_url or ""
        origin = _origin(source.url)
        if origin is None:
            return self._no_feed(source)
        candidates: list[tuple[str, str]] = [(origin + path, FEED_KIND_PATH) for path in TYPICAL_PATHS]
        store = self.service.discovery_store
        robots = store.robots_entry(origin, self.clock()) if store is not None else None
        candidates += [(address, FEED_KIND_SITEMAP) for address in robots_sitemaps(robots.body if robots is not None else None)]
        if source.feed_kind == FEED_KIND_ALTERNATE:
            following = candidates
        else:
            addresses = [address for address, _kind in candidates]
            if current in addresses:
                following = candidates[addresses.index(current) + 1 :]
            else:
                # A sitemap an index named: the last of the guesses.
                following = []
        following = [(address, kind) for address, kind in following if address != current]
        if not following:
            return self._no_feed(source)
        address, kind = following[0]
        changes = {"state": STATE_PROBING, "feed_url": address, "feed_kind": kind, "failures": 0, "error": None}
        changes["next_check_at"] = self.clock().isoformat()
        return self._write(source, changes, STATE_PROBING)

    def _try_guess(self, source: CatalogSource, fetcher: Fetcher, scope: FetchScope, permit: Callable[[], str | None]) -> str:
        """One guess fetched and checked: a fresh feed or news sitemap makes the source `active`."""

        assert source.feed_url is not None
        kind = KIND_SITEMAP if source.feed_kind == FEED_KIND_SITEMAP else KIND_FEED
        try:
            result = fetcher.fetch(source.feed_url, kind=kind, scope=scope, permit=permit)
        except FetchError as error:
            if error.reason in _WAIT_REASONS:
                return self._write(source, {"next_check_at": (self.clock() + WAIT_TOPIC).isoformat()}, "waiting")
            if error.reason in _LEVEL_S_REASONS and admit_url(source.url, fetcher.index).blocks:
                return self._refuse(source, error.reason)
            if error.reason in _CLOSED_REASONS or error.reason in _NOT_THIS_REASONS or error.reason == REASON_ROBOTS_DISALLOWED:
                return self._next_guess(source)
            if source.failures + 1 >= MAX_FAILURES:
                return self._next_guess(source)
            return self._failed(source, error.reason, give_up=STATE_PROBING)
        if not result.ok:
            if (result.status == 429 or result.status >= 500) and source.failures + 1 < MAX_FAILURES:
                return self._failed(source, f"http_{result.status}", give_up=STATE_PROBING)
            return self._next_guess(source)
        now = self.clock()
        if kind == KIND_SITEMAP:
            try:
                sitemap = read_sitemap(result.body, now=now)
            except SitemapError:
                return self._next_guess(source)
            if sitemap.index:
                child = next((address for address in sitemap.children if address != source.feed_url), None)
                if child is None:
                    return self._next_guess(source)
                changes = {"feed_url": child, "feed_kind": FEED_KIND_SITEMAP, "failures": 0, "next_check_at": now.isoformat()}
                return self._write(source, changes, STATE_PROBING)
            if sitemap.newest is not None and sitemap.newest >= now - SITEMAP_FRESH:
                return self._activate(source, source.feed_url, FEED_KIND_SITEMAP, sitemap.newest)
            return self._next_guess(source)
        newest = self._feed_newest(result, fetcher, now)
        if newest is not None and newest >= now - FEED_FRESH:
            return self._activate(source, result.final_url or source.feed_url, source.feed_kind or FEED_KIND_PATH, newest)
        return self._next_guess(source)

    def _feed_newest(self, result: FetchResult, fetcher: Fetcher, now: datetime) -> datetime | None:
        """The newest dated entry of a feed that reads, level S and gate Q8 applied; `None` for none, or for no feed."""

        try:
            parsed = parse_feed(
                result.body, base_url=result.final_url or result.url, index=fetcher.index, gate=MaterialGate(fetcher.index), now=now
            )
        except FeedError:
            return None
        store = self.service.discovery_store
        if store is not None and parsed.materials:
            # Gate Q8 at once (`07` §5.3), as the poller does: what was kept of
            # such a material of the feed's own site goes (G-S2 I-7).
            store.drop_materials(parsed.materials)
        dates = [item.entry.published.at for item in parsed.entries if item.entry.published is not None]
        return max(dates) if dates else None

    def _verify(self, source: CatalogSource, fetcher: Fetcher, scope: FetchScope, permit: Callable[[], str | None]) -> str:
        """The weekly look at a feed in the catalogue: fresh within 14 days, or failing; three failing looks -- its feed looked for anew."""

        assert source.feed_url is not None
        kind = KIND_SITEMAP if source.feed_kind == FEED_KIND_SITEMAP else KIND_FEED
        now = self.clock()
        newest: datetime | None = None
        trouble: str | None = None
        try:
            result = fetcher.fetch(source.feed_url, kind=kind, scope=scope, permit=permit)
        except FetchError as error:
            if error.reason in _WAIT_REASONS:
                return self._write(source, {"next_check_at": (now + WAIT_TOPIC).isoformat()}, "waiting")
            if error.reason in _LEVEL_S_REASONS and admit_url(source.url, fetcher.index).blocks:
                return self._refuse(source, error.reason)
            if error.reason in _CLOSED_REASONS or error.reason in _NOT_THIS_REASONS or error.reason == REASON_ROBOTS_DISALLOWED:
                trouble = FEED_STATUS_BROKEN
            else:
                # No answer: the feed is not judged on one.
                if source.state == STATE_ACTIVE and source.failures + 1 < MAX_FAILURES:
                    return self._failed(source, error.reason, give_up=STATE_ACTIVE)
                trouble = FEED_STATUS_BROKEN
        else:
            if not result.ok:
                trouble = FEED_STATUS_BROKEN
            elif kind == KIND_SITEMAP:
                try:
                    newest = read_sitemap(result.body, now=now).newest
                except SitemapError:
                    trouble = FEED_STATUS_BROKEN
            else:
                newest = self._feed_newest(result, fetcher, now)
                if newest is None:
                    trouble = FEED_STATUS_SILENT
        if trouble is None and newest is not None and newest >= now - FEED_SILENT:
            return self._activate(source, source.feed_url, source.feed_kind or FEED_KIND_PATH, newest)
        status = trouble or FEED_STATUS_SILENT
        failures = source.failures + 1 if source.state == STATE_FAILING else 1
        if failures >= MAX_FAILURES:
            # Its feed has failed three looks a day apart: the site is looked at again for another one.
            changes = {
                "state": STATE_CANDIDATE, "feed_url": None, "feed_kind": None, "feed_status": None, "failures": 0,
                "error": ERROR_FEED_SILENT if status == FEED_STATUS_SILENT else ERROR_FEED_BROKEN,
                "checked_at": now.isoformat(), "next_check_at": now.isoformat(),
            }
            return self._write(source, changes, "rediscover")
        changes = {
            "state": STATE_FAILING,
            "feed_status": status,
            "failures": failures,
            "error": ERROR_FEED_SILENT if status == FEED_STATUS_SILENT else ERROR_FEED_BROKEN,
            "checked_at": now.isoformat(),
            "next_check_at": (now + FAILING_RECHECK).isoformat(),
        }
        return self._write(source, changes, STATE_FAILING)

    # --- transitions ---------------------------------------------------------------------------

    def _activate(self, source: CatalogSource, address: str, kind: str, newest: datetime) -> str:
        now = self.clock()
        changes = {
            "state": STATE_ACTIVE,
            "feed_url": address,
            "feed_kind": kind,
            "feed_status": FEED_STATUS_OK,
            "feed_last_entry_at": newest.isoformat(),
            "failures": 0,
            "error": None,
            "checked_at": now.isoformat(),
            "next_check_at": (now + RECHECK).isoformat(),
        }
        return self._write(source, changes, STATE_ACTIVE)

    def _no_feed(self, source: CatalogSource) -> str:
        now = self.clock()
        changes = {
            "state": STATE_NO_FEED,
            "feed_url": None,
            "feed_kind": None,
            "feed_status": None,
            "failures": 0,
            "error": None,
            "checked_at": now.isoformat(),
            "next_check_at": (now + RECHECK).isoformat(),
        }
        return self._write(source, changes, STATE_NO_FEED)

    def _refuse(self, source: CatalogSource, reason: str) -> str:
        now = self.clock()
        changes = {
            "state": STATE_REFUSED,
            "feed_status": None,
            "failures": 0,
            "error": reason,
            "checked_at": now.isoformat(),
            "next_check_at": (now + RECHECK).isoformat(),
        }
        return self._write(source, changes, STATE_REFUSED)

    def _failed(self, source: CatalogSource, reason: str, *, give_up: str) -> str:
        """No answer: tried again an hour later, then six; the third time the state `give_up` says."""

        now = self.clock()
        failures = source.failures + 1
        if failures >= MAX_FAILURES:
            if give_up == STATE_UNREACHABLE:
                changes = {
                    "state": STATE_UNREACHABLE, "failures": 0, "error": reason, "checked_at": now.isoformat(),
                    "next_check_at": (now + RECHECK).isoformat(),
                }
                return self._write(source, changes, STATE_UNREACHABLE)
            if give_up == STATE_ACTIVE:
                changes = {
                    "state": STATE_FAILING, "feed_status": FEED_STATUS_BROKEN, "failures": 1, "error": reason,
                    "checked_at": now.isoformat(), "next_check_at": (now + FAILING_RECHECK).isoformat(),
                }
                return self._write(source, changes, STATE_FAILING)
        delay = RETRY_AFTER[min(failures - 1, len(RETRY_AFTER) - 1)]
        changes = {"failures": failures, "error": reason, "checked_at": now.isoformat(), "next_check_at": (now + delay).isoformat()}
        return self._write(source, changes, "retry")

    def _write(self, source: CatalogSource, changes: Mapping[str, Any], outcome: str) -> str:
        """The step's changes -- only while the row is as the step read it: an owner's action meanwhile wins."""

        values = {**changes, "updated_at": self.clock().isoformat(), "updated_by": ACTOR}
        assignments = ", ".join(f"{column} = ?" for column in values)
        with self.db.lock:
            cursor = self.db.conn.execute(
                f"UPDATE owner_sources SET {assignments} WHERE id = ? AND state = ? AND updated_at = ?",
                (*values.values(), source.id, source.state, source.updated_at),
            )
            self.db.conn.commit()
        if cursor.rowcount != 1:
            return "changed_meanwhile"
        return outcome
