"""Write the deploy key and known_hosts so OpenSSH on the runner can load them.

GitHub's secret form drops the final newline, and a key pasted from Windows
keeps CR. OpenSSH then reports ``error in libcrypto`` and authenticates with
no identity (``Permission denied (publickey)``). The same CR in known_hosts
is ``Host key verification failed``. A secret saved as one physical line, with
the two characters backslash and n, or wrapped in quotes, is expanded the
same way.

A key that does parse can still be refused. OpenSSH says ``incorrect
passphrase`` both when the key is encrypted and when the body is truncated:
the check integers no longer match, and that error is reused. The deploy of
2026-10-16 19:58 failed on the second form of that message after the newline
repair had already made the PEM parse. This script reads the OpenSSH cipher
name and treats the two cases differently. An encrypted key is unlocked with
``YC_SSH_KEY_PASSPHRASE`` when that secret is set; a truncated key is not
repaired. ``ssh-keygen -y`` fails the step before any SSH attempt, and the
key itself is never printed.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import os
import re
import subprocess
import sys
from pathlib import Path

_OPENSSH_MAGIC = b"openssh-key-v1\x00"
_PEM_RE = re.compile(
    r"-----BEGIN ([A-Z0-9 ]+)-----(.*)-----END \1-----",
    re.DOTALL,
)


def normalize_ssh_material(raw: str) -> str:
    """LF-only text with one trailing newline, from the forms a secret stores."""

    text = raw.replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
        text = text[1:-1].strip()
    # Base64 has no backslash, so this cannot rewrite a real key or host line.
    text = text.replace("\\n", "\n")
    text = "\n".join(line.rstrip(" \t") for line in text.split("\n"))
    text = _reflow_single_line_pem(text)
    return text.strip("\n") + "\n"


def private_key_protection(text: str) -> str:
    """``encrypted``, ``unencrypted``, or ``unrecognized``.

    ``unrecognized`` is a PEM this parser does not classify (or not a key).
    The caller then asks ``ssh-keygen``, which is the authority.
    """

    if "BEGIN ENCRYPTED PRIVATE KEY" in text or "Proc-Type: 4,ENCRYPTED" in text:
        return "encrypted"
    cipher = _openssh_cipher(text)
    if cipher is None:
        return "unrecognized"
    if cipher == "none":
        return "unencrypted"
    return "encrypted"


def _reflow_single_line_pem(text: str) -> str:
    match = _PEM_RE.fullmatch(text.strip("\n"))
    if match is None or "\n" in match.group(2):
        return text
    payload = "".join(match.group(2).split())
    wrapped = "\n".join(payload[i : i + 70] for i in range(0, len(payload), 70))
    kind = match.group(1)
    return f"-----BEGIN {kind}-----\n{wrapped}\n-----END {kind}-----\n"


def _openssh_cipher(text: str) -> str | None:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 3:
        return None
    if lines[0] != "-----BEGIN OPENSSH PRIVATE KEY-----":
        return None
    if lines[-1] != "-----END OPENSSH PRIVATE KEY-----":
        return None
    try:
        blob = base64.b64decode("".join(lines[1:-1]))
    except binascii.Error:
        return None
    if not blob.startswith(_OPENSSH_MAGIC):
        return None
    try:
        cipher, _offset = _read_ssh_string(blob, len(_OPENSSH_MAGIC))
    except (ValueError, UnicodeError):
        return None
    return cipher


def _read_ssh_string(blob: bytes, offset: int) -> tuple[str, int]:
    if offset + 4 > len(blob):
        raise ValueError
    length = int.from_bytes(blob[offset : offset + 4], "big")
    offset += 4
    if length > len(blob) - offset:
        raise ValueError
    return blob[offset : offset + length].decode("ascii"), offset + length


def _write(path: Path, text: str) -> None:
    # 0600 from the start: the key must not pass through a world-readable file.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _ssh_keygen(args: list[str]) -> subprocess.CompletedProcess[bytes]:
    # stdin is closed. Without that, ssh-keygen asks "Enter passphrase:" on a
    # pipe and reports the empty read as a wrong passphrase (2026-10-16).
    return subprocess.run(
        ["ssh-keygen", *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
    )


def _unlock(path: Path, passphrase: str) -> subprocess.CompletedProcess[bytes]:
    return _ssh_keygen(["-p", "-f", str(path), "-P", passphrase, "-N", ""])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-key", required=True, type=Path)
    parser.add_argument("--known-hosts", required=True, type=Path)
    args = parser.parse_args(argv)

    key = os.environ.get("YC_SSH_PRIVATE_KEY", "")
    if not key.strip():
        print("YC_SSH_PRIVATE_KEY is empty.", file=sys.stderr)
        return 1
    normalized = normalize_ssh_material(key)
    _write(args.private_key, normalized)

    hosts = [
        normalize_ssh_material(os.environ.get(name, "")).rstrip("\n")
        for name in ("YC_SSH_KNOWN_HOSTS", "REG_RU_SSH_KNOWN_HOSTS")
        if os.environ.get(name, "").strip()
    ]
    _write(args.known_hosts, ("\n".join(hosts) + "\n") if hosts else "")

    passphrase = os.environ.get("YC_SSH_KEY_PASSPHRASE", "").strip("\r\n")
    if private_key_protection(normalized) == "encrypted":
        if not passphrase:
            print(
                "YC_SSH_PRIVATE_KEY is encrypted. The runner cannot ask for a "
                "passphrase. Remove it with `ssh-keygen -p -N \"\"` and paste "
                "the key again, or set the production secret YC_SSH_KEY_PASSPHRASE.",
                file=sys.stderr,
            )
            return 1
        unlocked = _unlock(args.private_key, passphrase)
        if unlocked.returncode != 0:
            print(
                "YC_SSH_PRIVATE_KEY is encrypted and YC_SSH_KEY_PASSPHRASE did not unlock it.",
                file=sys.stderr,
            )
            sys.stderr.buffer.write(unlocked.stderr)
            return unlocked.returncode or 1

    check = _ssh_keygen(["-y", "-P", "", "-f", str(args.private_key)])
    if check.returncode != 0:
        print(
            "YC_SSH_PRIVATE_KEY is not a private key this runner's OpenSSH can load. "
            "Paste the whole file again, including the BEGIN and END lines. "
            "A missing final newline, CR, quotes, and a one-line key are repaired "
            "here; a truncated key is not.",
            file=sys.stderr,
        )
        sys.stderr.buffer.write(check.stderr)
        return check.returncode or 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
