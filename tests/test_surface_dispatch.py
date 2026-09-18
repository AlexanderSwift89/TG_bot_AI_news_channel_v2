"""Claiming, retrying, and refusing to guess.

Telegram has no idempotency key, so the only thing standing between a crash and
a second copy of a post in a public channel is the rule that an interrupted
dispatch is never retried automatically. That rule, and the backoff around it,
is what this file pins. MAX has the same gap: no idempotency key either.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.service import AINewsService
from app.surface_service import (
    STATE_CLAIMED,
    STATE_IDLE,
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
from app.time_utils import utc_now_naive


class _ScriptedPublisher:
    """A surface that fails or succeeds on command, and counts its deliveries."""

    kind = "telegram"

    def __init__(self, outcomes: list[object]) -> None:
        self.outcomes = list(outcomes)
        self.deliveries = 0

    def check(self):  # pragma: no cover - not the subject here
        raise NotImplementedError

    def render(self, payload):
        return RenderedPost(text=payload.body, visible_length=len(payload.body), limit=100_000)

    def publish(self, rendered, *, idempotency_key):
        self.deliveries += 1
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if isinstance(outcome, Exception):
            raise outcome
        return PublicationReceipt(external_id=str(self.deliveries), detail="ok")

    def retract(self, receipt):  # pragma: no cover - not the subject here
        raise NotImplementedError


@pytest.fixture()
def scripted(monkeypatch):
    def _install(*outcomes) -> _ScriptedPublisher:
        publisher = _ScriptedPublisher(list(outcomes))
        monkeypatch.setattr(
            "app.surface_service.build_publisher",
            lambda kind, *, secrets, config: publisher,
        )
        return publisher

    return _install


def _arm(service: AINewsService, surface_id: str, draft_id: str) -> int:
    service.surfaces.schedule(
        surface_id=surface_id, entity_kind="post", entity_key=draft_id,
        publish_at=utc_now_naive() - timedelta(seconds=1),
    )
    return int(service.surfaces._record(surface_id, "post", draft_id)["id"])


def test_a_due_publication_is_delivered_once(
    surface_service: AINewsService, telegram_surface: str, approved_draft, scripted
) -> None:
    publisher = scripted(None)
    _arm(surface_service, telegram_surface, approved_draft.draft_id)

    surface_service.surfaces.dispatch_due()

    assert publisher.deliveries == 1
    record = surface_service.surfaces.describe(telegram_surface, "post", approved_draft.draft_id)
    assert record["state"] == STATE_PUBLISHED


def test_a_second_pass_does_not_deliver_it_again(
    surface_service: AINewsService, telegram_surface: str, approved_draft, scripted
) -> None:
    """The property that keeps a slow scheduler from double-posting."""

    publisher = scripted(None, None)
    _arm(surface_service, telegram_surface, approved_draft.draft_id)

    surface_service.surfaces.dispatch_due()
    surface_service.surfaces.dispatch_due()

    assert publisher.deliveries == 1


def test_a_claim_can_only_be_won_once(
    surface_service: AINewsService, telegram_surface: str, approved_draft, scripted
) -> None:
    scripted(None)
    record_id = _arm(surface_service, telegram_surface, approved_draft.draft_id)
    now = utc_now_naive()

    first = surface_service.surfaces._claim(record_id, now)
    second = surface_service.surfaces._claim(record_id, now)

    assert first is not None
    assert second is None


def test_a_transient_failure_is_retried_after_a_delay(
    surface_service: AINewsService, telegram_surface: str, approved_draft, scripted
) -> None:
    publisher = scripted(TransientSurfaceError("HTTP 502 Bad Gateway"), None)
    _arm(surface_service, telegram_surface, approved_draft.draft_id)

    surface_service.surfaces.dispatch_due()

    record = surface_service.surfaces._record(telegram_surface, "post", approved_draft.draft_id)
    assert record["state"] == STATE_FAILED
    assert record["next_attempt_at"], "a transient failure must leave a retry armed"

    # Not yet due, so the next pass leaves it alone...
    surface_service.surfaces.dispatch_due()
    assert publisher.deliveries == 1

    # ...and once the backoff has elapsed, it goes out.
    surface_service.surfaces.dispatch_due(now=utc_now_naive() + timedelta(hours=2))
    assert publisher.deliveries == 2
    state = surface_service.surfaces.describe(telegram_surface, "post", approved_draft.draft_id)
    assert state["state"] == STATE_PUBLISHED


def test_a_permanent_failure_is_not_retried(
    surface_service: AINewsService, telegram_surface: str, approved_draft, scripted
) -> None:
    """A 400 will not improve on a second attempt; only a human can fix it."""

    publisher = scripted(SurfaceError("Telegram: chat not found"))
    _arm(surface_service, telegram_surface, approved_draft.draft_id)

    surface_service.surfaces.dispatch_due()

    record = surface_service.surfaces._record(telegram_surface, "post", approved_draft.draft_id)
    assert record["state"] == STATE_FAILED
    assert record["next_attempt_at"] is None

    surface_service.surfaces.dispatch_due(now=utc_now_naive() + timedelta(days=1))
    assert publisher.deliveries == 1


def test_retries_stop_at_the_configured_ceiling(
    surface_service: AINewsService, telegram_surface: str, approved_draft, scripted
) -> None:
    publisher = scripted(*[TransientSurfaceError("HTTP 503") for _ in range(6)])
    _arm(surface_service, telegram_surface, approved_draft.draft_id)

    moment = utc_now_naive()
    for _ in range(6):
        surface_service.surfaces.dispatch_due(now=moment)
        moment += timedelta(hours=2)

    assert publisher.deliveries == surface_service.settings.surface_max_attempts
    record = surface_service.surfaces._record(telegram_surface, "post", approved_draft.draft_id)
    assert record["next_attempt_at"] is None


def test_an_interrupted_dispatch_stops_and_asks_for_a_human(
    surface_service: AINewsService, telegram_surface: str, approved_draft, scripted
) -> None:
    """The rule that exists because Telegram and MAX have no idempotency key.

    A row left in `claimed` means the process died around the send, and nothing
    on our side can tell "never sent" from "sent, reply lost". Retrying resolves
    that by guessing, and half the guesses put a duplicate in a public channel.
    """

    publisher = scripted(None)
    record_id = _arm(surface_service, telegram_surface, approved_draft.draft_id)
    surface_service.surfaces._claim(record_id, utc_now_naive())

    lease = surface_service.settings.surface_claim_lease_seconds
    later = utc_now_naive() + timedelta(seconds=lease + 60)
    surface_service.surfaces.dispatch_due(now=later)

    record = surface_service.surfaces._record(telegram_surface, "post", approved_draft.draft_id)
    assert record["state"] == STATE_FAILED
    assert record["next_attempt_at"] is None, "an ambiguous send must not retry itself"
    assert "прервана" in record["last_error"]
    assert publisher.deliveries == 0

    # And it stays put on every later pass until someone acts.
    surface_service.surfaces.dispatch_due(now=later + timedelta(days=1))
    assert publisher.deliveries == 0


def test_a_claim_inside_its_lease_is_left_alone(
    surface_service: AINewsService, telegram_surface: str, approved_draft, scripted
) -> None:
    scripted(None)
    record_id = _arm(surface_service, telegram_surface, approved_draft.draft_id)
    surface_service.surfaces._claim(record_id, utc_now_naive())

    surface_service.surfaces.dispatch_due(now=utc_now_naive() + timedelta(seconds=5))

    record = surface_service.surfaces._record(telegram_surface, "post", approved_draft.draft_id)
    assert record["state"] == STATE_CLAIMED


def test_one_failing_surface_does_not_stop_another(
    surface_service: AINewsService, telegram_surface: str, approved_draft, monkeypatch
) -> None:
    dzen = surface_service.surfaces.save_account(
        surface_id=None, kind="dzen", title="Дзен", enabled=True,
        config={}, secrets={"feed_token": "t"}, actor="tester",
    )["surface_id"]

    good = _ScriptedPublisher([None])
    bad = _ScriptedPublisher([SurfaceError("boom")])

    def _build(kind, *, secrets, config):
        return bad if kind == "telegram" else good

    monkeypatch.setattr("app.surface_service.build_publisher", _build)
    _arm(surface_service, telegram_surface, approved_draft.draft_id)
    _arm(surface_service, dzen, approved_draft.draft_id)

    surface_service.surfaces.dispatch_due()

    states = {
        entry["surface_id"]: entry["state"]
        for entry in surface_service.surfaces.describe_all("post", approved_draft.draft_id)
    }
    assert states[telegram_surface] == STATE_FAILED
    assert states[dzen] == STATE_PUBLISHED


def test_dispatch_does_nothing_when_surfaces_are_switched_off(
    service: AINewsService, sample_raw_items
) -> None:
    """An installation without surfaces must behave as it did before they existed."""

    assert service.settings.surfaces_enabled is False
    assert service.surfaces.dispatch_due() == []


def test_a_disabled_surface_is_never_dispatched(
    surface_service: AINewsService, telegram_surface: str, approved_draft, scripted
) -> None:
    publisher = scripted(None)
    _arm(surface_service, telegram_surface, approved_draft.draft_id)
    surface_service.surfaces.save_account(
        surface_id=telegram_surface, kind="telegram", title="@test_channel",
        enabled=False, config={"chat_id": "@test_channel"}, secrets=None, actor="admin",
    )

    surface_service.surfaces.dispatch_due()

    assert publisher.deliveries == 0
    record = surface_service.surfaces._record(telegram_surface, "post", approved_draft.draft_id)
    # Disabling takes the schedule off the calendar (registry N-20): the row
    # goes back to idle, and re-enabling does not fire the overdue moment.
    assert record["state"] == STATE_IDLE
    assert record["scheduled_at"] is None
