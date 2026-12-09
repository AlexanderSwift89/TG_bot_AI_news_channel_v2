"""How fresh the mandatory registers are: invariant I-D11 (step DS-1.3b).

`docs/discovery/stage2/plan.md` §2.5: while any mandatory register -- the four
lists of the Ministry of Justice and the Bank of Russia's warning list
(`CATALOGUE.mandatory_registers`) -- has had no successful synchronisation for
72 hours, the policy is fail-closed:

- v2 sends no search, loads no page and polls no feed (wave 2);
- a new verdict of level T is never «разрешено», at most «на одобрении» (step 1.5);
- a GNews query of v1 does not leave in `enforce` (step 1.4).

A register that was never synchronised is stale: with `POLICY_SYNC_ENABLED`
off, everything above stays closed, which is the point of the switch staying
off until the counters act of schema S1.

The newest successful run of each register is kept in memory as well
(`RegisterFreshness`): `/readyz` reads it on every probe and must not queue
behind a writer that holds `db.lock` (`app/api/web.py`), and the gates read it
on every query. One process, one writer -- the synchronisation records each
success here after its commit -- so the copy cannot drift from the table; a
restored database is read again at the next start.

`stale_registers` is the pure rule, for a caller that brings its own dates.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from app.discovery.policy.catalogue import CATALOGUE
from app.time_utils import as_utc_naive, utc_now_naive

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.db import Database

FRESHNESS_WINDOW = timedelta(hours=72)
FRESH = "ok"
STALE = "stale"
# The statuses of `policy_sync_runs` that count as a successful synchronisation:
# a list applied, or read and found the same.
SUCCESS_STATUSES = ("ok", "unchanged")


def freshness(last_success: str | datetime | None, now: datetime) -> str:
    """`ok` within 72 hours of the last successful synchronisation, `stale` past them or without one."""

    if not last_success:
        return STALE
    try:
        moment = last_success if isinstance(last_success, datetime) else datetime.fromisoformat(last_success)
    except ValueError:
        return STALE
    return FRESH if as_utc_naive(now) - as_utc_naive(moment) <= FRESHNESS_WINDOW else STALE


def stale_registers(
    last_successes: Mapping[str, str | datetime | None],
    now: datetime,
    registers: Iterable[str] = CATALOGUE.mandatory_registers,
) -> tuple[str, ...]:
    """The registers of `registers` that are stale at `now`, in their order."""

    return tuple(register for register in registers if freshness(last_successes.get(register), now) == STALE)


def last_successes(db: Database) -> dict[str, str]:
    """The newest successful synchronisation of each register, from `policy_sync_runs`."""

    with db.lock:
        rows = db.conn.execute(
            "SELECT register, MAX(finished_at) AS finished_at FROM policy_sync_runs "
            "WHERE status IN (?, ?) AND finished_at IS NOT NULL GROUP BY register",
            SUCCESS_STATUSES,
        ).fetchall()
    return {row["register"]: row["finished_at"] for row in rows}


class RegisterFreshness:
    """The newest success of each register, in memory, and what it means for I-D11."""

    def __init__(
        self,
        db: Database,
        *,
        registers: Iterable[str] | None = None,
        clock: Callable[[], datetime] = utc_now_naive,
    ) -> None:
        self.registers = tuple(registers) if registers is not None else CATALOGUE.mandatory_registers
        self._clock = clock
        self._lock = threading.Lock()
        self._last: dict[str, str] = last_successes(db)

    def record(self, register: str, finished_at: str) -> None:
        """A synchronisation of `register` succeeded at `finished_at` (naive UTC, ISO)."""

        with self._lock:
            known = self._last.get(register)
            if known is None or finished_at > known:
                self._last[register] = finished_at

    def last_success(self, register: str) -> str | None:
        with self._lock:
            return self._last.get(register)

    def snapshot(self, now: datetime | None = None) -> dict[str, str]:
        """`ok` or `stale` for every mandatory register, in the catalogue's order."""

        moment = now or self._clock()
        with self._lock:
            known = dict(self._last)
        return {register: freshness(known.get(register), moment) for register in self.registers}

    def stale(self, now: datetime | None = None) -> tuple[str, ...]:
        """The mandatory registers that close search, the GNews of `enforce` and «разрешено»."""

        return tuple(register for register, state in self.snapshot(now).items() if state == STALE)

    def fresh(self, now: datetime | None = None) -> bool:
        return not self.stale(now)

    def report(self, *, sync_enabled: bool, now: datetime | None = None) -> dict[str, object]:
        """What `/readyz` shows: whether the synchronisation is on and each register's state. Codes only."""

        return {"sync": "on" if sync_enabled else "off", "freshness": self.snapshot(now)}
