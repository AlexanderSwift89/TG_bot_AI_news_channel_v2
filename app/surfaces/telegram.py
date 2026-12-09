"""Publication to a Telegram channel through the Bot API.

The shape of a post is not decided here: `app.surfaces.messenger` composes the
same message for every messenger surface -- the post under its cover, with a
link to the site where the sources live. What this module decides is how
Telegram measures text and how it is delivered.

Two details about the limit are easy to get wrong and are handled explicitly
below. Bot API counts the text *after* entity parsing, so `<b>` and `<a href>`
cost nothing (`messenger.plain_text` strips them for both messengers); and it
counts UTF-16 code units, so an emoji outside the BMP costs two. Measuring
`len(html_string)` would be wrong twice over -- too strict on markup, too
lenient on emoji.

`post_json` and `get_json` are imported as module attributes on purpose: tests
replace `app.surfaces.telegram.post_json`, the same seam the content providers
already use.
"""

from __future__ import annotations

import html

from app.http_client import get_json, post_json, short_error
from app.surfaces.base import (
    TELEGRAM_SPEC,
    CredentialCheck,
    PublicationReceipt,
    RenderedPost,
    SurfaceError,
    SurfacePayload,
    ensure_retract_window,
)
from app.surfaces.messenger import (
    api_error,
    plain_text,
    render_messenger,
    request_timeout,
)

API_BASE_URL = "https://api.telegram.org"
# A text message (as opposed to a photo caption) may carry this many visible
# characters; a post without a cover goes out as one. With a cover the cap is
# the caption's, `TELEGRAM_SPEC.body_limit`.
MESSAGE_LIMIT = 4096


def visible_length(markup: str) -> int:
    """The length Telegram will measure, in the units Telegram measures it in.

    The count is taken in UTF-16 code units because that is what the Bot API
    limit is expressed in: an emoji outside the BMP costs two.
    """

    return len(plain_text(markup).encode("utf-16-le")) // 2


class TelegramPublisher:
    kind = "telegram"

    def __init__(self, *, secrets: dict[str, str], config: dict[str, str], timeout: int = 30) -> None:
        self._token = (secrets.get("bot_token") or "").strip()
        self._chat_id = (config.get("chat_id") or "").strip()
        self._timeout = request_timeout(config, timeout)
        # Both come from the service, not from the credential form: reaching
        # Telegram from a network that blocks it is an infrastructure decision
        # made once for the installation, not per channel -- and a proxy URL may
        # carry credentials of its own, which belong in `.env` beside the other
        # secrets rather than in the database.
        self._api_base_url = (config.get("api_base_url") or API_BASE_URL).rstrip("/")
        self._proxy = (config.get("proxy_url") or "").strip()
        if not self._token:
            raise SurfaceError("Telegram: не задан токен бота")
        if not self._chat_id:
            raise SurfaceError("Telegram: не задан канал")

    def _url(self, method: str) -> str:
        return f"{self._api_base_url}/bot{self._token}/{method}"

    def _call(self, method: str, payload: dict[str, object], *, phase: str = "query") -> dict[str, object]:
        try:
            answer = post_json(
                self._url(method), payload, timeout=self._timeout, proxy=self._proxy
            )
        except Exception as exc:  # noqa: BLE001 - reported as text, like every provider here
            raise api_error(exc, phase=phase) from exc
        if not answer.get("ok"):
            raise SurfaceError(f"Telegram: {answer.get('description') or 'запрос отклонён'}")
        result = answer.get("result")
        return result if isinstance(result, dict) else {}

    # -- credentials ---------------------------------------------------------

    def check(self) -> CredentialCheck:
        try:
            me = get_json(self._url("getMe"), timeout=self._timeout, proxy=self._proxy)
        except Exception as exc:  # noqa: BLE001
            return CredentialCheck(ok=False, detail=short_error(exc))
        if not me.get("ok"):
            return CredentialCheck(ok=False, detail=str(me.get("description") or "токен отклонён"))
        bot = me.get("result") if isinstance(me.get("result"), dict) else {}
        bot_name = str(bot.get("username") or bot.get("first_name") or "бот")

        try:
            chat = get_json(
                f"{self._url('getChat')}?chat_id={html.escape(self._chat_id)}",
                timeout=self._timeout,
                proxy=self._proxy,
            )
        except Exception as exc:  # noqa: BLE001
            return CredentialCheck(
                ok=False,
                detail=f"бот @{bot_name} отвечает, но канал недоступен: {short_error(exc)}",
                account_label=f"@{bot_name}",
            )
        if not chat.get("ok"):
            return CredentialCheck(
                ok=False,
                detail=f"бот @{bot_name} отвечает, но канал недоступен: "
                f"{chat.get('description') or 'нет доступа'}",
                account_label=f"@{bot_name}",
            )
        room = chat.get("result") if isinstance(chat.get("result"), dict) else {}
        room_title = str(room.get("title") or room.get("username") or self._chat_id)
        return CredentialCheck(
            ok=True,
            detail=f"бот @{bot_name}, канал «{room_title}»",
            account_label=f"@{bot_name} → {room_title}",
        )

    # -- rendering -----------------------------------------------------------

    def render(self, payload: SurfacePayload) -> RenderedPost:
        """The messenger shape, measured the way Telegram measures."""

        return render_messenger(
            payload,
            surface="Telegram",
            measure=visible_length,
            message_limit=MESSAGE_LIMIT,
            caption_limit=TELEGRAM_SPEC.body_limit,
        )

    # -- delivery ------------------------------------------------------------

    def publish(self, rendered: RenderedPost, *, idempotency_key: str) -> PublicationReceipt:
        if rendered.over_budget:
            # Refused rather than truncated: a post cut mid-sentence in a public
            # channel is worse than no post, and the moderator can shorten the
            # version in the console in a way this code cannot.
            raise SurfaceError(
                f"Telegram: текст длиннее лимита — {rendered.visible_length} из {rendered.limit} "
                "знаков. Сократите версию для мессенджеров."
            )

        if rendered.image_url:
            result = self._call(
                "sendPhoto",
                {
                    "chat_id": self._chat_id,
                    "photo": rendered.image_url,
                    "caption": rendered.text,
                    "parse_mode": "HTML",
                },
                phase="send",
            )
        else:
            result = self._call(
                "sendMessage",
                {
                    "chat_id": self._chat_id,
                    "text": rendered.text,
                    "parse_mode": "HTML",
                    "link_preview_options": {"is_disabled": True},
                },
                phase="send",
            )

        message_id = result.get("message_id")
        if message_id is None:
            raise SurfaceError("Telegram: ответ без message_id")
        chat = result.get("chat") if isinstance(result.get("chat"), dict) else {}
        username = str(chat.get("username") or "").lstrip("@")
        external_url = f"https://t.me/{username}/{message_id}" if username else None
        receipt = PublicationReceipt(
            external_id=str(message_id),
            external_url=external_url,
            detail="отправлено в канал",
        )

        # Legacy publications may still have follow-up ids (the old source
        # list). New posts send none. A failure here is reported on the
        # publication, not raised: the post is already in the channel.
        followup_ids: list[str] = []
        for index, text in enumerate(rendered.followups, start=1):
            try:
                reply = self._call(
                    "sendMessage",
                    {
                        "chat_id": self._chat_id,
                        "text": text,
                        "parse_mode": "HTML",
                        "link_preview_options": {"is_disabled": True},
                        "reply_parameters": {"message_id": int(message_id)},
                    },
                )
            except SurfaceError as exc:
                receipt.warning = (
                    f"пост отправлен, но ответ ({index} из "
                    f"{len(rendered.followups)}) не доставлен: {exc}"
                )
                break
            reply_id = reply.get("message_id")
            if reply_id is not None:
                followup_ids.append(str(reply_id))
        receipt.followup_ids = tuple(followup_ids)
        return receipt

    def retract(self, receipt: PublicationReceipt) -> None:
        if not receipt.external_id:
            raise SurfaceError("Telegram: нечего удалять — нет идентификатора сообщения")
        # Past 48 hours `deleteMessage` answers MESSAGE_DELETE_FORBIDDEN; the
        # console promises "срок отзыва истёк" instead, the same as MAX and
        # Dzen say, so the window is checked here before the call is made.
        ensure_retract_window(
            receipt.published_at,
            hours=TELEGRAM_SPEC.retract_window_hours,
            surface="Telegram",
        )
        # Replies first: a publication from before this change may still have
        # a source-list reply in the channel. A reply that is already gone
        # (deleted by hand) must not keep the post in the channel.
        for followup_id in receipt.followup_ids:
            try:
                self._call(
                    "deleteMessage",
                    {"chat_id": self._chat_id, "message_id": int(followup_id)},
                )
            except SurfaceError:
                continue
        self._call(
            "deleteMessage",
            {"chat_id": self._chat_id, "message_id": int(receipt.external_id)},
        )
