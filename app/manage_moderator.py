"""Operator CLI for moderator credentials.

Two jobs, both of which the web console cannot do.

The first is generating `MODERATOR_PASSWORD_HASH`. Production refuses to start
without it, but until now nothing in the repository produced one, so the value
had to be assembled by hand from a Python one-liner.

The second arrives with the account table: once the service has bootstrapped an
account row, `.env` stops being the source of truth for credentials, and the
familiar "edit .env and restart" no longer changes anything. This CLI replaces
that habit, and is the break-glass path when a moderator loses access.

Run it against a live deployment through the container that owns the database:

    docker compose exec api python -m app.manage_moderator hash-password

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

from app.auth_passwords import (
    DEFAULT_PBKDF2_ITERATIONS,
    MIN_PBKDF2_ITERATIONS,
    describe_hash_problem,
    hash_secret,
)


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

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.handler(args))


if __name__ == "__main__":
    raise SystemExit(main())
