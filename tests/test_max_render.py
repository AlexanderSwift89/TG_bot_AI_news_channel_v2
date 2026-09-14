"""How a post becomes a MAX message, and where it refuses to.

MAX caps the whole message at 4000 visible characters, not a 1024-character
photo caption. Markup does not count; unlike Telegram, an astral emoji costs
one character, not two UTF-16 units.
"""

from __future__ import annotations

import pytest

from app.config import Settings
from app.content_generation import ContentGenerator
from app.surfaces.base import SurfaceError, SurfacePayload
from app.surfaces.max import MaxPublisher, visible_length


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
def publisher() -> MaxPublisher:
    return MaxPublisher(
        secrets={"bot_token": "max-secret-token"},
        config={"chat_id": "-70123456789012"},
    )


def test_markup_does_not_count_against_the_limit() -> None:
    assert visible_length("<b>abc</b>") == 3
    assert visible_length('<a href="https://example.com/very/long/path">1</a>') == 1


def test_an_astral_emoji_counts_as_one_character() -> None:
    """MAX's 4000 cap is characters, not Telegram's UTF-16 code units."""

    assert visible_length("🙂") == 1
    assert visible_length("ab") == 2


def test_entities_are_counted_as_the_character_the_reader_sees() -> None:
    assert visible_length("&amp;") == 1


def test_the_headline_becomes_bold_and_is_not_repeated(publisher: MaxPublisher) -> None:
    rendered = publisher.render(_payload("Тема: Заголовок дня\n\nПервый абзац.\n\nВторой абзац."))

    assert rendered.text.startswith("<b>Тема: Заголовок дня</b>")
    assert rendered.text.count("Заголовок дня") == 1
    # The editorial budget, not the platform cap: a MAX post is the Telegram post.
    assert rendered.limit == 700


def test_special_characters_are_escaped(publisher: MaxPublisher) -> None:
    rendered = publisher.render(_payload("Ford & Co <script>\n\nТекст про 5 < 7."))

    assert "&amp;" in rendered.text
    assert "&lt;script&gt;" in rendered.text
    assert "<script>" not in rendered.text


def test_sources_follow_as_a_reply_with_their_full_titles(
    publisher: MaxPublisher,
) -> None:
    rendered = publisher.render(
        _payload(
            "Заголовок\n\nТекст.",
            source_links=[
                {"title": "Очень длинное название источника" * 3, "url": "https://a.test/1"},
                {"title": "И ещё одно длинное название", "url": "https://b.test/2"},
            ],
        )
    )

    assert "Источники" not in rendered.text
    assert rendered.followups[0].startswith("Источники:\n")
    assert '2. <a href="https://b.test/2">И ещё одно длинное название</a>' in rendered.followups[0]


def test_a_cover_is_carried_on_the_rendered_post(publisher: MaxPublisher) -> None:
    rendered = publisher.render(_payload("Заголовок\n\nТекст."))

    assert rendered.image_url == "https://api.test/api/images/1"


def test_an_over_long_body_is_refused_rather_than_truncated(
    publisher: MaxPublisher, monkeypatch
) -> None:
    calls: list[object] = []
    monkeypatch.setattr(
        "app.surfaces.max.post_json",
        lambda url, payload, **kwargs: calls.append(url) or {},
    )
    rendered = publisher.render(_payload("Заголовок\n\n" + ("очень длинный текст. " * 40)))
    assert rendered.over_budget
    assert rendered.visible_length > 700

    with pytest.raises(SurfaceError, match="длиннее лимита"):
        publisher.publish(rendered, idempotency_key="k")
    assert calls == []


def test_an_empty_body_is_refused(publisher: MaxPublisher) -> None:
    with pytest.raises(SurfaceError, match="пустой текст"):
        publisher.render(_payload("   "))


def test_missing_credentials_are_refused_at_construction() -> None:
    with pytest.raises(SurfaceError, match="токен"):
        MaxPublisher(secrets={}, config={"chat_id": "-1"})
    with pytest.raises(SurfaceError, match="канал"):
        MaxPublisher(secrets={"bot_token": "tok"}, config={})


def test_a_non_numeric_chat_id_is_refused_without_a_network_call(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.surfaces.max.get_json",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not call MAX")),
    )
    with pytest.raises(SurfaceError, match="целым числом"):
        MaxPublisher(secrets={"bot_token": "tok"}, config={"chat_id": "@channel"})


def test_adaptation_rules_exist_for_max(surface_settings: Settings) -> None:
    generator = ContentGenerator(settings=surface_settings)
    text = generator.adapt_for_surface(
        "Заголовок\n\nКороткий текст для канала MAX.",
        surface_kind="max",
        limit_chars=700,
    )
    assert "Заголовок" in text


def test_max_and_telegram_share_one_adaptation_prompt() -> None:
    """One prompt, one budget: the two messengers cannot be asked for different posts."""

    assert ContentGenerator.MESSENGER_ADAPT_SYSTEM_PROMPT
    assert not hasattr(ContentGenerator, "MAX_ADAPT_SYSTEM_PROMPT")
    assert not hasattr(ContentGenerator, "TELEGRAM_ADAPT_SYSTEM_PROMPT")


def test_an_unknown_surface_still_has_no_adaptation_rules(surface_settings: Settings) -> None:
    generator = ContentGenerator(settings=surface_settings)
    with pytest.raises(ValueError, match="нет правил адаптации"):
        generator.adapt_for_surface("текст", surface_kind="vkontakte", limit_chars=100)
