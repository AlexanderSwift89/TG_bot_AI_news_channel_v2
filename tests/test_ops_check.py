"""The daily operations check the operator runs on the VM after a release.

The script is loaded by path, like `deploy/db_counters.py`, so the file the
workflow uploads is the file tested. The database is built with the app's own
schema; the script itself never imports `app`.
"""

from __future__ import annotations

import hashlib
import http.server
import importlib.util
import json
import sqlite3
import subprocess
import threading
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.db import Database

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("ops_check", ROOT / "deploy" / "ops_check.py")
assert _spec is not None and _spec.loader is not None
ops_check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ops_check)

# Tuesday, 15:00 in Moscow.
TUESDAY = datetime(2026, 9, 29, 12, 0, tzinfo=timezone.utc)
# Monday, 13:00 in Moscow: the previous weekday is Friday 2026-09-25.
MONDAY = datetime(2026, 9, 28, 10, 0, tzinfo=timezone.utc)
GIB = 2**30
MIB = 2**20

HEALTHY_READYZ = {
    "status": "ok",
    "jobs": {
        name: {"last_started_at": "2026-09-29T11:55:00", "last_finished_at": "2026-09-29T11:55:01", "last_error": None}
        for name in ("editorial_tick", "price_check", "surface_dispatch")
    },
}


class _Readyz(http.server.BaseHTTPRequestHandler):
    answer: dict = HEALTHY_READYZ
    status: int = 200

    def do_GET(self) -> None:
        body = json.dumps(type(self).answer).encode("utf-8")
        self.send_response(type(self).status if self.path == "/readyz" else 404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


@pytest.fixture()
def readyz() -> Iterator[type[_Readyz]]:
    handler = type("Readyz", (_Readyz,), {"answer": HEALTHY_READYZ, "status": 200})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    handler.url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield handler
    finally:
        server.shutdown()
        server.server_close()


class _Disk:
    """`shutil.disk_usage` of the data disk: 10 GiB, 8 GiB of it free."""

    def __init__(self) -> None:
        self.total = 10 * GIB
        self.free = 8 * GIB
        self.error: OSError | None = None
        self.asked: list[str] = []

    def __call__(self, path) -> SimpleNamespace:
        self.asked.append(str(path))
        if self.error is not None:
            raise self.error
        return SimpleNamespace(total=self.total, used=self.total - self.free, free=self.free)


@pytest.fixture(autouse=True)
def disk(monkeypatch) -> _Disk:
    """The disk of the machine running the tests is not the VM's: every run
    measures this one, so no verdict depends on where the suite runs."""

    fake = _Disk()
    monkeypatch.setattr(ops_check.shutil, "disk_usage", fake)
    return fake


def _execute(path: Path, sql: str, params: tuple = ()) -> None:
    conn = sqlite3.connect(path)
    conn.execute(sql, params)
    conn.commit()
    conn.close()


def _publish(path: Path, post_date: str, created_at: str) -> None:
    _execute(
        path,
        "INSERT INTO published_posts(draft_id, post_date, body_ru, image_url, source_links_json, created_at) "
        "VALUES(?, ?, 'тело', '/api/images/1', '[]', ?)",
        (f"draft-{post_date}", post_date, created_at),
    )


def _surface_publication(path: Path, key: str, state: str, claimed_at: str | None = None) -> None:
    _execute(
        path,
        "INSERT INTO surface_publications(surface_id, entity_kind, entity_key, state, claimed_at, last_error, "
        "created_at, updated_at) VALUES('surf-max', 'post', ?, ?, ?, ?, '2026-09-29T09:00:00', '2026-09-29T09:00:00')",
        (key, state, claimed_at, "HTTP 502 from the channel" if state == "failed" else None),
    )


def _event(path: Path, event_type: str, outcome: str, created_at: str = "2026-09-29T08:00:00", count: int = 1) -> None:
    conn = sqlite3.connect(path)
    start = conn.execute("SELECT COUNT(*) FROM security_events").fetchone()[0]
    for index in range(count):
        conn.execute(
            "INSERT INTO security_events(event_id, created_at, event_type, outcome) VALUES(?, ?, ?, ?)",
            (f"evt-{start + index}", created_at, event_type, outcome),
        )
    conn.commit()
    conn.close()


def _sync_run(
    path: Path, register: str, status: str, finished_at: str, error: str | None = None, in_force: int | None = None
) -> None:
    _execute(
        path,
        "INSERT INTO policy_sync_runs(register, started_at, finished_at, status, error, entries_in_force) VALUES(?, ?, ?, ?, ?, ?)",
        (register, finished_at, finished_at, status, error, in_force),
    )


def _registers_synchronised(path: Path, finished_at: str) -> None:
    """Every mandatory register of the topic policy synchronised at `finished_at`."""

    for register in ops_check.MANDATORY_REGISTERS:
        _sync_run(path, register, "ok" if register != "cbr_warning" else "unchanged", finished_at, in_force=155)


def _backup(directory: Path, stamp: str, label: str) -> None:
    directory.mkdir(exist_ok=True)
    (directory / f"service-{stamp}-{label}.sqlite3").write_bytes(b"SQLite format 3\x00")


@pytest.fixture()
def site(tmp_path: Path) -> Path:
    """`/opt/signal-desk` of a healthy Tuesday: a post today, a nightly copy
    from this night, a channel publication that went out, a quiet journal."""

    data = tmp_path / "data"
    data.mkdir()
    database = Database(str(data / "service.sqlite3"))
    database.init_schema()
    database.conn.close()
    path = data / "service.sqlite3"
    _publish(path, "2026-09-28", "2026-09-28T06:00:00")
    _publish(path, "2026-09-29", "2026-09-29T06:00:00")
    _surface_publication(path, "draft-2026-09-29", "published")
    _event(path, "login_succeeded", "success")
    _event(path, "login_failed", "failure", count=3)
    _registers_synchronised(path, "2026-09-29T00:30:00")
    _backup(data / "backups", "20260927T204912Z", "pre-deploy")
    _backup(data / "backups", "20260928T023000Z", "nightly")
    _backup(data / "backups", "20260929T023000Z", "nightly")
    return tmp_path


def _run(site: Path, readyz: type[_Readyz] | None, capsys, *extra: str, now: datetime = TUESDAY) -> tuple[int, str]:
    argv = [
        "--database", str(site / "data" / "service.sqlite3"),
        "--backups", str(site / "data" / "backups"),
    ]
    if readyz is not None:
        argv += ["--api-url", readyz.url]
    code = ops_check.main([*argv, *extra], now=now)
    return code, capsys.readouterr().out


def _lines(output: str, level: str, section: str) -> list[str]:
    return [line for line in output.splitlines() if line.startswith(level) and line.split(None, 1)[1].startswith(f"{section}:")]


def test_a_healthy_service_needs_no_attention(site: Path, readyz, capsys, disk: _Disk) -> None:
    code, output = _run(site, readyz, capsys)

    assert code == 0, output
    assert "ATTENTION" not in output
    for section in ("readyz", "registers", "backups", "disk", "integrity"):
        assert _lines(output, "OK", section), (section, output)
    assert len(_lines(output, "OK", "registers")) == len(ops_check.MANDATORY_REGISTERS)
    for section in ("publication", "channels", "security", "leads", "disk"):
        assert _lines(output, "INFO", section), (section, output)
    # Every line is a finding with its level first.
    for line in output.splitlines():
        assert line.split(None, 1)[0] in {"OK", "ATTENTION", "INFO"}, line
    assert any("published 1" in line for line in _lines(output, "INFO", "channels"))
    assert any("login_failed/failure 3" in line for line in _lines(output, "INFO", "security"))
    assert any("20260929T023000Z-nightly" in line for line in _lines(output, "OK", "backups"))
    # The disk measured is the one the database lives on.
    assert disk.asked == [str(site / "data")]
    assert _lines(output, "OK", "disk") == [
        f"OK        disk: 8.0 GiB free of 10.0 GiB (80 %) on the disk of {site / 'data' / 'service.sqlite3'}"
    ]
    assert any("3 copies" in line and "(nightly 2, pre-deploy 1)" in line for line in _lines(output, "INFO", "disk"))


def _listing(directory: Path) -> list[tuple[str, int, int]]:
    return sorted((item.name, item.stat().st_size, item.stat().st_mtime_ns) for item in directory.iterdir())


def test_the_check_never_writes(site: Path, readyz, capsys) -> None:
    path = site / "data" / "service.sqlite3"
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    backups = _listing(site / "data" / "backups")

    _run(site, readyz, capsys)

    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    assert _listing(site / "data" / "backups") == backups


def test_a_failed_channel_publication_needs_attention(site: Path, readyz, capsys) -> None:
    _surface_publication(site / "data" / "service.sqlite3", "draft-2026-09-28", "failed")

    code, output = _run(site, readyz, capsys)

    assert code == 1
    attention = _lines(output, "ATTENTION", "channels")
    assert len(attention) == 1
    assert "1 failed" in attention[0]
    assert "HTTP 502 from the channel" in attention[0]


def test_only_a_stale_claim_needs_attention(site: Path, readyz, capsys) -> None:
    path = site / "data" / "service.sqlite3"
    _surface_publication(path, "fresh", "claimed", claimed_at="2026-09-29T11:50:00")

    code, output = _run(site, readyz, capsys)
    assert code == 0, output

    _surface_publication(path, "stale", "claimed", claimed_at="2026-09-29T11:15:00")
    code, output = _run(site, readyz, capsys)
    assert code == 1
    attention = _lines(output, "ATTENTION", "channels")
    assert len(attention) == 1
    assert "1 claimed" in attention[0] and "30 min" in attention[0]
    assert "2026-09-29T11:15:00" in attention[0]


def test_an_old_or_missing_nightly_backup_needs_attention(site: Path, readyz, capsys) -> None:
    backups = site / "data" / "backups"
    (backups / "service-20260929T023000Z-nightly.sqlite3").unlink()

    # The newest nightly is now 33.5 hours old.
    code, output = _run(site, readyz, capsys)
    assert code == 1
    attention = _lines(output, "ATTENTION", "backups")
    assert len(attention) == 1 and "20260928T023000Z-nightly" in attention[0]

    (backups / "service-20260928T023000Z-nightly.sqlite3").unlink()
    code, output = _run(site, readyz, capsys)
    assert code == 1
    assert any("no nightly backup" in line for line in _lines(output, "ATTENTION", "backups"))
    # The pre-deploy copy is reported, but it is not the nightly one.
    assert any("20260927T204912Z-pre-deploy" in line for line in _lines(output, "INFO", "backups"))


@pytest.mark.parametrize(
    ("total", "free", "attention"),
    [
        (10 * GIB, 8 * GIB, False),
        # Exactly a fifth and exactly 2 GiB: not below either floor.
        (10 * GIB, 2 * GIB, False),
        (20 * GIB, 4 * GIB, False),
        (10 * GIB, 3 * GIB // 2, True),
        # A grown disk: 15 GiB free is far above 2 GiB, but below a fifth of it.
        (100 * GIB, 15 * GIB, True),
        # A small disk: a quarter of it free, but less than 2 GiB.
        (8 * GIB, 2 * GIB - MIB, True),
        # A filesystem that reports no size is not a reason to crash.
        (0, 0, True),
    ],
)
def test_free_space_below_a_fifth_or_2_gib_needs_attention(
    site: Path, readyz, capsys, disk: _Disk, total: int, free: int, attention: bool
) -> None:
    disk.total, disk.free = total, free

    code, output = _run(site, readyz, capsys)

    assert code == (1 if attention else 0), output
    lines = _lines(output, "ATTENTION" if attention else "OK", "disk")
    assert len(lines) == 1, output
    assert ("below 20 % or 2.0 GiB" in lines[0]) is attention


def test_the_attention_line_says_how_much_is_left(site: Path, readyz, capsys, disk: _Disk) -> None:
    disk.free = 3 * GIB // 2

    code, output = _run(site, readyz, capsys)

    assert code == 1
    assert _lines(output, "ATTENTION", "disk") == [
        f"ATTENTION disk: 1.5 GiB free of 10.0 GiB (15 %) on the disk of {site / 'data' / 'service.sqlite3'}: "
        "below 20 % or 2.0 GiB, the next backups may not fit"
    ]
    # The sizes are still reported: they are what the projection is made of.
    assert len(_lines(output, "INFO", "disk")) == 2


def test_the_disk_report_counts_the_database_its_copies_and_the_leftovers(site: Path, readyz, capsys) -> None:
    data = site / "data"
    for copy in (data / "backups").iterdir():
        copy.write_bytes(b"\0" * MIB)
    # The manual copy of §11, a copy put aside by hand and the file
    # restore-backend.sh replaced: nothing removes any of them.
    (data / "backups" / "manual.sqlite3").write_bytes(b"\0" * MIB)
    # Named like a copy without the stamp: the retention removes it by age all the same.
    (data / "backups" / "service-before-v4.sqlite3").write_bytes(b"\0" * MIB)
    (data / "backups" / "keep").mkdir()
    (data / "backups" / "keep" / "service-20260901T023000Z-nightly.sqlite3").write_bytes(b"\0" * MIB)
    (data / "service.sqlite3.before-restore-20260929T120000Z").write_bytes(b"\0" * 3 * MIB)
    (data / "lost+found").mkdir()
    # A writer that has not checkpointed yet: the WAL holds a cover the main file does not.
    writer = sqlite3.connect(data / "service.sqlite3")
    writer.execute("PRAGMA wal_autocheckpoint = 0")
    writer.execute(
        "INSERT INTO post_images(sha256, media_type, bytes, created_at) VALUES('cover', 'image/png', zeroblob(?), ?)",
        (MIB, "2026-09-29T08:00:00"),
    )
    writer.commit()
    try:
        code, output = _run(site, readyz, capsys)
    finally:
        writer.close()

    assert code == 0, output
    database, backups = _lines(output, "INFO", "disk")
    assert database.startswith(f"INFO      disk: database {data / 'service.sqlite3'} ")
    assert ", WAL 1.0 MiB;" in database
    assert database.endswith("; 1 other file(s) beside it, 3.0 MiB")
    assert backups == (
        f"INFO      disk: backups {data / 'backups'}: 4 copies, 4.0 MiB (nightly 2, other 1, pre-deploy 1); "
        "2 other file(s), 2.0 MiB, which the retention never removes"
    )


def test_no_backups_is_reported_once_as_attention(tmp_path: Path, readyz, capsys) -> None:
    """A missing backup directory is the backups section's ATTENTION; the disk
    section only counts what is there."""

    data = tmp_path / "data"
    database = Database(str(data / "service.sqlite3"))
    database.init_schema()
    database.conn.close()
    _publish(data / "service.sqlite3", "2026-09-29", "2026-09-29T06:00:00")
    _registers_synchronised(data / "service.sqlite3", "2026-09-29T00:30:00")

    code, output = _run(tmp_path, readyz, capsys)

    assert code == 1
    assert [line for line in output.splitlines() if line.startswith("ATTENTION") and "summary" not in line] == [
        f"ATTENTION backups: no backup directory {data / 'backups'}"
    ]
    assert any(f"backups {data / 'backups'}: 0 copies, 0.0 MiB" in line for line in _lines(output, "INFO", "disk"))


def test_a_disk_that_cannot_be_measured_needs_attention(site: Path, readyz, capsys, disk: _Disk) -> None:
    disk.error = PermissionError(13, "Permission denied")

    code, output = _run(site, readyz, capsys)

    assert code == 1
    attention = _lines(output, "ATTENTION", "disk")
    assert len(attention) == 1
    assert "cannot measure the disk of" in attention[0] and "Permission denied" in attention[0]


def test_an_undelivered_email_needs_attention(site: Path, readyz, capsys) -> None:
    _event(site / "data" / "service.sqlite3", "email_send_failed", "failure")

    code, output = _run(site, readyz, capsys)

    assert code == 1
    assert any("email_send_failed" in line for line in _lines(output, "ATTENTION", "security"))


def test_a_wave_of_failed_sign_ins_needs_attention(site: Path, readyz, capsys) -> None:
    path = site / "data" / "service.sqlite3"
    # Outside the window: yesterday morning.
    _event(path, "login_failed", "failure", created_at="2026-09-28T08:00:00", count=60)

    code, output = _run(site, readyz, capsys)
    assert code == 0, output

    _event(path, "login_failed", "failure", count=60)
    _event(path, "account_registered", "denied", count=51)
    code, output = _run(site, readyz, capsys)
    assert code == 1
    attention = _lines(output, "ATTENTION", "security")
    assert any("login_failed" in line for line in attention)
    assert any("account_registered/denied" in line for line in attention)


def test_password_reset_counts_are_always_shown(site: Path, readyz, capsys) -> None:
    path = site / "data" / "service.sqlite3"
    _event(path, "password_reset_requested", "success", count=2)

    code, output = _run(site, readyz, capsys)

    assert code == 0
    info = " ".join(_lines(output, "INFO", "security"))
    assert "password_reset_requested 2" in info
    assert "password_reset_completed 0" in info


def test_a_stale_post_on_a_weekday_needs_attention(site: Path, readyz, capsys) -> None:
    """On Thursday the previous weekday is Wednesday: a latest post from Monday
    means two days went out without one."""

    code, output = _run(site, readyz, capsys, now=datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc))

    attention = _lines(output, "ATTENTION", "publication")
    assert code == 1
    assert len(attention) == 1
    assert "2026-09-29" in attention[0] and "2026-09-30" in attention[0]


def test_friday_covers_monday(tmp_path: Path, readyz, capsys) -> None:
    """Saturday and Sunday are skipped by the calendar, so on Monday the latest
    post may be Friday's."""

    data = tmp_path / "data"
    data.mkdir()
    database = Database(str(data / "service.sqlite3"))
    database.init_schema()
    database.conn.close()
    path = data / "service.sqlite3"
    _publish(path, "2026-09-25", "2026-09-25T06:00:00")
    _registers_synchronised(path, "2026-09-28T00:30:00")
    _backup(data / "backups", "20260928T023000Z", "nightly")

    code, output = _run(tmp_path, readyz, capsys, now=MONDAY)
    assert code == 0, output
    info = _lines(output, "INFO", "publication")
    assert len(info) == 1 and "2026-09-25" in info[0]

    # A week later nothing new has gone out: now it needs attention.
    code, output = _run(tmp_path, readyz, capsys, now=MONDAY + timedelta(days=7))
    assert code == 1
    assert _lines(output, "ATTENTION", "publication")


def test_the_registers_rules_are_the_applications() -> None:
    """The script repeats the mandatory registers, the 72 hours of I-D11 and
    the statuses of a success instead of importing `app`; these keep the
    copies honest."""

    from app.discovery.policy import CATALOGUE
    from app.discovery.policy.freshness import FRESHNESS_WINDOW, SUCCESS_STATUSES

    assert ops_check.MANDATORY_REGISTERS == CATALOGUE.mandatory_registers
    assert ops_check.REGISTER_FRESH_HOURS * 3600 == FRESHNESS_WINDOW.total_seconds()
    assert ops_check.REGISTER_SUCCESS == SUCCESS_STATUSES


def test_a_stale_register_needs_attention_with_its_last_attempt(site: Path, readyz, capsys) -> None:
    """I-D11: past 72 hours without a success the policy is closed, so a
    stale register is the operator's business -- the line names it, its last
    success and the code of its last attempt, never an error text."""

    path = site / "data" / "service.sqlite3"
    _execute(path, "DELETE FROM policy_sync_runs WHERE register = 'foreign_agents'")
    _sync_run(path, "foreign_agents", "ok", "2026-09-26T08:00:00")
    _sync_run(path, "foreign_agents", "failed", "2026-09-29T10:00:00", error="tls_failed")

    code, output = _run(site, readyz, capsys)

    assert code == 1
    assert _lines(output, "ATTENTION", "registers") == [
        "ATTENTION registers: foreign_agents stale: last synchronised 2026-09-26T08:00:00 UTC, more than 72 h; "
        "the last attempt was failed (tls_failed) at 2026-09-29T10:00:00 UTC"
    ]
    assert len(_lines(output, "OK", "registers")) == len(ops_check.MANDATORY_REGISTERS) - 1


def test_a_refused_list_of_a_fresh_register_is_information(site: Path, readyz, capsys) -> None:
    """A list the guard refused leaves the previous one in force: while it is
    fresh nothing is closed, and the operator reads that the last attempt was
    refused."""

    path = site / "data" / "service.sqlite3"
    _sync_run(path, "undesirable", "refused", "2026-09-29T11:00:00", error="shrunk")

    code, output = _run(site, readyz, capsys)

    assert code == 0, output
    assert any(
        line.startswith("OK        registers: undesirable ok, 155 in force, last synchronised 2026-09-29T00:30:00 UTC")
        for line in output.splitlines()
    ), output
    assert _lines(output, "INFO", "registers") == [
        "INFO      registers: undesirable: the last attempt was refused (shrunk) at 2026-09-29T11:00:00 UTC"
    ]


def test_registers_never_synchronised_need_attention_once(site: Path, readyz, capsys) -> None:
    """`POLICY_SYNC_ENABLED` stays off until the counters act of schema S1;
    left off after it, the policy stays closed. One line says so."""

    _execute(site / "data" / "service.sqlite3", "DELETE FROM policy_sync_runs")

    code, output = _run(site, readyz, capsys)

    assert code == 1
    [line] = _lines(output, "ATTENTION", "registers")
    assert "never synchronised" in line and "POLICY_SYNC_ENABLED" in line


def test_a_database_before_schema_s1_has_no_registers_to_check(tmp_path: Path) -> None:
    path = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(path)
    try:
        assert ops_check.check_registers(conn, TUESDAY) == [
            ops_check.Finding(ops_check.INFO, "registers", "no policy_sync_runs table")
        ]
    finally:
        conn.close()


def test_a_job_error_or_a_silent_api_needs_attention(site: Path, readyz, capsys) -> None:
    broken = json.loads(json.dumps(HEALTHY_READYZ))
    # `/readyz` names only the class of the failure; the message is in the api log.
    broken["jobs"]["surface_dispatch"]["last_error"] = "RuntimeError"
    readyz.answer = broken

    code, output = _run(site, readyz, capsys)
    assert code == 1
    attention = _lines(output, "ATTENTION", "readyz")
    assert len(attention) == 1 and "surface_dispatch" in attention[0] and "RuntimeError" in attention[0]

    readyz.answer = {"status": "ok", "jobs": {}}
    code, output = _run(site, readyz, capsys)
    assert code == 1
    assert _lines(output, "ATTENTION", "readyz")

    readyz.status = 503
    code, output = _run(site, readyz, capsys)
    assert code == 1
    assert any("503" in line for line in _lines(output, "ATTENTION", "readyz"))

    code, output = _run(site, None, capsys, "--api-url", "http://127.0.0.1:9")
    assert code == 1
    assert any("unreachable" in line for line in _lines(output, "ATTENTION", "readyz"))


def test_the_api_domain_is_read_from_the_env_file_and_never_executed(site: Path, capsys, monkeypatch) -> None:
    asked: list[str] = []

    def fetch(url: str, timeout: float) -> tuple[int, object]:
        asked.append(url)
        return 200, HEALTHY_READYZ

    monkeypatch.setattr(ops_check, "_fetch_json", fetch)
    env = site / ".deploy.env"
    env.write_text(
        "# Copied to /opt/signal-desk/.deploy.env\n"
        "ACME_EMAIL=ops@example.test\n"
        "export API_DOMAIN='api.example.test'\n",
        encoding="utf-8",
    )
    code, output = _run(site, None, capsys, "--env-file", str(env))
    assert code == 0, output
    assert asked == ["https://api.example.test/readyz"]

    marker = site / "executed"
    env.write_text(f"API_DOMAIN=$(touch {marker.as_posix()})\n", encoding="utf-8")
    code, output = _run(site, None, capsys, "--env-file", str(env))
    assert not marker.exists()
    assert code == 1
    assert asked == ["https://api.example.test/readyz"]
    attention = _lines(output, "ATTENTION", "readyz")
    assert len(attention) == 1 and "$(touch" in attention[0]

    code, output = _run(site, None, capsys, "--env-file", str(site / "absent.env"))
    assert code == 1
    assert any("absent.env" in line for line in _lines(output, "ATTENTION", "readyz"))


def test_the_env_parser_reads_lines_as_text() -> None:
    text = (
        "# comment\n"
        "API_DOMAIN=first.example.test\n"
        "  API_DOMAIN = \"second.example.test\"  \n"
        "OTHER=x=y\n"
        "API_DOMAIN_EXTRA=nope\n"
        "not a pair\n"
    )
    assert ops_check.env_value(text, "API_DOMAIN") == "second.example.test"
    assert ops_check.env_value(text, "OTHER") == "x=y"
    assert ops_check.env_value(text, "MISSING") is None


def test_logs_are_counted_when_asked(site: Path, readyz, capsys, monkeypatch) -> None:
    calls: list[list[str]] = []

    def run(command, **kwargs):
        calls.append(list(command))
        assert kwargs.get("timeout")
        stdout = (
            "api-1  | INFO:     10.0.0.1:0 - \"GET /readyz HTTP/1.1\" 200 OK\n"
            "api-1  | Traceback (most recent call last):\n"
            "api-1  | ERROR:    Exception in ASGI application\n"
            "api-1  | INFO:     10.0.0.1:0 - \"POST /api/x HTTP/1.1\" 500 Internal Server Error\n"
        )
        return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(ops_check.subprocess, "run", run)
    code, output = _run(site, readyz, capsys, "--logs", "--since-hours", "12")

    assert code == 1
    assert calls and calls[0][:2] == ["docker", "compose"]
    assert "--since" in calls[0] and "12h" in calls[0] and calls[0][-1] == "api"
    attention = _lines(output, "ATTENTION", "logs")
    assert len(attention) == 1
    assert "1 Traceback" in attention[0] and "1 ERROR" in attention[0] and "1 HTTP 500" in attention[0]


def test_logs_are_skipped_without_docker(site: Path, readyz, capsys, monkeypatch) -> None:
    def run(command, **kwargs):
        raise FileNotFoundError("docker")

    monkeypatch.setattr(ops_check.subprocess, "run", run)
    code, output = _run(site, readyz, capsys, "--logs")

    assert code == 0, output
    info = _lines(output, "INFO", "logs")
    assert len(info) == 1 and "skipped" in info[0]


def test_a_missing_database_is_a_usage_error(tmp_path: Path, capsys) -> None:
    assert ops_check.main(["--database", str(tmp_path / "absent.sqlite3"), "--api-url", "http://127.0.0.1:9"]) == 2
    captured = capsys.readouterr()
    assert "no such database" in captured.err

    empty = tmp_path / "empty.sqlite3"
    empty.write_bytes(b"")
    assert ops_check.main(["--database", str(empty), "--api-url", "http://127.0.0.1:9"]) == 2
    assert "empty" in capsys.readouterr().err


def test_an_old_operation_a_wrong_payer_and_a_dear_run_need_attention(tmp_path: Path) -> None:
    path = tmp_path / "service.sqlite3"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE discovery_operations (state TEXT, created_at TEXT);
        CREATE TABLE discovery_runs (run_id TEXT, payer_account_id TEXT, cost_rub_micros INTEGER);
        CREATE TABLE generation_usage (
          owner_kind TEXT, owner_id TEXT, account_id TEXT, currency TEXT, cost_micros INTEGER, local_day TEXT
        );
        INSERT INTO discovery_operations VALUES ('submitted', '2020-01-01T00:00:00');
        INSERT INTO discovery_runs VALUES ('run-1', 'payer', 20000000);
        INSERT INTO generation_usage VALUES ('discovery_run', 'run-1', 'other', 'RUB', 1000, '2026-10-16');
        INSERT INTO generation_usage VALUES ('post', 'draft-1', 'owner', 'RUB', 30000000, '2026-10-16');
        """
    )
    findings = ops_check.check_discovery(conn, datetime(2026, 10, 16, tzinfo=timezone.utc), path)
    lines = [item.line() for item in findings]
    assert any("open for more than an hour" in line for line in lines)
    assert any("someone other than the run's payer" in line for line in lines)
    assert any("over 10 RUB" in line for line in lines)
    assert any("over 25 RUB" in line for line in lines)
    conn.close()
