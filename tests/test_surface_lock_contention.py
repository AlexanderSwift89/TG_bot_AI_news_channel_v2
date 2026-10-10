"""A slow surface must not stop the rest of the service.

The sibling of `tests/test_lock_contention.py`, for the same reason and by the
same method. Publishing to a surface is a round trip to somebody else's API, and
there are now several of them per material. If any of it ran under `db.lock`,
one unreachable Telegram would queue every authenticated request behind a
30-second timeout -- and the scheduler runs this loop every 30 seconds.

`TestClient` is single-threaded and never contends the lock, so this uses
threads directly. It is the only thing standing between a future refactor that
moves the dispatch back inside `run_scheduler_tick` -- which is `@synchronized` --
and a service that stops answering while it talks to Telegram.

The other lock a channel takes is `generation_lock`, for the model calls of an
adaptation; the section at the end holds that one to its order.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.service import AINewsService
from app.surfaces.base import PublicationReceipt, RenderedPost
from app.time_utils import utc_now_naive


class _BlockingPublisher:
    kind = "telegram"

    def __init__(self, started: threading.Event, release: threading.Event) -> None:
        self.started = started
        self.release = release

    def check(self):  # pragma: no cover - not the subject here
        raise NotImplementedError

    def render(self, payload):
        return RenderedPost(text=payload.body, visible_length=len(payload.body), limit=100_000)

    def publish(self, rendered, *, idempotency_key):
        self.started.set()
        assert self.release.wait(timeout=10), "the test never released the publisher"
        return PublicationReceipt(external_id="1", detail="ok")

    def retract(self, receipt):  # pragma: no cover - not the subject here
        raise NotImplementedError


def test_a_hanging_surface_does_not_hold_the_database_lock(
    surface_service: AINewsService, telegram_surface: str, approved_draft, monkeypatch
) -> None:
    started = threading.Event()
    release = threading.Event()
    monkeypatch.setattr(
        "app.surface_service.build_publisher",
        lambda kind, *, secrets, config: _BlockingPublisher(started, release),
    )

    surface_service.surfaces.schedule(
        surface_id=telegram_surface, entity_kind="post",
        entity_key=approved_draft.draft_id,
        publish_at=utc_now_naive() - timedelta(seconds=1),
    )

    worker = threading.Thread(target=surface_service.surfaces.dispatch_due, daemon=True)
    worker.start()
    try:
        assert started.wait(timeout=10), "the dispatch never reached the publisher"

        # The publisher is parked mid-send. Any other caller must still get through.
        acquired = surface_service.db.lock.acquire(timeout=5)
        assert acquired, "the surface dispatch held db.lock across an outbound call"
        surface_service.db.lock.release()
    finally:
        release.set()
        worker.join(timeout=10)


# The order and lock discipline of the loop itself are asserted behaviourally in
# `tests/test_runtime_scheduler.py`; the source-text check that stood here passed
# or failed on how the line was spelled, not on what it did.


# --- A channel version and the generator lock --------------------------------
#
# The generator is one object for every owner. `owner_generation` writes the
# owner's provider selection, tuning preset and topic plan into it, and the
# generator serves whoever holds `generation_lock`. An adaptation that entered
# its owner first and queued for the lock second would re-point a generation
# already running for somebody else: the rest of that generation would go out
# under the adapting owner's provider and preset, and the ledger would not show
# it -- the paying account is a context variable of each thread and stays right.

MODERATOR = "moderator:editor.two"


@pytest.fixture()
def moderator_id(surface_service: AINewsService) -> str:
    account_id = new_account_id()
    surface_service.db.insert_account(
        account_id=account_id,
        login="editor.two",
        role=ROLE_MODERATOR,
        password_hash=hash_password("a-lock-order-password"),
        email="editor.two@ainewsdesk.ru",
    )
    return account_id


@pytest.fixture()
def their_channel(
    surface_service: AINewsService, moderator_id: str, sample_raw_items
) -> tuple[str, str]:
    """`(surface_id, draft_id)`: a moderator's Telegram channel and their approved post.

    The moderator runs a preset of their own that pins the local provider, so
    the two owners' settings differ without a key to any network. The channel
    is created after the post, so writing the post queued no adaptation.
    """

    surface_service.editorial_for(moderator_id).update_generation_profile(
        {
            "active_preset_id": "night",
            "presets": [
                {
                    "id": "night",
                    "name": "Ночной выпуск",
                    "content_provider": "local",
                    "content_model": "",
                    "image_provider": "local",
                    "image_model": "",
                    "text_params": {},
                    "image_params": {},
                }
            ],
        },
        actor=MODERATOR,
    )
    draft = surface_service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date="2026-09-14", owner_account_id=moderator_id
    )
    surface_service.moderate(draft.draft_id, "lock-order-approve", "approve", MODERATOR)
    account = surface_service.surfaces.save_account(
        surface_id=None, kind="telegram", title="@their_channel", enabled=True,
        config={"chat_id": "@their_channel"}, secrets={"bot_token": "123456789:THEIRTOKEN"},
        actor=MODERATOR, owner_account_id=moderator_id,
    )
    return str(account["surface_id"]), draft.draft_id


class _AnnouncedLock:
    """The lock a channel version takes, saying when it is asked for.

    It wraps the real lock, so the wait is real. What it adds is the moment:
    without it the test could not tell an adaptation that waits for the lock
    from one that has not reached it yet, and either outcome would be timing.
    """

    def __init__(self, lock, asked: threading.Event) -> None:
        self.lock = lock
        self.asked = asked

    def __enter__(self):
        self.asked.set()
        return self.lock.__enter__()

    def __exit__(self, *exc_info):
        return self.lock.__exit__(*exc_info)


def _in_force(service: AINewsService) -> tuple[str, str]:
    """The content provider and the preset the shared generator holds right now."""

    generator = service.generator
    return generator.content_provider_override or "auto", generator.active_preset().id


def _chosen(service: AINewsService, owner: str | None) -> tuple[str, str]:
    """The same two, as `owner` chose them."""

    editorial = service.editorial_for(owner)
    return str(editorial.provider_settings()["content_provider"]), editorial.active_preset().id


def _adapt(service: AINewsService, surface_id: str, draft_id: str) -> None:
    service.surfaces.adapt(
        surface_id=surface_id, entity_kind="post", entity_key=draft_id, actor=MODERATOR,
    )


def _review(service: AINewsService, surface_id: str, draft_id: str) -> None:
    service.surfaces.review(
        surface_id=surface_id, entity_kind="post", entity_key=draft_id,
        actor=MODERATOR, rounds=1, request_id="lock-order-review",
    )


@pytest.mark.xfail(strict=True, reason="a channel version enters its owner before generation_lock")
@pytest.mark.parametrize("channel_version", [_adapt, _review], ids=["adapt", "review"])
def test_a_channel_version_waits_for_the_generator_before_applying_its_owners_settings(
    surface_service: AINewsService, moderator_id: str, their_channel, monkeypatch, channel_version
) -> None:
    """The administrator's day is inside a model call when a moderator adapts their post.

    The adaptation has to wait for the generator before it writes its owner's
    settings into it: the day's call comes back to the provider and the preset
    it was sent under, and the adaptation, once it runs, runs under its own.
    """

    service = surface_service
    surface_id, theirs = their_channel
    admin = service.admin_account_id
    # Two owners who chose alike would let this pass on any code.
    assert _chosen(service, admin) != _chosen(service, moderator_id)

    # The channel version's model calls, answered here. The review needs a
    # version to work on and a provider with an editor; the adaptation ignores both.
    seen_by_channel: list[tuple[str, str]] = []

    def channel_model(*_args, **_kwargs) -> str:
        seen_by_channel.append(_in_force(service))
        return "Версия для канала."

    monkeypatch.setattr(service.generator, "adapt_for_surface", channel_model)
    monkeypatch.setattr(service.generator, "run_messenger_editorial_review", channel_model)
    monkeypatch.setattr(service.generator, "resolve_review_provider", lambda: "deepseek")
    service.surfaces.save_override(
        surface_id=surface_id, entity_kind="post", entity_key=theirs,
        title=None, body="Версия для канала.", image_url=None,
        adapted_by="manual", actor=MODERATOR,
    )

    # The administrator's day, held inside its first model call.
    started, release, asked = threading.Event(), threading.Event(), threading.Event()
    seen_by_day: list[tuple[str, str]] = []
    write = service.generator.generate_post

    def day_model(*args, **kwargs):
        seen_by_day.append(_in_force(service))
        started.set()
        assert release.wait(timeout=10), "the test never released the provider"
        seen_by_day.append(_in_force(service))
        return write(*args, **kwargs)

    monkeypatch.setattr(service.generator, "generate_post", day_model)
    monkeypatch.setattr(
        service.surfaces, "_adapt_call", _AnnouncedLock(service.surfaces._adapt_call, asked)
    )
    friday_morning = datetime(2026, 9, 11, 7, 0, tzinfo=ZoneInfo(service.settings.timezone))
    failures: list[BaseException] = []

    def thread(work) -> threading.Thread:
        def run() -> None:
            try:
                work()
            except BaseException as exc:  # noqa: BLE001 - re-raised in the main thread
                failures.append(exc)

        return threading.Thread(target=run, daemon=True)

    day = thread(lambda: service.generate_daily_draft_now(now=friday_morning))
    channel = thread(lambda: channel_version(service, surface_id, theirs))
    day.start()
    try:
        assert started.wait(timeout=10), "the day never reached the model"
        channel.start()
        assert asked.wait(timeout=10), "the channel version never asked for the generator"
    finally:
        release.set()
        for worker in (day, channel):
            if worker.ident is not None:
                worker.join(timeout=15)

    assert not failures, failures
    # The day's call came back to the settings it was sent under...
    assert set(seen_by_day) == {_chosen(service, admin)}
    # ...and the channel version ran under its owner's, once the generator was free.
    assert seen_by_channel == [_chosen(service, moderator_id)]
