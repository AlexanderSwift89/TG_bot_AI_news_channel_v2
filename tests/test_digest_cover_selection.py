"""Switching a Sunday digest back to a cover it already has."""

from __future__ import annotations

import base64
import json
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.models import RawNewsItem
from app.moderation_api import build_app
from app.service import IMAGE_OWNER_DIGEST, IMAGE_OWNER_DRAFT, AINewsService

WEEK_KEY = "2026-08-09"
WEEKDAYS = ["2026-08-03", "2026-08-04", "2026-08-05"]


def publish_week(service: AINewsService, items: list[RawNewsItem], dates: list[str]) -> None:
    for index, post_date in enumerate(dates):
        dated = [
            replace(item, published_at=datetime.fromisoformat(f"{post_date}T12:00:00"))
            for item in items
        ]
        draft = service.ingest_and_prepare(dated, scheduled_post_date=post_date)
        service.moderate(
            draft_id=draft.draft_id,
            request_id=f"digest-pick-approve-{post_date}-{index}",
            action="approve",
            actor="moderator",
        )
        assert service.publish_if_approved(draft.draft_id, post_date) == "published"


def stub_cover(service: AINewsService, monkeypatch, marker: bytes, prompt: str) -> None:
    def fake_generate_image(post_text, topic, *, guidance=None, prompt_override=None):
        service.generator.last_image_prompt = prompt_override or prompt
        service.generator.last_image_prompt_source = "moderator" if prompt_override else "llm"
        service.generator.last_image_provider = "yandexart"
        return f"data:image/png;base64,{base64.b64encode(marker).decode('ascii')}"

    monkeypatch.setattr(service.generator, "generate_image", fake_generate_image)


def digest_with_three_covers(service: AINewsService, sample_raw_items, monkeypatch):
    publish_week(service, sample_raw_items, WEEKDAYS)
    stub_cover(service, monkeypatch, b"first", "prompt one")
    assert service.run_scheduler_tick(
        now=datetime(2026, 8, 9, 10, 0, tzinfo=ZoneInfo(service.settings.timezone))
    )["action"] == "digest_built"
    stub_cover(service, monkeypatch, b"second", "prompt two")
    service.regenerate_weekly_digest_image(
        week_key=WEEK_KEY, request_id="digest-pick-r1", actor="moderator"
    )
    stub_cover(service, monkeypatch, b"third", "prompt three")
    service.regenerate_weekly_digest_image(
        week_key=WEEK_KEY, request_id="digest-pick-r2", actor="moderator"
    )
    return WEEK_KEY


def metadata_of(service: AINewsService, week_key: str = WEEK_KEY) -> dict[str, str]:
    row = service.db.conn.execute(
        "SELECT metadata_json FROM weekly_summaries WHERE week_key = ?",
        (week_key,),
    ).fetchone()
    return json.loads(row["metadata_json"] or "{}")


def test_a_digest_may_wear_an_older_cover_from_its_own_history(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    digest_with_three_covers(service, sample_raw_items, monkeypatch)
    history = service.cover_history(IMAGE_OWNER_DIGEST, WEEK_KEY)
    assert len(history) == 3
    oldest = history[-1]

    result = service.select_digest_cover(
        week_key=WEEK_KEY,
        image_id=int(oldest["image_id"]),
        request_id="digest-pick-oldest",
        actor="moderator",
    )

    assert result["image_url"] == oldest["image_url"]
    assert service.current_cover_url(IMAGE_OWNER_DIGEST, WEEK_KEY) == oldest["image_url"]
    metadata = metadata_of(service)
    assert metadata["image_prompt"] == "prompt one"
    assert metadata["image_prompt_source"] == "llm"
    assert metadata["image_provider"] == "yandexart"


def test_a_digest_may_only_wear_a_cover_from_its_own_history(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    foreign = service.cover_history(IMAGE_OWNER_DRAFT, draft.draft_id)[0]
    digest_with_three_covers(service, sample_raw_items, monkeypatch)
    before = service.current_cover_url(IMAGE_OWNER_DIGEST, WEEK_KEY)

    with pytest.raises(ValueError, match="not in this digest's cover history"):
        service.select_digest_cover(
            week_key=WEEK_KEY,
            image_id=int(foreign["image_id"]),
            request_id="digest-pick-foreign",
            actor="moderator",
        )
    assert service.current_cover_url(IMAGE_OWNER_DIGEST, WEEK_KEY) == before


def test_a_repeated_request_id_does_not_switch_the_digest_cover_twice(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    digest_with_three_covers(service, sample_raw_items, monkeypatch)
    history = service.cover_history(IMAGE_OWNER_DIGEST, WEEK_KEY)

    service.select_digest_cover(
        week_key=WEEK_KEY,
        image_id=int(history[-1]["image_id"]),
        request_id="digest-pick-once",
        actor="moderator",
    )
    repeated = service.select_digest_cover(
        week_key=WEEK_KEY,
        image_id=int(history[1]["image_id"]),
        request_id="digest-pick-once",
        actor="moderator",
    )

    assert repeated["image_url"] == history[-1]["image_url"]
    assert service.current_cover_url(IMAGE_OWNER_DIGEST, WEEK_KEY) == history[-1]["image_url"]


def test_a_published_digest_shows_the_cover_that_was_chosen(
    settings,
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    digest_with_three_covers(service, sample_raw_items, monkeypatch)
    service.moderate_weekly_digest(
        week_key=WEEK_KEY,
        request_id="digest-pick-pub-approve",
        action="approve",
        actor="moderator",
    )
    service.publish_weekly_digest(WEEK_KEY, "digest-pick-pub-publish", "moderator")
    oldest = service.cover_history(IMAGE_OWNER_DIGEST, WEEK_KEY)[-1]

    service.select_digest_cover(
        week_key=WEEK_KEY,
        image_id=int(oldest["image_id"]),
        request_id="digest-pick-published",
        actor="moderator",
    )

    client = TestClient(build_app(settings=settings, service=service))
    public = client.get(f"/api/public/digest/{WEEK_KEY}")
    assert public.status_code == 200
    assert public.json()["item"]["image_url"].endswith(f"/api/images/{oldest['image_id']}")


def test_the_console_switches_digest_covers_over_http(
    settings,
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    digest_with_three_covers(service, sample_raw_items, monkeypatch)
    client = TestClient(build_app(settings=settings, service=service))
    headers = {"X-Moderator-Token": settings.moderator_token}
    path = f"/api/moderation/digests/{WEEK_KEY}/select-image"
    listing = client.get(
        f"/api/moderation/digests/{WEEK_KEY}/images", headers=headers
    )
    items = listing.json()["items"]
    assert [item["is_current"] for item in items] == [True, False, False]
    target = int(items[-1]["image_id"])

    assert client.post(path, json={"image_id": target}).status_code == 401

    response = client.post(
        path, headers=headers, json={"request_id": "http-digest-pick-1", "image_id": target}
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["action"] == "select_image"
    assert payload["image_id"] == target
    assert payload["item"]["image_url"] == items[-1]["image_url"]
    assert "select_image" in payload["item"]["allowed_actions"]

    after = client.get(
        f"/api/moderation/digests/{WEEK_KEY}/images", headers=headers
    ).json()
    assert [item["is_current"] for item in after["items"]] == [False, False, True]

    events = client.get(
        f"/api/moderation/digest:{WEEK_KEY}/events", headers=headers
    ).json()
    assert any(event["action"] == "select_image" for event in events["items"])


def test_selecting_a_foreign_digest_cover_over_http_is_a_404(
    settings,
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    foreign = service.cover_history(IMAGE_OWNER_DRAFT, draft.draft_id)[0]
    digest_with_three_covers(service, sample_raw_items, monkeypatch)
    client = TestClient(build_app(settings=settings, service=service))

    response = client.post(
        f"/api/moderation/digests/{WEEK_KEY}/select-image",
        headers={"X-Moderator-Token": settings.moderator_token},
        json={"request_id": "http-digest-foreign", "image_id": int(foreign["image_id"])},
    )
    assert response.status_code == 404
