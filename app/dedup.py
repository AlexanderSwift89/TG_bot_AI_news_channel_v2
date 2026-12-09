from __future__ import annotations

from typing import cast

from app.ingestion import canonicalize_url
from app.models import Language, NormalizedNewsItem, SourceLink


def _title_key(title: str) -> str:
    return " ".join(title.split()).casefold()


def unique_news_items(
    items: list[NormalizedNewsItem],
    *,
    by_title: bool = False,
) -> list[NormalizedNewsItem]:
    """Keep first occurrence of each article in the current selection.

    Identity is `canonical_url`. When `by_title` is true, a later item with the
    same normalized title is also dropped so syndicated copies do not occupy
    extra slots in the post.
    """
    unique: list[NormalizedNewsItem] = []
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    for item in items:
        url = item.canonical_url.strip()
        if not url or url in seen_urls:
            continue
        title_key = _title_key(item.title or "")
        if by_title and title_key and title_key in seen_titles:
            continue
        seen_urls.add(url)
        if by_title and title_key:
            seen_titles.add(title_key)
        unique.append(item)
    return unique


# Cyrillic block, used to tell a Russian headline from an English one when the
# stored link predates the recorded `language` field.
_CYRILLIC = frozenset(chr(code) for code in range(0x0400, 0x0500))


def source_link_language(link: SourceLink) -> Language:
    """Language of the article behind a source link.

    The recorded value wins. Links stored before the field existed fall back to
    a script check on the headline, which separates Russian from English
    reliably enough to decide whether the reader needs the "in Russian" note.
    """
    recorded = str(link.get("language") or "").strip().lower()
    if recorded in {"ru", "en"}:
        return cast(Language, recorded)
    title = str(link.get("title") or "")
    return "ru" if any(char in _CYRILLIC for char in title) else "en"


def unique_source_links(links: list[SourceLink]) -> list[SourceLink]:
    """Keep the first link per canonical URL and per normalized title.

    Deduplication always uses the original `title`, never `title_en`: two
    different Russian headlines may share an English rendering, and dropping one
    of them would silently lose a source.
    """
    unique: list[SourceLink] = []
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    for link in links:
        raw_url = str(link.get("url") or "").strip()
        if not raw_url:
            continue
        url = canonicalize_url(raw_url) or raw_url
        url_key = url.casefold()
        if url_key in seen_urls:
            continue
        title = " ".join(str(link.get("title") or "").split()) or url
        title_key = title.casefold()
        if title_key != url_key and title_key in seen_titles:
            continue
        seen_urls.add(url_key)
        if title_key != url_key:
            seen_titles.add(title_key)
        resolved: SourceLink = {"title": title, "url": url}
        title_en = " ".join(str(link.get("title_en") or "").split())
        if title_en:
            resolved["title_en"] = title_en
        language = str(link.get("language") or "").strip().lower()
        if language in {"ru", "en"}:
            resolved["language"] = cast(Language, language)
        unique.append(resolved)
    return unique


# The share of Russian material in a post, as a whole percent. The pair of ratios
# always sums to 1, so only the Russian half is ever stored or sent: two numbers
# that must agree could be saved into a state where they do not.
MIN_RU_PERCENT = 1
MAX_RU_PERCENT = 99


def normalize_ru_percent(value: object) -> int:
    """Validated Russian share as a percent, or `ValueError` naming what is wrong.

    The bounds mirror `ru_ratio`/`en_ratio` in `Settings`, which are strictly
    between 0 and 1: a post is bilingual by definition here, so neither language
    can be switched off entirely.
    """
    try:
        percent = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ValueError("language quota must be a whole percent") from exc
    if not MIN_RU_PERCENT <= percent <= MAX_RU_PERCENT:
        raise ValueError(
            f"language quota must be between {MIN_RU_PERCENT} and {MAX_RU_PERCENT} percent"
        )
    return percent


def ru_percent_from_ratio(ratio: float) -> int:
    """The percent a stored ratio corresponds to, clamped into the allowed band."""
    percent = round(float(ratio) * 100)
    return min(max(percent, MIN_RU_PERCENT), MAX_RU_PERCENT)


def select_items_with_ratio(
    items: list[NormalizedNewsItem],
    items_per_post: int,
    ru_ratio: float,
) -> tuple[list[NormalizedNewsItem], str | None]:
    """The language quota over a pool ranked by relevance, the ranking kept.

    The pool arrives ranked: the model's picks in the order of relevance it
    gave, then the items that carry the most topic keywords, then the related
    top-up (`ContentGenerator.select_items_for_topic`, `expand_topic_pool`).
    The quota used to sort it by `quality_score` -- a title's length and its
    freshness -- so an off-topic item with a long fresh title outranked the
    model's best pick (`source-relevance-order-v1`). Each language now takes
    its first items, and the post lists them in the pool's order.
    """
    ranked_items = unique_news_items(items, by_title=True)
    rank = {id(item): index for index, item in enumerate(ranked_items)}
    ru_items = [item for item in ranked_items if item.language == "ru"]
    en_items = [item for item in ranked_items if item.language == "en"]

    # Only `ru_ratio` is taken: the English share is whatever is left, which is
    # the same reason `Settings` does not store a second ratio. Accepting an
    # `en_ratio` argument and then ignoring it was a trap in the signature --
    # a caller could pass a value that silently did nothing.
    target_ru = round(items_per_post * ru_ratio)
    target_en = items_per_post - target_ru

    selected = ru_items[:target_ru] + en_items[:target_en]
    selected = sorted(selected, key=lambda item: rank[id(item)])

    if len(selected) >= items_per_post:
        return selected[:items_per_post], None

    used_urls = {item.canonical_url for item in selected}
    used_titles = {_title_key(item.title or "") for item in selected if item.title}
    fallback = [
        item
        for item in ranked_items
        if item.canonical_url not in used_urls
        and _title_key(item.title or "") not in used_titles
    ]
    for item in fallback:
        if len(selected) >= items_per_post:
            break
        selected.append(item)

    reason: str | None = None
    if len(ru_items) < target_ru or len(en_items) < target_en:
        reason = (
            f"quota fallback: requested ru={target_ru}, en={target_en}, "
            f"available ru={len(ru_items)}, en={len(en_items)}"
        )
    return selected[:items_per_post], reason
