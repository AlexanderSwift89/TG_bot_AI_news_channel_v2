"""Publication surfaces: the destinations a post can reach besides the website.

`build_publisher` is the one place that turns a stored `surface_accounts` row
into something that can publish. Everything else in the service works against
`SurfacePublisher` and never imports an adapter by name, which is what keeps the
scheduler free of `if kind == "telegram"`.
"""

from __future__ import annotations

from app.surfaces.base import (
    DZEN_SPEC,
    MAX_SPEC,
    SITE_SURFACE_ID,
    SURFACE_KINDS,
    TELEGRAM_SPEC,
    CredentialCheck,
    PublicationReceipt,
    RenderedPost,
    SurfaceError,
    SurfaceField,
    SurfaceKindSpec,
    SurfacePayload,
    SurfacePublisher,
    TransientSurfaceError,
    ensure_retract_window,
    spec_for,
)
from app.surfaces.dzen import DzenPublisher
from app.surfaces.local import LocalPublisher
from app.surfaces.max import MaxPublisher
from app.surfaces.telegram import TelegramPublisher

__all__ = [
    "DZEN_SPEC",
    "MAX_SPEC",
    "SITE_SURFACE_ID",
    "SURFACE_KINDS",
    "TELEGRAM_SPEC",
    "CredentialCheck",
    "DzenPublisher",
    "LocalPublisher",
    "MaxPublisher",
    "PublicationReceipt",
    "RenderedPost",
    "SurfaceError",
    "SurfaceField",
    "SurfaceKindSpec",
    "SurfacePayload",
    "SurfacePublisher",
    "TelegramPublisher",
    "TransientSurfaceError",
    "build_publisher",
    "ensure_retract_window",
    "spec_for",
]


def build_publisher(
    kind: str,
    *,
    secrets: dict[str, str],
    config: dict[str, str],
) -> SurfacePublisher:
    """The adapter for a stored surface account.

    `local` is accepted alongside the real kinds so a developer can exercise the
    whole publication path without credentials -- the same escape hatch the
    content and image providers have.
    """

    if kind == "telegram":
        return TelegramPublisher(secrets=secrets, config=config)
    if kind == "dzen":
        return DzenPublisher(secrets=secrets, config=config)
    if kind == "max":
        return MaxPublisher(secrets=secrets, config=config)
    if kind == "local":
        return LocalPublisher(secrets=secrets, config=config)
    raise SurfaceError(f"unknown surface kind: {kind}")
