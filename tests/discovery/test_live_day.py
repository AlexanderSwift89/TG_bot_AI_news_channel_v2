"""The day of `live` at the seam of the tick (step DS-3.6b), beyond the expectations of step DS-3.6a.

`docs/discovery/stage2/plan.md` §2.4, §2.5 (I-D1, I-D5, I-D7), §5; decisions
R-D7 and R-D29; change `discovery-selection-v1`; `app/discovery/desk.py`.
`tests/discovery/test_tick_seam.py` holds the expectations step DS-3.6a wrote
before the seam; here:

- the draft is the issue of a ranked pool, in its slots, and names its run,
  the numbers of its ladder and the texts it was written from;
- a thin day writes no draft and waits on the owner's desk -- a state of the
  day, never red;
- a stored `live` while v2 is switched off takes the owner's fallback (plan
  §2.4, rule 1), and the grace past `G` is the schedule's;
- a later attempt of the day still going is waited for, and its pool is the
  day's once it is cut;
- the moderator's decision on a draft of a pool keeps its texts 72 hours more
  (R-D7);
- the author reads a source's lead whole, the prompt log keeps 300 characters
  of it, and a draft of v1 quotes its 400 as before (I-D7, R-D29);
- a publisher's refusal reaches the draft of a pool too.

Nothing reaches a network (`tests/conftest.py`); every site and name is invented.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import pytest

from app.config import Settings
from app.discovery import desk as dk
from app.discovery import modes, publishers
from app.discovery import schedule as sch
from app.discovery.store import PoolEntry, commit_pool
from app.models import RawNewsItem
from app.service import AINewsService
from app.time_utils import utc_now_naive
from tests.discovery.test_tick_seam import (
    DAY,
    FETCHED,
    _admin,
    _admin_day_done,
    _article,
    _at,
    _drafts,
    _entries,
    _marker,
    _moderator,
    _news_counts,
    _pool,
    _run,
    _service,
    _topic,
)


def _ranked(entries: list[PoolEntry]) -> list[PoolEntry]:
    """The entries as the ranking of step DS-3.3 leaves them: an issue of two in its slots -- the second first --, then the rest."""

    places = [("issue", 2), ("issue", 1), ("reserve", None), ("story", None)]
    ranked = []
    for entry, (place, slot) in zip(entries, places, strict=True):
        features = {**entry.features, "pool": place}
        if slot is not None:
            features["slot"] = slot
        ranked.append(replace(entry, features=features))
    return ranked


def _counters(service: AINewsService, run_id: str, counters: dict[str, Any]) -> None:
    service.db.conn.execute("UPDATE discovery_runs SET counters_json = ? WHERE run_id = ?", (json.dumps(counters), run_id))
    service.db.conn.commit()


def _attempt(service: AINewsService, owner: str, slug: str, attempt: int, *, generate_at: str) -> str:
    """A later attempt of the day's run still going -- «Искать заново» (step DS-3.7) -- with a draft window of its own."""

    run_id = str(uuid.uuid4())
    service.db.conn.execute(
        "INSERT INTO discovery_runs(run_id, account_id, payer_account_id, mode, post_date, topic_slug, brief_version, "
        "policy_version, attempt, trigger, state, submit_at, cutoff_at, generate_at, claimed_at, params_json, counters_json, "
        "trace_json, created_at, updated_at) VALUES(?, ?, ?, 'live', ?, ?, 1, 1, ?, 'search_again', 'collecting', ?, ?, ?, ?, "
        "'{}', '{}', '[]', ?, ?)",
        (run_id, owner, owner, DAY, slug, attempt, generate_at, generate_at, generate_at, generate_at, generate_at, generate_at),
    )
    service.db.conn.commit()
    return run_id


# --- the draft from a ranked pool -------------------------------------------------------------


def test_the_draft_is_the_issue_in_its_slots_and_names_its_run_and_texts(settings: Settings) -> None:
    service = _service(settings)
    admin = _admin(service)
    entries = _ranked(_entries(service))
    run_id = _pool(service, admin, _topic(service, admin), entries)
    _counters(service, run_id, {"ladder": {"outcome": "short", "found": 2, "k": 5, "need": 3, "window": "no_gain", "pool": "short"}})
    before = _news_counts(service)

    result = service.run_scheduler_tick(now=_at(6, 30))

    [draft] = _drafts(service, admin)
    assert result["action"] == "daily_draft_prepared"
    # The issue alone, slot 1 first: the reserve and the stories under it are no sources of the post.
    assert draft["urls"] == [entries[1].url, entries[0].url]
    metadata = draft["metadata"]
    assert metadata[dk.META_RUN] == run_id and metadata[dk.META_ATTEMPT] == "1" and metadata[dk.META_STATE] == "ready"
    # The banner's numbers for step 4.3: codes and numbers, never a word of a source.
    assert json.loads(metadata[dk.META_LADDER]) == {"outcome": "short", "found": 2, "k": 5, "need": 3, "window": "no_gain"}
    texts = json.loads(metadata[dk.META_TEXTS])
    assert len(texts) == 2 and all(len(ref) == 4 for ref in texts)
    assert (metadata["rss_count"], metadata["gnews_count"]) == ("0", "0")
    assert _news_counts(service) == before


def test_a_thin_day_writes_no_draft_and_waits_on_the_desk_never_red(settings: Settings) -> None:
    """A moderator's fallback is the thin day: the day waits for their decision on the desk (step DS-3.7)."""

    service = _service(settings, discovery_live_enabled=True)
    _admin_day_done(service)
    editor = _moderator(service, "editor.thin", live=True)
    run_id = _pool(service, editor, _topic(service, editor), _entries(service))
    _counters(service, run_id, {"ladder": {"outcome": "thin", "found": 2, "k": 10, "need": 3}})

    result = service.run_scheduler_tick(now=_at(6, 30))

    assert _drafts(service, editor) == []
    assert result["owners"][editor] == {"action": dk.ACTION_NO_DRAFT, "reason": dk.REASON_THIN}
    assert service.pipeline_error_for(editor) == f"{dk.DAY_DETAIL}: {DAY}, thin_day, 2 of 3 suitable"
    # The next pass says the same and generates nothing: the moderator decides.
    assert service.run_scheduler_tick(now=_at(6, 31))["owners"][editor]["action"] == dk.ACTION_NO_DRAFT
    assert _drafts(service, editor) == []


def test_a_thin_day_of_the_niche_of_ai_falls_back_to_v1_and_keeps_its_daily_post(settings: Settings) -> None:
    """U-21: the administrator's fallback is v1, so a thin day of the search writes the day by v1."""

    service = _service(settings)
    admin = _admin(service)
    run_id = _pool(service, admin, _topic(service, admin), _entries(service))
    _counters(service, run_id, {"ladder": {"outcome": "thin", "found": 2, "k": 10, "need": 3}})

    result = service.run_scheduler_tick(now=_at(6, 30))

    [draft] = _drafts(service, admin)
    assert result["action"] == "daily_draft_prepared"
    assert draft["metadata"][dk.META_FALLBACK] == dk.REASON_THIN
    assert service.pipeline_error_for(admin) is None


def test_a_pool_without_one_source_of_its_issue_writes_no_draft(settings: Settings) -> None:
    """A pool whose ranking marked no card of the issue -- and no thin day on its run: nothing to write a post
    from. A moderator's day waits; the administrator's falls back to v1 (U-21)."""

    service = _service(settings, discovery_live_enabled=True)
    admin = _admin(service)
    editor = _moderator(service, "editor.empty", live=True)
    for owner in (admin, editor):
        entries = [replace(entry, features={**entry.features, "pool": "story"}) for entry in _entries(service)]
        _pool(service, owner, _topic(service, owner), entries)

    first = service.run_scheduler_tick(now=_at(6, 30))
    second = service.run_scheduler_tick(now=_at(6, 31))

    [draft] = _drafts(service, admin)
    assert draft["metadata"][dk.META_FALLBACK] == dk.REASON_ISSUE_EMPTY
    assert first["owners"][admin]["action"] == "daily_draft_prepared"
    assert _drafts(service, editor) == []
    assert second["owners"][editor] == {"action": dk.ACTION_NO_DRAFT, "reason": dk.REASON_ISSUE_EMPTY}


# --- the switches, the fallback and the grace -------------------------------------------------


def test_a_stored_live_while_v2_is_switched_off_takes_the_owners_fallback(settings: Settings) -> None:
    """Plan §2.4, rule 1: the effective mode is `off`, and a stored `live` gets its fallback -- v1 for the niche of AI."""

    service = _service(settings, discovery_live_enabled=True)
    admin = _admin(service)
    editor = _moderator(service, "editor.off", live=True)
    _pool(service, admin, _topic(service, admin), _entries(service))
    modes.store_switch(service, False, by="test")

    result = service.run_scheduler_tick(now=_at(6, 30))

    [draft] = _drafts(service, admin)
    assert draft["metadata"][dk.META_FALLBACK] == dk.REASON_DISCOVERY_OFF
    assert dk.META_RUN not in draft["metadata"]
    # The moderator's default fallback is the thin day: their v1 would be another topic's news.
    assert result["owners"][editor] == {"action": "daily_generation_deferred"}
    second = service.run_scheduler_tick(now=_at(6, 31))
    assert second["owners"][editor] == {"action": dk.ACTION_NO_DRAFT, "reason": dk.REASON_DISCOVERY_OFF}
    assert _drafts(service, editor) == []


def test_without_discovery_enabled_a_stored_live_with_fallback_v1_is_a_plain_day_of_v1(settings: Settings) -> None:
    service = _service(settings, discovery_enabled=False)
    editor = _moderator(service, "editor.v1", live=True, fallback="v1")
    _admin_day_done(service)

    result = service.run_scheduler_tick(now=_at(6, 30))

    [draft] = _drafts(service, editor)
    assert result["owners"][editor]["action"] == "daily_draft_prepared"
    assert draft["metadata"][dk.META_FALLBACK] == dk.REASON_DISCOVERY_OFF


def test_an_owner_with_a_stored_shadow_or_off_gets_v1_with_nothing_of_v2_in_the_draft(settings: Settings) -> None:
    service = _service(settings)
    admin = _admin(service, modes.MODE_SHADOW)
    editor = _moderator(service, "editor.plain")

    service.run_scheduler_tick(now=_at(6, 30))
    service.run_scheduler_tick(now=_at(6, 31))

    for owner in (admin, editor):
        [draft] = _drafts(service, owner)
        assert not [key for key in draft["metadata"] if key.startswith("discovery")]


def test_the_grace_past_g_is_the_schedules(settings: Settings) -> None:
    service = _service(settings)
    admin = _admin(service)
    _run(service, admin, _topic(service, admin))
    sch.store_schedule(service.db, {"grace_min": 5}, by="operator")

    waited = service.run_scheduler_tick(now=_at(6, 4))
    fell_back = service.run_scheduler_tick(now=_at(6, 6))

    assert waited["action"] == dk.ACTION_WAITING and "generated" not in waited
    assert fell_back["action"] == "daily_draft_prepared"
    [draft] = _drafts(service, admin)
    assert draft["metadata"][dk.META_FALLBACK] == dk.REASON_RUN_LATE


def test_a_failed_run_and_a_lost_pool_say_why_the_day_went_by_the_fallback(settings: Settings) -> None:
    service = _service(settings)
    admin = _admin(service)
    run_id = _run(service, admin, _topic(service, admin), state="failed")

    service.run_scheduler_tick(now=_at(6, 5))

    [draft] = _drafts(service, admin)
    assert draft["metadata"][dk.META_FALLBACK] == dk.REASON_RUN_FAILED
    # A run `ready` whose pool the search file lost reads as none (ADR-D03 item 5).
    service.db.conn.execute("UPDATE discovery_runs SET state = 'ready' WHERE run_id = ?", (run_id,))
    service.db.conn.commit()
    decision = service.discovery_desk.live_day(
        admin, DAY, _topic(service, admin), now=datetime(2026, 8, 3, 3, 30), window=datetime(2026, 8, 3, 3, 0)
    )
    assert (decision.kind, decision.reason) == (dk.KIND_V1, dk.REASON_POOL_LOST)


def test_a_later_attempt_still_going_is_waited_for_and_its_pool_is_the_days(settings: Settings) -> None:
    """A thin first attempt and a second one going («Искать заново», step DS-3.7): the day waits for the second's window."""

    service = _service(settings)
    admin = _admin(service)
    topic = _topic(service, admin)
    first = _pool(service, admin, topic, _entries(service))
    _counters(service, first, {"ladder": {"outcome": "thin", "found": 1, "k": 10, "need": 3}})
    second = _attempt(service, admin, topic, 2, generate_at="2026-08-03T04:00:00")

    assert service.run_scheduler_tick(now=_at(7, 10))["action"] == dk.ACTION_WAITING
    entries = _entries(service)
    commit_pool(service.db, service.discovery_store, run_id=second, account_id=admin, entries=entries, state="ready", now=datetime(2026, 8, 3, 4, 0))
    result = service.run_scheduler_tick(now=_at(7, 12))

    [draft] = _drafts(service, admin)
    assert result["action"] == "daily_draft_prepared"
    assert draft["metadata"][dk.META_RUN] == second and draft["metadata"][dk.META_ATTEMPT] == "2"


def test_one_owners_day_of_v2_that_cannot_be_read_stops_nobody_elses(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service(settings)
    admin = _admin(service)
    editor = _moderator(service, "editor.after")
    decide = service.discovery_desk.tick_decision

    def broken(owner: Any, *args: Any) -> Any:
        if owner == admin:
            raise OSError("disk I/O error")
        return decide(owner, *args)

    monkeypatch.setattr(service.discovery_desk, "tick_decision", broken)

    result = service.run_scheduler_tick(now=_at(6, 30))

    assert result["owners"][admin] == {"action": "daily_generation_failed", "error": "OSError"}
    assert service.pipeline_error_for(admin) == f"{DAY}: discovery day could not be read (OSError)"
    # The pass's generation went to the next owner.
    assert result["owners"][editor]["action"] == "daily_draft_prepared"


# --- the texts: held by the decision, quoted whole, logged short --------------------------------


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_the_decision_on_a_draft_of_a_pool_keeps_its_texts_72_hours_more(settings: Settings, action: str) -> None:
    service = _service(settings)
    admin = _admin(service)
    _pool(service, admin, _topic(service, admin), _entries(service, kept=(1, 2)))
    service.run_scheduler_tick(now=_at(6, 30))
    [draft] = _drafts(service, admin)
    store = service.discovery_store
    assert store is not None

    def held() -> list[Any]:
        with store.lock:
            return [row[0] for row in store.conn.execute("SELECT keep_until FROM texts ORDER BY url_sha256").fetchall()]

    assert held() == [None, None]
    before = utc_now_naive()
    service.moderate_with_result(draft["draft_id"], f"seam-{action}", action, "moderator:admin")
    after = utc_now_naive()

    kept = [datetime.fromisoformat(value) for value in held()]
    assert len(kept) == 2
    assert all(before + timedelta(hours=72) <= moment <= after + timedelta(hours=72) for moment in kept)


def test_a_hold_that_fails_costs_the_decision_nothing(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service(settings)
    admin = _admin(service)
    _pool(service, admin, _topic(service, admin), _entries(service))
    service.run_scheduler_tick(now=_at(6, 30))
    [draft] = _drafts(service, admin)
    store = service.discovery_store
    assert store is not None

    def broken(*args: Any, **kwargs: Any) -> int:
        raise OSError("database is locked")

    monkeypatch.setattr(store, "hold_texts", broken)

    result = service.moderate_with_result(draft["draft_id"], "seam-approve-broken", "approve", "moderator:admin")

    assert result["state"] == "approved"


def test_a_decision_on_a_draft_of_v1_holds_nothing(settings: Settings) -> None:
    service = _service(settings)
    _pool(service, str(service.admin_account_id), _topic(service, str(service.admin_account_id)), _entries(service))
    draft = service.ingest_and_prepare([], scheduled_post_date=DAY)

    service.moderate_with_result(draft.draft_id, "v1-approve", "approve", "moderator:admin")

    store = service.discovery_store
    assert store is not None
    with store.lock:
        assert [row[0] for row in store.conn.execute("SELECT keep_until FROM texts").fetchall()] == [None] * 4


def test_the_author_reads_the_whole_lead_and_the_log_keeps_300_characters(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """R-D29 and I-D7: the prompt the author got quotes the full text's lead -- past v1's 400 -- and the stored log does not."""

    service = _service(settings)
    admin = _admin(service)
    _pool(service, admin, _topic(service, admin), _entries(service))
    prompts: list[str] = []
    build = service.generator._build_summary_prompt

    def spy(items: Any, topic: str) -> str:
        prompt = build(items, topic)
        prompts.append(prompt)
        return prompt

    monkeypatch.setattr(service.generator, "_build_summary_prompt", spy)

    service.run_scheduler_tick(now=_at(6, 30))

    assert prompts and all(_marker(number) in prompts[-1] for number in range(1, 5))
    [draft] = _drafts(service, admin)
    logged = draft["metadata"]["prompt_logs_json"]
    assert "…" in logged
    assert not any(_marker(number) in logged for number in range(1, 5))
    # Put back on the way out: the next generation quotes v1's 400 again.
    assert service.generator.source_excerpt_chars == 400


def test_a_draft_of_v1_quotes_400_characters_of_a_source_as_before(settings: Settings) -> None:
    service = _service(settings)
    text = _article(7)
    item = RawNewsItem(
        source_name="rss", title="Ипотека и AI: новость v1", url="https://v1-feed.example.test/news/7", language="ru",
        published_at=FETCHED, summary=text,
    )

    draft = service.ingest_and_prepare([item], scheduled_post_date=DAY)

    logged = json.loads(draft.metadata["prompt_logs_json"])
    author = next(entry for entry in logged if entry["kind"] == "post_summary")
    assert f"Кратко: {text[:397]}..." in author["user_prompt"]


def test_a_publisher_refusal_reaches_the_draft_of_a_pool(settings: Settings) -> None:
    service = _service(settings)
    admin = _admin(service)
    entries = _entries(service)
    _pool(service, admin, _topic(service, admin), entries)
    publishers.refuse_publisher(service, entries[0].host, actor="admin:test", note="письмо издателя")

    service.run_scheduler_tick(now=_at(6, 30))

    [draft] = _drafts(service, admin)
    assert entries[0].url not in draft["urls"] and draft["urls"]


# --- I-D7 by itself ------------------------------------------------------------------------------


def test_clip_source_runs_cuts_every_run_longer_than_300_and_leaves_the_rest() -> None:
    source = " ".join(f"Предложение номер {number} о сдаче дома в срок." for number in range(40))
    other = " ".join(f"Другая фраза {number} о ставках по ипотеке в регионе." for number in range(30))
    short = source[:300]
    value = {
        "user_prompt": f"Новости:\n1. Заголовок. Кратко: {source}\n2. Ещё. Кратко: {other}",
        "nested": [f"ответ:|{source[50:700]}|конец", short],
        "number": 3,
    }

    clipped = dk.clip_source_runs(value, [source, other, None, "коротко"])

    assert clipped["number"] == 3 and clipped["nested"][1] == short
    for text in (clipped["user_prompt"], *clipped["nested"]):
        for sample in (source, other):
            assert not [start for start in range(len(sample) - 300) if sample[start : start + 301] in text]
    assert clipped["user_prompt"].startswith(f"Новости:\n1. Заголовок. Кратко: {source[:300]}…")
    assert clipped["nested"][0] == f"ответ:|{source[50:350]}…|конец"
    # A value without a long source in it, and sources shorter than the limit, change nothing.
    assert dk.clip_source_runs(value, [short, "x" * 10]) == value
    assert dk.clip_source_runs("Другой текст целиком", [source]) == "Другой текст целиком"
