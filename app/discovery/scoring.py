"""The ranking of a run (step DS-3.3): its vectors, stories, grades and issue, a piece at a time inside its turns.

`docs/discovery/stage2/plan.md` §5 («fetch → extract → M → embed → stories →
grade (L3) → rank»), `05-ranking.md` §3-§5, `06-llm.md` L3 and L7. The run of a
day (`app/discovery/runs.py`) hands it a piece of its slice; the arithmetic
is `app/discovery/ranking.py`, the stories `app/discovery/stories.py`.

**Where it lives in the run's day.** A slice of a run's work, after the
results of a ready operation and the feeds due, does one of:
1. *the vectors* -- of the candidates that have none, or whose «title. lead»
   changed since (a page fetched gives the lead of its text): the shared
   cache first, then AI Studio, 64 texts at most, never past the turn's
   time (`app/discovery/embeddings.py`). The first slice of a run also
   embeds the brief's facets -- the aspects of `include`, the labels and
   scopes (`-query`), the plan's `hyde_texts` (`-doc`, kept in the owner's
   memory), the exclusions -- and the titles the owner published in the last
   14 days. Each candidate keeps, beside the hash of its vector, its
   rel_emb, its nearest aspect and its cosine to the owner's posts
   (`features.vec`, `rel`, `aspect`, `seen`): what the cutoff needs, read from
   the search file and never from the network;
2. *the grades* -- once the grading is open (`DayRuns.grading_open`: the
   plan's search settled and read, or 25 minutes before the cutoff at the
   latest -- the window `G - 55 ... G - 10` of the plan): one packet of the
   top K representatives of the stories by the formula without the grade,
   ten cards, under random ids (`candidate_grades`, DeepSeek); then, for one
   run in ten, the same cards once more in the opposite order -- the monitor
   of the positional bias (`05` §4.3): its grades are counted, not used,
   only its flags are added; then the pairs of the grey zone no shared name
   or number decided, in one packet of their own (`story_pairs`);
3. *the pages* (`runs.py`), in the order of the same formula: the budget of
   80 pages of search results and 40 of feed entries goes to the best.

**The cutoff** (`rank`) is local work: the stories again over everything the
run kept, the joins of the grey zone, the features, `select`, and the pool
in its order -- the issue first (`features.pool = "issue"` and its `slot`,
the lead in slot 1), the stories under it as MMR would go on (`reserve`, role
9's ranks up to 20), the other usable stories by score (`story`), the other
members of every story (`member` -- the confirmations a fact-checker reads),
and what the gate left out (`out`, `features.out` says why). Each row has its
`story_id`, its `score`, its grade (`features.grade`) and its «почему»
(`features.why`): codes and numbers, never free text but the model's own
`why_ru`, kept apart in the grade.

**Money.** Every request -- a vector, a packet, a pair -- is billed inside
`discovery_billing(payer=run.payer, budget=False)` under
`usage_owner("discovery_run", run_id)`: the ledger row names the payer the
run was claimed with (I-D8) and counts towards the run's ceiling, which
`limits.check_run_caps` asks before each step (I-D3). A ceiling reached stops
what is left to pay for: the pool is made of what there is, `partial`, the
ceiling's code among its reasons. No request starts once the turn's time is
spent (G-S2 F-1); a call that started ends at its own deadline (`llm_client`).

**A restart** loses the memory -- the facets, which the next slice embeds
again from the owner's cache or for a few short texts -- and nothing paid
for: every vector is in the shared cache by its hash, every grade in its
candidate's row. A card is marked asked before its packet leaves and is
asked twice at most -- its packet and the one repeat -- so a process that dies
mid-call costs the repeat the card was owed anyway, never a third call.

**Degradations** (`05` §3.8): no vectors -- the formula without the cosine,
the stories of the address and SimHash alone, the brief's words to choose
whom to grade, `vectors_unavailable`; no grades -- the embedding's gate,
`grades_unavailable` (`grades_partial` when cards of the issue went without
one); neither -- an empty issue and a pool ranked by the formula's other
terms, for the tick's fallback. None of them fails the cutoff.

**Level M** (step DS-3.4, `07` §1.2). The flags a candidate came with --
level M's «О-…» and `label_needed` -- are the priors of its grade: the model's
`policy_flags` only add to them (D10). A grade that adds a «З» takes the card
out of the run there and then -- its row gone, the journal row of its page
load naming the category, the run counting it (`DayRuns.took_out`) -- so it is
never in the pool. No grade means the embedding's gate only for a card level M
lets through unchecked: in a restricted topic -- the topic's or its niche's
verdict -- nothing without a grade reaches the issue, nor anything a
dictionary recognised in an allowed one (`ranking.Card.needs_grade`); such a
card is `out` as `unchecked`.

**The thin day** (step DS-3.5, `99` C8, `05` §3.6). `evaluate` judges the
graded pool before the cutoff -- the issue it would give now, by the profile's
window, and whether grades of the top K are still to come: what the shortfall
round of `search_on_shortfall` is decided by (`DayRuns`). The round brings a
packet of grades of its own beyond K and its slack, and what it brings -- a
search of two weeks -- counts only with a date of its page within the window
(`99` C4): `undated` otherwise. At the cutoff `rank` climbs the rung of the
window: an issue short of k by the profile's window is ranked again over 72
hours, for this run alone, and kept when it holds more; a card older than the
profile's window is marked (`why.window_extended`) so its date shows. Its
`ladder` -- the found, k, the rung of the window, the outcome -- goes to the
run's `counters_json.ladder`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.discovery import limits, modes
from app.discovery import ranking as rk
from app.discovery.brief import NICHE_SLUG, BriefVersion, normalize_domain
from app.discovery.catalog import TIERS, host_matches
from app.discovery.embeddings import FAILED, REASON_NOT_CONFIGURED, EmbeddingClient, EmbeddingsRefused, document_text, prepare_text
from app.discovery.extract import FLAG_DATE_CONFLICT, STATUS_TEXT, journal_material, text_language
from app.discovery.llm_client import Completion, DiscoveryChat
from app.discovery.paid import BillingRefused, discovery_billing
from app.discovery.planner import TopicView, topic_view, word_keys
from app.discovery.policy.catalogue import RESTRICTED_CODES, TIER_RESTRICTED
from app.discovery.policy.gates import BLOCK, GateDecision
from app.discovery.policy.material_level import LABEL_NEEDED, REASON_GRADE, M
from app.discovery.store import SELECTED_VECTOR_DAYS, PoolEntry, StoryRow, text_digest, url_digest
from app.discovery.stories import GreyPair, Story, StoryCandidate, StoryResult, build_stories, url_key
from app.editorial_review import parse_json_object
from app.prompts.grades import CANDIDATE_GRADES, PAIRS_MAX, STORY_PAIRS
from app.usage_tracking import usage_owner, usage_scope

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.discovery.runs import DayRun, DayRuns
    from app.discovery.store import DiscoveryStore
    from app.service import AINewsService

logger = logging.getLogger(__name__)

# Who the ledger names for the steps of a run (as `app/discovery/runs.py`).
ACTOR = "system:discovery-run"
TRIGGER = "discovery_run"
# The kinds of the calls on the ledger and in `STRUCTURED_CHAT_KINDS`.
KIND_GRADES = "candidate_grades"
KIND_PAIRS = "story_pairs"
# `06` L8.4: some 50 tokens of answer a card; fifteen cards with a why of 100
# characters in Russian fit with room. A pair is a yes or a no.
GRADES_MAX_TOKENS = 1600
PAIRS_MAX_TOKENS = 600
# A card is asked at most this many times a pass: its packet, and the one repeat (`06` L3.4).
ASKS = 2
# Cards graded beyond K, in packets, for the stories that come after the grading began.
GRADE_SLACK = 1
# The pairs of the grey zone: one packet a run, ten pairs at most, the start of
# each lead -- enough to tell one event from two. Some 3 000 tokens in, under
# 0.1 RUB at DeepSeek's peak (`05` §2.2 put the layer at 0.02-0.05 RUB an issue).
PAIR_CALLS = 1
PAIR_LEAD_CHARS = 300
# The texts embedded in one slice, and the slice's time (as a fetch's slice).
EMBED_PER_SLICE = 64
SLICE_SECONDS = 12.0
# A provider not configured, or a request refused before it was sent, is asked again this much later.
VECTORS_RETRY = timedelta(minutes=10)
GRADES_RETRY = timedelta(minutes=10)
# Two names or numbers in common decide a pair of the grey zone without the model (`05` §2.2, layer 3).
ANCHORS_TO_JOIN = 2

# The places of the pool (`features.pool`) -- what step 3.6b reads.
POOL_ISSUE = "issue"
POOL_RESERVE = "reserve"
POOL_STORY = "story"
POOL_MEMBER = "member"
POOL_OUT = "out"

# Why a run is `partial` because of its ranking -- codes beside those of `runs.py`.
CODE_VECTORS_UNAVAILABLE = "vectors_unavailable"
CODE_GRADES_UNAVAILABLE = "grades_unavailable"
CODE_GRADES_PARTIAL = "grades_partial"
# The trace's codes of a step that did not go.
CODE_VECTORS_OFF = "vectors_not_configured"
CODE_VECTORS_REFUSED = "vectors_refused"
CODE_GRADES_OFF = "grades_not_configured"
CODE_BILLING_REFUSED = "ranking_billing_refused"

# Why a candidate is out of the issue (`features.out`).
OUT_OFF_TOPIC = "off_topic"
OUT_NOT_NEWS = "not_news"
OUT_OLD = "old"
OUT_SEEN = "published"
OUT_FORBIDDEN = "forbidden"
OUT_UNGRADED = "ungraded"
# No grade, and level M lets nothing through without one here (step DS-3.4).
OUT_UNCHECKED = "unchecked"
# A result of the shortfall round without a date of its page (`99` C4: «дата со страницы ≤ 72 ч»).
OUT_UNDATED = "undated"
_RESTRICTED = frozenset(RESTRICTED_CODES)
# The shortfall round's own packet of grades beyond K and its slack (`99` C8, step DS-3.5).
ROUND_SLACK = 1

# The anchors of layer 3: numbers of two digits or more (not a year), names in Latin letters.
_NUMBER = re.compile(r"(?<![\w.,])\d[\d.,]*\d(?!\w)")
_NAME = re.compile(r"\b[A-Z][A-Za-z0-9&]*[A-Za-z0-9](?:[-'][A-Za-z0-9]+)*\b")
_YEAR = re.compile(r"^(19|20)\d\d$")
# Capitalised words of English that are no names: a sentence starts with them.
_NOT_NAMES = frozenset(
    "a an the this that these those it its in on at of for to from by with and or but as is are was were be been "
    "has have had will would can could may might new how why what when where who which after before over under "
    "more most says said report reports".split()
)


# --- what a run keeps in memory -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Facets:
    """The brief's vectors: `(aspect number or None, unit vector)` of what to include, and the exclusions'."""

    include: tuple[tuple[int | None, tuple[float, ...]], ...]
    exclude: tuple[tuple[float, ...], ...]

    def relevance(self, vector: Sequence[float], penalty: float) -> tuple[float | None, int | None]:
        """rel_emb -- the closest facet, less how much closer an exclusion stands -- and the nearest aspect's number."""

        if not self.include:
            return None, None
        best = -1.0
        nearest, nearest_value = None, -1.0
        for number, facet in self.include:
            value = rk.cosine(vector, facet)
            best = max(best, value)
            if number is not None and value > nearest_value:
                nearest, nearest_value = number, value
        worst = max((rk.cosine(vector, facet) for facet in self.exclude), default=-1.0)
        return best - penalty * max(0.0, worst - best), nearest


@dataclass(slots=True)
class _Memory:
    """What the process keeps of a run between its slices; a restart loses it and nothing more."""

    facets: Facets | None = None
    published: tuple[tuple[float, ...], ...] | None = None
    vectors_off_until: datetime | None = None
    grades_off_until: datetime | None = None
    # What the candidates were -- their addresses, texts and vectors, their asks -- when
    # the grading last found nothing to ask: a slice with the same builds no stories again.
    idle: str | None = None
    # The stories last built and what they were built of: the next slice and the
    # cutoff reuse them while nothing they depend on changed (seconds of CPU, `05` §5.2).
    stories: tuple[str, StoryResult] | None = None


@dataclass(slots=True)
class _State:
    """A run's candidates read at once: stories, cards, grades, the preliminary order and the top K."""

    entries: list[PoolEntry]
    by_id: dict[str, PoolEntry]
    stories: list[Story]
    story_of: dict[str, str]
    cards: dict[str, rk.Card]
    reps: list[rk.Card]
    grades: dict[str, rk.Grade]
    prelim: dict[str, float]
    top: list[rk.Card]
    grey: list[GreyPair]
    vectored: int


@dataclass(frozen=True, slots=True)
class Ranked:
    """The cutoff's answer: the pool in its order, the stories' rows, the run's numbers and why it is partial.

    `ladder` -- the cutoff's rungs of the thin day: `k`, `need`, `pool_found`
    (the issue by the profile's window), `window`, `window_hours`, `found`
    (the issue as written), `outcome`.
    """

    entries: list[PoolEntry]
    stories: list[StoryRow]
    assignment: dict[str, str]
    counters: dict[str, Any]
    reasons: list[str]
    selected: list[PoolEntry]
    ladder: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Evaluation:
    """The graded pool judged before the cutoff (`99` C8, the first rung): the issue it gives now, and whether grades are due.

    `found` -- the issue by the profile's window; `waiting` -- cards of the top
    K the grading still has to ask, while it may ask.
    """

    found: int
    k: int
    waiting: bool


# --- reading a candidate --------------------------------------------------------------------------


def candidate_text(entry: PoolEntry) -> str:
    """What a candidate's vector is made of (`05` §1.5): «title. lead», no site and no date."""

    return prepare_text(document_text(entry.title, entry.lead))


def _features(entry: PoolEntry) -> dict[str, Any]:
    return dict(entry.features or {})


def _grade(entry: PoolEntry, key: str = "grade") -> rk.Grade | None:
    return rk.Grade.from_json(_features(entry).get(key))


def _graded(entry: PoolEntry, key: str = "grade") -> bool:
    grade = _grade(entry, key)
    return grade is not None and grade.relevance is not None


def _asked(entry: PoolEntry, key: str = "asked") -> int:
    value = _features(entry).get(key)
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else 0


def _moment(value: str | None) -> datetime | None:
    """A published date as kept: the moment, or the start of the day a day alone names."""

    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def anchors(*texts: str | None) -> set[str]:
    """The names and numbers a text names (`05` §2.2, layer 3): numbers of two digits or more but years, Latin names."""

    found: set[str] = set()
    for text in texts:
        if not text:
            continue
        for number in _NUMBER.findall(text):
            digits = number.replace(",", ".").strip(".")
            if not _YEAR.match(digits):
                found.add(f"#{digits}")
        for word in _NAME.findall(text):
            if word.casefold() not in _NOT_NAMES:
                found.add(word.casefold())
    return found


def _quota_language(entry: PoolEntry) -> str:
    language = (entry.language or "")[:2].lower()
    if not language:
        language = text_language(" ".join(part for part in (entry.title, entry.lead) if part)) or ""
    return language or rk.LANGUAGE_EN


def _addresses(entry: PoolEntry) -> list[str]:
    found = [entry.url]
    for name in ("final_url", "canonical"):
        value = _features(entry).get(name)
        if isinstance(value, str) and value:
            found.append(value)
    return found


def _note(entry: PoolEntry, features: Mapping[str, Any], flags: Iterable[str] | None = None) -> tuple[str, Mapping[str, Any], list[str]]:
    return entry.candidate_id, features, list(flags if flags is not None else entry.flags)


# --- the collaborator ------------------------------------------------------------------------------


class RunScoring:
    """The ranking of the runs of one service. A collaborator of `DayRuns`, on the thread of the `discovery` job.

    `chat` -- a factory of the client of DeepSeek (the tests' seam);
    `embeddings` -- the vectors' client, the service's by default.
    """

    def __init__(
        self,
        runs: DayRuns,
        *,
        chat: Callable[[], DiscoveryChat] | None = None,
        embeddings: EmbeddingClient | None = None,
    ) -> None:
        self.runs = runs
        self._chat = chat
        self._embeddings = embeddings
        self._memory: dict[str, _Memory] = {}

    @property
    def service(self) -> AINewsService:
        return self.runs.service

    @property
    def db(self):
        return self.service.db

    @property
    def embeddings(self) -> EmbeddingClient:
        return self._embeddings or self.service.embeddings

    def chat(self) -> DiscoveryChat:
        if self._chat is not None:
            return self._chat()
        return DiscoveryChat(self.service.settings, record_usage=self.service._store_usage)

    def params(self) -> rk.RankingParams:
        return rk.load_params(self.db)

    def forget(self, run_id: str) -> None:
        self._memory.pop(run_id, None)

    def _memory_of(self, run: DayRun) -> _Memory:
        return self._memory.setdefault(run.run_id, _Memory())

    # --- what a run selects by (R-D34, R-D35) --------------------------------------------------

    def selection_for(self, owner: str, basis: BriefVersion, params: rk.RankingParams | None = None) -> rk.Selection:
        """The owner's k, quota, window and K for a run of this version: fixed at its claim."""

        return rk.selection_for(
            rk.load_profile(self.db, owner),
            basis.brief,
            conditions=basis.conditions,
            owner_ru_percent=self.service.editorial_for(owner).ru_percent,
            params=params or self.params(),
        )

    def _selection(self, run: DayRun, basis: BriefVersion, params: rk.RankingParams) -> rk.Selection:
        return rk.Selection.from_dict(run.params.get("selection")) or self.selection_for(run.account_id, basis, params)

    # --- 1. the vectors ---------------------------------------------------------------------------

    def vectors(self, run: DayRun, store: DiscoveryStore, deadline: float, report: Counter[str]) -> bool:
        """One slice of a run's vectors: the facets and the owner's posts once, then candidates without a current vector.

        Whether anything was made: a slice that made nothing gives its place to the pages.
        """

        memory = self._memory_of(run)
        now = self.runs.clock()
        if memory.vectors_off_until is not None and now < memory.vectors_off_until:
            return False
        entries = store.candidates(run.run_id, run.account_id)
        texts = {entry.candidate_id: candidate_text(entry) for entry in entries}
        todo = [
            entry for entry in entries if texts[entry.candidate_id] and _features(entry).get("vec") != text_digest(texts[entry.candidate_id])
        ]
        if not todo and memory.facets is not None and memory.published is not None and not self._unscored(memory, entries):
            return False
        if self.runs.monotonic() >= deadline:
            return False
        basis = self.service.briefs.query_basis(run.account_id, run.topic_slug)
        if basis is None:
            return False
        params = self.params()
        restricted = basis.tier == "restricted"
        until = min(deadline, self.runs.monotonic() + SLICE_SECONDS)
        client = self.embeddings
        batch = todo[:EMBED_PER_SLICE]
        made = None
        fresh = False
        try:
            with discovery_billing(self.service, run.account_id, payer=run.payer, budget=False):
                with usage_scope(actor=ACTOR, trigger=TRIGGER), usage_owner("discovery_run", run.run_id):
                    if memory.facets is None:
                        limits.check_run_caps(self.service, run_id=run.run_id, now=now)
                        memory.facets = self._facets(client, run, basis, until, restricted)
                        fresh = memory.facets is not None
                    if memory.published is None:
                        limits.check_run_caps(self.service, run_id=run.run_id, now=self.runs.clock())
                        memory.published = self._published_vectors(client, run, params, until, restricted)
                        fresh = fresh or memory.published is not None
                    if batch:
                        limits.check_run_caps(self.service, run_id=run.run_id, now=self.runs.clock())
                        made = client.embed_documents(
                            [texts[entry.candidate_id] for entry in batch], owner=run.account_id, until=until, restricted=restricted
                        )
        except limits.RunCapReached as exc:
            self._stopped(run, exc.code)
            report["ranking_stopped"] += 1
            return False
        except EmbeddingsRefused as exc:
            memory.vectors_off_until = now + VECTORS_RETRY
            self._noted(run, code=CODE_VECTORS_REFUSED, name="vectors_off", value=exc.code)
            return False
        except BillingRefused:
            memory.vectors_off_until = now + VECTORS_RETRY
            self._noted(run, code=CODE_BILLING_REFUSED, name="vectors_off", value=CODE_BILLING_REFUSED)
            return False
        except modes.DiscoveryOff:
            return False
        notes: list[tuple[str, Mapping[str, Any], list[str]]] = []
        ok = failed = 0
        if made is not None:
            for entry, vector in zip(batch, made.vectors, strict=True):
                if vector.ok and vector.values is not None:
                    notes.append(_note(entry, {**_features(entry), "vec": vector.sha256, **self._relevance_of(memory, vector.values, params)}))
                    ok += 1
                elif vector.status == FAILED:
                    failed += 1
            if not ok and made.vectors and all(vector.reason == REASON_NOT_CONFIGURED for vector in made.vectors):
                memory.vectors_off_until = now + VECTORS_RETRY
                self._noted(run, code=CODE_VECTORS_OFF, name="vectors_off", value=REASON_NOT_CONFIGURED)
        # The candidates embedded before the facets or the posts were: their numbers now, from the vectors kept.
        embedded = {entry.candidate_id for entry in batch}
        rescored = self._rescore(store, memory, [entry for entry in entries if entry.candidate_id not in embedded], params)
        if notes or rescored:
            store.note_candidates(run.run_id, run.account_id, notes + rescored, now=self.runs.clock())
        if ok or failed:
            self._count(run, vectors=ok, vector_failed=failed)
        report["vectors"] += ok
        return bool(ok or rescored or fresh)

    def _facets(self, client: EmbeddingClient, run: DayRun, basis: BriefVersion, until: float, restricted: bool) -> Facets | None:
        """The brief's vectors (`05` §3.1): the aspects, labels and scopes by `-query`, `hyde_texts` by `-doc`, the exclusions."""

        view = self._view(run, basis)
        include: list[tuple[int | None, str]] = []
        for number, (ru, en) in enumerate(view.include, start=1):
            include += [(number, text) for text in (ru, en) if text.strip()]
        include += [(None, text) for text in (view.label_ru, view.label_en, view.scope_ru, view.scope_en) if text.strip()]
        hyde = [text for _lang, text in self.runs.planner.cached_hyde(run.account_id, run.topic_slug, run.brief_version) if text.strip()]
        exclude = [text for text in view.exclude if text.strip()]
        if not include and not hyde:
            return Facets((), ())
        made: list[tuple[int | None, tuple[float, ...]]] = []
        outs: list[tuple[float, ...]] = []
        if include or exclude:
            queries = client.embed_queries([text for _number, text in include] + exclude, owner=run.account_id, until=until, restricted=restricted)
            vectors = [rk.unit(vector.values) if vector.ok else None for vector in queries.vectors]
            made += [(number, found) for (number, _text), found in zip(include, vectors[: len(include)], strict=True) if found]
            outs += [found for found in vectors[len(include) :] if found]
        if hyde:
            private = client.embed_private_documents(hyde, owner=run.account_id, until=until, restricted=restricted)
            made += [(None, found) for found in (rk.unit(vector.values) for vector in private.vectors if vector.ok) if found]
        return Facets(tuple(made), tuple(outs)) if made else None

    def _published_vectors(
        self, client: EmbeddingClient, run: DayRun, params: rk.RankingParams, until: float, restricted: bool
    ) -> tuple[tuple[float, ...], ...] | None:
        """The vectors of the titles the owner published in the last days: the memory of novelty (`05` §2.6)."""

        titles = [prepare_text(title) for _url, title in self.published_sources(run.account_id, run.post_date, params.novelty_days)]
        titles = [title for title in titles if title]
        if not titles:
            return ()
        made = client.embed_documents(titles, owner=run.account_id, until=until, restricted=restricted)
        found = tuple(vector for vector in (rk.unit(item.values) for item in made.vectors if item.ok) if vector)
        return found or None

    def _relevance_of(self, memory: _Memory, values: Sequence[float], params: rk.RankingParams) -> dict[str, Any]:
        found: dict[str, Any] = {}
        vector = rk.unit(values)
        if vector is None:
            return found
        if memory.facets is not None:
            relevance, aspect = memory.facets.relevance(vector, params.exclude_penalty)
            found["rel"] = round(relevance, 6) if relevance is not None else None
            found["aspect"] = aspect
        if memory.published is not None:
            found["seen"] = round(max((rk.cosine(vector, other) for other in memory.published), default=-1.0), 6)
        return found

    @staticmethod
    def _unscored(memory: _Memory, entries: Sequence[PoolEntry]) -> list[PoolEntry]:
        """Candidates with a vector whose rel_emb or novelty waits for the facets or the posts the memory now has."""

        return [
            entry
            for entry in entries
            if _features(entry).get("vec")
            and ((memory.facets is not None and "rel" not in _features(entry)) or (memory.published is not None and "seen" not in _features(entry)))
        ]

    def _rescore(
        self, store: DiscoveryStore, memory: _Memory, entries: Sequence[PoolEntry], params: rk.RankingParams
    ) -> list[tuple[str, Mapping[str, Any], list[str]]]:
        missing = self._unscored(memory, entries)
        if not missing:
            return []
        kept = self._kept_vectors(store, [str(_features(entry)["vec"]) for entry in missing])
        notes = []
        for entry in missing:
            values = kept.get(str(_features(entry)["vec"]))
            if values is not None:
                notes.append(_note(entry, {**_features(entry), **self._relevance_of(memory, values, params)}))
        return notes

    def _kept_vectors(self, store: DiscoveryStore, digests: Sequence[str]) -> dict[str, tuple[float, ...]]:
        if not digests:
            return {}
        choice = self.embeddings.choice()
        kept = store.vectors(choice.provider, choice.doc_model, choice.dims, digests, now=self.runs.clock())
        return {digest: found.values for digest, found in kept.items()}

    def published_sources(self, owner: str, post_date: str, days: int) -> list[tuple[str, str]]:
        """The sources of the owner's posts approved or published in the `days` before the run's date: `(address, title)`."""

        try:
            first = (datetime.fromisoformat(post_date) - timedelta(days=days)).date().isoformat()
        except ValueError:
            return []
        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT source_links_json FROM post_drafts WHERE owner_account_id = ? AND state IN ('approved', 'published') "
                "AND scheduled_post_date >= ? AND scheduled_post_date < ?",
                (owner, first, post_date),
            ).fetchall()
        found: list[tuple[str, str]] = []
        for row in rows:
            try:
                links = json.loads(row["source_links_json"] or "[]")
            except ValueError:
                continue
            for link in links if isinstance(links, list) else []:
                if isinstance(link, Mapping) and isinstance(link.get("url"), str):
                    found.append((link["url"], str(link.get("title") or "")))
        return found

    # --- the order of the pages -------------------------------------------------------------------

    def page_order(self, run: DayRun, store: DiscoveryStore, pending: Sequence[PoolEntry]) -> list[PoolEntry]:
        """The candidates waiting for a page, the best by the formula first: the budget of pages goes on the best.

        Cheap: no stories (C is 0 for all), no network -- the rel_emb each
        candidate keeps, the brief's words where it has none.
        """

        if len(pending) < 2:
            return list(pending)
        basis = self.service.briefs.query_basis(run.account_id, run.topic_slug)
        if basis is None:
            return list(pending)
        params = self.params()
        selection = self._selection(run, basis, params)
        cards = self._cards(run, basis, store.candidates(run.run_id, run.account_id), params, selection, now=self.runs.clock())
        order = {entry.candidate_id: position for position, entry in enumerate(pending)}

        def key(entry: PoolEntry) -> tuple[float, int]:
            card = cards.get(entry.candidate_id)
            return (-rk.preliminary(card, params) if card is not None else 0.0, order[entry.candidate_id])

        return sorted(pending, key=key)

    # --- 2. the grades ------------------------------------------------------------------------------

    def grades(self, run: DayRun, store: DiscoveryStore, deadline: float, report: Counter[str]) -> bool:
        """One call of the grading: a packet of the top K, a packet of the reverse pass, or the pairs. Whether one went.

        The caller asks this only once the grading is open (`DayRuns.grading_open`).
        """

        memory = self._memory_of(run)
        now = self.runs.clock()
        if memory.grades_off_until is not None and now < memory.grades_off_until:
            return False
        chat = self.chat()
        entries = store.candidates(run.run_id, run.account_id)
        if not entries:
            return False
        if not chat.settings.deepseek_api_key:
            memory.grades_off_until = now + GRADES_RETRY
            self._noted(run, code=CODE_GRADES_OFF, name="grades_off", value=CODE_GRADES_OFF)
            return False
        signature = _signature(
            [
                (entry.candidate_id, _features(entry).get("vec"), _asked(entry), _asked(entry, "asked2"), _features(entry).get("pairs_asked"))
                for entry in entries
            ]
        )
        if memory.idle == signature:
            return False
        basis = self.service.briefs.query_basis(run.account_id, run.topic_slug)
        if basis is None:
            return False
        params = self.params()
        selection = self._selection(run, basis, params)
        state = self._state(run, basis, store, entries, params, selection, now=now)
        task = self._next(run, state, params, selection)
        if task is None:
            memory.idle = signature
            return False
        if self.runs.monotonic() >= deadline:
            # No paid step starts past the turn's budget (G-S2 F-1).
            return False
        kind, cards = task
        try:
            with discovery_billing(self.service, run.account_id, payer=run.payer, budget=False):
                with usage_scope(actor=ACTOR, trigger=TRIGGER), usage_owner("discovery_run", run.run_id):
                    limits.check_run_caps(self.service, run_id=run.run_id, now=now)
                    if kind == "pairs":
                        self._ask_pairs(chat, run, store, state, cards)
                    else:
                        self._ask_grades(chat, run, store, state, basis, selection, kind, cards)
        except limits.RunCapReached as exc:
            self._stopped(run, exc.code)
            report["ranking_stopped"] += 1
            return False
        except BillingRefused:
            # Refused before the request was built: nothing left, the asks are given back.
            memory.grades_off_until = now + GRADES_RETRY
            self._give_back(store, run, kind, cards)
            self._noted(run, code=CODE_BILLING_REFUSED, name="grades_off", value=CODE_BILLING_REFUSED)
            return False
        except modes.DiscoveryOff:
            return False
        report["pairs" if kind == "pairs" else "packets"] += 1
        return True

    def _next(self, run: DayRun, state: _State, params: rk.RankingParams, selection: rk.Selection) -> tuple[Any, list[Any]] | None:
        """What the grading asks next: the top K's packet (pass 1), the reverse pass's (pass 2), the pairs -- or nothing."""

        asked_ever = sum(1 for entry in state.entries if _asked(entry) > 0)
        allowance = selection.grade_count + GRADE_SLACK * params.batch - asked_ever
        if _round_sent(run):
            # The shortfall round came for the stories it brings: they are graded
            # too, a packet beyond K and its slack (`99` C8, step DS-3.5).
            allowance += ROUND_SLACK * params.batch
        waiting = [
            card for card in state.top if not _graded(state.by_id[card.candidate_id]) and _asked(state.by_id[card.candidate_id]) < ASKS
        ]
        again = [card for card in waiting if _asked(state.by_id[card.candidate_id]) > 0]
        new = [card for card in waiting if _asked(state.by_id[card.candidate_id]) == 0][: max(allowance, 0)]
        if again or new:
            return 1, (again + new)[: params.batch]
        if rk.reverse_pass(run.run_id, params.reverse_share):
            second = [
                state.cards[candidate]
                for candidate, entry in state.by_id.items()
                if candidate in state.cards and _graded(entry) and not _graded(entry, "grade2") and _asked(entry, "asked2") < ASKS
            ]
            if second:
                second.sort(key=lambda card: _features(state.by_id[card.candidate_id]).get("seq") or [0, 0], reverse=True)
                return 2, second[: params.batch]
        if int((run.counters.get("ranking") or {}).get("pair_calls", 0) or 0) < PAIR_CALLS:
            pairs = self._pairs_to_ask(state)
            if pairs:
                return "pairs", pairs[:PAIRS_MAX]
        return None

    def _ask_grades(
        self,
        chat: DiscoveryChat,
        run: DayRun,
        store: DiscoveryStore,
        state: _State,
        basis: BriefVersion,
        selection: rk.Selection,
        number: int,
        cards: list[rk.Card],
    ) -> None:
        asked_key, grade_key = ("asked", "grade") if number == 1 else ("asked2", "grade2")
        counter = "packets" if number == 1 else "packets2"
        sequence = int((run.counters.get("ranking") or {}).get(counter, 0) or 0) + 1
        seed = f"{run.run_id}:{number}:{sequence}"
        # Pass 1 in a random order; pass 2 in the opposite order of pass 1 (`05` §4.3).
        ordered = rk.shuffled(cards, seed) if number == 1 else list(cards)
        tokens = rk.card_ids(len(ordered), seed)
        # Marked before the request leaves: a process that stops now owes the card its repeat, not a third ask.
        marked: dict[str, dict[str, Any]] = {}
        for position, card in enumerate(ordered):
            entry = state.by_id[card.candidate_id]
            features = {**_features(entry), asked_key: _asked(entry, asked_key) + 1}
            if number == 1:
                features["seq"] = [sequence, position]
            marked[card.candidate_id] = features
        store.note_candidates(
            run.run_id, run.account_id, [_note(state.by_id[candidate], features) for candidate, features in marked.items()], now=self.runs.clock()
        )
        run = self._count(run, **{counter: 1, ("cards" if number == 1 else "cards2"): len(ordered)})
        user = CANDIDATE_GRADES.build_user(
            brief=grading_brief(self._view(run, basis)),
            cards=[rk.prompt_card(card, token) for token, card in zip(tokens, ordered, strict=True)],
            mark=rk.seeded_mark(seed),
            window_hours=selection.window_hours,
            now=self.runs.clock().isoformat(timespec="minutes"),
        )
        completion = chat.ask_deepseek(
            kind=KIND_GRADES, system=CANDIDATE_GRADES.system(), user=user, max_tokens=GRADES_MAX_TOKENS, owner=run.account_id
        )
        priors = {token: list(state.by_id[card.candidate_id].flags) for token, card in zip(tokens, ordered, strict=True)}
        packet = rk.read_packet(tokens, _answer_of(completion), priors)
        notes = []
        graded = 0
        out: dict[str, str] = {}
        for token, card in zip(tokens, ordered, strict=True):
            entry = state.by_id[card.candidate_id]
            features = dict(marked[card.candidate_id])
            flags = list(entry.flags)
            grade = packet.grades.get(token)
            if grade is not None and grade.relevance is not None:
                features[grade_key] = grade.as_json()
                # The model only adds flags (D10): those of the dictionaries stay.
                flags = sorted(rk.merge_flags(entry.flags, sorted(grade.flags)))
                graded += 1
            elif not packet.retry:
                # A packet answered for 80 % of its cards: the rest are not asked again (`06` L3.4).
                features[asked_key] = ASKS
            notes.append(_note(entry, features, flags))
            code = rk.forbidden_code(flags)
            if code is not None:
                out[card.candidate_id] = code
        store.note_candidates(run.run_id, run.account_id, notes, now=self.runs.clock())
        if out:
            self._take_out(run, store, state, out)
        changes = {("graded" if number == 1 else "graded2"): graded, "foreign": len(packet.foreign)}
        if not completion.ok:
            changes["failed_calls"] = 1
        elif packet.retry:
            changes["short_answers"] = 1
        self._count(run, **changes)
        if packet.foreign:
            logger.warning("discovery run %s: a packet of grades named %s ids it was not given", run.run_id, len(packet.foreign))

    def _take_out(self, run: DayRun, store: DiscoveryStore, state: _State, out: Mapping[str, str]) -> None:
        """Level M by the model (step DS-3.4): the cards its grade flagged «З» leave the run now, never to be in the pool.

        Their rows go; the journal row of each page load the run made names
        the category -- the decision of level M, by the grade; the run counts
        them. Codes only.
        """

        store.drop_candidates(run.run_id, list(out))
        for candidate, code in out.items():
            entry = state.by_id.get(candidate)
            if entry is not None:
                journal_material(
                    self.db, account_id=run.account_id, run_id=run.run_id, url_sha256=url_digest(entry.url),
                    decisions=(GateDecision(M, BLOCK, REASON_GRADE, (code,)),),
                )
        self.runs.took_out(run, REASON_GRADE, out, self.runs.clock())

    def _give_back(self, store: DiscoveryStore, run: DayRun, kind: Any, cards: Sequence[Any]) -> None:
        """The asks of a packet whose request was refused before it was built: it was never sent."""

        if kind == "pairs":
            return
        key = "asked" if kind == 1 else "asked2"
        entries = {entry.candidate_id: entry for entry in store.candidates(run.run_id, run.account_id)}
        notes = [
            _note(entries[card.candidate_id], {**_features(entries[card.candidate_id]), key: max(_asked(entries[card.candidate_id], key) - 1, 0)})
            for card in cards
            if card.candidate_id in entries
        ]
        store.note_candidates(run.run_id, run.account_id, notes, now=self.runs.clock())

    # --- the pairs of the grey zone --------------------------------------------------------------

    def _pairs_to_ask(self, state: _State) -> list[GreyPair]:
        """The grey pairs no anchor decided, both stories in the top K, not asked yet."""

        top = {card.story_id for card in state.top}
        found = []
        for pair in state.grey:
            a, b = state.by_id.get(pair.candidate_a), state.by_id.get(pair.candidate_b)
            if a is None or b is None or pair.candidate_a not in state.cards or pair.candidate_b not in state.cards:
                continue
            if state.story_of.get(pair.candidate_a) not in top or state.story_of.get(pair.candidate_b) not in top:
                continue
            if pair.candidate_b in (_features(a).get("pairs_asked") or []):
                continue
            found.append(pair)
        return found

    def _ask_pairs(self, chat: DiscoveryChat, run: DayRun, store: DiscoveryStore, state: _State, pairs: list[GreyPair]) -> None:
        calls = int((run.counters.get("ranking") or {}).get("pair_calls", 0) or 0) + 1
        seed = f"{run.run_id}:pairs:{calls}"
        tokens = [f"p{number:02d}" for number in range(1, len(pairs) + 1)]
        asked: dict[str, list[str]] = {}
        for pair in pairs:
            asked.setdefault(pair.candidate_a, []).append(pair.candidate_b)
        # Marked before the request, as a packet of grades is: a restart does not ask the pair again.
        self._note_pairs(store, run, asked, {})
        run = self._count(run, pair_calls=1, pairs=len(pairs))
        user = STORY_PAIRS.build_user(
            pairs=[
                {
                    "id": token,
                    "a": rk.prompt_card(state.cards[pair.candidate_a], "a", lead_chars=PAIR_LEAD_CHARS),
                    "b": rk.prompt_card(state.cards[pair.candidate_b], "b", lead_chars=PAIR_LEAD_CHARS),
                }
                for token, pair in zip(tokens, pairs, strict=True)
            ],
            mark=rk.seeded_mark(seed),
        )
        completion = chat.ask_deepseek(kind=KIND_PAIRS, system=STORY_PAIRS.system(), user=user, max_tokens=PAIRS_MAX_TOKENS, owner=run.account_id)
        answers = rk.read_pairs(tokens, _answer_of(completion))
        joined: dict[str, list[str]] = {}
        for token, pair in zip(tokens, pairs, strict=True):
            if answers.get(token):
                joined.setdefault(pair.candidate_a, []).append(pair.candidate_b)
        if joined:
            self._note_pairs(store, run, {}, joined)
            self._count(run, joined=sum(len(items) for items in joined.values()))

    def _note_pairs(self, store: DiscoveryStore, run: DayRun, asked: Mapping[str, list[str]], joined: Mapping[str, list[str]]) -> None:
        entries = {entry.candidate_id: entry for entry in store.candidates(run.run_id, run.account_id)}
        notes = []
        for candidate in sorted(set(asked) | set(joined)):
            entry = entries.get(candidate)
            if entry is None:
                continue
            features = _features(entry)
            features["pairs_asked"] = sorted(set(features.get("pairs_asked") or []) | set(asked.get(candidate, [])))
            if joined.get(candidate):
                features["joined"] = sorted(set(features.get("joined") or []) | set(joined[candidate]))
            notes.append(_note(entry, features))
        store.note_candidates(run.run_id, run.account_id, notes, now=self.runs.clock())

    # --- the graded pool before the cutoff (the thin day, step DS-3.5) --------------------------

    def evaluate(self, run: DayRun, store: DiscoveryStore, now: datetime) -> Evaluation | None:
        """The pool as it stands, judged as the cutoff would judge it by the profile's window: local work, no network.

        `None` when the run's brief is no longer the one in force: nothing is
        decided for it (I-D4). `waiting` -- the grading has cards of the top
        K to ask (pass 1) and may ask them: a provider not configured or
        refused leaves nothing to wait for.
        """

        basis = self.service.briefs.query_basis(run.account_id, run.topic_slug)
        if basis is None or basis.version != run.brief_version:
            return None
        params = self.params()
        selection = self._selection(run, basis, params)
        state = self._state(run, basis, store, store.candidates(run.run_id, run.account_id), params, selection, now=now)
        pick = rk.select(state.reps, state.grades, k=selection.k, ru_share_percent=selection.ru_share_percent, params=params)
        task = self._next(run, state, params, selection) if self._grading(run, now) else None
        return Evaluation(found=len(pick.items), k=selection.k, waiting=task is not None and task[0] == 1)

    def _grading(self, run: DayRun, now: datetime) -> bool:
        """Whether the run's grades can be asked at all now: a key of DeepSeek, and no refusal waited out."""

        memory = self._memory_of(run)
        if memory.grades_off_until is not None and now < memory.grades_off_until:
            return False
        return bool(self.chat().settings.deepseek_api_key)

    # --- 3. the cutoff --------------------------------------------------------------------------

    def rank(self, run: DayRun, store: DiscoveryStore, entries: Sequence[PoolEntry], now: datetime) -> Ranked:
        """The pool of the cutoff, local work: stories, features, `select`, the order and the «почему». Never the network.

        `LookupError` when the run's brief is no longer in force -- the cutoff
        fails such a run (I-D4) before it gets here, unless a new version came
        in between.
        """

        basis = self.service.briefs.query_basis(run.account_id, run.topic_slug)
        if basis is None or basis.version != run.brief_version:
            raise LookupError("the run's brief is no longer in force")
        params = self.params()
        selection = self._selection(run, basis, params)
        state = self._state(run, basis, store, list(entries), params, selection, now=now)
        pick = rk.select(state.reps, state.grades, k=selection.k, ru_share_percent=selection.ru_share_percent, params=params)
        # The rung of the window (`05` §3.6 item 2): short of k by the profile's
        # window, the issue is ranked again over 72 hours -- for this run alone --
        # and kept when it holds more.
        narrow = selection
        pool_found = len(pick.items)
        window = rk.WINDOW_NOT_NEEDED
        if pool_found < selection.k:
            if selection.window_hours >= rk.WIDEST_WINDOW_HOURS:
                window = rk.WINDOW_WIDEST
            else:
                wide = replace(selection, window_hours=rk.WIDEST_WINDOW_HOURS)
                wide_state = self._state(run, basis, store, list(entries), params, wide, now=now)
                wide_pick = rk.select(wide_state.reps, wide_state.grades, k=wide.k, ru_share_percent=wide.ru_share_percent, params=params)
                if len(wide_pick.items) > pool_found:
                    state, pick, selection, window = wide_state, wide_pick, wide, rk.WINDOW_EXTENDED
                else:
                    window = rk.WINDOW_NO_GAIN
        placed: dict[str, tuple[str, int | None]] = {}
        order: list[str] = []
        for slot, card in enumerate(pick.items, start=1):
            placed[card.candidate_id] = (POOL_ISSUE, slot)
            order.append(card.candidate_id)
        for card in pick.reserve:
            placed[card.candidate_id] = (POOL_RESERVE, None)
            order.append(card.candidate_id)
        others = sorted(
            (card for card in state.reps if card.candidate_id not in placed),
            key=lambda card: (-pick.scores.get(card.candidate_id, 0.0), -state.prelim.get(card.candidate_id, 0.0), card.candidate_id),
        )
        for card in others:
            placed[card.candidate_id] = (POOL_STORY if pick.scores.get(card.candidate_id, 0.0) > 0 else POOL_OUT, None)
            order.append(card.candidate_id)
        rep_of = {card.story_id: card.candidate_id for card in state.reps}
        position_of = {candidate: position for position, candidate in enumerate(order)}
        members = sorted(
            (entry for entry in state.entries if entry.candidate_id not in placed),
            key=lambda entry: (
                position_of.get(rep_of.get(state.story_of.get(entry.candidate_id, ""), ""), len(order)),
                -state.prelim.get(entry.candidate_id, 0.0),
                entry.candidate_id,
            ),
        )
        for entry in members:
            placed[entry.candidate_id] = (POOL_MEMBER, None)
            order.append(entry.candidate_id)
        ranked: list[PoolEntry] = []
        for position, candidate in enumerate(order, start=1):
            entry = state.by_id[candidate]
            card = state.cards[candidate]
            grade = state.grades.get(candidate)
            place, slot = placed[candidate]
            value = pick.scores.get(candidate)
            if value is None:
                value = rk.score(card, grade, params)
            features = {key: item for key, item in _features(entry).items() if key not in ("pool", "slot", "out", "why")}
            features["pool"] = place
            if slot is not None:
                features["slot"] = slot
            if value <= 0:
                features["out"] = _out_reason(card, grade, params)
            features["why"] = rk.why(card, grade, nearest_aspect=features.get("aspect"), lent=candidate in pick.lent_ids)
            if window == rk.WINDOW_EXTENDED and _older(entry, narrow.window_hours, now):
                # Older than the owner's window: the card shows its date (`05` §3.6 item 2).
                features["why"]["window_extended"] = True
            ranked.append(replace(entry, story_id=state.story_of.get(candidate), score=round(value, 6), rank=position, features=features))
        stories = [StoryRow(story.story_id, rep_of.get(story.story_id), story.size) for story in state.stories]
        counters, reasons = self._summary(run, state, pick, selection, params)
        issue = {card.candidate_id for card in pick.items}
        ladder = {
            "k": selection.k,
            "need": rk.THIN_FLOOR,
            "pool_found": pool_found,
            "window": window,
            "window_hours": selection.window_hours,
            "found": len(pick.items),
            "outcome": rk.day_outcome(len(pick.items), selection.k),
        }
        return Ranked(
            entries=ranked,
            stories=stories,
            assignment=dict(state.story_of),
            counters=counters,
            reasons=reasons,
            selected=[entry for entry in ranked if entry.candidate_id in issue],
            ladder=ladder,
        )

    def keep_selected(self, store: DiscoveryStore, entries: Iterable[PoolEntry]) -> int:
        """The vectors of the issue are kept thirty days: the memory of novelty is the owner's posts (`05` §5.3)."""

        digests = [str(_features(entry)["vec"]) for entry in entries if _features(entry).get("vec")]
        if not digests:
            return 0
        choice = self.embeddings.choice()
        return store.keep_vectors(choice.provider, choice.doc_model, choice.dims, digests, now=self.runs.clock(), days=SELECTED_VECTOR_DAYS)

    def _summary(
        self, run: DayRun, state: _State, pick: rk.Pick, selection: rk.Selection, params: rk.RankingParams
    ) -> tuple[dict[str, Any], list[str]]:
        top_graded = sum(1 for card in state.top if card.candidate_id in state.grades)
        reverse = [
            (state.grades[candidate].relevance, second.relevance)
            for candidate, entry in state.by_id.items()
            if candidate in state.grades and (second := _grade(entry, "grade2")) is not None and second.relevance is not None
        ]
        counters = {
            **selection.as_dict(),
            "params": params.snapshot(),
            "candidates": len(state.entries),
            "vectors": state.vectored,
            "stories": len(state.reps),
            "top": len(state.top),
            "top_graded": top_graded,
            "usable": sum(1 for value in pick.scores.values() if value > 0),
            "issue": len(pick.items),
            "shortfall": pick.shortfall,
            "reason": pick.reason or None,
            "ru": sum(1 for card in pick.items if card.quota_language == rk.LANGUAGE_RU),
            "en": sum(1 for card in pick.items if card.quota_language == rk.LANGUAGE_EN),
            "lent": dict(pick.lent),
            "reverse_cards": len(reverse),
            "reverse_disagree": sum(1 for first, second in reverse if first != second),
            # Level M (step DS-3.4): the issue's flags -- marks to put, restricted
            # categories touched -- and the stories out for want of a grade.
            "label_needed": sum(1 for card in pick.items if LABEL_NEEDED in card.flags),
            "restricted": dict(sorted(Counter(flag for card in pick.items for flag in card.flags if flag in _RESTRICTED).items())),
            "unchecked": sum(
                1
                for card in state.reps
                if card.needs_grade and card.candidate_id not in state.grades and pick.scores.get(card.candidate_id, 0.0) <= 0
            ),
        }
        reasons: list[str] = []
        ranking = run.counters.get("ranking")
        stopped = ranking.get("stopped") if isinstance(ranking, Mapping) else None
        if stopped:
            reasons.append(str(stopped))
        if state.entries and not state.vectored:
            reasons.append(CODE_VECTORS_UNAVAILABLE)
        if state.top and not top_graded:
            reasons.append(CODE_GRADES_UNAVAILABLE)
        elif any(card.candidate_id not in state.grades for card in pick.items):
            reasons.append(CODE_GRADES_PARTIAL)
        return counters, reasons

    # --- the run's candidates, read at once --------------------------------------------------------

    def _view(self, run: DayRun, basis: BriefVersion) -> TopicView:
        niche = None if run.topic_slug == NICHE_SLUG else self.service.briefs.last_allowed(run.account_id, NICHE_SLUG)
        return topic_view(basis, niche)

    def restricted(self, run: DayRun, basis: BriefVersion) -> bool:
        """Whether the run's topic is restricted -- its own verdict, or its niche's: nothing ungraded passes then (`07` §1.2)."""

        if basis.tier == TIER_RESTRICTED:
            return True
        if run.topic_slug == NICHE_SLUG:
            return False
        niche = self.service.briefs.last_allowed(run.account_id, NICHE_SLUG)
        return niche is not None and niche.tier == TIER_RESTRICTED

    def _state(
        self,
        run: DayRun,
        basis: BriefVersion,
        store: DiscoveryStore,
        entries: list[PoolEntry],
        params: rk.RankingParams,
        selection: rk.Selection,
        *,
        now: datetime,
    ) -> _State:
        by_id = {entry.candidate_id: entry for entry in entries}
        kept = self._kept_vectors(store, sorted({str(_features(entry)["vec"]) for entry in entries if _features(entry).get("vec")}))
        vector_of = {entry.candidate_id: kept[str(_features(entry).get("vec"))] for entry in entries if str(_features(entry).get("vec")) in kept}
        choice = self.embeddings.choice()
        # SimHash reads the title and the lead (`05` §2.2 layer 1): the full texts
        # are not inflated from the search file for it at every slice; the cosine
        # of layer 2 catches the reprints a lead alone does not.
        candidates = [
            StoryCandidate(
                candidate_id=entry.candidate_id,
                url=entry.url,
                canonical=_features(entry).get("canonical") if isinstance(_features(entry).get("canonical"), str) else None,
                title=entry.title,
                lead=entry.lead,
                language=_quota_language(entry),
                published_at=_moment(entry.published_at),
                vector=vector_of.get(entry.candidate_id),
                series=(choice.provider, choice.doc_model, choice.dims, "") if entry.candidate_id in vector_of else None,
            )
            for entry in entries
        ]
        memory = self._memory_of(run)
        key = _signature(
            [
                (item.candidate_id, item.url, item.canonical, item.title, item.lead, item.language, entry.published_at, _features(entry).get("vec"))
                for item, entry in zip(candidates, entries, strict=True)
            ]
            + [params.values()]
        )
        if memory.stories is not None and memory.stories[0] == key:
            result = memory.stories[1]
        else:
            result = build_stories(candidates, params.stories())
            memory.stories = (key, result)
        joins = _joins(result, by_id)
        stories = _merged(result.stories, joins)
        story_of = {member: story.story_id for story in stories for member in story.members}
        t_dup = result.thresholds.duplicate if result.thresholds.duplicate is not None else params.dup_floor
        t_story = result.thresholds.story if result.thresholds.story is not None else params.story_floor
        cards = self._cards(run, basis, entries, params, selection, now=now, stories=stories, vectors=vector_of, thresholds=(t_dup, t_story))
        grades = {candidate: grade for candidate, entry in by_id.items() if (grade := _grade(entry)) is not None and grade.relevance is not None}
        prelim = {candidate: rk.preliminary(card, params) for candidate, card in cards.items()}
        reps = []
        for story in stories:
            members = [cards[member] for member in story.members if member in cards]
            if members:
                reps.append(max(members, key=lambda card: _rep_key(card, grades.get(card.candidate_id), prelim[card.candidate_id])))
        ordered = sorted(reps, key=lambda card: (-prelim[card.candidate_id], card.candidate_id))
        top = [card for card in ordered if prelim[card.candidate_id] > 0][: selection.grade_count]
        decided = {frozenset((a, b)) for a, items in joins.items() for b in items}
        grey = [pair for pair in result.grey if frozenset((pair.candidate_a, pair.candidate_b)) not in decided]
        return _State(
            entries=entries,
            by_id=by_id,
            stories=stories,
            story_of=story_of,
            cards=cards,
            reps=reps,
            grades=grades,
            prelim=prelim,
            top=top,
            grey=grey,
            vectored=len(vector_of),
        )

    def _cards(
        self,
        run: DayRun,
        basis: BriefVersion,
        entries: Sequence[PoolEntry],
        params: rk.RankingParams,
        selection: rk.Selection,
        *,
        now: datetime,
        stories: Sequence[Story] | None = None,
        vectors: Mapping[str, tuple[float, ...]] | None = None,
        thresholds: tuple[float, float] | None = None,
    ) -> dict[str, rk.Card]:
        """Every candidate's card, as if it represented its story: the features of `05` §3.2 from what the run keeps.

        `needs_grade` (step DS-3.4): the topic is restricted, or level M's
        dictionaries recognised the candidate (`features.m`), or level M never
        read it -- fail-closed.
        """

        view = self._view(run, basis)
        restricted = self.restricted(run, basis)
        authority = self._authority(run, basis)
        published = {key for key in (url_key(url) for url, _title in self.published_sources(run.account_id, run.post_date, params.novelty_days)) if key}
        t_dup, t_story = thresholds or (params.dup_floor, params.story_floor)
        relevance = rk.percentiles(
            {entry.candidate_id: float(_features(entry)["rel"]) for entry in entries if isinstance(_features(entry).get("rel"), (int, float))}
        )
        lexical = rk.percentiles({entry.candidate_id: _lexical(view, entry) for entry in entries})
        hosts = {entry.candidate_id: entry.host for entry in entries}
        story_of: dict[str, Story] = {member: story for story in stories or () for member in story.members}
        sites = {story.story_id: len({hosts[member] for member in story.members if member in hosts}) for story in stories or ()}
        widest = max(sites.values(), default=1)
        centroids = {
            story.story_id: rk.centroid(vectors[member] for member in story.members if member in vectors)
            for story in stories or ()
            if vectors and any(member in vectors for member in story.members)
        }
        cards: dict[str, rk.Card] = {}
        for entry in entries:
            features = _features(entry)
            story = story_of.get(entry.candidate_id)
            story_id = story.story_id if story is not None else entry.candidate_id
            moment = _moment(entry.published_at)
            if moment is not None and moment > now + rk.FUTURE_SLACK:
                moment = None
            age = (now - moment).total_seconds() / 3600 if moment is not None else None
            doubtful = moment is None or FLAG_DATE_CONFLICT in entry.flags
            seen_cosine = features.get("seen")
            novelty, seen = rk.novelty(seen_cosine if isinstance(seen_cosine, (int, float)) else None, t_dup=t_dup, t_story=t_story)
            if any(url_key(address) in published for address in _addresses(entry)):
                seen = True
            domains = sites.get(story_id, 1)
            codes = features.get("m")
            in_window = age is None or age <= selection.window_hours
            reachable = age is None or age <= max(selection.window_hours, rk.WIDEST_WINDOW_HOURS)
            if features.get("round") and doubtful:
                # A result of the shortfall round -- a search of two weeks -- counts
                # only with the date of its page, within the window (`99` C4).
                in_window = reachable = False
            cards[entry.candidate_id] = rk.Card(
                candidate_id=entry.candidate_id,
                story_id=story_id,
                host=entry.host,
                language=_quota_language(entry),
                title=entry.title or "",
                lead=entry.lead or "",
                date=entry.published_at,
                relevance=relevance.get(entry.candidate_id),
                lexical=lexical.get(entry.candidate_id, 0.0),
                coverage=rk.coverage(domains, widest),
                freshness=rk.freshness(None if doubtful else age, selection.window_hours, params.freshness_unknown),
                authority=authority(entry.host),
                has_text=entry.text_status == STATUS_TEXT,
                novelty=novelty,
                in_window=in_window,
                reachable=reachable,
                seen=seen,
                date_known=not doubtful,
                flags=frozenset(entry.flags),
                needs_grade=restricted or not isinstance(codes, list) or bool(codes),
                suspected=rk.injection_markers(entry.title, entry.lead),
                centroid=centroids.get(story_id),
                domains=domains,
                size=story.size if story is not None else 1,
            )
        return cards

    def _authority(self, run: DayRun, basis: BriefVersion) -> Callable[[str], float]:
        """A: the prior of a source's tier -- the brief's examples, then the catalogue; anything else is unknown --
        lowered by the run's owner's marks on its site (R-D24, `app/discovery/feedback.py`): from the sixth address
        marked «не по теме» or «ненадёжный источник». Another owner's marks are not read (I-D1)."""

        known: list[tuple[str, int | None]] = []
        for example in basis.brief.get("source_examples") or []:
            if isinstance(example, Mapping):
                domain = normalize_domain(example.get("domain"))
                if domain:
                    known.append((domain, TIERS.get(str(example.get("source_type") or ""))))
        known += [(source.host, source.tier) for source in self.runs.catalog.members(run.account_id, run.topic_slug)]
        trust = self.service.discovery_feedback.trust_of(run.account_id)

        def prior(host: str) -> float:
            found = rk.PRIOR_UNKNOWN
            for domain, tier in known:
                if host_matches(host, (domain,)):
                    found = rk.PRIOR_FIRST_HAND if tier in (1, 2) else rk.PRIOR_GENERAL
                    break
            return trust(host, found)

        return prior

    # --- the run's numbers --------------------------------------------------------------------

    def _count(self, run: DayRun, **numbers: int) -> DayRun:
        current = self.runs.run(run.run_id) or run
        ranking = dict(current.counters.get("ranking") or {})
        for name, value in numbers.items():
            ranking[name] = int(ranking.get(name, 0) or 0) + int(value)
        return self.runs._write(current, self.runs.clock(), counters={**current.counters, "ranking": ranking})

    def _noted(self, run: DayRun, *, code: str, name: str, value: str) -> None:
        """A step that did not go, once in the trace: the provider not configured, a refusal before sending."""

        current = self.runs.run(run.run_id) or run
        ranking = dict(current.counters.get("ranking") or {})
        if ranking.get(name) == value:
            return
        ranking[name] = value
        logger.warning("discovery run %s: the ranking goes on without a step (%s)", run.run_id, code)
        self.runs._write(current, self.runs.clock(), counters={**current.counters, "ranking": ranking}, code=code)

    def _stopped(self, run: DayRun, code: str) -> None:
        """A ceiling stopped the ranking's paid steps (I-D3): the pool is made of what there is, `partial`."""

        current = self.runs.run(run.run_id) or run
        ranking = dict(current.counters.get("ranking") or {})
        if ranking.get("stopped") == code:
            return
        ranking["stopped"] = code
        logger.warning("discovery run %s: the ranking's paid steps stopped (%s)", run.run_id, code)
        self.runs._write(current, self.runs.clock(), counters={**current.counters, "ranking": ranking}, code=code)


# --- helpers --------------------------------------------------------------------------------------


def _older(entry: PoolEntry, hours: int, now: datetime) -> bool:
    """Whether a candidate's date is further back than `hours` before `now`."""

    moment = _moment(entry.published_at)
    return moment is not None and (now - moment).total_seconds() / 3600 > hours


def _round_sent(run: DayRun) -> bool:
    """Whether the run's shortfall round was judged due and its batch went (`DayRuns`, step DS-3.5)."""

    ladder = run.counters.get("ladder")
    return isinstance(ladder, Mapping) and ladder.get("round") == rk.ROUND_DUE and run.batch("search") == "sent"


def _signature(items: Sequence[Any]) -> str:
    """A short digest of what a run's candidates are: what decides whether the stories or the grading change."""

    return hashlib.sha256(json.dumps(items, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def grading_brief(view: TopicView) -> dict[str, Any]:
    """The brief as the grades read it (`06` L3.2): labels, scope, numbered aspects, exclusions, places, languages, names."""

    return {
        "label_ru": view.label_ru,
        "label_en": view.label_en,
        "scope_ru": view.scope_ru,
        "include": [{"n": number, "ru": ru, "en": en} for number, (ru, en) in enumerate(view.include, start=1)],
        "exclude": list(view.exclude),
        "geography": [ru or en for ru, en, _level in view.places],
        "languages": list(view.languages),
        "entities": [str(entity.get("name") or "") for entity in view.entities][:10],
    }


def _answer_of(completion: Completion) -> object:
    if not completion.ok or not completion.text:
        return None
    try:
        return parse_json_object(completion.text)
    except ValueError:
        return completion.text


def _lexical(view: TopicView, entry: PoolEntry) -> float:
    """The brief's words in a candidate's title and lead: the facets it covers, and the labels' words it shares."""

    text = " ".join(part for part in (entry.title, entry.lead) if part)
    covered = len(view.coverage(text)) / max(len(view.facets), 1)
    words = set(word_keys(text))
    labels = set(word_keys(" ".join((view.label_ru, view.label_en, *view.keywords))))
    shared = len(words & labels) / max(len(labels), 1)
    return covered + 0.5 * shared


def _rep_key(card: rk.Card, grade: rk.Grade | None, prelim: float) -> tuple[Any, ...]:
    """The representative of a story (`05` §2.5): the grade, the tier, a text, the freshness -- an ungraded card above a 0."""

    rank = {2: 3, 1: 2, None: 1, 0: 0}[grade.relevance if grade is not None else None]
    return (rank, card.authority, card.has_text, card.freshness, prelim, card.candidate_id)


def _anchored(a: PoolEntry | None, b: PoolEntry | None) -> bool:
    """Two candidates that share two names or numbers: one event without asking the model (`05` §2.2, layer 3)."""

    if a is None or b is None:
        return False
    return len(anchors(a.title, a.lead) & anchors(b.title, b.lead)) >= ANCHORS_TO_JOIN


def _joins(result: StoryResult, by_id: Mapping[str, PoolEntry]) -> dict[str, list[str]]:
    """The pairs of the grey zone that are one event: the anchored ones, and those the model said so (`joined`)."""

    found: dict[str, list[str]] = {}
    for pair in result.grey:
        if _anchored(by_id.get(pair.candidate_a), by_id.get(pair.candidate_b)):
            found.setdefault(pair.candidate_a, []).append(pair.candidate_b)
    for candidate, entry in by_id.items():
        for other in _features(entry).get("joined") or []:
            if isinstance(other, str) and other in by_id:
                found.setdefault(candidate, []).append(other)
    return found


def _merged(stories: Sequence[Story], joins: Mapping[str, Sequence[str]]) -> list[Story]:
    """The stories with the joined ones made one: the first story's id, the members in the order given."""

    if not joins:
        return list(stories)
    index = {member: position for position, story in enumerate(stories) for member in story.members}
    parent = list(range(len(stories)))

    def find(item: int) -> int:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    for a, others in joins.items():
        for b in others:
            if a in index and b in index:
                first, second = sorted((find(index[a]), find(index[b])))
                if first != second:
                    parent[second] = first
    groups: dict[int, list[Story]] = {}
    for position, story in enumerate(stories):
        groups.setdefault(find(position), []).append(story)
    merged = []
    for root in sorted(groups):
        parts = groups[root]
        if len(parts) == 1:
            merged.append(parts[0])
            continue
        merged.append(
            Story(
                story_id=parts[0].story_id,
                head=parts[0].head,
                members=tuple(member for part in parts for member in part.members),
                materials=tuple(material for part in parts for material in part.materials),
                links=tuple(link for part in parts for link in part.links),
            )
        )
    return merged


def _out_reason(card: rk.Card, grade: rk.Grade | None, params: rk.RankingParams) -> str:
    if rk.forbidden(card.flags) or (grade is not None and rk.forbidden(grade.flags)):
        return OUT_FORBIDDEN
    if card.seen:
        return OUT_SEEN
    if not card.in_window:
        return OUT_OLD if card.date_known else OUT_UNDATED
    if grade is not None and grade.relevance is not None:
        return OUT_NOT_NEWS if not grade.is_news else OUT_OFF_TOPIC
    if card.needs_grade:
        return OUT_UNCHECKED
    if card.relevance is not None and card.relevance >= params.embedding_gate:
        return OUT_OFF_TOPIC
    return OUT_UNGRADED
