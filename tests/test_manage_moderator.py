"""`python -m app.manage_moderator reset-password` (`moderator-password-recovery-v1`).

The operator's recovery path, and the only one for the administrator: a reset by
mail would reduce the administrator's two factors to one mailbox. It runs in
the `api` container next to the live service, against the database file the
service owns -- so it never creates one and never touches the schema.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from app import manage_moderator as cli
from app.auth_accounts import ROLE_ADMIN, ROLE_MODERATOR, STATUS_DISABLED
from app.auth_passwords import hash_password, verify_password
from app.db import Database
from app.email_sender import LocalEmailSender
from app.security_audit import EVENT_IDENTITY_UNLINKED, EVENT_PASSWORD_RESET_BY_OPERATOR
from app.time_utils import utc_now_naive

LOGIN = "reader.one"
ADDRESS = "reader.one@example.com"
OLD_PASSWORD = "the-password-they-forgot"
NEW_PASSWORD = "violet tram rides on friday"
FAR_FUTURE = "2999-01-01T00:00:00"


@pytest.fixture()
def database(tmp_path: Path) -> Path:
    path = tmp_path / "service.sqlite3"
    db = Database(str(path))
    db.init_schema()
    return path


def _seed(path: Path, *, role: str = ROLE_MODERATOR, status: str = "active") -> Database:
    db = Database(str(path))
    db.insert_account(
        "acc-1",
        LOGIN,
        role,
        hash_password(OLD_PASSWORD),
        email=ADDRESS,
        email_verified_at=utc_now_naive().isoformat(),
        status=status,
    )
    db.insert_session("sess-1", "acc-1", FAR_FUTURE, "password")
    db.insert_challenge("ch-1", "login_2fa", "acc-1", ADDRESS, "code-hash", FAR_FUTURE, 5)
    db.insert_identity("acc-1", "yandex", "yandex-subject-1", login_hint="reader-yandex")
    return db


@pytest.fixture()
def outbox(monkeypatch) -> LocalEmailSender:
    sender = LocalEmailSender()
    monkeypatch.setattr(cli, "resolve_email_sender", lambda _settings: sender)
    return sender


def _pipe(monkeypatch, secret: str) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(secret + "\n"))


def _run(path: Path, *extra: str) -> int:
    return cli.main(["reset-password", "--login", LOGIN, "--database", str(path), *extra])


def test_a_piped_password_resets_the_account_and_closes_every_door(
    database, monkeypatch, outbox, capsys
) -> None:
    db = _seed(database)
    _pipe(monkeypatch, NEW_PASSWORD)

    assert _run(database) == 0

    account = db.find_account("acc-1")
    assert verify_password(NEW_PASSWORD, account["password_hash"])
    assert account["password_changed_at"] is not None
    assert db.load_active_session("sess-1", utc_now_naive().isoformat()) is None, "sessions end"
    assert db.find_challenge("ch-1")["consumed_at"] is not None, "live codes are retired"
    assert db.list_identities("acc-1") == [], "a linked Yandex ID is no way back in"

    rows, total = db.list_security_events(limit=5, event_type=EVENT_PASSWORD_RESET_BY_OPERATOR)
    assert total == 1
    assert rows[0]["account_id"] == "acc-1"
    assert rows[0]["auth_method"] == "cli"
    assert json.loads(rows[0]["payload_json"]) == {"revoked_sessions": 1, "unlinked_identities": 1}
    assert all(NEW_PASSWORD not in str(rows[0][column]) for column in rows[0].keys())
    unlinked, _ = db.list_security_events(limit=5, event_type=EVENT_IDENTITY_UNLINKED)
    assert [row["reason"] for row in unlinked] == ["password_reset_by_operator"]

    assert [message.to for message in outbox.sent] == [ADDRESS], "the owner is told"
    assert "оператор" in outbox.sent[0].body
    # The local test sender prints the mail too; the command's own line is the last.
    summary = capsys.readouterr().out.strip().splitlines()[-1]
    assert summary.startswith(f"password reset for {LOGIN} (r***@example.com)")
    assert ADDRESS not in summary, "the address is masked on the operator's screen too"


def test_a_yandex_link_parked_before_the_reset_does_not_survive_it(database, monkeypatch, outbox) -> None:
    # An intruder who started linking their own Yandex ID while holding a
    # session leaves a handshake behind; its callback must find nothing.
    db = _seed(database)
    db.insert_oauth_state(
        state="parked-link",
        provider="yandex",
        mode="link",
        code_verifier="the-intruders-verifier",
        redirect_to="https://ainewsdesk.example",
        expires_at=FAR_FUTURE,
        account_id="acc-1",
    )
    _pipe(monkeypatch, NEW_PASSWORD)

    assert _run(database) == 0

    assert db.take_oauth_state("parked-link", utc_now_naive().isoformat()) is None
    assert db.list_identities("acc-1") == []


def test_the_administrator_recovers_this_way(database, monkeypatch, outbox) -> None:
    db = _seed(database, role=ROLE_ADMIN)
    _pipe(monkeypatch, NEW_PASSWORD)

    assert _run(database) == 0
    assert verify_password(NEW_PASSWORD, db.find_account("acc-1")["password_hash"])


@pytest.mark.parametrize("secret", ["short", "reader.one-forever-and-ever", "passwordpassword"])
def test_a_refused_password_changes_nothing(database, monkeypatch, outbox, secret) -> None:
    db = _seed(database)
    _pipe(monkeypatch, secret)

    with pytest.raises(SystemExit) as exited:
        _run(database)

    assert exited.value.code not in (0, None)
    assert verify_password(OLD_PASSWORD, db.find_account("acc-1")["password_hash"])
    assert db.load_active_session("sess-1", utc_now_naive().isoformat()) is not None
    assert outbox.sent == []


def test_an_unknown_login_exits(database, monkeypatch, outbox) -> None:
    _seed(database)
    _pipe(monkeypatch, NEW_PASSWORD)

    with pytest.raises(SystemExit) as exited:
        cli.main(["reset-password", "--login", "nobody.here", "--database", str(database)])

    assert exited.value.code not in (0, None)


def test_a_missing_database_is_not_created(tmp_path, monkeypatch, outbox) -> None:
    missing = tmp_path / "nowhere" / "service.sqlite3"
    _pipe(monkeypatch, NEW_PASSWORD)

    with pytest.raises(SystemExit) as exited:
        cli.main(["reset-password", "--login", LOGIN, "--database", str(missing)])

    assert exited.value.code not in (0, None)
    assert not missing.exists()


def test_the_command_takes_no_password_argument() -> None:
    parser = cli.build_parser()
    subcommands = next(action for action in parser._actions if action.dest == "command")
    reset = subcommands.choices["reset-password"]

    options = [option for action in reset._actions for option in action.option_strings]
    assert "--login" in options
    assert not [option for option in options if "pass" in option], "argv is visible in ps and history"


def test_no_notify_sends_nothing(database, monkeypatch, outbox) -> None:
    _seed(database)
    _pipe(monkeypatch, NEW_PASSWORD)

    assert _run(database, "--no-notify") == 0
    assert outbox.sent == []


def test_a_disabled_account_is_reset_but_stays_disabled(database, monkeypatch, outbox, capsys) -> None:
    db = _seed(database, status=STATUS_DISABLED)
    _pipe(monkeypatch, NEW_PASSWORD)

    assert _run(database) == 0

    account = db.find_account("acc-1")
    assert verify_password(NEW_PASSWORD, account["password_hash"])
    assert account["status"] == STATUS_DISABLED, "status, role and address are never touched"
    assert "disabled" in capsys.readouterr().err
