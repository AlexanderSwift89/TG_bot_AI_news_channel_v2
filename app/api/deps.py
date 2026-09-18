"""Access to the application's collaborators from a router module.

`build_app()` closes over `settings` and `service`, which is why every route had
to live inside it. A router in its own module cannot close over anything, so the
two are put on `app.state` at build time and read back through these
dependencies.

Deliberately thin: they exist so a router can be moved without changing what it
does. Anything cleverer -- caching, per-request construction -- would make the
move itself the thing under review.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import Request

from app.api.serializers import Serializers
from app.config import Settings
from app.service import AINewsService


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_service(request: Request) -> AINewsService:
    return request.app.state.service


def get_static_dir(request: Request) -> Path:
    return request.app.state.static_dir


def get_web_ui_path(request: Request) -> Path:
    return request.app.state.web_ui_path


def get_serializers(request: Request) -> Serializers:
    return request.app.state.serializers


def get_scheduler_marks(request: Request) -> dict[str, dict[str, object]]:
    """Marks of the background jobs, or `{}` when no scheduler is attached (tests, a one-off run)."""
    runtime = getattr(request.app.state, "scheduler", None)
    return runtime.marks() if runtime is not None else {}
