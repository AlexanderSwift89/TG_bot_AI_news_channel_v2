from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.moderation_api import build_app
from app.models import RawNewsItem
from app.service import AINewsService

# 2026-08-03..07 is Monday-Friday, 2026-08-08 Saturday, 2026-08-09 Sunday.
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
            request_id=f"digest-week-approve-{post_date}-{index}",
            action="approve",
            actor="moderator",
        )
        assert service.publish_if_approved(draft.draft_id, post_date) == "published"


def digest_row(service: AINewsService, week_key: str = WEEK_KEY):
    return service.db.conn.execute(
        "SELECT body_ru, image_url, visibility, metadata_json FROM weekly_summaries WHERE week_key = ?",
        (week_key,),
    ).fetchone()


def stub_cover(service: AINewsService, monkeypatch, value: str | None) -> None:
    monkeypatch.setattr(service.generator, "generate_image", lambda *_a, **_k: value)


def test_scheduled_sunday_digest_gets_a_cover(
    service: AINewsService,
    sample_raw_items,
) -> None:
    publish_week(service, sample_raw_items, WEEKDAYS)
    sunday = datetime(2026, 8, 9, 10, 0, tzinfo=ZoneInfo(service.settings.timezone))

    assert service.run_scheduler_tick(now=sunday)["action"] == "digest_built"

    row = digest_row(service)
    assert row["body_ru"].startswith("Недельный AI digest:")
    assert row["image_url"]
    assert row["visibility"] == "public"
    links = json.loads(
        service.db.conn.execute(
            "SELECT source_links_json FROM weekly_summaries WHERE week_key = ?",
            (WEEK_KEY,),
        ).fetchone()["source_links_json"]
    )
    urls = [link["url"] for link in links]
    titles = [link["title"].casefold() for link in links]
    assert urls
    assert len(urls) == len(set(urls))
    assert len(titles) == len(set(titles))


def test_digest_regeneration_rebuilds_body_and_cover_from_the_week(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    publish_week(service, sample_raw_items, WEEKDAYS)
    sunday = datetime(2026, 8, 9, 10, 0, tzinfo=ZoneInfo(service.settings.timezone))
    service.run_scheduler_tick(now=sunday)
    before = digest_row(service)
    stub_cover(service, monkeypatch, "data:image/png;base64,RGlnZXN0")

    result = service.regenerate_weekly_digest(
        week_key=WEEK_KEY,
        request_id="digest-regen-1",
        actor="moderator",
    )

    after = digest_row(service)
    assert result["image_url"] == "data:image/png;base64,RGlnZXN0"
    assert after["image_url"] != before["image_url"]
    assert after["body_ru"].startswith("Недельный AI digest:")
    # The digest is derived from the published posts of that week.
    for post_date in WEEKDAYS:
        body = service.db.conn.execute(
            "SELECT body_ru FROM published_posts WHERE post_date = ?",
            (post_date,),
        ).fetchone()["body_ru"]
        assert body in after["body_ru"]
    event = service.db.conn.execute(
        "SELECT draft_id, action FROM moderation_events WHERE request_id = ?",
        ("digest-regen-1",),
    ).fetchone()
    assert (event["draft_id"], event["action"]) == (f"digest:{WEEK_KEY}", "regenerate_digest")


def test_digest_image_regeneration_keeps_the_digest_text(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    publish_week(service, sample_raw_items, WEEKDAYS)
    service.run_scheduler_tick(
        now=datetime(2026, 8, 9, 10, 0, tzinfo=ZoneInfo(service.settings.timezone))
    )
    before = digest_row(service)
    stub_cover(service, monkeypatch, "data:image/png;base64,Q292ZXI=")

    result = service.regenerate_weekly_digest_image(
        week_key=WEEK_KEY,
        request_id="digest-cover-1",
        actor="moderator",
    )

    after = digest_row(service)
    assert result["image_url"] == "data:image/png;base64,Q292ZXI="
    assert after["body_ru"] == before["body_ru"]
    assert after["image_url"] != before["image_url"]


def test_digest_image_failure_keeps_the_previous_cover(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    publish_week(service, sample_raw_items, WEEKDAYS)
    service.run_scheduler_tick(
        now=datetime(2026, 8, 9, 10, 0, tzinfo=ZoneInfo(service.settings.timezone))
    )
    before = digest_row(service)
    stub_cover(service, monkeypatch, None)
    monkeypatch.setattr(service.generator, "last_image_error", "provider unreachable")

    with pytest.raises(ValueError, match="digest image generation failed: provider unreachable"):
        service.regenerate_weekly_digest_image(
            week_key=WEEK_KEY,
            request_id="digest-cover-failed",
            actor="moderator",
        )

    assert digest_row(service)["image_url"] == before["image_url"]


def test_digest_regeneration_rejects_non_sunday_and_empty_weeks(
    service: AINewsService,
) -> None:
    with pytest.raises(ValueError, match="week_key must be a Sunday"):
        service.regenerate_weekly_digest(
            week_key="2026-08-03",
            request_id="digest-not-sunday",
            actor="moderator",
        )
    with pytest.raises(ValueError, match="no public posts to build a digest from"):
        service.regenerate_weekly_digest(
            week_key=WEEK_KEY,
            request_id="digest-empty",
            actor="moderator",
        )


def test_digest_regeneration_is_idempotent_per_request_id(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    publish_week(service, sample_raw_items, WEEKDAYS)
    service.run_scheduler_tick(
        now=datetime(2026, 8, 9, 10, 0, tzinfo=ZoneInfo(service.settings.timezone))
    )
    stub_cover(service, monkeypatch, "data:image/png;base64,Rmlyc3Q=")
    first = service.regenerate_weekly_digest(
        week_key=WEEK_KEY,
        request_id="digest-repeat",
        actor="moderator",
    )

    stub_cover(service, monkeypatch, "data:image/png;base64,U2Vjb25k")
    repeated = service.regenerate_weekly_digest(
        week_key=WEEK_KEY,
        request_id="digest-repeat",
        actor="moderator",
    )

    assert repeated["image_url"] == first["image_url"]


def test_digest_refresh_after_hiding_a_post_keeps_the_stored_cover(
    service: AINewsService,
    sample_raw_items,
) -> None:
    publish_week(service, sample_raw_items, WEEKDAYS)
    service.run_scheduler_tick(
        now=datetime(2026, 8, 9, 10, 0, tzinfo=ZoneInfo(service.settings.timezone))
    )
    before = digest_row(service)
    hidden_draft_id = service.db.conn.execute(
        "SELECT draft_id FROM published_posts WHERE post_date = ?",
        (WEEKDAYS[0],),
    ).fetchone()["draft_id"]
    hidden_body = service.db.conn.execute(
        "SELECT body_ru FROM published_posts WHERE draft_id = ?",
        (hidden_draft_id,),
    ).fetchone()["body_ru"]

    assert service.hide(hidden_draft_id, "digest-refresh-hide", "moderator") == "hidden"

    after = digest_row(service)
    assert after["image_url"] == before["image_url"]
    assert hidden_body not in after["body_ru"]


def test_digest_refresh_survives_a_legacy_row_without_a_cover(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    """A pre-cover digest row must not break the moderation action that refreshes it."""
    publish_week(service, sample_raw_items, WEEKDAYS)
    service.run_scheduler_tick(
        now=datetime(2026, 8, 9, 10, 0, tzinfo=ZoneInfo(service.settings.timezone))
    )
    service.db.conn.execute(
        "UPDATE weekly_summaries SET image_url = NULL, metadata_json = '{}' WHERE week_key = ?",
        (WEEK_KEY,),
    )
    service.db.conn.commit()
    stub_cover(service, monkeypatch, None)
    monkeypatch.setattr(service.generator, "last_image_error", "provider unreachable")
    hidden_draft_id = service.db.conn.execute(
        "SELECT draft_id FROM published_posts WHERE post_date = ?",
        (WEEKDAYS[0],),
    ).fetchone()["draft_id"]

    assert service.hide(hidden_draft_id, "legacy-digest-hide", "moderator") == "hidden"

    row = digest_row(service)
    assert row["image_url"] is None
    assert "provider unreachable" in row["metadata_json"]


def test_digest_moderation_api_lists_and_regenerates(
    settings,
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    publish_week(service, sample_raw_items, WEEKDAYS)
    client = TestClient(build_app(settings=settings, service=service))
    headers = {"X-Moderator-Token": settings.moderator_token}

    assert client.get("/api/moderation/digests").status_code == 401

    listing = client.get("/api/moderation/digests", headers=headers)
    assert listing.status_code == 200
    item = next(item for item in listing.json()["items"] if item["week_key"] == WEEK_KEY)
    assert item["post_count"] == len(WEEKDAYS)
    assert item["window_start"] == "2026-08-03"
    assert item["window_end"] == WEEK_KEY
    assert item["body_ru"] is None  # not built yet
    assert item["allowed_actions"] == ["regenerate"]

    stub_cover(service, monkeypatch, "data:image/png;base64,QVBJMQ==")
    built = client.post(
        f"/api/moderation/digests/{WEEK_KEY}/regenerate",
        headers=headers,
        json={"request_id": "digest-api-build"},
    )
    assert built.status_code == 200
    assert built.json()["item"]["image_url"] == "data:image/png;base64,QVBJMQ=="
    assert set(built.json()["item"]["allowed_actions"]) == {"regenerate", "regenerate_image"}
    assert built.json()["item"]["prompt_logs"]

    stub_cover(service, monkeypatch, "data:image/png;base64,QVBJMg==")
    recovered = client.post(
        f"/api/moderation/digests/{WEEK_KEY}/regenerate-image",
        headers=headers,
        json={"request_id": "digest-api-cover"},
    )
    assert recovered.status_code == 200
    assert recovered.json()["item"]["image_url"] == "data:image/png;base64,QVBJMg=="
    assert recovered.json()["item"]["body_ru"] == built.json()["item"]["body_ru"]

    assert client.post(
        "/api/moderation/digests/2026-08-03/regenerate",
        headers=headers,
        json={"request_id": "digest-api-weekday"},
    ).status_code == 422
    assert client.post(
        "/api/moderation/digests/2026-08-16/regenerate",
        headers=headers,
        json={"request_id": "digest-api-empty"},
    ).status_code == 409
    assert client.post(
        "/api/moderation/digests/2026-08-16/regenerate-image",
        headers=headers,
        json={"request_id": "digest-api-missing-cover"},
    ).status_code == 404


def test_public_digest_exposes_its_cover(
    settings,
    service: AINewsService,
    sample_raw_items,
) -> None:
    publish_week(service, sample_raw_items, WEEKDAYS)
    service.run_scheduler_tick(
        now=datetime(2026, 8, 9, 10, 0, tzinfo=ZoneInfo(service.settings.timezone))
    )
    client = TestClient(build_app(settings=settings, service=service))

    latest = client.get("/api/public/digest/latest").json()["item"]
    by_key = client.get(f"/api/public/digest/{WEEK_KEY}").json()["item"]
    week = client.get(f"/api/public/weeks/{WEEK_KEY}").json()

    assert latest["image_url"]
    assert by_key["image_url"] == latest["image_url"]
    assert week["digest"]["image_url"] == latest["image_url"]
