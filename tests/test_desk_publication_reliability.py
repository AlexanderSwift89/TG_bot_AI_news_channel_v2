"""Why an approved post stayed unpublished, why a digest never appeared,
and how surface versions come to exist without a button press.

Three incidents from one week are pinned here, each in the shape it was
reported:

* an approved Saturday post was not published at the common time
  (`tests/test_manual_saturday_post.py` holds that one);
* an approved Friday post was not published because it was not the newest
  version of the day;
* the Sunday digest "could not fetch the cover" and did not get built at all.

The fourth block covers the automatic adaptation for the surfaces that the
same week's review asked for.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.models import RawNewsItem
from app.moderation_api import build_app
from app.service import AINewsService
from app.surface_service import (
    ADAPTATION_DONE,
    ADAPTATION_FAILED,
    ENTITY_DIGEST,
    ENTITY_POST,
)

# 2026-08-03..07 is Monday-Friday, 2026-08-08 Saturday, 2026-08-09 Sunday.
FRIDAY = "2026-08-07"
WEEK_KEY = "2026-08-09"
WEEKDAYS = ["2026-08-03", "2026-08-04", "2026-08-05"]


def _local(service: AINewsService, *args: int) -> datetime:
    return datetime(*args, tzinfo=ZoneInfo(service.settings.timezone))


def _publish_week(service: AINewsService, items: list[RawNewsItem], dates: list[str]) -> None:
    for index, post_date in enumerate(dates):
        dated = [
            replace(item, published_at=datetime.fromisoformat(f"{post_date}T12:00:00"))
            for item in items
        ]
        draft = service.ingest_and_prepare(dated, scheduled_post_date=post_date)
        service.moderate(
            draft_id=draft.draft_id,
            request_id=f"reliability-approve-{post_date}-{index}",
            action="approve",
            actor="moderator",
        )
        assert service.publish_if_approved(draft.draft_id, post_date) == "published"


def _digest_row(service: AINewsService, week_key: str = WEEK_KEY):
    return service.db.conn.execute(
        "SELECT state, body_ru, image_url, visibility, metadata_json "
        "FROM weekly_summaries WHERE week_key = ?",
        (week_key,),
    ).fetchone()


# --------------------------------------------------------------- the approved older version


def test_the_approved_version_is_published_even_when_a_newer_draft_exists(
    service: AINewsService,
) -> None:
    """Friday: version 1 reopened and approved, version 2 still awaiting moderation.

    The tick used to look only at the newest version of the day, found it
    awaiting moderation and reported `daily_awaiting_moderation` -- while the
    version the moderator had actually cleared sat next to it, approved and
    never published.
    """
    morning = _local(service, 2026, 8, 7, 7, 0)
    first = service.generate_daily_draft_now(now=morning)["draft_id"]
    second = service.generate_daily_draft_now(now=morning)["draft_id"]
    assert service._draft_state(first) == "superseded"
    assert service._draft_state(second) == "awaiting_moderation"

    # The moderator prefers the first version: reopen it and approve it.
    service.moderate(draft_id=first, request_id="reopen-first", action="reopen", actor="moderator")
    service.moderate(draft_id=first, request_id="approve-first", action="approve", actor="moderator")
    assert service._draft_state(first) == "approved"
    assert service._draft_state(second) == "awaiting_moderation"

    tick = service.run_scheduler_tick(now=_local(service, 2026, 8, 7, 9, 0))

    assert tick["action"] == "daily_published"
    assert tick["draft_id"] == first
    row = service.db.conn.execute(
        "SELECT draft_id, visibility FROM published_posts WHERE post_date = ?",
        (FRIDAY,),
    ).fetchone()
    assert (row["draft_id"], row["visibility"]) == (first, "public")
    # The newer version is untouched: it is still there to be reopened or rejected.
    assert service._draft_state(second) == "awaiting_moderation"


def test_the_lead_time_window_still_reports_the_newest_version(
    service: AINewsService,
) -> None:
    """Before PUBLISH_TIME nothing is published, so the tick keeps naming the newest draft."""
    morning = _local(service, 2026, 8, 7, 7, 0)
    first = service.generate_daily_draft_now(now=morning)["draft_id"]
    second = service.generate_daily_draft_now(now=morning)["draft_id"]
    service.moderate(draft_id=first, request_id="reopen-first-2", action="reopen", actor="moderator")
    service.moderate(draft_id=first, request_id="approve-first-2", action="approve", actor="moderator")

    tick = service.run_scheduler_tick(now=_local(service, 2026, 8, 7, 8, 0))

    assert tick["action"] == "daily_draft_prepared"
    assert tick["draft_id"] == second


def test_an_approved_older_version_with_its_own_moment_is_not_published_early(
    service: AINewsService,
) -> None:
    morning = _local(service, 2026, 8, 7, 7, 0)
    first = service.generate_daily_draft_now(now=morning)["draft_id"]
    service.generate_daily_draft_now(now=morning)
    service.moderate(draft_id=first, request_id="reopen-first-3", action="reopen", actor="moderator")
    service.moderate(draft_id=first, request_id="approve-first-3", action="approve", actor="moderator")
    service.schedule_publication(
        draft_id=first,
        publish_at="2026-08-07T18:00",
        request_id="schedule-first-3",
        actor="moderator",
        now=datetime(2026, 8, 7, 4, 0),
    )

    tick = service.run_scheduler_tick(now=_local(service, 2026, 8, 7, 9, 0))

    assert tick["action"] == "waiting_manual_publish_time"
    assert tick["draft_id"] == first
    assert service._is_post_published_for_date(FRIDAY) is False


# ------------------------------------------------------------------ the digest without a cover


def test_a_digest_whose_cover_failed_borrows_the_cover_of_a_post_of_the_week(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    """The Sunday build must not be lost to the image provider.

    It used to raise `digest image generation failed`, store nothing, and the
    next tick started the whole build again -- the text the model had written
    was paid for and thrown away on every pass, and no digest ever appeared
    while the provider was down.
    """
    _publish_week(service, sample_raw_items, WEEKDAYS)
    monkeypatch.setattr(service.generator, "generate_image", lambda *_a, **_k: None)
    monkeypatch.setattr(service.generator, "last_image_error", "provider unreachable")
    sunday = _local(service, 2026, 8, 9, 10, 0)

    tick = service.run_scheduler_tick(now=sunday)

    assert tick["action"] == "digest_built"
    row = _digest_row(service)
    assert row is not None
    assert row["body_ru"].startswith("Недельный дайджест:")
    assert row["state"] == "awaiting_moderation"
    latest = service.db.conn.execute(
        "SELECT draft_id, image_url FROM published_posts WHERE post_date = ?",
        (WEEKDAYS[-1],),
    ).fetchone()
    assert row["image_url"] == latest["image_url"]
    metadata = json.loads(row["metadata_json"])
    assert metadata["image_fallback"] == "inherited_post_cover"
    assert metadata["image_inherited_from"] == latest["draft_id"]
    assert metadata["image_generation_error"] == "provider unreachable"
    # The borrowed cover is bound to the digest, so its gallery shows it.
    assert [item["image_url"] for item in service.cover_history("digest", WEEK_KEY)] == [
        latest["image_url"]
    ]

    # The next tick sees the saved digest and does not build it again.
    assert service.run_scheduler_tick(now=sunday)["action"] == "digest_awaiting_moderation"


def test_the_console_names_the_borrowed_digest_cover(
    settings,
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    _publish_week(service, sample_raw_items, WEEKDAYS)
    monkeypatch.setattr(service.generator, "generate_image", lambda *_a, **_k: None)
    monkeypatch.setattr(service.generator, "last_image_error", "provider unreachable")
    service.run_scheduler_tick(now=_local(service, 2026, 8, 9, 10, 0))
    client = TestClient(build_app(settings=settings, service=service))

    items = client.get(
        "/api/moderation/digests",
        headers={"X-Moderator-Token": settings.moderator_token},
    ).json()["items"]
    payload = next(item for item in items if item["week_key"] == WEEK_KEY)

    assert payload["image_fallback"] == "inherited_post_cover"
    assert payload["image_inherited_from"]
    assert payload["image_generation_error"] == "provider unreachable"


def test_a_regenerated_digest_cover_replaces_the_borrowed_one(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    _publish_week(service, sample_raw_items, WEEKDAYS)
    monkeypatch.setattr(service.generator, "generate_image", lambda *_a, **_k: None)
    monkeypatch.setattr(service.generator, "last_image_error", "provider unreachable")
    service.run_scheduler_tick(now=_local(service, 2026, 8, 9, 10, 0))
    borrowed = _digest_row(service)["image_url"]

    monkeypatch.setattr(
        service.generator, "generate_image", lambda *_a, **_k: "data:image/png;base64,Rmlyc3Q="
    )
    service.regenerate_weekly_digest_image(
        week_key=WEEK_KEY, request_id="digest-own-cover", actor="moderator"
    )

    row = _digest_row(service)
    assert row["image_url"] != borrowed
    metadata = json.loads(row["metadata_json"])
    assert "image_fallback" not in metadata
    assert "image_inherited_from" not in metadata
    assert "image_generation_error" not in metadata


def test_a_digest_with_no_cover_anywhere_still_fails_when_a_cover_is_required(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    """Nothing to borrow: the old failure stands, because a required cover is required."""
    _publish_week(service, sample_raw_items, WEEKDAYS)
    service.db.conn.execute("UPDATE published_posts SET image_url = ''")
    service.db.conn.commit()
    monkeypatch.setattr(service.generator, "generate_image", lambda *_a, **_k: None)
    monkeypatch.setattr(service.generator, "last_image_error", "provider unreachable")

    tick = service.run_scheduler_tick(now=_local(service, 2026, 8, 9, 10, 0))

    assert tick["action"] == "digest_generation_failed"
    assert "provider unreachable" in tick["error"]
    assert _digest_row(service) is None


# ------------------------------------------------------------------- automatic adaptation


@pytest.fixture()
def inline_adaptation(surface_service: AINewsService) -> AINewsService:
    """Run the adaptation on the calling thread so the test reads its result at once."""
    surface_service.surfaces.adapt_inline = True
    return surface_service


def test_a_new_daily_draft_is_adapted_for_every_surface_with_its_own_version(
    inline_adaptation: AINewsService, telegram_surface: str, max_surface: str
) -> None:
    service = inline_adaptation
    draft_id = service.generate_daily_draft_now(now=_local(service, 2026, 8, 3, 7, 0))["draft_id"]

    job = service.surfaces.adaptation_status(ENTITY_POST, draft_id)
    assert job is not None
    assert job["status"] == ADAPTATION_DONE
    # MAX follows the Telegram version, so only Telegram was adapted -- once.
    assert (job["done"], job["total"]) == (1, 1)
    assert job["surfaces"][0]["surface_id"] == telegram_surface
    assert job["errors"] == {}

    described = {
        entry["surface_id"]: entry
        for entry in service.surfaces.describe_all(ENTITY_POST, draft_id)
    }
    assert described[telegram_surface]["has_override"] is True
    assert described[telegram_surface]["adapted_by"] == "telegram"
    assert described[telegram_surface]["adapt_error"] == ""
    assert described[max_surface]["shared_from"]["surface_id"] == telegram_surface
    assert described[max_surface]["effective_body"] == described[telegram_surface]["override_body"]


def test_a_regeneration_adapts_the_new_version(
    inline_adaptation: AINewsService, telegram_surface: str
) -> None:
    service = inline_adaptation
    first = service.generate_daily_draft_now(now=_local(service, 2026, 8, 3, 7, 0))["draft_id"]
    # `regenerate` rebuilds from the stored corpus of that local day.
    service.db.conn.execute(
        "UPDATE news_raw SET published_at = ?", ("2026-08-03T09:00:00",)
    )
    service.db.conn.commit()
    result = service.moderate_with_result(
        draft_id=first, request_id="regen-adapt", action="regenerate", actor="moderator"
    )
    second = result["effective_draft_id"]
    assert second != first

    assert service.surfaces.adaptation_status(ENTITY_POST, second)["status"] == ADAPTATION_DONE
    assert service.surfaces.describe(telegram_surface, ENTITY_POST, second)["has_override"] is True


def test_a_digest_build_adapts_the_digest(
    inline_adaptation: AINewsService, telegram_surface: str, sample_raw_items
) -> None:
    service = inline_adaptation
    _publish_week(service, sample_raw_items, WEEKDAYS)

    assert service.run_scheduler_tick(now=_local(service, 2026, 8, 9, 10, 0))["action"] == "digest_built"

    job = service.surfaces.adaptation_status(ENTITY_DIGEST, WEEK_KEY)
    assert job is not None and job["status"] == ADAPTATION_DONE
    described = service.surfaces.describe(telegram_surface, ENTITY_DIGEST, WEEK_KEY)
    assert described["has_override"] is True
    assert described["adapted_by"] == "telegram"


def test_one_failing_surface_does_not_cost_the_others_their_version(
    inline_adaptation: AINewsService, telegram_surface: str, monkeypatch
) -> None:
    service = inline_adaptation
    dzen = service.surfaces.save_account(
        surface_id=None, kind="dzen", title="Дзен", enabled=True,
        config={}, secrets={}, actor="tester",
    )["surface_id"]
    original = service.generator.adapt_for_surface

    def flaky(body, *, surface_kind, **kwargs):
        if surface_kind == "dzen":
            raise RuntimeError("модель не ответила")
        return original(body, surface_kind=surface_kind, **kwargs)

    monkeypatch.setattr(service.generator, "adapt_for_surface", flaky)
    draft_id = service.generate_daily_draft_now(now=_local(service, 2026, 8, 3, 7, 0))["draft_id"]

    job = service.surfaces.adaptation_status(ENTITY_POST, draft_id)
    assert job["status"] == ADAPTATION_FAILED
    assert (job["done"], job["total"]) == (2, 2)
    assert job["errors"] == {dzen: "модель не ответила"}
    assert service.surfaces.describe(telegram_surface, ENTITY_POST, draft_id)["has_override"] is True
    dzen_entry = service.surfaces.describe(dzen, ENTITY_POST, draft_id)
    assert dzen_entry["has_override"] is False
    assert dzen_entry["adapt_error"] == "модель не ответила"


def test_nothing_is_queued_without_a_surface_of_its_own(
    inline_adaptation: AINewsService,
) -> None:
    service = inline_adaptation
    draft_id = service.generate_daily_draft_now(now=_local(service, 2026, 8, 3, 7, 0))["draft_id"]
    assert service.surfaces.adaptation_status(ENTITY_POST, draft_id) is None


def test_the_switch_turns_automatic_adaptation_off(
    inline_adaptation: AINewsService, telegram_surface: str
) -> None:
    service = inline_adaptation
    service.surfaces.settings = service.settings.model_copy(update={"surface_auto_adapt": False})
    draft_id = service.generate_daily_draft_now(now=_local(service, 2026, 8, 3, 7, 0))["draft_id"]
    assert service.surfaces.adaptation_status(ENTITY_POST, draft_id) is None
    assert service.surfaces.describe(telegram_surface, ENTITY_POST, draft_id)["has_override"] is False


def test_a_service_without_surfaces_queues_nothing(service: AINewsService) -> None:
    draft_id = service.generate_daily_draft_now(now=_local(service, 2026, 8, 3, 7, 0))["draft_id"]
    assert service.surfaces.adaptation_status(ENTITY_POST, draft_id) is None


def test_the_worker_thread_finishes_the_job_off_the_calling_thread(
    surface_service: AINewsService, telegram_surface: str
) -> None:
    service = surface_service
    draft_id = service.generate_daily_draft_now(now=_local(service, 2026, 8, 3, 7, 0))["draft_id"]

    assert service.surfaces.wait_for_adaptations(timeout=10) is True
    job = service.surfaces.adaptation_status(ENTITY_POST, draft_id)
    assert job["status"] == ADAPTATION_DONE
    assert service.surfaces.describe(telegram_surface, ENTITY_POST, draft_id)["has_override"] is True


def test_the_surfaces_endpoint_reports_the_adaptation(
    inline_adaptation: AINewsService, telegram_surface: str, email_outbox
) -> None:
    service = inline_adaptation
    draft_id = service.generate_daily_draft_now(now=_local(service, 2026, 8, 3, 7, 0))["draft_id"]
    client = TestClient(build_app(settings=service.settings, service=service))

    payload = client.get(
        f"/api/moderation/{draft_id}/surfaces?entity_kind=post",
        headers={"X-Moderator-Token": service.settings.moderator_token},
    ).json()

    assert payload["adaptation"]["status"] == ADAPTATION_DONE
    assert payload["adaptation"]["total"] == 1
    assert payload["surfaces"][0]["adapt_error"] == ""
