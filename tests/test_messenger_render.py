"""The one post shape both messengers send, and the budget it lives in.

Telegram and MAX render through the same function; what is pinned here is the
shape itself -- the post inside 700 visible characters, the source list as a
reply with full titles -- and that the two surfaces cannot drift apart.
"""

from __future__ import annotations

import html
import re

import pytest

from app.surfaces.base import MESSENGER_BODY_LIMIT, SurfaceError, SurfacePayload
from app.surfaces.max import MaxPublisher
from app.surfaces.messenger import render_sources
from app.surfaces.telegram import TelegramPublisher


def _payload(body: str, **overrides) -> SurfacePayload:
    values = dict(
        entity_kind="post",
        entity_key="d1",
        title="Заголовок",
        body=body,
        image_url="/api/images/1",
        image_absolute_url="https://api.test/api/images/1",
        source_links=[
            {"title": "OpenAI показала новую модель", "url": "https://a.test/1"},
            {"title": "Google & DeepMind <обновили> Gemini", "url": "https://b.test/2"},
            {"title": "", "url": "https://c.test/3"},
        ],
        public_url="https://ainewsdesk.ru/news/2026-09-07-abcdef12",
        topic="llm_and_agents",
        topic_label="LLM и агенты",
        credit="DeepSeek/Alice AI ART",
        published_at="2026-09-07T09:00:00",
        site_host="ainewsdesk.ru",
    )
    values.update(overrides)
    return SurfacePayload(**values)


@pytest.fixture()
def telegram() -> TelegramPublisher:
    return TelegramPublisher(secrets={"bot_token": "1:AA"}, config={"chat_id": "@channel"})


@pytest.fixture()
def max_publisher() -> MaxPublisher:
    return MaxPublisher(secrets={"bot_token": "tok"}, config={"chat_id": "-70123456789012"})


POST = "Тема: Заголовок дня\n\n🚀 Первый тезис.\n\n📊 Второй тезис с цифрой 42."


def test_the_post_is_headline_theses_and_a_link_to_the_site(telegram: TelegramPublisher) -> None:
    rendered = telegram.render(_payload(POST))

    assert rendered.text.startswith("<b>Тема: Заголовок дня</b>")
    assert "🚀 Первый тезис." in rendered.text
    assert '<a href="https://ainewsdesk.ru/news/2026-09-07-abcdef12">Читать на ainewsdesk.ru</a>' in rendered.text
    assert rendered.text.endswith("<i>DeepSeek/Alice AI ART</i>")


def test_the_site_link_falls_back_when_no_host_is_configured(telegram: TelegramPublisher) -> None:
    rendered = telegram.render(_payload(POST, site_host=""))

    assert ">Читать на сайте</a>" in rendered.text


def test_sources_are_not_in_the_post_but_in_a_reply_with_full_titles(
    telegram: TelegramPublisher,
) -> None:
    rendered = telegram.render(_payload(POST))

    assert "Источники" not in rendered.text
    assert "https://a.test/1" not in rendered.text
    assert len(rendered.followups) == 1
    reply = rendered.followups[0]
    assert reply.startswith("Источники:\n")
    assert '1. <a href="https://a.test/1">OpenAI показала новую модель</a>' in reply
    # Escaped, and the title is what the reader sees -- exactly as on the site.
    assert '2. <a href="https://b.test/2">Google &amp; DeepMind &lt;обновили&gt; Gemini</a>' in reply
    # A source without a title still has an address to show.
    assert '3. <a href="https://c.test/3">https://c.test/3</a>' in reply


def test_a_post_without_sources_has_no_reply(telegram: TelegramPublisher) -> None:
    rendered = telegram.render(_payload(POST, source_links=[]))

    assert rendered.followups == ()


def test_the_budget_is_the_body_alone(telegram: TelegramPublisher) -> None:
    """The site link and the credit are the service's lines, not the editor's."""

    # The headline, the blank line after it and the theses are all visible text.
    body = "Заголовок\n\n" + "x" * (MESSENGER_BODY_LIMIT - len("Заголовок\n\n"))
    rendered = telegram.render(_payload(body))

    assert rendered.limit == MESSENGER_BODY_LIMIT == 700
    assert rendered.visible_length == 700
    assert not rendered.over_budget


def test_one_character_past_the_budget_is_refused(telegram: TelegramPublisher) -> None:
    body = "Заголовок\n\n" + "x" * (MESSENGER_BODY_LIMIT - len("Заголовок\n\n") + 1)
    rendered = telegram.render(_payload(body))

    assert rendered.visible_length == 701
    assert rendered.over_budget
    with pytest.raises(SurfaceError, match="701 из 700"):
        telegram.publish(rendered, idempotency_key="k")


def test_telegram_and_max_send_the_same_post(
    telegram: TelegramPublisher, max_publisher: MaxPublisher
) -> None:
    payload = _payload(POST)

    left = telegram.render(payload)
    right = max_publisher.render(payload)

    assert left.text == right.text
    assert left.followups == right.followups
    assert left.limit == right.limit == MESSENGER_BODY_LIMIT


def test_a_long_source_list_is_split_into_several_replies() -> None:
    """A digest carries the week's sources; fifty long titles do not fit one message."""

    links = [
        {"title": f"Источник номер {index}: " + "очень длинное название " * 8, "url": f"https://s.test/{index}"}
        for index in range(1, 51)
    ]

    replies = render_sources(links, measure=len, message_limit=4000)

    assert len(replies) > 1
    assert replies[0].startswith("Источники:\n1. ")
    assert replies[1].startswith("Источники (продолжение):\n")
    for reply in replies:
        assert len(reply) <= 4000
    # Numbering runs across messages, and nothing is lost.
    joined = "\n".join(replies)
    for index in range(1, 51):
        assert f'{index}. <a href="https://s.test/{index}">' in joined


def test_a_split_respects_the_visible_limit_not_the_markup() -> None:
    links = [{"title": "т" * 100, "url": "https://s.test/" + "x" * 300} for _ in range(30)]

    replies = render_sources(links, measure=len, message_limit=1000)

    for reply in replies:
        visible = html.unescape(re.sub(r"<[^>]+>", "", reply))
        assert len(visible) <= 1000


# -- the helpers both adapters share -------------------------------------------


def test_plain_text_strips_markup_and_unescapes_entities() -> None:
    from app.surfaces.messenger import plain_text

    assert plain_text('<b>Заголовок</b>\n<a href="https://x">A &amp; B</a>') == "Заголовок\nA & B"


def test_the_two_measures_differ_only_in_the_unit() -> None:
    """One astral emoji: two UTF-16 units for Telegram, one character for MAX."""

    from app.surfaces import max as max_surface
    from app.surfaces import telegram as telegram_surface

    markup = "<b>🚀</b> &amp; x"
    assert telegram_surface.visible_length(markup) == 6
    assert max_surface.visible_length(markup) == 5


def test_request_timeout_reads_the_service_value_and_survives_garbage() -> None:
    from app.surfaces.messenger import request_timeout

    assert request_timeout({"request_timeout": "45"}, 30) == 45
    assert request_timeout({"request_timeout": ""}, 30) == 30
    assert request_timeout({"request_timeout": "soon"}, 30) == 30
    assert request_timeout({}, 30) == 30


def test_api_error_classifies_transient_failures_the_same_for_both_messengers() -> None:
    from app.surfaces.base import SurfaceError, TransientSurfaceError
    from app.surfaces.messenger import api_error

    transient = api_error(RuntimeError("HTTP 429: Too Many Requests"))
    assert isinstance(transient, TransientSurfaceError)
    final = api_error(RuntimeError("HTTP 400: chat not found"))
    assert isinstance(final, SurfaceError) and not isinstance(final, TransientSurfaceError)
