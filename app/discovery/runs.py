"""The run of a day (step DS-2.9): claimed, submitted, collected and cut into a pool before the draft's window.

`docs/discovery/stage2/plan.md` §2.1, §2.4, §2.5 and §5; ADR-D01 items 2-3,
ADR-D02 items 4-5, ADR-D03 items 4-5; decisions R-D26 and R-D40,
clarifications U-1 and U-14 (change discovery-retrieval-v1). The `discovery`
job drives it (`app/discovery/job.py`) in three steps of a turn, in the order
of the plan's priorities: the cutoffs first, the submissions next, and -- after
the poll of what was paid for -- the fetches, a little of each owner's in turn.

**A run** is one owner's topic of one post date at one version of its brief
and of the policy (`discovery_runs`, `UNIQUE(account_id, post_date,
topic_slug, brief_version, attempt)`); `run_id`, a UUID4, is the only key of
its pool in the search file. The topic is the one the owner's plan gives the
day -- the tick's --, and a run is claimed only while the topic's brief may go
out (gate Q1). The schedule claims attempt 1, once a version: a version saved
during the day is a run of its own; «Искать заново» (step 3.7) is a later
attempt. No runs on Saturday and Sunday (`day_decision`).

**The day of a run** (R-D40, U-1, `99` C4), by the owner's draft window
`G = draft_generation_time(publish_time, DRAFT_LEAD_TIME_HOURS)`, local time,
at the moments of the platform's schedule (`app/discovery/schedule.py`, step
DS-3.9) -- by default:

- the claim from 00:05: the feeds of the catalogue are read all day (plan
  §2.1), and the run is where what they give is kept -- a feed keeps its
  fifty newest entries, a day may have more;
- `site:` to the catalogue's sources the run does not read by a feed at
  `G - 3 h`, out of the draft's window (C4: three a day, ten for a narrow topic);
- the plan of L2 to the deferred search at `S = G - 60 min`, never before 00:05;
- the cutoff at `G - 10 min`: the pool, `ready` or `partial`.

A batch of deferred queries that would leave less than 30 minutes before the
cutoff is not sent (U-1): the run goes by its feeds, and its trace says why. A
day whose cutoff falls at 00:05 or earlier has no run. The mix of the brief
(`channel_mix`) chooses the channels: `feeds` -- no search at all; `search` --
no feed; `both` -- everything; `search_on_shortfall` -- the feeds and `site:`,
the plan's search being the shortfall round of the graded pool (step 3.5,
«The thin day» below).

**The claim.** The owner's effective mode names the payer then (plan §2.6):
the platform in the shadow, the owner in `live`. The payer's month and, for
the platform, its ceiling of the day are checked once, here
(`discovery_billing` with the budget), and the payer and the mode are written
into the run: every later step bills that payer with `budget=False`, whatever
the mode becomes meanwhile (ADR-D02 item 4). A claim the money refuses writes
no row and is asked again ten minutes later.

**The lease and the batches.** A run is worked on under a lease of five
minutes, `lease_until`, renewed by every step; a run another process leased
waits until the lease runs out and is then taken over. Each of the run's two
batches of queries -- the `site:` ones and the plan's -- is marked `sending`
in the run (state `submitting`), with the last operation before it, right
before its queries are handed to the client: a process that finds a batch so
marked, its sender gone, settles it by the operations written after the mark
-- sent, and nothing of it sent again (I-D9 at the level of the run; the
client's rows left without an id become `unknown`) -- or, with none, as a
batch nothing of which left. Nothing of a run is paid for twice across a
restart: the operations it has go on being polled and read. A batch nothing
of which left -- its plan's model refused by `require_billing`, a defect
before the first request, a restart before it -- is due again five minutes
later while U-1 leaves room (`batch_retry`), and so is the rest of a batch
the breaker, the cloud's hour, a refusal of `require_billing` or a 429/5xx of
the provider held back: then only what did not leave goes (`_unsent`). A
batch is never counted sent without a request (`batch_ops`).

**Before each step** (I-D4) the topic is asked again: its version in force must
still be the run's, under the run's policy. A topic that may no longer go out
fails the run at once -- its operations not done are polled only to be closed,
the ready ones closed unread -- and nothing more is asked of the outside for
it; the fetcher asks the same before every request. An owner in `off` pauses
the run: no paid step and no fetch while it lasts, and a run still paused at
its cutoff fails. Registers older than 72 hours (I-D11): no search, no fetch,
no feed; the run waits, and is `partial` if its cutoff comes first.

**Before each paid step** -- a plan, a batch -- the run's ceilings
(`limits.check_run_caps`, I-D3): 15 ₽ a run in the shadow, the owner's month in
`live` (U-14), the platform's day whenever the platform pays. A ceiling reached
skips what is left to pay for; the free work goes on and the run is `partial`.
The `site:` batch plans with the catalogue's sites as the main batch does, so
the plan of the version -- its model's answer is kept in memory -- is one.

**What a run collects** -- rows of `candidates` in the search file: the lead,
at most 600 characters (R-D29); the date and where it came from; the channel
in the words of `app/discovery/journal.py`; the kept text by its `TextRef` in
`features`; its vector, grade and story (`app/discovery/scoring.py`, step
DS-3.3). The sources: the results of
the run's ready operations (gate Q6 is the client's), then closed; the entries
of the last 72 hours of its catalogue's feeds -- polled for every subscriber at
once through the shared cache, every half hour; then the pages -- fetched
through level S and `robots.txt`, extracted through gate Q8 and level M, their
texts kept by R-D7 --, 80 pages of search results and 40 of feed entries a run
at most, a few at a time, owner after owner.

**Level M** (step DS-3.4, `MaterialGate.level_m`) reads every candidate as it
comes in -- a search result by its title and snippet, a feed entry by its
title, summary and the full text its feed carried --, every page as it is
extracted, and every candidate once more at the cutoff, by the registers of
that moment. A material it finds the forbidden thing never becomes a
candidate, or stops being one, with nothing of it kept; the categories it
touches («О-…») and a name that calls for a mark (`label_needed`) are the
candidate's flags, the priors the model's grade only adds to; `features.m`
keeps the codes of every category its dictionaries recognised -- what decides
whether it may pass ungraded. The run counts what level M and gate Q8 took
out, by the category, in `counters_json.material` -- codes and numbers, never
a word of a material. A site the owner excluded is no candidate,
nor -- under the approval condition `official_sources_only`, executed at level
S (`07` §1.4) -- a site that is not one of the brief's official sources; a
news sitemap of the catalogue is searched with `site:` until its entries are
read (wave 3). Nothing of it reaches the main database (I-D7): the run's row
keeps codes and numbers (I-D12).

**The ranking** (step DS-3.3, `app/discovery/scoring.py`) works inside the
same slices: the vectors of what came in, the order of the pages by the
formula -- so the budget of pages goes on the best --, and from the moment the
plan's search is read, or 25 minutes before the cutoff at the latest, the
grades of the model, a packet a slice (`grading_open`).

**The cutoff** -- the operations not done are `late` (polled until done and
closed, never read), the ready ones not read are closed; the pool is ranked --
the stories, the gate and the formula, MMR, the quota (`RunScoring.rank`): the
issue first, then what ranks under it --, written to the search file and
committed, and only then is the run `ready` or `partial` in the main database
(ADR-D03 item 4). `partial`: an operation late, unread or lost; a batch the
money, the registers or the day's limits stopped; pages left inside the
budget; the ranking without its vectors or its grades, or stopped by a
ceiling -- every reason in `counters_json.reasons`, the first one the run's
`reason`. A reader trusts the main database: `pool_for` hands a pool out
only after the check of its run and owner (`read_pool`), and a run `ready`
without its pool reads as none -- the owner's fallback.

**The thin day** (step DS-3.5, `99` C8, `05` §3.6). A day whose issue is
short of k climbs a ladder, and every rung leaves its code in
`counters_json.ladder` (the moments in the trace):
1. `pool` -- the pool the day accumulated (the feeds all day, the plan's
   search in `both`, `site:`): `enough` or `short` of k suitable stories by the
   profile's window;
2. `round` -- in `search_on_shortfall` only, the plan's search held at the
   claim is the shortfall round (`_shortfall_round`): judged once from `S` on,
   when the grades of the top K are in, at the latest `ROUND_LAST_CALL` before
   U-1 closes; short, it is sent as every batch is -- the run's ceilings, the
   owner's day, the registers, I-D9, the run's payer -- with a window of two
   weeks, a page's date within the run's window for what it brings, and a
   packet of grades of its own; judged later than U-1 allows, it is `late`;
   other mixes: `not_in_mix`;
3. `site` -- the day's `site:` batch, three hours before the draft's window,
   as it went;
4. `window` -- at the cutoff, the issue ranked again over 72 hours for this run
   alone, and kept when it holds more (`extended`; `no_gain`, `widest`);
5. `outcome` -- `full` at k, `short` from three, an issue of what there is with
   the numbers of the banner («нашлось N из K»: `found`, `k`); `thin` below
   three -- the trace says `thin_day`.

**The contract of a thin day** (steps 3.6b and 3.7 read it). The run's state is
its work's -- `ready` or `partial` as above, never moved by the outcome -- and
its pool is written and handed out as any: `pooled` gives the pool with its
run (`PooledDay.thin_day`, `PooledDay.issue`, the rest in `run.ladder`). A
thin day's draft is not written by the tick: the day waits for the
moderator's «Собрать всё равно» (the issue as it is) or «Искать заново» (a
later attempt, its own run and ladder). A run whose ranking failed on a defect
has no issue: its day is thin, its window not tried.

**The later attempts of a day** (step DS-3.7) are runs of their own, with
their own ladder, claimed by the owner in `live` and paid by them, their month
checked at the claim (`_claim_manual`, `attempt` the next of the topic's
version, `trigger` saying whose):
- «Искать заново» (M5, `search_again`) -- the day's run once more, its moments
  counted from the click as the schedule counts them from `G`: the plan's
  search at once, the cutoff `submit_min - cutoff_min` later, its own `G`
  `cutoff_min` after that, which the tick waits for (step DS-3.6b). The day's
  `site:` went with the first attempt (`99` C4: three a day) and is not sent
  again. The job works it as any run;
- the top-up of «Собрать черновик дня» without a pool (R-D13, `top_up`): at
  most five queries of the plan, synchronous, on the request's thread before
  the generation's lock; their results through level S and level M, the
  vectors and the grades of the ranking within two minutes, then the cutoff at
  once -- a pool like any other, never a page fetched. The job leaves such a
  run to its thread (`fetches`, `submissions`) and only cuts one a stopped
  process left behind, at its cutoff fifteen minutes on.

**Isolation** (plan §2.4): one run's or owner's failure is logged and the
others go on; the step ends with a count, never a word of theirs (I-D12). The
network goes with no lock held (I-D2): the fetcher, the extractor and the
search client refuse otherwise, and the rows are written one statement at a
time, one file's lock after the other.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from datetime import time as day_time
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from app.budget import BudgetExhausted
from app.calendar_logic import day_decision, draft_generation_time
from app.discovery import limits, modes
from app.discovery.brief import MIX_BOTH, MIX_SHORTFALL, BriefVersion, normalize_domain
from app.discovery.catalog import FEED_KIND_SITEMAP, STATE_ACTIVE, STATE_FAILING, CatalogSource, host_matches
from app.discovery.extract import (
    DATE_FEED,
    STATUS_DEFERRED,
    STATUS_DROPPED,
    STATUS_NO_TEXT,
    STATUS_TEXT,
    STATUS_TITLE_ONLY,
    Extraction,
    Extractor,
    PageDate,
    PageJob,
    clean_text,
    journal_material,
    pool_lead,
    text_language,
    url_date,
)
from app.discovery.feeds import POLL_SKIPPED, FeedEntry, FeedPoller, FeedSubscription, host_of
from app.discovery.fetcher import (
    KIND_PAGE,
    POLICY_REASONS,
    REASON_REGISTERS_STALE,
    REASON_ROBOTS_DISALLOWED,
    REASON_TOPIC,
    Fetcher,
    FetchError,
    FetchScope,
)
from app.discovery.journal import (
    CHANNEL_FEED,
    CHANNEL_SEARCH,
    CHANNEL_SEARCH_DEFERRED,
    KIND_QUERY,
    OUTCOME_BLOCKED,
    OUTCOME_SENT,
    PURPOSE_RUN,
)
from app.discovery.llm_client import DiscoveryChat
from app.discovery.paid import BillingRefused, discovery_billing
from app.discovery.planner import (
    REFUSED_HELD_FOR_REVIEW,
    REFUSED_NOT_ALLOWED,
    REFUSED_STALE_VERSION,
    PlanRefused,
    QueryPlanner,
)
from app.discovery.policy.gates import BLOCK, GateDecision
from app.discovery.policy.index import PolicyIndex, host_key, load_index
from app.discovery.policy.material_level import Q8, REASON_DICTIONARY, REASON_GRADE, M, MaterialGate
from app.discovery.policy.source_level import admit_url
from app.discovery.ranking import (
    DEFAULT_SOURCES,
    OUTCOME_THIN,
    POOL_ENOUGH,
    POOL_SHORT,
    ROUND_DUE,
    ROUND_LATE,
    ROUND_NOT_IN_MIX,
    ROUND_NOT_NEEDED,
    ROUND_NOT_SENT,
    ROUND_SENT,
    ROUND_SKIPPED,
    ROUND_UNDECIDED,
    THIN_FLOOR,
    WINDOW_EXTENDED,
    WINDOW_NOT_TRIED,
    Selection,
    forbidden_code,
    load_params,
)
from app.discovery.schedule import DEFAULT_SCHEDULE, DaySchedule, load_schedule
from app.discovery.scoring import POOL_ISSUE, Ranked, RunScoring
from app.discovery.search_client import (
    CODE_BILLING_REFUSED,
    CODE_BREAKER_OPEN,
    CODE_HOURLY_LIMIT,
    CODE_LATE,
    CODE_NOT_CONFIGURED,
    CODE_TOPIC_NOT_ALLOWED,
    FAILED,
    NOT_SENT,
    PERIOD_2_WEEKS,
    SUBMITTED,
    UNKNOWN,
    SearchClient,
    SearchDocument,
    SearchFailed,
    SearchQuery,
    SearchRefused,
)
from app.discovery.store import POOL_STATES, PoolEntry, StoreMissing, TextRef, commit_pool, read_pool, url_digest
from app.time_utils import utc_now_naive
from app.usage_tracking import usage_owner, usage_scope

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.discovery.catalog import CatalogDesk
    from app.discovery.embeddings import EmbeddingClient
    from app.discovery.store import DiscoveryStore
    from app.service import AINewsService

logger = logging.getLogger(__name__)

# Who the ledger and the journals name for the steps of a run.
ACTOR = "system:discovery-run"
TRIGGER = "discovery_run"

# The machine of a run (`discovery_runs.state`). `collecting` -- claimed, its
# batches due or sent, its results, feeds and pages read; `submitting` -- a
# batch on its way out; `ready` and `partial` -- cut, the pool in the search
# file (the states `store.POOL_STATES` hands a pool out under); `failed` -- no
# pool: its topic may no longer go out, its owner was off at the cutoff, there
# is no search file.
STATE_COLLECTING = "collecting"
STATE_SUBMITTING = "submitting"
STATE_READY = "ready"
STATE_PARTIAL = "partial"
STATE_FAILED = "failed"
ACTIVE_STATES = (STATE_COLLECTING, STATE_SUBMITTING)
FINAL_STATES = (STATE_READY, STATE_PARTIAL, STATE_FAILED)

# A run's two batches of deferred queries, and what became of each
# (`counters_json["batches"]`): `none` -- the run sends no such batch, the
# trace says why; `due` -- not yet; `sending` -- marked before its first
# request; `sent` -- gone, all or some of it; `skipped` -- a ceiling, the
# registers, the day's limits or a refusal stopped it, the trace says which.
BATCH_SITE = "site"
BATCH_SEARCH = "search"
BATCHES = (BATCH_SEARCH, BATCH_SITE)
BATCH_NONE = "none"
BATCH_DUE = "due"
BATCH_SENDING = "sending"
BATCH_SENT = "sent"
BATCH_SKIPPED = "skipped"
# A batch nothing of which left goes back to `due` and is tried again this
# much later, while U-1 leaves room (`counters_json["batch_retry"]`).
BATCH_RETRY = timedelta(minutes=5)
# What became of a request that may have reached the provider: its operation
# is the batch's request (`Submission.outcome`).
_LEFT = (SUBMITTED, UNKNOWN, FAILED)
# A request worth one more attempt of its batch (F-4): one the breaker, the
# cloud's hour or `require_billing` held back, or whose connection never
# opened -- it never left --, and one the provider turned away with a status
# worth a retry, which bills nothing.
_AGAIN_CODES = frozenset({CODE_BREAKER_OPEN, CODE_HOURLY_LIMIT, CODE_BILLING_REFUSED, "not_sent"})
_AGAIN_STATUSES = (408, 425, 429, 500, 502, 503, 504)


def _again(submission: Any) -> bool:
    if submission.outcome == NOT_SENT:
        return submission.code in _AGAIN_CODES
    return submission.outcome == FAILED and submission.code in {f"http_{status}" for status in _AGAIN_STATUSES}

# The day (R-D40, U-1, `99` C4): `S`, the cutoff and `site:` are the
# platform's schedule (`app/discovery/schedule.py`), read at the claim.
EARLIEST = day_time(0, 5)
MIN_SEARCH_WINDOW = timedelta(minutes=30)
# The lease of a run, renewed by every step; a claim the money refused is
# asked again this much later; an idle job looks again this often.
LEASE = timedelta(minutes=5)
CLAIM_RETRY = timedelta(minutes=10)
RESCAN_SECONDS = 300.0

# What a run collects. Entries older than this are no candidates; the pool
# keeps the 72 hours of the last step of the thin day's ladder (`99` C8), and
# the window of a post is the ranking's (wave 3).
INTAKE_WINDOW = timedelta(hours=72)
MAX_CANDIDATES = 400
# The pages a run fetches, by channel: the search's own results are kept a
# place of their own -- they come at `S`, hours after the feeds began.
PAGE_BUDGET: Mapping[str, int] = {CHANNEL_SEARCH: 80, CHANNEL_FEED: 40}
PAGES_PER_SLICE = 4
FEED_POLL_EVERY = timedelta(minutes=30)
# One owner's slice of a turn's fetches: at most about one fetch of ten
# seconds, then the next owner (risk R15: nobody's cutoff waits for it).
SLICE_SECONDS = 12.0
TRACE_MAX = 40

# The text of a candidate (`candidates.text_status`) beside the extractor's:
# its page not fetched yet, or never -- the budget or the cutoff came first.
TEXT_PENDING = "pending"
TEXT_NOT_FETCHED = "not_fetched"

# Codes: the run's `reason`, its trace, the step's report -- never a query, a
# brief or an address (I-D12).
CODE_STORE_MISSING = "store_missing"
CODE_DISCOVERY_OFF = "discovery_off"
CODE_BRIEF_CHANGED = "brief_changed"
CODE_POLICY_CHANGED = "policy_changed"
CODE_REGISTERS_STALE = "registers_stale"
CODE_EARLY_WINDOW = "early_window"
CODE_FEEDS_ONLY = "feeds_only"
# `search_on_shortfall`: the plan's search is held for the shortfall round, which
# the graded pool decides (step DS-3.5).
CODE_SHORTFALL_ROUND = "shortfall_round_held"
CODE_NO_SITES = "no_sites"
CODE_NO_QUERIES = "no_queries"
CODE_SEARCH_LIMIT = "search_limit"
CODE_NOT_SENT = "not_sent"
CODE_RECOVERED = "submission_recovered"
CODE_LATE_OPERATIONS = "late_operations"
CODE_LOST_OPERATIONS = "lost_operations"
CODE_PAGES_PENDING = "pages_pending"
# The cutoff's ranking failed on a defect: the pool goes in the order of the
# run's material -- a text first, the newest first -- and the run is `partial`.
CODE_RANKING_FAILED = "ranking_failed"
# The thin day's ladder (`99` C8, step DS-3.5), in the trace: the round judged
# due, not needed or too late for U-1; the window widened to 72 hours; the day
# thin -- fewer than three suitable at the cutoff.
CODE_ROUND_DUE = "shortfall_round"
CODE_ROUND_NOT_NEEDED = "shortfall_round_not_needed"
CODE_ROUND_LATE = "shortfall_round_late"
CODE_WINDOW_EXTENDED = "window_extended"
CODE_THIN_DAY = "thin_day"
# The round is judged once the grades of the top K are in -- and at the latest
# this long before U-1 closes, whatever the grading still owes.
ROUND_LAST_CALL = timedelta(minutes=5)
# Who took a material out of the run (`counters_json.material`): gate Q8 at its
# page, beside level M's `dictionary` and `grade` (step DS-3.4). Per category.
MATERIAL_Q8 = "q8"
# The grading opens this long before the cutoff at the latest (the window
# `G - 55 ... G - 10` of plan §5): room for the packets of K = 40, their
# repeats and the reverse pass, a packet a slice, beside the pages.
GRADE_LEAD = timedelta(minutes=25)
# What a refused plan or batch says of the topic: the run is over (I-D4).
TOPIC_CODES = frozenset({CODE_TOPIC_NOT_ALLOWED, REFUSED_NOT_ALLOWED, REFUSED_STALE_VERSION, REFUSED_HELD_FOR_REVIEW})

# Who claimed a run (`discovery_runs.trigger`): the schedule's day, the
# moderator's «Искать заново», the top-up of «Собрать черновик дня» without a
# pool (step DS-3.7).
TRIGGER_SCHEDULE = "schedule"
TRIGGER_SEARCH_AGAIN = "search_again"
TRIGGER_TOP_UP = "top_up"
# A later attempt sends no `site:`: the day's went with its first (`99` C4).
CODE_SITE_DONE = "site_done"
# The top-up (R-D13): at most five synchronous queries of the plan, a page of
# twenty groups each -- the best of each, ranked within two minutes -- and the
# cutoff a stopped process leaves for the job, fifteen minutes on.
CODE_TOP_UP = "top_up"
CODE_NO_RESULTS = "no_results"
TOP_UP_QUERIES = 5
TOP_UP_GROUPS = 20
TOP_UP_CUTOFF = timedelta(minutes=15)
TOP_UP_SECONDS = 120.0
# A refusal after which no query of the top-up is worth sending.
_TOP_UP_STOP = frozenset(
    {CODE_NOT_CONFIGURED, CODE_REGISTERS_STALE, CODE_BREAKER_OPEN, CODE_HOURLY_LIMIT, CODE_BILLING_REFUSED, *TOPIC_CODES}
)


@dataclass(frozen=True, slots=True)
class DayMoments:
    """The moments of an owner's run on a post date, naive UTC: the claim, `site:`, `S`, the cutoff, `G`."""

    post_date: date
    start_at: datetime
    site_at: datetime
    submit_at: datetime
    cutoff_at: datetime
    generate_at: datetime


def day_moments(
    post_date: date, generation_time: day_time, timezone: str, schedule: DaySchedule = DEFAULT_SCHEDULE
) -> DayMoments | None:
    """The day of a run by its draft window `G` (local), or `None` when its cutoff falls at 00:05 or before."""

    zone = ZoneInfo(timezone)

    def utc(moment: datetime) -> datetime:
        return moment.astimezone(UTC).replace(tzinfo=None)

    generate = datetime.combine(post_date, generation_time, tzinfo=zone)
    earliest = datetime.combine(post_date, EARLIEST, tzinfo=zone)
    submit = max(generate - schedule.submit_lead, earliest)
    cutoff = generate - schedule.cutoff_lead
    if cutoff <= earliest:
        return None
    site = min(max(generate - schedule.site_lead, earliest), submit)
    return DayMoments(post_date, utc(earliest), utc(site), utc(submit), utc(cutoff), utc(generate))


@dataclass(frozen=True, slots=True)
class DayRun:
    """One row of `discovery_runs`, as the run's steps read it."""

    id: int
    run_id: str
    account_id: str
    payer: str
    mode: str
    post_date: str
    topic_slug: str
    brief_version: int
    policy_version: int
    attempt: int
    state: str
    submit_at: datetime | None
    cutoff_at: datetime | None
    generate_at: datetime | None
    lease_until: str | None
    params: Mapping[str, Any]
    counters: Mapping[str, Any]
    trace: tuple[Mapping[str, Any], ...]
    reason: str | None
    trigger: str = TRIGGER_SCHEDULE

    @classmethod
    def from_row(cls, row: Any) -> DayRun:
        def moment(value: Any) -> datetime | None:
            return datetime.fromisoformat(str(value)) if value else None

        return cls(
            id=int(row["id"]),
            run_id=str(row["run_id"]),
            account_id=str(row["account_id"]),
            payer=str(row["payer_account_id"]),
            mode=str(row["mode"]),
            post_date=str(row["post_date"]),
            topic_slug=str(row["topic_slug"]),
            brief_version=int(row["brief_version"]),
            policy_version=int(row["policy_version"]),
            attempt=int(row["attempt"]),
            state=str(row["state"]),
            submit_at=moment(row["submit_at"]),
            cutoff_at=moment(row["cutoff_at"]),
            generate_at=moment(row["generate_at"]),
            lease_until=row["lease_until"],
            params=_object(row["params_json"]),
            counters=_object(row["counters_json"]),
            trace=tuple(entry for entry in _list(row["trace_json"]) if isinstance(entry, dict)),
            reason=row["reason"],
            trigger=str(row["trigger"] or TRIGGER_SCHEDULE),
        )

    def batch(self, name: str) -> str:
        batches = self.counters.get("batches")
        value = batches.get(name) if isinstance(batches, Mapping) else None
        return str(value) if value else BATCH_NONE

    def retry_due(self, name: str, now: datetime) -> bool:
        """Whether a batch that went back to `due` may be tried again: its `retry_at` has come, or it has none."""

        retries = self.counters.get("batch_retry")
        value = retries.get(name) if isinstance(retries, Mapping) else None
        moment = _moment(value) if isinstance(value, str) else None
        return moment is None or moment <= now

    @property
    def site_at(self) -> datetime | None:
        value = self.params.get("site_at")
        return datetime.fromisoformat(value) if isinstance(value, str) else None

    @property
    def feeds(self) -> bool:
        return bool(self.params.get("feeds"))

    def pages(self, channel: str) -> int:
        pages = self.counters.get("pages")
        return int(pages.get(channel, 0)) if isinstance(pages, Mapping) else 0

    def codes(self) -> list[str]:
        return [str(entry["code"]) for entry in self.trace if entry.get("code")]

    @property
    def ladder(self) -> Mapping[str, Any]:
        """The thin day's rungs as the run climbed them (`counters_json.ladder`, step DS-3.5): codes and numbers."""

        value = self.counters.get("ladder")
        return value if isinstance(value, Mapping) else {}

    @property
    def thin_day(self) -> bool:
        """Fewer than three suitable stories at the cutoff: the day's draft waits for the moderator (`99` C8)."""

        return self.ladder.get("outcome") == OUTCOME_THIN


@dataclass(frozen=True, slots=True)
class PooledDay:
    """A pool and the run it is of, read together: what the tick of `live` and the desk's buttons work from.

    `issue` -- the pool's issue in its slots, the lead first; `thin_day` -- the
    run's mark that the draft is not to be written by itself (steps 3.6b, 3.7).
    """

    run: DayRun
    entries: list[PoolEntry]

    @property
    def thin_day(self) -> bool:
        return self.run.thin_day

    @property
    def issue(self) -> list[PoolEntry]:
        return [entry for entry in self.entries if entry.features.get("pool") == POOL_ISSUE]


def _object(text: Any) -> dict[str, Any]:
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _list(text: Any) -> list[Any]:
    try:
        value = json.loads(text or "[]")
    except ValueError:
        return []
    return value if isinstance(value, list) else []


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _material_counts(counters: Mapping[str, Any]) -> dict[str, dict[str, int]]:
    """`counters_json.material` as written: by who took the materials out, by category, how many."""

    found = counters.get("material")
    if not isinstance(found, Mapping):
        return {}
    return {
        str(by): {str(code): int(count) for code, count in value.items() if isinstance(count, int) and not isinstance(count, bool)}
        for by, value in found.items()
        if isinstance(value, Mapping)
    }


def candidate_id(url: str) -> str:
    """A candidate's key in its run: its address's hash, so one address is one candidate whichever way it came."""

    return url_digest(url)[:32]


def _host(url: str) -> str:
    """A candidate's host as level S and the owner's exclusions read it (`host_key`): ASCII, no `www.`, no final dot.

    Raw, `пример.рф` and `excluded.example.` missed an exclusion stored as
    `xn--e1afmkfd.xn--p1ai` and `excluded.example`, while the fetcher opened
    the same site (G-S2, finding N-3). `""` for what is no domain -- an IP
    address, which level S refuses anyway.
    """

    return host_of(url) or ""


def _addresses(entry: PoolEntry) -> list[str]:
    """Every address a candidate stands for: its own, and where its fetch ended -- a redirect -- or its page's canonical."""

    found = [entry.url]
    for name in ("final_url", "canonical"):
        value = entry.features.get(name)
        if isinstance(value, str) and value and value not in found:
            found.append(value)
    return found


def _feed_date(entry: PoolEntry) -> PageDate | None:
    """The date a feed entry came with, the last link of the page's chain (`04` §3.2): a moment, or a day."""

    if entry.date_source != DATE_FEED or not entry.published_at:
        return None
    try:
        return PageDate(datetime.fromisoformat(entry.published_at), "T" in entry.published_at, DATE_FEED)
    except ValueError:
        return None


def text_ref_of(entry: PoolEntry) -> TextRef | None:
    """Where a candidate's full text is kept, while R-D7 keeps it (`DiscoveryStore.read_text`): the author's lead of step 3.6b."""

    value = entry.features.get("text")
    if isinstance(value, list) and len(value) == 4:
        try:
            return TextRef(str(value[0]), str(value[1]), int(value[2]), str(value[3]))
        except (TypeError, ValueError):
            return None
    return None


def _ref_json(ref: TextRef) -> list[Any]:
    return [ref.url_sha256, ref.fetched_on, ref.chars, ref.text_sha256]


def _moment(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def fallback_order(entries: Sequence[PoolEntry]) -> list[PoolEntry]:
    """The pool's order when the ranking of the cutoff failed on a defect: a text first, the newest first.

    The ranking is `RunScoring.rank` (step DS-3.3); this keeps a defect of it
    from costing the day its pool -- the run is `partial` with
    `ranking_failed`, and no card of it is in an issue. Undated ones after
    the dated, then the order the run met them in.
    """

    def key(item: tuple[int, PoolEntry]) -> tuple[Any, ...]:
        position, entry = item
        moment = _moment(entry.published_at)
        age = datetime.max - moment if moment is not None else timedelta(0)
        return (0 if entry.text_status == STATUS_TEXT else 1, 0 if moment is not None else 1, age, position)

    ordered = sorted(enumerate(entries), key=key)
    return [replace(entry, rank=rank) for rank, (_position, entry) in enumerate(ordered, start=1)]


class DayRuns:
    """The runs of the owners of v2: claimed on their day, their batches sent, what they find collected, cut.

    One per service (`AINewsService.runs`). The planner, the search client and
    the catalogue are the service's unless given; the fetcher and the
    extractor are made for each pass of the fetches, with the registers'
    index read then. The ranking (`RunScoring`) asks DeepSeek through `chat`
    and the vectors through `embeddings`, the service's unless given. They
    and the clocks are the tests' seams.
    """

    def __init__(
        self,
        service: AINewsService,
        *,
        planner: QueryPlanner | None = None,
        search_client: SearchClient | None = None,
        catalog: CatalogDesk | None = None,
        fetcher_factory: Callable[[], Fetcher] | None = None,
        extractor_factory: Callable[[], Extractor] | None = None,
        chat: Callable[[], DiscoveryChat] | None = None,
        embeddings: EmbeddingClient | None = None,
        clock: Callable[[], datetime] = utc_now_naive,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.service = service
        self._planner = planner
        self._search_client = search_client
        self._catalog = catalog
        self._fetcher_factory = fetcher_factory
        self._extractor_factory = extractor_factory
        self.clock = clock
        self.monotonic = monotonic
        self.scoring = RunScoring(self, chat=chat, embeddings=embeddings)
        # The leases this process holds: run -> the `lease_until` it wrote. A
        # lease is renewed only while the row still says ours, so a process
        # that lost one -- stopped past its five minutes -- does not take it back.
        self._held: dict[str, str] = {}
        # The run whose batch this process is sending: its `submitting` is ours.
        self._sending: set[str] = set()
        # A claim the money refused, by (owner, day, topic, version): asked again then.
        self._claim_after: dict[tuple[str, str, str, int], datetime] = {}
        # When each run's feeds are next polled.
        self._feeds_due: dict[str, datetime] = {}
        # The candidates level M or gate Q8 took out of each run, counted once:
        # a feed serves the same entry at every poll (step DS-3.4). A restart
        # forgets them, and an entry served again is counted again.
        self._out: dict[str, set[str]] = {}
        # Owners are taken from a moving start, so nobody's work always goes first.
        self._turn = 0
        # Whether the last pass of the fetches stopped on the turn's budget
        # with work of a run left before its cutoff: the job asks for the next
        # turn at once (`app/discovery/job.py`, G-S2 F-5).
        self.behind = False
        # When the next pass has something to do, on the monotonic clock. Read
        # once here -- the service is built before any thread runs -- and kept
        # by every pass of the fetches: a turn with no run to work on and no
        # owner of v2 reads nothing (`app/discovery/job.py`), so a writer that
        # holds `db.lock` for minutes delays nothing of the registers; an idle
        # job looks again every `RESCAN_SECONDS`.
        self._schedule_lock = threading.Lock()
        self._next_check = 0.0 if self._work_at_start() else self.monotonic() + RESCAN_SECONDS

    def _work_at_start(self) -> bool:
        """Whether a run is active -- a restart in the middle of one -- or an owner is in v2 and may claim one."""

        states = ", ".join("?" for _ in ACTIVE_STATES)
        with self.db.lock:
            active = self.db.conn.execute(f"SELECT 1 FROM discovery_runs WHERE state IN ({states}) LIMIT 1", ACTIVE_STATES).fetchone()
            accounts = [
                str(row["account_id"])
                for row in self.db.conn.execute("SELECT account_id FROM moderator_accounts WHERE status = 'active'").fetchall()
            ]
        return active is not None or any(modes.mode_for(self.service, account) != modes.MODE_OFF for account in accounts)

    # --- the service's collaborators ----------------------------------------------------------

    @property
    def db(self):
        return self.service.db

    @property
    def planner(self) -> QueryPlanner:
        return self._planner or self.service.query_planner

    @property
    def search_client(self) -> SearchClient:
        return self._search_client or self.service.search_client

    @property
    def catalog(self) -> CatalogDesk:
        return self._catalog or self.service.source_catalog

    def _fetcher(self) -> Fetcher:
        return self._fetcher_factory() if self._fetcher_factory is not None else Fetcher.for_service(self.service)

    def _extractor(self) -> Extractor:
        if self._extractor_factory is not None:
            return self._extractor_factory()
        return Extractor.for_service(self.service, clock=self.monotonic, now=self.clock)

    def wake(self) -> None:
        """Have the next turn look at the runs: something they depend on changed."""

        with self._schedule_lock:
            self._next_check = 0.0

    def _open(self) -> bool:
        with self._schedule_lock:
            return self.monotonic() >= self._next_check

    # --- reading ------------------------------------------------------------------------------

    def run(self, run_id: str) -> DayRun | None:
        with self.db.lock:
            row = self.db.conn.execute("SELECT * FROM discovery_runs WHERE run_id = ?", (run_id,)).fetchone()
        return DayRun.from_row(row) if row is not None else None

    def runs_of(self, owner: str, post_date: str | None = None) -> list[DayRun]:
        """An owner's runs, oldest first: of one post date, or all."""

        query = "SELECT * FROM discovery_runs WHERE account_id = ?"
        params: list[Any] = [owner]
        if post_date is not None:
            query += " AND post_date = ?"
            params.append(post_date)
        with self.db.lock:
            rows = self.db.conn.execute(query + " ORDER BY id", tuple(params)).fetchall()
        return [DayRun.from_row(row) for row in rows]

    def pool_for(self, owner: str, post_date: str, topic_slug: str) -> list[PoolEntry] | None:
        """The pool of the owner's newest run of the day's topic that holds one -- or `None`: the owner's fallback.

        The pool is handed out only once the main database names the run, its
        owner and a state that holds a pool (`read_pool`, ADR-D03 item 5): a
        run `ready` whose pool the search file lost reads as none.
        """

        found = self.pooled(owner, post_date, topic_slug)
        return found.entries if found is not None else None

    def pooled(self, owner: str, post_date: str, topic_slug: str) -> PooledDay | None:
        """`pool_for` with the run it is of: whether the day is thin, and the rest of its ladder, beside the pool."""

        placeholders = ", ".join("?" for _ in POOL_STATES)
        with self.db.lock:
            row = self.db.conn.execute(
                f"SELECT * FROM discovery_runs WHERE account_id = ? AND post_date = ? AND topic_slug = ? "
                f"AND state IN ({placeholders}) ORDER BY id DESC LIMIT 1",
                (owner, post_date, topic_slug, *POOL_STATES),
            ).fetchone()
        if row is None:
            return None
        run = DayRun.from_row(row)
        entries = read_pool(self.db, self.service.discovery_store, run_id=run.run_id, account_id=owner)
        return PooledDay(run, entries) if entries is not None else None

    def _active(self, *, owners: Sequence[str] | None = None, cut_by: datetime | None = None, before_cutoff: datetime | None = None) -> list[DayRun]:
        query = f"SELECT * FROM discovery_runs WHERE state IN ({', '.join('?' for _ in ACTIVE_STATES)})"
        params: list[Any] = list(ACTIVE_STATES)
        if owners is not None:
            if not owners:
                return []
            query += f" AND account_id IN ({', '.join('?' for _ in owners)})"
            params.extend(owners)
        if cut_by is not None:
            query += " AND cutoff_at <= ?"
            params.append(cut_by.isoformat())
        if before_cutoff is not None:
            query += " AND cutoff_at > ?"
            params.append(before_cutoff.isoformat())
        with self.db.lock:
            rows = self.db.conn.execute(query + " ORDER BY cutoff_at, id", tuple(params)).fetchall()
        return [DayRun.from_row(row) for row in rows]

    def _v2_owners(self) -> list[str]:
        """The active accounts whose effective mode is not `off`, from a moving start."""

        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT account_id FROM moderator_accounts WHERE status = 'active' ORDER BY created_at, account_id"
            ).fetchall()
        owners = [str(row["account_id"]) for row in rows if modes.mode_for(self.service, str(row["account_id"])) != modes.MODE_OFF]
        if not owners:
            return []
        self._turn = (self._turn + 1) % len(owners)
        return owners[self._turn :] + owners[: self._turn]

    def day_of(self, owner: str, now: datetime) -> DayMoments | None:
        """The owner's run day of the local date `now` falls on, or `None`: a weekend, or no room before 00:05."""

        settings = self.service.settings
        local = now.replace(tzinfo=UTC).astimezone(ZoneInfo(settings.timezone))
        if not day_decision(local.date()).should_publish_daily:
            return None
        editorial = self.service.editorial_for(owner)
        generation = draft_generation_time(editorial.publish_time, settings.draft_lead_time_hours)
        return day_moments(local.date(), generation, settings.timezone, load_schedule(self.db))

    # --- the checks before a step (I-D4, I-D11) -----------------------------------------------

    def _topic_refusal(self, run: DayRun) -> str | None:
        """Why the run's topic may no longer go out at its versions (I-D4), or `None`."""

        briefs = self.service.briefs
        if briefs.policy_version != run.policy_version:
            return CODE_POLICY_CHANGED
        basis = briefs.query_basis(run.account_id, run.topic_slug)
        if basis is None:
            return CODE_TOPIC_NOT_ALLOWED
        if basis.version != run.brief_version:
            return CODE_BRIEF_CHANGED
        return None

    def _paused(self, run: DayRun) -> bool:
        return modes.mode_for(self.service, run.account_id) == modes.MODE_OFF

    def _permit(self, run: DayRun) -> Callable[[], str | None]:
        """The run's answer before every request of the fetcher (I-D4): `None` while it may still fetch."""

        def permit() -> str | None:
            if self._paused(run):
                return CODE_DISCOVERY_OFF
            return self._topic_refusal(run)

        return permit

    def _niche_permit(self, run: DayRun) -> Callable[[], str | None]:
        """The run's answer for a source of the niche: the run's own, and the niche's brief allowed out (I-D4, P-4).

        `CatalogDesk.members` leaves a niche that may not go out outside the
        run; asked again before every request, a niche stopped while a feed
        is read gets no request either.
        """

        permit = self._permit(run)

        def niche() -> str | None:
            reason = permit()
            if reason is None and not self.catalog.niche_allowed(run.account_id):
                return CODE_TOPIC_NOT_ALLOWED
            return reason

        return niche

    def _stale(self) -> tuple[str, ...]:
        return tuple(self.service.register_freshness.stale())

    # --- the lease ----------------------------------------------------------------------------

    def _take(self, run: DayRun, now: datetime) -> DayRun | None:
        """The run under this process's lease, renewed -- or `None` while another process holds it.

        A run found in `submitting` that this process is not sending had its
        sender stop mid-batch: the batch counts as sent (I-D9), and nothing of
        it leaves again.
        """

        until = (now + LEASE).isoformat()
        held = self._held.get(run.run_id)
        states = ", ".join("?" for _ in ACTIVE_STATES)
        with self.db.lock:
            if held is not None:
                cursor = self.db.conn.execute(
                    f"UPDATE discovery_runs SET lease_until = ?, updated_at = ? WHERE run_id = ? AND lease_until = ? "
                    f"AND state IN ({states})",
                    (until, now.isoformat(), run.run_id, held, *ACTIVE_STATES),
                )
            else:
                cursor = self.db.conn.execute(
                    f"UPDATE discovery_runs SET lease_until = ?, claimed_at = ?, updated_at = ? WHERE run_id = ? "
                    f"AND state IN ({states}) AND (lease_until IS NULL OR lease_until <= ?)",
                    (until, now.isoformat(), now.isoformat(), run.run_id, *ACTIVE_STATES, now.isoformat()),
                )
            self.db.conn.commit()
        if cursor.rowcount != 1:
            self._held.pop(run.run_id, None)
            return None
        self._held[run.run_id] = until
        taken = self.run(run.run_id)
        if taken is None:
            return None
        if taken.state == STATE_SUBMITTING and taken.run_id not in self._sending:
            taken = self._recover(taken, now)
        return taken

    def _recover(self, run: DayRun, now: datetime) -> DayRun:
        """A batch its last process was sending (I-D9): sent with the operations it left, never sent again.

        Its requests are the run's operations written after the mark -- the
        client writes each before its request leaves; a row the restart left
        without an id becomes `unknown` at the poll. With none at all nothing
        left, and the batch is due again while U-1 leaves room (A-8: a batch
        is never counted sent without a request).
        """

        batches = dict(run.counters.get("batches") or {})
        counts = dict(run.counters.get("batch_ops") or {})
        retries = dict(run.counters.get("batch_retry") or {})
        notes = dict(run.counters.get("batch_codes") or {})
        units = dict(run.counters.get("batch_units") or {})
        unsent = dict(run.counters.get("batch_unsent") or {})
        for name, value in list(batches.items()):
            if value != BATCH_SENDING:
                continue
            left = self._batch_operations(run, name)
            notes[name] = CODE_RECOVERED
            # The units of the requests never tried go back (A-7): each request
            # that may leave has its row first, so a unit without a row is one
            # whose request never left -- giving it back pays for nothing twice.
            untried = self._give_back_untried(run, name, units.pop(name, None))
            if left:
                batches[name] = BATCH_SENT
                counts[name] = int(counts.get(name, 0) or 0) + left
                if untried:
                    unsent[name] = untried
                continue
            retry_at = now if run.cutoff_at is None else min(now, run.cutoff_at - MIN_SEARCH_WINDOW)
            if run.cutoff_at is not None and retry_at < now:
                batches[name] = BATCH_SKIPPED
            else:
                batches[name] = BATCH_DUE
                retries[name] = retry_at.isoformat()
        logger.warning("discovery run %s: a batch its last process was sending is settled by its operations (I-D9)", run.run_id)
        counters = {
            **run.counters, "batches": batches, "batch_ops": counts, "batch_retry": retries, "batch_codes": notes,
            "batch_units": units, "batch_unsent": unsent,
        }
        return self._write(run, now, state=STATE_COLLECTING, counters=counters, code=CODE_RECOVERED)

    def _give_back_untried(self, run: DayRun, name: str, units: Any) -> int:
        """The units of the day of a batch's requests a stopped process never tried, given back; how many (A-7).

        `units` is what the batch's reservation took (`_note_units`); the rows
        of the run after the batch's mark are the requests that were tried.
        """

        if not isinstance(units, Mapping) or not units.get("day"):
            return 0
        marks = run.counters.get("batch_from")
        before = marks.get(name) if isinstance(marks, Mapping) else None
        with self.db.lock:
            tried = int(
                self.db.conn.execute(
                    "SELECT COUNT(*) FROM discovery_operations WHERE run_id = ? AND purpose = ? AND id > ?",
                    (run.run_id, PURPOSE_RUN, int(before or 0)),
                ).fetchone()[0]
            )
        untried = max(int(units.get("n") or 0) - tried, 0)
        if untried:
            limits.release(
                self.db,
                limits.Reservation(
                    account_id=run.account_id, local_day=str(units["day"]), items=((limits.KIND_SEARCH, limits.MODE_ALL, "", untried),)
                ),
                now=self.clock(),
            )
        return untried

    def _note_units(self, run_id: str, name: str, reservation: limits.Reservation) -> None:
        """Kept with the batch's mark before its first request: the units of the day its requests took (A-7)."""

        current = self.run(run_id)
        if current is None:
            return
        taken = sum(n for kind, mode, _topic, n in reservation.items if kind == limits.KIND_SEARCH and mode == limits.MODE_ALL)
        units = dict(current.counters.get("batch_units") or {})
        units[name] = {"n": taken, "day": reservation.local_day}
        self._write(current, self.clock(), counters={**current.counters, "batch_units": units})

    def _release(self, run_id: str) -> None:
        self._held.pop(run_id, None)
        self._feeds_due.pop(run_id, None)
        self._out.pop(run_id, None)
        self.scoring.forget(run_id)

    # --- writing the run ----------------------------------------------------------------------

    def _write(
        self,
        run: DayRun,
        now: datetime,
        *,
        state: str | None = None,
        counters: Mapping[str, Any] | None = None,
        code: str | None = None,
        reason: str | None = None,
        final: bool = False,
    ) -> DayRun:
        """The run's state, counters, trace and reason, written while it is active; the row as it stands after."""

        trace = list(run.trace)
        if code is not None:
            trace.append({"at": now.isoformat(), "code": code})
            trace = trace[-TRACE_MAX:]
        values: dict[str, Any] = {"trace_json": _json(trace), "updated_at": now.isoformat()}
        if state is not None:
            values["state"] = state
        if counters is not None:
            values["counters_json"] = _json(dict(counters))
        if reason is not None:
            values["reason"] = reason
        if final:
            values["finished_at"] = now.isoformat()
            values["lease_until"] = None
        assignments = ", ".join(f"{column} = ?" for column in values)
        states = ", ".join("?" for _ in ACTIVE_STATES)
        with self.db.lock:
            self.db.conn.execute(
                f"UPDATE discovery_runs SET {assignments} WHERE run_id = ? AND state IN ({states})",
                (*values.values(), run.run_id, *ACTIVE_STATES),
            )
            self.db.conn.commit()
        found = self.run(run.run_id)
        return found if found is not None else run

    def _set_batch(self, run: DayRun, name: str, value: str, now: datetime, *, state: str | None = None, code: str | None = None) -> DayRun:
        batches = dict(run.counters.get("batches") or {})
        batches[name] = value
        return self._write(run, now, state=state, counters={**run.counters, "batches": batches}, code=code)

    def _count(self, run: DayRun, now: datetime, **numbers: int) -> DayRun:
        # The row as it stands: level M may have counted what it took out since `run` was read.
        current = self.run(run.run_id) or run
        counters = dict(current.counters)
        for name, value in numbers.items():
            counters[name] = int(counters.get(name, 0) or 0) + value
        return self._write(current, now, counters=counters)

    # --- level M (step DS-3.4) ------------------------------------------------------------------

    def took_out(self, run: DayRun, by: str, codes: Mapping[str, str], now: datetime | None = None) -> DayRun:
        """Materials level M or gate Q8 took out of the run, `candidate id -> category`: counted once each, by category.

        `counters_json.material[by][category]` -- codes and numbers (I-D12).
        Also the run's slice of the job and the grades of the ranking call it.
        """

        seen = self._out.setdefault(run.run_id, set())
        fresh = {candidate: code for candidate, code in codes.items() if candidate not in seen}
        if not fresh:
            return run
        seen.update(fresh)
        current = self.run(run.run_id) or run
        material = _material_counts(current.counters)
        bucket = material.setdefault(by, {})
        for code in fresh.values():
            bucket[code] = int(bucket.get(code, 0) or 0) + 1
        logger.warning("discovery run %s: level M took %s material(s) out (%s)", run.run_id, len(fresh), by)
        return self._write(current, now or self.clock(), counters={**current.counters, "material": material})

    @staticmethod
    def screened(entry: PoolEntry, gate: MaterialGate, *, text: str | None = None) -> PoolEntry | str:
        """Level M on one candidate: the entry with its flags and `features.m` -- or the «З» it leaves the run for.

        Its titles and lead are what the dictionaries read; `text`, a full
        text in hand, is read for the names only. The flags only add to what
        the candidate had.
        """

        checked = gate.level_m(titles=(entry.title,), lead=entry.lead, text=text, urls=_addresses(entry))
        if checked.forbidden is not None:
            return checked.forbidden
        return replace(
            entry,
            flags=tuple(dict.fromkeys((*entry.flags, *checked.flags))),
            features={**entry.features, "m": list(checked.codes)},
        )

    def _screen(self, run: DayRun, entries: Sequence[tuple[PoolEntry, str | None]], gate: MaterialGate, now: datetime) -> list[PoolEntry]:
        """Level M on what comes into the run: the candidates it lets in; the others never are, nothing of them kept.

        A candidate of the same address the run had before goes, and a full
        text a feed kept for the entry is dropped (`07` §1.1: «исключаются из
        любого пула»).
        """

        kept: list[PoolEntry] = []
        out: dict[str, str] = {}
        store = self.service.discovery_store
        for entry, text in entries:
            found = self.screened(entry, gate, text=text)
            if isinstance(found, str):
                out[entry.candidate_id] = found
                if store is not None:
                    store.drop_candidate(run.run_id, entry.candidate_id)
                    ref = text_ref_of(entry)
                    if ref is not None:
                        store.drop_texts(ref.url_sha256)
                continue
            kept.append(found)
        if out:
            self.took_out(run, REASON_DICTIONARY, out, now)
        return kept

    def _screen_cut(self, run: DayRun, store: DiscoveryStore, entries: Sequence[PoolEntry], gate: MaterialGate, now: datetime) -> list[PoolEntry]:
        """Level M at the cutoff: every candidate read again by the registers of now; the forbidden ones out of the run.

        A candidate the model's grade flagged «З» -- left by a process that
        stopped between the grade and its removal -- or that the dictionaries
        find the forbidden thing is never in the pool: its row goes, the
        journal row of its page load names the category, the run counts it.
        """

        kept: list[PoolEntry] = []
        gone: dict[str, dict[str, str]] = {}
        addresses: dict[str, str] = {}
        for entry in entries:
            code = forbidden_code(entry.flags)
            found = self.screened(entry, gate) if code is None else code
            if isinstance(found, str):
                gone.setdefault(REASON_GRADE if code is not None else REASON_DICTIONARY, {})[entry.candidate_id] = found
                addresses[entry.candidate_id] = entry.url
                continue
            kept.append(found)
        if gone:
            store.drop_candidates(run.run_id, [candidate for codes in gone.values() for candidate in codes])
            for by, codes in gone.items():
                for candidate, code in codes.items():
                    journal_material(
                        self.db, account_id=run.account_id, run_id=run.run_id, url_sha256=url_digest(addresses[candidate]),
                        decisions=(GateDecision(M, BLOCK, by, (code,)),),
                    )
                self.took_out(run, by, codes, now)
        return kept

    def _operations(self, run: DayRun) -> dict[str, list[int]]:
        """The run's operations by state."""

        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT id, state FROM discovery_operations WHERE run_id = ? AND purpose = ? ORDER BY id",
                (run.run_id, PURPOSE_RUN),
            ).fetchall()
        found: dict[str, list[int]] = {}
        for row in rows:
            found.setdefault(str(row["state"]), []).append(int(row["id"]))
        return found

    def _close_unread(self, run: DayRun, reason: str) -> int:
        """The run's ready operations closed with their results unread; those not done are `late`. How many closed."""

        self.search_client.mark_late(run.run_id)
        closed = 0
        for operation in self._operations(run).get("ready", []):
            if self.search_client.close(operation, reason=reason):
                closed += 1
        return closed

    def _fail(self, run: DayRun, code: str, now: datetime) -> None:
        """No pool: the topic may no longer go out, the owner was off at the cutoff, no search file (I-D4)."""

        self._close_unread(run, code)
        self._write(run, now, state=STATE_FAILED, code=code, reason=code, final=True)
        self._release(run.run_id)
        logger.warning("discovery run %s: failed (%s)", run.run_id, code)

    # --- the cutoffs (priority 1) -------------------------------------------------------------

    def cutoffs(self, deadline: float) -> dict[str, int]:
        """Every active run whose cutoff has come: cut into its pool, `ready` or `partial`, or failed.

        Cut first in every turn and whatever the turn's budget: a cutoff is
        local work, and nothing of another owner's waits before it (risk R15).
        """

        if not self._open():
            return {}
        now = self.clock()
        report: Counter[str] = Counter()
        failed = 0
        for run in self._active(cut_by=now):
            try:
                report[self._cut(run, now)] += 1
            except Exception:
                logger.exception("discovery run %s: the cutoff failed", run.run_id)
                failed += 1
        if failed:
            # A count, never a word of the run (I-D12): the job's mark is public.
            raise RuntimeError(f"runs: {failed} cutoff(s) failed")
        return dict(report)

    def _cut(self, run: DayRun, now: datetime) -> str:
        taken = self._take(run, now)
        if taken is None:
            return "leased"
        run = taken
        if self._paused(run):
            self._fail(run, CODE_DISCOVERY_OFF, now)
            return STATE_FAILED
        refusal = self._topic_refusal(run)
        store = self.service.discovery_store
        if refusal is None and store is None:
            refusal = CODE_STORE_MISSING
        if refusal is not None:
            self._fail(run, refusal, now)
            return STATE_FAILED
        assert store is not None
        late = self.search_client.mark_late(run.run_id)
        unread = 0
        for operation in self._operations(run).get("ready", []):
            if self.search_client.close(operation, reason=CODE_LATE):
                unread += 1
        operations = self._operations(run)
        # What the owner excluded meanwhile -- or what the approval condition
        # does not admit (G-S2, finding A-4) -- and what level S refuses by
        # today's registers, a publisher refused mid-run among it (A-3), is not
        # cut into the pool.
        index = load_index(self.db)
        entries = self._kept(run, store, store.candidates(run.run_id, run.account_id), index=index)
        # Level M once more (step DS-3.4): the names of today's registers, and
        # nothing of a forbidden category -- the model's «З» or the dictionaries'
        # -- in the pool.
        entries = self._screen_cut(run, store, entries, MaterialGate(index), now)
        run = self.run(run.run_id) or run
        pending = [entry for entry in entries if entry.text_status == TEXT_PENDING]
        settled = [replace(entry, text_status=TEXT_NOT_FETCHED) if entry.text_status == TEXT_PENDING else entry for entry in entries]
        # The ranking (step DS-3.3): local work, the network never -- the
        # vectors and the grades the run's slices left in the search file.
        try:
            ranked = self.scoring.rank(run, store, settled, now)
        except LookupError:
            # A new version of the brief came in since the check above (I-D4).
            self._fail(run, CODE_BRIEF_CHANGED, now)
            return STATE_FAILED
        except Exception:
            logger.exception("discovery run %s: the ranking of the cutoff failed; the pool goes in the run's order", run.run_id)
            ranked = None
        pool = ranked.entries if ranked is not None else fallback_order(settled)
        reasons = self._partial_reasons(run, late=late + unread, operations=operations, pending=pending)
        reasons = list(dict.fromkeys([*reasons, *(ranked.reasons if ranked is not None else [CODE_RANKING_FAILED])]))
        state = STATE_PARTIAL if reasons else STATE_READY
        counters = {
            **run.counters,
            "late": late,
            "unread": unread,
            "candidates": len(entries),
            "pool": len(pool),
            "pages_left": len(pending),
            "operations": {name: len(ids) for name, ids in sorted(operations.items())},
            "selection": ranked.counters if ranked is not None else {},
            # Every reason, the first of them the run's `reason`: codes, for the operator and the shadow (3.8b).
            "reasons": reasons,
            # The thin day's rungs (step DS-3.5): what steps 3.6b and 3.7 read.
            "ladder": self._ladder_at_cutoff(run, ranked),
        }
        # The run's numbers first, its state last: until the pool is in the
        # file and committed, the main database says nothing of it (ADR-D03).
        run = self._write(run, now, counters=counters, code="cutoff", reason=reasons[0] if reasons else None)
        if run.ladder.get("window") == WINDOW_EXTENDED:
            run = self._write(run, now, code=CODE_WINDOW_EXTENDED)
        if run.thin_day:
            run = self._write(run, now, code=CODE_THIN_DAY)
        if ranked is not None:
            # The stories -- «ещё N о том же» -- and the vectors of the issue,
            # kept thirty days for the novelty of the next days (`05` §5.3).
            store.put_stories(run.run_id, ranked.stories, {}, now=now)
            self.scoring.keep_selected(store, ranked.selected)
        commit_pool(self.db, store, run_id=run.run_id, account_id=run.account_id, entries=pool, state=state, now=now)
        with self.db.lock:
            self.db.conn.execute(
                "UPDATE discovery_runs SET lease_until = NULL WHERE run_id = ?", (run.run_id,)
            )
            self.db.conn.commit()
        self._release(run.run_id)
        logger.info(
            "discovery run %s: cut %s, %s candidates in the pool, %s in the issue, %s late, %s%s",
            run.run_id, state, len(pool), len(ranked.selected) if ranked is not None else 0, late + unread, run.mode,
            f" ({', '.join(reasons)})" if reasons else "",
        )
        return state

    def _ladder_at_cutoff(self, run: DayRun, ranked: Ranked | None) -> dict[str, Any]:
        """The rungs the run climbed, as the cutoff closes them (`99` C8): codes and numbers.

        `pool` -- the first rung's verdict: the round's when one was judged, the
        cutoff's by the profile's window otherwise; `round` -- what became of
        the shortfall round (`round_code`: why it did not go); `site` -- the
        day's `site:` batch as it went; `window`, `found`, `outcome` -- the
        ranking's (`RunScoring.rank`). A ranking that failed on a defect writes
        no issue: the day is thin, the window not tried.
        """

        ladder: dict[str, Any] = dict(run.ladder)
        if run.params.get("channel_mix") != MIX_SHORTFALL:
            ladder["round"] = ROUND_NOT_IN_MIX
        elif ladder.get("round") == ROUND_DUE:
            batch = run.batch(BATCH_SEARCH)
            ladder["round"] = ROUND_SENT if batch == BATCH_SENT else ROUND_SKIPPED if batch == BATCH_SKIPPED else ROUND_NOT_SENT
            code = self._batch_code(run, BATCH_SEARCH)
            if code and ladder["round"] != ROUND_SENT:
                ladder["round_code"] = code
        elif not ladder.get("round"):
            ladder["round"] = ROUND_UNDECIDED
        ladder["site"] = run.batch(BATCH_SITE)
        if ranked is not None:
            ladder.update(ranked.ladder)
        else:
            selection = Selection.from_dict(run.params.get("selection"))
            k = selection.k if selection is not None else DEFAULT_SOURCES
            ladder.update({"k": k, "need": THIN_FLOOR, "pool_found": 0, "window": WINDOW_NOT_TRIED, "found": 0, "outcome": OUTCOME_THIN})
        ladder.setdefault("pool", POOL_ENOUGH if ladder["pool_found"] >= ladder["k"] else POOL_SHORT)
        return ladder

    def _set_ladder(self, run: DayRun, now: datetime, values: Mapping[str, Any], *, code: str | None = None) -> DayRun:
        current = self.run(run.run_id) or run
        return self._write(current, now, counters={**current.counters, "ladder": {**current.ladder, **values}}, code=code)

    def _shortfall_round(self, run: DayRun, now: datetime, report: Counter[str]) -> DayRun:
        """The second rung (`99` C8), `search_on_shortfall` only: the plan's search -- the round -- when the graded pool is short.

        Judged once, from `S` on: as soon as the day's results are read and the
        grades of the top K are in, at the latest `ROUND_LAST_CALL` before U-1
        closes. The pool is enough -- k suitable stories by the profile's
        window -- and no round goes. It is short, and the run's held search
        batch is due at once: it goes the way every batch does (`_send`) --
        the run's ceilings first (I-D3), the owner's day (I-D6), the registers
        (I-D11), each request written before it leaves (I-D9), billed to the
        run's payer -- and U-1 once more right before the requests. Judged
        later than U-1 allows, it does not go.
        """

        if run.params.get("channel_mix") != MIX_SHORTFALL or run.ladder.get("round") or run.batch(BATCH_SEARCH) != BATCH_NONE:
            return run
        if run.submit_at is None or run.cutoff_at is None or now < run.submit_at:
            return run
        if run.cutoff_at - now < MIN_SEARCH_WINDOW:
            report["round_late"] += 1
            return self._set_ladder(run, now, {"round": ROUND_LATE}, code=CODE_ROUND_LATE)
        store = self.service.discovery_store
        if store is None or self._paused(run) or self._topic_refusal(run) is not None:
            return run
        last_call = now >= run.cutoff_at - MIN_SEARCH_WINDOW - ROUND_LAST_CALL
        operations = self._operations(run)
        if not last_call and any(operations.get(state) for state in ("submitting", "submitted", "ready")):
            # Results of the day's `site:` still on their way: the pool is not all there yet.
            return run
        evaluation = self.scoring.evaluate(run, store, now)
        if evaluation is None:
            return run
        if evaluation.waiting and not last_call:
            return run
        if evaluation.found >= evaluation.k:
            report["round_not_needed"] += 1
            return self._set_ladder(
                run, now, {"pool": POOL_ENOUGH, "round_found": evaluation.found, "round": ROUND_NOT_NEEDED}, code=CODE_ROUND_NOT_NEEDED
            )
        taken = self._take(run, now)
        if taken is None or taken.batch(BATCH_SEARCH) != BATCH_NONE:
            return taken or run
        batches = {**dict(taken.counters.get("batches") or {}), BATCH_SEARCH: BATCH_DUE}
        ladder = {**taken.ladder, "pool": POOL_SHORT, "round_found": evaluation.found, "round": ROUND_DUE}
        report["round_due"] += 1
        logger.info("discovery run %s: the shortfall round is due, %s of %s suitable", run.run_id, evaluation.found, evaluation.k)
        return self._write(taken, now, counters={**taken.counters, "batches": batches, "ladder": ladder}, code=CODE_ROUND_DUE)

    def _partial_reasons(self, run: DayRun, *, late: int, operations: Mapping[str, list[int]], pending: Sequence[PoolEntry]) -> list[str]:
        """Why a run is `partial` rather than `ready`: codes, the first of them its `reason`."""

        reasons: list[str] = []
        if late:
            reasons.append(CODE_LATE_OPERATIONS)
        if operations.get("unknown") or operations.get("failed"):
            reasons.append(CODE_LOST_OPERATIONS)
        counted = run.counters.get("batch_ops")
        unsent = run.counters.get("batch_unsent")
        for name in BATCHES:
            # A batch counted sent without one request of it is one that never went (A-8).
            empty = run.batch(name) == BATCH_SENT and isinstance(counted, Mapping) and not counted.get(name)
            if run.batch(name) in (BATCH_SKIPPED, BATCH_DUE, BATCH_SENDING) or empty:
                code = self._batch_code(run, name)
                reasons.append(code or f"{name}_not_sent")
            elif isinstance(unsent, Mapping) and unsent.get(name):
                # A restart cut the batch short: what its process never tried did not go (A-7).
                reasons.append(CODE_RECOVERED)
        if CODE_REGISTERS_STALE in run.codes():
            reasons.append(CODE_REGISTERS_STALE)
        left = {entry.channel for entry in pending if run.pages(entry.channel) < PAGE_BUDGET.get(entry.channel, 0)}
        if left:
            reasons.append(CODE_PAGES_PENDING)
        return list(dict.fromkeys(reasons))

    @staticmethod
    def _batch_code(run: DayRun, name: str) -> str | None:
        notes = run.counters.get("batch_codes")
        value = notes.get(name) if isinstance(notes, Mapping) else None
        return str(value) if value else None

    # --- the claims and the batches (priority 2) ----------------------------------------------

    def submissions(self, deadline: float) -> dict[str, int]:
        """The owners of v2 in turn: today's run claimed once it is due, and its batches sent at their moments."""

        if not self._open():
            return {}
        now = self.clock()
        report: Counter[str] = Counter()
        failed = 0
        # A refused claim is remembered for its day, no longer.
        self._claim_after = {key: moment for key, moment in self._claim_after.items() if moment > now - timedelta(days=1)}
        for owner in self._v2_owners():
            try:
                self._owner_day(owner, now, deadline, report)
            except Exception:
                logger.exception("discovery run: the claims and batches of an owner failed")
                failed += 1
        if failed:
            raise RuntimeError(f"runs: {failed} owner(s) failed to claim or send")
        return dict(report)

    def _owner_day(self, owner: str, now: datetime, deadline: float, report: Counter[str]) -> None:
        day = self.day_of(owner, now)
        if day is not None and day.start_at <= now < day.cutoff_at:
            slug = self.service.resolve_topic_for_date(day.post_date.isoformat(), owner)
            basis = self.service.briefs.query_basis(owner, slug)
            if basis is None:
                report["no_brief"] += 1
            else:
                self._claim(owner, slug, basis, day, now, report)
        for run in self._active(owners=[owner], before_cutoff=now):
            if run.trigger == TRIGGER_TOP_UP:
                # Worked by the request that claimed it (`top_up`), never by the job.
                continue
            self._batches(self._shortfall_round(run, now, report), now, deadline, report)

    def _claim(self, owner: str, slug: str, basis: BriefVersion, day: DayMoments, now: datetime, report: Counter[str]) -> None:
        """Today's run of the topic at this version, written once with its payer, the payer's month checked first."""

        key = (owner, day.post_date.isoformat(), slug, basis.version)
        with self.db.lock:
            exists = self.db.conn.execute(
                "SELECT 1 FROM discovery_runs WHERE account_id = ? AND post_date = ? AND topic_slug = ? AND brief_version = ?",
                (owner, day.post_date.isoformat(), slug, basis.version),
            ).fetchone()
        if exists is not None:
            return
        retry = self._claim_after.get(key)
        if retry is not None and now < retry:
            return
        if self.service.discovery_store is None:
            # No pool can be kept: nothing is spent on one.
            report[CODE_STORE_MISSING] += 1
            return
        mode = modes.mode_for(self.service, owner)
        if mode == modes.MODE_OFF:
            return
        payer = modes.payer_for(self.service, owner, mode)
        run_id = str(uuid.uuid4())
        params, batches, notes = self._plan_of_day(basis, day)
        # What the run selects by -- k, the quota, the window, K -- and the
        # parameters of the formula, fixed with its payer (03 §8: the
        # snapshot of a run; numbers, no text, I-D12).
        ranking = load_params(self.db)
        params["selection"] = self.scoring.selection_for(owner, basis, ranking).as_dict()
        params["ranking"] = ranking.snapshot()
        try:
            # The month of the payer -- and the platform's day when it pays -- once, here (I-D3).
            with discovery_billing(self.service, owner, payer=payer, budget=True):
                inserted = self._insert(run_id, owner, payer, mode, slug, basis, day, params, batches, notes, now)
        except BudgetExhausted as exc:
            self._claim_after[key] = now + CLAIM_RETRY
            report["claim_refused"] += 1
            logger.warning("discovery run: the claim of a run of %s waits, its payer may not pay now (%s)", owner, type(exc).__name__)
            return
        if inserted:
            self._held[run_id] = (now + LEASE).isoformat()
            report["claimed"] += 1
            logger.info("discovery run %s: claimed, %s, payer %s, mix %s", run_id, mode, "platform" if payer != owner else "owner", params["channel_mix"])

    def _plan_of_day(self, basis: BriefVersion, day: DayMoments) -> tuple[dict[str, Any], dict[str, str], list[str]]:
        """The run's params, its batches and why a batch is none, by the brief's mix and the day's window (U-1)."""

        mix = str(basis.brief.get("channel_mix") or MIX_BOTH)
        notes: list[str] = []
        search = site = mix != "feeds"
        if mix == MIX_SHORTFALL:
            # The plan's search of this mix is the shortfall round of a graded
            # pool (`99` C8): it needs the grades of wave 3 (step 3.5).
            search = False
            notes.append(CODE_SHORTFALL_ROUND)
        if mix == "feeds":
            notes.append(CODE_FEEDS_ONLY)
        if (search or site) and day.cutoff_at - day.submit_at < MIN_SEARCH_WINDOW:
            search = site = False
            notes.append(CODE_EARLY_WINDOW)
        params = {
            "channel_mix": mix,
            "feeds": mix != "search",
            "start_at": day.start_at.isoformat(),
            "site_at": day.site_at.isoformat(),
            "freshness_hours": basis.brief.get("freshness_hours"),
            "intake_hours": int(INTAKE_WINDOW.total_seconds() // 3600),
        }
        batches = {BATCH_SEARCH: BATCH_DUE if search else BATCH_NONE, BATCH_SITE: BATCH_DUE if site else BATCH_NONE}
        return params, batches, notes

    def _insert(
        self,
        run_id: str,
        owner: str,
        payer: str,
        mode: str,
        slug: str,
        basis: BriefVersion,
        day: DayMoments,
        params: Mapping[str, Any],
        batches: Mapping[str, str],
        notes: Sequence[str],
        now: datetime,
        *,
        attempt: int = 1,
        trigger: str = TRIGGER_SCHEDULE,
    ) -> bool:
        stamp = now.isoformat()
        trace = [{"at": stamp, "code": "claimed"}] + [{"at": stamp, "code": note} for note in notes]
        with self.db.lock:
            cursor = self.db.conn.execute(
                """
                INSERT INTO discovery_runs(
                  run_id, account_id, payer_account_id, mode, post_date, topic_slug, brief_version, policy_version,
                  attempt, trigger, state, submit_at, cutoff_at, generate_at, claimed_at, lease_until, params_json,
                  counters_json, trace_json, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT DO NOTHING
                """,
                (
                    run_id, owner, payer, mode, day.post_date.isoformat(), slug, basis.version,
                    self.service.briefs.policy_version, attempt, trigger, STATE_COLLECTING, day.submit_at.isoformat(),
                    day.cutoff_at.isoformat(), day.generate_at.isoformat(), stamp, (now + LEASE).isoformat(),
                    _json(dict(params)), _json({"batches": dict(batches)}), _json(trace), stamp, stamp,
                ),
            )
            self.db.conn.commit()
        return cursor.rowcount == 1

    # --- the later attempts of a day (step DS-3.7) ----------------------------------------------

    def next_attempt(self, owner: str, post_date: str, slug: str, brief_version: int) -> int:
        """The next attempt of the day's topic at this version of its brief."""

        with self.db.lock:
            row = self.db.conn.execute(
                "SELECT COALESCE(MAX(attempt), 0) FROM discovery_runs WHERE account_id = ? AND post_date = ? "
                "AND topic_slug = ? AND brief_version = ?",
                (owner, post_date, slug, brief_version),
            ).fetchone()
        return int(row[0]) + 1

    def _claim_manual(
        self,
        owner: str,
        slug: str,
        basis: BriefVersion,
        day: DayMoments,
        now: datetime,
        *,
        trigger: str,
        params: dict[str, Any],
        batches: dict[str, str],
        notes: Sequence[str],
    ) -> DayRun | None:
        """A later attempt of the day, claimed by its owner in `live` and paid by them: the month checked, the row written once.

        `None` when another click claimed the same attempt a moment before.
        `BudgetExhausted` when the owner's month is spent: no row.
        """

        ranking = load_params(self.db)
        params = {
            **params,
            "selection": self.scoring.selection_for(owner, basis, ranking).as_dict(),
            "ranking": ranking.snapshot(),
        }
        attempt = self.next_attempt(owner, day.post_date.isoformat(), slug, basis.version)
        run_id = str(uuid.uuid4())
        with discovery_billing(self.service, owner, payer=owner, budget=True):
            inserted = self._insert(
                run_id, owner, owner, modes.MODE_LIVE, slug, basis, day, params, batches, notes, now,
                attempt=attempt, trigger=trigger,
            )
        if not inserted:
            return None
        self._held[run_id] = (now + LEASE).isoformat()
        logger.info("discovery run %s: claimed, attempt %s by %s, payer owner", run_id, attempt, trigger)
        return self.run(run_id)

    def search_again(self, run: DayRun, basis: BriefVersion, *, now: datetime | None = None) -> DayRun | None:
        """«Искать заново» (M5): the day's run once more, as a later attempt the job works -- `None` if one was just claimed.

        Its moments are the schedule's, counted from now rather than from `G`:
        the plan's search at once, the cutoff `submit_min - cutoff_min` on, its
        own `G` `cutoff_min` after; no `site:` (`CODE_SITE_DONE`).
        """

        moment = now or self.clock()
        schedule = load_schedule(self.db)
        cutoff = moment + schedule.submit_lead - schedule.cutoff_lead
        day = DayMoments(date.fromisoformat(run.post_date), moment, moment, moment, cutoff, moment + schedule.submit_lead)
        params, batches, notes = self._plan_of_day(basis, day)
        batches[BATCH_SITE] = BATCH_NONE
        claimed = self._claim_manual(
            run.account_id, run.topic_slug, basis, day, moment,
            trigger=TRIGGER_SEARCH_AGAIN, params=params, batches=batches, notes=[*notes, CODE_SITE_DONE],
        )
        if claimed is not None:
            self.wake()
        return claimed

    def top_up(
        self, owner: str, slug: str, basis: BriefVersion, post_date: date, *, seconds: float = TOP_UP_SECONDS
    ) -> DayRun | None:
        """The top-up of «Собрать черновик дня» without a pool (R-D13): a run of five synchronous queries, cut at once.

        On the request's thread, outside both service locks (`discovery_billing`
        refuses under either). The queries are the first five of the plan of the
        brief's version in force -- the plan's model answer is kept for the
        version --, each through the client's gates, the owner's day (30
        synchronous of the 150) and the run's payer; their results through the
        owner's exclusions and level M; then the vectors and the grades of the
        ranking, piece by piece, until `seconds` are spent; then the cutoff.
        A run that found nothing, or whose topic may no longer go out, fails
        with the reason; `None` when another click claimed the attempt.
        """

        now = self.clock()
        store = self.service.discovery_store
        if store is None:
            raise StoreMissing("there is no search file to keep a top-up's pool in")
        cutoff = now + TOP_UP_CUTOFF
        day = DayMoments(post_date, now, now, now, cutoff, cutoff)
        params, _batches, _notes = self._plan_of_day(basis, day)
        params["feeds"] = False
        params["top_up"] = TOP_UP_QUERIES
        run = self._claim_manual(
            owner, slug, basis, day, now, trigger=TRIGGER_TOP_UP, params=params,
            batches={BATCH_SEARCH: BATCH_NONE, BATCH_SITE: BATCH_NONE}, notes=[CODE_TOP_UP],
        )
        if run is None:
            return None
        codes: list[str] = []
        added = sent = 0
        if self._stale():
            codes.append(CODE_REGISTERS_STALE)
        else:
            try:
                limits.check_run_caps(self.service, run_id=run.run_id, now=now)
                with discovery_billing(self.service, owner, payer=run.payer, budget=False):
                    with usage_scope(actor=ACTOR, trigger=TRIGGER_TOP_UP), usage_owner("discovery_run", run.run_id):
                        plan = self.planner.plan(
                            owner, slug, actor=ACTOR, purpose=PURPOSE_RUN, payer=run.payer, budget=False,
                            run_id=run.run_id, brief_version=run.brief_version, site_domains=self._site_domains(run),
                        )
                        run = self._write(run, self.clock(), counters={**run.counters, "plan_top_up": plan.summary()})
                        gate = MaterialGate(load_index(self.db))
                        for query in plan.search_queries()[:TOP_UP_QUERIES]:
                            limits.check_run_caps(self.service, run_id=run.run_id, now=self.clock())
                            try:
                                results = self.search_client.search_sync(
                                    replace(query, groups_on_page=min(query.groups_on_page, TOP_UP_GROUPS)), plan.search_scope()
                                )
                            except SearchRefused as exc:
                                codes.append(exc.code)
                                if exc.code in _TOP_UP_STOP:
                                    break
                                continue
                            except SearchFailed as exc:
                                codes.append(exc.code)
                                continue
                            sent += 1
                            moment = self.clock()
                            entries = [
                                replace(entry, text_status=TEXT_NOT_FETCHED)
                                for entry in (self._from_search(document, 0, moment) for document in results.documents)
                                if entry is not None
                            ]
                            admitted = self._admitted(run, entries)
                            added += self._add(run, self._screen(run, [(entry, None) for entry in admitted], gate, moment), moment)
            except PlanRefused as exc:
                codes.append(exc.code)
            except limits.RunCapReached as exc:
                codes.append(exc.code)
            except limits.SearchLimitReached:
                codes.append(CODE_SEARCH_LIMIT)
            except BillingRefused:
                codes.append(CODE_BILLING_REFUSED)
            except modes.DiscoveryOff:
                codes.append(CODE_DISCOVERY_OFF)
            except Exception:
                self._fail(run, f"{CODE_TOP_UP}_defect", self.clock())
                raise
        moment = self.clock()
        run = self._count(run, moment, top_up_sent=sent, added=added)
        for code in dict.fromkeys(codes):
            run = self._write(run, moment, code=code)
        stopped = next((code for code in codes if code in TOPIC_CODES), None)
        if stopped is not None or not added:
            self._fail(run, stopped or (codes[0] if codes else CODE_NO_RESULTS), moment)
            return self.run(run.run_id)
        report: Counter[str] = Counter()
        deadline = self.monotonic() + seconds
        # The ranking's pieces, as a slice of the job would make them -- but
        # all of them now: the vectors of what came in, then the grades.
        while self.monotonic() < deadline and self.scoring.vectors(self.run(run.run_id) or run, store, deadline, report):
            pass
        while self.monotonic() < deadline and self.scoring.grades(self.run(run.run_id) or run, store, deadline, report):
            pass
        self._cut(self.run(run.run_id) or run, self.clock())
        return self.run(run.run_id)

    def _batches(self, run: DayRun, now: datetime, deadline: float, report: Counter[str]) -> None:
        """The run's batches whose moment has come: the plan's first, then `site:`."""

        for name in BATCHES:
            moment = run.submit_at if name == BATCH_SEARCH else run.site_at
            if run.batch(name) != BATCH_DUE or moment is None or now < moment or not run.retry_due(name, now):
                continue
            if self.monotonic() >= deadline:
                # No paid step starts past the turn's budget, not even one (G-S2 F-1): the
                # next turn begins with the cutoffs, and nobody's cutoff waits for this batch.
                return
            taken = self._take(run, now)
            if taken is None:
                report["leased"] += 1
                return
            run = taken
            if run.batch(name) != BATCH_DUE or not run.retry_due(name, now):
                continue
            if self._paused(run):
                report["paused"] += 1
                return
            refusal = self._topic_refusal(run)
            if refusal is not None:
                self._fail(run, refusal, now)
                report[STATE_FAILED] += 1
                return
            run = self._send(run, name, now, report)
            if run.state not in ACTIVE_STATES:
                return

    def _send(self, run: DayRun, name: str, now: datetime, report: Counter[str]) -> DayRun:
        """One batch: the run's ceilings, the plan, the queries of the batch to the deferred search. The run after.

        The batch is marked `sending` right before its queries are handed to
        the client, not before the plan: what fails before that point -- the
        model's call refused by `require_billing`, a defect of the planner --
        has sent nothing, and the batch is due again while U-1 leaves room
        (`_retry_batch`); only what fails once the requests may be leaving
        counts as sent (I-D9).
        """

        retrying = self._batch_code(run, name) is not None
        if run.cutoff_at is not None and run.cutoff_at - now < MIN_SEARCH_WINDOW:
            # U-1: what is sent now would not be read before the cutoff. A
            # batch that tried before keeps the code of why it did not go.
            if retrying:
                return self._settle_batch(run, name, BATCH_SKIPPED, self._batch_code(run, name), now, report)
            return self._settle_batch(run, name, BATCH_NONE, CODE_EARLY_WINDOW, now, report)
        if self._stale():
            return self._settle_batch(run, name, BATCH_SKIPPED, CODE_REGISTERS_STALE, now, report)
        try:
            limits.check_run_caps(self.service, run_id=run.run_id, now=now)
        except limits.RunCapReached as exc:
            return self._settle_batch(run, name, BATCH_SKIPPED, exc.code, now, report)
        sites = self._site_domains(run)
        if name == BATCH_SITE and sites == []:
            return self._settle_batch(run, name, BATCH_NONE, CODE_NO_SITES, now, report)
        outcome, code, sent, summary, operations = BATCH_SENT, None, 0, None, 0
        marked = False
        try:
            with discovery_billing(self.service, run.account_id, payer=run.payer, budget=False):
                with usage_scope(actor=ACTOR, trigger=TRIGGER), usage_owner("discovery_run", run.run_id):
                    plan = self.planner.plan(
                        run.account_id, run.topic_slug, actor=ACTOR, purpose=PURPOSE_RUN, payer=run.payer, budget=False,
                        run_id=run.run_id, brief_version=run.brief_version, site_domains=sites,
                        # The shortfall round searches two weeks (`99` C4); what it
                        # brings counts with a page's date within the run's window.
                        period=PERIOD_2_WEEKS if name == BATCH_SEARCH and run.params.get("channel_mix") == MIX_SHORTFALL else None,
                    )
                    summary = plan.summary()
                    # The plan's model call is a paid step of its own: the ceilings again.
                    limits.check_run_caps(self.service, run_id=run.run_id, now=self.clock())
                    # What an earlier attempt of the batch sent, or its gates
                    # stopped, is not asked again: only the rest goes (F-4).
                    queries = self._unsent(run, plan.search_queries(site=name == BATCH_SITE))
                    if not queries:
                        outcome, code = (BATCH_SENT, None) if self._batch_ops(run, name) else (BATCH_NONE, CODE_NO_QUERIES)
                    elif run.cutoff_at is not None and run.cutoff_at - self.clock() < MIN_SEARCH_WINDOW:
                        # U-1 once more, right before the requests (G-S2 F-1): a plan
                        # that took long leaves what would go now unread at the cutoff.
                        if self._batch_ops(run, name) or retrying:
                            outcome, code = BATCH_SKIPPED, self._batch_code(run, name) or CODE_EARLY_WINDOW
                        else:
                            outcome, code = BATCH_NONE, CODE_EARLY_WINDOW
                    else:
                        # Marked before the first request leaves (I-D9): a
                        # process that stops from here on leaves a batch the
                        # next one settles by its operations (`_take`).
                        run = self._mark_sending(run, name, self.clock())
                        marked = True
                        submissions = self.search_client.submit_deferred(
                            queries, plan.search_scope(),
                            on_reserved=lambda reservation: self._note_units(run.run_id, name, reservation),
                        )
                        sent = sum(1 for submission in submissions if submission.outcome == SUBMITTED)
                        operations = sum(1 for submission in submissions if submission.outcome in _LEFT)
                        again = [submission.code for submission in submissions if _again(submission)]
                        if again:
                            # The breaker, the cloud's hour, a request refused
                            # before it was built or answered 429/5xx: a moment
                            # of trouble, not an answer -- the rest is tried
                            # again while U-1 leaves room (F-4).
                            outcome, code = BATCH_DUE, again[0]
                        elif not operations and not self._batch_ops(run, name):
                            codes = [submission.code for submission in submissions if submission.code]
                            outcome, code = BATCH_SKIPPED, (codes[0] if codes else CODE_NOT_SENT)
        except PlanRefused as exc:
            outcome, code = BATCH_SKIPPED, exc.code
        except limits.RunCapReached as exc:
            outcome, code = BATCH_SKIPPED, exc.code
        except SearchRefused as exc:
            outcome, code = BATCH_SKIPPED, exc.code
        except limits.SearchLimitReached:
            outcome, code = BATCH_SKIPPED, CODE_SEARCH_LIMIT
        except modes.DiscoveryOff:
            outcome, code = BATCH_SKIPPED, CODE_DISCOVERY_OFF
        except Exception:
            self._sending.discard(run.run_id)
            moment = self.clock()
            left = self._batch_operations(run, name) if marked else 0
            if left:
                # A defect half-way through the requests: what left may have
                # been paid for -- the batch counts as sent and is never sent
                # again (I-D9).
                self._settle_batch(run, name, BATCH_SENT, f"{name}_defect", moment, report, operations=left)
            else:
                # Nothing of the batch left: it is due again while U-1 leaves room.
                self._retry_batch(run, name, f"{name}_defect", moment, report)
            raise
        self._sending.discard(run.run_id)
        moment = self.clock()
        if summary is not None:
            run = self._write(run, moment, counters={**run.counters, f"plan_{name}": summary})
        if outcome == BATCH_DUE:
            run = self._retry_batch(run, name, code or CODE_NOT_SENT, moment, report, sent=sent, operations=operations)
        else:
            run = self._settle_batch(run, name, outcome, code, moment, report, sent=sent, operations=operations)
        if code in TOPIC_CODES:
            # I-D4: the topic may no longer go out -- its plan said so, or the client did.
            self._fail(run, code, moment)
            return self.run(run.run_id) or run
        return run

    def _mark_sending(self, run: DayRun, name: str, now: datetime) -> DayRun:
        """The batch `sending` and the run `submitting`, with the last operation before the batch: its own are after it."""

        with self.db.lock:
            before = int(self.db.conn.execute("SELECT COALESCE(MAX(id), 0) FROM discovery_operations").fetchone()[0])
        batches = dict(run.counters.get("batches") or {})
        batches[name] = BATCH_SENDING
        marks = dict(run.counters.get("batch_from") or {})
        marks[name] = before
        self._sending.add(run.run_id)
        return self._write(run, now, state=STATE_SUBMITTING, counters={**run.counters, "batches": batches, "batch_from": marks})

    def _batch_operations(self, run: DayRun, name: str) -> int:
        """The run's operations written since the batch was marked: the requests of the batch that may have left."""

        marks = run.counters.get("batch_from")
        before = marks.get(name) if isinstance(marks, Mapping) else None
        with self.db.lock:
            row = self.db.conn.execute(
                "SELECT COUNT(*) FROM discovery_operations WHERE run_id = ? AND purpose = ? AND id > ? "
                "AND NOT (state = 'failed' AND reason = ?)",
                (run.run_id, PURPOSE_RUN, int(before or 0), CODE_NOT_SENT),
            ).fetchone()
        return int(row[0])

    def _retry_batch(
        self, run: DayRun, name: str, code: str, now: datetime, report: Counter[str], *, sent: int = 0, operations: int = 0
    ) -> DayRun:
        """A batch whose rest has not left: due again in `BATCH_RETRY`, while U-1 leaves room before the cutoff; else skipped.

        Only what did not leave goes then (`_unsent`): the requests that left
        are the batch's operations, counted now.
        """

        retry_at = now + BATCH_RETRY
        if run.cutoff_at is not None:
            retry_at = min(retry_at, run.cutoff_at - MIN_SEARCH_WINDOW)
        if retry_at <= now:
            return self._settle_batch(run, name, BATCH_SKIPPED, code, now, report, sent=sent, operations=operations)
        retries = dict(run.counters.get("batch_retry") or {})
        retries[name] = retry_at.isoformat()
        counters = {**run.counters, "batch_retry": retries}
        return self._settle_batch(replace(run, counters=counters), name, BATCH_DUE, code, now, report, sent=sent, operations=operations)

    @staticmethod
    def _batch_ops(run: DayRun, name: str) -> int:
        """The requests of the batch that left so far, by its earlier attempts."""

        counted = run.counters.get("batch_ops")
        return int(counted.get(name, 0) or 0) if isinstance(counted, Mapping) else 0

    def _unsent(self, run: DayRun, queries: Sequence[SearchQuery]) -> list[SearchQuery]:
        """The queries of a batch no attempt of the run sent or had stopped at the client's gates: what is left to send.

        A query of the run's journal `sent` may have reached the provider --
        never again (I-D9) -- unless the provider turned it away with a
        status worth one more attempt (429, 5xx), which bills nothing; one
        `blocked` would be stopped again.
        """

        statuses = ", ".join("?" for _ in _AGAIN_STATUSES)
        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT query_text FROM discovery_queries WHERE run_id = ? AND kind = ? AND channel = ? "
                f"AND (outcome = ? OR (outcome = ? AND (http_status IS NULL OR http_status NOT IN ({statuses}))))",
                (run.run_id, KIND_QUERY, CHANNEL_SEARCH_DEFERRED, OUTCOME_BLOCKED, OUTCOME_SENT, *_AGAIN_STATUSES),
            ).fetchall()
        done = {str(row["query_text"]) for row in rows}
        return [query for query in queries if query.text not in done]

    def _settle_batch(
        self,
        run: DayRun,
        name: str,
        outcome: str,
        code: str | None,
        now: datetime,
        report: Counter[str],
        *,
        sent: int = 0,
        operations: int = 0,
    ) -> DayRun:
        batches = dict(run.counters.get("batches") or {})
        batches[name] = outcome
        notes = dict(run.counters.get("batch_codes") or {})
        if code is not None:
            notes[name] = code
        counters = {**run.counters, "batches": batches, "batch_codes": notes}
        if sent:
            counters["sent"] = int(counters.get("sent", 0) or 0) + sent
        if outcome == BATCH_SENT or operations:
            # What `_partial_reasons` reads: a batch counted sent has requests that left.
            counts = dict(run.counters.get("batch_ops") or {})
            counts[name] = int(counts.get(name, 0) or 0) + operations
            counters["batch_ops"] = counts
        report[f"{name}_{outcome}"] += 1
        if code is not None and outcome != BATCH_SENT:
            logger.warning("discovery run %s: the %s batch is %s (%s)", run.run_id, name, outcome, code)
        return self._write(run, now, state=STATE_COLLECTING, counters=counters, code=code or f"{name}_{outcome}")

    def _members(self, run: DayRun) -> list[CatalogSource]:
        return self.catalog.members(run.account_id, run.topic_slug)

    def _reads_feed(self, run: DayRun, source: CatalogSource, admits: Callable[[str], bool] | None = None) -> bool:
        """Whether the run reads the source by its feed: a feed of the catalogue, while the mix reads feeds.

        A news sitemap is not read so: the run reads the entries of feeds, and
        a sitemap's are wave 3's -- until then its site is searched. Nor is a
        feed that lives on a site the owner excluded or, under
        `official_sources_only`, on a site that is not official (G-S2,
        finding N-10): its source is searched with `site:` instead.
        """

        if not (run.feeds and source.state in (STATE_ACTIVE, STATE_FAILING) and source.feed_url and source.feed_kind != FEED_KIND_SITEMAP):
            return False
        return (admits or self._admits(run))(_host(source.feed_url))

    def _site_domains(self, run: DayRun) -> list[str] | None:
        """The catalogue's sites a `site:` query may name -- those the run does not read by a feed; `None` before a catalogue."""

        members = self._members(run)
        if not members:
            return None
        admits = self._admits(run)
        domains = []
        for source in members:
            if self._reads_feed(run, source, admits):
                continue
            domain = normalize_domain(source.host)
            if domain and domain not in domains:
                domains.append(domain)
        return domains

    # --- the fetches (priority 4) -------------------------------------------------------------

    def fetches(self, deadline: float) -> dict[str, int]:
        """The active runs of the owners of v2, a slice each in turn: results read, feeds polled, pages fetched.

        While a whole fetch fits in the turn. Nothing at all while a mandatory
        register is stale (I-D11) -- the runs note it and wait.
        """

        self.behind = False
        if not self._open():
            return {}
        report: Counter[str] = Counter()
        failed = 0
        active = False
        try:
            now = self.clock()
            owners = self._v2_owners()
            # A run in `submitting` here is no batch of this thread's: its
            # sender stopped, and taking its lease settles it (`_take`). A
            # top-up is its request's own (step DS-3.7): the job only cuts one
            # left behind.
            runs = [
                run
                for run in self._active(owners=owners, before_cutoff=now)
                if run.run_id not in self._sending and run.trigger != TRIGGER_TOP_UP
            ]
            active = bool(self._active(owners=owners))
            if not runs:
                return {}
            if self._stale():
                # I-D11: not a result read, not a feed polled, not a page fetched.
                for run in runs:
                    if CODE_REGISTERS_STALE not in run.codes():
                        self._write(run, now, code=CODE_REGISTERS_STALE)
                report[CODE_REGISTERS_STALE] += len(runs)
                return dict(report)
            order = {owner: index for index, owner in enumerate(owners)}
            runs.sort(key=lambda run: (order.get(run.account_id, 0), run.cutoff_at or now))
            fetcher = self._fetcher()
            poller = FeedPoller(fetcher, store=self.service.discovery_store, now=self.clock, clock=self.monotonic)
            extractor = self._extractor()
            queue = list(runs)
            while queue:
                for run in list(queue):
                    if deadline - self.monotonic() < fetcher.limits.deadline:
                        # Work of a run is left before its cutoff: the next turn at once.
                        self.behind = True
                        return dict(report)
                    try:
                        worked = self._slice(run, fetcher, poller, extractor, deadline, report)
                    except Exception:
                        logger.exception("discovery run %s: a fetch step failed", run.run_id)
                        failed += 1
                        worked = False
                    if not worked:
                        queue.remove(run)
            return dict(report)
        finally:
            self._reschedule(active)
            if failed:
                raise RuntimeError(f"runs: {failed} fetch step(s) failed")

    def _reschedule(self, active: bool) -> None:
        """When the next pass looks: at the next turn while a run is active, else at the next rescan."""

        delay = 0.0 if active else RESCAN_SECONDS
        with self._schedule_lock:
            self._next_check = self.monotonic() + delay

    def _slice(
        self, run: DayRun, fetcher: Fetcher, poller: FeedPoller, extractor: Extractor, deadline: float, report: Counter[str]
    ) -> bool:
        """One piece of a run's work, a fetch or so: a ready operation's results, its feeds, or a few pages. Whether it worked."""

        now = self.clock()
        taken = self._take(run, now)
        if taken is None or taken.state != STATE_COLLECTING:
            return False
        run = taken
        if self._paused(run):
            return False
        refusal = self._topic_refusal(run)
        if refusal is not None:
            self._fail(run, refusal, now)
            report[STATE_FAILED] += 1
            return False
        ready = self._operations(run).get("ready", [])
        if ready:
            return self._read(run, ready[0], now, report, gate=extractor.gate)
        if run.feeds and now >= self._feeds_due.get(run.run_id, datetime.min):
            return self._poll_feeds(run, poller, min(deadline, self.monotonic() + SLICE_SECONDS), now, report, gate=extractor.gate)
        store = self.service.discovery_store
        if store is not None:
            # The ranking's pieces (step DS-3.3): the vectors of what came in --
            # the order of the pages needs them --, then, once it is open, a
            # packet of grades; each only when it has something to do.
            if self.scoring.vectors(run, store, deadline, report):
                return True
            if self.grading_open(run, now) and self.scoring.grades(run, store, deadline, report):
                return True
        return self._pages(run, fetcher, extractor, deadline, report)

    def grading_open(self, run: DayRun, now: datetime) -> bool:
        """Whether the run's grades may be asked now: the window `G - 55 ... G - 10` of plan §5.

        Open once the plan's search is settled and every operation of the run
        read -- the results the grades are about are in -- and `GRADE_LEAD`
        before the cutoff whatever is still coming: what arrives later is
        graded too, while K and its slack allow.
        """

        if run.cutoff_at is None or now >= run.cutoff_at:
            return False
        if now >= run.cutoff_at - GRADE_LEAD:
            return True
        if run.submit_at is None or now < run.submit_at or run.batch(BATCH_SEARCH) in (BATCH_DUE, BATCH_SENDING):
            return False
        operations = self._operations(run)
        return not any(operations.get(state) for state in ("submitting", "submitted", "ready"))

    def _read(self, run: DayRun, operation: int, now: datetime, report: Counter[str], *, gate: MaterialGate) -> bool:
        """A ready operation's results as candidates -- through level M --, then the operation closed."""

        try:
            results = self.search_client.read_results(operation)
        except SearchRefused as exc:
            if exc.code == CODE_TOPIC_NOT_ALLOWED:
                # The client closed it unread (I-D4); so is the rest of the run.
                self._fail(run, exc.code, now)
                report[STATE_FAILED] += 1
            return False
        except SearchFailed as exc:
            logger.warning("discovery run %s: the results of an operation are not read now (%s)", run.run_id, exc.code)
            report["results_failed"] += 1
            # Expired or unreadable: the client failed the operation; anything else is tried at the next turn.
            return exc.code in ("expired", "results_unreadable")
        shortfall = self._of_round(operation)
        entries = [entry for entry in (self._from_search(document, operation, now, shortfall=shortfall) for document in results.documents) if entry]
        added = self._add(run, self._screen(run, [(entry, None) for entry in self._admitted(run, entries)], gate, now), now)
        self.search_client.close(operation)
        self._count(run, now, results=results.total, added=added)
        report["results_read"] += 1
        return True

    def _of_round(self, operation: int) -> bool:
        """Whether an operation is the shortfall round's: its query searched two weeks, which a run's day never does else."""

        with self.db.lock:
            row = self.db.conn.execute(
                "SELECT q.params_json FROM discovery_operations AS o LEFT JOIN discovery_queries AS q ON q.id = o.query_id "
                "WHERE o.id = ?",
                (operation,),
            ).fetchone()
        return row is not None and _object(row["params_json"]).get("period") == PERIOD_2_WEEKS

    def _from_search(self, document: SearchDocument, operation: int, now: datetime, *, shortfall: bool = False) -> PoolEntry | None:
        host = _host(document.url) or host_key(document.domain or "") or ""
        if not host:
            return None
        snippet = " ".join(document.passages) or document.headline or ""
        dated = url_date(document.url, now=now)
        return PoolEntry(
            candidate_id=candidate_id(document.url),
            url=document.url,
            host=host,
            channel=CHANNEL_SEARCH,
            title=document.title or None,
            lead=pool_lead(clean_text(snippet)) if snippet else None,
            language=(document.language or "")[:2] or text_language(document.title),
            published_at=dated.iso() if dated else None,
            date_source=dated.source if dated else None,
            text_status=TEXT_PENDING,
            features={
                "operation": operation,
                "position": document.position,
                "group": document.group,
                "modtime": document.modtime,
                "passages_from_link": document.passages_from_link,
                **({"round": True} if shortfall else {}),
            },
        )

    def _admitted(self, run: DayRun, entries: Sequence[PoolEntry]) -> list[PoolEntry]:
        """What may become a candidate beside the fetcher's level S: not a site the owner excluded from the topic or
        the niche, and -- under the approval condition `official_sources_only` -- an official site the brief names
        (`07` §1.4: the rest is dropped before its page is loaded)."""

        admits = self._admits(run)
        return [entry for entry in entries if admits(entry.host)]

    def _admits(self, run: DayRun) -> Callable[[str], bool]:
        """The question `_admitted` asks of a host, read once: for a candidate, a page a redirect reached, a feed's site."""

        excluded = self.catalog.excluded_hosts(run.account_id, run.topic_slug)
        basis = self.service.briefs.query_basis(run.account_id, run.topic_slug)
        official: frozenset[str] | None = None
        if basis is not None and "official_sources_only" in basis.conditions:
            official = frozenset(
                host
                for example in basis.brief.get("source_examples") or []
                if isinstance(example, Mapping) and example.get("origin") == "user" and example.get("source_type") == "primary_official"
                for host in (normalize_domain(example.get("domain")),)
                if host
            )

        def admits(host: str) -> bool:
            return not host_matches(host, excluded) and (official is None or host_matches(host, official))

        return admits

    def _kept(
        self, run: DayRun, store: DiscoveryStore, entries: Sequence[PoolEntry], *, index: PolicyIndex | None = None
    ) -> list[PoolEntry]:
        """The run's candidates it may still keep (`_admitted`, and level S by `index`); the others leave the search file now.

        An exclusion of the owner's or the approval condition is asked again
        of what the run already has: before a page is fetched and at the cutoff,
        not only of what it is about to add (G-S2, finding A-4). At the cutoff
        level S is asked too, by the registers read then, of the address and
        of where its fetch ended: a candidate a gate of a minute before let in
        does not reach the pool (A-3).
        """

        admitted = self._admitted(run, entries)
        if index is not None:
            admitted = [entry for entry in admitted if not any(admit_url(url, index).blocks for url in _addresses(entry))]
        keep = {entry.candidate_id for entry in admitted}
        store.drop_candidates(run.run_id, [entry.candidate_id for entry in entries if entry.candidate_id not in keep])
        return admitted

    def drop_excluded_site(self, owner: str, topic_slug: str | None, host: str) -> int:
        """«Исключить сайт» reaches the runs under way: their candidates of the site leave now. How many.

        The owner's active runs of the topic -- of every topic when the site
        was excluded from the niche (`topic_slug` None) -- lose the site's
        candidates at once, their leads with them: nothing of the site is
        fetched or kept for the topic from the moment it is excluded (Б13; G-S2,
        finding A-4). The main database is read first and released, then the
        search file.
        """

        states = ", ".join("?" for _ in ACTIVE_STATES)
        query = f"SELECT run_id FROM discovery_runs WHERE account_id = ? AND state IN ({states})"
        params: list[Any] = [owner, *ACTIVE_STATES]
        if topic_slug is not None:
            query += " AND topic_slug = ?"
            params.append(topic_slug)
        with self.db.lock:
            run_ids = [str(row["run_id"]) for row in self.db.conn.execute(query, tuple(params)).fetchall()]
        store = self.service.discovery_store
        if store is None:
            return 0
        dropped = 0
        for run_id in run_ids:
            doomed = [entry.candidate_id for entry in store.candidates(run_id, owner) if host_matches(entry.host, (host,))]
            dropped += store.drop_candidates(run_id, doomed)
        return dropped

    def _add(self, run: DayRun, entries: Sequence[PoolEntry], now: datetime) -> int:
        """New candidates of the run, up to `MAX_CANDIDATES`; the ones it has stay as they are. How many new."""

        store = self.service.discovery_store
        if store is None or not entries:
            return 0
        room = MAX_CANDIDATES - store.candidate_count(run.run_id, run.account_id)
        if room <= 0:
            return 0
        unique: dict[str, PoolEntry] = {}
        for entry in entries:
            unique.setdefault(entry.candidate_id, entry)
        return store.add_candidates(run.run_id, run.account_id, list(unique.values())[:room], now=now)

    def _poll_feeds(
        self, run: DayRun, poller: FeedPoller, until: float, now: datetime, report: Counter[str], *, gate: MaterialGate
    ) -> bool:
        """The run's feeds through the shared cache: their entries of the last 72 hours as candidates, through level M."""

        members = self._members(run)
        admits = self._admits(run)
        subscriptions = [
            FeedSubscription(
                url=source.feed_url,
                scope=FetchScope(
                    account_id=run.account_id, purpose=PURPOSE_RUN, channel=CHANNEL_FEED, topic_slug=run.topic_slug,
                    brief_version=run.brief_version, run_id=run.run_id,
                ),
                permit=self._niche_permit(run) if source.niche else self._permit(run),
            )
            for source in members
            if self._reads_feed(run, source, admits) and source.feed_url
        ]
        if not subscriptions:
            self._feeds_due[run.run_id] = now + FEED_POLL_EVERY
            return False
        polls = poller.poll(subscriptions, until=until)
        entries: list[tuple[PoolEntry, str | None]] = []
        for order, poll in enumerate(polls):
            if poll.final_url is not None and not admits(_host(poll.final_url)):
                # The feed's request ended on a site the owner excluded, or an unofficial one (N-10).
                continue
            for position, entry in enumerate(poll.entries):
                candidate = self._feed_entry(entry, order, position, now)
                if candidate is not None:
                    entries.append(candidate)
        admitted = {entry.candidate_id for entry in self._admitted(run, [entry for entry, _text in entries])}
        added = self._add(run, self._screen(run, [item for item in entries if item[0].candidate_id in admitted], gate, now), now)
        if not any(poll.status == POLL_SKIPPED for poll in polls):
            self._feeds_due[run.run_id] = now + FEED_POLL_EVERY
        requested = sum(1 for poll in polls if poll.requested)
        self._count(run, now, feed_entries=added)
        report["feeds_polled"] += requested
        report["feed_entries"] += added
        return True

    def _from_feed(self, entry: FeedEntry, feed: int, position: int, now: datetime) -> PoolEntry | None:
        """A feed entry as a candidate, or `None`: older than the run takes in, or on no host."""

        found = _feed_candidate(self.service.discovery_store, entry, feed, position, now)
        return found[0] if found is not None else None

    def _feed_entry(self, entry: FeedEntry, feed: int, position: int, now: datetime) -> tuple[PoolEntry, str | None] | None:
        """A feed entry as a candidate, and the full text its feed carried -- level M reads its names."""

        return _feed_candidate(self.service.discovery_store, entry, feed, position, now)

    def _pages(self, run: DayRun, fetcher: Fetcher, extractor: Extractor, deadline: float, report: Counter[str]) -> bool:
        """A few pages of the run's candidates within its budget: fetched, extracted, their texts kept. Whether any."""

        store = self.service.discovery_store
        if store is None:
            return False
        rooms = {channel: PAGE_BUDGET[channel] - run.pages(channel) for channel in (CHANNEL_SEARCH, CHANNEL_FEED)}
        waiting = [entry for entry in store.candidates(run.run_id, run.account_id, statuses=(TEXT_PENDING,)) if rooms.get(entry.channel, 0) > 0]
        # The best by the formula first, whichever channel (step DS-3.3): the
        # budget of 80 and 40 pages goes on them, not on the first that came.
        pending = []
        taken: Counter[str] = Counter()
        for entry in self.scoring.page_order(run, store, waiting):
            if len(pending) >= PAGES_PER_SLICE:
                break
            if taken[entry.channel] < rooms[entry.channel]:
                pending.append(entry)
                taken[entry.channel] += 1
        if not pending:
            return False
        admitted = self._kept(run, store, pending)
        if not admitted:
            # Only candidates the run may no longer keep, gone now: the next slice takes the next ones.
            return True
        pending = admitted
        # A page is fetched only for a thread of extraction that is free: one
        # fetched for none would wait deferred, its body thrown away, and be
        # downloaded again at the next turn -- a row of the journal each time
        # (G-S2 F-6). The threads an abandoned page holds keep their place
        # until it finishes (R-D38).
        idle = extractor.threads.idle()
        if idle <= 0:
            report["extraction_busy"] += 1
            return False
        pending = pending[:idle]
        permit = self._permit(run)
        admits = self._admits(run)
        jobs: list[tuple[PoolEntry, PageJob]] = []
        settled: list[PoolEntry] = []
        dropped: list[str] = []
        used: Counter[str] = Counter()
        stop = False
        for entry in pending:
            if deadline - self.monotonic() < fetcher.limits.deadline:
                break
            scope = FetchScope(
                account_id=run.account_id, purpose=PURPOSE_RUN, channel=entry.channel, topic_slug=run.topic_slug,
                brief_version=run.brief_version, run_id=run.run_id,
            )
            try:
                result = fetcher.fetch(entry.url, kind=KIND_PAGE, scope=scope, permit=permit)
            except FetchError as error:
                if error.reason in (REASON_TOPIC, REASON_REGISTERS_STALE):
                    # The run's question or I-D11 closed the way: the next step says why.
                    stop = True
                    break
                used[entry.channel] += 1
                if error.reason in POLICY_REASONS:
                    dropped.append(entry.candidate_id)
                elif error.reason == REASON_ROBOTS_DISALLOWED:
                    settled.append(replace(entry, text_status=STATUS_TITLE_ONLY, features={**entry.features, "reason": error.reason}))
                else:
                    settled.append(replace(entry, text_status=STATUS_NO_TEXT, features={**entry.features, "reason": error.reason}))
                continue
            used[entry.channel] += 1
            landed = result.final_url or result.url
            if landed != entry.url and not admits(_host(landed)):
                # A redirect took the page to a site the owner excluded, or an
                # unofficial one under `official_sources_only`: refused as level
                # S would refuse it, nothing of the page kept (G-S2, finding N-10).
                dropped.append(entry.candidate_id)
                continue
            jobs.append((entry, PageJob(result, scope, title=entry.title, snippet=entry.lead, feed_date=_feed_date(entry))))
        out: dict[str, dict[str, str]] = {}
        if jobs:
            extractions = extractor.extract([job for _entry, job in jobs], until=deadline)
            for (entry, job), extraction in zip(jobs, extractions, strict=True):
                updated = self._extracted(entry, extraction, landed=job.result.final_url)
                if updated is None:
                    report["dropped"] += 1
                    # Gate Q8 or level M (step DS-3.4): the extractor took the material out of the file already.
                    blocking = next((decision for decision in extraction.decisions() if decision.blocks and decision.refs), None)
                    if blocking is not None:
                        by = MATERIAL_Q8 if blocking.gate == Q8 else REASON_DICTIONARY
                        out.setdefault(by, {})[entry.candidate_id] = blocking.refs[0]
                elif extraction.status == STATUS_DEFERRED:
                    used[entry.channel] -= 1
                else:
                    settled.append(updated)
        now = self.clock()
        for by, codes in out.items():
            run = self.took_out(run, by, codes, now)
        if settled:
            store.put_candidates(run.run_id, run.account_id, settled, now=now)
        for candidate in dropped:
            store.drop_candidate(run.run_id, candidate)
        fetched = sum(used.values())
        if fetched:
            pages = dict(run.counters.get("pages") or {})
            for channel, count in used.items():
                pages[channel] = int(pages.get(channel, 0) or 0) + count
            self._write(run, now, counters={**run.counters, "pages": pages})
        report["pages"] += fetched
        return fetched > 0 and not stop

    def _extracted(self, entry: PoolEntry, extraction: Extraction, *, landed: str | None = None) -> PoolEntry | None:
        """The candidate after its page: `None` when gate Q8 or level M dropped it -- the extractor took it from the file already.

        `landed` -- where the fetch ended: kept as `final_url` when a redirect
        took the page elsewhere, beside its canonical, so a publisher's
        refusal and the cutoff find the page by them (G-S2, findings I-2, A-3).
        Level M's flags of the page add to the candidate's; its codes are the
        page's now (`features.m`, step DS-3.4).
        """

        if extraction.status == STATUS_DROPPED:
            return None
        if extraction.status == STATUS_DEFERRED:
            return entry
        features = dict(entry.features)
        if landed and landed != entry.url:
            features["final_url"] = landed
        if extraction.text_ref is not None:
            features["text"] = _ref_json(extraction.text_ref)
        if extraction.reason:
            features["reason"] = extraction.reason
        if extraction.canonical:
            features["canonical"] = extraction.canonical
        if extraction.site_name:
            features["site_name"] = extraction.site_name
        if extraction.checked is not None:
            features["m"] = list(extraction.checked.codes)
        published = extraction.published
        return replace(
            entry,
            title=extraction.title or entry.title,
            lead=extraction.lead or entry.lead,
            language=extraction.language or entry.language,
            published_at=published.iso() if published else entry.published_at,
            date_source=published.source if published else entry.date_source,
            text_status=extraction.status,
            features=features,
            flags=tuple(dict.fromkeys((*entry.flags, *extraction.flags))),
        )


def _feed_candidate(
    store: DiscoveryStore | None, entry: FeedEntry, feed: int, position: int, now: datetime
) -> tuple[PoolEntry, str | None] | None:
    """A feed entry as a run's candidate, and the full text its feed carried, or `None`: too old, or on no host."""

    published = entry.published
    if published is not None and published.at < now - INTAKE_WINDOW:
        return None
    host = _host(entry.url)
    if not host:
        return None
    lead = entry.summary
    status = TEXT_PENDING
    features: dict[str, Any] = {"feed": feed, "position": position}
    text: str | None = None
    if entry.text is not None and entry.own:
        # Only a feed's own site's full text stands for its page; another
        # site's page is fetched (G-S2, finding I-8).
        text = store.read_text(entry.text.url_sha256, entry.text.fetched_on, text_sha256=entry.text.text_sha256) if store else None
        if text:
            # The feed carried the full text: no page to fetch (R-D7 keeps it as the page would).
            lead = pool_lead(text, entry.title) or lead
            status = STATUS_TEXT
            features["text"] = _ref_json(entry.text)
    candidate = PoolEntry(
        candidate_id=candidate_id(entry.url),
        url=entry.url,
        host=host,
        channel=CHANNEL_FEED,
        title=entry.title,
        lead=lead,
        language=text_language(" ".join(part for part in (entry.title, lead) if part)),
        published_at=published.iso() if published else None,
        date_source=published.source if published else None,
        text_status=status,
        features=features,
    )
    return candidate, text or None
