"""How a post becomes a Telegram caption, and where it refuses to.

The shape of the post is shared with MAX and pinned in
`test_messenger_render.py`; what is Telegram's own is how it measures -- markup
does not count, an emoji outside the BMP counts twice -- and how it delivers:
the post as a photo caption, the source list as replies to it.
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
        public_url="https://site.test/?week=2026-09-13#post-42",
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


def test_sources_stay_off_the_caption(
    publisher: TelegramPublisher,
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
    assert rendered.followups == ()


def test_an_over_long_caption_is_refused_rather_than_truncated(
    publisher: TelegramPublisher,
) -> None:
    """A post cut mid-sentence in a public channel is worse than no post.

    The moderator can shorten the version in the console; this code cannot do
    it well, so it says so instead of doing it badly.
    """

    rendered = publisher.render(_payload("Заголовок\n\n" + "очень длинный текст. " * 40))
    assert rendered.over_budget
    assert rendered.limit == 700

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
    assert receipt.followup_ids == ()
    assert len(calls) == 1


def test_publish_does_not_send_a_source_followup(
    publisher: TelegramPublisher, monkeypatch
) -> None:
    calls: list[str] = []

    def _post_json(url, payload, **kwargs):
        calls.append(url)
        return {"ok": True, "result": {"message_id": 7}}

    monkeypatch.setattr("app.surfaces.telegram.post_json", _post_json)
    rendered = publisher.render(_payload("Заголовок\n\nТекст."))

    receipt = publisher.publish(rendered, idempotency_key="k")

    assert receipt.external_id == "7"
    assert receipt.followup_ids == ()
    assert receipt.warning == ""
    assert all(not url.endswith("/sendMessage") for url in calls)


def test_retract_removes_the_replies_and_then_the_post(
    publisher: TelegramPublisher, monkeypatch
) -> None:
    from app.surfaces.base import PublicationReceipt

    deleted: list[int] = []

    def _post_json(url, payload, **kwargs):
        assert url.endswith("/deleteMessage")
        deleted.append(payload["message_id"])
        return {"ok": True, "result": True}

    monkeypatch.setattr("app.surfaces.telegram.post_json", _post_json)

    publisher.retract(PublicationReceipt(external_id="7", followup_ids=("8", "9")))

    assert deleted == [8, 9, 7]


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


def test_a_reply_already_deleted_by_hand_does_not_block_the_retraction(
    publisher: TelegramPublisher, monkeypatch
) -> None:
    from app.surfaces.base import PublicationReceipt

    deleted: list[int] = []

    def _post_json(url, payload, **kwargs):
        if payload["message_id"] == 8:
            return {"ok": False, "description": "message to delete not found"}
        deleted.append(payload["message_id"])
        return {"ok": True, "result": True}

    monkeypatch.setattr("app.surfaces.telegram.post_json", _post_json)

    publisher.retract(PublicationReceipt(external_id="7", followup_ids=("8", "9")))

    assert deleted == [9, 7]


def test_retract_past_48_hours_is_refused_before_the_api_is_called(
    publisher: TelegramPublisher, monkeypatch
) -> None:
    """The console promises «срок отзыва истёк», not MESSAGE_DELETE_FORBIDDEN."""

    from datetime import timedelta

    from app.surfaces.base import PublicationReceipt
    from app.time_utils import utc_now_naive

    monkeypatch.setattr(
        "app.surfaces.telegram.post_json",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not call Telegram")),
    )
    old = (utc_now_naive() - timedelta(hours=49)).isoformat()

    with pytest.raises(SurfaceError, match="срок отзыва истёк.*48 ч"):
        publisher.retract(PublicationReceipt(external_id="7", published_at=old))


def test_retract_inside_48_hours_still_goes_to_the_api(
    publisher: TelegramPublisher, monkeypatch
) -> None:
    from datetime import timedelta

    from app.surfaces.base import PublicationReceipt
    from app.time_utils import utc_now_naive

    deleted: list[int] = []
    monkeypatch.setattr(
        "app.surfaces.telegram.post_json",
        lambda url, payload, **kwargs: deleted.append(payload["message_id"]) or {"ok": True, "result": True},
    )
    recent = (utc_now_naive() - timedelta(hours=47)).isoformat()

    publisher.retract(PublicationReceipt(external_id="7", published_at=recent))

    assert deleted == [7]
