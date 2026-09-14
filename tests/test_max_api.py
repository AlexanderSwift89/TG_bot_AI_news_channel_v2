"""MAX Bot API seams: headers, query, receipts, errors, retract.

The token must travel in `Authorization` and never in the URL. `chat_id` is a
query parameter. A 429 is transient; a 401 is not. Retract is DELETE, and past
24 hours it must not call the API.
"""

from __future__ import annotations

import io
from datetime import timedelta
from urllib.error import HTTPError

import pytest

from app.surfaces.base import (
    PublicationReceipt,
    RenderedPost,
    SurfaceError,
    SurfacePayload,
    TransientSurfaceError,
)
from app.surfaces.max import MaxPublisher
from app.time_utils import utc_now_naive

TOKEN = "max-secret-token-XYZ"
CHAT_ID = "-70123456789012"


def _publisher() -> MaxPublisher:
    return MaxPublisher(secrets={"bot_token": TOKEN}, config={"chat_id": CHAT_ID})


def _payload() -> SurfacePayload:
    return SurfacePayload(
        entity_kind="post",
        entity_key="d1",
        title="Заголовок",
        body="Заголовок\n\nКороткий текст.",
        image_url="/api/images/1",
        image_absolute_url="https://api.test/api/images/1",
        source_links=[{"title": "Источник", "url": "https://example.com/a"}],
        public_url="https://site.test/news/2026-09-07-abcdef12",
        topic="llm_and_agents",
        topic_label="LLM и агенты",
        credit="DeepSeek/Alice AI ART",
        published_at="2026-09-07T09:00:00",
    )


def _http_error(code: int, reason: str = "error") -> HTTPError:
    return HTTPError(
        "https://platform-api2.max.ru/messages",
        code,
        reason,
        hdrs=None,  # type: ignore[arg-type]
        fp=io.BytesIO(b""),
    )


def _ok_message(**overrides) -> dict:
    message = {
        "body": {"mid": "mid-42"},
        "url": "https://max.ru/c/post/42",
    }
    message.update(overrides)
    return {"message": message}


def test_publish_sends_html_with_the_cover_url(monkeypatch) -> None:
    seen: list[dict] = []

    def _post(url, payload, **kwargs):
        seen.append({"url": url, "payload": payload, **kwargs})
        return _ok_message()

    monkeypatch.setattr("app.surfaces.max.post_json", _post)
    publisher = _publisher()
    receipt = publisher.publish(publisher.render(_payload()), idempotency_key="k")

    # The post, then the source list as a reply to it.
    assert len(seen) == 2
    call = seen[0]
    assert f"chat_id={CHAT_ID}" in call["url"]
    assert "disable_link_preview=true" in call["url"]
    assert TOKEN not in call["url"]
    assert call["headers"]["Authorization"] == TOKEN
    assert call["allow_insecure_retry"] is True
    assert call["payload"]["format"] == "html"
    assert call["payload"]["notify"] is True
    assert call["payload"]["notify"] is not False
    assert call["payload"]["attachments"][0]["type"] == "image"
    assert call["payload"]["attachments"][0]["payload"]["url"] == "https://api.test/api/images/1"
    assert receipt.external_id == "mid-42"
    assert receipt.external_url == "https://max.ru/c/post/42"
    assert receipt.followup_ids == ("mid-42",)


def test_the_source_list_is_a_reply_to_the_post(monkeypatch) -> None:
    seen: list[dict] = []

    def _post(url, payload, **kwargs):
        seen.append(payload)
        return _ok_message(body={"mid": f"mid-{len(seen)}"})

    monkeypatch.setattr("app.surfaces.max.post_json", _post)
    publisher = _publisher()

    receipt = publisher.publish(publisher.render(_payload()), idempotency_key="k")

    reply = seen[1]
    assert reply["link"] == {"type": "reply", "mid": "mid-1"}
    assert reply["format"] == "html"
    assert reply["notify"] is False
    assert reply["text"].startswith("Источники:\n1. ")
    assert "attachments" not in reply
    assert receipt.external_id == "mid-1"
    assert receipt.followup_ids == ("mid-2",)


def test_a_failed_source_reply_is_a_warning_not_a_second_post(monkeypatch) -> None:
    seen: list[dict] = []

    def _post(url, payload, **kwargs):
        seen.append(payload)
        if len(seen) > 1:
            return {"code": "message.too_long", "message": "text too long"}
        return _ok_message()

    monkeypatch.setattr("app.surfaces.max.post_json", _post)

    receipt = _publisher().publish(_publisher().render(_payload()), idempotency_key="k")

    assert receipt.external_id == "mid-42"
    assert receipt.followup_ids == ()
    assert "text too long" in receipt.warning


def test_a_post_without_a_cover_has_no_image_attachment(monkeypatch) -> None:
    seen: list[dict] = []
    monkeypatch.setattr(
        "app.surfaces.max.post_json",
        lambda url, payload, **kwargs: seen.append(payload) or _ok_message(),
    )
    publisher = _publisher()
    payload = _payload()
    payload.image_absolute_url = None
    publisher.publish(publisher.render(payload), idempotency_key="k")

    assert "attachments" not in seen[0]


def test_check_calls_me_and_the_channel(monkeypatch) -> None:
    seen: list[str] = []

    def _get(url, **kwargs):
        seen.append(url)
        assert kwargs["headers"]["Authorization"] == TOKEN
        assert TOKEN not in url
        if url.endswith("/me"):
            return {"username": "desk_bot", "is_bot": True, "first_name": "Desk"}
        return {"type": "channel", "status": "active", "title": "AI News"}

    monkeypatch.setattr("app.surfaces.max.get_json", _get)
    verdict = _publisher().check()

    assert verdict.ok is True
    assert "desk_bot" in verdict.detail
    assert "AI News" in verdict.detail
    assert any(url.endswith("/me") for url in seen)
    assert any(url.endswith(f"/chats/{CHAT_ID}") for url in seen)


def test_check_refuses_a_group_chat(monkeypatch) -> None:
    def _get(url, **kwargs):
        if url.endswith("/me"):
            return {"username": "desk_bot", "is_bot": True}
        return {"type": "chat", "status": "active", "title": "Group"}

    monkeypatch.setattr("app.surfaces.max.get_json", _get)
    verdict = _publisher().check()

    assert verdict.ok is False
    assert "не канал" in verdict.detail


def test_a_429_is_transient(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.surfaces.max.post_json",
        lambda url, payload, **kwargs: (_ for _ in ()).throw(_http_error(429, "Too Many Requests")),
    )
    publisher = _publisher()
    rendered = RenderedPost(text="x", visible_length=1, limit=4000)

    with pytest.raises(TransientSurfaceError, match="HTTP 429"):
        publisher.publish(rendered, idempotency_key="k")


def test_a_401_is_permanent(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.surfaces.max.post_json",
        lambda url, payload, **kwargs: (_ for _ in ()).throw(_http_error(401, "Unauthorized")),
    )
    publisher = _publisher()
    rendered = RenderedPost(text="x", visible_length=1, limit=4000)

    with pytest.raises(SurfaceError, match="HTTP 401") as caught:
        publisher.publish(rendered, idempotency_key="k")
    assert not isinstance(caught.value, TransientSurfaceError)


def test_retract_deletes_the_message(monkeypatch) -> None:
    seen: list[dict] = []
    monkeypatch.setattr(
        "app.surfaces.max.delete_json",
        lambda url, **kwargs: seen.append({"url": url, **kwargs}) or {"success": True},
    )
    _publisher().retract(
        PublicationReceipt(
            external_id="mid-42",
            published_at=utc_now_naive().isoformat(),
        )
    )

    assert len(seen) == 1
    assert "message_id=mid-42" in seen[0]["url"]
    assert TOKEN not in seen[0]["url"]
    assert seen[0]["headers"]["Authorization"] == TOKEN
    assert seen[0]["allow_insecure_retry"] is True


def test_retract_deletes_the_replies_before_the_post(monkeypatch) -> None:
    seen: list[str] = []
    monkeypatch.setattr(
        "app.surfaces.max.delete_json",
        lambda url, **kwargs: seen.append(url) or {"success": True},
    )
    _publisher().retract(
        PublicationReceipt(
            external_id="mid-42",
            followup_ids=("mid-43", "mid-44"),
            published_at=utc_now_naive().isoformat(),
        )
    )

    assert [url.rsplit("=", 1)[1] for url in seen] == ["mid-43", "mid-44", "mid-42"]


def test_retract_past_the_window_does_not_call_the_api(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.surfaces.max.delete_json",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not call MAX")),
    )
    old = (utc_now_naive() - timedelta(hours=25)).isoformat()
    with pytest.raises(SurfaceError, match="срок отзыва"):
        _publisher().retract(PublicationReceipt(external_id="mid-42", published_at=old))
