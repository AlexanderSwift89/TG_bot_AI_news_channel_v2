from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.moderation_api import build_app
from app.service import MAX_MANUAL_SCHEDULE_DAYS, AINewsService
from app.state_machine import allowed_publication_actions
from app.time_utils import format_local_datetime, parse_local_datetime, utc_now_naive
from tests import _frontend as fe

ROOT = Path(__file__).resolve().parents[1]


def _local(service: AINewsService, *args: int) -> datetime:
    """A moment on the simulated timeline, in the service timezone."""
    return datetime(*args, tzinfo=ZoneInfo(service.settings.timezone))


def _utc(moment: datetime) -> datetime:
    """The simulated local moment as the naive UTC the schema stores."""
    return moment.astimezone(UTC).replace(tzinfo=None)


def _approved_draft(service: AINewsService, now: datetime) -> str:
    """A draft of the given local day, carried all the way to `approved`."""
    draft_id = service.generate_daily_draft_now(now=now)["draft_id"]
    assert service.moderate(
        draft_id=draft_id,
        request_id=f"approve-{draft_id}",
        action="approve",
        actor="moderator",
    ) == "approved"
    return draft_id


def _client(settings: Settings, service: AINewsService, signed_client=None) -> TestClient:
    """A client for the API. Signed in as the administrator when asked.

    Arming a publication of the site is an administrator's action now -- the
    site is their showcase (`owner-scoped-desk-v1`) -- so the shared operations
    token no longer reaches `schedule` and `unschedule`. The unsigned client is
    kept for the test that pins what an anonymous caller gets.
    """

    app = build_app(settings=settings, service=service)
    return signed_client(app, service) if signed_client is not None else TestClient(app)


def _auth(settings: Settings) -> dict[str, str]:
    return {"X-Moderator-Token": settings.moderator_token}


def _tomorrow_local(settings: Settings) -> str:
    """A genuinely future moment, for the API paths that use the real clock."""
    return format_local_datetime(utc_now_naive() + timedelta(days=1), settings.timezone)


# --------------------------------------------------------------------------- time utils


def test_local_moment_round_trips_through_the_service_timezone() -> None:
    stored = parse_local_datetime("2026-09-02T14:30", "Europe/Moscow")

    # Europe/Moscow is UTC+3 all year, so 14:30 local is 11:30 UTC.
    assert stored == datetime(2026, 9, 2, 11, 30)
    assert stored.tzinfo is None
    assert format_local_datetime(stored, "Europe/Moscow") == "2026-09-02T14:30"


def test_local_moment_honours_an_explicit_offset() -> None:
    assert parse_local_datetime("2026-09-02T11:30+00:00", "Europe/Moscow") == datetime(
        2026, 9, 2, 11, 30
    )


@pytest.mark.parametrize("value", ["", "   ", "tomorrow", "2026-13-40T99:99"])
def test_unparsable_moment_is_rejected(value: str) -> None:
    with pytest.raises(ValueError, match="publish time must be"):
        parse_local_datetime(value, "Europe/Moscow")


# --------------------------------------------------------------------------- state machine


def test_schedule_is_offered_only_for_an_approved_publication() -> None:
    assert "schedule" in allowed_publication_actions("approved", None)
    assert "schedule" not in allowed_publication_actions("awaiting_moderation", None)
    assert "schedule" not in allowed_publication_actions("published", "public")


def test_cancelling_a_schedule_stays_reachable_in_every_visibility() -> None:
    assert "unschedule" in allowed_publication_actions("approved", None, scheduled=True)
    assert "unschedule" in allowed_publication_actions("published", "hidden", scheduled=True)
    assert "unschedule" not in allowed_publication_actions("approved", None)


# --------------------------------------------------------------------------- service


def test_moderator_sets_a_publication_moment_on_an_approved_draft(service: AINewsService) -> None:
    now = _local(service, 2026, 8, 3, 6, 30)  # Monday, inside the draft window
    draft_id = _approved_draft(service, now)

    result = service.schedule_publication(
        draft_id=draft_id,
        publish_at="2026-08-03T18:45",
        request_id="schedule-1",
        actor="moderator",
        now=_utc(now),
    )

    assert result["scheduled_publish_at_local"] == "2026-08-03T18:45"
    assert result["timezone"] == service.settings.timezone
    assert result["post_date"] == "2026-08-03"
    stored = service.db.conn.execute(
        "SELECT scheduled_publish_at FROM post_drafts WHERE draft_id = ?",
        (draft_id,),
    ).fetchone()["scheduled_publish_at"]
    assert stored == "2026-08-03T15:45:00"  # Europe/Moscow is UTC+3


def test_scheduling_is_refused_before_approval(service: AINewsService) -> None:
    now = _local(service, 2026, 8, 3, 6, 30)
    draft_id = service.generate_daily_draft_now(now=now)["draft_id"]

    with pytest.raises(ValueError, match="action 'schedule' is unavailable for status"):
        service.schedule_publication(
            draft_id=draft_id,
            publish_at="2026-08-03T18:45",
            request_id="schedule-early",
            actor="moderator",
            now=_utc(now),
        )


def test_a_past_moment_is_refused(service: AINewsService) -> None:
    now = _local(service, 2026, 8, 3, 6, 30)
    draft_id = _approved_draft(service, now)

    with pytest.raises(ValueError, match="publish time must be in the future"):
        service.schedule_publication(
            draft_id=draft_id,
            publish_at="2026-08-03T05:00",
            request_id="schedule-past",
            actor="moderator",
            now=_utc(now),
        )


def test_a_moment_beyond_the_horizon_is_refused(service: AINewsService) -> None:
    now = _local(service, 2026, 8, 3, 6, 30)
    draft_id = _approved_draft(service, now)
    far = now + timedelta(days=MAX_MANUAL_SCHEDULE_DAYS + 2)

    with pytest.raises(ValueError, match="must be within"):
        service.schedule_publication(
            draft_id=draft_id,
            publish_at=far.strftime("%Y-%m-%dT%H:%M"),
            request_id="schedule-far",
            actor="moderator",
            now=_utc(now),
        )


def test_a_tick_publishes_the_draft_once_the_chosen_moment_arrives(service: AINewsService) -> None:
    now = _local(service, 2026, 8, 3, 6, 30)
    draft_id = _approved_draft(service, now)
    service.schedule_publication(
        draft_id=draft_id,
        publish_at="2026-08-03T18:45",
        request_id="schedule-2",
        actor="moderator",
        now=_utc(now),
    )

    # PUBLISH_TIME (09:00) passes, but the moderator's own moment has not.
    waiting = service.run_scheduler_tick(now=_local(service, 2026, 8, 3, 9, 0))
    assert waiting["action"] == "waiting_manual_publish_time"
    assert waiting["scheduled_publish_at_local"] == "2026-08-03T18:45"
    assert service._is_post_published_for_date("2026-08-03") is False

    published = service.run_scheduler_tick(now=_local(service, 2026, 8, 3, 18, 45))
    assert published["scheduled_published"] == draft_id
    assert service._is_post_published_for_date("2026-08-03") is True
    row = service.db.conn.execute(
        "SELECT state, scheduled_publish_at FROM post_drafts WHERE draft_id = ?",
        (draft_id,),
    ).fetchone()
    assert row["state"] == "published"
    # The moment is consumed by the publication it armed.
    assert row["scheduled_publish_at"] is None


def test_the_chosen_moment_wins_over_publish_time_auto_publication(service: AINewsService) -> None:
    assert service.settings.scheduler_auto_publish_approved is True
    now = _local(service, 2026, 8, 3, 6, 30)
    draft_id = _approved_draft(service, now)
    service.schedule_publication(
        draft_id=draft_id,
        publish_at="2026-08-03T20:00",
        request_id="schedule-3",
        actor="moderator",
        now=_utc(now),
    )

    for hour in (9, 12, 19):
        tick = service.run_scheduler_tick(now=_local(service, 2026, 8, 3, hour, 0))
        assert tick["action"] == "waiting_manual_publish_time", hour
    assert service._is_post_published_for_date("2026-08-03") is False


def test_a_manual_moment_publishes_on_a_day_the_calendar_skips(service: AINewsService) -> None:
    now = _local(service, 2026, 8, 1, 8, 0)  # Saturday
    # Saturday carries no scheduled post, so the draft is the moderator's explicit one.
    draft_id = service.generate_daily_draft_now(now=now, allow_skipped_day=True)["draft_id"]
    assert service.moderate(
        draft_id=draft_id,
        request_id="approve-saturday",
        action="approve",
        actor="moderator",
    ) == "approved"
    service.schedule_publication(
        draft_id=draft_id,
        publish_at="2026-08-01T17:00",
        request_id="schedule-saturday",
        actor="moderator",
        now=_utc(now),
    )

    # An approved Saturday post with its own moment waits for that moment, not
    # for PUBLISH_TIME -- and the tick names the moment, as it does on a weekday.
    early = service.run_scheduler_tick(now=_local(service, 2026, 8, 1, 12, 0))
    assert early["action"] == "waiting_manual_publish_time"
    assert early["scheduled_publish_at_local"] == "2026-08-01T17:00"
    assert service._is_post_published_for_date("2026-08-01") is False

    tick = service.run_scheduler_tick(now=_local(service, 2026, 8, 1, 17, 0))
    assert tick["action"] == "scheduled_published"
    assert tick["scheduled_published"] == draft_id
    assert service._is_post_published_for_date("2026-08-01") is True


def test_cancelling_the_schedule_returns_the_draft_to_the_calendar_rule(
    service: AINewsService,
) -> None:
    now = _local(service, 2026, 8, 3, 6, 30)
    draft_id = _approved_draft(service, now)
    service.schedule_publication(
        draft_id=draft_id,
        publish_at="2026-08-03T18:45",
        request_id="schedule-4",
        actor="moderator",
        now=_utc(now),
    )

    result = service.cancel_scheduled_publication(
        draft_id=draft_id,
        request_id="unschedule-4",
        actor="moderator",
    )

    assert result["scheduled_publish_at"] == ""
    assert result["state"] == "approved"
    # With no manual moment left, PUBLISH_TIME auto-publication applies again.
    assert service.run_scheduler_tick(now=_local(service, 2026, 8, 3, 9, 0))["action"] == (
        "daily_published"
    )


def test_cancelling_without_a_schedule_is_a_conflict(service: AINewsService) -> None:
    now = _local(service, 2026, 8, 3, 6, 30)
    draft_id = _approved_draft(service, now)

    with pytest.raises(ValueError, match="no scheduled publish time"):
        service.cancel_scheduled_publication(
            draft_id=draft_id,
            request_id="unschedule-empty",
            actor="moderator",
        )


def test_reopening_the_draft_disarms_the_scheduled_publication(service: AINewsService) -> None:
    now = _local(service, 2026, 8, 3, 6, 30)
    draft_id = _approved_draft(service, now)
    service.schedule_publication(
        draft_id=draft_id,
        publish_at="2026-08-03T18:45",
        request_id="schedule-5",
        actor="moderator",
        now=_utc(now),
    )

    service.moderate(
        draft_id=draft_id,
        request_id="reopen-5",
        action="reopen",
        actor="moderator",
    )

    assert service._scheduled_publish_at(draft_id) is None
    # The moment is gone, so the arrival of that hour publishes nothing.
    tick = service.run_scheduler_tick(now=_local(service, 2026, 8, 3, 18, 45))
    assert tick.get("scheduled_published", "") == ""
    assert service._is_post_published_for_date("2026-08-03") is False


def test_the_schedule_is_recorded_in_the_moderation_history(service: AINewsService) -> None:
    now = _local(service, 2026, 8, 3, 6, 30)
    draft_id = _approved_draft(service, now)
    service.schedule_publication(
        draft_id=draft_id,
        publish_at="2026-08-03T18:45",
        request_id="schedule-6",
        actor="moderator",
        comment_text="evening slot",
        now=_utc(now),
    )
    service.cancel_scheduled_publication(
        draft_id=draft_id,
        request_id="unschedule-6",
        actor="moderator",
    )

    actions = [
        (row["action"], row["comment_text"])
        for row in service.db.conn.execute(
            "SELECT action, comment_text FROM moderation_events WHERE draft_id = ? ORDER BY id",
            (draft_id,),
        ).fetchall()
    ]
    assert ("schedule", "evening slot") in actions
    assert ("unschedule", None) in actions


# --------------------------------------------------------------------------- API


def test_api_schedules_and_cancels_a_publication(
    settings: Settings, service: AINewsService, signed_client
) -> None:
    client = _client(settings, service, signed_client)
    draft_id = _approved_draft(service, _local(service, 2026, 8, 3, 6, 30))
    moment = _tomorrow_local(settings)

    scheduled = client.post(
        f"/api/moderation/{draft_id}/schedule",
        headers=_auth(settings),
        json={"publish_at": moment, "request_id": "api-schedule-1"},
    )
    assert scheduled.status_code == 200, scheduled.text
    body = scheduled.json()
    assert body["scheduled_publish_at_local"] == moment
    assert body["timezone"] == settings.timezone

    listed = client.get("/api/moderation/pending", headers=_auth(settings)).json()["items"]
    item = next(entry for entry in listed if entry["draft_id"] == draft_id)
    assert item["scheduled_publish_at_local"] == moment
    assert "unschedule" in item["allowed_actions"]
    assert "schedule" in item["allowed_actions"]

    cancelled = client.post(
        f"/api/moderation/{draft_id}/unschedule",
        headers=_auth(settings),
        json={"request_id": "api-unschedule-1"},
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["scheduled_publish_at"] == ""
    refreshed = client.get("/api/moderation/pending", headers=_auth(settings)).json()["items"]
    item = next(entry for entry in refreshed if entry["draft_id"] == draft_id)
    assert item["scheduled_publish_at"] is None
    assert "unschedule" not in item["allowed_actions"]


def test_api_rejects_an_unparsable_or_past_moment(
    settings: Settings, service: AINewsService, signed_client
) -> None:
    client = _client(settings, service, signed_client)
    draft_id = _approved_draft(service, _local(service, 2026, 8, 3, 6, 30))

    unparsable = client.post(
        f"/api/moderation/{draft_id}/schedule",
        headers=_auth(settings),
        json={"publish_at": "next friday evening"},
    )
    assert unparsable.status_code == 422, unparsable.text

    past = client.post(
        f"/api/moderation/{draft_id}/schedule",
        headers=_auth(settings),
        json={"publish_at": "2020-01-01T10:00"},
    )
    assert past.status_code == 422
    assert "future" in past.json()["detail"]


def test_api_refuses_to_schedule_a_draft_that_is_not_approved(
    settings: Settings, service: AINewsService, signed_client
) -> None:
    client = _client(settings, service, signed_client)
    draft_id = service.generate_daily_draft_now(
        now=_local(service, 2026, 8, 3, 6, 30)
    )["draft_id"]

    response = client.post(
        f"/api/moderation/{draft_id}/schedule",
        headers=_auth(settings),
        json={"publish_at": _tomorrow_local(settings)},
    )

    assert response.status_code == 409, response.text


def test_api_reports_a_missing_schedule_as_a_conflict(
    settings: Settings, service: AINewsService, signed_client
) -> None:
    client = _client(settings, service, signed_client)
    draft_id = _approved_draft(service, _local(service, 2026, 8, 3, 6, 30))

    response = client.post(
        f"/api/moderation/{draft_id}/unschedule",
        headers=_auth(settings),
        json={},
    )

    assert response.status_code == 409, response.text


def test_schedule_endpoints_require_moderator_authorization(
    settings: Settings, service: AINewsService
) -> None:
    client = _client(settings, service)
    draft_id = _approved_draft(service, _local(service, 2026, 8, 3, 6, 30))

    assert client.post(
        f"/api/moderation/{draft_id}/schedule",
        json={"publish_at": _tomorrow_local(settings)},
    ).status_code == 401
    assert client.post(f"/api/moderation/{draft_id}/unschedule", json={}).status_code == 401


def test_release_control_shows_the_chosen_publication_time(
    settings: Settings, service: AINewsService, signed_client
) -> None:
    client = _client(settings, service, signed_client)
    draft_id = _approved_draft(service, _local(service, 2026, 8, 3, 6, 30))
    moment = _tomorrow_local(settings)
    client.post(
        f"/api/moderation/{draft_id}/schedule",
        headers=_auth(settings),
        json={"publish_at": moment},
    )

    status = client.get("/api/pipeline/status/latest", headers=_auth(settings)).json()

    publish_stage = next(stage for stage in status["stages"] if stage["name"] == "publish")
    assert moment in publish_stage["result"]
    assert settings.timezone in publish_stage["result"]


# --------------------------------------------------------------------------- console


def _index_html() -> str:
    return fe.document()


def test_console_exposes_a_publication_time_control() -> None:
    html = _index_html()

    assert 'id="scheduleAtInput"' in html
    assert 'type="datetime-local"' in html
    assert 'id="scheduleBtn"' in html
    assert 'id="unscheduleBtn"' in html
    assert 'id="scheduleStatus"' in html
    # The control is driven by the backend action list, like every other decision button.
    assert '[scheduleBtn, "schedule"]' in html
    assert '[unscheduleBtn, "unschedule"]' in html


def test_console_posts_the_local_moment_to_the_schedule_endpoints() -> None:
    html = _index_html()

    assert "/schedule`" in html
    assert "/unschedule`" in html
    assert "publish_at: publishAt" in html
    # A typed-but-unsent value must survive a background queue refresh.
    assert "scheduleInputDirty" in html


def test_console_labels_the_moment_with_the_service_timezone() -> None:
    html = _index_html()

    assert 'data-i18n="schedule.fieldPlain"' in html
    assert 't("schedule.field", { timezone })' in html
    keys = set(re.findall(r'"(schedule\.[\w.]+)":', html))
    assert {"schedule.armed", "schedule.ready", "schedule.saved", "schedule.cancelled"} <= keys
