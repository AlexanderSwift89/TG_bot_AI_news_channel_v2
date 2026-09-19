from __future__ import annotations

import logging

from fastapi import FastAPI

from app.config import get_settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.moderation_api import build_app
from app.runtime_scheduler import SchedulerRuntime
from app.service import AINewsService

# Until now nothing configured logging, so the only handler was whatever uvicorn
# installed for itself. That mattered: `app.http_client` warns through a logger
# when it falls back to an unverified TLS certificate, and with no handler that
# warning went nowhere. One `basicConfig` makes those visible in the container
# log without turning the service into a logging framework.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

settings = get_settings()
# Configuration that is wrong but not dangerous. `deploy-backend.sh` refuses a
# release on these through `app.preflight`, where refusing is free; here the
# process is already the only thing standing between the readers and an empty
# site, so it starts and says so instead.
for _problem in settings.production_warnings():
    logging.getLogger(__name__).warning("configuration: %s", _problem)
if settings.tls_notice():
    logging.getLogger(__name__).warning("configuration: %s", settings.tls_notice())
database = Database(settings.sqlite_path)
generator = ContentGenerator(settings=settings)
service = AINewsService(settings, database, generator)
# Surfaces can be switched on without a key outside production, where the
# hardening rule does not run. That configuration starts, serves, and then fails
# on the first credential save -- so it is reported at startup rather than
# discovered by an administrator with a bot token already typed into the form.
_storage_problem = service.surfaces.storage_problem()
if _storage_problem:
    logging.getLogger(__name__).warning("publication surfaces: %s", _storage_problem)
elif settings.surfaces_enabled:
    # Which origin publications will be addressed on. An empty
    # `PUBLIC_SITE_BASE_URL` silently means "the API origin", and that choice
    # decides which domain has to be the one verified with Dzen -- a mismatch
    # makes Dzen drop every item without saying so. Stated at startup rather
    # than left to be inferred from two settings and a fallback.
    logging.getLogger(__name__).info(
        "publication surfaces: publications will be addressed on %s",
        settings.public_base_url,
    )
app = build_app(settings=settings, service=service)


def attach_scheduler(app_obj: FastAPI, runtime: SchedulerRuntime) -> None:
    """Run `runtime` for as long as `app_obj` is serving.

    Starlette 1.4 removed `add_event_handler`; `router.on_startup` is what is
    left, and it is what the getattr-chain that used to stand here actually ended
    up using -- the other two branches were unreachable on this stack. The chain
    is gone for that reason, not because the API is stable: these lists are
    themselves deprecated in favour of `lifespan`. That migration belongs in
    `build_app`, which owns the `FastAPI(...)` call, and is deliberately not done
    here, because the test suite constructs `build_app` directly and a lifespan
    attached there would need a switch to keep the background thread out of every
    test.

    Split out of the module body so that the wiring can be asserted without
    importing `main` for its side effects; it previously had no test at all.
    """

    app_obj.state.scheduler = runtime
    app_obj.router.on_startup.append(runtime.start)
    app_obj.router.on_shutdown.append(runtime.stop)


scheduler_runtime: SchedulerRuntime | None = None
if settings.scheduler_enabled:
    scheduler_runtime = SchedulerRuntime(service=service, interval_seconds=settings.scheduler_interval_seconds)
    attach_scheduler(app, scheduler_runtime)
