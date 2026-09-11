"""Publication to a Telegram channel through the Bot API.

The shape of a post here is decided by one number: Bot API allows 1024
characters of caption on a photo, and a post in this service is 900-1400
characters of body. A full post therefore never fits under its own cover, which
is why a Telegram publication always carries an adapted, shorter version rather
than the canonical text.

Two details about that limit are easy to get wrong and are handled explicitly
below. It counts the text *after* entity parsing, so `<b>` and `<a href>` cost
nothing; and it counts UTF-16 code units, so an emoji outside the BMP costs two.
Measuring `len(html_string)` would be wrong twice over -- too strict on markup,
too lenient on emoji.

`post_json` and `get_json` are imported as module attributes on purpose: tests
replace `app.surfaces.telegram.post_json`, the same seam the content providers
already use.
"""

from __future__ import annotations

import html
import re

from app.http_client import get_json, is_transient_error, post_json, short_error
from app.surfaces.base import (
    TELEGRAM_SPEC,
    CredentialCheck,
    PublicationReceipt,
    RenderedPost,
    SurfaceError,
    SurfacePayload,
    TransientSurfaceError,
)

API_BASE_URL = "https://api.telegram.org"

_TAG_RE = re.compile(r"<[^>]+>")


def visible_length(markup: str) -> int:
    """The length Telegram will measure, in the units Telegram measures it in.

    Tags are removed because the API counts parsed text; entities are unescaped
    because `&amp;` reaches the reader as one character; and the count is taken
    in UTF-16 code units because that is what the Bot API limit is expressed in.
    """

    text = html.unescape(_TAG_RE.sub("", markup))
    return len(text.encode("utf-16-le")) // 2


def _escape(value: str) -> str:
    return html.escape(value or "", quote=True)


def _api_error(exc: BaseException) -> SurfaceError:
    """Turn a transport failure into the right kind of surface error.

    The classification is shared with the image provider (`is_transient_error`),
    so a 429 from Telegram and a 429 from the image API are retried on the same
    rule rather than on two lists that drift apart.
    """

    message = short_error(exc)
    if is_transient_error(message):
        return TransientSurfaceError(message)
    return SurfaceError(message)


class TelegramPublisher:
    kind = "telegram"

    def __init__(self, *, secrets: dict[str, str], config: dict[str, str], timeout: int = 30) -> None:
        self._token = (secrets.get("bot_token") or "").strip()
        self._chat_id = (config.get("chat_id") or "").strip()
        self._timeout = timeout
        raw_timeout = (config.get("request_timeout") or "").strip()
        if raw_timeout:
            try:
                self._timeout = int(raw_timeout)
            except ValueError:
                self._timeout = timeout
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

    def _call(self, method: str, payload: dict[str, object]) -> dict[str, object]:
        try:
            answer = post_json(
                self._url(method), payload, timeout=self._timeout, proxy=self._proxy
            )
        except Exception as exc:  # noqa: BLE001 - reported as text, like every provider here
            raise _api_error(exc) from exc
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
        """Compose the caption: bold headline, body, sources, credit.

        The body's first line is the headline the editorial pipeline already
        put there (`ensure_prefixed_headline`), so it is promoted to bold rather
        than repeated from `payload.title`.
        """

        lines = [line.strip() for line in (payload.body or "").splitlines() if line.strip()]
        if not lines:
            raise SurfaceError("Telegram: пустой текст публикации")
        headline, rest = lines[0], lines[1:]

        parts: list[str] = [f"<b>{_escape(headline)}</b>"]
        if rest:
            parts.append("")
            parts.append("\n\n".join(_escape(line) for line in rest))

        links = [
            f'<a href="{_escape(link["url"])}">{index}</a>'
            for index, link in enumerate(payload.source_links or [], start=1)
            if link.get("url")
        ]
        if links:
            parts.append("")
            # Numbered rather than titled: a title costs its full length against
            # the caption budget, a digit costs one character.
            parts.append("Источники: " + " · ".join(links))
        if payload.public_url:
            parts.append(f'<a href="{_escape(payload.public_url)}">Читать на сайте</a>')
        if payload.credit:
            parts.append(f"<i>{_escape(payload.credit)}</i>")

        text = "\n".join(parts)
        return RenderedPost(
            text=text,
            visible_length=visible_length(text),
            limit=TELEGRAM_SPEC.body_limit,
            image_url=payload.image_absolute_url,
        )

    # -- delivery ------------------------------------------------------------

    def publish(self, rendered: RenderedPost, *, idempotency_key: str) -> PublicationReceipt:
        if rendered.over_budget:
            # Refused rather than truncated: a caption cut at 1024 characters
            # ends mid-sentence in a public channel, and the moderator can fix
            # the text in the console in a way this code cannot.
            raise SurfaceError(
                f"Telegram: подпись длиннее лимита — {rendered.visible_length} из {rendered.limit} "
                "знаков. Сократите версию для Telegram."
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
            )

        message_id = result.get("message_id")
        if message_id is None:
            raise SurfaceError("Telegram: ответ без message_id")
        chat = result.get("chat") if isinstance(result.get("chat"), dict) else {}
        username = str(chat.get("username") or "").lstrip("@")
        external_url = f"https://t.me/{username}/{message_id}" if username else None
        return PublicationReceipt(
            external_id=str(message_id),
            external_url=external_url,
            detail="отправлено в канал",
        )

    def retract(self, receipt: PublicationReceipt) -> None:
        if not receipt.external_id:
            raise SurfaceError("Telegram: нечего удалять — нет идентификатора сообщения")
        self._call(
            "deleteMessage",
            {"chat_id": self._chat_id, "message_id": int(receipt.external_id)},
        )
