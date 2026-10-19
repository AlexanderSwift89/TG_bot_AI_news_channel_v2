"""A provider's content filter answering instead of the model is no answer.

GigaChat ends a request its filter rejects with `finish_reason: "blacklist"`
and a canned refusal in `content`; DeepSeek ends an answer its filter flagged
with `content_filter`, keeping whatever the filter left. Both arrive as HTTP
200 with text in `content`, and that text used to be taken at its word: a
refusal became a post body, a translation, a selection or a cover prompt, and
the ledger booked a normal call. A filter answers the same request the same
way, so none of these paths may ask twice.

The network is faked at `post_json`, so the extraction under test is the one
production runs.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

import pytest

from app.config import Settings
from app.content_generation import ContentGenerator, extract_chat_completion
from app.db import Database
from app.http_client import is_transient_error
from app.ingestion import normalize_items
from app.models import RawNewsItem
from app.prompts.author import POST_SYSTEM_PROMPT
from app.prompts.translation import SOURCE_TITLES_SYSTEM_PROMPT, TRANSLATION_SYSTEM_PROMPT
from app.service import AINewsService
from app.usage_tracking import STATUS_EMPTY, STATUS_OK

TOPIC = "llm_and_agents"
SELECTION_PROMPT = "Ты отбираешь релевантные новости по теме."

# Illustrative wording: the API reference documents the finish reason, not the
# refusal text, and nothing below may depend on it.
CANNED_REFUSAL = "Не люблю менять тему разговора, но вот сейчас тот самый случай."
# DeepSeek keeps what its filter left of the answer.
PARTIAL_RU = "ИИ-агенты: компании переводят агентов в прод, и первое, что"
PARTIAL_EN = "AI agents: companies are moving agents into production, and the first"

RU_BODY = (
    "LLM и агенты: компании переводят агентов в прод\n\n"
    + "Команды сравнивают новый инструмент с прежним стеком и считают стоимость "
    "сопровождения. " * 12
)
EN_BODY = (
    "AI agents move into production\n\n"
    + "Teams compare the new tool with their previous stack and count the cost "
    "of maintenance. " * 12
)

FILTERS = [
    pytest.param("gigachat", "blacklist", "GigaChat", id="gigachat-blacklist"),
    pytest.param("deepseek", "content_filter", "DeepSeek", id="deepseek-content_filter"),
]


def filtered_reply(reason: str, content: str = CANNED_REFUSAL) -> dict:
    """What a provider sends when its filter, not the model, ended the answer."""
    return {
        "object": "chat.completion",
        "model": "GigaChat-2-Max:2.0.28.2" if reason == "blacklist" else "deepseek-v4-flash",
        "choices": [
            {
                "index": 0,
                "finish_reason": reason,
                "message": {"role": "assistant", "content": content},
            }
        ],
        "usage": {"prompt_tokens": 812, "completion_tokens": 19, "total_tokens": 831},
    }


def reply(content: str) -> dict:
    return {
        "object": "chat.completion",
        "choices": [
            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}
        ],
        "usage": {"prompt_tokens": 500, "completion_tokens": 300, "total_tokens": 800},
    }


def blocked(label: str, reason: str) -> str:
    return f"{label} content filter blocked the answer (finish_reason={reason})"


class FakeChat:
    """`post_json` stand-in: answers by system prompt and keeps every request."""

    def __init__(self, answers: list[tuple[str, dict]] | None = None, default: dict | None = None) -> None:
        self.answers = answers or []
        self.default = default
        self.urls: list[str] = []
        self.systems: list[str] = []

    def __call__(self, url, payload, headers=None, timeout=30, allow_insecure_retry=False):
        self.urls.append(url)
        messages = payload.get("messages") or [{}]
        system = str(messages[0].get("content") or "")
        self.systems.append(system)
        for marker, answer in self.answers:
            if marker in system:
                return answer
        if self.default is None:
            raise AssertionError(f"unexpected request to {url}: {system[:80]!r}")
        return self.default


def live(settings: Settings, provider: str, **overrides: object) -> Settings:
    # A dotted key is taken as a bearer token as it is, so no OAuth call is made.
    key = (
        {"gigachat_api_key": "giga.bearer.token"}
        if provider == "gigachat"
        else {"deepseek_api_key": "sk-test"}
    )
    return settings.model_copy(update={"content_provider": provider, **key, **overrides})


def raw_feed() -> list[RawNewsItem]:
    now = datetime.now(UTC).replace(tzinfo=None)
    return [
        RawNewsItem(
            source_name="rss",
            title=f"ИИ-агенты и LLM выходят в прод {idx}",
            url=f"https://example.ru/news/{idx}",
            language="ru",
            published_at=now,
        )
        for idx in range(1, 5)
    ]


def install(monkeypatch, chat: FakeChat) -> FakeChat:
    monkeypatch.setattr("app.content_generation.post_json", chat)
    return chat


def logged(generator: ContentGenerator, kind: str, provider: str) -> dict[str, str]:
    return next(
        entry
        for entry in generator.drain_prompt_logs()
        if entry["kind"] == kind and entry["provider"] == provider
    )


# --- The extraction -----------------------------------------------------------


@pytest.mark.parametrize(("provider", "reason", "label"), FILTERS)
def test_a_filtered_completion_is_no_answer_whatever_its_content(provider, reason, label) -> None:
    extract = extract_chat_completion(filtered_reply(reason), provider=provider)

    assert extract.text is None
    assert extract.blocked
    assert extract.finish_reason == reason
    assert extract.empty_detail == blocked(label, reason)

    finished = extract_chat_completion(reply("Текст."), provider=provider)
    assert finished.text == "Текст." and not finished.blocked


# --- The paths a refusal used to take -------------------------------------------


@pytest.mark.parametrize(("provider", "reason", "label"), FILTERS)
def test_a_filtered_post_body_falls_back_to_the_template_and_names_the_filter(
    settings, monkeypatch, provider, reason, label
) -> None:
    # The author's call alone: the knowledge sheet before it is its own call,
    # whose failure leaves the author writing from the sources (tests/test_knowledge_sheet.py).
    generator = ContentGenerator(settings=live(settings, provider, editorial_knowledge_enabled=False))
    content = CANNED_REFUSAL if provider == "gigachat" else PARTIAL_RU
    chat = install(monkeypatch, FakeChat(default=filtered_reply(reason, content)))

    body, _links = generator.generate_post(normalize_items(raw_feed()), TOPIC)

    assert content not in body
    assert generator.last_content_provider == "local"
    assert generator.last_content_error == blocked(label, reason)
    # Permanent by the shared classification: nothing upstream retries it.
    assert not is_transient_error(generator.last_content_error)
    # One request: no second attempt, and no editor asked to review a refusal.
    assert len(chat.urls) == 1
    (record,) = generator.drain_usage_records()
    # The call was billed, so its row stays -- but not as a call that produced text.
    assert record.status == STATUS_EMPTY
    assert (record.input_tokens, record.output_tokens) == (812, 19)
    assert logged(generator, "post_summary", provider)["response"] == (
        f"(no answer: {blocked(label, reason)})"
    )


@pytest.mark.parametrize(
    ("provider", "reason", "label", "content"),
    [
        pytest.param("gigachat", "blacklist", "GigaChat", CANNED_REFUSAL, id="gigachat-blacklist"),
        # English enough to pass the echo check: before, it went out as the English edition.
        pytest.param("deepseek", "content_filter", "DeepSeek", PARTIAL_EN, id="deepseek-content_filter"),
    ],
)
def test_a_filtered_translation_is_asked_once_and_names_the_filter(
    settings, monkeypatch, provider, reason, label, content
) -> None:
    generator = ContentGenerator(settings=live(settings, provider))
    chat = install(monkeypatch, FakeChat(default=filtered_reply(reason, content)))

    assert generator.translate_to_en(RU_BODY) is None

    # The second attempt exists for a model that echoed Russian. A filter's
    # answer does not change on a second request; it is only billed again.
    assert len(chat.urls) == 1
    assert generator.last_translation_provider is None
    assert generator.last_translation_error == blocked(label, reason)
    (record,) = generator.drain_usage_records()
    assert record.status == STATUS_EMPTY


@pytest.mark.parametrize(
    ("provider", "reason", "label", "content"),
    [
        pytest.param("gigachat", "blacklist", "GigaChat", CANNED_REFUSAL, id="gigachat-blacklist"),
        # Shaped like a valid selection on purpose: what a filter cut or
        # replaced is not an answer, however well it parses.
        pytest.param(
            "deepseek", "content_filter", "DeepSeek",
            json.dumps({"selected_indices": [2, 1]}), id="deepseek-content_filter",
        ),
    ],
)
def test_a_filtered_selection_falls_back_to_the_keywords(
    settings, monkeypatch, provider, reason, label, content
) -> None:
    generator = ContentGenerator(settings=live(settings, provider))
    chat = install(monkeypatch, FakeChat(default=filtered_reply(reason, content)))
    items = normalize_items(raw_feed())

    selected, why = generator.select_items_for_topic(items, TOPIC, limit=2)

    assert why == "llm topic selection unavailable; used keyword fallback"
    assert selected == generator._select_items_for_topic_local(items, TOPIC, 2)
    assert len(chat.urls) == 1
    (record,) = generator.drain_usage_records()
    assert record.status == STATUS_EMPTY
    assert logged(generator, "topic_selection", provider)["response"] == (
        f"(no answer: {blocked(label, reason)})"
    )


def test_a_filtered_editor_verdict_ends_the_review_with_the_reason(settings, monkeypatch) -> None:
    generator = ContentGenerator(settings=live(settings, "gigachat"))
    chat = install(monkeypatch, FakeChat(default=filtered_reply("blacklist")))

    body = generator.run_editorial_review(RU_BODY, topic=TOPIC, sources=["[ru] Источник."])

    assert body == generator.clean_editorial_text(RU_BODY)
    review = generator.last_editorial_review
    assert review["rounds"] == 0
    assert review["verdict"] == ""
    assert review["error"] == blocked("GigaChat", "blacklist")
    assert len(chat.urls) == 1


def test_a_filtered_adaptation_is_asked_once_and_raises_the_reason(settings, monkeypatch) -> None:
    generator = ContentGenerator(settings=live(settings, "gigachat"))
    chat = install(monkeypatch, FakeChat(default=filtered_reply("blacklist")))

    with pytest.raises(ValueError, match=re.escape(blocked("GigaChat", "blacklist"))):
        generator.adapt_for_surface(
            RU_BODY, surface_kind="max", limit_chars=700, topic_label="LLM и агенты"
        )

    assert len(chat.urls) == 1


def test_a_filtered_cover_prompt_is_neither_drawn_nor_asked_twice(settings, monkeypatch) -> None:
    configured = live(
        settings,
        "gigachat",
        image_provider="yandexart",
        yandex_art_api_key="yandex-key",
        yandex_art_folder_id="folder",
    )
    generator = ContentGenerator(settings=configured)
    chat = install(monkeypatch, FakeChat(default=filtered_reply("blacklist")))

    assert generator.generate_image(RU_BODY, TOPIC) is None

    # One art-director call and no Images API request: the refusal is not a prompt.
    assert chat.urls == [configured.gigachat_base_url]
    assert generator.last_image_error == (
        f"text LLM did not return an image prompt: {blocked('GigaChat', 'blacklist')}"
    )


# --- What the desk sees ----------------------------------------------------------


def _service(settings: Settings) -> AINewsService:
    return AINewsService(
        settings=settings, db=Database(":memory:"), generator=ContentGenerator(settings=settings)
    )


def _ledger(service: AINewsService) -> list[tuple[str, str, int | None]]:
    rows = service.db.conn.execute(
        "SELECT kind, status, input_tokens FROM generation_usage ORDER BY id"
    ).fetchall()
    return [(row["kind"], row["status"], row["input_tokens"]) for row in rows]


def test_a_draft_whose_body_the_filter_refused_says_why(settings, monkeypatch) -> None:
    service = _service(live(settings, "gigachat", editorial_review_enabled=False))
    install(
        monkeypatch,
        FakeChat(
            [
                (SELECTION_PROMPT, reply(json.dumps({"selected_indices": [1, 2, 3, 4]}))),
                (POST_SYSTEM_PROMPT, filtered_reply("blacklist")),
                (SOURCE_TITLES_SYSTEM_PROMPT, reply('{"titles": {}}')),
                (TRANSLATION_SYSTEM_PROMPT, reply(EN_BODY)),
            ]
        ),
    )

    draft = service.ingest_and_prepare(raw_feed(), scheduled_post_date="2026-01-05", topic=TOPIC)

    assert CANNED_REFUSAL not in draft.body_ru
    assert draft.metadata["content_provider"] == "local"
    assert draft.metadata["content_generation_error"] == blocked("GigaChat", "blacklist")
    ledger = _ledger(service)
    assert ("post_summary", STATUS_EMPTY, 812) in ledger
    assert ("post_translation", STATUS_OK, 500) in ledger


def test_a_required_translation_the_filter_refused_fails_with_the_reason(
    settings, monkeypatch
) -> None:
    service = _service(
        live(settings, "gigachat", editorial_review_enabled=False, translation_required=True)
    )
    install(
        monkeypatch,
        FakeChat(
            [
                (SELECTION_PROMPT, reply(json.dumps({"selected_indices": [1, 2, 3, 4]}))),
                (POST_SYSTEM_PROMPT, reply(RU_BODY)),
                (SOURCE_TITLES_SYSTEM_PROMPT, reply('{"titles": {}}')),
                (TRANSLATION_SYSTEM_PROMPT, filtered_reply("blacklist")),
            ]
        ),
    )

    with pytest.raises(
        ValueError,
        match=re.escape(f"translation failed: {blocked('GigaChat', 'blacklist')}"),
    ):
        service.ingest_and_prepare(raw_feed(), scheduled_post_date="2026-01-05", topic=TOPIC)

    # The draft is not stored, the bill is.
    assert [row for row in _ledger(service) if row[0] == "post_translation"] == [
        ("post_translation", STATUS_EMPTY, 812)
    ]
