from __future__ import annotations

import json
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

from app.config import Settings
from app.models import RawNewsItem


class SourceClient:
    """RSS + GNews source client with local fallback stubs."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def fetch_rss(self, urls: list[str]) -> list[RawNewsItem]:
        if self._is_local_mode():
            return self._fetch_rss_stub(urls)
        return self._fetch_rss_real(urls)

    def fetch_gnews(self, api_key: str) -> list[RawNewsItem]:
        if self._is_local_mode():
            return self._fetch_gnews_stub(api_key)
        return self._fetch_gnews_real(api_key)

    def _is_local_mode(self) -> bool:
        if self.settings.source_provider == "local":
            return True
        if self.settings.source_provider == "real":
            return False
        return not (self.settings.rss_urls or self.settings.gnews_api_key)

    def _fetch_rss_stub(self, urls: list[str]) -> list[RawNewsItem]:
        now = datetime.utcnow()
        return [
            RawNewsItem(
                source_name="rss",
                title=f"RSS item from {url}",
                url=f"{url.rstrip('/')}/article",
                language="ru",
                published_at=now,
            )
            for url in urls
        ]

    def _fetch_gnews_stub(self, api_key: str) -> list[RawNewsItem]:
        if not api_key:
            return []
        now = datetime.utcnow()
        return [
            RawNewsItem(
                source_name="gnews",
                title="GNews AI roundup",
                url="https://gnews.io/article/ai-roundup",
                language="en",
                published_at=now,
            )
        ]

    def _fetch_rss_real(self, urls: list[str]) -> list[RawNewsItem]:
        result: list[RawNewsItem] = []
        for feed_url in urls:
            try:
                req = Request(feed_url, headers={"User-Agent": "ai-news-web-service/0.1"})
                with urlopen(req, timeout=15) as resp:
                    payload = resp.read()
                root = ET.fromstring(payload)
            except Exception:
                continue
            result.extend(self._parse_rss_like(root, feed_url))
        return result

    def _parse_rss_like(self, root: ET.Element, feed_url: str) -> list[RawNewsItem]:
        items: list[RawNewsItem] = []
        rss_items = root.findall(".//item")
        if rss_items:
            for node in rss_items:
                parsed = self._parse_rss_item(node, feed_url)
                if parsed:
                    items.append(parsed)
            return items
        atom_entries = root.findall(".//{http://www.w3.org/2005/Atom}entry")
        for node in atom_entries:
            parsed = self._parse_atom_entry(node, feed_url)
            if parsed:
                items.append(parsed)
        return items

    def _parse_rss_item(self, node: ET.Element, feed_url: str) -> RawNewsItem | None:
        title = (node.findtext("title") or "").strip()
        url = (node.findtext("link") or "").strip()
        if not title or not url:
            return None
        pub_date_raw = (node.findtext("pubDate") or "").strip()
        published_at = self._parse_datetime(pub_date_raw)
        language = self._guess_language(title)
        return RawNewsItem(
            source_name=feed_url,
            title=title,
            url=url,
            language=language,
            published_at=published_at,
        )

    def _parse_atom_entry(self, node: ET.Element, feed_url: str) -> RawNewsItem | None:
        ns = "{http://www.w3.org/2005/Atom}"
        title = (node.findtext(f"{ns}title") or "").strip()
        link_el = node.find(f"{ns}link")
        url = (link_el.attrib.get("href", "").strip() if link_el is not None else "")
        if not title or not url:
            return None
        pub_date_raw = (node.findtext(f"{ns}updated") or node.findtext(f"{ns}published") or "").strip()
        published_at = self._parse_datetime(pub_date_raw)
        language = self._guess_language(title)
        return RawNewsItem(
            source_name=feed_url,
            title=title,
            url=url,
            language=language,
            published_at=published_at,
        )

    def _fetch_gnews_real(self, api_key: str) -> list[RawNewsItem]:
        if not api_key:
            return []
        query = quote_plus(self.settings.gnews_query)
        endpoint = (
            "https://gnews.io/api/v4/search"
            f"?q={query}&lang={self.settings.gnews_language}&max={self.settings.gnews_max_items}&apikey={api_key}"
        )
        try:
            req = Request(endpoint, headers={"User-Agent": "ai-news-web-service/0.1"})
            with urlopen(req, timeout=20) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return []
        items: list[RawNewsItem] = []
        for article in payload.get("articles", []):
            title = (article.get("title") or "").strip()
            url = (article.get("url") or "").strip()
            if not title or not url:
                continue
            published_at = self._parse_datetime(str(article.get("publishedAt") or ""))
            language = self._guess_language(title)
            items.append(
                RawNewsItem(
                    source_name="gnews",
                    title=title,
                    url=url,
                    language=language,
                    published_at=published_at,
                )
            )
        return items

    @staticmethod
    def _parse_datetime(value: str) -> datetime:
        if not value:
            return datetime.utcnow()
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
        except Exception:
            pass
        try:
            return parsedate_to_datetime(value).replace(tzinfo=None)
        except Exception:
            return datetime.utcnow()

    @staticmethod
    def _guess_language(text: str) -> str:
        for ch in text:
            if "а" <= ch.lower() <= "я" or ch.lower() == "ё":
                return "ru"
        return "en"
