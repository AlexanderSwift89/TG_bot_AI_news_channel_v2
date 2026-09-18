"""The editorial gate on the surfaces, one delivery per click, and what "retry" may mean.

Three defects the Stage 1.1 review found in the surface contour (registry N-01,
N-02, N-10), written as expectations before the fixes (they were `xfail(strict)` for one
commit) and kept as the regression guard.

Owner's decision (2026-09-18): a material may go to a surface once it is
`approved` (or already `published` on the site) -- on the post's own schedule if
one is set, or by hand. Nothing in `awaiting_moderation` or `rejected` reaches a
channel, and a scheduled publication whose material is sent back to moderation
is disarmed.
"""

from __future__ import annotations

from datetime import timedelta
from urllib.error import URLError

import pytest
from fastapi.testclient import TestClient

from app.moderation_api import build_app
from app.service import AINewsService
from app.surface_service import (
    STATE_CLAIMED,
    STATE_FAILED,
    STATE_PUBLISHED,
    STATE_SCHEDULED,
)
from app.surfaces.base import (
    PublicationReceipt,
    RenderedPost,
    SurfaceError,
    TransientSurfaceError,
)
from app.surfaces.max import MaxPublisher
from app.time_utils import utc_now_naive


class _CountingPublisher:
    kind = "max"

    def __init__(self) -> None:
        self.deliveries = 0

    def check(self):  # pragma: no cover
        raise NotImplementedError

    def render(self, payload):
        return RenderedPost(text=payload.body, visible_length=len(payload.body), limit=100_000)

    def publish(self, rendered, *, idempotency_key):
        self.deliveries += 1
        return PublicationReceipt(external_id=str(self.deliveries), detail="ok")

    def retract(self, receipt):  # pragma: no cover
        raise NotImplementedError


@pytest.fixture()
def counting(monkeypatch) -> _CountingPublisher:
    publisher = _CountingPublisher()
    monkeypatch.setattr(
        "app.surface_service.build_publisher", lambda kind, *, secrets, config: publisher
    )
    return publisher


@pytest.fixture()
def awaiting_draft(surface_service: AINewsService, sample_raw_items):
    """A freshly generated draft: `awaiting_moderation`, nobody has looked at it."""

    draft = surface_service.ingest_and_prepare(sample_raw_items)
    assert draft.state == "awaiting_moderation"
    return draft


@pytest.fixture()
def api(surface_service: AINewsService, email_outbox, counting, signed_client) -> TestClient:
    app = build_app(settings=surface_service.settings, service=surface_service)
    return signed_client(app, surface_service)


# --- A. the gate --------------------------------------------------------------


def test_scheduling_an_unmoderated_draft_is_refused(
    surface_service: AINewsService, max_surface: str, awaiting_draft, counting
) -> None:
    with pytest.raises(ValueError, match="not approved"):
        surface_service.surfaces.schedule(
            surface_id=max_surface, entity_kind="post", entity_key=awaiting_draft.draft_id,
            publish_at=utc_now_naive() + timedelta(hours=1),
        )
    assert surface_service.surfaces._record(max_surface, "post", awaiting_draft.draft_id) is None


def test_publishing_an_unmoderated_draft_now_is_refused(
    surface_service: AINewsService, max_surface: str, awaiting_draft, counting
) -> None:
    with pytest.raises(ValueError, match="not approved"):
        surface_service.surfaces.publish_now(
            surface_id=max_surface, entity_kind="post", entity_key=awaiting_draft.draft_id,
            actor="moderator",
        )
    assert counting.deliveries == 0


def test_a_rejected_draft_is_refused_too(
    surface_service: AINewsService, max_surface: str, awaiting_draft, counting
) -> None:
    surface_service.moderate(
        draft_id=awaiting_draft.draft_id, request_id="gate-reject", action="reject", actor="moderator"
    )
    with pytest.raises(ValueError, match="not approved"):
        surface_service.surfaces.publish_now(
            surface_id=max_surface, entity_kind="post", entity_key=awaiting_draft.draft_id,
            actor="moderator",
        )
    assert counting.deliveries == 0


def test_the_route_answers_409_for_an_unmoderated_draft(
    api: TestClient, max_surface: str, awaiting_draft, counting
) -> None:
    response = api.post(
        f"/api/moderation/{awaiting_draft.draft_id}/surfaces/publish",
        json={"entity_kind": "post"},
    )
    assert response.status_code == 409, response.text
    assert counting.deliveries == 0


def test_an_approved_draft_still_goes_out(
    surface_service: AINewsService, max_surface: str, approved_draft, counting
) -> None:
    """The gate must not stop what the owner allowed: `approved` is enough."""

    result = surface_service.surfaces.publish_now(
        surface_id=max_surface, entity_kind="post", entity_key=approved_draft.draft_id,
        actor="moderator",
    )
    assert result["state"] == STATE_PUBLISHED
    assert counting.deliveries == 1


def test_sending_the_material_back_to_moderation_disarms_its_scheduled_publication(
    surface_service: AINewsService, max_surface: str, approved_draft, counting
) -> None:
    """Armed while approved, reopened before the moment: the dispatcher must
    not send it, and the row must not stay `scheduled` pointing at a moment
    that will come while the material is back on the desk."""

    surface_service.surfaces.schedule(
        surface_id=max_surface, entity_kind="post", entity_key=approved_draft.draft_id,
        publish_at=utc_now_naive() + timedelta(seconds=1),
    )
    surface_service.moderate(
        draft_id=approved_draft.draft_id, request_id="gate-reopen", action="reopen", actor="moderator"
    )
    assert surface_service._draft_state(approved_draft.draft_id) == "awaiting_moderation"

    surface_service.surfaces.dispatch_due(now=utc_now_naive() + timedelta(minutes=5))

    assert counting.deliveries == 0
    record = surface_service.surfaces._record(max_surface, "post", approved_draft.draft_id)
    assert record["state"] != STATE_SCHEDULED
    assert record["state"] != STATE_PUBLISHED


def test_dispatch_checks_the_gate_at_send_time_even_if_the_row_says_scheduled(
    surface_service: AINewsService, max_surface: str, approved_draft, counting
) -> None:
    """Belt and braces: a row that is `scheduled` for whatever reason while the
    material is not publishable is not delivered."""

    surface_service.surfaces.schedule(
        surface_id=max_surface, entity_kind="post", entity_key=approved_draft.draft_id,
        publish_at=utc_now_naive() - timedelta(seconds=1),
    )
    # Bypass every service path and flip the material state underneath.
    surface_service.db.conn.execute(
        "UPDATE post_drafts SET state = 'rejected' WHERE draft_id = ?", (approved_draft.draft_id,)
    )
    surface_service.db.conn.commit()

    surface_service.surfaces.dispatch_due()

    assert counting.deliveries == 0
    record = surface_service.surfaces._record(max_surface, "post", approved_draft.draft_id)
    assert record["state"] == STATE_FAILED
    assert "not approved" in str(record["last_error"])


# --- B. one delivery per click -----------------------------------------------


def test_scheduling_over_a_claimed_row_is_refused(
    surface_service: AINewsService, max_surface: str, approved_draft, counting
) -> None:
    """`SURFACE_ACTIONS[claimed]` is empty for a reason: the dispatcher is mid-send."""

    surface_service.surfaces.schedule(
        surface_id=max_surface, entity_kind="post", entity_key=approved_draft.draft_id,
        publish_at=utc_now_naive() - timedelta(seconds=1),
    )
    record = surface_service.surfaces._record(max_surface, "post", approved_draft.draft_id)
    assert surface_service.surfaces._claim(int(record["id"]), utc_now_naive()) is not None

    with pytest.raises(ValueError, match="claimed|отправк"):
        surface_service.surfaces.schedule(
            surface_id=max_surface, entity_kind="post", entity_key=approved_draft.draft_id,
            publish_at=utc_now_naive(),
        )
    assert surface_service.surfaces._record(max_surface, "post", approved_draft.draft_id)["state"] == STATE_CLAIMED


def test_the_same_request_id_publishes_once(
    api: TestClient, max_surface: str, approved_draft, counting
) -> None:
    """A retried click (same `request_id`) is the same click, not a second one."""

    body = {"entity_kind": "post", "surface_ids": [max_surface], "request_id": "web-surface-publish-1"}
    first = api.post(f"/api/moderation/{approved_draft.draft_id}/surfaces/publish", json=body)
    second = api.post(f"/api/moderation/{approved_draft.draft_id}/surfaces/publish", json=body)
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert counting.deliveries == 1
    assert second.json()["surfaces"][0]["state"] == STATE_PUBLISHED


# --- C. what "retry" may mean once the request has left --------------------------


def _max() -> MaxPublisher:
    return MaxPublisher(secrets={"bot_token": "t"}, config={"chat_id": "-70123456789012"})


def _rendered() -> RenderedPost:
    return RenderedPost(text="hello", visible_length=5, limit=4000)


@pytest.mark.parametrize(
    "failure",
    [TimeoutError("timed out"), URLError(TimeoutError("timed out"))],
    ids=["socket-timeout", "urlerror-timeout"],
)
def test_a_failure_after_the_message_may_have_left_is_not_retried(monkeypatch, failure) -> None:
    """A timeout on `POST /messages` does not say whether MAX got the message.
    Retrying it automatically is how a channel gets two copies; the row must
    end `failed` without a next attempt, and the text must say to look."""

    def fake_post_json(url, payload, **kwargs):
        raise failure

    monkeypatch.setattr("app.surfaces.max.post_json", fake_post_json)
    with pytest.raises(SurfaceError) as raised:
        _max().publish(_rendered(), idempotency_key="k")
    assert not isinstance(raised.value, TransientSurfaceError)


def test_a_refused_connection_is_still_retried(monkeypatch) -> None:
    """Nothing left the machine: retrying is safe and right."""

    def fake_post_json(url, payload, **kwargs):
        raise URLError(ConnectionRefusedError(111, "Connection refused"))

    monkeypatch.setattr("app.surfaces.max.post_json", fake_post_json)
    with pytest.raises(TransientSurfaceError):
        _max().publish(_rendered(), idempotency_key="k")


def test_a_rate_limit_is_retried_but_a_gateway_error_after_send_is_not(monkeypatch) -> None:
    from urllib.error import HTTPError

    def make(code: int, reason: str):
        def fake_post_json(url, payload, **kwargs):
            raise HTTPError(url, code, reason, hdrs=None, fp=None)
        return fake_post_json

    monkeypatch.setattr("app.surfaces.max.post_json", make(429, "Too Many Requests"))
    with pytest.raises(TransientSurfaceError):
        _max().publish(_rendered(), idempotency_key="k")

    monkeypatch.setattr("app.surfaces.max.post_json", make(502, "Bad Gateway"))
    with pytest.raises(SurfaceError) as raised:
        _max().publish(_rendered(), idempotency_key="k")
    assert not isinstance(raised.value, TransientSurfaceError)


def test_a_query_before_sending_keeps_the_broad_retry_rule(monkeypatch) -> None:
    """`getMe`/`check` never delivers anything: a 502 there is still transient."""

    from urllib.error import HTTPError

    def fake_get_json(url, **kwargs):
        raise HTTPError(url, 502, "Bad Gateway", hdrs=None, fp=None)

    monkeypatch.setattr("app.surfaces.max.get_json", fake_get_json)
    with pytest.raises(TransientSurfaceError):
        _max()._get("me")


# --- D. a version answers to the site text it was made from -------------------


def test_a_site_correction_marks_the_surface_version_stale(
    surface_service: AINewsService, max_surface: str, approved_draft, counting
) -> None:
    """The MAX version is written from the draft right after generation. When the
    moderator corrects the text on the site, the channel version does not
    follow by itself -- the console must say so, and a fresh Adapt clears it."""

    surfaces = surface_service.surfaces
    described = surfaces.adapt(
        surface_id=max_surface, entity_kind="post", entity_key=approved_draft.draft_id, actor="moderator"
    )
    assert described["has_override"] is True
    assert described["stale"] is False

    surface_service.edit_draft(
        draft_id=approved_draft.draft_id,
        request_id="stale-edit",
        actor="moderator",
        body_ru="Технологии: исправленный заголовок\n\nИсправленный на сайте текст поста.",
    )
    assert surfaces.describe(max_surface, "post", approved_draft.draft_id)["stale"] is True

    surfaces.adapt(
        surface_id=max_surface, entity_kind="post", entity_key=approved_draft.draft_id, actor="moderator"
    )
    assert surfaces.describe(max_surface, "post", approved_draft.draft_id)["stale"] is False


def test_a_version_without_a_fingerprint_is_not_reported_stale(
    surface_service: AINewsService, max_surface: str, approved_draft, counting
) -> None:
    """Versions written before fingerprints existed carry none; flagging every
    one of them would be noise, not a signal."""

    surfaces = surface_service.surfaces
    surfaces.adapt(
        surface_id=max_surface, entity_kind="post", entity_key=approved_draft.draft_id, actor="moderator"
    )
    surface_service.db.conn.execute(
        "UPDATE surface_content SET metadata_json = '{}' WHERE surface_id = ? AND entity_key = ?",
        (max_surface, approved_draft.draft_id),
    )
    surface_service.db.conn.commit()
    assert surfaces.describe(max_surface, "post", approved_draft.draft_id)["stale"] is False


# --- E. disabling a surface means stop, not hide ------------------------------


def test_disabling_a_surface_cancels_its_scheduled_publications(
    surface_service: AINewsService, max_surface: str, approved_draft, counting
) -> None:
    """A disabled surface used to keep its rows `scheduled`; re-enabling it a
    week later fired every overdue one at once. Now disabling takes them off
    the calendar, and the account says how many it would take."""

    surfaces = surface_service.surfaces
    surfaces.schedule(
        surface_id=max_surface, entity_kind="post", entity_key=approved_draft.draft_id,
        publish_at=utc_now_naive() + timedelta(days=7),
    )
    account = surfaces.serialize_account(surfaces.account(max_surface))
    assert account["pending_count"] == 1

    surfaces.save_account(
        surface_id=max_surface, kind="max", title=account["title"], enabled=False,
        config=account["config"], secrets=None, actor="admin",
    )
    record = surfaces._record(max_surface, "post", approved_draft.draft_id)
    assert record["state"] == "idle"
    assert record["scheduled_at"] is None

    surfaces.save_account(
        surface_id=max_surface, kind="max", title=account["title"], enabled=True,
        config=account["config"], secrets=None, actor="admin",
    )
    surfaces.dispatch_due(now=utc_now_naive() + timedelta(days=8))
    assert counting.deliveries == 0
