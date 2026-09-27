"""Local shim for the operator CLI, which lives in the package.

The CLI is `app/manage_moderator.py`: the image carries only the `app` package,
so a copy here would never reach production. This file keeps the old local
command working and runs the same code:

    python -m scripts.manage_moderator hash-password   # same as below
    python -m app.manage_moderator hash-password
"""

from __future__ import annotations

from app.manage_moderator import main

if __name__ == "__main__":
    raise SystemExit(main())
