"""Text LLM pipelines must be identical; only transport differs.

Topic selection, quota, prompts, review, translation and the image-prompt call
are the same for DeepSeek and GigaChat. A short or one-language model answer is
topped up from remaining on-topic items. A quiet day stays short, and
off-subject articles stay out.
"""
from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.config import Settings
from app.content_generation import (
    LLM_TEXT_PROVIDERS,
    ContentGenerator,
    coerce_selection_index,
    parse_selected_indices,
)
from app.db import Database
from app.ingestion import normalize_items
from app.models import Language, RawNewsItem
from app.service import AINewsService

TOPIC = "llm_and_agents"
POST_BODY = ("Практический абзац про LLM-агентов и prompt tooling. " * 40).strip()


def _llm_settings(provider: str) -> Settings:
    defaults = Settings().topic_keywords
    kwargs: dict[str, object] = {
        "sqlite_path": ":memory:",
        "moderator_token": "test-token",
        "content_provider": provider,
        "image_provider": "local",
        "source_provider": "local",
        "editorial_review_enabled": False,
        "translation_required": False,
        "topic_keywords": {
            topic: ["ai", "ии", *keywords] for topic, keywords in defaults.items()
        },
    }
    if provider == "gigachat":
        kwargs["gigachat_api_key"] = "giga-test-key"
    else:
        kwargs["deepseek_api_key"] = "deepseek-test-key"
    return Settings(**kwargs)


def _service(settings: Settings) -> AINewsService:
    generator = ContentGenerator(settings=settings)
    return AINewsService(settings=settings, db=Database(":memory:"), generator=generator)


def _raw(title: str, language: Language, index: int, *, source: str = "rss") -> RawNewsItem:
    host = "example.ru" if language == "ru" else "example.com"
    return RawNewsItem(
        source_name=source,
        title=title,
        url=f"https://{host}/{language}/{index}",
        language=language,
        published_at=datetime.now(UTC).replace(tzinfo=None),
    )


def _bilingual_feed(ru: int = 15, en: int = 15) -> list[RawNewsItem]:
    items = [_raw(f"Нейросети, LLM и agent {i}", "ru", i) for i in range(ru)]
    items += [_raw(f"LLM agent prompt work {i}", "en", i) for i in range(en)]
    return items


def _stub_complete(topic_answer: str | None):
    def complete(
        *,
        provider: str,
        system_prompt: str,
        user_prompt: str,
        kind: str = "llm_completion",
        **_: object,
    ) -> str | None:
        if kind == "topic_selection":
            return topic_answer
        if kind in {"post_summary", "post_translation"}:
            return POST_BODY
        if kind == "source_titles_translation":
            return '{"titles": {}}'
        return "ok"

    return complete


def _split(draft) -> tuple[int, int]:
    languages = [link.get("language") for link in draft.source_links]
    return languages.count("ru"), languages.count("en")


def _ingest_with_stub(provider: str, topic_answer: str | None, feed: list[RawNewsItem] | None = None):
    settings = _llm_settings(provider)
    service = _service(settings)
    service.generator._complete_text = _stub_complete(topic_answer)  # type: ignore[method-assign]
    draft = service.ingest_and_prepare(
        feed if feed is not None else _bilingual_feed(),
        scheduled_post_date="2026-01-05",
        topic=TOPIC,
    )
    return settings, draft


def test_coerce_selection_index_accepts_whole_numbers_and_rejects_bools() -> None:
    assert coerce_selection_index(1) == 1
    assert coerce_selection_index(4.0) == 4
    assert coerce_selection_index("2") == 2
    assert coerce_selection_index("3.0") == 3
    assert coerce_selection_index(True) is None
    assert coerce_selection_index(False) is None
    assert coerce_selection_index(1.5) is None
    assert coerce_selection_index("") is None
    assert coerce_selection_index(None) is None
    assert coerce_selection_index("nope") is None


def test_selected_indices_accept_string_float_and_markdown() -> None:
    answer = """```json
{"selected_indices": ["1", "2", 3, 4.0]}
```"""
    assert parse_selected_indices(answer, item_count=10, limit=30) == [0, 1, 2, 3]


def test_unreadable_json_yields_no_indices() -> None:
    assert parse_selected_indices("sorry, I cannot", item_count=10, limit=30) == []
    assert parse_selected_indices('{"selected_indices": "1,2,3"}', item_count=10, limit=30) == []


@pytest.mark.parametrize("provider", LLM_TEXT_PROVIDERS)
def test_short_ru_selection_is_topped_up_to_quota(provider: str) -> None:
    _, draft = _ingest_with_stub(provider, '{"selected_indices": [1, 2, 3, 4]}')

    assert len(draft.source_links) == 10
    assert _split(draft) == (7, 3)
    assert draft.metadata.get("quota_fallback_reason", "") == ""
    reason = draft.metadata.get("topic_selection_reason", "")
    assert "llm selected 4 items" in reason
    assert "topped up with" in reason
    assert draft.metadata.get("content_provider") == provider


@pytest.mark.parametrize("provider", LLM_TEXT_PROVIDERS)
def test_all_russian_selection_is_filled_from_english_remainder(provider: str) -> None:
    _, draft = _ingest_with_stub(
        provider, '{"selected_indices": [1, 2, 3, 4, 5, 6, 7, 8]}'
    )

    assert len(draft.source_links) == 10
    assert _split(draft) == (7, 3)
    assert draft.metadata.get("quota_fallback_reason", "") == ""
    assert "topped up with" in draft.metadata.get("topic_selection_reason", "")


@pytest.mark.parametrize("provider", LLM_TEXT_PROVIDERS)
def test_dirty_json_is_parsed_and_still_meets_quota(provider: str) -> None:
    _, draft = _ingest_with_stub(
        provider, '```json\n{"selected_indices": ["1", "2", 3, 4.0]}\n```'
    )

    assert len(draft.source_links) == 10
    assert _split(draft) == (7, 3)
    assert draft.metadata.get("quota_fallback_reason", "") == ""


@pytest.mark.parametrize("provider", LLM_TEXT_PROVIDERS)
def test_unreadable_llm_answer_falls_back_to_keywords_and_keeps_quota(provider: str) -> None:
    _, draft = _ingest_with_stub(provider, "это не JSON")

    assert len(draft.source_links) == 10
    assert _split(draft) == (7, 3)
    assert draft.metadata.get("quota_fallback_reason", "") == ""
    assert "keyword fallback" in draft.metadata.get("topic_selection_reason", "")


@pytest.mark.parametrize("provider", LLM_TEXT_PROVIDERS)
def test_thin_day_does_not_cite_off_subject(provider: str) -> None:
    settings, draft = _ingest_with_stub(
        provider,
        '{"selected_indices": [1]}',
        feed=[
            _raw("Новый LLM-agent ускоряет корпоративную поддержку", "ru", 1),
            _raw("Новый вид пауков поселился в 500 километрах восточнее", "ru", 2),
        ],
    )

    cited = {link["url"] for link in draft.source_links}
    assert "https://example.ru/ru/2" not in cited
    assert all("пауков" not in link["title"] for link in draft.source_links)
    assert len(draft.source_links) < settings.items_per_post


@pytest.mark.parametrize("provider", LLM_TEXT_PROVIDERS)
def test_empty_topic_vocabulary_does_not_fill_from_off_subject(provider: str) -> None:
    settings = _llm_settings(provider)
    settings.topic_keywords = {TOPIC: []}
    service = _service(settings)
    service.generator._complete_text = _stub_complete(  # type: ignore[method-assign]
        '{"selected_indices": [1]}'
    )
    feed = [
        _raw("Новый LLM-agent ускоряет корпоративную поддержку", "ru", 1),
        _raw("Новый вид пауков поселился в 500 километрах восточнее", "ru", 2),
    ]

    draft = service.ingest_and_prepare(
        feed, scheduled_post_date="2026-01-05", topic=TOPIC
    )

    assert all("пауков" not in link["title"] for link in draft.source_links)


@pytest.mark.parametrize("provider", LLM_TEXT_PROVIDERS)
def test_topic_selection_prompt_names_language_and_asks_for_a_full_pool(provider: str) -> None:
    generator = ContentGenerator(settings=_llm_settings(provider))
    captured: dict[str, str] = {}

    def complete(
        *,
        provider: str,
        system_prompt: str,
        user_prompt: str,
        kind: str = "llm_completion",
        **_: object,
    ) -> str | None:
        captured["system"] = system_prompt
        captured["user"] = user_prompt
        captured["called_as"] = provider
        return '{"selected_indices": [1]}'

    generator._complete_text = complete  # type: ignore[method-assign]
    items = normalize_items(_bilingual_feed(ru=2, en=2))
    generator._select_indices_via_llm(
        items=items, topic=TOPIC, provider=provider, limit=10
    )

    assert captured["called_as"] == provider
    assert "[ru]" in captured["user"]
    assert "[en]" in captured["user"]
    assert "как можно ближе к 10" in captured["user"]
    assert "Не отбрасывай англоязычные" in captured["user"]


def test_summary_prompt_lists_every_source_and_asks_for_one_thesis() -> None:
    # The author reads every selected source but is no longer told to retell
    # all of them: one thesis and the 2-3 stories that argue it
    # (`post-thesis-analysis-v1`). The post still lists every source below it.
    generator = ContentGenerator(settings=_llm_settings("gigachat"))
    items = normalize_items(_bilingual_feed(ru=3, en=2))
    prompt = generator._build_summary_prompt(items, TOPIC)
    assert all(f"{index}. [" in prompt for index in range(1, 6))
    assert "опирайся на все" not in prompt
    assert "один главный тезис" in prompt


def test_deepseek_and_gigachat_produce_the_same_sources_from_the_same_answers() -> None:
    """The editorial pipeline is one path; the provider name is only a transport label."""
    answer = '{"selected_indices": [1, 2, 3, 4]}'
    drafts = {
        provider: _ingest_with_stub(provider, answer)[1] for provider in LLM_TEXT_PROVIDERS
    }
    deepseek = drafts["deepseek"]
    gigachat = drafts["gigachat"]

    assert [link["url"] for link in deepseek.source_links] == [
        link["url"] for link in gigachat.source_links
    ]
    assert _split(deepseek) == _split(gigachat) == (7, 3)
    assert deepseek.metadata.get("quota_fallback_reason") == gigachat.metadata.get(
        "quota_fallback_reason"
    )
    assert deepseek.metadata.get("topic_selection_reason") == gigachat.metadata.get(
        "topic_selection_reason"
    )
    assert deepseek.metadata.get("selected_count") == gigachat.metadata.get("selected_count")
    assert deepseek.metadata.get("content_provider") == "deepseek"
    assert gigachat.metadata.get("content_provider") == "gigachat"


def test_prompt_kind_sequence_is_identical_for_both_text_llms() -> None:
    recorded: dict[str, list[str]] = {}
    for name in LLM_TEXT_PROVIDERS:
        settings = _llm_settings(name)
        service = _service(settings)
        calls: list[str] = []

        def complete(
            *,
            provider: str,
            system_prompt: str,
            user_prompt: str,
            kind: str = "llm_completion",
            calls: list[str] = calls,
            **_: object,
        ) -> str | None:
            calls.append(kind)
            if kind == "topic_selection":
                return '{"selected_indices": [1, 2, 3, 4]}'
            if kind in {"post_summary", "post_translation"}:
                return POST_BODY
            if kind == "source_titles_translation":
                return '{"titles": {}}'
            return "ok"

        service.generator._complete_text = complete  # type: ignore[method-assign]
        service.ingest_and_prepare(
            _bilingual_feed(),
            scheduled_post_date="2026-01-05",
            topic=TOPIC,
        )
        recorded[name] = list(calls)

    assert recorded["deepseek"] == recorded["gigachat"]
    assert recorded["deepseek"][0] == "topic_selection"
    assert "post_summary" in recorded["deepseek"]
