"""Operator CLI for moderator credentials.

Three jobs, all of which the web console cannot do.

The first is generating `MODERATOR_PASSWORD_HASH`. Production refuses to start
without it, but until now nothing in the repository produced one, so the value
had to be assembled by hand from a Python one-liner.

The second arrives with the account table: once the service has bootstrapped an
account row, `.env` stops being the source of truth for credentials, and the
familiar "edit .env and restart" no longer changes anything. `reset-password`
replaces that habit: it sets a new password on an existing account, directly in
the database, and is the break-glass path when somebody loses access.

The third is the administrator's own recovery. Everybody else can use «Забыли
пароль?» in the sign-in dialog (`moderator-password-recovery-v1`); the
administrator cannot, because their second factor is a code mailed to the same
box, and a reset by mail would leave them one factor. `reset-password` is the
only way back for them.

Run it against a live deployment through the container that owns the database:

    docker compose exec api python -m app.manage_moderator hash-password
    docker compose exec api python -m app.manage_moderator reset-password --login LOGIN

It lives in the package, not in `scripts/`, because the image ships only what
the package installs (`Dockerfile` copies `app/`, `pyproject.toml` packages
`app*`): kept under `scripts/`, the break-glass path was documented but absent
in production. `scripts/manage_moderator.py` stays as a shim for local habit.

A secret is never taken from `argv` -- the command line is visible in `ps` and
lands in shell history. Passwords are read from a TTY prompt, or from stdin when
the command is piped.
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from app.auth_accounts import (
    STATUS_ACTIVE,
    AccountError,
    mask_email,
    normalize_login,
    validate_new_password,
)
from app.auth_challenges import NOTICE_PASSWORD_RESET_BY_OPERATOR, send_credentials_changed_notice
from app.auth_passwords import (
    DEFAULT_PBKDF2_ITERATIONS,
    MIN_PBKDF2_ITERATIONS,
    describe_hash_problem,
    hash_secret,
)
from app.config import Settings
from app.db import Database
from app.email_sender import resolve_email_sender
from app.password_reset import apply_new_password
from app.security_audit import EVENT_PASSWORD_RESET_BY_OPERATOR, OUTCOME_SUCCESS, record_event


def read_secret(prompt: str, confirm_prompt: str | None = None) -> str:
    """Read a secret from the terminal, or from stdin when it is piped in."""

    if not sys.stdin.isatty():
        secret = sys.stdin.readline().rstrip("\n")
        if not secret:
            raise SystemExit("no password received on stdin")
        return secret
    secret = getpass.getpass(prompt)
    if not secret:
        raise SystemExit("password must not be empty")
    if confirm_prompt is not None and getpass.getpass(confirm_prompt) != secret:
        raise SystemExit("passwords do not match")
    return secret


def cmd_hash_password(args: argparse.Namespace) -> int:
    password = read_secret("Password: ", "Repeat password: ")
    encoded = hash_secret(password, iterations=args.iterations)
    problem = describe_hash_problem(encoded)
    if problem is not None:  # pragma: no cover - defensive
        raise SystemExit(f"generated hash is invalid: {problem}")
    print(encoded)
    return 0


def cmd_reset_password(args: argparse.Namespace) -> int:
    """Set a new password on an existing account, the way a reset by link does.

    The same rule as every other new password, the same doors closed behind
    it: every session ends, every live code is retired, linked external
    identities and Yandex handshakes in flight are removed
    (`app.password_reset.apply_new_password`). Status,
    role and address are never touched -- this recovers access, it does not
    grant it.

    It never creates the database and never runs the schema: the service owns
    both, and a mistyped path must not leave an empty database behind. It runs
    next to the live service -- WAL and `busy_timeout` let both write.
    """

    settings = Settings()
    path = args.database or settings.sqlite_path
    if path == ":memory:" or not Path(path).is_file():
        raise SystemExit(f"database not found: {path} (this command never creates one)")
    db = Database(path)
    try:
        login = normalize_login(args.login)
    except AccountError as exc:
        raise SystemExit(str(exc)) from exc
    account = db.find_account_by_login(login)
    if account is None:
        raise SystemExit(f"no account with the login {login!r}")

    password = read_secret("New password: ", "Repeat new password: ")
    try:
        validate_new_password(password, identity=(str(account["login"]), account["email"]))
    except AccountError as exc:
        raise SystemExit(f"password refused: {exc}") from exc

    applied = apply_new_password(
        db,
        account,
        password,
        actor="operator",
        reason="password_reset_by_operator",
    )
    record_event(
        db,
        EVENT_PASSWORD_RESET_BY_OPERATOR,
        OUTCOME_SUCCESS,
        account_id=str(account["account_id"]),
        login_attempted=login,
        auth_method="cli",
        payload={
            "revoked_sessions": applied.revoked_sessions,
            "unlinked_identities": len(applied.unlinked_providers),
        },
    )
    email = str(account["email"] or "")
    # After the database writes, so a mail outage cannot stop a recovery.
    if not args.no_notify and email:
        send_credentials_changed_notice(
            resolve_email_sender(settings), email, NOTICE_PASSWORD_RESET_BY_OPERATOR
        )

    print(
        f"password reset for {login} ({mask_email(email) or 'no address'}): "
        f"{applied.revoked_sessions} session(s) ended, "
        f"{len(applied.unlinked_providers)} external identit(y/ies) unlinked"
    )
    if account["status"] != STATUS_ACTIVE:
        print(
            f"warning: the account is {account['status']}; its status, role and address "
            "were not changed, so it still cannot sign in",
            file=sys.stderr,
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="manage_moderator",
        description="Manage moderator credentials outside the web console.",
    )
    subcommands = parser.add_subparsers(dest="command", required=True)

    hash_password = subcommands.add_parser(
        "hash-password",
        help="print a PBKDF2 hash for MODERATOR_PASSWORD_HASH",
    )
    hash_password.add_argument(
        "--iterations",
        type=int,
        default=DEFAULT_PBKDF2_ITERATIONS,
        help=f"PBKDF2 iterations (minimum {MIN_PBKDF2_ITERATIONS}, default {DEFAULT_PBKDF2_ITERATIONS})",
    )
    hash_password.set_defaults(handler=cmd_hash_password)

    reset_password = subcommands.add_parser(
        "reset-password",
        help="set a new password on an existing account (the administrator's only recovery)",
        description=(
            "Set a new password on an existing account, read from the terminal or stdin. "
            "Ends every session, retires every live code, unlinks external identities, "
            "journals the reset and mails a notice to the account's address."
        ),
    )
    reset_password.add_argument("--login", required=True, help="the account's login")
    reset_password.add_argument(
        "--database",
        default=None,
        help="the service's SQLite file (default: SQLITE_PATH); never created",
    )
    reset_password.add_argument(
        "--no-notify",
        action="store_true",
        help="do not mail the notice to the account's address",
    )
    reset_password.set_defaults(handler=cmd_reset_password)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.handler(args))


if __name__ == "__main__":
    raise SystemExit(main())
