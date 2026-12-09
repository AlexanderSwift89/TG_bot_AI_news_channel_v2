"""Publication to a Dzen channel through the RSS import Dzen documents.

Dzen has no public publishing API for ordinary authors. The one documented and
permitted way to automate it is the RSS feed a channel may import from a
verified site: Dzen polls the feed every few minutes and takes what is new.

That makes this the only *pull* surface in the service, and the consequences run
through the whole design rather than staying inside this file:

- "Publish at 09:00" means the item becomes eligible at 09:00. Dzen collects it
  within its own polling interval, and the console has to say so.
- There is no receipt. Dzen assigns the publication its address when it takes
  it, and never tells us. `external_url` stays empty rather than invented.
- Publishing does no network work at all. `publish()` is what makes the row
  eligible; `app/api/feeds.py` is what Dzen actually reads.
- `link` and `guid` must be a real, resolvable, per-article URL on the verified
  domain -- one article per URL. That is why this surface depends on the
  publication pages served by `GET /news/{slug}`.

Dzen's technical requirements that this module encodes: RSS 2.0 with the
`content` and `media` namespaces; `title` <= 200 characters; `link` <= 243 ASCII
characters; RFC-822 `pubDate`; a fixed whitelist of HTML tags inside
`content:encoded`; a cover of at least 480x320 in JPEG, GIF or PNG.
"""

from __future__ import annotations

import html
import re
from datetime import UTC, datetime
from email.utils import format_datetime
from xml.sax.saxutils import escape as xml_escape

from app.editorial_review import is_subheading, split_blocks
from app.surfaces.base import (
    DZEN_SPEC,
    CredentialCheck,
    PublicationReceipt,
    RenderedPost,
    SurfaceError,
    SurfacePayload,
    ensure_retract_window,
)

# Dzen accepts only these tags inside `content:encoded` and drops the rest. The
# renderer emits a strict subset of them, so the list is here to be asserted
# against in tests rather than consulted at runtime.
ALLOWED_HTML_TAGS = frozenset(
    {
        "p", "a", "b", "i", "u", "s",
        "h1", "h2", "h3", "h4",
        "blockquote", "ul", "ol", "li",
        "figure", "img", "figcaption", "video",
    }
)

# Dzen's documented ceilings.
MAX_TITLE_CHARS = 200
MAX_LINK_CHARS = 243
MAX_FEED_BYTES = 10 * 1024 * 1024

_CDATA_END = "]]>"


def _cdata(payload: str) -> str:
    """Wrap article HTML so Dzen's parser takes it as markup, not as text.

    A literal `]]>` inside the body would close the section early and corrupt
    everything after it, so it is split across two sections -- the standard
    escape, and the only one CDATA has.
    """

    return "<![CDATA[" + payload.replace(_CDATA_END, "]]]]><![CDATA[>") + "]]>"


def _paragraph(text: str) -> str:
    return f"<p>{xml_escape(text)}</p>"


def body_to_html(body: str) -> str:
    """Map the editorial block structure onto Dzen's allowed tags.

    The structure is not guessed here: `split_blocks` and `is_subheading` are the
    same functions the editorial review uses to check that a post has a headline,
    a lead, two to four subheaded blocks and a closing block. Reusing them means
    a change to what counts as a subheading changes both at once.

    The first block is dropped: it is the headline, and it travels in `<title>`.
    """

    blocks = split_blocks(body or "")
    if not blocks:
        return ""
    rendered: list[str] = []
    for block in blocks[1:]:
        if is_subheading(block):
            rendered.append(f"<h2>{xml_escape(block.rstrip(':').strip())}</h2>")
            continue
        for line in block.splitlines():
            line = line.strip()
            if line:
                rendered.append(_paragraph(line))
    return "".join(rendered)


def sources_to_html(source_links: list[dict[str, str]]) -> str:
    items = [
        f'<li><a href="{html.escape(link["url"], quote=True)}">'
        f"{xml_escape(link.get('title') or link['url'])}</a></li>"
        for link in source_links or []
        # Last line of defence: stored links predate the scheme check at ingestion.
        if str(link.get("url") or "").lower().startswith(("http://", "https://"))
    ]
    if not items:
        return ""
    return "<h2>Источники</h2><ul>" + "".join(items) + "</ul>"


def build_item(payload: SurfacePayload, *, author: str = "") -> str:
    """One `<item>` of the feed."""

    title = (payload.title or "").strip()[:MAX_TITLE_CHARS]
    link = (payload.public_url or "").strip()
    if not link:
        raise SurfaceError("Дзен: у публикации нет постоянного адреса на сайте")
    if len(link) > MAX_LINK_CHARS:
        raise SurfaceError(
            f"Дзен: адрес публикации длиннее {MAX_LINK_CHARS} символов"
        )

    content = body_to_html(payload.body)
    # The footnotes on organisations from the registers follow the text, as
    # they do in the messengers (`app/policy_marks.py`).
    marks = "".join(f"<p><i>{xml_escape(mark)}</i></p>" for mark in payload.policy_marks)
    sources = sources_to_html(payload.source_links)
    # The AI disclosure is the article's last paragraph, as it is the
    # messengers' last line (`app/ai_disclosure.py`).
    credit = f"<p><i>{xml_escape(payload.credit)}</i></p>" if payload.credit else ""

    parts = [
        "<item>",
        f"<title>{xml_escape(title)}</title>",
        f"<link>{xml_escape(link)}</link>",
        f'<guid isPermaLink="true">{xml_escape(link)}</guid>',
        f"<pubDate>{_rfc822(payload.published_at)}</pubDate>",
    ]
    if author:
        parts.append(f"<author>{xml_escape(author)}</author>")
    if payload.topic_label:
        # Dzen accepts exactly one category per item.
        parts.append(f"<category>{xml_escape(payload.topic_label)}</category>")
    if payload.image_absolute_url:
        parts.append(
            f'<enclosure url="{html.escape(payload.image_absolute_url, quote=True)}" '
            f'type="image/jpeg" />'
        )
    parts.append(f"<content:encoded>{_cdata(content + marks + sources + credit)}</content:encoded>")
    parts.append("</item>")
    return "".join(parts)


def _rfc822(value: str) -> str:
    """Dzen requires RFC-822; stored moments are naive UTC ISO strings."""

    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise SurfaceError("Дзен: некорректная дата публикации") from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return format_datetime(moment)


def build_feed(
    items: list[str],
    *,
    channel_title: str,
    channel_link: str,
    channel_description: str,
) -> str:
    """Assemble the document Dzen fetches."""

    head = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0" '
        'xmlns:content="https://purl.org/rss/1.0/modules/content/" '
        'xmlns:media="https://search.yahoo.com/mrss/">'
        "<channel>"
        f"<title>{xml_escape(channel_title)}</title>"
        f"<link>{xml_escape(channel_link)}</link>"
        f"<description>{xml_escape(channel_description)}</description>"
        "<language>ru</language>"
    )
    return head + "".join(items) + "</channel></rss>"


class DzenPublisher:
    kind = "dzen"

    def __init__(self, *, secrets: dict[str, str], config: dict[str, str]) -> None:
        self._author = (config.get("author_name") or "").strip()
        self._channel_url = (config.get("channel_url") or "").strip()
        # Computed by the service, not typed by the operator: it is the address
        # the operator must paste into Dzen, and it depends on the feed token.
        self._feed_url = (config.get("feed_url") or "").strip()

    def check(self) -> CredentialCheck:
        """Report the feed address rather than call an API there is none of.

        The useful question for a Dzen surface is not "do the credentials work"
        -- there are no credentials to a pull feed -- but "what do I paste into
        Dzen Studio, and is my side of it configured". That is what this answers.
        """

        if not self._feed_url:
            return CredentialCheck(
                ok=False,
                detail="не задан публичный адрес сайта: лента не может быть построена",
            )
        return CredentialCheck(
            ok=True,
            detail=(
                f"лента готова: {self._feed_url}. Укажите этот адрес в Дзен Студии "
                "(Настройки → Свой сайт). Дзен опрашивает ленту каждые 2-5 минут."
            ),
            account_label=self._channel_url or "канал Дзена",
        )

    def render(self, payload: SurfacePayload) -> RenderedPost:
        item = build_item(payload, author=self._author)
        return RenderedPost(
            text=item,
            # Measured on the article text, not on the XML: the number the
            # console shows a moderator has to be the length of what a reader
            # will read.
            visible_length=len(re.sub(r"<[^>]+>", "", payload.body or "")),
            limit=DZEN_SPEC.body_limit,
            image_url=payload.image_absolute_url,
            extra={"guid": payload.public_url},
        )

    def publish(self, rendered: RenderedPost, *, idempotency_key: str) -> PublicationReceipt:
        """No network call: eligibility *is* the publication for a pull surface.

        The caller records the row as published, and the next feed request built
        by `app/api/feeds.py` contains this item. Dzen takes it from there.
        """

        guid = rendered.extra.get("guid") or ""
        if not guid:
            raise SurfaceError("Дзен: не удалось определить адрес публикации")
        return PublicationReceipt(
            external_id=guid,
            external_url=None,
            detail="передано в ленту; Дзен заберёт материал в течение 2-5 минут",
        )

    def retract(self, receipt: PublicationReceipt) -> None:
        """Drop the item from the feed, if Dzen will still notice.

        Dzen stops applying source changes seven days after it first took a
        material. Past that the publication on Dzen is final and removing it
        from the feed changes nothing, so the moderator is told that instead of
        being shown a success that does not happen.
        """

        ensure_retract_window(
            receipt.published_at,
            hours=DZEN_SPEC.retract_window_hours,
            surface="Дзен",
        )
