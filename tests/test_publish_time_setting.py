"""The publication time is one service-wide setting the moderator owns.

`PUBLISH_TIME` in `.env` seeds it; once the moderator saves a time in the console that
time governs every following day until they change it again.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.calendar_logic import normalize_publish_time
from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.moderation_api import build_app
from app.service import PUBLISH_TIME_SETTING_KEY, AINewsService
from tests import _frontend as fe

AUTH = {"X-Moderator-Token": "test-token"}


def _service(settings: Settings, path: str = ":memory:") -> AINewsService:
    return AINewsService(
        settings=settings, db=Database(path), generator=ContentGenerator(settings=settings)
    )


def _client(service: AINewsService) -> TestClient:
    return TestClient(build_app(service.settings, service))


# --- The rule itself --------------------------------------------------------


@pytest.mark.parametrize("value", ["00:00", "09:00", "23:59", " 18:30 "])
def test_a_valid_time_is_accepted_and_trimmed(value: str) -> None:
    assert normalize_publish_time(value) == value.strip()


@pytest.mark.parametrize(
    "value, message",
    [
        ("9:00", "HH:MM format"),
        ("09-00", "HH:MM format"),
        ("", "HH:MM format"),
        ("ab:cd", "contain digits"),
        ("24:00", "invalid range"),
        ("09:60", "invalid range"),
    ],
)
def test_an_invalid_time_is_refused_with_the_reason(value: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        normalize_publish_time(value)


def test_the_config_and_the_console_share_one_rule(settings: Settings) -> None:
    """Two copies of the rule would eventually disagree on what a valid time is."""
    service = _service(settings)

    with pytest.raises(ValueError, match="invalid range"):
        service.update_publish_time("25:00")
    with pytest.raises(ValueError, match="invalid range"):
        Settings(sqlite_path=":memory:", moderator_token="test-token", publish_time="25:00")


# --- The setting ------------------------------------------------------------


def test_without_a_saved_time_the_configuration_is_in_effect(settings: Settings) -> None:
    service = _service(settings)

    assert service.publish_time == settings.publish_time
    assert service.publication_schedule()["is_custom"] is False


def test_a_saved_time_replaces_the_configured_one(settings: Settings) -> None:
    service = _service(settings)

    result = service.update_publish_time("18:30", actor="moderator_web_user")

    assert service.publish_time == "18:30"
    assert result["publish_time"] == "18:30"
    assert result["env_publish_time"] == settings.publish_time
    assert result["is_custom"] is True
    assert result["updated_by"] == "moderator_web_user"


def test_the_saved_time_survives_a_restart(settings: Settings, tmp_path) -> None:
    """The scheduler must not silently return to the configured time on restart."""
    db_path = str(tmp_path / "service.sqlite3")
    _service(settings, db_path).update_publish_time("21:15")

    assert _service(settings, db_path).publish_time == "21:15"


def test_an_unreadable_stored_value_falls_back_instead_of_stopping_the_service(
    settings: Settings,
) -> None:
    """A row edited by hand into nonsense must not take the scheduler down."""
    service = _service(settings)
    service.db.write_runtime_setting(PUBLISH_TIME_SETTING_KEY, "not-a-time")

    service.editorial._apply_stored_publish_time()

    assert service.publish_time == settings.publish_time


def test_resetting_returns_to_the_configuration(settings: Settings) -> None:
    service = _service(settings)
    service.update_publish_time("18:30")

    result = service.reset_publish_time()

    assert service.publish_time == settings.publish_time
    assert result["is_custom"] is False
    assert result["updated_at"] is None


def test_the_schedule_reports_when_the_draft_window_opens(settings: Settings) -> None:
    """The window follows the publication time, so moving one moves the other."""
    service = _service(settings)

    service.update_publish_time("18:00")

    schedule = service.publication_schedule()
    assert schedule["draft_lead_time_hours"] == settings.draft_lead_time_hours
    assert schedule["draft_window_opens_at"] == "15:00"
    assert schedule["timezone"] == settings.timezone


def test_a_lead_time_crossing_midnight_still_opens_the_window_inside_the_day(
    settings: Settings,
) -> None:
    service = _service(settings)

    service.update_publish_time("01:00")

    assert service.publication_schedule()["draft_window_opens_at"] == "00:00"


# --- What the setting actually governs --------------------------------------


def _tick_at(service: AINewsService, hour: int, minute: int = 0) -> dict:
    moment = datetime(2026, 9, 2, hour, minute, tzinfo=ZoneInfo(service.settings.timezone))
    return service.run_scheduler_tick(now=moment)


def test_the_scheduler_waits_for_the_saved_time_not_the_configured_one(
    settings: Settings,
) -> None:
    service = _service(settings)
    service.update_publish_time("18:00")

    # 09:00 is the configured time; with 18:00 saved the day is not due yet.
    result = _tick_at(service, 9)

    assert str(result.get("action", "")).startswith("waiting")


def test_the_sla_floor_of_a_new_draft_follows_the_saved_time(settings: Settings) -> None:
    """A draft prepared early is moderated until publication, whenever that is."""
    service = _service(settings)
    service.update_publish_time("18:00")

    floor = service._daily_moderation_deadline_floor("2026-09-02")

    local = floor.replace(tzinfo=UTC).astimezone(ZoneInfo(settings.timezone))
    assert (local.hour, local.minute) == (18, 0)


def test_an_already_scheduled_publication_keeps_its_own_moment(settings: Settings) -> None:
    """A manual time is a decision about one post; the global time must not move it."""
    service = _service(settings)
    service.db.conn.execute(
        """
        INSERT INTO post_drafts(
            draft_id, state, body_ru, image_url, source_links_json,
            created_at, moderation_deadline_at, scheduled_post_date, scheduled_publish_at
        )
        VALUES('scheduled-draft', 'approved', 'text', 'img', '[]',
               '2026-09-02T06:00:00', '2026-09-02T09:00:00', '2026-09-02',
               '2026-09-02T14:45:00')
        """
    )
    service.db.conn.commit()

    service.update_publish_time("23:00")

    row = service.db.conn.execute(
        "SELECT scheduled_publish_at FROM post_drafts WHERE draft_id = 'scheduled-draft'"
    ).fetchone()
    assert row["scheduled_publish_at"] == "2026-09-02T14:45:00"


def test_the_pipeline_status_names_the_saved_time(settings: Settings) -> None:
    service = _service(settings)
    client = _client(service)
    service.update_publish_time("18:00")

    payload = client.get("/api/pipeline/status/latest", headers=AUTH).json()

    assert "publication at 18:00" in json.dumps(payload, ensure_ascii=False)
    assert "opens at 15:00" in json.dumps(payload, ensure_ascii=False)


# --- HTTP surface -----------------------------------------------------------


def test_the_endpoints_require_a_moderator(settings: Settings) -> None:
    client = _client(_service(settings))

    assert client.get("/api/moderation/schedule").status_code == 401
    assert client.post("/api/moderation/schedule", json={"publish_time": "10:00"}).status_code == 401
    assert client.post("/api/moderation/schedule/reset").status_code == 401


@pytest.mark.parametrize("value", ["00:00", "23:59"])
def test_the_edges_of_the_day_are_accepted_over_http(settings: Settings, value: str) -> None:
    """The picker offers 00:00-23:59; the API must accept both ends of that range."""
    client = _client(_service(settings))

    response = client.post(
        "/api/moderation/schedule", json={"publish_time": value}, headers=AUTH
    )

    assert response.status_code == 200
    assert response.json()["publish_time"] == value


def test_saving_over_http_returns_the_stored_setting(settings: Settings) -> None:
    client = _client(_service(settings))

    response = client.post(
        "/api/moderation/schedule", json={"publish_time": "18:30"}, headers=AUTH
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["publish_time"] == "18:30"
    assert payload["is_custom"] is True
    assert client.get("/api/moderation/schedule", headers=AUTH).json()["publish_time"] == "18:30"


@pytest.mark.parametrize("value", ["25:00", "9:00", "ab:cd", "09:60"])
def test_an_invalid_time_is_refused_with_422(settings: Settings, value: str) -> None:
    service = _service(settings)
    client = _client(service)

    response = client.post(
        "/api/moderation/schedule", json={"publish_time": value}, headers=AUTH
    )

    assert response.status_code == 422
    assert service.publish_time == settings.publish_time, "the working value is untouched"


def test_resetting_over_http_restores_the_configuration(settings: Settings) -> None:
    client = _client(_service(settings))
    client.post("/api/moderation/schedule", json={"publish_time": "18:30"}, headers=AUTH)

    payload = client.post("/api/moderation/schedule/reset", headers=AUTH).json()

    assert payload["publish_time"] == settings.publish_time
    assert payload["is_custom"] is False


# --- Console ----------------------------------------------------------------

SCHEDULE_I18N_KEYS = (
    "publishTime.title",
    "publishTime.field",
    "publishTime.hour",
    "publishTime.minute",
    "publishTime.save",
    "publishTime.reset",
    "publishTime.loading",
    "publishTime.hintEnv",
    "publishTime.hintCustom",
    "publishTime.saved",
    "publishTime.saveFailed",
    "publishTime.resetDone",
    "publishTime.invalid",
    "publishTime.authRequired",
)


def _index_html() -> str:
    return fe.document()


@pytest.mark.parametrize("language", ["ru", "en"])
def test_every_publish_time_label_is_translated(language: str) -> None:
    html = _index_html()
    start = html.index(f"{language}: {{", html.index("const I18N"))
    block = html[start : html.index("\n      },", start)]

    missing = [key for key in SCHEDULE_I18N_KEYS if f'"{key}"' not in block]

    assert not missing, f"{language} is missing: {missing}"


def test_the_console_offers_a_time_field_in_release_control() -> None:
    """The setting belongs where the tab already reports when material goes out."""
    html = _index_html()

    assert 'id="publishTimeHourSelect"' in html
    assert 'id="publishTimeMinuteSelect"' in html
    assert 'id="savePublishTimeBtn"' in html
    assert 'id="resetPublishTimeBtn"' in html
    assert 'id="publishTimeInput"' not in html
    # It sits in the Release control panel, not in the per-post schedule group.
    ops = html[html.index('<section id="ops"') : html.index("</section>", html.index('<section id="ops"'))]
    assert 'id="publishTimeHourSelect"' in ops
    assert 'id="publishTimeMinuteSelect"' in ops
    # The markup itself must not be a native time input (comments elsewhere may
    # mention `type="time"` as the thing we replaced).
    assert 'type="time"' not in ops


def test_the_console_picker_covers_a_full_day() -> None:
    """Hours 00-23 and minutes 00-59 are the civil day; 24:00 is not a valid HH:MM."""
    html = _index_html()

    assert "const PUBLISH_TIME_HOUR_COUNT = 24;" in html
    assert "const PUBLISH_TIME_MINUTE_COUNT = 60;" in html
    assert "fillPublishTimeSelect(publishTimeHourSelect, PUBLISH_TIME_HOUR_COUNT);" in html
    assert "fillPublishTimeSelect(publishTimeMinuteSelect, PUBLISH_TIME_MINUTE_COUNT);" in html
    assert "function padTimePart(value)" in html


def test_the_console_talks_to_the_schedule_endpoints() -> None:
    html = _index_html()

    assert '"/api/moderation/schedule"' in html
    assert '"/api/moderation/schedule/reset"' in html
    # Reloaded on every authentication transition, as the providers and the plan are:
    # first paint and signing in share `reloadOwnedViews`, signing out has its own
    # list. Counting raw occurrences would also catch the failure-recovery
    # reloads, so the transitions are matched instead.
    newline = "\n"
    assert html.count(f"await loadTopicPlan();{newline}") == 2
    block = (
        f"      await loadTopicPlan();{newline}"
        f"      await loadPublishTime();{newline}"
    )
    assert html.count(block) == 2
    handler = html[html.index('authForm.addEventListener("submit"') :]
    assert "await reloadOwnedViews();" in handler[: handler.index("accessRequestBtn.addEventListener(")]
    # The extra calls are the failure-recovery reloads: inside save, inside reset,
    # and inside the automation switch, which puts itself back where the service
    # says it is when the write is refused (`owner-console-v1` T4).
    assert html.count(f"await loadPublishTime();{newline}") == 5
