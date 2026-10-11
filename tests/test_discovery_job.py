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

Written before the code: every expectation is `xfail(strict=True)` until
DS-1.3b earns it, and the modules under test are imported inside each test, so
the file collects before they exist.
"""

from __future__ import annotations

import hashlib
import threading

import pytest

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.service import AINewsService

EXPECTATION = pytest.mark.xfail(
    strict=True,
    reason="DS-1.3a: the discovery job and the synchronisation of the registers arrive with DS-1.3b",
)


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


@EXPECTATION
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


@EXPECTATION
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


@EXPECTATION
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


@EXPECTATION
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


@EXPECTATION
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
