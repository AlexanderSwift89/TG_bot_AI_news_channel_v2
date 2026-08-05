from __future__ import annotations

from app.models import NormalizedNewsItem


def select_items_with_ratio(
    items: list[NormalizedNewsItem],
    items_per_post: int,
    ru_ratio: float,
    en_ratio: float,
) -> tuple[list[NormalizedNewsItem], str | None]:
    sorted_items = sorted(items, key=lambda item: item.quality_score, reverse=True)
    ru_items = [item for item in sorted_items if item.language == "ru"]
    en_items = [item for item in sorted_items if item.language == "en"]

    target_ru = round(items_per_post * ru_ratio)
    target_en = items_per_post - target_ru

    selected = ru_items[:target_ru] + en_items[:target_en]
    selected = sorted(selected, key=lambda item: item.quality_score, reverse=True)

    if len(selected) >= items_per_post:
        return selected[:items_per_post], None

    used_urls = {item.canonical_url for item in selected}
    fallback = [item for item in sorted_items if item.canonical_url not in used_urls]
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
