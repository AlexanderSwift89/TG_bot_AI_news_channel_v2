"""The v1 adapter: today's selection code, offline, on the fixture; and the v1 channel parsers."""

from __future__ import annotations

import inspect
import json
import re
from pathlib import Path

import pytest

from scripts.discovery_lab import FIXTURE_DAY, FIXTURE_TOPICS_FILE
from scripts.discovery_lab.contract import load_topics, parse_topics
from scripts.discovery_lab.errors import ContractError, LabConfigError, LabError, PipelineNotAssembled, ReplayMiss
from scripts.discovery_lab.pipelines import Brief, candidate_rows, get_pipeline
from scripts.discovery_lab.pipelines.v1 import V1Pipeline, _generator_class
from scripts.discovery_lab.product import CLOCK_TARGETS, keyless_settings
from scripts.discovery_lab.replay import load_day_inputs, run_replay
from scripts.discovery_lab.retrieval.gnews import GNewsChannel
from scripts.discovery_lab.retrieval.rss_v1 import RssV1Channel
from scripts.discovery_lab.run import main
from scripts.discovery_lab.storage import LabStore, encode_body

TOPICS = {topic.topic_id: topic for topic in load_topics(FIXTURE_TOPICS_FILE)}

# What today's code selects for the control topic from the fixture with no model
# answer: the keyword path, ten slots, a 70 % Russian quota that the day cannot fill.
# In the order of relevance the product's quota now keeps (`source-relevance-order-v1`):
# the keyword path ranks by keyword hits, then by quality.
KEYWORD_SELECTION = [
    "https://ai-wire.example/2026/10/openai-agent-toolkit",
    "https://research-wire.example/agents-benchmark",
    "https://biz-wire.example/survey-gpt-support",
    "https://tech-daily.example/news/sber-agent-analytics",
    "https://dev-news.example/articles/open-copilot-python",
    "https://edu-portal.example/guides/prompt-practice",
    "https://ai-wire.example/2026/10/claude-prompt-caching",
    "https://dev-blog.example/openai-agent-toolkit-explained",
]
NEURAL_JOBS = "https://science-news.example/neural-jobs"


@pytest.fixture()
def store(lab_root: Path, tmp_path: Path) -> LabStore:
    """The fixture day recorded by the dry run, both topics, with v1's model answers."""
    code = main(
        [
            "--data-root", str(lab_root),
            "--env-file", str(tmp_path / ".env.lab"),
            "record", "--dry-run", "--topic", "llm_and_agents", "--topic", "mortgage_housing",
        ]
    )
    assert code == 0
    return LabStore(lab_root / "dry-run")


def run_v1(store: LabStore, topic_id: str = "llm_and_agents", *, strict: bool = True, **options):
    inputs = load_day_inputs(store, FIXTURE_DAY, topic_id, strict_models=strict)
    return V1Pipeline(channels=("fixture",), **options).run(inputs, Brief(topic=TOPICS[topic_id], day=FIXTURE_DAY))


def selected_urls(result) -> list[str]:
    return [item.document.url for item in result.ranked if item.selected]


def test_keyword_mode_selects_what_todays_code_selects(store: LabStore) -> None:
    result = run_v1(store, selection="keywords")
    assert selected_urls(result) == KEYWORD_SELECTION
    # "Нейросети меняют рынок труда" carries the stem `нейросет` of the rubric,
    # written as production's plan has it -- without the forms mark `*`. A
    # keyword is a whole word (step DS-0.10), so the keyword path does not see it.
    assert NEURAL_JOBS not in selected_urls(result)
    assert result.trace["reasons"]["topic_selection"] == "llm topic selection unavailable; used keyword fallback"
    assert result.trace["reasons"]["quota"] == "quota fallback: requested ru=7, en=3, available ru=3, en=5"
    assert result.trace["counts"]["normalized"] == 11  # 14 fixture entries: a utm copy, a reprint, a javascript: link out
    assert result.trace["model_calls"] == []
    assert result.cost["total"] == 0.0


def test_recorded_model_answer_replays_to_the_same_selection(store: LabStore) -> None:
    first = run_v1(store)
    second = run_v1(store)
    rows = candidate_rows(first, pipeline="v1", topic_id="llm_and_agents", day=FIXTURE_DAY)
    assert rows == candidate_rows(second, pipeline="v1", topic_id="llm_and_agents", day=FIXTURE_DAY)
    (call,) = first.trace["model_calls"]
    assert call["record"] == "llm_and_agents/model/001.json.gz" and call["answered"]
    assert first.trace["reasons"]["topic_selection"] is None
    assert first.trace["counts"]["thematic"] == 5
    assert NEURAL_JOBS in selected_urls(first)  # the model saw what the keywords missed


def test_scores_are_quality_scores_at_the_recording_moment(store: LabStore) -> None:
    result = run_v1(store, selection="keywords")
    top = result.ranked[0]
    # Title part capped at 0.4, base 0.4; the top of the relevance order was
    # published five hours before the recording: 0.2 - 5/240.
    assert top.document.url == KEYWORD_SELECTION[0]
    assert top.score == pytest.approx(round(0.8 + 0.2 - 5 / 240, 4))


def test_a_missing_answer_fails_loudly_unless_replay_is_lenient(store: LabStore) -> None:
    (store.day_dir(FIXTURE_DAY) / "llm_and_agents" / "model" / "001.json.gz").unlink()
    with pytest.raises(ReplayMiss, match="no recorded deepseek answer"):
        run_v1(store)
    lenient = run_v1(store, strict=False)
    assert lenient.trace["reasons"]["topic_selection"] == "llm topic selection unavailable; used keyword fallback"
    assert selected_urls(lenient) == KEYWORD_SELECTION


def test_the_adapter_cannot_reach_a_provider(store: LabStore, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("DEEPSEEK_API_KEY", "GIGACHAT_API_KEY", "GNEWS_API_KEY", "YANDEX_ART_API_KEY"):
        monkeypatch.setenv(name, "production-key-that-must-not-load")

    def refuse(*args, **kwargs):
        raise AssertionError("the v1 adapter made an HTTP call")

    for name in ("post_json", "post_bytes", "get_json", "get_bytes"):
        monkeypatch.setattr(f"app.http_client.{name}", refuse)
    settings = keyless_settings(content_provider="deepseek")
    assert (settings.deepseek_api_key, settings.gigachat_api_key, settings.gnews_api_key) == ("", "", "")
    assert run_v1(store).trace["model_calls"][0]["answered"]
    generator = _generator_class()(settings, answers=None, pipeline="v1")
    with pytest.raises(LabError):
        generator._post_chat("deepseek", {}, 10)
    with pytest.raises(LabError):
        generator._gigachat_access_token()


def test_the_orchestration_is_still_the_one_of_ingest_and_prepare() -> None:
    """If this fails, `app/service.py` changed how a day is selected: update `pipelines/v1.py`."""
    from app.content_generation import ContentGenerator
    from app.service import AINewsService

    source = " ".join(inspect.getsource(AINewsService.ingest_and_prepare).split())
    steps = [
        "unique_news_items(normalize_items(raw_items), by_title=True)",
        "pool_limit = max( self.settings.items_per_post * 3, self.settings.topic_selection_min_items, )",
        "self.generator.select_items_for_topic(",
        "self.generator.expand_topic_pool(",
        "select_items_with_ratio(",
    ]
    positions = [source.find(step) for step in steps]
    assert all(position >= 0 for position in positions), dict(zip(steps, positions, strict=True))
    assert positions == sorted(positions)
    assert list(inspect.signature(ContentGenerator._complete_text).parameters) == [
        "self", "provider", "system_prompt", "user_prompt", "kind", "round", "schema"
    ]
    import importlib

    for target in CLOCK_TARGETS:
        module, attribute = target.rsplit(".", 1)
        assert hasattr(importlib.import_module(module), attribute), target


def test_the_v1_rubric_goes_through_the_products_validator(store: LabStore) -> None:
    (too_many,) = parse_topics(
        [
            {
                "topic_id": "llm_and_agents",
                "category": "control",
                "tier": "allowed",
                "formulations": {"short": "a", "normal": "a b", "long": "a b c"},
                "v1": {"label_ru": "LLM", "keywords": [f"word{i}" for i in range(31)]},
            }
        ]
    )
    inputs = load_day_inputs(store, FIXTURE_DAY, "llm_and_agents")
    with pytest.raises(ContractError, match="v1 rubric"):
        V1Pipeline(channels=("fixture",), selection="keywords").run(inputs, Brief(topic=too_many, day=FIXTURE_DAY))


def test_candidates_not_yet_assembled_say_so() -> None:
    for name in ("a", "b", "c", "d"):
        with pytest.raises(PipelineNotAssembled, match="optimization stage"):
            get_pipeline(name)
    with pytest.raises(LabConfigError):
        get_pipeline("e")
    with pytest.raises(LabConfigError):
        V1Pipeline(selection="semantic")


# --- the v1 channel parsers --------------------------------------------------


def raw(channel: str, url: str, body: bytes, status: int = 200) -> dict[str, object]:
    return {
        "day": FIXTURE_DAY,
        "topic_id": "t1",
        "channel": channel,
        "request": {"method": "GET", "url": url},
        "response": {"status": status, **encode_body(body)},
        "error": None,
        "started_at": "2026-10-05T03:00:00Z",
    }


FEED = "https://feed.example/rss"


def rss(items: str) -> bytes:
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>Feed</title>{items}</channel></rss>'.encode()


def test_rss_v1_parses_like_production() -> None:
    body = rss(
        "<item><title>Ставка ЦБ сохранена</title><link>https://feed.example/news/1</link>"
        "<pubDate>Mon, 05 Oct 2026 01:00:00 +0000</pubDate><description>&lt;p&gt;Решение совета&lt;/p&gt;</description></item>"
        "<item><title>Undated entry</title><link>https://feed.example/news/2</link></item>"
        f"<item><title>The feed itself</title><link>{FEED}</link></item>"
    )
    documents = RssV1Channel().parse(raw("rss_v1", FEED, body), "t1/rss_v1/001.json.gz")
    # Production dates an undated entry "now" (here: the recording moment), so it
    # sorts as the newest; the feed's own URL is filtered out.
    assert [document.url for document in documents] == ["https://feed.example/news/2", "https://feed.example/news/1"]
    undated, dated = documents
    assert (dated.lang, dated.summary, dated.source_name) == ("ru", "Решение совета", FEED)
    assert dated.published_at is not None and dated.published_at.isoformat() == "2026-10-05T01:00:00+00:00"
    assert undated.published_at is None and undated.lang == "en"
    assert RssV1Channel().parse(raw("rss_v1", FEED, body, status=404), "x") == []


def test_rss_v1_keeps_the_eight_newest_entries_of_a_feed() -> None:
    entries = "".join(
        f"<item><title>Entry {hour}</title><link>https://feed.example/e/{hour}</link>"
        f"<pubDate>Mon, 05 Oct 2026 {hour:02d}:00:00 +0000</pubDate></item>"
        for hour in range(10)
    )
    documents = RssV1Channel().parse(raw("rss_v1", FEED, rss(entries)), "t1/rss_v1/001.json.gz")
    assert [document.title for document in documents] == [f"Entry {hour}" for hour in range(9, 1, -1)]


def test_gnews_parses_the_recorded_payload_like_production() -> None:
    payload = {
        "articles": [
            {"title": "Mortgage rates rise", "url": "https://news.example/a", "publishedAt": "2026-10-05T00:30:00Z", "description": "Banks follow."},
            {"title": "", "url": "https://news.example/b"},
            {"title": "A feed", "url": "https://news.example/rss"},
            {"title": "Script", "url": "javascript:alert(1)"},
        ]
    }
    (document,) = GNewsChannel().parse(raw("gnews", "https://gnews.io/api/v4/search?apikey=***", json.dumps(payload).encode()), "x")
    assert (document.url, document.source_name, document.lang, document.summary) == ("https://news.example/a", "gnews", "en", "Banks follow.")
    errors = {"errors": ["You have reached your request limit"]}
    assert GNewsChannel().parse(raw("gnews", "https://gnews.io/x", json.dumps(errors).encode()), "x") == []


def test_an_unreadable_feed_is_a_failure_of_the_day_not_a_crash(lab_root: Path) -> None:
    store = LabStore(lab_root)
    store.write_record(raw("rss_v1", FEED, b"<rss><channel><item>"))
    store.write_record(raw("rss_v1", "https://feed2.example/rss", rss("<item><title>Ok</title><link>https://feed2.example/1</link></item>")))
    inputs = load_day_inputs(store, FIXTURE_DAY, "t1")
    assert [document.url for document in inputs.documents] == ["https://feed2.example/1"]
    (failure,) = inputs.failures
    assert re.match(r"t1/rss_v1/001\.json\.gz: unreadable response \(ParseError", failure)


# --- v1.5: an owner with their own feeds (step DS-0b.1) ------------------------------

OWN_FEED = "https://mortgage-news.example/rss"
SHARED_FEED = "https://ai-news.example/rss"
BROKEN_SHARED_FEED = "https://ai-weekly.example/rss"


def _mortgage_topic(**rubric) -> object:
    (topic,) = parse_topics(
        [
            {
                "topic_id": "t1",
                "category": "broad",
                "tier": "allowed",
                "formulations": {"short": "ипотека", "normal": "ипотека и жильё", "long": "ипотека, ставки и жильё"},
                "v1": {"label_ru": "Ипотека", "keywords": ["ипотек*"], **rubric},
            }
        ]
    )
    return topic


def _owner_and_shared_feeds(lab_root: Path) -> LabStore:
    """One day of `rss_v1`: the owner's feed, a shared feed, and a shared one that is broken."""
    store = LabStore(lab_root)
    store.write_record(
        raw(
            "rss_v1",
            OWN_FEED,
            rss(
                "<item><title>Ставки по ипотеке снизились</title><link>https://mortgage-news.example/1</link>"
                "<pubDate>Mon, 05 Oct 2026 01:00:00 +0000</pubDate></item>"
                "<item><title>Ипотека для семей: новые условия</title><link>https://mortgage-news.example/2</link>"
                "<pubDate>Mon, 05 Oct 2026 00:30:00 +0000</pubDate></item>"
            ),
        )
    )
    store.write_record(
        raw(
            "rss_v1",
            SHARED_FEED,
            rss(
                "<item><title>AI agents ship to every bank</title><link>https://ai-news.example/1</link>"
                "<pubDate>Mon, 05 Oct 2026 01:30:00 +0000</pubDate></item>"
            ),
        )
    )
    store.write_record(raw("rss_v1", BROKEN_SHARED_FEED, b"<rss><channel><item>"))
    return store


def test_an_owner_with_their_own_feeds_is_recorded_as_v1_5(lab_root: Path) -> None:
    """The lab's baseline of such an owner is not v1: its day reads only the
    owner's feeds -- not their documents, time or failures of the shared ones --
    and its result is recorded as `v1.5`."""
    store = _owner_and_shared_feeds(lab_root)
    inputs = load_day_inputs(store, FIXTURE_DAY, "t1")
    pipeline = V1Pipeline(channels=("rss_v1",), selection="keywords")

    owner = pipeline.run(inputs, Brief(topic=_mortgage_topic(feeds=[OWN_FEED]), day=FIXTURE_DAY))
    shared = pipeline.run(inputs, Brief(topic=_mortgage_topic(), day=FIXTURE_DAY))

    assert owner.label == "v1.5" and owner.trace["pipeline"] == "v1.5"
    assert owner.trace["feeds"] == [OWN_FEED]
    assert {item.document.source_name for item in owner.ranked} == {OWN_FEED}
    assert owner.trace["records"] == ["t1/rss_v1/001.json.gz"]
    assert owner.trace["failures"] == []
    # The same day without a list is today's v1: every feed, and its failure.
    assert shared.label == "v1" and "feeds" not in shared.trace
    assert {item.document.source_name for item in shared.ranked} == {OWN_FEED, SHARED_FEED}
    assert len(shared.trace["failures"]) == 1


def test_a_v1_5_day_is_not_topped_up_with_ai_material(lab_root: Path) -> None:
    """A client's day by default (step DS-0b.2): two on-topic entries are a thin
    day, not a day borrowed up to three from the AI entry of the owner's feed."""
    store = LabStore(lab_root)
    store.write_record(
        raw(
            "rss_v1",
            OWN_FEED,
            rss(
                "<item><title>Ставки по ипотеке снизились</title><link>https://mortgage-news.example/1</link>"
                "<pubDate>Mon, 05 Oct 2026 01:00:00 +0000</pubDate></item>"
                "<item><title>Ипотека для семей: новые условия</title><link>https://mortgage-news.example/2</link>"
                "<pubDate>Mon, 05 Oct 2026 00:30:00 +0000</pubDate></item>"
                "<item><title>Нейросеть оценит квартиру за минуту</title><link>https://mortgage-news.example/3</link>"
                "<pubDate>Mon, 05 Oct 2026 01:30:00 +0000</pubDate></item>"
            ),
        )
    )
    inputs = load_day_inputs(store, FIXTURE_DAY, "t1")
    pipeline = V1Pipeline(channels=("rss_v1",), selection="keywords")

    client = pipeline.run(inputs, Brief(topic=_mortgage_topic(feeds=[OWN_FEED]), day=FIXTURE_DAY))
    baseline = pipeline.run(inputs, Brief(topic=_mortgage_topic(), day=FIXTURE_DAY))

    ai_entry = "https://mortgage-news.example/3"
    assert ai_entry not in selected_urls(client) and len(selected_urls(client)) == 2
    assert "not topped up" in client.trace["reasons"]["expand"]
    # v1 of the same feed is the administrator's day: topped up, as before.
    assert ai_entry in selected_urls(baseline)


def test_the_replay_writes_a_v1_5_day_under_its_own_name(lab_root: Path) -> None:
    store = _owner_and_shared_feeds(lab_root)

    summary = run_replay(
        store,
        [V1Pipeline(channels=("rss_v1",), selection="keywords")],
        [_mortgage_topic(feeds=[OWN_FEED])],
        [FIXTURE_DAY],
        run_id="v1-5",
    )

    rows = [json.loads(line) for line in (summary.run_dir / "candidates.jsonl").read_text(encoding="utf-8").splitlines()]
    traces = [json.loads(line) for line in (summary.run_dir / "traces.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows and {row["pipeline"] for row in rows} == {"v1.5"}
    assert {row["source_domain"] for row in rows} == {"mortgage-news.example"}
    assert [trace["pipeline"] for trace in traces] == ["v1.5"]


def test_the_feeds_of_a_lab_topic_go_through_the_products_validator(lab_root: Path) -> None:
    store = _owner_and_shared_feeds(lab_root)
    inputs = load_day_inputs(store, FIXTURE_DAY, "t1")
    pipeline = V1Pipeline(channels=("rss_v1",), selection="keywords")

    for refused in (["ftp://mortgage-news.example/rss"], ["https://user:pw@mortgage-news.example/rss"]):
        with pytest.raises(ContractError, match="v1 feeds"):
            pipeline.run(inputs, Brief(topic=_mortgage_topic(feeds=refused), day=FIXTURE_DAY))
    with pytest.raises(ContractError, match="v1.feeds"):
        _mortgage_topic(feeds=OWN_FEED)
