"""The day of an owner in `live` (step DS-3.6b): the seam of the tick and the draft written from a pool.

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

**Locks.** The tick holds `generation_lock`; everything here takes `db.lock`
and the search file's lock one after the other, never one inside the other,
and nothing here reaches a network.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from datetime import time as day_time
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from app.discovery import modes
from app.discovery.extract import author_lead, text_language
from app.discovery.ranking import FALLBACKS, THIN_FLOOR, load_profile
from app.discovery.runs import ACTIVE_STATES, DayRun, PooledDay, text_ref_of
from app.discovery.schedule import load_schedule
from app.discovery.shadow import issue_of, selection_k
from app.discovery.store import POOL_STATES, PoolEntry, TextRef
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
_LADDER_KEYS = ("outcome", "found", "k", "need", "window", "window_hours")

# The moderator's decisions on a draft that start its texts' last 72 hours (R-D7).
DECISIONS = frozenset({"approve", "reject"})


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


def _language(entry: PoolEntry) -> Language:
    value = (entry.language or "").strip().lower()
    if value.startswith("ru"):
        return "ru"
    if value:
        return "en"
    return "ru" if text_language(entry.title) == "ru" else "en"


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
            if pooled.thin_day:
                return DayDecision(KIND_NO_DRAFT, reason=REASON_THIN, pooled=pooled, run=pooled.run)
            if not self.issue(pooled):
                return DayDecision(KIND_NO_DRAFT, reason=REASON_ISSUE_EMPTY, pooled=pooled, run=pooled.run)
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
                    language=_language(entry),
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
    ) -> Draft:
        """The day's draft from the pool's issue, through `ingest_and_prepare` -- `preselected`, nothing stored in `news_*`.

        Called under `generation_lock` -- the tick's, or the generation's of
        the desk -- with `db.lock` free: the texts are read from the search
        file first, then the model writes.
        """

        run = pooled.run
        items, refs = self.sources(run, self.issue(pooled))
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
