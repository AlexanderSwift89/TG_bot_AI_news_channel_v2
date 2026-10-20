"""The GNews queries of v1 behind the gates of the topic policy (step DS-1.4, decision R-D19).

`runtime_settings.policy_gnews_mode`: in `log` (the default) a query leaves as
before and its decision is journaled; in `enforce` a blocked query never
leaves, and while a mandatory register is stale (I-D11) no query leaves; in
`off` v1 runs exactly as it did. The sources are a fake that records every
call; the registers are synthetic.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.discovery import registries as reg
from app.discovery.policy import CATALOGUE, gnews
from app.discovery.policy import registers as store
from app.discovery.policy.freshness import RegisterFreshness
from app.models import RawNewsItem
from app.service import AINewsService
from app.time_utils import utc_now_naive

BLOCKED = "скачать книгу вымышленного союза OR ai"
ALLOWED = "ai OR llm OR agent"


def _item(index: int, url: str | None = None, title: str | None = None, language: str = "en") -> RawNewsItem:
    return RawNewsItem(
        source_name="gnews",
        title=title or f"AI update EN {index}",
        url=url or f"https://example.com/news/{index}",
        language=language,  # type: ignore[arg-type]
        published_at=utc_now_naive(),
    )


class _Sources:
    """The service's source client, recording what is asked of it."""

    def __init__(self, gnews_items: list[RawNewsItem]) -> None:
        self.calls: list[tuple] = []
        self.fetch_warnings: list[str] = []
        self.gnews_items = gnews_items

    def fetch_rss(self, urls):
        self.calls.append(("rss", tuple(urls)))
        self.fetch_warnings = ["rss: one feed was slow"]
        now = utc_now_naive()
        return [
            RawNewsItem(source_name="rss", title=f"AI update RU {n}", url=f"https://example.ru/news/{n}", language="ru", published_at=now)
            for n in range(1, 9)
        ]

    def fetch_gnews(self, api_key, query=None):
        self.calls.append(("gnews", api_key, query))
        self.fetch_warnings = ["gnews: one article had no date"]
        return list(self.gnews_items)


def _registers(db: Database) -> None:
    """A synthetic organisation of the extremist list, on its own domain."""

    moment = datetime(2026, 10, 12, 3, 0)
    entry = reg.RegisterEntry(
        entry_ref="1",
        names=("Объединение «Вымышленный союз»", "Вымышленный союз"),
        addresses=(reg.to_address("union.example.invalid"),),
        mark_kind="extremist",
    )
    snapshot = reg.RegisterSnapshot("extremist_orgs", "https://source.example/orgs", (entry,), 1, "0" * 64)
    store.apply_snapshot(db, snapshot, started_at=moment, finished_at=moment)


def _fresh(freshness: RegisterFreshness, *, except_for: tuple[str, ...] = ()) -> None:
    for register in CATALOGUE.mandatory_registers:
        if register not in except_for:
            freshness.record(register, utc_now_naive().isoformat())


def _journal(db: Database) -> list[dict]:
    with db.lock:
        rows = db.conn.execute("SELECT * FROM discovery_queries ORDER BY id").fetchall()
    return [dict(row) for row in rows]


@pytest.fixture()
def gnews_service(settings: Settings, monkeypatch: pytest.MonkeyPatch, sample_raw_items) -> AINewsService:
    configured = settings.model_copy(update={"gnews_api_key": "test-key"})
    service = AINewsService(settings=configured, db=Database(configured.sqlite_path), generator=ContentGenerator(settings=configured))
    _registers(service.db)
    _fresh(service.register_freshness)
    service.sources = _Sources([_item(n) for n in range(1, 7)])
    return service


def _query(service: AINewsService, monkeypatch: pytest.MonkeyPatch, query: str) -> None:
    monkeypatch.setattr(service, "_build_gnews_query_for_topic", lambda topic, owner=None: query)


# --- through the day of v1 --------------------------------------------------------------------


def test_in_log_mode_the_query_leaves_as_before_and_its_decision_is_journaled(
    gnews_service: AINewsService, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R-D19, log: the calls of v1 are the calls of v1 -- the same as with the
    gates off -- and the journal holds the query, the mode and the gates."""

    _query(gnews_service, monkeypatch, BLOCKED)
    assert gnews.read_gnews_mode(gnews_service.db).mode == gnews.MODE_LOG

    gnews_service.ingest_from_sources()

    calls_in_log = list(gnews_service.sources.calls)
    assert calls_in_log == [("rss", ()), ("gnews", "test-key", BLOCKED)]
    [row] = _journal(gnews_service.db)
    assert (row["channel"], row["kind"], row["gate_mode"], row["outcome"]) == ("gnews", "query", "log", "would_block")
    assert row["query_text"] == BLOCKED
    assert row["account_id"] == gnews_service.admin_account_id
    assert row["results"] == 6 and row["dropped"] == 0
    gates = json.loads(row["gates_json"])
    assert gates["Q3a"]["outcome"] == "block" and gates["Q3b"]["outcome"] == "pass"
    assert gates["registers"] == {"stale": []}

    # The snapshot of calls: the same day with the gates off.
    off = AINewsService(settings=gnews_service.settings, db=Database(":memory:"), generator=ContentGenerator(settings=gnews_service.settings))
    gnews.store_gnews_mode(off.db, gnews.MODE_OFF, by="test")
    off.sources = _Sources([_item(n) for n in range(1, 7)])
    _query(off, monkeypatch, BLOCKED)
    off.ingest_from_sources()
    assert off.sources.calls == calls_in_log
    assert _journal(off.db) == []


def test_in_enforce_a_blocked_query_never_leaves_and_the_day_is_made_from_the_feeds(
    gnews_service: AINewsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plan step 1.4: a forbidden query -- 0 calls."""

    _query(gnews_service, monkeypatch, BLOCKED)
    gnews.store_gnews_mode(gnews_service.db, gnews.MODE_ENFORCE, by="test")

    draft = gnews_service.ingest_from_sources()

    assert gnews_service.sources.calls == [("rss", ())]
    assert draft.draft_id
    [row] = _journal(gnews_service.db)
    assert (row["gate_mode"], row["outcome"], row["results"]) == ("enforce", "blocked", None)
    assert row["query_text"] == BLOCKED


def test_in_enforce_a_stale_register_holds_every_query_back(gnews_service: AINewsService, monkeypatch: pytest.MonkeyPatch) -> None:
    """I-D11: a mandatory register without a success for 72 hours -- GNews in
    `enforce` does not leave, whatever the query."""

    service = gnews_service
    service.register_freshness = RegisterFreshness(service.db)
    _fresh(service.register_freshness, except_for=("cbr_warning",))
    service.gnews_guard.freshness = service.register_freshness
    _query(service, monkeypatch, ALLOWED)
    gnews.store_gnews_mode(service.db, gnews.MODE_ENFORCE, by="test")

    service.ingest_from_sources()

    assert service.sources.calls == [("rss", ())]
    [row] = _journal(service.db)
    assert row["outcome"] == "blocked"
    assert json.loads(row["gates_json"])["registers"] == {"stale": ["cbr_warning"]}


def test_in_enforce_an_allowed_query_leaves_while_the_registers_are_fresh(
    gnews_service: AINewsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _query(gnews_service, monkeypatch, ALLOWED)
    gnews.store_gnews_mode(gnews_service.db, gnews.MODE_ENFORCE, by="test")

    gnews_service.ingest_from_sources()

    assert gnews_service.sources.calls == [("rss", ()), ("gnews", "test-key", ALLOWED)]
    [row] = _journal(gnews_service.db)
    assert (row["outcome"], row["results"]) == ("sent", 6)


def test_the_gates_read_the_query_as_it_leaves(settings: Settings) -> None:
    """The query the gates check is the one GNews would receive: a rubric's
    keywords joined by `OR`, the forms mark `*` of each dropped
    (`query_keyword`, DS-0.10) -- not the keywords as the plan stores them."""

    keywords = ["ai", "скачать книгу вымышленного союза*"]
    configured = settings.model_copy(
        update={"gnews_api_key": "test-key", "topic_keywords": {topic: keywords for topic in settings.topic_keywords}}
    )
    service = AINewsService(settings=configured, db=Database(":memory:"), generator=ContentGenerator(settings=configured))
    _registers(service.db)
    _fresh(service.register_freshness)
    service.sources = _Sources([_item(n) for n in range(1, 7)])
    gnews.store_gnews_mode(service.db, gnews.MODE_ENFORCE, by="test")

    service.ingest_from_sources("2026-10-12")

    assert service.sources.calls == [("rss", ())]
    [row] = _journal(service.db)
    assert row["query_text"] == "ai OR скачать книгу вымышленного союза"
    assert row["outcome"] == "blocked"


def test_the_offline_corpus_is_neither_gated_nor_journaled(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """No key and no `SOURCE_PROVIDER=real`: GNews is never asked, so there is
    nothing to gate -- the local corpus of a test or a laptop."""

    service = AINewsService(settings=settings, db=Database(settings.sqlite_path), generator=ContentGenerator(settings=settings))
    service.sources = _Sources([_item(n) for n in range(1, 7)])
    _query(service, monkeypatch, BLOCKED)
    gnews.store_gnews_mode(service.db, gnews.MODE_ENFORCE, by="test")

    service.ingest_from_sources()

    assert ("gnews", "", BLOCKED) in service.sources.calls
    assert _journal(service.db) == []


# --- the guard itself: Q6, warnings, the mode -------------------------------------------------


def _guard(db: Database, *, fresh: bool = True) -> gnews.GnewsGuard:
    freshness = RegisterFreshness(db)
    if fresh:
        _fresh(freshness)
    return gnews.GnewsGuard(db, freshness)


RESULTS = [
    _item(1),
    _item(2, url="https://www.union.example.invalid/statement"),
    _item(3, url="https://vk.com/wall-1_2"),
    _item(4),
]


@pytest.mark.parametrize(("mode", "kept"), [(gnews.MODE_ENFORCE, [1, 4]), (gnews.MODE_LOG, [1, 2, 3, 4])])
def test_q6_drops_results_on_excluded_addresses_in_enforce_and_counts_them_in_log(mode: str, kept: list[int]) -> None:
    db = Database(":memory:")
    db.init_schema()
    _registers(db)
    gnews.store_gnews_mode(db, mode, by="test")

    items, warnings = _guard(db).fetch(
        owner="owner-1", topic="llm_and_agents", query=ALLOWED, send=lambda q: (list(RESULTS), ["w"]), external=True
    )

    assert [int(item.title.rsplit(" ", 1)[1]) for item in items] == kept
    assert warnings == ["w"]
    [row] = _journal(db)
    assert (row["results"], row["dropped"]) == (4, 2)
    q6 = json.loads(row["gates_json"])["Q6"]
    assert q6["outcome"] == "block" and set(q6["refs"]) == {"extremist_orgs:1", "platform:1"}


def test_a_held_query_says_so_to_the_desk_and_not_why() -> None:
    db = Database(":memory:")
    db.init_schema()
    _registers(db)
    gnews.store_gnews_mode(db, gnews.MODE_ENFORCE, by="test")
    sent: list[str] = []

    items, warnings = _guard(db).fetch(
        owner="owner-1", topic="topic", query=BLOCKED, send=lambda q: sent.append(q) or ([], []), external=True
    )

    assert (items, sent) == ([], [])
    assert warnings == [gnews.HELD_BACK_WARNING]
    assert "вымышлен" not in gnews.HELD_BACK_WARNING


def test_the_mode_is_log_until_set_and_a_value_the_code_does_not_know_is_enforce() -> None:
    db = Database(":memory:")
    db.init_schema()
    assert gnews.read_gnews_mode(db).mode == gnews.MODE_LOG
    with db.lock:
        db.write_runtime_setting(gnews.POLICY_GNEWS_MODE_KEY, "enforec", updated_by="typo")
    assert gnews.read_gnews_mode(db).mode == gnews.MODE_ENFORCE
    with pytest.raises(ValueError):
        gnews.store_gnews_mode(db, "strict", by="test")


def test_the_operators_command_sets_and_shows_the_mode(tmp_path, capsys) -> None:
    path = tmp_path / "service.sqlite3"
    database = Database(str(path))
    database.init_schema()
    database.conn.close()

    assert gnews.main(["--database", str(path), "show"]) == 0
    assert "policy_gnews_mode: log" in capsys.readouterr().out
    assert gnews.main(["--database", str(path), "set", "enforce"]) == 0
    assert "policy_gnews_mode: enforce" in capsys.readouterr().out

    reopened = Database(str(path))
    try:
        state = gnews.read_gnews_mode(reopened)
        assert (state.mode, state.updated_by) == ("enforce", "operator")
        event = reopened.conn.execute(
            "SELECT outcome, auth_method, payload_json FROM security_events WHERE event_type = 'policy_gnews_mode_set'"
        ).fetchone()
        assert event["outcome"] == "success" and event["auth_method"] == "cli"
        assert json.loads(event["payload_json"]) == {"mode": "enforce", "previous": "log"}
    finally:
        reopened.conn.close()
    with pytest.raises(SystemExit):
        gnews.main(["--database", str(path), "set", "strict"])
    with pytest.raises(SystemExit):
        gnews.main(["--database", str(tmp_path / "missing.sqlite3"), "show"])


def test_a_registers_success_older_than_72_hours_is_stale_for_the_guard() -> None:
    db = Database(":memory:")
    db.init_schema()
    freshness = RegisterFreshness(db)
    for register in CATALOGUE.mandatory_registers:
        freshness.record(register, (utc_now_naive() - timedelta(hours=73)).isoformat())
    gnews.store_gnews_mode(db, gnews.MODE_ENFORCE, by="test")
    sent: list[str] = []

    gnews.GnewsGuard(db, freshness).fetch(
        owner="o", topic="t", query=ALLOWED, send=lambda q: sent.append(q) or ([], []), external=True
    )

    assert sent == []
