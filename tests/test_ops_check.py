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


# --- Discovery v2 (step DS-3.9) ---------------------------------------------------------------

OWNER = "acc-owner-0001"
PLATFORM = "acc-admin-0001"


def _operation(path: Path, state: str, created_at: str) -> None:
    _execute(
        path,
        "INSERT INTO discovery_operations(purpose, account_id, payer_account_id, policy_version, state, created_at, "
        "updated_at) VALUES('run', ?, ?, 1, ?, ?, ?)",
        (OWNER, PLATFORM, state, created_at, created_at),
    )


def _discovery_run(path: Path, run_id: str, post_date: str, *, payer: str = PLATFORM) -> None:
    _execute(
        path,
        "INSERT INTO discovery_runs(run_id, account_id, payer_account_id, mode, post_date, topic_slug, brief_version, "
        "policy_version, state, created_at, updated_at) VALUES(?, ?, ?, 'shadow', ?, 'housing', 1, 1, 'ready', ?, ?)",
        (run_id, OWNER, payer, post_date, f"{post_date}T02:00:00", f"{post_date}T02:00:00"),
    )


def _usage(
    path: Path,
    owner_kind: str,
    owner_id: str,
    account: str,
    currency: str | None,
    cost_micros: int | None,
    *,
    provider: str = "yandexsearch",
    model: str = "web-async",
    status: str = "ok",
) -> None:
    _execute(
        path,
        "INSERT INTO generation_usage(call_id, created_at, local_day, actor, kind, category, provider, model, status, "
        "currency, cost_micros, owner_kind, owner_id, account_id) "
        "VALUES(?, '2026-09-29T02:10:00', '2026-09-29', 'system:discovery-run', 'search_submit', 'search', ?, ?, ?, ?, ?, ?, ?, ?)",
        (f"call-{owner_kind}-{owner_id}-{currency}-{account}", provider, model, status, currency, cost_micros, owner_kind, owner_id, account),
    )


def _draft(path: Path, draft_id: str, post_date: str) -> None:
    _execute(
        path,
        "INSERT INTO post_drafts(draft_id, state, body_ru, source_links_json, created_at, moderation_deadline_at, "
        "scheduled_post_date, owner_account_id) VALUES(?, 'awaiting_moderation', 'тело', '[]', ?, ?, ?, ?)",
        (draft_id, f"{post_date}T03:00:00", f"{post_date}T06:00:00", post_date, OWNER),
    )


def _fx(path: Path, rate: str) -> None:
    _execute(
        path,
        "INSERT INTO runtime_settings(key, value, updated_at) VALUES(?, ?, '2026-09-01T00:00:00')",
        (ops_check.FX_SETTING_KEY, rate),
    )


def _held_topic(path: Path, held_at: str) -> None:
    _execute(
        path,
        "INSERT INTO topic_briefs(account_id, topic_slug, version, state, brief_json, origin, created_at, created_by, "
        "updated_at) VALUES(?, 'housing', 1, ?, '{}', 'moderator', '2026-09-20T00:00:00', 'test', ?)",
        (OWNER, ops_check.BRIEF_PENDING, held_at),
    )
    _execute(
        path,
        "INSERT INTO policy_decisions(decision_id, created_at, account_id, topic_slug, brief_version, kind, trigger, "
        "policy_version, outcome, actor) VALUES('HELD000001', ?, ?, 'housing', 1, ?, 'query_gates', 1, ?, 'system')",
        (held_at, OWNER, ops_check.HELD_KIND, ops_check.HELD_OUTCOME),
    )


def _search_file_with_a_text(site: Path, fetched_at: datetime) -> None:
    from app.discovery.store import DiscoveryStore, url_digest

    store = DiscoveryStore.open(str(site / "data" / ops_check.SEARCH_FILE_NAME), create=True)
    assert store is not None
    store.put_text(url_digest("https://site.example.test/a"), "Полный текст статьи.", fetched_at=fetched_at)
    store.close()


def test_the_discovery_rules_are_the_applications() -> None:
    """The script repeats the application's names instead of importing `app`; these keep the copies honest."""

    from app.budget import BUDGET_FX_SETTING_KEY
    from app.config import Settings
    from app.covers import IMAGE_OWNER_DRAFT
    from app.discovery import limits
    from app.discovery import search_client as sc
    from app.discovery.brief import STATE_PENDING
    from app.discovery.policy import decisions
    from app.discovery.store import TEXT_MAX_DAYS
    from app.usage_tracking import STATUS_EMPTY, STATUS_OK

    assert set(ops_check.OPEN_OPERATION_STATES) == {sc.STATE_SUBMITTING, sc.STATE_SUBMITTED, sc.STATE_READY, sc.STATE_LATE}
    assert ops_check.SEARCH_FILE_NAME == Path(Settings.model_fields["discovery_sqlite_path"].default).name
    assert ops_check.V2_OWNER_KINDS == limits.V2_OWNER_KINDS
    assert ops_check.RUN_OWNER_KIND == limits.OWNER_KIND_RUN
    assert ops_check.DRAFT_OWNER_KIND == IMAGE_OWNER_DRAFT
    assert set(ops_check.PRICED_STATUSES) == {STATUS_OK, STATUS_EMPTY}
    assert ops_check.FX_SETTING_KEY == BUDGET_FX_SETTING_KEY
    assert ops_check.BRIEF_PENDING == STATE_PENDING
    assert (ops_check.HELD_KIND, ops_check.HELD_OUTCOME) == (decisions.KIND_QUERY_REVIEW, decisions.OUTCOME_HELD)
    assert ops_check.TEXT_MAX_AGE == timedelta(days=TEXT_MAX_DAYS)


def test_a_quiet_discovery_needs_no_attention(site: Path, readyz, capsys) -> None:
    code, output = _run(site, readyz, capsys)

    assert code == 0, output
    assert _lines(output, "OK", "discovery") == [
        "OK        discovery: no search operation open for more than an hour",
        "OK        discovery: every ledger row of v2 has a price, and every run's row names its payer",
        "OK        discovery: since 2026-09-28: 0 run(s) within 10 RUB of search and ranking, 0 issue(s) within 25 RUB",
        "OK        discovery: no topic the query gates sent back waits for the administrator for more than a day",
    ]
    assert _lines(output, "INFO", "discovery") == ["INFO      discovery: no search file beside the database"]


def test_discovery_rows_a_person_should_look_at_need_attention(site: Path, readyz, capsys) -> None:
    """Every rule of step DS-3.9 that reads the database, each by a line of codes and counts."""

    path = site / "data" / "service.sqlite3"
    _operation(path, "submitted", "2026-09-29T09:30:00")  # 2.5 h before the check
    _operation(path, "late", "2026-09-29T11:30:00")  # half an hour: not yet
    _operation(path, "closed", "2026-09-28T09:30:00")  # done: not open
    _fx(path, "90")
    _discovery_run(path, "run-today", "2026-09-29")
    _usage(path, "discovery_run", "run-today", PLATFORM, "RUB", 6_000_000)
    # A row of the run billed to its owner rather than its payer, 0.10 $ = 9 RUB at 90.
    _usage(path, "discovery_run", "run-today", OWNER, "USD", 100_000, provider="deepseek", model="deepseek-v4-flash")
    _usage(path, "query_plan", f"{OWNER}:housing:1", PLATFORM, None, None, provider="deepseek", model="deepseek-v4-flash")
    _draft(path, "draft-today", "2026-09-29")
    _usage(path, "draft", "draft-today", OWNER, "RUB", 8_000_000, provider="yandexart", model="aliceai-image-art-3.0")
    _usage(path, "surface", "surf-max:post:draft-today", OWNER, "RUB", 3_000_000, provider="deepseek", model="deepseek-v4-flash")
    _held_topic(path, "2026-09-27T10:00:00")
    _search_file_with_a_text(site, datetime(2026, 9, 21, 8, 0))

    code, output = _run(site, readyz, capsys)

    assert code == 1
    assert _lines(output, "ATTENTION", "discovery") == [
        "ATTENTION discovery: 1 search operation(s) open for more than an hour (the oldest written 2026-09-29T09:30:00 UTC); "
        "the provider keeps a result 12 hours",
        "ATTENTION discovery: 1 ledger row(s) of a run billed to someone other than the run's payer",
        "ATTENTION discovery: 1 ledger row(s) of v2 without a price (deepseek/deepseek-v4-flash 1): a rate is missing",
        "ATTENTION discovery: 1 run(s) whose search and ranking since 2026-09-28 cost over 10 RUB (the dearest 15.00 RUB)",
        "ATTENTION discovery: 1 issue(s) since 2026-09-28 cost over 25 RUB (the dearest 26.00 RUB)",
        "ATTENTION discovery: 1 topic(s) the query gates sent back (three queries stopped in a row) wait for the "
        "administrator for more than a day (the oldest since 2026-09-27T10:00:00 UTC): nothing of them is searched meanwhile",
        "ATTENTION discovery: 1 text(s) in the search file older than 7 days",
    ]
    # Codes and counts: no owner, payer, topic or address.
    for line in _lines(output, "ATTENTION", "discovery"):
        for fragment in (OWNER, PLATFORM, "housing", "site.example.test", "run-today", "draft-today"):
            assert fragment not in line


def test_the_prices_are_of_the_window_and_dollars_need_the_rate(site: Path, readyz, capsys) -> None:
    """A dear run of last week said so last week; `--since-hours` reaches back. Without the administrator's
    rate the dollars of a price are said to be left out, never guessed."""

    path = site / "data" / "service.sqlite3"
    _discovery_run(path, "run-last-week", "2026-09-24")
    _usage(path, "discovery_run", "run-last-week", PLATFORM, "RUB", 12_000_000)
    _usage(path, "discovery_run", "run-last-week", PLATFORM, "USD", 50_000, provider="deepseek", model="deepseek-v4-flash")

    code, output = _run(site, readyz, capsys)
    assert code == 0, output
    assert not _lines(output, "ATTENTION", "discovery")

    code, output = _run(site, readyz, capsys, "--since-hours", "168")
    assert code == 1
    # The run's roubles alone are over 10; its issue -- the same rows -- is within 25.
    assert _lines(output, "ATTENTION", "discovery") == [
        "ATTENTION discovery: 1 run(s) whose search and ranking since 2026-09-22 cost over 10 RUB (the dearest 12.00 RUB)",
    ]
    assert _lines(output, "INFO", "discovery")[0] == (
        "INFO      discovery: 2 price(s) since 2026-09-22 count roubles only: no USD -> RUB rate is stored (budget_fx_usd_rub)"
    )


def test_a_topic_held_for_less_than_a_day_or_decided_waits_for_nobody(site: Path, readyz, capsys) -> None:
    path = site / "data" / "service.sqlite3"
    _held_topic(path, "2026-09-29T01:00:00")

    code, output = _run(site, readyz, capsys)
    assert code == 0, output

    _execute(path, "UPDATE policy_decisions SET created_at = '2026-09-20T00:00:00'")
    _execute(path, "UPDATE topic_briefs SET state = 'active'")
    code, output = _run(site, readyz, capsys)
    assert code == 0, output


def test_the_breakers_the_threads_and_the_runs_of_readyz(site: Path, readyz, capsys) -> None:
    """What `/readyz` holds in memory: a breaker not closed for half an hour, a thread past its deadline, the runs."""

    answer = json.loads(json.dumps(HEALTHY_READYZ))
    answer["discovery"] = {
        "search": {"breakers": {"web": "half_open", "wordstat": "open"}, "open_s": {"web": 2400.0, "wordstat": 600.0}},
        "extraction": {"workers": 4, "busy": 1, "abandoned_running": 1, "abandoned_total": 3},
        "runs": {"active": 2, "day": {"ready": 3, "partial": 1, "failed": 0}, "counted_at": "2026-09-29T11:59:30"},
    }
    readyz.answer = answer

    code, output = _run(site, readyz, capsys)

    assert code == 1
    assert _lines(output, "ATTENTION", "discovery") == [
        "ATTENTION discovery: breaker web of the Search API has not closed for 40 min (more than 30): "
        "no search of the day goes out while it is open",
        "ATTENTION discovery: 1 abandoned extraction thread(s) still running (3 since the process started)",
    ]
    assert "INFO      discovery: runs: 2 active; ended in 24 h: ready 3, partial 1, failed 0 (counted 2026-09-29T11:59:30 UTC)" in (
        output.splitlines()
    )

    answer["discovery"]["runs"] = {"active": None, "day": None, "counted_at": None}
    answer["discovery"]["search"]["open_s"] = {"web": 600.0}
    answer["discovery"]["extraction"]["abandoned_running"] = 0
    code, output = _run(site, readyz, capsys)
    assert code == 0, output
    assert "INFO      discovery: runs: not counted yet by the discovery job" in output.splitlines()


def test_the_disk_names_the_search_file_and_its_wal(site: Path, readyz, capsys) -> None:
    data = site / "data"
    (data / "discovery.sqlite3").write_bytes(b"\0" * (3 * MIB))
    (data / "discovery.sqlite3-wal").write_bytes(b"\0" * MIB)

    code, output = _run(site, readyz, capsys)

    info = _lines(output, "INFO", "disk")
    assert f"INFO      disk: search file {data / 'discovery.sqlite3'} 3.0 MiB, WAL 1.0 MiB (outside the backups)" in info
    # The search file is the service's own, not a leftover beside the database.
    assert not any("other file(s) beside it" in line for line in info)
    assert code == 1  # a file that is no SQLite database: the texts cannot be read
    assert any("search file cannot be read" in line for line in _lines(output, "ATTENTION", "discovery"))
