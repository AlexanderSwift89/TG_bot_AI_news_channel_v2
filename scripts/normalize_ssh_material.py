"""Write the deploy key and known_hosts so OpenSSH on the runner can load them.

GitHub's secret form drops the final newline, and a key pasted from Windows
keeps CR. OpenSSH then reports ``error in libcrypto`` and authenticates with
no identity (``Permission denied (publickey)``). The same CR in known_hosts
is ``Host key verification failed``. A secret saved as one physical line with
the two characters backslash and n is expanded the same way. A truncated key
is not repaired: ``ssh-keygen -y`` fails the step before any SSH attempt, and
the key itself is never printed.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path


def normalize_ssh_material(raw: str) -> str:
    """LF-only text with one trailing newline, from the forms a secret stores."""

    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    if "\\n" in text and "\n" not in text:
        text = text.replace("\\n", "\n")
    return text.strip("\n") + "\n"


def _write(path: Path, text: str) -> None:
    # 0600 from the start: the key must not pass through a world-readable file.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-key", required=True, type=Path)
    parser.add_argument("--known-hosts", required=True, type=Path)
    args = parser.parse_args(argv)

    key = os.environ.get("YC_SSH_PRIVATE_KEY", "")
    if not key.strip():
        print("YC_SSH_PRIVATE_KEY is empty.", file=sys.stderr)
        return 1
    _write(args.private_key, normalize_ssh_material(key))

    hosts = [
        normalize_ssh_material(os.environ.get(name, "")).rstrip("\n")
        for name in ("YC_SSH_KNOWN_HOSTS", "REG_RU_SSH_KNOWN_HOSTS")
        if os.environ.get(name, "").strip()
    ]
    _write(args.known_hosts, ("\n".join(hosts) + "\n") if hosts else "")

    check = subprocess.run(
        ["ssh-keygen", "-y", "-f", str(args.private_key)],
        capture_output=True,
        check=False,
    )
    if check.returncode != 0:
        print(
            "YC_SSH_PRIVATE_KEY is not a private key this runner's OpenSSH can load. "
            "Paste it again, including the BEGIN and END lines. "
            "A missing final newline and CR are repaired here; a truncated key is not.",
            file=sys.stderr,
        )
        sys.stderr.buffer.write(check.stderr)
        return check.returncode or 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
