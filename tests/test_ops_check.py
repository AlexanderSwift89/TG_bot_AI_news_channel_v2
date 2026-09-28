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


def test_a_healthy_service_needs_no_attention(site: Path, readyz, capsys) -> None:
    code, output = _run(site, readyz, capsys)

    assert code == 0, output
    assert "ATTENTION" not in output
    for section in ("readyz", "backups", "integrity"):
        assert _lines(output, "OK", section), (section, output)
    for section in ("publication", "channels", "security", "leads"):
        assert _lines(output, "INFO", section), (section, output)
    # Every line is a finding with its level first.
    for line in output.splitlines():
        assert line.split(None, 1)[0] in {"OK", "ATTENTION", "INFO"}, line
    assert any("published 1" in line for line in _lines(output, "INFO", "channels"))
    assert any("login_failed/failure 3" in line for line in _lines(output, "INFO", "security"))
    assert any("20260929T023000Z-nightly" in line for line in _lines(output, "OK", "backups"))


def test_the_check_never_writes(site: Path, readyz, capsys) -> None:
    path = site / "data" / "service.sqlite3"
    before = hashlib.sha256(path.read_bytes()).hexdigest()

    _run(site, readyz, capsys)

    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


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
    _backup(data / "backups", "20260928T023000Z", "nightly")

    code, output = _run(tmp_path, readyz, capsys, now=MONDAY)
    assert code == 0, output
    info = _lines(output, "INFO", "publication")
    assert len(info) == 1 and "2026-09-25" in info[0]

    # A week later nothing new has gone out: now it needs attention.
    code, output = _run(tmp_path, readyz, capsys, now=MONDAY + timedelta(days=7))
    assert code == 1
    assert _lines(output, "ATTENTION", "publication")


def test_a_job_error_or_a_silent_api_needs_attention(site: Path, readyz, capsys) -> None:
    broken = json.loads(json.dumps(HEALTHY_READYZ))
    broken["jobs"]["surface_dispatch"]["last_error"] = "RuntimeError: channel down"
    readyz.answer = broken

    code, output = _run(site, readyz, capsys)
    assert code == 1
    attention = _lines(output, "ATTENTION", "readyz")
    assert len(attention) == 1 and "surface_dispatch" in attention[0] and "channel down" in attention[0]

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
