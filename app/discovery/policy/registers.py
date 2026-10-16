"""The registers in the database: when one is due, how a snapshot is applied, what the administrator reads (step DS-1.3b).

The network side is `app.discovery.registries`; the schedule and the order of
a turn are the job's (`app.discovery.job`). Here is everything that touches
`policy_names`, `policy_denylist` and `policy_sync_runs` for a synchronisation,
each function one pass under `db.lock` -- never across a network call.

**When.** Every register once a day (`SYNC_INTERVAL`). After a failure -- the
source down, a page that changed, a list that was refused -- the next attempt
comes an hour later, and after the second failure in a row six hours later
(`docs/discovery/stage2/plan.md` §2.4): a register that is down must not eat
every turn of the job, and three attempts in the 72 hours of I-D11 are still
left.

**The guard.** A list that comes back empty, or with more than a fifth of its
positions gone (`SHRINK_LIMIT`, once it had `SHRINK_FLOOR`), is not applied
(`07` §7.2): the previous list
stays in force, the run is `refused`, and the administrator gets a letter. A
fifth, because the registers grow and lose a position or two a week, while a
parser that lost its page, a truncated download or one page of three from the
API loses most of a list at once. The same rule holds for the addresses of a
register that has them -- level S stands on them.

**A real shrink** is accepted by the administrator (`accept_refused`, the route
of step DS-1.7): the refused run is marked accepted, and from then on the
guard measures a list against the accepted one instead of the list in force,
until a list is applied. Without that way the register would turn stale
after 72 hours and close the policy (I-D11) for a change that was real. An
empty list is never accepted -- no register empties overnight -- and a run a
later success has superseded is not either. The mark lives in the run's
`diff_json`, so a restart keeps it and no schema changes.

**Applied.** A position in force becomes a row per form of its name in
`policy_names` and a row per address in `policy_denylist`; a row that is no
longer read turns `removed` with its moment, and comes back `active` if the
register lists it again. A run is `ok` when something changed and `unchanged`
when nothing did; both are successes for I-D11. The administrator's manual
rows (`manual`, `piracy`) are never touched: a synchronisation rewrites its own
register only.

**What is written down.** `policy_sync_runs.diff_json` keeps aggregates -- how
many names, titles and addresses came and went, how many positions there were
-- never a name (plan §2.3). The letter names organisations and addresses and
only counts people and the titles of materials: the administrator matches the
undesirable organisations to their domains by hand (`07` §7.2), and has no use
for a list of people or of extremist titles in a mailbox.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from app.discovery.policy.catalogue import CATALOGUE, Catalogue
from app.discovery.policy.freshness import SUCCESS_STATUSES
from app.discovery.policy.index import ENTITY_PERSON, ENTITY_TITLE, index_changed, name_key
from app.email_sender import OutgoingEmail
from app.time_utils import as_utc_naive, utc_now_naive

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.db import Database
    from app.discovery.registries import RegisterSnapshot

SYNC_INTERVAL = timedelta(hours=24)
RETRY_AFTER_FIRST_FAILURE = timedelta(hours=1)
RETRY_AFTER_LATER_FAILURES = timedelta(hours=6)
# A list that lost more than this share of its positions (or of its
# addresses) since the last synchronisation is refused -- see the docstring.
SHRINK_LIMIT = 0.2
# ... once it had this many: below it a share is one or two positions, and a
# register this small loses them for real (the registers are hundreds long;
# an empty list is refused whatever it had).
SHRINK_FLOOR = 10

STATUS_OK = "ok"
STATUS_UNCHANGED = "unchanged"
STATUS_REFUSED = "refused"
STATUS_FAILED = "failed"

REFUSED_EMPTY = "empty"
REFUSED_SHRUNK = "shrunk"
REFUSED_ADDRESSES_SHRUNK = "addresses_shrunk"

SYNC_ACTOR = "sync"

FORM_REGISTER = "register"
FORM_ALIAS = "alias"

# How many names and addresses a letter lists before it only counts.
LETTER_LIST_LIMIT = 30


def _moment(value: str | datetime | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return as_utc_naive(value)
    try:
        return as_utc_naive(datetime.fromisoformat(value))
    except ValueError:
        return None


def _iso(value: datetime) -> str:
    return as_utc_naive(value).isoformat()


@dataclass(frozen=True, slots=True)
class RegisterState:
    """What `policy_sync_runs` says of one register: its last success and the failures since."""

    register: str
    last_success_at: datetime | None
    last_attempt_at: datetime | None
    failures_in_a_row: int
    in_force: int | None

    def next_due(self) -> datetime | None:
        """When the next attempt is due; `None` -- now: never synchronised, never tried."""

        if self.failures_in_a_row and self.last_attempt_at is not None:
            delay = RETRY_AFTER_FIRST_FAILURE if self.failures_in_a_row == 1 else RETRY_AFTER_LATER_FAILURES
            return self.last_attempt_at + delay
        if self.last_success_at is None:
            return None
        return self.last_success_at + SYNC_INTERVAL

    def due(self, now: datetime) -> bool:
        moment = self.next_due()
        return moment is None or as_utc_naive(now) >= moment


def _state(db: Database, register: str) -> RegisterState:
    """One register's state; the caller holds `db.lock`."""

    success = db.conn.execute(
        "SELECT id, started_at, entries_in_force FROM policy_sync_runs "
        "WHERE register = ? AND status IN (?, ?) ORDER BY id DESC LIMIT 1",
        (register, *SUCCESS_STATUSES),
    ).fetchone()
    after = success["id"] if success is not None else 0
    failures = db.conn.execute(
        "SELECT COUNT(*) AS failures, MAX(started_at) AS last_attempt FROM policy_sync_runs "
        "WHERE register = ? AND id > ? AND status NOT IN (?, ?)",
        (register, after, *SUCCESS_STATUSES),
    ).fetchone()
    last_attempt = failures["last_attempt"] or (success["started_at"] if success is not None else None)
    return RegisterState(
        register=register,
        last_success_at=_moment(success["started_at"]) if success is not None else None,
        last_attempt_at=_moment(last_attempt),
        failures_in_a_row=int(failures["failures"] or 0),
        in_force=success["entries_in_force"] if success is not None else None,
    )


def register_states(db: Database, registers: Iterable[str]) -> dict[str, RegisterState]:
    """The state of each register, read in one pass under `db.lock`."""

    with db.lock:
        return {register: _state(db, register) for register in registers}


@dataclass(frozen=True, slots=True)
class SyncResult:
    """One synchronisation as written to `policy_sync_runs`, and what the letter about it says."""

    run_id: int
    register: str
    status: str
    started_at: str
    finished_at: str
    source_url: str | None = None
    error: str | None = None
    entries_read: int | None = None
    entries_in_force: int | None = None
    previous_in_force: int | None = None
    # Consecutive failed or refused runs before this one.
    failures_before: int = 0
    counts: Mapping[str, int] = field(default_factory=dict)
    names_added: tuple[str, ...] = ()
    names_removed: tuple[str, ...] = ()
    addresses_added: tuple[str, ...] = ()
    addresses_removed: tuple[str, ...] = ()

    @property
    def succeeded(self) -> bool:
        return self.status in SUCCESS_STATUSES

    @property
    def notify(self) -> bool:
        """A letter goes out for a list that changed and for the first refusal of a series."""

        return self.status == STATUS_OK or (self.status == STATUS_REFUSED and self.failures_before == 0)

    def next_attempt_in(self) -> timedelta:
        if self.succeeded:
            return SYNC_INTERVAL
        return RETRY_AFTER_FIRST_FAILURE if self.failures_before == 0 else RETRY_AFTER_LATER_FAILURES

    def state(self) -> RegisterState:
        """The register's state once this run is written -- what the job keeps in memory."""

        started = _moment(self.started_at)
        if self.succeeded:
            return RegisterState(self.register, started, started, 0, self.entries_in_force)
        return RegisterState(self.register, None, started, self.failures_before + 1, None)


def state_after(previous: RegisterState | None, result: SyncResult) -> RegisterState:
    """`previous` moved on by `result`: a success resets the series, a failure extends it."""

    current = result.state()
    if result.succeeded or previous is None:
        return current
    return RegisterState(
        register=previous.register,
        last_success_at=previous.last_success_at,
        last_attempt_at=current.last_attempt_at,
        failures_in_a_row=previous.failures_in_a_row + 1,
        in_force=previous.in_force,
    )


def _insert_run(
    db: Database,
    *,
    register: str,
    started_at: str,
    finished_at: str,
    status: str,
    source_url: str | None,
    error: str | None = None,
    source_updated_at: str | None = None,
    content_sha256: str | None = None,
    entries_read: int | None = None,
    entries_in_force: int | None = None,
    added: int | None = None,
    removed: int | None = None,
    diff: Mapping[str, object] | None = None,
) -> int:
    cursor = db.conn.execute(
        """
        INSERT INTO policy_sync_runs(
          register, started_at, finished_at, status, source_url, source_updated_at, content_sha256,
          entries_read, entries_in_force, added, removed, diff_json, error
        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            register,
            started_at,
            finished_at,
            status,
            source_url,
            source_updated_at,
            content_sha256,
            entries_read,
            entries_in_force,
            added,
            removed,
            json.dumps(dict(diff or {}), ensure_ascii=False, sort_keys=True),
            error,
        ),
    )
    return int(cursor.lastrowid)


def record_failure(
    db: Database,
    register: str,
    *,
    started_at: datetime,
    finished_at: datetime,
    code: str,
    source_url: str | None,
) -> SyncResult:
    """A register that could not be read: a `failed` run with its code, and nothing else changed."""

    with db.lock:
        before = _state(db, register).failures_in_a_row
        try:
            run_id = _insert_run(
                db,
                register=register,
                started_at=_iso(started_at),
                finished_at=_iso(finished_at),
                status=STATUS_FAILED,
                source_url=source_url,
                error=code,
            )
            db.conn.commit()
        except Exception:
            db.conn.rollback()
            raise
    return SyncResult(
        run_id=run_id,
        register=register,
        status=STATUS_FAILED,
        started_at=_iso(started_at),
        finished_at=_iso(finished_at),
        source_url=source_url,
        error=code,
        failures_before=before,
    )


@dataclass(frozen=True, slots=True)
class _NameRow:
    name: str
    entity_kind: str
    form: str
    mark_kind: str | None
    included_on: str | None
    excluded_on: str | None


def _wanted(snapshot: RegisterSnapshot, catalogue: Catalogue) -> tuple[dict[tuple[str, str], _NameRow], dict[tuple[str, str], tuple[str, str | None]]]:
    """The rows a snapshot puts in force: names by `(entry_ref, normalized)`, addresses by `(address, kind)`.

    What a register feeds decides what is kept of it (`content/sources.py`): a
    register of titles keeps its names as titles; one of domains alone keeps
    no name at all.
    """

    feeds = set(catalogue.register(snapshot.register).feeds)
    names: dict[tuple[str, str], _NameRow] = {}
    addresses: dict[tuple[str, str], tuple[str, str | None]] = {}
    for entry in snapshot.in_force:
        if "names" in feeds or "titles" in feeds:
            kind = ENTITY_TITLE if "names" not in feeds else entry.entity_kind
            if kind == ENTITY_TITLE and "titles" not in feeds:
                kind = ""
            for position, name in enumerate(entry.names if kind else ()):
                key = name_key(name)
                if not key:
                    continue
                names.setdefault(
                    (entry.entry_ref, key),
                    _NameRow(
                        name=name,
                        entity_kind=kind,
                        form=FORM_REGISTER if position == 0 else FORM_ALIAS,
                        mark_kind=None if kind == ENTITY_TITLE else entry.mark_kind,
                        included_on=entry.included_on,
                        excluded_on=entry.excluded_on,
                    ),
                )
        if "domains" in feeds:
            label = entry.names[0] if entry.names else None
            for address in entry.addresses:
                addresses.setdefault((address.address, address.kind), (entry.entry_ref, label))
    return names, addresses


def _shrunk(before: int, after: int) -> bool:
    return before >= SHRINK_FLOOR and after < before * (1 - SHRINK_LIMIT)


def _diff(text: str | None) -> dict[str, object]:
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


@dataclass(frozen=True, slots=True)
class AcceptedShrink:
    """A refused list the administrator accepted: what the guard measures the next list against."""

    run_id: int
    entries: int
    addresses: int


def _accepted_shrink(db: Database, register: str) -> AcceptedShrink | None:
    """The newest refused run of `register` accepted since its last success; the caller holds `db.lock`."""

    success = db.conn.execute(
        "SELECT MAX(id) AS id FROM policy_sync_runs WHERE register = ? AND status IN (?, ?)",
        (register, *SUCCESS_STATUSES),
    ).fetchone()
    rows = db.conn.execute(
        "SELECT id, entries_in_force, diff_json FROM policy_sync_runs WHERE register = ? AND status = ? AND id > ?"
        " ORDER BY id DESC",
        (register, STATUS_REFUSED, int(success["id"] or 0)),
    ).fetchall()
    for row in rows:
        diff = _diff(row["diff_json"])
        if diff.get("accepted"):
            return AcceptedShrink(int(row["id"]), int(row["entries_in_force"] or 0), int(diff.get("addresses_read") or 0))
    return None


@dataclass(frozen=True, slots=True)
class AcceptedRun:
    """A refused synchronisation the administrator accepted, as the route reports it."""

    run_id: int
    register: str
    reason: str | None
    entries_in_force: int | None
    previous_in_force: int | None
    accepted_at: str
    already: bool


def accept_refused(db: Database, run_id: int, *, at: datetime | None = None) -> AcceptedRun:
    """Accept the shrink a refused run read: the next list of its register is measured against it.

    Refused with a `ValueError` the transport codes (`app/api/errors.py`): an
    unknown run, a run that was not refused, an empty list -- never accepted --
    and a run a later success superseded. Accepting twice is no error: the
    first moment stays.
    """

    moment = _iso(at or utc_now_naive())
    with db.lock:
        try:
            row = db.conn.execute("SELECT * FROM policy_sync_runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                raise ValueError("sync run not found")
            if row["status"] != STATUS_REFUSED:
                raise ValueError("sync run is not refused")
            if row["error"] == REFUSED_EMPTY:
                raise ValueError("an empty list is never accepted")
            later = db.conn.execute(
                "SELECT 1 FROM policy_sync_runs WHERE register = ? AND id > ? AND status IN (?, ?) LIMIT 1",
                (row["register"], run_id, *SUCCESS_STATUSES),
            ).fetchone()
            if later is not None:
                raise ValueError("sync run is superseded by a later synchronisation")
            diff = _diff(row["diff_json"])
            accepted = diff.get("accepted")
            already = isinstance(accepted, dict)
            if not already:
                # The moment only: who accepted is the security journal's
                # (`policy_sync_accepted`), and `diff_json` keeps counts.
                accepted = {"at": moment}
                diff["accepted"] = accepted
                db.conn.execute(
                    "UPDATE policy_sync_runs SET diff_json = ? WHERE id = ?",
                    (json.dumps(diff, ensure_ascii=False, sort_keys=True), run_id),
                )
                db.conn.commit()
        except Exception:
            db.conn.rollback()
            raise
    return AcceptedRun(
        run_id=run_id,
        register=str(row["register"]),
        reason=row["error"],
        entries_in_force=row["entries_in_force"],
        previous_in_force=diff.get("previous_in_force"),  # type: ignore[arg-type]
        accepted_at=str(accepted["at"]),  # type: ignore[index]
        already=already,
    )


def sync_runs(db: Database, *, register: str | None = None, before_id: int | None = None, limit: int = 50) -> list[dict[str, object]]:
    """The synchronisations for the administrator, newest first: every column, `diff_json` read."""

    query = "SELECT * FROM policy_sync_runs WHERE 1 = 1"
    params: list[object] = []
    if register is not None:
        query += " AND register = ?"
        params.append(register)
    if before_id is not None:
        query += " AND id < ?"
        params.append(before_id)
    query += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with db.lock:
        rows = db.conn.execute(query, tuple(params)).fetchall()
    found = []
    for row in rows:
        entry = dict(row)
        entry["diff"] = _diff(entry.pop("diff_json"))
        found.append(entry)
    return found


def apply_snapshot(
    db: Database,
    snapshot: RegisterSnapshot,
    *,
    started_at: datetime,
    finished_at: datetime,
    catalogue: Catalogue = CATALOGUE,
) -> SyncResult:
    """Apply a register as read, or refuse it, in one transaction under `db.lock`."""

    names, addresses = _wanted(snapshot, catalogue)
    feeds = set(catalogue.register(snapshot.register).feeds)
    in_force = len(snapshot.in_force)
    started = _iso(started_at)
    finished = _iso(finished_at)
    notes = dict(snapshot.notes)
    register = snapshot.register
    with db.lock:
        try:
            state = _state(db, register)
            previous = state.in_force
            accepted = _accepted_shrink(db, register)
            active_names = db.conn.execute(
                "SELECT id, entry_ref, normalized, name, entity_kind, form FROM policy_names WHERE register = ? AND status = 'active'",
                (register,),
            ).fetchall()
            active_addresses = db.conn.execute(
                "SELECT id, address, kind FROM policy_denylist WHERE register = ? AND status = 'active'",
                (register,),
            ).fetchall()
            refusal = None
            # A shrink the administrator accepted is the new measure, until a
            # list is applied (`accept_refused`).
            baseline = accepted.entries if accepted is not None else (previous or 0)
            address_baseline = accepted.addresses if accepted is not None else len(active_addresses)
            if in_force == 0:
                refusal = REFUSED_EMPTY
            elif _shrunk(baseline, in_force):
                refusal = REFUSED_SHRUNK
            elif "domains" in feeds and _shrunk(address_baseline, len(addresses)):
                refusal = REFUSED_ADDRESSES_SHRUNK
            if refusal is not None:
                diff = {
                    "refused": refusal,
                    "entries_in_force": in_force,
                    "previous_in_force": previous,
                    "addresses_read": len(addresses),
                    "addresses_in_force": len(active_addresses),
                    "notes": notes,
                }
                run_id = _insert_run(
                    db,
                    register=register,
                    started_at=started,
                    finished_at=finished,
                    status=STATUS_REFUSED,
                    source_url=snapshot.source_url,
                    error=refusal,
                    source_updated_at=snapshot.source_updated_at,
                    content_sha256=snapshot.content_sha256,
                    entries_read=snapshot.entries_read,
                    entries_in_force=in_force,
                    diff=diff,
                )
                db.conn.commit()
                return SyncResult(
                    run_id=run_id,
                    register=register,
                    status=STATUS_REFUSED,
                    started_at=started,
                    finished_at=finished,
                    source_url=snapshot.source_url,
                    error=refusal,
                    entries_read=snapshot.entries_read,
                    entries_in_force=in_force,
                    previous_in_force=previous,
                    failures_before=state.failures_in_a_row,
                    counts={"addresses_read": len(addresses), "addresses_in_force": len(active_addresses)},
                )
            result = _write(
                db,
                snapshot,
                names=names,
                addresses=addresses,
                active_names=active_names,
                active_addresses=active_addresses,
                started=started,
                finished=finished,
                previous=previous,
                failures_before=state.failures_in_a_row,
                notes=notes,
                accepted_run=accepted.run_id if accepted is not None else None,
            )
            db.conn.commit()
            # A kept index -- the search client's gates -- reads the new rows at once (G-S2 A-3).
            index_changed()
            return result
        except Exception:
            db.conn.rollback()
            raise


def _write(
    db: Database,
    snapshot: RegisterSnapshot,
    *,
    names: Mapping[tuple[str, str], _NameRow],
    addresses: Mapping[tuple[str, str], tuple[str, str | None]],
    active_names: Sequence,
    active_addresses: Sequence,
    started: str,
    finished: str,
    previous: int | None,
    failures_before: int,
    notes: Mapping[str, int],
    accepted_run: int | None = None,
) -> SyncResult:
    register = snapshot.register
    db.conn.executemany(
        """
        INSERT INTO policy_names(
          register, entry_ref, entity_kind, name, normalized, form, mark_kind, included_on, excluded_on,
          status, added_at, added_by
        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
        ON CONFLICT(register, entry_ref, normalized) DO UPDATE SET
          entity_kind = excluded.entity_kind,
          name = excluded.name,
          form = excluded.form,
          mark_kind = excluded.mark_kind,
          included_on = excluded.included_on,
          excluded_on = excluded.excluded_on,
          added_at = CASE WHEN policy_names.status = 'active' THEN policy_names.added_at ELSE excluded.added_at END,
          added_by = CASE WHEN policy_names.status = 'active' THEN policy_names.added_by ELSE excluded.added_by END,
          status = 'active',
          removed_at = NULL
        """,
        [
            (register, entry_ref, row.entity_kind, row.name, key, row.form, row.mark_kind, row.included_on, row.excluded_on, finished, SYNC_ACTOR)
            for (entry_ref, key), row in names.items()
        ],
    )
    gone_names = [row for row in active_names if (row["entry_ref"], row["normalized"]) not in names]
    db.conn.executemany(
        "UPDATE policy_names SET status = 'removed', removed_at = ? WHERE id = ?",
        [(finished, row["id"]) for row in gone_names],
    )
    db.conn.executemany(
        """
        INSERT INTO policy_denylist(
          address, kind, register, entry_ref, entry_name, source_url, status, added_at, added_by
        ) VALUES(?, ?, ?, ?, ?, ?, 'active', ?, ?)
        ON CONFLICT(address, kind, register) DO UPDATE SET
          entry_ref = excluded.entry_ref,
          entry_name = excluded.entry_name,
          source_url = excluded.source_url,
          added_at = CASE WHEN policy_denylist.status = 'active' THEN policy_denylist.added_at ELSE excluded.added_at END,
          added_by = CASE WHEN policy_denylist.status = 'active' THEN policy_denylist.added_by ELSE excluded.added_by END,
          status = 'active',
          removed_at = NULL,
          removed_by = NULL
        """,
        [
            (address, kind, register, entry_ref, label, snapshot.source_url, finished, SYNC_ACTOR)
            for (address, kind), (entry_ref, label) in addresses.items()
        ],
    )
    gone_addresses = [row for row in active_addresses if (row["address"], row["kind"]) not in addresses]
    db.conn.executemany(
        "UPDATE policy_denylist SET status = 'removed', removed_at = ?, removed_by = ? WHERE id = ?",
        [(finished, SYNC_ACTOR, row["id"]) for row in gone_addresses],
    )

    # The diff by name, not by position: a register that renumbers its list
    # changes rows, not names, and the letter says what the reader would see.
    # A name as the register writes it, once -- its quoted forms go with it.
    before = {(row["normalized"], row["entity_kind"]): row["name"] for row in active_names if row["form"] == FORM_REGISTER}
    after = {(key, row.entity_kind): row.name for (_ref, key), row in names.items() if row.form == FORM_REGISTER}
    came = {key: name for key, name in after.items() if key not in before}
    went = {key: name for key, name in before.items() if key not in after}
    addresses_before = {(row["address"], row["kind"]) for row in active_addresses}
    addresses_after = set(addresses)
    addresses_came = sorted(addresses_after - addresses_before)
    addresses_went = sorted(addresses_before - addresses_after)

    def counted(items: Mapping[tuple[str, str], str], titles: bool) -> int:
        return sum(1 for (_key, kind) in items if (kind == ENTITY_TITLE) is titles)

    counts = {
        "names_added": counted(came, False),
        "names_removed": counted(went, False),
        "titles_added": counted(came, True),
        "titles_removed": counted(went, True),
        "persons_added": sum(1 for (_key, kind) in came if kind == ENTITY_PERSON),
        "persons_removed": sum(1 for (_key, kind) in went if kind == ENTITY_PERSON),
        "addresses_added": len(addresses_came),
        "addresses_removed": len(addresses_went),
    }
    added = counts["names_added"] + counts["titles_added"] + counts["addresses_added"]
    removed = counts["names_removed"] + counts["titles_removed"] + counts["addresses_removed"]
    status = STATUS_OK if added or removed else STATUS_UNCHANGED
    in_force = len(snapshot.in_force)
    diff = {**counts, "entries_in_force": in_force, "previous_in_force": previous, "notes": dict(notes)}
    if accepted_run is not None:
        # The list was measured against a shrink the administrator accepted.
        diff["accepted_run"] = accepted_run
    run_id = _insert_run(
        db,
        register=register,
        started_at=started,
        finished_at=finished,
        status=status,
        source_url=snapshot.source_url,
        source_updated_at=snapshot.source_updated_at,
        content_sha256=snapshot.content_sha256,
        entries_read=snapshot.entries_read,
        entries_in_force=in_force,
        added=added,
        removed=removed,
        diff=diff,
    )

    def listed(items: Mapping[tuple[str, str], str]) -> tuple[str, ...]:
        # Organisations and resources by name; people and titles are counted only.
        return tuple(sorted(name for (_key, kind), name in items.items() if kind not in (ENTITY_PERSON, ENTITY_TITLE)))

    return SyncResult(
        run_id=run_id,
        register=register,
        status=status,
        started_at=started,
        finished_at=finished,
        source_url=snapshot.source_url,
        entries_read=snapshot.entries_read,
        entries_in_force=in_force,
        previous_in_force=previous,
        failures_before=failures_before,
        counts=counts,
        names_added=listed(came),
        names_removed=listed(went),
        addresses_added=tuple(address for address, _kind in addresses_came),
        addresses_removed=tuple(address for address, _kind in addresses_went),
    )


def mark_notified(db: Database, run_id: int, at: datetime) -> None:
    with db.lock:
        db.conn.execute("UPDATE policy_sync_runs SET notified_at = ? WHERE id = ?", (_iso(at), run_id))
        db.conn.commit()


# --- the administrator's letter ----------------------------------------------------------------

LETTER_SUBJECT_CHANGED = "AI News Desk: реестр политики тем обновлён"
LETTER_SUBJECT_REFUSED = "AI News Desk: список реестра не применён"

_REFUSALS_RU = {
    REFUSED_EMPTY: "источник вернул пустой список",
    REFUSED_SHRUNK: "в списке источника больше чем на пятую часть меньше позиций, чем в действующем",
    REFUSED_ADDRESSES_SHRUNK: "в списке источника больше чем на пятую часть меньше адресов, чем в действующем",
}


def _hours(delta: timedelta) -> str:
    return f"{int(delta.total_seconds() // 3600)} ч"


def _section(title: str, items: Sequence[str]) -> list[str]:
    if not items:
        return []
    lines = ["", f"{title}:"]
    lines += [f"- {item}" for item in items[:LETTER_LIST_LIMIT]]
    if len(items) > LETTER_LIST_LIMIT:
        lines.append(f"- и ещё {len(items) - LETTER_LIST_LIMIT}")
    return lines


def letter(result: SyncResult, *, to: str, catalogue: Catalogue = CATALOGUE) -> OutgoingEmail:
    """The administrator's letter about one synchronisation: plain text, the counts first."""

    register = catalogue.register(result.register)
    lines = [
        f"Реестр: {register.title_ru} ({result.register}).",
        f"Синхронизация: {result.finished_at} UTC.",
        f"Источник: {result.source_url or '—'}.",
        "",
    ]
    if result.status == STATUS_REFUSED:
        lines += [
            "Итог: список НЕ применён — " + _REFUSALS_RU.get(result.error or "", result.error or "") + ".",
            f"Позиций в силе в источнике: {result.entries_in_force}; в действующем списке: {result.previous_in_force or '—'}.",
            "Действует прежний список. Следующая попытка — через "
            f"{_hours(result.next_attempt_in())}; пока список не применён, письмо не повторяется.",
        ]
        if result.error == REFUSED_EMPTY:
            lines.append(
                "Пустой список не принимается: проверьте источник. Без успешной синхронизации за 72 ч поиск "
                "по темам закрывается (I-D11)."
            )
        else:
            lines.append(
                "Если сокращение настоящее, примите его: кабинет администратора, вкладка «Тематики», раздел "
                f"«Реестры политики», синхронизация № {result.run_id} — «Принять сокращение». Следующая попытка "
                "применит список. Без успешной синхронизации за 72 ч поиск по темам закрывается (I-D11)."
            )
        return OutgoingEmail(to=to, subject=LETTER_SUBJECT_REFUSED, body="\n".join(lines))
    counts = result.counts
    lines += [
        f"Итог: список применён. Позиций в силе: {result.entries_in_force} (было {result.previous_in_force or '—'}).",
        f"Организации и ресурсы: +{counts.get('names_added', 0) - counts.get('persons_added', 0)}"
        f" / −{counts.get('names_removed', 0) - counts.get('persons_removed', 0)}.",
        f"Физические лица: +{counts.get('persons_added', 0)} / −{counts.get('persons_removed', 0)} "
        "(имена в письме не приводятся).",
        f"Названия материалов: +{counts.get('titles_added', 0)} / −{counts.get('titles_removed', 0)} "
        "(названия в письме не приводятся).",
        f"Адреса: +{counts.get('addresses_added', 0)} / −{counts.get('addresses_removed', 0)}.",
    ]
    if result.register == "undesirable" and result.names_added:
        lines += ["", "У нежелательных организаций реестр не даёт доменов: сопоставьте новые позиции с их сайтами вручную."]
    lines += _section("Добавлены организации и ресурсы", result.names_added)
    lines += _section("Исключены организации и ресурсы", result.names_removed)
    lines += _section("Добавлены адреса", result.addresses_added)
    lines += _section("Исключены адреса", result.addresses_removed)
    return OutgoingEmail(to=to, subject=LETTER_SUBJECT_CHANGED, body="\n".join(lines))
