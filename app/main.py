from __future__ import annotations

import logging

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
database = Database(settings.sqlite_path)
generator = ContentGenerator(settings=settings)
service = AINewsService(settings, database, generator)
app = build_app(settings=settings, service=service)


def _register_lifecycle_handler(app_obj: object, event: str, handler: object) -> None:
    add_event_handler = getattr(app_obj, "add_event_handler", None)
    if callable(add_event_handler):
        add_event_handler(event, handler)
        return
    router = getattr(app_obj, "router", None)
    if router is None:
        raise RuntimeError("Application router is unavailable for lifecycle registration")
    if event == "startup":
        on_startup = getattr(router, "on_startup", None)
        if isinstance(on_startup, list):
            on_startup.append(handler)
            return
    elif event == "shutdown":
        on_shutdown = getattr(router, "on_shutdown", None)
        if isinstance(on_shutdown, list):
            on_shutdown.append(handler)
            return
    raise RuntimeError(f"Unsupported lifecycle event registration: {event}")

scheduler_runtime: SchedulerRuntime | None = None
if settings.scheduler_enabled:
    scheduler_runtime = SchedulerRuntime(service=service, interval_seconds=settings.scheduler_interval_seconds)
    _register_lifecycle_handler(app, "startup", scheduler_runtime.start)
    _register_lifecycle_handler(app, "shutdown", scheduler_runtime.stop)
