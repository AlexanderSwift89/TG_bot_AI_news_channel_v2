"""Publication to a MAX channel through the Bot API.

MAX is the Telegram-shaped destination: a bot token, a channel, an outbound
post that may carry a cover, and -- by editorial rule -- the very same post
Telegram gets, composed once in `app.surfaces.messenger`. The differences that
matter here are three. The text limit is 4000 characters of the whole message
rather than 1024 of a photo caption, and it is counted in characters rather
than UTF-16 units. The channel is identified by an integer `chat_id` only --
there is no `@name`. And the token travels in the `Authorization` header;
putting it in the URL is no longer accepted.

The cover is attached as `payload.url`, the documented alternative to the
two-step `/uploads` flow. That keeps the same public-HTTPS constraint Telegram
already has, without the `attachment.not.ready` race.

`get_json`, `post_json` and `delete_json` are imported as module attributes on
purpose: tests replace `app.surfaces.max.post_json`, the same seam Telegram
and the content providers already use.

Calls set `allow_insecure_retry=True`. `platform-api2.max.ru` presents a
Минцифры chain that CPython's default CA store usually lacks -- the same
reason GigaChat already opts in. The retry stays on this adapter; the shared
client still fails closed.
"""

from __future__ import annotations

import html
import re
from urllib.parse import quote

from app.http_client import (
    delete_json,
    get_json,
    is_transient_error,
    post_json,
    short_error,
)
from app.surfaces.base import (
    MAX_SPEC,
    CredentialCheck,
    PublicationReceipt,
    RenderedPost,
    SurfaceError,
    SurfacePayload,
    TransientSurfaceError,
    ensure_retract_window,
)
from app.surfaces.messenger import render_messenger

API_BASE_URL = "https://platform-api2.max.ru"
# One message, cover or not, may carry this many visible characters. The
# source-list replies are cut to it.
MESSAGE_LIMIT = MAX_SPEC.body_limit

_TAG_RE = re.compile(r"<[^>]+>")
_CHAT_ID_RE = re.compile(r"-?\d+")


def visible_length(markup: str) -> int:
    """The length MAX will measure: visible characters, not UTF-16 code units.

    Tags are removed because the API counts parsed text; entities are unescaped
    because `&amp;` reaches the reader as one character. Unlike Telegram, the
    4000-character cap is expressed in characters, so an astral emoji costs one.
    """

    text = html.unescape(_TAG_RE.sub("", markup))
    return len(text)


def parse_chat_id(raw: str) -> int:
    """MAX identifies a channel by integer id only; `@name` is not accepted."""

    value = (raw or "").strip()
    if not value:
        raise SurfaceError("MAX: не задан канал")
    if not _CHAT_ID_RE.fullmatch(value):
        raise SurfaceError(
            "MAX: ID канала должен быть целым числом, не @именем. "
            "Как узнать идентификатор — в руководстве настройки поверхностей."
        )
    return int(value)


def _api_error(exc: BaseException) -> SurfaceError:
    """Turn a transport failure into the right kind of surface error.

    The classification is shared with Telegram and the image provider
    (`is_transient_error`), so a 429 from MAX and a 429 from Telegram are
    retried on the same rule rather than on two lists that drift apart.
    """

    message = short_error(exc)
    if is_transient_error(message):
        return TransientSurfaceError(message)
    return SurfaceError(message)


def _error_from_body(answer: dict[str, object]) -> str | None:
    """MAX returns errors as `{code, message}` rather than Telegram's `{ok: false}`."""

    if answer.get("success") is False:
        message = answer.get("message")
        return str(message) if isinstance(message, str) and message else "запрос отклонён"
    code = answer.get("code")
    if isinstance(code, str) and code and code not in {"ok", "success"}:
        message = answer.get("message")
        detail = message if isinstance(message, str) and message else code
        return str(detail)
    return None


def _message_object(answer: dict[str, object]) -> dict[str, object]:
    message = answer.get("message")
    if isinstance(message, dict):
        return message
    return answer


def _message_id(message: dict[str, object]) -> str:
    body = message.get("body") if isinstance(message.get("body"), dict) else {}
    mid = body.get("mid") or message.get("mid") or message.get("message_id")
    if mid is None or str(mid).strip() == "":
        raise SurfaceError("MAX: ответ без идентификатора сообщения")
    return str(mid)


class MaxPublisher:
    kind = "max"

    def __init__(self, *, secrets: dict[str, str], config: dict[str, str], timeout: int = 30) -> None:
        self._token = (secrets.get("bot_token") or "").strip()
        self._timeout = timeout
        raw_timeout = (config.get("request_timeout") or "").strip()
        if raw_timeout:
            try:
                self._timeout = int(raw_timeout)
            except ValueError:
                self._timeout = timeout
        self._api_base_url = (config.get("api_base_url") or API_BASE_URL).rstrip("/")
        # Минцифры chain; see module docstring. Exposed so egress tests can pin
        # that the retry is on this adapter and nowhere else.
        self._allow_insecure_retry = True
        if not self._token:
            raise SurfaceError("MAX: не задан токен бота")
        self._chat_id = parse_chat_id(config.get("chat_id") or "")

    def _headers(self) -> dict[str, str]:
        return {"Authorization": self._token, "Accept": "application/json"}

    def _url(self, path: str) -> str:
        return f"{self._api_base_url}{path}"

    def _get(self, path: str) -> dict[str, object]:
        try:
            return get_json(
                self._url(path),
                headers=self._headers(),
                timeout=self._timeout,
                allow_insecure_retry=self._allow_insecure_retry,
            )
        except Exception as exc:  # noqa: BLE001 - reported as text, like every provider here
            raise _api_error(exc) from exc

    def _post(self, path: str, payload: dict[str, object]) -> dict[str, object]:
        try:
            answer = post_json(
                self._url(path),
                payload,
                headers=self._headers(),
                timeout=self._timeout,
                allow_insecure_retry=self._allow_insecure_retry,
            )
        except Exception as exc:  # noqa: BLE001
            raise _api_error(exc) from exc
        error = _error_from_body(answer)
        if error:
            raise SurfaceError(f"MAX: {error}")
        return answer

    def _delete(self, path: str) -> dict[str, object]:
        try:
            answer = delete_json(
                self._url(path),
                headers=self._headers(),
                timeout=self._timeout,
                allow_insecure_retry=self._allow_insecure_retry,
            )
        except Exception as exc:  # noqa: BLE001
            raise _api_error(exc) from exc
        error = _error_from_body(answer)
        if error:
            raise SurfaceError(f"MAX: {error}")
        return answer

    # -- credentials ---------------------------------------------------------

    def check(self) -> CredentialCheck:
        try:
            me = self._get("/me")
        except SurfaceError as exc:
            return CredentialCheck(ok=False, detail=str(exc))
        bot_name = str(me.get("username") or me.get("first_name") or me.get("name") or "бот")
        bot_label = f"@{bot_name}" if not bot_name.startswith("@") else bot_name

        try:
            chat = self._get(f"/chats/{self._chat_id}")
        except SurfaceError as exc:
            return CredentialCheck(
                ok=False,
                detail=f"бот {bot_label} отвечает, но канал недоступен: {exc}",
                account_label=bot_label,
            )

        chat_type = str(chat.get("type") or "")
        if chat_type != "channel":
            return CredentialCheck(
                ok=False,
                detail=(
                    f"бот {bot_label} отвечает, но это не канал "
                    f"(type={chat_type or 'неизвестно'}). Публикация идёт только в канал."
                ),
                account_label=bot_label,
            )
        status = str(chat.get("status") or "")
        if status and status != "active":
            return CredentialCheck(
                ok=False,
                detail=(
                    f"бот {bot_label} отвечает, но канал недоступен: status={status}. "
                    "Добавьте бота администратором канала."
                ),
                account_label=bot_label,
            )
        room_title = str(chat.get("title") or chat.get("link") or self._chat_id)
        return CredentialCheck(
            ok=True,
            detail=f"бот {bot_label}, канал «{room_title}»",
            account_label=f"{bot_label} → {room_title}",
        )

    # -- rendering -----------------------------------------------------------

    def render(self, payload: SurfacePayload) -> RenderedPost:
        """The messenger shape, measured the way MAX measures."""

        return render_messenger(
            payload, surface="MAX", measure=visible_length, message_limit=MESSAGE_LIMIT
        )

    # -- delivery ------------------------------------------------------------

    def publish(self, rendered: RenderedPost, *, idempotency_key: str) -> PublicationReceipt:
        if rendered.over_budget:
            raise SurfaceError(
                f"MAX: текст длиннее лимита — {rendered.visible_length} из {rendered.limit} "
                "знаков. Сократите версию для мессенджеров."
            )

        body: dict[str, object] = {
            "text": rendered.text,
            "format": "html",
            "notify": True,
        }
        if rendered.image_url:
            body["attachments"] = [
                {"type": "image", "payload": {"url": rendered.image_url}},
            ]

        answer = self._post(
            f"/messages?chat_id={self._chat_id}&disable_link_preview=true",
            body,
        )
        message = _message_object(answer)
        external_id = _message_id(message)
        url = message.get("url")
        external_url = str(url) if isinstance(url, str) and url.strip() else None
        receipt = PublicationReceipt(
            external_id=external_id,
            external_url=external_url,
            detail="отправлено в канал",
        )

        # The source list follows as replies (`link.type = reply`). A failure
        # here is reported on the publication, not raised: the post is already
        # in the channel, and a retry would post it a second time.
        followup_ids: list[str] = []
        for index, text in enumerate(rendered.followups, start=1):
            try:
                reply = self._post(
                    f"/messages?chat_id={self._chat_id}&disable_link_preview=true",
                    {
                        "text": text,
                        "format": "html",
                        "notify": False,
                        "link": {"type": "reply", "mid": external_id},
                    },
                )
                followup_ids.append(_message_id(_message_object(reply)))
            except SurfaceError as exc:
                receipt.warning = (
                    f"пост отправлен, но список источников ({index} из "
                    f"{len(rendered.followups)}) не доставлен: {exc}"
                )
                break
        receipt.followup_ids = tuple(followup_ids)
        return receipt

    def retract(self, receipt: PublicationReceipt) -> None:
        if not receipt.external_id:
            raise SurfaceError("MAX: нечего удалять — нет идентификатора сообщения")
        ensure_retract_window(
            receipt.published_at,
            hours=MAX_SPEC.retract_window_hours,
            surface="MAX",
        )
        # Replies first: if the post itself refuses to go, the channel is not
        # left with a dangling "Источники" under nothing. A reply that is
        # already gone (deleted by hand) must not keep the post in the channel.
        for followup_id in receipt.followup_ids:
            try:
                self._delete(f"/messages?message_id={quote(str(followup_id), safe='')}")
            except SurfaceError:
                continue
        self._delete(f"/messages?message_id={quote(str(receipt.external_id), safe='')}")
