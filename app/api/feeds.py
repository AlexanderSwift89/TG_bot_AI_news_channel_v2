"""The Dzen feed, and the publication pages its items point at.

Everything here is unauthenticated by necessity: Dzen fetches the feed as an
anonymous crawler, and the pages have to resolve for a reader who arrives from
Dzen. That is also why it follows `app/api/web.py` into its own module instead
of joining the ninety routes inside `build_app()` -- like that one, it depends on
nothing but `deps`.

`GET /news/{slug}` exists because of a Dzen requirement rather than a product
one: the feed's `link` and `guid` must be a real, resolvable address, one
article per URL. The console's SPA routes on a hash and cannot provide that, so
these pages are rendered server-side. They are deliberately plain -- a headline,
the body, the cover, the sources, and the metadata a crawler reads.
"""

from __future__ import annotations

import hashlib
import html
import json
from dataclasses import replace

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.api.deps import get_service, get_settings
from app.config import Settings
from app.discovery.policy import mention_check
from app.edition import NEWS_EDITION
from app.material import ENTITY_DIGEST, ENTITY_POST
from app.policy_marks import material_marks, material_texts
from app.service import AINewsService
from app.surfaces.base import SurfaceError
from app.surfaces.dzen import MAX_FEED_BYTES, build_feed, build_item

router = APIRouter()


def _marks_html(service: AINewsService, body: str, links: list, material: tuple[str, str]) -> str:
    """The footnotes on organisations from the registers, right after the text.

    The same paragraphs the Dzen item carries (`app/policy_marks.py`), by the
    registers in force and the administrator's decisions on the material's
    doubtful matches (level P, step DS-4.4b): the page is the reader's copy of
    a channel's message. Empty -- and the page byte for byte what it was --
    when the material names nobody.
    """

    level = service.post_level.current()
    texts, _urls = material_texts(body, links)
    register = mention_check.copy_marking(service.db, level, material[0], material[1], texts)
    marks = material_marks(body, links, language="ru", register=register)
    return "".join(f"<p><i>{html.escape(mark)}</i></p>" for mark in marks)


def _etag(payload: str) -> str:
    return '"' + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32] + '"'


def _conditional(request: Request, payload: str, media_type: str) -> Response:
    """Serve `payload`, or a 304 when the caller already has this version.

    Dzen polls every two to five minutes and reads the whole document each time.
    A feed that changes a few times a day should not be transferred a few
    hundred times a day, and `If-None-Match` is what stops that.
    """

    tag = _etag(payload)
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers={"ETag": tag, "Cache-Control": "public, max-age=60"})
    return Response(
        content=payload,
        media_type=media_type,
        headers={
            "ETag": tag,
            "Cache-Control": "public, max-age=60",
            # The API origin is `noindex` wholesale in Caddy. These two routes
            # are the exception: a Dzen item that a crawler may not read is an
            # item Dzen will not take.
            "X-Robots-Tag": "all",
        },
    )


def _feed_document(service: AINewsService, settings: Settings, token: str) -> str:
    account = service.surfaces.dzen_account(token)
    if account is None:
        raise HTTPException(status_code=404, detail="feed is not available")

    config = service.surfaces._config(account)
    author = str(config.get("author_name") or "")
    items: list[str] = []
    size = 0
    for row, entity_kind, entity_key in service.surfaces.dzen_feed_rows(str(account["surface_id"])):
        try:
            payload = service.surfaces.build_payload(account, entity_kind, entity_key)
            # The moment this surface recorded, not the payload's fallback. A post
            # that is on Dzen but not on the site has no site publication to read,
            # and "now" would move the date on every poll: the document would
            # change on each fetch, the ETag would never match, and Dzen would
            # read an unchanged item as freshly republished.
            published_at = str(row["published_at"] or "")
            if published_at:
                payload = replace(payload, published_at=published_at)
            item = build_item(payload, author=author)
        except (SurfaceError, ValueError):
            # One unrenderable material must not empty the feed: Dzen would read
            # the shorter document as a set of deletions.
            continue
        size += len(item.encode("utf-8"))
        if size > MAX_FEED_BYTES:
            # Dzen gives up on a document over 10 MB, so the oldest items are
            # dropped rather than the whole feed being lost.
            break
        items.append(item)

    base = settings.public_base_url
    # Whose channel it is says what it is about: the administrator's
    # edition is the AI one, and their feed reads as it always has. A
    # moderator has no edition until a brief brings one, and a feed of
    # every rubric of theirs is material without a rubric -- the news
    # publication's, as their digest is (step DS-0.7b, clarification У-10).
    edition = service.editorial_for(service.surfaces.owner_of_surface(account)).edition
    return build_feed(
        items,
        channel_title=str(account["title"] or "AI News Desk"),
        channel_link=base or "https://ainewsdesk.ru",
        channel_description=(edition or NEWS_EDITION).feed_description_ru,
    )


@router.get("/feeds/dzen.xml", include_in_schema=False)
def dzen_feed(
    request: Request,
    service: AINewsService = Depends(get_service),
    settings: Settings = Depends(get_settings),
) -> Response:
    return _conditional(
        request, _feed_document(service, settings, ""), "application/rss+xml; charset=utf-8"
    )


@router.get("/feeds/dzen/{token}.xml", include_in_schema=False)
def dzen_feed_with_token(
    token: str,
    request: Request,
    service: AINewsService = Depends(get_service),
    settings: Settings = Depends(get_settings),
) -> Response:
    """The same feed at an unguessable address.

    Not authentication -- Dzen fetches anonymously, so anyone holding the URL can
    read it. It only keeps the feed from being found by walking the site, which
    is worth one configuration field and nothing more.
    """

    return _conditional(
        request, _feed_document(service, settings, token), "application/rss+xml; charset=utf-8"
    )


_PAGE = """<!doctype html>
<html lang="ru"><head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{title}</title>
<link rel="canonical" href="{url}" />
<meta property="og:type" content="article" />
<meta property="og:title" content="{title}" />
<meta property="og:url" content="{url}" />
{og_image}
<style>
body{{margin:0 auto;padding:24px 16px;max-width:44rem;font:16px/1.6 system-ui,sans-serif;color:#16181d}}
img{{max-width:100%;height:auto;border-radius:8px}}
h1{{font-size:1.6rem;line-height:1.25}}
h2{{font-size:1.15rem;margin-top:1.8em}}
footer{{margin-top:2.5em;padding-top:1em;border-top:1px solid #dcdfe5;color:#5b6472;font-size:.9rem}}
</style>
</head><body>
<article>
<h1>{title}</h1>
{cover}
{body}
{sources}
</article>
<footer>{credit}</footer>
</body></html>
"""


@router.get("/news/{slug}", include_in_schema=False)
def publication_page(
    slug: str,
    service: AINewsService = Depends(get_service),
    settings: Settings = Depends(get_settings),
) -> Response:
    row = service.surfaces.publication_by_slug(slug)
    if row is None:
        raise HTTPException(status_code=404, detail="publication is not available")

    body = str(row["body_ru"] or "")
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    title = lines[0] if lines else "Публикация"
    url = service.surfaces.public_post_url(str(row["post_date"] or ""), str(row["draft_id"]))

    from app.surfaces.dzen import body_to_html, sources_to_html

    try:
        links = json.loads(row["source_links_json"] or "[]")
    except json.JSONDecodeError:
        links = []
    try:
        metadata = json.loads(row["metadata_json"] or "{}")
    except (json.JSONDecodeError, TypeError):
        metadata = {}

    cover = service.surfaces.absolute_image_url(row["image_url"])
    from app.ai_disclosure import ai_disclosure_ru

    # The page is the reader's copy of a channel's message, and ends the way
    # the message does: with the AI disclosure, never the model names.
    credit = ai_disclosure_ru(
        str(metadata.get("content_provider") or ""),
        str(metadata.get("image_provider") or ""),
        has_cover=bool(cover),
    )
    page = _PAGE.format(
        title=html.escape(title),
        url=html.escape(url, quote=True),
        og_image=(
            f'<meta property="og:image" content="{html.escape(cover, quote=True)}" />'
            if cover
            else ""
        ),
        cover=f'<img src="{html.escape(cover, quote=True)}" alt="" />' if cover else "",
        body=body_to_html(body)
        + _marks_html(service, body, links if isinstance(links, list) else [], (ENTITY_POST, str(row["draft_id"]))),
        sources=sources_to_html(links if isinstance(links, list) else []),
        credit=html.escape(credit),
    )
    return _page_response(service, "post", str(row["draft_id"]), page)


def _page_response(service: AINewsService, entity_kind: str, entity_key: str, page: str) -> Response:
    """One HTML page, and the one question about indexing it.

    The API origin is `noindex` wholesale in Caddy, and this route is the
    exception -- for Dzen, which will not take an article a crawler may not read.
    So the page asks to be indexed when Dzen is carrying it and asks not to
    otherwise: for a reader arriving from a messenger the canonical copy is the
    site's, and a second indexed copy of one text helps nobody. Caddy sets no
    X-Robots-Tag on `/news/*` and `/digest/*`, so this header is the only one.
    """

    indexable = service.surfaces.has_live_publication(entity_kind, entity_key, kind="dzen")
    return Response(
        content=page,
        media_type="text/html; charset=utf-8",
        headers={
            "Cache-Control": "public, max-age=300",
            "X-Robots-Tag": "all" if indexable else "noindex",
        },
    )


@router.get("/digest/{digest_key}", include_in_schema=False)
def digest_page(
    digest_key: str,
    service: AINewsService = Depends(get_service),
    settings: Settings = Depends(get_settings),
) -> Response:
    """The weekly digest at the address a channel's link names.

    `public_digest_url` has always pointed here; until the owner model there was
    nothing to answer, because the digest a reader wanted was the site's own
    archive page. A moderator has no archive, so theirs is rendered here.
    """

    del settings
    row = service.surfaces.digest_by_key(digest_key)
    if row is None:
        raise HTTPException(status_code=404, detail="digest is not available")

    from app.ai_disclosure import ai_disclosure_ru
    from app.surfaces.dzen import body_to_html, sources_to_html

    body = str(row["body_ru"] or "")
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    title = lines[0] if lines else "Недельный дайджест"
    try:
        links = json.loads(row["source_links_json"] or "[]")
    except json.JSONDecodeError:
        links = []
    try:
        metadata = json.loads(row["metadata_json"] or "{}")
    except (json.JSONDecodeError, TypeError):
        metadata = {}
    cover = service.surfaces.absolute_image_url(row["image_url"])
    page = _PAGE.format(
        title=html.escape(title),
        url=html.escape(service.surfaces.public_digest_url(str(row["digest_id"])), quote=True),
        og_image=(
            f'<meta property="og:image" content="{html.escape(cover, quote=True)}" />'
            if cover
            else ""
        ),
        cover=f'<img src="{html.escape(cover, quote=True)}" alt="" />' if cover else "",
        body=body_to_html(body)
        + _marks_html(service, body, links if isinstance(links, list) else [], (ENTITY_DIGEST, str(row["digest_id"]))),
        sources=sources_to_html(links if isinstance(links, list) else []),
        credit=html.escape(
            ai_disclosure_ru(
                str(metadata.get("content_provider") or ""),
                str(metadata.get("image_provider") or ""),
                has_cover=bool(cover),
            )
        ),
    )
    return _page_response(service, "digest", str(row["digest_id"]), page)
