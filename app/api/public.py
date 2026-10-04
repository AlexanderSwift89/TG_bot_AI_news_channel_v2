"""The public read API: cover bytes, the latest post and digest, the week pages, the legacy feed.

Extracted from `build_app()` as written. Unauthenticated by design -- these are
what the site and the crawlers read. `settings`, `service` and the serializers
arrive through `Depends` from `app.state`; the two week helpers take them as
arguments instead of closing over them.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from app.api.deps import get_serializers, get_service, get_settings
from app.api.serializers import Serializers
from app.calendar_logic import digest_window_dates, week_key_for_date
from app.channel_showcase import FOCUS_REGEX, WEEK_REGEX, parse_week
from app.config import Settings
from app.service import AINewsService

router = APIRouter()

# The site is the administrator's showcase, and a week now has a digest per
# owner: a public read names whose. `IS NULL` covers a row written before the
# owner model and not yet adopted -- it is the administrator's by definition
# (`_adopt_ownerless_material`), and dropping it here would blank the site for
# the one start that has not adopted it yet.
SHOWCASE_OWNER = "(owner_account_id = ? OR owner_account_id IS NULL)"


@router.api_route("/api/images/{image_id}", methods=["GET", "HEAD"])
def public_image(
    request: Request,
    image_id: int,
    service: AINewsService = Depends(get_service),
) -> Response:
    """Cover bytes, addressed by id.

    Public and unauthenticated on purpose: the cover is already part of every
    published post. Cached hard because the id addresses immutable content --
    a regenerated cover is different bytes and therefore a different id, so
    nothing under a given URL ever changes.

    HEAD is listed explicitly. `@app.get` on this stack answers HEAD with
    405, and Telegram's `sendPhoto` by URL has been seen to probe HEAD
    before GET -- that 405 surfaces in the cabinet as
    `failed to get HTTP URL content` even when GET of the same id is 200.
    """

    row = service.db.load_image(image_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="image not found")
    payload = row["bytes"]
    headers = {
        "Cache-Control": "public, max-age=31536000, immutable",
        "ETag": f'"{row["sha256"]}"',
        "Content-Length": str(len(payload)),
    }
    body = b"" if request.method == "HEAD" else payload
    return Response(
        content=body,
        media_type=row["media_type"],
        headers=headers,
    )


@router.get("/api/public/posts/latest")
def public_post_latest(
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, object]:
    row = service.db.conn.execute(
        """
        SELECT p.id, p.draft_id, p.post_date, p.body_ru, p.body_en, p.image_url,
               p.source_links_json,
               p.created_at, p.visibility, d.metadata_json AS draft_metadata_json
        FROM published_posts p
        LEFT JOIN post_drafts d ON d.draft_id = p.draft_id
        WHERE p.visibility = 'public'
        ORDER BY p.post_date DESC, p.id DESC
        LIMIT 1
        """
    ).fetchone()
    if row is None:
        return {"item": None}
    return {"item": serializers.serialize_post(row)}


@router.get("/api/public/posts/{post_id}")
def public_post_by_id(
    post_id: int,
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, object]:
    row = service.db.conn.execute(
        """
        SELECT p.id, p.draft_id, p.post_date, p.body_ru, p.body_en, p.image_url,
               p.source_links_json,
               p.created_at, p.visibility, d.metadata_json AS draft_metadata_json
        FROM published_posts p
        LEFT JOIN post_drafts d ON d.draft_id = p.draft_id
        WHERE p.id = ? AND p.visibility = 'public'
        """,
        (post_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="post not found")
    return {"item": serializers.serialize_post(row)}


@router.get("/api/public/digest/latest")
def public_digest_latest(
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, object]:
    row = service.db.conn.execute(
        f"""
        SELECT week_key, body_ru, body_en, image_url, source_links_json, created_at,
               metadata_json
        FROM weekly_summaries
        WHERE visibility = 'public' AND {SHOWCASE_OWNER}
        ORDER BY week_key DESC
        LIMIT 1
        """,
        (service.admin_account_id,),
    ).fetchone()
    if row is None:
        return {"item": None}
    return {"item": serializers.serialize_digest(row)}


@router.get("/api/public/digest/{week_key}")
def public_digest_by_key(
    week_key: str,
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, object]:
    row = service.db.conn.execute(
        f"""
        SELECT week_key, body_ru, body_en, image_url, source_links_json, created_at,
               metadata_json
        FROM weekly_summaries
        WHERE week_key = ? AND visibility = 'public' AND {SHOWCASE_OWNER}
        """,
        (week_key, service.admin_account_id),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="digest not found")
    return {"item": serializers.serialize_digest(row)}


def public_week_keys(service: AINewsService) -> list[str]:
    keys: set[str] = set()
    post_rows = service.db.conn.execute(
        """
        SELECT DISTINCT post_date
        FROM published_posts
        WHERE visibility = 'public'
        """
    ).fetchall()
    for row in post_rows:
        try:
            post_date = date.fromisoformat(row["post_date"])
        except (TypeError, ValueError):
            continue
        # Monday-Saturday: Saturday only ever holds a manually created post.
        if post_date.weekday() <= 5:
            keys.add(week_key_for_date(post_date).isoformat())
    digest_rows = service.db.conn.execute(
        f"""
        SELECT week_key
        FROM weekly_summaries
        WHERE visibility = 'public' AND {SHOWCASE_OWNER}
        """,
        (service.admin_account_id,),
    ).fetchall()
    for row in digest_rows:
        try:
            digest_key = date.fromisoformat(row["week_key"])
        except (TypeError, ValueError):
            continue
        if digest_key.weekday() == 6:
            keys.add(digest_key.isoformat())
    return sorted(keys)


def load_public_week(
    week_key: str,
    *,
    settings: Settings,
    service: AINewsService,
    serializers: Serializers,
    allow_empty: bool = False,
) -> dict[str, object]:
    try:
        sunday = date.fromisoformat(week_key)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="week_key must use YYYY-MM-DD") from exc
    if sunday.weekday() != 6:
        raise HTTPException(status_code=422, detail="week_key must be a Sunday")
    post_dates = [item.isoformat() for item in digest_window_dates(sunday)]
    placeholders = ",".join("?" for _ in post_dates)
    rows = service.db.conn.execute(
        f"""
        SELECT p.id, p.draft_id, p.post_date, p.body_ru, p.body_en, p.image_url,
               p.source_links_json,
               p.created_at, p.visibility, d.metadata_json AS draft_metadata_json
        FROM published_posts p
        LEFT JOIN post_drafts d ON d.draft_id = p.draft_id
        WHERE p.post_date IN ({placeholders}) AND p.visibility = 'public'
        ORDER BY p.post_date DESC, p.id DESC
        """,
        tuple(post_dates),
    ).fetchall()
    digest = service.db.conn.execute(
        f"""
        SELECT week_key, body_ru, body_en, image_url, source_links_json, created_at,
               metadata_json
        FROM weekly_summaries
        WHERE week_key = ? AND visibility = 'public' AND {SHOWCASE_OWNER}
        """,
        (week_key, service.admin_account_id),
    ).fetchone()
    is_empty = not rows and digest is None
    if is_empty and not allow_empty:
        raise HTTPException(status_code=404, detail="week has no public publications")
    available_keys = public_week_keys(service)
    previous_keys = [item for item in available_keys if item < week_key]
    next_keys = [item for item in available_keys if item > week_key]
    local_today = datetime.now(tz=ZoneInfo(settings.timezone)).date()
    return {
        "week_key": week_key,
        "window_start": post_dates[0],
        "window_end": week_key,
        "posts": [serializers.serialize_post(row) for row in rows],
        "digest": serializers.serialize_digest(digest) if digest is not None else None,
        "previous_week_key": previous_keys[-1] if previous_keys else None,
        "next_week_key": next_keys[0] if next_keys else None,
        "is_empty": is_empty,
        "is_current": sunday == week_key_for_date(local_today),
    }


@router.get("/api/public/weeks/current")
def public_week_current(
    settings: Settings = Depends(get_settings),
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, object]:
    bound = {"settings": settings, "service": service, "serializers": serializers}
    local_today = datetime.now(tz=ZoneInfo(settings.timezone)).date()
    current_key = week_key_for_date(local_today).isoformat()
    available_keys = public_week_keys(service)
    if current_key in available_keys:
        return load_public_week(current_key, **bound)
    previous_keys = [item for item in available_keys if item < current_key]
    if previous_keys:
        return load_public_week(previous_keys[-1], **bound)
    if available_keys:
        return load_public_week(available_keys[0], **bound)
    return load_public_week(current_key, allow_empty=True, **bound)


@router.get("/api/public/weeks/{week_key}")
def public_week_by_key(
    week_key: str,
    settings: Settings = Depends(get_settings),
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, object]:
    return load_public_week(week_key, settings=settings, service=service, serializers=serializers)


def _etag(payload: str) -> str:
    return '"' + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32] + '"'


# The showcase of one moderator channel, as its page reads it
# (`channel-showcase-v1`), one week at a time like the site's weeks
# (`channel-showcase-weeks-v1`). The token is a capability, so everything that
# is not a showcase -- unknown, malformed or rotated token, a showcase switched
# off, a deleted or ineligible channel, an owner who is not active -- is one
# byte-identical 404, and a miss writes nothing: 128 bits are not guessed, and
# a scanner must not grow the database. The parameters are checked before the
# lookup -- the patterns by FastAPI, the Sunday here -- so a 422 says nothing
# about which tokens exist. The answer is the reader's to keep and revalidate,
# never a shared cache's; its `X-Robots-Tag` comes from Caddy, which marks all
# of `/api/*` noindex.
@router.get("/api/public/showcases/{token}")
def public_channel_showcase(
    token: str,
    request: Request,
    week: str | None = Query(None, max_length=10, pattern=WEEK_REGEX),
    focus: str | None = Query(None, max_length=48, pattern=FOCUS_REGEX),
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
) -> Response:
    try:
        parse_week(week)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    page = service.channel_showcases.public_page(
        token, week=week, focus=focus,
        serialize=serializers.serialize_showcase_item,
    )
    if page is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="showcase not found")
    payload = json.dumps(page, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    headers = {"ETag": _etag(payload), "Cache-Control": "private, no-cache"}
    if request.headers.get("if-none-match") == headers["ETag"]:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response(content=payload, media_type="application/json", headers=headers)


# Legacy: the pre-`/api` feed, hidden from OpenAPI; see the note on `/moderation/drafts` in `app.moderation_api`.
@router.get("/feed", include_in_schema=False)
def public_feed(
    service: AINewsService = Depends(get_service),
    serializers: Serializers = Depends(get_serializers),
) -> dict[str, list[dict[str, object]]]:
    rows = service.db.conn.execute(
        """
        SELECT p.id, p.draft_id, p.post_date, p.body_ru, p.body_en, p.image_url,
               p.source_links_json,
               p.created_at, p.visibility, d.metadata_json AS draft_metadata_json
        FROM published_posts p
        LEFT JOIN post_drafts d ON d.draft_id = p.draft_id
        WHERE p.visibility = 'public'
        ORDER BY p.post_date DESC, p.id DESC
        LIMIT 20
        """
    ).fetchall()
    return {"items": [serializers.serialize_post(row) for row in rows]}
