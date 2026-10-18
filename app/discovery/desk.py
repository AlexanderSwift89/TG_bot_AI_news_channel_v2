"""The day of an owner in `live`: the seam of the tick (step DS-3.6b), the draft from a pool, the desk's buttons (DS-3.7).

`docs/discovery/stage2/plan.md` §2.4, §2.5 (I-D1, I-D5, I-D7) and §5 (the
tick); ADR-D01 items 5-6, ADR-D03 item 5; decisions R-D7, R-D27 and R-D29,
clarification U-5; change `discovery-selection-v1`. `DiscoveryDesk` is the
facade's collaborator (`AINewsService.discovery_desk`).

**The seam of the tick** (`AINewsService._tick_for_owner`). The tick's own
checks come first -- an empty plan, a suspended rubric, the pass's one
generation -- and only then is the owner's day asked here (`tick_decision`):

- effective mode `shadow` or `off` -- `None`: v1, as it always was (I-D5). A
  moderator's stored `live` while `DISCOVERY_LIVE_ENABLED` is off is the
  shadow (R-D27), so v1 too; a stored `live` while v2 is switched off --
  `DISCOVERY_ENABLED` or the administrator's switch -- is the owner's fallback
  (plan §2.4, rule 1);
- `live`, the newest run of the day's topic still going and `now` before its
  draft window `G` plus the grace (`runtime_settings.discovery_schedule`,
  `grace_min`, 20 minutes) -- the day waits (`daily_waiting_discovery`) and the
  pass's generation stays free for the next owner;
- the newest run of the day's topic that holds a pool, its run and its owner
  checked (`DayRuns.pooled`, ADR-D03 item 5) -- the draft from its issue; its
  day thin (`99` C8: fewer than three suitable) -- no draft: the day waits for
  the moderator (step DS-3.7: «Собрать всё равно», «Искать заново»);
- otherwise the owner's fallback, `account_settings.discovery_profile.fallback`
  (ADR-D01 item 6): `v1` -- the day of v1 with the reason in the draft
  (`discovery_fallback`), by default for the niche of AI, the administrator's
  plan (U-5); `thin_day` -- no draft, the reason on the owner's desk, by default
  for every other niche, where v1 would bring another topic's news.

**The draft from a pool** (`write_draft`) is one call of `ingest_and_prepare`
with the issue as its items, `preselected`: no normalisation and no selection
of v1, nothing in `news_raw` or `news_normalized` -- a regeneration of anybody's
v1 reads that corpus and never meets an owner's pool (I-D1). The issue is the
ranking's (`issue_of`: the slots of step DS-3.3; a pool ranked before it -- its
first k by rank). The description of each source is the author's lead
(R-D29): 600 to 1 200 characters of the page's full text while the search
file keeps it (`text_ref_of` -> `DiscoveryStore.read_text` -> `author_lead`),
the pool's lead of at most 600 after it is gone. The author's prompt and the
fact-checker's lines quote it whole (`ContentGenerator.source_excerpts`); the
prompt log, the review and the cover's prompt of the draft keep at most 300
characters of one source (`clip_source_runs`, I-D7). The draft names its run
(`discovery_run_id`), the numbers of its ladder -- the banner of step 4.3 --
and the texts it was written from (`discovery_texts`): the moderator's
decision on it keeps them 72 hours more and no longer (`decided`, R-D7).

**The moderator's actions** (step DS-3.7, only in the effective `live`:
in the shadow and in `off` every one of them is v1's or refused, and nothing
of v2 is paid for):
- a regeneration of a draft of a pool (`regenerate`) is written from the same
  pool, its run and its owner checked, with no new search (COST-02); a pool
  gone -- expired, a search file lost, another owner's run -- is the owner's
  fallback (U-3): `v1` regenerates as v1 does, `thin_day` refuses.
  «Перегенерировать без отмеченных» (step DS-4.2, `app/discovery/feedback.py`)
  is the same regeneration with the marked addresses left out of the issue
  and their places refilled from the pool's reserve (`issue_without`);
- «Собрать черновик дня» (`manual_decision`) takes the newest pool of the
  day; a day without one is topped up first, before the generation's lock
  (`top_up_before_generation`, R-D13): a run of at most five synchronous
  queries cut at once (`DayRuns.top_up`); a thin day, a run going, no pool
  under the fallback `thin_day` -- refused with the reason;
- «Искать заново» (M5, `search_again`) -- a later attempt of the day's run,
  two a day (R-D21), worked by the job; the tick waits for it (step DS-3.6b);
- «Собрать всё равно» (`12` Д3, `anyway_pool`) -- the day's draft from a thin
  pool's issue as it is, one a day; never a post without a source;
- another cycle of review of a draft of a pool reads its sources' leads again
  (`leads_of_draft`), while the texts are kept.

The desk sees the day through `day_view`: codes, numbers, the topic's name --
never a word of a source. Step DS-4.3 shows the moderator what the search did
and what it costs: the stages of the day's run (`run_stages`), the ladder of
its pool, the price and the payer of the top-up «Собрать черновик дня» would
run (decision R-D48), the owner's day limits, and what a draft says of its
search (`issue_view`) -- for its banner, the queue and «Сводка дня».

**Locks.** The tick holds `generation_lock`; everything here takes `db.lock`
and the search file's lock one after the other, never one inside the other.
Only the top-up reaches a network, on the request's thread and under neither
service lock (`discovery_billing` refuses otherwise, I-D2).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from datetime import time as day_time
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from app.calendar_logic import day_decision
from app.db import lock_state
from app.discovery import limits, modes
from app.discovery.catalog import rub_text
from app.discovery.extract import author_lead, text_language
from app.discovery.prices import top_up_price
from app.discovery.ranking import FALLBACKS, THIN_FLOOR, load_params, load_profile
from app.discovery.runs import (
    ACTIVE_STATES,
    BATCH_DUE,
    BATCH_NONE,
    BATCH_SEARCH,
    BATCH_SENDING,
    BATCH_SKIPPED,
    TOP_UP_QUERIES,
    TRIGGER_TOP_UP,
    DayRun,
    PooledDay,
    text_ref_of,
)
from app.discovery.schedule import load_schedule
from app.discovery.scoring import POOL_RESERVE
from app.discovery.shadow import FEATURE_POOL, issue_of, selection_k
from app.discovery.store import POOL_STATES, PoolEntry, TextRef, read_pool
from app.ingestion import canonicalize_url, dedup_signature, quality_score
from app.material import parse_metadata
from app.models import Draft, Language, NormalizedNewsItem, RawNewsItem
from app.time_utils import utc_now_naive

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.discovery.runs import DayRuns
    from app.service import AINewsService
    from app.topic_plan import TopicSnapshot

logger = logging.getLogger(__name__)

# What the tick answers for an owner of `live` whose day is not a draft yet:
# a run still going, and a day that waits for the moderator.
ACTION_WAITING = "daily_waiting_discovery"
ACTION_NO_DRAFT = "daily_thin_day"

# `account_settings.discovery_profile.fallback` (ADR-D01 item 6).
FALLBACK_V1 = "v1"
FALLBACK_THIN_DAY = "thin_day"

# What a day of `live` is, for the tick.
KIND_V1 = "v1"
KIND_POOL = "pool"
KIND_WAIT = "wait"
KIND_NO_DRAFT = "no_draft"

# Why a day went without a pool, or waits: codes for the draft, the desk and the tick.
REASON_THIN = "thin_day"  # the pool's day is thin: fewer than three suitable (`99` C8)
REASON_ISSUE_EMPTY = "issue_empty"  # a pool without one source an issue may quote
REASON_DISCOVERY_OFF = "discovery_off"  # a stored `live` while v2 is switched off (plan §2.4, rule 1)
REASON_NO_RUN = "no_run"  # no run of the day's topic: no brief allowed out, no search file at the claim
REASON_RUN_FAILED = "run_failed"  # the run ended without a pool -- its trace says why
REASON_RUN_LATE = "run_late"  # a run still going past `G` plus the grace
REASON_POOL_LOST = "pool_lost"  # the run says `ready`, the search file no longer has its pool

# The line the owner's desk shows for a day of `live` without a draft
# (`pipeline_error_for`): a state of the day, not a failure -- the release card
# draws it as waiting, never red (`app/api/serializers.py`).
DAY_DETAIL = "discovery day waits for the moderator"
ISSUE_EMPTY_DETAIL = "discovery issue is empty"
# The refusals of the desk's actions (step DS-3.7), each with its code in `app/api/errors.py`.
RUN_GOING_DETAIL = "discovery run of the day is still going"
THIN_DAY_DETAIL = "discovery day is thin: build it anyway or search again"
NO_POOL_DETAIL = "discovery found no pool for the day"
POOL_GONE_DETAIL = "discovery pool of the draft is gone"
NOT_LIVE_DETAIL = "discovery is not live for this owner"
RUN_NOT_FOUND_DETAIL = "run not found"
SEARCH_AGAIN_DETAIL = "search again is unavailable"

# The items of a pool, as `ingest_and_prepare` and its metadata see them.
SOURCE_NAME = "discovery"
# I-D7: at most this many characters of one source's text in the main database.
EXCERPT_MAX_CHARS = 300

# The keys a draft of a pool carries in `metadata_json`: codes, numbers and
# hashes, never a word of a source.
META_RUN = "discovery_run_id"
META_ATTEMPT = "discovery_attempt"
META_STATE = "discovery_run_state"
META_LADDER = "discovery_ladder"
META_TEXTS = "discovery_texts"
META_FALLBACK = "discovery_fallback"
META_BUILT_ANYWAY = "discovery_built_anyway"
# The run's first reason of a pool that is `partial` (`counters_json.reasons`): a code, for «Сводка дня» (step DS-4.3).
META_REASON = "discovery_run_reason"
# «Перегенерировать без отмеченных» (step DS-4.2): how many sources of the issue the new version left out.
META_WITHOUT = "discovery_without"
# `round` -- whether the shortfall round went: the banner says «сделали дополнительный поиск» (step DS-4.3).
_LADDER_KEYS = ("outcome", "found", "k", "need", "window", "window_hours", "round")

# The moderator's decisions on a draft that start its texts' last 72 hours (R-D7).
DECISIONS = frozenset({"approve", "reject"})

# The owner's day of `live` as the desk shows it (`day_view`).
DAY_NONE = "none"  # nothing of `live` to show: another mode, or nothing done yet
DAY_RUNNING = "running"  # a run of the day is going
DAY_POOL = "pool"  # a pool with an issue: the draft is, or will be, written from it
DAY_THIN = "thin"  # a thin day, or an issue without a source: the moderator decides
DAY_NO_POOL = "no_pool"  # no pool: the day goes by the owner's fallback


@dataclass(frozen=True, slots=True)
class DayDecision:
    """What an owner's day of `live` is: v1 (with a reason, the fallback), the pool, a wait, or no draft."""

    kind: str
    reason: str | None = None
    pooled: PooledDay | None = None
    run: DayRun | None = None
    # The wait's end, naive UTC: the run's `G` plus the grace.
    until: datetime | None = None

    @property
    def fallback_metadata(self) -> dict[str, str] | None:
        """What a day of v1 that stands in for `live` says in its draft: why."""

        return {META_FALLBACK: self.reason} if self.kind == KIND_V1 and self.reason else None

    def detail(self, post_date: str) -> str:
        """The desk's line for a day without a draft: the day, the reason, a thin day's numbers. No word of a source."""

        text = f"{DAY_DETAIL}: {post_date}, {self.reason or REASON_THIN}"
        ladder = self.pooled.run.ladder if self.pooled is not None else {}
        found = ladder.get("found")
        if self.reason == REASON_THIN and isinstance(found, int) and not isinstance(found, bool):
            text += f", {found} of {ladder.get('need', THIN_FLOOR)} suitable"
        return text


# --- I-D7: at most 300 characters of a source -------------------------------------------------


def clip_source_runs(value: Any, sources: Iterable[str | None], *, limit: int = EXCERPT_MAX_CHARS) -> Any:
    """`value` -- a string, or lists and mappings of them -- with no run longer than `limit` characters of any source.

    I-D7: the author and the fact-checker read up to 1 200 characters of a
    source (R-D29), and the main database keeps at most 300 of it -- in the
    prompt log, in the review, in a cover's prompt. A run of a source longer
    than `limit` keeps its first `limit` characters and an ellipsis; the rest
    of the value stays as it was. The sources are compared as the prompts quote
    them, in single spaces. Mappings and lists are copied, never changed in place.
    """

    texts = []
    for source in sources:
        text = " ".join(str(source or "").split())
        if len(text) > limit and text not in texts:
            texts.append(text)
    if not texts:
        return value
    return _clipped(value, texts, limit)


def _clipped(value: Any, texts: Sequence[str], limit: int) -> Any:
    if isinstance(value, str):
        return _clip_text(value, texts, limit)
    if isinstance(value, Mapping):
        return {key: _clipped(item, texts, limit) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clipped(item, texts, limit) for item in value]
    return value


def _runs_of(text: str, source: str, limit: int) -> list[tuple[int, int]]:
    """The spans of `text` that are runs of `source` longer than `limit`.

    A run longer than `limit` holds a whole block of `(limit + 1) // 2`
    characters of the source starting at a multiple of the block: the blocks
    are looked for, and every place one is found is widened both ways as far
    as text and source agree.
    """

    block = (limit + 1) // 2
    spans: list[tuple[int, int]] = []
    for start in range(0, len(source) - block + 1, block):
        piece = source[start : start + block]
        found = text.find(piece)
        while found != -1:
            left = 0
            while found - left > 0 and start - left > 0 and text[found - left - 1] == source[start - left - 1]:
                left += 1
            right = 0
            while (
                found + block + right < len(text)
                and start + block + right < len(source)
                and text[found + block + right] == source[start + block + right]
            ):
                right += 1
            if left + block + right > limit:
                spans.append((found - left, found + block + right))
            found = text.find(piece, found + 1)
    return spans


def _clip_text(text: str, sources: Sequence[str], limit: int) -> str:
    # A cut can only shorten a run, so a few passes settle any text; two are the rule.
    for _ in range(4):
        spans = sorted(span for source in sources for span in _runs_of(text, source, limit))
        if not spans:
            return text
        merged: list[list[int]] = []
        for start, end in spans:
            if merged and start < merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        pieces: list[str] = []
        cursor = 0
        for start, end in merged:
            pieces.append(text[cursor : start + limit])
            pieces.append("…")
            cursor = end
        pieces.append(text[cursor:])
        text = "".join(pieces)
    return text


# --- the items of an issue ----------------------------------------------------------------------


def chosen_items(raw_items: Sequence[RawNewsItem]) -> list[NormalizedNewsItem]:
    """The sources of a post chosen already, in their order, in v1's form -- none of v1's normalisation or selection.

    The address stays the one the page was fetched by (a canonical is never a
    post's link, step DS-3.2); only an `http`/`https` one is a source at all
    -- the rule of `canonicalize_url` for v1's items -- and an address met
    twice is one source.
    """

    chosen: list[NormalizedNewsItem] = []
    seen: set[str] = set()
    for item in raw_items:
        url = str(item.url or "").strip()
        if not canonicalize_url(url) or url in seen:
            continue
        seen.add(url)
        title = " ".join(str(item.title or "").split()) or url
        chosen.append(
            NormalizedNewsItem(
                source_name=item.source_name,
                title=title,
                canonical_url=url,
                dedup_signature=dedup_signature(title, url, item.language),
                language=item.language,
                quality_score=quality_score(title, item.published_at),
                published_at=item.published_at,
                summary=" ".join(str(item.summary or "").split()),
            )
        )
    return chosen


def entry_language(entry: PoolEntry) -> Language:
    """A source's language as a post and the desk name it: Russian, or the other one."""

    value = (entry.language or "").strip().lower()
    if value.startswith("ru"):
        return "ru"
    if value:
        return "en"
    return "ru" if text_language(entry.title) == "ru" else "en"


def issue_without(entries: Sequence[PoolEntry], k: int, without: Collection[str], *, domain_cap: int) -> list[PoolEntry]:
    """The issue of a pool less the addresses in `without`, each place it loses refilled from the pool's reserve.

    «Перегенерировать без отмеченных» (step DS-4.2, FB-09). The reserve is the
    stories the ranking placed under the issue, in the order MMR would have
    gone on (`features.pool = "reserve"`, step DS-3.3): the first one there of
    the lost place's language is taken -- the issue's quota as it stood --
    else the first one at all; never a site past `domain_cap` sources, never an
    address left out. Places the reserve cannot fill stay empty: a shorter
    issue, never a source of another topic (`05` §3.5). A pool ranked without
    places refills from its order alone.
    """

    issue = issue_of(entries, k)
    kept = [entry for entry in issue if entry.url not in without]
    lost = [entry for entry in issue if entry.url in without]
    if not lost:
        return kept
    taken = {entry.url for entry in issue}
    placed = any(isinstance(entry.features.get(FEATURE_POOL), str) for entry in entries)
    reserve = [
        entry
        for entry in sorted(entries, key=lambda entry: entry.rank if entry.rank is not None else 10**9)
        if entry.url not in taken
        and entry.url not in without
        and canonicalize_url(str(entry.url or ""))
        and (not placed or entry.features.get(FEATURE_POOL) == POOL_RESERVE)
    ]
    sites: dict[str, int] = {}
    for entry in kept:
        sites[entry.host] = sites.get(entry.host, 0) + 1
    for gone in lost:
        language = entry_language(gone)
        fits = [entry for entry in reserve if sites.get(entry.host, 0) < domain_cap]
        found = next((entry for entry in fits if entry_language(entry) == language), None) or (fits[0] if fits else None)
        if found is None:
            break
        reserve.remove(found)
        kept.append(found)
        sites[found.host] = sites.get(found.host, 0) + 1
    return kept


def _published(entry: PoolEntry, run: DayRun) -> datetime:
    """When the source was published, naive UTC; an undated one -- the run's cutoff."""

    try:
        moment = datetime.fromisoformat(str(entry.published_at)) if entry.published_at else None
    except ValueError:
        moment = None
    if moment is None:
        return run.cutoff_at or utc_now_naive()
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC).replace(tzinfo=None)
    return moment


def texts_of(metadata: Mapping[str, Any]) -> list[TextRef]:
    """The texts a draft of a pool was written from, as its metadata names them."""

    try:
        found = json.loads(str(metadata.get(META_TEXTS) or "[]"))
    except ValueError:
        return []
    refs: list[TextRef] = []
    for item in found if isinstance(found, list) else []:
        if isinstance(item, list) and len(item) == 4:
            try:
                refs.append(TextRef(str(item[0]), str(item[1]), int(item[2]), str(item[3])))
            except (TypeError, ValueError):
                continue
    return refs


# --- the transparency of a day (step DS-4.3) ------------------------------------------------------
#
# `docs/discovery/12-topic-intake-ux.md` U2 (д), Д1-Д3; `02-product.md` FB-05; decision
# R-D48. What the desk's queue, the draft's banner, «Сводка дня» and «Контроль выпуска»
# show of a day of `live`: codes and numbers, never a word of a query or a source (I-D12) --
# the console words them (`app/static/app.js`, «Transparency of the day»).

# The stages of a run, in their order: its claim -- by the schedule, «Искать заново» or the
# top-up of «Собрать черновик дня» --, the search of its plan, its cutoff and, cut with a
# pool, its issue.
STAGE_CLAIM = "claim"
STAGE_SEARCH = "search"
STAGE_CUTOFF = "cutoff"
STAGE_ISSUE = "issue"
# Why a run sends no search of its plan: the codes its claim writes (`DayRuns._plan_of_day`).
NO_SEARCH_CODES = ("feeds_only", "early_window", "shortfall_round_held")
# The search of a top-up: its synchronous queries went, or none did (step DS-3.7).
SEARCH_TOP_UP = "top_up"
SEARCH_NOT_SENT = "not_sent"
# Where a draft of `live` came from (`issue_view`): a pool's issue, or the ordinary day standing in.
SOURCE_POOL = "pool"
SOURCE_FALLBACK = "fallback"


def _whole(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _code(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _stamp(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _issue_numbers(ladder: Mapping[str, Any]) -> dict[str, Any]:
    """The ladder's numbers of a cut run (step DS-3.5): the outcome, found of k, the window's rung, the round."""

    return {
        "outcome": _code(ladder.get("outcome")),
        "found": _whole(ladder.get("found")),
        "k": _whole(ladder.get("k")),
        "need": _whole(ladder.get("need")) or THIN_FLOOR,
        "window": _code(ladder.get("window")),
        "window_hours": _whole(ladder.get("window_hours")),
        "round": _code(ladder.get("round")),
    }


def run_stages(run: DayRun) -> list[dict[str, Any]]:
    """A run's stages for the desk, in order: codes, numbers and moments in naive UTC (I-D12).

    `claim` -- what claimed it (`schedule`, `search_again`, `top_up`, its
    `status`), the attempt and the moment; `search` -- the plan's batch
    (`none`, `due`, `sending`, `sent`, `skipped`; a top-up's `top_up` with
    the queries sent, or `not_sent`), the moment it is due, why there is none
    or why it was skipped; `cutoff` -- `due` with its moment, or the state the
    run left (`ready`, `partial`, `failed`) and its reason; `issue`, once cut
    with a pool -- the ladder's outcome and numbers.
    """

    claimed = next((entry.get("at") for entry in run.trace if entry.get("code") == "claimed"), None)
    stages: list[dict[str, Any]] = [{"code": STAGE_CLAIM, "status": run.trigger, "attempt": run.attempt, "at": claimed}]
    if run.trigger == TRIGGER_TOP_UP:
        sent = _whole(run.counters.get("top_up_sent")) or 0
        status = SEARCH_TOP_UP if sent else (BATCH_SENDING if run.state in ACTIVE_STATES else SEARCH_NOT_SENT)
        stages.append({"code": STAGE_SEARCH, "status": status, "count": sent})
    else:
        batch = run.batch(BATCH_SEARCH)
        search: dict[str, Any] = {"code": STAGE_SEARCH, "status": batch}
        if batch == BATCH_DUE:
            search["at"] = _stamp(run.submit_at)
        elif batch == BATCH_NONE:
            search["reason"] = next((code for code in run.codes() if code in NO_SEARCH_CODES), None)
        elif batch == BATCH_SKIPPED:
            codes = run.counters.get("batch_codes")
            search["reason"] = _code(codes.get(BATCH_SEARCH)) if isinstance(codes, Mapping) else None
        stages.append(search)
    if run.state in ACTIVE_STATES:
        stages.append({"code": STAGE_CUTOFF, "status": "due", "at": _stamp(run.cutoff_at)})
        return stages
    stages.append({"code": STAGE_CUTOFF, "status": run.state, "reason": run.reason})
    if run.state in POOL_STATES:
        stages.append({"code": STAGE_ISSUE, **_issue_numbers(run.ladder), "status": _code(run.ladder.get("outcome"))})
    return stages


def issue_view(metadata: Mapping[str, Any]) -> dict[str, Any] | None:
    """What a draft says of the search it came from, for its banner and «Сводка дня»: codes and numbers, or `None`.

    `None` for a draft the search by the topic's description had no part in.
    `source` -- `pool`: written from a pool's issue (`write_draft`), with the
    run's state, its first reason of a `partial` pool and the ladder's
    numbers at the cutoff; `built_anyway` -- the moderator's «Собрать всё
    равно» of a thin day. `fallback`: the ordinary day standing in for
    `live`, and why (`discovery_fallback`, the reasons of `live_day`).
    """

    run_id = _code(metadata.get(META_RUN))
    fallback = _code(metadata.get(META_FALLBACK))
    if run_id is None and fallback is None:
        return None
    try:
        ladder = json.loads(str(metadata.get(META_LADDER) or "{}"))
    except ValueError:
        ladder = {}
    view: dict[str, Any] = {
        "source": SOURCE_POOL if run_id is not None else SOURCE_FALLBACK,
        "fallback": fallback if run_id is None else None,
        "run_state": _code(metadata.get(META_STATE)),
        "reason": _code(metadata.get(META_REASON)),
        "built_anyway": metadata.get(META_BUILT_ANYWAY) == "true",
    }
    view.update(_issue_numbers(ladder if isinstance(ladder, Mapping) else {}))
    return view


def detail_date(text: str | None) -> str | None:
    """The post date a day's line of the desk names (`DayDecision.detail`), or `None` for any other line."""

    prefix = f"{DAY_DETAIL}: "
    if not text or not text.startswith(prefix):
        return None
    named = text[len(prefix) : len(prefix) + 10]
    try:
        date.fromisoformat(named)
    except ValueError:
        return None
    return named


# --- the desk -------------------------------------------------------------------------------------


class DiscoveryDesk:
    """The day of an owner in `live`: what the tick does with it, and the draft written from its pool."""

    def __init__(self, service: AINewsService) -> None:
        self.service = service

    @property
    def runs(self) -> DayRuns:
        return self.service.runs

    def grace(self) -> timedelta:
        """How long past `G` the tick waits for a run still going (`grace_min` of the schedule)."""

        return load_schedule(self.service.db).grace

    def fallback_of(self, owner: str) -> str:
        """The owner's fallback: the administrator's setting, else `v1` for the niche of AI (U-5), `thin_day` for the rest."""

        stored = load_profile(self.service.db, owner).fallback
        if stored in FALLBACKS:
            return str(stored)
        return FALLBACK_V1 if owner == self.service.admin_account_id else FALLBACK_THIN_DAY

    # --- the seam of the tick -------------------------------------------------------------------

    def tick_decision(
        self, owner: str | None, post_date: str, topic: str, now_local: datetime, generation_time: day_time
    ) -> DayDecision | None:
        """The owner's day for the tick: `None` -- v1 as it always was; else the pool, a wait, no draft, or v1 as the fallback."""

        account = owner or self.service.admin_account_id
        if account is None:
            return None
        mode = modes.mode_for(self.service, account)
        if mode == modes.MODE_SHADOW:
            return None
        if mode == modes.MODE_OFF:
            if modes.read_stored_mode(self.service, account) != modes.MODE_LIVE:
                return None
            # Plan §2.4, rule 1: v2 is switched off, and a stored `live` gets its fallback.
            return self._fallback(account, REASON_DISCOVERY_OFF)
        zone = ZoneInfo(self.service.settings.timezone)
        window = datetime.combine(date.fromisoformat(post_date), generation_time, tzinfo=zone)
        return self.live_day(
            account,
            post_date,
            topic,
            now=now_local.astimezone(UTC).replace(tzinfo=None),
            window=window.astimezone(UTC).replace(tzinfo=None),
        )

    def live_day(self, owner: str, post_date: str, topic: str, *, now: datetime, window: datetime) -> DayDecision:
        """A day of `live` (plan §5): a run going and `now` before its `G` plus the grace -- a wait; a pool; else the fallback.

        A run going past its grace leaves the day to an older run's pool, when
        an attempt before it holds one, and to the fallback when none does.
        """

        runs = [run for run in self.runs.runs_of(owner, post_date) if run.topic_slug == topic]
        newest = runs[-1] if runs else None
        pooled = self.runs.pooled(owner, post_date, topic)
        if newest is not None and newest.state in ACTIVE_STATES and (pooled is None or newest.id > pooled.run.id):
            until = (newest.generate_at or window) + self.grace()
            if now < until:
                return DayDecision(KIND_WAIT, run=newest, until=until)
            if pooled is None:
                return self._fallback(owner, REASON_RUN_LATE, run=newest)
        if pooled is not None:
            if pooled.thin_day or not self.issue(pooled):
                reason = REASON_THIN if pooled.thin_day else REASON_ISSUE_EMPTY
                if self.fallback_of(owner) == FALLBACK_V1:
                    # The niche of AI keeps its daily post (coordinator's U-21): its fallback is
                    # v1, and a thin day of the search is no reason to leave its channel without
                    # one. An owner whose fallback is the thin day decides on the desk (DS-3.7).
                    return DayDecision(KIND_V1, reason=reason, run=pooled.run)
                return DayDecision(KIND_NO_DRAFT, reason=reason, pooled=pooled, run=pooled.run)
            return DayDecision(KIND_POOL, pooled=pooled, run=pooled.run)
        if newest is None:
            reason = REASON_NO_RUN
        elif newest.state in POOL_STATES:
            reason = REASON_POOL_LOST
        else:
            reason = REASON_RUN_FAILED
        return self._fallback(owner, reason, run=newest)

    def _fallback(self, owner: str, reason: str, *, run: DayRun | None = None) -> DayDecision:
        if self.fallback_of(owner) == FALLBACK_V1:
            return DayDecision(KIND_V1, reason=reason, run=run)
        return DayDecision(KIND_NO_DRAFT, reason=reason, run=run)

    def _topic_runs(self, owner: str, post_date: str, topic: str) -> tuple[DayRun | None, PooledDay | None]:
        """The newest run of the day's topic, and the newest that holds a pool."""

        runs = [run for run in self.runs.runs_of(owner, post_date) if run.topic_slug == topic]
        return (runs[-1] if runs else None), self.runs.pooled(owner, post_date, topic)

    @staticmethod
    def _going(newest: DayRun | None, pooled: PooledDay | None) -> bool:
        """A run of the day is going and newer than any pool the day has."""

        return newest is not None and newest.state in ACTIVE_STATES and (pooled is None or newest.id > pooled.run.id)

    @staticmethod
    def _no_pool_reason(newest: DayRun | None) -> str:
        if newest is None:
            return REASON_NO_RUN
        return REASON_POOL_LOST if newest.state in POOL_STATES else REASON_RUN_FAILED

    def pool_of(self, run: DayRun) -> PooledDay | None:
        """A run's pool for its owner, the run checked in the main database (ADR-D03 item 5), or `None`."""

        entries = read_pool(self.service.db, self.service.discovery_store, run_id=run.run_id, account_id=run.account_id)
        return PooledDay(run, entries) if entries is not None else None

    # --- the moderator's actions (step DS-3.7) --------------------------------------------------

    def require_live(self, owner: str) -> None:
        """The actions of v2 go only in the owner's effective `live`: in the shadow and in `off` nothing of v2 is paid for."""

        if modes.mode_for(self.service, owner) != modes.MODE_LIVE:
            raise ValueError(NOT_LIVE_DETAIL)

    def owned_run(self, owner: str, run_id: str) -> DayRun:
        """The owner's run -- another owner's does not exist for the asker (I-D1): `run not found`, 404."""

        run = self.runs.run(run_id) if run_id else None
        if run is None or run.account_id != owner:
            raise ValueError(RUN_NOT_FOUND_DETAIL)
        return run

    def manual_decision(self, owner: str | None, post_date: str, topic: str) -> DayDecision | None:
        """«Собрать черновик дня» under the generation's lock: `None` -- v1; the pool; the fallback `v1`; or a refusal.

        The day is the newest pool's -- the one the top-up before the lock
        wrote, when there was none. A run going, a thin day, an issue without a
        source, no pool under the fallback `thin_day` -- a `ValueError` with the
        reason, before anything is spent.
        """

        account = owner or self.service.admin_account_id
        if account is None:
            return None
        mode = modes.mode_for(self.service, account)
        if mode == modes.MODE_SHADOW:
            return None
        if mode == modes.MODE_OFF:
            if modes.read_stored_mode(self.service, account) != modes.MODE_LIVE:
                return None
            decision = self._fallback(account, REASON_DISCOVERY_OFF)
        else:
            newest, pooled = self._topic_runs(account, post_date, topic)
            if self._going(newest, pooled):
                raise ValueError(RUN_GOING_DETAIL)
            if pooled is not None:
                if pooled.thin_day:
                    raise ValueError(THIN_DAY_DETAIL)
                if not self.issue(pooled):
                    raise ValueError(ISSUE_EMPTY_DETAIL)
                return DayDecision(KIND_POOL, pooled=pooled, run=pooled.run)
            decision = self._fallback(account, self._no_pool_reason(newest), run=newest)
        if decision.kind == KIND_NO_DRAFT:
            raise ValueError(NO_POOL_DETAIL)
        return decision

    def top_up_before_generation(self, owner: str | None, post_date: str, topic: str) -> str | None:
        """R-D13: before «Собрать черновик дня» takes the generation's lock, a day of `live` without a pool gets one.

        The top-up of `DayRuns.top_up` -- five synchronous queries at most, on
        this thread, under neither service lock. Nothing for another mode, a
        day whose run is going or that has a pool, a topic without a brief in
        force or one the administrator set to the feeds alone, a service
        without a search file: the generation decides then. What happened, as
        a code for the log.
        """

        account = owner or self.service.admin_account_id
        if account is None or modes.mode_for(self.service, account) != modes.MODE_LIVE:
            return None
        newest, pooled = self._topic_runs(account, post_date, topic)
        if self._going(newest, pooled):
            return "run_going"
        if pooled is not None:
            return "pool"
        basis = self.service.briefs.query_basis(account, topic)
        if basis is None:
            return "no_brief"
        if str(basis.brief.get("channel_mix") or "") == "feeds":
            # The administrator's explicit choice for the client (R-D20): their
            # day goes by the feeds alone, and no search goes, not even a quick one.
            return "feeds_only"
        if self.service.discovery_store is None:
            return "store_missing"
        run = self.runs.top_up(account, topic, basis, date.fromisoformat(post_date))
        if run is None:
            raise ValueError(RUN_GOING_DETAIL)
        logger.info("discovery desk: the top-up of a day ended %s", run.state)
        return run.state

    def search_again(self, owner: str, run_id: str) -> DayRun:
        """«Искать заново» (M5): a later attempt of the day's run, today's only, two a day (R-D21), the owner paying.

        Refused: another owner's run (404); not `live`; a day other than today
        or one with no daily post; a run of the day still going; a topic the
        plan no longer gives the day, or whose brief may not go out now; the
        day's limit; the owner's month.
        """

        run = self.owned_run(owner, run_id)
        self.require_live(owner)
        moment = self.runs.clock()
        today = limits.local_day(self.service.settings.timezone, moment)
        if run.post_date != today or not day_decision(date.fromisoformat(today)).should_publish_daily:
            raise ValueError(f"{SEARCH_AGAIN_DETAIL}: not_today")
        if run.topic_slug != self.service.resolve_topic_for_date(today, owner):
            raise ValueError(f"{SEARCH_AGAIN_DETAIL}: topic_changed")
        newest, _pooled = self._topic_runs(owner, today, run.topic_slug)
        if newest is not None and newest.state in ACTIVE_STATES:
            raise ValueError(RUN_GOING_DETAIL)
        basis = self.service.briefs.query_basis(owner, run.topic_slug)
        if basis is None:
            raise ValueError(f"{SEARCH_AGAIN_DETAIL}: topic_not_allowed")
        if self.service.discovery_store is None:
            raise ValueError(f"{SEARCH_AGAIN_DETAIL}: store_missing")
        reservation = self.reserve(owner, limits.KIND_SEARCH_AGAIN)
        try:
            claimed = self.runs.search_again(run, basis, now=moment)
        except BaseException:
            self.release(reservation)
            raise
        if claimed is None:
            self.release(reservation)
            raise ValueError(RUN_GOING_DETAIL)
        return claimed

    def anyway_pool(self, owner: str, run_id: str) -> PooledDay:
        """«Собрать всё равно» (`12` Д3): the run's pool, to write the day's draft from its issue as it is.

        Refused: another owner's run (404); not `live`; a run without a pool;
        an issue without one source -- never a post without a source (`02` §3.3).
        """

        run = self.owned_run(owner, run_id)
        self.require_live(owner)
        pooled = self.pool_of(run) if run.state in POOL_STATES else None
        if pooled is None:
            raise ValueError(NO_POOL_DETAIL)
        if not [entry for entry in self.issue(pooled) if canonicalize_url(str(entry.url or ""))]:
            raise ValueError(ISSUE_EMPTY_DETAIL)
        return pooled

    def reserve(self, owner: str, kind: str) -> limits.Reservation:
        """A unit of the owner's day for an action of the desk (R-D21): «Искать заново», «Собрать всё равно»."""

        return limits.reserve(
            self.service.db, owner, [limits.Spend(kind)], timezone=self.service.settings.timezone, now=self.runs.clock()
        )

    def release(self, reservation: limits.Reservation) -> None:
        limits.release(self.service.db, reservation, now=self.runs.clock())

    def regenerate(
        self,
        *,
        run_id: str,
        owner_account_id: str | None,
        scheduled_post_date: str,
        parent_draft_id: str,
        regenerate_attempts: int,
        moderation_deadline_at: datetime | None,
        moderation_deadline_floor: datetime | None,
        fallback_image_url: str | None,
        fallback_body_en: str | None,
        topic_snapshot: TopicSnapshot | None,
        without: Collection[str] = (),
    ) -> Draft | None:
        """A regeneration of a draft of a pool: the same pool, no new search (COST-02). `None` -- the regeneration of v1.

        Only in the owner's effective `live` -- in the shadow and in `off` a
        draft of v2 regenerates as v1, nothing of v2 paid for (I-D5). The pool
        is read with its run and owner checked (ADR-D03 item 5); one gone -- or
        another owner's -- is the owner's fallback (U-3): `v1` regenerates as
        v1, `thin_day` refuses. The search file's lock is never taken under
        `db.lock`: the legacy `moderate` holds it through a regeneration, and is
        told so plainly.

        `without` -- «Перегенерировать без отмеченных» (step DS-4.2, FB-09):
        the addresses the new version leaves out, their places refilled from
        the pool's reserve (`issue_without`); an issue left with no source is
        refused, never written.
        """

        account = owner_account_id or self.service.admin_account_id
        if account is None or modes.mode_for(self.service, account) != modes.MODE_LIVE:
            return None
        if getattr(lock_state, "db_holds", 0) > 0:
            raise RuntimeError("a regeneration from a pool reads the search file and must not run under db.lock")
        run = self.runs.run(run_id)
        pooled = self.pool_of(run) if run is not None and run.account_id == account and run.state in POOL_STATES else None
        if pooled is None or not self.issue(pooled):
            if self.fallback_of(account) == FALLBACK_V1:
                return None
            raise ValueError(POOL_GONE_DETAIL)
        metadata = {"regenerated_from": parent_draft_id}
        entries = None
        if without:
            issue = self.issue(pooled)
            entries = issue_without(
                pooled.entries, selection_k(pooled.run.params), without, domain_cap=load_params(self.service.db).domain_cap
            )
            if not entries:
                raise ValueError(ISSUE_EMPTY_DETAIL)
            metadata[META_WITHOUT] = str(sum(1 for entry in issue if entry.url in without))
        return self.write_draft(
            pooled,
            scheduled_post_date=scheduled_post_date,
            owner_account_id=account,
            moderation_deadline_at=moderation_deadline_at,
            moderation_deadline_floor=moderation_deadline_floor,
            parent_draft_id=parent_draft_id,
            regenerate_attempts=regenerate_attempts,
            extra_metadata=metadata,
            fallback_image_url=fallback_image_url,
            fallback_body_en=fallback_body_en,
            topic_snapshot=topic_snapshot,
            entries=entries,
        )

    def leads_of_draft(self, draft_id: str) -> dict[str, str] | None:
        """The leads of a draft of a pool for another cycle of its review: by the address of each source -- or `None`.

        `None` for a draft of v1, an owner no longer in `live`, a pool gone:
        the review then reads the headlines alone, as v1's does. Read with
        no service lock held.
        """

        db = self.service.db
        with db.lock:
            row = db.conn.execute(
                "SELECT owner_account_id, metadata_json FROM post_drafts WHERE draft_id = ?", (draft_id,)
            ).fetchone()
        if row is None:
            return None
        run_id = str(parse_metadata(row["metadata_json"]).get(META_RUN) or "")
        owner = row["owner_account_id"] or self.service.admin_account_id
        if not run_id or owner is None or modes.mode_for(self.service, owner) != modes.MODE_LIVE:
            return None
        run = self.runs.run(run_id)
        pooled = self.pool_of(run) if run is not None and run.account_id == owner and run.state in POOL_STATES else None
        if pooled is None:
            return None
        items, _refs = self.sources(run, self.issue(pooled))
        return {item.url: str(item.summary) for item in items if item.summary}

    # --- the day on the desk --------------------------------------------------------------------

    def day_view(self, owner: str, post_date: str) -> dict[str, Any]:
        """The owner's day of `live` for the desk: the state, its reason and numbers, which button may go. Codes only.

        Step DS-4.3 adds what the console shows of the day: the stages of its
        run (`run_stages`), the ladder of its pool, the price and the payer of
        the top-up «Собрать черновик дня» would run (`top_up`, decision R-D48),
        and the owner's day limits of v2 by name -- spent in the shadow too
        (I-D6), so they are there in every mode but `off` (`limits`,
        `topic_limits` for the ones per topic, `limits_day` -- the service's
        local day they are of).
        """

        mode = modes.mode_for(self.service, owner)
        view: dict[str, Any] = {
            "date": post_date, "mode": mode, "state": DAY_NONE, "reason": None, "run_id": None, "attempt": None,
            "found": None, "k": None, "need": THIN_FLOOR, "cutoff_at": None, "generate_at": None, "topic": None,
            "has_draft": False, "can_build_anyway": False, "can_search_again": False, "limits": {},
            "topic_limits": [], "limits_day": None, "stages": [], "ladder": {}, "top_up": None,
        }
        if mode == modes.MODE_OFF:
            return view
        today = limits.local_day(self.service.settings.timezone, self.runs.clock())
        view.update(self._day_limits(owner), limits_day=today)
        if mode != modes.MODE_LIVE:
            return view
        topic = self.service.resolve_topic_for_date(post_date, owner)
        newest, pooled = self._topic_runs(owner, post_date, topic)
        view["topic"] = topic
        view["has_draft"] = self.service.draft_store.existing_daily(post_date, owner) is not None
        if self._going(newest, pooled):
            assert newest is not None
            view.update(state=DAY_RUNNING, run_id=newest.run_id, attempt=newest.attempt)
            view["cutoff_at"] = newest.cutoff_at.isoformat() if newest.cutoff_at else None
            view["generate_at"] = newest.generate_at.isoformat() if newest.generate_at else None
            view["stages"] = run_stages(newest)
        elif pooled is not None:
            run = pooled.run
            issue = self.issue(pooled)
            ladder = run.ladder
            view.update(run_id=run.run_id, attempt=run.attempt, found=ladder.get("found"), k=ladder.get("k"))
            if pooled.thin_day or not issue:
                view.update(state=DAY_THIN, reason=REASON_THIN if pooled.thin_day else REASON_ISSUE_EMPTY)
                if view["found"] is None:
                    view["found"] = len(issue)
            else:
                view["state"] = DAY_POOL
            view["can_build_anyway"] = view["state"] == DAY_THIN and bool(issue)
            view["stages"] = run_stages(run)
            view["ladder"] = _issue_numbers(ladder)
        elif newest is not None:
            # A run without a pool: the day goes by the owner's fallback, and the desk says why.
            view.update(state=DAY_NO_POOL, reason=newest.reason or self._no_pool_reason(newest))
            view.update(run_id=newest.run_id, attempt=newest.attempt)
            view["stages"] = run_stages(newest)
        # No run of the day at all -- a day to come, a topic without a brief: nothing to show.
        view["top_up"] = self._top_up_offer(owner, post_date, topic, newest, pooled, today)
        view["can_search_again"] = (
            view["state"] in (DAY_THIN, DAY_NO_POOL, DAY_POOL)
            and view["run_id"] is not None
            and post_date == today
            and day_decision(date.fromisoformat(today)).should_publish_daily
            and self.service.briefs.query_basis(owner, topic) is not None
            and view["limits"]["search_again"]["used"] < view["limits"]["search_again"]["cap"]
        )
        view["can_build_anyway"] = bool(
            view["can_build_anyway"] and view["limits"]["build_anyway"]["used"] < view["limits"]["build_anyway"]["cap"]
        )
        return view

    def _day_limits(self, owner: str) -> dict[str, Any]:
        """The owner's day limits of v2 (R-D21) as the desk and «Расходы» show them: used and cap by name, and per topic."""

        used = limits.used_today(self.service.db, owner, timezone=self.service.settings.timezone, now=self.runs.clock())
        caps = limits.load_limits(self.service.db).daily
        per_topic = {name for name, (kind, _mode) in limits.DAILY_LIMITS.items() if kind in limits.PER_TOPIC}
        day = {name: {"used": int(used.get(name, 0)), "cap": int(caps[name])} for name in limits.DAILY_LIMITS if name not in per_topic}
        topics = []
        for key, count in sorted(used.items()):
            name, _, topic = key.partition(":")
            if topic and name in per_topic:
                topics.append({"name": name, "topic": topic, "used": int(count), "cap": int(caps[name])})
        return {"limits": day, "topic_limits": topics}

    def _top_up_offer(
        self, owner: str, post_date: str, topic: str, newest: DayRun | None, pooled: PooledDay | None, today: str
    ) -> dict[str, Any] | None:
        """What «Собрать черновик дня» would spend first on this day, said before the click (R-D48), or `None`.

        The conditions of `top_up_before_generation`: today's day of `live`
        with no run going and no pool, a brief in force, a mix that searches,
        a search file. The price is the upper bound of `app/discovery/prices.py`
        -- `None` when it cannot be said --, the payer the owner's account in
        `live` (plan §2.6): `owner`, or `platform` should the platform ever pay.
        """

        if post_date != today or self._going(newest, pooled) or pooled is not None:
            return None
        basis = self.service.briefs.query_basis(owner, topic)
        if basis is None or str(basis.brief.get("channel_mix") or "") == "feeds" or self.service.discovery_store is None:
            return None
        try:
            price = top_up_price(self.service, owner, topic, basis, post_date, now=self.runs.clock())
        except Exception:  # noqa: BLE001 - a price that cannot be read is said as unknown, never a broken desk
            logger.warning("discovery desk: the price of a top-up could not be read", exc_info=True)
            price = None
        payer = modes.payer_for(self.service, owner, modes.MODE_LIVE)
        return {"queries": TOP_UP_QUERIES, "price_rub": rub_text(price), "payer": "owner" if payer == owner else "platform"}

    # --- the draft from a pool ------------------------------------------------------------------

    def issue(self, pooled: PooledDay) -> list[PoolEntry]:
        """The pool's issue in its slots -- or, a pool ranked without the marks of step DS-3.3, its first k by rank."""

        return issue_of(pooled.entries, selection_k(pooled.run.params))

    def sources(self, run: DayRun, entries: Sequence[PoolEntry]) -> tuple[list[RawNewsItem], list[TextRef]]:
        """The issue as items for the author, each with its lead (R-D29); the kept texts they were written from.

        The lead is 600 to 1 200 characters of the page's full text while the
        search file keeps it, the pool's lead of at most 600 otherwise. Read
        under the search file's lock alone, `db.lock` free.
        """

        store = self.service.discovery_store
        items: list[RawNewsItem] = []
        refs: list[TextRef] = []
        for entry in entries:
            url = str(entry.url or "").strip()
            if not canonicalize_url(url):
                continue
            ref = text_ref_of(entry)
            text = None
            if ref is not None and store is not None:
                text = store.read_text(ref.url_sha256, ref.fetched_on, text_sha256=ref.text_sha256)
            if ref is not None and text:
                refs.append(ref)
            lead = author_lead(text, entry.title) if text else (entry.lead or "")
            items.append(
                RawNewsItem(
                    source_name=SOURCE_NAME,
                    title=" ".join(str(entry.title or "").split()) or url,
                    url=url,
                    language=entry_language(entry),
                    published_at=_published(entry, run),
                    summary=lead,
                )
            )
        return items, refs

    def metadata(self, pooled: PooledDay, items: Sequence[RawNewsItem], refs: Sequence[TextRef]) -> dict[str, str]:
        """What a draft of a pool says of where it came from: its run, the ladder's numbers, its texts. Codes and hashes."""

        run = pooled.run
        ladder = {key: run.ladder[key] for key in _LADDER_KEYS if key in run.ladder}
        return {
            META_RUN: run.run_id,
            META_ATTEMPT: str(run.attempt),
            META_STATE: run.state,
            META_LADDER: json.dumps(ladder, sort_keys=True),
            META_TEXTS: json.dumps([[ref.url_sha256, ref.fetched_on, ref.chars, ref.text_sha256] for ref in refs]),
            # The diagnostic line of «Сводка дня» (`build_day_summary`): v1's selection did not run.
            "topic_selection_reason": f"discovery issue: {len(items)} of k {selection_k(run.params)}, run {run.state}",
            **({META_REASON: str(run.reason)} if run.reason else {}),
        }

    def write_draft(
        self,
        pooled: PooledDay,
        *,
        scheduled_post_date: str,
        owner_account_id: str | None,
        moderation_deadline_floor: datetime | None = None,
        moderation_deadline_at: datetime | None = None,
        parent_draft_id: str | None = None,
        regenerate_attempts: int = 0,
        extra_metadata: Mapping[str, str] | None = None,
        fallback_image_url: str | None = None,
        fallback_body_en: str | None = None,
        topic_snapshot: TopicSnapshot | None = None,
        entries: Sequence[PoolEntry] | None = None,
    ) -> Draft:
        """The day's draft from the pool's issue, through `ingest_and_prepare` -- `preselected`, nothing stored in `news_*`.

        Called under `generation_lock` -- the tick's, or the generation's of
        the desk -- with `db.lock` free: the texts are read from the search
        file first, then the model writes. `entries` -- the sources chosen
        already, in their order (`issue_without`); the pool's issue otherwise.
        """

        run = pooled.run
        items, refs = self.sources(run, self.issue(pooled) if entries is None else entries)
        if not items:
            raise ValueError(ISSUE_EMPTY_DETAIL)
        metadata = {**self.metadata(pooled, items, refs), **dict(extra_metadata or {})}
        return self.service.ingest_and_prepare(
            items,
            scheduled_post_date=scheduled_post_date,
            topic=run.topic_slug,
            source_warnings=[],
            owner_account_id=owner_account_id,
            parent_draft_id=parent_draft_id,
            regenerate_attempts=regenerate_attempts,
            moderation_deadline_at=moderation_deadline_at,
            moderation_deadline_floor=moderation_deadline_floor,
            extra_metadata=metadata,
            persist_raw_items=False,
            fallback_image_url=fallback_image_url,
            fallback_body_en=fallback_body_en,
            topic_snapshot=topic_snapshot,
            preselected=True,
        )

    # --- the decision on a draft ----------------------------------------------------------------

    def decided(self, draft_id: str, action: str) -> int:
        """The moderator decided on a draft: the texts a draft of a pool was written from live 72 hours more (R-D7).

        `DiscoveryStore.hold_texts` -- never shortened by a later decision, and
        seven days from the fetch still end a text whatever is held. A draft of
        v1 names no texts and costs one read. Called with no lock held, after
        the decision is written; a failure here is logged and costs the
        decision nothing -- the seven days still bound the text. How many texts
        moved.
        """

        if action not in DECISIONS:
            return 0
        store = self.service.discovery_store
        if store is None:
            return 0
        db = self.service.db
        try:
            with db.lock:
                row = db.conn.execute("SELECT metadata_json FROM post_drafts WHERE draft_id = ?", (draft_id,)).fetchone()
            refs = texts_of(parse_metadata(row["metadata_json"])) if row is not None else []
            return store.hold_texts(refs, decided_at=utc_now_naive()) if refs else 0
        except Exception:  # noqa: BLE001 - the decision is written; the texts' seven days still bound them
            logger.warning("discovery desk: the texts of a decided draft were not held", exc_info=True)
            return 0
