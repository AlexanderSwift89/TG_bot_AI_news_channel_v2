"""Sealed storage for the credentials of a publication surface.

A bot token is not like the other secrets this service holds. `SESSION_SECRET`
and `MODERATOR_PASSWORD_HASH` arrive from the environment and stay there;
surface credentials are typed into the console by a human and therefore have to
be written down somewhere the process can read them back. That somewhere is
SQLite -- which `deploy/deploy-backend.sh` copies to a second file on the same
disk fourteen times over, and which an operator pulls off the machine whenever
something needs looking at.

So the row cannot hold the token. It holds AES-GCM ciphertext, and the key lives
in `SURFACE_SECRET_KEY`, next to the other environment secrets and never in the
database. Losing the key loses the credentials, which is the intended failure:
the recovery is to type them in again, not to read them out of a backup.

The key is deliberately not `SESSION_SECRET`. Rotating a session secret signs
everyone out and is therefore cheap and expected; rotating this one destroys
stored credentials. Two different costs must not share one value.
"""

from __future__ import annotations

import base64
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# AES-GCM's standard nonce width. 12 bytes is the size the construction is
# defined for; anything else is silently re-hashed by the implementation.
_NONCE_BYTES = 12

# AES-256 needs 32 bytes of key. The setting carries them base64-encoded because
# an .env file is a text file and a raw key is not text.
KEY_BYTES = 32


class SurfaceSecretError(RuntimeError):
    """The key is missing, malformed, or does not open this ciphertext."""


def generate_key() -> str:
    """A fresh base64 key, for the operator to paste into `.env`.

    Exposed so the deployment guide can tell an operator to run one command
    rather than describe how to produce 32 random bytes in a shell.
    """

    return base64.b64encode(os.urandom(KEY_BYTES)).decode("ascii")


def key_problem(key_material: str) -> str:
    """Why this key cannot seal anything, or `""` when it can.

    Asked before a credential is typed rather than after. Without it the first
    sign that storage is unusable is a failed save -- with the operator's token
    already in a form field, and the reason only in the server log.
    """

    try:
        _load_key(key_material)
    except SurfaceSecretError as exc:
        return str(exc)
    return ""


def _load_key(key_material: str) -> bytes:
    if not key_material:
        raise SurfaceSecretError(
            "SURFACE_SECRET_KEY is not set: publication surfaces cannot store credentials"
        )
    try:
        key = base64.b64decode(key_material, validate=True)
    except Exception as exc:  # noqa: BLE001 - the reason is reported, not the type
        raise SurfaceSecretError("SURFACE_SECRET_KEY is not valid base64") from exc
    if len(key) != KEY_BYTES:
        raise SurfaceSecretError(
            f"SURFACE_SECRET_KEY must decode to {KEY_BYTES} bytes, got {len(key)}"
        )
    return key


def _associated_data(surface_id: str, kind: str) -> bytes:
    """Binds a ciphertext to the row it belongs to.

    Without it, a ciphertext copied from one `surface_accounts` row into another
    would decrypt cleanly, and a Telegram token could be made to answer as the
    Dzen credentials of a different surface. With it, that swap fails to
    authenticate instead of succeeding quietly.
    """

    return f"{kind}:{surface_id}".encode("utf-8")


def seal(secrets: dict[str, str], *, key_material: str, surface_id: str, kind: str) -> bytes:
    """Encrypt a credential mapping for storage in `surface_accounts`."""

    key = _load_key(key_material)
    nonce = os.urandom(_NONCE_BYTES)
    payload = json.dumps(secrets, ensure_ascii=False, sort_keys=True).encode("utf-8")
    sealed = AESGCM(key).encrypt(nonce, payload, _associated_data(surface_id, kind))
    return nonce + sealed


def unseal(blob: bytes, *, key_material: str, surface_id: str, kind: str) -> dict[str, str]:
    """Read a credential mapping back, or say precisely why it cannot be read."""

    key = _load_key(key_material)
    if not blob or len(blob) <= _NONCE_BYTES:
        raise SurfaceSecretError("stored credentials are truncated")
    nonce, sealed = blob[:_NONCE_BYTES], blob[_NONCE_BYTES:]
    try:
        payload = AESGCM(key).decrypt(nonce, sealed, _associated_data(surface_id, kind))
    except InvalidTag as exc:
        # One message for two causes on purpose: a rotated key and a tampered row
        # are indistinguishable here, and guessing between them in the log would
        # be a guess presented as a fact.
        raise SurfaceSecretError(
            "stored credentials cannot be decrypted: SURFACE_SECRET_KEY changed, "
            "or the row does not belong to this surface"
        ) from exc
    parsed = json.loads(payload.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise SurfaceSecretError("stored credentials are not a JSON object")
    return {str(key_name): str(value) for key_name, value in parsed.items()}


def _main() -> None:
    """`python -m app.surface_secrets` -- print a key to paste into `.env`.

    An entry point rather than a line in the documentation because the
    documented alternative was a `python -c` one-liner, and a one-liner that
    imports `app` picks up whichever copy of the package is first on the path.
    A stale one installed in site-packages has no `surface_secrets` at all, so
    the instruction failed with an import error on exactly the machines where
    the operator is least able to tell why.
    """

    print(generate_key())


def secret_hint(value: str) -> str:
    """What the console is allowed to show of a credential it must never return.

    Four trailing characters is enough for a human to tell "the token I pasted"
    from "some other token", and far short of enough to reconstruct one. Short
    values reveal nothing at all rather than most of themselves.
    """

    if not value:
        return ""
    if len(value) <= 8:
        return "*" * len(value)
    return f"...{value[-4:]}"


if __name__ == "__main__":  # pragma: no cover - exercised as a command
    _main()
