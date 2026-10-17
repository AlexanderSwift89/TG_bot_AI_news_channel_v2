"""The fourth background job, `discovery`: short turns with a time budget and priorities (step DS-1.3b).

ADR-D01 item 3 and `docs/discovery/stage2/plan.md` §2.4, §5. One thread
(`app/runtime_scheduler.py`), outside `db.lock` and `generation_lock`, like the
surface dispatch: the network of a turn never waits for a generation, and a
generation never waits for it. The job is registered whatever the switches of
v2 say, because three of its duties do not depend on them:

- the polling of operations already paid for (step DS-2.6, U-9), through the
  service's Search API client (`app/discovery/search_client.py`);
- the synchronisation of the policy registers, while `POLICY_SYNC_ENABLED` is
  on: every mandatory register of I-D11 once a day, a failed one again an hour
  later and then every six hours (`app.discovery.policy.registers`);
- the retention of the search file and of the journals v2 keeps in the main
  database, once an hour (`app.discovery.retention`, step DS-2.1b).

The work of v2 itself goes only for owners whose effective mode is not `off`,
in the priorities of plan §2.4: the cutoffs of the runs (1), their claims and
batches of queries (2), the poll of what was paid for (3, a duty above), the
fetches of the runs -- results, feeds, pages, and their ranking, the vectors
and the grades of the model, owner after owner (4; the runs:
`app/discovery/runs.py`, step DS-2.9; the ranking:
`app/discovery/scoring.py`, step DS-3.3), the reclassification of the briefs
after a new policy version (POL-07, step DS-1.6), the catalogue of the topics'
sources (5, step DS-2.8), the registers (6) and the retention (7).

The shadow's comparisons of the decided days (step DS-3.8b,
`app/discovery/shadow.py`) are built after the reclassification, at most once
a minute: local work -- the run's pool, the day's draft, two tables of the
main database -- that neither pays nor fetches, and a day built by the desk's
request first is not built again.

A turn has a time budget (`TURN_BUDGET_SECONDS`), and the next turn starts
the scheduler's interval after this one started -- at once while the fetches
stopped on the budget with pages of a run left before its cutoff
(`REPORT_AGAIN`, G-S2 F-5): a day's pages are fetched between `S` and the
cutoff only by a thread that keeps fetching. What does not fit continues
on the next turn: the fetches stop while a whole fetch no longer fits, the
registers are read one by one while the budget lasts, and no paid step or
register read starts once it is spent -- not even one (G-S2 F-1); a call of a
model that started ends at its own deadline, its timeout of the whole call
(`app/discovery/llm_client.py`). The next turn begins with the cutoffs, so no
owner's catalogue, fetches, registers or retention move another owner's
cutoff by more than such a step (risk R15). A register that fails does not
stop the others, and a step that fails does not stop the next.

Failures of the outside -- a source that is down, a page that changed, a list
the guard refused -- are expected: a `WARNING` in the log and a code in
`policy_sync_runs`, never an `ERROR`. Anything else is a defect of the code: it
is logged with its traceback -- once while it repeats turn after turn, then a
line without it (G-S2 F-8) --, the other steps still run, and the turn ends
with `DiscoveryTurnError`, which names the steps and nothing more, a line of
the scheduler's without a traceback. Its class is what the public `/readyz`
shows (`PeriodicJob`); no text of an exception -- an address, a query, a brief
-- leaves the log (I-D12).
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from app.discovery import registries, retention
from app.discovery.policy import registers as register_store
from app.discovery.publishers import site_matcher
from app.discovery.runs import ACTIVE_STATES, FINAL_STATES
from app.discovery.shadow import ShadowDesk
from app.email_sender import EmailDeliveryError, EmailSender, resolve_email_sender
from app.security_audit import EVENT_EMAIL_SEND_FAILED, OUTCOME_FAILURE, record_event
from app.time_utils import utc_now_naive

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.service import AINewsService

logger = logging.getLogger(__name__)

# The interval of the job is the scheduler's, 30 s by default; a turn that
# used more than this would leave the cutoff of the next one waiting, so the
# registers stop being started once it is spent.
TURN_BUDGET_SECONDS = 20.0

STEP_CUTOFF = "cutoff"
STEP_SUBMIT = "submit"
STEP_PAID_POLL = "paid_poll"
STEP_FETCH = "fetch"
STEP_V2 = "v2"
STEP_SHADOW = "shadow"
STEP_CATALOG = "catalog"
STEP_REGISTERS = "registers"
STEP_RETENTION = "retention"

# `policy_sync_runs.error` for a failure that is ours, not the source's.
CODE_INTERNAL = "internal_error"
CODE_APPLY = "apply_failed"

# What a turn's report says beside its steps: the fetches of a run stopped on
# the turn's budget with pages left before its cutoff -- the next turn is
# wanted at once (`app/runtime_scheduler.py`, G-S2 F-5).
REPORT_AGAIN = "again"

# The runs' marks `/readyz` shows (I-D12, step DS-3.9): how many runs are
# active and how many ended `ready`, `partial` or `failed` in the last day.
# Counted from the main database by this thread, after a turn's steps, at most
# once a minute and only when `db.lock` is free at once: a writer holding it
# for minutes (a cover being drawn) leaves the last count in place, and no
# turn -- no cutoff -- waits for a count. The probe reads them from memory.
RUN_MARKS_SECONDS = 60.0
RUN_MARKS_WINDOW = timedelta(hours=24)
# The shadow's comparisons are looked for at most this often: a day decided a
# minute late loses nothing, and a turn with none due reads one grouped query.
SHADOW_SECONDS = 60.0


def turn_wants_another(report: object) -> bool:
    """Whether a turn's report asks for the next turn at once: its fetches stopped on the budget, pages waiting."""

    return isinstance(report, Mapping) and bool(report.get(REPORT_AGAIN))


class DiscoveryTurnError(RuntimeError):
    """A turn in which a step failed on a defect of the code. It names the steps, nothing else."""


class DiscoveryJob:
    """The turn of the `discovery` job and its duties."""

    def __init__(
        self,
        service: AINewsService,
        *,
        mailer: EmailSender | None = None,
        sources: Sequence[registries.RegistrySource] | None = None,
        clock: Callable[[], datetime] = utc_now_naive,
        monotonic: Callable[[], float] = time.monotonic,
        budget_seconds: float = TURN_BUDGET_SECONDS,
    ) -> None:
        self.service = service
        self._mailer = mailer
        self.sources = tuple(sources) if sources is not None else registries.SOURCES
        self.clock = clock
        self.monotonic = monotonic
        self.budget_seconds = budget_seconds
        self._defects: list[str] = []
        # The last failure of each step that keeps failing, by step: the class
        # and the text, kept here and never logged (I-D12). The same failure on
        # the next turn is a line without its traceback again (G-S2 F-8).
        self._failing: dict[str, str] = {}
        # When each register is due, read once here -- the service is built
        # before any thread runs -- and moved on by every attempt: the job is
        # the only writer of `policy_sync_runs`. A turn decides what to fetch
        # without the database, so a writer that holds `db.lock` for minutes
        # (a cover being drawn) delays only the write of a synchronisation,
        # never its request.
        self._states = register_store.register_states(
            service.db, [source.register for source in self.sources if source.enabled]
        )
        # Registers the administrator asked to read again at the next turn, out
        # of their schedule: a refused list they accepted (`request_sync`). Written
        # from an HTTP thread, read by the job's.
        self._requested: set[str] = set()
        self._requested_lock = threading.Lock()
        # Sites a publisher refused (`app/discovery/publishers.py`), to be
        # dropped from the search file once more at the next turn: a pass that
        # started before the refusal holds the index it started with, and may
        # keep a text of the site after the first drop. Written from an HTTP
        # thread, read by the job's; a restart forgets them and ends that pass.
        self._sites_to_drop: set[str] = set()
        # The retention's next pass, on the monotonic clock: the first turn's.
        self._retention_due = 0.0
        # The runs' marks of `/readyz` (`run_marks`): written by this thread,
        # read by the probe's. `None` until the first count.
        self._marks_lock = threading.Lock()
        self._run_marks: dict[str, object] = {"active": None, "day": None, "counted_at": None}
        self._marks_due = 0.0
        # The next look for the shadow's comparisons due, on the monotonic clock.
        self._shadow_due = 0.0

    def run_marks(self) -> dict[str, object]:
        """The runs' aggregates as last counted (I-D12): numbers by state and a time, no run of anybody's."""

        with self._marks_lock:
            day = self._run_marks["day"]
            return {**self._run_marks, "day": dict(day) if isinstance(day, dict) else day}

    def count_runs(self) -> bool:
        """Count the runs for `/readyz`, at most once a minute, never waiting for `db.lock`. Whether it counted.

        Codes and numbers only: the active runs, and the runs that ended in the
        last day by state. A count `db.lock` did not let through at once is the
        next turn's; the last one stays meanwhile, with its time.
        """

        moment = self.monotonic()
        if moment < self._marks_due:
            return False
        db = self.service.db
        if not db.lock.acquire(blocking=False):
            return False
        try:
            self._marks_due = moment + RUN_MARKS_SECONDS
            now = self.clock()
            since = (now - RUN_MARKS_WINDOW).isoformat()
            rows = db.conn.execute(
                "SELECT state, COUNT(*) AS n FROM discovery_runs "
                f"WHERE state IN ({', '.join('?' for _ in ACTIVE_STATES)}) "
                f"OR (state IN ({', '.join('?' for _ in FINAL_STATES)}) AND finished_at >= ?) GROUP BY state",
                (*ACTIVE_STATES, *FINAL_STATES, since),
            ).fetchall()
        except sqlite3.Error as exc:
            logger.warning("discovery: the runs were not counted for /readyz (%s)", type(exc).__name__)
            return False
        finally:
            db.lock.release()
        counts = {str(row["state"]): int(row["n"]) for row in rows}
        marks = {
            "active": sum(counts.get(state, 0) for state in ACTIVE_STATES),
            "day": {state: counts.get(state, 0) for state in FINAL_STATES},
            "counted_at": now.isoformat(timespec="seconds"),
        }
        with self._marks_lock:
            self._run_marks = marks
        return True

    def request_sync(self, register: str) -> None:
        """Read `register` at the next turn whatever its schedule says: the administrator accepted its shrink."""

        with self._requested_lock:
            self._requested.add(register)

    def request_site_drop(self, address: str) -> None:
        """Drop a refused publisher's site from the search file again at the next turn (a domain, or `host/path`)."""

        with self._requested_lock:
            self._sites_to_drop.add(address)

    def _drop_refused_sites(self) -> int:
        """The second drop of the sites refused since the last turn: the search file only, never `db.lock`. Rows dropped.

        A site leaves the set once its drop is done: one that failed is tried
        again at the next turn.
        """

        with self._requested_lock:
            sites = sorted(self._sites_to_drop)
        if not sites:
            return 0
        store = self.service.discovery_store
        dropped = 0
        for address in sites:
            if store is not None:
                _value, _kind, matches = site_matcher(address)
                dropped += sum(store.drop_site(matches).values())
            with self._requested_lock:
                self._sites_to_drop.discard(address)
        return dropped

    def _requests(self) -> frozenset[str]:
        with self._requested_lock:
            return frozenset(self._requested)

    def _done_request(self, register: str) -> None:
        with self._requested_lock:
            self._requested.discard(register)

    @property
    def mailer(self) -> EmailSender:
        # Resolved on first use, as `build_app` does, so the job built with the
        # service at start-up opens no SMTP connection until it has a letter.
        if self._mailer is None:
            self._mailer = resolve_email_sender(self.service.settings)
        return self._mailer

    def run_turn(self) -> dict[str, object]:
        """One turn: the steps in the order of the plan, within the budget. What each step did, by step."""

        deadline = self.monotonic() + self.budget_seconds
        self._defects = []
        report: dict[str, object] = {}
        steps = (
            (STEP_CUTOFF, self.run_cutoffs),
            (STEP_SUBMIT, self.run_submissions),
            (STEP_PAID_POLL, self.poll_paid_operations),
            (STEP_FETCH, self.run_fetches),
            (STEP_V2, self.run_v2),
            (STEP_SHADOW, self.run_shadow),
            (STEP_CATALOG, self.run_catalog),
            (STEP_REGISTERS, self.sync_registers),
            (STEP_RETENTION, self.run_retention),
        )
        for name, step in steps:
            try:
                report[name] = step(deadline)
            except Exception as exc:
                signature = f"{type(exc).__name__}: {exc}"
                if self._failing.get(name) == signature:
                    logger.error("discovery: the %s step failed again (%s)", name, type(exc).__name__)
                else:
                    logger.exception("discovery: the %s step failed", name)
                self._failing[name] = signature
                self._defects.append(name)
            else:
                self._failing.pop(name, None)
        # After the steps, whatever they did: the marks of `/readyz` wait for
        # the turn's work, never the other way round.
        self.count_runs()
        if self._defects:
            raise DiscoveryTurnError("steps failed: " + ", ".join(dict.fromkeys(self._defects)))
        # Pages of a run wait before its cutoff and the fetches stopped on the
        # budget: the scheduler starts the next turn at once (G-S2 F-5).
        report[REPORT_AGAIN] = bool(getattr(self.service.runs, "behind", False))
        return report

    # --- the duties of wave 2 --------------------------------------------------------------

    def run_cutoffs(self, deadline: float) -> dict[str, int]:
        """Priority 1 (plan §2.4): every run whose cutoff has come, cut into its pool (`DayRuns.cutoffs`, step 2.9)."""

        return self.service.runs.cutoffs(deadline)

    def run_submissions(self, deadline: float) -> dict[str, int]:
        """Priority 2: today's runs of the owners of v2 claimed, their batches of queries sent at their moments."""

        return self.service.runs.submissions(deadline)

    def run_fetches(self, deadline: float) -> dict[str, int]:
        """Priority 4, after the poll of what was paid for: the runs' results, feeds and pages, owner after owner."""

        return self.service.runs.fetches(deadline)

    def run_v2(self, deadline: float) -> int:
        """POL-07: the versions of briefs classified under an older policy go through level T
        again, the platform paying, while the turn lasts -- none once it is spent
        (`BriefDesk.reclassify_stale`, step DS-1.6) -- after the runs' work of the turn,
        before the catalogue."""

        return self.service.briefs.reclassify_stale(until=lambda: self.monotonic() >= deadline)

    def run_shadow(self, deadline: float) -> dict[str, int] | None:
        """The shadow's comparisons of the decided days not built yet (step DS-3.8b), at most once a minute.

        `ShadowDesk.build_due`: a day whose runs of the shadow have all ended,
        with the draft of v1 or past its wait for one; none past the turn's
        time. The look for what is due never waits for `db.lock`: held by a
        writer, it is the next turn's, and nothing after it in this turn waits
        (I-D2: the registers are fetched whoever holds the base). Outcomes by
        code, or `None` when no look was due or made.
        """

        moment = self.monotonic()
        if moment < self._shadow_due or moment >= deadline:
            return None
        report = ShadowDesk(self.service, clock=self.clock).build_due(
            now=self.clock(), until=lambda: self.monotonic() >= deadline, wait=False
        )
        if report is not None:
            self._shadow_due = moment + SHADOW_SECONDS
        return report

    def poll_paid_operations(self, deadline: float) -> dict[str, int]:
        """Poll the deferred operations already paid for, whatever the switches (step DS-2.6, U-9).

        `AINewsService.search_client` (`app/discovery/search_client.py`): each
        poll inside `discovery_billing(budget=False)` on the payer of its row;
        an operation of a topic no longer allowed is closed with its results
        unread (I-D4); a row a restart left without an id becomes `unknown`
        and is never sent again (I-D9). While the turn has time, at least one;
        a turn with nothing due reads no database. Counts by outcome.
        """

        return self.service.search_client.poll_due(until=lambda: self.monotonic() >= deadline)

    def run_catalog(self, deadline: float) -> dict[str, int]:
        """The catalogues of the topics' sources (step DS-2.8): priority 5 of plan §2.4, after what was paid for.

        `app/discovery/catalog.py`: the builds of the owners whose effective
        mode is not `off` -- started, searched, their results read -- and the
        sources due, one fetch a step while a whole fetch fits in the turn;
        nothing while a mandatory register is stale (I-D11). One owner's
        failure does not stop the others; the step reports how many failed.
        First, whatever the switches, the sites a publisher refused since the
        last turn leave the search file once more (`app/discovery/publishers.py`).
        """

        dropped = self._drop_refused_sites()
        if dropped:
            logger.info("discovery: %d rows of refused publishers' sites dropped again", dropped)
        return self.service.source_catalog.run_due(deadline)

    def run_retention(self, deadline: float) -> dict[str, int] | None:
        """The retention of the search file and of v2's journals, whatever the switches (step DS-2.1b).

        `app/discovery/retention.py`: at most once an hour, and only while the
        turn has time left -- it is the last of the turn's priorities, and a
        pass that does not fit is the next turn's. Rows dropped by table, or
        `None` when no pass was due.
        """

        now = self.monotonic()
        if now < self._retention_due or now >= deadline:
            return None
        # Moved on before the pass: one that fails is tried again in an hour,
        # not on every turn with its traceback.
        self._retention_due = now + retention.RETENTION_INTERVAL_SECONDS
        return retention.run_retention(self.service, self.clock())

    # --- the registers ---------------------------------------------------------------------

    def sync_registers(self, deadline: float) -> dict[str, str]:
        """Synchronise the registers that are due, while the budget lasts. Status by register."""

        if not self.service.settings.policy_sync_enabled:
            return {}
        now = self.clock()
        requested = self._requests()
        outcome: dict[str, str] = {}
        for source in self.sources:
            state = self._states.get(source.register)
            if not source.enabled or state is None:
                continue
            if not (state.due(now) or source.register in requested):
                continue
            if self.monotonic() >= deadline:
                # Not one past the turn's budget (G-S2 F-1): a read of a register
                # may take its 30 seconds a read, and the next turn's cutoffs wait.
                break
            self._done_request(source.register)
            outcome[source.register] = self._sync(source)
        return outcome

    def _sync(self, source: registries.RegistrySource) -> str:
        db = self.service.db
        started = self.clock()
        try:
            # The network, with neither lock held (I-D2).
            snapshot = registries.fetch_register(source)
        except registries.RegistryError as exc:
            result = register_store.record_failure(
                db, source.register, started_at=started, finished_at=self.clock(), code=exc.code, source_url=source.url
            )
            self._moved_on(result)
            logger.warning(
                "policy register %s: not read (%s); the next attempt in %s",
                source.register,
                exc.code,
                result.next_attempt_in(),
            )
            return result.status
        except Exception:
            logger.exception("policy register %s: the client failed", source.register)
            return self._defect(source, started, CODE_INTERNAL)
        try:
            result = register_store.apply_snapshot(db, snapshot, started_at=started, finished_at=self.clock())
        except Exception:
            logger.exception("policy register %s: the list was read and could not be applied", source.register)
            return self._defect(source, started, CODE_APPLY)
        self._moved_on(result)
        if result.succeeded:
            self.service.register_freshness.record(source.register, result.finished_at)
            logger.info(
                "policy register %s: %s, %s positions in force (%s before), %s",
                source.register,
                result.status,
                result.entries_in_force,
                result.previous_in_force,
                ", ".join(f"{key} {value}" for key, value in sorted(result.counts.items()) if value) or "no change",
            )
        else:
            logger.warning(
                "policy register %s: the list was not applied (%s): %s positions against %s in force; the previous list stays",
                source.register,
                result.error,
                result.entries_in_force,
                result.previous_in_force,
            )
        if result.notify:
            try:
                self._notify(result)
            except Exception:
                logger.exception("policy register %s: the letter to the administrator failed", source.register)
                self._defects.append(STEP_REGISTERS)
        return result.status

    def _moved_on(self, result: register_store.SyncResult) -> None:
        self._states[result.register] = register_store.state_after(self._states.get(result.register), result)

    def _defect(self, source: registries.RegistrySource, started: datetime, code: str) -> str:
        self._defects.append(STEP_REGISTERS)
        try:
            result = register_store.record_failure(
                self.service.db, source.register, started_at=started, finished_at=self.clock(), code=code, source_url=source.url
            )
        except Exception:
            logger.exception("policy register %s: the failure could not be recorded", source.register)
        else:
            self._moved_on(result)
        return register_store.STATUS_FAILED

    def _notify(self, result: register_store.SyncResult) -> None:
        db = self.service.db
        message = register_store.letter(result, to=self.service.settings.admin_email)
        try:
            self.mailer.send(message)
        except EmailDeliveryError as exc:
            # The run stays without `notified_at`, and the journal shows a mail
            # outage the way it does for every other letter (`app/leads.py`).
            record_event(
                db,
                EVENT_EMAIL_SEND_FAILED,
                OUTCOME_FAILURE,
                reason=str(exc),
                payload={"purpose": "policy_register_diff", "register": result.register, "run_id": result.run_id},
            )
            logger.warning("policy register %s: the letter to the administrator was not sent (%s)", result.register, exc)
            return
        register_store.mark_notified(db, result.run_id, self.clock())
