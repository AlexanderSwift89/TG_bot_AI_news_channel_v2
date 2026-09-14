"""The one post shape every messenger surface sends.

Telegram and MAX are read the same way -- on a phone, between other things --
and the editorial rule is that a post reads the same in both. So the shape is
decided once, here, and the two adapters differ only in how they measure a
character and how long one message may be.

The shape is one message: a bold headline, a handful of short theses (each
led by an emoji, each separated by a blank line), a link to the public
archive card (`/?week=` plus `#post-{id}` / `#digest`, never a Dzen
`/news/{date}-{id prefix}` slug), and the credit line. Its body -- headline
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


def api_error(exc: BaseException) -> SurfaceError:
    """Turn a transport failure into the right kind of surface error.

    The classification is shared with the image provider (`is_transient_error`),
    so a 429 from Telegram, from MAX and from the image API are retried on the
    same rule rather than on lists that drift apart.
    """

    message = short_error(exc)
    if is_transient_error(message):
        return TransientSurfaceError(message)
    return SurfaceError(message)


def render_messenger(
    payload: SurfacePayload,
    *,
    surface: str,
    measure: Callable[[str], int],
    message_limit: int,
) -> RenderedPost:
    """Compose the post. Sources stay on the site behind the reading link.

    `measure` is the surface's own notion of visible length (UTF-16 units for
    Telegram, characters for MAX). `message_limit` is unused: there is no
    follow-up to pack, but both adapters still pass it so their `render`
    signatures stay aligned.
    """

    del message_limit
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
    if payload.public_url:
        label = f"Читать на {payload.site_host}" if payload.site_host else "Читать на сайте"
        parts.append("")
        parts.append(f'<a href="{escape(payload.public_url)}">{escape(label)}</a>')
    if payload.credit:
        parts.append(f"<i>{escape(payload.credit)}</i>")

    return RenderedPost(
        text="\n".join(parts),
        # The budget is the body's: the site link and the credit are the
        # service's own lines, the same on every post, and a moderator cannot
        # shorten them by editing the version.
        visible_length=measure(body_markup),
        limit=MESSENGER_BODY_LIMIT,
        image_url=payload.image_absolute_url,
        followups=(),
    )
