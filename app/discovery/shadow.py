"""The shadow's blind comparison (step DS-3.8b): two lists of a day's sources, marked, rated, then named.

`docs/discovery/stage2/plan.md` §2.3, §2.5 (I-D5, I-D7), §3 (gate G-S3);
decisions R-D17, R-D18 and R-D48; `docs/discovery/09-evaluation.md` §2.4 (the
marks), §2.10 and §3.2 (P@k); `docs/discovery/12-topic-intake-ux.md` U2 (е);
change `discovery-modes-v1`. The tables are schema S3a's (step DS-3.8a,
`app/db.py`): `discovery_shadow_comparisons`, one row a day, and
`discovery_shadow_ratings`, the sources of its lists.

**A day is compared once it is decided** -- none of the owner's runs of the
shadow for that post date is still going. The day's run is the newest that
holds a pool (`read_pool`, ADR-D03 item 5), and its list is the issue of the
pool: the rows the ranking of step DS-3.3 marks `pool = "issue"`, in their
slots, or -- a pool ranked before that step, or by its fallback -- its first
`k` by rank. `k` is the run's own (`params.selection.k`), ten without one.
The other list is the sources of the first draft v1 wrote for the day
(`source_links`). A day whose runs all failed is a row too, without lists: a
loss of G-S3 that is still counted after its run is gone. A day with a pool
and no draft v1 yet waits for one until `DRAFT_WAIT` past its draft window;
after that the list of v2 is marked alone -- a service account of R-D44 has
no draft of v1 at all -- and nothing is rated. The `discovery` job builds
what is due once a minute (`app/discovery/job.py`), and the desk's request for
a day builds it at once when it can; both build the same row, once.

**Blind** (R-D18). The side v1 is shown on, «А» or «Б», is drawn at random
and written with the lists; the rows are written in the order they are shown,
so not even their ids say which list came first. Until the owner rates the
day, nothing the desk is told names a list's origin, shows an excerpt -- only
the lists of v2 have one -- or a price (R-D48: the price comes with the names,
after the rating). The owner marks every source of both lists -- the
relevance of `09` §2.4, 2, 1 or 0 -- so the marks do not tell the lists apart
either, and a source both lists hold is marked once for both; the rating opens
when every source is marked, and with it the marks are fixed: they are not
changed after the names are seen (`09` §4). The moderator who rates also
moderates the day's draft and may know its sources: the comparison hides the
names, not what the desk already shows -- the marks of v2, the primary
signal of G-S3, do not depend on it.

**Read only** (I-D5). Nothing here writes a draft, a publication or a surface:
it reads the run, the pool and the draft, and writes its two tables. The main
database keeps no text of a source: the title and an excerpt of at most 300
characters (I-D7).

**Locks.** Local work, never a network. `db.lock` and the search file's lock
are taken one after the other, never one inside the other (`app/db.py`).
"""

from __future__ import annotations

import json
import logging
import random
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from math import comb, sqrt
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from app.budget import BUDGET_FX_SETTING_KEY, parse_fx, to_rub
from app.discovery import limits, modes
from app.discovery.extract import lead as excerpt_of
from app.discovery.feeds import host_of
from app.discovery.runs import ACTIVE_STATES, STATE_FAILED
from app.discovery.store import POOL_STATES, PoolEntry, read_pool
from app.ingestion import canonicalize_url
from app.material import resolve_source_links_json
from app.time_utils import utc_now_naive

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.service import AINewsService

logger = logging.getLogger(__name__)

SIDE_A = "A"
SIDE_B = "B"
SIDES = (SIDE_A, SIDE_B)
LIST_V1 = "v1"
LIST_V2 = "v2"
# The owner's choice between the lists, as the desk sends it; kept as v2
# against v1 (`rating`).
CHOICE_SAME = "same"
CHOICES = (SIDE_A, CHOICE_SAME, SIDE_B)
RATING_BETTER = "better"
RATING_SAME = "same"
RATING_WORSE = "worse"
# The marks of a source (`09` §2.4): 2 what the channel is read for, 1 on the
# topic but secondary, 0 off the topic or no news.
LABELS = (0, 1, 2)

# I-D7: at most 300 characters of a source in the main database (`app/db.py`).
EXCERPT_MAX_CHARS = 300
TITLE_MAX_CHARS = 300
# The places of an issue when the run names none (R-D34: five to ten).
DEFAULT_K = 10
K_MAX = 20
# How long past its draft window a day with a pool waits for the draft of v1.
DRAFT_WAIT = timedelta(hours=3)
# The pool's candidates are kept 14 days (`store.CANDIDATE_DAYS`): an older day
# can no longer be compared.
BUILD_DAYS = 13

# The ranking of step DS-3.3 (`app/discovery/scoring.py`) marks each row of a
# pool with its place: the issue -- `pool = "issue"` and its `slot` -- comes first.
FEATURE_POOL = "pool"
POOL_ISSUE = "issue"
FEATURE_SLOT = "slot"

# The state of a day on the desk.
DAY_NONE = "none"  # no run of the shadow that day
DAY_RUNNING = "running"  # a run of the day is still going
DAY_PENDING = "pending"  # decided, its comparison not built yet
DAY_FAILED = "failed"  # no pool: nothing to mark, a loss of G-S3
DAY_OPEN = "open"  # two lists, blind, not rated yet
DAY_RATED = "rated"  # rated: the lists are named
DAY_SINGLE = "single"  # the list of v2 alone: no draft of v1 to compare it with

# What a build did (the job's report): codes, never a word of anybody's.
BUILT = "built"
BUILT_FAILED = "built_failed"
BUILT_SINGLE = "built_single"
WAITING_DRAFT = "waiting_draft"
NO_STORE = "no_store"
RUNNING = "running"
EXISTS = "exists"
NO_RUN = "no_run"

# The reason of a day whose run is ready but whose pool the search file no
# longer holds, or holds empty: the list of v2 is empty, P@k 0.
CODE_POOL_MISSING = "pool_missing"

# The refusals, in `app/api/errors.py`'s words.
NOT_FOUND = "comparison not found"
SOURCE_NOT_FOUND = "source not found"
ALREADY_RATED = "comparison is already rated: its marks and rating no longer change"
NOT_MARKED = "comparison has unmarked sources: mark every source of both lists first"
NOT_RATEABLE = "comparison cannot be rated: the day has no two lists"

# Gate G-S3 (plan §3, R-D17), the thresholds the act compares with; the act decides.
GATE_PRECISION = 0.85
GATE_PRECISION_NARROW = 0.80
GATE_COVERAGE = 0.90
_Z95 = 1.959963984540054


@dataclass(frozen=True, slots=True)
class ShadowSource:
    """One source of a list, as it was shown, with its mark."""

    id: int
    list_side: str
    position: int
    url: str
    host: str
    title: str
    excerpt: str
    label: int | None
    labeled_by: str | None
    labeled_at: str | None


@dataclass(frozen=True, slots=True)
class Comparison:
    """A row of `discovery_shadow_comparisons` with the sources of its lists."""

    id: int
    account_id: str
    post_date: str
    topic_slug: str
    run_id: str
    run_state: str
    run_reason: str | None
    draft_id: str | None
    v1_side: str | None
    k: int
    rating: str | None
    rated_by: str | None
    rated_at: str | None
    cost_rub_micros: int | None
    created_at: str
    sources: tuple[ShadowSource, ...] = ()

    @property
    def failed(self) -> bool:
        return self.run_state == STATE_FAILED

    @property
    def rated(self) -> bool:
        return self.rating is not None

    @property
    def rateable(self) -> bool:
        """Two lists to choose between: a draft of v1 and a pool of v2."""

        return self.v1_side is not None and not self.failed

    @property
    def marked(self) -> int:
        return sum(1 for source in self.sources if source.label is not None)

    @property
    def fully_marked(self) -> bool:
        return all(source.label is not None for source in self.sources)

    @property
    def state(self) -> str:
        if self.failed:
            return DAY_FAILED
        if self.v1_side is None:
            return DAY_SINGLE
        return DAY_RATED if self.rated else DAY_OPEN

    @property
    def choice(self) -> str | None:
        """The side the owner chose, read back from the rating."""

        return choice_of(self.rating, self.v1_side)

    def lists(self) -> list[tuple[str | None, str]]:
        """`(side, list)` in the order shown: «А» first; the list of v2 alone without a side."""

        if self.failed:
            return []
        if self.v1_side is None:
            return [(None, LIST_V2)]
        if self.v1_side == SIDE_A:
            return [(SIDE_A, LIST_V1), (SIDE_B, LIST_V2)]
        return [(SIDE_A, LIST_V2), (SIDE_B, LIST_V1)]

    def sources_of(self, list_side: str) -> list[ShadowSource]:
        return sorted((source for source in self.sources if source.list_side == list_side), key=lambda source: source.position)


@dataclass(frozen=True, slots=True)
class ShadowDay:
    """What the desk is told of an owner's post date: its state, its comparison and, when it may be shown, a price.

    `price` -- the run's price in micro-roubles, `None` while it is not shown
    or cannot be measured; `priced` -- whether it is shown at all (after the
    rating; for the list of v2 alone, once every source is marked).
    """

    owner: str
    post_date: str
    state: str
    comparison: Comparison | None = None
    reason: str | None = None
    priced: bool = False
    price: int | None = None


# --- pure helpers -----------------------------------------------------------------------------


def clip(text: str | None, limit: int) -> str:
    """One line of single spaces, cut at a word with an ellipsis to fit `limit` characters."""

    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    piece = value[: limit - 1]
    space = piece.rfind(" ")
    if space > limit // 2:
        piece = piece[:space]
    return piece.rstrip(" ,;:-–—") + "…"


def display_host(host: str | None, url: str) -> str:
    """The site as a reader writes it: no `www.`, an internationalised name in its own letters."""

    value = host or host_of(url) or (urlsplit(url).hostname or "")
    try:
        return value.encode("ascii").decode("idna") if "xn--" in value else value
    except UnicodeError:
        return value


def url_key(url: str) -> str:
    """What makes two addresses one source: the canonical address of v1 (`canonicalize_url`)."""

    return canonicalize_url(url) or url


def selection_k(params: Mapping[str, Any]) -> int:
    """The places of the run's issue (`params.selection.k`, step DS-3.3), `DEFAULT_K` without them."""

    selection = params.get("selection")
    value = selection.get("k") if isinstance(selection, Mapping) else None
    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= K_MAX:
        return value
    return DEFAULT_K


def issue_of(entries: Sequence[PoolEntry], k: int) -> list[PoolEntry]:
    """The list of v2: the issue the ranking marked, in its slots -- or, a pool ranked without the marks, its first `k`."""

    def rank(entry: PoolEntry) -> int:
        return entry.rank if entry.rank is not None else 10**9

    if any(isinstance(entry.features.get(FEATURE_POOL), str) for entry in entries):
        issue = [entry for entry in entries if entry.features.get(FEATURE_POOL) == POOL_ISSUE]

        def slot(entry: PoolEntry) -> tuple[int, int]:
            value = entry.features.get(FEATURE_SLOT)
            return (value if isinstance(value, int) and not isinstance(value, bool) else 10**9, rank(entry))

        return sorted(issue, key=slot)[:k]
    return sorted(entries, key=rank)[:k]


def verdict_of(choice: str, v1_side: str) -> str:
    """The owner's choice of a side as v2 against v1."""

    if choice == CHOICE_SAME:
        return RATING_SAME
    return RATING_WORSE if choice == v1_side else RATING_BETTER


def choice_of(rating: str | None, v1_side: str | None) -> str | None:
    if rating is None or v1_side is None:
        return None
    if rating == RATING_SAME:
        return CHOICE_SAME
    v2_side = SIDE_B if v1_side == SIDE_A else SIDE_A
    return v2_side if rating == RATING_BETTER else v1_side


def wilson(successes: int, total: int, z: float = _Z95) -> tuple[float, float] | None:
    """The Wilson score interval of a share, 95 % by default; `None` for no trials."""

    if total <= 0:
        return None
    share = successes / total
    spread = z * z / total
    centre = (share + spread / 2) / (1 + spread)
    half = z * sqrt(share * (1 - share) / total + spread / (4 * total)) / (1 + spread)
    return (max(0.0, centre - half), min(1.0, centre + half))


def sign_test_p(better: int, worse: int) -> float | None:
    """The exact two-sided sign test of «better» against «worse», the ties dropped (R-D17); `None` with neither."""

    trials = better + worse
    if trials <= 0:
        return None
    tail = sum(comb(trials, index) for index in range(min(better, worse) + 1)) / 2**trials
    return min(1.0, 2 * tail)


def _row_source(row: sqlite3.Row) -> ShadowSource:
    return ShadowSource(
        id=int(row["id"]),
        list_side=str(row["list_side"]),
        position=int(row["position"]),
        url=str(row["source_url"]),
        host=str(row["source_host"]),
        title=str(row["title"]),
        excerpt=str(row["excerpt"]),
        label=int(row["label"]) if row["label"] is not None else None,
        labeled_by=row["labeled_by"],
        labeled_at=row["labeled_at"],
    )


def _row_comparison(row: sqlite3.Row, sources: Iterable[ShadowSource]) -> Comparison:
    return Comparison(
        id=int(row["id"]),
        account_id=str(row["account_id"]),
        post_date=str(row["post_date"]),
        topic_slug=str(row["topic_slug"]),
        run_id=str(row["run_id"]),
        run_state=str(row["run_state"]),
        run_reason=row["run_reason"],
        draft_id=row["draft_id"],
        v1_side=row["v1_side"],
        k=int(row["k"]),
        rating=row["rating"],
        rated_by=row["rated_by"],
        rated_at=row["rated_at"],
        cost_rub_micros=int(row["cost_rub_micros"]) if row["cost_rub_micros"] is not None else None,
        created_at=str(row["created_at"]),
        sources=tuple(sources),
    )


def _params(text: Any) -> dict[str, Any]:
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


@dataclass(frozen=True, slots=True)
class _Shown:
    """A source about to be written: its list, its place, what is shown of it."""

    list_side: str
    position: int
    url: str
    host: str
    title: str
    excerpt: str


def _v1_sources(links: Iterable[Mapping[str, Any]]) -> list[_Shown]:
    shown: list[_Shown] = []
    for link in links:
        url = canonicalize_url(str(link.get("url") or ""))
        if not url:
            continue
        shown.append(
            _Shown(
                LIST_V1, len(shown) + 1, url, display_host(None, url),
                clip(str(link.get("title") or "") or url, TITLE_MAX_CHARS), "",
            )
        )
    return shown


def _v2_sources(entries: Iterable[PoolEntry]) -> list[_Shown]:
    shown: list[_Shown] = []
    for entry in entries:
        url = str(entry.url or "").strip()
        if not canonicalize_url(url):
            continue
        excerpt = excerpt_of(entry.lead, at_most=EXCERPT_MAX_CHARS) if entry.lead else ""
        shown.append(
            _Shown(
                LIST_V2, len(shown) + 1, url, display_host(entry.host, url),
                clip(entry.title or url, TITLE_MAX_CHARS), clip(excerpt, EXCERPT_MAX_CHARS),
            )
        )
    return shown


# --- the desk ---------------------------------------------------------------------------------


class ShadowDesk:
    """The comparisons of the owners' shadow days: built, read, marked, rated. Stateless: one per call.

    `rng` draws the side of v1 (`random.SystemRandom` by default) and `clock`
    is naive UTC: the tests' seams.
    """

    def __init__(
        self,
        service: AINewsService,
        *,
        rng: random.Random | None = None,
        clock: Callable[[], datetime] = utc_now_naive,
    ) -> None:
        self.service = service
        self.rng = rng if rng is not None else random.SystemRandom()
        self.clock = clock

    @property
    def db(self):
        return self.service.db

    # --- reading -----------------------------------------------------------------------------

    def _comparison_row(self, *, owner: str, post_date: str | None = None, comparison_id: int | None = None) -> Comparison | None:
        with self.db.lock:
            if comparison_id is not None:
                row = self.db.conn.execute(
                    "SELECT * FROM discovery_shadow_comparisons WHERE id = ? AND account_id = ?", (comparison_id, owner)
                ).fetchone()
            else:
                row = self.db.conn.execute(
                    "SELECT * FROM discovery_shadow_comparisons WHERE account_id = ? AND post_date = ?", (owner, post_date)
                ).fetchone()
            if row is None:
                return None
            sources = self.db.conn.execute(
                "SELECT * FROM discovery_shadow_ratings WHERE comparison_id = ? ORDER BY id", (int(row["id"]),)
            ).fetchall()
        return _row_comparison(row, (_row_source(source) for source in sources))

    def comparison(self, owner: str, comparison_id: int) -> Comparison:
        """The owner's comparison by its number; another owner's does not exist (I-D1)."""

        found = self._comparison_row(owner=owner, comparison_id=comparison_id)
        if found is None:
            raise ValueError(NOT_FOUND)
        return found

    def _shadow_runs(self, owner: str, post_date: str) -> list[sqlite3.Row]:
        """The owner's runs of the shadow for a post date, oldest first: a run's mode is the one it was claimed in."""

        with self.db.lock:
            return self.db.conn.execute(
                "SELECT run_id, state, reason, topic_slug, params_json, generate_at FROM discovery_runs "
                "WHERE account_id = ? AND post_date = ? AND mode = ? ORDER BY id",
                (owner, post_date, modes.MODE_SHADOW),
            ).fetchall()

    def _first_draft(self, owner: str, post_date: str) -> sqlite3.Row | None:
        """The first draft v1 wrote for the day: a regeneration is the moderator's, the first one v1's own."""

        owned = "owner_account_id = ?"
        if owner == self.service.admin_account_id:
            # An ownerless row is the administrator's (`owner_scope.owner_filter`).
            owned = "(owner_account_id = ? OR owner_account_id IS NULL)"
        with self.db.lock:
            return self.db.conn.execute(
                f"SELECT draft_id, source_links_json FROM post_drafts WHERE scheduled_post_date = ? AND {owned} "
                "ORDER BY (parent_draft_id IS NOT NULL), created_at, draft_id LIMIT 1",
                (post_date, owner),
            ).fetchone()

    def run_price(self, run_id: str) -> int | None:
        """What the run has cost, in micro-roubles: its ledger rows (owner kind `discovery_run`), dollars at the
        administrator's rate; `None` when a part of it is in a currency without a rate."""

        with self.db.lock:
            fx = parse_fx(self.db.read_runtime_setting(BUDGET_FX_SETTING_KEY))
        micros, unconverted = to_rub(limits.run_spend(self.db, run_id), fx)
        return None if unconverted else micros

    def day(self, owner: str, post_date: str, *, now: datetime | None = None) -> ShadowDay:
        """The owner's post date as the desk shows it: its comparison -- built now if it is due -- or why there is none."""

        try:
            self.build_day(owner, post_date, now=now)
        except Exception:
            # The job builds it again within a minute; the desk still shows what there is.
            logger.exception("discovery shadow: a comparison could not be built for the desk")
        comparison = self._comparison_row(owner=owner, post_date=post_date)
        if comparison is not None:
            return self._shown(comparison)
        runs = self._shadow_runs(owner, post_date)
        if not runs:
            return ShadowDay(owner, post_date, DAY_NONE)
        if any(run["state"] in ACTIVE_STATES for run in runs):
            return ShadowDay(owner, post_date, DAY_RUNNING)
        return ShadowDay(owner, post_date, DAY_PENDING)

    def _shown(self, comparison: Comparison) -> ShadowDay:
        state = comparison.state
        if state == DAY_RATED:
            return ShadowDay(
                comparison.account_id, comparison.post_date, state, comparison, priced=True, price=comparison.cost_rub_micros
            )
        if state == DAY_SINGLE and comparison.fully_marked:
            # One list, nothing to hide: its price once the owner has marked it (R-D48).
            return ShadowDay(
                comparison.account_id, comparison.post_date, state, comparison, priced=True,
                price=self.run_price(comparison.run_id),
            )
        return ShadowDay(comparison.account_id, comparison.post_date, state, comparison, reason=comparison.run_reason)

    # --- building ----------------------------------------------------------------------------

    def build_due(
        self, *, now: datetime | None = None, until: Callable[[], bool] | None = None, wait: bool = True
    ) -> dict[str, int] | None:
        """The comparisons of the decided days of the shadow not built yet, oldest first. What happened, by outcome.

        `wait=False` -- the job's turn: the look for what is due does not wait
        for `db.lock`; a writer holding it (a cover being drawn) makes it
        `None`, and the next turn looks again. A turn with nothing due never
        waits for the database, so no register or cutoff of a later step does.
        """

        moment = now or self.clock()
        since = (moment.date() - timedelta(days=BUILD_DAYS)).isoformat()
        active = ", ".join("?" for _ in ACTIVE_STATES)
        if not self.db.lock.acquire(blocking=wait):
            return None
        try:
            days = self.db.conn.execute(
                "SELECT r.account_id, r.post_date FROM discovery_runs r "
                "WHERE r.mode = ? AND r.post_date >= ? AND NOT EXISTS ("
                "  SELECT 1 FROM discovery_shadow_comparisons c WHERE c.account_id = r.account_id AND c.post_date = r.post_date"
                ") GROUP BY r.account_id, r.post_date "
                f"HAVING SUM(r.state IN ({active})) = 0 ORDER BY r.post_date, r.account_id",
                (modes.MODE_SHADOW, since, *ACTIVE_STATES),
            ).fetchall()
        finally:
            self.db.lock.release()
        report: Counter[str] = Counter()
        for day in days:
            if until is not None and until():
                break
            try:
                report[self.build_day(str(day["account_id"]), str(day["post_date"]), now=moment)] += 1
            except Exception:
                # One owner's day never stops the others; the log names no source (I-D12).
                logger.exception("discovery shadow: a comparison could not be built")
                report["failed"] += 1
        return dict(report)

    def build_day(self, owner: str, post_date: str, *, now: datetime | None = None) -> str:
        """The comparison of an owner's post date, written once it is due. What happened, as a code."""

        moment = now or self.clock()
        runs = self._shadow_runs(owner, post_date)
        if not runs:
            return NO_RUN
        if any(run["state"] in ACTIVE_STATES for run in runs):
            return RUNNING
        if self._comparison_row(owner=owner, post_date=post_date) is not None:
            return EXISTS
        pooled = [run for run in runs if run["state"] in POOL_STATES]
        run = pooled[-1] if pooled else runs[-1]
        params = _params(run["params_json"])
        k = selection_k(params)
        if not pooled:
            # No pool that day: a loss of G-S3 kept for good, nothing to show or mark.
            return self._insert(owner, post_date, run, STATE_FAILED, run["reason"], None, None, k, [])
        store = self.service.discovery_store
        if store is None:
            # The pool cannot be read now; the day waits for its file rather than counting as empty.
            return NO_STORE
        draft = self._first_draft(owner, post_date)
        if draft is None and not self._draft_wait_over(run, moment):
            return WAITING_DRAFT
        pool = read_pool(self.db, store, run_id=str(run["run_id"]), account_id=owner)
        reason = run["reason"] if pool is not None else CODE_POOL_MISSING
        second = _v2_sources(issue_of(pool or [], k))
        if draft is None:
            return self._insert(owner, post_date, run, str(run["state"]), reason, None, None, k, second)
        with self.db.lock:
            links = resolve_source_links_json(self.db, draft["source_links_json"])
        first = _v1_sources(links)
        side = self.rng.choice(SIDES)
        # Written in the order shown, «А» first: the ids say nothing of which list is v1.
        ordered = first + second if side == SIDE_A else second + first
        return self._insert(owner, post_date, run, str(run["state"]), reason, str(draft["draft_id"]), side, k, ordered)

    @staticmethod
    def _draft_wait_over(run: sqlite3.Row, now: datetime) -> bool:
        try:
            window = datetime.fromisoformat(str(run["generate_at"])) if run["generate_at"] else None
        except ValueError:
            window = None
        return window is None or now >= window + DRAFT_WAIT

    def _insert(
        self,
        owner: str,
        post_date: str,
        run: sqlite3.Row,
        run_state: str,
        reason: str | None,
        draft_id: str | None,
        side: str | None,
        k: int,
        shown: Sequence[_Shown],
    ) -> str:
        stamp = self.clock().isoformat()
        with self.db.lock:
            cursor = self.db.conn.execute(
                "INSERT INTO discovery_shadow_comparisons(account_id, post_date, topic_slug, run_id, run_state, run_reason, "
                "draft_id, v1_side, k, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (owner, post_date, str(run["topic_slug"]), str(run["run_id"]), run_state, reason, draft_id, side, k, stamp),
            )
            if cursor.rowcount != 1:
                # Another thread built it first: the job and the desk build the same row once.
                self.db.conn.commit()
                return EXISTS
            comparison = int(cursor.lastrowid)
            self.db.conn.executemany(
                "INSERT INTO discovery_shadow_ratings(comparison_id, list_side, position, source_url, source_host, title, "
                "excerpt, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (comparison, item.list_side, item.position, item.url, item.host, item.title, item.excerpt, stamp)
                    for item in shown
                ],
            )
            self.db.conn.commit()
        if run_state == STATE_FAILED:
            return BUILT_FAILED
        return BUILT if side is not None else BUILT_SINGLE

    # --- the owner's marks and rating --------------------------------------------------------

    def label(
        self, owner: str, comparison_id: int, source_id: int, label: int | None, *, actor: str, now: datetime | None = None
    ) -> ShadowDay:
        """Mark a source -- 2, 1 or 0, or `None` to clear it -- and the same source in the other list with it."""

        if label is not None and (isinstance(label, bool) or label not in LABELS):
            raise ValueError("a mark of a source must be 0, 1 or 2")
        stamp = (now or self.clock()).isoformat()
        with self.db.lock:
            comparison = self._comparison_row(owner=owner, comparison_id=comparison_id)
            if comparison is None:
                raise ValueError(NOT_FOUND)
            if comparison.rated:
                raise ValueError(ALREADY_RATED)
            target = next((source for source in comparison.sources if source.id == source_id), None)
            if target is None:
                raise ValueError(SOURCE_NOT_FOUND)
            key = url_key(target.url)
            same = [source.id for source in comparison.sources if url_key(source.url) == key]
            marks = (label, actor, stamp) if label is not None else (None, None, None)
            self.db.conn.executemany(
                "UPDATE discovery_shadow_ratings SET label = ?, labeled_by = ?, labeled_at = ? WHERE id = ? AND comparison_id = ?",
                [(*marks, row_id, comparison.id) for row_id in same],
            )
            self.db.conn.commit()
        return self._shown(self.comparison(owner, comparison_id))

    def rate(self, owner: str, comparison_id: int, choice: str, *, actor: str, now: datetime | None = None) -> ShadowDay:
        """The owner's choice between the lists -- «А», «Б» or «одинаково» -- once; the marks are fixed with it."""

        if choice not in CHOICES:
            raise ValueError("a rating must be A, B or same")
        comparison = self.comparison(owner, comparison_id)
        if comparison.rated:
            raise ValueError(ALREADY_RATED)
        if not comparison.rateable or comparison.v1_side is None:
            raise ValueError(NOT_RATEABLE)
        if not comparison.fully_marked:
            raise ValueError(NOT_MARKED)
        # The price at the rating (R-D48): read before the row is written, outside its statement.
        price = self.run_price(comparison.run_id)
        stamp = (now or self.clock()).isoformat()
        with self.db.lock:
            cursor = self.db.conn.execute(
                "UPDATE discovery_shadow_comparisons SET rating = ?, rated_by = ?, rated_at = ?, cost_rub_micros = ? "
                "WHERE id = ? AND account_id = ? AND rating IS NULL AND NOT EXISTS ("
                "  SELECT 1 FROM discovery_shadow_ratings WHERE comparison_id = ? AND label IS NULL)",
                (verdict_of(choice, comparison.v1_side), actor, stamp, price, comparison.id, owner, comparison.id),
            )
            self.db.conn.commit()
        if cursor.rowcount != 1:
            # Rated or a mark cleared meanwhile, from another tab.
            current = self.comparison(owner, comparison_id)
            raise ValueError(ALREADY_RATED if current.rated else NOT_MARKED)
        return self._shown(self.comparison(owner, comparison_id))

    # --- the administrator ---------------------------------------------------------------------

    def listing(self, *, date_from: date, date_to: date, owner: str | None = None, limit: int = 500) -> list[Comparison]:
        """Every owner's comparisons in a window of post dates, newest first, or one owner's."""

        query = "SELECT * FROM discovery_shadow_comparisons WHERE post_date BETWEEN ? AND ?"
        params: list[Any] = [date_from.isoformat(), date_to.isoformat()]
        if owner is not None:
            query += " AND account_id = ?"
            params.append(owner)
        with self.db.lock:
            rows = self.db.conn.execute(query + " ORDER BY post_date DESC, account_id LIMIT ?", (*params, limit)).fetchall()
            ids = [int(row["id"]) for row in rows]
            sources: dict[int, list[ShadowSource]] = {}
            for start in range(0, len(ids), 400):
                chunk = ids[start : start + 400]
                for source in self.db.conn.execute(
                    f"SELECT * FROM discovery_shadow_ratings WHERE comparison_id IN ({', '.join('?' for _ in chunk)}) ORDER BY id",
                    chunk,
                ).fetchall():
                    sources.setdefault(int(source["comparison_id"]), []).append(_row_source(source))
        return [_row_comparison(row, sources.get(int(row["id"]), [])) for row in rows]


# --- gate G-S3 --------------------------------------------------------------------------------

# One row a comparison: the counts of its two lists. The gate counts every
# weekday of the window -- the runs are weekdays' anyway (`day_decision`).
DAYS_SQL = """
SELECT c.id, c.account_id, c.topic_slug, c.post_date, c.run_state, c.k, c.rating,
       COUNT(CASE WHEN r.list_side = 'v2' THEN 1 END) AS shown_v2,
       COUNT(CASE WHEN r.list_side = 'v2' AND r.label IS NOT NULL THEN 1 END) AS labeled_v2,
       COUNT(CASE WHEN r.list_side = 'v2' AND r.label >= 1 THEN 1 END) AS relevant_v2,
       COUNT(CASE WHEN r.list_side = 'v1' AND r.label IS NOT NULL THEN 1 END) AS labeled_v1,
       COUNT(CASE WHEN r.list_side = 'v1' AND r.label >= 1 THEN 1 END) AS relevant_v1
FROM discovery_shadow_comparisons c
LEFT JOIN discovery_shadow_ratings r ON r.comparison_id = c.id
WHERE c.post_date BETWEEN :date_from AND :date_to
  AND CAST(strftime('%w', c.post_date) AS INTEGER) BETWEEN 1 AND 5
  AND (:owner IS NULL OR c.account_id = :owner)
GROUP BY c.id
"""

# The gate over those rows (R-D17, `09` §3.2 and §3.4). P@k of a day -- the
# share of the marked sources of v2 marked 1 or 2; a failed run and an empty
# issue are 0, a day nothing of which is marked waits outside the mean (the
# coverage says how many). Pooled, a failed run and an empty issue miss all
# `k` of their places. The coverage -- the marked sources of v2 among the
# shown. The comparison -- the ratings, `better` against `worse`, ties apart.
GATE_SQL = f"""
WITH days AS ({DAYS_SQL})
SELECT {{group_columns}}
  COUNT(*) AS days,
  COALESCE(SUM(run_state = 'failed'), 0) AS failed,
  COALESCE(SUM(run_state <> 'failed' AND shown_v2 = 0), 0) AS empty_issue,
  COALESCE(SUM(run_state <> 'failed' AND shown_v2 > 0 AND labeled_v2 = 0), 0) AS unlabeled_days,
  AVG(CASE WHEN run_state = 'failed' OR shown_v2 = 0 THEN 0.0
           WHEN labeled_v2 = 0 THEN NULL
           ELSE CAST(relevant_v2 AS REAL) / labeled_v2 END) AS precision_mean,
  COUNT(CASE WHEN run_state = 'failed' OR shown_v2 = 0 OR labeled_v2 > 0 THEN 1 END) AS precision_days,
  COALESCE(SUM(relevant_v2), 0) AS relevant_v2,
  COALESCE(SUM(labeled_v2), 0) AS labeled_v2,
  COALESCE(SUM(shown_v2), 0) AS shown_v2,
  COALESCE(SUM(CASE WHEN run_state = 'failed' OR shown_v2 = 0 THEN k ELSE 0 END), 0) AS missed_slots,
  AVG(CASE WHEN labeled_v1 > 0 THEN CAST(relevant_v1 AS REAL) / labeled_v1 END) AS precision_v1_mean,
  COALESCE(SUM(rating IS NOT NULL), 0) AS rated,
  COALESCE(SUM(rating = 'better'), 0) AS better,
  COALESCE(SUM(rating = 'same'), 0) AS same,
  COALESCE(SUM(rating = 'worse'), 0) AS worse
FROM days
{{group_by}}
"""


def _share(part: int, whole: int) -> float | None:
    return part / whole if whole > 0 else None


def _interval(bounds: tuple[float, float] | None) -> list[float] | None:
    return [round(bounds[0], 4), round(bounds[1], 4)] if bounds is not None else None


def _gate_numbers(row: Mapping[str, Any]) -> dict[str, Any]:
    judged = int(row["labeled_v2"]) + int(row["missed_slots"])
    better, worse = int(row["better"]), int(row["worse"])
    mean = row["precision_mean"]
    v1_mean = row["precision_v1_mean"]
    return {
        "days": int(row["days"]),
        "failed": int(row["failed"]),
        "empty_issue": int(row["empty_issue"]),
        "unlabeled_days": int(row["unlabeled_days"]),
        "precision": {
            "mean": round(float(mean), 4) if mean is not None else None,
            "days": int(row["precision_days"]),
            "relevant": int(row["relevant_v2"]),
            "judged": judged,
            "pooled": _share(int(row["relevant_v2"]), judged),
            "wilson95": _interval(wilson(int(row["relevant_v2"]), judged)),
        },
        "coverage": {
            "labeled": int(row["labeled_v2"]),
            "shown": int(row["shown_v2"]),
            "value": _share(int(row["labeled_v2"]), int(row["shown_v2"])),
            "wilson95": _interval(wilson(int(row["labeled_v2"]), int(row["shown_v2"]))),
        },
        # The marks of v1 are a reference: the lists are marked alike so a mark does not name them.
        "precision_v1": {"mean": round(float(v1_mean), 4) if v1_mean is not None else None},
        "comparison": {
            "rated": int(row["rated"]),
            "better": better,
            "same": int(row["same"]),
            "worse": worse,
            "better_share": _share(better, better + worse),
            "wilson95": _interval(wilson(better, better + worse)),
            "sign_test_p": sign_test_p(better, worse),
        },
    }


def gate_metrics(db: Any, *, date_from: date, date_to: date, owner: str | None = None) -> dict[str, Any]:
    """Gate G-S3 over a window of post dates, all owners or one: overall and by owner and topic.

    Read from the two shadow tables alone (schema S3a): the runs they name go
    after 90 days, the metric does not. The thresholds are the act's to apply;
    narrow and regional topics have their own (R-D17).
    """

    values = {"date_from": date_from.isoformat(), "date_to": date_to.isoformat(), "owner": owner}
    overall_sql = GATE_SQL.format(group_columns="", group_by="")
    topics_sql = GATE_SQL.format(
        group_columns="account_id, topic_slug,", group_by="GROUP BY account_id, topic_slug ORDER BY account_id, topic_slug"
    )
    with db.lock:
        overall = db.conn.execute(overall_sql, values).fetchone()
        topics = db.conn.execute(topics_sql, values).fetchall()
    return {
        "thresholds": {"precision": GATE_PRECISION, "precision_narrow": GATE_PRECISION_NARROW, "coverage": GATE_COVERAGE},
        "overall": _gate_numbers(overall),
        "by_topic": [
            {"account_id": str(row["account_id"]), "topic_slug": str(row["topic_slug"]), **_gate_numbers(row)}
            for row in topics
        ],
    }
