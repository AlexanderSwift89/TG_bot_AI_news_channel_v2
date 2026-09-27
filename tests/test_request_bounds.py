"""Every free-text field the console sends has a server bound (`form-input-contracts-v1`).

The audit of remark 2 found request models that took any length: a moderator
note, a surface version, the credentials of a channel, a surface publication
moment, the session history filters. Each value lands in SQLite under the one
shared lock, and a surface version is what goes out to a channel, so the bound
belongs to the server, not only to a `maxlength` the console may or may not
carry. The limits are the ones the service already enforces elsewhere
(`MAX_MODERATOR_NOTE_CHARS`, `MAX_MANUAL_BODY_CHARS`, the Dzen title ceiling).

No test here publishes. Every refusal is decided before a route touches a
channel -- pydantic answers 422 before the handler runs, and the publication
window is checked before anything is scheduled -- and the app's publisher is a
`LocalPublisher` in any case. The accepted surface payloads only save an
account; nothing is sent.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.requests import (
    MAX_REQUEST_ID_CHARS,
    DraftEditRequest,
    ModerationActionRequest,
    ModerationRequest,
    ReviewAgainRequest,
    SchedulePublicationRequest,
    SelectCoverRequest,
    UnpublishRequest,
)
from app.api.surfaces import (
    SURFACE_CONFIG_VALUE_MAX,
    SURFACE_FIELD_KEY_MAX,
    SURFACE_FIELDS_MAX,
    SURFACE_ID_MAX,
    SURFACE_IDS_MAX,
    SURFACE_IMAGE_URL_MAX,
    SURFACE_SECRET_VALUE_MAX,
    SurfaceAccountRequest,
    SurfaceContentRequest,
    SurfacePublishRequest,
    SurfaceReviewRequest,
)
from app.material import MAX_MANUAL_BODY_CHARS, MAX_MODERATOR_NOTE_CHARS
from app.moderation_api import build_app
from app.service import AINewsService
from app.site_publisher import MAX_MANUAL_SCHEDULE_DAYS
from app.surfaces.dzen import MAX_TITLE_CHARS
from app.surfaces.local import LocalPublisher
from app.time_utils import format_local_datetime, utc_now_naive

# --- the models ---------------------------------------------------------------

NOTE_MODELS = [
    (ModerationActionRequest, {}),
    (ReviewAgainRequest, {}),
    (SelectCoverRequest, {"image_id": 1}),
    (DraftEditRequest, {}),
    (ModerationRequest, {"draft_id": "d", "request_id": "r", "action": "approve"}),
    (UnpublishRequest, {}),
    (SchedulePublicationRequest, {"publish_at": "2026-10-01T10:00"}),
]


@pytest.mark.parametrize(("model", "base"), NOTE_MODELS, ids=lambda item: getattr(item, "__name__", None))
def test_a_moderator_note_is_bounded_like_the_edit_form(model, base) -> None:
    assert MAX_MODERATOR_NOTE_CHARS == 4000
    model.model_validate({**base, "comment_text": "x" * MAX_MODERATOR_NOTE_CHARS})
    with pytest.raises(ValidationError) as refused:
        model.model_validate({**base, "comment_text": "x" * (MAX_MODERATOR_NOTE_CHARS + 1)})
    assert refused.value.errors()[0]["loc"] == ("comment_text",)


@pytest.mark.parametrize(
    ("model", "base"),
    [
        *NOTE_MODELS,
        (SurfaceReviewRequest, {}),
        (SurfacePublishRequest, {}),
    ],
    ids=lambda item: getattr(item, "__name__", None),
)
def test_a_request_id_is_bounded(model, base) -> None:
    """The console's ids are under 40 characters (`web-surface-publish-all-<ms>`);
    the id is stored with the decision and keys the retry memory."""

    model.model_validate({**base, "request_id": "r" * MAX_REQUEST_ID_CHARS})
    with pytest.raises(ValidationError):
        model.model_validate({**base, "request_id": "r" * (MAX_REQUEST_ID_CHARS + 1)})


def test_a_surface_version_is_bounded() -> None:
    assert MAX_TITLE_CHARS == 200 and MAX_MANUAL_BODY_CHARS == 20_000 and SURFACE_IMAGE_URL_MAX == 2048
    SurfaceContentRequest.model_validate({
        "title": "t" * MAX_TITLE_CHARS,
        "body": "b" * MAX_MANUAL_BODY_CHARS,
        "image_url": "https://x.test/" + "i" * (SURFACE_IMAGE_URL_MAX - len("https://x.test/")),
    })
    for field, size in (("title", MAX_TITLE_CHARS), ("body", MAX_MANUAL_BODY_CHARS), ("image_url", SURFACE_IMAGE_URL_MAX)):
        with pytest.raises(ValidationError) as refused:
            SurfaceContentRequest.model_validate({field: "x" * (size + 1)})
        assert refused.value.errors()[0]["loc"] == (field,)


def test_surface_credentials_are_bounded_in_count_key_and_value() -> None:
    base = {"kind": "telegram", "title": "@channel"}
    too_many = {f"field_{index}": "v" for index in range(SURFACE_FIELDS_MAX + 1)}
    for payload in (
        {"config": too_many},
        {"secrets": too_many},
        {"config": {"k" * (SURFACE_FIELD_KEY_MAX + 1): "v"}},
        {"config": {"": "v"}},
        {"config": {"chat_id": "c" * (SURFACE_CONFIG_VALUE_MAX + 1)}},
        {"secrets": {"bot_token": "s" * (SURFACE_SECRET_VALUE_MAX + 1)}},
        {"secrets": {"k" * (SURFACE_FIELD_KEY_MAX + 1): "v"}},
    ):
        with pytest.raises(ValidationError):
            SurfaceAccountRequest.model_validate({**base, **payload})


def test_an_empty_optional_credential_field_is_not_a_refusal() -> None:
    """The form sends every non-secret field, empty ones included: a lower
    bound on the values would refuse Dzen's optional channel URL and author."""

    accepted = SurfaceAccountRequest.model_validate({
        "kind": "dzen",
        "title": "Dzen",
        "config": {"channel_url": "", "author_name": ""},
        "secrets": {"feed_token": ""},
    })
    assert accepted.config == {"channel_url": "", "author_name": ""}
    at_the_limit = SurfaceAccountRequest.model_validate({
        "kind": "max",
        "title": "MAX",
        "config": {f"f{index}": "c" * SURFACE_CONFIG_VALUE_MAX for index in range(SURFACE_FIELDS_MAX)},
        "secrets": {"bot_token": "s" * SURFACE_SECRET_VALUE_MAX},
    })
    assert len(at_the_limit.config) == SURFACE_FIELDS_MAX


def test_a_surface_publication_request_is_bounded() -> None:
    SurfacePublishRequest.model_validate({
        "publish_at": "x" * 40,
        "surface_ids": ["s" * SURFACE_ID_MAX] * SURFACE_IDS_MAX,
    })
    for payload in (
        {"publish_at": "x" * 41},
        {"surface_ids": ["s"] * (SURFACE_IDS_MAX + 1)},
        {"surface_ids": ["s" * (SURFACE_ID_MAX + 1)]},
    ):
        with pytest.raises(ValidationError):
            SurfacePublishRequest.model_validate(payload)


# --- the routes ---------------------------------------------------------------


def _is_validation_refusal(response) -> bool:
    return response.status_code == 422 and isinstance(response.json().get("detail"), list)


@pytest.fixture()
def desk(settings, service: AINewsService, signed_client, sample_raw_items):
    client = signed_client(build_app(settings=settings, service=service), service)
    draft = service.ingest_and_prepare(sample_raw_items)
    return client, service, draft.draft_id


def _state(service: AINewsService, draft_id: str) -> str:
    return service.db.conn.execute(
        "SELECT state FROM post_drafts WHERE draft_id = ?", (draft_id,)
    ).fetchone()["state"]


def test_an_oversized_note_refuses_the_decision_and_the_limit_passes(desk) -> None:
    client, service, draft_id = desk

    refused = client.post(
        f"/api/moderation/{draft_id}/approve",
        json={"comment_text": "x" * (MAX_MODERATOR_NOTE_CHARS + 1)},
    )
    assert _is_validation_refusal(refused), refused.text
    assert refused.json()["detail"][0]["loc"] == ["body", "comment_text"]
    assert _state(service, draft_id) == "awaiting_moderation"

    accepted = client.post(
        f"/api/moderation/{draft_id}/approve",
        json={"comment_text": "x" * MAX_MODERATOR_NOTE_CHARS},
    )
    assert accepted.status_code == 200, accepted.text
    assert _state(service, draft_id) == "approved"


def test_the_desk_schedule_and_unpublish_notes_are_bounded(desk) -> None:
    client, service, draft_id = desk
    service.moderate(draft_id=draft_id, request_id="bounds-approve", action="approve", actor="moderator")
    tomorrow = format_local_datetime(utc_now_naive() + timedelta(days=1), service.settings.timezone)

    scheduled = client.post(
        f"/api/moderation/{draft_id}/schedule",
        json={"publish_at": tomorrow, "comment_text": "x" * (MAX_MODERATOR_NOTE_CHARS + 1)},
    )
    assert _is_validation_refusal(scheduled), scheduled.text
    row = service.db.conn.execute(
        "SELECT scheduled_publish_at FROM post_drafts WHERE draft_id = ?", (draft_id,)
    ).fetchone()
    assert row["scheduled_publish_at"] is None

    unpublished = client.post(
        f"/api/moderation/{draft_id}/unpublish",
        json={"comment_text": "x" * (MAX_MODERATOR_NOTE_CHARS + 1)},
    )
    assert _is_validation_refusal(unpublished), unpublished.text
    assert _state(service, draft_id) == "approved"


UNSHIFTABLE_MOMENTS = (
    # Moscow is ahead of UTC, so the first minute of year 1 has no UTC.
    "0001-01-01T00:00",
    # An explicit offset that carries the last minute past year 9999.
    "9999-12-31T23:59-12:00",
)


def test_the_desk_schedule_refuses_a_moment_that_cannot_reach_utc(desk) -> None:
    """The surface route already answered `publish_time_invalid` for a year
    the zone cannot shift into UTC; the desk's own schedule let the
    `OverflowError` through as a 500."""

    client, service, draft_id = desk
    service.moderate(draft_id=draft_id, request_id="bounds-approve", action="approve", actor="moderator")

    for moment in UNSHIFTABLE_MOMENTS:
        refused = client.post(f"/api/moderation/{draft_id}/schedule", json={"publish_at": moment})
        assert refused.status_code == 422, (moment, refused.text)
        assert refused.json()["code"] == "publish_time_invalid", (moment, refused.text)
    row = service.db.conn.execute(
        "SELECT scheduled_publish_at FROM post_drafts WHERE draft_id = ?", (draft_id,)
    ).fetchone()
    assert row["scheduled_publish_at"] is None


def test_the_spend_range_refuses_a_moment_that_cannot_reach_utc(desk) -> None:
    """The same `OverflowError`, three ways into the spend tab's range: the
    moment itself, a bare last date whose whole day runs past year 9999, and
    the default 30 days back from an end near year 1."""

    client, _service, _draft_id = desk
    for query in (
        *(f"to={moment}" for moment in UNSHIFTABLE_MOMENTS[:1]),
        "to=9999-12-31",
        "to=0001-01-20T00:00",
        "from=0001-01-01T00:00&to=2026-09-01T00:00",
    ):
        for path in ("/api/moderation/usage/series", "/api/moderation/usage/summary"):
            refused = client.get(f"{path}?{query}")
            assert refused.status_code == 422, (path, query, refused.text)


def test_the_security_event_filters_are_bounded(desk) -> None:
    client, _service, _draft_id = desk

    for query in ("event_type=" + "e" * 65, "outcome=" + "o" * 17):
        refused = client.get(f"/api/security/events?{query}")
        assert _is_validation_refusal(refused), (query, refused.text)
        assert refused.json()["detail"][0]["loc"][0] == "query"

    accepted = client.get("/api/security/events?event_type=login_failed&outcome=denied")
    assert accepted.status_code == 200, accepted.text


def test_the_session_history_filters_are_bounded(desk) -> None:
    client, _service, _draft_id = desk

    for query in (
        "date_from=" + "2" * 33,
        "date_to=" + "2" * 33,
        "account_id=" + "a" * 65,
    ):
        refused = client.get(f"/api/admin/security/sessions?{query}")
        assert _is_validation_refusal(refused), (query, refused.text)
        assert refused.json()["detail"][0]["loc"][0] == "query"

    # What the console sends: `toISOString()` of the picked minute.
    accepted = client.get(
        "/api/admin/security/sessions?date_from=2026-09-01T00:00:00.000Z&date_to=2026-09-27T10:00:00.000Z"
    )
    assert accepted.status_code == 200, accepted.text


@pytest.fixture()
def surfaces_app(surface_service: AINewsService, email_outbox, monkeypatch):
    monkeypatch.setattr(
        "app.surface_service.build_publisher",
        lambda kind, *, secrets, config: LocalPublisher(secrets=secrets, config=config),
    )
    return build_app(settings=surface_service.settings, service=surface_service)


@pytest.fixture()
def admin(surfaces_app, surface_service: AINewsService, sign_in) -> TestClient:
    signed = TestClient(surfaces_app)
    sign_in(signed, surface_service.settings.moderator_login, surface_service.settings.moderator_password)
    return signed


def _count(service: AINewsService, table: str) -> int:
    return service.db.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_an_oversized_surface_version_is_refused_and_nothing_is_stored(
    admin: TestClient, surface_service: AINewsService, telegram_surface: str, approved_draft
) -> None:
    path = f"/api/moderation/{approved_draft.draft_id}/surfaces/{telegram_surface}/content"
    for payload in (
        {"body": "b" * (MAX_MANUAL_BODY_CHARS + 1)},
        {"title": "t" * (MAX_TITLE_CHARS + 1), "body": "short"},
        {"body": "short", "image_url": "https://x.test/" + "i" * SURFACE_IMAGE_URL_MAX},
    ):
        refused = admin.put(path, json={"entity_kind": "post", **payload})
        assert _is_validation_refusal(refused), refused.text
    assert _count(surface_service, "surface_content") == 0


def test_oversized_surface_credentials_are_refused_and_no_account_is_saved(
    admin: TestClient, surface_service: AINewsService
) -> None:
    before = _count(surface_service, "surface_accounts")
    for payload in (
        {"config": {f"field_{index}": "v" for index in range(SURFACE_FIELDS_MAX + 1)}},
        {"config": {"k" * (SURFACE_FIELD_KEY_MAX + 1): "v"}},
        {"config": {"chat_id": "c" * (SURFACE_CONFIG_VALUE_MAX + 1)}},
        {"config": {"chat_id": "@channel"}, "secrets": {"bot_token": "s" * (SURFACE_SECRET_VALUE_MAX + 1)}},
    ):
        refused = admin.post("/api/surfaces", json={"kind": "telegram", "title": "@channel", **payload})
        assert _is_validation_refusal(refused), refused.text
    assert _count(surface_service, "surface_accounts") == before


@pytest.mark.parametrize(
    "payload",
    [
        {
            "kind": "max", "title": "Канал в MAX", "enabled": True,
            "config": {"chat_id": "-70123456789012"},
            "secrets": {"bot_token": "m" * 100},
        },
        {
            "kind": "telegram", "title": "@bounds_channel", "enabled": True,
            "config": {"chat_id": "@bounds_channel"},
            "secrets": {"bot_token": "123456789:" + "A" * 35},
        },
        # Optional fields left empty: the form sends them as "".
        {
            "kind": "dzen", "title": "Дзен", "enabled": True,
            "config": {"channel_url": "", "author_name": ""},
        },
    ],
    ids=["max", "telegram", "dzen-empty-optional"],
)
def test_the_consoles_own_credential_payloads_still_save(
    admin: TestClient, surface_service: AINewsService, payload: dict
) -> None:
    created = admin.post("/api/surfaces", json=payload)
    assert created.status_code == 200, created.text
    surface_id = created.json()["surface_id"]
    # A correction of the title with every config field resent, secrets kept.
    updated = admin.patch(
        f"/api/surfaces/{surface_id}",
        json={key: value for key, value in payload.items() if key != "secrets"} | {"title": payload["title"] + " 2"},
    )
    assert updated.status_code == 200, updated.text


def _surface_publications(service: AINewsService) -> int:
    return _count(service, "surface_publications")


def test_a_surface_publication_moment_is_bounded_and_windowed(
    admin: TestClient, surface_service: AINewsService, telegram_surface: str, approved_draft
) -> None:
    """The desk refuses a moment in the past or beyond 90 days with
    `publish_time_invalid` (`site_publisher`); the surface route now answers
    the same way instead of a bare 400 for the past and nothing for the far
    future."""

    path = f"/api/moderation/{approved_draft.draft_id}/surfaces/publish"
    timezone = surface_service.settings.timezone
    now = utc_now_naive()
    far = format_local_datetime(now + timedelta(days=MAX_MANUAL_SCHEDULE_DAYS, hours=2), timezone)
    soon = format_local_datetime(now + timedelta(days=1), timezone)

    # A valid moment padded past 40 characters: the length alone refuses it.
    too_long = admin.post(path, json={"entity_kind": "post", "publish_at": soon.ljust(41)})
    assert _is_validation_refusal(too_long), too_long.text

    for moment in (far, "2020-01-01T09:00", "next friday evening", "0001-01-01T00:00"):
        refused = admin.post(path, json={"entity_kind": "post", "publish_at": moment, "request_id": f"bounds-{moment}"})
        assert refused.status_code == 422, (moment, refused.text)
        assert refused.json()["code"] == "publish_time_invalid", (moment, refused.text)

    assert _surface_publications(surface_service) == 0
