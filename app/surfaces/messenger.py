"""The one post shape every messenger surface sends.

Telegram and MAX are read the same way -- on a phone, between other things --
and the editorial rule is that a post reads the same in both. So the shape is
decided once, here, and the two adapters differ only in how they measure a
character and how long one message may be.

The shape is one message: a bold headline, a handful of short theses (each
led by an emoji, each separated by a blank line), in italics the footnotes on
organisations from the registers the text names (`payload.policy_marks`,
worded by `app/policy_marks.py`; the law asks for them), a link to where the
reader can read it all, and, last and in italics, the line saying a model
prepared it (`payload.credit`, worded by `app/ai_disclosure.py`; the
providers' terms ask for it, and it names no model). The service chooses the link
(`SurfaceService.build_payload`): the public archive card (`/?week=` plus
`#post-{id}` / `#digest`) for the administrator's material; for anybody
else's, the showcase of the channel the message goes to, at this material, or
its `/news` / `/digest` page when that channel shows no showcase. This module
only prints it. Its body -- headline
and theses -- must fit `MESSENGER_BODY_LIMIT`, an editorial budget well under
either platform's cap.

The small things the two adapters would otherwise each keep a copy of --
stripping markup before measuring, reading the request timeout the service
hands over, turning a transport failure into the right kind of surface error
-- live here too, so a fix in one messenger cannot miss the other.
"""

from __future__ import annotations

import html
import re
from typing import Callable

from app.http_client import is_transient_error, short_error
from app.surfaces.base import (
    MESSENGER_BODY_LIMIT,
    RenderedPost,
    SurfaceError,
    SurfacePayload,
    TransientSurfaceError,
)

_TAG_RE = re.compile(r"<[^>]+>")


def escape(value: str) -> str:
    return html.escape(value or "", quote=True)


def plain_text(markup: str) -> str:
    """The text a reader sees: tags removed, entities unescaped.

    Both Bot APIs count the text *after* entity parsing, so `<b>` and `<a
    href>` cost nothing and `&amp;` reaches the reader as one character. What
    differs between them is the unit -- UTF-16 code units for Telegram,
    characters for MAX -- and that stays with each adapter's `visible_length`.
    """

    return html.unescape(_TAG_RE.sub("", markup))


def request_timeout(config: dict[str, str], default: int) -> int:
    """The per-call timeout the service passes in `config["request_timeout"]`.

    It arrives as a string because everything in `config` does; a value that
    is not a number falls back to the default rather than refusing the surface.
    """

    raw = (config.get("request_timeout") or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


# Failures that prove the request never reached the other side. Only these may
# be retried after a *send*: a timeout or a 5xx on `POST /messages` says nothing
# about whether the message was posted, and neither Telegram nor MAX offers an
# idempotency key to ask. Retrying those is how a channel gets two copies.
_NEVER_LEFT_MARKERS = (
    "Connection refused",
    "ECONNREFUSED",
    "Errno 111",
    "getaddrinfo",
    "Name or service not known",
    "nodename nor servname",
    "Temporary failure in name resolution",
    "No route to host",
    "Network is unreachable",
)
_SAFE_AFTER_SEND_STATUSES = ("HTTP 429", "HTTP 503")


def api_error(exc: BaseException, *, phase: str = "query") -> SurfaceError:
    """Turn a transport failure into the right kind of surface error.

    `phase="query"` (credentials check, message lookup, deletion) keeps the
    classification shared with the image provider (`is_transient_error`), so a
    429 from Telegram, from MAX and from the image API are retried on the same
    rule. `phase="send"` is stricter: transient only when the failure shows the
    request never left, or the server refused it before handling (429, 503).
    Everything else -- timeouts, 500/502/504 -- is final, with a note to look
    at the channel by hand.
    """

    message = short_error(exc)
    if phase == "send":
        never_left = message.startswith("URLError") and any(
            marker in message for marker in _NEVER_LEFT_MARKERS
        )
        if never_left or any(code in message for code in _SAFE_AFTER_SEND_STATUSES):
            return TransientSurfaceError(message)
        if is_transient_error(message):
            return SurfaceError(
                f"{message} — отправка прервана: неизвестно, дошла ли публикация; "
                "проверьте канал вручную"
            )
        return SurfaceError(message)
    if is_transient_error(message):
        return TransientSurfaceError(message)
    return SurfaceError(message)


def render_messenger(
    payload: SurfacePayload,
    *,
    surface: str,
    measure: Callable[[str], int],
    message_limit: int,
    caption_limit: int | None = None,
) -> RenderedPost:
    """Compose the post. Sources stay on the site behind the reading link.

    `measure` is the surface's own notion of visible length (UTF-16 units for
    Telegram, characters for MAX). `message_limit` is the platform's cap on the
    whole message and `caption_limit` its cap when the message carries a cover
    -- Telegram's 1024 for a photo caption; MAX has no separate one.
    """

    lines = [line.strip() for line in (payload.body or "").splitlines() if line.strip()]
    if not lines:
        raise SurfaceError(f"{surface}: пустой текст публикации")
    headline, theses = lines[0], lines[1:]

    body_parts: list[str] = [f"<b>{escape(headline)}</b>"]
    if theses:
        body_parts.append("")
        body_parts.append("\n\n".join(escape(line) for line in theses))
    body_markup = "\n".join(body_parts)

    parts = [body_markup]
    if payload.policy_marks:
        # A footnote right after the text (`app/policy_marks.py`).
        parts.append("")
        parts.extend(f"<i>{escape(mark)}</i>" for mark in payload.policy_marks)
    if payload.public_url:
        label = payload.link_label or (
            f"Читать на {payload.site_host}" if payload.site_host else "Читать на сайте"
        )
        parts.append("")
        parts.append(f'<a href="{escape(payload.public_url)}">{escape(label)}</a>')
    if payload.credit:
        parts.append(f"<i>{escape(payload.credit)}</i>")
    text = "\n".join(parts)

    # The budget is the body's: the footnotes, the site link and the AI
    # disclosure are the service's own lines, and a moderator can neither
    # shorten nor remove them by editing the version. With the body at 700,
    # the link and the AI line keep a Telegram caption under its 1024
    # (`tests/test_messenger_render.py`) and one footnote does too; two
    # footnotes and a long site host can overflow it. Such a message is
    # reported over the platform's cap, which `publish` refuses before the
    # network -- never cut, never bounced by the API
    # (`tests/test_policy_marks.py`).
    visible_length = measure(body_markup)
    limit = MESSENGER_BODY_LIMIT
    cap = caption_limit if caption_limit and payload.image_absolute_url else message_limit
    whole = measure(text)
    if visible_length <= limit and whole > cap:
        visible_length, limit = whole, cap

    return RenderedPost(
        text=text,
        visible_length=visible_length,
        limit=limit,
        image_url=payload.image_absolute_url,
        followups=(),
    )
