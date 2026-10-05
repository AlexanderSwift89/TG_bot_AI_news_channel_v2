"""The one post shape both messengers send, and the budget it lives in.

Telegram and MAX render through the same function; what is pinned here is the
shape itself -- the post inside 700 visible characters, sources only on the
site behind the reading link -- and that the two surfaces cannot drift apart.
"""

from __future__ import annotations

import pytest

from app.surfaces.base import MESSENGER_BODY_LIMIT, SurfaceError, SurfacePayload
from app.surfaces.max import MaxPublisher
from app.surfaces.telegram import TelegramPublisher

# What `build_payload` puts into `credit` for a model's text under a model's
# cover (`app/ai_disclosure.py`; the rule is pinned in `test_ai_disclosure.py`).
DISCLOSURE = "Текст и обложка подготовлены с помощью ИИ и могут содержать неточности"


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
        public_url="https://ainewsdesk.ru/?week=2026-09-13#post-42",
        topic="llm_and_agents",
        topic_label="LLM и агенты",
        credit=DISCLOSURE,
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
    assert (
        '<a href="https://ainewsdesk.ru/?week=2026-09-13#post-42">Читать на ainewsdesk.ru</a>'
        in rendered.text
    )
    assert rendered.text.endswith(f"<i>{DISCLOSURE}</i>")


def test_the_site_link_falls_back_when_no_host_is_configured(telegram: TelegramPublisher) -> None:
    rendered = telegram.render(_payload(POST, site_host=""))

    assert ">Читать на сайте</a>" in rendered.text


# --- The reading link's label follows the material's owner ----------------------
#
# Written before `SurfacePayload` had the field (`owner-surfaces-v1`, T1-T2): a
# moderator's post never reaches the site, so its messenger post links to the
# technical article page with its own wording, while the administrator's post
# keeps "Читать на <site>". The label is an input of the renderer, not a rule
# it derives -- the service decides, the renderer only prints.


def test_a_link_label_replaces_the_site_wording_on_both_messengers(
    telegram: TelegramPublisher, max_publisher: MaxPublisher
) -> None:
    payload = _payload(
        POST,
        public_url="https://api.test/news/2026-09-07-abcdef12",
        link_label="Читать полностью",
    )

    for publisher in (telegram, max_publisher):
        rendered = publisher.render(payload)
        assert '<a href="https://api.test/news/2026-09-07-abcdef12">Читать полностью</a>' in rendered.text
        assert "Читать на" not in rendered.text


def test_an_empty_label_keeps_the_site_wording(telegram: TelegramPublisher) -> None:
    rendered = telegram.render(_payload(POST, link_label=""))

    assert ">Читать на ainewsdesk.ru</a>" in rendered.text


def test_the_label_is_escaped_like_any_other_text(telegram: TelegramPublisher) -> None:
    rendered = telegram.render(_payload(POST, link_label="Читать <полностью> & ещё"))

    assert ">Читать &lt;полностью&gt; &amp; ещё</a>" in rendered.text


def test_theses_are_separated_by_a_blank_line(telegram: TelegramPublisher) -> None:
    rendered = telegram.render(_payload(POST))

    assert "🚀 Первый тезис.\n\n📊 Второй тезис с цифрой 42." in rendered.text


def test_the_renderer_inserts_blank_lines_when_the_body_had_none(
    telegram: TelegramPublisher,
) -> None:
    rendered = telegram.render(_payload("Тема: Заголовок\n🚀 Первый.\n📊 Второй."))

    assert "🚀 Первый.\n\n📊 Второй." in rendered.text


def test_sources_stay_off_the_channel_and_on_the_site(
    telegram: TelegramPublisher,
) -> None:
    rendered = telegram.render(_payload(POST))

    assert "Источники" not in rendered.text
    assert "https://a.test/1" not in rendered.text
    assert rendered.followups == ()
    assert "Читать на ainewsdesk.ru" in rendered.text


def test_a_post_without_sources_still_has_no_followup(telegram: TelegramPublisher) -> None:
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
    assert left.followups == ()
    assert left.limit == right.limit == MESSENGER_BODY_LIMIT


# --- The last line says the post was prepared with AI ------------------------------
#
# `build_payload` puts the AI disclosure into `credit` (`ai-content-disclosure-v1`,
# owner decision 19; the rule is pinned in `test_ai_disclosure.py`). What is pinned
# here is its place -- last, in italics, under the reading link, outside the
# editor's budget -- and that a body using its whole budget still leaves the
# Telegram caption room for it.


def test_the_disclosure_is_the_last_line_under_the_link(
    telegram: TelegramPublisher, max_publisher: MaxPublisher
) -> None:
    payload = _payload(POST, credit=DISCLOSURE)

    for publisher in (telegram, max_publisher):
        rendered = publisher.render(payload)
        assert rendered.text.endswith(f"Читать на ainewsdesk.ru</a>\n<i>{DISCLOSURE}</i>")
        assert rendered.visible_length == publisher.render(_payload(POST, credit="")).visible_length


@pytest.mark.parametrize("link_label", ["", "Читать полностью"])
def test_at_the_full_budget_the_whole_caption_still_fits_telegram(
    telegram: TelegramPublisher, link_label: str
) -> None:
    """Telegram caps a photo caption at 1024 UTF-16 units of visible text: the
    body may take 700 of them, the link and the disclosure live in the rest."""

    from app.surfaces import telegram as telegram_surface
    from app.surfaces.base import TELEGRAM_SPEC

    body = "Заголовок\n\n" + "x" * (MESSENGER_BODY_LIMIT - len("Заголовок\n\n"))
    rendered = telegram.render(
        _payload(
            body,
            credit=DISCLOSURE,
            link_label=link_label,
            site_host="news.a-rather-long-subdomain.ainewsdesk.ru",
        )
    )

    assert rendered.visible_length == MESSENGER_BODY_LIMIT
    assert not rendered.over_budget
    assert telegram_surface.visible_length(rendered.text) <= TELEGRAM_SPEC.body_limit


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
