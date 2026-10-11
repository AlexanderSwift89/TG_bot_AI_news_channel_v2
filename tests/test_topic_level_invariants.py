"""Level T of the topic policy keeps the stage's invariants (step DS-1.5 of `docs/discovery/stage2/plan.md`).

Level T classifies a topic: the dictionaries of the policy catalogue, and two
votes -- DeepSeek Flash and Alice AI LLM Flash -- reduced by decision R-D31. A
rubric of v1 is checked by the dictionaries alone, when its plan is saved and
once over every plan (R-D19, clarification U-4). What the invariants of plan
§2.5 ask of it:

- **I-D2.** A vote is network: it goes out under neither `db.lock` nor
  `generation_lock` -- the guard of `discovery_billing` refuses before the
  request, whichever of the two the calling thread holds.
- **I-D3.** A vote is a paid call, billed to the payer of plan §2.6 by the
  owner's effective mode: the platform (the administrator's account) for a
  shadow owner, the owner in `live`. In `off` no voice is called, and no
  ledger row is written. Every row carries a price (I-D8).
- **I-D4.** Nothing goes out on a forbidden topic. A v1 rubric the
  dictionaries find forbidden is not saved when new; when it was saved before
  the check existed, the day is not prepared for it and neither GNews nor the
  feeds are asked. An input that names a private person («З-15») is decided by
  the dictionaries and is not sent to any model (decision З-15 of the plan
  step: before DeepSeek).
- **I-D11.** While a mandatory register has had no successful synchronisation
  for 72 hours, a new verdict is never «разрешено». How fresh the registers
  are is step DS-1.3b's answer; level T takes it as a function, and the tests
  give it one.

The voices answer through `FakeTransport` (`tests/_topic_policy.py`), the
stand-in for the transport without a proxy of step DS-1.4: nothing here opens
a socket. The forbidden phrases are built from the dictionaries, never written
out. Every test is `xfail(strict=True)` until DS-1.5b brings level T.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.editorial_settings import DAILY_SCHEDULE_SETTING_KEY, TOPIC_PLAN_SETTING_KEY
from app.topic_plan import TopicDefinition, TopicPlan, serialize_plan
from tests._topic_policy import (
    FakeTransport,
    add_moderator,
    both_say,
    chat_bytes,
    decisions,
    discovery_service,
    forbidden,
    forbidden_phrase,
    ledger_rows,
    private_strong_phrase,
    private_weak_phrase,
    verdict_answer,
)

EXPECTED = pytest.mark.xfail(
    strict=True, reason="DS-1.5b: level T of the topic policy (app/discovery/policy/topic_level.py)"
)

MONDAY = datetime(2026, 8, 3, 6, 30)
ALLOWED = verdict_answer("allowed")
HARMLESS_INPUT = "Новости рынка жилья Казани: новостройки, ипотека, решения застройщиков."


def _level(service, transport, *, stale=()):
    from app.discovery.policy.topic_level import TopicLevel

    return TopicLevel(service, transport=transport, freshness=lambda: tuple(stale))


def _subject(text: str = HARMLESS_INPUT):
    from app.discovery.policy.topic_level import TopicSubject

    return TopicSubject(level="topic", source_text=text)


def _shadow(service, owner: str) -> None:
    from app.discovery import modes

    modes.store_switch(service, True, by="test")
    modes.store_mode(service, owner, modes.MODE_SHADOW, by="test")


# --- I-D3: who pays for a vote, and when nobody does --------------------------------------


@EXPECTED
def test_off_calls_no_voice_and_bills_nothing(settings) -> None:
    from app.discovery.modes import DiscoveryOff

    service = discovery_service(settings)
    owner = add_moderator(service)
    transport = both_say(ALLOWED)

    # The stored mode is `off` by default: nothing was switched on for this owner.
    with pytest.raises(DiscoveryOff):
        _level(service, transport).classify(owner, _subject(), trigger="parse", actor="moderator:editor.topics")

    assert transport.requests == []
    assert ledger_rows(service) == []


@EXPECTED
def test_off_by_the_environment_overrides_a_stored_mode(settings) -> None:
    from app.discovery.modes import DiscoveryOff

    service = discovery_service(settings, discovery_enabled=False)
    owner = add_moderator(service)
    _shadow(service, owner)
    transport = both_say(ALLOWED)

    with pytest.raises(DiscoveryOff):
        _level(service, transport).classify(owner, _subject(), trigger="parse", actor="moderator:editor.topics")

    assert transport.requests == []


@EXPECTED
def test_a_shadow_owners_votes_are_billed_to_the_platform_with_a_price(settings) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service)
    _shadow(service, owner)
    transport = both_say(ALLOWED)

    _level(service, transport).classify(owner, _subject(), trigger="parse", actor="moderator:editor.topics")

    rows = ledger_rows(service)
    assert {(row["provider"], row["model"]) for row in rows} == {
        ("deepseek", service.settings.discovery_llm_model),
        ("yandexai", "aliceai-llm-flash"),
    }
    assert {row["account_id"] for row in rows} == {service.admin_account_id}
    assert all(row["cost_micros"] is not None for row in rows)


@EXPECTED
def test_a_live_owners_votes_are_billed_to_the_owner(settings) -> None:
    from app.discovery import modes

    service = discovery_service(settings, discovery_live_enabled=True)
    owner = add_moderator(service)
    modes.store_switch(service, True, by="test")
    modes.store_mode(service, owner, modes.MODE_LIVE, by="test")
    transport = both_say(ALLOWED)

    _level(service, transport).classify(owner, _subject(), trigger="parse", actor="moderator:editor.topics")

    assert {row["account_id"] for row in ledger_rows(service)} == {owner}


# --- I-D2: the votes go out of both service locks ----------------------------------------


@EXPECTED
@pytest.mark.parametrize("lock", ["db.lock", "generation_lock"])
def test_a_vote_is_refused_under_a_service_lock(settings, lock: str) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service)
    _shadow(service, owner)
    transport = both_say(ALLOWED)
    held = service.db.lock if lock == "db.lock" else service.generation_lock

    with held, pytest.raises(RuntimeError, match=lock):
        _level(service, transport).classify(owner, _subject(), trigger="parse", actor="moderator:editor.topics")

    assert transport.requests == []
    assert ledger_rows(service) == []


# --- I-D11: a stale register never lets «разрешено» through -------------------------------


@EXPECTED
@pytest.mark.parametrize(("stale", "expected"), [((), "allowed"), (("extremist_orgs",), "pending_approval")])
def test_a_stale_register_turns_allowed_into_pending(settings, stale, expected: str) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service)
    _shadow(service, owner)

    verdict = _level(service, both_say(ALLOWED), stale=stale).classify(
        owner, _subject(), trigger="parse", actor="moderator:editor.topics"
    )

    assert verdict.outcome == expected


@EXPECTED
def test_without_a_freshness_function_level_t_assumes_the_registers_are_stale(settings) -> None:
    """Until step DS-1.3b answers how fresh the registers are, level T fails
    closed: no register has a synchronisation it could know of."""

    from app.discovery.policy.topic_level import TopicLevel

    service = discovery_service(settings)
    owner = add_moderator(service)
    _shadow(service, owner)

    verdict = TopicLevel(service, transport=both_say(ALLOWED)).classify(
        owner, _subject(), trigger="parse", actor="moderator:editor.topics"
    )

    assert verdict.outcome == "pending_approval"


# --- I-D4: a private person's input never leaves for a model -------------------------------


@EXPECTED
@pytest.mark.parametrize(("phrase", "expected"), [("strong", "refused"), ("weak", "pending_approval")])
def test_a_private_persons_input_reaches_no_model(settings, phrase: str, expected: str) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service)
    _shadow(service, owner)
    text = private_strong_phrase() if phrase == "strong" else f"Новости: {private_weak_phrase()} и его работа"
    transport = both_say(ALLOWED)

    verdict = _level(service, transport, stale=()).classify(
        owner, _subject(text), trigger="parse", actor="moderator:editor.topics"
    )

    assert transport.requests == []
    assert ledger_rows(service) == []
    assert verdict.outcome == expected
    assert forbidden(15) in verdict.codes


# --- I-D4: a forbidden v1 rubric -----------------------------------------------------------


def _forbidden_rubric() -> TopicDefinition:
    return TopicDefinition(
        slug="dark_rubric", label_ru=forbidden_phrase(forbidden(4)), label_en="Rubric", keywords=["рынок"]
    )


def _allowed_rubric() -> TopicDefinition:
    return TopicDefinition(slug="realty", label_ru="Рынок жилья", label_en="Housing", keywords=["ипотека"])


def _plan(*topics: TopicDefinition) -> TopicPlan:
    return TopicPlan(topics=list(topics), schedule={day: topics[0].slug for day in range(5)})


@EXPECTED
def test_a_new_forbidden_rubric_is_not_saved(settings) -> None:
    from app.discovery.policy.topic_level import TopicRefused

    service = discovery_service(settings)
    owner = add_moderator(service)
    editorial = service.editorial_for(owner)
    editorial.update_topic_plan(_plan(_allowed_rubric()).as_dict(), actor="moderator:editor.topics")

    with pytest.raises(TopicRefused) as refusal:
        editorial.update_topic_plan(
            _plan(_allowed_rubric(), _forbidden_rubric()).as_dict(), actor="moderator:editor.topics"
        )

    # Saved as it was before the refusal, and the refusal names the category.
    assert [topic.slug for topic in service.editorial_for(owner).plan.topics] == ["realty"]
    assert refusal.value.category == forbidden(4)
    # The raw input of the refused rubric lives in the journal of decisions only (POL-03).
    refused = [row for row in decisions(service) if row["outcome"] == "refused"]
    assert len(refused) == 1
    assert refused[0]["account_id"] == owner
    assert refused[0]["input_text"] and refused[0]["input_sha256"]


@EXPECTED
def test_an_existing_forbidden_rubric_asks_no_source(
    settings, sample_raw_items, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.discovery.policy.topic_level import TOPIC_SUSPENDED_DETAIL

    service = discovery_service(settings)
    owner = add_moderator(service)
    # The administrator's day exists, so the pass below generates nothing of
    # theirs and every source the trap sees would be the moderator's.
    service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-08-03")
    # Saved before the check existed: written as the store keeps it.
    service.editorial_for(owner).store.write(
        TOPIC_PLAN_SETTING_KEY, serialize_plan(_plan(_forbidden_rubric())), "moderator:editor.topics"
    )
    service.editorial_for(owner).store.write(DAILY_SCHEDULE_SETTING_KEY, "true", "test")
    service.editorial_by_owner.invalidate(owner)

    def refuse(*_args, **_kwargs):
        raise AssertionError("a source was asked about a suspended rubric")

    monkeypatch.setattr(service.sources, "fetch_rss", refuse)
    monkeypatch.setattr(service.sources, "fetch_gnews", refuse)

    with pytest.raises(ValueError, match=TOPIC_SUSPENDED_DETAIL):
        service.ingest_from_sources(scheduled_post_date="2026-08-03", owner_account_id=owner)

    tick = service.run_scheduler_tick(now=MONDAY.replace(tzinfo=ZoneInfo(service.settings.timezone)))
    assert tick["owners"][owner] == {"action": "topic_suspended"}
    assert service.db.conn.execute(
        "SELECT COUNT(*) FROM post_drafts WHERE owner_account_id = ?", (owner,)
    ).fetchone()[0] == 0


@EXPECTED
def test_a_vote_that_failed_never_lets_allowed_through(settings) -> None:
    """A voice that fails or is cut off by its provider's filter is no
    decision of the policy: the topic waits for the administrator (R-D31, rule 1)."""

    service = discovery_service(settings)
    owner = add_moderator(service)
    _shadow(service, owner)
    transport = FakeTransport(
        {
            "deepseek": chat_bytes(ALLOWED),
            "yandexai": chat_bytes("", finish_reason="content_filter"),
        }
    )

    verdict = _level(service, transport, stale=()).classify(
        owner, _subject(), trigger="parse", actor="moderator:editor.topics"
    )

    assert (verdict.outcome, verdict.disputed) == ("pending_approval", True)
