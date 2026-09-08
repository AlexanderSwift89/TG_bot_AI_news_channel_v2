"""How a post becomes a Telegram caption, and where it refuses to.

The Bot API caption limit is the constraint that shapes this surface, and it is
easy to measure wrongly in two opposite directions: markup does not count toward
it, and an emoji outside the BMP counts twice. Both are pinned here.
"""

from __future__ import annotations

import pytest

from app.surfaces.base import SurfacePayload, SurfaceError
from app.surfaces.telegram import TelegramPublisher, visible_length


def _payload(body: str, **overrides) -> SurfacePayload:
    values = dict(
        entity_kind="post",
        entity_key="d1",
        title="Заголовок",
        body=body,
        image_url="/api/images/1",
        image_absolute_url="https://api.test/api/images/1",
        source_links=[{"title": "Источник", "url": "https://example.com/a"}],
        public_url="https://site.test/news/2026-09-07-abcdef12",
        topic="llm_and_agents",
        topic_label="LLM и агенты",
        credit="DeepSeek/Alice AI ART",
        published_at="2026-09-07T09:00:00",
    )
    values.update(overrides)
    return SurfacePayload(**values)


@pytest.fixture()
def publisher() -> TelegramPublisher:
    return TelegramPublisher(
        secrets={"bot_token": "1:AA"}, config={"chat_id": "@channel"}
    )


def test_markup_does_not_count_against_the_caption_limit() -> None:
    """Telegram measures the text after entities are parsed, not the HTML."""

    assert visible_length("<b>abc</b>") == 3
    assert visible_length('<a href="https://example.com/very/long/path">1</a>') == 1


def test_an_astral_emoji_counts_as_two_because_the_limit_is_utf16() -> None:
    assert visible_length("🙂") == 2
    assert visible_length("ab") == 2


def test_entities_are_counted_as_the_character_the_reader_sees() -> None:
    assert visible_length("&amp;") == 1


def test_the_headline_becomes_bold_and_is_not_repeated(publisher: TelegramPublisher) -> None:
    rendered = publisher.render(_payload("Тема: Заголовок дня\n\nПервый абзац.\n\nВторой абзац."))

    assert rendered.text.startswith("<b>Тема: Заголовок дня</b>")
    assert rendered.text.count("Заголовок дня") == 1


def test_special_characters_are_escaped(publisher: TelegramPublisher) -> None:
    rendered = publisher.render(_payload("Ford & Co <script>\n\nТекст про 5 < 7."))

    assert "&amp;" in rendered.text
    assert "&lt;script&gt;" in rendered.text
    assert "<script>" not in rendered.text


def test_sources_are_numbered_to_spend_the_budget_on_the_post(
    publisher: TelegramPublisher,
) -> None:
    """A source title costs its full length against 1024; a digit costs one."""

    rendered = publisher.render(
        _payload(
            "Заголовок\n\nТекст.",
            source_links=[
                {"title": "Очень длинное название источника" * 3, "url": "https://a.test/1"},
                {"title": "И ещё одно длинное название", "url": "https://b.test/2"},
            ],
        )
    )

    assert "Источники: " in rendered.text
    assert "Очень длинное название" not in rendered.text
    assert '<a href="https://a.test/1">1</a>' in rendered.text


def test_an_over_long_caption_is_refused_rather_than_truncated(
    publisher: TelegramPublisher,
) -> None:
    """A caption cut at 1024 ends mid-sentence in a public channel.

    The moderator can shorten the Telegram version in the console; this code
    cannot do it well, so it says so instead of doing it badly.
    """

    rendered = publisher.render(_payload("Заголовок\n\n" + "очень длинный текст. " * 90))
    assert rendered.over_budget

    with pytest.raises(SurfaceError, match="длиннее лимита"):
        rendered_publish = publisher.publish(rendered, idempotency_key="k")
        assert rendered_publish is None


def test_an_empty_body_is_refused(publisher: TelegramPublisher) -> None:
    with pytest.raises(SurfaceError, match="пустой текст"):
        publisher.render(_payload("   "))


def test_a_post_with_a_cover_goes_out_as_a_photo(
    publisher: TelegramPublisher, monkeypatch
) -> None:
    calls: list[tuple[str, dict]] = []

    def _post_json(url, payload, **kwargs):
        calls.append((url, payload))
        return {"ok": True, "result": {"message_id": 42, "chat": {"username": "channel"}}}

    monkeypatch.setattr("app.surfaces.telegram.post_json", _post_json)
    rendered = publisher.render(_payload("Заголовок\n\nКороткий текст."))

    receipt = publisher.publish(rendered, idempotency_key="k")

    assert calls[0][0].endswith("/sendPhoto")
    assert calls[0][1]["parse_mode"] == "HTML"
    assert calls[0][1]["photo"] == "https://api.test/api/images/1"
    assert receipt.external_id == "42"
    assert receipt.external_url == "https://t.me/channel/42"


def test_a_post_without_a_cover_goes_out_as_a_message(
    publisher: TelegramPublisher, monkeypatch
) -> None:
    calls: list[str] = []

    def _post_json(url, payload, **kwargs):
        calls.append(url)
        return {"ok": True, "result": {"message_id": 7}}

    monkeypatch.setattr("app.surfaces.telegram.post_json", _post_json)
    rendered = publisher.render(_payload("Заголовок\n\nТекст.", image_absolute_url=None))

    publisher.publish(rendered, idempotency_key="k")

    assert calls[0].endswith("/sendMessage")


def test_a_refusal_from_the_api_is_reported_not_swallowed(
    publisher: TelegramPublisher, monkeypatch
) -> None:
    monkeypatch.setattr(
        "app.surfaces.telegram.post_json",
        lambda url, payload, **kwargs: {"ok": False, "description": "chat not found"},
    )
    rendered = publisher.render(_payload("Заголовок\n\nТекст."))

    with pytest.raises(SurfaceError, match="chat not found"):
        publisher.publish(rendered, idempotency_key="k")


def test_missing_credentials_are_refused_at_construction() -> None:
    with pytest.raises(SurfaceError, match="токен"):
        TelegramPublisher(secrets={}, config={"chat_id": "@x"})
    with pytest.raises(SurfaceError, match="канал"):
        TelegramPublisher(secrets={"bot_token": "1:AA"}, config={})
