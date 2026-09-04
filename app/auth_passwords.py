"""One password/code KDF for the whole service.

Before this module the PBKDF2 format lived in two places that had to agree by
hand: the verifier in `app.moderation_api` and the format check in
`Settings.validate_moderator_password_hash`. They are the same rule -- what a
stored credential looks like -- so they are one rule here, and both call sites
import it.

Confirmation codes go through the same functions as passwords. A six-digit code
has a tiny keyspace, so its strength comes entirely from the attempt ceiling and
the TTL enforced above this layer; the iteration count is not what protects it,
and lowering it here to "save time on a short secret" would only weaken the
password path that shares the code.
"""

from __future__ import annotations

import hashlib
import secrets
from functools import lru_cache

# The encoded form is `algorithm$iterations$salt$hexdigest`. It is written into
# `.env` by operators and into the database by the service, so the separator and
# the field order are a compatibility contract, not an implementation detail.
PBKDF2_ALGORITHM = "pbkdf2_sha256"
HASH_FIELD_SEPARATOR = "$"

# `MIN_PBKDF2_ITERATIONS` is the floor a *stored* hash must clear to be accepted,
# including one an operator generated years ago. `DEFAULT_PBKDF2_ITERATIONS` is
# what this service mints today, and may rise without invalidating old hashes.
MIN_PBKDF2_ITERATIONS = 100_000
DEFAULT_PBKDF2_ITERATIONS = 240_000

DIGEST_HEX_LENGTH = 64
_SALT_BYTES = 16
_HEX_ALPHABET = frozenset("0123456789abcdef")

DEFAULT_CODE_LENGTH = 6


def hash_secret(
    secret: str,
    *,
    iterations: int = DEFAULT_PBKDF2_ITERATIONS,
    salt: str | None = None,
) -> str:
    """Encode `secret` as `pbkdf2_sha256$iterations$salt$hexdigest`.

    `salt` is a parameter only so tests can pin a value; production always takes
    the random default.
    """

    if iterations < MIN_PBKDF2_ITERATIONS:
        raise ValueError(f"iterations must be at least {MIN_PBKDF2_ITERATIONS}")
    resolved_salt = salt if salt is not None else secrets.token_hex(_SALT_BYTES)
    if not resolved_salt or HASH_FIELD_SEPARATOR in resolved_salt:
        raise ValueError("salt must be non-empty and must not contain '$'")
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        secret.encode("utf-8"),
        resolved_salt.encode("utf-8"),
        iterations,
    ).hex()
    return HASH_FIELD_SEPARATOR.join(
        (PBKDF2_ALGORITHM, str(iterations), resolved_salt, digest)
    )


def verify_secret(secret: str, encoded_hash: str) -> bool:
    """Constant-time check of `secret` against a stored hash.

    A malformed or under-iterated hash is a failed verification rather than an
    exception: this runs on the login path, where a hand-edited database row must
    deny access instead of turning into a 500.
    """

    try:
        algorithm, iterations_raw, salt, expected = encoded_hash.split(HASH_FIELD_SEPARATOR, 3)
        iterations = int(iterations_raw)
    except (AttributeError, TypeError, ValueError):
        return False
    if algorithm != PBKDF2_ALGORITHM or iterations < MIN_PBKDF2_ITERATIONS or not salt:
        return False
    derived = hashlib.pbkdf2_hmac(
        "sha256",
        secret.encode("utf-8"),
        salt.encode("utf-8"),
        iterations,
    ).hex()
    return secrets.compare_digest(derived, expected)


def describe_hash_problem(encoded_hash: str) -> str | None:
    """Explain why `encoded_hash` is unusable, or return `None` when it is fine.

    Separate from `verify_secret` because the two answer different questions at
    different times: this one runs at startup against a value an operator typed
    and must say what is wrong with it, while the verifier runs per request and
    must only ever say yes or no.
    """

    try:
        algorithm, iterations_raw, salt, digest = encoded_hash.split(HASH_FIELD_SEPARATOR, 3)
    except (AttributeError, ValueError):
        return "expected the format algorithm$iterations$salt$hexdigest"
    try:
        iterations = int(iterations_raw)
    except ValueError:
        return "iterations must be an integer"
    if algorithm != PBKDF2_ALGORITHM:
        return f"algorithm must be {PBKDF2_ALGORITHM}"
    if iterations < MIN_PBKDF2_ITERATIONS:
        return f"iterations must be at least {MIN_PBKDF2_ITERATIONS}"
    if not salt:
        return "salt must not be empty"
    if len(digest) != DIGEST_HEX_LENGTH or not set(digest.lower()) <= _HEX_ALPHABET:
        return f"digest must be {DIGEST_HEX_LENGTH} hexadecimal characters"
    return None


# Passwords and codes share one implementation; the named wrappers exist so a
# call site says which of the two it is dealing with.
def hash_password(password: str, *, iterations: int = DEFAULT_PBKDF2_ITERATIONS) -> str:
    return hash_secret(password, iterations=iterations)


def verify_password(password: str, encoded_hash: str) -> bool:
    return verify_secret(password, encoded_hash)


def hash_code(code: str, *, iterations: int = DEFAULT_PBKDF2_ITERATIONS) -> str:
    return hash_secret(code, iterations=iterations)


def verify_code(code: str, encoded_hash: str) -> bool:
    return verify_secret(code, encoded_hash)


def generate_code(length: int = DEFAULT_CODE_LENGTH) -> str:
    """A zero-padded decimal code drawn uniformly from the full `length` range.

    `randbelow` over `10**length` keeps `000000` as likely as any other value;
    rejecting leading zeros would shrink the space and leak that fact.
    """

    if length < 1:
        raise ValueError("length must be positive")
    return str(secrets.randbelow(10**length)).zfill(length)


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    return hash_secret(secrets.token_urlsafe(32))


def burn_password_comparison() -> None:
    """Spend a verification's worth of time when there is no account to check.

    Without this, "unknown login" answers measurably faster than "known login,
    wrong password", which enumerates valid logins. It equalises the gross
    difference -- one PBKDF2 against none -- not the exact cost, since a stored
    hash may carry a different iteration count than the one minted here.
    """

    verify_secret("password-that-never-matches", _dummy_hash())
