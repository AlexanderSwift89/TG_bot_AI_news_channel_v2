"""A read-only daily check of the production service, one line per finding.

The owner asked for operational checks during the first weeks after a release,
and the checks that matter were scattered over the guide as separate commands
(`docs/deployment/deployment-guide.ru.md`, «Проверки в эксплуатации»). This
runs them together on the VM, from /opt/signal-desk:

    sudo python3 deploy/ops_check.py --logs

Every line starts with OK, ATTENTION or INFO. Exit code 0 -- nothing needs
attention; 1 -- at least one ATTENTION; 2 -- the command itself was wrong
(no database, an empty file, a timezone that does not exist).

It never writes: the database is opened with `mode=ro`, `.deploy.env` is read
as text and never sourced (a line in it is data, not a command), and the only
process it starts is `docker compose logs`, when `--logs` asks for it.

Standard library only, and nothing from `app`: like `db_counters.py`, it is
uploaded to the VM with the other operations scripts and run by the host's
`python3`. The rules it repeats from the application (the weekday calendar of
`app/calendar_logic.py`, the states of `app/surface_service.py`, the event
names of `app/security_audit.py`) are repeated on purpose and pinned by
`tests/test_ops_check.py`.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

try:  # the host's python3 has zoneinfo from 3.9 on; the IANA data is the OS's
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover - python older than 3.9
    ZoneInfo = None  # type: ignore[assignment,misc]
    ZoneInfoNotFoundError = KeyError  # type: ignore[assignment,misc]

OK, ATTENTION, INFO = "OK", "ATTENTION", "INFO"

HTTP_TIMEOUT_SECONDS = 10
LOGS_TIMEOUT_SECONDS = 120
# A dispatch holds a claim for seconds; `SURFACE_CLAIM_LEASE_SECONDS` hands an
# abandoned one back as failed. A claim this old means the dispatcher itself
# stopped before it could do that.
STALE_CLAIM_MINUTES = 30
# The nightly timer runs at 21:30 UTC (decision R-D45 of Discovery stage 2:
# out of the window of the search runs); two hours of slack over a day.
NIGHTLY_MAX_AGE_HOURS = 26
# Failed sign-ins and refused registrations in the window above which someone
# is probably guessing, not mistyping. The throttle stops each source; this is
# about the whole picture.
NOISY_EVENTS_THRESHOLD = 50
SECURITY_TOP = 20
# The data disk holds the database and every copy of it: a month of nightly
# copies plus one per deploy (`deploy/backup-backend.sh`), so each MiB the
# database grows costs tens on the disk, and every backup run writes a whole
# new copy before it deletes old ones. 2 GiB is about what the 10 GB disk of
# the guide has left at 80 % used; the share keeps that margin on a disk grown
# later. When the disk fills: deployment-guide.ru.md §11.3.
DISK_MIN_FREE_SHARE = 0.20
DISK_MIN_FREE_BYTES = 2 * 2**30
# Discovery v2, the daily check (step DS-3.9). A deferred operation still open
# after an hour, a breaker open for half an hour, a run whose search cost is
# over 10 RUB, a day's generation over 25 RUB, a text kept past seven days.
OPERATION_MAX_AGE = timedelta(hours=1)
BREAKER_MAX_OPEN_SECONDS = 30 * 60
SEARCH_MAX_RUB_MICROS = 10_000_000
ISSUE_MAX_RUB_MICROS = 25_000_000
TEXT_MAX_AGE = timedelta(days=7)
OPEN_OPERATION_STATES = ("submitting", "submitted", "ready", "late")
SEARCH_FILE_NAME = "discovery.sqlite3"
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
# The registers of the topic policy (invariant I-D11 of
# docs/discovery/stage2/plan.md): the mandatory ones, how long a successful
# synchronisation keeps one fresh, and the statuses that are a success. The
# application's own: `CATALOGUE.mandatory_registers`,
# `app/discovery/policy/freshness.py` -- repeated here and pinned by the tests.
MANDATORY_REGISTERS = ("extremist_orgs", "extremist_materials", "undesirable", "foreign_agents", "cbr_warning")
REGISTER_FRESH_HOURS = 72
REGISTER_SUCCESS = ("ok", "unchanged")

_BACKUP = re.compile(r"service-(\d{8}T\d{6}Z)-(.+)\.sqlite3")
_HOST = re.compile(r"[A-Za-z0-9.-]+(:\d{1,5})?")
_LOG_PATTERNS = (("Traceback", "Traceback"), ("ERROR", "ERROR"), ("HTTP 500", " 500 "))


class Finding(NamedTuple):
    level: str
    section: str
    text: str

    def line(self) -> str:
        return f"{self.level:<9} {self.section}: {self.text}"


class UsageError(Exception):
    """A mistake in the command rather than in the service: a message, exit 2."""


# -- helpers -------------------------------------------------------------------


def env_value(text: str, key: str) -> str | None:
    """The value of `key` in dotenv text, the last one winning, as docker compose reads it.

    Lines are split on the first `=` and nothing else is done to them: no
    `$(...)`, no `${VAR}`, no quotes other than one matching pair around the
    whole value. The file is data; sourcing it would run whatever is in it.
    """

    found = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        name, separator, value = line.partition("=")
        if not separator or name.strip() != key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        found = value
    return found


def _fetch_json(url: str, timeout: float) -> tuple[int, object]:
    """Status and parsed body of a GET. Proxies from the environment are ignored:
    the check is of the service, not of whatever proxy the shell happens to have."""

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url, headers={"User-Agent": "ai-news-desk-ops-check"})
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, None


def _naive_utc(moment: datetime) -> str:
    """The schema's timestamps: naive UTC ISO strings (`app/time_utils.py`)."""

    return moment.astimezone(timezone.utc).replace(tzinfo=None).isoformat()


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()
    return row is not None


def _hours(delta: timedelta) -> str:
    return f"{delta.total_seconds() / 3600:.1f} h"


def _size(size: int) -> str:
    """Bytes in the binary units `df -h` and `du -h` print."""

    if size >= 2**30:
        return f"{size / 2**30:.1f} GiB"
    return f"{size / 2**20:.1f} MiB"


def previous_weekday(today: date) -> date:
    """The last Monday-to-Friday day before `today`: the calendar skips Saturday
    and Sunday (`app/calendar_logic.day_decision`), so on Monday it is Friday."""

    day = today - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


# -- sections ------------------------------------------------------------------


def check_readyz(api_url: str | None, api_problem: str | None) -> list[Finding]:
    if api_url is None:
        return [Finding(ATTENTION, "readyz", f"{api_problem}; readyz was not checked (pass --api-url)")]
    url = api_url.rstrip("/") + "/readyz"
    try:
        status, body = _fetch_json(url, HTTP_TIMEOUT_SECONDS)
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return [Finding(ATTENTION, "readyz", f"{url} is unreachable: {reason}")]
    except ValueError as exc:
        return [Finding(ATTENTION, "readyz", f"{url} answered something that is not JSON: {exc}")]
    if status != 200 or not isinstance(body, dict):
        return [Finding(ATTENTION, "readyz", f"{url} answered HTTP {status}, not the readiness JSON")]
    findings = []
    if body.get("status") != "ok":
        findings.append(Finding(ATTENTION, "readyz", f"status is {body.get('status')!r}, not 'ok'"))
    jobs = body.get("jobs") if isinstance(body.get("jobs"), dict) else {}
    if not jobs:
        findings.append(Finding(ATTENTION, "readyz", "no background jobs reported: the scheduler is not running"))
    for name, marks in sorted(jobs.items()):
        error = marks.get("last_error") if isinstance(marks, dict) else "no marks"
        if error:
            finished = marks.get("last_finished_at") if isinstance(marks, dict) else None
            findings.append(Finding(ATTENTION, "readyz", f"job {name} failed its last turn (finished {finished}): {error}"))
    if not findings:
        findings.append(Finding(OK, "readyz", f"status ok, no job errors ({', '.join(sorted(jobs))})"))
    findings += _discovery_from_readyz(body.get("discovery"))
    return findings


def _discovery_from_readyz(discovery: object) -> list[Finding]:
    """Breaker and abandoned-thread marks `/readyz` already holds in memory. Absent -- nothing to say."""

    if not isinstance(discovery, dict):
        return []
    findings = []
    search = discovery.get("search") if isinstance(discovery.get("search"), dict) else {}
    open_for = search.get("open_s") if isinstance(search.get("open_s"), dict) else {}
    for name, seconds in sorted(open_for.items()):
        if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and seconds > BREAKER_MAX_OPEN_SECONDS:
            findings.append(Finding(
                ATTENTION, "discovery", f"breaker {name} open for {int(seconds)} s, longer than 30 min"
            ))
    extraction = discovery.get("extraction") if isinstance(discovery.get("extraction"), dict) else {}
    running = extraction.get("abandoned_running")
    if isinstance(running, int) and not isinstance(running, bool) and running > 0:
        total = extraction.get("abandoned_total")
        findings.append(Finding(
            ATTENTION, "discovery",
            f"{running} abandoned extraction thread(s) still running ({total} since the process started)",
        ))
    return findings


def check_discovery(conn: sqlite3.Connection, now: datetime, database: Path) -> list[Finding]:
    """The rows of v2 a person should look at: open operations, the payer, the price, old texts.

    Codes and counts. The search file, when it sits beside the database, is
    opened read-only for the age of its texts and named in `disk` by `check_disk`.
    """

    if not _table_exists(conn, "discovery_operations"):
        return [Finding(INFO, "discovery", "no discovery tables")]
    findings: list[Finding] = []
    cutoff = _naive_utc(now - OPERATION_MAX_AGE)
    states = ", ".join("?" for _ in OPEN_OPERATION_STATES)
    waiting = conn.execute(
        f"SELECT COUNT(*) FROM discovery_operations WHERE state IN ({states}) AND created_at < ?",
        (*OPEN_OPERATION_STATES, cutoff),
    ).fetchone()[0]
    if waiting:
        findings.append(Finding(ATTENTION, "discovery", f"{waiting} search operation(s) open for more than an hour"))
    else:
        findings.append(Finding(OK, "discovery", "no search operation open for more than an hour"))
    if _table_exists(conn, "generation_usage") and _table_exists(conn, "discovery_runs"):
        mismatched = conn.execute(
            "SELECT COUNT(*) FROM generation_usage AS usage "
            "JOIN discovery_runs AS run ON run.run_id = usage.owner_id "
            "WHERE usage.owner_kind = 'discovery_run' AND usage.account_id != run.payer_account_id"
        ).fetchone()[0]
        if mismatched:
            findings.append(Finding(
                ATTENTION, "discovery", f"{mismatched} ledger row(s) billed to someone other than the run's payer"
            ))
        else:
            findings.append(Finding(OK, "discovery", "every discovery_run ledger row names the run's payer"))
        dear = conn.execute(
            "SELECT COUNT(*) FROM discovery_runs WHERE cost_rub_micros > ?", (SEARCH_MAX_RUB_MICROS,)
        ).fetchone()[0]
        if dear:
            findings.append(Finding(ATTENTION, "discovery", f"{dear} run(s) whose search cost is over 10 RUB"))
        spend = conn.execute(
            "SELECT COUNT(*) FROM ("
            "  SELECT account_id, local_day FROM generation_usage "
            "  WHERE currency = 'RUB' GROUP BY account_id, local_day "
            "  HAVING SUM(cost_micros) > ?"
            ")",
            (ISSUE_MAX_RUB_MICROS,),
        ).fetchone()[0]
        if spend:
            findings.append(Finding(ATTENTION, "discovery", f"{spend} account-day(s) whose generation cost is over 25 RUB"))
    findings += _old_texts(database, now)
    return findings


def _old_texts(database: Path, now: datetime) -> list[Finding]:
    path = database.with_name(SEARCH_FILE_NAME)
    if not path.is_file():
        return [Finding(INFO, "discovery", "no search file beside the database")]
    try:
        search = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        return [Finding(ATTENTION, "discovery", f"search file cannot be opened: {exc}")]
    try:
        if not _table_exists(search, "texts"):
            return [Finding(INFO, "discovery", "search file has no texts table")]
        cutoff = _naive_utc(now - TEXT_MAX_AGE)
        old = search.execute("SELECT COUNT(*) FROM texts WHERE fetched_at < ?", (cutoff,)).fetchone()[0]
    finally:
        search.close()
    if old:
        return [Finding(ATTENTION, "discovery", f"{old} text(s) in the search file older than 7 days")]
    return [Finding(OK, "discovery", "no text in the search file older than 7 days")]


def check_publication(conn: sqlite3.Connection, today: date) -> list[Finding]:
    if not _table_exists(conn, "published_posts"):
        return [Finding(ATTENTION, "publication", "no published_posts table")]
    row = conn.execute(
        "SELECT post_date, created_at FROM published_posts ORDER BY post_date DESC, created_at DESC LIMIT 1"
    ).fetchone()
    expected = previous_weekday(today)
    if row is None:
        return [Finding(ATTENTION, "publication", "nothing has been published yet")]
    post_date, created_at = row
    text = f"latest post_date {post_date}, published {created_at} UTC"
    if str(post_date) < expected.isoformat():
        return [Finding(
            ATTENTION, "publication",
            f"{text}: older than the previous weekday {expected} ({WEEKDAYS[expected.weekday()]}); "
            "posts go out Monday to Friday",
        )]
    return [Finding(INFO, "publication", f"{text}; the previous weekday {expected} is covered")]


def check_channels(conn: sqlite3.Connection, now: datetime) -> list[Finding]:
    if not _table_exists(conn, "surface_publications"):
        return [Finding(INFO, "channels", "no surface_publications table")]
    counts = conn.execute(
        "SELECT state, COUNT(*) FROM surface_publications GROUP BY state ORDER BY state"
    ).fetchall()
    findings = [Finding(
        INFO, "channels",
        "publications by state: " + (", ".join(f"{state} {count}" for state, count in counts) or "none yet"),
    )]
    failed = conn.execute(
        "SELECT COUNT(*) FROM surface_publications WHERE state = 'failed'"
    ).fetchone()[0]
    if failed:
        newest = conn.execute(
            "SELECT surface_id, entity_kind, entity_key, updated_at, last_error FROM surface_publications "
            "WHERE state = 'failed' ORDER BY updated_at DESC LIMIT 1"
        ).fetchone()
        surface_id, kind, key, updated_at, error = newest
        findings.append(Finding(
            ATTENTION, "channels",
            f"{failed} failed publication(s); newest {surface_id} {kind} {key} at {updated_at}: {error}",
        ))
    cutoff = _naive_utc(now - timedelta(minutes=STALE_CLAIM_MINUTES))
    stale = conn.execute(
        "SELECT COUNT(*), MIN(claimed_at) FROM surface_publications "
        "WHERE state = 'claimed' AND claimed_at IS NOT NULL AND claimed_at <= ?",
        (cutoff,),
    ).fetchone()
    if stale[0]:
        findings.append(Finding(
            ATTENTION, "channels",
            f"{stale[0]} claimed publication(s) older than {STALE_CLAIM_MINUTES} min (oldest claimed_at {stale[1]}): "
            "the dispatch never came home",
        ))
    return findings


def check_security(conn: sqlite3.Connection, now: datetime, since_hours: int) -> list[Finding]:
    if not _table_exists(conn, "security_events"):
        return [Finding(INFO, "security", "no security_events table")]
    since = _naive_utc(now - timedelta(hours=since_hours))
    rows = conn.execute(
        "SELECT event_type, outcome, COUNT(*) FROM security_events WHERE created_at >= ? "
        "GROUP BY event_type, outcome ORDER BY COUNT(*) DESC, event_type, outcome",
        (since,),
    ).fetchall()
    total = sum(count for _, _, count in rows)
    by_type: dict[str, int] = {}
    for event_type, _, count in rows:
        by_type[event_type] = by_type.get(event_type, 0) + count
    denied_registrations = sum(
        count for event_type, outcome, count in rows if event_type == "account_registered" and outcome == "denied"
    )

    findings = [Finding(INFO, "security", f"{total} events in the last {since_hours} h")]
    findings += [
        Finding(INFO, "security", f"{event_type}/{outcome} {count}") for event_type, outcome, count in rows[:SECURITY_TOP]
    ]
    findings.append(Finding(
        INFO, "security",
        f"password_reset_requested {by_type.get('password_reset_requested', 0)}, "
        f"password_reset_completed {by_type.get('password_reset_completed', 0)} "
        # Written only by the reset routes, which answer 404 and write nothing
        # while PASSWORD_RESET_ENABLED is off -- so the line says when the counts
        # move rather than what the flag is (the flag is in GET /api/auth/session).
        "(written only while PASSWORD_RESET_ENABLED is on)",
    ))
    if by_type.get("email_send_failed", 0):
        findings.append(Finding(
            ATTENTION, "security", f"email_send_failed {by_type['email_send_failed']}: mail did not leave the service"
        ))
    if by_type.get("login_failed", 0) > NOISY_EVENTS_THRESHOLD:
        findings.append(Finding(
            ATTENTION, "security",
            f"login_failed {by_type['login_failed']} in {since_hours} h (more than {NOISY_EVENTS_THRESHOLD})",
        ))
    if denied_registrations > NOISY_EVENTS_THRESHOLD:
        findings.append(Finding(
            ATTENTION, "security",
            f"account_registered/denied {denied_registrations} in {since_hours} h (more than {NOISY_EVENTS_THRESHOLD})",
        ))
    return findings


def check_leads(conn: sqlite3.Connection, now: datetime, since_hours: int) -> list[Finding]:
    if not _table_exists(conn, "leads"):
        return [Finding(INFO, "leads", "no leads table")]
    total = conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
    recent = conn.execute(
        "SELECT COUNT(*) FROM leads WHERE created_at >= ?", (_naive_utc(now - timedelta(hours=since_hours)),)
    ).fetchone()[0]
    return [Finding(INFO, "leads", f"{total} in total, {recent} in the last {since_hours} h")]


def check_registers(conn: sqlite3.Connection, now: datetime) -> list[Finding]:
    """The freshness of each mandatory register of the topic policy, by its synchronisations.

    A register without a successful synchronisation for 72 hours closes the
    policy (I-D11): no GNews query in `enforce`, no topic verdict "allowed",
    no search of v2. Codes only -- a status and an error code per run.
    """

    if not _table_exists(conn, "policy_sync_runs"):
        return [Finding(INFO, "registers", "no policy_sync_runs table")]
    placeholders = ", ".join("?" for _ in REGISTER_SUCCESS)
    if conn.execute("SELECT COUNT(*) FROM policy_sync_runs").fetchone()[0] == 0:
        return [Finding(
            ATTENTION, "registers",
            "never synchronised: POLICY_SYNC_ENABLED is off or the discovery job has not run; until every "
            "mandatory register is fresh, GNews queries in enforce are held and no topic verdict is 'allowed'",
        )]
    findings = []
    window = timedelta(hours=REGISTER_FRESH_HOURS)
    for register in MANDATORY_REGISTERS:
        row = conn.execute(
            f"SELECT finished_at, entries_in_force FROM policy_sync_runs WHERE register = ? AND status IN ({placeholders}) "
            "ORDER BY finished_at DESC LIMIT 1",
            (register, *REGISTER_SUCCESS),
        ).fetchone()
        success, in_force = row if row is not None else (None, None)
        last = conn.execute(
            "SELECT status, error, finished_at FROM policy_sync_runs WHERE register = ? ORDER BY id DESC LIMIT 1",
            (register,),
        ).fetchone()
        moment = None
        if success:
            try:
                moment = datetime.fromisoformat(success).replace(tzinfo=timezone.utc)
            except ValueError:
                moment = None
        if moment is not None and now - moment <= window:
            # The number in force is what the first synchronisation on the VM
            # is checked by (gate G-S1): 155 extremist organisations, about a
            # thousand foreign agents in force -- docs/discovery/07-topic-policy.md §7.1.
            count = f", {in_force} in force" if in_force is not None else ""
            findings.append(Finding(
                OK, "registers", f"{register} ok{count}, last synchronised {success} UTC ({_hours(now - moment)} ago)"
            ))
            if last is not None and last[0] not in REGISTER_SUCCESS:
                findings.append(Finding(
                    INFO, "registers", f"{register}: the last attempt was {last[0]} ({last[1] or 'no code'}) at {last[2]} UTC"
                ))
            continue
        since = f"last synchronised {success} UTC" if success else "never synchronised"
        attempt = f"; the last attempt was {last[0]} ({last[1] or 'no code'}) at {last[2]} UTC" if last is not None else ""
        findings.append(Finding(
            ATTENTION, "registers", f"{register} stale: {since}, more than {REGISTER_FRESH_HOURS} h{attempt}"
        ))
    return findings


def check_backups(directory: Path, now: datetime) -> list[Finding]:
    if not directory.is_dir():
        return [Finding(ATTENTION, "backups", f"no backup directory {directory}")]
    newest: dict[str, tuple[str, str]] = {}
    for item in directory.iterdir():
        match = _BACKUP.fullmatch(item.name)
        if match is None:
            continue
        stamp, label = match.groups()
        if label not in newest or stamp > newest[label][0]:
            newest[label] = (stamp, item.name)

    def age(stamp: str) -> timedelta:
        return now - datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)

    findings = []
    if "nightly" not in newest:
        findings.append(Finding(ATTENTION, "backups", f"no nightly backup in {directory}"))
    else:
        stamp, name = newest["nightly"]
        if age(stamp) > timedelta(hours=NIGHTLY_MAX_AGE_HOURS):
            findings.append(Finding(
                ATTENTION, "backups",
                f"newest nightly {name} is {_hours(age(stamp))} old (more than {NIGHTLY_MAX_AGE_HOURS} h)",
            ))
        else:
            findings.append(Finding(OK, "backups", f"newest nightly {name}, {_hours(age(stamp))} old"))
    if "pre-deploy" in newest:
        stamp, name = newest["pre-deploy"]
        findings.append(Finding(INFO, "backups", f"newest pre-deploy {name}, {_hours(age(stamp))} old"))
    else:
        findings.append(Finding(INFO, "backups", "no pre-deploy backup"))
    return findings


def check_disk(database: Path, backups: Path) -> list[Finding]:
    # `free` is what an unprivileged process may still write (statvfs f_bavail):
    # the database and the copies are written by the container's user 10001,
    # which cannot use the blocks ext4 reserves for root.
    try:
        usage = shutil.disk_usage(database.parent)
    except OSError as exc:
        return [Finding(ATTENTION, "disk", f"cannot measure the disk of {database}: {exc}")]
    share = usage.free / usage.total if usage.total else 0.0
    text = f"{_size(usage.free)} free of {_size(usage.total)} ({int(share * 100)} %) on the disk of {database}"
    if share < DISK_MIN_FREE_SHARE or usage.free < DISK_MIN_FREE_BYTES:
        findings = [Finding(
            ATTENTION, "disk",
            f"{text}: below {int(DISK_MIN_FREE_SHARE * 100)} % or {_size(DISK_MIN_FREE_BYTES)}, the next backups may not fit",
        )]
    else:
        findings = [Finding(OK, "disk", text)]

    # What else sits beside the database: `restore-backend.sh` keeps the file it
    # replaced, and nothing ever removes it.
    own = {database.name, f"{database.name}-wal", f"{database.name}-shm", SEARCH_FILE_NAME, f"{SEARCH_FILE_NAME}-wal", f"{SEARCH_FILE_NAME}-shm"}
    wal = database.with_name(f"{database.name}-wal")
    wal_size = wal.stat().st_size if wal.is_file() else 0
    beside = [item.stat().st_size for item in database.parent.iterdir() if item.is_file() and item.name not in own]
    text = f"database {database} {_size(database.stat().st_size)}"
    if wal_size:
        text += f", WAL {_size(wal_size)}"
    if beside:
        text += f"; {len(beside)} other file(s) beside it, {_size(sum(beside))}"
    findings.append(Finding(INFO, "disk", text))
    search_file = database.with_name(SEARCH_FILE_NAME)
    if search_file.is_file():
        findings.append(Finding(INFO, "disk", f"search file {search_file} {_size(search_file.stat().st_size)}"))

    labels: dict[str, int] = {}
    copies_size = 0
    others: list[int] = []
    # Everything under the directory, as `du -sh` counts it. The retention of
    # `backup-backend.sh` deletes only `service-*.sqlite3` at the top level: the
    # manual copy of §11 (`manual.sqlite3`) or a copy moved into a subdirectory
    # stays until someone deletes it.
    for item in backups.rglob("*") if backups.is_dir() else ():
        if not item.is_file():
            continue
        if item.parent != backups or not fnmatch.fnmatchcase(item.name, "service-*.sqlite3"):
            others.append(item.stat().st_size)
            continue
        match = _BACKUP.fullmatch(item.name)
        label = match.group(2) if match else "other"
        labels[label] = labels.get(label, 0) + 1
        copies_size += item.stat().st_size
    count = sum(labels.values())
    text = f"backups {backups}: {count} {'copy' if count == 1 else 'copies'}, {_size(copies_size)}"
    if labels:
        text += " (" + ", ".join(f"{label} {number}" for label, number in sorted(labels.items())) + ")"
    if others:
        text += f"; {len(others)} other file(s), {_size(sum(others))}, which the retention never removes"
    findings.append(Finding(INFO, "disk", text))
    return findings


def check_integrity(conn: sqlite3.Connection) -> list[Finding]:
    verdict = conn.execute("PRAGMA quick_check").fetchone()[0]
    if verdict == "ok":
        return [Finding(OK, "integrity", "quick_check ok")]
    return [Finding(ATTENTION, "integrity", f"quick_check: {verdict}")]


def check_logs(since_hours: int) -> list[Finding]:
    command = [
        "docker", "compose", "--env-file", ".release.env", "-f", "compose.production.yml",
        "logs", "--no-color", "--since", f"{since_hours}h", "api",
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=LOGS_TIMEOUT_SECONDS, check=False)
    except FileNotFoundError:
        return [Finding(INFO, "logs", "skipped: docker is not installed here")]
    except subprocess.TimeoutExpired:
        return [Finding(ATTENTION, "logs", f"docker compose logs did not finish in {LOGS_TIMEOUT_SECONDS} s")]
    if result.returncode != 0:
        reason = (result.stderr or "").strip().splitlines()
        return [Finding(
            ATTENTION, "logs",
            f"docker compose logs failed (exit {result.returncode}): {reason[0] if reason else 'no message'}",
        )]
    lines = (result.stdout or "").splitlines()
    counts = [(title, sum(1 for line in lines if needle in line)) for title, needle in _LOG_PATTERNS]
    if not any(count for _, count in counts):
        return [Finding(OK, "logs", f"no Traceback, ERROR or HTTP 500 lines in the last {since_hours} h")]
    summary = ", ".join(f"{count} {title}" for title, count in counts)
    return [Finding(
        ATTENTION, "logs",
        f"{summary} lines in the last {since_hours} h; read them with: docker compose --env-file .release.env "
        f"-f compose.production.yml logs --since {since_hours}h api | grep -E 'Traceback|ERROR| 500 '",
    )]


# -- command -------------------------------------------------------------------


def _api_url(args: argparse.Namespace) -> tuple[str | None, str | None]:
    """The API origin and, when there is none, why."""

    if args.api_url:
        return args.api_url, None
    env_file = Path(args.env_file)
    try:
        text = env_file.read_text(encoding="utf-8")
    except OSError as exc:
        return None, f"cannot read {env_file}: {exc.strerror or exc}"
    domain = env_value(text, "API_DOMAIN")
    if not domain:
        return None, f"no API_DOMAIN in {env_file}"
    if _HOST.fullmatch(domain) is None:
        return None, f"API_DOMAIN in {env_file} is not a host name: {domain!r}"
    return f"https://{domain}", None


def _open_read_only(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise UsageError(f"no such database: {str(path)!r}")
    if path.stat().st_size == 0:
        raise UsageError(f"{path} is an empty file, not a SQLite database")
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        conn.execute("PRAGMA schema_version").fetchone()
    except sqlite3.Error as exc:
        raise UsageError(f"{path} is not a readable SQLite database: {exc}") from exc
    return conn


def _timezone(name: str):
    if ZoneInfo is None:  # pragma: no cover - python older than 3.9
        raise UsageError("this python has no zoneinfo; run with python3.9 or newer")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise UsageError(f"unknown timezone {name!r}: {exc}") from exc


def main(argv: list[str] | None = None, *, now: datetime | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database", default="data/service.sqlite3", help="the live SQLite file; opened read-only")
    parser.add_argument("--backups", default="data/backups", help="the backup directory")
    parser.add_argument("--api-url", default=None, help="the API origin, e.g. https://api.ainewsdesk.ru")
    parser.add_argument(
        "--env-file",
        default=".deploy.env",
        help="where API_DOMAIN is read when --api-url is not given; read as text, never sourced",
    )
    parser.add_argument("--since-hours", type=int, default=24, help="the window of the journal and the logs")
    parser.add_argument("--timezone", default="Europe/Moscow", help="the service's TIMEZONE, for the publication calendar")
    parser.add_argument("--logs", action="store_true", help="also count Traceback/ERROR/500 lines of the api container")
    args = parser.parse_args(argv)
    if args.since_hours <= 0:
        parser.error("--since-hours must be positive")

    moment = now if now is not None else datetime.now(timezone.utc)
    try:
        today = moment.astimezone(_timezone(args.timezone)).date()
        conn = _open_read_only(Path(args.database))
    except UsageError as refusal:
        print(refusal, file=sys.stderr)
        return 2

    findings: list[Finding] = []
    try:
        findings += check_readyz(*_api_url(args))
        findings += check_publication(conn, today)
        findings += check_channels(conn, moment)
        findings += check_security(conn, moment, args.since_hours)
        findings += check_leads(conn, moment, args.since_hours)
        findings += check_registers(conn, moment)
        findings += check_discovery(conn, moment, Path(args.database))
        findings += check_backups(Path(args.backups), moment)
        findings += check_disk(Path(args.database), Path(args.backups))
        findings += check_integrity(conn)
    finally:
        conn.close()
    if args.logs:
        findings += check_logs(args.since_hours)
    else:
        findings.append(Finding(INFO, "logs", "not read (pass --logs)"))

    for finding in findings:
        print(finding.line())
    attention = sum(1 for finding in findings if finding.level == ATTENTION)
    if attention:
        print(Finding(ATTENTION, "summary", f"{attention} finding(s) need attention").line())
        return 1
    print(Finding(OK, "summary", "nothing needs attention").line())
    return 0


if __name__ == "__main__":  # pragma: no cover - entry point
    raise SystemExit(main())
