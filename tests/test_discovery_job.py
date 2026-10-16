"""The fourth background job, `discovery`, and the duties it keeps whatever the switches of v2 say.

Step DS-1.3a of `docs/discovery/stage2/plan.md` (§2.4, ADR-D01 item 3): the job
is registered always, from wave 1 on, and three of its duties do not wait for
search to be switched on -- the synchronisation of the policy registers (when
`POLICY_SYNC_ENABLED` is on), the retention of the search file and the texts,
and the polling of operations already paid for. In wave 1 only the first
exists; the other two are duties the job calls, implemented in wave 2.

The registers are fetched by `app.discovery.registries.fetch_register`, which
these tests replace with synthetic snapshots: no register file, no page of a
real register and no network (`tests/conftest.py`, `no_network`). Every name
here is invented.

Written before the code as `xfail(strict=True)` expectations (DS-1.3a) and
earned by DS-1.3b, which also adds the rest of the job's behaviour below them:
the retry schedule, the time budget, the levels of the log, the letters.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from datetime import datetime, timedelta

import pytest

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.email_sender import LocalEmailSender
from app.service import AINewsService


def _service(settings: Settings, **changes: object) -> AINewsService:
    configured = settings.model_copy(update=changes)
    return AINewsService(settings=configured, db=Database(configured.sqlite_path), generator=ContentGenerator(settings=configured))


def _switch_v2_off(service: AINewsService, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every switch of v2 off, said out loud: `DISCOVERY_ENABLED` and the
    administrator's `runtime_settings.discovery_enabled` (plan §2.4)."""

    monkeypatch.setenv("DISCOVERY_ENABLED", "false")
    with service.db.lock:
        service.db.write_runtime_setting("discovery_enabled", "false", updated_by="test")


def _snapshot(source, entries: int = 3):
    """A synthetic register: invented organisations on invented domains."""

    from app.discovery.registries import Address, RegisterEntry, RegisterSnapshot

    slug = source.register.replace("_", "-")
    return RegisterSnapshot(
        register=source.register,
        source_url=source.url,
        entries=tuple(
            RegisterEntry(
                entry_ref=str(number),
                entity_kind="organisation",
                names=(f"Вымышленное объединение «Пример {slug} {number}»",),
                addresses=(Address("domain", f"example-{number}.{slug}.invalid"),),
            )
            for number in range(1, entries + 1)
        ),
        entries_read=entries,
        content_sha256=hashlib.sha256(f"{source.register}:{entries}".encode()).hexdigest(),
    )


class _Registers:
    """Stands in for the network side of the registers and watches where it is called from."""

    def __init__(self, service: AINewsService, calls: list[str], *, failing: str | None = None) -> None:
        self.service = service
        self.calls = calls
        self.failing = failing
        self.locks_held: list[tuple[str, bool, bool]] = []

    def __call__(self, source):
        db_lock = self.service.db.lock
        generator_lock = self.service.generation_lock
        self.locks_held.append((source.register, db_lock._is_owned(), generator_lock._is_owned()))
        self.calls.append(f"fetch:{source.register}")
        if source.register == self.failing:
            raise RuntimeError("https://registry.invalid/export?token=1 brief: секретная тема acc-123")
        return _snapshot(source)


def _runs(service: AINewsService) -> dict[str, list[tuple[str, str | None]]]:
    with service.db.lock:
        rows = service.db.conn.execute(
            "SELECT register, status, error FROM policy_sync_runs ORDER BY id"
        ).fetchall()
    found: dict[str, list[tuple[str, str | None]]] = {}
    for row in rows:
        found.setdefault(row["register"], []).append((row["status"], row["error"]))
    return found


def test_the_job_synchronises_every_mandatory_register_with_the_v2_switches_off(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plan §2.4: the synchronisation of the registers is a duty of the job
    that needs `POLICY_SYNC_ENABLED` and nothing else -- with search off
    everywhere, every mandatory register of I-D11 is read and applied, and
    each is fresh afterwards."""

    from app.discovery import registries
    from app.discovery.policy import CATALOGUE

    service = _service(settings, policy_sync_enabled=True)
    _switch_v2_off(service, monkeypatch)
    calls: list[str] = []
    monkeypatch.setattr(registries, "fetch_register", _Registers(service, calls))

    service.run_discovery_turn()

    mandatory = set(CATALOGUE.mandatory_registers)
    assert {call.removeprefix("fetch:") for call in calls if call.startswith("fetch:")} == mandatory
    runs = _runs(service)
    assert set(runs) == mandatory
    for register, outcomes in runs.items():
        assert outcomes == [("ok", None)], register
    assert service.register_freshness.stale() == ()


def test_no_register_is_asked_for_while_policy_sync_is_off(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """`POLICY_SYNC_ENABLED` is `false` in code until the counters act of
    schema S1 (plan §2.4, §6): the job runs, and no register is fetched."""

    from app.discovery import registries
    from app.discovery.policy import CATALOGUE

    service = _service(settings)
    assert service.settings.policy_sync_enabled is False
    calls: list[str] = []
    monkeypatch.setattr(registries, "fetch_register", _Registers(service, calls))

    service.run_discovery_turn()

    assert calls == []
    assert _runs(service) == {}
    # Nothing synchronised is nothing fresh: I-D11 closes on it.
    assert set(service.register_freshness.stale()) == set(CATALOGUE.mandatory_registers)


@pytest.mark.parametrize("policy_sync", [True, False])
def test_the_duties_of_wave_2_are_called_whatever_the_switches(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, policy_sync: bool
) -> None:
    """The polling of operations already paid for and the retention are
    duties of the job at every step of a rollback (plan §6): the turn calls
    them with every switch of v2 off, and in the order of the plan -- what was
    paid for first, the registers next, the retention last (§2.4, §5)."""

    from app.discovery import registries

    service = _service(settings, policy_sync_enabled=policy_sync)
    _switch_v2_off(service, monkeypatch)
    calls: list[str] = []
    monkeypatch.setattr(registries, "fetch_register", _Registers(service, calls))
    job = service.discovery_job

    def poll(deadline: float) -> int:
        calls.append("paid_poll")
        return 0

    def retention(deadline: float) -> int:
        calls.append("retention")
        return 0

    monkeypatch.setattr(job, "poll_paid_operations", poll)
    monkeypatch.setattr(job, "run_retention", retention)

    service.run_discovery_turn()

    assert calls[0] == "paid_poll"
    assert calls[-1] == "retention"
    fetched = [call for call in calls if call.startswith("fetch:")]
    assert calls == ["paid_poll", *fetched, "retention"]
    assert bool(fetched) is policy_sync


def test_the_registers_are_fetched_outside_both_locks(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """The network never goes under `db.lock`, and the discovery job never
    takes `generation_lock` (I-D2, CLAUDE.md): the fetch runs with neither
    held, and another thread holding `db.lock` does not stop it from being
    sent -- only the write waits."""

    from app.discovery import registries

    service = _service(settings, policy_sync_enabled=True)
    calls: list[str] = []
    fake = _Registers(service, calls)
    fetched = threading.Event()

    def fetch(source):
        result = fake(source)
        fetched.set()
        return result

    monkeypatch.setattr(registries, "fetch_register", fetch)
    holding = threading.Event()
    release = threading.Event()

    def hold_db_lock() -> None:
        with service.db.lock:
            holding.set()
            release.wait(timeout=10)

    holder = threading.Thread(target=hold_db_lock, daemon=True)
    holder.start()
    assert holding.wait(timeout=5)
    turn: threading.Thread | None = None
    try:
        turn = threading.Thread(target=service.run_discovery_turn, daemon=True)
        turn.start()
        assert fetched.wait(timeout=5), "the fetch waited for db.lock held by another thread"
    finally:
        release.set()
        holder.join(timeout=5)
        if turn is not None:
            turn.join(timeout=10)
    assert turn is not None and not turn.is_alive()
    assert fake.locks_held, "nothing was fetched"
    for register, db_held, generator_held in fake.locks_held:
        assert not db_held, f"{register} was fetched under db.lock"
        assert not generator_held, f"{register} was fetched under generation_lock"


def test_one_failing_register_does_not_stop_the_turn_and_the_mark_names_a_class(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A failure of one register leaves the others to be synchronised and the
    retention to run (plan §2.4). What reaches the job's marks -- public in
    `/readyz` -- is the class of a failure; what reaches `policy_sync_runs`
    is a code. Neither carries the text, which may hold an address, a
    brief or an account (I-D12)."""

    from app.discovery import registries
    from app.discovery.policy import CATALOGUE
    from app.runtime_scheduler import PeriodicJob

    service = _service(settings, policy_sync_enabled=True)
    failing = CATALOGUE.mandatory_registers[0]
    calls: list[str] = []
    monkeypatch.setattr(registries, "fetch_register", _Registers(service, calls, failing=failing))
    monkeypatch.setattr(service.discovery_job, "run_retention", lambda deadline: calls.append("retention") or 0)

    job = PeriodicJob("discovery", service.run_discovery_turn, interval_seconds=30)
    job.run_once()

    assert calls[-1] == "retention"
    runs = _runs(service)
    assert set(runs) == set(CATALOGUE.mandatory_registers)
    [(status, error)] = runs[failing]
    assert status == "failed"
    assert error and " " not in error and "registry.invalid" not in error
    for register in set(CATALOGUE.mandatory_registers) - {failing}:
        assert runs[register] == [("ok", None)], register
    marks = job.marks()
    assert marks["last_error"] == "DiscoveryTurnError"
    shown = repr(marks)
    for fragment in ("registry.invalid", "token=1", "секретная", "acc-123"):
        assert fragment not in shown, fragment


# --- DS-1.3b: the schedule, the budget, the log and the letters -------------------------------


class _Clock:
    """The job's clock and its monotonic one, moved by the test."""

    def __init__(self) -> None:
        self.now = datetime(2026, 10, 12, 3, 0, 0)
        self.ticks = 0.0

    def __call__(self) -> datetime:
        return self.now

    def monotonic(self) -> float:
        return self.ticks

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


def _job(service: AINewsService, clock: _Clock, *, mailer=None, budget: float = 20.0, sources=None):
    from app.discovery.job import DiscoveryJob

    return DiscoveryJob(
        service,
        mailer=mailer if mailer is not None else LocalEmailSender(production=True),
        clock=clock,
        monotonic=clock.monotonic,
        budget_seconds=budget,
        sources=sources,
    )


def _one_source(register: str = "foreign_agents"):
    from app.discovery import registries

    return (registries.source_of(register),)


def test_a_failed_register_is_asked_again_after_an_hour_then_every_six(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plan §2.4: a source that is down does not eat every turn -- the next
    attempt an hour later, then six hours later each time; a success puts the
    register back on its day."""

    from app.discovery import registries

    service = _service(settings, policy_sync_enabled=True)
    clock = _Clock()
    asked: list[str] = []
    outcome = {"fail": True}

    def fetch(source):
        asked.append(clock.now.isoformat())
        if outcome["fail"]:
            raise registries.RegistryError(registries.CODE_HTTP, "HTTP 503")
        return _snapshot(source)

    monkeypatch.setattr(registries, "fetch_register", fetch)
    job = _job(service, clock, sources=_one_source())

    def turn_at(**delta: float) -> None:
        clock.advance(**delta)
        job.run_turn()

    turn_at()  # 03:00 -- fails
    turn_at(minutes=59)  # 03:59 -- not yet
    turn_at(minutes=2)  # 04:01 -- fails again
    turn_at(hours=5, minutes=58)  # 09:59 -- not yet
    turn_at(minutes=3)  # 10:02 -- fails a third time
    turn_at(hours=6, minutes=1)  # 16:03 -- again, six hours on
    outcome["fail"] = False
    turn_at(hours=6, minutes=1)  # 22:04 -- succeeds
    turn_at(hours=23)  # 21:04 the next day -- not a day yet
    turn_at(hours=1, minutes=1)  # 22:05 -- a day has passed

    assert asked == [
        "2026-10-12T03:00:00",
        "2026-10-12T04:01:00",
        "2026-10-12T10:02:00",
        "2026-10-12T16:03:00",
        "2026-10-12T22:04:00",
        "2026-10-13T22:05:00",
    ]
    with service.db.lock:
        statuses = [row[0] for row in service.db.conn.execute("SELECT status FROM policy_sync_runs ORDER BY id")]
    assert statuses == ["failed", "failed", "failed", "failed", "ok", "unchanged"]


def test_the_schedule_survives_a_restart(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """The job keeps its schedule in memory and reads it from
    `policy_sync_runs` when it is built: a restart neither asks a register
    early nor forgets a failure."""

    from app.discovery import registries

    service = _service(settings, policy_sync_enabled=True)
    clock = _Clock()
    asked: list[str] = []

    def fail(source):
        asked.append(source.register)
        raise registries.RegistryError(registries.CODE_FETCH)

    monkeypatch.setattr(registries, "fetch_register", fail)
    _job(service, clock, sources=_one_source()).run_turn()
    clock.advance(minutes=30)
    _job(service, clock, sources=_one_source()).run_turn()
    clock.advance(minutes=31)
    _job(service, clock, sources=_one_source()).run_turn()

    assert asked == ["foreign_agents", "foreign_agents"]


def test_a_turn_stops_starting_registers_once_its_budget_is_spent(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """None started past the budget -- not even one when the turn is already
    spent (G-S2 F-1): the rest wait for the next turn, so a slow source never
    holds the job (risk R15)."""

    from app.discovery import registries

    service = _service(settings, policy_sync_enabled=True)
    clock = _Clock()
    asked: list[str] = []

    def slow(source):
        asked.append(source.register)
        clock.ticks += 15.0
        return _snapshot(source)

    monkeypatch.setattr(registries, "fetch_register", slow)
    job = _job(service, clock, budget=20.0)

    assert job.sync_registers(clock.monotonic()) == {} and asked == []
    job.run_turn()
    assert len(asked) == 2
    job.run_turn()
    assert len(asked) == 4
    job.run_turn()
    assert len(asked) == 5
    job.run_turn()
    assert len(asked) == 5
    assert sorted(asked) == sorted(source.register for source in registries.SOURCES if source.enabled)


def test_the_outside_failing_is_a_warning_and_never_an_error(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Plan §2.4: a register that is down or refused is expected -- a
    `WARNING`, a code, and the turn ends without an error mark."""

    from app.discovery import registries

    service = _service(settings, policy_sync_enabled=True)
    clock = _Clock()

    def fetch(source):
        if source.register == "foreign_agents":
            raise registries.RegistryError(registries.CODE_TLS, "certificate verify failed for https://x.invalid/?token=1")
        if source.register == "undesirable":
            return _snapshot(source, entries=0)
        return _snapshot(source)

    monkeypatch.setattr(registries, "fetch_register", fetch)
    with caplog.at_level(logging.INFO, logger="app.discovery.job"):
        report = _job(service, clock).run_turn()

    assert report["registers"]["foreign_agents"] == "failed"
    assert report["registers"]["undesirable"] == "refused"
    records = [record for record in caplog.records if record.name == "app.discovery.job"]
    assert not [record for record in records if record.levelno >= logging.ERROR]
    warnings = [record.getMessage() for record in records if record.levelno == logging.WARNING]
    assert any("foreign_agents" in message and "tls_failed" in message for message in warnings)
    assert any("undesirable" in message and "empty" in message for message in warnings)
    assert all("token=1" not in message for message in warnings)


def test_a_success_refreshes_the_register_for_i_d11(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.discovery import registries
    from app.discovery.policy import CATALOGUE

    service = _service(settings, policy_sync_enabled=True)
    clock = _Clock()
    monkeypatch.setattr(registries, "fetch_register", lambda source: _snapshot(source))

    assert set(service.register_freshness.stale(clock.now)) == set(CATALOGUE.mandatory_registers)
    _job(service, clock).run_turn()

    assert service.register_freshness.stale(clock.now + timedelta(hours=72)) == ()
    later = clock.now + timedelta(hours=73)
    assert set(service.register_freshness.stale(later)) == set(CATALOGUE.mandatory_registers)


def test_a_changed_list_is_mailed_once_and_marked(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.discovery import registries
    from app.discovery.policy import registers as store

    service = _service(settings, policy_sync_enabled=True)
    clock = _Clock()
    outbox = LocalEmailSender(production=True)
    monkeypatch.setattr(registries, "fetch_register", lambda source: _snapshot(source))
    job = _job(service, clock, mailer=outbox, sources=_one_source("undesirable"))

    job.run_turn()
    clock.advance(hours=25)
    job.run_turn()

    [message] = outbox.sent
    assert message.to == service.settings.admin_email
    assert message.subject == store.LETTER_SUBJECT_CHANGED
    with service.db.lock:
        rows = service.db.conn.execute("SELECT status, notified_at FROM policy_sync_runs ORDER BY id").fetchall()
    assert [(row["status"], bool(row["notified_at"])) for row in rows] == [("ok", True), ("unchanged", False)]


def test_a_letter_that_did_not_leave_is_journaled_and_the_run_stays_unmarked(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A mail outage shows the way it does for every letter of the service:
    `email_send_failed` in the security journal, which `deploy/ops_check.py`
    reports."""

    from app.discovery import registries
    from app.email_sender import EmailDeliveryError

    class Broken:
        name = "broken"

        def send(self, message) -> None:
            raise EmailDeliveryError("SMTPServerDisconnected")

    service = _service(settings, policy_sync_enabled=True)
    monkeypatch.setattr(registries, "fetch_register", lambda source: _snapshot(source))

    _job(service, _Clock(), mailer=Broken(), sources=_one_source("extremist_orgs")).run_turn()

    with service.db.lock:
        events = service.db.conn.execute(
            "SELECT outcome, reason, payload_json FROM security_events WHERE event_type = 'email_send_failed'"
        ).fetchall()
        notified = service.db.conn.execute("SELECT notified_at FROM policy_sync_runs").fetchone()["notified_at"]
    [event] = events
    assert event["outcome"] == "failure" and event["reason"] == "SMTPServerDisconnected"
    assert '"purpose": "policy_register_diff"' in event["payload_json"]
    assert notified is None



def test_a_step_that_fails_the_same_way_turn_after_turn_logs_its_traceback_once(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """G-S2 F-8: one defect that persists is one traceback, then a line a turn naming the step and the class --
    until the step succeeds or fails another way."""

    from app.discovery.job import DiscoveryTurnError

    service = _service(settings)
    job = _job(service, _Clock())
    outcome = {"fail": "runs: 1 fetch step(s) failed"}

    def fetches(deadline):
        if outcome["fail"]:
            raise RuntimeError(outcome["fail"])
        return {}

    monkeypatch.setattr(job, "run_fetches", fetches)

    def turn() -> list[logging.LogRecord]:
        caplog.clear()
        with caplog.at_level(logging.ERROR, logger="app.discovery.job"):
            try:
                job.run_turn()
            except DiscoveryTurnError:
                pass
        return [record for record in caplog.records if record.name == "app.discovery.job"]

    [first] = turn()
    [second] = turn()
    [third] = turn()
    assert first.exc_info is not None
    assert second.exc_info is None and third.exc_info is None
    assert "fetch" in second.getMessage() and "RuntimeError" in second.getMessage()
    assert "runs: 1" not in second.getMessage()
    outcome["fail"] = "runs: 2 fetch step(s) failed"  # another failure: its traceback
    [other] = turn()
    assert other.exc_info is not None
    outcome["fail"] = ""
    assert turn() == []
    outcome["fail"] = "runs: 2 fetch step(s) failed"  # after a success, the traceback again
    [again] = turn()
    assert again.exc_info is not None
