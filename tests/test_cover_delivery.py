"""Covers have to be reachable from the origin the console is served from.

The database keeps `/api/images/<id>` so rows stay portable, but the browser
cannot use that: in production the console comes from the static host and the
API answers on another origin, and the frontend assigns `image_url` straight to
`img.src` -- it only prefixes `apiBaseUrl` on `fetch`. A relative reference
therefore resolves against the static host and 404s, and it does so *only* in
production, because a single-origin local run and `TestClient` both resolve it
correctly. That is why this file sets `PUBLIC_API_BASE_URL` explicitly.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.moderation_api import build_app
from app.service import AINewsService

API_ORIGIN = "https://api.ainewsdesk.example"


@pytest.fixture()
def split_origin_settings(settings):
    """Settings shaped like production: console and API on different hosts."""

    return settings.model_copy(update={"public_api_base_url": API_ORIGIN})


def _stub_cover(service: AINewsService, monkeypatch, value: str) -> None:
    monkeypatch.setattr(
        service.generator, "generate_image", lambda *_a, **_k: value
    )


def test_a_served_cover_url_carries_the_api_origin(
    split_origin_settings, service: AINewsService, sample_raw_items, monkeypatch, email_outbox
) -> None:
    _stub_cover(service, monkeypatch, "data:image/png;base64,Q09WRVI=")
    draft = service.ingest_and_prepare(sample_raw_items)
    service.moderate(
        draft_id=draft.draft_id, request_id="cover-origin", action="approve", actor="moderator"
    )
    service.publish_if_approved(draft.draft_id, "2026-09-06")

    client = TestClient(build_app(settings=split_origin_settings, service=service))
    payload = client.get("/api/public/posts/latest").json()["item"]

    assert payload["image_url"].startswith(f"{API_ORIGIN}/api/images/"), payload["image_url"]


def test_the_row_itself_stays_portable(
    service: AINewsService, sample_raw_items, monkeypatch
) -> None:
    """The hostname belongs in the response, not in the database.

    A row carrying an absolute URL would survive a backup and restore onto a
    different host as a broken link, and would have to be rewritten to move the
    service. The reference is relative on disk and absolute on the wire.
    """

    _stub_cover(service, monkeypatch, "data:image/png;base64,Q09WRVI=")
    draft = service.ingest_and_prepare(sample_raw_items)

    stored = service.db.conn.execute(
        "SELECT image_url FROM post_drafts WHERE draft_id = ?", (draft.draft_id,)
    ).fetchone()

    assert stored["image_url"].startswith("/api/images/")
    assert API_ORIGIN not in stored["image_url"]


def test_a_provider_url_is_not_rewritten(
    split_origin_settings, service: AINewsService, sample_raw_items, monkeypatch, email_outbox
) -> None:
    """Only stored references get the origin; an external URL is left alone."""

    external = "https://images.provider.example/cover.jpg"
    _stub_cover(service, monkeypatch, external)
    draft = service.ingest_and_prepare(sample_raw_items)
    service.moderate(
        draft_id=draft.draft_id, request_id="cover-external", action="approve", actor="moderator"
    )
    service.publish_if_approved(draft.draft_id, "2026-09-06")

    client = TestClient(build_app(settings=split_origin_settings, service=service))
    payload = client.get("/api/public/posts/latest").json()["item"]

    assert payload["image_url"] == external


def test_a_stored_cover_answers_get_and_head(
    settings, service: AINewsService, sample_raw_items, monkeypatch
) -> None:
    """Telegram may probe HEAD before GET; 405 is reported as a fetch failure.

    `@app.get` on this stack does not register HEAD. The cover route has to
    list both methods, keep the same type and length on HEAD, and send no body.
    """

    _stub_cover(service, monkeypatch, "data:image/png;base64,Q09WRVI=")
    draft = service.ingest_and_prepare(sample_raw_items)
    stored = service.db.conn.execute(
        "SELECT image_url FROM post_drafts WHERE draft_id = ?", (draft.draft_id,)
    ).fetchone()
    image_path = stored["image_url"]
    client = TestClient(build_app(settings=settings, service=service))

    fetched = client.get(image_path)
    probed = client.head(image_path)

    assert fetched.status_code == 200, fetched.text
    assert fetched.headers["content-type"].startswith("image/")
    assert len(fetched.content) > 0
    assert probed.status_code == 200, probed.text
    assert probed.content == b""
    assert probed.headers["content-type"] == fetched.headers["content-type"]
    assert probed.headers["content-length"] == fetched.headers["content-length"]
    assert client.head("/api/images/999999").status_code == 404
