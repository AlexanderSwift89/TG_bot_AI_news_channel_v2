"""A surface that accepts everything and reaches nothing.

The counterpart of `content_provider="local"`: it exists so the publication
machinery -- claiming, dispatching, retrying, recording -- can be exercised end
to end without a bot token, a channel, or a network. Every delivery is recorded
in `sent` so a test can assert what would have gone out.
"""

from __future__ import annotations

import itertools

from app.surfaces.base import (
    CredentialCheck,
    PublicationReceipt,
    RenderedPost,
    SurfaceError,
    SurfacePayload,
)


class LocalPublisher:
    kind = "local"

    _counter = itertools.count(1)

    def __init__(self, *, secrets: dict[str, str] | None = None, config: dict[str, str] | None = None) -> None:
        self.secrets = secrets or {}
        self.config = config or {}
        self.sent: list[RenderedPost] = []
        self.retracted: list[str] = []

    def check(self) -> CredentialCheck:
        return CredentialCheck(ok=True, detail="локальная поверхность", account_label="local")

    def render(self, payload: SurfacePayload) -> RenderedPost:
        body = payload.body or ""
        return RenderedPost(
            text=body,
            visible_length=len(body),
            limit=100_000,
            image_url=payload.image_absolute_url,
        )

    def publish(self, rendered: RenderedPost, *, idempotency_key: str) -> PublicationReceipt:
        if rendered.over_budget:
            raise SurfaceError("local: текст длиннее лимита")
        self.sent.append(rendered)
        message_id = str(next(LocalPublisher._counter))
        return PublicationReceipt(
            external_id=message_id,
            external_url=f"local://post/{message_id}",
            detail="доставлено локально",
        )

    def retract(self, receipt: PublicationReceipt) -> None:
        self.retracted.append(receipt.external_id)
