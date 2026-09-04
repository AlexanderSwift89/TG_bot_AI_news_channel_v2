from __future__ import annotations

import json
import re
from datetime import datetime
from email.utils import parsedate_to_datetime
from html import unescape
from urllib.parse import quote_plus, urlsplit
from xml.etree import ElementTree as ET

from app.config import Settings
from app.http_client import get_bytes, short_error
from app.models import Language, RawNewsItem
from app.time_utils import as_utc_naive, utc_now_naive


def _demo_item(source_name: str, title: str, url: str, language: Language, summary: str = "") -> RawNewsItem:
    return RawNewsItem(
        source_name=source_name,
        title=title,
        url=url,
        language=language,
        published_at=utc_now_naive(),
        summary=summary,
    )


_LOCAL_DEMO_RSS_SPEC: list[tuple[str, str, str, Language]] = [
    (
        "habr",
        "GPT-агент и copilot для аналитиков выходят из пилота в ежедневную работу",
        "https://habr.com/ru/articles/local-demo-gpt-agent-copilot/",
        "ru",
    ),
    (
        "nplus1",
        "Новый Claude prompt-интерфейс ускоряет проверку гипотез в продуктовых командах",
        "https://nplus1.ru/news/local-demo-claude-prompt",
        "ru",
    ),
    (
        "vedomosti",
        "Стартап привлёк funding на enterprise-платформу ИИ для корпоративного бизнеса",
        "https://www.vedomosti.ru/technology/local-demo-enterprise-funding",
        "ru",
    ),
    (
        "rbc",
        "Рынок productivity-инструментов с LLM вырос за квартал быстрее прогноза",
        "https://www.rbc.ru/technology_and_media/local-demo-llm-productivity",
        "ru",
    ),
    (
        "habr",
        "Вышел open source framework для оценки model release и стабильности API",
        "https://habr.com/ru/articles/local-demo-open-source-framework/",
        "ru",
    ),
    (
        "vc",
        "Новый SDK и benchmark сравнивают качество моделей на прикладных задачах",
        "https://vc.ru/ai/local-demo-sdk-benchmark",
        "ru",
    ),
    (
        "nplus1",
        "Складской робот с edge AI chip снижает задержку обработки заказов",
        "https://nplus1.ru/news/local-demo-robot-edge-ai-chip",
        "ru",
    ),
    (
        "habr",
        "GPU и NPU для дронов стали доступнее небольшим командам разработчиков",
        "https://habr.com/ru/articles/local-demo-gpu-npu-drone/",
        "ru",
    ),
    (
        "kommersant",
        "Регуляторы обсуждают safety и privacy правила для корпоративных LLM-пилотов",
        "https://www.kommersant.ru/doc/local-demo-safety-privacy",
        "ru",
    ),
    (
        "forbes",
        "Ethics и compliance становятся отдельным слоем контроля в ИИ-проектах",
        "https://www.forbes.ru/tekhnologii/local-demo-ethics-compliance",
        "ru",
    ),
]

_LOCAL_DEMO_GNEWS_SPEC: list[tuple[str, str, str, Language]] = [
    (
        "gnews",
        "Copilot agents and GPT tool use move from demo to production teams",
        "https://techcrunch.com/local-demo/copilot-agents-gpt-tool-use",
        "en",
    ),
    (
        "gnews",
        "Enterprise AI startup funding round targets productivity software",
        "https://venturebeat.com/local-demo/enterprise-ai-startup-funding",
        "en",
    ),
    (
        "gnews",
        "Open source model release adds API benchmark and SDK examples",
        "https://www.technologyreview.com/local-demo/open-source-model-release-api",
        "en",
    ),
    (
        "gnews",
        "Robot drone hardware roundup covers GPU and edge AI kits",
        "https://www.theverge.com/local-demo/robot-drone-gpu-edge-ai",
        "en",
    ),
    (
        "gnews",
        "AI safety regulation and privacy risk review lands in new policy draft",
        "https://www.wired.com/local-demo/ai-safety-regulation-privacy-risk",
        "en",
    ),
]


_RSS_HEADERS = {
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
}
_JSON_HEADERS = {
    "Accept": "application/json, */*",
}
_REQUEST_HEADERS = _RSS_HEADERS
_MAX_ITEMS_PER_FEED = 8


def _localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _plain_text(value: str) -> str:
    cleaned = unescape(re.sub(r"<[^>]+>", " ", value or ""))
    return " ".join(cleaned.split())


def _looks_like_feed_url(url: str) -> bool:
    path = urlsplit(url).path.lower().rstrip("/")
    return path.endswith(("/feed", "/rss", "/rss.xml", "/atom.xml", "/atom"))


def _newest_items(items: list[RawNewsItem], limit: int) -> list[RawNewsItem]:
    return sorted(items, key=lambda item: item.published_at, reverse=True)[:limit]


def _item_url(node: ET.Element) -> str:
    alternates: list[str] = []
    any_links: list[str] = []
    for child in list(node):
        if _localname(child.tag) != "link":
            continue
        href = (child.attrib.get("href") or "").strip() or (child.text or "").strip()
        if not href:
            continue
        rel = child.attrib.get("rel", "alternate")
        any_links.append(href)
        if rel in {"alternate", ""}:
            alternates.append(href)
    if alternates:
        return alternates[0]
    if any_links:
        return any_links[0]
    for child in list(node):
        if _localname(child.tag) != "guid":
            continue
        permalink = child.attrib.get("isPermaLink", "true").lower() != "false"
        text = (child.text or "").strip()
        if permalink and text.startswith(("http://", "https://")):
            return text
    return ""


def _item_summary(node: ET.Element) -> str:
    preferred = {"encoded", "description", "summary", "content", "subtitle"}
    for child in list(node):
        if _localname(child.tag) not in preferred:
            continue
        text = _plain_text("".join(child.itertext()))
        if text:
            return text[:800]
    return ""


def _item_title(node: ET.Element) -> str:
    for child in list(node):
        if _localname(child.tag) == "title":
            title = _plain_text("".join(child.itertext()))
            if title:
                return title
    return ""


def _item_published_raw(node: ET.Element) -> str:
    for name in ("pubdate", "published", "updated", "date"):
        for child in list(node):
            if _localname(child.tag) == name:
                value = "".join(child.itertext()).strip()
                if value:
                    return value
    return ""


class SourceClient:
    """RSS + GNews source client with live feeds and offline demo fallback."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.fetch_warnings: list[str] = []

    def fetch_rss(self, urls: list[str]) -> list[RawNewsItem]:
        """Live RSS when urls are set or provider is real; otherwise offline demo corpus.

        `source_provider=local` still uses live RSS when `urls` is non-empty (same as auto).
        """
        self.fetch_warnings = []
        if urls or self.settings.source_provider == "real":
            return self._fetch_rss_real(urls)
        return self._fetch_rss_stub(urls)

    def fetch_gnews(self, api_key: str, query: str | None = None) -> list[RawNewsItem]:
        """Live GNews when api_key is set or provider is real; otherwise offline demo (if no RSS)."""
        self.fetch_warnings = []
        if api_key or self.settings.source_provider == "real":
            return self._fetch_gnews_real(api_key, query=query)
        if self.settings.rss_urls:
            return []
        return self._fetch_gnews_stub(api_key, query=query)

    def explain_fetch(self) -> list[str]:
        lines = [
            f"rss_urls={len(self.settings.rss_urls)}",
            f"source_provider={self.settings.source_provider}",
            f"gnews_key_set={bool(self.settings.gnews_api_key)}",
        ]
        for url in self.settings.rss_urls:
            try:
                # A feed with a broken certificate chain is common and costs
                # only that feed; refusing it would lose the day's material.
                payload = get_bytes(
                    url, headers=_RSS_HEADERS, timeout=20, allow_insecure_retry=True
                )
                items = [
                    item
                    for item in self._parse_rss_like(ET.fromstring(payload), url)
                    if not _looks_like_feed_url(item.url)
                ]
                sample = items[0].title[:80] if items else "-"
                lines.append(f"OK rss items={len(items)} {url} | {sample}")
            except Exception as exc:
                lines.append(f"FAIL rss {url} | {short_error(exc)}")
        if not self.settings.gnews_api_key:
            lines.append("SKIP gnews | key not set")
            return lines
        try:
            payload = self._gnews_payload(self.settings.gnews_api_key, query=None)
            articles = payload.get("articles") if isinstance(payload.get("articles"), list) else []
            error = payload.get("errors") or payload.get("error")
            if error and not articles:
                lines.append(f"FAIL gnews | {error}")
            else:
                title = ""
                if articles and isinstance(articles[0], dict):
                    title = str(articles[0].get("title") or "")[:80]
                lines.append(f"OK gnews articles={len(articles)} | {title or '-'}")
        except Exception as exc:
            lines.append(f"FAIL gnews | {short_error(exc)}")
        return lines

    def _fetch_rss_stub(self, urls: list[str]) -> list[RawNewsItem]:
        del urls
        return [_demo_item(*item) for item in _LOCAL_DEMO_RSS_SPEC]

    def _fetch_gnews_stub(self, api_key: str, query: str | None = None) -> list[RawNewsItem]:
        del api_key, query
        return [_demo_item(*item) for item in _LOCAL_DEMO_GNEWS_SPEC]

    def _fetch_rss_real(self, urls: list[str]) -> list[RawNewsItem]:
        result: list[RawNewsItem] = []
        for feed_url in urls:
            try:
                payload = get_bytes(
                    feed_url, headers=_RSS_HEADERS, timeout=20, allow_insecure_retry=True
                )
                root = ET.fromstring(payload)
            except Exception as exc:
                self.fetch_warnings.append(f"{feed_url}: {short_error(exc)}")
                continue
            parsed = [
                item
                for item in self._parse_rss_like(root, feed_url)
                if not _looks_like_feed_url(item.url)
            ]
            if not parsed:
                self.fetch_warnings.append(f"{feed_url}: downloaded but no article permalinks parsed")
                continue
            result.extend(_newest_items(parsed, _MAX_ITEMS_PER_FEED))
        return result

    def _parse_rss_like(self, root: ET.Element, feed_url: str) -> list[RawNewsItem]:
        items: list[RawNewsItem] = []
        nodes = [node for node in root.iter() if _localname(node.tag) in {"item", "entry"}]
        for node in nodes:
            parsed = self._parse_entry(node, feed_url)
            if parsed:
                items.append(parsed)
        return items

    def _parse_entry(self, node: ET.Element, feed_url: str) -> RawNewsItem | None:
        title = _item_title(node)
        url = _item_url(node)
        if not title or not url or title.lower().startswith("rss item from"):
            return None
        summary = _item_summary(node)
        published_at = self._parse_datetime(_item_published_raw(node))
        language = self._guess_language(f"{title} {summary}", url)
        return RawNewsItem(
            source_name=feed_url,
            title=title,
            url=url,
            language=language,  # type: ignore[arg-type]
            published_at=published_at,
            summary=summary,
        )

    def _gnews_endpoint(self, api_key: str, query: str | None = None) -> str:
        query_value = quote_plus(query or self.settings.gnews_query)
        return (
            "https://gnews.io/api/v4/search"
            f"?q={query_value}&lang={self.settings.gnews_language}"
            f"&max={self.settings.gnews_max_items}&apikey={api_key}"
        )

    def _gnews_payload(self, api_key: str, query: str | None = None) -> dict[str, object]:
        endpoint = self._gnews_endpoint(api_key, query=query)
        raw = get_bytes(endpoint, headers=_JSON_HEADERS, timeout=25)
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("GNews JSON object expected")
        return payload

    def _fetch_gnews_real(self, api_key: str, query: str | None = None) -> list[RawNewsItem]:
        if not api_key:
            return []
        try:
            payload = self._gnews_payload(api_key, query=query)
        except Exception as exc:
            self.fetch_warnings.append(f"gnews: {short_error(exc)}")
            return []
        error = payload.get("errors") or payload.get("error")
        articles = payload.get("articles")
        if error and not articles:
            self.fetch_warnings.append(f"gnews: {error}")
            return []
        items: list[RawNewsItem] = []
        for article in articles if isinstance(articles, list) else []:
            if not isinstance(article, dict):
                continue
            title = (article.get("title") or "").strip()
            url = (article.get("url") or "").strip()
            if not title or not url or _looks_like_feed_url(url):
                continue
            published_at = self._parse_datetime(str(article.get("publishedAt") or ""))
            summary = _plain_text(str(article.get("description") or article.get("content") or ""))
            language = self._guess_language(f"{title} {summary}", url)
            items.append(
                RawNewsItem(
                    source_name="gnews",
                    title=title,
                    url=url,
                    language=language,  # type: ignore[arg-type]
                    published_at=published_at,
                    summary=summary,
                )
            )
        return items

    @staticmethod
    def _parse_datetime(value: str) -> datetime:
        if not value:
            return utc_now_naive()
        try:
            return as_utc_naive(datetime.fromisoformat(value.replace("Z", "+00:00")))
        except Exception:
            pass
        try:
            return as_utc_naive(parsedate_to_datetime(value))
        except Exception:
            return utc_now_naive()

    @staticmethod
    def _host_looks_russian(url: str) -> bool:
        host = (urlsplit(url).netloc or "").lower()
        if host.startswith("www."):
            host = host[4:]
        if not host:
            return False
        if host == "habr.com" or host.endswith(".habr.com"):
            return True
        return host.endswith(".ru") or host.endswith(".su") or host.endswith(".xn--p1ai")

    @staticmethod
    def _guess_language(text: str, url: str = "") -> str:
        for ch in text:
            if "а" <= ch.lower() <= "я" or ch.lower() == "ё":
                return "ru"
        if SourceClient._host_looks_russian(url):
            return "ru"
        return "en"
