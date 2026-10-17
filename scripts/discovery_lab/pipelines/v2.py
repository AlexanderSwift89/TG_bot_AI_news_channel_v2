"""v2: a case of the lab through the product's own `app/discovery/*` -- a run of a day, from its claim to its pool.

Step DS-3.10 of `docs/discovery/stage2/plan.md`: «the lab calls
`app/discovery/*` through an adapter, or the optimization stage measures other
code». Nothing of the selection is written here. A case is an
`AINewsService` of its own -- an in-memory database and search file, the
administrator in the shadow, the topic's brief in force, its catalogue -- and
its `DayRuns` drives the day through the steps the `discovery` job takes
(`cutoffs`, `submissions`, the poll of what was paid for, `fetches`): the plan
of L2 (`QueryPlanner`), the deferred search and its operations
(`SearchClient`), the feeds (`FeedPoller`), the pages and their extraction
(`Extractor`), the vectors (`EmbeddingClient`), the grades of L3 and the
cutoff's ranking (`RunScoring`). Only the transports are the lab's
(`exchanges.py`): the record of the topic-day on a replay, the outside
recorded on the way when a case is recorded.

**The day, simulated.** The lab's clock starts at the run's claim and stops
at the moments of the run's day the product computes for the issue
(`DayRuns.day_of`: 00:05, `site:` at G - 3 h, the plan's search at
`S = G - 60`, the cutoff at `G - 10`, G = 06:00 Moscow for the lab's 09:00
issue); at each the job's steps are taken until nothing is left to do. The
deferred operations are polled at their own moments -- five minutes after the
submission, then every minute or two -- until they are done; a live recording
waits for the provider between the polls in real time, its simulated clock
moving exactly as a replay's will. What the product asks therefore depends on
the answers alone, and a replay asks the same questions in the same order.

**Two seams are the lab's** (as `product.frozen_clock` is stage 1's): the
id of the run, a UUID4 in the product, is the case's own -- `uuid5` of the
topic and the day -- because the grades are seeded by it (`run_id:pass:packet`:
the ids of the cards, their order, the marks); and the random part of the
marks of the plan's prompt (`app/prompts/data.new_mark`) is seeded by the run
and the call, so the prompt of L2 is the same on every replay and its answer
is found by the prompt's hash. Both are patched for the case's duration only;
`tests/discovery/test_lab_v2_adapter.py` holds that both are still there.

**What the result is.** The pool in its order (the issue first: the rows of
`features.pool == "issue"` are the selected ones), down to `depth` (20 --
role 9's «ranks under the issue»), as rows of the contract; the trace -- the
run's state and reasons, its numbers, the plan, every chat call with its
prompt's hash and record -- and the price the product's ledger put on the
case's run: search, embeddings, the models, by the rates of the code
(`usage_pricing.py`) on the usage the answers carry. `rank_params` re-rank the
recorded pool: the ranking's parameters (`app/discovery/ranking.py`,
`store_params`) set right before the cutoff, so the day is replayed as
recorded and only the local ranking of the cutoff (`RunScoring.rank`) reads
them.

Where a case differs from the product's day by construction -- the registers,
the catalogue, the owner's history, level T -- is `docs/discovery/10-lab.md`,
«Адаптер v2», «Ограничения».
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest import mock

from scripts.discovery_lab import ensure_repo_app
from scripts.discovery_lab.contract import CHANNELS, PIPELINE_PATTERN, canonical_url, iso_utc, to_utc
from scripts.discovery_lab.errors import ContractError, LabConfigError, LabError, ReplayMiss
from scripts.discovery_lab.exchanges import (
    MODE_LIVE,
    MODE_REPLAY,
    ExchangeSink,
    Outside,
    Transports,
    recording_transports,
    replay_transports,
)
from scripts.discovery_lab.model_answers import RecordedModelAnswers
from scripts.discovery_lab.pipelines import Brief, DayInputs, PipelineResult, RankedItem
from scripts.discovery_lab.retrieval import COST_CATEGORIES, Document
from scripts.discovery_lab.storage import LabStore

logger = logging.getLogger("discovery_lab.v2")

LAB_ACTOR = "lab:v2"
# The rate a dollar row of the ledger is put into roubles with -- the lab's,
# as H10's (`h10.USD_RUB`); the platform's steps need one stored (U-2).
USD_RUB = 85.0
# Role 9 reads «the thin day of a candidate» on the ranks under the issue: 20.
RANKED_DEPTH = 20
# One turn of the job, on the simulated monotonic clock; and how many turns a
# moment of the day may take before the lab stops waiting for it to settle.
TURN_SECONDS = 60.0
MAX_TURNS = 400
FAILED_TURNS = 3
# The last poll of the deferred operations comes this long before the cutoff.
POLL_SLACK = timedelta(minutes=2)
# The case's own run id: the same topic-day, the same id, on every recording and replay.
RUN_NAMESPACE = uuid.UUID("6b2a0d55-3c1e-4f7a-9d0b-1f4b6a8c2e10")
# A candidate's channel in the words of the product's journal (`app/discovery/journal.py`).
_FEED = "feed"


def case_run_id(topic_id: str, day: str) -> str:
    return str(uuid.uuid5(RUN_NAMESPACE, f"discovery-lab:{topic_id}:{day}"))


class LabClock:
    """The run's day, simulated: the wall clock of the rows and the monotonic one of the limiters, moved together.

    `sleep` moves it -- a limiter's wait is time of the day, not of the lab
    machine -- and nothing else does: a fetch or a model's answer takes no
    time of the day, live or replayed alike.
    """

    def __init__(self, start: datetime) -> None:
        self.now = start
        self.mono = 10_000.0
        self._lock = threading.Lock()

    def __call__(self) -> datetime:
        return self.now

    def monotonic(self) -> float:
        return self.mono

    def sleep(self, seconds: float) -> None:
        self.advance(max(float(seconds), 0.0))

    def advance(self, seconds: float) -> None:
        with self._lock:
            self.now += timedelta(seconds=seconds)
            self.mono += seconds

    def to(self, moment: datetime) -> None:
        if moment > self.now:
            self.advance((moment - self.now).total_seconds())


# --- the case's service ------------------------------------------------------------------------------


def _allowed_votes(url: str, data: bytes, *, headers: dict[str, str], timeout: float, max_bytes: int) -> bytes:
    """Level T's two votes on the lab's brief: «разрешено», sure -- the topic set's own tier (R-D2), free."""

    verdict = {
        "tier": "allowed",
        "codes": [],
        "primary": None,
        "confidence": "high",
        "twin_of": None,
        "rationale_admin": "lab: a topic of the lab's set, allowed by its tier",
        "conditions_hint": [],
    }
    body = {
        "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(verdict)}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }
    return json.dumps(body).encode("utf-8")


def case_service(keys: Sequence[str]) -> Any:
    """A service of the product on an in-memory database and search file: v2 on, the administrator in the shadow.

    Settings are built with `model_construct`, which reads neither `.env` nor
    the process environment (`product.keyless_settings`): the keys are the
    case's -- the lab's of `.env.lab` when it is live, words that open nothing
    otherwise. The platform pays for the shadow (plan §2.6) with the lab's
    dollar rate stored (U-2); what stops a live case is the lab's budget and
    the product's ceiling of a run, not the platform's day.
    """

    ensure_repo_app()
    from app.budget import BUDGET_FX_SETTING_KEY
    from app.config import Settings
    from app.content_generation import ContentGenerator
    from app.db import Database
    from app.discovery import limits, modes
    from app.discovery.policy.catalogue import CATALOGUE
    from app.service import AINewsService
    from app.time_utils import utc_now_naive

    deepseek_key, yandex_key, folder = keys
    settings = Settings.model_construct(
        sqlite_path=":memory:",
        discovery_sqlite_path=":memory:",
        app_env="test",
        content_provider="local",
        image_provider="local",
        source_provider="local",
        rss_urls=[],
        gnews_api_key="",
        gigachat_api_key="",
        yandex_art_api_key="",
        yandex_art_folder_id="",
        deepseek_api_key=deepseek_key,
        discovery_enabled=True,
        discovery_yandex_api_key=yandex_key,
        discovery_yandex_folder_id=folder,
    )
    service = AINewsService(settings=settings, db=Database(":memory:"), generator=ContentGenerator(settings=settings))
    owner = str(service.admin_account_id)
    modes.store_switch(service, True, by=LAB_ACTOR)
    modes.store_mode(service, owner, modes.MODE_SHADOW, by=LAB_ACTOR)
    service.db.write_runtime_setting(BUDGET_FX_SETTING_KEY, str(USD_RUB), updated_by=LAB_ACTOR)
    limits.store_platform_cap(service.db, "1000000", by=LAB_ACTOR)
    # The lab syncs no register: they are empty, and fresh, or I-D11 would close every search and fetch.
    moment = utc_now_naive().isoformat()
    for register in CATALOGUE.mandatory_registers:
        service.register_freshness.record(register, moment)
    return service


def _cut(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    head = text[:limit]
    return head.rsplit(" ", 1)[0] if " " in head else head


def brief_fields(brief: Brief) -> dict[str, Any]:
    """The fields of `topic_brief_draft.v2` a person would save for the topic: the topic's own over what it implies.

    Without `v2.brief` the brief is the v1 rubric's words -- the labels and
    the keywords --, the formulation as the scope, the topic's share of
    Russian and its window: the weaker v2, as a v1 without a rubric is the
    weaker v1 (`10-lab.md`, «Контракт данных»).
    """

    from app.discovery.brief import empty_fields

    topic = brief.topic
    share = max(0, min(100, round(topic.ru_ratio * 100)))
    fields = empty_fields("topic")
    fields.update(
        {
            "status": "ok",
            "input_language": "ru",
            "label_ru": topic.v1_label_ru,
            "label_en": topic.v1_label_en,
            "scope_ru": _cut(brief.text, 200),
            "languages": {
                "allowed": ["ru", "en"] if share < 100 else ["ru"],
                "ru_share_percent": share,
                "origin": "user",
                "verbatim": "",
            },
            "freshness_hours": topic.window_hours if topic.window_hours in (24, 48, 72) else None,
            "keywords": list(topic.v1_keywords),
        }
    )
    fields.update(dict(topic.v2_brief or {}))
    return fields


def _plan_payload(topic_id: str, label_ru: str, label_en: str, keywords: Sequence[str]) -> dict[str, Any]:
    """The owner's plan: the topic every weekday, so the run's day takes it (`resolve_topic_for_date`)."""

    from app.topic_plan import SCHEDULED_WEEKDAYS

    return {
        "topics": [{"slug": topic_id, "label_ru": label_ru, "label_en": label_en, "keywords": list(keywords)}],
        "schedule": {str(day): topic_id for day in SCHEDULED_WEEKDAYS},
    }


@dataclass
class _Case:
    """One topic-day of the lab inside its service: the owner, the topic's brief, the collaborators of its run."""

    service: Any
    owner: str
    slug: str
    clock: LabClock
    runs: Any
    client: Any
    transports: Transports
    run_id: str
    brief_version: int
    brief_given: bool
    channel_mix: str
    ledger_from: int
    # The moments of the run's day (`DayRuns.day_of`), `None` on a day with no run.
    day: Any = None
    turns: int = 0
    failed_turns: int = 0
    notes: list[str] = field(default_factory=list)

    def close(self) -> None:
        """The threads of the case's vectors go; the extraction's are the process's (`extract.THREADS`)."""

        self.service.embeddings.close()


def _save_brief(service: Any, owner: str, brief: Brief) -> Any:
    """The topic's brief in force: saved as a person saves the card, approved by the lab if the dictionaries hold it."""

    from app.discovery.brief import (
        ORIGIN_EDIT,
        PARSED_BY_MANUAL,
        STATE_ACTIVE,
        STATE_PENDING,
        BriefDesk,
        BriefFieldError,
    )
    from app.discovery.policy.topic_level import TopicLevel, TopicRefused

    level = TopicLevel(service, transport=_allowed_votes, freshness=lambda: ())
    service.topic_level = level
    service.briefs = BriefDesk(service, topic_level=level)
    topic = brief.topic
    try:
        saved = service.briefs.save(
            owner,
            level="topic",
            source_text=brief.text,
            fields=brief_fields(brief),
            actor=LAB_ACTOR,
            topic_slug=topic.topic_id,
            origin=ORIGIN_EDIT,
            parsed_by=PARSED_BY_MANUAL,
        )
    except (BriefFieldError, ValueError) as exc:
        raise ContractError(f"topic {topic.topic_id}: v2 brief", [str(exc)]) from exc
    except TopicRefused as exc:
        raise ContractError(f"topic {topic.topic_id}: v2 brief", [f"level T refuses the topic ({type(exc).__name__})"]) from exc
    if saved.state == STATE_PENDING:
        saved = service.briefs.decide(
            owner, topic.topic_id, saved.version, decision="approve", actor=LAB_ACTOR, conditions=list(topic.v2_conditions)
        )
    if saved.state != STATE_ACTIVE:
        raise ContractError(f"topic {topic.topic_id}: v2 brief", [f"the brief is {saved.state}, not in force"])
    return saved


def _catalogue(service: Any, owner: str, slug: str, sources: Sequence[Mapping[str, str]], moment: datetime) -> int:
    """The topic's catalogue as its machine leaves a checked source (step 2.8): a feed `active`, a site alone `no_feed`."""

    from app.discovery.catalog import (
        FEED_KIND_PATH,
        FEED_STATUS_OK,
        KIND_CATALOG,
        ORIGIN_BRIEF,
        STATE_ACTIVE,
        STATE_NO_FEED,
        site_address,
    )
    from app.discovery.policy.index import load_index
    from app.discovery.policy.source_level import admit_url

    index = load_index(service.db)
    stamp = moment.isoformat()
    written = 0
    for number, source in enumerate(sources):
        found = site_address(str(source.get("url") or ""))
        feed = str(source.get("feed_url") or "") or None
        problems = []
        if found is None:
            problems.append(f"catalog[{number}].url: not the address of a site")
        elif admit_url(found[0], index).blocks or (feed is not None and admit_url(feed, index).blocks):
            problems.append(f"catalog[{number}]: level S refuses the source")
        if problems:
            raise ContractError("v2 catalogue", problems)
        assert found is not None
        url, host = found
        with service.db.lock:
            service.db.conn.execute(
                "INSERT INTO owner_sources(account_id, topic_slug, url, host, kind, state, origin, feed_url, feed_kind, "
                "feed_status, checked_at, added_at, added_by, updated_at, updated_by) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    owner, slug, url, host, KIND_CATALOG, STATE_ACTIVE if feed else STATE_NO_FEED, ORIGIN_BRIEF, feed,
                    FEED_KIND_PATH if feed else None, FEED_STATUS_OK if feed else None, stamp, stamp, LAB_ACTOR, stamp, LAB_ACTOR,
                ),
            )
            service.db.conn.commit()
        written += 1
    return written


def _ledger_mark(service: Any) -> int:
    with service.db.lock:
        row = service.db.conn.execute("SELECT COALESCE(MAX(id), 0) AS last FROM generation_usage").fetchone()
    return int(row["last"])


def open_case(brief: Brief, transports: Transports) -> _Case:
    """The service of one topic-day, its owner's day ready to run: brief, plan, profile, catalogue, collaborators."""

    ensure_repo_app()
    from app.discovery import ranking
    from app.discovery.embeddings import EmbeddingClient
    from app.discovery.extract import Extractor
    from app.discovery.planner import ClientWordstat, QueryPlanner
    from app.discovery.policy.index import load_index
    from app.discovery.runs import DayRuns
    from app.discovery.search_client import SearchClient

    topic = brief.topic
    service = case_service(transports.keys)
    owner = str(service.admin_account_id)
    service.editorial_for(owner).update_topic_plan(
        _plan_payload(topic.topic_id, topic.v1_label_ru, topic.v1_label_en, topic.v1_keywords), actor=LAB_ACTOR
    )
    if brief.items_per_post != ranking.DEFAULT_SOURCES:
        try:
            ranking.store_profile(service.db, owner, {"sources": brief.items_per_post}, by=LAB_ACTOR)
        except ValueError as exc:
            raise LabConfigError(f"v2: items_per_post {brief.items_per_post} is not a profile of the product ({exc})") from exc
    saved = _save_brief(service, owner, brief)
    # The moments of the product's run of the issue day: noon of it in UTC is that day in Moscow.
    noon = datetime.combine(date.fromisoformat(brief.day), datetime.min.time()) + timedelta(hours=12)
    day = service.runs.day_of(owner, noon)
    clock = LabClock(day.start_at if day is not None else noon)
    _catalogue(service, owner, topic.topic_id, topic.v2_catalog, clock())

    client = SearchClient(
        service,
        post_bytes=transports.search_post,
        get_bytes=transports.search_get,
        clock=clock,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        freshness=lambda: (),
    )
    service.search_client = client
    planner = QueryPlanner(
        service, wordstat=ClientWordstat(service), transport=transports.chat, freshness=lambda: (), monotonic=clock.monotonic
    )
    service.query_planner = planner
    # One request at a time: the order of the vectors -- and so of the ledger's rows -- is the record's.
    vectors = EmbeddingClient(
        service, post_bytes=transports.vectors, clock=clock, monotonic=clock.monotonic, sleep=clock.sleep, workers=1
    )
    service.embeddings = vectors

    def extractor() -> Any:
        return Extractor(index=load_index(service.db), db=service.db, store=service.discovery_store, clock=clock.monotonic, now=clock)

    def chat() -> Any:
        from app.discovery.llm_client import DiscoveryChat

        return DiscoveryChat(service.settings, post_bytes=transports.chat, record_usage=service._store_usage)

    runs = DayRuns(
        service,
        planner=planner,
        search_client=client,
        fetcher_factory=lambda: transports.web(service, clock.monotonic, clock),
        extractor_factory=extractor,
        chat=chat,
        embeddings=vectors,
        clock=clock,
        monotonic=clock.monotonic,
    )
    service.runs = runs
    return _Case(
        service=service,
        owner=owner,
        slug=topic.topic_id,
        clock=clock,
        runs=runs,
        client=client,
        transports=transports,
        run_id=case_run_id(topic.topic_id, brief.day),
        brief_version=int(saved.version),
        brief_given=topic.v2_brief is not None,
        channel_mix=str(saved.brief.get("channel_mix") or ""),
        ledger_from=_ledger_mark(service),
        day=day,
    )


# --- the lab's two seams ----------------------------------------------------------------------------


class _RunIds:
    """`uuid` as `app/discovery/runs.py` sees it during a case: the case's run id for its claim."""

    def __init__(self, run_id: str) -> None:
        self._run_id = uuid.UUID(run_id)

    def uuid4(self) -> uuid.UUID:
        return self._run_id


@contextmanager
def lab_seams(run_id: str) -> Iterator[None]:
    """The run's id and the marks of its plan's prompt, the case's own while it runs (see the docstring)."""

    ensure_repo_app()
    from app.discovery import planner as planner_module
    from app.discovery import runs as runs_module
    from app.discovery.ranking import seeded_mark

    calls = iter(range(1, 1_000_000))
    with (
        mock.patch.object(runs_module, "uuid", _RunIds(run_id)),
        mock.patch.object(planner_module, "new_mark", lambda: seeded_mark(f"{run_id}:plan:{next(calls)}")),
    ):
        yield


# --- the day ------------------------------------------------------------------------------------------


def _work(report: Mapping[str, Any]) -> bool:
    return any(bool(value) for value in report.values())


def _turn(case: _Case) -> bool:
    """One turn of the `discovery` job: the cutoffs, the claims and batches, the poll of what was paid for, the fetches.

    Whether anything was done. A step that fails is the job's failure of a
    turn: it is counted, and the next turn goes on.
    """

    deadline = case.clock.monotonic() + TURN_SECONDS
    worked = failed = False
    case.runs.wake()
    steps: list[tuple[str, Callable[[], Mapping[str, Any]]]] = [
        ("cutoff", lambda: case.runs.cutoffs(deadline)),
        ("submit", lambda: case.runs.submissions(deadline)),
        ("poll", lambda: (case.client.wake(), case.client.poll_due())[1]),
        ("fetch", lambda: case.runs.fetches(deadline)),
    ]
    for name, step in steps:
        try:
            worked = _work(step()) or worked
        except Exception as exc:  # noqa: BLE001 - as the job: a step's failure is noted, the next turn goes on
            failed = True
            case.notes.append(f"{name}: {type(exc).__name__}: {exc}")
            logger.warning("v2 case: the %s step failed (%s)", name, type(exc).__name__)
    case.turns += 1
    if failed and not worked:
        case.failed_turns += 1
    elif worked:
        case.failed_turns = 0
    return worked


def _settle(case: _Case) -> None:
    """The turns of one moment of the day, until a turn has nothing to do."""

    for _ in range(MAX_TURNS):
        if not _turn(case) and case.failed_turns == 0:
            return
        if case.failed_turns >= FAILED_TURNS:
            case.notes.append("settle: the same step failed turn after turn")
            return
    case.notes.append(f"settle: still busy after {MAX_TURNS} turns")


def _waiting(case: _Case) -> datetime | None:
    """When the next poll of a deferred operation of the case is due, or `None` with none waiting."""

    with case.service.db.lock:
        row = case.service.db.conn.execute(
            "SELECT MIN(next_poll_at) AS due FROM discovery_operations WHERE state IN ('submitted', 'late')"
        ).fetchone()
    return datetime.fromisoformat(row["due"]) if row is not None and row["due"] else None


def _poll_until(case: _Case, limit: datetime) -> None:
    """The deferred operations polled at their moments until none waits, or the next moment of the day comes.

    A live case waits for the provider in real time as long as the day's
    clock moves -- the five minutes before a first poll, the minute or two
    between the next ones --, so the polls the record keeps are those a
    replay makes at the same moments.
    """

    while True:
        due = _waiting(case)
        if due is None or max(due, case.clock()) >= limit:
            return
        case.transports.pause(max((due - case.clock()).total_seconds(), 0.0))
        case.clock.to(due)
        _settle(case)


def drive(case: _Case, *, rank_params: Mapping[str, object] | None = None) -> Any:
    """The run's day of the case at the moments the product names; the day's moments, or `None` with no run that day."""

    from app.discovery import ranking

    day = case.day
    if day is None:
        return None
    case.clock.to(day.start_at)
    _settle(case)
    moments = sorted({day.site_at, day.submit_at})
    for position, moment in enumerate(moments):
        case.clock.to(moment)
        _settle(case)
        # The batch of this moment is polled and read before the next one goes, as the job's turns would.
        _poll_until(case, moments[position + 1] if position + 1 < len(moments) else day.cutoff_at - POLL_SLACK)
    if rank_params:
        # Read by the cutoff's ranking alone: the day was replayed as recorded.
        ranking.store_params(case.service.db, dict(rank_params), by=LAB_ACTOR)
    case.clock.to(day.cutoff_at)
    _settle(case)
    return day


# --- the pool as the lab's candidates -----------------------------------------------------------------


def _published(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return to_utc(datetime.fromisoformat(value))
    except ValueError:
        return None


def _text_chars(entry: Any) -> int | None:
    reference = (entry.features or {}).get("text")
    if entry.text_status == "text" and isinstance(reference, list) and len(reference) == 4:
        try:
            return int(reference[2])
        except (TypeError, ValueError):
            return None
    return None


def _site_operations(case: _Case, run_id: str) -> set[int]:
    """The operations of the run's `site:` queries: their results are the contract's `site_query`."""

    with case.service.db.lock:
        rows = case.service.db.conn.execute(
            "SELECT o.id AS operation, q.query_text AS query FROM discovery_operations AS o "
            "LEFT JOIN discovery_queries AS q ON q.id = o.query_id WHERE o.run_id = ?",
            (run_id,),
        ).fetchall()
    return {int(row["operation"]) for row in rows if str(row["query"] or "").startswith("site:")}


def _channel(entry: Any, sites: set[int]) -> str:
    """The contract's channel: a feed of the catalogue, `site:` to a site without one, else the plan's deferred search."""

    if entry.channel == _FEED:
        return "feed"
    operation = (entry.features or {}).get("operation")
    if isinstance(operation, int) and operation in sites:
        return "site_query"
    return entry.channel if entry.channel in CHANNELS else "search_deferred"


def _document(entry: Any, sites: set[int]) -> Document:
    language = (entry.language or "")[:2].lower()
    return Document(
        channel=_channel(entry, sites),
        url=entry.url,
        title=entry.title or entry.lead or entry.host,
        # The product's quota reads any language but Russian as not Russian: so does the contract.
        lang="ru" if language == "ru" else "en",
        published_at=_published(entry.published_at),
        summary=entry.lead or "",
        source_name=entry.host,
        text_chars=_text_chars(entry),
    )


def ledger_rows(case: _Case) -> list[dict[str, Any]]:
    """The ledger rows of the case after its setup: the run's, its plan's and Wordstat's -- what the case cost."""

    with case.service.db.lock:
        rows = case.service.db.conn.execute(
            "SELECT provider, model, kind, status, currency, cost_micros, raw_usage_json FROM generation_usage WHERE id > ? ORDER BY id",
            (case.ledger_from,),
        ).fetchall()
    found = []
    for row in rows:
        try:
            usage = json.loads(row["raw_usage_json"] or "{}")
        except ValueError:
            usage = {}
        cost = (row["cost_micros"] or 0) / 1_000_000
        found.append(
            {
                "provider": row["provider"],
                "model": row["model"],
                "kind": row["kind"],
                "status": row["status"],
                "requests": int(usage.get("requests") or 1) if isinstance(usage, dict) else 1,
                "rub": round(cost * USD_RUB if row["currency"] == "USD" else cost, 6),
            }
        )
    return found


def _category(row: Mapping[str, Any]) -> str:
    if row["provider"] == "yandexsearch":
        return "search"
    if row["kind"] == "embedding":
        return "embeddings"
    return "llm"


def cost_by_category(rows: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    totals = dict.fromkeys(COST_CATEGORIES, 0.0)
    for row in rows:
        totals[_category(row)] += float(row["rub"])
    totals = {name: round(value, 6) for name, value in totals.items()}
    totals["total"] = round(sum(totals.values()), 6)
    return totals


class V2Pipeline:
    """The candidate v2 of the lab: the product's run of a day on a topic-day's recorded exchanges."""

    name = "v2"

    def __init__(self, *, depth: int = RANKED_DEPTH, rank_params: Mapping[str, object] | None = None, label: str | None = None) -> None:
        if isinstance(depth, bool) or not isinstance(depth, int) or not 1 <= depth <= 400:
            raise LabConfigError(f"v2 depth {depth!r}: expected 1..400 ranks")
        params = dict(rank_params or {})
        if params:
            ensure_repo_app()
            from app.discovery.ranking import params_from

            try:
                params_from(params)
            except ValueError as exc:
                raise LabConfigError(f"v2 rank parameters: {exc}") from exc
            if not label:
                raise LabConfigError("a v2 re-ranked by other parameters is recorded under a label of its own (--v2-label)")
        name = label or self.name
        if not PIPELINE_PATTERN.match(name):
            raise LabConfigError(f"v2 label {name!r}: a short lowercase name")
        self.depth = depth
        self.rank_params = params
        self.label = name

    def options(self) -> dict[str, Any]:
        return {"depth": self.depth, "rank_params": dict(self.rank_params), "label": self.label}

    def run(self, inputs: DayInputs, brief: Brief) -> PipelineResult:
        """The case on the topic-day's records -- or, while it is recorded, on the outside (`inputs.transports`).

        A replay that missed what it asked for fails the topic-day when it is
        strict (`errors.ReplayMiss`), as a v1 replay does; a recording that
        could not write a record fails it always.
        """

        result, transports = self.execute(inputs, brief)
        if transports.errors:
            raise LabError(f"v2 {brief.topic.topic_id} {brief.day}: {len(transports.errors)} records not written: {transports.errors[0]}")
        strict = bool(getattr(inputs.model_answers, "strict", True)) if transports.mode == MODE_REPLAY else True
        if strict and transports.misses:
            raise ReplayMiss(
                f"v2: {len(transports.misses)} exchanges not recorded, e.g. {transports.misses[0]}; "
                "record the topic-day again (record-v2), or replay leniently"
            )
        return result

    def execute(self, inputs: DayInputs, brief: Brief) -> tuple[PipelineResult, Transports]:
        """The case run, whatever its transports noted: the result and the transports, for the caller to judge."""

        ensure_repo_app()
        transports = inputs.transports or replay_transports(inputs.exchanges, inputs.model_answers)
        case = open_case(brief, transports)
        try:
            with lab_seams(case.run_id):
                day = drive(case, rank_params=self.rank_params)
        finally:
            case.close()
        return self._result(case, brief, day), transports

    def _result(self, case: _Case, brief: Brief, day: Any) -> PipelineResult:
        runs = case.runs.runs_of(case.owner, brief.day)
        run = runs[-1] if runs else None
        pool = case.runs.pool_for(case.owner, brief.day, case.slug) if run is not None else None
        ledger = ledger_rows(case)
        ranked: list[RankedItem] = []
        if pool:
            sites = _site_operations(case, run.run_id)
            issue = sum(1 for entry in pool if (entry.features or {}).get("pool") == "issue")
            seen: set[str] = set()
            for entry in pool:
                if len(ranked) >= max(self.depth, issue):
                    break
                # One row an address as the lab reads one (`contract.canonical_url`): the run keeps
                # `…?utm_source=…` beside the address as two candidates of one story, the lab one document.
                address = canonical_url(entry.url)
                if address in seen:
                    continue
                seen.add(address)
                ranked.append(
                    RankedItem(
                        document=_document(entry, sites),
                        rank=len(ranked) + 1,
                        score=entry.score,
                        selected=(entry.features or {}).get("pool") == "issue",
                        story_id=entry.story_id,
                    )
                )
        counters = dict(run.counters) if run is not None else {}
        reason = None
        if day is None:
            reason = "no_run_day"
        elif run is None:
            reason = "not_claimed"
        elif pool is None:
            reason = run.reason or run.state
        trace = {
            "pipeline": self.label,
            "options": self.options(),
            "mode": case.transports.mode,
            "session": case.transports.session,
            "run_id": run.run_id if run is not None else None,
            "lab_run_id": case.run_id,
            "state": run.state if run is not None else None,
            "reason": run.reason if run is not None else reason,
            "reasons": counters.get("reasons") or [],
            "codes": run.codes() if run is not None else [],
            "brief": {"given": case.brief_given, "version": case.brief_version, "channel_mix": case.channel_mix},
            "catalog": len(brief.topic.v2_catalog),
            "moments": {
                name: iso_utc(getattr(day, attribute).replace(tzinfo=UTC))
                for name, attribute in (("start", "start_at"), ("site", "site_at"), ("submit", "submit_at"), ("cutoff", "cutoff_at"))
            }
            if day is not None
            else {},
            "counts": {
                name: counters.get(name)
                for name in ("candidates", "pool", "results", "added", "feed_entries", "pages", "sent", "late", "unread")
                if name in counters
            },
            "issue": sum(1 for item in ranked if item.selected),
            "selection": counters.get("selection") or {},
            "ranking": counters.get("ranking") or {},
            "plan": {name: counters.get(f"plan_{name}") for name in ("search", "site") if counters.get(f"plan_{name}") is not None},
            "model_calls": list(case.transports.calls),
            "exchanges": {"used": case.transports.used(), "misses": list(case.transports.misses)},
            "ledger": ledger,
            "turns": case.turns,
            "notes": case.notes,
        }
        return PipelineResult(
            ranked=ranked,
            trace=trace,
            cost=cost_by_category(ledger),
            # The day is simulated: its time is no latency of anything (`10-lab.md`, «Адаптер v2»).
            latency_ms=None,
            failed=pool is None,
            error=None if pool is not None else reason,
            label=self.label,
        )


def record_case(
    store: LabStore,
    brief: Brief,
    outside: Outside,
    *,
    mode: str,
    session: str,
    secrets: Sequence[str] = (),
    client: str = "fixture",
) -> tuple[PipelineResult, ExchangeSink]:
    """One topic-day recorded: the case run once against the outside, every exchange kept for its replays.

    `outside` -- the live transports of the product with the lab's keys, or
    the fixture world of a dry run (`v2_fixture.py`). The result is the
    recording's own run, a replay of the records gives the same one; what the
    sink could not write is its `errors`, for the caller to report -- after
    the case's price, which was paid either way, is journaled.
    """

    sink = ExchangeSink(
        store, day=brief.day, topic_id=brief.topic.topic_id, session=session, secrets=secrets, live=mode == MODE_LIVE, client=client
    )
    inputs = DayInputs(
        day=brief.day,
        topic_id=brief.topic.topic_id,
        documents=[],
        records=[],
        model_answers=RecordedModelAnswers([]),
        as_of=None,
        transports=recording_transports(outside, sink, mode=mode),
    )
    result, _transports = V2Pipeline().execute(inputs, brief)
    return result, sink


# What a live case may cost at most, for the lab's budget guard before it starts
# (`costs.CostJournal.guard`): the product's ceiling of a run in the shadow
# (`limits.DEFAULT_RUN_CAP_RUB_MICROS`, 15 RUB, R-D26) bounds the run's own
# steps; its plan's Wordstat is billed to the brief (three requests a version)
# and a step may cross the ceiling once before it stops the rest.
CASE_PLANNED_RUB = 20.0
# What a live case needs of `.env.lab`: the plan and the grades (DeepSeek), the
# search and the vectors (the lab's service account and folder).
LIVE_VARIABLES = ("DEEPSEEK_LAB_API_KEY", "YC_LAB_API_KEY", "YC_LAB_FOLDER_ID")


def live_outside(env: Any) -> Outside:
    """The outside of a live case: the product's own transports (gate Q5: no proxy, verified TLS), the lab's keys.

    The fetcher is the product's `Fetcher` with its real clock -- the network's
    deadlines and the pacer of a host are the network's --, every gate of it
    in force; only the run's day is simulated.
    """

    ensure_repo_app()
    from app.discovery.fetcher import Fetcher, HostPacer
    from app.discovery.llm_client import TRANSPORT
    from app.http_client import direct

    env.require(LIVE_VARIABLES, "a live case of v2")
    deepseek, yandex = env.secret("DEEPSEEK_LAB_API_KEY"), env.secret("YC_LAB_API_KEY")
    pacer = HostPacer()

    def web(service: Any, monotonic: Callable[[], float], now: Callable[[], datetime]) -> Any:
        return Fetcher.for_service(service, pacer=pacer, now=now)

    return Outside(
        chat=TRANSPORT.post_bytes,
        search_post=direct.post_bytes,
        search_get=direct.get_bytes,
        vectors=direct.post_bytes,
        web=web,
        keys=(deepseek.reveal(), yandex.reveal(), str(env.value("YC_LAB_FOLDER_ID"))),
        pause=time.sleep,
    )
