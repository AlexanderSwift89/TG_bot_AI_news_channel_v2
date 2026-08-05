from __future__ import annotations

from dataclasses import dataclass

from app.models import NormalizedNewsItem


@dataclass(slots=True)
class DraftContent:
    body_ru: str
    source_links: list[str]
    image_url: str | None


class ContentGenerator:
    """Deterministic local generator for MVP behavior and testing."""

    def generate_post(self, items: list[NormalizedNewsItem]) -> tuple[str, list[str]]:
        lines = ["Главные новости AI на сегодня:"]
        source_links: list[str] = []
        for idx, item in enumerate(items, start=1):
            lines.append(f"{idx}. {item.title}")
            source_links.append(item.canonical_url)
        body = "\n".join(lines)
        return body, source_links

    def generate_image(self, prompt: str) -> str | None:
        if not prompt.strip():
            return None
        return "https://images.local/ai-news-mvp.png"
