"""The seam of the tick: expectations written before it (step DS-3.6a), and the guards around it.

`docs/discovery/stage2/plan.md` §5 (`_tick_for_owner`), §2.4, I-D1, I-D5, I-D7,
R-D29; change `discovery-selection-v1`. Step DS-3.6b puts the seam into
`AINewsService._tick_for_owner`, for the effective mode `live` only:

    ... no_topics, allow_generation -- before the seam ...
    if effective_mode(owner) != live: v1 as today
    elif pool(owner, day) in {ready, partial}: the draft from the pool
    elif a run is going and now < G + grace (20 min): daily_waiting_discovery
    else: the owner's fallback -- v1 (the niche of AI), thin_day (the others)

**Expectations** -- `xfail(strict=True, raises=AssertionError)`: each fails now on
an assertion, never on an import or a missing name, and DS-3.6b removes the mark
of every one it makes pass, in its own commit:

- a live owner with a pool `ready` or `partial` gets the day's draft from it:
  `ingest_and_prepare` with `persist_raw_items=False` and the items already
  chosen, past `normalize_items`, `select_items_with_ratio`,
  `select_items_for_topic` and `expand_topic_pool`; no feed or GNews of v1 asked;
  `news_raw` and `news_normalized` unchanged;
- a run still going and `now < G + 20 min`: `daily_waiting_discovery`, no draft,
  and the pass's one generation left to the next owner;
- no pool past that: the niche of AI (the administrator's plan) falls back to v1,
  with the reason in the draft -- a key of its metadata that starts with
  `discovery`; another owner with `discovery_profile.fallback = thin_day` gets no
  draft, the reason on their desk (`pipeline_error_for`);
- `DISCOVERY_LIVE_ENABLED` decides whether a moderator's stored `live` is `live`:
  off -- the day as the shadow's, by v1 (a guard, true already); on -- from the pool;
- owner B regenerating a draft by v1 does not see owner A's pool: the pool never
  reaches the shared corpus a regeneration reads;
- the author reads a lead of 600 to 1 200 characters from the full text while
  the search file keeps it, the pool's lead after; the prompt log of the draft
  keeps no more than 300 characters of any one source.

**Guards** -- plain tests, true now and after: a shadow owner's day is v1's and
a run of the shadow writes no draft and touches no surface (I-D5); v1 without
v2 answers as it always did; `no_topics` and the pass's one generation are
decided before the seam.

The pool is written as a run writes it (`commit_pool` into the search file in
memory, the run a row of `discovery_runs`); nothing reaches a network
(`tests/conftest.py`); every site and name is invented.
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.config import Settings
from app.discovery import modes
from app.discovery import runs as rn
from app.discovery.extract import author_lead, pool_lead
from app.discovery.journal import CHANNEL_SEARCH
from app.discovery.store import PoolEntry, commit_pool, url_digest
from app.editorial_settings import DAILY_SCHEDULE_SETTING_KEY
from app.models import RawNewsItem
from app.owner_settings import AccountSettingsStore
from app.service import AINewsService
from tests._topic_policy import add_moderator, discovery_service

XFAIL = pytest.mark.xfail(strict=True, raises=AssertionError, reason="DS-3.6b: the tick seam is not in place yet")

# Monday 2026-08-03 in Moscow: publication at 09:00, the draft window `G` at 06:00 (03:00 UTC).
DAY = "2026-08-03"
ZONE = ZoneInfo("Europe/Moscow")
FETCHED = datetime(2026, 8, 3, 2, 30)
PROFILE_KEY = "discovery_profile"
PLAN = {
    "topics": [{"slug": "housing", "label_ru": "Рынок жилья", "label_en": "Housing", "keywords": ["ипотека"]}],
    "schedule": {str(weekday): "housing" for weekday in range(5)},
}


def _at(hour: int, minute: int) -> datetime:
    return datetime(2026, 8, 3, hour, minute, tzinfo=ZONE)


def _service(settings: Settings, **overrides: Any) -> AINewsService:
    service = discovery_service(settings, **overrides)
    modes.store_switch(service, True, by="test")
    return service


def _admin(service: AINewsService, mode: str = modes.MODE_LIVE) -> str:
    owner = str(service.admin_account_id)
    modes.store_mode(service, owner, mode, by="test")
    return owner


def _moderator(
    service: AINewsService, login: str, *, live: bool = False, fallback: str | None = None, daily: bool = True
) -> str:
    owner = add_moderator(service, login)
    editorial = service.editorial_for(owner)
    editorial.update_topic_plan(PLAN, actor="test")
    if daily:
        editorial.update_daily_schedule(True, actor="test")
    if live:
        modes.store_mode(service, owner, modes.MODE_LIVE, by="test")
    if fallback is not None:
        AccountSettingsStore(service.db, owner).write(PROFILE_KEY, json.dumps({"fallback": fallback}), "test")
    return owner


def _topic(service: AINewsService, owner: str) -> str:
    return service.resolve_topic_for_date(DAY, owner)


def _raw_items(prefix: str) -> list[RawNewsItem]:
    return [
        RawNewsItem(
            source_name="rss",
            title=f"Ипотека и AI: новость {prefix} {number}",
            url=f"https://{prefix}-feed.example.test/news/{number}",
            language="ru",
            published_at=datetime(2026, 8, 3, 5, 0),
        )
        for number in range(1, 7)
    ]


def _admin_day_done(service: AINewsService) -> None:
    """The administrator's draft of the day exists: the pass's one generation is free for the next owner."""

    service.ingest_and_prepare(_raw_items("admin"), scheduled_post_date=DAY)


# --- the pool, as a run writes it -----------------------------------------------------------------


def _article(number: int) -> str:
    """Five sentences, about 520 characters; the marker's sentence after them -- past the pool's lead of 600
    characters, inside the author's 600 to 1 200 -- and more text after it."""

    head = " ".join(
        f"Застройщик номер {number} сообщил о сдаче дома {part} в срок, и покупатели квартир получат ключи уже в этом месяце."
        for part in range(1, 6)
    )
    marker = (
        f"Маркер полного текста {number}: эта фраза стоит дальше лида пула и видна только автору, "
        "пока полный текст хранится в файле поиска."
    )
    tail = " ".join(f"Подробность {part} о ставках по ипотеке и спросе на новостройки в регионе." for part in range(1, 9))
    return f"{head} {marker} {tail}"


def _marker(number: int) -> str:
    return f"Маркер полного текста {number}"


def _entries(service: AINewsService, *, kept: tuple[int, ...] = (1, 2, 3, 4)) -> list[PoolEntry]:
    """Four candidates of a run with their texts in the search file -- but for those `kept` leaves out."""

    store = service.discovery_store
    assert store is not None
    entries = []
    for number in range(1, 5):
        host = f"pool-{number}.example.test"
        url = f"https://{host}/news/{number}"
        title = f"Застройщик номер {number} сдал дом в срок"
        text = _article(number)
        lead = pool_lead(text, title)
        # The fixture's own check: the marker is past the pool's lead and inside the author's.
        assert lead is not None and _marker(number) not in lead
        assert _marker(number) in author_lead(text, title)
        if number in kept:
            ref = store.put_text(url_digest(url), text, fetched_at=FETCHED)
            reference = [ref.url_sha256, ref.fetched_on, ref.chars, ref.text_sha256]
        else:
            # Its text is gone (R-D7): the reference stays, the search file has nothing under it.
            reference = [url_digest(url), FETCHED.date().isoformat(), len(text), "0" * 64]
        entries.append(
            PoolEntry(
                candidate_id=rn.candidate_id(url),
                url=url,
                host=host,
                channel=CHANNEL_SEARCH,
                title=title,
                lead=lead,
                language="ru",
                published_at="2026-08-03T02:00:00",
                rank=number,
                text_status="text",
                features={"text": reference},
            )
        )
    return entries


def _run(service: AINewsService, owner: str, slug: str, *, state: str = "collecting", mode: str = modes.MODE_LIVE) -> str:
    run_id = str(uuid.uuid4())
    service.db.conn.execute(
        "INSERT INTO discovery_runs(run_id, account_id, payer_account_id, mode, post_date, topic_slug, brief_version, "
        "policy_version, attempt, state, submit_at, cutoff_at, generate_at, claimed_at, params_json, counters_json, "
        "trace_json, created_at, updated_at) "
        "VALUES(?, ?, ?, ?, ?, ?, 1, 1, 1, ?, '2026-08-03T02:00:00', '2026-08-03T02:50:00', '2026-08-03T03:00:00', "
        "'2026-08-02T21:05:00', '{}', '{}', '[]', '2026-08-02T21:05:00', '2026-08-02T21:05:00')",
        # The payer is the owner in `live` and the platform -- the administrator -- in the shadow (plan §2.6).
        (run_id, owner, owner if mode == modes.MODE_LIVE else str(service.admin_account_id), mode, DAY, slug, state),
    )
    service.db.conn.commit()
    return run_id


def _pool(service: AINewsService, owner: str, slug: str, entries: list[PoolEntry], *, state: str = "ready") -> str:
    run_id = _run(service, owner, slug)
    commit_pool(
        service.db, service.discovery_store, run_id=run_id, account_id=owner, entries=entries, state=state,
        now=datetime(2026, 8, 3, 2, 50),
    )
    return run_id


# --- what the tick did ------------------------------------------------------------------------------


def _drafts(service: AINewsService, owner: str) -> list[dict[str, Any]]:
    rows = service.db.conn.execute(
        "SELECT draft_id, source_links_json, metadata_json FROM post_drafts WHERE owner_account_id = ? "
        "AND scheduled_post_date = ? ORDER BY created_at",
        (owner, DAY),
    ).fetchall()
    return [
        {
            "draft_id": row["draft_id"],
            "urls": [str(link["url"]) for link in json.loads(row["source_links_json"] or "[]")],
            "metadata": json.loads(row["metadata_json"] or "{}"),
        }
        for row in rows
    ]


def _news_counts(service: AINewsService) -> tuple[int, int]:
    raw = service.db.conn.execute("SELECT COUNT(*) FROM news_raw").fetchone()[0]
    normalized = service.db.conn.execute("SELECT COUNT(*) FROM news_normalized").fetchone()[0]
    return int(raw), int(normalized)


class _Spies:
    """What the day of v1 asks of its sources and its selection, and how `ingest_and_prepare` is called."""

    def __init__(self, service: AINewsService, monkeypatch: pytest.MonkeyPatch) -> None:
        self.ingest: list[tuple[list[Any], dict[str, Any]]] = []
        self.selection = {"normalize_items": 0, "select_items_with_ratio": 0, "select_items_for_topic": 0, "expand_topic_pool": 0}
        self.sources = {"fetch_rss": 0, "fetch_gnews": 0}
        self.authored: list[Any] = []

        ingest = service.ingest_and_prepare

        def spy_ingest(raw_items: Any, *args: Any, **kwargs: Any) -> Any:
            self.ingest.append((list(raw_items), kwargs))
            return ingest(raw_items, *args, **kwargs)

        monkeypatch.setattr(service, "ingest_and_prepare", spy_ingest)
        desk_ingest = service.drafts.ingest

        def spy_desk_ingest(raw_items: Any, *args: Any, **kwargs: Any) -> Any:
            self.ingest.append((list(raw_items), kwargs))
            return desk_ingest(raw_items, *args, **kwargs)

        monkeypatch.setattr(service.drafts, "ingest", spy_desk_ingest)

        import app.ingestion
        import app.service

        self._count(monkeypatch, app.ingestion, "normalize_items", self.selection)
        self._count(monkeypatch, app.service, "select_items_with_ratio", self.selection)
        self._count(monkeypatch, service.generator, "select_items_for_topic", self.selection)
        self._count(monkeypatch, service.generator, "expand_topic_pool", self.selection)
        self._count(monkeypatch, service.sources, "fetch_rss", self.sources)
        self._count(monkeypatch, service.sources, "fetch_gnews", self.sources)

        generate_post = service.generator.generate_post

        def spy_generate_post(items: Any, *args: Any, **kwargs: Any) -> Any:
            self.authored.extend(items)
            return generate_post(items, *args, **kwargs)

        monkeypatch.setattr(service.generator, "generate_post", spy_generate_post)

    @staticmethod
    def _count(monkeypatch: pytest.MonkeyPatch, target: Any, name: str, counts: dict[str, int]) -> None:
        original = getattr(target, name)

        def counted(*args: Any, **kwargs: Any) -> Any:
            counts[name] += 1
            return original(*args, **kwargs)

        monkeypatch.setattr(target, name, counted)


def _from_the_pool(drafts: list[dict[str, Any]], entries: list[PoolEntry]) -> bool:
    pool = {entry.url for entry in entries}
    return len(drafts) == 1 and bool(drafts[0]["urls"]) and set(drafts[0]["urls"]) <= pool


# --- expectations: the seam of DS-3.6b ------------------------------------------------------------


@XFAIL
@pytest.mark.parametrize("state", ["ready", "partial"])
def test_a_live_owner_writes_the_day_from_a_ready_or_partial_pool(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    service = _service(settings)
    admin = _admin(service)
    entries = _entries(service)
    _pool(service, admin, _topic(service, admin), entries, state=state)
    seen = _Spies(service, monkeypatch)
    before = _news_counts(service)

    outcome = service.run_scheduler_tick(now=_at(6, 30))

    drafts = _drafts(service, admin)
    assert _from_the_pool(drafts, entries), drafts
    assert outcome["action"] == "daily_draft_prepared"
    assert any(kwargs.get("persist_raw_items") is False for _items, kwargs in seen.ingest)
    assert seen.selection == {"normalize_items": 0, "select_items_with_ratio": 0, "select_items_for_topic": 0, "expand_topic_pool": 0}
    assert seen.sources == {"fetch_rss": 0, "fetch_gnews": 0}
    assert _news_counts(service) == before


@XFAIL
def test_a_run_still_going_holds_the_day_until_g_plus_grace_and_leaves_the_pass_free(settings: Settings) -> None:
    service = _service(settings)
    admin = _admin(service)
    _run(service, admin, _topic(service, admin))
    editor = _moderator(service, "editor.v1")

    result = service.run_scheduler_tick(now=_at(6, 5))

    assert result["owners"][admin]["action"] == "daily_waiting_discovery"
    assert _drafts(service, admin) == []
    assert result["owners"][editor]["action"] == "daily_draft_prepared"


@XFAIL
@pytest.mark.parametrize(
    ("hour", "minute", "running"),
    [(6, 25, True), (6, 5, False)],
    ids=["a run going past G + grace", "no run at all"],
)
def test_without_a_pool_the_niche_of_ai_falls_back_to_v1_and_says_why(
    settings: Settings, hour: int, minute: int, running: bool
) -> None:
    service = _service(settings)
    admin = _admin(service)
    if running:
        _run(service, admin, _topic(service, admin))

    result = service.run_scheduler_tick(now=_at(hour, minute))

    drafts = _drafts(service, admin)
    assert len(drafts) == 1
    assert result["action"] == "daily_draft_prepared"
    assert [key for key in drafts[0]["metadata"] if key.startswith("discovery")], drafts[0]["metadata"]


@XFAIL
def test_without_a_pool_another_niche_gets_a_thin_day_said_on_its_desk(settings: Settings) -> None:
    service = _service(settings, discovery_live_enabled=True)
    _admin_day_done(service)
    editor = _moderator(service, "editor.thin", live=True, fallback="thin_day")

    result = service.run_scheduler_tick(now=_at(6, 25))

    assert _drafts(service, editor) == []
    assert result["owners"][editor]["action"] not in {"daily_draft_prepared", "daily_generation_deferred"}
    assert service.pipeline_error_for(editor)


@pytest.mark.parametrize(
    "live_enabled",
    [
        pytest.param(False, id="flag off: the day as the shadow's, by v1"),
        pytest.param(True, id="flag on: the day from the pool", marks=XFAIL),
    ],
)
def test_discovery_live_enabled_decides_whether_a_moderators_live_is_live(settings: Settings, live_enabled: bool) -> None:
    """R-D27: a stored `live` of anybody but the administrator acts as the shadow while the flag is off."""

    service = _service(settings, discovery_live_enabled=live_enabled)
    _admin_day_done(service)
    editor = _moderator(service, "editor.flag", live=True)
    entries = _entries(service)
    _pool(service, editor, _topic(service, editor), entries)

    service.run_scheduler_tick(now=_at(6, 30))

    drafts = _drafts(service, editor)
    if live_enabled:
        assert _from_the_pool(drafts, entries), drafts
    else:
        assert len(drafts) == 1
        assert not set(drafts[0]["urls"]) & {entry.url for entry in entries}


@XFAIL
def test_owner_b_regenerating_by_v1_does_not_see_owner_a_pool(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service(settings)
    admin = _admin(service)
    editor = _moderator(service, "editor.b", daily=False)
    b_draft = service.ingest_and_prepare(_raw_items("b"), scheduled_post_date=DAY, owner_account_id=editor)
    entries = _entries(service)
    pool = {entry.url for entry in entries}
    _pool(service, admin, _topic(service, admin), entries)

    service.run_scheduler_tick(now=_at(6, 30))

    assert _from_the_pool(_drafts(service, admin), entries)
    seen = _Spies(service, monkeypatch)
    service.moderate(draft_id=b_draft.draft_id, request_id="seam-regenerate-b", action="regenerate", actor="moderator:editor.b")
    asked = [items for items, kwargs in seen.ingest if kwargs.get("owner_account_id") == editor]
    assert asked
    assert not {item.url for items in asked for item in items} & pool
    shared = {str(row[0]) for row in service.db.conn.execute("SELECT canonical_url FROM news_normalized").fetchall()}
    assert not shared & pool


@XFAIL
def test_the_author_reads_a_lead_from_the_full_text_while_it_is_kept(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R-D29: 600 to 1 200 characters of the full text while the search file keeps it -- past the pool's lead
    of 600 -- and the pool's lead once the text is gone (entry 4)."""

    service = _service(settings)
    admin = _admin(service)
    entries = _entries(service, kept=(1, 2, 3))
    _pool(service, admin, _topic(service, admin), entries)
    seen = _Spies(service, monkeypatch)

    service.run_scheduler_tick(now=_at(6, 30))

    assert _from_the_pool(_drafts(service, admin), entries)
    by_title = {str(item.title): str(item.summary or "") for item in seen.authored}
    leads = {entry.title: entry for entry in entries}
    authored = [title for title in by_title if title in leads]
    assert authored, sorted(by_title)
    for title in authored:
        number = int(leads[title].url.rsplit("/", 1)[1])
        if number == 4:
            assert str(leads[title].lead) in by_title[title]
        else:
            assert _marker(number) in by_title[title]


@XFAIL
def test_the_prompt_log_keeps_at_most_300_characters_of_a_source(settings: Settings) -> None:
    """I-D7: the journal of prompts in `metadata_json` -- requests and answers -- holds no run of more than
    300 characters of any one source's text, though the author read up to 1 200."""

    service = _service(settings)
    admin = _admin(service)
    entries = _entries(service)
    _pool(service, admin, _topic(service, admin), entries)

    service.run_scheduler_tick(now=_at(6, 30))

    drafts = _drafts(service, admin)
    assert _from_the_pool(drafts, entries)
    logs = json.loads(drafts[0]["metadata"].get("prompt_logs_json") or "[]")
    journal = "\n".join(str(value) for entry in logs for value in entry.values())
    for number in range(1, 5):
        text = _article(number)
        longest = [text[start : start + 301] for start in range(len(text) - 300) if text[start : start + 301] in journal]
        assert not longest, (number, longest[:1])


# --- guards: true before the seam and after it ----------------------------------------------------


def test_a_shadow_owner_gets_the_v1_day_and_a_shadow_run_writes_no_draft_and_touches_no_surface(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I-D5: nothing of v2 is a draft or a publication while the owner's effective mode is not `live`."""

    service = _service(settings)
    admin = _admin(service, modes.MODE_SHADOW)
    entries = _entries(service)
    _pool(service, admin, _topic(service, admin), entries)
    _run(service, admin, "other-topic", mode=modes.MODE_SHADOW)  # a run of the shadow at its cutoff
    touched: list[str] = []
    for name in ("request_auto_adaptation", "schedule_many", "dispatch_due"):
        original = getattr(service.surfaces, name)

        def spy(*args: Any, _name: str = name, _original: Any = original, **kwargs: Any) -> Any:
            touched.append(_name)
            return _original(*args, **kwargs)

        monkeypatch.setattr(service.surfaces, name, spy)

    service.runs.wake()
    service.runs.cutoffs(time.monotonic() + 20)
    service.runs.fetches(time.monotonic() + 20)
    assert service.db.conn.execute("SELECT COUNT(*) FROM post_drafts").fetchone()[0] == 0
    assert touched == []

    before = _news_counts(service)
    result = service.run_scheduler_tick(now=_at(6, 30))

    drafts = _drafts(service, admin)
    assert result["action"] == "daily_draft_prepared"
    assert len(drafts) == 1
    assert not set(drafts[0]["urls"]) & {entry.url for entry in entries}
    # v1 as today: the day's feed goes into the shared tables.
    assert _news_counts(service) > before
    assert service.db.conn.execute("SELECT COUNT(*) FROM surface_publications").fetchone()[0] == 0


@pytest.mark.parametrize("v2", [False, True], ids=["DISCOVERY_ENABLED=false", "v2 on, every owner off"])
def test_v1_without_v2_answers_as_before(settings: Settings, v2: bool) -> None:
    """`tests/test_scheduler_tick.py` and `tests/test_owner_scheduler.py` hold the rest of v1's answer."""

    service = _service(settings) if v2 else _service(settings, discovery_enabled=False)
    before = _news_counts(service)

    result = service.run_scheduler_tick(now=_at(6, 30))

    assert set(result) == {"date", "action", "state", "draft_id"}
    assert result["action"] == "daily_draft_prepared"
    assert result["state"] == "awaiting_moderation"
    assert _news_counts(service) > before


def test_no_topics_is_answered_before_the_seam(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty plan asks nothing of anybody, a pool waiting for the day included."""

    service = _service(settings, discovery_live_enabled=True)
    _admin_day_done(service)
    editor = add_moderator(service, "editor.empty")
    modes.store_mode(service, editor, modes.MODE_LIVE, by="test")
    # Automation over an empty plan: a plan reset over the API (`tests/test_empty_topic_plan.py`).
    service.editorial_for(editor).store.write(DAILY_SCHEDULE_SETTING_KEY, "true", "test")
    service.editorial_by_owner.invalidate(editor)
    _pool(service, editor, _topic(service, editor), _entries(service))
    seen = _Spies(service, monkeypatch)

    result = service.run_scheduler_tick(now=_at(6, 30))

    assert result["owners"][editor] == {"action": "no_topics"}
    assert _drafts(service, editor) == []
    assert not [kwargs for _items, kwargs in seen.ingest if kwargs.get("owner_account_id") == editor]


def test_the_passes_one_generation_is_decided_before_the_seam(settings: Settings) -> None:
    """The administrator's day of v1 takes the pass's generation; a live owner with a pool waits for the next pass."""

    service = _service(settings, discovery_live_enabled=True)
    editor = _moderator(service, "editor.second", live=True)
    _pool(service, editor, _topic(service, editor), _entries(service))

    result = service.run_scheduler_tick(now=_at(6, 30))

    assert result["action"] == "daily_draft_prepared"
    assert result["owners"][editor] == {"action": "daily_generation_deferred"}
    assert _drafts(service, editor) == []
