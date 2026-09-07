"""Check a release against the deployed configuration before it takes over.

`app/main.py` builds `Settings`, the database and the service at import time, so
a configuration the new release does not accept is not a startup error that gets
logged and retried -- it is a process that dies before uvicorn binds a socket.
From the outside that is indistinguishable from a slow boot: the container is
running, `/healthz` never answers, and after the healthcheck retries are spent
the deployment fails with `container signal-desk-api-1 is unhealthy` and not one
word about the actual cause.

That is what a release did in production. The cause was invisible because the
old container had already been replaced by then, and the deploy script never got
as far as reading the new container's log.

This module is the check that belongs *before* the swap. `deploy-backend.sh`
runs it as a one-off container from the image being deployed, against the same
`.env` the real container gets, while the current release keeps serving. A
release whose configuration is unacceptable is refused with the reason printed,
and nothing on the server has changed yet.

It deliberately touches nothing else: no database, no schema, no network. Only
the question "would this image start on this configuration".
"""

from __future__ import annotations

import sys

from pydantic import ValidationError

from app.config import Settings


def _describe(item: dict) -> str:
    """One readable line out of one pydantic error.

    Two things get in the way of reading these on a deploy log. `msg` carries a
    `Value error, ` prefix that says only that pydantic raised, and `loc` is
    empty for a `model_validator`, which is where every production rule lives --
    so the naive `f"{loc}: {msg}"` renders as `: Value error, ...`. A rule that
    already names its field needs no prefix; a field-level error does.
    """

    message = str(item.get("msg", "")).removeprefix("Value error, ")
    field = ".".join(str(part) for part in item.get("loc", ()))
    return f"{field}: {message}" if field else message


def check() -> list[str]:
    """Return the reasons this configuration is not fit to deploy.

    An empty list means the image would start and run as intended. Raises
    nothing: a `ValidationError` is turned into the messages pydantic put in it,
    because the caller is a shell script and a traceback is not an answer.
    """

    try:
        settings = Settings()
    except ValidationError as error:
        return [_describe(item) for item in error.errors()]
    # Not fatal at runtime -- see `Settings.production_warnings` -- but a
    # deployment is exactly the moment to refuse them, because refusing costs
    # nothing here: the running release is still serving.
    return settings.production_warnings()


def main() -> int:
    problems = check()
    if not problems:
        print("preflight: configuration accepted")
        return 0
    print("preflight: configuration rejected", file=sys.stderr)
    for problem in problems:
        print(f"  - {problem}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
